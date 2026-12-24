"""12-23 release of 0.33.3: phones that resumed in the first seconds of serve asked for the friends list (`fr_list`) before the
friends service had its keys. With a Same-owner friend on file that raised AttributeError and closed the phone's connection
(`bad_frame:AttributeError`), 0.33.2 and 0.33.3 alike. The list must be answered, and the friend must read as Same owner."""
import _hermetic  # noqa: F401
import asyncio
import unittest

from agentj import peer_service, report_actions
from unittest.mock import patch
from test_0304_any_signer import TwoHosts
from test_p71_peer_service import FakeNet, FakeSessions


class FriendsListDuringStart(TwoHosts):
    async def test_a_phone_that_asks_while_friends_start_gets_the_list(self):
        a, b = self.A, self.B
        row = {"nonce": "n1", "remote_nonce": "n2", "pub": "p1", "remote_pub": "p2", "token": "t", "echo": "t", "remote": "r"}
        with a.svc.store._edit("same-owner.json", {}) as rows:
            rows[b.id] = row
        with a.svc.store._edit("same-owner.json", {}) as rows:
            rows[b.id]["verified"] = a.svc.same_owner.challenge(b.id)
        self.assertTrue(a.svc.same_owner.active(b.id))
        await a.svc.stop()
        # the next serve start, held inside its first await, as on a slow disk
        svc = peer_service.PeerService(a.h, sessions=FakeSessions(), net_factory=FakeNet)
        a.h.peers = svc
        inside, go_on = asyncio.Event(), asyncio.Event()

        async def slow(_svc):
            inside.set()
            await go_on.wait()
        with patch.object(report_actions, "recover_replies", slow):
            start = asyncio.create_task(svc.start())
            await asyncio.wait_for(inside.wait(), 5)
            phone, s = a.phones["air"]
            a.sent.clear()
            await a.h._app(s, {"t": "fr_list", "r": "A" * 22})
            go_on.set()
            await asyncio.wait_for(start, 10)
        self.addAsyncCleanup(svc.stop)
        res = [m for m in (x[1] if isinstance(x, tuple) else x for x in a.sent) if m.get("t") == "fr_list_res"]
        self.assertEqual(len(res), 1)
        self.assertEqual([f["same_owner"] for f in res[0]["friends"]], ["active"])


del TwoHosts      # its own tests run in their own module

if __name__ == "__main__":
    unittest.main()
