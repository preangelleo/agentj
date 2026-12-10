"""R-0084 review r1 MEDIUM-1, unstubbed: the overlap is set aside only for a shared Claude session whose own Stop
inventory is known for this generation and lists nothing but shell tasks (no sub-agent, nested, pending or open
foreground work, no overflow). Real native process lineage, real CLI socket, real proofs (no _direct_scope stub)."""
import _hermetic  # noqa: F401
import asyncio
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_0355_feedback_owner as fixture
from test_f17 import enroll

from agentj import application_ingress, approval_material


@unittest.skipUnless(sys.platform == "linux", "real Linux process lineage")
class SharedOverlapQueue(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.SharedFeedback.asyncSetUp
    end_native = fixture.SharedFeedback.end_native
    review = fixture.SharedFeedback.review
    send = fixture.SharedFeedback.send
    begin = fixture.SharedFeedback.begin
    queue_owner = fixture.SharedFeedback.queue_owner
    native_record = fixture.SharedFeedback.native_record
    native_exec = fixture.SharedFeedback.native_exec
    note_safari_delivery = fixture.SharedFeedback.note_safari_delivery
    note_main_background = fixture.SharedFeedback.note_main_background
    secret_request = fixture.SharedFeedback.secret_request
    signed, ticket = fixture.SharedFeedback.signed, fixture.SharedFeedback.ticket

    async def owner_turn_with_old_shell(self):
        enroll(self.st, self.phone)
        application_ingress.open_span(self.host)          # an earlier guest turn on this harness generation
        application_ingress.close_span(self.host)
        await self.begin()
        self.note_main_background()                       # its background shell is still running
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)

    def cards(self):
        return [obj for _, obj in self.events if obj.get("t") == "elev"]

    async def test_shell_only_overlap_queues_and_the_card_follows(self):
        try:
            from agentj import secret_queue
            self.enterContext(patch.object(secret_queue, "POLL", 0.02))
        except ImportError:
            pass
        await self.owner_turn_with_old_shell()
        result = await self.secret_request()
        self.assertEqual((result["result"], result.get("queue")), ("refused", "queued"), result)
        self.agent.bg_live.clear()                        # the shell ended
        for _ in range(200):
            if self.cards():
                break
            await asyncio.sleep(.02)
        card, = self.cards()
        self.assertFalse(self.host.elevate.cards[card["id"]]["fut"].done())   # waits for the owner

    async def test_unknown_inventory_is_not_queued(self):
        await self.owner_turn_with_old_shell()
        self.agent.bg_known = None                        # Claude Code has not listed this generation's work
        result = await self.secret_request()
        self.assertEqual(result["result"], "refused")
        self.assertEqual((result.get("reason_code"), result.get("queue")), ("background_nonowner_overlap", "not_queued"))
        self.assertFalse(self.cards())

    async def test_caller_born_in_a_guest_span_is_not_queued(self):
        await self.owner_turn_with_old_shell()
        started, trigger = self.root / "caller-started", self.root / "caller-go"
        request = {"t": "secret", "name": "TEST_REMOTE_CARD", "dest": "env:fixture.env#TEST_REMOTE_CARD",
                   "purpose": "Synthetic remote card", "cwd": str(self.root), "wait": 0.1}
        application_ingress.open_span(self.host)          # a guest message merged into this turn
        call = asyncio.ensure_future(self.native_exec({
            "python": "import json, sys, time, pathlib; from agentj.elevate import client_request; "
                      "from agentj.state import State; a = json.loads(sys.argv[1]); "
                      "pathlib.Path(a[0]).touch(); "
                      "[time.sleep(.02) for _ in iter(lambda: pathlib.Path(a[1]).exists(), True)]; "
                      "print(json.dumps(client_request(State(), a[2], timeout=5)))",
            "arg": json.dumps([str(started), str(trigger), request]),
        }))
        for _ in range(250):
            if started.exists():
                break
            await asyncio.sleep(.02)
        await asyncio.sleep(.1)
        application_ingress.close_span(self.host)
        await asyncio.sleep(.1)
        trigger.touch()
        code, output, err = await call
        self.assertEqual(code, 0, err)
        result = json.loads(output)
        self.assertEqual(result["result"], "refused")
        self.assertNotEqual(result.get("queue"), "queued")
        self.assertFalse(self.cards())

    async def test_rule_admits_only_a_known_shell_only_inventory(self):
        rule = getattr(approval_material, "_overlap_shells_only", None)
        self.assertTrue(callable(rule), "R-0084 r1: shell-only overlap rule missing")
        self.agent.bg_live = {"fixture-shell": "shell"}
        self.assertTrue(rule(self.agent))
        generation = (self.agent.session["pid"], self.agent.session["procStart"])
        for name, change, undo in (
            ("unknown", lambda: setattr(self.agent, "bg_known", None), lambda: setattr(self.agent, "bg_known", generation)),
            ("overflow", lambda: setattr(self.agent, "bg_overflow", generation), lambda: setattr(self.agent, "bg_overflow", None)),
            ("subagent", lambda: self.agent.bg_live.update(x="subagent"), lambda: self.agent.bg_live.pop("x")),
            ("pending", lambda: self.agent.sub_pending.append(("general-purpose", "x")), self.agent.sub_pending.clear),
            ("nested", lambda: self.agent.bg_nested.update(n="seen"), self.agent.bg_nested.clear),
            ("foreground", lambda: setattr(self.agent, "_foreground_open", lambda: 1),
             lambda: self.agent.__dict__.pop("_foreground_open")),
        ):
            with self.subTest(name):
                change()
                self.assertFalse(rule(self.agent))
                undo()
                self.assertTrue(rule(self.agent))
        self.assertFalse(rule(SimpleNamespace(session=None, bg_live={}, bg_known=None)))


if __name__ == "__main__":
    unittest.main()
