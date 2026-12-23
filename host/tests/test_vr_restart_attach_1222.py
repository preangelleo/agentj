"""vr-restart-attach-1222: 「重启 Agent」 must come back answering, and a terminal the owner reopened must win.

A stand-in `claude` (own process, own pty through the real shared_pty helper, real hook command, real messaging socket and
registry) replays 2026-12-22: the restarted process lost its permission mode, its first Read opened a permission dialog in a
terminal nobody sees, Agent J allowed it and then handed the decision back to that terminal. No real Claude, no real HOME."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from agentj import (background_done, binaries, native_advisory, phone_restart, reconnect, refusal_intent, rescue_repair, reset,
                    session_stuck, shared, shared_dialog, shared_pty, turn_heal)
from _pty_host import as_host
from test_controls import sign
from test_l1 import Phone, _host, _ready, _state

SID = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'

NATIVE = r'''
import hashlib, json, os, pathlib, select, socket, subprocess, sys, termios, threading, time, tty, uuid

if '--version' in sys.argv:
    print('2.1.354 (Claude Code)'); sys.exit(0)
def opt(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None
sid = opt('--resume') or str(uuid.uuid4())
mode = opt('--permission-mode') or 'default'
root = pathlib.Path.cwd(); cfg = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR'])
registry = cfg / 'sessions'; registry.mkdir(parents=True, exist_ok=True)
with open(root / 'starts.jsonl', 'a') as f:
    f.write(json.dumps(dict(pid=os.getpid(), argv=sys.argv, exe=sys.argv[0])) + '\n')
for p in registry.glob('*.json'):
    try:
        row = json.loads(p.read_text()); os.kill(row['pid'], 0)
    except (OSError, ValueError):
        continue
    if row['sessionId'] == sid and not os.environ.get('FAKE_FORCE'):
        sys.exit(1)                       # "session is already in use"
address = root / ('s-' + str(os.getpid()))
server = socket.socket(socket.AF_UNIX); server.bind(str(address)); server.listen(10)
(registry / f"{os.getpid()}.{hashlib.sha256(str(address).encode()).hexdigest()}.key").write_text(json.dumps(dict(peerToken='t')))
stat = pathlib.Path('/proc/self/stat').read_text()
base = dict(pid=os.getpid(), cwd=str(root), sessionId=sid, kind='interactive', messagingSocketPath=str(address), version='2.1.354',
            entrypoint='cli', procStart=stat[stat.rfind(')') + 2:].split()[19], startedAt=int(time.time() * 1000))
lock = threading.Lock()
def status(value, why=None):
    now = int(time.time() * 1000)
    tmp = registry / f'{os.getpid()}.tmp'
    tmp.write_text(json.dumps(dict(base, status=value, updatedAt=now, statusUpdatedAt=now, **({'waitingFor': why} if why else {}))))
    os.replace(tmp, registry / f'{os.getpid()}.json')
import re
transcript = cfg / 'projects' / re.sub(r'[^A-Za-z0-9]', '-', str(root)) / (sid + '.jsonl')
transcript.parent.mkdir(parents=True, exist_ok=True)
def record(kind, **kw):
    with open(transcript, 'a') as f:
        f.write(json.dumps(dict(type=kind, uuid=str(uuid.uuid4()), sessionId=sid,
                                timestamp=time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime()) + '.500Z', **kw)) + '\n')
def hook(name, **kw):
    try:
        entries = json.loads((root / '.claude/settings.local.json').read_text())['hooks'].get(name, [])
    except (OSError, ValueError):
        return {}
    event = dict(hook_event_name=name, session_id=sid, transcript_path=str(transcript), cwd=str(root), permission_mode=mode, **kw)
    out = {}
    for entry in entries:
        for h in entry['hooks']:
            r = subprocess.run(['/bin/sh', '-c', h['command']], input=json.dumps(event).encode(), stdout=subprocess.PIPE)
            if r.stdout.strip():
                out = json.loads(r.stdout)
    return out
keys = []
def draw(text):
    os.write(1, ('\x1b[2J\x1b[H' + text.replace('\n', '\r\n')).encode())
screen = '> '
def typed():
    global keys
    while True:
        try:
            data = os.read(0, 64)
        except OSError:
            return
        if not data:
            return
        keys += [chr(b) for b in data]
if os.isatty(0):
    tty.setraw(0)
    threading.Thread(target=typed, daemon=True).start()
    import signal
    signal.signal(signal.SIGWINCH, lambda *_: draw(screen))
DIALOG = """──────────────────────────
Bash command
rm -rf build && make
Build the project again
Do you want to proceed?
❯ 1. Yes
2. Yes, and don't ask again for make
3. No, and tell Claude what to do differently (esc)
Esc to cancel · Tab to amend"""
def ask(prompt_id):
    """A permission dialog: the first of the hook's decision and a key at the terminal wins; else it waits for ever."""
    global screen, keys
    keys = []; answer = []
    screen = DIALOG; draw(screen); status('waiting', 'permission prompt')
    if not (root / 'no-hook').exists():
        threading.Thread(target=lambda: answer.append(hook('PermissionRequest', tool_name='Bash', prompt_id=prompt_id,
            tool_input=dict(command='rm -rf build && make', description='Build the project again'))), daemon=True).start()
    noted = time.time() + 1
    while True:
        if noted and time.time() > noted:
            noted = 0; hook('Notification', notification_type='permission_prompt', message='Claude needs your permission')
        decision = ((answer[0].get('hookSpecificOutput') or {}).get('decision') or {}).get('behavior') if answer else None
        if decision or keys:
            screen = '> '; draw(screen); status('busy')
            return decision or {'1': 'allow', '\x1b': 'cancel'}.get(keys[0], 'deny')
        time.sleep(.05)
