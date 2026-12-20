"""vr-connector-mcp-1219: Claude failures reach the diagnostic as fixed signals only."""
import _hermetic  # noqa: F401
import unittest
from unittest.mock import patch

from agentj import fallback, default_agent, switch_quick
from agentj.serve import Host as RealHost
from test_0313_raw_error_notice import Host, claude


PRIVATE = "fixture-detail-not-for-cloud"


class ClaudeDiagnostic(unittest.IsolatedAsyncioTestCase):
    async def test_failed_result_to_explanation(self):
        for fields, code, reason in (
            ({"subtype": "error_max_turns"}, "max_turns", "轮数"),
            ({"subtype": "error_max_turns", "result": "Task stopped"}, "max_turns", "轮数"),
            ({"subtype": "error_during_execution", "result": "network failure"}, "network_error", "网络"),
            ({"subtype": "error_during_execution", "errors": ["Timed out"]}, "timeout", "超时"),
            ({"subtype": "error_max_budget_usd"}, "max_budget", "预算"),
            ({"subtype": "error_max_structured_output_retries"}, "structured_output", "格式"),
            ({"subtype": "error_during_execution", "errors": ["Prompt is too long " + PRIVATE]},
             "context_length", "上下文"),
            ({"error": {"type": "overloaded_error", "message": PRIVATE}}, "overloaded", "繁忙"),
            ({"subtype": "error_auth_expired"}, "auth_expired", "登录"),
            ({"subtype": "error_during_execution", "errors": ["quota exceeded"]}, "quota_exceeded", "用量"),
            ({"api_error_status": 429, "errors": ["network proxy"]}, "rate_limited", "频繁"),
            ({"api_error_status": 429}, "rate_limited", "频繁"),
            ({"subtype": "error_during_execution", "errors": [PRIVATE]}, "execution_error", "执行"),
        ):
            with self.subTest(code=code):
                host = Host()
                agent = claude(host)
                host.fallback_failure = lambda *args: RealHost.fallback_failure(host, *args)
                host.cur_failed = True
                replies = []
                host.agent_text = replies.append
                agent.on_event({"type": "result", "is_error": True, **fields})
                if "result" not in fields:
                    self.assertIn(reason, host.notices[0])
                with patch.object(default_agent, "take_over", return_value=False), \
                        patch.object(switch_quick, "installed", return_value=[]), \
                        patch.object(fallback, "free_chain", return_value=("oc", ["fixture"], set(), set())), \
                        patch.object(fallback, "cloud_reply", return_value="answer") as cloud:
                    await fallback.after_failure(host, agent)
                out, = replies
                self.assertIn(reason, out)
                self.assertIn(code, cloud.call_args.args[2])
                self.assertNotIn(PRIVATE, out + str(cloud.call_args) + host.notices[0])

    def test_fixed_text_categories(self):
        for raw, code in (("context_length_exceeded", "context_length"),
                          ("API Error: 529", "overloaded"),
                          ("OAuth token has expired", "auth_expired"),
                          ("rate_limit_error", "rate_limited")):
            with self.subTest(raw=raw):
                safe = fallback.safe_error(raw + " " + PRIVATE)
                self.assertIn(code, safe)
                self.assertNotIn(PRIVATE, safe)

    def test_no_guessed_cause_or_echo_for_unknown_subtype(self):
        host = Host("en")
        claude(host, "en").on_event({"type": "result", "subtype": "error_" + PRIVATE})
        with patch.object(fallback, "free_chain", return_value=("oc", ["fixture"], set(), set())), \
                patch.object(fallback, "cloud_reply", return_value="answer") as cloud:
            out = fallback.diagnose(None, host.captured[0], "en", None)
        self.assertIn("agentj doctor", out)
        self.assertNotIn(PRIVATE, str(cloud.call_args) + out + host.notices[0])
        self.assertNotIn("quota", out)

    def test_success_does_not_trigger_diagnosis(self):
        host = Host()
        claude(host).on_event({"type": "result", "subtype": "success", "result": "rate_limit_error"})
        self.assertEqual((host.notices, host.captured), ([], []))
