"""The source of a card is shown, never judged (vr-cloud-pickup-source-1224; the 0313-open refusal of external material,
CONSTITUTION #537, was retired 2026-12-21).

A UV card opens only with this request's own signature and fingerprint, whatever its source: external material, the
verified owner or a heartbeat. The recorded source stays as it was; approving never turns it into the owner's.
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
MARKERS = ('material_unknown', 'material_ref', 'trigger_record', 'external_message_id', 'authorization_origin')


def material(source):
    """The external-material markers, spelled out here so the non-refusal cases do not need the fix to run."""
    return source.get('role') in ('unknown_external', 'external_advice') or any(source.get(k) for k in MARKERS)


SANDBOX = {'reason': 'synthetic: the sandbox blocked a write outside the project'}   # agent.py's ordinary card


class UVLaunder(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = p541.Material.asyncSetUp
    hook, command, read, cli_read, after = (p541.Material.hook, p541.Material.command, p541.Material.read,
                                            p541.Material.cli_read, p541.Material.after)

    async def material_child(self):
        """A sub-agent chain that has read support material (envelope role external_advice + material_ref)."""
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

    async def allow(self, ask):
        refused = len([m for _, m in self.sent if m.get('t') == 'answer_refused'])
        await self.host._app(self.session, self.phone.answer(self.host._ask_msg(ask, self.session), True))
        return [m for _, m in self.sent if m.get('t') == 'answer_refused'][refused:]

    async def test_uv_card_from_external_material_needs_and_accepts_the_owner_face_id(self):
        task, ask = await self.card(await self.material_child())
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['channel'], source['role']), ('support', 'external_advice'))
        self.assertTrue(material(source))
        bare = self.phone.answer(self.host._ask_msg(ask, self.session), True)
        bare.pop('fa')
        await self.host._app(self.session, bare)
        self.assertFalse(ask.fut.done(), 'a signature without the fingerprint opens nothing')
        self.assertEqual(await self.allow(ask), [])
        self.assertEqual(ask.fut.result()[:2], ('allow', self.phone.did))
        self.assertTrue(material(ask.envelope['source']), 'the recorded source does not change')
        self.assertFalse(ask.envelope['source']['verified'])
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_same_uv_card_from_the_verified_owner_resolves(self):
        task, ask = await self.card(self.origin)
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['channel'], source['verified'], source['suspicious']), ('phone', True, False))
        self.assertFalse(material(source))
        self.assertEqual(await self.allow(ask), [])
        self.assertTrue(ask.fut.done())
        self.assertEqual(ask.fut.result()[:2], ('allow', self.phone.did))
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_heartbeat_uv_card_suspicious_without_material_stays_approvable(self):
        turn = self.host.hist_add({'k': 'heartbeat', 'name': 'Agent J', 'text': '定时巡检'}, '', 'done')
        origin = review.remember(self.host, turn, provenance.system())
        with mock.patch.object(approval_offlist, 'source', return_value=HEARTBEAT):
            task, ask = await self.card(origin)
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['verified'], source['suspicious']), (False, True))
        self.assertFalse(material(source))
        self.assertEqual(await self.allow(ask), [])
        self.assertEqual(ask.fut.result()[:2], ('allow', self.phone.did))
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_ordinary_card_from_external_material_keeps_adr_uv_list(self):
        task, ask = await self.card(await self.material_child(), tool='SandboxOnce', inp=SANDBOX, batch=False)
        source = ask.envelope['source']
        self.assertFalse(ask.require_passkey)
        self.assertTrue(getattr(ask, 'list_model', False))
        self.assertTrue(material(source))
        self.assertEqual(await self.allow(ask), [])           # ADR-uv-list: the source is shown, not refused
        self.assertTrue(ask.fut.done())
        self.assertEqual(ask.fut.result()[0], 'allow')
        await task


class Predicate(unittest.TestCase):
    def test_no_source_predicate_is_left(self):
        from agentj import approval_special
        for name in ('external_material', 'pickup_source_allowed'):
            self.assertFalse(hasattr(approval_special, name), name)


if __name__ == '__main__':
    unittest.main()
