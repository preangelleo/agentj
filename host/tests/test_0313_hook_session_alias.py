"""0.31.3 hook-session-alias: a paired remote's turn in a shared Claude session lost its owner admission
(`agentj file show` → native_admission_missing) because Claude Code published one session id in its registry (what
serve binds) and another in its hooks for the SAME process, and serve dropped every such hook as a foreign session,
silently: no UserPromptSubmit context, no PreToolUse / PermissionRequest admission, every turn ended without Stop, and
`shared_state_warning` lost its detail.

The served process's own hook (current session token + kernel parent = the served Claude, or /bin/sh under it) now
counts as the served session, one id per token. A headless child, a process outside the served tree, a second id, a
late hook from before /clear and a registry that moved stay foreign — and are logged once instead of dropped silently.
No owner-source rule changes.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import hashlib
import json
import os
import pathlib
import shlex
import socket
import sys
import time
import unittest
import uuid
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import provenance, shared, shared_hook, shared_turn_origin  # noqa: E402
import test_voye_process_phone as voye  # noqa: E402

REGISTRY_SID = 'voye-session'
HOOK_SID = str(uuid.UUID(int=0x0313))   # Claude's hook id differs from its registry id for the same process

# How the hook process hangs below the Claude-like child: Claude's own hook is its direct child (or under /bin/sh);
# a headless `claude -p` puts another process in between; a process outside the tree is another session.
WRAP = r'''
def W(a):
 w=os.environ.get('HOOK_WRAP','direct')
 if w=='sh': return ['/bin/sh','-c','"$@"; exit $?','sh',*a]
 if w=='grandchild': return [sys.executable,'-c','import subprocess,sys;sys.exit(subprocess.run(sys.argv[1:]).returncode)',*a]
 if w=='sibling': return [sys.executable,'-c',SIB,*a]
 return a
SIB=r"""
import os,subprocess,sys,time
data=sys.stdin.buffer.read();r,w=os.pipe();mid=os.fork()
if mid==0:
 os.setsid()
 if os.fork()==0:
  os.close(r)
  while os.getppid()==mid: time.sleep(.01)
  p=subprocess.run(sys.argv[1:],input=data,capture_output=True);os.write(w,p.stdout);os._exit(p.returncode)
 os._exit(0)
os.close(w);os.waitpid(mid,0);out=b''
while True:
 c=os.read(r,65536)
 if not c: break
 out+=c
