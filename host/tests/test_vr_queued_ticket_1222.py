"""vr-queued-ticket-1222: an owner's queued dispatch survives an Agent restart, a terminal resume and a serve restart.

Its authority was pinned to the session object and process that registered it (`queued_authority.Original`), so replacing
either refused it: 「dispatch ticket refused」. `queued_authority.Order` keeps it on what was registered and is on disk.

`Restarts`: real Host.run, shared Claude adapter, PTY helper, control socket, `agentj busy register` and `agentj busy run`
around the stand-in `claude` of test_vr_restart_attach_1222. `Refusals`: real Host and Book, synthetic processes."""
import _hermetic  # noqa: F401,I001

import asyncio
import contextlib
import copy
import cryptography
import ctypes
import json
import os
from pathlib import Path
import secrets
import shlex
import signal
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import test_0313_dispatch_binding as binding
import test_0321_queued_peer as a2
import test_vr_restart_attach_1222 as attach
from _pty_host import as_host
from agentj import (browser_login, busy, busy_native, busy_registration as registration, cloud, continuation, controls,
                    queued_authority, queued_exec, serve, shared)
from agentj.compose import Send
from test_l1 import Phone, _host, _ready, _state

UNIT = binding.UNIT
LIMIT = 120.0          # s: an upper bound for a loaded machine, never a pace
CHANGES = (
    # Claude Code records a peer frame with its id and hands the hook the whole envelope.
    ("record('user', promptId=pid,", "record('user', promptId=pid, isMeta=True, origin=dict(kind='peer', msg_id=frame['msg_id']),"),
    ("prompt=body, prompt_id=pid", "prompt=content, prompt_id=pid"),
    # Its real clock: a record older than the send is another input, and half of all sends come after `.500`.
    ("timestamp=time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime()) + '.500Z'",
     "timestamp=__import__('datetime').datetime.now(__import__('datetime').UTC).isoformat().replace('+00:00', 'Z')"),
    # The owner's terminal too runs in the conversation's own mode (`history('auto')`): nobody is there to answer a dialog.
    ("opt('--permission-mode') or 'default'", "opt('--permission-mode') or 'auto'"),
    ("    text = 'done: ' + got\n",
     "    if (root / 'dispatch.sh').exists():\n"
     "        subprocess.run(['/bin/sh', str(root / 'dispatch.sh')])\n"
     "    text = 'done: ' + got\n"))


def native():
    text = attach.NATIVE
    for old, new in CHANGES:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return text


async def until(cond):
    return await attach.until(cond, LIMIT)


