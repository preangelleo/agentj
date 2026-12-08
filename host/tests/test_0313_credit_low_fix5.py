"""Independent LaunchAgent acceptance from fix4 check-037 and check-049."""
import _hermetic  # noqa: F401,I001

import asyncio
from functools import partial
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from agentj import accounts, agent, auto_update, busy, service, service_recovery
from agentj.busy_probe import Processes
from agentj.state import State

NAME = 'ANTHROPIC_API_KEY'

# Only this isolated session and its child can receive the fixture shutdown signal.
NATIVE_PROCESS = '''
from pathlib import Path
import signal
import subprocess
import sys
import time

folder = Path(sys.argv[1])
if len(sys.argv) == 2:
    subprocess.run([sys.executable, '-B', __file__, str(folder), 'child'], check=False)
else:
    def terminate(_signum, _frame):
        (folder / 'native-result').write_text('terminated')
        sys.exit(0)

    signal.signal(signal.SIGTERM, terminate)
    print('ready', flush=True)
    deadline = time.monotonic() + 20
    while not (folder / 'release').exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    (folder / 'native-result').write_text('completed')
'''

FIXTURES = Path(__file__).with_name('fixtures') / 'claude_2_1_336_stream'


def recorded(name):
    for line in (FIXTURES / (name + '.jsonl')).read_text().splitlines():
        row = json.loads(line)
        if row['dir'] == 'out':
            yield row['ev']


