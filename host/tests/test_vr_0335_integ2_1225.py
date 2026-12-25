"""vr-0335-integ2-1225. 「另一台设备已经回过这一条」 only for two remotes that tap at the same time; a removal that fails takes back
what it added itself and never writes an empty list; what was said before 「全停」 does not run after it is lifted."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from agentj import compose, elevate, say_path, state
from agentj.state import State
import test_0318_mvv48_ingress as ingress
import test_vr_cloud_send_fast_1224 as fast
import test_vr_pending_cards_1224 as cards
from test_l1 import Phone


class AnotherRemoteLater(cards.Base):
    """The other remote's tap: refused while both can not know of each other, an ordinary message after that."""

    @staticmethod
    def later(host, seconds=6):
        for c in host.pend.claims.values():
            for by in c.get("by", {}).values():
                by[1] -= seconds

    async def tap(self, host, s, sent, a, text="发布", g="0"):
        return await self.say(host, s, sent, cards.sid(), text=text, reply_to=a, pend={"id": a, "g": g})

    def test_at_the_same_time_once_later_as_ever(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            self.assertTrue((await self.tap(host, s, sent, a))["ok"])
            self.assertEqual((await self.tap(host, t, sent, a, "先不发"))["why"], "settled")
            self.later(host, 4)
            self.assertEqual((await self.tap(host, t, sent, a, "先不发"))["why"], "settled", "4 s after it")
            self.later(host, 2)
            self.assertTrue((await self.tap(host, t, sent, a, "先不发"))["ok"], "6 s after it")
            self.assertEqual(len(host.agent.got), 2)
            self.assertEqual(self.ids(host), [], "answered stays answered")
            self.assertEqual((await self.tap(host, s, sent, a))["why"], "settled", "now that one was the last tap")
            self.later(host)
            self.assertTrue((await self.tap(host, s, sent, a))["ok"])
        asyncio.run(go())

    def test_a_tap_that_came_at_the_same_time_stays_that_when_its_page_sends_it_again(self):
        async def go():
            for how in ("told to ask again", "the answer to it was lost"):
                with self.subTest(how):
                    host, s, t, sent = self.boot()
                    a, x, y = self.ask(host), cards.sid(), cards.sid()
                    tag = {"id": a, "g": "0"}
                    key = host.pend.begin(s.device, x, tag)[1]
                    if how == "told to ask again":
                        self.assertEqual(host.pend.begin(t.device, y, tag)[0], "too_many", "the first is still on its way in")
                    host.pend.finish(tag, key, True, 7, s.device, x)
                    if how != "told to ask again":
                        self.assertEqual(host.pend.begin(t.device, y, tag)[0], "settled")
                    self.later(host)                                   # outbox.js RETRY_MS: the same tap comes again 5 s later
                    self.assertEqual(host.pend.begin(t.device, y, tag), ("settled", None))
                    self.assertIsNone(host.pend.begin(t.device, cards.sid(), tag)[0], "a new tap is an ordinary message")
        asyncio.run(go())

    def test_a_tap_that_waited_for_one_that_never_arrived_is_taken(self):
        async def go():
            host, s, t, sent = self.boot()
            a, x, y = self.ask(host), cards.sid(), cards.sid()
            tag = {"id": a, "g": "0"}
            key = host.pend.begin(s.device, x, tag)[1]
            self.assertEqual(host.pend.begin(t.device, y, tag)[0], "too_many")
            host.pend.finish(tag, key, False, None, s.device, x)
            self.assertEqual(host.pend.begin(t.device, y, tag), (None, key))
        asyncio.run(go())

    def test_the_time_goes_on_over_a_restart(self):
        async def go():
            host, s, t, sent = self.boot()
            a, b = self.ask(host), self.ask(host)
            for x in (a, b):
                self.assertTrue((await self.tap(host, s, sent, x))["ok"])
            host, s, t, sent = self.boot()
            self.assertEqual((await self.tap(host, t, sent, a))["why"], "settled")
            self.later(host)
            host.pend._save()
            host, s, t, sent = self.boot()
            self.assertTrue((await self.tap(host, t, sent, a))["ok"])
        asyncio.run(go())

    def test_typed_words_count_from_when_they_were_sent(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            self.assertTrue((await self.say(host, s, sent, cards.sid(), reply_to=a))["ok"])
            self.assertEqual((await self.tap(host, t, sent, a))["why"], "settled")
            self.later(host)
            self.assertTrue((await self.tap(host, t, sent, a))["ok"])
        asyncio.run(go())

    def test_the_later_tap_is_lost_and_the_first_answer_stands(self):
        async def go():
            for how in ("refused", "never handed over", "withdrawn"):
                with self.subTest(how):
                    host, s, t, sent = self.boot()
                    a, x = self.ask(host), cards.sid()
                    tag = {"id": a, "g": "0"}
                    first = (await self.tap(host, s, sent, a))["turn"]
                    self.later(host)
                    if how == "refused":
                        self.assertIsNone(host.pend.begin(t.device, x, tag)[0])
                        host.pend.finish(tag, f"{a}:0", False, None, t.device, x)
                    else:
                        turn = (await self.say(host, t, sent, x, reply_to=a, pend=tag))["turn"]
                        if how == "withdrawn":
                            host.hist_update(turn, end="stopped", card={"withdrawn": True})
                        else:
                            host.pend.unheard(t.device, x, turn)
                    self.assertNotIn(a, self.ids(host))
                    self.assertNotIn(a, self.ids(self.boot()[0]), "and after a restart")
                    self.assertIsNone(host.pend.begin(s.device, cards.sid(), tag)[0], "a tap that never came holds nobody up")
                    host.pend.unheard(s.device, None, first)
                    self.assertNotIn(a, self.ids(host), "that last one is still on its way in")
        asyncio.run(go())

    def test_both_are_lost_and_it_waits_again(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            first = (await self.tap(host, s, sent, a))["turn"]
            self.later(host)
            second = (await self.tap(host, t, sent, a))["turn"]
            for turn in (first, second):
                self.assertEqual(self.ids(host), [])
                host.pend.unheard(None, None, turn)
                host.hist_update(turn, end="failed", card={})
            self.assertEqual(self.ids(host), [a])
            self.assertEqual(self.ids(self.boot()[0]), [a])
        asyncio.run(go())

    def test_a_restart_cuts_the_later_tap_off(self):
        async def go():
            host, s, t, sent = self.boot()
            a, x = self.ask(host), cards.sid()
            await self.tap(host, s, sent, a)
            self.later(host)
            with mock.patch.object(host.pend, "finish"):
                turn = (await self.say(host, t, sent, x, reply_to=a, pend={"id": a, "g": "0"}))["turn"]
            host, s, t, sent = self.boot()
            self.assertEqual(self.ids(host), [])
            self.assertEqual(host.pend.claims[f"{a}:0"]["sids"][x], turn, "its page is found again by its remote")
        asyncio.run(go())


class Removal(fast.Told):
    def full(self):
        return mock.patch.object(state, "_write_private", side_effect=OSError(28, "No space left on device"))

    async def test_it_takes_back_only_what_it_added(self):
        for gone_before in (True, False):
            with self.subTest(gone_before=gone_before):
                ph = Phone(self.st)
                if gone_before:                                        # removed in the account page, and the disk refused that too
                    with self.assertRaises(OSError), self.st.denied({ph.did}):
                        raise OSError(28, "full")
                with self.full(), self.assertRaises(OSError):
                    await self.h.revoke(ph.did)
                self.assertEqual(self.st.is_allowed(ph.pub), not gone_before)

    async def test_an_unreadable_journal_never_empties_the_list(self):
        other = Phone(self.st)
        with self.assertRaises(OSError), self.st.denied({self.ph.did}):
            raise OSError(28, "full")
        before = self.st.devices_path.read_bytes()
        journal = self.st.root / "credential_revocations.json"
        journal.write_text("{")
        with self.assertRaises((OSError, ValueError)):
            self.st.remove_device(self.ph.did)
        self.assertEqual(self.st.devices_path.read_bytes(), before)
        journal.unlink()
        self.assertTrue(self.st.remove_device(self.ph.did))
        self.assertEqual(list(json.loads(self.st.devices_path.read_text())), [other.did])
        self.assertTrue(State(self.st.root).is_allowed(other.pub))


class SaidBeforeTheStop(fast.Told):
    LONG = "把昨天的报告整理好发给我，顺便列出三个要点和主要风险"      # long enough to count as a re-send

    def setUp(self):
        super().setUp()
        self.h.agent.halt, self.h.agent.status = mock.AsyncMock(return_value=False), "idle"

    async def stop_and_go(self):
        await self.h.do_estop("terminal", "终端")
        await self.h.do_resume("terminal", "终端")

    def told(self, x):
        send = self.h.sends.items[(self.ph.did, x)]
        return send.state, self.h.hist.get(send.turn)["end"], [o["s"] for _, o in self.sent if o.get("t") == "say_state" and o["sid"] == x and o["s"] == "failed"]

    async def test_it_waited_for_its_turn(self):
        x = cards.sid()
        async with say_path.turnstile(self.h):
            told = asyncio.create_task(self.say(x))
            await self.settle()
            self.assertTrue(self.answers(x)[0]["ok"], "the phone was told it arrived")
            await self.stop_and_go()
        await told
        self.assertEqual(self.h.agent.got, [])
        self.assertEqual(self.told(x), ("failed", "failed", ["failed"]))
        y = cards.sid()
        await self.say(y, "后来说的")
        self.assertEqual([s.sid for s in self.h.agent.got], [y], "what is said after it runs")

    async def test_the_same_words_sent_again_run(self):
        """Its answer was late (vr-0322), so the same words count as a re-send — of a message that never went on."""
        words, x, y = self.LONG, cards.sid(), cards.sid()
        with mock.patch("agentj.say_dedupe.LATE", 0):
            async with say_path.turnstile(self.h):
                told = asyncio.create_task(self.say(x, words))
                await self.settle()
                await self.stop_and_go()
            await told
            await self.say(y, words)
        self.assertEqual([s.sid for s in self.h.agent.got], [y])

    async def test_the_same_words_again_after_it_left_the_queue(self):
        """「全停」 empties the Agent's queue, or the owner took the message back: neither reached the Agent."""
        for way in ("stopped", "taken back"):
            with self.subTest(way), mock.patch("agentj.say_dedupe.LATE", 0):
                self.h.__dict__.pop("_say_dedupe", None)
                self.h.agent.got.clear()
                x, y, z = cards.sid(), cards.sid(), cards.sid()
                await self.say(x, self.LONG)
                send = self.h.agent.got.pop()
                if way == "stopped":
                    self.h.queue_dropped(send, "stopped")
                else:
                    self.assertEqual((await self.h.sends.cancel(self.ph.did, x))[0], "cancelled")
                await self.say(y, self.LONG)
                self.assertEqual([s.sid for s in self.h.agent.got], [y])
                self.h.agent.got[0].state = "delivered"
                await self.say(z, self.LONG)
                self.assertEqual([s.sid for s in self.h.agent.got], [y], "it has that one: a re-send stays a re-send")

    async def test_what_the_agent_has_or_will_have_is_never_run_twice(self):
        self.h._stops = 1
        for state, stops, unread in (("pending", 1, False), ("pending", 0, True), ("cancelled", 1, True), ("failed", 1, True),
                                     ("delivering", 0, False), ("delivered", 0, False), ("uncertain", 0, False)):
            with self.subTest(state=state, stopped_since=stops == 0):
                send = compose.Send(self.ph.did, cards.sid(), 7, state=state)
                send.stops = stops
                self.h.sends.items = {(send.device, send.sid): send}
                self.assertEqual(say_path.unread(self.h, self.ph.did, 7), unread)
                self.assertFalse(say_path.unread(self.h, "another", 7))
                self.assertFalse(say_path.unread(self.h, self.ph.did, 8), "no longer known: as before")

    async def test_the_same_words_again_while_the_first_still_waits(self):
        x, y = cards.sid(), cards.sid()
        with mock.patch("agentj.say_dedupe.LATE", 0):
            async with say_path.turnstile(self.h):
                told = asyncio.create_task(self.say(x, self.LONG))
                await self.settle()
                await self.stop_and_go()
                again = asyncio.create_task(self.say(y, self.LONG))
                await self.settle()
            await asyncio.gather(told, again)
        self.assertEqual([s.sid for s in self.h.agent.got], [y])

    async def test_the_stop_comes_while_it_is_prepared(self):
        x = cards.sid()
        self.h._model_set_flush = mock.AsyncMock(side_effect=self.stop_and_go)
        await self.say(x)
        self.assertEqual(self.h.agent.got, [])
        self.assertEqual(self.told(x), ("failed", "failed", ["failed"]))


for inherited in (Removal, SaidBeforeTheStop):                         # only its set-up is wanted here
    for name in [n for n in dir(fast.Told) if n.startswith("test_")]:
        setattr(inherited, name, None)
del inherited


class NoPhoneToAnswer(ingress.OfflineReminder):
    """What the Agent reads when a card reaches nobody says what to do next, in both languages, for both kinds of card."""

    for _n in [n for n in dir(ingress.OfflineReminder) if n.startswith("test_")]:
        locals()[_n] = None

    def card(self, kind):
        if kind == "sudo":
            return elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "words when nobody can answer", "cwd": self.tmp.name})
        return elevate.norm_secret({"name": "WORDS_KEY", "dest": "env:words.env#WORDS_KEY", "purpose": "words", "cwd": self.tmp.name}, self.st.root)

    async def ask(self, kind):
        with mock.patch.dict(elevate.TTL, {kind: .3}):
            return await asyncio.wait_for(self.host.elevate.request(self.card(kind)), 20)

    async def told(self, res, lang="zh"):
        """The message the Agent gets when the command that asked is gone already."""
        got, done = [], asyncio.get_running_loop().create_future()
        done.set_result(res)
        with mock.patch.object(self.host, "agent", SimpleNamespace(submit=got.append)), mock.patch.object(self.host, "lang", lang, create=True):
            self.host.elevate._secret_settled(done)
        send, = got
        return send.text

    async def test_no_paired_phone_says_how_to_pair_one(self):
        with mock.patch.object(self.host, "_approvers", return_value=[]):
            for kind in ("sudo", "secret"):
                res = await self.ask(kind)
                self.assertEqual(res["result"], "no_device")
                self.assertEqual(elevate._say(res, "secret" if kind == "secret" else ""),
                                 "没有能批准的已配对手机。运行 `agentj pair` 配对手机后再试。"
                                 "/ No paired phone that can approve. Run `agentj pair` to pair a phone, then try again.")

    async def test_a_key_card_with_every_phone_offline_says_so(self):
        words = ("遥控器已断开：现在没有遥控器在线，卡片没人填，已经过期，什么都没保存。打开手机上的 Agent J，再重新运行这条命令。"
                 "/ Remote disconnected: no remote is online, so the card expired unanswered and nothing was saved. "
                 "Open Agent J on your phone, then run the same command again.")
        res = await self.ask("secret")
        self.assertEqual(elevate._say(res, "secret"), words)
        self.assertEqual(elevate._say(elevate.read_results(self.st)[res["id"]], "secret"), words, "`agentj secret result` later")
        zh, en = await self.told(res), await self.told(res, "en")
        self.assertIn("WORDS_KEY 的密钥卡没人填，已经过期，什么都没保存。遥控器已断开，现在没有遥控器在线。"
                      "请主人打开手机上的 Agent J，再重新运行这条命令。", zh)
        self.assertIn("Nobody filled in the secret card for WORDS_KEY; it expired and nothing was saved. No remote is online. "
                      "Ask the owner to open Agent J on the phone, then run the same command again.", en)

    async def test_a_phone_that_is_there_and_silent_keeps_the_words_of_before(self):
        ingress._ready(self.host, self.b, cid=12)
        res = await self.ask("secret")
        self.assertEqual(elevate._say(res, "secret"), elevate.SECRET_MSG["timeout"])
        self.assertIn("WORDS_KEY 的密钥卡 10 分钟内没人填", await self.told(res))


if __name__ == "__main__":
    unittest.main()