def turn(content):
    global mode
    body = '\n'.join(content.split('\n')[2:-1]) if content.startswith('<cross-session') else content
    pid = str(uuid.uuid4()); status('busy')
    record('user', promptId=pid, permissionMode=mode, message=dict(role='user', content=content))
    hook('UserPromptSubmit', prompt=body, prompt_id=pid)
    hook('PreToolUse', tool_name='Bash', tool_input=dict(command='rm -rf build && make'), prompt_id=pid)
    got = 'allow' if mode in ('auto', 'bypassPermissions') and not (root / 'ask-anyway').exists() else ask(pid)
    if got == 'cancel':
        status('idle'); return              # Esc: the turn is over, and no Stop hook is sent
    hook('PostToolUse', tool_name='Bash', tool_input=dict(command='rm -rf build && make'), tool_response={}, prompt_id=pid)
    text = 'done: ' + got
    record('assistant', message=dict(id=str(uuid.uuid4()), role='assistant', model='claude-opus-5-6', content=[dict(type='text', text=text)]))
    status('idle')
    hook('Stop', last_assistant_message=text, prompt_id=pid)
status('idle'); draw(screen)
while True:
    conn, _ = server.accept()
    data = b''
    while chunk := conn.recv(65536):
        data += chunk
    conn.close()
    for line in data.splitlines():
        frame = json.loads(line)
        if frame.get('type') == 'user':
            turn(frame['message']['content'])
