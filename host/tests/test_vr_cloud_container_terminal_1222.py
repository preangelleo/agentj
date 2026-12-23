"""vr-cloud-container-terminal-1222: the managed Claude terminal opens, and is taken over after a restart, for an ordinary
user with or without systemd; a turn that ends after such a restart leaves 「干活中」.

Real `agentj serve` processes, the real terminal helper, real PTYs and real hook commands, as the user running the tests.
Only the Claude CLI is a script (no account here). serve makes itself non-dumpable, so an ordinary user's helper cannot read
its environment; root can, which is why every test here is skipped for root."""
import _hermetic  # noqa: F401,I001
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from _pty_host import prefix
from agentj import preferences, session_choice, shared, shared_pty
from agentj.ctl_auth import AGENT_ENV
from agentj.state import State

HOST = Path(__file__).resolve().parents[1]
BUS = ('XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')

# Obeys todo-<n>.json (a list of operations) in its folder; logs its start and every terminal size it is given.
NATIVE = r'''
import json, os, pathlib, re, socket, subprocess, sys, time, uuid
if '--version' in sys.argv:
    print('2.1.354 (Claude Code)'); sys.exit(0)
root = pathlib.Path.cwd(); cfg = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR'])
sid = sys.argv[sys.argv.index('--resume') + 1] if '--resume' in sys.argv else str(uuid.uuid4())
def log(**row):
    with open(root / 'native.jsonl', 'a') as f:
        f.write(json.dumps(row) + '\n')
address = root / f's-{os.getpid()}'
server = socket.socket(socket.AF_UNIX); server.bind(str(address)); server.listen(10); server.settimeout(.05)
(cfg / 'sessions').mkdir(parents=True, exist_ok=True)
base = dict(pid=os.getpid(), cwd=str(root), sessionId=sid, kind='interactive', messagingSocketPath=str(address), version='2.1.354',
            entrypoint='cli', procStart=open('/proc/self/stat').read().rsplit(')', 1)[1].split()[19], startedAt=int(time.time() * 1000))
transcript = cfg / 'projects' / re.sub(r'[^A-Za-z0-9]', '-', str(root)) / (sid + '.jsonl')
transcript.parent.mkdir(parents=True, exist_ok=True)
def status(value):
    tmp = cfg / f'{os.getpid()}.tmp'
    tmp.write_text(json.dumps(dict(base, status=value, updatedAt=int(time.time() * 1000))))
    os.replace(tmp, cfg / 'sessions' / f'{os.getpid()}.json')
def record(kind, text):
    with open(transcript, 'a') as f:
        f.write(json.dumps(dict(type=kind, uuid=str(uuid.uuid4()), sessionId=sid, promptId='p1', timestamp=time.strftime(
            '%Y-%m-%dT%H:%M:%S.500Z', time.gmtime()), message=dict(id=str(uuid.uuid4()), role=kind,
            content=text if kind == 'user' else [dict(type='text', text=text)]))) + '\n')
def hook(name, extra):
    event = dict(hook_event_name=name, session_id=sid, transcript_path=str(transcript), cwd=str(root), prompt_id='p1', **extra)
    for entry in json.loads((root / '.claude/settings.local.json').read_text())['hooks'].get(name, []):
        for h in entry['hooks']:
            subprocess.run(['/bin/sh', '-c', h['command']], input=json.dumps(event).encode(), stdout=subprocess.DEVNULL)
def spawn(argv, env):
    r = subprocess.run(argv, env=env, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    (root / 'spawned').write_bytes(r.stdout)
status('idle')
log(pid=os.getpid(), sid=sid, ppid=os.getppid(), tty=os.isatty(0) and os.isatty(1), uid=os.getuid(), resume='--resume' in sys.argv)
n, rows = 0, None
while True:
    if os.get_terminal_size(0).lines != rows:
        rows = os.get_terminal_size(0).lines; log(rows=rows)
    try:
        server.accept()[0].close()
    except TimeoutError:
        pass
    todo = root / f'todo-{n}.json'
    if todo.exists():
        for op, *args in json.loads(todo.read_text()):
            {'status': status, 'record': record, 'hook': hook, 'spawn': spawn, 'sleep': time.sleep}[op](*args)
        todo.rename(root / f'done-{n}.json'); n += 1
'''

