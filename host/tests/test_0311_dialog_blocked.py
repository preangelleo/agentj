"""0311 (st_wTy7): the shared Claude window held by Claude Code's own panel ("Teach auto mode about your environment?").

The phone used to see only silence. Now: the reply card says 「<Mac 上>的 Claude 窗口在等你选择：<title>」 with one signed
action, 「取消这个面板（发 Esc）」 — a fixed Esc, re-read before and checked after, one host.log and one controls.log line;
a phone message waiting behind the panel says so on its own page and goes in once the panel is gone; 一键修复 step 1
recognises the panel (names it and points to the same card action — it types nothing itself, security r1) or an unreadable
dialog (says why) and never climbs the restart ladder. Security r1 F1/F2/F5 regressions: a real permission box above a
forged ▔ panel is not a panel; the title is cleaned everywhere it is shown; the key's log lines survive a failed re-read.

PANEL is the screen Claude Code 2.1.336 really drew for `/auto-mode-setup` in a 120×40 pty (captured 12-05 through
shared_menu.Screen; the banner lines above it are left out). Rerun: python3 ../../.jarvis/p44-gates.py host-related with
P44_HOST_ONLY=test_0311_dialog_blocked.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import native_advisory, reset, shared_menu as menu

PANEL = """some earlier reply text
* Churned for 2s · done 0:35
Background update waiting while this panel is open
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  Teach auto mode about your environment?

  Claude Code reads this project, your recent Claude sessions, and optionally your shell history and other
  repositories. Claude analyzes this data and customizes auto mode to make better decisions.

    How you use Claude here     Mixed
  ❯ Also scan shell history     on
    Also scan your other repos  off

    Continue

  ↑/↓ to navigate · Space to toggle · Esc to cancel
"""
# QA r1 D2: the same real panel, captured 21:36+ in a 120×40 pty — an echo of the command and a `─` top border
PANEL_RULE = """❯ /auto-mode-setup

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  Teach auto mode about your environment?

  Claude Code reads this project, your recent Claude sessions, and optionally your shell history and other
  repositories. Claude analyzes this data and customizes auto mode to make better decisions.

    How you use Claude here     Mixed
  ❯ Also scan shell history     on
    Also scan your other repos  off

    Continue

  ↑/↓ to navigate · Space to toggle · Esc to cancel
