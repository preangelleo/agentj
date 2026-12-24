"""vr-0334-integ1-1224: a friend's answer shows the owner's message as replied even when the receipts for it were lost."""
import _hermetic  # noqa: F401
import unittest

import test_p71_peer_service as p71


class ReplyWithoutReceipt(p71.TwoHosts):
    test_add_accept_and_talk = None

    async def test_the_answer_marks_the_message_replied(self):
        a, b = self.svcs
        await self.until(lambda: a.mbox_up and b.mbox_up)
        ok, why, _ = await a.write("fr_add", {"id": b.keys.id, "note": "A"})
        self.assertTrue(ok, why)
        await self.until(lambda: b.host.of("ask"))
        ask = b.host.of("ask")[0]
        did, sk = p71.device(b.host.st)
        self.assertTrue(b.answer(did, p71.sign_answer(b.host.st, did, sk, ask, True, "friend")))
        await self.until(lambda: a.store.get(b.keys.id) is not None)
        await self.until(lambda: not a.net.outbox_rows() and not b.net.outbox_rows())
        # a busy disk holds B's receipts until A has given that session up: they reach nobody, only the answer is sent again
        b.outbound_allowed = lambda fid, obj: obj.get("t") not in ("pack", "relay_state")
        b.sessions.push("reply", "OK", tokens=1)
        a.sessions.push("silent", "")
        res = await a.tell(b.keys.id, "Tuesday?")
        self.assertTrue(res["ok"], res)
        await self.until(lambda: any(i["dir"] == "in" for i in a.store.hist_page(b.keys.id)[0]))
        out = next(i for i in a.store.hist_page(b.keys.id)[0] if i["dir"] == "out")
        self.assertEqual(out["s"], "replied")


if __name__ == "__main__":
    unittest.main()
