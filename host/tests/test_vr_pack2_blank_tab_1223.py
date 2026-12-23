"""vr-cloud-small-pack2-1223 #1, what happened on the acceptance machine (1 run in 5 red, `unexpectedly None`).

A background tab starts on about:blank, whose readyState is already "complete". On a busy computer test_p114 read that,
took it for the sign-in page and asked for the code: capture_qr checks the origin and rightly answers None.
Here /login is held back until the address is read a second time, so whoever trusts the first reading always loses.
"""
import _hermetic  # noqa: F401
import threading
import unittest
from unittest.mock import patch

import test_p114 as p114
from agentj import browser, browser_cdp, browser_login as bl

CASE = "test_background_code_capture_neither_raises_nor_paints_the_window"


@unittest.skipUnless(p114.chrome_path(), "needs a Chromium (AGENTJ_TEST_CHROME)")
class BlankFirst(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = p114.RealBrowser.asyncSetUp

    def hold_login(self):
        """/login answers only from the second location() on; returns what location() reported."""
        seen, asked = [], threading.Event()
        handler = self.fx.srv.RequestHandlerClass
        get, location = handler.do_GET, browser_cdp.CDP.location

        def held(request):
            if request.path.startswith("/login"):
                asked.wait(30)
            get(request)

        def spy(cdp, session):
            seen.append(location(cdp, session))
            if len(seen) > 1:
                asked.set()
            return seen[-1]

        self.addCleanup(asked.set)
        self.enterContext(patch.object(handler, "do_GET", held))
        self.enterContext(patch.object(browser_cdp.CDP, "location", spy))
        return seen

    async def test_p114_case_waits_for_the_sign_in_page(self):
        seen = self.hold_login()
        await getattr(p114.RealBrowser, CASE)(self)
        self.assertEqual(seen[0], ("about:blank", "complete"))

    async def test_agentj_itself_keeps_waiting(self):
        """The product meets the same order and still gets the code: an owner's card is not lost."""
        seen = self.hold_login()
        cards = bl.LoginCards(p114.FakeElev(p114.FakeHost(self.st)))
        got = cards._open_and_capture(browser.runtime(self.st), bl.CHANNELS, self.fx.template())
        self.assertEqual(got["state"], "qr", got)
        got["cdp"].close()
        self.assertEqual(seen[0], ("about:blank", "complete"))
        self.assertTrue(browser_cdp.painted(got["png"]))


if __name__ == "__main__":
    unittest.main()
