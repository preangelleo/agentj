"""0313-open (Jarvis standing decision, regression → fix): a fresh UV never launders external material (CONSTITUTION #537).

At 7aa5df0687 `Host._answer` refused a v2 allow whose envelope source was unverified / suspicious (`unverified_trigger`).
9c5ed9badc (ADR-uv-list, merged 230e3d150f) exempted every `list_model` ask from that check — intended for ordinary
cards ("source labels only shown"), but it also let a paired device's Face ID approve a UV card (UV list / fingerprint
list) whose source is external material. The restoration is narrow: refused only when the card requires UV AND the
envelope source carries external-material markers (approval_special.external_material); a verified owner source and a
heartbeat (suspicious, no material) keep approving; an ordinary non-UV card keeps the ADR-uv-list behaviour.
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

    async def test_uv_card_from_external_material_refuses_a_valid_face_id_allow(self):
        task, ask = await self.card(await self.material_child())
        source = ask.envelope['source']
        self.assertTrue(ask.require_passkey)
        self.assertEqual((source['channel'], source['role']), ('support', 'external_advice'))
        self.assertTrue(material(source))
        refusals = await self.allow(ask)
        self.assertFalse(ask.fut.done(), 'CONSTITUTION #537: a fingerprint never launders the source')
        self.assertEqual([m['why'] for m in refusals], ['unverified_trigger'])
        self.assertEqual(refusals[0]['id'], ask.rid)
        ask.fut.set_result(('deny', None, None, None))
        self.assertEqual((await task)['behavior'], 'deny')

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
        task, ask = await self.card(await self.material_child(), tool='SandboxOnce', inp=SANDBOX, batch=False,
                                    always_ask=True)
        source = ask.envelope['source']
        self.assertFalse(ask.require_passkey)
        self.assertTrue(getattr(ask, 'list_model', False))
        self.assertTrue(material(source))
        self.assertEqual(await self.allow(ask), [])           # ADR-uv-list: the source is shown, not refused
        self.assertTrue(ask.fut.done())
        self.assertEqual(ask.fut.result()[0], 'allow')
        await task


class Predicate(unittest.TestCase):
    def test_external_material_is_exactly_the_pickup_refusal_clause(self):
        from agentj import approval_special
        owner = {'channel': 'phone', 'verified': True, 'suspicious': False, 'message_id': 3}
        heartbeat = {'channel': 'heartbeat', 'verified': False, 'suspicious': True, 'message_id': 4}
        cases = [owner, heartbeat, {'channel': 'unknown', 'message_id': None, 'root_message_id': None,
                                    'trigger_message_id': None, 'root': {}}]
        cases += [{**owner, 'role': role} for role in ('unknown_external', 'external_advice', 'owner')]
        cases += [{**owner, key: 'x'} for key in MARKERS] + [{**owner, key: ''} for key in MARKERS]
        for src in cases:
            with self.subTest(src=src):
                self.assertEqual(approval_special.external_material(src), bool(material(src)))
                if material(src):          # pickup_source_allowed unchanged: still refuses every material source
                    self.assertFalse(approval_special.pickup_source_allowed(src))
        self.assertTrue(approval_special.pickup_source_allowed(owner))
        self.assertFalse(approval_special.pickup_source_allowed(heartbeat))


if __name__ == '__main__':
    unittest.main()
