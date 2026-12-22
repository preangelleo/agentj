"""Replay the reviewer's check-051 cutoff with isolated native processes."""
import _hermetic  # noqa: F401,I001

import asyncio
from contextlib import ExitStack
from importlib import import_module
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentj import __version__, names, restart_gate, service, service_recovery, shared, shared_pty
from agentj.serve import Host
from agentj.state import State
from _pty_host import as_host

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'release'))


def load_local_install():
    try:
        return import_module('local_install')
    except ModuleNotFoundError as exc:
        if exc.name != 'local_install':
            raise
        raise RuntimeError('gray cutover requires release/local_install.py from the matching full checkout') from exc


SID = '11111111-1111-4111-8111-111111111111'
UNIT = 'agentj-fixture.service'
NATIVE = """
import json, os, pathlib, socket, sys, time

sid = sys.argv[sys.argv.index('--resume') + 1]
root = pathlib.Path.cwd()
address = root / ('socket-' + str(os.getpid()))
peer = socket.socket(socket.AF_UNIX)
peer.bind(str(address))
peer.listen(10)
registry = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR']) / 'sessions'
registry.mkdir(parents=True, exist_ok=True)
row = dict(pid=os.getpid(), cwd=str(root), sessionId=sid, kind='interactive',
           messagingSocketPath=str(address), status='idle', startedAt=int(time.time()*1000))
(registry / (str(os.getpid()) + '.json')).write_text(json.dumps(row))
while True:
    connection, _ = peer.accept()
    connection.close()
"""


def setUpModule():     # 0.31.7 (co-086342): these cases pin the single-sample legacy gate; the re-sampling window
    patcher = patch.object(restart_gate, "LEGACY_RECHECK", 0)    # has its own tests (test_0317_legacy_gate_recheck)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


