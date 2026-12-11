"""R-0107 (chairman 12-11 12:55, Huawei Pad): Claude Code's `/auto-mode-setup` step with toggle rows and a Continue row
(hint `←/→ to change · Enter to continue · Esc to cancel`) reached the phone as the bare ↑ ↓ Enter Esc keypad, and the card
showed the screen WITHOUT the ❯ row: the generic reader took `❯ Also scan shell history  true` for an input prompt and
started the region under it. Enter ×3 changed nothing visible; only Esc ended it (host.log 12:54:27–12:55:38: one
`shared_menu_seen kind=screen`, five `shared_menu_key kind=screen`).

Now: such a menu is read as rows + the ❯ position; every row is a button (「切换：<row>（当前 <value>）」 = the host moves the ❯
there and sends →; 「继续（Continue）」 = moves there and sends Enter; 「取消（Esc）」). The phone sends only the option
number; the keys come from the host's own reading of the screen, re-read before each step. Three operations on the same
menu that bring no new screen (or only a screen already seen) put 「可能停在开关行，建议点「继续」或「取消」」 on the card.
Menus that are not this exact shape keep the four-key keypad.

SCREEN reconstructs the 12-11 screen: the three lines on the chairman's card verbatim, above them the same panel Claude
Code 2.1.336 really drew (test_0311_dialog_blocked.PANEL_RULE) with the newer values and hint. Rerun:
~/.cache/vr1210b/run-host-tests.sh <worktree> test_0311_r0107_toggle_menu
"""
import _hermetic  # noqa: F401
import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import shared_menu as menu

HINT = "←/→ to change · Enter to continue · Esc to cancel"
HEAD = ("❯ /auto-mode-setup\n\n" + "─" * 120 + "\n"
        "  Teach auto mode about your environment?\n\n"
        "  Claude Code reads this project, your recent Claude sessions, and optionally your shell history and other\n"
        "  repositories. Claude analyzes this data and customizes auto mode to make better decisions.\n\n")
TITLE = "Teach auto mode about your environment?"
IDLE = "some earlier reply text\n" + "─" * 40 + "\n❯ \n" + "─" * 40
CYCLE = {"true": "false", "false": "true", "Mixed": "Personal", "Personal": "Work", "Work": "Mixed"}


class Term:
    """The dialog as a terminal: ↑/↓ move the ❯, → changes the ❯ row's value, Enter on a value row flips it (what the
    chairman's three Enters most likely did, on the row the old card did not show), Enter on Continue / Esc close it.
    frozen: keys reach it but nothing changes (a stuck screen)."""
    def __init__(self, cur=1, frozen=False):
        self.rows = [["How you use Claude here", "Mixed"], ["Also scan shell history", "true"],
                     ["Also scan your other repos", "false"], ["Continue", None]]
        self.cur, self.frozen, self.closed, self.keys = cur, frozen, None, []

    def text(self):
        if self.closed: return IDLE
        out = HEAD
        for i, (label, value) in enumerate(self.rows):
            if value is None: out += "\n"
            out += ("  ❯ " if i == self.cur else "    ") + (f"{label:<28}{value}" if value else label) + "\n"
        return out + "\n  " + HINT + "\n"

    def press(self, k):
        if self.frozen or self.closed: return
        if k == "up": self.cur = max(0, self.cur - 1)
        elif k == "down": self.cur = min(len(self.rows) - 1, self.cur + 1)
        elif k == "esc": self.closed = "esc"
        elif k in ("right", "enter"):
            row = self.rows[self.cur]
            if row[1] is None:
                if k == "enter": self.closed = "continue"
            else: row[1] = CYCLE[row[1]]

    async def snapshot(self):
        return menu.detect(self.text()), "pane"

    async def screen_text(self):
        return self.text(), "pane"

    async def keys_(self, route, commands):
        self.keys.append(list(commands))
        for k in commands: self.press(k)
        return True

    def bind(self, d):
        return (patch.object(d, "snapshot", new=self.snapshot), patch.object(d, "screen_text", new=self.screen_text),
                patch.object(d, "_keys", new=self.keys_))


SCREEN = Term().text()
UNKNOWN = ("─" * 60 + "\nSome future picker\n[x] alpha   [ ] beta\nSpace to toggle · Esc to cancel\n")


def actor(lang="zh", picks=()):
    asked = []
    queue = list(picks)

    async def question(qs, **kw):
        asked.append(qs)
        return ("answer", [[queue.pop(0)]]) if queue else ("timeout", None)
    a = SimpleNamespace(host=SimpleNamespace(lang=lang, st=SimpleNamespace(log=Mock()), question=question,
                                             agent_notice=Mock(), turn_queued_note=Mock(), turn_wait_note=Mock()),
                        session={"sessionId": "fixture", "pid": 17}, native=None, master=None, kind="claude",
                        native_lock=asyncio.Lock(), state=SimpleNamespace(status="idle"), phone_turn=False,
                        phone_claim=False, phone_seen=False, done=asyncio.Event(), status="idle", halting=False)
    a.host.stopped = lambda: False
    return a, asked


