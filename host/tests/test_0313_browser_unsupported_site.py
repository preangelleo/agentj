"""An unlisted site's own page determines whether the owner can use it."""
import _hermetic  # noqa: F401
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from agentj import browser, browser_sites
from agentj.browser_cdp import CDP, present
import test_p0322_browser_real as browser_fixture
import test_p114 as browser_tests


class SiteRule(browser_tests.Base):
    def test_unknown_site_does_not_change_the_registry(self):
        added = browser_sites.add(self.st, "custom", "https://example.test", "https://example.test/editor")
        self.assertTrue(added["ok"])
        result = browser.execute({"action": "check", "sites": ["unlisted", added["site"]], "if_stale": True}, self.st)
        self.assertEqual({row["site"]: row["status"] for row in result["sites"]}["unlisted"], "unknown")
        self.assertIn("Open the requested page", result["hint"])
        self.assertEqual(set(browser_sites.load(self.st)["sites"]), {added["site"]})
        with patch.object(browser, "settings", return_value={"enabled": False}):
            self.assertEqual(browser.execute({"action": "check", "sites": ["unlisted"], "if_stale": True}, self.st)["reason"],
                             "disabled")

    def test_shipped_skill_uses_page_evidence_for_unknown(self):
        skill = Path(browser.__file__).with_name("skills") / "agentj-browser" / "SKILL.md"
        text = skill.read_text()
        self.assertIn("On `unknown`, `unsupported`, or `unknown_site`, directly open", text)
        self.assertIn("A sign-in screen or confirmed sign-in redirect means the owner needs to sign in", text)
        self.assertIn("Prefer the login or secret card", text)
        self.assertIn("Use owner-supplied credentials as requested", text)
        self.assertIn("For a sign-in QR use `agentj browser login` and its paired-phone card.", text)
        self.assertIn("Publishing, sending, paying and deleting on a website follow\n   the owner's task and the harness's own permissions.", text)   # 0.33.0 zero-intercept wording
        self.assertNotIn("Not `logged_in`", text)


@unittest.skipUnless(sys.platform.startswith("linux") and browser_tests.chrome_path(), "requires Linux Chromium")
class RealPage(browser_tests.Base):
    def test_same_unknown_result_with_signed_in_page_and_login_redirect(self):
        fixture = browser_fixture.Site()
        self.addCleanup(fixture.close)
        # The real browser sees the fixture session through its normal HTTP navigation. No cookie API is used.
        # Olares supplies Chrome for Testing. Production browser selection
        # still rejects it, so inject it at the same test boundary as P114.
        test_chrome = {"path": browser_tests.chrome_path(), "version": "sys", "platform": "linux-x64"}
        with patch.object(browser, "installed", return_value=test_chrome):
            proc, _ = browser.start_browser(self.st, headless=True)
        self.addCleanup(browser.stop_proc, proc)
        source = {"action": "check", "sites": ["unlisted"], "if_stale": True}
        with CDP(browser.runtime(self.st)["ws"]) as cdp:
            tab = cdp.new_tab("about:blank")
            session = cdp.attach(tab)

            def go(path, destination):
                cdp.call("Page.navigate", {"url": fixture.origin + path}, session=session)
                end = time.monotonic() + 8
                while time.monotonic() < end:
                    if cdp.location(session) == (fixture.origin + destination, "complete"):
                        return
                    time.sleep(.05)
                self.fail(f"fixture page did not settle at {destination}")

            try:
                for state, final, sign_in_form in (("/logout", "/login", True), ("/auth", "/app", False)):
                    with self.subTest(state=state):
                        go(state, final)
                        check = browser.execute(source, self.st)
                        self.assertTrue(check["ok"])
                        self.assertEqual(check["checked"], 0)
                        self.assertEqual(check["sites"], [
                            {"site": "unlisted", "status": "unknown", "reason": "unknown_site"}])
                        self.assertIn("Open the requested page", check["hint"])
                        go("/app", final)
                        self.assertEqual(present(cdp, session, ["#signin"]), sign_in_form)
                        self.assertEqual(present(cdp, session, ["p"]), not sign_in_form)
            finally:
                cdp.close_tab(tab)
        self.assertEqual(browser_sites.load(self.st)["sites"], {})
