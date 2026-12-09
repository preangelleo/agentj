import _hermetic  # noqa: F401
import json
import os
import pathlib
import shlex
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from agentj import file_show, owner_broker


class RequestBinding(unittest.TestCase):
    def test_shell_tilde_and_absolute_are_same_bounded_request(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'HOME': '/tmp/synthetic-home'}):
            command = 'agentj file show ~/Downloads/a.png --json'
            native = owner_broker.parse('Bash', {'command': command}, tmp)
            argv_path = subprocess.check_output(['/bin/sh', '-c', 'printf %s ~/Downloads/a.png'], text=True)
            cli = file_show.request(argv_path, cwd=tmp)
            self.assertEqual(native, cli)
            broker = owner_broker.Broker(SimpleNamespace(execution=SimpleNamespace(live=True, send=object())))
            broker.calls['call'] = {'request': native, 'admitted': True, 'check': lambda: True, 'ticket': 'test'}
            self.assertEqual(broker.receipt(cli)['result'], 'queued')

    def test_absolute_control(self):
        req = file_show.request('/tmp/a.png', cwd='/tmp')
        self.assertEqual(req, owner_broker.parse('Bash', {'command': 'agentj file show /tmp/a.png --json'}, '/tmp'))

    def test_relative_and_quoted_tilde_follow_existing_file_semantics(self):
        with patch.dict(os.environ, {'HOME': '/tmp/synthetic-home'}):
            for path in ('./a.png', '~/Downloads/a.png'):
                native = owner_broker.parse('Bash', {'command': 'agentj file show ' + shlex.quote(path)}, '/tmp')
                self.assertEqual(native, file_show.request(path, cwd='/tmp'))

    def test_socket_failure_has_fixed_transport_reason(self):
        args = SimpleNamespace(path='/tmp/a.png', label='', json=True)
        import io
        for error in (OSError('synthetic-private-path'), ValueError('synthetic-private-path')):
            out = io.StringIO()
            with patch('agentj.elevate.client_request', side_effect=error), patch('sys.stdout', out):
                with self.assertRaises(SystemExit) as raised:
                    file_show.cli(args)
            self.assertEqual(raised.exception.code, 1)
            self.assertEqual(json.loads(out.getvalue()), file_show.failure('broker_unavailable'))

    def test_compound_command_is_not_admitted_and_cli_says_run_it_alone(self):
        # 0.26.7a1: `cd ~/x && agentj file show … --json 2>&1 | head` is no native file_show call → missing + fixed hint
        self.assertIsNone(owner_broker.parse('Bash', {'command': 'cd /tmp && agentj file show /tmp/a.png --json 2>&1 | head -c 600'}, '/tmp'))
        import io
        for as_json in (True, False):
            out = io.StringIO()
            with patch('agentj.elevate.client_request', return_value=file_show.failure('native_admission_missing')), \
                    patch('sys.stdout', out), self.assertRaises(SystemExit):
                file_show.cli(SimpleNamespace(path='/tmp/a.png', label='', json=as_json))
            self.assertIn(file_show.HINT, out.getvalue())

    def test_send_refusal_does_not_suggest_attaching_to_current_page(self):
        import io
        out = io.StringIO()
        with patch('agentj.elevate.client_request',
                   return_value=file_show.failure('native_admission_request_mismatch')), \
                patch('sys.stdout', out), self.assertRaises(SystemExit):
            file_show.cli(SimpleNamespace(path='/tmp/a.png', label='', json=True, delivery='wechat'))
        self.assertIn('微信文件发送命令', json.loads(out.getvalue())['hint'])

    def test_receipt_reasons_and_replay(self):
        req = file_show.request('/tmp/a.png', cwd='/tmp')
        x = SimpleNamespace(execution=None)
        broker = owner_broker.Broker(x)
        self.assertEqual(broker.receipt(req)['why'], 'no_owner_session')
        x.execution = SimpleNamespace(live=True, send=object())
        self.assertEqual(broker.receipt(req)['why'], 'native_admission_missing')
        row = {'request': req, 'admitted': True, 'check': lambda: False, 'ticket': 'test'}
        broker.calls['stale'] = row
        self.assertEqual(broker.receipt(req)['why'], 'native_admission_expired')
        row['check'] = lambda: True
        broker.calls['ambiguous'] = dict(row)
        self.assertEqual(broker.receipt(req)['why'], 'native_admission_ambiguous')