async def cards(d, n):
    """n rounds of: poll → the card the desk offers → its (mocked) answer → the keys it sent."""
    for _ in range(n):
        d.retry_at = 0
        await d.poll()
        if d.task: await d.task


class Detect(unittest.TestCase):
    def test_the_old_card_hid_the_cursor_row(self):
        """The chairman's card showed exactly these three lines; the ❯ row above them is what the reader now keeps."""
        lines = [x.strip() for x in SCREEN.splitlines() if x.strip()]
        self.assertEqual(lines[-3:], ["Also scan your other repos  false", "Continue", HINT])
        info = menu.detect(SCREEN)
        self.assertEqual(info["kind"], "toggles")
        self.assertEqual(info["title"], TITLE)
        self.assertEqual([(r["l"], r["v"], r["cur"]) for r in info["rows"]],
                         [("How you use Claude here", "Mixed", False), ("Also scan shell history", "true", True),
                          ("Also scan your other repos", "false", False), ("Continue", None, False)])

    def test_rows_are_buttons_with_the_cursor_and_values(self):
        info = menu.detect(SCREEN)
        self.assertEqual(menu.options(info, "zh"), [("trow", 0), ("trow", 1), ("trow", 2), ("trow", 3), "esc"])
        zh = menu.questions(info, "zh")[0]
        self.assertEqual([o["l"] for o in zh["o"]],
                         ["切换：How you use Claude here", "❯ 切换：Also scan shell history",
                          "切换：Also scan your other repos", "继续（Continue）", "取消（Esc）"])
        self.assertEqual([o["d"] for o in zh["o"]],
                         ["当前 Mixed；主机把 ❯ 移到这一行再按 →", "当前 true；光标在这一行，主机直接按 →",
                          "当前 false；主机把 ❯ 移到这一行再按 →", "主机把 ❯ 移到这一行再按 Enter", "什么都不选，关掉这个菜单"])
        self.assertIn(TITLE, zh["q"])
        self.assertNotIn("\n", zh["h"], "one line: the existing h3 header, not the screen block")
        self.assertNotIn("可能停在开关行", zh["h"])
        en = menu.questions(info, "en")[0]
        self.assertEqual([o["l"] for o in en["o"]],
                         ["How you use Claude here", "❯ Also scan shell history", "Also scan your other repos", "Continue",
                          "Cancel (Esc)"])
        self.assertEqual(en["o"][2]["d"], "Now false. The host moves the ❯ here and presses →")
        for q in (zh, en):
            self.assertEqual(set(q), {"q", "h", "m", "o"})
            self.assertTrue(all(set(o) == {"l", "d"} for o in q["o"]))
            self.assertNotIn("试用", json.dumps(q, ensure_ascii=False)); self.assertNotIn("trial", json.dumps(q).lower())

    def test_unknown_menus_keep_the_four_keys(self):
        for text in (UNKNOWN,
                     SCREEN.replace(HINT, "←/→ to change · Space to pick · Esc to cancel"),      # another hint
                     SCREEN.replace("  ❯ Also scan shell history", "    Also scan shell history"),   # no ❯ row
                     SCREEN.replace("    Continue", "    Continue\n  extra line")):              # text under the rows
            info = menu.detect(text)
            self.assertEqual(info["kind"], "screen", text[-160:])
            self.assertEqual(menu.options(info, "zh"), ["up", "down", "enter", "esc"])
            self.assertEqual(len(menu.questions(info, "zh")[0]["o"]), 4)

    def test_fail_closed_like_the_panel(self):
        box = "Bash command\n  rm -rf build\nDo you want to proceed?\n❯ 1. Yes\n  2. No\nEsc to cancel · Tab to amend\n"
        for bad in (box + SCREEN, "Session paused\n" + SCREEN, "Press Esc to cancel the upload\n" + SCREEN,
                    SCREEN.replace("Continue", "Yes, allow all edits"),
                    SCREEN.replace("Also scan your other repos", "Use extra usage credits"),
                    SCREEN.replace("Teach auto mode", "Do you want to proceed with auto mode"),
                    SCREEN.replace("    Continue", "    1. Continue"),
                    SCREEN + "❯ \n",                                     # an input prompt under it: history
                    SCREEN.replace("─" * 120 + "\n", "")):              # no top border
            info = menu.detect(bad)
            self.assertFalse(info and info["kind"] == "toggles", bad[-200:])

    def test_text_is_owner_cleaned(self):
        info = menu.detect(SCREEN.replace("Also scan your other repos", "Also scan ‮your\x07 repos"))
        self.assertEqual(info["kind"], "toggles")
        q = json.dumps(menu.questions(info, "zh"), ensure_ascii=False)
        self.assertNotIn("‮", q); self.assertNotIn("\\u0007", q)
        self.assertIn("Also scan your repos", q)


