"""Paid ticket st_oxUoy (co-22aee8, macOS, 0.31.13, Codex): a Host-refused `agentj busy run --detach` printed
"caller process is not live" yet exited 0, the background list stayed empty and nothing was delivered.

Two causes: (1) `cli.main` drops handler returns, so every `busy run` launch failure exited 0; (2) busy_native.policy
proved the caller with `busy_launch.procs()`, which is {} off Linux, so on macOS every native dispatch was refused as
"not live". Fix: a dispatch that never started exits non-zero (3 not accepted, 4 outcome unknown, 2 usage) with a
category, the receipt says `state: queued`, `busy list` tells queued from running, and macOS proves the caller with
the existing `process_evidence.darwin_row` while `_main_peer` stays fail-closed there (chairman via Jarvis 12-12: A).
The job's own exit code under foreground `busy run` stays 0 (pinned by test_p262).
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import busy, busy_native

HOST_DIR = Path(__file__).resolve().parents[1]


class _FakeServe:
    """A control socket that answers every request with `answer` (None: read the request, then hang up)."""

    def __init__(self, root, answer):
        self.answer, self.requests = answer, []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(Path(root) / 'control.sock'))
        self.sock.listen(4)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = b''
                while b'\n' not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                if data:
                    self.requests.append(json.loads(data.split(b'\n')[0]))
                if self.answer is not None:
                    conn.sendall((json.dumps(self.answer) + '\n').encode())

    def close(self):
        self.sock.close()


class DetachExit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='oxuoy-')
        self.root = Path(self.tmp.name) / 'state'
        self.root.mkdir()
        self.work = Path(self.tmp.name) / 'work'
        self.work.mkdir()
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *argv):
        env = dict(os.environ, AGENTJ_STATE_DIR=str(self.root), HOME=str(self.home), PYTHONPATH=str(HOST_DIR))
        return subprocess.run([sys.executable, '-c', 'from agentj.cli import main; import sys; sys.exit(main())', *argv],
                              cwd=self.work, env=env, capture_output=True, text=True, timeout=60)

    def test_refused_detach_exits_nonzero_with_category(self):
        serve = _FakeServe(self.root, {'ok': False, 'error': 'caller process is not live', 'category': 'caller_not_live',
                                       'state': 'not_accepted'})
        try:
            r = self.cli('busy', 'run', '--detach', '--who', 'w', '--label', 'job', '--', 'codex', 'exec', 'work')
        finally:
            serve.close()
        self.assertEqual(serve.requests[0]['cmd'], 'busy_native')
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn('not_accepted', r.stderr)
        self.assertIn('caller_not_live', r.stderr)
        self.assertIn('未接单', r.stderr)
        self.assertEqual(r.stdout, '')            # no receipt that could be mistaken for a launch

    def test_old_serve_refusal_without_category_still_nonzero(self):
        serve = _FakeServe(self.root, {'ok': False, 'error': 'caller process is not live'})
        try:
            r = self.cli('busy', 'run', '--detach', '--', 'codex', 'exec', 'work')
        finally:
            serve.close()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn('category=refused', r.stderr)

    def test_lost_answer_is_outcome_unknown_and_nonzero(self):
        serve = _FakeServe(self.root, None)
        try:
            r = self.cli('busy', 'run', '--detach', '--', 'codex', 'exec', 'work')
        finally:
            serve.close()
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn('outcome_unknown', r.stderr)
        self.assertIn('never replay', r.stderr)

    def test_no_host_is_not_accepted_and_nonzero(self):
        r = self.cli('busy', 'run', '--detach', '--', 'codex', 'exec', 'work')
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn('host_unreachable', r.stderr)
        self.assertIn('hidden inside the Agent sandbox', r.stderr)    # security r1 F5: not only "not running"

    def test_accepted_detach_prints_queued_receipt_and_exits_zero(self):
        serve = _FakeServe(self.root, {'ok': True, 'key': 'run:123456abcdef', 'state': 'queued', 'next': 'end_turn'})
        try:
            r = self.cli('busy', 'run', '--detach', '--', 'codex', 'exec', 'work')
        finally:
            serve.close()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)['state'], 'queued')

    def test_usage_error_exits_nonzero(self):
        self.assertEqual(self.cli('busy', 'run', '--detach').returncode, 2)

    def test_customer_usage_repro_bare_dashdash_exits_2(self):
        # Jarvis 12-12 23:0x: the customer's own repro — valid who/label, `--` and no command: handler 2, terminal was 0
        r = self.cli('busy', 'run', '--detach', '--who', 'w', '--label', 'job', '--')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_unexpected_detach_exception_exits_nonzero(self):
        # the customer's second repro: detach raising RuntimeError → handler 1, cli.main None, exit 0 before the fix
        env = dict(os.environ, AGENTJ_STATE_DIR=str(self.root), HOME=str(self.home), PYTHONPATH=str(HOST_DIR))
        code = ('import sys; from unittest.mock import patch; import agentj.busy_dispatch as d; from agentj.cli import main\n'
                'with patch.object(d, "detach", side_effect=RuntimeError("synthetic")):\n    sys.exit(main())')
        r = subprocess.run([sys.executable, '-c', code, 'busy', 'run', '--detach', '--', 'codex', 'exec', 'work'],
                           cwd=self.work, env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, '')

    def test_other_dispatch_entries_never_exit_zero_on_refusal(self):
        # 举一反三: the workflow dispatcher and the registered-CEO delegate had the same dropped return (no Host here).
        r = self.cli('capability', 'dispatch', '--workflow', 'synthetic-wf', '--json')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('no_serve', r.stdout)
        r = self.cli('busy', 'delegate', '--workflow', 'synthetic-wf', '--data', 'x')
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('host_unreachable', r.stdout)
        r = self.cli('busy', 'start', '--label', 'x')       # no live --pid: nothing registered
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_unwritable_work_directory_exits_nonzero(self):
        self.work.chmod(0o500)
        try:
            r = self.cli('busy', 'run', '--', sys.executable, '-c', 'pass')
        finally:
            self.work.chmod(0o700)
        self.assertEqual(r.returncode, 1, r.stderr)


def _codex_host(proc_pid=None, start=None):
    agent = SimpleNamespace(kind='codex', cfg={'kind': 'codex', 'dir': '/synthetic', 'fence': True, 'model': 'm0'},
                            thread={'sandbox': {'type': 'readOnly'}}, proc=SimpleNamespace(pid=proc_pid, returncode=None))
    return SimpleNamespace(agent=agent, _agent_pids=lambda: [], hist=SimpleNamespace(epoch=1),
                           busy=SimpleNamespace(context={'main': {'pid': proc_pid, 'proc_start': start}}))


class DarwinCaller(unittest.TestCase):
    TOKEN = 'Sat Dec 12 20:24:00 2026'

    def policy(self, host, row, origin):
        from agentj import approval_material, busy_launch, provenance
        from agentj.core import process_evidence
        rows = row if isinstance(row, dict) else {123: row}
        with patch.object(busy_native.sys, 'platform', 'darwin'), \
             patch.object(busy_launch, 'procs', return_value={}), \
             patch.object(process_evidence, 'darwin_row', side_effect=lambda pid: rows.get(pid)), \
             patch.object(provenance, 'turn_source', return_value={}), \
             patch.object(approval_material, 'verified_caller_origin', return_value=origin):
            return busy_native.policy(host, {'argv': ['codex', 'exec', 'work'], 'cwd': '/synthetic'}, 123, os.getuid())

    def test_live_mac_caller_with_verified_origin_is_admitted(self):
        text, cfg, origin, mode, start = self.policy(_codex_host(), (1, 1797076000.0, self.TOKEN), {'verified': True})
        # security r1 F3: the binding uses the exact kernel start, not the 1-second lstart rendering
        self.assertEqual((text, mode, start), ('work', 'read-only', '1797076000.000000'))
        self.assertTrue(origin['verified'])

    def test_dead_or_foreign_mac_caller_is_refused_with_category(self):
        with self.assertRaises(busy_native.Refusal) as cm:
            self.policy(_codex_host(), None, {'verified': True})
        self.assertEqual(cm.exception.category, 'caller_not_live')

    def test_mac_main_peer_stays_fail_closed(self):
        # Even a caller that IS the main harness process, with a matching start, does not get the ordinary-work path
        # on macOS: only a verified owner origin (approval_material._darwin_scope) admits a Mac dispatch.
        host = _codex_host(proc_pid=123, start=self.TOKEN)
        with self.assertRaises(busy_native.Refusal) as cm:
            self.policy(host, (1, 1797076000.0, self.TOKEN), {'verified': False})
        self.assertEqual(cm.exception.category, 'source_unverified')
        self.assertFalse(busy_native._main_peer(host, 123, {123: (1, None, self.TOKEN, 0.0)}, platform='darwin'))

    def test_mac_independent_terminal_path_is_refused(self):
        # security r1 F1: off Linux an orphaned, env-cleaned Agent process with a fresh pty could pass the kernel/TTY
        # gate and get `host` trust; a Mac dispatch therefore never takes the terminal path.
        from agentj import approval_material, busy_launch, ctl_auth, provenance
        from agentj.core import process_evidence
        with patch.object(busy_native.sys, 'platform', 'darwin'), patch.object(busy_launch, 'procs', return_value={}), \
             patch.object(process_evidence, 'darwin_row', return_value=(1, 1797076000.0, self.TOKEN)), \
             patch.object(provenance, 'turn_source', return_value={}), \
             patch.object(approval_material, 'verified_caller_origin', return_value=None), \
             patch.object(ctl_auth, 'refusal', return_value=None), patch.object(ctl_auth, 'has_tty', return_value=True):
            with self.assertRaises(busy_native.Refusal) as cm:
                busy_native.policy(_codex_host(), {'argv': ['codex', 'exec', '--sandbox', 'read-only', 'w'],
                                                   'cwd': '/synthetic'}, 123, os.getuid())
        self.assertEqual(cm.exception.category, 'source_unverified')
        # the same caller on Linux still has the independent-terminal path (unchanged)
        with patch.object(busy_native.sys, 'platform', 'linux'), \
             patch.object(busy_launch, 'procs', return_value={123: (1, 123, '42', 0)}), \
             patch.object(provenance, 'turn_source', return_value={}), \
             patch.object(approval_material, 'verified_caller_origin', return_value=None), \
             patch.object(ctl_auth, 'refusal', return_value=None), patch.object(ctl_auth, 'has_tty', return_value=True):
            got = busy_native.policy(_codex_host(), {'argv': ['codex', 'exec', '--sandbox', 'read-only', 'w'],
                                                     'cwd': '/synthetic'}, 123, os.getuid())
        self.assertIs(type(got[2]), busy_native._TerminalOrigin)

    def test_mac_relay_dispatch_and_query_stay_refused(self):
        # security r1 F2: opening native dispatch on macOS does not open AgentsRelay dispatch / health / query there.
        from agentj import agentsrelay_dispatch
        with patch.object(agentsrelay_dispatch.sys, 'platform', 'darwin'), \
             patch.object(busy_native, 'policy', side_effect=AssertionError('policy must not be reached')):
            with self.assertRaisesRegex(ValueError, 'relay_dispatch_refused'):
                asyncio.run(agentsrelay_dispatch.start(_codex_host(), {'argv': ['codex', 'exec', 'w']}, 123, os.getuid()))
            with self.assertRaisesRegex(ValueError, 'relay_dispatch_refused'):
                agentsrelay_dispatch.query(_codex_host(), {'operation': 'stats'}, 123, os.getuid())

    def test_linux_unchanged_dead_caller(self):
        from agentj import busy_launch
        with patch.object(busy_native.sys, 'platform', 'linux'), patch.object(busy_launch, 'procs', return_value={}):
            with self.assertRaises(busy_native.Refusal) as cm:
                busy_native.policy(_codex_host(), {'argv': ['codex', 'exec', 'w'], 'cwd': '/synthetic'}, 123, os.getuid())
        self.assertEqual(cm.exception.category, 'caller_not_live')


class HostAnswer(unittest.TestCase):
    def test_refusal_answer_names_state_and_category(self):
        got = busy_native.refusal_answer(busy_native.Refusal('caller_not_live', 'caller process is not live'))
        self.assertEqual(got, {'ok': False, 'state': 'not_accepted', 'category': 'caller_not_live',
                               'error': 'caller process is not live'})
        self.assertEqual(busy_native.refusal_answer(ValueError('one explicit native prompt is required'))['category'],
                         'refused')

    def test_serve_handler_uses_the_refusal_answer(self):
        src = (HOST_DIR / 'agentj' / 'serve.py').read_text()
        block = src[src.index('elif cmd == "busy_native":'):src.index('elif cmd == "busy_launch":')]
        self.assertIn('busy_native.refusal_answer(exc)', block)
        self.assertIn('"busy_native_refused", busy_refusal=', block)
        self.assertIn('re.fullmatch(r"run:[a-f0-9]{12}", req["key"])', block)     # security r1 F4: validated key only

    def test_refusal_log_keeps_category_and_busy_key_only(self):
        import io
        from agentj.state import State
        with tempfile.TemporaryDirectory() as tmp:
            st = State(Path(tmp))
            st.log('busy_native_refused', busy_refusal='caller_not_live', busy_key='run:123456abcdef')
            text = (Path(tmp) / 'host.log').read_text() if (Path(tmp) / 'host.log').exists() else ''
            if not text:
                text = ''.join(p.read_text() for p in Path(tmp).rglob('host.log*'))
        self.assertIn('busy_native_refused', text)
        self.assertIn('caller_not_live', text)
        self.assertIn('run:123456abcdef', text)       # the allow-list keeps it (a bare `key` field would be dropped)

    def test_receipt_state_is_queued(self):
        from agentj import busy_launch
        with tempfile.TemporaryDirectory() as tmp:
            launch = busy_launch.Launch(tmp)
            host = SimpleNamespace(stopped=lambda: False, st=SimpleNamespace(root=tmp), busy=SimpleNamespace(launch=launch),
                                   agent=SimpleNamespace(kind='codex', thread={}), hist=SimpleNamespace(epoch=1))
            cfg = {'kind': 'codex', 'dir': tmp, '_native_permissions': {}}

            async def run(*_):
                return 0
            with patch.object(busy_native, 'policy', return_value=('work', cfg, {'verified': True}, 'read-only', '42')), \
                 patch.object(busy_native, 'run', run), patch.object(busy_launch, 'procs', return_value={}), \
                 patch.object(busy_native, 'Dispatch', side_effect=ValueError):
                receipt = asyncio.run(busy_native.start(host, {'key': 'run:123456abcdef', 'label': 'job'}, 123, os.getuid()))
            self.assertEqual(receipt['state'], 'queued')
            self.assertIn('queued', receipt['detail'])


class Registration(unittest.TestCase):
    """Jarvis 12-12: a refused dispatch registers nothing; an accepted one exactly once (a replay of the same key returns
    the same receipt, a different caller on that key is refused and adds nothing)."""

    def _host(self, tmp):
        from agentj import busy_launch
        return SimpleNamespace(stopped=lambda: False, st=SimpleNamespace(root=tmp),
                               busy=SimpleNamespace(launch=busy_launch.Launch(tmp)),
                               agent=SimpleNamespace(kind='codex', thread={}), hist=SimpleNamespace(epoch=1))

    def _items(self, tmp):
        return sorted(p.name for p in Path(tmp).rglob('*.json') if 'run_' in p.name or 'run:' in p.name)

    def _start(self, host, tmp, req, pid=123, policy=None):
        from agentj import busy_launch

        async def run(*_):
            return 0
        cfg = {'kind': 'codex', 'dir': tmp, '_native_permissions': {}}
        pol = policy or (lambda *a, **k: ('work', cfg, {'verified': True}, 'read-only', '42'))
        with patch.object(busy_native, 'policy', side_effect=pol), patch.object(busy_native, 'run', run), \
                patch.object(busy_launch, 'procs', return_value={}), patch.object(busy_native, 'Dispatch', side_effect=ValueError):
            return asyncio.run(busy_native.start(host, req, pid, os.getuid()))

    def test_refused_registers_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = self._host(tmp)

            def refuse(*_a, **_k):
                raise busy_native.Refusal('caller_not_live', 'caller process is not live')
            with self.assertRaises(busy_native.Refusal):
                self._start(host, tmp, {'key': 'run:123456abcdef', 'label': 'job'}, policy=refuse)
            self.assertEqual((host.busy.launch.jobs, host.__dict__.get('_busy_native', {})), ({}, {}))
            self.assertEqual(self._items(tmp), [])

    def test_accepted_registers_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = self._host(tmp)
            req = {'key': 'run:123456abcdef', 'label': 'job'}
            first = self._start(host, tmp, req)
            again = self._start(host, tmp, req)
            self.assertEqual(again, first)
            with self.assertRaises(busy_native.Refusal) as e:
                self._start(host, tmp, req, pid=999)
            self.assertEqual(e.exception.category, 'bad_request')
            self.assertEqual(list(host.busy.launch.jobs), ['run:123456abcdef'])
            self.assertEqual(list(host._busy_native), ['run:123456abcdef'])
            self.assertEqual(len(self._items(tmp)), 1, self._items(tmp))


class ListStates(unittest.TestCase):
    def test_list_line_tells_queued_from_running(self):
        self.assertIn('排队中 / queued', busy.state_label({'status': 'queued'}))
        self.assertIn('执行中 / running', busy.state_label({'status': 'running'}))
        self.assertIn('停滞 / stalled', busy.state_label({'status': 'stalled'}))
        self.assertEqual(busy.state_label({}), '')

    def test_cli_list_shows_queued_item_as_waiting(self):
        import contextlib
        import io
        import time
        with tempfile.TemporaryDirectory() as tmp:
            # 0.31.17: the real shape busy_native.start() writes while the job waits for capacity — no pid yet
            it = busy.item('run:123456abcdef', '掌枢', 'ceo', '排队的活', cwd=tmp, harness='codex')
            it.update(started=time.time(), status='queued', since=time.time() - 120)
            busy.write_item(tmp, it)
            with patch('agentj.cli._ctl_quiet', return_value=None), patch.object(busy, '_root', return_value=tmp), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(busy.cmd_busy(SimpleNamespace(busy_cmd='list', no_units=True, json=False)), 0)
            line = [x for x in out.getvalue().splitlines() if '排队的活' in x][0]
            self.assertIn('排队中 / queued', line)
            self.assertIn('已排队', line)
            self.assertNotIn('执行中', line)


if __name__ == '__main__':
    unittest.main()


class EstopDuringStopWait(unittest.IsolatedAsyncioTestCase):
    """security r2 R2-1: Stop, then 全部停止 while `_ready` waits for the halted app-server — the dequeued message must
    not reach a fresh app-server (no spawn, no turn/start); the central deliver guard refuses it for every harness."""

    def _send(self):
        from agentj import compose
        return compose.Send('dev-synthetic', 's' * 22, 7, text='qz9 work')

    async def test_ready_does_not_respawn_under_estop(self):
        from unittest.mock import AsyncMock
        from agentj.agent_codex import CodexAgent
        p = SimpleNamespace(_agentj_requested_stop=True, returncode=-15, wait=AsyncMock(return_value=-15))
        s = self._send()
        me = SimpleNamespace(proc=p, host=SimpleNamespace(stopped=lambda: True), cur_send=s,
                             _spawn=AsyncMock(return_value=True), _thread=AsyncMock(return_value=True))
        self.assertFalse(await CodexAgent._ready(me))
        me._spawn.assert_not_awaited()
        me._thread.assert_not_awaited()
        self.assertEqual(s.state, 'cancelled')
        self.assertIsNone(me.proc)

    async def test_ready_respawns_after_plain_stop(self):
        from unittest.mock import AsyncMock
        from agentj.agent_codex import CodexAgent
        p = SimpleNamespace(_agentj_requested_stop=True, returncode=-15, wait=AsyncMock(return_value=-15))
        me = SimpleNamespace(proc=p, host=SimpleNamespace(stopped=lambda: False), cur_send=self._send(),
                             _spawn=AsyncMock(return_value=True), _thread=AsyncMock(return_value=True))
        self.assertTrue(await CodexAgent._ready(me))
        me._spawn.assert_awaited_once()

    async def test_deliver_refuses_under_estop(self):
        from unittest.mock import AsyncMock
        from agentj import agent
        s, fn = self._send(), AsyncMock(return_value=True)
        me = SimpleNamespace(cur_send=s, host=SimpleNamespace(stopped=lambda: True))
        with self.assertRaises(agent.Withdrawn):
            await agent.Agent.deliver(me, fn)
        fn.assert_not_awaited()
        self.assertEqual(s.state, 'cancelled')

    def _host(self):
        calls = []
        h = SimpleNamespace(stopped=lambda: True, calls=calls,
                            queue_dropped=lambda item, why="stopped": calls.append((item, why)))
        return h

    async def test_r3_estop_withdrawal_tells_the_phone(self):
        """security r3: the withdrawn message goes through host.queue_dropped (say_state cancelled, uploads released)."""
        from unittest.mock import AsyncMock
        from agentj import agent
        from agentj.agent_codex import CodexAgent
        s, h = self._send(), self._host()
        with self.assertRaises(agent.Withdrawn):
            await agent.Agent.deliver(SimpleNamespace(cur_send=s, host=h), AsyncMock(return_value=True))
        self.assertEqual(h.calls, [(s, 'stopped')])
        p = SimpleNamespace(_agentj_requested_stop=True, returncode=-15, wait=AsyncMock(return_value=-15))
        s2, h2 = self._send(), self._host()
        me = SimpleNamespace(proc=p, host=h2, cur_send=s2, _spawn=AsyncMock(return_value=True), _thread=AsyncMock())
        self.assertFalse(await CodexAgent._ready(me))
        self.assertEqual((h2.calls, s2.state), ([(s2, 'stopped')], 'cancelled'))

    async def test_r3_estop_never_rewrites_a_delivered_message(self):
        from unittest.mock import AsyncMock
        from agentj import agent
        s, h = self._send(), self._host()
        s.state = 'delivered'                       # a native retry after the process died
        with self.assertRaises(agent.Withdrawn):
            await agent.Agent.deliver(SimpleNamespace(cur_send=s, host=h), AsyncMock(return_value=True))
        self.assertEqual((s.state, h.calls), ('delivered', []))

    def test_r3_queue_dropped_sends_say_state_and_releases_uploads(self):
        from agentj import agent, serve
        s = self._send()
        s.blobs = ['blob-1']
        posted, released, hist = [], [], []
        h = SimpleNamespace(uploads=SimpleNamespace(release=released.append), hist_update=lambda *a, **k: hist.append(a),
                            _post=lambda *a: posted.append(a), _send_device=object(), st=SimpleNamespace(log=lambda *a, **k: None))
        h.queue_dropped = lambda item, why="stopped": serve.Host.queue_dropped(h, item, why)
        with patch.object(serve, "_rcpt", lambda *a: None):
            agent.drop_stopped(h, s)
        self.assertEqual(s.state, 'cancelled')
        self.assertEqual(released, [['blob-1']])
        self.assertEqual([a[2] for a in posted], [{"t": "say_state", "sid": s.sid, "s": "cancelled", "why": "stopped"}])
