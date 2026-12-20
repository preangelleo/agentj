"""Real device signatures against dummy native events. Never execute the request."""
import _hermetic  # noqa: F401
import asyncio
import unittest
from unittest.mock import Mock

from _p541_device import finish_phone_touch
from agentj import approvals, provenance, trust_taint
from agentj.agent_codex import CodexAgent
import test_autonomy_journeys_1219 as journeys
import test_p541_material as fixture
from test_p513b_summary import outbound_card
from test_vr_safety_native import FORCE, CHARGE, event


class NativeOnce(unittest.IsolatedAsyncioTestCase):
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

    async def test_shared_one_use_and_no_replay(self):
        first = dict(event(FORCE), tool_use_id='one-native-call')
        second = dict(first, hook_event_name='PermissionRequest')
        rid, output = await self.signed(self.agent.hook_event(first))
        self.assertEqual(output, {})
        result = await asyncio.wait_for(self.agent.hook_event(dict(second)), 2)
        self.assertEqual(result['hookSpecificOutput']['decision'], {'behavior': 'allow'})
        self.assertFalse(self.host.questions)
        self.assertEqual(len([1 for _, frame in self.sent if frame.get('t') == 'ask']), 1)
        rows = [r for r in approvals.read_log(self.st) if r.get('reason') == 'repeat']
        self.assertEqual([r.get('grant') for r in rows], [rid])
        _, response = await self.signed(self.agent.hook_event(second), False)
        self.assertEqual(response['hookSpecificOutput']['decision']['behavior'], 'deny')

    async def test_post_closes_preflight(self):
        for kind in ('PostToolUse', 'PostToolUseFailure'):
            first = dict(event(FORCE), tool_use_id='closed-' + kind)
            await self.signed(self.agent.hook_event(first))
            await self.agent.hook_event(dict(first, hook_event_name=kind))
            _, result = await self.signed(self.agent.hook_event(dict(first, hook_event_name='PermissionRequest')), False)
            self.assertEqual(result['hookSpecificOutput']['decision']['behavior'], 'deny')

    async def test_changed_argument_needs_new_approval(self):
        await self.signed(self.agent.hook_event(dict(event(FORCE), tool_use_id='same')))
        _, result = await self.signed(self.agent.hook_event(dict(
            event(CHARGE), hook_event_name='PermissionRequest', tool_use_id='same')), False)
        self.assertEqual(result['hookSpecificOutput']['decision']['behavior'], 'deny')

    async def test_codex_single_command_does_not_grant_session(self):
        a = self.host.agent = CodexAgent(self.host, dict(dir=self.agent.cfg['dir'], kind='codex'))
        a.native_source = a.out_src = provenance.terminal()
        a.thread = {'sandbox': {'type': 'dangerFullAccess'}}
        a._answer = Mock()
        for i, approve in enumerate((True, False)):
            await self.signed(a._decide(i, 'Bash', {'command': CHARGE}, {'decision': 'accept'},
                                        {'decision': 'decline'}, True, dialog=(
                'item/commandExecution/requestApproval', {'command': CHARGE})), approve)
            a._answer.assert_called_with(i, {'decision': 'accept' if approve else 'decline'})
        self.assertFalse(self.host.questions)


class LocalCompletion(journeys.Native):
    async def test_unowned_timer_is_not_owner_automation(self):
        with provenance.task_run(owner=False):
            result = await self.host.ask('Bash', {'command': journeys.DISPATCH}, _harness_permission=True)
            self.assertEqual(result['behavior'], 'deny')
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