'''

DETACH = "import os,sys\nif os.fork(): os._exit(0)\nos.setsid()\nif os.fork(): os._exit(0)\n" \
         "import pty; pty.spawn(sys.argv[1:], lambda fd: os.read(fd, 65536), lambda fd: b'')"


async def until(cond, seconds=20.0, every=.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        await asyncio.sleep(every)
    return bool(cond())


@unittest.skipUnless(sys.platform == 'linux', 'pty helper and /proc')
class Live(unittest.IsolatedAsyncioTestCase):
    """The real Host, SharedClaudeAgent, PTY helper and hook command around the stand-in."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='ra-', dir='/tmp', ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / 'home'
        self.work = self.root / 'w'
        self.work.mkdir()
        self.exe = self.install('2.1.354')
        env = mock.patch.dict(os.environ, {'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': str(self.home / 'claude'),
                                           'AGENTJ_CLAUDE_BIN': str(self.exe), 'AGENTJ_HOOK_RECONNECT_S': '20'})
        env.start()
        self.addCleanup(env.stop)
        self.st = _state(self.root)
        self.st.set_agent_session('claude', SID)
        self.phone = Phone(self.st)
        self.sent = []
        self.host = _host(self.st, self.sent)
        self.host.read_stdin = False                  # the installed service: the native lives in the PTY helper
        self.seat = _ready(self.host, self.phone)
        self.seat.p33 = True
        self.server = await asyncio.start_unix_server(self.host.on_ctl, path=str(self.st.sock_path))
        self.host._loop = self.host.loop = asyncio.get_running_loop()
        self.logs = []
        real = self.st.log
        patcher = mock.patch.object(self.st, 'log', side_effect=lambda ev, **kw: (self.logs.append((ev, kw)), real(ev, **kw))[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    async def asyncTearDown(self):
        a = self.host.agent
        with contextlib.suppress(Exception):
            await asyncio.wait_for(a.stop(), 10)
        shared_pty.shutdown(self.st.root)
        for row in self.starts():
            with contextlib.suppress(OSError):
                os.kill(row['pid'], signal.SIGKILL)
        self.server.close()
        shared.REBOOT_TRIED.clear()
        shared.OWNER_ENDED.clear()

    def install(self, version):
        exe = self.home / '.local/share/mise/installs/claude' / version / 'claude'
        exe.parent.mkdir(parents=True)
        exe.write_text(f'#!{sys.executable}\n' + NATIVE)
        exe.chmod(0o700)
        return exe

    def starts(self):
        with contextlib.suppress(OSError):
            return [json.loads(x) for x in (self.work / 'starts.jsonl').read_text().splitlines()]
        return []

    def history(self, *modes, sid=SID):
        p = shared.claude_transcript(str(self.work), sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(''.join(json.dumps({'type': 'user', 'uuid': f'u{i}', 'permissionMode': m, 'isSidechain': side,
                                         'message': {'role': 'user', 'content': 'earlier'}}) + '\n'
                             for i, (m, side) in enumerate((m if isinstance(m, tuple) else (m, False)) for m in modes)))

    def agent(self, **cfg):
        a = shared.SharedClaudeAgent(self.host, {'dir': str(self.work), 'kind': 'claude', 'session_mode': 'shared',
                                                 'shared_session_id': SID, 'high_risk_warnings': False, **cfg})
        a.loop = asyncio.get_running_loop()
        self.host.agent, self.host.agent_cfg = a, dict(a.cfg)
        return a

    async def background(self, *flags):
        """Agent J's own background copy, attached and running — as before the incident's restart."""
        a = self.agent()
        await a.ordinary_start(resume=SID, extra_flags=list(flags))
        self.assertTrue(await a.attach(False))
        a.start()
        self.assertTrue(native_advisory.owned(a))
        return a

    async def terminal(self, sid=SID):
        """The owner's own terminal on the same folder: no ancestor of it is Agent J."""
        before = len(self.starts())
        subprocess.Popen([sys.executable, '-c', DETACH, str(self.exe), '--resume', sid], cwd=self.work,
                         env={**os.environ, 'FAKE_FORCE': '1'}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).wait()
        self.assertTrue(await until(lambda: len(self.starts()) > before))
        pid = self.starts()[-1]['pid']
        self.assertTrue(await until(lambda: any(d['pid'] == pid for d in shared.claude_sessions(str(self.work), sid, True))))
        return pid

    async def press(self, action='restart_session', seconds=60):
        """The phone's own signed button, to its final word."""
        r = os.urandom(8).hex()
        self.sent.clear()
        await self.host._app(self.seat, sign(self.phone, 'rescue_do', {'action': action}, {'t': 'rescue_do', 'r': r, 'action': action}))
        self.assertTrue(await until(lambda: any(m.get('t') == 'reset_done' for _, m in self.sent), seconds), self.logs[-15:])
        return [m for _, m in self.sent if m.get('t') == 'reset_done'][-1]

    def events(self, name):
        return [kw for ev, kw in self.logs if ev == name]

    # ---------------------------------------------------------------- the incident, end to end
    @as_host
    async def test_restart_whose_first_action_asks_still_answers_the_phone(self):
        """重启 Agent → 新进程首个动作弹权限框 → 90 秒内手机收到回话。"""
        self.history('default')
        await self.background()
        t0 = time.monotonic()
        done = await self.press(seconds=100)
        self.assertTrue(done['ok'], (done, self.logs[-20:]))
        self.assertLess(time.monotonic() - t0, 90)
        self.assertEqual(self.host.agent.session['sessionId'], SID)
        self.assertEqual(len(self.starts()), 2)
        self.assertEqual(self.events('shared_terminal_decides'), [])
        self.assertTrue(any(e.get('reason') == 'harness' and e.get('decision') == 'allow' for e in self.events('ask_done')))

    @as_host
    async def test_restart_keeps_the_mode_the_conversation_ran_in(self):
        self.history('default', 'auto', ('default', True))
        await self.background('--permission-mode', 'plan', '--allowedTools', 'Read')
        self.assertTrue((await phone_restart.run(self.host))['ok'])
        argv = self.starts()[-1]['argv']
        self.assertEqual(argv[1:], ['--permission-mode', 'auto', '--allowedTools', 'Read', '--resume', SID])
        self.assertTrue((await rescue_repair.probe(self.host, 20))['ok'])

    @as_host
    async def test_restart_after_an_upgrade_runs_the_new_version(self):
        self.history('auto')
        old = self.home / '.local/share/mise/installs/claude/2.1.296/claude'
        old.parent.mkdir(parents=True)
        old.write_text(self.exe.read_text())
        old.chmod(0o700)
        shim = self.home / '.local/share/mise/shims/claude'
        shim.parent.mkdir(parents=True)
        shim.write_text('#!/bin/sh\nexec mise x claude -- "$@"\n')
        shim.chmod(0o700)
        conf = self.home / '.config/mise/config.toml'
        conf.parent.mkdir(parents=True)
        conf.write_text('[tools]\nclaude = "latest"\n')          # as on the incident's computer
        (self.exe.parent.parent / 'latest').symlink_to('2.1.354')
        with mock.patch.dict(os.environ, {'AGENTJ_CLAUDE_BIN': str(old), 'XDG_CONFIG_HOME': str(self.home / '.config'),
                                          'PATH': f'{shim.parent}:/usr/bin:/bin'}):
            await self.background()
            self.assertTrue((await phone_restart.run(self.host))['ok'])
        self.assertEqual(self.starts()[-1]['exe'], str(self.exe))

    # ---------------------------------------------------------------- the owner's terminal
    @as_host
    async def test_terminal_resume_of_the_same_conversation_is_followed(self):
        self.history('auto')
        a = await self.background()
        copy = a.native.pid
        pid = await self.terminal()
        self.assertTrue(await until(lambda: (getattr(self.host.agent, 'session', None) or {}).get('pid') == pid, 20), self.logs[-15:])
        self.assertTrue(await until(lambda: not rescue_repair._alive(copy), 10), 'our background copy is ended')
        self.assertTrue(rescue_repair._alive(pid))
        self.assertTrue((await rescue_repair.probe(self.host, 20))['ok'], 'the phone talks to the terminal now')
        self.assertEqual(self.host.st.agent_session('claude'), SID)

    @as_host
    async def test_terminal_resume_waits_for_a_healthy_turn(self):
        self.history('auto')
        a = await self.background()
        a.native_turn = True
        pid = await self.terminal()
        await asyncio.sleep(4)
        self.assertNotEqual(self.host.agent.session['pid'], pid)
        a.native_turn = False
        self.assertTrue(await until(lambda: (getattr(self.host.agent, 'session', None) or {}).get('pid') == pid, 20))

    @as_host
    async def test_restart_attaches_the_open_terminal_instead_of_starting_a_copy(self):
        self.history('auto')
        a = await self.background()
        a._follow_at = float('inf')                    # the restart itself is under test
        pid = await self.terminal()
        n = len(self.starts())
        res = await phone_restart.run(self.host)
        self.assertEqual((res['ok'], res['new']), (True, False))
        self.assertEqual(self.host.agent.session['pid'], pid)
        self.assertEqual(len(self.starts()), n, 'no second background process')

    @as_host
    async def test_a_failed_resume_prefers_the_open_terminal_over_an_empty_new_session(self):
        self.history('auto')
        self.history('auto', sid=OTHER)
        await self.background()
        pid = await self.terminal(OTHER)
        real = shared.SharedClaudeAgent.ordinary_start

        async def start(agent, resume=None, extra_flags=None):
            if resume == SID:
                raise ValueError('resume refused')
            return await real(agent, resume, extra_flags)
        with mock.patch.object(shared.SharedClaudeAgent, 'ordinary_start', start):
            res = await phone_restart.run(self.host)
        self.assertEqual((res['ok'], res['new'], self.host.agent.session['pid']), (True, False, pid))

    # ---------------------------------------------------------------- a turn that can never end
    async def stuck(self):
        """The background copy sits at a dialog whose hook is lost and which nothing answers."""
        self.history('default')
        (self.work / 'no-hook').touch()
        a = await self.background()
        with mock.patch.object(shared_dialog, 'hookless', return_value=False, create=True):
            a.submit(rescue_repair.ProbeSend('hello'))
            self.assertTrue(await until(lambda: a.state.status == 'waiting' and getattr(a, '_reg_status', None) == 'waiting', 20))
        return a

    @as_host
    async def test_reconnect_from_the_terminal_leaves_a_stuck_turn_but_never_a_running_one(self):
        with mock.patch.object(shared_dialog, 'hookless', return_value=False, create=True):
            a = await self.stuck()
            copy = a.native.pid
            pid = await self.terminal(OTHER)
            target = OTHER
            a._reg_since = time.monotonic()
            self.assertEqual((await self.host.agent_reconnect(target))['why'], 'busy')
            self.assertEqual(self.host.agent.session['pid'], copy)
            a._reg_since -= 60
            res = await self.host.agent_reconnect(target)
        self.assertTrue(res['ok'], (res, self.logs[-15:]))
        self.assertTrue(res['ended_stuck'])
        self.assertEqual((res['session'], res['left']), (OTHER[:8], SID[:8]))
        self.assertEqual(self.host.agent.session['pid'], pid)
        self.assertFalse(rescue_repair._alive(copy))

    @as_host
    async def test_a_running_turn_is_never_cut_by_reconnect(self):
        self.history('auto')
        a = await self.background()
        pid = await self.terminal(OTHER)
        a.native_turn = True
        self.assertEqual((await self.host.agent_reconnect(OTHER))['why'], 'busy')
        a.native_turn = False
        self.assertTrue((await self.host.agent_reconnect(OTHER))['ok'])
        self.assertEqual(self.host.agent.session['pid'], pid)

    @as_host
    async def test_m3_a_stale_stuck_mark_never_ends_a_turn_that_runs(self):
        self.history('auto')
        a = await self.background()
        copy = a.native.pid
        await self.terminal(OTHER)
        a.native_turn = True
        with mock.patch.object(session_stuck, 'current', return_value='no_dequeue'), \
                mock.patch.object(native_advisory, 'registry', return_value={'status': 'busy', 'pid': copy}):
            self.assertEqual((await self.host.agent_reconnect(OTHER))['why'], 'busy')
        self.assertTrue(rescue_repair._alive(copy))

    @as_host
    async def test_m2_a_terminal_gone_meanwhile_keeps_the_owners_limits(self):
        self.history('auto')
        a = await self.background('--disallowedTools', 'WebFetch')
        a._phone_restart_flags = ['--disallowedTools', 'WebFetch']
        a._follow_at = float('inf')
        pid = await self.terminal()
        target = next(d for d in shared.claude_sessions(str(self.work), SID, True) if d['pid'] == pid)
        stop = a.stop

        async def closing():             # the owner closes it while our copy is being ended
            os.kill(pid, signal.SIGKILL)
            await until(lambda: not rescue_repair._alive(pid))
            await stop()
        with mock.patch.object(a, 'stop', closing):
            self.assertTrue((await phone_restart.run(self.host, target=target))['ok'])
        self.assertEqual(self.starts()[-1]['argv'][1:], ['--permission-mode', 'auto', '--disallowedTools', 'WebFetch', '--resume', SID])

    @as_host
    async def test_na_an_unrecognised_terminal_ends_nothing(self):
        self.history('auto')
        a = await self.background()
        a._follow_at = float('inf')
        await self.terminal(OTHER)
        with mock.patch.object(phone_restart, 'terminals', return_value=[]):
            self.assertEqual((await self.host.agent_reconnect(OTHER))['why'], 'target_unavailable')
        self.assertTrue(rescue_repair._alive(a.native.pid))
        self.assertIs(self.host.agent, a)

    @as_host
    async def test_nb_reconnect_works_after_stop(self):
        """The busy text tells the owner to tap Stop and run it again."""
        self.history('auto')
        a = await self.background()
        await self.host.stop_turn('owner')
        self.assertTrue(a.halting)
        pid = await self.terminal(OTHER)
        self.assertTrue((await self.host.agent_reconnect(OTHER))['ok'], self.logs[-10:])
        self.assertEqual(self.host.agent.session['pid'], pid)

    @as_host
    async def test_nc_a_stopping_service_presses_nothing(self):
        self.history('default')
        (self.work / 'no-hook').touch()
        a = await self.background()
        with mock.patch.object(self.host, 'ask', mock.AsyncMock(return_value={'behavior': 'deny', 'reason': 'serve_stop'})) as ask:
            a.submit(rescue_repair.ProbeSend('hello'))
            self.assertTrue(await until(lambda: ask.await_count, 20))
            await asyncio.sleep(1)
            self.assertEqual(native_advisory.registry(a)['status'], 'waiting')
        self.assertEqual(self.events('shared_dialog_self_answered'), [])

    @as_host
    async def test_a_refused_dialog_without_its_hook_is_closed_with_no_and_asked_once(self):
        self.history('default')
        (self.work / 'no-hook').touch()
        a = await self.background()
        with mock.patch.object(self.host, 'ask', mock.AsyncMock(return_value={'behavior': 'deny'})) as ask:
            a.submit(rescue_repair.ProbeSend('hello'))
            self.assertTrue(await until(lambda: self.events('shared_dialog_self_answered'), 20), self.logs[-15:])
            self.assertTrue(await until(lambda: native_advisory.registry(a)['status'] == 'idle', 10))
        ask.assert_awaited_once()
        self.assertFalse(self.events('shared_dialog_self_answered')[0]['allow'])
        self.assertIn('done: deny', shared.claude_transcript(str(self.work), SID).read_text())

    @as_host
    async def test_stop_really_ends_a_turn_at_a_dialog_nobody_can_answer(self):
        with mock.patch.object(shared_dialog, 'hookless', return_value=False, create=True):
            a = await self.stuck()
            a._reg_since -= 60
            await self.host.stop_turn('owner')
            self.assertTrue(await until(lambda: a.state.status in ('idle', 'none') and a.status == 'idle', 10), (a.state.status, a.status))
            row = native_advisory.registry(a)
        self.assertEqual(row['status'], 'idle')

    @as_host
    async def test_a_dialog_without_its_hook_is_answered_and_recorded(self):
        """The hook was lost (service restarted under it): Agent J answers its own terminal, through the audited ask."""
        self.history('default')
        (self.work / 'no-hook').touch()
        await self.background()
        self.assertTrue((await rescue_repair.probe(self.host, 40))['ok'], self.logs[-15:])
        self.assertEqual([e['result'] for e in self.events('shared_dialog_self_answered')], ['sent'])
        self.assertTrue(any(e.get('reason') == 'harness' for e in self.events('ask_done')))

    @as_host
    async def test_an_unanswered_message_is_named_when_the_phone_moves_on(self):
        with mock.patch.object(shared_dialog, 'hookless', return_value=False, create=True):
            self.history('default')
            (self.work / 'no-hook').touch()
            a = await self.background()
            from agentj import compose, provenance
            turn = self.host.hist_add({'k': 'phone', 'text': '明天的会改到几点？'}, '', 'open')['id']
            send = compose.Send(self.phone.did, 's1', turn, '明天的会改到几点？', source=provenance.phone())
            a.submit(send)
            self.assertTrue(await until(lambda: getattr(a, '_reg_status', None) == 'waiting' and a.input_seen.is_set(), 20))
            await self.terminal(OTHER)
            a._reg_since -= 60
            with mock.patch.object(self.host, 'agent_notice', wraps=self.host.agent_notice) as said:
                self.assertTrue((await self.host.agent_reconnect(OTHER))['ok'])
            told = [c.args[0] for c in said.call_args_list if '没有回答' in c.args[0]]
        self.assertEqual(len(told), 1, said.call_args_list)
        self.assertIn('明天的会改到几点', told[0])
        self.assertIn(SID[:8], told[0])


class Decisions(unittest.IsolatedAsyncioTestCase):
    def actor(self, **kw):
        row = {'pid': 41, 'sessionId': SID, 'procStart': '1', 'startedAt': 1}
        return NS(**{**dict(session=row, native=NS(pid=41, returncode=None), master=9, phone_turn=False, menu_desk=NS(),
                            cfg={'dir': '/w'}, input_seen=NS(is_set=lambda: True), state=NS(status='waiting', card=None), _asks_open=lambda: False, open_cards={}), **kw})

    async def test_an_allow_is_never_handed_back_to_a_terminal_nobody_sees(self):
        allow = {'behavior': 'allow'}
        for tool, inp in (('Read', {'file_path': '/etc/hostname'}), ('Bash', {'command': 'ls'}), ('WebFetch', {'url': 'https://x'})):
            for kw in ({}, {'phone_turn': True, 'native': None, 'master': None}):
                with self.subTest(tool=tool, kw=tuple(kw)):
                    gone = asyncio.get_running_loop().create_future()
                    with mock.patch('agentj.shared_read_dialog.capture', side_effect=AssertionError('no screen needed')):
                        got = await shared_dialog.hook_answer(self.actor(**kw), {'tool_name': tool, 'tool_input': inp}, allow,
                                                              {'reason': 'harness', 'approval_card_shown': False}, gone)
                    self.assertIs(got, allow)

    async def test_an_unanswered_card_is_not_the_owners_refusal(self):
        info = {'kind': shared_dialog.KIND, 'title': 'Ready to code?', 'body': 'p', 'labels': ('Yes', 'No'), 'stamp': ('permission prompt', 1),
                'identity': native_advisory.session_identity(self.actor().session)}
        a = self.actor(halting=False)
        for outcome, want in ((('gone', None), 'unanswered'),):
            a.host = NS(question=mock.AsyncMock(return_value=outcome), _approvers=lambda: [], st=NS(sign_key=lambda d: None))
            a.menu_desk = NS(agent=a, blocked=lambda: False, withdraw=lambda: None)
            receipt = {'reason': 'harness', 'approval_card_shown': False}
            gone = asyncio.get_running_loop().create_future()
            with mock.patch('agentj.shared_read_dialog.capture', mock.AsyncMock(return_value=(info, ('pty',), 't'))), \
                    mock.patch.object(shared_dialog, 'matches', return_value=True), mock.patch('agentj.card_turn.capture'):
                got = await shared_dialog.hook_answer(a, {'tool_name': 'ExitPlanMode', 'tool_input': {'plan': 'p'}},
                                                      {'behavior': 'allow'}, receipt, gone)
            self.assertEqual((got['behavior'], receipt['reason']), ('deny', want))
        self.assertFalse(refusal_intent.owner_denied(receipt))
        self.assertIn('不是主人拒绝', refusal_intent.message(receipt['reason']))

    def test_flags_carry_the_mode_and_never_invent_a_bypass(self):
        f = phone_restart.with_mode
        self.assertEqual(f(['--tools', 'Read'], 'auto'), ['--permission-mode', 'auto', '--tools', 'Read'])
        self.assertEqual(f(['--permission-mode=plan', '--restricted'], 'acceptEdits'), ['--permission-mode', 'acceptEdits', '--restricted'])
        self.assertEqual(f(['--dangerously-skip-permissions'], 'plan'), ['--permission-mode', 'plan', '--allow-dangerously-skip-permissions'])
        for mode in (None, 'bypassPermissions', 'manual', '--x'):
            self.assertEqual(f(['--permission-mode', 'plan'], mode), ['--permission-mode', 'plan'])
        # L4: back to asking stays asking; a narrower launch mode and other flags' values are untouched
        self.assertEqual(f(['--permission-mode', 'auto', '--effort', 'auto'], 'default'), ['--effort', 'auto'])
        self.assertEqual(f(['--permission-mode=acceptEdits', '--dangerously-skip-permissions'], 'default'), ['--allow-dangerously-skip-permissions'])
        self.assertEqual(f(['--permission-mode', 'plan', '--bare'], 'default'), ['--permission-mode', 'plan', '--bare'])

    async def hooked(self, a, tool, inp, seen=None):
        gone = asyncio.get_running_loop().create_future()
        with mock.patch('agentj.shared_read_dialog.capture', mock.AsyncMock(return_value=seen)) as capture:
            return await shared_dialog.hook_answer(a, {'tool_name': tool, 'tool_input': inp}, {'behavior': 'allow'},
                                                   {'reason': 'harness', 'approval_card_shown': False}, gone), capture

    async def test_h1_a_waiting_phone_message_does_not_approve_the_desktop_turn(self):
        a = self.actor(native=None, master=None, phone_turn=True, input_seen=NS(is_set=lambda: False), _pending_envelope='<waiting>')
        got, capture = await self.hooked(a, 'Bash', {'command': 'ls'})
        self.assertIsNone(got)
        capture.assert_awaited()
        a.input_seen = NS(is_set=lambda: True)          # its turn now
        self.assertEqual((await self.hooked(a, 'Bash', {'command': 'ls'}))[0], {'behavior': 'allow'})

    async def test_m1_a_plan_nobody_saw_is_never_approved(self):
        for kw in ({}, {'phone_turn': True}):
            with mock.patch.object(shared_dialog, 'PLAN_WAITS', (0,), create=True):
                self.assertIsNone((await self.hooked(self.actor(**kw), 'ExitPlanMode', {'plan': 'p'}))[0])

    def test_only_named_permission_prompts_are_answered_here(self):
        info = dict(labels=('Yes', 'No'), body='x', stamp=('permission prompt', 1))
        got = {t: shared_dialog.hookless(self.actor(), dict(info, title=t)) for t in
               ('Bash command', 'Fetch', 'Exit plan mode?', 'Ready to code?', 'Enter plan mode?', 'Tool use', 'Network request outside of sandbox')}
        self.assertEqual([t for t, v in got.items() if v], ['Bash command', 'Fetch'])
        self.assertFalse(shared_dialog.hookless(self.actor(native=None), dict(info, title='Fetch')), "the owner's terminal")

    async def test_m4_one_restart_at_a_time_and_the_second_looks_again(self):
        host, running = NS(agent='old'), []

        async def one(h, release, target, still=None):
            running.append(target)
            self.assertEqual(len(running), 1)
            await asyncio.sleep(.05)
            h.agent = 'new'
            running.pop()
            return {'ok': True}
        with mock.patch.object(phone_restart, '_run', one):
            got = await asyncio.gather(phone_restart.run(host), phone_restart.run(host, target={}, still=lambda: host.agent == 'old'),
                                       phone_restart.run(host))
        self.assertEqual([g.get('why') for g in got], [None, 'superseded', None])

    def test_l2_an_unreadable_parent_chain_is_not_the_owners_terminal(self):
        host, d = NS(st=NS(root='/x')), {'pid': 50}
        chain = {50: 40, 40: 1}
        with mock.patch.object(shared, 'claude_sessions', return_value=[d]), mock.patch.object(shared_pty, 'helper_pid', return_value=30) as helper, \
                mock.patch.object(shared_pty, 'present', return_value=True), mock.patch('agentj.codex_procs.parent', side_effect=chain.get):
            self.assertEqual(phone_restart.terminals(host, '/w'), [d])
            helper.return_value = None
            self.assertEqual(phone_restart.terminals(host, '/w'), [], 'the helper does not answer')
            helper.return_value = 30
            del chain[40]
            self.assertEqual(phone_restart.terminals(host, '/w'), [])

    def test_na_root_processes_between_the_terminal_and_init_are_read(self):
        from agentj import codex_procs
        self.assertEqual(codex_procs.parent(1), 0)       # another user's process, readable: the chain is not cut there
        with tempfile.TemporaryDirectory(dir='/tmp') as d:
            os.chmod(d, 0o700)
            self.assertFalse(shared_pty.present(d))
            import socket
            left = socket.socket(socket.AF_UNIX)
            left.bind(str(Path(d) / shared_pty.SOCKET))
            left.close()
            self.assertTrue((Path(d) / shared_pty.SOCKET).exists())
            self.assertFalse(shared_pty.present(d), 'left behind by a helper that is gone')

    async def test_ne_no_limits_known_starts_nothing(self):
        a = self.actor(kind='claude', cfg={'dir': '/w', 'session_mode': 'shared'}, _phone_restart_flags=None, ordinary_start=mock.AsyncMock())
        with self.assertRaises(ValueError):
            await phone_restart.prepare(a, SID)
        a.ordinary_start.assert_not_awaited()

    async def test_nd_asked_again_right_before_the_old_one_is_stopped(self):
        said = iter((True, False))
        old = NS(kind='codex', cfg={}, stop=mock.AsyncMock(), halting=False)
        host = NS(agent=old, stopped=lambda: False, st=NS(agent_session=lambda k: ''))
        self.assertEqual((await phone_restart.run(host, still=lambda: next(said)))['why'], 'superseded')
        old.stop.assert_not_awaited()
        self.assertFalse(old.halting)

    def test_l5_a_dead_process_is_blocked(self):
        p = subprocess.Popen(['true'])
        p.wait()
        self.assertTrue(native_advisory.blocked(self.actor(native=None, session={'pid': p.pid, 'procStart': '1'}), None))

    def test_waiting_without_a_card_is_stuck_and_with_one_is_not(self):
        a = self.actor(kind='claude', cfg={'session_mode': 'shared'}, host=NS(stopped=lambda: False), phone_turn=True, held=[],
                       input_seen=NS(is_set=lambda: True), menu_desk=NS(current=None, task=None), cur_cmd=None, q=asyncio.Queue(),
                       _stuck_ep=('dialog', SID, 41), _reg_status='waiting', _reg_since=time.monotonic() - 60)
        self.assertEqual(session_stuck.judge(a), 'dialog')
        self.assertTrue(native_advisory.blocked(a, {'status': 'waiting'}))
        self.assertFalse(native_advisory.blocked(a, {'status': 'busy'}))
        a.state.card = {'tool_name': 'Bash'}
        self.assertIsNone(session_stuck.judge(a))
        self.assertFalse(native_advisory.blocked(a, {'status': 'waiting'}))

    async def test_takeover_reopens_our_own_background_claude_only(self):
        a = self.actor(kind='claude')
        heal = NS(h=NS(agent=a))
        with mock.patch.object(phone_restart, 'run', mock.AsyncMock(return_value={'ok': True})) as run:
            self.assertEqual(await turn_heal.TurnHeal._escalate(heal, a, 'takeover'), ('restart', None))
            run.assert_awaited_once_with(heal.h)
            a.native = None
            self.assertEqual(await turn_heal.TurnHeal._escalate(heal, a, 'takeover'), ('stop', None))
            run.assert_awaited_once()

    def test_stale_pin_follows_the_manager_for_claude_too(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            old, new = (root / f'installs/claude/{v}/claude' for v in ('2.1.296', '2.1.354'))
            for p in (old, new):
                p.parent.mkdir(parents=True)
                p.write_text('#!/bin/sh\n')
                p.chmod(0o755)
            fresh = {'path': str(new), 'wrapper': True, 'reason': 'wrapper_install', 'requested': None}
            real = binaries._resolve
            with mock.patch.object(binaries, '_resolve', side_effect=lambda n, e: real(n, e) if e.get('AGENTJ_CLAUDE_BIN') else dict(fresh)):
                got = binaries.resolve('claude', {'AGENTJ_CLAUDE_BIN': str(old), 'PATH': '', 'HOME': d})
        self.assertEqual((got['path'], got['reason']), (str(new), 'pin_stale'))

    async def test_a_reading_for_the_session_just_left_is_dropped(self):
        a = NS(session={'sessionId': SID}, _native_last=None)

        def read():
            a.session = {'sessionId': OTHER}
            return {'model_name': 'Opus 5.5'}
        a._read_native = read
        self.assertEqual(await shared.SharedClaudeAgent._fresh_native(a), {})
        self.assertIsNone(a._native_last)


class Orders(unittest.TestCase):
    def test_orders_lost_in_a_restart_are_said_on_the_phone(self):
        def run(label, waiting=True, admitted=False):
            return NS(waiting=waiting, admitted=admitted, ticket=NS(contract={'label': label}))
        host = NS(lang='zh', st=NS(log=mock.Mock()), agent_notice=mock.Mock(),
                  dispatch_registrations=NS(runs={1: run('夜间测试 sk-ant-' + 'api03-' + 'a1B2' * 12), 2: run('已开始', admitted=True), 3: run('未排队', waiting=False)}))
        labels = phone_restart.waiting_orders(host)
        self.assertIn('夜间测试', labels[0])
        self.assertNotIn('a1B2a1B2', labels[0])
        self.assertEqual(len(labels), 1)
        phone_restart.tell_orders(host, labels)
        self.assertIn('夜间测试', host.agent_notice.call_args.args[0])
        phone_restart.tell_orders(host, [])
        host.agent_notice.assert_called_once()
        self.assertIn('重新派单', background_done.status_line({'delivery_reason': 'dispatch_ticket', 'foreign': True, 'label': 'x', 'since': 1, 'ended': 2,
                                                         'exit_code': None}, True))

    def test_busy_reconnect_names_the_way_out(self):
        import io
        out = io.StringIO()
        status = {'ok': True, 'relay_state': 'up', 'agent': 'claude', 'agent_status': 'working', 'claude_shared': True}
        code = reconnect.run(NS(), 'zh', session=SID, out=out, env={}, service=NS(), sleep=lambda s: None,
                             ctl=lambda st, req, t: status if req['cmd'] == 'status' else {'ok': False, 'why': 'busy', 'session': OTHER[:8]})
        self.assertEqual(code, 1)
        self.assertIn('停止', out.getvalue())


if __name__ == '__main__':
    unittest.main()
