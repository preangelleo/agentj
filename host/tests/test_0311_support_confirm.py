"""0.31.1 st_JP9V: no owner card for an unverified support caller; the fenced CLI prints no half-success URL notice;
a brokered reconnect from Agent J's own independent Claude is not told to switch to the shared mode."""
import _hermetic  # noqa: F401
import io
import json
import os
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agentj import host_diagnostics, migrate, reconnect, uv_list


class NoUnboundSupportCard(unittest.TestCase):
    def test_unverified_support_caller_gets_no_owner_card(self):
        # security review r1 BLOCK (F1-F4): a peer_unverified caller (possibly a stray / guest-born process) must never
        # turn into an owner card — the refusal stays, the fix is the own-Claude renewal (test_0311_switch_peer).
        from agentj import approval_offlist, policy_registry
        self.assertFalse(hasattr(host_diagnostics, "card_send"))
        for table in (uv_list.COMMANDS, approval_offlist.CARD_LIST, policy_registry.HOST_TOOLS):
            self.assertNotIn("SupportSendOnce", table)
        out = host_diagnostics.feedback_refused("peer_unverified")["output"]
        self.assertIn("NOT SENT", out)
        self.assertIn("peer_unverified", out)


class FencedUrlNotice(unittest.TestCase):
    def test_fenced_cli_skips_the_url_migration(self):
        out = io.StringIO()
        with mock.patch("agentj.fence.inside", return_value=True), \
                mock.patch.object(migrate, "upgrade_urls_if_needed", side_effect=PermissionError) as up:
            self.assertEqual(migrate.auto(out=out), "none")
        up.assert_not_called()
        self.assertEqual(out.getvalue(), "")

    def test_unfenced_failure_says_it_retries_by_itself(self):
        out = io.StringIO()
        migrate._said.discard("urls")
        with mock.patch("agentj.fence.inside", return_value=False), \
                mock.patch.dict(os.environ, {"AGENTJ_STATE_DIR": os.environ.get("HOME", "/nonexistent")}), \
                mock.patch.object(migrate, "upgrade_urls_if_needed", side_effect=PermissionError):
            migrate.auto(out=out)
        self.assertIn("PermissionError", out.getvalue())
        self.assertIn("自动重试", out.getvalue())
        self.assertIn("retries by itself", out.getvalue())


class BrokeredReconnect(unittest.TestCase):
    def run_reconnect(self, brokered):
        calls = []

        def ctl(st, req, timeout):
            calls.append(req)
            if req.get("cmd") == "status":
                return {"ok": True, "relay_state": "up", "agent": "claude", "agent_status": "idle", "claude_shared": False}
            return {"ok": True}
        out = io.StringIO()
        rc = reconnect.run(NS(), "zh", out=out, ctl=ctl, sleep=lambda s: None, as_json=True, brokered=brokered,
                           env={"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "synthetic-session"})
        return rc, json.loads(out.getvalue()), calls

    def test_agent_js_own_session_is_not_told_to_switch_mode(self):
        rc, res, calls = self.run_reconnect(True)
        self.assertEqual(rc, 0, res)
        self.assertNotIn("共享会话模式", res["result"])
        self.assertIn("不用切换会话模式", res["result"])
        self.assertNotIn("这次对话", res["result"])
        self.assertFalse([c for c in calls if c.get("cmd") == "agent_reconnect"])

    def test_owner_terminal_claude_still_gets_the_shared_hint(self):
        rc, res, _ = self.run_reconnect(False)
        self.assertEqual(rc, 1)
        self.assertIn("共享会话模式", res["result"])


if __name__ == "__main__":
    unittest.main()
