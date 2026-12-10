"""vr-cc2341-compat-1210: Claude Code 2.1.341 writes dialog key hints in lower case (`enter to confirm`, `esc to cancel`).

The screens below are what 2.1.339 and 2.1.341 really drew in a 120×40 tmux pane (isolated HOME, a dummy API key, captured
2026-12-10; only the bottom of the screen is kept). 2.1.341 changed nothing in them but the case of the key hints. The
case-sensitive `_PANEL_HINT` made the `/auto-mode-setup` panel a bare screen card on 2.1.341 (no title, no Esc action);
the model picker drawn under a `▔` top border lost its "Select model" title (and with it the session-only `s` key) on
both versions. Every older synthetic screen of P451 / P538 / 0311 must read the same with lower-case hints.
Rerun: python3 ../../.jarvis/p44-gates.py host-related with P44_HOST_ONLY=test_cc2341_lowercase_hints.
"""
import _hermetic  # noqa: F401
import re
import unittest

from agentj import shared_menu as menu
import test_0311_dialog_blocked as t0311
import test_p451_menu as t451
import test_p538_model_menu as t538

TOP = "▔" * 120
PANEL_339 = TOP + """
  Teach auto mode about your environment?

  Claude Code reads this project, your recent Claude sessions, and optionally your shell history and other
  repositories. Claude analyzes this data and customizes auto mode to make better decisions.

    How you use Claude here     Mixed
  ❯ Also scan shell history     on
    Also scan your other repos  off

    Continue

  ↑/↓ to navigate · Space to toggle · Esc to cancel
"""
PANEL_341 = PANEL_339.replace("Space to toggle · Esc to cancel", "space to toggle · esc to cancel")
MODEL_339 = """❯ /model
  ⎿  Kept model as Opus 5.5 (default)
""" + TOP + """
  Select model
  Your pick is the default for new sessions. For other models, use --model.

  ❯ 1. Default (recommended) ✔  Use the default model (currently Opus 5.5) · $4/$20 per Mtok
    2. Opus                     Opus 5.5 · Best for everyday, complex tasks · $4/$20 per Mtok
    3. Fable                    Fable 5.2 · Most capable for your hardest and longest-running tasks · $8/$40 per Mtok
    4. Sonnet                   Sonnet 5.5 · Efficient for routine tasks · $2/$10 per Mtok
    5. Haiku                    Haiku 5.5 · Fastest for quick answers · $0.10/$0.50 per Mtok ($0.50/$2.50 for prompts
                                over 100k)

  ◐ Medium effort (default) ←/→ to adjust

  ↑/↓ to navigate · s to use this session only · Enter to save · Esc to cancel
"""
MODEL_341 = MODEL_339.replace("Enter to save · Esc to cancel", "enter to save · esc to cancel")
TRUST_339 = "─" * 120 + """
 Accessing workspace:

 /work/project

 Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known open source
 project, or work from your team). If not, take a moment to review what's in this folder first.

 ❯ No, exit
   Yes, I trust this folder and its repository

 Enter to confirm · Esc to cancel
"""
TRUST_341 = TRUST_339.replace("Enter to confirm · Esc to cancel", "enter to confirm · esc to cancel")

_HINT = re.compile(r"\b(Enter|Esc|Escape|Space|Tab)(?= to )")


def lower_hints(text):
    """The 2.1.341 rendering of an older screen: only the key names of `<Key> to <action>` hints change case."""
    return _HINT.sub(lambda m: m[1].lower(), text)


def summary(info):
    return None if info is None else {k: info.get(k) for k in ("kind", "title", "keys", "cursor", "model", "names")}


class LowerCaseHints(unittest.TestCase):
    def test_real_panel_is_a_panel_on_both_versions(self):
        for screen in (PANEL_339, PANEL_341):
            info = menu.detect(screen)
            self.assertIsNotNone(info)
            self.assertEqual(info["kind"], "panel", screen[-60:])
            self.assertEqual(info["title"], "Teach auto mode about your environment?")
        self.assertEqual(menu.detect(PANEL_341)["lines"][-1], "↑/↓ to navigate · space to toggle · esc to cancel")

    def test_real_model_picker_keeps_its_title_and_session_key(self):
        for screen in (MODEL_339, MODEL_341):
            info = menu.detect(screen)
            self.assertEqual(info["kind"], "menu")
            self.assertEqual(info["title"], "Select model")
            self.assertTrue(info.get("model"))
            self.assertEqual(len(info["rows"]), 5)
            self.assertEqual([r["n"] for r in info["rows"] if r["cur"]], [1])

    def test_real_trust_box_stays_with_the_hooks(self):
        for screen in (TRUST_339, TRUST_341):
            self.assertIsNone(menu.detect(screen))

    def test_lower_case_panel_still_fails_closed(self):
        for bad in (PANEL_341.replace("Continue", "Yes, allow all edits"),
                    PANEL_341.replace("Also scan your other repos", "Use extra usage credits"),
                    "Do you want to proceed?\n" + PANEL_341,
                    PANEL_341 + "❯ \n",
                    PANEL_341.replace("space to toggle", "allow always"),
                    "Run this?\n❯ Yes\n  No\nenter to confirm · esc to cancel\n" + PANEL_341):
            info = menu.detect(bad)
            self.assertNotEqual(info and info["kind"], "panel", bad[-80:])

    def test_every_older_fixture_reads_the_same_with_lower_case_hints(self):
        seen = 0
        for mod in (t451, t538, t0311):
            for name, value in vars(mod).items():
                if not (name.isupper() and isinstance(value, str)) or _HINT.search(value) is None:
                    continue
                seen += 1
                self.assertEqual(summary(menu.detect(lower_hints(value))), summary(menu.detect(value)),
                                 f"{mod.__name__}.{name}")
        self.assertGreaterEqual(seen, 12)

    def test_autocompact_offer_hint_any_case(self):
        self.assertIsNotNone(menu._OFFER_HINT.fullmatch("↑/↓ choose · ←/→ change size · Enter confirm · Esc not now"))


if __name__ == "__main__":
    unittest.main()
