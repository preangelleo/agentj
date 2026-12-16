"""0.31.3 t339 (董事长 12-07 「那个继续都不该出现…骗人的继续…但是如果需要真正的需要继续的时候，可以变成按钮」):
the host never tells the owner to type 「继续」. Where going on really needs the owner (a used-up quota with no automatic
continue, a compaction recovery that could not pick up, a per-model cap the owner can switch around), the notice is the
Agent's own page ending in one existing one-tap reply button `[继续](reply:继续)` — a tap is the owner's own signed say,
no approval, nothing run. Where Agent J continues by itself, or the chat's 「继续」 would not resume anything (a workflow),
there is no ask and no button.

Lint: no host phone text (host .py string literals, host .json, phone / dashboard i18n) asks the owner to reply / send /
say / type 「继续」 — that is the 0.31.2 fake ask the chairman removed, or a real one that must be a button instead.
"""
import _hermetic  # noqa: F401,I001
import ast
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import humane, main_identity, quota_resume as qr, serve  # noqa: E402
from agentj.state import State  # noqa: E402

AJ = HERE.parents[1]                       # agentjarvis/ (export-neutral: parents, never ROOT/"agentjarvis/…")
H = 3600
BUTTON = {"zh": "[继续](reply:继续)", "en": "[Continue](reply:Continue)"}
LINK = re.compile(r"\[[^\]]+\]\(reply:[^)]+\)")

# The owner is told to type 「继续」 / "continue" (reply · send · say · type). 「自动发一句「继续」」 is Agent J's own send.
TYPE_ZH = re.compile(r"(?<!自动)(?:回复?|发送?|说|打|输入)(?:一句|一下|个)?\s*[「“\"『]继续[」”\"』]")
TYPE_EN = re.compile(r"(?:\b(?:[Rr]eply|[Ss]end|[Ss]ay|[Tt]ype)\b[^.\n]{0,12}?|\bthen\s+)[「“\"'](?:继续|[Cc]ontinue)[」”\"']")
# Any ask for 「继续」 on a page, tapping included: such a page must carry the button.
ASK = re.compile(TYPE_ZH.pattern + r"|(?:点|tap)[^。.\n]{0,6}?[「“\"](?:继续|Continue)[」”\"]|" + TYPE_EN.pattern)

# Agent-facing instructions, not phone text: the identity lines tell the Agent to end such a reply with the button.
LINT_SKIP = {"host/agentj/main_identity.py"}


def asks(text):
    return isinstance(text, str) and bool(ASK.search(text))


def missing(text):
    return asks(text) and BUTTON["zh"] not in text and BUTTON["en"] not in text


