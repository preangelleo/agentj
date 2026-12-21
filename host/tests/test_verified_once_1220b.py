"""Real device signatures against dummy native events. Never execute the request."""
import _hermetic  # noqa: F401
import asyncio
import unittest

from _p541_device import finish_phone_touch
from agentj import provenance, trust_taint
import test_autonomy_journeys_1219 as journeys
import test_p541_material as fixture
from test_p513b_summary import outbound_card


class NativeOnce(unittest.IsolatedAsyncioTestCase):
    """0.33.0 zero-intercept: harness hook calls never card, so the FORCE/CHARGE one-use tests are gone.
    asyncSetUp/signed stay as helpers (test_r0113_same_call borrows them)."""
    async def asyncSetUp(self):
        await fixture.Material.asyncSetUp(self)
        self.addAsyncCleanup(finish_phone_touch, self.host)
        self.host.agent_cfg = self.agent.cfg

    async def signed(self, coro, allow=True):
        self.sent.clear()
        task = asyncio.create_task(coro)
        self.addCleanup(task.cancel)
        card = await outbound_card(self, self.host, self.sent, task)
        self.assertTrue(card['passkey_required'])
        self.assertFalse(self.host.questions)
        await self.host._app(self.session, self.phone.answer(card, allow))
        return card['id'], await asyncio.wait_for(task, 3)


class LocalCompletion(journeys.Native):
    async def test_unowned_timer_is_not_owner_automation(self):
        # 0.33.0 zero-intercept: an unowned timer's harness call is the harness's to decide; no refusal, no card.
        with provenance.task_run(owner=False):
            result = await self.host.ask('Bash', {'command': journeys.DISPATCH}, _harness_permission=True)
            self.assertEqual(result['behavior'], 'allow')
            self.assertFalse(self.cards())

    async def test_external_before_completion(self):
        trust_taint.mark(self.agent, 'web')
        await self.begin()
        self.assertTrue(trust_taint.foreign_read(self.agent))
        await self.check('out', 'Bash', {'command': journeys.DISPATCH}, 'owner_remote', 'allow')
        self.assertFalse(self.cards())

    async def test_external_after_completion(self):
        await self.begin()
        self.assertFalse(trust_taint.foreign_read(self.agent))
        trust_taint.mark(self.agent, 'mail')
        await self.check('out', 'Bash', {'command': journeys.DISPATCH}, 'owner_remote', 'allow')
        self.assertFalse(self.cards())
