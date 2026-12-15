"""0.31.19 (paid ticket st_d5ugwA3xr): a zh owner saw English progress lines between tool calls ("Next I'll check...").
Every language line Agent J injects (system language line, the per-turn reminder for the main Agent and for an attached
owner, the Default Agent prompt) now names the notes / progress lines between tool calls, in the appearance language,
on every harness channel; the injection caps still hold (shared-Claude hook ≤ HOOK_MAX−300, core files, reminder < 600)."""
import _hermetic  # noqa: F401,I001
from _testtmp import TEST_TMP  # noqa: E402
import asyncio
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentj import agent_codex, agent_opencode, default_agent, main_identity as mi, shared  # noqa: E402
from agentj.agent import ClaudeAgent  # noqa: E402

KINDS = ("claude", "codex", "opencode", "kimi", "qwen")


def covers(text, lang):
    """The requirement in the owner's language: zh names 工具调用间 + 进度; en names tool call(s) + progress."""
    return ("工具调用间" in text and "进度" in text) if lang == "zh" else (re.search(r"tool[ -]calls?", text) is not None and "progress" in text)


class Lines(unittest.TestCase):
    def test_every_language_line_names_progress_notes_in_its_own_language(self):
        for lang, other in (("zh", "en"), ("en", "zh")):
            for name, text in (("LANGUAGE_LINE", mi.LANGUAGE_LINE[lang]), ("LANGUAGE_REMINDER", mi.LANGUAGE_REMINDER[lang]),
                               ("IDENTITY_REMINDER", mi.IDENTITY_REMINDER[lang])):
                with self.subTest(lang=lang, line=name):
                    self.assertTrue(covers(text, lang), text)
                    self.assertFalse(covers(text, other), "one language per line")

    def test_turn_reminder_and_system_prompt_on_every_harness(self):
        for lang in ("zh", "en"):
            for kind in KINDS:
                cfg = {"kind": kind, "language": lang}
                with self.subTest(lang=lang, kind=kind):
                    self.assertTrue(covers(mi.turn_reminder(cfg, True), lang))
                    self.assertTrue(covers(mi.turn_reminder(cfg, False), lang))
                    for harness in (None, kind):
                        self.assertTrue(covers(mi.prompt(cfg, harness=harness), lang))

    def test_codex_detach_insert_keeps_the_language_sentence_whole(self):
        for lang, head in (("zh", "只用中文回复（含工具调用间的说明和进度句）"), ("en", " Always reply only in English, tool-call progress notes too")):
            text = mi.turn_reminder({"kind": "codex", "language": lang})
            self.assertIn("--detach", text)
            self.assertIn(head, text)
            self.assertLess(text.index("--detach"), text.index(head))

    def test_default_agent_prompt(self):
        self.assertIn("Reply in {lang}, progress notes between tool calls too;", default_agent.PROMPT)


class Caps(unittest.TestCase):
    def test_reminder_and_core_caps(self):
        for lang in ("zh", "en"):
            self.assertLess(len(mi.IDENTITY_REMINDER[lang]), 600)
            for kind in ("claude", "kimi"):
                self.assertLess(len(mi.turn_reminder({"kind": kind, "language": lang})), 600)
        self.assertLessEqual(len((mi.DATA / "core.zh.md").read_text()), 4408)
        self.assertLessEqual(len((mi.DATA / "core.en.md").read_text()), 13957)
        mi.verify_core()

    def test_shared_claude_zh_hook_stays_inline_with_300_spare(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as td:
            a = SharedHook.make(td, "zh")
            a.phone_turn, a.pending_text = True, "hi"
            a.pending_source = {"kind": "phone", "role": "owner"}
            text = SharedHook.ctx(a, "hi")
            self.assertEqual(a.identity_marker[3], "hook.additionalContext")
            self.assertLessEqual(len(text), a.HOOK_MAX - 300)
            self.assertLessEqual(len(mi.prompt(a.cfg, harness="claude")), a.INLINE_MAX - 300)
            self.assertTrue(covers(text, "zh"))


class SharedHook(unittest.TestCase):
    @staticmethod
    def make(td, lang):
        host = Mock(); host.st.root = pathlib.Path(td); host.stopped.return_value = False
        host.st.write_private.side_effect = lambda p, b: pathlib.Path(p).write_bytes(b)
        a = shared.SharedClaudeAgent(host, {"kind": "claude", "dir": td, "language": lang, "session_mode": "shared"})
        a.session = {"sessionId": "owner", "pid": 1}
        return a

    @staticmethod
    def ctx(a, prompt):
        out = asyncio.run(a.hook_event({"session_id": "owner", "hook_event_name": "UserPromptSubmit", "prompt": prompt}))
        return (out.get("hookSpecificOutput") or {}).get("additionalContext") or ""

    def test_desktop_and_phone_turns(self):
        for lang in ("zh", "en"):
            with tempfile.TemporaryDirectory(dir=TEST_TMP) as td, self.subTest(lang=lang):
                a = self.make(td, lang)
                self.assertTrue(covers(self.ctx(a, "typed on the desktop"), lang))
                a.phone_turn, a.pending_text = True, "again"
                a.pending_source = {"kind": "phone", "role": "owner"}
                self.assertTrue(covers(self.ctx(a, "again"), lang))


class Channels(unittest.TestCase):
    def test_owned_claude_hook_prints_it(self):
        for lang in ("zh", "en"):
            a = ClaudeAgent(SimpleNamespace(st=Mock()), {"kind": "claude", "dir": "/tmp", "language": lang})
            argv = a.argv(None)
            st = json.loads(argv[argv.index("--settings") + 1])
            cmd = st["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
            out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, check=True).stdout
            self.assertTrue(covers(json.loads(out)["hookSpecificOutput"]["additionalContext"], lang))

    def test_codex_developer_item_main_and_shared(self):
        for lang in ("zh", "en"):
            for main in (True, False):
                a = agent_codex.CodexAgent(SimpleNamespace(st=Mock()), {"kind": "codex", "dir": "/tmp", "language": lang})
                a.tid, a.call = "t1", AsyncMock(return_value={})
                asyncio.run(a.remind(main))
                _, params = a.call.await_args.args
                self.assertTrue(covers(params["items"][0]["content"][0]["text"], lang), (lang, main))

    def test_opencode_v1_system_and_synthetic_part(self):
        for lang in ("zh", "en"):
            for main in (True, False):
                b = agent_opencode.turn_body("hi", {"kind": "opencode", "language": lang}, main)
                self.assertTrue(covers(b["parts"][-1]["text"], lang))
                self.assertTrue(covers(b["system"], lang))


if __name__ == "__main__":
    os.environ.setdefault("AGENTJ_TEST", "1")
    unittest.main()
