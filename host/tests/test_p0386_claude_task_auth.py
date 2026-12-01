import _hermetic  # noqa: F401

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import Mock, patch

from agentj import auth_rescue, claude_task_auth, doctor


NOW = 1_795_000_000
DAY = 86_400


def row(background, main="same_config"):
    return {"background": background, "main": main}


@skipUnless(sys.platform.startswith("linux"), "Linux Claude native credentials")
class TestClaudeTaskAuth(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.home = Path(tmp)
        self.dir = self.home / ".claude"
        self.dir.mkdir()
        self.creds = self.dir / ".credentials.json"
        self.enterContext(patch.dict(os.environ, {"HOME": tmp, "CLAUDE_CODE_OAUTH_TOKEN": "synthetic-launch-value"}, clear=True))
        self.enterContext(patch.object(claude_task_auth, "supported", return_value=True))
        self.host = SimpleNamespace(agent=SimpleNamespace(kind="claude", cfg={"dir": str(self.home / "workspace")}))

    def put(self, **data):
        self.creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "synthetic-access", **data}}))
        self.creds.chmod(0o600)

    def inspect(self, **main_env):
        with patch.object(claude_task_auth, "_main_environment", return_value={"HOME": str(self.home), **main_env}):
            return claude_task_auth.inspect(self.host, now=NOW)

    def test_main_env_token_is_not_inherited_by_task(self):
        result = self.inspect(CLAUDE_CODE_OAUTH_TOKEN="synthetic-main-value")
        self.assertEqual(result, row("missing", "env_oauth"))
        st = Mock(exists=Mock(return_value=True), agent_config=Mock(return_value={"kind": "claude"}))
        with patch.object(doctor.names, "ctl_call", return_value={"claude_task_auth": result}) as call:
            current = doctor.check_claude_task_auth(st)
            call.assert_called_once_with(st, {"cmd": "status", "claude_task_auth": True}, 5)
        self.assertEqual(current["status"], doctor.WARN)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", current["summary"])
        self.assertIn("claude auth login", current["hint"])
        self.assertNotIn("synthetic", str(current))

    def test_background_reads_own_config_only(self):
        other = self.home / "other"
        other.mkdir()
        (other / ".credentials.json").symlink_to("/dev/zero")
        self.assertEqual(self.inspect(CLAUDE_CONFIG_DIR=str(other)), row("missing", "other_config"))
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(other)}):
            self.assertEqual(self.inspect(CLAUDE_CONFIG_DIR=str(other)), row("unverified"))

    def test_alias_is_not_reported_as_different_and_intermediate_symlink_is_not_read(self):
        alias = self.home / "alias"
        alias.symlink_to(self.home, target_is_directory=True)
        self.put(expiresAt=NOW * 1000)
        self.assertEqual(self.inspect(CLAUDE_CONFIG_DIR=str(alias / ".claude")), row("access_ended"))
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(alias / ".claude")}):
            self.assertEqual(self.inspect(), row("unverified"))

    def test_read_only_doctor_remains_closed_to_service_rpc(self):
        st = Mock(exists=Mock(return_value=True), agent_config=Mock(return_value={"kind": "claude"}))
        with patch.object(doctor.names, "ctl_call") as call:
            result = doctor.check_claude_task_auth(st, read_only=True)
        call.assert_not_called()
        self.assertEqual(result["reason"], "unverified")
        self.assertIn("agentj doctor --offline", result["hint"])

    def test_refresh_deadline_and_access_expiry_are_distinct(self):
        past = (NOW - DAY) * 1000
        self.put(expiresAt=past, refreshToken="synthetic-refresh")
        self.assertEqual(self.inspect(), row("stored"))
        self.put(expiresAt=past, refreshToken="synthetic-refresh", refreshTokenExpiresAt=past)
        self.assertEqual(self.inspect(), row("renewal_ended"))
        self.put(expiresAt=past, refreshToken="synthetic-refresh", refreshTokenExpiresAt=(NOW + 2 * DAY) * 1000)
        self.assertEqual(self.inspect(), row("renewal_soon"))
        self.put(expiresAt=past)
        self.assertEqual(self.inspect(), row("access_ended"))

    def test_invalid_unsafe_or_directory_credentials_are_unknown(self):
        self.creds.write_text("invalid")
        self.creds.chmod(0o600)
        self.assertEqual(self.inspect(), row("unverified"))
        self.creds.unlink()
        os.mkfifo(self.creds, 0o600)
        self.assertEqual(self.inspect(), row("unverified"))
        self.creds.unlink()
        self.creds.mkdir()
        self.assertEqual(self.inspect(), row("unverified"))

    def test_no_reads_in_unverified_platform_or_non_claude_case(self):
        with patch.object(claude_task_auth, "supported", return_value=False), \
                patch.object(claude_task_auth, "_store") as store:
            self.assertEqual(claude_task_auth.inspect(self.host), row("unverified", "unobserved"))
            store.assert_not_called()
        self.host.agent.kind = "codex"
        self.assertIsNone(claude_task_auth.inspect(self.host))

    def test_owner_process_requires_same_start_before_and_after_read(self):
        self.host.agent.session = {"pid": 42, "procStart": "11"}
        with patch("agentj.core.process_evidence.row", side_effect=[(1, 2, "11"), (1, 3, "12")]) as process, \
                patch("agentj.shared._same_process", return_value=True), \
                patch("agentj.claude_live.process_env", return_value={"HOME": str(self.home)}):
            self.assertIsNone(claude_task_auth._main_environment(self.host))
        self.assertEqual(process.call_count, 2)


class TestDailyClaudeTaskAuth(IsolatedAsyncioTestCase):
    async def test_health_daily_warns_once_for_observed_reason_and_resets_after_recovery(self):
        host = SimpleNamespace(st=Mock(), agent_notice=Mock(), push_notify=Mock())
        rescue = auth_rescue.Rescue(host)
        split = row("missing", "env_oauth")
        outcomes = [split, split, row("stored", "env_oauth"), split, row("unverified", "env_oauth")]
        with patch.object(auth_rescue, "read_meta", return_value={}), patch.object(auth_rescue, "write_meta"), \
                patch.object(auth_rescue, "health_targets", return_value=[]), patch.object(auth_rescue, "health_check") as model, \
                patch.object(claude_task_auth, "inspect", side_effect=outcomes):
            for _ in outcomes:
                await rescue.health_daily(force=True)
        self.assertEqual(host.agent_notice.call_count, 2)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", str(host.agent_notice.call_args))
        self.assertEqual(host.agent_notice.call_args.kwargs, {"login": {}})
        self.assertEqual(host.push_notify.call_count, 2)
        host.push_notify.assert_called_with("security")
        self.assertFalse(rescue.state)
        model.assert_not_called()