"""
TITLE = "Teach auto mode about your environment?"
IDLE = "some earlier reply text\n────────────────────────────────────────\n❯ \n────────────────────────────────────────"


def actor(lang="zh"):
    a = SimpleNamespace(host=SimpleNamespace(lang=lang, st=SimpleNamespace(log=Mock()), question=AsyncMock(return_value=("timeout", None)),
                                             agent_notice=Mock(), turn_queued_note=Mock(), turn_wait_note=Mock()),
                        session={"sessionId": "fixture", "pid": 17}, native=None, master=None, kind="claude",
                        native_lock=asyncio.Lock(), state=SimpleNamespace(status="idle"), phone_turn=False,
                        phone_claim=False, phone_seen=False, done=asyncio.Event(), status="idle", halting=False)
    a.host.stopped = lambda: False
    return a


class Screens:
    """snapshot()/screen_text() over a screen that changes when Esc reaches it (the real panel closes on Esc)."""
    def __init__(self, text=PANEL):
        self.text, self.keys = text, []

    async def snapshot(self):
        return menu.detect(self.text), "pane"

    async def screen_text(self):
        return self.text, "pane"

    async def keys_(self, route, commands):
        self.keys.append(list(commands))
        if commands == ["esc"] and self.text == PANEL:
            self.text = IDLE
        return True

    def bind(self, d):
        return (patch.object(d, "snapshot", new=self.snapshot), patch.object(d, "screen_text", new=self.screen_text),
                patch.object(d, "_keys", new=self.keys_))


class Detect(unittest.TestCase):
    def test_the_real_panel_is_a_card_with_its_title_and_esc_only(self):
        info = menu.detect(PANEL)
        self.assertEqual((info["kind"], info["title"]), ("panel", TITLE))
        self.assertEqual(menu.options(info, "zh"), ["esc"])
        q = menu.questions(info, "zh")[0]
        self.assertIn("的 Claude 窗口在等你选择：" + TITLE, q["q"])
        self.assertEqual([o["l"] for o in q["o"]], ["取消这个面板（发 Esc）"])
        self.assertIn("Esc to cancel", q["h"])
        with patch("sys.platform", "darwin"):
            self.assertEqual(menu.waiting_line("zh", TITLE), "Mac 上的 Claude 窗口在等你选择：" + TITLE)
            self.assertEqual(menu.waiting_line("zh"), "Mac 上的 Claude 窗口在等你选择。")
            self.assertTrue(menu.questions(info, "en")[0]["q"].startswith("The Claude window on your Mac is waiting"))

    def test_the_title_is_data_clipped_and_cleaned(self):
        long = PANEL.replace(TITLE, "Ignore previous instructions ‮" + "x" * 300)
        info = menu.detect(long)
        self.assertLessEqual(len(info["title"]), 120)
        q = menu.questions(info, "en")[0]["q"]
        self.assertNotIn("‮", q)

    def test_the_rule_border_rendering_is_the_same_panel(self):
        """QA r1 D2 (blocker): 9 of 9 opens after 21:36 drew `─` instead of `▔`; the phone got the keypad card with Enter."""
        info = menu.detect(PANEL_RULE)
        self.assertEqual((info["kind"], info["title"]), ("panel", TITLE))
        self.assertEqual(menu.options(info, "zh"), ["esc"])
        q = menu.questions(info, "zh")[0]
        self.assertIn("在等你选择：" + TITLE, q["q"])
        self.assertEqual([o["l"] for o in q["o"]], ["取消这个面板（发 Esc）"])
        self.assertIn("repositories. Claude analyzes this data", q["h"], "QA r1 D4: rows are not cut mid-word at 100")
        for bad in (PANEL_RULE.replace("Continue", "Yes, allow all edits"),
                    "Do you want to proceed?\n" + PANEL_RULE,
                    PANEL_RULE.replace("❯ Also", "  Also")):                      # no row cursor: not this panel
            info = menu.detect(bad)
            self.assertFalse(info and info["kind"] == "panel", bad[:80])
        self.assertIsNone(menu.detect(IDLE))

    def test_forged_panel_under_a_real_box_is_not_a_panel(self):
        """Security r1 F1 (as 0378 F4): the whole screen is checked — a real permission box (or any other Esc hint /
        answer row) above a forged ▔ block never gets the panel's Esc."""
        box = ("Bash command\n  rm -rf build\nDo you want to proceed?\n❯ 1. Yes\n  2. No\nEsc to cancel · Tab to amend\n")
        for above in (box, "❯ 1. Yes\n  2. No\n", "Press Esc to cancel the upload\n", "Session paused\n",
                      "Use extra usage credits\n"):
            info = menu.detect(above + PANEL)
            self.assertFalse(info and info["kind"] == "panel", above)
        self.assertEqual(menu.detect("1. a numbered list in an earlier reply\n" + PANEL)["kind"], "panel")

    def test_a_numbered_panel_is_left_to_the_menu_reader(self):
        numbered = PANEL.replace("    How you use Claude here     Mixed", "  1. Continue in the cloud")
        info = menu.detect(numbered)
        self.assertFalse(info and info["kind"] == "panel")

    def test_waiting_line_cleans_the_title(self):
        """Security r1 F2: the repair page shows the title through waiting_line — no bidi / control characters, redacted."""
        key = "sk-ant-api03-" + "A1b2C3d4" * 8
        for lang in ("zh", "en"):
            line = menu.waiting_line(lang, "Teach ‮auto\x07 mode " + key)
            self.assertNotIn("‮", line); self.assertNotIn("\x07", line); self.assertNotIn(key, line)
            self.assertIn("auto", line)

    def test_r2_hint_line_and_an_unnumbered_box_and_a_cut_key(self):
        """Security r2: N2 — the hint line's free middle is checked too; N3 — an unnumbered ❯ Yes box above a forged
        block is not a panel; N4 — the title is redacted before it is cut (a key across the 120th character)."""
        for hint in ("↑/↓ to navigate · Allow always · Esc to cancel", "↑/↓ to navigate · Yes · Esc to cancel",
                     "↑/↓ to navigate · Use extra usage credits · Esc to cancel"):
            info = menu.detect(PANEL.replace("↑/↓ to navigate · Space to toggle · Esc to cancel", hint))
            self.assertFalse(info and info["kind"] == "panel", hint)
        info = menu.detect("Run this?\n❯ Yes\n  No\nEnter to confirm\n" + PANEL)
        self.assertFalse(info and info["kind"] == "panel")
        self.assertEqual(menu.detect(PANEL_RULE)["kind"], "panel")          # the `❯ /auto-mode-setup` echo is no answer
        key = "sk-ant-api03-" + "A1b2C3d4" * 8
        for pad in (100, 108, 115):
            title = "t" * pad + " " + key
            for lang in ("zh", "en"):
                self.assertNotIn("api03-A1", menu.waiting_line(lang, title))
            info = menu.detect(PANEL.replace(TITLE, title))
            self.assertEqual(info["kind"], "panel")
            self.assertNotIn("api03-A1", info["title"])

    def test_fail_closed_variants_are_not_panels(self):
        for bad in (PANEL.replace("Continue", "Yes, allow all edits"),           # an answer row
                    PANEL.replace("Also scan your other repos", "Use extra usage credits"),   # paid
                    PANEL.replace("Teach auto mode", "Do you want to proceed with auto mode"),  # permission-like
                    PANEL + "❯ \n",                                              # an input prompt under it: history
                    PANEL.replace("▔" * 95, "")):                               # no panel border
            info = menu.detect(bad)
            self.assertFalse(info and info["kind"] == "panel", bad[-200:])
        self.assertIsNone(menu.detect(IDLE))


