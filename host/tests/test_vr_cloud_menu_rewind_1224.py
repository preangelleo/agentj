"""vr-cloud-menu-rewind-1224: the /rewind list, /config and the menus beside them, as Claude Code 2.1.354 and 2.1.357 draw them.

fixtures/claude_menus_1224/<version>-<columns>.txt: screens of the official builds on a 40-row pty, captured 2026-12-23 with a
scratch HOME, a dummy API key and a local stand-in for the API (no login, no real conversation). `@@@ name` starts a screen;
`c-…` = the classic renderer (`/tui classic`), whose dialogs have a ─ border. Claude Code's own menus have no Chinese
version (`language: chinese` was set for the c- screens), so both languages are checked on the phone card."""
import _hermetic  # noqa: F401
import asyncio
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import shared_dialog, shared_menu as menu
import test_shared_read_dialog as read

DIR = Path(__file__).parent / "fixtures" / "claude_menus_1224"
SIZES = [(v, c) for v in ("2.1.354", "2.1.357") for c in (40, 80, 120)]


def load(version, cols):
    parts = re.split(r"^@@@ (\S+)\n", (DIR / f"{version}-{cols}.txt").read_text(encoding="utf-8"), flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


SHOTS = {size: load(*size) for size in SIZES}
WIDE = SHOTS["2.1.357", 120]
RULE = "─" * 120


def frame(name):
    """The dialog of a real screen alone, from its top border on."""
    lines = WIDE[name].splitlines()
    return "\n".join(lines[max(i for i, x in enumerate(lines) if re.fullmatch("▔{6,}|─{6,}", x)):])


def typed(text):
    """The real idle screen with `text` in its input box, as Claude Code indents it."""
    head, box, status = WIDE["idle"].rpartition("❯")
    return head + "❯ " + "\n".join(text.splitlines()[:1] + ["  " + x for x in text.splitlines()[1:]]) + status


class Screens(unittest.TestCase):
    at = None                          # the screen under test, named in every failure

    def _formatMessage(self, msg, standardMsg):
        return super()._formatMessage(msg, f"{self.at}: {standardMsg}")

    def each(self, *names):
        for size, shots in SHOTS.items():
            for name in names:
                self.at = (size, name)
                yield size, menu.detect(shots[name])

    def test_rewind_with_history(self):
        for (_, cols), info in self.each("rewind-history"):
            self.assertEqual((info["kind"], info["up"], info["down"]), ("rewind", 0, 0))
            self.assertEqual([r["l"] for r in info["rows"]][::2], ["Say hello", "zz-write a file", "(current)"])
            self.assertTrue(info["rows"][1]["l"].startswith("把首页标题改短一点，再把按钮"))
            self.assertIn(info["rows"][3]["d"], ("No code changes", "Code changes unknown"))
            self.assertEqual([r["d"] for i, r in enumerate(info["rows"]) if i != 3],
                             ["No code changes", "No code changes", "hello.txt +1", ""])
            self.assertEqual([r["cur"] for r in info["rows"]], [False] * 4 + [True])
            self.assertEqual(menu.options(info, "zh"), [("pick", i) for i in range(5)] + ["esc"])

    def test_rewind_card_in_both_languages(self):
        for _, info in self.each("rewind-history"):
            zh, en = (menu.questions(info, lang)[0] for lang in ("zh", "en"))
            self.assertEqual((zh["q"], en["q"]), ("回退到哪一条之前？", "Rewind to before which message?"))
            self.assertEqual([zh["o"][i]["l"] for i in (0, 4, 5)], ["Say hello", "❯ （当前，不回退）", "取消（Esc）"])
            self.assertEqual([en["o"][i]["l"] for i in (0, 4, 5)], ["Say hello", "❯ (current, no rewind)", "Cancel (Esc)"])
            self.assertEqual((zh["o"][0]["d"], zh["o"][2]["d"], en["o"][0]["d"]), ("没有改代码", "hello.txt +1", "No code changes"))

    def test_rewind_moved_cursor_and_classic_renderer(self):
        for _, info in self.each("rewind-up2"):
            self.assertEqual([r["l"] for r in info["rows"] if r["cur"]], ["zz-write a file"])
        for _, info in self.each("c-rewind-history"):
            self.assertEqual([(r["l"], r["cur"]) for r in info["rows"]],
                             [("你好", False), ("zz-write a file", False), ("(current)", True)])

    def test_rewind_without_history(self):
        for _, info in self.each("rewind-empty", "c-rewind-empty"):
            self.assertEqual((info["kind"], info["rows"], menu.options(info, "zh")), ("rewind", [], ["esc"]))
            self.assertEqual([menu.questions(info, x)[0]["q"] for x in ("zh", "en")], ["还没有可以回退的记录", "Nothing to rewind to yet"])

    def test_long_history_offers_earlier_and_later(self):
        for _, info in self.each("rewind-long", "rewind-long-up4", "rewind-long-tip"):
            self.assertEqual(info["kind"], "rewind")
            q = menu.questions(info, "zh")[0]
            labels = [o["l"] for o in q["o"]]
            self.assertEqual(len(labels), len(set(labels)), "same words sent twice stay two rows")
            self.assertEqual(len(labels), len(menu.options(info, "zh")))
            self.assertLessEqual(len(labels), 16)
            self.assertEqual("↑ 更早的记录" in labels, info["up"] > 0)
            self.assertEqual("↓ 更晚的记录" in labels, info["down"] > 0)
            at = info["up"] + next(i for i, r in enumerate(info["rows"]) if r["cur"])
            for key in info["keys"]:
                if key[0] == "scroll":
                    self.assertTrue(0 <= at + key[1] < info["up"] + len(info["rows"]) + info["down"], "never past either end")

    def test_step_after_a_choice(self):
        for _, info in self.each("rewind-confirm-code", "c-rewind-confirm"):
            self.assertEqual((info["kind"], info["title"]), ("menu", "Rewind"))
            self.assertEqual([r["l"] for r in info["rows"]], ["Restore code and conversation", "Restore conversation", "Restore code",
                                                              "Summarize from here", "Summarize up to here", "Never mind"])
            self.assertIn("zz-write a file", info["sub"])
            self.assertIn("losing later changes by anyone", info["sub"])
            self.assertEqual(menu.row_keys(info, 2), (["down"], "enter"))
            zh, en = (menu.questions(info, lang)[0]["o"] for lang in ("zh", "en"))
            self.assertEqual((zh[1]["d"], zh[-1]["l"], en[1]["d"], en[-1]["l"]), ("只回退对话", "返回（Esc）", "", "Back (Esc)"))

    def test_config_is_a_settings_panel_with_esc_only(self):
        for (_, cols), info in self.each("config", "config-back", "config-bottom", "c-config", "status", "usage"):
            self.assertEqual((info["kind"], info["title"], menu.options(info, "zh")), ("panel", "Settings", ["esc"]))
            self.assertTrue(info["lines"][0].startswith("Settings  Status"))
        for name, zh, en in (("config", "返回（发 Esc）", "Back (send Esc)"), ("config-back", "取消这个面板（发 Esc）", "Cancel this panel (send Esc)")):
            for (_, cols), info in self.each(name):
                want = ["返回（发 Esc）", "Back (send Esc)"] if cols == 40 else [zh, en]      # its key hint is below the 40th row there
                self.assertEqual([menu.questions(info, x)[0]["o"][0]["l"] for x in ("zh", "en")], want)

    def test_the_other_menus(self):
        for _, info in self.each("permissions", "c-permissions"):
            self.assertEqual((info["kind"], info["title"]), ("panel", "Permissions"))
        for _, info in self.each("model", "c-model"):
            self.assertEqual((info["kind"], info["title"], len(info["rows"]), info["model"]), ("menu", "Select model", 5, True))
        for name, title in (("resume", "Resume session"), ("resume-list", "Resume session"), ("c-resume", "Resume session"),
                            ("effort", "Effort"), ("memory", "Memory"), ("hooks", "Hooks"), ("tasks", "Background")):
            for _, info in self.each(name):
                self.assertEqual((info["kind"], info["lines"][0]), ("screen", title))
                self.assertRegex(info["lines"][-1], "esc to (close|cancel)$")
        for _, info in self.each("resume-list"):
            self.assertIn("❯ ", "\n".join(info["lines"]), "the row Enter would choose is on the card")

    def test_permission_trust_paid_and_text_entry_stay_off_the_keypad(self):
        for _, info in self.each("trust", "permission-bash", "permission-write", "fast", "add-dir", "idle"):
            self.assertIsNone(info)

    def test_owner_typing_is_never_a_menu(self):
        """What was really typed into 2.1.354 / 2.1.357: `❯ (current)`, `esc to go back`, and both dialogs line by line."""
        for _, info in self.each("typed-current", "typed-goback", "typed-menu", "typed-config"):
            self.assertIsNone(info)
        for text in ("❯ (current)", "esc to go back", "Rewind\n❯ (current)", "↑/↓ to navigate · enter to continue · esc to cancel",
                     frame("rewind-history"), frame("config"), frame("c-rewind-history"), frame("rewind-confirm-code"),
                     frame("resume-list"), "hi\n" + RULE + "\nSettings  Status   Config\n❯ x\nesc to go back"):
            self.assertIsNone(menu.detect(typed(text)), text[:60])
            self.assertIsNone(menu.detect(typed(text).rsplit("\n", 2)[0].rstrip()), "no status line under the box")

    def test_a_dialog_above_the_border_fails_closed(self):
        for name in ("rewind-history", "rewind-empty", "rewind-confirm-code", "config", "permissions"):
            for above in ("Do you want to proceed?\n❯ 1. Yes\n  2. No", "❯ No, exit\n  Yes, go on\n enter to confirm · esc to cancel",
                          "Session paused", "❯ 1. Allow\n  2. Deny"):
                got = menu.detect(above + "\n" + frame(name))
                self.assertNotIn((got or {}).get("kind"), ("panel", "menu"))
                self.assertNotIn("rows", got or {})
            self.assertIsNotNone(menu.detect("an earlier answer\n" + frame(name)))

    def test_unsure_rewind_lists_offer_no_rows(self):
        real = frame("rewind-history")
        for bad in (real.replace("❯ (current)", "  (current)"), real.replace("  Say hello", "❯ Say hello"),
                    real.replace("point before…", "point after…"), real.replace("    hello.txt +1\n", ""),
                    real.replace("  ❯ (current)\n", ""), real.replace("    zz-bash\n", "zz-bash\n"), real + "\n❯ "):
            self.assertNotEqual(bad, real)
            self.assertNotIn("rows", menu.detect(bad) or {})

    def test_owner_words_in_rows_are_only_words(self):
        for words in ("Do you want to go on?", "Yes, go on", "No", "1. Yes", "❯ (current)", "esc to go back", "Rewind"):
            info = menu.detect(frame("rewind-history").replace("Say hello", words))
            self.assertEqual((info["rows"][0]["l"], info["rows"][0]["cur"], len(info["rows"])), (words, False, 5))
        key = "sk-ant-api03-" + "A1b2C3d4" * 6
        self.assertNotIn(key, str(menu.questions(menu.detect(frame("rewind-history").replace("Say hello", key)), "zh")))

    def test_bash_confirmation_belongs_to_its_own_call(self):
        call = {"command": "touch made-by-test.txt", "description": "Create an empty file"}
        for size, shots in SHOTS.items():
            info = shared_dialog.parse(shots["permission-bash"])
            self.assertTrue(shared_dialog.matches(info, "Bash", call, "/x"), size)
            for other in (dict(call, command="touch other.txt"), dict(call, description="Something else"), {"command": call["command"]}):
                self.assertFalse(shared_dialog.matches(info, "Bash", other, "/x"))


class Taps(unittest.IsolatedAsyncioTestCase):
    """The signed card on the /rewind list, on the owner's terminal: what one tap may press."""
    card, tap = read.Paired.card, read.Paired.tap

    async def asyncSetUp(self):
        await read.Paired.asyncSetUp(self)
        self.row["waitingFor"] = "dialog open"
        self.enterContext(patch.object(menu.asyncio, "sleep", new=self.nap))

    real_sleep = staticmethod(asyncio.sleep)

    async def nap(self, _seconds):
        await self.real_sleep(0.001)

    def keys(self):
        return [c.args[4:] for c in self.send.call_args_list]

    async def choose(self, screen, label, after=None):
        """Tap `label` on `screen`; the terminal shows `after` once a key arrived."""
        self.screen.return_value = screen
        def pressed(*_a):
            if after: self.screen.return_value = after
            return {}
        self.send.side_effect = pressed
        await self.desk.poll()
        q = await self.card(self.desk.task)
        self.send.assert_not_called()                                         # nothing is pressed for the owner
        self.tap(q, next(i for i, o in enumerate(q.qs[0]["o"], 1) if o["l"].strip() == label))
        await self.desk.task

    async def test_pick_moves_looks_then_enters(self):
        await self.choose(WIDE["rewind-history"], "zz-write a file", WIDE["rewind-up2"])
        self.assertEqual(self.keys(), [("up", "up"), ("enter",)])

    async def test_a_background_poll_while_the_cursor_moves_does_not_drop_the_enter(self):
        async def nap(_seconds):
            await self.desk.poll()                                            # the host polls on its own clock
        with patch.object(menu.asyncio, "sleep", new=nap):
            self.screen.return_value = WIDE["rewind-history"]
            await self.desk.poll()
            for _ in range(200):
                if self.h.questions: break
                await self.real_sleep(0.005)
            def pressed(*_a):
                self.screen.return_value = WIDE["rewind-up2"]
                return {}
            self.send.side_effect = pressed
            self.tap(next(iter(self.h.questions.values())), 3)
            await self.desk.task
        self.assertEqual(self.keys(), [("up", "up"), ("enter",)])

    async def test_pick_counts_through_a_scrolling_list(self):
        long, moved = WIDE["rewind-long"], WIDE["rewind-long-up4"]             # `step 8`, four above (current)
        await self.choose(long, "step 8", moved)
        self.assertEqual(self.keys(), [("up",) * 4, ("enter",)])

    async def test_no_enter_when_the_cursor_landed_elsewhere(self):
        for label, after in (("Say hello", WIDE["rewind-up2"]), ("zz-write a file", None), ("zz-write a file", WIDE["idle"]),
                             ("zz-write a file", WIDE["rewind-up2"].replace("❯ zz-write a file", "❯ zz-write another"))):
            with self.subTest(label=label, after=(after or "")[-60:]):
                self.row["statusUpdatedAt"] += 1
                self.send.reset_mock()
                self.desk.key = None; self.desk.retry_at = 0
                await self.choose(WIDE["rewind-history"], label, after)
                self.assertEqual(len(self.keys()), 1)
                self.assertNotIn("enter", self.keys()[0])

    async def test_no_enter_when_the_wait_changed_meanwhile(self):
        self.screen.return_value = WIDE["rewind-history"]
        def pressed(*_a):
            self.screen.return_value = WIDE["rewind-up2"]; self.row["statusUpdatedAt"] += 1
            return {}
        self.send.side_effect = pressed
        await self.desk.poll()
        self.tap(await self.card(self.desk.task), 3)
        await self.desk.task
        self.assertEqual(self.keys(), [("up", "up")])

    async def test_earlier_only_moves(self):
        await self.choose(WIDE["rewind-long"], "↑ Earlier" if self.h.lang == "en" else "↑ 更早的记录")
        self.assertEqual(self.keys(), [("up",) * 16])

    async def test_cancel_is_one_esc(self):
        for screen in ("rewind-history", "rewind-empty"):
            self.row["statusUpdatedAt"] += 1
            self.send.reset_mock()
            self.desk.key = None; self.desk.retry_at = 0
            await self.choose(WIDE[screen], "Cancel (Esc)" if self.h.lang == "en" else "取消（Esc）")
            self.assertEqual(self.keys(), [("esc",)])

    async def test_config_goes_back_one_level_per_tap(self):
        self.h.agent_notice = Mock()
        back, close = ("Back (send Esc)", "Cancel this panel (send Esc)") if self.h.lang == "en" else ("返回（发 Esc）", "取消这个面板（发 Esc）")
        await self.choose(WIDE["config"], back, WIDE["config-back"])
        self.assertEqual(self.keys(), [("esc",)])
        self.assertNotIn("面板没有关掉", str(self.h.agent_notice.call_args_list))
        self.assertNotIn("did not close", str(self.h.agent_notice.call_args_list))
        self.send.reset_mock(); self.desk.retry_at = 0
        await self.choose(WIDE["config-back"], close, WIDE["idle"])
        self.assertEqual(self.keys(), [("esc",)])
        self.assertIsNone(self.desk.current)

    async def test_forty_columns_never_say_the_panel_stayed_open(self):
        """vr-0334-integ1-1224: `esc to go back` is below the last row; the first Esc only leaves the search field."""
        self.h.agent_notice = Mock()
        narrow, back = SHOTS["2.1.357", 40], "Back (send Esc)" if self.h.lang == "en" else "返回（发 Esc）"
        for before, after in (("config", "config-back"), ("config-back", "idle")):
            self.send.reset_mock(); self.desk.retry_at = 0
            await self.choose(narrow[before], back, narrow[after])
            self.assertEqual(self.keys(), [("esc",)])
        self.h.agent_notice.assert_not_called()
        self.assertIsNone(self.desk.current)


if __name__ == "__main__":
    unittest.main()
