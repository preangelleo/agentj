"""Real Agent socket, separate denied-state CLI process; offline support transport."""
import _hermetic  # noqa: F401
import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import elevate, host_diagnostics as hd, names, support, feedback, reconnect
from agentj.state import State


class HostDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='p468-')
        self.st = State(Path(self.tmp.name))
        self.st.init()
        self.drafts = tempfile.TemporaryDirectory(prefix='p468-draft-')
        self.checked = Path(self.drafts.name) / 'draft.checked.json'
        self.checked.write_text(json.dumps(dict(stage='other', host_form='mac', os='macOS', agent_kind='codex',
            agent_version='1', install_md_version='1', problem='Connection check', resolved=False, owner_informed=True)))
        # ADR-0300 (4676679f3a): a native ingress frame binds the host's key / channel / epoch / stop state and asks for its
        # Agent PIDs (this synthetic host runs none) — the same synthetic-host fields as test_p194_owner_direct._Svc
        self.el = elevate.Elevator(SimpleNamespace(st=self.st, preferences={}, agent=SimpleNamespace(native_source={'kind':'terminal','role':'owner'}),
                                                   _agent_pids=lambda: set(), kp=self.st.host_keypair(), channel=self.st.config()['channel'],
                                                   hist=SimpleNamespace(epoch=0), stopped=lambda: False, stopping=asyncio.Event()))
        self.env = patch.dict(os.environ, {})
        self.env.start()
        await self.el.start()
        async def control(r, w):
            req = json.loads(await r.readline())
            w.write((json.dumps({'ok': True, 'agent': 'codex', 'agent_status': 'working',
                                'relay_state': 'up', 'relay_up': True, 'identity_ok': True}) + '\n').encode())
            await w.drain()
            w.close()
            await w.wait_closed()
        self.ctl = await asyncio.start_unix_server(control, path=str(self.st.sock_path))

    async def asyncTearDown(self):
        self.ctl.close()
        await self.ctl.wait_closed()
        await self.el.stop()
        self.env.stop()
        self.tmp.cleanup()
        self.drafts.cleanup()

    async def child(self, command, mode='codex-macos'):
        code = '''
import os, pathlib, sys
from types import SimpleNamespace as A
from agentj import cli, feedback, support
from agentj.state import State
root = os.environ['DENIED_ROOT']
old_open = pathlib.Path.open
def denied(self, *a, **kw):
    if str(self).startswith(root):
        raise PermissionError('sandbox denied state')
    return old_open(self, *a, **kw)
pathlib.Path.open = denied
State.exists = lambda self: (_ for _ in ()).throw(PermissionError('sandbox denied state'))
command = sys.argv[1]
if command == 'status': cli.main(['status', '--json'])
elif command == 'reconnect': cli.main(['doctor', '--reconnect', '--json'])
elif command == 'support': cli.main(['support', 'ask', 'Connection check failed', '--attach-doctor', '--wait', '0'])
elif command == 'feedback': cli.main(['feedback', 'send', sys.argv[2]])
'''
        env = dict(os.environ, AGENTJ_STATE_DIR=str(self.st.root), DENIED_ROOT=str(self.st.root),
                   AGENTJ_FENCED='1' if mode in ('opencode', 'claude') else '0',
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        p = await asyncio.create_subprocess_exec(sys.executable, '-c', code, command, str(self.checked),
                                                env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), 20)
        return p.returncode, out.decode(), err.decode()

    async def test_denied_state_status_and_reconnect_all_harnesses(self):
        for mode in ('codex-macos', 'codex-linux', 'opencode', 'claude'):
            for cmd in ('status', 'reconnect'):
                with self.subTest(mode=mode, cmd=cmd):
                    rc, out, err = await self.child(cmd, mode)
                    self.assertEqual(rc, 0, (out, err))
                    self.assertTrue(json.loads(out)['ok'])
                    self.assertNotIn('PermissionError', err)

    async def test_denied_state_support_signed_by_host_and_redacted(self):
        st = self.st
        sent = []
        class Channel:
            signed = True
            def __init__(self): self.st = st
            def send(self, fields):
                st.signing_key()  # real host key read, impossible inside the child
                sent.append(fields)
                return 201, {'thread': 'st_' + 'a'*22, 'seq': 1}
        with patch.object(support, 'channel_for', return_value=Channel()), \
             patch.object(support.privacy, 'layer2', return_value=SimpleNamespace(status='ok')):
            for mode in ('codex-macos', 'codex-linux', 'opencode', 'claude'):
                rc, out, err = await self.child('support', mode)
                self.assertEqual(rc, 5, (out, err))
                self.assertIn('st_' + 'a'*22, out)
        self.assertEqual(len(sent), 4)
        self.assertTrue(all('attach' in item for item in sent))
        self.assertTrue((st.root / 'support' / 'threads.json').exists())

    async def test_denied_state_legacy_feedback_host_owns_bearer_and_receipt(self):
        # 0311 always-send (f0e7c7b2ab, chairman 12-05): `agentj feedback send` is a support `report` through the host's
        # outbox and the host's own channel (signed, or the install session) — the denied child never holds the bearer.
        st = self.st
        session = Path(self.tmp.name) / 'feedback-id'
        token = 'aji_' + 'a'*43
        session.write_text(token)
        sent = []
        class Channel:
            signed = True
            def __init__(self): self.st = st
            def send(self, fields):
                st.signing_key()  # real host key read, impossible inside the child
                sent.append(fields)
                return 201, {'thread': 'st_' + 'b'*22, 'seq': 1}
        with patch.object(feedback, 'SESSION_FILE', str(session)), \
             patch.object(support, 'channel_for', return_value=Channel()):
            for mode in ('codex-macos', 'codex-linux', 'opencode', 'claude'):
                rc, out, err = await self.child('feedback', mode)
                self.assertEqual(rc, support.EXIT_PENDING, (out, err))
                self.assertIn('st_' + 'b'*22, out)
                self.assertNotIn(token, out + err)
        self.assertEqual(len(sent), 4)
        self.assertTrue(all(item['kind'] == 'report' and 'Agent J feedback request' in item['body'] for item in sent), sent)
        self.assertNotIn(token, json.dumps(sent))
        self.assertTrue((st.root / 'support' / 'threads.json').exists())

    async def test_unknown_fields_and_paths_refused_before_execution(self):
        for req in ({'op': 'reconnect', 'path': '/etc/passwd'}, {'op': 'support', 'wait': 999},
                    {'op': 'feedback_send', 'session_file': '/etc/passwd'}, {'op': 'status', 'as_json': True}):
            result = await asyncio.to_thread(elevate.client_request, self.st, {'t': 'host_diagnostics', **req})
            self.assertEqual(result['exit'], 1)
            self.assertIn('refused', result['output'])


