"""0311 (0.31.1, chairman 12-04 23:2x): a phone /compact while the shared Claude session was busy, then 24 minutes stuck.

host.log 12-04: 22:30:40 /compact (M1 Safari) waited for the running turn, was typed at 22:31:31, a native Claude Code menu
took it (registry `waiting`), and its phone card was answered `autonomous` by 全放行 at 22:31:33 — nobody saw it. The menu
desk kept the menu as "known", so no stuck notice; every later owner message waited in `wait_clear()`; /stop said 「请在菜单
卡片里选择退出」 about a card that did not exist; 23:06 紧急修复 waited 90 s for a probe before restarting.

Regressions here (entirely local: fake HOME via _hermetic, a pty pair, fake registry rows, Mock hosts):
- busy /compact is queued with 「等这一轮做完就压缩」 and keeps waiting while the turn still works (no error);
- a native menu's card reaches the phone under 全放行 (native_menu); an unanswered outcome never latches;
- a control a native menu swallowed is typed once more after the owner answered the menu card;
- the stuck judgement (menu / idle_unconsumed / dialog) and its status field; the not-stuck cases stay not stuck;
- Stop text when stuck names 「恢复会话连接」; 一键修复 on a stuck session skips the futile probe, otherwise probes first.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agentj import approvals, native_advisory, reset, session_stuck, shared  # noqa: E402
from agentj.agent import Cmd  # noqa: E402
from test_p0378_compact_stall import MENU, PROMPT, Native, paint  # noqa: E402
from test_p551_confirm_levels import Base  # noqa: E402

QS = [{"q": "Select theme", "o": [{"l": "Dark"}, {"l": "Light"}], "m": False}]


# ------------------------------------------------------------------ 1. the menu card is never swallowed by 全放行
class FullAccessNativeMenu(Base):
    def test_native_menu_card_reaches_the_phone_under_full_access(self):
        self.harness()
        with mock.patch("agentj.serve.Q_TTL", 0.05):
            res = asyncio.run(self.host.question(QS, native_menu=True))
        self.assertNotEqual(res[0], "autonomous", "a native terminal menu is never answered by full access")
        self.assertEqual(res, ("timeout", None))
        row = [r for r in approvals.read_log(self.st) if r.get("kind") == "question"][-1]
        self.assertNotEqual(row.get("reason"), "level_harness", row)
        self.assertNotEqual(row.get("decision"), "autonomous", row)

    def test_an_agent_question_under_full_access_stays_autonomous(self):
        self.harness()
        with mock.patch("agentj.serve.Q_TTL", 0.05):
            self.assertEqual(asyncio.run(self.host.question(QS)), ("autonomous", None))


class DeskNeverLatches(Native):
    async def test_desk_asks_as_native_menu_and_retries_any_unhandled_outcome(self):
        for decision in ("autonomous", "stopped", "no_device", "timeout", "weird"):
            with self.subTest(decision=decision):
                self.host.question = AsyncMock(return_value=(decision, None))
                desk = self.a.menu_desk
                desk.current = desk.key = None
                desk.attempted, desk.retry_at, desk.task = False, 0, None
                self.show(MENU)
                await desk.poll()
                await asyncio.wait_for(desk.task, 2)
                self.assertTrue(self.host.question.await_args.kwargs.get("native_menu"), "asked as the terminal's menu")
                self.assertFalse(desk.attempted, decision + " must not latch the menu as handled")
                self.assertGreater(desk.retry_at, time.monotonic(), "offered again later")
                self.assertEqual(self.typed(), b"", "nothing typed without an answer")

    async def test_menu_seen_is_logged_without_its_text(self):
        self.host.question = AsyncMock(return_value=("timeout", None))
        self.show(MENU)
        await self.a.menu_desk.poll()
        (row,) = self.logs("shared_menu_seen")
        self.assertEqual(row["kind"], "menu")
        self.assertRegex(row["sha"], r"^[0-9a-f]{8}$")
        self.assertNotIn("theme", repr(row).lower())
        self.show(PROMPT)
        await self.a.menu_desk.poll()
        self.assertIsNone(self.a.menu_desk.current)
        self.assertEqual(self.a.menu_desk.closed_at, 0.0, "not answered by us: no second typing (security N2)")


# ------------------------------------------------------------------ 2. /compact while busy: queued, said, never an error
class BusyCompact(Native):
    def test_wait_line_is_the_chairmans_words(self):
        self.assertEqual(self.a._wait_detail("compact", "fg"), "等这一轮做完就压缩")
        self.assertEqual(self.a._wait_detail("clear", "fg"), "等这一轮做完就清空")
        self.host.lang = "en"
        self.assertEqual(self.a._wait_detail("compact", "fg"), "Compacting as soon as this turn is done")

    async def test_busy_compact_waits_for_the_turn_then_runs(self):
        gate = {"v": (False, "fg")}
        with patch.object(self.a, "_control_gate", side_effect=lambda reg: gate["v"]), \
                patch.object(self.a, "_handoff_prep", new=AsyncMock(return_value=True)):
            task = asyncio.create_task(self.a.command("compact", ""))
            await asyncio.sleep(.4)
            self.assertFalse(task.done())
            self.assertEqual(self.typed(), b"", "nothing typed into a busy turn")
            self.assertIn("等这一轮做完就压缩", [c.args[1] for c in self.host.cmd_waiting.call_args_list if len(c.args) > 1])
            gate["v"] = (True, "idle")
            got = b""
            for _ in range(100):
                got += self.typed()
                if got:
                    break
                await asyncio.sleep(.02)
            self.assertEqual(got, b"/compact\r")
            await self.a.hook_event({"hook_event_name": "PreCompact", "session_id": "11111111-1111-1111-1111-111111111111"})
            await self.a.hook_event({"hook_event_name": "PostCompact", "session_id": "11111111-1111-1111-1111-111111111111"})
            self.assertEqual((await asyncio.wait_for(task, 3)).kind, "ok")
        self.assertEqual(self.logs("shared_control_timeout"), [])

    async def test_a_long_turn_that_still_works_never_times_the_compact_out(self):
        with patch.object(self.a, "_control_gate", return_value=(False, "fg")), \
                patch.object(shared, "DESKTOP_IDLE_WAIT", .2), patch.object(shared, "ACTIVE_EXTEND_S", .1):
            self.a.main_seen_at = time.monotonic()           # hook traffic just now: the turn is working
            task = asyncio.create_task(self.a.command("compact", ""))
            await asyncio.sleep(.6)
            self.assertFalse(task.done(), "still queued behind a working turn")
            self.a.main_seen_at = time.monotonic() - shared.ACTIVE_TURN_S - 1   # silent since long: the old timeout
            res = await asyncio.wait_for(task, 3)
        self.assertEqual(res.kind, "error")
        self.assertEqual([r["cmd"] for r in self.logs("shared_control_timeout")], ["compact"])


# ------------------------------------------------------------------ 2b. a menu swallowed the typed control → typed again
class MenuSwallowedControl(Native):
    async def test_control_typed_again_after_the_owner_answered_the_menu(self):
        card = asyncio.get_running_loop().create_future()
        async def question(*a, **k):
            return await card
        self.host.question = AsyncMock(side_effect=question)
        with patch.object(self.a, "_control_gate", return_value=(True, "idle")), \
                patch.object(native_advisory, "CONTROL_ACCEPT_WAIT", .3), \
                patch.object(native_advisory, "CONTROL_SETTLE_S", .05):
            task = asyncio.create_task(self.a.command("compact", ""))
            got = b""
            for _ in range(100):
                got += self.typed()
                if got:
                    break
                await asyncio.sleep(.02)
            self.assertEqual(got, b"/compact\r")
            self.show(MENU)                                   # the keys landed in a native menu; its card is on the phone
            self.reg, self.waiting_for = "waiting", "dialog open"
            await asyncio.sleep(1.0)
            self.assertFalse(task.done(), "waits for the owner's menu card instead of failing after 30 s")
            self.assertEqual(self.logs("shared_control_unaccepted"), [])
            card.set_result(("cancel", None))                 # the owner answered the card: Esc
            esc = b""
            for _ in range(100):
                esc += self.typed()
                if esc:
                    break
                await asyncio.sleep(.02)
            self.assertEqual(esc, b"\x1b")
            self.show(PROMPT)
            self.reg, self.waiting_for = "idle", None
            again = b""
            for _ in range(200):
                again += self.typed()
                if again:
                    break
                await asyncio.sleep(.02)
            self.assertEqual(again, b"/compact\r", "typed once more after the menu left the screen")
            await self.a.hook_event({"hook_event_name": "PreCompact", "session_id": "11111111-1111-1111-1111-111111111111"})
            await self.a.hook_event({"hook_event_name": "PostCompact", "session_id": "11111111-1111-1111-1111-111111111111"})
            self.assertEqual((await asyncio.wait_for(task, 3)).kind, "ok")


# ------------------------------------------------------------------ 3. the stuck judgement
class Judge(Native):
    def setUp(self):
        super().setUp()
        self.a.cur_cmd = None
        self.host.status_changed = Mock()

    def pending_phone_turn(self):
        self.a.phone_turn = True
        self.a.input_seen.clear()

    def test_nothing_pending_is_never_stuck(self):
        self.a._reg_status, self.a._reg_since = "idle", time.monotonic() - 999
        self.a.main_seen_at = time.monotonic() - 999
        self.assertIsNone(session_stuck.judge(self.a))

    def test_idle_native_not_taking_owner_input_is_stuck_after_the_threshold(self):
        self.pending_phone_turn()
        now = time.monotonic()
        self.a._reg_status, self.a._reg_since = "idle", now - 999
        self.a.main_seen_at = now - 999
        self.assertIsNone(session_stuck.judge(self.a, now), "pending clock starts at first sight")
        self.assertEqual(session_stuck.judge(self.a, now + session_stuck.STUCK_IDLE_S), "idle_unconsumed")

    def test_working_native_waiting_card_or_estop_is_not_stuck(self):
        self.pending_phone_turn()
        now = time.monotonic()
        self.a._stuck_pending_since = now - 999
        self.a.main_seen_at = now - 999
        for reg in ("busy", "shell", None):
            with self.subTest(reg=reg):
                self.a._reg_status, self.a._reg_since = reg, now - 999
                self.assertIsNone(session_stuck.judge(self.a, now))
        self.a._reg_status = "idle"
        self.a.main_seen_at = now - 10                        # hook / transcript traffic 10 s ago: working
        self.assertIsNone(session_stuck.judge(self.a, now))
        self.a.main_seen_at = now - 999
        self.a.state.handle({"hook_event_name": "PermissionRequest", "tool_name": "Bash"})
        self.assertIsNone(session_stuck.judge(self.a, now), "an approval card is in front of the owner")
        self.a.state = SimpleNamespace(status="idle")
        self.host.stopped.return_value = True
        self.assertIsNone(session_stuck.judge(self.a, now), "全部停下 wins")

    def test_menu_without_a_live_card_is_stuck_with_one_it_is_not(self):
        self.pending_phone_turn()
        now = time.monotonic()
        self.a.menu_desk.current = {"kind": "menu"}
        self.a.menu_desk.task = None
        self.assertIsNone(session_stuck.judge(self.a, now))
        self.assertEqual(session_stuck.judge(self.a, now + session_stuck.STUCK_MENU_S), "menu")
        self.a.menu_desk.task = Mock(done=Mock(return_value=False))       # its card waits on the phone
        self.assertIsNone(session_stuck.judge(self.a, now + 999))

    def test_advisory_dialog_and_no_dequeue_episodes_count(self):
        self.pending_phone_turn()
        for why in ("dialog", "no_dequeue"):
            self.a._stuck_ep = (why, "sid", 123)
            self.assertEqual(session_stuck.judge(self.a), why)

    def test_owned_by_shared_claude_only(self):
        self.assertIsNone(session_stuck.judge(SimpleNamespace(kind="codex", cfg={"session_mode": "shared"})))
        self.a.cfg["session_mode"] = "own"
        self.pending_phone_turn()
        self.a._stuck_ep = ("dialog", "sid", 123)
        self.assertIsNone(session_stuck.judge(self.a))

    def test_tick_logs_flips_and_pushes_status_and_view(self):
        self.pending_phone_turn()
        self.a._stuck_ep = ("dialog", "sid", 123)
        session_stuck.tick(self.a)
        session_stuck.tick(self.a)
        self.assertEqual(self.logs("shared_session_stuck"), [{"why": "dialog", "result": "on"}])
        self.host.status_changed.assert_called_once()
        v = session_stuck.view(self.host)
        self.assertEqual(v["why"], "dialog")
        self.assertIsInstance(v["s"], int)
        del self.a._stuck_ep
        self.a.phone_turn = False
        session_stuck.tick(self.a)
        self.assertEqual(self.logs("shared_session_stuck")[-1], {"why": "dialog", "result": "off"})
        self.assertIsNone(session_stuck.view(self.host))

    async def test_observe_tracks_the_registry_and_ticks(self):
        seen = []
        with patch.object(session_stuck, "tick", side_effect=lambda a: seen.append(a._reg_status)), \
                patch.object(self.a, "attach", new=AsyncMock()), patch.object(self.a.menu_desk, "poll", new=AsyncMock()):
            self.reg = "waiting"
            task = asyncio.create_task(self.a.observe())
            await asyncio.sleep(.1)
            task.cancel()
            with __import__("contextlib").suppress(asyncio.CancelledError):
                await task
        self.assertTrue(seen and seen[0] == "waiting")
        self.assertIsNotNone(self.a._reg_since)


# ------------------------------------------------------------------ 4a. Stop on a stuck menu names the way out
class StopWhenStuck(Native):
    async def test_stop_at_a_cardless_menu_names_reconnect(self):
        said = []
        self.a.cannot_halt = said.append
        self.a.menu_desk.current = {"kind": "menu"}
        self.a.menu_desk.task = None
        self.assertFalse(await self.a.halt())
        self.assertIn("恢复会话连接", said[-1])
        self.a.menu_desk.task = Mock(done=Mock(return_value=False))       # its card is live: answer it there
        self.assertFalse(await self.a.halt())
        self.assertIn("菜单卡片", said[-1])


# ------------------------------------------------------------------ 4b. 一键修复 on a stuck session: no futile probe
class RepairLadder(unittest.IsolatedAsyncioTestCase):
    async def run_repair(self, stuck):
        h = Mock()
        h.stopped.return_value = False
        h.agent = None
        desk = reset.Desk(h)
        probes = []

        async def probe_ok(step, emit, lang):
            probes.append(step)
            return True
        emit, finish = AsyncMock(), AsyncMock()
        with patch.object(reset.rescue_repair, "stop_hard", new=AsyncMock(return_value={"ok": True})), \
                patch.object(session_stuck, "current", return_value=stuck), \
                patch.object(desk, "_probe_ok", side_effect=probe_ok), \
                patch.object(desk, "_repaired", new=AsyncMock(return_value=False)), \
                patch("agentj.phone_restart.run", new=AsyncMock(return_value={"ok": True})) as restart:
            await desk._p585("dev", "r1", "repair", emit, finish, Mock(), "zh")
        return probes, restart, h

    async def test_stuck_skips_the_probe_and_restarts_the_session(self):
        probes, restart, h = await self.run_repair("menu")
        self.assertEqual(probes, [2], "only the restarted session is probed")
        restart.assert_awaited_once()
        self.assertIn(mock.call("rescue_repair", action="skip_probe", why="menu"), h.st.log.call_args_list)

    async def test_not_stuck_probes_first_and_never_restarts_a_live_session(self):
        probes, restart, _ = await self.run_repair(None)
        self.assertEqual(probes, [1])
        restart.assert_not_awaited()


class Docs(unittest.TestCase):
    def test_log_fields_keep_the_diagnosis(self):
        from agentj.state import State
        self.assertLessEqual({"registry", "waiting_for", "menu", "why", "result", "kind", "sha"}, State.LOG_FIELDS)



# ------------------------------------------------------------------ review r1 (security N1/N2, QA 12-05): regressions
class ReviewR1Judge(Native):
    """QA r1: a message held by the owner's own inbound setting is not a stuck session; an open ask card is not stuck."""
    def setUp(self):
        super().setUp()
        self.a.cur_cmd = None
        now = time.monotonic()
        self.a._stuck_pending_since = now - 999
        self.a.main_seen_at = now - 999
        self.a._reg_status, self.a._reg_since = "idle", now - 999

    def test_policy_held_message_is_not_stuck(self):
        from agentj import claude_inbound
        self.a.held = [(5, "hello")]
        with patch.object(claude_inbound, "hold_reason", return_value="owner_off"):
            self.assertIsNone(session_stuck.judge(self.a))
        self.a._stuck_pending_since = time.monotonic() - 999       # the policy hold reset the pending clock
        with patch.object(claude_inbound, "hold_reason", return_value=None):
            self.assertEqual(session_stuck.judge(self.a), "idle_unconsumed", "accept in effect: a held message counts")

    def test_open_ask_card_is_not_stuck(self):
        self.a.phone_turn = True
        self.a.input_seen.clear()
        self.assertEqual(session_stuck.judge(self.a), "idle_unconsumed")
        with patch.object(self.a, "_asks_open", return_value=True):
            self.assertIsNone(session_stuck.judge(self.a))


