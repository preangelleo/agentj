"""Claude connector audit and actual permission path, synthetic events only."""
import _hermetic  # noqa: F401
import io
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import danger, policy_registry as policy, quota, trust_taint
from agentj.agent import ClaudeAgent
import test_p0325_trust_taint as seam
from test_p553_toolsearch import FakeSt

GMAIL = "mcp__claude_ai_Gmail__"
CAL = "mcp__claude_ai_Google_Calendar__"
READS = (GMAIL + "get_thread", GMAIL + "search_threads", GMAIL + "get_message",
         CAL + "list_events", "mcp__claude_ai_Calendar__get_event")
WRITES = {GMAIL + "send_message": "mail.send", GMAIL + "reply": "mail.send",
          GMAIL + "create_draft": "mail.send", CAL + "create_event": "calendar.write",
          CAL + "update_event": "calendar.write", CAL + "delete_event": "calendar.write"}


class ConnectorPolicy(unittest.TestCase):
    def test_only_known_server_operation_pairs(self):
        for tool in READS:
            with self.subTest(tool=tool):
                self.assertEqual(policy.tool_action(tool, canonical=False), "file.read")
                self.assertEqual(policy.decision("main", policy.tool_action(tool)), "allow")
                self.assertEqual(policy.channel_tool_decision(tool), "deny")
        for tool, action in WRITES.items():
            with self.subTest(tool=tool):
                self.assertEqual(policy.tool_action(tool), action)
                self.assertEqual(policy.decision("main", action), "hold")
                self.assertEqual(policy.channel_tool_decision(tool), "handoff")
                self.assertIn("send.mcp", danger.classify(tool, {}).rules)
        for tool in ("mcp__unknown__get_thread", "mcp__claude_ai_Other__send_message",
                     GMAIL + "get_thread__send_message", GMAIL + "get_secret", CAL + "reply",
                     GMAIL + "get_thread_and_send", "mcp____get_thread"):
            self.assertIsNone(policy.tool_action(tool))
            self.assertEqual(policy.channel_tool_decision(tool), "deny")
        self.assertEqual(policy.tool_action("mcp__other__send_email"), "mail.send")
        self.assertIn("delete.mcp", danger.classify(CAL + "delete_event", {}).rules)

    def test_stream_audit(self):
        with tempfile.TemporaryDirectory() as root:
            st = FakeSt(root)
            agent = SimpleNamespace(host=SimpleNamespace(st=st), kind="claude")
            unknown = "mcp__other__get_thread"
            ClaudeAgent._note_tools(agent, [{"type": "tool_use", "name": t, "input": {}}
                                            for t in (*READS, *WRITES, unknown)], None)
            self.assertEqual([kw["tool"] for event, kw in st.logs if event == "policy_denied"], [unknown])

    def test_missing_subscription_reading_hint(self):
        with tempfile.TemporaryDirectory() as root:
            rep = quota.report(root, sources=[quota.claude_source(root)])
        row = rep["harnesses"][0]
        self.assertEqual(row["why"], "no_statusline_tap")
        self.assertNotIn("used_pct", row)
        for lang, word in (("zh", "订阅"), ("en", "subscription")):
            line = quota.render(rep, lang)
            self.assertIn(word, line)
            self.assertIn("agentj config claude-statusline on", line)
            with patch.object(quota, "call", return_value=rep), patch.object(quota, "_lang", return_value=lang), \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                quota.cmd_quota(SimpleNamespace(json=True, remind=False))
            rows = json.loads(out.getvalue())["harnesses"]
            self.assertIn(word, rows[0]["hint"])
            self.assertIn("agentj config claude-statusline on", rows[0]["hint"])
            self.assertNotIn("hint", rows[1])


class ClaudeConnector(seam._Settled):
    ask = seam.ClaudeSeam.ask
    owner = seam.ClaudeSeam.owner

    async def test_read_then_write_uses_existing_outbound_card(self):
        for tool in WRITES:
            with self.subTest(tool=tool):
                send = self.owner()
                self.h.agent_turn_start("synthetic", send)
                try:
                    read = GMAIL + "get_thread"
                    kind, _, answers = await self.ask(send, read, {})
                    self.assertEqual((kind, answers[-1]["behavior"]), ("none", "allow"))
                    trust_taint.observe_claude(self.h.agent, seam.post_tool(read, {}, []))
                    kind, uv, _ = await self.ask(send, tool, {})
                    self.assertEqual((kind, uv), ("card", True))
                finally:
                    self.h.agent_turn_end()

    async def test_untrusted_source_stays_refused(self):
        for tool in (GMAIL + "send_message", CAL + "update_event", "mcp__other__get_thread"):
            kind, _, answers = await self.ask(self.unknown(), tool, {})
            self.assertEqual((kind, answers[-1]["behavior"]), ("none", "deny"))