class Contracts(unittest.TestCase):
    def test_calling_claude_session_stays_automatic_not_explicit(self):
        with patch.object(reconnect, 'run', return_value=0) as run:
            self.assertEqual(hd.execute(SimpleNamespace(agent_name=lambda: 'Agent J'),
                {'op': 'reconnect', 'session': None, 'caller_session': 'calling-session'})['exit'], 0)
            self.assertIsNone(run.call_args.kwargs['session'])
            self.assertEqual(run.call_args.kwargs['env'], {'CLAUDE_CODE_SESSION_ID': 'calling-session'})

    def test_unavailable_agent_never_reads_state(self):
        for marker in ('1', '0'):
            with patch.dict(os.environ, {elevate.ENV: '/nonexistent/p468.sock', 'AGENTJ_FENCED': marker}), \
                 patch.object(State, 'exists', side_effect=PermissionError), patch('sys.stdout', new_callable=io.StringIO) as out:
                self.assertEqual(hd.request('status'), 1)
                self.assertIn('没有确认提交', out.getvalue())

    def test_legacy_feedback_raw_keeps_privacy_gate(self):
        # 0311 always-send: the host's raw-draft path keeps credential redaction as its only gate; a model verdict
        # no longer blocks, and the legacy /v1/feedback API is not used — it is a support `report`
        secret = 'sk-ant-api03-' + 'Q' * 40
        draft = dict(stage='other', host_form='mac', os='macOS', agent_kind='codex', agent_version='1',
                     install_md_version='1', problem=f'Connection check token={secret}', resolved=False, owner_informed=True)
        posts = []
        ch = SimpleNamespace(signed=False, st=None, send=lambda f: posts.append(f) or (201, {'thread': 'st_' + 'h' * 22, 'seq': 1}))
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'HOME': home}), \
             patch.object(feedback.privacy, 'layer2', return_value=SimpleNamespace(status='blocked', reason='private', kind='key')) as review, \
             patch.object(support, 'channel_for', return_value=ch), \
             patch.object(feedback, 'http') as http:
            out = io.StringIO()
            rc = feedback.run_send(None, raw_text=json.dumps(draft), identity=('', ''), out=out,
                                   state=State(Path(home) / 'unbound-state'))
            self.assertEqual(rc, support.EXIT_PENDING)
            http.assert_not_called()
            review.assert_not_called()
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]['kind'], 'report')
        self.assertNotIn(secret, json.dumps(posts) + out.getvalue())
        self.assertIn('Connection check token=<redacted>', posts[0]['body'])
        self.assertNotIn('owner_informed', posts[0]['body'])