# A process that asks the helper for the terminal, exactly as shared_pty.connect does on the wire; prints granted / refused.
CLAIM = r'''
import array, os, socket, sys
from agentj import fence
root, pid, flags = sys.argv[1], int(sys.argv[2]), sys.argv[3].split(',')
def ask(conn):
    try:
        conn.sendall(f'{pid:020d}'.encode())
        data, extra, *_ = conn.recvmsg(40, socket.CMSG_SPACE(4))
        print('granted' if len(data) == 40 and extra else 'refused', flush=True)
    except OSError:
        print('refused', flush=True)
def both():
    if 'owner' in flags:
        if os.path.exists(root + '/control.sock'):
            os.unlink(root + '/control.sock')
        control = socket.socket(socket.AF_UNIX); control.bind(root + '/control.sock'); control.listen()
    else:
        control = None
    conn = socket.socket(socket.AF_UNIX); conn.settimeout(8); conn.connect(root + '/claude-pty.sock')
    return control, conn
if 'closed' in flags:
    fence.no_dump()
if 'gone' in flags:                      # the identified process ends; a child keeps its sockets and asks
    r, w = os.pipe()
    first = os.fork()
    if not first:
        kept = both()
        if not os.fork():
            os.close(w); os.read(r, 1); ask(kept[1])
        os._exit(0)
    os.waitpid(first, 0); os.write(w, b'x'); os.close(w)
    sys.exit(0)
kept = both()
ask(kept[1])
'''

# The first Host of a helper: opens the terminal, reports, leaves.
FIRST = r'''
import asyncio, os, socket, sys
from agentj import fence, shared_pty
async def main():
    if 'closed' in sys.argv[2]:
        fence.no_dump()
    control = socket.socket(socket.AF_UNIX); control.bind(sys.argv[1] + '/control.sock'); control.listen()
    proc, fd = await shared_pty.start(sys.argv[1], sys.argv[3:], cwd=os.getcwd(), env=os.environ.copy())
    print(proc.pid, flush=True)
    os._exit(0)
asyncio.run(main())
'''


def until(cond, seconds=20.0, every=.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = cond()
        if got:
            return got
        time.sleep(every)
    return cond()


def alive(pid):
    try:
        return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0] not in 'ZX'
    except OSError:
        return False


