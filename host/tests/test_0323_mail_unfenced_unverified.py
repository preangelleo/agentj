"""st_8GQGfE0fJhOfQBtkYUFvGQ, second look (1216b): the customer's isolation was OFF by the time anyone asked, and nothing we
receive records it at 10:38Z. With isolation off the same symptom appears when the host cannot tie the request to the
owner's own turn (background-done / system / compaction turns): `agentj mail setup` used to answer 「主人没在手机上确认」
although no card was ever sent, and the `incomplete` hint then blamed isolation. Journey: real Host, real control socket,
real Host.ask, real unfenced CLI subprocess; synthetic config only."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _testtmp import TEST_TMP


class UnfencedUnverified(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t = tempfile.TemporaryDirectory(prefix="j0323u-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.env = {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / ".config"),
                    "AGENTJ_STATE_DIR": str(self.root / "s")}
        env = patch.dict(os.environ, self.env)
        env.start()
        self.addCleanup(env.stop)
        from agentj import mail, preferences
        from agentj.serve import Host
        from agentj.state import State
        self.mail = mail
        self.st = State()
        self.st.init()
        preferences.ensure()
        self.host = Host(self.st, read_stdin=False)
        self.host.mail = mail.Mail(self.host)          # blank: nothing saved yet, as on the customer's host
        self.host._approvers = lambda: ["dev"]
        self.server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))
        self.addAsyncCleanup(self._close)

    async def _close(self):
        self.server.close()
        await self.server.wait_closed()

    async def run_cli(self, *argv):
        clean = {k: v for k, v in os.environ.items() if k not in ("AGENTJ_FENCED", "AGENTJ_PERM_TOKEN", "AGENTJ_PERM_SOCK")}
        env = dict(clean, **self.env, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        p = await asyncio.create_subprocess_exec(sys.executable, "-c", "import sys; from agentj import cli; cli.main(sys.argv[1:])",
                                                 "mail", *argv, "--json", env=env,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), 30)
        return p.returncode, json.loads(out), err.decode()

    async def test_unverified_turn_says_no_card_and_never_blames_isolation(self):
        rc, res, err = await self.run_cli("setup", "--address", "demo@example.com")
        self.assertEqual(rc, 1, res)
        self.assertEqual(self.mail.read_config(self.st)["address"], "")
        self.assertEqual(res.get("why"), "unverified", res)
        for text in (res["detail"], err):
            self.assertIn("没发卡", text)
            self.assertIn("邮件通道", text)                      # the phone path the owner can always use
            self.assertNotIn("主人没在手机上确认", text)          # no card was shown: the owner refused nothing
            self.assertNotIn("隔离会话", text)                    # isolation is off here: not the cause
            self.assertIn("与隔离开关无关", text)                  # and the Agent must not send the owner to the switch
        rows = [json.loads(x) for x in self.st.log_path.read_text().splitlines()]
        done = [r for r in rows if r.get("ev") == "mail_card_done"]
        self.assertEqual([r.get("result") for r in done], ["unverified"])
        self.assertIn(done[0].get("isolation"), ("on", "off"))      # ③ the refusal line says which
        rc, res, err = await self.run_cli("password")
        self.assertEqual(rc, 1)
        self.assertEqual((res["result"], res["why"]), ("refused", "incomplete"))
        self.assertIn("邮件通道", res["detail"])
        self.assertNotIn("隔离", res["detail"] + err)               # isolation is off here: do not send the owner to the switch


    async def ctl_mail(self):
        r, w = await asyncio.open_unix_connection(str(self.st.sock_path))
        w.write((json.dumps({"cmd": "mail_cfg", "cfg": {"address": "demo@example.com"}}) + "\n").encode())
        await w.drain()
        out = json.loads(await r.readline())
        w.close()
        await w.wait_closed()
        return out

    async def test_tainted_owner_turn_reuses_fix1_renewal(self):
        """Jarvis 1216b: reuse fix1's application_ingress.tainted + _renew_own_claude, never a second copy."""
        from types import SimpleNamespace
        from agentj import application_ingress, provenance

        async def refuse(*_a, **_k):
            return {"behavior": "deny", "reason": "application_ingress_unverified"}
        proc = object()
        self.host.ask = refuse
        self.host.agent = SimpleNamespace(cur_send=SimpleNamespace(source={"kind": "phone"}), proc=proc)
        for tainted, owner, renewed in ((True, True, True), (True, False, False), (False, True, False)):
            with self.subTest(tainted=tainted, owner=owner), \
                    patch.object(application_ingress, "tainted", return_value=tainted), \
                    patch.object(provenance, "owner_intent", return_value=owner):
                self.host.__dict__.pop("_renew_own_claude", None)
                res = await self.ctl_mail()
                self.assertEqual(res.get("why"), "unverified", res)
                self.assertIs(self.host.__dict__.get("_renew_own_claude"), proc if renewed else None)