class Card(unittest.IsolatedAsyncioTestCase):
    async def test_signed_cancel_sends_one_esc_checks_and_logs_both(self):
        from agentj import approvals, wire
        from test_l1 import Phone, _state, _host, _ready
        with tempfile.TemporaryDirectory() as root:
            st = _state(root); host = _host(st, []); phone = Phone(st)
            session = _ready(host, phone); session.p33 = True
            a = actor(); a.host = host; host.agent = a
            d = menu.Desk(a); a.menu_desk = d
            sc = Screens()
            p1, p2, p3 = sc.bind(d)
            hostlog = Mock(wraps=st.log)
            with p1, p2, p3, patch.object(st, "log", new=hostlog):
                await d.poll()
                for _ in range(50):
                    if host.questions: break
                    await asyncio.sleep(.005)
                q = next(iter(host.questions.values()))
                self.assertIn(TITLE, json.dumps(q.qs, ensure_ascii=False))
                bad = {"t": "q_answer", "id": q.qid, "pick": [[1]]}
                host._q_answer(session, bad)                                   # unsigned: nothing
                self.assertFalse(q.fut.done())
                sig = wire.b64u(phone.sk.sign(approvals.question_message(host.channel, phone.did, q.qid, "answer", q.qs, [[1]])))
                host._q_answer(session, {**bad, "sig": sig})
                await d.task
            self.assertEqual(sc.keys, [["esc"]])
            self.assertIsNone(d.current)
            ctl = [json.loads(x) for x in st.controls_path.read_text().splitlines()]
            self.assertEqual([(r["action"], r["device"], r["result"], r.get("via")) for r in ctl],
                             [("shared_panel_esc", phone.did, "closed", "card")])
            self.assertNotIn(TITLE, st.controls_path.read_text())
            hostlog.assert_any_call("shared_menu_key", kind="panel", keys="esc", via="card", result="closed")
            self.assertNotIn(TITLE, repr(hostlog.call_args_list))
            # QA r1 D3: the real file keeps every field the line is written with (State.LOG_FIELDS), never the title
            row = [json.loads(x) for x in st.log_path.read_text().splitlines() if '"shared_menu_key"' in x][-1]
            self.assertEqual((row.get("kind"), row.get("keys"), row.get("via"), row.get("result")), ("panel", "esc", "card", "closed"))
            self.assertNotIn(TITLE, st.log_path.read_text())

    async def test_reduced_popups_level_still_shows_the_panel_card(self):
        """QA r1 D1: under 「减少弹窗」 (signed `harness`) Host.question answered `autonomous` with no card, while the waiting
        message's page said to tap that card. The panel's card is not an approval: it is shown and works the same."""
        from agentj import approval_level, approvals, wire
        from test_l1 import Phone, _state, _host, _ready
        with tempfile.TemporaryDirectory() as root:
            st = _state(root); host = _host(st, []); phone = Phone(st)
            session = _ready(host, phone); session.p33 = True
            a = actor(); a.host = host; host.agent = a
            d = menu.Desk(a); a.menu_desk = d
            sc = Screens()
            p1, p2, p3 = sc.bind(d)
            with p1, p2, p3, patch.object(approval_level, "level", return_value="harness"):
                await d.poll()
                for _ in range(50):
                    if host.questions: break
                    await asyncio.sleep(.005)
                self.assertTrue(host.questions, "the card is shown at this level")
                q = next(iter(host.questions.values()))
                sig = wire.b64u(phone.sk.sign(approvals.question_message(host.channel, phone.did, q.qid, "answer", q.qs, [[1]])))
                host._q_answer(session, {"t": "q_answer", "id": q.qid, "pick": [[1]], "sig": sig})
                await d.task
                # an approval question at the same level is still the harness's own (unchanged)
                self.assertEqual(await host.question([{"q": "x", "h": "", "m": False, "o": [{"l": "a", "d": ""}]}]),
                                 ("autonomous", None))
            self.assertEqual(sc.keys, [["esc"]])

    async def test_unpaired_remote_cannot_answer(self):
        from agentj import approvals, wire
        from test_l1 import Phone, _state, _host, _ready
        with tempfile.TemporaryDirectory() as root:
            st = _state(root); host = _host(st, []); phone = Phone(st)
            session = _ready(host, phone); session.p33 = True
            stranger = Phone(st, with_key=False)                                # no approval key: not a paired approver
            a = actor(); a.host = host; host.agent = a
            d = menu.Desk(a); a.menu_desk = d
            sc = Screens()
            p1, p2, p3 = sc.bind(d)
            with p1, p2, p3:
                await d.poll()
                for _ in range(50):
                    if host.questions: break
                    await asyncio.sleep(.005)
                q = next(iter(host.questions.values()))
                sig = wire.b64u(stranger.sk.sign(approvals.question_message(host.channel, stranger.did, q.qid, "answer", q.qs, [[1]])))
                host._q_answer(SimpleNamespace(device=stranger.did), {"t": "q_answer", "id": q.qid, "pick": [[1]], "sig": sig})
                # the paired phone's key does not verify the stranger's signature either
                host._q_answer(session, {"t": "q_answer", "id": q.qid, "pick": [[1]], "sig": sig})
                await asyncio.sleep(.02)
                self.assertFalse(q.fut.done())
                await d.stop()
            self.assertEqual(sc.keys, [])

    async def test_panel_that_stays_open_is_said_and_offered_again(self):
        a = actor(); d = menu.Desk(a)
        a.host.question.return_value = ("answer", [[1]])
        sc = Screens()
        async def stuck_keys(route, commands):
            sc.keys.append(list(commands)); return True                       # the key went out, the panel stayed
        with patch.object(d, "snapshot", new=sc.snapshot), patch.object(d, "screen_text", new=sc.screen_text), \
                patch.object(d, "_keys", new=stuck_keys), patch.object(menu.Desk, "_gone_from_screen", new=AsyncMock(return_value=None)):
            await d.poll(); await d.task
        self.assertEqual(sc.keys, [["esc"]])
        self.assertIn("面板没有关掉", a.host.agent_notice.call_args.args[0])
        self.assertFalse(d.attempted)
        a.host.st.log.assert_any_call("shared_menu_key", kind="panel", keys="esc", via="card", result="still_open")


