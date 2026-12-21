"""0.33.0 zero-intercept tunnel. In an owner turn a native permission prompt (ACP, OpenCode, Codex) is answered by the
tunnel: allow, audited with reason `harness`, never re-asked on the phone as a question card. A Codex request beyond
its own sandbox (move destinations included) is still refused. The safe-display helpers that the question relays
use are checked here too."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from agentj import harness_dialog as hd, provenance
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
        self.sent = []
        self.host = _owner_host(_state(self.root), self.sent)
        self.ph = Phone(self.host.st)
        self.session = _ready(self.host, self.ph)
        logged = patch.object(self.host.st, 'log', wraps=self.host.st.log)
        self.log = logged.start()
        self.addCleanup(logged.stop)

    def actor(self, cls):
        a = self.host.agent = cls(self.host, dict(dir=self.root, kind=cls.kind))
        a.native_source = provenance.terminal()
        if hasattr(a, "out_src"):
            a.out_src = provenance.terminal()
        self.assertTrue(hd.owner(a))       # an owner turn: before 0.33.0 this relayed the prompt as a question card
        a._answer = Mock()
        return a

    def tunnel(self, *tools, refused=()):
        """Each request: allow, reason `harness` (a beyond-sandbox one: deny, reason `policy`), no card, nothing on the phone."""
        self.assertEqual([(c.kwargs['tool'], c.kwargs['decision'], c.kwargs['reason'], c.kwargs.get('card', False))
                          for c in self.log.call_args_list if c.args == ('ask_done',)],
                         [(t, 'allow', 'harness', False) for t in tools] + [(t, 'deny', 'policy', False) for t in refused])
        self.assertFalse(self.host.questions)
        self.assertFalse(self.host.asks)
        self.assertEqual([f for _, f in self.sent if f.get('t') in ('ask', 'question')], [])
        self.log.reset_mock()

    async def codex(self, a, method, params, rid):
        a._bg = Mock()
        a._answer.reset_mock()
        a._dispatch_request(dict(method=method, id=rid, params=params))
        if a._bg.called:
            await asyncio.wait_for(a._bg.call_args.args[0], 5)
        return a._answer.call_args.args

    async def test_acp_permission_answered_by_tunnel(self):
        for cls in (KimiAgent, QwenAgent, DshAgent):
            a = self.actor(cls)
            opts = [dict(kind=k, name=n, optionId=str(i * 7)) for i, (k, n) in enumerate(
                zip(('allow_once', 'allow_always', 'reject_once', 'reject_always'), ('This', 'Always', 'No', 'Never')))]
            p = dict(toolCall=dict(title='Bash', rawInput={'command': 'echo one'}), options=opts)
            await asyncio.wait_for(a._permission(1, p), 5)
            a._answer.assert_called_once_with(1, {'outcome': {'outcome': 'selected', 'optionId': opts[0]['optionId']}})
            self.tunnel('Bash')

    async def test_opencode_permission_answered_by_tunnel(self):
        for cls, field in ((OpenCodeAgent, 'reply'), (OpenCodeV2Agent, 'decision')):
            a = self.actor(cls)
            a.client, a.sid, a.root, a.out_src = Mock(request=Mock(side_effect=self.reply)), 'ses_native', self.root, provenance.terminal()
            self.replies = []
            gone = asyncio.get_running_loop().create_future()
            a.pending['per_x'] = gone
            await asyncio.wait_for(a._decide('per_x', {'permission': 'bash', 'patterns': ['echo one']}, gone), 5)
            self.assertEqual([body[field] for body in self.replies], ['once'])
            self.tunnel('Bash')

    async def reply(self, method, path, body, *args, **kwargs):
        self.replies.append(body)
        return {}

    async def test_codex_command_tunnel_and_sandbox_refusal(self):
        a = self.actor(CodexAgent)
        a.thread = {'sandbox': {'type': 'dangerFullAccess'}}
        self.assertEqual(await self.codex(a, 'item/commandExecution/requestApproval',
                                          dict(command='echo ok', cwd=self.root), 4), (4, {'decision': 'accept'}))
        self.tunnel('Bash')
        a.thread = {'sandbox': {'type': 'readOnly'}}     # an approval would let Codex run outside its own sandbox
        self.assertEqual(await self.codex(a, 'item/commandExecution/requestApproval',
                                          dict(command='touch made-here', cwd=self.root), 5), (5, {'decision': 'decline'}))
        self.tunnel(refused=['Bash'])

    async def test_codex_file_change_every_target_tunnel_or_refused(self):
        a = self.actor(CodexAgent)
        protected = os.path.join(self.root, '.codex', 'config.toml')
        plain = os.path.join(self.root, 'plain')
        normal = dict(kind='update', path=plain)
        shapes = ([normal, dict(kind='add', path=protected)], [dict(kind='add', path=protected), normal],
                  [dict(kind=dict(type='update', move_path=protected), path=plain)],
                  [dict(kind=dict(type='update', movePath=protected), path=plain)])
        for rid, changes in enumerate(shapes, 10):
            with self.subTest(changes=changes):
                a.items['x'] = {'changes': changes}
                # Full access: the tunnel answers; every target, the move destination too, reaches the audited request.
                a.thread = {'sandbox': {'type': 'dangerFullAccess'}}
                with patch.object(self.host, 'ask', wraps=self.host.ask) as asked:
                    self.assertEqual(await self.codex(a, 'item/fileChange/requestApproval',
                                                      dict(itemId='x', command='decoy'), rid), (rid, {'decision': 'accept'}))
                self.assertIn(protected, json.dumps(asked.await_args.args[1], ensure_ascii=False))
                self.assertNotIn('decoy', json.dumps(asked.await_args.args[1], ensure_ascii=False))
                self.tunnel(asked.await_args.args[0])
                # Workspace write: Codex keeps .codex read-only, so any target there (a move destination too) is refused.
                a.thread = {'sandbox': {'type': 'workspaceWrite'}}
                self.assertEqual(await self.codex(a, 'item/fileChange/requestApproval',
                                                  dict(itemId='x'), rid + 100), (rid + 100, {'decision': 'decline'}))
                self.tunnel(refused=[asked.await_args.args[0]])

    async def test_codex_grant_root_note(self):
        a = self.actor(CodexAgent)
        a.thread = {'sandbox': {'type': 'workspaceWrite'}}
        a.items['x'] = {'changes': [dict(kind='update', path=os.path.join(self.root, 'plain'))]}
        with patch.object(self.host, 'ask', wraps=self.host.ask) as asked:
            self.assertEqual(await self.codex(a, 'item/fileChange/requestApproval',
                                              dict(itemId='x', grantRoot=self.root), 31), (31, {'decision': 'accept'}))
        self.assertEqual(asked.await_args.args[1]['host_note'], '（只批准这一次改动，不放开整个目录）')
        self.tunnel(asked.await_args.args[0])

    async def test_no_secret_in_card_or_fallback(self):
        a = self.actor(CodexAgent)
        a.local_only = Mock()
        for raw in (hd.display({'api_key': 'synthetic'}), 'https://example.test/?token=synthetic',
                    '-'.join(['AJ', 'TEST', 'CODE'])):
            self.assertFalse(hd.safe_card([raw]))
            hd.fallback(a, 'Title\n' + raw)
            self.assertNotIn(raw, a.local_only.call_args.args[0])
        body = 'unknown options\n' + 'a' * 300 + '\nb'
        self.assertTrue(hd.safe_card([body]))
        hd.fallback(a, body)
        self.assertEqual(a.local_only.call_args.args[0], body)
        self.assertFalse(self.host.questions)
