"""vr-0324-release-1220b: `agentj secret give --peer` from the owner's served Claude session in an owner turn.

Real case (12-19): the shared main session runs Bash natively allowed (auto mode), so no PermissionRequest ever reached the
owner broker; the call was never admitted and the CLI printed only `refused — caller`. The sender-side signed grant stays
mandatory; other turn sources stay refused."""
import _hermetic  # noqa: F401
import io
import json
import os
import pathlib
import shlex
import sys
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import test_shared_file_show as base
from agentj import owner_broker


class CallerSentence(unittest.TestCase):
    def test_caller_refusal_is_a_plain_sentence(self):
        from agentj import elevate
        err = io.StringIO()
        with redirect_stderr(err), patch('sys.stdout', io.StringIO()):
            self.assertNotEqual(elevate._sx_report({'result': 'refused', 'why': 'caller'}, False), 0)
        line = err.getvalue()
        self.assertIn('主人回合', line)
        self.assertIn("owner's own main Agent session", line)
        self.assertNotRegex(line, r'— caller\s*$')

    def test_compound_command_is_never_a_registered_secret_call(self):
        # The 12-19 shape: assignments, `$f` and a pipe around the command — the sentence tells the agent to run it alone.
        self.assertIsNone(owner_broker.parse('Bash', {'command': "f=/tmp/x; agentj secret give --peer Lambo --name K "
                                                      "--src file:$f --why w 2>&1 | tail -6"}, '/tmp'))


class IndependentClaudeHook(unittest.TestCase):
    decision = base.IndependentClaudeHook.decision

    def test_native_auto_allow_routes_key_transfers_to_the_owner_broker(self):
        for command in ("agentj secret give --peer Lambo --name K --why w", "agentj secret ask --peer Lambo --name K --why w"):
            self.assertEqual(self.decision(command), 'ask', command)
        # Security review N1: revoking is not routed by this hook, so auto-allowed sessions gain no new revoke path.
        for command in ("agentj secret grants", "agentj secret grants --revoke abc",
                        "f=x; agentj secret give --peer Lambo --name K --why w"):
            self.assertIsNone(self.decision(command), command)


