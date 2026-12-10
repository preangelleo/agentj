"""R-0081 security review r4 (评审纠正): the owner/peer check finishes before dedupe and the rate limit, so two identical
forwards racing a slow check are delivered once; registration asks systemctl only inside a confirmed owner turn."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import time
from unittest.mock import patch

from agentj import automation_grant, hook_service
from test_0315b_r0081_owner_channel import Base


class Race(Base):
    async def test_identical_forwards_racing_a_slow_peer_check_deliver_once(self):
        self.assertTrue((await self.register())["ok"])
        body, at = json.dumps({"text": "派单一次"}), time.time()

        def slow(host, who, sender):
            time.sleep(0.3)
            return True
        before = len(self.host.accepted)
        with patch.object(hook_service, "_owner_peer", slow):
            a, b = await asyncio.gather(self.forward(body=body, at=at), self.forward(body=body, at=at))
        self.assertEqual(len(self.host.accepted), before + 1, "one delivery, one owner turn")
        self.assertEqual(sorted(bool(r["answer"].get("duplicate")) for r in (a, b)), [False, True], (a, b))


class RegistrationOrder(Base):
    async def test_no_systemctl_outside_an_owner_turn(self):
        with patch.object(automation_grant, "owner_turn", return_value=False):
            res = await self.register()
        self.assertEqual(res.get("why"), "owner_turn")
        with patch.object(automation_grant, "context_refusal", return_value="goal"):
            res = await self.register()
        self.assertEqual(res.get("why"), "owner_turn")
        self.assertEqual(self.shows, [], "the sender unit's state is read only inside a confirmed owner turn")
        self.assertTrue((await self.register())["ok"])
        self.assertTrue(self.shows)


if __name__ == "__main__":
    import unittest
    unittest.main()
