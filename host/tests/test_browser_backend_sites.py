import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, call, patch

from agentj import browser, browser_ego, browser_login, browser_sites
from agentj.browser_cdp import CDPError
from agentj.state import State


class BrowserBackendSites(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.st = State(Path(directory.name) / "state")
        browser_sites.add(self.st, "youtube-studio")

    def test_previous_browser_sign_in_requires_a_new_check(self):
        data = browser_sites.load(self.st)
        rec = data["sites"]["youtube-studio"]
        rec.update(adapter_version=1, status="logged_in", reason="ok", checked_at=100)
        browser_sites._save(self.st, data)

        status = browser_sites.summary(self.st)[0]
        self.assertEqual((status["status"], status["checked_at"]), ("unknown", None))
        self.assertTrue(status["stale"])
        with patch.object(browser, "runtime", return_value={"backend": "system-cdp", "ws": "fake"}):
            entries = browser_sites.registry(self.st, now=101)
        self.assertEqual(entries[1]["status"], "unverified")

    def test_background_site_check_reports_specific_ego_profile_or_connection_failure(self):
        transport = {"backend": "ego-lite", "cli": "fixture-cli", "runtime_id": ("cli", "pid")}
        for binding, running, vendor, reason, message in (
            (None, False, None, "ego_not_running", "Ego Lite 尚未打开"),
            (None, True, None, "ego_profile_required", "尚未授权"),
            ("approved-profile", True, False, "ego_profile_unknown", "名为 Agent J"),
            ("approved-profile", True, CDPError("private vendor diagnostic"), "ego_unreachable", "无法连接"),
        ):
            with (self.subTest(reason=reason),
                  patch.object(browser, "backend", return_value="ego-lite"),
                  patch.object(browser_ego, "binding_id", return_value=binding),
                  patch.object(browser_ego, "_transport",
                               return_value=(transport if running else None, None if running else "ego_not_running", True)),
                  patch.object(browser_ego, "_invoke",
                               side_effect=vendor if isinstance(vendor, Exception) else None,
                               return_value=vendor) as invoke):
                result = browser.execute({"action": "check", "sites": ["youtube-studio"], "if_stale": True}, self.st)
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], reason)
                self.assertIn(message, result["hint"])
                self.assertNotIn("private vendor diagnostic", repr(result))
                self.assertNotIn("approved-profile", repr(result))
                if not binding:
                    invoke.assert_not_called()

    def test_ego_checks_and_manual_open_never_use_a_websocket(self):
        rt = {"backend": "ego-lite", "headless": False, "profile_id": "one"}
        with (patch.object(browser, "backend", return_value="ego-lite"),
              patch("agentj.browser_ego.binding_id", return_value="one") as binding,
              patch.object(browser_ego, "runtime_with_reason", return_value=(rt, None)),
              patch("agentj.browser_ego.EgoCDP") as adapter,
              patch("agentj.browser_ego.host_open") as open_tab,
              patch.object(browser_sites, "CDP") as ws,
              patch.object(browser_sites, "probe", return_value=("logged_in", "ok"))):
            result = browser_sites.check(self.st)
            self.assertEqual(result["sites"][0]["status"], "logged_in")
            adapter.assert_called_once_with(rt)
            adapter.return_value.close.assert_called_once_with()
            self.assertTrue(browser_sites.open_login(self.st, "youtube")["ok"])
            open_tab.assert_called_once_with(rt, browser_sites.templates()["youtube-studio"]["login_url"])
            ws.assert_not_called()
            binding.return_value = "two"
            status = browser_sites.summary(self.st)[0]
            self.assertEqual((status["status"], status["checked_at"]), ("unknown", None))

    def test_connect_proposal_does_not_enable_legacy_ed_only_adoption(self):
        from agentj import browser_ego, first_run
        with (patch.object(browser, "backend", return_value="ego-lite"),
              patch.object(browser, "runtime", return_value=None),
              patch("agentj.browser_ego.resolve_profile", return_value=("chosen", None)) as resolve,
              patch("agentj.browser_ego.bind_profile") as bind):
            rec = first_run._blank(self.st)
            rec["items"]["browser"].update(state="waiting_local", reason="browser_not_installed")
            first_run._save(self.st, rec)
            with self.assertRaises(first_run.SetupError):
                first_run.mark(self.st, "browser", "adopt_browser", rec["revision"], "fixture-decision")

            self.assertEqual(browser.execute({"action": "connect"}, self.st)["result"], "confirm_on_phone")
            bind.assert_not_called()
            self.assertEqual(browser.confirm_adopt(self.st, "")["reason"], "passkey_required")
            rec["items"]["browser"].update(reason="ego_profile_offer")
            rec["browser_source"] = browser.source(self.st)
            first_run._save(self.st, rec)
            with self.assertRaisesRegex(first_run.SetupError, "passkey_required"):
                first_run.mark(self.st, "browser", "adopt_browser", rec["revision"], "fixture-decision")
            self.assertEqual(browser.confirm_adopt(self.st, "fixture-decision")["reason"], "passkey_required")
            bind.assert_not_called()
            self.assertIsNone(browser_ego.binding_id(self.st))

    def test_replaced_ego_offer_invalidates_the_phone_snapshot_revision(self):
        from agentj import first_run
        rec = first_run._blank(self.st)
        rec["browser_source"] = {"kind": "offer", "backend": "ego-lite", "ego_offer": "old"}
        revision = rec["revision"]

        def probe(st, item, ctx):
            ctx["browser_source"] = {"kind": "offer", "backend": "ego-lite", "ego_offer": "new"}
            return "waiting_local", "ego_profile_offer"

        with patch.object(first_run, "probe", side_effect=probe):
            first_run.run_checks(self.st, rec, ["browser"])
        self.assertGreater(rec["revision"], revision)
        first_run._save(self.st, rec)
        with self.assertRaises(first_run.SetupError):
            first_run.mark(self.st, "browser", "adopt_browser", revision, "fixture-decision")

    def test_older_ego_action_result_preserves_a_newer_pending_action(self):
        from agentj import first_run
        rec = first_run._blank(self.st)
        rec["items"]["browser"]["owner_decision_ref"] = "new-decision"
        rec["action"] = {"item": "browser", "choice": "adopt_browser", "state": "running", "ego_offer": "new"}
        first_run._save(self.st, rec)

        with (patch.object(browser, "backend", return_value="ego-lite"),
              patch.object(browser, "confirm_adopt", return_value={"ok": False, "reason": "no_offer"})):
            first_run.act(self.st, "browser", "adopt_browser", "old-decision")
        self.assertEqual(first_run.read(self.st)["action"], rec["action"])