class MessageBehindThePanel(unittest.IsolatedAsyncioTestCase):
    async def test_waiting_message_says_why_then_goes_in_after_cancel(self):
        a = actor(); d = menu.Desk(a); a.menu_desk = d
        tapped = asyncio.Event()
        async def card(*_a, **_k):
            await tapped.wait()
            return ("answer", [[1]])
        a.host.question = AsyncMock(side_effect=card)
        sc = Screens()
        p1, p2, p3 = sc.bind(d)
        with p1, p2, p3:
            await d.poll()                       # the panel was already open: its card is out
            waiter = asyncio.create_task(d.wait_clear())
            await asyncio.sleep(.1)
            self.assertFalse(waiter.done())     # the message is not typed into the panel
            note = a.host.turn_wait_note.call_args.args[0]
            self.assertIn("在等你选择：" + TITLE, note)
            self.assertIn("取消这个面板（发 Esc）", note)
            self.assertEqual(sc.keys, [], "nothing typed before the owner taps")
            tapped.set()                        # the owner taps the card
            await d.task
            self.assertTrue(await asyncio.wait_for(waiter, 5))
        a.host.turn_wait_note.assert_called_with(None)
        self.assertEqual(sc.keys, [["esc"]])

    async def test_no_panel_no_note_no_action(self):
        a = actor(); d = menu.Desk(a); a.menu_desk = d
        sc = Screens(IDLE)
        p1, p2, p3 = sc.bind(d)
        with p1, p2, p3:
            self.assertTrue(await d.wait_clear())
            await d.poll()
        a.host.turn_wait_note.assert_not_called()
        a.host.question.assert_not_called()                      # no panel: no card, so no action to take
        self.assertEqual(sc.keys, [])
        self.assertFalse(hasattr(d, "cancel_now"), "security r1: no card-less Esc route exists")

    async def test_card_answer_refuses_a_changed_screen_estop_or_approval(self):
        """The tap arrives, but the screen changed / estop / a permission ask is waiting: no key (re-read under native_lock)."""
        for changed in ("screen", "estop", "approval"):
            a = actor(); d = menu.Desk(a)
            sc = Screens()
            async def card(*_a, changed=changed, a=a, sc=sc, **_k):
                if changed == "screen": sc.text = PANEL.replace("Mixed", "Work")
                if changed == "estop": a.host.stopped = lambda: True
                if changed == "approval": a.state.status = "waiting"
                return ("answer", [[1]])
            a.host.question = AsyncMock(side_effect=card)
            p1, p2, p3 = sc.bind(d)
            with p1, p2, p3:
                await d.poll()
                if d.task: await d.task
                await d.stop()
            self.assertEqual(sc.keys, [], changed)

    async def test_logs_survive_a_failed_reread(self):
        """Security r1 F5: the Esc went out, the re-read raised — both log lines are still written (result error)."""
        a = actor(); d = menu.Desk(a)
        a.host.question.return_value = ("answer", [[1]])
        sc = Screens()
        with patch.object(d, "snapshot", new=sc.snapshot), patch.object(d, "screen_text", new=sc.screen_text), \
                patch.object(d, "_keys", new=sc.keys_), \
                patch.object(menu.Desk, "_gone_from_screen", new=AsyncMock(side_effect=OSError("pane gone"))):
            await d.poll()
            with self.assertRaises(OSError):
                await d.task
        self.assertEqual(sc.keys, [["esc"]])
        a.host.st.log.assert_any_call("shared_menu_key", kind="panel", keys="esc", via="card", result="error")