class RestartBoundaries(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.home)}, clear=True))
        self.enterContext(patch.object(service, 'platform', return_value='macos'))
        self.st = State(self.home / 'state')
        self.st.root.mkdir(mode=0o700)
        self.hostpath = Path(service.plist_path(service.name()))
        self.hostpath.parent.mkdir(parents=True)
        self.doc = plistlib.loads(service.plist_bytes(service.name(), service.agentj_argv(), {}, str(self.home / 'serve.log')))
        self.doc['EnvironmentVariables'].update({NAME: 'local-marker', 'OTHER_SETTING': 'keep'})
        self.hostpath.write_bytes(plistlib.dumps(self.doc, fmt=plistlib.FMT_BINARY))
        self.jobs = {}
        self.loaded = True
        self.events = []
        self.enterContext(patch.object(service, 'job_plist_path', side_effect=lambda name: str(self.home / (name + '.plist'))))
        self.enterContext(patch.object(service, '_launchctl', side_effect=self.launchctl))
        self.enterContext(patch.object(service, 'issue_launchd_claude_bootout', side_effect=self.bootout))
        self.clock = 0
        self.host = NS(
            st=self.st, agent=NS(status='working'), peers=None, asks={},
            _open_question=lambda: False, elevate=NS(cards={}, out=None, login=None, contacts=None), capabilities=NS(cards={}),
            scheduler=NS(current_id=None, waiting=[], workdir=lambda: None),
            busy=busy.Board(self.st.root, verify_sources=True),
            stopping=asyncio.Event(), turn_lock=asyncio.Lock(), term_desk=NS(term=None, opening=None),
            _bg=lambda coro, _: asyncio.create_task(coro),
        )
        self.host.stopped = lambda: bool(getattr(self.host, '_claude_launchd_handoff', None))
        self.assertTrue(service.disable_launchd_claude(service.managed_launchd_claude(), st=self.st))
        self.doc['EnvironmentVariables'].pop(NAME)
        self.assertTrue(plistlib.loads(self.hostpath.read_bytes()) == self.doc)
        self.assertTrue(self.hostpath.read_bytes().startswith(b'bplist00'))
        service.schedule_launchd_claude_restart(self.st)
        job, = self.jobs.values()
        self.enterContext(patch.dict(os.environ, job['EnvironmentVariables']))

    def launchctl(self, command, *args, **_):
        if command == 'print':
            label = args[0].rsplit('/', 1)[-1]
            if label in self.jobs:
                path = service.job_plist_path(label)
            elif self.loaded and label == service.name():
                path = str(self.hostpath)
            else:
                return subprocess.CompletedProcess([], 1, '', '')
            return subprocess.CompletedProcess([], 0, f'\tpath = {path}\n\tstate = running\n\tpid = {os.getpid()}\n', '')
        if command == 'bootstrap':
            path = Path(args[1])
            if path == self.hostpath:
                self.assertFalse(self.loaded)
                self.assertFalse(NAME in plistlib.loads(path.read_bytes())['EnvironmentVariables'])
                self.events.append(('host bootstrap', self.clock))
                self.loaded = True
            else:
                job = plistlib.loads(path.read_bytes())
                self.jobs[job['Label']] = job
                self.events.append(('worker bootstrap', self.clock))
        elif command == 'bootout':
            label = args[0].rsplit('/', 1)[-1]
            self.assertTrue(label in self.jobs)
            self.jobs.pop(label)
            self.events.append(('worker cleanup', self.clock))
        else:
            self.assertEqual(command, 'getenv')
            return subprocess.CompletedProcess([], 1, '', '')
        return subprocess.CompletedProcess([], 0, '', '')

    def bootout(self):
        self.assertTrue(self.loaded)
        stopped_background, _ = self.host.busy.restart_split()
        self.events.append(('host bootout', self.clock, stopped_background))
        self.loaded = False
        return NS(wait=lambda: 0)

    def sleep(self, seconds):
        self.clock += seconds
        self.assertLess(self.clock, 1300, 'worker did not complete by the fixture deadline')

    async def run_worker(self, before_poll):
        loop = asyncio.get_running_loop()
        rejected = []
        def ctl(_st, req, _timeout):
            before_poll(req)
            ready = asyncio.run_coroutine_threadsafe(
                service_recovery.launchd_claude_readiness(self.host, req.get('job'), os.getpid(), os.getuid()), loop,
            ).result(5)
            if not ready and req.get('job'):
                rejected.append(self.clock)
            return {'ok': True, 'purpose': req['purpose'], 'ready': ready}
        with (patch.object(service_recovery, 'time', NS(time=time.time, monotonic=lambda: self.clock, sleep=self.sleep)),
              patch.object(service_recovery, 'wait_ready', partial(service_recovery.wait_ready, ctl=ctl, sleep=self.sleep))):
            rc = await asyncio.to_thread(service_recovery.launchd_reload_claude_worker, self.st)
        self.assertEqual(rc, 0)
        self.assertIsNone(service.launchd_claude_pending(self.st.root))
        self.assertTrue(self.loaded)
        self.assertEqual([e[0] for e in self.events], ['worker bootstrap', 'host bootout', 'host bootstrap', 'worker cleanup'])
        return rejected

    async def test_two_timeout_windows_and_final_admission(self):
        checkpoints = []
        final_attempts = 0
        def transition(req):
            nonlocal final_attempts
            if self.clock in (601, 1201) and self.clock not in checkpoints:
                self.assertEqual(self.events, [('worker bootstrap', 0)])
                self.assertTrue(accounts.view(self.st.root)['claude_launchd_restart_pending'])
                snapshot = self.hostpath.read_bytes()
                service.schedule_launchd_claude_restart(self.st)
                self.assertEqual(self.events, [('worker bootstrap', 0)])
                self.assertTrue(self.hostpath.read_bytes() == snapshot)
                checkpoints.append(self.clock)
            if self.clock >= 1203:
                self.host.agent.status = 'idle'
            if req.get('job'):
                final_attempts += 1
                if final_attempts == 1:
                    self.host._phone_say_admissions = 1
            if self.clock >= 1205:
                self.host._phone_say_admissions = 0

        self.assertEqual(await self.run_worker(transition), [1203])
        self.assertEqual(checkpoints, [601, 1201])
        self.assertEqual(self.events[1], ('host bootout', 1205, 0))
        self.assertFalse(accounts.view(self.st.root).get('claude_launchd_restart_pending'))

    async def test_busy_window_then_foreground_idle_with_native_background(self):
        def transition(_req):
            if self.clock == 1203 and self.host.agent.status != 'idle':
                self.host.agent.status = 'idle'
                board = self.host.busy
                board.hook_event({
                    'hook_event_name': 'Stop', 'session_id': 'local-scenario',
                    'background_tasks': [{
                        'id': 'task-local', 'type': 'shell', 'status': 'running', 'description': 'local background job',
                    }],
                }, scope='own')
                # Synthetic source verification for the still-running harness job.
                board.evidence['own:local-scenario:task-local'] = {}
                self.assertEqual(board.restart_split(), (1, 0))
                self.assertEqual(auto_update.impact(self.host), [{'k': 'bg', 'n': 1}])
            if self.clock >= 1211 and self.host.busy.mem:
                self.host.busy.hook_event({
                    'hook_event_name': 'Stop', 'session_id': 'local-scenario',
                    'background_tasks': [],
                }, scope='own')

        await self.run_worker(transition)
        self.assertGreaterEqual(self.events[1][1], 1211, 'restart interrupted a native background job after the foreground turn became idle')
        self.assertEqual(self.events[1][2], 0)

    async def test_native_bash_keeps_running_after_foreground_idle(self):
        fixture = self.home / "native_process.py"
        fixture.write_text(NATIVE_PROCESS)
        loop = asyncio.get_running_loop()
        harness = object.__new__(agent.ClaudeAgent)
        harness.host = self.host
        harness.cfg = {'dir': str(self.home)}
        harness.status = 'working'
        harness.task = None
        harness.proc = proc = await asyncio.create_subprocess_exec(
            sys.executable, '-B', str(fixture), str(self.home),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, start_new_session=True,
        )
        self.addAsyncCleanup(harness.stop)
        self.assertEqual(await asyncio.wait_for(proc.stdout.readline(), 5), b'ready\n')
        self.host.agent = harness

        def transition(_req):
            if self.clock == 1203 and harness.status == 'working':
                harness._busy({'type':'system', 'subtype':'task_started', 'task_type':'local_bash',
                               'task_id':'native-run', 'is_backgrounded':True, 'description':'Local background shell'})
                harness.status = 'idle'
                self.assertIsNone(proc.returncode)
                self.host.busy.evidence['own:task:native-run'] = {'source': {'pid': proc.pid}}
                self.assertEqual(self.host.busy.restart_split(), (1, 0))
                self.assertEqual(auto_update.impact(self.host), [{'k':'bg', 'n':1}])
            if self.clock >= 1211 and self.host.busy.mem:
                (self.home / 'release').touch()
                asyncio.run_coroutine_threadsafe(proc.wait(), loop).result(5)
                harness._busy({'type':'system', 'subtype':'task_notification', 'task_id':'native-run', 'status':'completed'})

        await self.run_worker(transition)
        event = self.events[1]
        result = self.home / 'native-result'
        if event[2]:
            self.assertIsNone(proc.returncode)
            self.assertFalse(result.exists())
            # The real Host shutdown calls this same method, here on the isolated fixture process only.
            await harness.stop()
            self.assertEqual(result.read_text(), 'terminated')
        else:
            await asyncio.wait_for(proc.wait(), 5)
            self.assertEqual(result.read_text(), 'completed')
        self.assertEqual(event[2], 0, 'bootout was issued while the native Bash job was still running')

        self.assertGreaterEqual(event[1], 1211)

    async def test_parallel_jobs_and_last_terminal_event(self):
        board = self.host.busy
        self.host.agent.status = 'idle'
        phase = 'started'
        for ev in recorded('two_background_same_moment'):
            subtype = ev.get('subtype')
            board.stream_event(ev)
            if subtype == 'task_started' and ev.get('is_backgrounded'):
                self.assertFalse(auto_update.maintenance_ready(self.host))
                self.assertFalse(await service_recovery.launchd_claude_readiness(self.host, None, 0, 0))
            if ev.get('type') == 'result' and phase == 'started':
                self.assertEqual(len(board.mem), 2)
                board.items(now=time.time() + busy.TEMP_TTL + 1)
                self.assertEqual(len(board.mem), 2)
                phase = 'waiting'
            if subtype == 'task_notification' and ev.get('task_id') == 'task-1':
                self.assertEqual(len(board.mem), 1)
                self.assertFalse(auto_update.maintenance_ready(self.host))
                self.assertFalse(await service_recovery.launchd_claude_readiness(self.host, None, 0, 0))
            if subtype == 'task_notification' and ev.get('task_id') == 'task-2':
                self.assertFalse(board.has_running_work())
                self.assertTrue(auto_update.maintenance_ready(self.host))
                self.assertTrue(await service_recovery.launchd_claude_readiness(self.host, None, 0, 0))
                phase = 'finished'
                break
        self.assertEqual(phase, 'finished')

    async def test_inventory_only_bash_must_block_real_handoff_entry(self):
        ev = next(ev for ev in recorded('background_bash_idle')
                  if ev.get('subtype') == 'background_tasks_changed' and ev.get('tasks'))
        self.assertEqual(ev['tasks'][0]['task_type'], 'local_bash')
        fixture = self.home / 'native.sh'
        fixture.write_text('''trap 'printf terminated > "$1/native-result"; exit 0' TERM
printf 'ready\n'
while [ ! -e "$1/release" ]; do sleep 0.05; done
printf completed > "$1/native-result"
''')
        harness = object.__new__(agent.ClaudeAgent)
        harness.host, harness.cfg = self.host, {'dir': str(self.home)}
        harness.status, harness.task = 'working', None
        harness.proc = proc = await asyncio.create_subprocess_exec(
            '/bin/bash', str(fixture), str(self.home),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, start_new_session=True,
        )
        self.addAsyncCleanup(harness.stop)
        self.assertEqual(await asyncio.wait_for(proc.stdout.readline(), 5), b'ready\n')
        self.host.agent = harness
        loop = asyncio.get_running_loop()
        observed = []

        def transition(_req):
            if self.clock == 1203 and harness.status == 'working':
                harness._busy(ev)
                harness.status = 'idle'
                observed.append((len(self.host.busy.mem), auto_update.maintenance_ready(self.host)))
            if self.clock >= 1211 and proc.returncode is None:
                (self.home / 'release').touch()
                asyncio.run_coroutine_threadsafe(proc.wait(), loop).result(5)
                harness._busy({'type': 'system', 'subtype': 'task_notification',
                               'task_id': ev['tasks'][0]['task_id'], 'status': 'completed'})

        await self.run_worker(transition)
        bootout_time = self.events[1][1]
        if bootout_time < 1211:
            self.assertIsNone(proc.returncode)
            await harness.stop()
        else:
            await asyncio.wait_for(proc.wait(), 5)
        outcome = (self.home / 'native-result').read_text()
        self.assertEqual(
            (bootout_time, outcome), (1211, 'completed'),
            f'native inventory at foreground idle (board rows, maintenance ready): {observed}',
        )
        self.assertEqual(observed, [(1, False)])

    def test_inventory_omission_reconciles_without_display_poll(self):
        self.host.agent.status = 'idle'
        board = self.host.busy
        inventory = next(event for event in recorded('background_bash_idle')
                         if event.get('subtype') == 'background_tasks_changed' and event.get('tasks'))
        # New task types carry the same liveness evidence.
        inventory['tasks'][0].update(task_id='future:task-1', task_type='future_native_task')
        with patch.object(busy.time, 'time') as clock:
            clock.return_value = 100
            board.stream_event(inventory)
            self.assertFalse(auto_update.maintenance_ready(self.host))
            board.stream_event({**inventory, 'tasks': []})
            clock.return_value = 100 + busy.RECONCILE_AFTER - 1
            self.assertFalse(auto_update.maintenance_ready(self.host))
            board.stream_event(inventory)
            clock.return_value += busy.RECONCILE_AFTER
            self.assertFalse(auto_update.maintenance_ready(self.host))
            board.stream_event({**inventory, 'tasks': []})
            clock.return_value += busy.RECONCILE_AFTER
            self.assertTrue(auto_update.maintenance_ready(self.host))
        self.assertFalse(board.finished)
        self.assertFalse(board.launched)

    async def test_maintenance_waits_for_work_before_source_verification(self):
        self.host.agent.status = 'idle'
        board = self.host.busy
        event = {'session_id': 'local-scenario', 'agent_id': 'helper', 'agent_type': 'Explore'}
        board.hook_event({**event, 'hook_event_name': 'SubagentStart'}, scope='own')
        self.assertEqual(board.items(), [])
        self.assertFalse(auto_update.maintenance_ready(self.host))
        self.assertFalse(await service_recovery.launchd_claude_readiness(self.host, None, os.getpid(), os.getuid()))
        board.hook_event({**event, 'hook_event_name': 'SubagentStop'}, scope='own')
        self.assertTrue(auto_update.maintenance_ready(self.host))

        board.outside = [busy.item('unit:agentj-p123.service', 'P123', 'ceo', 'Local background task')]
        self.assertFalse(auto_update.maintenance_ready(self.host))
        board.outside.clear()
        self.host._secret_run = {'procs': {'running': object()}}
        self.assertFalse(auto_update.maintenance_ready(self.host))
        self.host._secret_run['procs'].clear()
        self.assertTrue(auto_update.maintenance_ready(self.host))

    async def test_silent_native_bash_waits_past_board_ttl(self):
        self.host.agent.status = 'idle'
        board = self.host.busy
        board.stream_event({
            'type': 'system', 'subtype': 'task_started', 'task_type': 'local_bash',
            'task_id': 'long-run', 'is_backgrounded': True,
        })
        self.assertEqual(board.items(now=time.time() + busy.TEMP_TTL + 1), [])
        self.assertFalse(auto_update.maintenance_ready(self.host))
        board.stream_event({
            'type': 'system', 'subtype': 'task_notification',
            'task_id': 'long-run', 'status': 'completed',
        })
        self.assertTrue(auto_update.maintenance_ready(self.host))

    def test_shared_native_inventory_with_idle_registry(self):
        from agentj.shared import SharedClaudeAgent

        harness = object.__new__(SharedClaudeAgent)
        harness.session = None
        harness.status = 'idle'
        harness.attach_lock = asyncio.Lock()
        harness._reconnect_busy = lambda: False
        harness._registry_idle = lambda: True
        harness.bg_live = {'shell-id': 'shell'}
        harness.bg_live_gen = harness._generation()
        harness._nested_now()['agent-id'] = 'parent-id'
        self.host.agent = harness
        self.assertFalse(auto_update.maintenance_ready(self.host))
        harness.bg_live.clear()
        self.assertFalse(auto_update.maintenance_ready(self.host))
        harness._nested_now().clear()
        self.assertTrue(auto_update.maintenance_ready(self.host))

    def test_exited_shared_generation_leaves_no_stale_restart_blocker(self):
        from agentj import shared

        harness = object.__new__(shared.SharedClaudeAgent)
        sid = 'deadbeef-0000-0000-0000-000000000000'
        harness.session = {'sessionId': sid, 'pid': 1234, 'procStart': '100'}
        harness.host = self.host
        harness.bg_live = {'shell-id': 'shell'}
        harness.bg_live_gen = harness._generation()
        harness.native = None
        harness._clear_texts = lambda: None
        harness.status = 'idle'
        harness.attach_lock = asyncio.Lock()
        harness._reconnect_busy = lambda: False
        harness._registry_idle = lambda: True
        self.host.agent = harness
        board = self.host.busy
        board.context['shared-claude'] = {'pid': 1234, 'proc_start': '100'}
        board.hook_event({
            'hook_event_name': 'Stop', 'session_id': sid,
            'background_tasks': [{'id': 'shell-id', 'type': 'shell', 'status': 'running'}],
        }, scope='shared-claude')
        self.assertFalse(auto_update.maintenance_ready(self.host))

        # Loss of the registry and IPC alone cannot retire work for a live process.
        processes = Processes(self.home)
        with patch.object(busy, '_alive', return_value=True):
            board.refresh_sources(processes)
        self.assertTrue(board.has_running_work())

        # The restored SID is idle, but maintenance still waits for the old generation until
        # process evidence proves it has exited. The new instance needs no SessionEnd hook.
        with patch.object(shared, 'OWNER_ENDED', set()):
            harness._lost()
        harness.session = {'sessionId': sid, 'pid': 5678, 'procStart': '200'}
        self.assertFalse(harness._background_active())
        self.assertFalse(auto_update.maintenance_ready(self.host))
        with patch.object(busy, '_alive', return_value=False):
            board.refresh_sources(processes)
        self.assertTrue(auto_update.maintenance_ready(self.host))
