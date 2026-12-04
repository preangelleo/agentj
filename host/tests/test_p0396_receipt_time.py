"""0396 (QA-J 0.30.95): the Agent-switch receipt in the phone chat read 「12-03 10:53 ✓ DeepSeek Harness → OpenCode」 under a
message header saying 19:53 — the host (UTC) put its own wall clock into the text, the phone (Asia/Tokyo) shows its own.

- The phone's copy (switch_report.deliver: the receipt row, its later task update, the quick-switch card) carries no time
  prefix; everything after the prefix is the terminal text, character for character, whatever the host's time zone.
- The host's own terminal (`agentj agent switch --result`, a finished `agentj agent switch`) keeps the host-local time.
Run (in host/tests): TMPDIR=~/.cache/… ../.venv/bin/python -m unittest test_p0396_receipt_time
"""
import _hermetic  # noqa: F401,I001
import calendar
import contextlib
import io
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import diskq, history, provenance, serve, switch_harness as sw, switch_report
from agentj.browser_login import RequestPhone
from test_l1 import Phone, _host, _state
from test_p313_receipts import _Agent

AT = calendar.timegm((2026, 12, 3, 10, 53, 20))
ZONES = {"UTC": "12-03 10:53 ", "Asia/Tokyo": "12-03 19:53 "}
STAMP = re.compile(r"\d\d-\d\d \d\d:\d\d")
JOB = "c" * 16
RECEIPTS = [
    {"status": "ok", "target": "opencode", "from": "dsh"},
    {"status": "ok", "target": "opencode", "from": "dsh", "kept": "busy", "handoff": "skipped", "back": "not_logged_in"},
    {"status": "ok", "target": "codex", "from": "claude", "task_resume": "checkpoint", "manual_resumes": 2},
    {"status": "rolled_back", "target": "opencode", "from": "dsh", "reason": "timeout", "waited": 40, "start_secs": 12},
    {"status": "failed", "target": "codex", "from": "claude", "reason": "not_logged_in", "waited": 3},
    {"status": "probe_ok", "target": "codex", "from": "claude"},
    {"status": "switching", "target": "codex", "from": "claude"},
]


@contextlib.contextmanager
def zone(name):
    old = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        os.environ.pop("TZ", None) if old is None else os.environ.__setitem__("TZ", old)
        time.tzset()


class Text(unittest.TestCase):
    def test_phone_copy_is_the_terminal_text_without_the_host_clock(self):
        seen = {}
        for name, stamp in ZONES.items():
            with zone(name):
                for i, rec in enumerate(RECEIPTS):
                    for lang in ("zh", "en"):
                        rec = {**rec, "at": AT}
                        terminal, phone = sw._say_receipt(rec, lang), sw._say_receipt(rec, lang, False)
                        with self.subTest(zone=name, status=rec["status"], lang=lang):
                            self.assertTrue(terminal.startswith(stamp), terminal)       # host-local, as before
                            self.assertEqual(phone, terminal[len(stamp):])              # the rest: character for character
                            self.assertIsNone(STAMP.search(phone), phone)
                            self.assertEqual(seen.setdefault((i, lang), phone), phone)  # the same in every host zone
        self.assertIn("✓ DeepSeek Harness → OpenCode", seen[0, "zh"])
        self.assertTrue(seen[0, "en"].startswith("✓ DeepSeek Harness → OpenCode"))

    def test_texts_without_a_time_are_unchanged(self):
        for rec in (None, {"status": "switching", "detail": "lost", "target": "codex", "from": "claude", "at": AT}):
            for lang in ("zh", "en"):
                self.assertEqual(sw._say_receipt(rec, lang, False), sw._say_receipt(rec, lang))

    def test_terminal_commands_keep_the_host_local_time(self):
        rec = {"status": "ok", "target": "opencode", "from": "dsh", "at": AT, "job": JOB}
        for name, stamp in ZONES.items():
            with zone(name), patch.object(sw, "wait_result", lambda st, seconds=0: rec):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = sw.cli(SimpleNamespace(result=True, wait=0, json=False), None, "zh")
                self.assertEqual((code, out.getvalue()), (0, stamp + "✓ DeepSeek Harness → OpenCode\n"))
                done = {"ok": True, "complete": True, "scheduled": True, **rec}       # a finished `agentj agent switch`
                self.assertEqual(sw._say(done, "en"), stamp + "✓ DeepSeek Harness → OpenCode")


