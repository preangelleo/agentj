"""vr-0332-integ2-1222 c: `agentj hook update` checks every field before it saves any of them."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from agentj import hooks
from test_p366_hooks import FakeOrders, run, svc, verified

WAKE = {"field": "action", "values": ["opened"]}
GOOD = {"wake": WAKE, "notify": "digest", "e2e": True, "name": "new name"}
AUTH = {"signed": "ts.body"}
OID = "o20261222-120000-abcd"


class UpdateIsAllOrNothing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.host, self.s = svc(self.tmp)

    def make(self, **spec):
        async def create():
            self.host.ask.return_value = {"behavior": "allow", "grant": {"device": "d"}}
            with verified():
                res = await self.s.cli({"t": "create", "hook": {"preset": "callback", "auth": AUTH, "target": "main", **spec}})
            await asyncio.gather(*self.s.cards)
            return res
        res = run(create())
        self.assertTrue(res["ok"], res)
        return self.s.store.get(res["hook"]["id"])

    def files(self):
        return {str(p.relative_to(self.tmp)): p.read_bytes() for p in Path(self.tmp).rglob("*")
                if p.is_file() and p.suffix == ".json"}

    def refused(self, h, bad, why, **req):
        memory, disk = json.dumps(h, sort_keys=True), self.files()
        self.assertTrue(any(h["id"].encode() in body for body in disk.values()), "the hook is on disk")
        res = run(self.s.cli({"t": "update", "id": h["id"], "set": {**GOOD, **bad}, **req}))
        self.assertEqual((res["ok"], res["why"]), (False, why), res)
        self.assertEqual(json.dumps(self.s.store.get(h["id"]), sort_keys=True), memory)
        self.assertEqual(self.files(), disk)

    def test_one_bad_field_saves_nothing(self):
        h = self.make(life="ttl")
        for bad, why in (({"note": "x" * (hooks.NOTE_MAX + 1)}, "too_long"), ({"target": "nowhere"}, "bad_target"),
                         ({"ip_allow": ["not an address"]}, "bad_ip"), ({"notify": "sometimes"}, "bad_notify"),
                         ({"notify_units": ["bad unit"]}, "bad_notify"), ({"wake": {"field": ""}}, "bad_wake")):
            with self.subTest(bad=list(bad)):
                self.refused(h, bad, why)

    def test_fields_the_hook_itself_rules_out_save_nothing(self):
        self.refused(self.make(life="resident"), {"ttl": "1d"}, "bad_life")
        self.refused(self.make(preset="github", life="ttl", auth={}), {}, "e2e_needs_hmac")

    def test_an_order_cannot_leave_half_an_update(self):
        self.s.orders = FakeOrders({OID: {"max": 2, "life": ["once", "ttl"]}})
        res = run(self.s.cli({"t": "create", "order": OID, "hook": {"preset": "callback", "auth": AUTH}}))
        self.assertTrue(res["ok"], res)
        h = self.s.store.get(res["hook"]["id"])
        self.refused(h, {"target": "main"}, "bad_target", order=OID)
        self.refused(h, {"life": "resident"}, "resident_needs_owner", order=OID)

    def test_control_the_same_good_fields_are_all_saved(self):
        h = self.make(life="ttl")
        res = run(self.s.cli({"t": "update", "id": h["id"], "set": {**GOOD, "note": "ok"}}))
        self.assertTrue(res["ok"], res)
        h = self.s.store.get(h["id"])
        self.assertEqual((h["wake"], h["notify"], h["e2e"], h["name"], h["note"]), (WAKE, "digest", True, "new name", "ok"))
        self.assertTrue(h["seal"]["pub"])


if __name__ == "__main__":
    unittest.main()
