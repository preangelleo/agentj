"""vr-0335-integ2-1225. A bot registration the cloud refuses (409, 403, 404 …) is asked again less and less often, up to
once an hour; before, a refusal cleared the wait and every loop asked again: one test host sent 200,000 requests a day.
The owner's own change (name, on / off, saving again) and a new account link are asked at once. The real loop runs; only
the HTTPS call, the clock and the link are stand-ins."""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from unittest import mock

import test_audit1122_bots_rereg as rereg
from agentj import cloud
from agentj.bots import runtime as rt

NO = (409, {"error": "name_unavailable"})
REAL_SLEEP = asyncio.sleep


class Refused(rereg.Removed):
    for _n in [n for n in dir(rereg.Removed) if n.startswith("test_")]:
        locals()[_n] = None                       # only the fixture is used here
    del _n

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.link = {"host_id": "h", "linked_at": 1}
        self.answer = NO
        self.at = []

    def post_json(self, url, payload, *a, **k):
        super().post_json(url, payload)
        self.at.append(self.clock.now)
        return self.answer

    async def spend(self, r, seconds):
        """The loop runs for so many seconds of the stand-in clock; how many requests it sent."""
        before, end = len(self.posts), self.clock.now + seconds
        r.stopping = False

        async def sleep(s, *_):
            self.clock.now += s
            if self.clock.now >= end:
                r.stopping = True
            await REAL_SLEEP(0)
        with mock.patch.object(rt, "time", self.clock), mock.patch.object(rt.asyncio, "sleep", sleep), \
                mock.patch.object(cloud, "read_cloud", lambda st: self.link), \
                mock.patch.object(cloud, "api_url", lambda st, *a, **k: "https://api.invalid"), \
                mock.patch.object(cloud, "post_json", self.post_json):
            await r.run()
        return len(self.posts) - before

    async def test_refusals_are_asked_less_and_less_often(self):
        for code in (409, 403, 404, 402, 400):
            with self.subTest(code=code):
                self.answer = (code, {"error": "no"})
                self.store.save(self.bid, self.store.get(self.bid))
                r = self.runtime()
                n = await self.spend(r, 3600)
                self.assertLessEqual(n, 12, "requests in the first hour")
                self.assertGreaterEqual(n, 5, "and it does go on asking")
                self.at.clear()
                self.assertIn(await self.spend(r, 6 * 3600), range(4, 9), "later about one an hour")
                gaps = [b - a for a, b in zip(self.at, self.at[1:])]
                self.assertLessEqual(max(gaps), 3700, "never much more than an hour apart")

    async def test_an_outage_before_it_does_not_count(self):
        self.answer = (503, {})
        r = self.runtime()
        await self.spend(r, 600)
        self.answer = NO
        self.assertGreaterEqual(await self.spend(r, 130), 4, "the first refusals are a few seconds apart, whatever came before")

    async def test_a_busy_answer_between_two_refusals_does_not_start_over(self):
        r = self.runtime()
        await self.spend(r, 3 * 3600)
        self.answer = (429, {"retry_after": 5})
        await self.spend(r, 3700)
        self.answer = NO
        self.assertLessEqual(await self.spend(r, 3600), 3)

    async def test_a_bot_that_is_on_does_not_ask_more(self):
        self.store.save(self.bid, {**self.store.get(self.bid), "enabled": True})
        self.assertLessEqual(await self.spend(self.runtime(), 3600), 12, "its relay loop shares the same wait")

    async def test_the_owners_change_is_asked_at_once(self):
        r = self.runtime()
        await self.spend(r, 3 * 3600)
        self.assertEqual(await self.spend(r, 60), 0, "in the long wait")
        for change in ({"slug": "another-name"}, {"enabled": True}, {"enabled": False}, {}):
            with self.subTest(change=change):
                self.store.save(self.bid, {**self.store.get(self.bid), **change})
                self.assertGreaterEqual(await self.spend(r, 4), 1)
                await self.spend(r, 3 * 3600)
        self.store.save(self.bid, {**self.store.get(self.bid), "slug": "free-name"})
        self.answer = (200, {"ok": True, "host_ticket": {"claim": {}}})
        self.assertEqual(await self.spend(r, 4), 1)
        self.assertIn(await self.spend(r, 600), range(9, 12), "accepted: once a minute as ever")

    async def test_a_new_account_link_or_seat_is_asked_at_once(self):
        r = self.runtime()
        await self.spend(r, 3 * 3600)
        self.link = {"host_id": "h2", "linked_at": 2}
        self.assertGreaterEqual(await self.spend(r, 4), 1)
        await self.spend(r, 3 * 3600)
        r.host.seat_refusal = lambda feature=None: "unpaid"
        self.assertEqual(await self.spend(r, 60), 0)
        r.host.seat_refusal = lambda feature=None: None
        self.assertGreaterEqual(await self.spend(r, 4), 1)

    async def test_busy_and_broken_answers_wait_as_before(self):
        self.answer = (429, {"retry_after": 120})
        r = self.runtime()
        self.assertEqual(await self.spend(r, 60), 1, "the time the server named")
        self.store.save(self.bid, {**self.store.get(self.bid), "slug": "another-name"})
        self.assertEqual(await self.spend(r, 50), 0, "a change does not cut that short")
        self.assertEqual(await self.spend(r, 14), 1)
        self.answer = (503, {})
        await self.spend(r, 600)
        self.assertIn(await self.spend(r, 3600), range(55, 65), "an outage: at most a minute apart")


if __name__ == "__main__":
    unittest.main()
