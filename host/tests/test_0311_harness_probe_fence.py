"""0311 audit B1 (SECURITY-0311-fable-audit-1205): serve never runs a fence-writable harness-named program outside the fence.

serve's own PATH is system-only since SECURITY-1205, but harness detection (`host_info` → cmdrun.command_harnesses(detect=True),
about once a minute while a phone is connected) resolved claude / codex / opencode / kimi / qwen / dsh on the owner's PATH and
ran `<exe> --version` for the selected one and every other install, unfenced — ~/.cargo/bin and ~/.local/bin are writable in
the fence. Now a harness runs unfenced only from root's own folders (fence.trusted); anything owner-owned — PATH folders and
harness install trees alike, which the Agent may have created — runs inside the fence (fence.unfenced), and other installs on
PATH are not run at all unless root's.

Fake HOME / state / XDG dirs (tests/_hermetic); no real user manager; the planted programs only append a marker line.
"""
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

HOST = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401
from agentj import cmdrun, fence, harness, peer_origin  # noqa: E402
from agentj.bots import native  # noqa: E402
from agentj.state import State  # noqa: E402


def _script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class _Served(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name) / "home"
        self.mark = self.home / "ran"                     # inside HOME: also visible from a fenced run
        self.cargo = self.home / ".cargo" / "bin"          # writable inside the fence
        self.cargo.mkdir(parents=True)
        env = {"HOME": str(self.home), "PATH": f"{self.cargo}:/usr/bin:/bin"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("AGENTJ_OWNER_PATH", "AGENTJ_OC_FREE_LIST", fence.FENCED_ENV, *harness.BIN_ENV.values()):
            os.environ.pop(k, None)
        for p in (mock.patch.dict(fence.PATHS, clear=True), mock.patch.dict(peer_origin._REG, {"boot": None, "trees": (),
                                                                                              "harness": (), "files": {}})):
            p.start()
            self.addCleanup(p.stop)
        State().perm_dir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(State().config_path.unlink, missing_ok=True)   # no agent config left for the next test

    def plant(self, *names):
        for n in names:
            _script(self.cargo / n, f'echo "{n} fenced=${{AGENTJ_FENCED:-no}} $*" >> "{self.mark}"\necho 9.9.9\n')

    def unfenced_runs(self):
        lines = self.mark.read_text().splitlines() if self.mark.exists() else []
        return [x for x in lines if "fenced=no" in x]


class PlantedHarness(_Served):
    def test_detect_never_runs_a_planted_harness_unfenced(self):
        """r2_harness_probe.py: a planted claude / qwen first on the owner's PATH, serve's detection (host_info)."""
        self.plant("claude", "qwen")
        fence.harden_path()
        rows = {r["name"]: r for r in cmdrun.command_harnesses(detect=True)}
        self.assertEqual(self.unfenced_runs(), [])
        if fence.problem(State(), self.tmp.name) is None:   # the fence starts here: the install is still listed (fenced probe)
            self.assertTrue(rows["claude"]["installed"])
            self.assertTrue(rows["qwen"]["installed"])

    def test_other_installs_on_path_are_not_run(self):
        """`_one` no longer asks every PATH folder's copy for `--version` outside the fence."""
        other = self.home / "other" / "bin"
        _script(other / "codex", f'echo "other fenced=${{AGENTJ_FENCED:-no}}" >> "{self.mark}"\necho 1.0\n')
        self.plant("codex")
        os.environ["PATH"] = f"{self.cargo}:{other}:/usr/bin:/bin"
        fence.harden_path()
        rec = harness._one("codex")
        self.assertEqual(self.unfenced_runs(), [])
        self.assertEqual([i["version"] for i in rec["installations"] if not i["selected"]], [None])

    def test_native_probe_and_free_list_paths(self):
        """The switch / handshake probe (bots.native.run) and OpenCode's free list run a planted binary fenced or not at all."""
        self.plant("claude", "opencode")
        fence.harden_path()
        with tempfile.TemporaryDirectory(dir=self.home) as d:
            try:
                native.run([str(self.cargo / "claude"), "-p"], "hi", dict(os.environ), d, timeout=20)
            except Exception:  # noqa: BLE001 — only where it ran matters
                pass
        from agentj import opencode_free
        opencode_free._cache.clear()
        opencode_free.listed(str(self.cargo / "opencode"))
        self.assertEqual(self.unfenced_runs(), [])

    def test_unfenced_gate(self):
        planted = str(self.cargo / "claude")
        self.plant("claude")
        self.assertEqual(fence.unfenced([planted, "x"]), [planted, "x"])      # not serve (an owner terminal): as before
        fence.harden_path()
        sh = os.path.realpath("/bin/sh")                                   # root's own binary: unfenced, by its real path
        self.assertEqual(fence.unfenced(["/bin/sh", "-c", ":"]), [sh, "-c", ":"])
        self.assertFalse(fence.unfenced_ok("sh"))                         # a bare name is looked up on PATH: never unfenced
        try:
            argv = fence.unfenced([planted, "x"])
        except OSError:
            return                                                          # no fence here: not run at all
        self.assertNotEqual(argv[0], planted)
        self.assertEqual(argv[-2:], [planted, "x"])
        self.assertIn(fence.FENCED_ENV, argv)


class RootScript(_Served):
    def test_root_owned_script_runs_fenced(self):
        """Security review round 2 N1: a root-owned `#!/usr/bin/env node` harness (sudo npm i -g) unfenced would take `node`
        from the owner's PATH (auxiliary_environment / clean_env) — a planted one. Scripts run fenced."""
        script = self.home / "lib" / "cli.js"
        script.parent.mkdir(parents=True)
        script.write_text("#!/usr/bin/env node\n")
        script.chmod(0o755)
        self.plant("node")
        fence.harden_path()
        with mock.patch.object(fence, "trusted", lambda p: True):      # as if root owned it
            self.assertFalse(fence.unfenced_ok(str(script)))
            self.assertTrue(fence.unfenced_ok(os.path.realpath("/bin/sh")))
            with tempfile.TemporaryDirectory(dir=self.home) as d:
                try:
                    native.run([str(script)], "hi", {**os.environ, "PATH": f"{self.cargo}:/usr/bin:/bin"}, d, timeout=20)
                except Exception:  # noqa: BLE001
                    pass
        self.assertEqual(self.unfenced_runs(), [])

    def test_isolation_switched_off_by_the_owner(self):
        """`agentj agent <kind> --unfenced`: the Agent already runs unfenced, so its harness probes do too (no fence needed)."""
        planted = str(self.cargo / "claude")
        self.plant("claude")
        st = State()
        st.config_path.write_text(json.dumps({"agent": {"kind": "claude", "dir": str(self.home), "fence": False}}))
        from _isolation_fixture import isolation_on
        from agentj import isolation
        isolation_on(st, False)        # 0311: the committed choice record the migration leaves for such a host
        self.addCleanup(isolation.choice_path(st).unlink, missing_ok=True)
        fence.harden_path()
        self.assertEqual(fence.unfenced([planted, "x"]), [os.path.realpath(planted), "x"])


class OwnerTree(_Served):
    def test_owner_tree_registered_at_boot_is_not_trusted(self):
        """Security review round 1 F1: the Agent creates a harness tree (here Claude Code's native layout and a mise codex),
        serve restarts and registers it as read-only — still never run unfenced. A real install is still listed (fenced probe)."""
        for real, name in ((self.home / ".local/share/claude/versions/2.1.300", "claude"),
                           (self.home / ".local/share/mise/installs/codex/9.9.9/bin/codex", "codex")):
            _script(real, f'echo "{name} fenced=${{AGENTJ_FENCED:-no}}" >> "{self.mark}"\necho "2.1.300 (Claude Code)"\n')
            link = self.home / ".local/bin" / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(real)
        os.environ["PATH"] = f"{self.home / '.local/bin'}:/usr/bin:/bin"
        fence.harden_path()
        self.assertTrue(peer_origin.register()["trees"])                   # what round 1 trusted
        rows = {r["name"]: r for r in cmdrun.command_harnesses(detect=True)}
        self.assertEqual(self.unfenced_runs(), [])
        if fence.problem(State(), self.tmp.name) is None:
            self.assertTrue(rows["claude"]["installed"])
            self.assertEqual(harness._one("claude")["version"], "2.1.300 (Claude Code)")


class CallSites(unittest.TestCase):
    """The audited unfenced call sites go through fence.unfenced (a new direct `[exe, …]` spawn of a harness fails here)."""
    DIRECT = {"harness.py": 1}   # version_of's Olares branch runs inside the sealed probe child (olares_probe.inside)
    SITES = {"harness.py": 1, "opencode_free.py": 2, "channel_free.py": 1, "fallback.py": 2, "bots/native.py": 1,
             "agent_kimi.py": 1, "auth_rescue.py": 6, "claude_live.py": 1, "codex_reset_credits.py": 1, "login_flow.py": 1}

    def test_sites(self):
        direct = re.compile(r"subprocess\.(?:run|Popen)\(\s*\[(?:exe|binary)\b")
        for f, n in self.SITES.items():
            src = (HOST / "agentj" / f).read_text()
            self.assertEqual(len(direct.findall(src)), self.DIRECT.get(f, 0), f)
            self.assertGreaterEqual(src.count("fence.unfenced("), n, f)


if __name__ == "__main__":
    unittest.main()