class Fixture(unittest.TestCase):
    def test_web_fixture_is_what_the_host_sends(self):
        """web/test/fixtures/r0107-cards.json (rendered by web/test/r0107_menu_card.mjs for the shots) = these cards;
        `before` is main's keypad card for the same screen: the chairman's three lines, without the ❯ row."""
        from pathlib import Path
        cards = json.loads((Path(__file__).resolve().parents[2] / "web/test/fixtures/r0107-cards.json").read_text())
        term = Term(); term.press("down"); term.press("right")
        for lang in ("zh", "en"):
            info, keypad = menu.detect(SCREEN), menu.detect(UNKNOWN)
            self.assertEqual(cards["after"][lang], menu.questions(info, lang))
            self.assertEqual(cards["toggled"][lang], menu.questions(menu.detect(term.text()), lang))
            self.assertEqual(cards["stuck"][lang], menu.stuck_card(menu.questions(info, lang), info, lang))
            self.assertEqual(cards["keypad_stuck"][lang], menu.stuck_card(menu.questions(keypad, lang), keypad, lang))
            self.assertEqual(cards["before"][lang][0]["h"],
                             "Also scan your other repos  false\nContinue\n" + HINT + "\n")
            self.assertEqual(len(cards["before"][lang][0]["o"]), 4)