def user_manager():
    try:
        return subprocess.run(['systemctl', '--user', 'show-environment'], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


MANAGER = sys.platform == 'linux' and user_manager()


@unittest.skipUnless(sys.platform == 'linux' and os.getuid() != 0, 'an ordinary Linux user')
class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='ct-', dir='/tmp', ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home, self.work = self.root / 'home', self.root / 'w'
        (self.home / '.config/agentj').mkdir(parents=True)
        (self.home / 'claude').mkdir()
        self.work.mkdir()
        self.exe = self.root / 'claude'
        self.exe.write_text(f'#!{sys.executable}\n' + NATIVE)
        self.exe.chmod(0o755)
        self.state = self.root / 's'
        drop = (*AGENT_ENV, *BUS, 'CLAUDE_CONFIG_DIR')
        self.env = {**{k: v for k, v in os.environ.items() if k not in drop and not k.startswith(('CLAUDE', 'AGENTJ_TERM'))},
                    'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home / '.config'), 'CLAUDE_CONFIG_DIR': str(self.home / 'claude'),
                    'XDG_STATE_HOME': str(self.home / '.local/state'), 'XDG_DATA_HOME': str(self.home / '.local/share'),
                    'AGENTJ_STATE_DIR': str(self.state), 'AGENTJ_CLAUDE_BIN': str(self.exe), 'PYTHONPATH': str(HOST),
                    'AGENTJ_SERVICE_NAME': 'agentj-ct-' + self.root.name[3:].replace('_', '-')}
        self.addCleanup(self.end)
        self.steps = 0

    def end(self):
        shared_pty.shutdown(self.state)
        for pid in {row['pid'] for row in self.natives()}:
            if alive(pid):
                os.kill(pid, signal.SIGKILL)

    def rows(self):
        path = self.work / 'native.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def natives(self):
        return [row for row in self.rows() if 'pid' in row]

    def do(self, *ops):
        """Have the running Claude stand-in carry out `ops`, in order; returns when it has."""
        tmp = self.work / 'todo.tmp'
        tmp.write_text(json.dumps(ops))
        tmp.rename(self.work / f'todo-{self.steps}.json')
        done = self.work / f'done-{self.steps}.json'
        self.steps += 1
        self.assertTrue(until(done.exists), 'the stand-in did not take the step')


class ServeCase(Base):
    """`agentj serve` itself. `where`: plain = no systemd; scope = started by hand on a systemd machine; service = a unit."""
    where = 'plain'

    def setUp(self):
        super().setUp()
        self.proc = None
        self.keep = []
        self.bus = {k: os.environ[k] for k in BUS if k in os.environ}
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': self.env['XDG_CONFIG_HOME']}):
            st = State(self.state)
            st.init(relay='ws://127.0.0.1:1')
            st.set_agent_config('claude', str(self.work), record_root=False)
            _, prefs = preferences.read()
            prefs.setdefault('agent', {})['session_mode'] = 'shared'
            st.write_private(preferences.path(), json.dumps(prefs).encode())
            session_choice.record(st, 'shared')
        self.log_path = st.log_path

    def end(self):
        self.kill()
        super().end()

    def serve(self, no_stdin=True):
        argv = [sys.executable, '-m', 'agentj.cli', 'serve', '--events', 'quiet', *(['--no-stdin'] if no_stdin else [])]
        env = dict(self.env)
        stdin = subprocess.DEVNULL
        if not no_stdin:                 # an owner's terminal window: stdin stays open
            r, w = os.pipe()
            self.keep.append(w)
            stdin = r
        if self.where == 'plain':
            argv = [*prefix(), *argv]    # leave a runner's own .service cgroup view
        else:
            env.update(self.bus)
        if self.where == 'scope':
            argv = ['systemd-run', '--user', '--scope', '--quiet', '--collect', *argv]
        if self.where == 'service':
            self.unit = self.env['AGENTJ_SERVICE_NAME'] + '.service'
            subprocess.run(['systemd-run', '--user', '--quiet', '--collect', '--unit=' + self.unit, '--property=KillMode=control-group',
                            '--working-directory=' + str(self.work), *(f'--setenv={k}={v}' for k, v in env.items()), *argv],
                           check=True, timeout=20)
        else:
            self.proc = subprocess.Popen(argv, cwd=self.work, env=env, stdin=stdin, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True)
            if not no_stdin:
                os.close(stdin)
        self.assertTrue(until(lambda: self.status() is not None, 40), 'serve did not start')

    def kill(self, sig=signal.SIGTERM):
        if self.where == 'service':
            if getattr(self, 'unit', None):
                subprocess.run(['systemctl', '--user', 'stop', self.unit], capture_output=True, timeout=40)
                self.unit = None
        elif self.proc:
            if self.proc.poll() is None:
                self.proc.send_signal(sig)
            self.proc.wait(30)
            self.proc = None
        while self.keep:
            os.close(self.keep.pop())

    def ask(self):
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(5)
                s.connect(str(self.state / 'control.sock'))
                s.sendall(b'{"cmd":"status"}\n')
                return json.loads(s.makefile().readline())
        except (OSError, ValueError):
            return {}

    def status(self):
        return self.ask().get('agent_status')

    def events(self, name):
        rows = map(json.loads, self.log_path.read_text().splitlines()) if self.log_path.exists() else ()
        return [d for d in rows if d.get('ev') == name]

    def opened(self):
        ready = until(lambda: self.ask().get('harness_readiness', {}).get('ready') is True, 45)
        self.assertTrue(ready, (self.status(), self.natives(), self.log_path.read_text()[-1500:]))
        self.assertEqual(self.status(), 'idle')
        row = self.natives()[-1]
        self.assertTrue(alive(row['pid']))
        self.assertTrue(row['tty'])
        self.assertEqual(row['uid'], os.getuid())
        return row

    def taken_over(self, before):
        """The new serve holds the very same Claude, and holds its terminal: it resized it, which Claude saw."""
        self.assertTrue(until(lambda: self.events('shared_pty_reattached'), 45), self.log_path.read_text()[-1500:])
        self.assertEqual([r['pid'] for r in self.natives()], [before['pid']])
        self.assertTrue(alive(before['pid']))
        self.assertTrue(until(lambda: [r['rows'] for r in self.rows() if 'rows' in r][-2:] == [39, 40]), self.rows())


class NoSystemd(ServeCase):
    def test_first_start_opens_the_terminal_and_a_restart_takes_the_same_one_over(self):
        self.serve()
        first = self.opened()
        self.assertEqual(first['ppid'], shared_pty.helper_pid(self.state))
        self.kill()
        self.serve()
        self.taken_over(first)
        again = self.opened()
        self.assertEqual((again['pid'], again['sid']), (first['pid'], first['sid']))

    def test_a_killed_host_is_replaced_and_takes_the_same_terminal_over(self):
        self.serve()
        first = self.opened()
        self.kill(signal.SIGKILL)
        self.serve()
        self.taken_over(first)

    def test_with_a_terminal_on_stdin_the_session_opens_and_opens_again_after_a_restart(self):
        # Without --no-stdin the terminal belongs to the serve process itself (no helper, unchanged): it ends with it, and the next
        # serve opens a new conversation, with or without words in the old one. Only the service (--no-stdin) goes back to its own.
        self.serve(no_stdin=False)
        first = self.opened()
        self.assertIsNone(shared_pty.helper_pid(self.state))
        self.kill()
        self.assertTrue(until(lambda: not alive(first['pid'])))
        self.serve(no_stdin=False)
        again = self.opened()
        self.assertNotEqual(again['pid'], first['pid'])
        self.assertIsNone(shared_pty.helper_pid(self.state))


@unittest.skipUnless(MANAGER, 'no systemd user manager')
class StartedByHandOnASystemdMachine(ServeCase):
    where = 'scope'

    def test_first_start_and_restart(self):
        self.serve()
        first = self.opened()
        self.assertIn('/agentj-shared-', Path(f"/proc/{first['pid']}/cgroup").read_text())
        self.kill()
        self.serve()
        self.taken_over(first)


@unittest.skipUnless(MANAGER, 'no systemd user manager')
class SystemdService(ServeCase):
    where = 'service'

    def test_first_start_and_restart(self):
        self.serve()
        first = self.opened()
        self.kill()
        self.assertTrue(alive(first['pid']))
        for flags in ('owner', 'owner,closed'):          # not the unit's main process, however well it otherwise fits
            got = subprocess.run([sys.executable, '-c', CLAIM, str(self.state), str(first['pid']), flags], env=self.env,
                                 cwd=self.work, capture_output=True, text=True, timeout=30)
            self.assertEqual(got.stdout.strip(), 'refused', (flags, got.stderr[-500:]))
        (self.state / 'control.sock').unlink()
        self.serve()
        self.taken_over(first)

    def test_without_no_stdin(self):
        self.serve(no_stdin=False)
        self.opened()
        self.assertIsNone(shared_pty.helper_pid(self.state))


class Claimants(Base):
    """Who gets the terminal of a running helper. The table in the pull request is this class, row by row."""

    def setUp(self):
        super().setUp()
        self.state.mkdir(mode=0o700)

    def first(self, flags=''):
        r = subprocess.run([*prefix(), sys.executable, '-c', FIRST, str(self.state), flags, str(self.exe)], cwd=self.work,
                           env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        self.pid = int(r.stdout)
        self.assertTrue(until(self.natives))

    def claim(self, flags, pid=None, wrap=(), **env):
        if not hasattr(self, 'pid'):
            self.first()
        return subprocess.run([*wrap, sys.executable, '-c', CLAIM, str(self.state), str(self.pid if pid is None else pid), flags],
                              cwd='/', env={**self.env, **env}, stdout=subprocess.PIPE, text=True, timeout=30).stdout.strip()

    def test_the_host_that_opens_it_may_be_closed_to_reading(self):
        self.first('closed')
        self.assertTrue(alive(self.pid))

    def test_a_host_closed_to_reading_is_accepted(self):
        self.assertEqual(self.claim('owner,closed'), 'granted')

    def test_a_readable_host_is_accepted(self):
        self.assertEqual(self.claim('owner'), 'granted')

    def test_readable_agent_marks_are_refused(self):
        for name in AGENT_ENV:
            with self.subTest(name):
                self.assertEqual(self.claim('owner', **{name: '1'}), 'refused')

    def test_a_readable_web_terminal_is_refused(self):
        self.assertEqual(self.claim('owner', AGENTJ_TERM_TOKEN='x'), 'refused')

    def test_marks_that_cannot_be_read_are_not_seen(self):
        # The known price of the fix, stated in the pull request: the kernel shows no one but root these marks.
        self.assertEqual(self.claim('owner,closed', CLAUDECODE='1'), 'granted')

    def test_not_the_owner_of_the_control_socket_is_refused(self):
        with socket.socket(socket.AF_UNIX) as real:      # a live host, somebody else asks
            self.first()
            (self.state / 'control.sock').unlink()
            real.bind(str(self.state / 'control.sock'))
            real.listen()
            for flags in ('', 'closed'):
                with self.subTest(flags):
                    self.assertEqual(self.claim(flags), 'refused')

    def test_nobody_owns_the_control_socket_is_refused(self):
        self.first()
        (self.state / 'control.sock').unlink()
        for flags in ('', 'closed'):
            with self.subTest(flags):
                self.assertEqual(self.claim(flags), 'refused')

    def test_a_child_of_the_served_claude_is_refused(self):
        self.first()
        for flags in ('owner', 'owner,closed'):
            with self.subTest(flags):
                self.do(['spawn', [sys.executable, '-c', CLAIM, str(self.state), str(self.pid), flags], self.env])
                self.assertEqual((self.work / 'spawned').read_text().strip(), 'refused')

    def test_an_identified_process_that_is_gone_is_refused(self):
        # its environment cannot be read either, but not because the kernel withholds it
        for env in ({}, {'CLAUDECODE': '1'}):
            with self.subTest(env):
                self.assertEqual(self.claim('owner,gone', **env), 'refused')

    def test_another_terminal_number_is_refused(self):
        self.first()
        self.assertEqual(self.claim('owner,closed', pid=self.pid + 1), 'refused')

    def test_a_second_host_is_refused_while_one_is_connected(self):
        self.first()
        with socket.socket(socket.AF_UNIX) as control:
            (self.state / 'control.sock').unlink()
            control.bind(str(self.state / 'control.sock'))
            control.listen()
            code = "import sys,time; from agentj import shared_pty; kept = shared_pty.connect(sys.argv[1], int(sys.argv[2])); print('in', flush=True); time.sleep(60)"
            held = subprocess.Popen([sys.executable, '-c', "import os,socket,sys\nos.unlink(sys.argv[1]+'/control.sock')\n"
                                     "s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]+'/control.sock'); s.listen()\n" + code,
                                     str(self.state), str(self.pid)], env=self.env, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(held.stdout.readline().strip(), 'in')
                self.assertEqual(self.claim('owner,closed'), 'refused')
            finally:
                held.kill()
                held.wait()
                held.stdout.close()

    def test_a_stop_from_a_process_closed_to_reading_ends_the_terminal(self):
        # `agentj service stop` is readable; a supervisor that made itself non-dumpable asks in the same words
        self.first('closed')
        code = "import sys; from agentj import fence, shared_pty; fence.no_dump(); shared_pty.shutdown(sys.argv[1])"
        subprocess.run([sys.executable, '-c', code, str(self.state)], cwd='/', env=self.env, check=True, timeout=30)
        self.assertTrue(until(lambda: not alive(self.pid), 10), 'the helper ignored the stop')

    def test_a_stop_with_a_readable_agent_mark_is_refused(self):
        self.first('closed')
        code = "import sys; from agentj import shared_pty; shared_pty.shutdown(sys.argv[1])"
        subprocess.run([sys.executable, '-c', code, str(self.state)], cwd='/', env={**self.env, 'CLAUDECODE': '1'}, check=True, timeout=30)
        time.sleep(1)
        self.assertTrue(alive(self.pid))

    def test_another_system_user_is_refused(self):
        wrap = ['unshare', '--user', '--map-root-user', '--map-auto', 'setpriv', '--reuid', '1', '--regid', '1', '--clear-groups']
        if not shutil.which('newuidmap') or subprocess.run([*wrap, 'true'], capture_output=True).returncode:
            self.skipTest('no subordinate user ids (newuidmap)')
        self.first()
        self.assertEqual(self.claim('closed', wrap=wrap), '')       # the private folder already stops it (connect fails)
        self.root.chmod(0o711)
        self.state.chmod(0o777)                                      # folder and socket opened up: the helper itself refuses
        (self.state / shared_pty.SOCKET).chmod(0o666)
        for flags in ('owner', 'owner,closed'):
            with self.subTest(flags):
                self.assertEqual(self.claim(flags, wrap=wrap), 'refused')
        self.state.chmod(0o700)


class TurnAcrossRestart(ServeCase):
    """A turn is running when the host restarts; it ends afterwards."""

    def running_turn(self):
        self.serve()
        first = self.opened()
        self.do(['status', 'busy'], ['record', 'user', 'build it'], ['hook', 'UserPromptSubmit', {'prompt': 'build it'}],
                ['hook', 'PreToolUse', {'tool_name': 'Bash', 'tool_input': {'command': 'make'}}])
        self.kill()
        self.serve()
        self.taken_over(first)
        self.assertEqual(self.status(), 'working')

    def tool(self):
        self.do(['hook', 'PostToolUse', {'tool_name': 'Bash', 'tool_input': {'command': 'make'}, 'tool_response': {}}])
        time.sleep(1.5)
        self.assertEqual(self.status(), 'working')                   # still running: never idle early

    def idle(self, seconds=8):
        self.assertTrue(until(lambda: self.status() == 'idle', seconds), self.status())
        time.sleep(1.5)
        self.assertEqual(self.status(), 'idle')

    STOP = ['hook', 'Stop', {'last_assistant_message': 'built'}]

    def test_stop_then_idle(self):
        self.running_turn()
        self.tool()
        self.do(['record', 'assistant', 'built'], self.STOP, ['status', 'idle'])
        self.idle()

    def test_idle_then_stop(self):
        self.running_turn()
        self.tool()
        self.do(['record', 'assistant', 'built'], ['status', 'idle'], ['sleep', .6], self.STOP)
        self.idle()

    def test_turn_over_with_a_background_shell_left_running(self):
        self.running_turn()
        self.tool()
        self.do(['record', 'assistant', 'server is up'], self.STOP, ['status', 'shell'])
        self.idle()

    def test_a_foreground_command_reported_as_shell_is_still_the_turn(self):
        self.running_turn()
        self.do(['status', 'shell'])
        time.sleep(3)
        self.assertEqual(self.status(), 'working')

    def test_no_hook_after_the_restart(self):
        self.running_turn()
        self.do(['record', 'assistant', 'built'], ['status', 'idle'])
        self.idle()

    def test_lost_stop_after_a_tool(self):
        self.running_turn()
        self.tool()
        self.do(['record', 'assistant', 'built'], ['status', 'idle'])
        self.idle(20)

    def test_the_next_turn_after_it_is_not_cut_short(self):
        self.running_turn()
        self.tool()
        self.do(['record', 'assistant', 'built'], self.STOP, ['status', 'idle'])
        self.idle()
        self.do(['status', 'busy'], ['record', 'user', 'again'], ['hook', 'UserPromptSubmit', {'prompt': 'again'}],
                ['hook', 'PostToolUse', {'tool_name': 'Bash', 'tool_input': {}, 'tool_response': {}}])
        self.do(['record', 'assistant', 'done again'], self.STOP, ['status', 'idle'])
        self.idle()


class RetainedMark(unittest.TestCase):
    """The order of events the processes above cannot be made to hit on purpose."""

    def agent(self, state='idle', locked=False):
        a = NS(_retained_turn=True, native_turn=True, phone_turn=False, status='working', state=NS(status=state,
               validate_against=lambda status: None), host=NS(turn_lock=NS(locked=lambda: a.locked)), locked=locked,
               _reconcile_native=lambda status: None)
        a.set_status = lambda s: setattr(a, 'status', s)
        return a

    def see(self, a, status):
        shared.SharedClaudeAgent.validate_session(a, status)
        return a.status

    def test_waits_for_the_hook_state_to_settle(self):
        a = self.agent('working')
        self.assertEqual(self.see(a, 'idle'), 'working')
        a.state.status = 'idle'
        self.assertEqual(self.see(a, 'idle'), 'idle')

    def test_a_queued_message_keeps_its_own_working(self):
        a = self.agent(locked=True)
        self.assertEqual(self.see(a, 'idle'), 'working')
        self.assertFalse(a.native_turn)          # the message was waiting for exactly this
        a.locked, a.status = False, 'idle'
        self.assertEqual(self.see(a, 'idle'), 'idle')
        self.assertFalse(a._retained_turn)

    def test_running_registry_states_change_nothing(self):
        for status in ('busy', 'waiting', 'shell', None):
            a = self.agent()
            self.assertEqual(self.see(a, status), 'working')
            self.assertTrue(a.native_turn)


if __name__ == '__main__':
    unittest.main()
