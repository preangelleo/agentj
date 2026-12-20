"""vr-full-allow-zero-card-1220. One live UV card, no stale wire replay or shared grant."""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest

import test_p541_material as fixture
from _p541_device import finish_phone_touch
from agentj import approval_review, approvals, diskq
from test_p513b_summary import outbound_card, real_outbound
from test_vr_safety_native import FORCE, event


class NativeCardDelivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixture.Material.asyncSetUp(self)
        self.addAsyncCleanup(diskq.aflush)
        self.addAsyncCleanup(finish_phone_touch, self.host)
        real_outbound(self.host, self.session, self.sent)
        task = self.task = asyncio.create_task(self.agent.hook_event(event(FORCE)))
        self.addCleanup(task.cancel)
        self.card = await outbound_card(self, self.host, self.sent, task)
        self.assertTrue(self.card['passkey_required'])
        self.assertNotIn('delivery', self.card)  # compatibility path without delivery receipts
        self.ask = self.host.asks[self.card['id']]

    def delivered(self):
        return [frame['revision'] for _, frame in self.sent if frame.get('t') == 'ask']

    async def test_waiting_frame_cannot_reopen_an_answered_uv_card(self):
        async with self.host.send_lock:
            replay = asyncio.create_task(self.host.send_app(self.session, self.host._ask_msg(self.ask, self.session)))
            self.addCleanup(replay.cancel)
            await asyncio.sleep(0)
            self.assertFalse(replay.done())
            await asyncio.wait_for(self.host._answer(self.session, self.phone.answer(self.card, True)), 2)
            self.assertTrue(self.ask.fut.done())
        self.assertFalse(await asyncio.wait_for(replay, 2))
        self.assertEqual(await asyncio.wait_for(self.task, 2), {})  # no permissionDecision: allow
        self.assertEqual(self.delivered(), [self.card['revision']])
        rows = [r for r in approvals.read_log(self.st) if r['id'] == self.card['id']]
        self.assertEqual([(r['decision'], r['reason']) for r in rows], [('allow', 'device')])

    async def test_reopen_delivers_current_revision_only(self):
        # Reopening the live request rebinds its envelope without extending its deadline.
        approval_review.bind(self.host, self.ask, self.ask.review_origin)
        current = self.host._ask_msg(self.ask, self.session)
        self.assertNotEqual(current['revision'], self.card['revision'])
        self.assertFalse(await self.host.send_app(self.session, self.card))
        self.assertTrue(await self.host.send_app(self.session, current))
        self.assertEqual(self.delivered(), [self.card['revision'], current['revision']])
        await self.host._answer(self.session, self.phone.answer(current, False))
        result = await asyncio.wait_for(self.task, 2)
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