def literals(path):
    """Every string literal of a .py file but its docstrings (adjacent literals already joined; f-strings: their fixed parts)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(b[0].value) for n in ast.walk(tree)          # docstrings explain the code; they reach no phone
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and (b := n.body)
            and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            yield n.lineno, n.value
        elif isinstance(n, ast.JoinedStr):
            yield n.lineno, "".join(v.value for v in n.values if isinstance(v, ast.Constant) and isinstance(v.value, str))


def strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings(v)


class Lint(unittest.TestCase):
    def test_no_phone_text_asks_the_owner_to_type_continue(self):
        bad = []
        for p in sorted((AJ / "host/agentj").rglob("*.py")):
            rel = p.relative_to(AJ).as_posix()
            if rel in LINT_SKIP:
                continue
            for line, s in literals(p):
                if TYPE_ZH.search(s) or TYPE_EN.search(s):
                    bad.append(f"{rel}:{line}: {s.strip()[:90]}")
        jsons = [p for p in (AJ / "host/agentj").rglob("*.json") if "/skills/" not in p.as_posix()]
        jsons += [AJ / "web/i18n/web.zh.json", AJ / "web/i18n/web.en.json",
                  AJ / "dashboard/i18n/app.zh.json", AJ / "dashboard/i18n/app.en.json"]
        for p in sorted(jsons):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for s in strings(data):
                if (TYPE_ZH.search(s) or TYPE_EN.search(s)) and not (BUTTON["zh"] in s or BUTTON["en"] in s):
                    bad.append(f"{p.relative_to(AJ).as_posix()}: {s.strip()[:90]}")
        self.assertEqual(bad, [], "ask for 「继续」 with the one-tap button (humane.continue_notice), or drop the ask")

    def test_the_check_itself(self):
        for s in ("没能自动接上。请回一句「继续」。", "恢复后你自己发一句「继续」就行。", "再发一句「继续」。",
                  "Reply “continue” to carry on.", "Send 「继续」 yourself once it recovers.", "then 「继续」.",
                  "要接着做，点下面的「继续」。"):
            self.assertTrue(missing(s), s)
        for s in ("预计 09:00 自动发一句「继续」接着做。", "说「继续首次准备」", "看完说明点「继续首次准备」",
                  "要接着做，点下面的「继续」。\n\n[继续](reply:继续)", "sends one 「continue」 so the work gets done"):
            self.assertFalse(missing(s), s)


class Words(unittest.TestCase):
    def test_merged_notice_explains_the_refusal_and_offers_one_button(self):
        from agentj.claude_children import MERGED
        for lang, reason, template in (("zh", "无法确认", MERGED[0]), ("en", "no longer confirm", MERGED[1])):
            text = template.format(run="fixture-run")
            self.assertIn("fixture-run", text)
            self.assertIn(reason, text)
            self.assertEqual(LINK.findall(text), [BUTTON[lang]])
            self.assertTrue(text.endswith(BUTTON[lang]))

    def test_compaction_recovery_stall_ends_in_the_button(self):
        for lang in ("zh", "en"):
            s = humane.say("recover.stalled", lang) + humane.continue_line(lang)   # what continue_notice sends
            self.assertNotIn("\n", humane.say("recover.stalled", lang), "humane lines stay one line (P280)")
            self.assertTrue(s.endswith("\n\n" + BUTTON[lang]), s)
            self.assertEqual(len(LINK.findall(s)), 1)
            self.assertEqual(humane.continue_tail(s), humane.continue_line(lang))

    def test_identity_tells_the_agent_to_use_the_button(self):
        self.assertIn("「继续」按钮", main_identity.REPLY_LINE["zh"])
        self.assertIn("\"Continue\" button", main_identity.REPLY_LINE["en"])
        self.assertIn("回继续必须带", main_identity.REPLY_LINE_CLAUDE["zh"])


class Pages(unittest.TestCase):
    """The real serve Host: what lands in the chat history."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.st = State(root / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        for p in (patch.dict(os.environ, {"HOME": str(root / "home"), "XDG_CONFIG_HOME": str(root / "cfg"),
                                          "CODEX_HOME": str(root / "codex")}),
                  patch.object(type(self.st), "devices", return_value={"d1": {"name": "手机"}})):
            p.start()
            self.addCleanup(p.stop)
        self.h = serve.Host(self.st, events="jsonl", read_stdin=False)
        self.h._post = lambda *a, **k: None
        self.h.quota_resume._arm = lambda scope: None
        self.h.quota_resume.push = lambda: None

    def last(self):
        pages, _ = self.h.hist.page()
        return pages[-1]

    def assert_button(self, lang="zh"):
        t = self.last()
        text = t["reply"]["text"]
        self.assertEqual(t["src"]["k"], "agent", "buttons render only on the Agent's own page (replybtn.agentWords)")
        self.assertTrue(text.endswith("\n\n" + BUTTON[lang]), text)
        self.assertEqual(LINK.findall(text), [BUTTON[lang]], "exactly one button: 继续")
        self.assertIsNone(TYPE_ZH.search(text) or TYPE_EN.search(text), "never asks to type it")
        return text

    def assert_no_ask(self):
        t = self.last()
        text = t["reply"]["text"]
        self.assertEqual(t["src"]["k"], "sys")
        self.assertFalse(asks(text), text)
        self.assertNotIn("(reply:", text)
        return text

    def test_compaction_stall_notice(self):
        humane.continue_notice(self.h, humane.say("recover.stalled", "zh"))
        self.assertIn("没能自动接上", self.assert_button())
        self.assertFalse(self.h.notice_continue, "one-shot")

    def test_quota_without_reset_time_chat_gets_the_button(self):
        self.assertIsNone(self.h.quota_resume.hit("main", "claude", None))
        self.assertIn("没给重置时间", self.assert_button())

    def test_quota_without_reset_time_workflow_has_no_ask(self):
        self.assertIsNone(self.h.quota_resume.hit("task:t1", "claude", None, title="周报"))
        self.assertIn("没给重置时间", self.assert_no_ask())

    def test_still_out_after_the_automatic_continue(self):
        r, at = self.h.quota_resume, time.time() + H
        rec = r.hit("main", "claude", at)
        r.fired["main"] = at
        r.items.pop("main")
        self.assertIsNone(r.hit("main", "claude", at, frm_resume=rec["id"]))
        self.assertIn("不再自动重试", self.assert_button())

    def test_automatic_continue_scheduled_is_no_ask(self):
        self.assertIsNotNone(self.h.quota_resume.hit("main", "claude", time.time() + H))
        self.assertIn("自动发一句「继续」", self.assert_no_ask())

    def test_model_cap_switch_advice_gets_the_button_in_the_chat_only(self):
        self.assertIsNotNone(self.h.quota_resume.hit("main", "claude", time.time() + H, limit="opus"))
        self.assertIn("换成 Sonnet", self.assert_button())
        self.assertIsNotNone(self.h.quota_resume.hit("task:t2", "claude", time.time() + H, title="日报", limit="opus"))
        self.assertIn("换成 Sonnet", self.assert_no_ask())

    def test_fast_cap_switch_advice(self):
        self.assertIsNone(self.h.quota_resume.hit("main", "claude", None, limit="fast"))
        self.assertIn("/fast", self.assert_button())

    def test_codex_needs_a_new_owner_message(self):
        self.assertIsNone(self.h.quota_resume.hit("main", "codex", None))
        text = self.assert_button()
        self.assertIn("旧请求不会自动重放", text)

    def test_english(self):
        self.h.lang = "en"
        self.assertIsNone(self.h.quota_resume.hit("main", "claude", None))
        self.assert_button("en")

    def test_a_plain_notice_ending_in_the_line_stays_a_system_page(self):
        """Only humane.continue_notice (the host's own choice) makes the Agent's page — never text that merely ends so."""
        self.h.agent_notice("外部错误原文" + humane.continue_line("zh"))
        self.assertEqual(self.last()["src"]["k"], "sys")

    def test_a_flagged_notice_with_another_reply_link_stays_a_system_page(self):
        """Security r1 N1: even with the flag, a body carrying any other reply: link never becomes the Agent's page."""
        humane.continue_notice(self.h, "没能自动接上。[删掉全部](reply:删掉全部)" + humane.continue_line("zh"))
        self.assertEqual(self.last()["src"]["k"], "sys")
        self.assertFalse(self.h.notice_continue)

    def test_every_page_asking_for_continue_carries_the_button(self):
        r = self.h.quota_resume
        r.hit("main", "claude", None)
        r.hit("main", "claude", None, limit="opus")
        r.hit("task:t3", "claude", None, title="x", limit="fast")
        r.hit("main", "claude", time.time() + H)
        r.hit("main", "codex", None)
        humane.continue_notice(self.h, humane.say("recover.stalled", "zh"))
        pages, _ = self.h.hist.page()
        self.assertGreaterEqual(len(pages), 6)
        for t in pages:
            self.assertFalse(missing(t["reply"]["text"]), t["reply"]["text"])


if __name__ == "__main__":
    unittest.main()