class Keys(unittest.IsolatedAsyncioTestCase):
    async def test_continue_once_sends_moves_then_enter_and_ends(self):
        a, asked = actor(picks=[4])
        d = menu.Desk(a); t = Term()
        p1, p2, p3 = t.bind(d)
        with p1, p2, p3:
            await cards(d, 1)
            self.assertEqual(t.keys, [["down", "down"], ["enter"]])
            self.assertEqual(t.closed, "continue")
            await cards(d, 1)
        self.assertIsNone(d.current)
        self.assertEqual(len(asked), 1)
        logged = [c.kwargs for c in a.host.st.log.call_args_list if c.args == ("shared_menu_key",)]
        self.assertEqual([(k["kind"], k["keys"]) for k in logged], [("toggles", "down,down,enter")])
        self.assertNotIn("scan", repr(a.host.st.log.call_args_list))

    async def test_toggle_sends_right_and_the_refreshed_card_shows_the_new_value(self):
        a, asked = actor(picks=[3])
        d = menu.Desk(a); t = Term()
        p1, p2, p3 = t.bind(d)
        with p1, p2, p3:
            await cards(d, 2)
        self.assertEqual(t.keys, [["down"], ["right"]])
        self.assertEqual(len(asked), 2, "the card is offered again with the screen as it is now")
        rows = [(o["l"], o["d"].split("；")[0]) for o in asked[1][0]["o"]]
        self.assertIn(("❯ 切换：Also scan your other repos", "当前 true"), rows)
        self.assertIn(("切换：Also scan shell history", "当前 true"), rows)

    async def test_cursor_that_does_not_land_gets_no_key(self):
        a, asked = actor(picks=[4])
        d = menu.Desk(a); t = Term()

        async def stuck_keys(route, commands):
            t.keys.append(list(commands)); return True          # the moves are "sent" but the ❯ never moves
        p1, p2, _ = t.bind(d)
        with p1, p2, patch.object(d, "_keys", new=stuck_keys):
            await cards(d, 1)
        self.assertEqual(t.keys, [["down", "down"]], "no Enter when the ❯ is not on Continue")

    async def test_three_unchanged_operations_show_the_hint(self):
        a, asked = actor(picks=[2, 2, 2])                        # 「切换」 on the ❯ row of a screen that does not change
        d = menu.Desk(a); t = Term(frozen=True)
        p1, p2, p3 = t.bind(d)
        with p1, p2, p3:
            await cards(d, 4)
        self.assertEqual(t.keys, [["right"]] * 3)
        heads = [qs[0]["h"] for qs in asked]
        self.assertEqual(["可能停在开关行" in h for h in heads], [False, False, False, True])
        self.assertIn("「继续」或「取消」", heads[3])
        self.assertNotIn("\n", heads[3])

    async def test_a_cycle_shows_the_hint_too(self):
        a, asked = actor(picks=[2, 2, 2, 2])                     # true → false → true → false: the same two screens
        d = menu.Desk(a); t = Term()
        p1, p2, p3 = t.bind(d)
        with p1, p2, p3:
            await cards(d, 5)
        self.assertEqual(["可能停在开关行" in qs[0]["h"] for qs in asked], [False, False, False, False, True])

    async def test_moving_on_is_not_stuck(self):
        a, asked = actor(lang="en", picks=[1, 3, 1, 3])            # four different screens
        d = menu.Desk(a); t = Term()
        p1, p2, p3 = t.bind(d)
        with p1, p2, p3:
            await cards(d, 5)
        self.assertFalse(any("toggle row" in qs[0]["h"] for qs in asked))

    async def test_the_keypad_screen_gets_the_hint_after_three_unchanged_keys(self):
        a, asked = actor(picks=[3, 3, 3])                        # Enter ×3 on an unknown menu that does not change
        d = menu.Desk(a)
        sent = []

        async def snap():
            return menu.detect(UNKNOWN), "pane"

        async def keys_(route, commands):
            sent.append(list(commands)); return True
        with patch.object(d, "snapshot", new=snap), patch.object(d, "_keys", new=keys_):
            await cards(d, 4)
        self.assertEqual(sent, [["enter"]] * 3)
        self.assertEqual([len(qs[0]["o"]) for qs in asked], [4, 4, 4, 4])
        self.assertEqual(["可能停在开关行" in qs[0]["q"] for qs in asked], [False, False, False, True])
        self.assertTrue(asked[3][0]["h"].startswith("Some future picker"), "the screen block is unchanged")

    async def test_the_phone_cannot_send_its_own_keys(self):
        a, _ = actor()
        d = menu.Desk(a); t = Term()
        p1, p2, p3 = t.bind(d)
        with p1, p2, p3:
            for key in ("right", "left", ("trow", 9), ("trow", -1), ("trow", "1"), ("row", 1), "\x1b[C"):
                self.assertFalse(await d.send("pane", key), key)
            self.assertFalse(await d.send("other-pane", ("trow", 3)))
        self.assertEqual(t.keys, [])
        sent = []

        async def keys_(route, commands):
            sent.append(commands); return True
        with patch.object(d, "snapshot", new=AsyncMock(return_value=(menu.detect(UNKNOWN), "pane"))), \
                patch.object(d, "_keys", new=keys_):
            self.assertFalse(await d.send("pane", ("trow", 0)), "a toggle option on a screen that is not that menu")
        self.assertEqual(sent, [])

    async def test_pty_bytes_for_the_new_key(self):
        a, _ = actor()
        d = menu.Desk(a)
        import os
        r, w = os.pipe()
        try:
            a.master = w
            with patch.object(d, "_native", return_value=True):
                self.assertTrue(await d._keys("pane", ["down", "right", "enter"]))
            self.assertEqual(os.read(r, 64), b"\x1b[B\x1b[C\r")
        finally:
            os.close(r); os.close(w)


class Signed(unittest.IsolatedAsyncioTestCase):
    async def test_continue_through_the_real_signed_question(self):
        """The same Host.question card and signature as every menu card: no new path."""
        from agentj import approvals, wire
        from test_l1 import Phone, _state, _host, _ready
        with tempfile.TemporaryDirectory() as root:
            st = _state(root); host = _host(st, []); phone = Phone(st)
            session = _ready(host, phone); session.p33 = True
            a, _ = actor(); a.host = host; host.agent = a
            d = menu.Desk(a); a.menu_desk = d
            t = Term()
            p1, p2, p3 = t.bind(d)
            with p1, p2, p3:
                await d.poll()
                for _ in range(50):
                    if host.questions: break
                    await asyncio.sleep(.005)
                q = next(iter(host.questions.values()))
                self.assertIn("继续（Continue）", json.dumps(q.qs, ensure_ascii=False))
                bad = {"t": "q_answer", "id": q.qid, "pick": [[4]]}
                host._q_answer(session, bad)                                   # unsigned: nothing
                self.assertFalse(q.fut.done())
                sig = wire.b64u(phone.sk.sign(approvals.question_message(host.channel, phone.did, q.qid, "answer", q.qs, [[4]])))
                host._q_answer(session, {**bad, "sig": sig})
                await d.task
            self.assertEqual(t.keys, [["down", "down"], ["enter"]])
            self.assertEqual(t.closed, "continue")
            row = [json.loads(x) for x in st.log_path.read_text().splitlines() if '"shared_menu_key"' in x][-1]
            self.assertEqual((row.get("kind"), row.get("keys")), ("toggles", "down,down,enter"))
            self.assertNotIn("scan", st.log_path.read_text())


if __name__ == "__main__":
    unittest.main()