@unittest.skipUnless(sys.platform == 'linux', 'kernel binding uses Linux /proc')
class Restarts(unittest.IsolatedAsyncioTestCase):
    history, starts, terminal, press, events = (attach.Live.history, attach.Live.starts, attach.Live.terminal,
                                                attach.Live.press, attach.Live.events)

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='qt-', dir='/tmp', ignore_cleanup_errors=True)     # socket paths are short
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home, self.work, self.private = self.root / 'home', self.root / 'w', self.root / 'w' / 'handoff'
        self.private.mkdir(parents=True, mode=0o700)
        self.exe = self.home / 'claude-bin' / 'claude'
        self.exe.parent.mkdir(parents=True)
        self.exe.write_text(f'#!{sys.executable}\n' + native())
        self.exe.chmod(0o700)
        self.console = self.root / 'bin' / 'agentj'
        self.console.parent.mkdir()
        python = self.console.with_name('python')
        python.symlink_to(sys.executable)
        # The Book looks for `agentj` next to its interpreter. Only it sees this folder: a link to a venv's python loses the
        # venv, so the PTY helper, the hooks and the console itself run the real one.
        installed = SimpleNamespace(executable=str(python), platform=sys.platform, stderr=sys.stderr)
        self.enterContext(mock.patch.object(registration, 'sys', installed))
        # The predecessor is a file here. `asked` records that the wrapper met an absent serve.
        self.console.write_text(
            f'#!{sys.executable}\nfrom pathlib import Path\nfrom agentj import busy, busy_registration as br\n'
            'from agentj.cli import main\n'
            'busy.capacity = lambda **kwargs: {"can_start": 2}\n'
            'br.predecessor = lambda unit: Path("predecessor.running").exists()\n'
            'br.wait_after.__defaults__ = (.2,)\n'
            'ctl = br._ctl\n'
            'def _ctl(*args, **kwargs):\n'
            '    result = ctl(*args, **kwargs)\n'
            '    if result.get("error") == "not_running": Path("asked").touch()\n'
            '    return result\n'
            'br._ctl = _ctl\n'
            'main()\n')
        self.console.chmod(0o700)
        self.enterContext(mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'CLAUDE_CONFIG_DIR': str(self.home / 'claude'), 'AGENTJ_CLAUDE_BIN': str(self.exe),
            'AGENTJ_HOOK_RECONNECT_S': '20', 'AGENTJ_STATE_DIR': str(self.root / 's'), 'XDG_CONFIG_HOME': str(self.root / 'config'),
            # The trampoline's scope request must never reach the developer's user manager.
            'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent/agentj-test-bus', 'XDG_RUNTIME_DIR': '/nonexistent',
            'PYTHONPATH': os.pathsep.join((str(Path(busy.__file__).parents[1]), str(Path(cryptography.__file__).parents[1])))}))
        os.environ.pop('CLAUDE_CODE_TASK_ID', None)
        self.enterContext(mock.patch.object(busy, 'current_unit_of', return_value=UNIT))
        # The PTY helper knows an installed serve, whose environment `no_dump` hides, by its systemd unit. This Host has no
        # unit, so the helper reads its environment instead: it must stay readable to an ordinary user (root always can).
        prctl = ctypes.CDLL(None).prctl
        self.addCleanup(prctl, 4, prctl(3, 0, 0, 0, 0), 0, 0, 0)        # PR_GET_DUMPABLE, PR_SET_DUMPABLE
        prctl(4, 1, 0, 0, 0)
        self.enterContext(mock.patch.object(serve.fence, 'no_dump'))
        self.st = _state(self.root)
        self.st.set_agent_config('claude', str(self.work))
        self.st.set_agent_session('claude', attach.SID)
        self.phone = Phone(self.st)
        self.sent, self.logs, self.wrapper = [], [], None
        real = self.st.log
        self.enterContext(mock.patch.object(
            self.st, 'log', side_effect=lambda ev, **kw: (self.logs.append((ev, kw)), real(ev, **kw))[1]))
        self.history('auto')
        (self.work / 'predecessor.running').touch()

    async def asyncTearDown(self):
        if self.wrapper is not None and self.wrapper.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.wrapper.pid, signal.SIGKILL)
            await self.wrapper.wait()
        await self.down()
        attach.shared_pty.shutdown(self.st.root)
        for row in self.starts():
            with contextlib.suppress(OSError):
                os.kill(row['pid'], signal.SIGKILL)
        attach.shared.REBOOT_TRIED.clear()
        attach.shared.OWNER_ENDED.clear()

    async def up(self):
        """A whole serve over the same state folder, following the shared session."""
        self.host = _host(self.st, self.sent)
        self.host.read_stdin = False
        self.host.agent_cfg.update(session_mode='shared', shared_session_id=attach.SID, high_risk_warnings=False)
        self.seat = _ready(self.host, self.phone)
        self.seat.p33, self.seat.sign_pub = True, self.st.sign_key(self.phone.did)
        self.seat.login_phone = browser_login.RequestPhone.from_session(self.host, self.seat)
        self.running = asyncio.create_task(self.host.run())
        self.assertTrue(await until(lambda: self.host.agent is not None), self.logs[-15:])
        if not self.starts():            # no session on this folder yet: Agent J's own background one
            await self.host.agent.ordinary_start(resume=attach.SID)
            self.assertTrue(await self.host.agent.attach(False), self.logs[-15:])
        # Not "idle": the notice that the job ended may be a turn that began under the serve before.
        self.assertTrue(await until(lambda: isinstance(getattr(self.host.agent, 'session', None), dict)), self.logs[-15:])

    async def down(self):
        if getattr(self, 'running', None) is not None:
            self.host.stopping.set()
            await asyncio.wait_for(self.running, LIMIT)
            self.running = None

    def attached(self):
        agent = self.host.agent
        return agent is not None and isinstance(getattr(agent, 'session', None), dict) and agent.status == 'idle'

    async def queue(self):
        """The owner's phone message makes Claude register the job; its own service then waits for the predecessor."""
        self.assertTrue(await until(self.attached), self.logs[-15:])
        command = ['/bin/sh', '-c', 'echo started >> payload']
        register = [str(self.console), 'busy', 'register', '--label', 'nightly', '--unit', UNIT, '--after-unit', 'vr-before',
                    '--token-file', str(self.private / 'ticket'), '--', *command]
        (self.work / 'dispatch.sh').write_text(
            shlex.join(register) + ' 2>register.err; echo $? > register.tmp; mv register.tmp register.rc\n')
        await self.host._app(self.seat, {'t': 'say', 'sid': secrets.token_urlsafe(16), 'text': 'queue the nightly job', 'ts': 0})
        self.assertTrue(await until((self.work / 'register.rc').exists), self.logs[-15:])
        self.assertEqual((self.work / 'register.rc').read_text().strip(), '0',
                         ((self.work / 'register.err').read_text(), self.logs[-15:]))
        (self.work / 'dispatch.sh').unlink()
        self.wrapper = await asyncio.create_subprocess_exec(
            str(self.console), 'busy', 'run', '--label', 'nightly', '--after-unit', 'vr-before',
            '--dispatch-token-file', str(self.private / 'ticket'), '--', *command, cwd=self.work,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, start_new_session=True)
        self.assertTrue(await until(lambda: any(r.waiting for r in self.host.dispatch_registrations.runs.values())),
                        self.logs[-15:])
        self.assertTrue(await until(self.attached), self.logs[-15:])
        self.key, = self.host.dispatch_registrations.runs

    async def started_once(self):
        """The predecessor ends: the job starts, and nothing can start it again, now or under the next serve."""
        (self.work / 'predecessor.running').unlink(missing_ok=True)
        _, err = await asyncio.wait_for(self.wrapper.communicate(), LIMIT)
        self.assertNotIn(b'refused', err)
        self.assertEqual(self.wrapper.returncode, 0, (err.decode(), self.logs[-15:]))
        self.assertFalse(self.events('busy_dispatch_refused'))
        self.assertFalse(self.host.dispatch_registrations.ready({'key': self.key}, self.wrapper.pid, {})['ok'])
        await self.down()
        await self.up()
        self.assertFalse(self.host.dispatch_registrations.runs or self.host.dispatch_registrations.tickets)
        self.assertEqual((self.work / 'payload').read_text(), 'started\n')

    @as_host
    async def test_agent_restart(self):
        await self.up()
        await self.queue()
        before = self.host.agent, self.host.agent.session['pid']
        done = await self.press(seconds=LIMIT)
        self.assertTrue(done['ok'], (done, self.logs[-20:]))
        self.assertIsNot(self.host.agent, before[0])
        self.assertNotEqual(self.host.agent.session['pid'], before[1])
        await self.started_once()
        self.assertFalse(self.events('phone_restart_orders'), 'the owner was told a job is lost that is not')

    async def test_terminal_resume(self):
        """The owner closes the terminal and resumes the conversation in another one, which Agent J then follows."""
        first = await self.terminal()
        await self.up()
        self.assertEqual(self.host.agent.session['pid'], first)
        await self.queue()
        os.kill(first, signal.SIGKILL)
        self.assertTrue(await until(lambda: self.host.agent.session is None), self.logs[-15:])
        second = await self.terminal()
        self.assertTrue(await until(lambda: self.attached() and self.host.agent.session['pid'] == second), self.logs[-15:])
        await self.started_once()

    async def test_terminal_resume_at_once(self):
        """The new terminal is there before Agent J has noticed that the old one is gone."""
        first = await self.terminal()
        await self.up()
        await self.queue()
        os.kill(first, signal.SIGKILL)
        self.assertNotEqual(await self.terminal(), first)
        await self.started_once()

    @as_host
    async def test_serve_restart(self):
        await self.up()
        await self.queue()
        await self.down()
        (self.work / 'predecessor.running').unlink()         # its turn comes while no serve is there to ask
        self.assertTrue(await until((self.work / 'asked').exists))
        old = self.host
        await self.up()
        self.assertIsNot(self.host, old)
        await self.started_once()


