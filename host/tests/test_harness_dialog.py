"""Chairman 12-18. Native IDs follow only a signed index on the unchanged request."""
import _hermetic  # noqa: F401
import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agentj import approvals, harness_dialog as hd, provenance, uv_list, wire
from agentj.agent_codex import CodexAgent
from agentj.agent_qwen import QwenAgent
from agentj.agent_kimi import KimiAgent
from agentj.agent_dsh import DshAgent
from agentj.agent_opencode import OpenCodeAgent
from agentj.agent_opencode2 import OpenCodeV2Agent
from test_l1 import Phone, _owner_host, _ready, _state


class Native(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = work.name
        self.host = _owner_host(_state(self.root), [])
        self.ph = Phone(self.host.st)
        self.session = _ready(self.host, self.ph)
        self.host.ask = AsyncMock(return_value={'behavior': 'allow'})

    def actor(self, cls):
        a = self.host.agent = cls(self.host, dict(dir=self.root, kind=cls.kind))
        a.native_source = provenance.terminal()
        if hasattr(a, "out_src"):
            a.out_src = provenance.terminal()
        self.assertTrue(hd.owner(a))
        a._answer = Mock()
        return a

    async def pick(self, coro, index, labels=None, subject=None):
        task = asyncio.create_task(coro)
        for _ in range(50):
            await asyncio.sleep(0)
            if self.host.questions or task.done():
                break
        if task.done():
            self.fail(f"native question skipped: {task.result()}")
        q, = self.host.questions.values()
        msg = self.host._question_msg(q)
        self.assertEqual(msg['text_max'], 0)
        if labels:
            self.assertEqual([r['l'] for r in q.qs[0]['o']], labels)
        if subject:
            self.assertIn(subject, q.qs[0]['h'])
        picks = [[index]]
        obj = dict(id=q.qid, pick=picks)
        self.host._q_answer(self.session, obj)
        self.assertFalse(q.fut.done())
        sign = approvals.question_message(self.host.channel, self.ph.did, q.qid, 'answer', q.qs, picks)
        self.host._q_answer(self.session, dict(obj, sig=wire.b64u(self.ph.sk.sign(sign))))
        return await asyncio.wait_for(task, 2)

    async def test_acp_all_rows_and_exact_id(self):
        for cls in (KimiAgent, QwenAgent, DshAgent):
            a = self.actor(cls)
            opts = [dict(kind=k, name=n, optionId=str(i * 7)) for i, (k, n) in enumerate(
                zip(('allow_once', 'allow_always', 'reject_once', 'reject_always'), ('This', 'Always', 'No', 'Never')))]
            p = dict(toolCall=dict(title='Bash', rawInput={'command': 'echo one'}), options=opts)
            for n in range(1, 5):
                await self.pick(a._permission(n, p), n, [o['name'] for o in opts], 'echo one')
                a._answer.assert_called_with(n, {'outcome': {'outcome': 'selected', 'optionId': opts[n-1]['optionId']}})

    async def test_opencode_both_native_routes(self):
        for cls, field in ((OpenCodeAgent, 'reply'), (OpenCodeV2Agent, 'decision')):
            a = self.actor(cls)
            a.client, a.sid, a.root, a.out_src = AsyncMock(), 'ses_native', self.root, provenance.terminal()
            req = {'permission': 'bash', 'patterns': ['echo one']}
            for n, name in enumerate(('once', 'always', 'reject'), 1):
                gone = asyncio.get_running_loop().create_future()
                a.pending['per_x'] = gone
                await self.pick(a._decide('per_x', req, gone), n, ['once', 'always', 'reject'], 'echo one')
                self.assertEqual(a.client.request.await_args.args[2][field], name)

    async def test_opencode_all_reads_keep_sensitive_check(self):
        from agentj import approval_offlist

        async def check(tool, inp, *args, **kw):
            sensitive = approval_offlist.sensitive(self.host, tool, inp, self.root)
            return {'behavior': 'deny' if sensitive else 'allow'}

        for cls, field in ((OpenCodeAgent, 'reply'), (OpenCodeV2Agent, 'decision')):
            self.host.ask = AsyncMock(side_effect=check)
            a = self.actor(cls)
            a.client, a.sid, a.root = AsyncMock(), 'ses_native', self.root
            req = {'permission': 'read', 'patterns': ['ordinary', '.env']}
            gone = asyncio.get_running_loop().create_future()
            a.pending['per_read'] = gone
            await self.pick(a._decide('per_read', req, gone), 2, subject='.env')
            self.assertEqual(self.host.ask.await_count, 2)
            self.assertEqual(a.client.request.await_args.args[2][field], 'reject')

    async def test_command_duplicate_types_preserve_both_payloads(self):
        a = self.actor(CodexAgent)
        opts = [{'applyNetworkPolicyAmendment': {'network_policy_amendment': {'action': action, 'host': 'example.test'}}}
                for action in ('allow', 'deny')] + ['cancel']
        p = dict(command='echo ok', cwd=os.path.expanduser('~/project'), availableDecisions=opts)
        dialog = ('item/commandExecution/requestApproval', p)
        await self.pick(a._decide(4, 'Bash', {'command': p['command']}, {'decision': 'accept'},
                                  {'decision': 'decline'}, True, dialog=dialog), 2, [hd.display(o) for o in opts], p['cwd'])
        a._answer.assert_called_once_with(4, {'decision': opts[1]})

    async def test_revocation_during_second_check(self):
        for change in ('unpair', 'withdraw', 'turn'):
            a = self.actor(CodexAgent)
            async def delay(*args, **kw):
                if change == 'withdraw':
                    self.host._card_revocations = 1
                elif change == 'turn':
                    a.turn_id = 'new'
                else:
                    self.host.st.sign_key = Mock(return_value=None)
                return {'behavior': 'allow'}
            self.host.ask.side_effect = delay
            with patch.object(self.host.st, 'sign_key', wraps=self.host.st.sign_key):
                await self.pick(a._decide(5, 'Bash', {'command': 'echo ok'}, {'decision': 'accept'},
                                          {'decision': 'decline'}, True,
                                          dialog=('item/commandExecution/requestApproval', {'command': 'echo ok'})), 1)
                a._answer.assert_called_once_with(5, {'decision': 'decline'})

    async def test_all_patch_targets_reach_uv_and_signed_body(self):
        a = self.actor(CodexAgent)
        a._bg = Mock()
        path = os.path.join(self.root, '.codex', 'config.toml')
        normal = dict(kind='update', path='plain')
        protected = dict(kind='add', path=path)
        for changes in ([normal, protected], [protected, normal],
                        [dict(kind=dict(type='update', move_path=path), path='plain')],
                        [dict(kind=dict(type='update', movePath=path), path='plain')]):
            a.items['x'] = {'changes': changes}
            a._dispatch_request(dict(method='item/fileChange/requestApproval', id=6, params=dict(itemId='x', command='decoy')))
            await self.pick(a._bg.call_args.args[0], 1, subject=path)
            tool, inp = self.host.ask.await_args.args[:2]
            self.assertTrue(uv_list.required(tool, inp, cwd=self.root, env={'HOME': self.root}))
        for invalid in ([], [normal, {}], [dict(kind='add', path='interrupted\nline')]):
            self.assertIsNone(hd.patch_operands(invalid))

    def test_patch_preserves_individual_credential_restrictions(self):
        from agentj import approval_offlist
        for field in ('path', 'movePath', 'move_path'):
            changes = [dict(kind='update', path='ordinary'), dict(kind='update', path='other')]
            changes[1][field] = os.path.join(self.root, '.env')
            operands = hd.patch_operands(changes)
            self.assertEqual(approval_offlist.sensitive(self.host, 'apply_patch', operands, self.root), 'credential')

    async def test_no_secret_or_unsigned_fallback(self):
        a = self.actor(CodexAgent)
        a.local_only = Mock()
        for raw in (hd.display({'api_key': 'synthetic'}), 'https://example.test/?token=synthetic',
                    '-'.join(['AJ', 'TEST', 'CODE'])):
            self.assertFalse(hd.safe_card([raw]))
            self.assertIsNone(await hd.choose(a, None, 'Title', raw, [('one', '', 1)]))
            self.assertNotIn(raw, a.local_only.call_args.args[0])
        body = 'unknown options'
        self.assertIsNone(await hd.choose(a, None, 'Title', body, [('a' * 300, '', 1), ('b', '', 2)]))
        self.assertIn(body + '\n' + 'a' * 300 + '\nb', a.local_only.call_args.args[0])
        self.assertFalse(self.host.questions)