class OwnerTurnGive(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = base.NativeFlows.asyncSetUp

    async def give(self, command):
        """Real authenticated hook, host-read transcript, natively allowed Bash (PreToolUse only), CLI, UDS, completion."""
        import asyncio
        import socket
        from agentj import provenance, shared_hook, shared_turn_origin
        signed = self.stub_signer()
        registry = self.root / 'claude' / 'sessions'; registry.mkdir(parents=True, exist_ok=True)
        messaging = socket.socket(socket.AF_UNIX)
        messaging_path = self.root / 'native.sock'
        messaging.bind(str(messaging_path)); self.addCleanup(messaging.close)
        transcript = self.root / 'transcript.jsonl'
        self.native.transcript = transcript
        self.native.phone_seen = False
        self.native.session = {'sessionId': 'sx-session', 'pid': os.getpid(), 'cwd': str(self.work)}
        self.native.pending_text = 'give the key'
        self.native.native_source = self.native.pending_source
        att = self.native.native_request = shared_turn_origin.mint(self.native, self.send, 'give the key')
        transcript.write_text(json.dumps({'type': 'user', 'isMeta': True, 'sessionId': 'sx-session',
            'origin': {'kind': 'peer', 'name': provenance.PHONE, 'msg_id': att.record_id},
            'message': {'content': provenance.envelope('synthetic-socket', 'give the key',
                                                       self.native.pending_source)}}) + '\n')
        self.native.read_transcript()
        self.assertTrue(self.native.phone_seen)
        binary = self.root / 'bin'; binary.mkdir()
        (binary / 'agentj').write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -m agentj.cli "$@"\n')
        (binary / 'systemctl').write_text('#!/bin/sh\nexit 1\n')
        for f in binary.iterdir():
            f.chmod(0o700)
        hookpath = self.st.root / 'claude-hook.sock'
        channel = shared_hook.Channel(self.native, hookpath)
        await channel.start(); self.addAsyncCleanup(channel.stop)
        code = r'''
import json,sys,subprocess,pathlib
hook,path,transcript,command,wd=sys.argv[1:]
sys.stdin.readline()
block={'type':'tool_use','id':'sx-call','name':'Bash','input':{'command':command}}
with open(transcript,'a') as f: f.write(json.dumps({'type':'assistant','cwd':wd,'message':{'id':'msg','role':'assistant','content':[block]}})+'\n')
event={'session_id':'sx-session','cwd':wd,'tool_name':'Bash','tool_input':{'command':command},'tool_use_id':'sx-call'}
def emit(kind,**extra):
    p=subprocess.run([sys.executable,hook,path,kind],input=json.dumps(dict(event,hook_event_name=kind,**extra)),capture_output=True,text=True)
    return json.loads(p.stdout or '{}')
pre=emit('PreToolUse').get('hookSpecificOutput',{}).get('permissionDecision')
answer=emit('PermissionRequest').get('hookSpecificOutput',{}).get('decision',{}) if pre=='ask' else {}
print(json.dumps({'pre':pre,'decision':answer}),flush=True)
if pre!='deny' and answer.get('behavior','allow')=='allow':
    p=subprocess.run(command,shell=True,capture_output=True,text=True,cwd=wd)
    print(json.dumps({'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr}),flush=True)
    sys.stdin.readline()
    emit('PostToolUse',tool_response={'stdout':p.stdout,'exitCode':p.returncode})
print('{}',flush=True)
'''
        env = {k: os.environ[k] for k in ('HOME', 'XDG_CONFIG_HOME', 'CLAUDE_CONFIG_DIR')}
        env.update(PATH=str(binary) + ':/usr/bin:/bin', AGENTJ_TEST='1', AGENTJ_SKILL_LINK='off',
                   AGENTJ_HARNESS_PREPARE='off', AGENTJ_STATE_DIR=str(self.st.root),
                   AGENTJ_ELEVATE_SOCK=str(self.host.elevate.sock_path), PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=str(pathlib.Path(__file__).resolve().parents[1]))
        proc = await asyncio.create_subprocess_exec(sys.executable, '-c', code, str(pathlib.Path(shared_hook.__file__)),
            str(hookpath), str(transcript), command, str(self.work), env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            self.native.session = {'sessionId': 'sx-session', 'pid': proc.pid, 'cwd': str(self.work),
                                   'messagingSocketPath': str(messaging_path), 'status': 'working'}
            (registry / 'owner.json').write_text(json.dumps(self.native.session))
            self.native.issue_hook_token()
            proc.stdin.write(b'go\n'); await proc.stdin.drain()
            hook = json.loads(await asyncio.wait_for(proc.stdout.readline(), 10))
            ran = json.loads(await asyncio.wait_for(proc.stdout.readline(), 15))
            if ran:
                proc.stdin.write(b'complete\n'); await proc.stdin.drain()
            await asyncio.wait_for(proc.communicate(), 10)
            await asyncio.wait_for(self.host.peers.xfer.broker.drain(), 5)
            return hook, ran, signed
        finally:
            if proc.returncode is None:
                proc.kill(); await proc.wait()

    def stub_signer(self):
        """The UV card is the only stub: the owner declines it, so nothing moves; `_sign`'s own source gate stays real."""
        from agentj import owner_grant as og
        x, signed, ask = self.host.peers.xfer, [], self.host.ask

        async def card(tool, inp, *a, **kw):
            if tool != og.TOOL:
                return await ask(tool, inp, *a, **kw)
            signed.append((inp['otg'], kw.get('require_passkey')))
            return {'behavior': 'deny'}
        stubs = [patch.object(x, '_resolve', return_value=('AJ-PEER-SAME-OWNER', None)), patch.object(self.host, 'ask', card)]
        if getattr(self.host.peers, 'keys', None) is None:
            stubs.append(patch.object(self.host.peers, 'keys', type('K', (), {'id': 'AJ-SELF'})(), create=True))
        for s in stubs:
            s.start(); self.addCleanup(s.stop)
        return signed

    def command(self):
        src = self.work / 'demo.txt'
        src.write_text('synthetic-demo-value\n'); src.chmod(0o600)
        return f"agentj secret give --peer Lambo --name DEMO_TOKEN --src file:{src} --why 'move it'"

    async def test_owner_turn_give_is_admitted_and_reaches_the_signer(self):
        hook, ran, signed = await self.give(self.command())
        self.assertEqual(hook, {'pre': 'ask', 'decision': {'behavior': 'allow', 'updatedInput': {'command': self.command()}}}, ran)
        self.assertEqual(ran['exit'], 0, ran['stderr'])
        self.assertIn('SECRET_TASK_PENDING', ran['stdout'])
        self.assertEqual(len(signed), 1)
        self.assertEqual([s['name'] for s in signed[0][0]['steps']], ['DEMO_TOKEN'])
        self.assertIs(signed[0][1], True)
        self.assertIn('SECRET_TASK_RESULT: ' + json.dumps({'result': 'refused', 'why': 'owner'}), self.notices)

    def other_turn(self, source):
        from agentj.compose import Send
        self.send = Send(self.phone.did, 'not the owner', self.page['id'], source=source)
        self.native.cur_send, self.native.pending_source = self.send, source
        self.host.peers.xfer.begin_execution(self.send)

    async def test_peer_session_turn_never_reaches_the_signer(self):
        # 12-19: the first two attempts ran in a colleague-session turn; that source must never get a grant card.
        self.other_turn({'kind': 'unknown', 'role': 'group'})
        hook, ran, signed = await self.give(self.command())
        self.assertFalse(signed)
        self.assertIn('SECRET_TASK_RESULT: ' + json.dumps({'result': 'refused', 'why': 'owner_source'}), self.notices)

    async def test_non_owner_sources_never_reach_the_signer(self):
        from agentj import owner_call, provenance
        signed = self.stub_signer()
        req = owner_broker.parse('Bash', {'command': self.command()}, str(self.work))
        for source in (provenance.system(), {'kind': 'email', 'role': 'owner', 'sender': 'o@example.com'},
                       {'kind': 'same_owner', 'role': 'task', 'fid': 'peer', 'otg': []}):
            self.other_turn(source)
            with owner_call.request(lambda: True), provenance.request_source(source):
                res = await self.host.peers.xfer.cli(req, req['cwd'])
            self.assertEqual(res['result'], 'refused', source)
            self.assertFalse(signed, source)

if __name__ == '__main__':
    unittest.main()