class Refusals(binding.Binding):
    """What a restart must not carry over. Every case first restarts, then asks as the waiting wrapper does."""
    owner_queue, poll, advance, checkpoint = (a2.QueuedPeer.queue, a2.QueuedPeer.poll, a2.QueuedPeer.advance,
                                              a2.QueuedPeer.checkpoint)

    def queue(self):
        self.enterContext(mock.patch.object(registration.Book, '_cwd', return_value=True))
        self.enterContext(mock.patch.object(queued_exec, 'identity', side_effect=self.identity))
        self.owner_queue()
        self.orders = self.host.st.root / 'busy' / 'orders.json'

    def identity(self, pid=None):
        if pid is None:
            return [os.getpid(), '1']
        if pid not in self.table:
            raise FileNotFoundError(pid)
        return [pid, self.table[pid][2]]

    def follow(self, host, pid):
        """Agent J on another process of the same conversation."""
        old = self.agent
        self.agent = shared.SharedClaudeAgent(host, dict(old.cfg))
        self.agent.session = {**old.session, 'pid': pid, 'procStart': str(pid)}
        self.agent.transcript = old.transcript
        for gone in [p for p in self.table if p in (900, 901, old.session['pid'])]:
            del self.table[gone]
        self.table[pid] = 1, pid, str(pid), time.time()
        host.agent = self.agent

    def restart_agent(self):
        continuation.process_gone(self.agent)
        self.follow(self.host, 910)

    def stop_serve(self):
        self.host.stopping.set()

    def start_serve(self):
        old = self.host
        self.host = serve.Host(old.st, events='jsonl', read_stdin=False)
        self.host.agent_cfg = copy.deepcopy(old.agent_cfg)
        self.follow(self.host, 920)
        self.book = self.host.dispatch_registrations
        self.book.restore()

    def restart_serve(self):
        self.stop_serve()
        self.start_serve()

    def admitted_once(self):
        self.assertTrue(self.checkpoint()['ok'])
        self.assertEqual({'ok': True}, self.control('ready', 902, key=self.key))
        self.refused()
        self.assertFalse(self.orders.exists())

    def refused(self, key=None):
        self.assertFalse(self.control('wait', 902, key=key or self.key, poll=True)['ok'])
        self.assertFalse(self.control('ready', 902, key=key or self.key)['ok'])

    # ------------------------------------------------------------ the control: nothing changed, so it starts, once
    async def test_agent_restart_starts_it_once(self):
        self.queue()
        self.restart_agent()
        self.admitted_once()
        self.restart_agent()
        self.refused()

    async def test_serve_restart_starts_it_once(self):
        self.queue()
        self.restart_serve()
        self.admitted_once()
        self.restart_serve()
        self.refused()

    async def test_a_copied_record_cannot_start_it_again(self):
        """Also with the old record put back: the wrapper that started is not the wrapper that waits."""
        self.queue()
        self.stop_serve()
        kept = self.orders.read_bytes()
        self.start_serve()
        self.admitted_once()
        self.stop_serve()
        self.orders.write_bytes(kept)
        del self.table[902]                      # that wrapper ended with its command
        self.start_serve()
        self.assertFalse(self.book.runs)
        self.spawn(902)
        self.refused()

    async def test_admission_that_cannot_be_recorded_is_refused(self):
        self.queue()
        with mock.patch.object(type(self.orders), 'unlink', side_effect=PermissionError):
            self.assertFalse(self.control('ready', 902, key=self.key)['ok'])
        self.refused()

    # ------------------------------------------------------------ command, folder, arguments
    def unclaimed(self):
        """The same owner order once more, registered but not yet claimed by its wrapper."""
        row, token = self.run.ticket, secrets.token_hex(32)
        ticket = registration.Ticket(dict(row.contract), row.chain, row.grant, False, row.unit, 0, row.issue_tick)
        ticket.original, ticket.order = row.original, copy.copy(row.order)
        ticket.order.ticket = ticket
        self.book.tickets[registration._digest(token)] = ticket
        self.spawn(903)
        return {'ticket': token}

    async def test_unclaimed_ticket_unchanged(self):
        """The control of `changed`: with its own command, folder and arguments a stored ticket is claimed, once."""
        self.queue()
        ticket = self.unclaimed()
        self.restart_serve()
        key = self.claim(ticket, 903)['key']
        self.assertFalse(self.claim(ticket, 903)['ok'])
        self.assertTrue(self.control('ready', 903, key=key)['ok'])
        self.assertFalse(self.control('ready', 903, key=key)['ok'])
        self.assertNotIn(ticket['ticket'].encode(), self.orders.read_bytes())

    async def changed(self, **contract):
        """At the claim of a stored ticket, and in the stored record itself."""
        self.queue()
        ticket = self.unclaimed()
        self.restart_serve()
        self.assertFalse(self.claim(ticket, 903, dict(self.contract, **contract))['ok'])
        self.assertFalse(self.claim(ticket, 903)['ok'], 'a refused ticket is spent')
        self.stop_serve()
        data = json.loads(self.orders.read_text())
        data['runs'][self.key]['contract'].update(contract)
        self.orders.write_text(json.dumps(data))
        self.start_serve()
        self.refused()

    async def test_changed_command(self):
        await self.changed(argv='1' * 64)

    async def test_changed_folder(self):
        await self.changed(cwd='/')

    async def test_changed_label(self):
        await self.changed(label='another job')

    async def test_changed_predecessor(self):
        await self.changed(after=['another.service'])

    async def test_changed_ok_exit(self):
        await self.changed(ok_exit=3)

    async def test_changed_unit(self):
        self.queue()
        self.restart_serve()
        self.book.runs[self.key].ticket.unit = 'another.service'
        self.refused()

    # ------------------------------------------------------------ unregistered, cancelled, withdrawn
    async def test_unregistered(self):
        self.queue()
        self.restart_serve()
        self.refused('run:' + '0' * 12)
        self.spawn(903)
        self.assertFalse(self.claim({'ticket': '0' * 64}, 903)['ok'])
        self.assertFalse(self.control('ready', 903, key=self.key)['ok'], 'another process holds that order')
        self.table[902] = *self.table[902][:2], '1', time.time()         # the same number, another process
        self.refused()

    def ended(self):
        """Ended for the replaced Agent and for the next serve, and nothing of it is left to read."""
        self.restart_agent()
        self.refused()
        self.restart_serve()
        self.refused()
        self.assertFalse(self.orders.exists())

    async def test_cancelled_with_busy_stop(self):
        self.queue()
        self.assertTrue(busy_native.stop(self.host, {'key': self.key}, 1, os.getuid())['ok'])
        self.ended()

    async def test_stopped_by_the_owner(self):
        self.queue()
        with mock.patch.object(type(self.agent), 'interrupt', mock.AsyncMock(return_value=True), create=True):
            await self.agent.halt()
        self.ended()

    async def test_owner_message_cancelled(self):
        self.queue()
        self.owner.state = 'cancelled'
        self.restart_serve()                     # only the old serve's memory knew it
        self.refused()

    async def test_device_revoked(self):
        self.queue()
        self.host._revoked_authority(self.remote.device)
        self.ended()

    async def test_device_revoked_while_serve_is_away(self):
        self.queue()
        self.stop_serve()
        self.assertTrue(self.host.st.remove_device(self.remote.device))
        self.start_serve()
        self.refused()

    async def test_device_paired_again_with_another_key(self):
        self.queue()
        self.restart_serve()
        with mock.patch.object(self.host.st, 'sign_key', return_value=b'k' * 32):
            self.refused()

    async def test_untrusted_input_before_the_queue(self):
        """An order that has not entered its queue yet keeps vr-dispatch-after-ticket-1220's rule."""
        self.queue()
        ticket = self.unclaimed()
        continuation.accepted(self.agent, Send('say', 'fixture', 2, source={'kind': 'system', 'role': 'owner'}))
        self.restart_serve()
        self.assertFalse(self.claim(ticket, 903)['ok'])
        self.admitted_once()                     # the one already queued is untouched

    # ------------------------------------------------------------ another seat, a friend
    async def test_another_seat(self):
        self.queue()
        self.restart_serve()
        link = {'api': 'https://dash.example', 'host_id': 'h', 'tenant': {'slug': 'other'}, 'linked_at': 1}
        with mock.patch.object(cloud, 'read_cloud', return_value=link):
            self.refused()

    async def test_another_login_folder_or_computer(self):
        self.queue()
        self.restart_serve()
        order = self.book.runs[self.key].ticket.order
        for target, name, value in (
                (queued_authority.accounts, 'load', {'harness': {'claude': {'active': 'other', 'switched': 9}}}),
                (self.host.st.__class__, 'signing_pub', b'k' * 32)):
            with self.subTest(name):
                self.assertTrue(order.live(self.host, True))
                with mock.patch.object(target, name, return_value=value):
                    self.assertFalse(order.live(self.host, True))
        self.host.agent_cfg['dir'] = '/'
        self.refused()

    async def test_only_the_owners_own_direct_order_is_kept(self):
        self.queue()
        ticket = self.run.ticket
        self.assertIsNotNone(queued_authority.Order.capture(self.host, ticket))
        source = ticket.original.source
        for other in ({'kind': 'friend_task', 'role': 'group'}, {'kind': 'friend', 'role': 'group'},
                      {'kind': 'same_owner', 'role': 'owner'}, {'kind': 'wechat_task', 'role': 'owner'},
                      {'kind': 'hook', 'role': 'owner'}, {'kind': 'system', 'role': 'owner'},
                      {'kind': 'peer', 'role': 'owner'}, {'kind': 'phone', 'role': 'group'}, {'kind': 'telegram', 'role': 'guest'}):
            with self.subTest(other):
                ticket.original.source = other
                self.assertIsNone(queued_authority.Order.capture(self.host, ticket))
        ticket.original.source = source
        ticket.order = None                      # so registered: it ends with the process, as before
        self.assertTrue(self.checkpoint()['ok'])
        self.ended()

    async def test_a_friend_cannot_register(self):
        self.queue()
        self.restart_agent()
        self.agent.cur_send = send = Send('say', 'friend', 9, text='run it', source={'kind': 'friend_task', 'role': 'group'})
        self.host.agent_turn_start(send.text, send)
        self.table[911] = 910, 910, '911', self.wall.return_value
        self.assertFalse(self.register(911)['ok'])

    # ------------------------------------------------------------ emergency stop, another boot, limits
    async def test_estop_is_not_undone_by_resuming(self):
        self.queue()
        await self.host.do_estop('fixture', 'fixture')
        self.refused()
        await self.host.do_resume('fixture', 'fixture')
        self.ended()

    async def test_estop_while_serve_is_away(self):
        self.queue()
        self.stop_serve()
        controls.set_estop(self.host.st, True, 'fixture')
        self.start_serve()
        self.refused()
        await self.host.do_resume('fixture', 'fixture')
        self.refused()
        self.assertFalse(self.orders.exists())

    async def test_estop_set_and_lifted_while_serve_is_away(self):
        self.queue()
        self.stop_serve()
        controls.set_estop(self.host.st, True, 'fixture')
        controls.set_estop(self.host.st, False, 'fixture')
        self.start_serve()
        self.refused()

    async def test_another_boot(self):
        self.queue()
        self.stop_serve()
        data = json.loads(self.orders.read_text())
        data['runs'][self.key]['pins']['boot'] = 'another'
        self.orders.write_text(json.dumps(data))
        self.start_serve()
        self.assertFalse(self.book.runs)
        self.refused()

    async def test_broken_record(self):
        self.queue()
        for text in ('', '[]', '{"tickets": {}}', '{"tickets": {}, "runs": {"x": {}}}'):
            with self.subTest(text):
                self.stop_serve()
                self.orders.write_text(text)
                self.start_serve()
                self.refused()
                self.assertFalse(self.orders.exists())

    async def test_queue_limit(self):
        self.queue()
        self.restart_serve()
        self.wall.return_value = self.run.wall
        self.assertEqual(self.poll()['error'], 'queue_timeout')
        self.refused()