class IndependentClaudeBroker(unittest.IsolatedAsyncioTestCase):
    async def test_ownerless_call_has_actionable_refusal(self):
        agent = SimpleNamespace(kind='claude', cur_send=None)
        host = SimpleNamespace(agent=agent, agent_cfg={'dir': '/tmp', 'session_mode': 'independent'})
        broker = owner_broker.Broker(SimpleNamespace(svc=SimpleNamespace(host=host), execution=None))
        inp = {'command': 'agentj file show a.png --json'}
        broker.register('toolu_test', 'Bash', inp, '/tmp')
        answer = await broker.execute('Bash', inp, 'toolu_test')
        self.assertEqual(answer, {'behavior': 'deny', 'message': file_show.OWNER_HINT})
        self.assertEqual(broker.receipt(file_show.request('a.png', cwd='/tmp'))['why'], 'no_owner_session')


class IndependentClaudeHook(unittest.TestCase):
    def decision(self, command, *, child=False, research=False, main=True):
        import io
        from agentj import agent, danger
        cfg = {'dir': '/tmp', 'fence': True}
        host = SimpleNamespace(agent=None)
        adapter = SimpleNamespace(cfg=cfg, host=host)
        if main:
            host.agent = adapter
        argv = agent.ClaudeAgent.argv(adapter, None, research=research)
        hook = json.loads(argv[argv.index('--settings') + 1])['hooks']['PreToolUse'][0]['hooks'][0]['command']
        words = shlex.split(hook.split(' || exit 2')[0])
        event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                 'tool_input': {'command': command}, 'cwd': '/tmp'}
        if child:
            event['agent_id'] = 'child-agent'
        stdout = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(event))), patch('sys.stdout', stdout):
            self.assertEqual(danger.hook_main(words[words.index('hook') + 1:]), 0)
        return json.loads(stdout.getvalue() or '{}').get('hookSpecificOutput', {}).get('permissionDecision')

    def test_native_auto_allow_requests_admission_for_each_standalone_show(self):
        self.assertIsNone(self.decision('true && agentj file show a.png --json'))
        self.assertEqual(self.decision('agentj file show 图片.png --json'), 'ask')
        self.assertEqual(self.decision('agentj file show a.png --label "image"'), 'ask')
        self.assertEqual(self.decision('agentj file send a.png --to wechat'), 'ask')

    def test_other_commands_do_not_receive_file_admission(self):
        for command in (
            'agentj file show a.png --to wechat', 'agentj file show a.png | cat',
            'agentj file send a.png --to wechat > report', 'agentj screen ask a.png --reply done',
            'agentj notify --from probe hello',
        ):
            self.assertIsNone(self.decision(command), command)
        command = 'agentj file show a.png --json'
        self.assertIsNone(self.decision(command, child=True))
        self.assertIsNone(self.decision(command, main=False))
        self.assertEqual(self.decision(command, research=True), 'deny')


