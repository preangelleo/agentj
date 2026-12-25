"""0313-open, reversed by vr-cloud-owner-false-reject-1224: reading outside material does not take the owner's approval away.

0313-open refused a valid Face ID allow when the card's source had read support material (the old CONSTITUTION #537). The
2026-12-21 rule replaced it: Agent J only guards the connection and the fingerprint inside its own commands, and that
fingerprint is bound to the program, not to content or source. So a UV card asked after reading support material names the
owner's message and the owner's fingerprint resolves it; without the fingerprint nothing happens.
Real Host.ask → list_approval → signed phone answer (test_p541_material fixture); fake HOME only.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_p541_material as p541  # noqa: E402
from agentj import approval_offlist, approval_review as review, provenance  # noqa: E402

# 0.33.0 zero-intercept tunnel: a harness Bash call (the old `git push --force` vehicle) never opens a card; the UV card
# vehicle is one of Agent J's own UV commands (uv_list.COMMANDS).
UV_TOOL, FINGERPRINT = 'agentj api manage', {'summary': 'synthetic contract change'}
HEARTBEAT = approval_offlist._make('host_heartbeat', None, 'host')
SANDBOX = {'reason': 'synthetic: the sandbox blocked a write outside the project'}   # agent.py's ordinary card


class UVLaunder(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = p541.Material.asyncSetUp
    hook, command, read, cli_read, after = (p541.Material.hook, p541.Material.command, p541.Material.read,
                                            p541.Material.cli_read, p541.Material.after)

    async def material_child(self):
        """A sub-agent chain that has read support material."""
        output = await self.read()
        await self.after(output)
        await self.hook('PreToolUse', tool_name='Agent', tool_input={'subagent_type': 'worker'})
        await self.hook('SubagentStart', agent_id='first', agent_type='worker')
        return self.agent.child_approval_origins['first']

    async def card(self, origin, tool=UV_TOOL, inp=FINGERPRINT, **kw):
        with review.origin_scope(origin):
            task = asyncio.create_task(self.host.ask(tool, inp, **kw))
            for _ in range(200):
                if self.host.asks or task.done():
                    break
                await asyncio.sleep(.005)
        self.assertFalse(task.done(), 'a card is shown and waits for the phone')
        return task, next(iter(self.host.asks.values()))

    async def allow(self, ask, fingerprint=True):
        refused = len([m for _, m in self.sent if m.get('t') == 'answer_refused'])
        answer = self.phone.answer(self.host._ask_msg(ask, self.session), True)
        if not fingerprint:
            answer.pop('fa')
        await self.host._app(self.session, answer)
        return [m for _, m in self.sent if m.get('t') == 'answer_refused'][refused:]

    async def test_uv_card_after_reading_outside_material_takes_the_owners_fingerprint(self):
        task, ask = await self.card(await self.material_child())
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['channel'], source['verified'], source['suspicious']), ('phone', True, False))
        self.assertEqual([m['id'] for m in await self.allow(ask, fingerprint=False)], [ask.rid])
        self.assertFalse(ask.fut.done(), 'no fingerprint, no approval')
        self.assertEqual(await self.allow(ask), [])
        self.assertEqual(ask.fut.result()[:2], ('allow', self.phone.did))
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_same_uv_card_from_the_verified_owner_resolves(self):
        task, ask = await self.card(self.origin)
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['channel'], source['verified'], source['suspicious']), ('phone', True, False))
        self.assertEqual(await self.allow(ask), [])
        self.assertTrue(ask.fut.done())
        self.assertEqual(ask.fut.result()[:2], ('allow', self.phone.did))
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_heartbeat_uv_card_stays_approvable(self):
        turn = self.host.hist_add({'k': 'heartbeat', 'name': 'Agent J', 'text': '定时巡检'}, '', 'done')
        origin = review.remember(self.host, turn, provenance.system())
        with mock.patch.object(approval_offlist, 'source', return_value=HEARTBEAT):
            task, ask = await self.card(origin)
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['verified'], source['suspicious']), (False, True))
        self.assertEqual(await self.allow(ask), [])
        self.assertEqual(ask.fut.result()[:2], ('allow', self.phone.did))
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_ordinary_card_after_reading_outside_material_keeps_adr_uv_list(self):
        task, ask = await self.card(await self.material_child(), tool='SandboxOnce', inp=SANDBOX, batch=False)
        self.assertFalse(ask.require_passkey)
        self.assertTrue(getattr(ask, 'list_model', False))
        self.assertEqual(await self.allow(ask), [])
        self.assertTrue(ask.fut.done())
        self.assertEqual(ask.fut.result()[0], 'allow')
        await task


if __name__ == '__main__':
    unittest.main()