for _name in dir(binding.Binding):
    if _name.startswith('test_'):
        setattr(Refusals, _name, None)           # they run in their own module


class Wrapper(unittest.TestCase):
    """`agentj busy run` while serve is away. Only an absent serve is asked again; a refusal is final."""
    def ask(self, *answers, stop=None, **kw):
        stop = stop or threading.Event()
        with tempfile.NamedTemporaryFile() as item, mock.patch.object(registration, 'AWAY_POLL', 0), \
                mock.patch.object(registration, '_ctl', side_effect=answers) as self.ctl:
            return registration.check_queue('root', 'run:1', stop=stop, path=Path(item.name), **kw)

    def test_asks_again_until_serve_answers(self):
        for away in ({'error': 'not_running'}, {'error': 'host_starting'}, {'error': 'host_stopping'}, {}):
            with self.subTest(away):
                self.assertEqual(self.ask(away, away, {'ok': True}), {'ok': True})
                self.assertEqual(self.ctl.call_count, 3)

    def test_refusal_is_final(self):
        for poll in (None, True):
            with self.assertRaisesRegex(registration.QueueError, 'dispatch_ticket'):
                self.ask({'error': 'not_running'}, {'ok': False, 'error': 'dispatch_ticket'}, {'ok': True}, poll=poll)
            self.assertEqual(self.ctl.call_count, 2)

    def test_stopped_while_serve_is_away(self):
        stop = threading.Event()
        stop.set()
        self.assertEqual(self.ask({'error': 'not_running'}, {'ok': True}, stop=stop), {})
        self.assertEqual(self.ctl.call_count, 1)
