"""API billing failures on the existing owner page and Claude auth source hints."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import doctor, fallback
import test_0311_failure_reply as baseline


CREDIT = "Credit balance is too low"
CANARY = "private-fixture-do-not-display"


class Classification(unittest.TestCase):
    def test_fixed_api_signal(self):
        for error in (CREDIT, '429 {"code":"insufficient_quota"}', "billing_hard_limit_reached",
                      "Your account has run out of credits", "Please check your plan and billing details"):
            with self.subTest(error=error):
                self.assertEqual(fallback.safe_error(error + " " + CANARY),
                                 "Main model failed. Observed error signals: api_credit_low")

    def test_subscription_limits_and_throttling_keep_existing_signals(self):
        self.assertIn("429", fallback.safe_error("429 rate_limit_error"))
        self.assertNotIn("api_credit_low", fallback.safe_error("429 five-hour subscription quota exceeded"))
        self.assertNotIn("api_credit_low", fallback.safe_error("weekly usage limit reached for this billing cycle"))

    def test_diagnostic_has_fixed_owner_guidance(self):
        with patch.object(fallback, "free_models", return_value=["opencode/deepseek-v4.1-flash-free"]), \
             patch.object(fallback, "zero_retention_today", return_value=set()), \
             patch.object(fallback, "cloud_reply", return_value="model response") as reply:
            output = fallback.diagnose(None, CREDIT + " " + CANARY, "zh", lambda _: None, "oc")
        self.assertIn("api_credit_low", output)
        self.assertIn("API key", output)
        self.assertIn("订阅", output)
        self.assertIn("充值", output)
        self.assertNotIn(CANARY, str(reply.call_args) + output)


class OwnerPage(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = baseline.EveryHarness.asyncSetUp
    accepted = baseline.EveryHarness.accepted
    paged = baseline.EveryHarness.paged
    host = baseline.EveryHarness.host
    turn = baseline.EveryHarness.turn

    async def test_claude_structured_error_after_partial_reply(self):
        h = self.host("claude")
        send = await self.accepted(h)

        def fire(agent):
            h.agent_text("Partial reply")
            h.agent_said_at = 5.0
            agent.on_event({"type": "result", "is_error": True, "subtype": "error_during_execution",
                            "errors": [CREDIT + " " + CANARY]})

        page, _extra, failed = await self.turn(h, send, fire)
        visible = page["reply"]["text"]
        self.assertTrue(failed)
        self.assertIn("API key", visible)
        self.assertIn("订阅", visible)
        self.assertNotIn(CANARY, visible)
        self.assertIn("api_credit_low", fallback.safe_error(h._fallback_error))

    async def test_claude_flagged_assistant_error_without_result_detail(self):
        h = self.host("claude")
        send = await self.accepted(h)

        def fire(agent):
            agent.on_event({"type": "assistant", "isApiErrorMessage": True, "message": {
                "model": "<synthetic>", "content": [{"type": "text", "text": CREDIT + " " + CANARY}]}})
            agent.on_event({"type": "result", "is_error": True, "subtype": "error_during_execution"})

        page, _extra, failed = await self.turn(h, send, fire)
        self.assertTrue(failed)
        self.assertIn("API key", page["reply"]["text"])
        self.assertNotIn(CANARY, page["reply"]["text"])
        self.assertEqual(h._fallback_error, "api_credit_low")
        self.assertFalse(h.agent._api_credit_failure)

    async def test_codex_quota_code_reaches_phone_and_fallback(self):
        h = self.host("codex")
        send = await self.accepted(h)

        def fire(agent):
            agent.tid = "thread-1"
            agent._on_note("turn/completed", {"threadId": agent.tid, "turn": {
                "status": "failed", "error": {"message": "provider refused",
                    "codexErrorInfo": "usageLimitExceeded",
                    "additionalDetails": json.dumps({"code": "insufficient_quota", "detail": CANARY})}}})

        with patch.object(h.failover, "quota") as quota:
            page, _extra, failed = await self.turn(h, send, fire)
        quota.assert_not_called()
        self.assertTrue(failed)
        self.assertIn("订阅", page["reply"]["text"])
        self.assertNotIn(CANARY, page["reply"]["text"])
        self.assertIn("api_credit_low", fallback.safe_error(h._fallback_error))


class ClaudeAuth(unittest.TestCase):
    def test_doctor_reports_shell_live_launchd_and_settings_by_name(self):
        from agentj import service_runtime

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            config = home / ".claude"
            config.mkdir()
            (config / "settings.json").write_text(json.dumps({"apiKeyHelper": CANARY}))
            st = SimpleNamespace(exists=lambda: True, agent_config=lambda: {"kind": "claude", "dir": str(home)})
            shell = {"HOME": str(home), "ANTHROPIC_API_KEY": CANARY, "CLAUDE_CODE_OAUTH_TOKEN": CANARY}
            with patch.dict(os.environ, {"ANTHROPIC_AUTH_TOKEN": CANARY}):
                live = {"claude_api_env": service_runtime.claude_api_env()}
            row = doctor.check_claude_api_auth(st, {"kind": "launchd"}, live, shell)
        self.assertEqual(row["status"], "warn")
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "apiKeyHelper"):
            self.assertIn(name, row["summary"])
        self.assertNotIn(CANARY, str(row) + str(live))

    def test_explicit_subscription_switch_checks_native_override(self):
        from agentj import accounts, claude_auth
        with patch.object(claude_auth, "api_settings", return_value={"project settings.local.json": ["apiKeyHelper"]}) as settings, \
             patch("agentj.state.State.agent_config", return_value={"kind": "claude", "dir": "/fixture/work"}), \
             patch("agentj.auth_rescue.external_auth_sources", return_value={}), patch("agentj.keys.delete_name") as delete:
            result = accounts._switch_claude("/unused", {"method": "login"})
        self.assertEqual(settings.call_args.args[1], "/fixture/work")
        self.assertEqual(result, {"ok": False, "why": "conflict", "conflict": ["apiKeyHelper"],
                                  "conflict_sources": {"project settings.local.json": ["apiKeyHelper"]}})
        delete.assert_not_called()

    def test_launchd_reload_drops_removed_agentj_override_for_next_claude(self):
        from agentj import fence, service

        for inherited in (None, "owner-environment-fixture"):
            with self.subTest(inherited=bool(inherited)), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "service.conf"
                path.write_text("ANTHROPIC_API_KEY=" + CANARY + "\n")
                path.chmod(0o600)
                with patch.dict(os.environ, {"AGENTJ_SERVICE_ENV_FILE": str(path)}), \
                     patch.object(service, "_service_env_names", return_value={"ANTHROPIC_API_KEY"}):
                    os.environ.pop("ANTHROPIC_API_KEY", None)
                    if inherited:
                        os.environ["ANTHROPIC_API_KEY"] = inherited
                    service.load_launch_binary_env()
                    self.assertTrue(fence.launch_environment(os.environ, kind="claude").get("ANTHROPIC_API_KEY") == CANARY)
                    path.write_text("")
                    self.assertEqual(service.reload_service_env(), ["ANTHROPIC_API_KEY"])
                    env = fence.launch_environment(os.environ, kind="claude")
                    self.assertTrue(env.get("ANTHROPIC_API_KEY") == inherited)

    def test_background_launch_does_not_inherit_billing_key(self):
        from agentj import fence
        env = {"ANTHROPIC_API_KEY": CANARY, "CLAUDE_CODE_OAUTH_TOKEN": CANARY}
        self.assertNotIn("ANTHROPIC_API_KEY", fence.auxiliary_environment(env, "claude"))


class RunningClaudeAuth(unittest.IsolatedAsyncioTestCase):
    async def test_service_settings_use_live_config_and_return_names_only(self):
        from test_l1 import _host, _state

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            host = _host(_state(tmp), [])
            config = root / "native-config"
            config.mkdir()
            (config / "settings.json").write_text(json.dumps({"apiKeyHelper": CANARY}))
            sock = str(root / "ctl")
            server = await asyncio.start_unix_server(host.on_ctl, path=sock)
            async with server:
                with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config), "ANTHROPIC_API_KEY": CANARY}):
                    reader, writer = await asyncio.open_unix_connection(sock)
                    writer.write(b'{"cmd":"status","claude_api_auth":true}\n')
                    await writer.drain()
                    live = json.loads(await reader.readline())
                    writer.close()
                    await writer.wait_closed()
            st = SimpleNamespace(exists=lambda: True, agent_config=lambda: {"kind": "claude", "dir": str(root)})
            row = doctor.check_claude_api_auth(st, {"kind": "launchd"}, live, {"HOME": str(root)})
        self.assertEqual(live.get("claude_api_settings"), {"user settings.json": ["apiKeyHelper"]})
        self.assertIn("apiKeyHelper", row["summary"])
        self.assertNotIn(CANARY, str(live) + str(row))
        self.assertNotIn(str(config), str(live) + str(row))
