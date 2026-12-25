"""vr-0335-release-1225. A button tapped without a connection reaches the Agent later (`pend.held`): only while its message still
waits, or as this remote's own next answer to it — never after somebody else has dealt with it."""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest

import test_vr_pending_cards_1224 as cards


class HeldTap(cards.Base):
    TWO = "发吗？\n[发](reply:发)\n\n署名？\n[我](reply:我)"

    @staticmethod
    def later(host, seconds=60):
        for c in host.pend.claims.values():
            for by in c.get("by", {}).values():
                by[1] -= seconds

    async def tap(self, host, s, sent, a, text="发布", g="0", held=True, x=None):
        return await self.say(host, s, sent, x or cards.sid(), text=text, reply_to=a,
                              pend={"id": a, "g": g, **({"held": True} if held else {})})

    def test_its_message_still_waits(self):
        async def go():
            host, s, _, sent = self.boot()
            a, b = self.ask(host), self.ask(host)
            self.assertTrue((await self.tap(host, s, sent, a))["ok"])
            self.assertEqual((self.ids(host), len(host.agent.got)), ([b], 1), "the later question with the same words waits on")
        asyncio.run(go())

    def test_another_remote_was_first_a_minute_ago(self):
        async def go():
            for restart in (False, True):
                with self.subTest(restart=restart):
                    host, s, t, sent = self.boot()
                    a = self.ask(host)
                    self.assertTrue((await self.tap(host, t, sent, a, "先不发", held=False))["ok"])
                    self.later(host)
                    b, got = self.ask(host), len(host.agent.got)
                    if restart:
                        host.pend._save()
                        host, s, t, sent = self.boot()
                        got = len(host.agent.got)
                    self.assertEqual((await self.tap(host, s, sent, a))["why"], "settled")
                    self.assertEqual(len(host.agent.got), got, "the Agent does not hear it")
                    self.assertIn(b, self.ids(host))
                    self.assertTrue((await self.tap(host, s, sent, a, held=False))["ok"], "a tap made now is an ordinary message")
        asyncio.run(go())

    def test_dropped_or_taken_down_or_answered_in_words(self):
        async def go():
            for how in ("dismiss", "agent", "words"):
                with self.subTest(how):
                    host, s, t, sent = self.boot()
                    a = self.ask(host)
                    if how == "dismiss":
                        await host.pend.on_phone(t, {"t": "pend_done", "id": a, "how": "dismiss"})
                    elif how == "agent":
                        host.pend.on_ctl({"op": "done", "ids": [a]})
                    else:
                        self.assertTrue((await self.say(host, t, sent, cards.sid(), text="等我回来再说", reply_to=a))["ok"])
                    self.assertNotIn(a, self.ids(host))
                    got = len(host.agent.got)
                    self.assertEqual((await self.tap(host, s, sent, a))["why"], "settled")
                    self.assertEqual(len(host.agent.got), got)
        asyncio.run(go())

    def test_two_questions_on_one_page_both_tapped_offline(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host, self.TWO)
            self.assertTrue((await self.tap(host, s, sent, a, "发"))["ok"])
            self.assertTrue((await self.tap(host, s, sent, a, "我", g="1"))["ok"], "this remote's own second answer")
            self.assertEqual((await self.tap(host, t, sent, a, "我", g="1"))["why"], "settled")
            self.assertEqual(len(host.agent.got), 2)
        asyncio.run(go())

    def test_it_had_arrived_and_only_its_receipt_was_lost(self):
        async def go():
            host, s, _, sent = self.boot()
            a, x = self.ask(host), cards.sid()
            self.assertTrue((await self.tap(host, s, sent, a, held=False, x=x))["ok"])
            self.assertEqual((await self.tap(host, s, sent, a, x=x))["why"], "dup")
            self.assertEqual(len(host.agent.got), 1)
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