sys.stdout.buffer.write(out)
"""
'''
CHILD = voye.CHILD.replace("sock,transcript,hook", WRAP.strip() + "\nsock,transcript,hook", 1).replace(
    "p=subprocess.run([sys.executable,hook,hook_sock,kind]", "p=subprocess.run(W([sys.executable,hook,hook_sock,kind])", 1)
assert CHILD != voye.CHILD and "W([sys.executable" in CHILD


class RealProcess(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from test_shared_file_show import NativeFlows
        await NativeFlows.asyncSetUp(self)

    def events(self):
        rows = []
        with contextlib.suppress(OSError, ValueError):
            for line in pathlib.Path(self.st.log_path).read_text().splitlines():
                rows.append(json.loads(line))
        return rows

    async def exercise(self, hook_sid, wrap='direct', other_holder=False):
        """A paired phone's turn in the served Claude process, whose hooks carry `hook_sid`; returns (pre, receipt)."""
        self.native.phone_seen = False
        peer = self.root / 'peer.sock'
        transcript = self.root / 'real-transcript.jsonl'
        self.native.transcript = transcript
        hook_sock = self.st.root / 'claude-hook.sock'
        channel = shared_hook.Channel(self.native, hook_sock)
        await channel.start()
        self.addAsyncCleanup(channel.stop)
        binary = self.root / 'bin'; binary.mkdir(exist_ok=True)
        cli = binary / 'agentj'
        cli.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -m agentj.cli "$@"\n')
        cli.chmod(0o700)
        command = 'agentj file show ' + shlex.quote(str(self.image)) + ' --json'
        env = dict(os.environ)
        env.update(HOME=str(self.home), XDG_CONFIG_HOME=str(self.root / 'config'),
                   XDG_CACHE_HOME=str(self.root / 'cache'), XDG_DATA_HOME=str(self.root / 'data'),
                   CLAUDE_CONFIG_DIR=str(self.root / 'claude'), AGENTJ_STATE_DIR=str(self.st.root),
                   AGENTJ_ELEVATE_SOCK=str(self.host.elevate.sock_path), AGENTJ_TEST='1',
                   AGENTJ_SKILL_LINK='off', AGENTJ_HARNESS_PREPARE='off',
                   PYTHONDONTWRITEBYTECODE='1', TEST_SESSION=hook_sid, HOOK_WRAP=wrap,
                   PYTHONPATH=str(pathlib.Path(__file__).resolve().parents[1]),
                   PATH=str(binary) + ':/usr/bin:/bin')
        proc = await asyncio.create_subprocess_exec(sys.executable, '-c', CHILD, str(peer), str(transcript),
            str(pathlib.Path(shared_hook.__file__)), str(hook_sock), command, str(self.work), 'phone',
            env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            self.assertEqual(await asyncio.wait_for(proc.stdout.readline(), 8), b'ready\n')
            self.native.session = {'sessionId': REGISTRY_SID, 'pid': proc.pid, 'cwd': str(self.work),
                                   'messagingSocketPath': str(peer), 'status': 'working'}
            registry = self.root / 'claude' / 'sessions'; registry.mkdir(parents=True, exist_ok=True)
            (registry / 'owner.json').write_text(json.dumps(self.native.session))
            if other_holder:      # another live Claude process in the same folder owns the hook's id
                holder = self.root / 'other.sock'
                s = socket.socket(socket.AF_UNIX); s.bind(str(holder)); self.addCleanup(s.close)
                (registry / 'other.json').write_text(json.dumps({'sessionId': hook_sid, 'pid': os.getpid(),
                    'cwd': str(self.work), 'messagingSocketPath': str(holder), 'status': 'idle'}))
            key = registry / f'{proc.pid}.{hashlib.sha256(str(peer).encode()).hexdigest()}.key'
            key.write_text(json.dumps({'peerToken': 'synthetic-peer-token'})); key.chmod(0o600)
            self.native.pending_text = 'show the file'
            self.native.pending_source = self.native.native_source = provenance.phone()
            self.native.native_request = shared_turn_origin.mint(self.native, self.send, 'show the file')
            self.native.session['_agentj_transcript_attestation'] = self.native.native_request
            try:
                await asyncio.wait_for(asyncio.to_thread(shared.claude_send, self.native.session, 'show the file',
                                                         provenance.phone()), 8)
            finally:
                self.native.session.pop('_agentj_transcript_attestation', None)
            self.assertEqual(await asyncio.wait_for(proc.stdout.readline(), 8), b'delivered\n')
            self.native.read_transcript()
            self.assertTrue(self.native.phone_seen, 'the paired phone delivery is the owner turn')
            self.native.issue_hook_token()
            proc.stdin.write(b'run\n'); await proc.stdin.drain()
            line = await asyncio.wait_for(proc.stdout.readline(), 12)
            if not line:
                self.fail('child exited before hook decision: ' + (await proc.stderr.read()).decode()[:1200])
            answer = json.loads(line)
            receipt = None
            if answer['decision'] != 'deny':
                result = json.loads(await asyncio.wait_for(proc.stdout.readline(), 12))
                receipt = json.loads(result['stdout'].splitlines()[-1])
                proc.stdin.write(b'complete\n'); await proc.stdin.drain()
                await asyncio.wait_for(proc.stdout.readline(), 12)
                await asyncio.wait_for(self.host.peers.xfer.broker.drain(), 4)
            _, err = await asyncio.wait_for(proc.communicate(), 8)
            self.assertEqual(proc.returncode, 0, err.decode()[:300])
            return answer['pre'], receipt
        finally:
            if proc.returncode is None:
                proc.kill(); await proc.wait()

    def assert_attached(self, pre, receipt):
        self.assertEqual(pre, 'ask')                      # the served session's PreToolUse reaches the broker
        self.assertEqual(receipt['result'], 'queued', receipt)
        self.assertEqual(len(self.page.get('media', [])), 1)

    def assert_foreign(self, pre, receipt):
        self.assertIsNone(pre)                            # no Agent J decision for another session
        self.assertEqual(receipt['why'], 'native_admission_missing', receipt)
        self.assertFalse(self.page.get('media'))

    # --- the incident path: phone turn, Claude's own hook under another id -----------------------------------
    async def test_own_hook_under_other_id_attaches(self):
        pre, receipt = await self.exercise(HOOK_SID)
        self.assert_attached(pre, receipt)
        adopted = [e for e in self.events() if e['ev'] == 'shared_hook_alias']
        self.assertEqual([e.get('result') for e in adopted], ['adopted'])        # once per token, not per hook

    async def test_own_hook_through_bin_sh_attaches(self):
        self.assert_attached(*await self.exercise(HOOK_SID, wrap='sh'))

    async def test_matching_id_unchanged(self):
        self.assert_attached(*await self.exercise(REGISTRY_SID))
        self.assertFalse([e for e in self.events() if e['ev'] == 'shared_hook_alias'])

    # --- never widened: these stay foreign (and are logged, not silent) ---------------------------------------
    async def test_headless_child_stays_foreign(self):
        self.assert_foreign(*await self.exercise(HOOK_SID, wrap='grandchild'))
        refused = [e for e in self.events() if e['ev'] == 'shared_hook_alias']
        self.assertTrue(refused and all(e.get('result') == 'refused' and e.get('reason') == 'process' for e in refused))

    async def test_other_process_stays_foreign(self):
        self.assert_foreign(*await self.exercise(HOOK_SID, wrap='sibling'))

    async def test_id_held_by_another_live_process_stays_foreign(self):
        self.assert_foreign(*await self.exercise(HOOK_SID, other_holder=True))
        self.assertIn('registry', [e.get('reason') for e in self.events() if e['ev'] == 'shared_hook_alias'])

    async def test_state_warning_keeps_detail(self):
        self.native.state._warn('state mismatch: hook=idle session_json=busy')
        rows = [e for e in self.events() if e['ev'] == 'shared_state_warning']
        self.assertTrue(rows and 'state mismatch' in rows[-1].get('detail', ''), rows)


class AliasRules(unittest.TestCase):
    """The rule itself, with the kernel chain and the registry given."""

    def setUp(self):
        self.logs = []
        host = mock.Mock(); host.st.log = lambda ev, **kw: self.logs.append((ev, kw))
        self.a = shared.SharedClaudeAgent.__new__(shared.SharedClaudeAgent)
        self.a.host, self.a.cfg = host, {'dir': '/w'}
        self.a.session = {'sessionId': 'aaaaaaaa-0000-0000-0000-000000000001', 'pid': 100}
        self.a.hook_token, self.a.hook_token_pid = 'tok', 100
        self.rows = [{'sessionId': self.a.session['sessionId'], 'pid': 100}]
        p = mock.patch.object(shared, 'claude_sessions', lambda *a, **k: list(self.rows)); p.start(); self.addCleanup(p.stop)

    def ev(self, sid, chain=(999, 100), name='PreToolUse', tok='tok'):
        return {'hook_event_name': name, 'session_id': sid, '_agentj_token': tok, '_agentj_peer': chain[0],
                '_agentj_chain': list(chain)}

    def check(self, event):
        self.assertTrue(self.a.authentic(event))
        return event['session_id'] == self.a.session['sessionId']

    def test_one_alias_per_token(self):
        self.assertTrue(self.check(self.ev('bbbbbbbb-0000-0000-0000-000000000002')))
        self.assertTrue(self.check(self.ev('bbbbbbbb-0000-0000-0000-000000000002')))
        self.assertFalse(self.check(self.ev('cccccccc-0000-0000-0000-000000000003')))     # a second id
        self.a.hook_token = 'tok2'                                                          # new binding / clear
        self.assertTrue(self.check(self.ev('cccccccc-0000-0000-0000-000000000003', tok='tok2')))

    def test_refusals(self):
        sid = 'bbbbbbbb-0000-0000-0000-000000000002'
        self.assertFalse(self.check(self.ev(sid, tok='forged')))                      # no session token
        self.assertFalse(self.check(self.ev(sid, tok=None)))
        self.assertFalse(self.check(self.ev('served:caller')))                        # not a Claude session id
        self.assertFalse(self.check(self.ev(sid, name='SessionStart')))               # lifecycle keeps its own path
        self.assertFalse(self.check(self.ev(sid, chain=(999, 7, 1))))                 # not below the served Claude
        self.assertFalse(self.check(self.ev(sid, chain=(999, 500, 100))))             # a process in between
        with mock.patch('agentj.core.process_evidence.exe', return_value='/usr/bin/bash'):
            self.assertTrue(self.check(self.ev(sid, chain=(999, 500, 100))))         # …unless it is the system shell
        self.a.hook_alias = None
        with mock.patch('agentj.core.process_evidence.exe', return_value='/tmp/bash'):
            self.assertFalse(self.check(self.ev(sid, chain=(999, 500, 100))))
        self.rows = [{'sessionId': 'dddddddd-0000-0000-0000-000000000004', 'pid': 100}]   # the registry moved
        self.assertFalse(self.check(self.ev(sid)))
        self.rows = [{'sessionId': self.a.session['sessionId'], 'pid': 100}, {'sessionId': sid, 'pid': 200}]
        self.assertFalse(self.check(self.ev(sid)))                                    # another process holds it
        reasons = {kw.get('reason') for ev, kw in self.logs if ev == 'shared_hook_alias' and kw.get('result') == 'refused'}
        self.assertTrue(reasons <= {'shape', 'process', 'registry', 'second'}, reasons)

    def test_late_hook_from_before_clear_never_takes_the_slot(self):
        # security review r1 ③: /clear rotates the token; an in-flight hook still holds the old one (10 s grace for the
        # served id) — under another id it must neither be adopted nor occupy the one alias of the new token
        self.a.hook_token_prev = ('old', time.monotonic() + 10)
        self.assertFalse(self.check(self.ev('eeeeeeee-0000-0000-0000-000000000005', tok='old')))
        self.assertIsNone(self.a.__dict__.get('hook_alias'))
        self.assertTrue(self.check(self.ev('bbbbbbbb-0000-0000-0000-000000000002')))

    def test_registry_read_once_per_window(self):
        # security review r1 ④: an adopted alias does not scan the registry on every hook of the turn
        calls = []
        with mock.patch.object(shared, 'claude_sessions', lambda *a, **k: calls.append(1) or list(self.rows)):
            for _ in range(5):
                self.assertTrue(self.check(self.ev('bbbbbbbb-0000-0000-0000-000000000002')))
            self.assertEqual(len(calls), 1)
            self.a.hook_alias = (*self.a.hook_alias[:2], time.monotonic() - 6)
            self.rows = [{'sessionId': 'dddddddd-0000-0000-0000-000000000004', 'pid': 100}]
            self.assertFalse(self.check(self.ev('bbbbbbbb-0000-0000-0000-000000000002')))   # re-read: moved

    def test_window_never_skips_the_process_check(self):
        # security review r2: inside the 5 s registry window a hook not below the served Claude is still refused
        sid = 'bbbbbbbb-0000-0000-0000-000000000002'
        self.assertTrue(self.check(self.ev(sid)))
        with mock.patch('agentj.core.process_evidence.exe', return_value='/usr/bin/claude'):
            for chain in ((999, 7, 1), (999, 500, 100), (999, 500, 400, 100)):
                self.assertFalse(self.check(self.ev(sid, chain=chain)))
        self.assertEqual([kw['reason'] for _, kw in self.logs if kw.get('result') == 'refused'], ['process'])
        self.assertTrue(self.check(self.ev(sid)))                                     # the own hook keeps the alias

    def test_refusal_log_resets_with_the_token(self):
        # security review r1 ⑤: a filled dedupe set never makes a later generation silent
        for n in range(70):
            self.check(self.ev(f'{n:08x}-0000-0000-0000-000000000000', chain=(999, 7, 1)))
        self.assertEqual(len([1 for ev, kw in self.logs if ev == 'shared_hook_alias']), 64)
        self.a.hook_token = 'tok2'
        self.check(self.ev('ffffffff-0000-0000-0000-000000000006', chain=(999, 7, 1), tok='tok2'))
        self.assertEqual(len([1 for ev, kw in self.logs if ev == 'shared_hook_alias']), 65)

    def test_refusal_logged_once_per_id(self):
        sid = 'bbbbbbbb-0000-0000-0000-000000000002'
        for _ in range(5):
            self.check(self.ev(sid, chain=(999, 7, 1)))
        self.assertEqual(len([1 for ev, kw in self.logs if ev == 'shared_hook_alias']), 1)


if __name__ == '__main__':
    unittest.main()
