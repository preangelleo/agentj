"""R-0081 security review r2 (评审纠正): the forward caller is the sender unit's running MainPID or its descendant inside
that unit's own cgroup (systemctl --user show, stubbed here, never the real one); a secret outside the default path cannot
register; the card and docs state the residual risk and when the fence starts hiding the secret."""
import _hermetic  # noqa: F401,I001
import os
import subprocess
import unittest
from pathlib import Path

from agentj import hook_service
from test_0315b_r0081_owner_channel import MAIN, SENDER, Base, cgroup, default_secret, group, unit_props

DOCS = Path(__file__).resolve().parents[2] / "site/content/docs/46-webhooks"


class MainPidChain(Base):
    async def test_cgroup_name_without_main_pid_ancestry_is_refused(self):
        self.assertTrue((await self.register())["ok"])
        await self.assert_owner_turn()                              # the X Bot's forward child of MainPID
        for name, ppid in (("injected_by_systemd_user", 1), ("parent_outside_the_unit", 7000)):
            with self.subTest(name=name):
                cgroup(self.proc, 7000, "other.service", ppid=1)
                cgroup(self.proc, self.peer, SENDER, ppid=ppid)     # right cgroup name, not under MainPID
                await self.assert_external()
        cgroup(self.proc, 6000, SENDER)                             # MainPID → 6000 → peer, all inside the unit
        cgroup(self.proc, self.peer, SENDER, ppid=6000)
        await self.assert_owner_turn()
        self.peer = MAIN                                            # MainPID itself
        await self.assert_owner_turn()

    async def test_unit_not_running_or_a_look_alike_cgroup_is_refused(self):
        self.assertTrue((await self.register())["ok"])
        await self.assert_owner_turn()
        for name, over in (("inactive", {"ActiveState": "inactive"}), ("activating", {"ActiveState": "activating"}),
                           ("not_loaded", {"LoadState": "not-found"}), ("no_main", {"MainPID": "0"}),
                           ("other_group", {"ControlGroup": group("other.service")}), ("unreadable", None)):
            with self.subTest(name=name):
                self.props = {} if over is None else unit_props(**over)
                await self.assert_external()
        self.props = unit_props()
        fake = group().replace("/app.slice/", "/app.slice/fake.slice/")  # a same-named directory made under the unit tree
        cgroup(self.proc, MAIN, SENDER, ppid=1, path=fake)
        cgroup(self.proc, self.peer, SENDER, path=fake)
        await self.assert_external()


class UnitShow(unittest.TestCase):
    def test_unit_show_asks_systemctl_user_show_only(self):
        show = getattr(hook_service, "_unit_show", None)
        self.assertIsNotNone(show, "the sender unit's MainPID / cgroup / state come from systemctl --user show")
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "MainPID=5100\nActiveState=active\nLoadState=loaded\nControlGroup=/x\n", "")
        props = show(SENDER, run=run)
        self.assertEqual(calls[0][:3], ["/usr/bin/systemctl", "--user", "show"])
        self.assertEqual(calls[0][-1], SENDER)
        self.assertEqual((props["MainPID"], props["ControlGroup"]), ("5100", "/x"))

        def fail(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 2)
        self.assertEqual(show(SENDER, run=fail), {})


class DefaultSecret(Base):
    async def test_secret_outside_the_default_path_cannot_register(self):
        p = Path(os.path.expanduser("~/.local/share/agentj-hooks")) / (self.h["id"] + ".secret")
        for name in ("missing", "other_value", "symlink"):
            with self.subTest(name=name):
                p.unlink(missing_ok=True)
                if name == "other_value":
                    p.write_text("not-the-current-secret\n")
                if name == "symlink":
                    target = p.with_name("elsewhere.secret")
                    target.write_text(self.key.decode() + "\n")
                    p.symlink_to(target)
                res = await self.register()
                self.assertFalse(res["ok"], res)
                self.assertEqual(res.get("why"), "owner_needs_default_secret")
        self.assertEqual(self.cards, [])
        p.unlink()
        default_secret(self.h, self.key)
        self.assertTrue((await self.register())["ok"])


class Wording(Base):
    async def test_card_and_docs_state_the_residual_risk_and_the_fence_timing(self):
        self.assertTrue((await self.register())["ok"])
        card = self.cards[0]
        for words in ("改动或重启这个服务", "共享模式", "can change or restart that service", "shared mode"):
            self.assertIn(words, card)
        zh, en = (DOCS / "zh.md").read_text(), (DOCS / "en.md").read_text()
        for doc, words in ((zh, ("改动或重启这个服务", "共享模式", "下一次 Agent 启动", "--secret-out")),
                           (en, ("can change or restart that service", "shared mode", "next time an Agent starts", "--secret-out"))):
            for w in words:
                self.assertIn(w, doc)


if __name__ == "__main__":
    unittest.main()