class IsolationIsTheOwnersChoice(unittest.TestCase):
    """1216b ②: the customer was told to turn isolation on, then off. Packaged guidance says the switch is the owner's
    choice, explains the trade-off once, and never makes toggling it a step to get something done."""
    SKILLS = Path(__file__).resolve().parents[1] / "agentj" / "skills"
    PUSH = re.compile(r"(?:have|ask|tell)\s+the\s+owner\s+(?:to\s+)?turn\s+(?:it|isolation)\s+(?:on|off)|"
                      r"(?:让|请)主人(?:把隔离)?(?:打开|开启|关掉|关闭)(?:隔离)", re.I)

    def test_no_skill_makes_toggling_a_step(self):
        hits = [(f.relative_to(self.SKILLS).as_posix(), m.group(0)) for f in sorted(self.SKILLS.glob("*/SKILL.md"))
                for m in self.PUSH.finditer(f.read_text(encoding="utf-8"))]
        self.assertEqual(hits, [])

    def test_config_skill_states_the_rule_in_both_languages(self):
        text = (self.SKILLS / "agentj-config" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("is the owner's choice", text)
        self.assertIn("Never advise turning it on or off to get a task done", text)
        self.assertIn("隔离开不开由主人决定", text)
        self.assertIn("不要为了办成某件事劝主人开或关隔离", text)
        self.assertIn("`unverified`", text)                     # the mail step names the non-isolation cause too
        self.assertIn("do not suggest toggling isolation", text)


class IsolationOnRefusals(unittest.TestCase):
    """1216b ③ (Jarvis): every refused card records the isolation state — on | off, nothing else — in host.log, and the
    automatic fault ticket (the only telemetry that reaches support) carries it too."""
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="j0323i-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        env = patch.dict(os.environ, {"HOME": t.name, "XDG_CONFIG_HOME": t.name + "/.config", "AGENTJ_STATE_DIR": t.name + "/s"})
        env.start()
        self.addCleanup(env.stop)
        from agentj.state import State
        self.st = State()
        self.st.init()

    def rows(self):
        return [json.loads(x) for x in self.st.log_path.read_text().splitlines()]

    def test_refusal_lines_carry_the_word_and_others_do_not(self):
        from agentj import isolation
        for on in (True, False):
            with patch.object(isolation, "selected", return_value=on):
                self.st.log("ask_done", tool="Bash", decision="deny", reason="denied")
                self.st.log("mail_password", result="refused", why="incomplete")
                self.st.log("mail_card_done", result="unverified")
                self.st.log("ask_done", tool="Bash", decision="allow", reason="device")
                self.st.log("mail_card_done", result="applied")
            rows = self.rows()[-5:]
            self.assertEqual([r.get("isolation") for r in rows], ["on" if on else "off"] * 3 + [None, None])

    def test_unreadable_choice_is_unknown_not_a_crash(self):
        from agentj import isolation
        with patch.object(isolation, "selected", side_effect=OSError):
            self.st.log("ask_done", tool="Bash", decision="deny", reason="denied")
        self.assertEqual(self.rows()[-1]["isolation"], "unknown")

    def test_fault_ticket_names_it(self):
        from agentj import isolation, support_incident
        for on, w in ((True, "on"), (False, "off")):
            with patch.object(isolation, "selected", return_value=on):
                body = support_incident.message(self.st, "config", "unexpected-result", None)
            self.assertIn("Isolation: " + w, body.splitlines())


if __name__ == "__main__":
    unittest.main()
