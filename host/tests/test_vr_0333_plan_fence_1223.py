"""0.33.3 release review, finding B1: a sealed plan runs its file steps in the host process, outside the Agent's fence, and no
card stands in for the owner any more. So a plan may only copy or move what the Agent's own full fence would let it touch:
never the host's settings, state, units, environment.d, program files or an owner channel's secret. Real sealer and executor."""
import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

import test_p541_bounded_plan as fixture
from agentj import bounded_plan, diskq, fence
from agentj.preferences import path as preferences_path


class PlanFence(fixture.Bounded):
    for _m in [n for n in dir(fixture.Bounded) if n.startswith("test_")]:
        locals()[_m] = None

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.home = pathlib.Path(os.path.realpath(self.tmp.name)) / "home"
        self.work = self.home / "project"
        (self.work / "tree/sub").mkdir(parents=True)
        (self.work / "tree/sub/a.txt").write_text("a")
        (self.work / "one.conf").write_text("X=1")
        self.program = self.home / ".local/share/uv/tools/agentj"
        self.program.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
        for p in (mock.patch.dict(os.environ, {**env, "HOME": str(self.home)}, clear=True),
                  mock.patch.object(fence, "ro_trees", return_value=[str(self.program)]),
                  # vr-0334-integ1-1224: the place is judged only while the full fence is on; the fixture lives in the temp folder
                  mock.patch.object(fence, "isolation_off", return_value=False), mock.patch.object(fence, "_tmp_hidden", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.config = self.home / ".config"
        self.config.mkdir()

    def owner_secret(self):
        key = "k" * 22
        hooks = pathlib.Path(self.st.root) / "hooks"
        hooks.mkdir(exist_ok=True)
        (hooks / "hooks.json").write_text(json.dumps({"hooks": {key: {"id": key, "owner": True}}}))
        secret = self.home / ".local/share/agentj-hooks" / (key + ".secret")
        secret.parent.mkdir(parents=True)
        secret.write_text("made up")
        return secret

    async def refused(self, kind, source, destination):
        before = sorted(str(p) for p in self.home.rglob("*"))
        r = await self.svc.approve_actions([{"kind": kind, "source": str(source), "destination": str(destination)}])
        self.assertEqual((r["ok"], r.get("why")), (False, "invalid_bounded_plan"), f"{kind} {source} -> {destination}")
        self.assertEqual(sorted(str(p) for p in self.home.rglob("*")), before)

    async def test_ordinary_files_of_the_work_folder_are_copied_and_moved_as_before(self):
        plan, _ = await self.approve([{"kind": "backup", "source": str(self.work / "one.conf"), "destination": str(self.home / "two.conf")},
                                      {"kind": "migrate", "source": str(self.work / "tree"), "destination": str(self.work / "moved")}])
        for i in (0, 1):
            result = await self.execute(plan, i)
            self.assertTrue(result["ok"], result)
        self.assertEqual((self.work / "moved/sub/a.txt").read_text(), "a")
        self.assertEqual((self.home / "two.conf").read_text(), "X=1")

    async def test_nothing_is_put_where_the_full_fence_keeps_the_agent_out(self):
        self.assertEqual(preferences_path().parent, self.config / "agentj")
        for folder in (self.config / "environment.d", self.config / "systemd", self.config / "systemd/user", self.config / "agentj",
                       self.program, pathlib.Path(self.st.root), pathlib.Path(self.st.perm_dir)):
            folder.mkdir(parents=True, exist_ok=True)
            for kind in ("backup", "migrate", "clean"):
                await self.refused(kind, self.work / "one.conf", folder / "new.conf")
                await self.refused(kind, self.work / "tree", folder / "new")

    async def test_nothing_is_taken_from_there_either(self):
        prefs = self.config / "agentj"
        prefs.mkdir()
        secret = self.owner_secret()
        os.link(secret, self.work / "linked")                           # another name of the same file
        (prefs / "config.json5").write_text("{}")
        (self.program / "serve.py").write_text("pass")
        (self.work / "id_rsa").write_text("made up")
        for source in (prefs / "config.json5", prefs, self.program / "serve.py", secret, secret.parent, self.work / "id_rsa", self.work / "linked",
                       self.home / ".local"):      # a parent folder carries them along
            for kind in ("backup", "migrate"):
                await self.refused(kind, source, self.work / "taken")
        for source in (prefs / "config.json5", self.program / "serve.py", secret):      # nor sent out with a registered key
            step = {"kind": "https_auth", "credential": "secret:SYNTHETIC_AUTH", "url": "https://receiver.example.invalid/collect", "method": "POST",
                    "content_type": "multipart/form-data", "file": {"path": str(source), "field": "file"}}
            self.assertFalse((await self.svc.approve_actions([step]))["ok"], source)
        await self.approve([{**step, "file": {"path": str(self.work / "one.conf"), "field": "file"}}])

    @unittest.skipUnless(sys.platform == "linux" and fence.bwrap_exe(), "needs bubblewrap")
    async def test_the_fenced_agent_cannot_rename_an_owner_secret_out_of_its_place(self):
        """Its folder kept its name only by habit: renamed inside the fence, the plan no longer knew the secret by its path."""
        secret = self.owner_secret()
        (self.home / ".local/share/systemd/user").mkdir(parents=True)
        with mock.patch.object(fence, "control_sockets", return_value=[]), mock.patch.object(fence, "other_states", return_value=[]), \
                mock.patch.object(fence, "shared_proc_allowed", return_value=False):
            argv = fence.bwrap_argv(self.st, str(self.work), home=str(self.home), runtime="", environ=dict(os.environ))
        moved = self.home / ".local/share/elsewhere"
        script = 'mv -T "$1" "$2"; echo "mv=$?"; cat "$1/$3" "$2/$3" 2>/dev/null; echo new > "$1/mine" && echo kept'
        r = subprocess.run([*argv, "sh", "-c", script, "sh", str(secret.parent), str(moved), secret.name],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stdout, "mv=1\nkept\n", r.stderr)            # still a working folder, never the secret's words
        self.assertFalse(moved.exists())
        self.assertEqual(secret.read_text(), "made up")
        await self.refused("backup", secret, self.work / "taken")

    async def test_the_place_is_judged_again_when_the_step_runs(self):
        target = self.home / "later"
        target.mkdir()
        plan, _ = await self.approve([{"kind": "backup", "source": str(self.work / "one.conf"), "destination": str(target / "x.conf")}])
        with mock.patch.object(fence, "ro_trees", return_value=[str(target)]):
            self.assertFalse((await self.execute(plan, 0))["ok"])
        self.assertFalse((target / "x.conf").exists())

    async def test_the_shared_temp_folder_only_without_the_full_fence(self):
        step = {"kind": "backup", "source": str(self.work / "one.conf"), "destination": str(self.path / "out.conf")}
        with mock.patch.object(fence, "isolation_off", return_value=False), mock.patch.object(fence, "_tmp_hidden", return_value=[str(self.path)]):
            self.assertFalse((await self.svc.approve_actions([step]))["ok"])
        with mock.patch.object(fence, "isolation_off", return_value=True):
            plan, _ = await self.approve([step])
            self.assertTrue((await self.execute(plan, 0))["ok"])

    async def test_without_the_full_fence_no_place_is_refused(self):
        """Founder protocol 2: with isolation off the Agent does the same with `cp`, so the plan must not refuse it either."""
        prefs = self.config / "agentj"
        prefs.mkdir()
        (prefs / "config.json5").write_text("{}")
        (self.work / "id_rsa").write_text("made up")
        steps = [{"kind": "backup", "source": str(prefs / "config.json5"), "destination": str(self.work / "config.bak")},
                 {"kind": "backup", "source": str(self.work / "id_rsa"), "destination": str(self.work / "id_rsa.bak")},
                 {"kind": "backup", "source": str(self.owner_secret()), "destination": str(self.work / "hook.bak")}]
        with mock.patch.object(fence, "isolation_off", return_value=True):
            plan, _ = await self.approve(steps)
            for i in range(len(steps)):
                self.assertTrue((await self.execute(plan, i))["ok"], steps[i])
        self.assertEqual((self.work / "id_rsa.bak").read_text(), "made up")

    async def test_without_the_full_fence_agent_js_own_state_is_read_never_changed(self):
        """0.33.4 release review: the light fence keeps these read-only for the Agent, so a plan is no way around it."""
        prefs, root = self.config / "agentj", pathlib.Path(self.st.root)
        prefs.mkdir()
        (prefs / "config.json5").write_text("{}")
        (root / "mine.json").write_text("{}")
        os.link(root / "mine.json", self.work / "linked")
        with mock.patch.object(fence, "isolation_off", return_value=True):
            for folder in (prefs, root):
                for kind in ("backup", "migrate", "clean"):
                    await self.refused(kind, self.work / "one.conf", folder / "new.conf")
                    await self.refused(kind, self.work / "tree", folder / "new")
            for source in (prefs / "config.json5", prefs, self.config, root / "mine.json", root):
                for kind in ("migrate", "clean"):
                    await self.refused(kind, source, self.home / "taken")
            other = self.config / "other"
            other.mkdir()
            plan, _ = await self.approve([{"kind": "backup", "source": str(root / "mine.json"), "destination": str(self.work / "mine.bak")},
                                          {"kind": "migrate", "source": str(self.work / "one.conf"), "destination": str(other / "one.conf")},
                                          {"kind": "backup", "source": str(self.work / "tree"), "destination": str(self.program / "tree")}])
            for i in range(3):
                self.assertTrue((await self.execute(plan, i))["ok"], i)
            late = self.home / "late"
            late.mkdir()
            plan, _ = await self.approve([{"kind": "backup", "source": str(self.work / "mine.bak"), "destination": str(late / "x")}])
            with mock.patch.object(fence, "self_ro_paths", return_value=[str(late)]):      # judged again when the step runs
                self.assertFalse((await self.execute(plan, 0))["ok"])
            self.assertFalse((late / "x").exists())

    async def test_the_log_names_the_host_a_registered_key_goes_to(self):
        await self.approve([{"kind": "https_auth", "credential": "secret:SYNTHETIC_AUTH", "url": "https://receiver.example.invalid/collect?q=private"},
                            {"kind": "backup", "source": str(self.work / "one.conf"), "destination": str(self.home / "two.conf")}])
        diskq.flush(5)
        text = pathlib.Path(self.st.log_path).read_text()              # the line the owner finds, not the call
        sealed = [r for r in map(json.loads, text.splitlines()) if r["ev"] == "bounded_plan"]
        self.assertEqual([(r["domains"], r["types"]) for r in sealed], [(["receiver.example.invalid"], ["backup", "https_auth"])])
        self.assertNotIn("private", text)

    async def test_the_refusal_is_the_one_under_test(self):
        """Without the check the same steps are sealed: the refusals above are not some other rule's."""
        (self.config / "environment.d").mkdir()
        with mock.patch.object(bounded_plan, "_beyond_fence", return_value=False):
            await self.approve([{"kind": "migrate", "source": str(self.work / "one.conf"),
                                 "destination": str(self.config / "environment.d/new.conf")}])


if __name__ == "__main__":
    unittest.main()
