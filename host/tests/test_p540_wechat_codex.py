"""P540: Codex turn parsing (fixed failure words, never the vendor's text) and feature probes that are not cached on failure."""
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401
from agentj import peer_session  # noqa: E402
from agentj.peer_session import PeerSessions  # noqa: E402


class Parsing(unittest.TestCase):
    def test_notice_error_before_completed_reply_is_not_a_failure(self):
        out = "\n".join(json.dumps(e) for e in (
            {"type": "thread.started", "thread_id": "t"},
            {"type": "error", "message": "Reconnecting... 1/5 (stream disconnected before completion)"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}},
            {"type": "turn.completed"}))
        r = PeerSessions.parse_codex(out, "")
        self.assertIsNone(r["error"])
        self.assertEqual(r["text"], "{}")

    def test_notice_error_never_launders_a_tool_event(self):
        out = "\n".join(json.dumps(e) for e in (
            {"type": "error", "message": "Reconnecting... 1/5"},
            {"type": "item.started", "item": {"type": "command_execution", "command": "ls ~/.ssh"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}},
            {"type": "turn.completed"}))
        r = PeerSessions.parse_codex(out, "")
        self.assertEqual(r["tools"], ["command_execution"])     # the turn still fails policy on its tool event

    def test_turn_failed_keeps_error_with_fixed_detail(self):
        for message, detail, error in (("You've hit your usage limit.", "quota", "harness"),
                                       ("401 Unauthorized", "login", "login"),
                                       ("The model `gpt-x` does not exist", "model", "harness"),
                                       ("something odd", "other", "harness")):
            out = "\n".join(json.dumps(e) for e in ({"type": "turn.started"},
                                                    {"type": "turn.failed", "error": {"message": message}}))
            r = PeerSessions.parse_codex(out, "")
            self.assertEqual((r["error"], r["detail"]), (error, detail), message)

    def test_error_without_completion_still_fails(self):
        r = PeerSessions.parse_codex(json.dumps({"type": "error", "message": "stream disconnected"}), "")
        self.assertEqual((r["error"], r["detail"]), ("harness", "network"))

    def test_failure_detail_never_echoes_text(self):
        secret = "sk-proj-" + "x" * 40
        self.assertIn(peer_session.failure_detail("weird " + secret), ("other",))
        self.assertEqual(peer_session.failure_detail("error: unexpected argument '--ignore-rules' found"), "cli_contract")
        noisy = "ERROR skills: Permission denied (os error 13)\n" * 5 + "Error: unexpected argument '--x' found\nUsage: codex exec"
        self.assertEqual(peer_session.failure_detail(noisy, tail=3), "cli_contract")


class ProbeCache(unittest.TestCase):
    def setUp(self):
        peer_session._probe.clear()
        self.addCleanup(peer_session._probe.clear)

    def test_failed_feature_probe_is_retried_not_cached(self):
        listing = "shell_tool                               stable             true\n"
        with mock.patch.object(peer_session, "_run_help", side_effect=["", listing]) as run:
            self.assertEqual(peer_session.codex_features("/x/codex"), set())
            self.assertEqual(peer_session.codex_features("/x/codex"), {"shell_tool"})
            self.assertEqual(peer_session.codex_features("/x/codex"), {"shell_tool"})   # success is cached
        self.assertEqual(run.call_count, 2)

    def test_failed_help_probes_are_not_cached(self):
        with mock.patch.object(peer_session, "_run_help", side_effect=["", "--tools --strict-mcp-config --mcp-config --system-prompt"]):
            self.assertEqual(peer_session.claude_flags("/x/claude"), set())
            self.assertIn("--tools", peer_session.claude_flags("/x/claude"))
        with mock.patch.object(peer_session, "_run_help", side_effect=["", "--agent --format --dir"]):
            self.assertEqual(peer_session.opencode_flags("/x/opencode"), set())
            self.assertIn("--dir", peer_session.opencode_flags("/x/opencode"))


if __name__ == "__main__":
    unittest.main()