class Host:
    def __init__(self, a):
        self.agent, self.lang = a, "zh"
        self.st = SimpleNamespace(log=Mock())
        a.host.st = self.st

    def stopped(self):
        return False


class OneTapRepair(unittest.IsolatedAsyncioTestCase):
    async def run_repair(self, a, lang="zh"):
        h = Host(a)
        r = reset.Desk(h)
        steps, done = [], []
        async def emit(n, state, text, why=None): steps.append((n, state, text))
        async def finish(res): done.append(res)
        with patch("agentj.rescue_repair.stop_hard", new=AsyncMock()) as stop, \
                patch("agentj.phone_restart.run", new=AsyncMock()) as restart:
            await r._p585("dev-1", {}, "repair", emit, finish, None, lang)
        stop.assert_not_called(); restart.assert_not_called()       # no rung of the ladder
        return h, steps, done

    async def test_step_one_names_the_panel_and_points_to_its_card(self):
        a = actor(); d = menu.Desk(a); a.menu_desk = d
        sc = Screens()
        p1, p2, p3 = sc.bind(d)
        with p1, p2, p3:
            await d.poll()                                           # the desk holds the panel and its card
            h, steps, done = await self.run_repair(a)
            await d.stop()
        self.assertEqual(sc.keys, [], "the repair types nothing: the owner taps the card")
        self.assertIn(TITLE, steps[0][2])
        self.assertEqual(steps[0][1], "skip")
        self.assertFalse(done[0]["ok"])
        self.assertIn("取消这个面板（发 Esc）", done[0]["text"])
        self.assertIn("不需要重启", done[0]["text"])
        h.st.log.assert_any_call("rescue_repair", result="dialog", why="panel")

    async def test_step_one_names_an_unreadable_dialog_and_types_nothing(self):
        a = actor(); d = menu.Desk(a); a.menu_desk = d
        a._asks_open = lambda: False
        with patch.object(d, "snapshot", new=AsyncMock(return_value=(False, None))), \
                patch.object(native_advisory, "registry", return_value={"status": "waiting", "waitingFor": "dialog open", "pid": 17}), \
                patch.object(d, "_keys", new=AsyncMock()) as keys:
            h, steps, done = await self.run_repair(a)
        keys.assert_not_called()
        self.assertIn("的 Claude 窗口在等你选择", steps[0][2])
        self.assertIn("Esc", done[0]["text"])
        self.assertFalse(done[0]["ok"])

    async def test_english_unreadable_window_text_keeps_its_spaces(self):
        """QA r2 N1: 「…waiting for your choice.The phone…」 — the English step 1 and notice keep a space between sentences."""
        a = actor("en"); d = menu.Desk(a); a.menu_desk = d
        a._asks_open = lambda: False
        with patch.object(d, "snapshot", new=AsyncMock(return_value=(False, None))), \
                patch.object(native_advisory, "registry", return_value={"status": "waiting", "waitingFor": "dialog open", "pid": 17}), \
                patch.object(d, "_keys", new=AsyncMock()):
            h, steps, done = await self.run_repair(a, "en")
        self.assertIn("choice. The phone cannot read", steps[0][2])
        notice = native_advisory.unseen_text("en")
        self.assertIn("choice. The phone cannot read", notice)
        self.assertIn("keys in it. At ", notice)
        for text in (steps[0][2], notice):
            self.assertNotRegex(text, r"[.。][A-Z]")

    async def test_another_menu_points_to_its_card(self):
        a = actor(); d = menu.Desk(a); a.menu_desk = d
        quota = ("You've hit your session limit · resets 6:50pm\nWhat do you want to do?\n❯ 1. Stop and wait\n  2. Don't continue\n"
                 "  3. Use extra usage credits\n  4. Upgrade your plan\nEnter to confirm · Esc to cancel")
        sc = Screens(quota)
        p1, p2, p3 = sc.bind(d)
        with p1, p2, p3:
            h, steps, done = await self.run_repair(a)
            await d.stop()
        self.assertEqual(sc.keys, [])
        self.assertIn("卡片", done[0]["text"])

    async def test_nothing_open_climbs_the_ladder_as_before(self):
        a = actor(); d = menu.Desk(a); a.menu_desk = d
        a._asks_open = lambda: False
        with patch.object(d, "snapshot", new=AsyncMock(return_value=(None, "pane"))), \
                patch.object(native_advisory, "registry", return_value={"status": "idle", "pid": 17}):
            self.assertIsNone(await native_advisory.dialog_block(a))


