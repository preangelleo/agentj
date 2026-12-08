"""Regressions for the three findings in INSPECT-vr-credit-low-0313."""
import _hermetic  # noqa: F401
import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import accounts, doctor, fallback, fence, peer_session, service
from agentj.state import State
import test_0313_api_credit_low as original


API_KEY = "ANTHROPIC_API_KEY"
AUTH_TOKEN = "ANTHROPIC_AUTH_TOKEN"
SENTINEL = "fixture-only"


class Regressions(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = original.OwnerPage.asyncSetUp
    host = original.OwnerPage.host
    accepted = original.OwnerPage.accepted
    turn = original.OwnerPage.turn
    async def test_payment_required_on_owner_page_and_in_fallback(self):
        for error in ("API Error: 402 Payment Required", "HTTP 402", "Payment Required", "402"):
            with self.subTest(error=error):
                host = self.host("claude")
                send = await self.accepted(host)

                def fail(agent):
                    agent.on_event({"type": "result", "is_error": True, "subtype": "error_during_execution",
                                    "errors": [error if error == "402" else error + " " + SENTINEL]})

                page, _, failed = await self.turn(host, send, fail)
                self.assertTrue(failed)
                self.assertEqual(fallback.safe_error(host._fallback_error),
                                 "Main model failed. Observed error signals: api_credit_low")
                self.assertIn("订阅", page["reply"]["text"])
                self.assertIn("充值", page["reply"]["text"])
                self.assertFalse(SENTINEL in page["reply"]["text"])
        self.assertNotIn("api_credit_low", fallback.safe_error("job 402 completed"))


class ClaudeSources(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.path = self.home / "service.env"
        self.path.touch(mode=0o600)
        self.state = State(self.home)
        self.config = {"kind": "claude", "dir": str(self.home)}
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home),
                                                 "AGENTJ_STATE_DIR": str(self.home),
                                                 "AGENTJ_SERVICE_ENV_FILE": str(self.path)}, clear=True))
        self.enterContext(patch.object(State, "agent_config", return_value=self.config))
        self.enterContext(patch.object(service, "env_file", return_value=str(self.path)))
        self.enterContext(patch.object(service, "_service_env_names", return_value={API_KEY, AUTH_TOKEN}))
        self.enterContext(patch.object(service, "_launch_claude_overrides", {}))
        self.enterContext(patch("agentj.keys_found.manager_env", return_value={}))

    def test_subscription_switch_excludes_managed_keys_from_main_and_friend(self):
        peer = peer_session.PeerSessions(SimpleNamespace(st=self.state, preferences=None), None)
        main = lambda: fence.launch_environment(os.environ, kind="claude")
        managed = API_KEY + "=" + SENTINEL + "\n" + AUTH_TOKEN + "=" + SENTINEL + "\n"
        self.path.write_text(managed)
        service.load_launch_binary_env()
        self.assertIn(API_KEY, main(), "configured API billing before selection")
        self.assertTrue(accounts._switch_claude(self.home, {"method": "login"}).get("ok"))
        self.assertTrue(self.path.read_text() == managed, "subscription selection preserves saved API credentials")
        self.assertFalse({API_KEY, AUTH_TOKEN}.intersection(main()))
        self.assertFalse({API_KEY, AUTH_TOKEN}.intersection(peer.execution_env("claude", self.config)))
        self.assertFalse({API_KEY, AUTH_TOKEN}.intersection(fence.auxiliary_environment(os.environ, "claude")))
        service.reload_service_env()
        self.assertNotIn(API_KEY, main())
        self.assertTrue(accounts._switch_claude(self.home, {"method": "login"}).get("ok"))

    def test_previous_subscription_selection_survives_service_start_and_reload(self):
        self.assertTrue(accounts._switch_claude(self.home, {"method": "login"}).get("ok"))
        self.path.write_text(API_KEY + "=" + SENTINEL + "\n")
        service.load_launch_binary_env()
        child = fence.launch_environment(os.environ, kind="claude")
        peer = peer_session.PeerSessions(SimpleNamespace(st=self.state, preferences=None), None)
        self.assertEqual([API_KEY in child, API_KEY in peer.execution_env("claude", self.config)], [False, False])

    def test_untrusted_switch_cannot_skip_a_loaded_managed_key(self):
        self.path.write_text(API_KEY + "=" + SENTINEL + "\n")
        service.load_launch_binary_env()
        self.path.write_text("")
        result = accounts._switch_claude(self.home, {"method": "login"}, owner=False)
        self.assertEqual(result.get("conflict_sources"), {"service env file": [API_KEY]})
        self.assertFalse(result.get("ok"))
        self.assertIn(API_KEY, fence.launch_environment(os.environ, kind="claude"))

    def test_untrusted_account_switch_does_not_opt_in_for_a_future_key(self):
        from agentj import auth_rescue, claude_auth

        registry = accounts._blank()
        registry["harness"]["claude"]["items"] = [
            {"id": "1234abcd", "name": "Existing", "method": "login"}]
        accounts._save(self.home, registry)
        self.assertTrue(accounts.switch_sync(self.home, "claude", "Existing").get("ok"))
        # A switch to a minted slot also writes renewal metadata. The new explicit False wins.
        auth_rescue.write_meta(self.state, {"claude": {"route": "setup_token"}})
        self.assertFalse(claude_auth.subscription_selected(self.home))
        claude_auth.select_subscription(self.home)
        self.assertTrue(claude_auth.subscription_selected(self.home))

    def test_systemd_child_capture_keeps_provenance_and_filters_both_child_overrides(self):
        self.assertTrue(accounts._switch_claude(self.home, {"method": "login"}).get("ok"))
        os.environ.pop("AGENTJ_SERVICE_ENV_FILE")
        self.path.write_text(API_KEY + "=" + SENTINEL + "\n")
        os.environ.update({API_KEY: SENTINEL, AUTH_TOKEN: SENTINEL, "SYSTEMD_EXEC_PID": str(os.getpid())})
        service.capture_systemd_claude_env()
        child = fence.launch_environment(os.environ, kind="claude")
        self.assertNotIn(API_KEY, child)
        self.assertNotIn(AUTH_TOKEN, child)
        self.assertEqual(service.loaded_claude_api_names(), [API_KEY])

    def test_switch_conflict_reports_external_source_without_value(self):
        os.environ[API_KEY] = SENTINEL
        self.path.write_text(API_KEY + "=" + SENTINEL + "\n")
        service.load_launch_binary_env()
        result = accounts._switch_claude(self.home, {"method": "login"})
        self.assertEqual(result.get("conflict_sources"), {"process": [API_KEY]})
        self.assertEqual(result.get("why"), "conflict")
        self.assertFalse(SENTINEL in str(result))
        self.assertIn(API_KEY, fence.launch_environment(os.environ, kind="claude"))

    def test_doctor_stopped_launchd_reports_only_plist_credential_names(self):
        plist = self.home / "service.plist"
        plist.write_bytes(plistlib.dumps({"EnvironmentVariables": {API_KEY: SENTINEL, "UNRELATED": SENTINEL}}, fmt=plistlib.FMT_BINARY))
        state = SimpleNamespace(exists=lambda: True, agent_config=lambda: self.config)
        info = {"installed": True, "active": "not_loaded", "kind": "launchd", "name": "fixture", "path": str(plist)}
        row = doctor.check_claude_api_auth(state, info, None, {"HOME": str(self.home)})
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "warn")
        self.assertIn("launchd plist", row["summary"])
        self.assertIn(API_KEY, row["summary"])
        self.assertFalse(SENTINEL in str(row))
        self.assertNotIn("UNRELATED", str(row))