class ReviewR1MenuClosed(Native):
    """security N2: only a menu the desk itself answered (its key sent) times `closed_at` — a menu that left the screen
    some other way (the control's own Enter picked a row) never earns the control a second typing."""
    async def test_menu_leaving_without_our_key_is_not_timed(self):
        self.host.question = AsyncMock(return_value=("timeout", None))
        self.show(MENU)
        await self.a.menu_desk.poll()
        await asyncio.wait_for(self.a.menu_desk.task, 2)
        self.show(PROMPT)
        await self.a.menu_desk.poll()
        self.assertIsNone(self.a.menu_desk.current)
        self.assertEqual(self.a.menu_desk.closed_at, 0.0)

    async def test_menu_the_owner_answered_is_timed(self):
        self.host.question = AsyncMock(return_value=("cancel", None))
        self.show(MENU)
        await self.a.menu_desk.poll()
        await asyncio.wait_for(self.a.menu_desk.task, 3)
        self.assertEqual(self.typed(), b"\x1b")
        self.show(PROMPT)
        await self.a.menu_desk.poll()
        self.assertGreater(self.a.menu_desk.closed_at, 0)


class ReviewR1SlashLine(Native):
    """QA r1: the busy line is judged before the command joins the queue — an idle session never says 「等这一轮做完」."""
    async def line_for(self, busy):
        from agentj import serve
        a = self.a
        a.cur_cmd = None
        if busy:
            a.state.handle({"hook_event_name": "UserPromptSubmit", "prompt": "x"})
        h = Mock()
        h.agent, h.lang = a, "zh"
        h.stopped.return_value = False
        h.workflow_cmd_waiting.return_value = False
        h.cmd_turn.return_value = 7
        s = Mock(state="ready", device="d1", cid="c1")
        await serve.Host.on_slash(h, s, "compact", "", False, False)
        return [c.args[1] if len(c.args) > 1 else None for c in h.cmd_waiting.call_args_list]

    async def test_idle_compact_does_not_claim_a_running_turn(self):
        self.assertEqual(await self.line_for(False), [None])

    async def test_busy_compact_says_it_waits_for_the_turn(self):
        self.assertEqual(await self.line_for(True), ["等这一轮做完就压缩"])


