"""Ticket st_wTy7 (2026-12-05, macOS 26.5 · 0.31.0 · shared Claude session in the owner's own terminal window).

One-tap repair ended in a dead end: 「重启 Agent」 said only 「AI 程序没能重新拉起」 (macOS cannot reopen a Claude Code the
owner started in a terminal), and 「换个新对话」 answered 「可以点「重启 Agent」」 — the button that had just failed. The
service log carried an AttributeError: a compaction Agent J did not start (desktop-typed or automatic) finished before any
desktop turn since the service start, and Host.desktop_cmd_done read a Host.desktop_turn nothing had set yet.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agentj import agent, main_identity, phone_restart, rescue_kit, rescue_repair, reset, service
from test_controls import sign
from test_l1 import Phone, _host, _ready, _state


class CompactBeforeAnyDesktopTurn(unittest.TestCase):
    def test_compact_done_on_a_fresh_host_does_not_raise(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        h = _host(_state(tmp.name), [])
        self.assertNotIn("desktop_turn", h.__dict__, "the state under test: no desktop turn since the service start")
        h.desktop_cmd_done("compact")           # 0.31.0: AttributeError ('Host' object has no attribute 'desktop_turn')
        self.assertIsNone(h.desktop_turn)


class OwnWindowOnMac(unittest.TestCase):
    """A shared Claude session the owner started in a terminal on macOS: no phone button can reopen or replace it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name); self.sent = []
        self.ph = Phone(self.st); self.h = _host(self.st, self.sent); self.s = _ready(self.h, self.ph); self.s.p33 = True
        self.actor = NS(kind="claude", cfg={"dir": self.tmp.name, "session_mode": "shared"}, status="idle",
                        session={"pid": 999999, "sessionId": "selected", "procStart": "42"}, native=None,
                        stop=mock.AsyncMock(), drop_conversation=mock.AsyncMock())
        self.h.agent = self.actor
        self.rs = iter(range(0xcd00, 0xce00))

    def press(self, action, platform="darwin", installed=True):
        self.sent.clear()
        async def go():
            with mock.patch.object(phone_restart, "sys", NS(platform=platform)), \
                    mock.patch.object(phone_restart, "end_selected", new_callable=mock.AsyncMock), \
                    mock.patch.object(phone_restart.agent, "make") as make, \
                    mock.patch.object(rescue_repair, "stop_hard", new_callable=mock.AsyncMock, return_value={"ok": True}), \
                    mock.patch.object(rescue_repair, "probe", new_callable=mock.AsyncMock,
                                      return_value={"ok": False, "why": "no_reply"}), \
                    mock.patch.object(service, "status", return_value={"installed": installed}), \
                    mock.patch.object(reset, "run_restart_serve", return_value={"ok": False, "why": "refused"}), \
                    mock.patch.object(reset.asyncio, "sleep", new_callable=mock.AsyncMock):
                r = "%016x" % next(self.rs)
                m = sign(self.ph, "rescue_do", {"action": action}, {"t": "rescue_do", "r": r, "action": action})
                await self.h._app(self.s, m)
                await self.h.reset_desk.task
                if platform == "darwin":
                    make.assert_not_called()
            return r
        r = asyncio.run(go())
        done = [m for _, m in self.sent if m.get("t") == "reset_done" and m.get("r") == r and not m.get("pending")][-1]
        steps = [m for _, m in self.sent if m.get("t") == "reset_step" and m.get("r") == r]
        return done, steps

    def assert_way_out(self, text, zh=True):
        for needle in (("`/exit`", "`claude --resume`", "`/login`", "「设置 → 安全 → 会话模式」", "「独立会话」", "「重启服务」") if zh else
                       ("`/exit`", "`claude --resume`", "`/login`", "Settings → Safety → Session mode → Separate", "Restart service")):
            self.assertIn(needle, text)
        for dead in ("可以点「重启 Agent」", "You can tap Restart Agent"):
            self.assertNotIn(dead, text, "never points back at the button that cannot work here")

    def test_one_tap_repair_ends_with_steps_the_owner_can_take(self):
        done, steps = self.press("repair")
        self.assertEqual((done["ok"], done["why"], done.get("report")), (False, "all_failed", True), done)
        self.assert_way_out(done["text"])
        self.assertNotIn("next", done)
        said = [s["text"] for s in steps]
        self.assertNotIn("AI 程序没能重新拉起。", said, "the program was never tried: it is the owner's own window")
        self.assertFalse([x for x in said if "可以点「重启 Agent」" in x], said)
        ended = {n: [(s["state"], s["text"]) for s in steps if s["step"] == n and s["state"] != "run"][-1] for n in (2, 4)}
        self.assertEqual(ended, {2: ("skip", reset.OWN_WINDOW[0]), 4: ("skip", reset.OWN_NEW[0])})
        self.assertEqual(said.count(reset.OWN_WINDOW[0]), 1, "the reason is said once")
        self.assertNotIn(reset.OWN_WINDOW[0], done["text"], "the result says what to do, not the reason again")
        self.actor.stop.assert_not_awaited()
        self.actor.drop_conversation.assert_not_awaited()

    def test_new_conversation_button_says_the_same_way_out_without_a_dead_next(self):
        done, steps = self.press("new_chat")
        self.assertEqual((done["ok"], done["why"]), (False, "shared"), done)
        self.assert_way_out(done["text"])
        self.assertNotIn("next", done)
        self.assertEqual([(s["state"], s["text"]) for s in steps if s["state"] != "run"], [("skip", reset.OWN_WINDOW[0])])
        self.assertNotIn(reset.OWN_WINDOW[0], done["text"], "the card does not show the same sentence twice")

    def test_nothing_is_cut_by_the_page(self):
        """rescue.js keeps the first 400 characters of every step line and result (str(v, n = 400))."""
        for lang in ("zh", "en"):
            self.h.lang = lang
            for action in ("repair", "new_chat"):
                done, steps = self.press(action)
                self.assert_way_out(done["text"], zh=lang == "zh")
                for text in [done["text"]] + [s["text"] for s in steps]:
                    self.assertLessEqual(len(text), 400, (lang, action, text))

    def test_no_restart_service_advice_where_the_phone_cannot_restart_it(self):
        done, _ = self.press("repair", installed=False)
        self.assertEqual(done["why"], "all_failed", done)
        self.assertIn("`claude --resume`", done["text"])
        self.assertNotIn("重启服务」", done["text"], "the same screen just said the service cannot be restarted from the phone")

    def test_linux_shared_window_still_offers_restart_agent(self):
        done, _ = self.press("new_chat", platform="linux")
        self.assertEqual((done["ok"], done["why"], done.get("next")), (False, "shared", "restart_session"), done)
        self.assertEqual(done["text"], reset.NEW_SHARED[0])

    def test_ordinary_all_failed_text_is_unchanged(self):
        self.actor.cfg["session_mode"], self.actor.status = "independent", "working"
        with mock.patch.object(phone_restart, "run", new_callable=mock.AsyncMock, return_value={"ok": False, "why": "failed"}):
            done, steps = self.press("repair", platform="linux")
        self.assertEqual(done["why"], "all_failed", done)
        self.assertTrue(done["text"].endswith(reset.ALL_FAIL[0]), done["text"])
        self.assertIn("AI 程序没能重新拉起。", [s["text"] for s in steps])