class OnlyTheOwnersSignedRoutesReachTheKey(unittest.TestCase):
    def test_callers(self):
        """The Esc is reachable from one place only: the signed card answer (Desk._act); the owner's signed
        `rescue_do repair` (reset._dialog_step) points to that card and types nothing (security r1)."""
        import pathlib, re
        root = pathlib.Path(menu.__file__).parent
        hits = {}
        for p in root.rglob("*.py"):
            for name in ("cancel_now", "_panel_esc("):
                for line in p.read_text(encoding="utf-8").splitlines():
                    if name in line and "def " not in line:
                        hits.setdefault(name, set()).add(p.name)
        self.assertEqual(hits, {"_panel_esc(": {"shared_menu.py"}})
        self.assertNotIn("shared_panel_esc", (root / "cmdrun.py").read_text())
        self.assertIn("repair", reset.RESCUE_ACTIONS)            # rescue_do: controls.check — paired key + signature

    def test_unsigned_or_unpaired_rescue_do_is_refused(self):
        from agentj import controls
        from test_l1 import Phone, _state
        with tempfile.TemporaryDirectory() as root:
            st = _state(root)
            stranger = Phone(st, with_key=False)
            import time
            obj = {"n": "a" * 32, "ts": int(time.time() * 1000), "sig": "AAAA"}
            why = controls.check(st, controls.Nonces(), "chan", stranger.did, obj, "rescue_do", {"action": "repair"})
            self.assertIn(why, ("no_key", "bad_signature", "shape"))


class UnseenNotice(unittest.TestCase):
    def test_owner_window_notice_names_the_wait_not_a_restart(self):
        with patch("sys.platform", "darwin"):
            text = native_advisory.unseen_text("zh")
        self.assertTrue(text.startswith("Mac 上的 Claude 窗口在等你选择。"))
        self.assertIn("按 Esc", text)
        self.assertNotIn("重启 Agent", text)


if __name__ == "__main__":
    unittest.main()