class NativeFlows(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncio
        from test_l1 import _state, _host, Phone
        from agentj import provenance, shared
        from agentj.peer_service import PeerService
        from agentj.compose import Send
        from test_inline_media_stream import PNG
        self.tmp = tempfile.TemporaryDirectory(prefix='file-show-')
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.home = self.root / 'home'; self.home.mkdir()
        self.work = self.home / 'work'; self.work.mkdir()
        self.image = self.work / 'a.png'; self.image.write_bytes(PNG)
        self.envpatch = patch.dict(os.environ, {'HOME': str(self.home),
            'XDG_CONFIG_HOME': str(self.root / 'config'), 'CLAUDE_CONFIG_DIR': str(self.root / 'claude')})
        self.envpatch.start(); self.addCleanup(self.envpatch.stop)
        self.st = _state(self.tmp.name)
        with patch('agentj.names.ctl_call', return_value=None):
            self.st.set_agent_config('claude', str(self.work), fence=False)
        self.host = _host(self.st, []); self.host._post = lambda *a, **kw: None
        self.host.peers = PeerService(self.host)
        self.phone = Phone(self.st)
        self.page = self.host.hist_add({'k': 'you'}, '', 'open')
        self.send = Send(self.phone.did, 'show the file', self.page['id'], source=provenance.phone())
        self.cfg = {**self.host.agent_cfg, 'dir': str(self.work), 'session_mode': 'shared', 'fence': False}
        self.native = shared.SharedClaudeAgent(self.host, self.cfg)
        self.host.agent, self.host.agent_cfg = self.native, self.cfg
        self.native.cur_send = self.send
        self.native.phone_turn = self.native.phone_seen = True
        self.native.pending_source = provenance.phone()
        self.native.loop = asyncio.get_running_loop()
        self.host.cur_turn = self.page['id']
        self.host.peers.xfer.begin_execution(self.send)
        # Host.agent_notice takes keyword options (card since 05b84af8d9); the stub records the text only.
        self.notices = []; self.host.agent_notice = lambda text, **_: self.notices.append(text)
        await self.host.elevate.start()
        self.addAsyncCleanup(self.host.elevate.stop)
        self.addCleanup(self.host.stopping.set)

    async def shared_call(self, command, *, success=True, mutate=None, wd=None, pretool=False, delivery=None):
        """Real authenticated hook, host-read transcript, shell CLI, UDS and completion."""
        import asyncio
        import socket
        import sys
        from agentj import shared_hook
        registry = self.root / 'claude' / 'sessions'; registry.mkdir(parents=True, exist_ok=True)
        messaging = socket.socket(socket.AF_UNIX)
        messaging_path = self.root / 'native.sock'
        messaging.bind(str(messaging_path)); self.addCleanup(messaging.close)
        self.transcript = self.root / 'transcript.jsonl'; self.transcript.touch()
        self.native.transcript = self.transcript
        if delivery is None and self.native.phone_seen:
            delivery = 'show the file'
        if delivery is not None:
            from agentj import provenance, shared_turn_origin
            self.native.phone_seen = False
            self.native.session = {'sessionId': 'file-session', 'pid': os.getpid(), 'cwd': str(self.work)}
            self.native.pending_text = delivery
            self.native.pending_source = self.native.native_source = provenance.phone()
            # Since a2d12ce175 only the host-minted record attestation (origin.msg_id nonce) binds the delivery.
            att = self.native.native_request = shared_turn_origin.mint(self.native, self.send, delivery)
            self.transcript.write_text(json.dumps({'type': 'user', 'isMeta': True, 'sessionId': 'file-session',
                'origin': {'kind': 'peer', 'name': provenance.PHONE, 'msg_id': att.record_id},
                'message': {'content': provenance.envelope('synthetic-socket', delivery, provenance.phone())}}) + '\n')
            self.native.read_transcript()
            self.assertTrue(self.native.phone_seen, 'Host-bound peer delivery must be observed')
        binary = self.root / 'bin'; binary.mkdir()
        cli = binary / 'agentj'
        cli.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -m agentj.cli "$@"\n'); cli.chmod(0o700)
        hookpath = self.st.root / 'claude-hook.sock'
        channel = shared_hook.Channel(self.native, hookpath)
        await channel.start(); self.addAsyncCleanup(channel.stop)
        code = r'''
import json,sys,subprocess,pathlib
hook,path,transcript,command,wd,pretool=sys.argv[1:]
sys.stdin.readline()
block={'type':'tool_use','id':'file-call','name':'Bash','input':{'command':command}}
pathlib.Path(transcript).write_text(json.dumps({'type':'assistant','cwd':wd,'message':{'id':'msg','role':'assistant','content':[block]}})+'\n')
event={'session_id':'file-session','cwd':wd,'tool_name':'Bash','tool_input':{'command':command},'tool_use_id':'file-call'}
def emit(kind,**extra):
    p=subprocess.run([sys.executable,hook,path,kind],input=json.dumps(dict(event,hook_event_name=kind,**extra)),capture_output=True,text=True)
    return json.loads(p.stdout or '{}')
answer=emit('PreToolUse' if pretool=='1' else 'PermissionRequest')
if pretool=='1' and answer.get('hookSpecificOutput',{}).get('permissionDecision')=='ask':
    # Claude Code: a PreToolUse "ask" opens the permission flow, so PermissionRequest hooks run next
    answer=dict(emit('PermissionRequest'),pre='ask')
print(json.dumps(answer),flush=True)
if (answer.get('hookSpecificOutput',{}).get('decision',{}).get('behavior')=='allow' or
    pretool=='1' and 'pre' not in answer and answer.get('hookSpecificOutput',{}).get('permissionDecision')!='deny'):
    p=subprocess.run(command,shell=True,capture_output=True,text=True,cwd=wd)
    print(json.dumps({'exit':p.returncode,'stdout':p.stdout}),flush=True)
    sys.stdin.readline()
    print(json.dumps(emit('PostToolUse',tool_response={'stdout':p.stdout,'exitCode':p.returncode})),flush=True)
'''
        env = {k: os.environ[k] for k in ('HOME', 'XDG_CONFIG_HOME', 'CLAUDE_CONFIG_DIR')}
        env.update(PATH=str(binary) + ':/usr/bin:/bin', AGENTJ_TEST='1', AGENTJ_SKILL_LINK='off',
                   AGENTJ_HARNESS_PREPARE='off', AGENTJ_STATE_DIR=str(self.st.root),
                   AGENTJ_ELEVATE_SOCK=str(self.host.elevate.sock_path),
                   PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(pathlib.Path(__file__).resolve().parents[1]))
        proc = await asyncio.create_subprocess_exec(sys.executable, '-c', code, str(pathlib.Path(shared_hook.__file__)),
            str(hookpath), str(self.transcript), command, str(wd or self.work), '1' if pretool else '0', env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            self.native.session = {'sessionId': 'file-session', 'pid': proc.pid, 'cwd': str(self.work),
                                  'messagingSocketPath': str(messaging_path), 'status': 'working'}
            (registry / 'owner.json').write_text(json.dumps(self.native.session))
            self.native.issue_hook_token()
            proc.stdin.write(b'go\n'); await proc.stdin.drain()
            answer = json.loads(await asyncio.wait_for(proc.stdout.readline(), 8))
            hook_output = answer.get('hookSpecificOutput', {})
            if pretool:
                # Since b268211871 (ADR st-kdpq) the PreToolUse hook answers "ask" for a file show, so a native
                # Bash allow can no longer skip the PermissionRequest where the owner broker decides.
                self.assertEqual(answer.get('pre'), 'ask', answer)
            behavior = hook_output.get('decision', {}).get('behavior')
            if behavior != 'allow':
                await asyncio.wait_for(proc.communicate(), 8)
                return behavior, None
            cli_result = json.loads(await asyncio.wait_for(proc.stdout.readline(), 8))
            self.assertEqual(cli_result['exit'], 0, cli_result)
            queued = json.loads(cli_result['stdout'].splitlines()[-1])
            self.assertEqual(queued['result'], 'queued')
            self.assertFalse(self.page.get('media'), 'CLI receipt alone cannot attach')
            if mutate: mutate()
            if not success:
                # Native failure must not be mistaken for successful CLI completion.
                self.host.peers.xfer.broker.complete('file-call', False, queued)
            proc.stdin.write(b'complete\n'); await proc.stdin.drain()
            out, err = await asyncio.wait_for(proc.communicate(), 8)
            self.assertEqual(proc.returncode, 0, err.decode())
            await asyncio.wait_for(self.host.peers.xfer.broker.drain(), 4)
            return behavior, queued
        finally:
            if proc.returncode is None:
                proc.kill(); await proc.wait()

    async def test_clear_handoff_label_is_not_authenticated_owner_delivery(self):
        from agentj import provenance, shared_turn_origin
        self.native.session = {'sessionId': 'served-session', 'pid': os.getpid()}
        self.native.pending_text = 'read handoff'
        self.native.pending_source = self.native.native_source = provenance.phone()
        # a2d12ce175: the delivery proof is the host-minted record attestation (origin.msg_id nonce)
        att = self.native.native_request = shared_turn_origin.mint(self.native, self.send, 'read handoff')
        item = {'type': 'user', 'isMeta': True, 'sessionId': 'served-session', 'origin': {'name': provenance.PHONE}}
        text = 'read handoff'
        self.assertFalse(shared_turn_origin.delivered(self.native, item, text))
        self.assertFalse(self.native._phone_echo(item, text))
        self.native.phone_seen = False
        self.native.transcript = self.root / 'handoff.jsonl'
        self.native.transcript.write_text(json.dumps({'type': 'user', 'isMeta': True,
            'origin': {'name': provenance.PHONE}, 'message': {'content': 'read handoff'}}) + '\n')
        self.native.read_transcript()
        self.assertFalse(self.native.phone_seen)
        self.assertFalse(self.native._owner_call_open() and self.native.phone_seen)
        self.native.session = {'sessionId': 'forked-session', 'pid': os.getpid()}
        self.assertFalse(self.native._phone_echo(item, text))
        self.native.session = {'sessionId': 'served-session', 'pid': os.getpid()}
        self.native.native_source = self.native.pending_source = provenance.phone()
        valid = {'type': 'user', 'isMeta': True, 'sessionId': 'served-session',
                 'origin': {'kind': 'peer', 'msg_id': att.record_id}}
        envelope = provenance.envelope('synthetic-socket', 'read handoff', provenance.phone())
        # The exact envelope from a peer record without the host nonce is still no delivery.
        self.assertFalse(shared_turn_origin.delivered(self.native, {**valid, 'origin': {'kind': 'peer'}}, envelope))
        self.native.session = {'sessionId': 'resumed-other-session', 'pid': os.getpid()}
        self.assertFalse(shared_turn_origin.delivered(self.native, valid, envelope))
        self.assertFalse(self.native.phone_seen)
        self.native.session = {'sessionId': 'served-session', 'pid': os.getpid()}
        self.assertTrue(shared_turn_origin.delivered(self.native, valid, envelope))
        self.assertTrue(self.native.phone_seen)
        # db0c4e9556: hook records never attest a phone turn, even the exact envelope.
        self.assertFalse(self.native._phone_echo(valid, envelope))

    async def test_file_show_denial_messages_distinguish_source_registration_and_session(self):
        # db0c4e9556 moved the file-show decision out of PreToolUse; since b268211871 (ADR st-kdpq) PreToolUse
        # always answers "ask" so the PermissionRequest broker decides, and only that answer names the cause.
        from agentj import provenance, shared_turn_origin
        self.native.phone_seen = False
        self.native.session = {'sessionId': 'file-session', 'pid': os.getpid()}
        tool_input = {'command': 'agentj file show ~/work/a.png --json'}
        async def decide(kind):
            event = {'hook_event_name': kind, 'session_id': 'file-session', 'tool_name': 'Bash',
                     'tool_input': tool_input, 'tool_use_id': 'missing'}
            return (await self.native._hook_event(event))['hookSpecificOutput']
        def pre(out):
            self.assertEqual(out, {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask',
                'permissionDecisionReason': 'Agent J checks the current owner page for this file operation.'})
        from agentj.text import pick
        upgrade = pick(self.host.lang, '这个会话是升级前开的，请在本机对它 /clear 或开新会话。',
                       'This session was opened before the upgrade: run /clear in it on this computer, or open a new session.')
        # No hook channel is started; this exercises the Host's exact decision seam.
        with patch.object(self.host.peers.xfer.broker, 'execute', return_value={'behavior': 'deny',
                'message': 'No live native secret-call admission'}):
            # source: no verified paired-phone delivery in this session
            pre(await decide('PreToolUse'))
            source = (await decide('PermissionRequest'))['decision']
            self.assertEqual(source, {'behavior': 'deny', 'message': 'No live native secret-call admission'})
            # session: the attested delivery belongs to another session and cannot open an owner call here
            self.native.session = {'sessionId': 'other-session', 'pid': os.getpid()}
            self.native.pending_text = 'show the file'
            self.native.pending_source = self.native.native_source = provenance.phone()
            att = self.native.native_request = shared_turn_origin.mint(self.native, self.send, 'show the file')
            self.native.session = {'sessionId': 'file-session', 'pid': os.getpid()}
            record = {'type': 'user', 'isMeta': True, 'sessionId': att.session_id,
                      'origin': {'kind': 'peer', 'msg_id': att.record_id}}
            self.assertFalse(shared_turn_origin.delivered(self.native, record,
                provenance.envelope('synthetic-socket', 'show the file', provenance.phone())))
            self.assertFalse(self.native.phone_seen)
            pre(await decide('PreToolUse'))
            session = (await decide('PermissionRequest'))['decision']
            self.assertEqual(session, {'behavior': 'deny', 'message': 'No live native secret-call admission'})
            # registration: owner call open in this session, but the call was never registered from the transcript
            self.native.phone_seen = True
            self.assertTrue(self.native._owner_call_open())
            pre(await decide('PreToolUse'))
            registration = (await decide('PermissionRequest'))['decision']
            self.assertEqual(registration, {'behavior': 'deny', 'message': upgrade})

    async def test_resume_fork_and_other_session_require_exact_phone_delivery(self):
        from agentj import provenance, shared_turn_origin
        def record(att):
            # a2d12ce175: Claude keeps the host frame id as origin.msg_id on the delivered peer record
            return json.dumps({'type': 'user', 'isMeta': True, 'sessionId': att.session_id,
                'origin': {'kind': 'peer', 'name': provenance.PHONE, 'msg_id': att.record_id},
                'message': {'content': provenance.envelope('synthetic-socket', 'show the file', provenance.phone())}}) + '\n'
        for sid in ('resumed-session', 'fork-session'):
            self.native.session = {'sessionId': sid, 'pid': os.getpid()}
            self.native.pending_text = 'show the file'
            self.native.pending_source = self.native.native_source = provenance.phone()
            att = self.native.native_request = shared_turn_origin.mint(self.native, self.send, 'show the file')
            self.native.phone_seen = False
            self.native.transcript = self.root / (sid + '.jsonl')
            self.native.offset = 0
            self.native.transcript.write_text(record(att))
            self.native.read_transcript()
            self.assertTrue(self.native.phone_seen, sid)
            self.native.phone_seen = False
            # a fresh, unconsumed attestation for this session must still not bind in another session
            self.native.session = {'sessionId': sid, 'pid': os.getpid()}
            att = self.native.native_request = shared_turn_origin.mint(self.native, self.send, 'show the file')
            self.native.transcript.write_text(record(att))
            self.native.session = {'sessionId': 'different-session', 'pid': os.getpid()}
            self.native.offset = 0
            self.native.read_transcript()
            self.assertFalse(self.native.phone_seen, sid)
            self.assertFalse(att.consumed, sid)
        self.assertFalse(self.native._owner_call_open() and self.native.phone_seen)

    async def test_bypass_mode_does_not_turn_handoff_into_file_admission(self):
        # A native Bash allow (including bypassPermissions) cannot establish owner ingress.
        self.native.phone_seen = False
        behavior, queued = await self.shared_call('agentj file show ~/work/a.png --json', pretool=True)
        self.assertEqual(behavior, 'deny')
        self.assertIsNone(queued)
        self.assertFalse(self.page.get('media'))

    async def test_shared_feedback_requires_verified_source_even_with_model_available(self):
        from agentj import privacy_host, privacy
        from unittest import mock
        request = {'t': 'privacy_check', 'gate': 'feedback', 'draft': {'body': 'synthetic report'}}
        with mock.patch.object(privacy_host, '_origin', return_value={'verified': False}), \
                mock.patch.object(privacy, 'layer2') as model:
            response = await privacy_host.handle(self.host, request, peer_pid=os.getpid())
        self.assertEqual(response['reason'], 'privacy-check/source_denied')
        model.assert_not_called()
        self.assertFalse(privacy.optional_review(privacy.Verdict(**response)))
        self.assertFalse(self.host.peers.xfer.broker.feedback_applicable(),
                         'shared unfenced sessions have no fenced native-feedback holder')

    async def test_bound_phone_delivery_native_allowed_bash_attaches(self):
        # The phone message is delivered by Host into this exact served session,
        # not inferred from a caller-supplied UI label or bypassPermissions.
        behavior, queued = await self.shared_call(
            'agentj file show ~/work/a.png --json', pretool=True, delivery='show the file')
        self.assertEqual(behavior, 'allow')
        self.assertEqual(queued['result'], 'queued')
        self.assertEqual(len(self.page['media']), 1)

    async def test_native_allowed_bash_pretool_only_attaches_mac_style(self):
        # macOS Claude Code may allow Bash natively: no PermissionRequest follows PreToolUse.
        behavior, queued = await self.shared_call(
            'agentj file show ' + shlex.quote(str(self.image)) + ' --label ' +
            shlex.quote('图片') + ' --json', pretool=True)
        self.assertEqual(behavior, 'allow')
        self.assertEqual(queued['result'], 'queued')
        self.assertEqual(len(self.page['media']), 1)

    async def test_native_allowed_pretool_does_not_admit_other_owner_turn(self):
        self.native.phone_seen = False
        behavior, queued = await self.shared_call('agentj file show ~/work/a.png --json', pretool=True)
        self.assertEqual(behavior, 'deny')
        self.assertIsNone(queued)
        self.assertFalse(self.page.get('media'))

    async def test_shared_tilde_real_cli_and_hook_attaches_only_after_completion(self):
        behavior, queued = await self.shared_call('agentj file show ~/work/a.png --json')
        self.assertEqual(behavior, 'allow')
        self.assertEqual(len(self.page['media']), 1)
        result = json.loads(self.notices[-1].removeprefix('FILE_SHOW_RESULT: '))
        self.assertEqual(result['result'], 'attached_to_page')
        self.assertFalse(result['client_downloaded'])
        broker = self.host.peers.xfer.broker
        self.assertNotEqual(broker.receipt(file_show.request(str(self.image), cwd=str(self.work)))['result'], 'queued')
        broker.complete('file-call', True, queued)
        await broker.drain()
        self.assertEqual(len(self.page['media']), 1)

    async def test_shared_owner_turn_bash_after_cd_attaches(self):
        # the shared session's shell had cd'd below the project: native cwd (transcript line) is the request cwd
        sub = self.work / 'notes'; sub.mkdir()
        behavior, queued = await self.shared_call('agentj file show ~/work/a.png --label 图片 --json', wd=sub)
        self.assertEqual(behavior, 'allow')
        self.assertEqual(len(self.page['media']), 1)
        self.assertEqual(json.loads(self.notices[-1].removeprefix('FILE_SHOW_RESULT: '))['result'], 'attached_to_page')

    async def test_shared_owner_turn_cwd_outside_project_still_refused(self):
        out = self.root / 'elsewhere'; out.mkdir()
        (out / 'a.png').write_bytes(self.image.read_bytes())
        behavior, queued = await self.shared_call('agentj file show a.png --json', wd=out)
        self.assertEqual(behavior, 'allow')
        self.assertFalse(self.page.get('media'))
        self.assertEqual(json.loads(self.notices[-1].removeprefix('FILE_SHOW_RESULT: '))['why'], 'outside')

    async def test_shared_native_failure_never_attaches(self):
        await self.shared_call('agentj file show ~/work/a.png --json', success=False)
        self.assertFalse(self.page.get('media'))
        # st_AJrC fix1: a reported native failure is one plain failure line for the owner, never an attachment.
        self.assertEqual([json.loads(n.removeprefix('FILE_SHOW_RESULT: '))['why'] for n in self.notices], ['native_failed'])

    async def test_shared_expired_execution_never_attaches(self):
        await self.shared_call('agentj file show ~/work/a.png --json', mutate=self.host.peers.xfer.end_execution)
        self.assertFalse(self.page.get('media'))

    async def test_shared_changed_remote_send_never_attaches(self):
        from agentj.compose import Send
        from agentj import provenance
        def change():
            self.native.cur_send = Send('other-device', 'other turn', self.page['id'], source=provenance.phone())
        await self.shared_call('agentj file show ~/work/a.png --json', mutate=change)
        self.assertFalse(self.page.get('media'))

    async def test_shared_changed_page_never_attaches(self):
        def change():
            self.host.cur_turn = self.host.hist_add({'k':'you'}, '', 'open')['id']
        await self.shared_call('agentj file show ~/work/a.png --json', mutate=change)
        self.assertFalse(self.page.get('media'))

    async def test_shared_changed_project_never_attaches(self):
        def change(): self.host.agent_cfg = {**self.cfg, 'dir': str(self.root)}
        await self.shared_call('agentj file show ~/work/a.png --json', mutate=change)
        self.assertFalse(self.page.get('media'))
        self.assertEqual(json.loads(self.notices[-1].removeprefix('FILE_SHOW_RESULT: '))['result'], 'failure')

    async def test_background_email_peer_cannot_admit_file(self):
        from agentj import provenance
        from agentj.compose import Send
        sources = [provenance.system(), {'kind':'email','role':'owner','sender':'owner@example.test'},
                   {'kind':'same_owner','role':'task','fid':'peer','otg':[]}]
        for index, source in enumerate(sources):
            self.send = Send(self.phone.did, 'not paired owner', self.page['id'], source=source)
            self.native.cur_send = self.send; self.native.pending_source = source
            self.host.peers.xfer.begin_execution(self.send)
            inp = {'command':'agentj file show ~/work/a.png --json'}
            broker = self.host.peers.xfer.broker
            broker.register(str(index), 'Bash', inp, str(self.work))
            self.assertEqual((await broker.execute('Bash', inp, str(index)))['behavior'], 'deny')
            self.assertFalse(self.page.get('media'))

    async def test_native_tilde_socket_equivalent_and_file_guards(self):
        from agentj import provenance
        from test_inline_media_stream import PNG
        self.host.agent = SimpleNamespace(cur_send=self.send, native_source=provenance.phone())
        broker = self.host.peers.xfer.broker
        (self.work / 'link.png').symlink_to(self.image)
        (self.work / '.env').write_text('SYNTHETIC_TEST_VALUE=not-a-credential\n')
        outside = self.root / 'outside.png'; outside.write_bytes(PNG)
        secret_name = self.work / ('sk-' + 'or-v1-' + 'b'*48 + '.png'); secret_name.write_bytes(PNG)
        for index, path in enumerate(('~/work/a.png', '~/work/link.png', '~/work/.env', str(outside), str(secret_name))):
            inp = {'command': 'agentj file show ' + shlex.quote(path) + ' --json'}
            call = str(index)
            broker.register(call, 'Bash', inp, str(self.work))
            self.assertEqual((await broker.execute('Bash', inp, call))['behavior'], 'allow')
            req = file_show.request(path, cwd=str(self.work))
            # Exercise actual client/server receipt route without native harness credentials.
            from agentj.elevate import client_request
            import asyncio
            queued = await asyncio.to_thread(client_request, self.st, req, path=str(self.host.elevate.sock_path))
            self.assertEqual(queued['result'], 'queued')
            broker.complete(call, True, queued, 'Bash', inp, str(self.work))
            await broker.drain()
            result = json.loads(self.notices[-1].removeprefix('FILE_SHOW_RESULT: '))
            self.assertEqual(result['result'], 'attached_to_page' if index == 0 else 'failure')
        self.assertEqual(len(self.page['media']), 1)

    async def test_shared_phone_not_seen_cannot_register_or_attach(self):
        self.native.phone_seen = False
        behavior, queued = await self.shared_call('agentj file show ~/work/a.png --json')
        self.assertEqual(behavior, 'deny')
        self.assertIsNone(queued)
        self.assertFalse(self.page.get('media'))

    async def test_native_completion_identity_and_cwd_must_match(self):
        broker = self.host.peers.xfer.broker
        command = 'agentj file show ~/work/a.png --json'
        inp = {'command': command}
        req = file_show.request('~/work/a.png', cwd=str(self.work))
        for index, changes in enumerate(({'call':'wrong'}, {'native':('wrong','turn')},
                     {'inp':{'command': command + ' --label other'}}, {'cwd':str(self.root)}, {'success':False})):
            call = str(index)
            broker.register(call, 'Bash', inp, str(self.work), native=('thread','turn'))
            self.assertEqual((await broker.execute('Bash', inp, call))['behavior'], 'allow')
            queued = broker.receipt(req)
            args = dict(call=call, success=True, output=queued, tool='Bash', inp=inp, cwd=str(self.work), native=('thread','turn'))
            args.update(changes)
            broker.complete(**args); await broker.drain()
            self.assertFalse(self.page.get('media'))
            broker.calls.pop(call, None)

    async def test_different_cwd_cannot_unlock_admission(self):
        broker = self.host.peers.xfer.broker
        inp = {'command':'agentj file show ~/work/a.png --json'}
        broker.register('cwd-call', 'Bash', inp, str(self.work))
        self.assertEqual((await broker.execute('Bash', inp, 'cwd-call'))['behavior'], 'allow')
        self.assertEqual(broker.receipt(file_show.request('~/work/a.png', cwd=str(self.root)))['why'], 'native_admission_cwd_mismatch')
        self.assertFalse(self.page.get('media'))

    async def test_attachment_rejection_reasons_do_not_bypass_checks(self):
        from agentj import owner_call, provenance
        req = file_show.request('~/work/a.png', cwd=str(self.work))
        self.assertEqual((await file_show.attach(self.host, req, lambda: True, str(self.work)))['why'], 'native_context_missing')
        with owner_call.request(lambda: True):
            self.assertEqual((await file_show.attach(self.host, req, lambda: False, str(self.work)))['why'], 'expired')
            self.assertEqual((await file_show.attach(self.host, req, lambda: True, str(self.root)))['why'], 'project_changed')
            self.send.source = provenance.system()
            self.assertEqual((await file_show.attach(self.host, req, lambda: True, str(self.work)))['why'], 'owner_source_required')
            self.send.source = provenance.phone()
            self.page['end'] = 'done'
            self.assertEqual((await file_show.attach(self.host, req, lambda: True, str(self.work)))['why'], 'owner_page_inactive')
        self.assertFalse(self.page.get('media'))

    async def test_shared_plain_cli_preserves_native_completion_receipt(self):
        behavior, queued = await self.shared_call('agentj file show ~/work/a.png')
        self.assertEqual(behavior, 'allow')
        self.assertEqual(queued['result'], 'queued')
        self.assertEqual(len(self.page['media']), 1)
        self.assertEqual(json.loads(self.notices[-1].removeprefix('FILE_SHOW_RESULT: '))['result'], 'attached_to_page')