@unittest.skipUnless(sys.platform == 'linux', 'Linux systemd cutover')
class LegacyResume(unittest.IsolatedAsyncioTestCase):
    @as_host
    async def test_old_pty_cutover_at_deadline_automatically_resumes(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                await self.cutover(entry, 'owned_pty')

    @as_host
    async def test_work_after_final_idle_sample_automatically_resumes(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                await self.cutover(entry, 'after_idle')

    @as_host
    async def test_slow_final_probe_cannot_extend_the_legacy_deadline(self):
        for scenario in ('slow_probe', 'slow_manager'):
            for entry in ('package', 'gray'):
                with self.subTest(entry=entry, scenario=scenario):
                    await self.cutover(entry, scenario)

    @as_host
    async def test_fragmented_control_reply_uses_one_timeout(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                await self.cutover(entry, 'fragmented_reply')

    @as_host
    async def test_scope_query_failure_does_not_defer_the_legacy_cutover_forever(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                await self.cutover(entry, 'scope_query_failed')

    @as_host
    async def test_legacy_wait_ends_early_on_idle(self):
        for entry in ('package', 'gray'):
            with self.subTest(entry=entry):
                await self.cutover(entry, 'becomes_idle')

    @as_host
    async def test_modern_and_replaced_generations_never_force_restart(self):
        for scenario in ('modern_busy', 'replaced'):
            for entry in ('package', 'gray'):
                with self.subTest(entry=entry, scenario=scenario):
                    await self.cutover(entry, scenario)
        await self.cutover('gray', 'unknown_pid')
        await self.cutover('gray', 'reused_pid')

    def test_package_worker_leaves_legacy_wait_to_restart_gate(self):
        with TemporaryDirectory(prefix='f3-', dir='/tmp') as directory:
            st = State(Path(directory))
            st.init()
            phases = []

            def ctl(_st, request, _timeout):
                if request['cmd'] == 'upgrade_ready':
                    return {'ok': True, 'ready': False}
                return {'ok': True, 'version': '0.31.2', 'agent_status': 'working'}

            def install(state):
                self.assertIs(state, st)
                self.assertEqual(phases[-1], 'waiting')
                self.assertEqual(service_recovery.require_maintenance(st, allow_legacy_cutover=True),
                                 'legacy_cutover')

            with patch.object(service, 'platform', return_value='linux'), \
                    patch.object(names, 'ctl_call', side_effect=ctl), \
                    patch.object(service_recovery, 'wait_ready', return_value='timeout') as ordinary_wait, \
                    patch.object(service_recovery, 'record', side_effect=lambda _st, phase, *_a, **_k: phases.append(phase)), \
                    patch.object(service_recovery, 'stays_up'), \
                    patch.object(service_recovery, 'process_version', return_value=__version__), \
                    patch.object(service_recovery, 'restart_siblings'):
                self.assertEqual(service_recovery.run(st, __version__, install=install), 0)
            ordinary_wait.assert_not_called()
            self.assertEqual(phases, ['running', 'waiting', 'ok'])

    async def cutover(self, entry, scenario):
        local_install = load_local_install() if entry == 'gray' else None
        with TemporaryDirectory(prefix='f3-', dir='/tmp') as directory:
            root = Path(directory)
            executable = root / 'claude-stub'
            executable.write_text(f'#!{sys.executable}\n' + NATIVE)
            executable.chmod(0o700)
            st = State(root)
            st.init(relay='ws://127.0.0.1:1', web='http://127.0.0.1:1')
            st.set_agent_session('claude', SID)
            master, slave = os.openpty()
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(root / 'claude'),
                                         'AGENTJ_CLAUDE_BIN': str(executable), 'HOME': str(root),
                                         'AGENTJ_STATE_DIR': str(root)}):
                transcript = shared.claude_transcript(str(root), SID)
                transcript.parent.mkdir(parents=True)
                transcript.touch()
                old = subprocess.Popen([str(executable), '--resume', SID], cwd=root,
                                       stdin=slave, stdout=slave, stderr=slave)
                os.close(slave)
                try:
                    for _ in range(100):
                        if shared.claude_sessions(str(root), SID, True):
                            break
                        await asyncio.sleep(.02)
                    self.assertEqual([r['pid'] for r in shared.claude_sessions(str(root), SID, True)], [old.pid])
                    await self.install_and_attach(entry, scenario, st, old, local_install)
                finally:
                    if old.poll() is None:
                        old.kill()
                    old.wait(timeout=5)
                    os.close(master)
                    shared_pty.shutdown(root)
                    shared.REBOOT_TRIED.discard(SID)

    async def install_and_attach(self, entry, scenario, st, old, local_install):
        root = st.root
        backend = local_install.Backend(state=root, service=UNIT) if local_install else None
        gate = local_install.restart_gate() if local_install else restart_gate
        previous = str(os.getpid())
        proc = root / 'proc' / previous
        proc.mkdir(parents=True)
        stat = proc / 'stat'
        stat.write_text(f'{previous} (fixture host) S' + ' 0' * 18 + ' 12345\n')
        if scenario in ('owned_pty', 'slow_probe', 'slow_manager', 'fragmented_reply'):
            (proc / 'fdinfo').symlink_to(Path('/proc') / previous / 'fdinfo')
        else:
            (proc / 'fdinfo').mkdir()

        now = 0
        refused = scenario in ('modern_busy', 'replaced', 'unknown_pid', 'reused_pid')
        status = 'working' if refused or scenario == 'becomes_idle' else 'idle'
        samples = []
        restarts = []
        scope_checks = 0

        def tick(seconds):
            nonlocal now, status
            now += seconds
            if scenario == 'becomes_idle' and now >= 4:
                status = 'idle'
            if scenario == 'reused_pid' and now >= 300:
                stat.write_text(stat.read_text().replace('12345', '12346'))

        def ctl(request):
            nonlocal now, status
            if request['cmd'] == 'upgrade_ready':
                if scenario == 'modern_busy':
                    return {'ok': False, 'ready': False, 'scheduled': False, 'purpose': 'maintenance'}
                if scenario == 'slow_probe' and now == 298:
                    now += 1.5
                return {'ok': True, 'ready': status == 'idle'}
            self.assertEqual(request['cmd'], 'status')
            if scenario == 'slow_probe' and now == 299.5:
                now += 1.5
            snapshot = {'ok': True, 'version': '0.31.2', 'claude_shared': True,
                        'agent_status': status, 'asks': 0, 'task_running': None}
            samples.append((now, status))
            # The second bound-scope read completes the preservation step before the final sample.
            if scenario == 'after_idle' and scope_checks == 2:
                status = 'working'
            return snapshot

        def pid():
            nonlocal now
            if scenario == 'unknown_pid':
                return '0'
            if scenario == 'replaced' and now >= 296:
                return '999'
            if scenario == 'slow_manager' and now > 0:
                now += 1.5
            return previous

        def manager(*args, **_kwargs):
            nonlocal scope_checks
            if args[0] == 'show':
                if 'BoundBy' in args:
                    scope_checks += 1
                    if scenario == 'scope_query_failed':
                        if entry == 'package':
                            return subprocess.CompletedProcess(args, 1, '')
                        raise local_install.InstallError('command_failed: systemctl')
                    return subprocess.CompletedProcess(args, 0, 'BoundBy=\nConsistsOf=\n')
                return subprocess.CompletedProcess(args, 0, pid())
            self.assertEqual(args, ('restart', UNIT))
            restarts.append((now, status))
            old.terminate()
            old.wait(timeout=5)
            return subprocess.CompletedProcess(args, 0, '')

        class FragmentedSocket:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

            def close(self):
                pass

            def connect(self, path):
                self_path = Path(path)
                assert self_path == st.sock_path

            def settimeout(self, seconds):
                self.timeout = seconds

            def sendall(self, payload):
                request = json.loads(payload)
                reply = (json.dumps(ctl(request)) + '\n').encode()
                if request['cmd'] == 'upgrade_ready' and now == 298:
                    self.chunks = iter(((1.5, reply[:10]), (1.5, reply[10:])))
                else:
                    self.chunks = iter(((0, reply),))

            def recv(self, _size):
                nonlocal now
                delay, chunk = next(self.chunks)
                if delay > self.timeout:
                    now += self.timeout
                    raise TimeoutError('fixture read deadline')
                now += delay
                return chunk

        def install():
            with ExitStack() as stack, \
                    patch.object(gate, 'PROC_ROOT', root / 'proc'), \
                    patch.object(gate, 'time', SimpleNamespace(monotonic=lambda: now, sleep=tick, time=time.time)), \
                    patch.object(service, '_systemctl', side_effect=manager):
                if backend is not None:
                    stack.enter_context(patch.object(local_install, 'run',
                                                    side_effect=lambda argv, **kw: manager(*argv[2:], **kw).stdout))
                    stack.enter_context(patch.object(backend, 'properties', side_effect=lambda **_: {
                        'ActiveState': 'active', 'MainPID': pid(), 'NRestarts': '0'}))
                if scenario == 'fragmented_reply':
                    stack.enter_context(patch.object(socket, 'socket', side_effect=lambda *_: FragmentedSocket()))
                else:
                    stack.enter_context(patch.object(names, 'ctl_call',
                                                    side_effect=lambda _st, request, _timeout, **_: ctl(request)))
                    if backend is not None:
                        stack.enter_context(patch.object(local_install, 'ctl',
                                                        side_effect=lambda _path, request, **_: ctl(request)))
                if entry == 'package':
                    return service_recovery.restart_systemd(st, UNIT)
                return backend.restart()

        if refused:
            error = service.ServiceError if entry == 'package' else local_install.RestartDeferred
            with self.assertRaises(error):
                await asyncio.to_thread(install)
            self.assertEqual(restarts, [])
            self.assertIsNone(old.poll())
            self.assertIsNone(restart_gate.cutover_session(root))
            return

        await asyncio.to_thread(install)
        expected = {'owned_pty': (300, 'idle'), 'after_idle': (0, 'working'),
                    'becomes_idle': (4, 'idle'), 'scope_query_failed': (300, 'idle'),
                    'slow_probe': (300, 'idle'), 'slow_manager': (300, 'idle'),
                    'fragmented_reply': (300, 'idle')}
        self.assertEqual(restarts, [expected[scenario]])
        if scenario == 'owned_pty':
            self.assertGreater(len(samples), 2)
        self.assertIsNotNone(old.poll())
        self.assertEqual(shared.claude_sessions(str(root), SID, True), [])
        self.assertIsNone(st.agent_session('claude' + shared.OWN_NATIVE))

        host = Host(st, read_stdin=False)
        host.agent = agent = shared.SharedClaudeAgent(host, {'dir': str(root), 'kind': 'claude',
            'session_mode': 'shared', 'shared_session_id': SID, 'high_risk_warnings': False})
        agent.loop = asyncio.get_running_loop()
        server = await asyncio.start_unix_server(host.on_ctl, path=str(st.sock_path))
        try:
            async with server:
                with patch.object(agent, 'prepare_channel', new=AsyncMock()), \
                        patch.object(agent, 'refresh_models', new=AsyncMock()), \
                        patch.object(st, 'log', wraps=st.log) as audit:
                    before = host._status_msg()
                    self.assertIs(before['session_help'], False)
                    self.assertTrue(await agent.attach(), (restarts, audit.call_args_list))
                    frame = host._status_msg()
                    self.assertIs(frame['session_help'], False)
                    self.assertEqual(agent.session['sessionId'], SID)
                    self.assertNotEqual(agent.session['pid'], old.pid)
                    self.assertEqual(frame['s'], 'idle')
                    self.assertIsNone(restart_gate.cutover_session(root))
                    audit.assert_any_call('shared_reboot_resume', agent='claude', how='resume_after_upgrade',
                                          result='same', session=SID[:8])
                    audit.assert_any_call('agent_reconnect', result='ok')
                    print(json.dumps({'entry': entry, 'scenario': scenario, 'old_pid': old.pid,
                                      'new_pid': agent.session['pid'], 'session': SID,
                                      'frames': [{'s': before['s'], 'session_help': before['session_help']},
                                                 {'s': frame['s'], 'session_help': frame['session_help']}]}), flush=True)
        finally:
            await agent._drop_native()


if __name__ == '__main__':
    unittest.main()