class BrowserDailyDiagnostics(IsolatedAsyncioTestCase):
    async def test_records_each_ego_block_once_and_catches_up_after_recovery(self):
        host = SimpleNamespace(st=Mock())
        ready = {"backend": "ego-lite"}
        with (
            patch.object(browser_login.asyncio, "sleep", AsyncMock(
                side_effect=[None, None, None, None, None, asyncio.CancelledError()])),
            patch.object(browser, "settings", return_value={"enabled": True}),
            patch.object(browser_sites, "load", return_value={"sites": {"youtube-studio": {}}}),
            patch.object(browser_sites, "daily_due", return_value=True),
            patch.object(browser_sites, "connection", side_effect=[
                (None, "ego_not_running"), (None, "ego_not_running"),
                (None, "ego_profile_required"), (ready, None), (ready, None),
            ]),
            patch.object(browser_sites, "check", side_effect=[
                {"ok": False, "reason": "ego_unreachable"}, {"ok": True, "changed": []},
            ]) as check,
            patch.object(browser_sites, "daily_done") as done,
            patch.object(browser_login, "notify_lost", new_callable=AsyncMock) as notify,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await browser_login.daily_loop(host, 0)
        self.assertEqual(host.st.log.call_args_list, [
            call("browser_daily_blocked", reason="ego_not_running"),
            call("browser_daily_blocked", reason="ego_profile_required"),
            call("browser_daily_blocked", reason="ego_unreachable"),
        ])
        self.assertEqual(check.call_count, 2)
        done.assert_called_once()
        notify.assert_not_awaited()