class Delivered(unittest.IsolatedAsyncioTestCase):
    """The three places switch_report.deliver publishes the receipt to the phone, on a real Host and history."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="p0396-", dir=os.environ.get("TMPDIR"))
        self.hosts = []
        self.addAsyncCleanup(self.cleanup, tmp)
        self.path = Path(tmp.name)
        self.work = self.path / "work"
        self.work.mkdir()
        self.st = _state(self.path)
        self.st.set_agent_config("claude", str(self.work), record_root=False)
        history.set_enabled(self.st, True)
        self.phone = Phone(self.st)
        patcher = patch.object(sw, "receipt_path", lambda name=sw.RECEIPT: self.path / name)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def cleanup(self, tmp):
        for host in self.hosts:
            if getattr(host, "_touching", None) is not None:
                await host._touching
        await diskq.aflush()
        tmp.cleanup()

    def boot(self, kind):
        frames = []
        host = _host(self.st, frames)
        self.hosts.append(host)
        host.agent = _Agent()
        host.agent.kind = kind
        host.agent.cfg = host.agent_cfg
        session = serve.Session(cid=1, state="ready", device=self.phone.did, pub=self.phone.pub, p33=True,
                                sign_pub=self.st.sign_key(self.phone.did), provenance=provenance.phone())
        host.sessions[1] = session
        session.login_phone = RequestPhone.from_session(host, session)
        return host, session

    async def switched(self, channel, lang, **extra):
        """Bound to the asking page (as at admission), then the worker's final receipt under the new harness."""
        host, session = self.boot("claude")
        src = ({"k": "phone", "dev": self.phone.did, "text": "Switch to Codex."} if channel == "phone" else
               {"k": "cmd", "dev": self.phone.did, "text": "/switch-harness codex", "name": "phone"})
        page = host.hist_add(src, "", "done" if channel == "phone" else "open")
        switch_report.bind(self.st, JOB, SimpleNamespace(epoch=host.hist.epoch, device=self.phone.did, signing_key=session.sign_pub,
                                                         source={"channel": channel, "message_id": page["id"]}))
        self.assertTrue(await diskq.aflush())
        self.st.set_agent_config("codex", str(self.work), record_root=False)
        host, session = self.boot("codex")
        host.lang = lang
        sw.write_receipt(self.st, {"job": JOB, "status": "ok", "target": "codex", "from": "claude", **extra})
        return host, page

    def terminal(self, lang):
        text = sw._say_receipt(sw._client_receipt(self.st), lang)       # what `agentj agent switch --result` prints
        self.assertRegex(text, r"^\d\d-\d\d \d\d:\d\d [✓✗] ")
        return text[12:]

    async def test_receipt_row_and_its_task_update(self):
        for name in ZONES:
            for lang in ("zh", "en"):
                with self.subTest(zone=name, lang=lang), zone(name):
                    host, _ = await self.switched("phone", lang, task_resume="checkpoint", manual_resumes=0)
                    self.assertEqual(switch_report.deliver(host, JOB), {"ok": True})            # hist_add: the new row
                    row, = [p for p in host.hist.turns.values() if p["src"].get("switch_job") == JOB]
                    first = row["reply"]["text"]
                    self.assertEqual(first, self.terminal(lang))
                    self.assertTrue(first.startswith("✓ Claude Code → Codex"), first)
                    self.assertIsNone(STAMP.search(first), first)
                    with patch.object(switch_report, "_task_status", lambda *a: {"task_resume": "resumed", "manual_resumes": 1}):
                        self.assertEqual(switch_report.deliver(host, JOB), {"ok": True})        # hist_update: the same row
                        again = host.hist.get(row["id"])["reply"]["text"]
                        self.assertEqual(again, self.terminal(lang))
                    self.assertNotEqual(again, first)
                    self.assertTrue(again.startswith("✓ Claude Code → Codex"), again)
                    self.assertIsNone(STAMP.search(again), again)

    async def test_quick_switch_card(self):
        for name in ZONES:
            for lang in ("zh", "en"):
                with self.subTest(zone=name, lang=lang), zone(name):
                    host, page = await self.switched("cmd", lang)
                    self.assertEqual(switch_report.deliver(host, JOB), {"ok": True})
                    card = host.hist.get(page["id"])
                    self.assertEqual((card["end"], card["card"]["cmd"], card["card"]["kind"]), ("done", "switch-harness", "ok"))
                    text = card["reply"]["text"]
                    self.assertTrue(text.startswith(self.terminal(lang)), text)                  # cmd_card may add its done line
                    self.assertTrue(text.startswith("✓ Claude Code → Codex"), text)
                    self.assertIsNone(STAMP.search(text), text)


if __name__ == "__main__":
    unittest.main()
