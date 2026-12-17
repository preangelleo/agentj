"""A pre-existing shared Claude loses its Stop inventory on host restart, never the need for current proof."""
import _hermetic  # noqa: F401
import json
import os
import shlex
import sys
import time
import unittest
from unittest.mock import patch

import test_0313_owner_card_concurrency as rig
from test_f17 import enroll

from agentj import application_ingress, approval_material, shared_secret_request
from agentj.core import process_evidence
from agentj.core.process_evidence import now


@unittest.skipUnless(sys.platform == "linux", "shared harness subprocess with actual Unix peers")
class UpgradeStamp(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = rig.ConcurrentOwner.asyncSetUp
    end_native = rig.ConcurrentOwner.end_native
    review = rig.ConcurrentOwner.review
    begin = rig.ConcurrentOwner.begin
    queue_owner = rig.ConcurrentOwner.queue_owner
    native_record = rig.ConcurrentOwner.native_record
    native_exec = rig.ConcurrentOwner.native_exec
    note_safari_delivery = rig.ConcurrentOwner.note_safari_delivery
    secret_source_events = rig.ConcurrentOwner.secret_source_events
    start_channel = rig.ConcurrentOwner.start_channel
    wire_hook = rig.ConcurrentOwner.wire_hook
    secret_argv = rig.ConcurrentOwner.secret_argv
    secret_request = rig.ConcurrentOwner.secret_request

    async def reattach(self, source="resume"):
        enroll(self.st, self.phone)
        # The native pid predates the new host and the first trusted inventory has not arrived.
        self.host._nonowner_floor = now()
        self.agent.bg_known = None
        await self.start_channel()
        await self.wire_hook("SessionStart", source=source)
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)
        return {"tool_use_id": "reattached-main", "tool_name": "Bash", "prompt_id": self.agent.turn_prompt_id,
                "cwd": str(self.root), "tool_input": {"command": shlex.join(["agentj", *self.secret_argv()])}}

    def cards(self):
        return [event for _, event in self.events if event.get("t") == "elev"]

    async def check_main(self, source):
        event = await self.reattach(source)
        refused = await self.secret_request()
        self.assertEqual((refused["result"], refused["reason_code"]), ("refused", "background_nonowner_overlap"))
        self.assertFalse(self.cards())
        await self.wire_hook("PreToolUse", **event)
        receipt = await self.secret_request()
        self.assertEqual(receipt["result"], "native_pending", receipt)
        self.assertFalse(self.cards(), "A provisional receipt cannot publish a card")
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(receipt)})
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(receipt)})
        self.assertEqual(len(self.cards()), 1)
        self.assertFalse(self.host.elevate.cards[self.cards()[0]["id"]]["fut"].done())
        self.assertIsNone(self.agent.bg_known, "A successful tool call is not a trusted Stop")

    async def test_resume_before_first_stop(self):
        await self.check_main("resume")

    async def test_compact_before_first_stop(self):
        await self.check_main("compact")

    async def test_missing_stamp_during_handoff_still_refuses(self):
        event = await self.reattach()
        self.host._turn_started = None
        await self.wire_hook("PreToolUse", **event)
        self.assertEqual((await self.secret_request())["result"], "refused")
        self.assertEqual((await self.secret_source_events())[-1]["code"], "turn_stamp_missing")
        self.assertFalse(self.cards())

    async def test_native_proof_cannot_accept_a_guest_born_cli(self):
        event = await self.reattach()
        await self.wire_hook("PreToolUse", **event)
        application_ingress.open_span(self.host)
        self.assertEqual((await self.secret_request())["result"], "refused")
        self.assertFalse(self.cards())

    async def test_reattachment_with_clean_stop_keeps_normal_path(self):
        await self.reattach()
        await self.wire_hook("Stop", background_tasks=[], last_assistant_message="Completed")
        self.assertEqual(self.agent.bg_known, self.agent._generation())
        await self.begin()
        self.native_record(prompt_id="after-stop")
        self.agent.read_transcript()
        self.assertEqual((await self.secret_request())["result"], "pending")
        self.assertEqual(len(self.cards()), 1)

    async def test_guest_span_after_receipt_cancels_card(self):
        event = await self.reattach()
        await self.wire_hook("PreToolUse", **event)
        result = await self.secret_request()
        self.assertEqual(result["result"], "native_pending")
        application_ingress.open_span(self.host)
        application_ingress.close_span(self.host)
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(result)})
        self.assertFalse(self.cards())

    async def test_fresh_harness_needs_no_new_receipt(self):
        event = await self.reattach()
        self.host._nonowner_floor = now() - 10
        await self.wire_hook("PreToolUse", **event)
        self.assertEqual((await self.secret_request())["result"], "pending")
        self.assertEqual(len(self.cards()), 1)

    async def test_darwin_first_pretool_no_floor_then_revalidate_clock(self):
        event = await self.reattach()
        self.host.__dict__.pop("_nonowner_floor", None)
        epoch = time.time()
        pid = self.native.pid
        self.agent.session["procStart"] = time.strftime(process_evidence._LSTART, time.gmtime(epoch - 30))
        rows = {pid: (1, epoch - 30, "local"), os.getpid(): (1, epoch - 20, "host")}
        # Exercise the Darwin clocks, lazy host floor, UTC pin and per-hop birth checks.
        with patch.object(sys, "platform", "darwin"), patch.object(process_evidence, "darwin_row", rows.get):
            approval_material.turn_start(self.host, self.agent.cur_send)
            await shared_secret_request.observe(self.agent, dict(event, hook_event_name="PreToolUse",
                session_id=self.agent.session["sessionId"]), {})
            peer = pid + 10000
            rows[peer] = (pid, now(), "caller")
            proof, why = approval_material.probe_secret_source(approval_material.verified_secret_chat, self.host, peer)
            self.assertIsNone(proof)
            self.assertEqual(why, "background_nonowner_overlap")
            receipt = shared_secret_request.receipt(self.host, shared_secret_request._parse(event), peer)
            self.assertIsNotNone(receipt)
            self.assertEqual(receipt["result"], "native_pending")
            old_wall, continuous = self.host._clock_ref
            self.host._clock_ref = (old_wall - 5, continuous)
            await shared_secret_request.observe(self.agent, dict(event, hook_event_name="PostToolUse",
                session_id=self.agent.session["sessionId"], tool_response={"stdout": json.dumps(receipt)}), {})
            self.assertTrue(self.host._clock_step)
            self.assertFalse(self.cards())