class StartRefusedSaysWhy(unittest.TestCase):
    """Ticket st_Rg9r (same Mac, after switching to a separate session): the host refused to start the AI before every
    turn (host.log agent_identity_fail × 13), the reason went out as a background notice, the owner's page read
    「（无文字回复）」, and the log's one fixed word could not tell the causes apart."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name); self.sent = []
        self.work = Path(self.tmp.name, "work"); self.work.mkdir()

    def block(self, root):
        return main_identity.launch_block({"dir": str(root)}, self.st)

    def test_each_cause_has_its_own_category(self):
        self.assertIsNone(self.block(self.work))
        self.assertEqual(self.block(Path.home()), "root_home")
        self.assertEqual(self.block(Path(self.tmp.name, "moved-away")), "root_missing")
        self.assertEqual(self.block("relative/folder"), "root_path")
        inside = Path(self.st.root, "x"); inside.mkdir()
        self.assertEqual(self.block(inside), "root_protected")
        real = Path.stat

        def stat(p, **kw):                       # macOS privacy: the background service may not even stat the folder
            if Path(p) == self.work.resolve():
                raise PermissionError(1, "Operation not permitted")
            return real(p, **kw)
        with mock.patch.object(Path, "stat", stat):
            self.assertEqual(self.block(self.work), "root_unreadable", "not 'missing': the folder is there")
        with mock.patch.object(main_identity, "HASHES", {"zh": "0" * 64, "en": "0" * 64}):
            self.assertEqual(self.block(self.work), "core")

    def test_the_owner_reads_the_cause_and_the_fix_on_the_page_of_that_message(self):
        h = _host(self.st, self.sent)
        h._fallback_used = False
        a = agent.ClaudeAgent(h, {"kind": "claude", "dir": str(Path(self.tmp.name, "moved-away"))})
        h.agent = a

        async def turn():
            tid = h.cur_turn = h.hist_add({"k": "phone", "text": "hi"})["id"]
            self.assertIsNone(a.launch_argv(["claude"]))
            return h.hist.get(tid)["reply"]["text"]
        said = asyncio.run(turn())
        self.assertIn("工作文件夹不存在", said)
        for step in ("mkdir -p ~/coding", "agentj agent claude --dir ~/coding", "agentj service restart"):
            self.assertIn(step, said)       # system_text.remote turns the agentj lines into copyable blocks
        self.assertNotIn("校验失败", said, "the old sentence named no cause and no step")
        self.assertTrue(h.cur_failed)
        self.assertTrue(h._fallback_used, "the host knows the cause: no model diagnosis, no switch-AI hint on top")
        row = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if "agent_identity_fail" in x][-1]
        self.assertEqual(row["why"], "root_missing")
        kept = json.loads(rescue_kit.hostlog_line(row))
        self.assertEqual((kept["ev"], kept["why"]), ("agent_identity_fail", "root_missing"), "the support report keeps it")
        self.assertNotIn(self.tmp.name, json.dumps(row), "a category, never the path")

    def test_every_notice_fits_the_page_and_names_no_path(self):
        for code in main_identity._BLOCK_WHY:
            for lang in ("zh", "en"):
                text = main_identity.block_notice(code, "codex", lang)
                self.assertLessEqual(len(text), 320, (code, lang, text))   # + the repair summary line ≤ 400 (rescue.js)
                if code != "core":
                    self.assertIn("`mkdir -p ~/coding`\n`agentj agent codex --dir ~/coding`\n`agentj service restart`", text)
                # QA r3 F1: run in the owner's own terminal the command applies at once — no card ever reaches the phone
                for wrong in ("手机上确认", "on your phone", "confirm"):
                    self.assertNotIn(wrong, text, (code, lang))

    def test_the_commands_name_the_default_folder_whatever_it_links_to(self):
        """QA r3b N1: a resolved path broke the commands when ~/coding was a link to a folder with a space, or a long one."""
        home = Path(self.tmp.name, "home"); far = Path(self.tmp.name, "My Disk", "a" * 40); far.mkdir(parents=True); home.mkdir()
        (home / "coding").symlink_to(far, target_is_directory=True)
        with mock.patch.dict("os.environ", {"HOME": str(home)}):
            for lang in ("zh", "en"):
                text = main_identity.block_notice("root_missing", "claude", lang)
                self.assertTrue(text.endswith("`mkdir -p ~/coding`\n`agentj agent claude --dir ~/coding`\n`agentj service restart`"), text)
                self.assertNotIn(self.tmp.name, text)

    def test_one_tap_repair_names_the_cause_instead_of_still_silent(self):
        ph = Phone(self.st); h = _host(self.st, self.sent); s = _ready(h, ph); s.p33 = True
        h.agent = NS(kind="claude", cfg={"dir": self.tmp.name, "session_mode": "independent"}, status="working",
                     session=None, native=None, stop=mock.AsyncMock(), drop_conversation=mock.AsyncMock(),
                     start_block="root_unreadable")
        for lang, needle in (("zh", "后台服务读不了工作文件夹"), ("en", "cannot read the work folder")):
            h.lang = lang
            self.sent.clear()

            async def go():
                with mock.patch.object(phone_restart, "run", new_callable=mock.AsyncMock, return_value={"ok": False, "why": "failed"}), \
                        mock.patch.object(rescue_repair, "stop_hard", new_callable=mock.AsyncMock, return_value={"ok": True}), \
                        mock.patch.object(rescue_repair, "probe", new_callable=mock.AsyncMock,
                                          return_value={"ok": False, "why": "no_reply"}), \
                        mock.patch.object(service, "status", return_value={"installed": True}), \
                        mock.patch.object(reset, "run_restart_serve", return_value={"ok": False, "why": "refused"}), \
                        mock.patch.object(reset.asyncio, "sleep", new_callable=mock.AsyncMock):
                    r = "%016x" % (0xab00 + len(lang) + (lang == "en"))
                    await h._app(s, sign(ph, "rescue_do", {"action": "repair"}, {"t": "rescue_do", "r": r, "action": "repair"}))
                    await h.reset_desk.task
                return r
            r = asyncio.run(go())
            done = [m for _, m in self.sent if m.get("t") == "reset_done" and m.get("r") == r and not m.get("pending")][-1]
            self.assertEqual((done["why"], done.get("report")), ("all_failed", True), done)
            self.assertIn(needle, done["text"])
            self.assertIn("`agentj agent claude --dir ~/coding`", done["text"])
            self.assertNotIn(reset.ALL_FAIL[0 if lang == "zh" else 1], done["text"])
            self.assertLessEqual(len(done["text"]), 400, (lang, len(done["text"]), done["text"]))


if __name__ == "__main__":
    unittest.main()