class ReviewR1RepairScope(unittest.IsolatedAsyncioTestCase):
    """security N1: a stuck session's repair (Stop / the card disc) restarts that session only. When the restarted session
    does not answer either, the ladder stops and offers 「重启服务」 as the owner's own next tap — never restarts the whole
    Agent J service or opens a new conversation unasked. A repair on a session not judged stuck climbs as before."""
    async def run_repair(self, stuck):
        h = Mock()
        h.stopped.return_value = False
        h.agent = None
        desk = reset.Desk(h)
        emit, finish = AsyncMock(), AsyncMock()
        with patch.object(reset.rescue_repair, "stop_hard", new=AsyncMock(return_value={"ok": True})), \
                patch.object(session_stuck, "current", return_value=stuck), \
                patch.object(desk, "_probe_ok", new=AsyncMock(return_value=False)), \
                patch.object(desk, "_restart", new=AsyncMock(return_value=True)) as serve_restart, \
                patch.object(desk, "_step4", new=AsyncMock(return_value=False)) as step4, \
                patch("agentj.phone_restart.run", new=AsyncMock(return_value={"ok": True})):
            await desk._p585("dev", "r1", "repair", emit, finish, Mock(), "zh")
        return serve_restart, step4, finish, h

    async def test_stuck_repair_stops_after_the_session_restart(self):
        serve_restart, step4, finish, h = await self.run_repair("idle_unconsumed")
        serve_restart.assert_not_awaited()
        step4.assert_not_awaited()
        res = finish.await_args.args[0]
        self.assertFalse(res["ok"])
        self.assertEqual((res["step"], res["next"]), (2, "restart"), "the service restart is the owner's next tap")
        self.assertIn(mock.call("rescue_repair", result="stuck_session_only", step=2), h.st.log.call_args_list)

    async def test_repair_not_stuck_still_climbs_to_the_service_restart(self):
        serve_restart, _, _, _ = await self.run_repair(None)
        serve_restart.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
