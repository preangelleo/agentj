"""0.31.19 · st_Mvv48 item 2b (independent inspection vr-0318-plan-build-1214 FAIL; Jarvis ruling DECISION-0318-inspect-fail-1214).

The owner sends from remote A, A goes away (dev_gone) and remote B is offline too. The card for a high-risk step reaches
nobody and expires. The refusal the Agent (and so the owner) reads used to say only "the card expired" / "nobody answered
on the phone". It now says 「遥控器已断开」 and gives the one-step retry. Words only: the decision (deny, nothing runs, no
card to a device that is not there) is unchanged, and with B online but silent the old timeout words stay.

Both paths with nobody online, real code end to end (fake HOME): plaza install via a real native frame + Host.ask, and a
sudo card via Elevator.request.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from unittest import mock

import test_0318_mvv48_ingress as T
from agentj import elevate, humane, market

GONE = "遥控器已断开"


def _own_tests_only(cls):
    """Reuse the 0318 fixtures, not their test methods (those run in test_0318_mvv48_ingress)."""
    for base in cls.__mro__[1:]:
        for name in vars(base):
            if name.startswith("test_") and name not in vars(cls):
                setattr(cls, name, None)
    return cls


def _both_gone(case):
    """Detach A (the sender, cid 11) and B (cid 12) inside the request's loop, the way run_native detaches A alone."""
    orig = case.host._detach
    case.host._detach = lambda cid: (orig(11), orig(12))
    case.addCleanup(setattr, case.host, "_detach", orig)


@unittest.skipUnless(T.LINUX, 'Linux /proc branch')
@_own_tests_only
class PlazaNobodyOnline(T.PlazaNative):

    def test_sender_gone_and_b_offline_refusal_says_remote_gone_and_how_to_retry(self):
        self.package()
        self.turn()
        _both_gone(self)
        res = self.run_native(self.spawn(), self.req(), detach=11)
        self.assertEqual(self.host._online_approvers(), set())
        self.assertEqual((res["ok"], res["rc"], res["why"]), (False, market.EXIT_PERMISSION, "remote_gone"), res)
        zh, en = humane.template("plaza.install.remote_gone", "zh"), humane.template("plaza.install.remote_gone", "en")
        self.assertEqual(res["out"].rstrip("\n"), zh + " / " + en)
        self.assertIn(GONE, zh)
        self.assertIn("打开手机上的 Agent J", zh)
        self.assertIn("再说一次", zh)
        self.assertIn("disconnected", en)
        self.assertIn("ask again", en)
        self.assertEqual((self.card_cids(), self.installed()), ([], False), "no device got a card, nothing installed")

    def test_b_online_but_silent_keeps_the_timeout_words(self):
        self.package()
        self.turn()
        res = self.run_native(self.spawn(), self.req(), detach=11)    # A goes, B stays online and does not answer
        self.assertEqual(res["why"], "timeout", res)
        self.assertNotIn(GONE, res["out"])
        self.assertEqual(self.card_cids(), [12])
        self.assertFalse(self.installed())


@_own_tests_only
class SudoNobodyOnline(T.OfflineReminder):

    async def run_sudo(self):
        card = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "remote gone test", "cwd": self.tmp.name})
        with mock.patch.dict(elevate.TTL, {"sudo": 0.6}):
            return await asyncio.wait_for(self.host.elevate.request(card), 10)

    async def test_nobody_online_refusal_says_remote_gone_and_how_to_retry(self):
        res = await self.run_sudo()                     # A and B paired, neither connected
        self.assertEqual((res["result"], res.get("outcome")), ("timeout", "timeout"), res)
        self.assertNotIn("code", res, "the command did not run")
        words = elevate._say(res)
        self.assertIn(GONE, words)
        self.assertIn("打开手机上的 Agent J", words)
        self.assertIn("重新运行这条命令", words)
        self.assertIn("disconnected", words)
        self.assertIn("run the same command again", words)
        self.assertEqual([o for _, o in self.sent if o.get("t") == "elev"], [], "no device got the card")

    async def test_b_online_but_silent_keeps_the_timeout_words(self):
        T._ready(self.host, self.b, cid=12)
        res = await self.run_sudo()
        self.assertEqual(res["result"], "timeout", res)
        self.assertEqual(elevate._say(res), elevate.MSG["timeout"])
        self.assertNotIn(GONE, elevate._say(res))


class Words(unittest.TestCase):

    def test_within_limits_listed_and_said_by_secret_cards_too(self):
        key = "plaza.install.remote_gone"
        self.assertLessEqual(len(humane.template(key, "zh")), humane.DATA["limits"]["zh"])
        self.assertLessEqual(len(humane.template(key, "en")), humane.DATA["limits"]["en"])
        self.assertIn("remote_gone", market.REFUSALS)
        self.assertIn(GONE, elevate.MSG["remote_gone"])
        # secret cards say it too since 0.33.5, in their own words: there is no command that did not run
        self.assertEqual(elevate._say({"result": "timeout", "offline": True}, "secret"), elevate.SECRET_MSG["remote_gone"])
        self.assertEqual(elevate._say({"result": "timeout"}, "secret"), elevate.SECRET_MSG["timeout"])
        self.assertIn(GONE, elevate.SECRET_MSG["remote_gone"])


if __name__ == "__main__":
    unittest.main()
