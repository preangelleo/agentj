"""0.31.19 M4 code:remote-gone-tests-0319 (DECISION-0318-inspect-fail-1214; fix1 = main bfe69eb0b1, words only).

test_0319_remote_gone_words covers "A and B were never online". These add the other way the owner meets it: the card DID
reach a remote, that remote then went away before answering, and the other one is offline — sudo and plaza both must end
with 「遥控器已断开」 and the one-step retry; and with a remote still online the old timeout words stay. Real Host,
real Elevator / plaza_host + native frame (fixtures of test_0318_mvv48_ingress); fake HOME.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import unittest
from unittest import mock

import test_0318_mvv48_ingress as T
from agentj import application_ingress, elevate, humane, market, plaza_host
from test_0319_remote_gone_words import GONE, _own_tests_only
from test_l1 import _ready


@_own_tests_only
class SudoCardReachedThenGone(T.OfflineReminder):

    async def card_then(self, leave):
        card = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "remote gone after delivery", "cwd": self.tmp.name})
        with mock.patch.dict(elevate.TTL, {"sudo": 0.8}):
            task = asyncio.create_task(self.host.elevate.request(card))
            for _ in range(200):
                await asyncio.sleep(0.01)
                if any(o.get("t") == "elev" for _, o in self.sent):
                    break
            self.assertEqual([cid for cid, o in self.sent if o.get("t") == "elev"], [11], "A got the card")
            if leave:
                self.host._detach(11)
            return await asyncio.wait_for(task, 10)

    async def test_a_had_the_card_then_left_b_offline_says_remote_gone_and_retry(self):
        _ready(self.host, self.a, cid=11)
        res = await self.card_then(leave=True)
        self.assertEqual((res["result"], res.get("offline")), ("timeout", True), res)
        self.assertNotIn("code", res, "the command did not run")
        words = elevate._say(res)                    # what `agentj sudo` prints after "SUDO_RESULT: timeout — "
        for w in (GONE, "打开手机上的 Agent J", "重新运行这条命令", "disconnected", "run the same command again"):
            self.assertIn(w, words)

    async def test_a_still_online_keeps_the_timeout_words(self):
        _ready(self.host, self.a, cid=11)
        res = await self.card_then(leave=False)
        self.assertEqual(res["result"], "timeout", res)
        self.assertNotIn("offline", res)
        self.assertEqual(elevate._say(res), elevate.MSG["timeout"])


@unittest.skipUnless(T.LINUX, 'Linux /proc branch')
@_own_tests_only
class PlazaCardReachedThenGone(T.PlazaNative):

    def run_until_card(self, job, req, leave):
        writer = mock.Mock()
        writer.is_closing.return_value = False

        async def framed():
            with application_ingress.native(self.host, writer, b'{}', job, os.getuid()):
                return await plaza_host.handle(self.host, req, None, post=self.srv, get=self.srv.get)

        async def go():
            self.host._detach(11)                       # the sending remote A is gone; B (cid 12) gets the card
            task = asyncio.create_task(framed())
            for _ in range(600):
                await asyncio.sleep(0.005)
                if self.cards() or task.done():
                    break
            self.assertEqual(self.card_cids(), [12])
            if leave:
                self.host._detach(12)                   # B leaves without answering
            return await asyncio.wait_for(task, 10)
        self.host.ask_ttl = 2.0
        return asyncio.run(go())

    def test_b_had_the_card_then_left_says_remote_gone_and_retry(self):
        self.package()
        self.turn()
        res = self.run_until_card(self.spawn(), self.req(), leave=True)
        self.assertEqual(self.host._online_approvers(), set())
        self.assertEqual((res["ok"], res["rc"], res["why"]), (False, market.EXIT_PERMISSION, "remote_gone"), res)
        self.assertEqual(res["out"].rstrip("\n"), market._perm_refusal("demo-flow", {"why": "remote_gone"}))
        for w in (GONE, "打开手机上的 Agent J", "再说一次", "disconnected", "ask again"):
            self.assertIn(w, res["out"])
        self.assertFalse(self.installed(), "nothing installed")

    def test_b_online_and_silent_keeps_timeout(self):
        self.package()
        self.turn()
        res = self.run_until_card(self.spawn(), self.req(), leave=False)
        self.assertEqual(res["why"], "timeout", res)
        self.assertNotIn(GONE, res["out"])


class ShortWords(unittest.TestCase):
    def test_plaza_short_label_and_both_languages(self):
        self.assertEqual(plaza_host.SHORT["remote_gone"], ("遥控器已断开", "remote disconnected"))
        self.assertIn(GONE, humane.template("plaza.install.remote_gone", "zh"))
        self.assertIn("remote disconnected", humane.template("plaza.install.remote_gone", "en"))


if __name__ == "__main__":
    unittest.main()
