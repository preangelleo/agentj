"""vr-dispatch-after-ticket-1220: an owner's queued dispatch (`dispatch-ceo --after`) starts when its predecessor ends.

12-20 01:07 a ticket claimed at once and then waited on its predecessor; 69 s later the main session's own
Monitor fired a task notification, the shared reader withdrew every continuation grant, and the next 30 s poll
was refused (`grant_inactive`). Other session input still ends the session's own continuation; only an owner or
safety withdrawal (estop, stop, unpair, session or harness change, busy stop) withdraws an order already queued.
"""
import _hermetic  # noqa: F401,I001

import asyncio
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import unittest
from unittest import mock

import test_0313_dispatch_binding as binding
import test_0313_dispatch_repair_order as inspector
import test_0321_queued_peer as a2
from agentj import busy_registration, continuation, provenance
from agentj.compose import Send


def monitor_event(task='bmf10fjch'):
    text = (f'<task-notification> <task-id>{task}</task-id> <summary>Monitor event: "dispatch reports"</summary>'
            ' </task-notification>')
    return {'type': 'user', 'sessionId': binding.prior.SESSION,
            'origin': {'kind': 'task-notification', 'producer': 'session-task'},
            'message': {'role': 'user', 'content': text}}


def ceo_message():
    msg = a2.QueuedPeer.peer()
    msg['origin']['from'] = 'uds:/run/user/1000/cc-socks/fixture.sock'
    msg['message']['content'] = 'Another Claude session sent a message: report written'
    return msg


def terminal_text():
    return {'type': 'user', 'sessionId': binding.prior.SESSION, 'promptId': 'typed',
            'message': {'role': 'user', 'content': 'check the release log'}}


class QueuedOrder(binding.Binding):
    """Real Host, Book and shared transcript reader; synthetic processes."""
    queue, poll, advance, checkpoint, reject = (a2.QueuedPeer.queue, a2.QueuedPeer.poll, a2.QueuedPeer.advance,
                                                a2.QueuedPeer.checkpoint, a2.QueuedPeer.reject)

    def arrive(self, msg):
        with self.agent.transcript.open('a') as out:
            print(json.dumps(msg), file=out)
        self.agent.read_transcript()

    def ended_continuation_only(self):
        # The session's own autonomy still ends; the queued order is not part of it.
        self.assertFalse(self.grant.live())
        self.assertIsNone(continuation.current(self.host))

    def admitted_once(self, minutes=61):
        self.advance(minutes * 60)
        self.assertTrue(self.control('ready', 902, key=self.key)['ok'])
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])
        # No authority comes back through the finished run: no host receipt, no repair parent.
        self.spawn(903, 902)
        self.assertFalse(self.register(903, repair=True)['ok'])
        self.assertFalse(self.control('finish', 902, key=self.key, code=0)['ok'])

    async def test_monitor_notification_while_queued_then_starts_after_61_minutes(self):
        self.queue()
        self.arrive(monitor_event())
        self.ended_continuation_only()
        self.assertTrue(self.checkpoint()['ok'])
        self.admitted_once()

    async def other_input(self, msg):
        self.queue()
        self.arrive(msg)
        self.ended_continuation_only()
        self.assertTrue(self.checkpoint()['ok'])
        self.admitted_once(5)

    async def test_ceo_peer_message_does_not_withdraw_the_order(self):
        await self.other_input(ceo_message())

    async def test_terminal_text_does_not_withdraw_the_order(self):
        await self.other_input(terminal_text())

    async def test_untrusted_system_send_does_not_withdraw_the_order(self):
        self.queue()
        continuation.accepted(self.agent, Send('say', 'fixture', 2, source={'kind': 'system', 'role': 'owner'}))
        self.ended_continuation_only()
        self.assertTrue(self.checkpoint()['ok'])
        self.admitted_once()

    async def withdrawn_after_input(self, end):
        self.queue()
        self.arrive(monitor_event())          # other input first, withdrawal second
        self.assertTrue(self.checkpoint()['ok'])
        await end()
        self.reject()

    async def test_estop_still_refuses(self):
        await self.withdrawn_after_input(lambda: self.host.do_estop('fixture', 'fixture'))

    async def test_owner_halt_still_refuses(self):
        async def halt():
            with mock.patch.object(type(self.agent), 'interrupt', mock.AsyncMock(return_value=True), create=True):
                await self.agent.halt()
        await self.withdrawn_after_input(halt)

    async def test_unpair_still_refuses(self):
        async def unpair():
            self.host._revoked_authority(self.remote.device)
        await self.withdrawn_after_input(unpair)

    async def test_busy_stop_still_refuses(self):
        async def cancel():
            self.book.cancel(self.key)
        await self.withdrawn_after_input(cancel)

    async def test_owner_turn_cancelled_still_refuses(self):
        async def cancelled():
            self.owner.state = 'cancelled'
        await self.withdrawn_after_input(cancelled)

    async def test_generic_withdrawal_still_refuses(self):
        async def withdraw():
            continuation.invalidate(self.agent)
        await self.withdrawn_after_input(withdraw)

    async def test_queue_limit_still_applies_after_other_input(self):
        self.queue()
        self.arrive(monitor_event())
        self.wall.return_value = self.run.wall
        self.assertEqual(self.poll()['error'], 'queue_timeout')
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    async def test_input_before_the_first_wait_still_refuses(self):
        # Only a run that has entered its queue is held; a claim racing other input keeps today's rule.
        ticket = self.register()
        self.assertTrue(ticket['ok'])
        self.spawn(902)
        key = self.claim(ticket)['key']
        self.end_turn()
        continuation.accepted(self.agent, Send('say', 'fixture', 2, source={'kind': 'system', 'role': 'owner'}))
        self.assertFalse(self.control('ready', 902, key=key)['ok'])


class Tickets(binding.Binding):
    async def test_immediate_dispatch_unchanged(self):
        ticket = self.register()
        self.spawn(902)
        run = self.claim(ticket)
        self.assertTrue(run['ok'])
        self.assertEqual({'ok': True}, self.control('ready', 902, key=run['key']))
        self.assertFalse(self.control('ready', 902, key=run['key'])['ok'])
        self.assertTrue(self.control('finish', 902, key=run['key'], code=0)['ok'])

    async def test_forged_reused_and_expired_tickets_still_refused(self):
        self.spawn(902)
        self.assertFalse(self.control('claim', 902, ticket='0' * 64, contract=self.contract)['ok'])
        ticket = self.register()
        self.assertTrue(self.claim(ticket)['ok'])
        self.assertFalse(self.claim(ticket)['ok'])
        stale = self.register()
        self.spawn(903)
        with mock.patch.multiple(time, time=mock.Mock(return_value=time.time() + continuation.TTL + 1),
                                 monotonic=mock.Mock(return_value=time.monotonic() + continuation.TTL + 1)):
            self.assertFalse(self.claim(stale, 903)['ok'])
        other = self.register()
        self.spawn(904)
        self.assertFalse(self.claim(other, 904, contract=dict(self.contract, argv='1' * 64))['ok'])


class RosterWithdrawal(unittest.TestCase):
    def test_roster_revoke_resolves_withdrawal_at_call_time(self):
        from agentj import claude_children
        roster = mock.Mock(agent=object(), grant=mock.Mock(return_value=None))
        with mock.patch.object(continuation, 'invalidate') as withdraw, \
                mock.patch.object(continuation, 'other_input') as other:
            claude_children.Roster.revoke(roster)
            withdraw.assert_called_once_with(roster.agent)
            claude_children.Roster.revoke(roster, continuation.other_input)
            other.assert_called_once_with(roster.agent)


class Predecessor(unittest.TestCase):
    def state(self, active, code=0):
        out = f'ActiveState={active}\nLoadState=loaded\n'
        return mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], code, out, ''))

    def test_failed_or_finished_predecessor_releases_the_queue(self):
        for active in ('inactive', 'failed'):
            with self.subTest(active), self.state(active):
                self.assertFalse(busy_registration.predecessor('vr-before'))
        stop = mock.Mock(is_set=mock.Mock(return_value=False))
        path = mock.Mock(exists=mock.Mock(return_value=True))
        with self.state('failed'):
            self.assertTrue(busy_registration.wait_after(['vr-before'], stop, path, mock.Mock()))

    def test_running_predecessor_keeps_waiting(self):
        with self.state('active'):
            self.assertTrue(busy_registration.predecessor('vr-before'))


@unittest.skipUnless(sys.platform.startswith('linux'), 'kernel binding uses Linux /proc')
class Wrapper(inspector.DispatchFixture):
    """Real `agentj busy run --after-unit` wrapper process against a real Host control socket."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Predecessor state comes from a file here; REAL_UNIT (repro script) asks the real user manager instead.
        real = os.environ.get('VR_AFTER_REAL_UNIT')
        probe = ('import subprocess as _s\n'
                 f'_bus = {json.dumps({k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ})}\n'
                 'def _pred(unit):\n'
                 '    r = _s.run(["systemctl", "--user", "show", "-p", "ActiveState", "--value", unit],\n'
                 '               capture_output=True, text=True, timeout=10, env=dict(PATH="/usr/bin", **_bus))\n'
                 '    return r.stdout.strip() not in ("inactive", "failed")\n'
                 if real else
                 'def _pred(unit):\n    return Path("predecessor.running").exists()\n')
        self.console.write_text(
            f'#!{self.console.with_name("python")}\nfrom pathlib import Path\nfrom agentj import busy, busy_registration\n'
            'from agentj.cli import main\n'
            'busy.capacity = lambda **kwargs: {"can_start": 2}\n'
            + probe +
            'busy_registration.predecessor = _pred\n'
            'busy_registration.wait_after.__defaults__ = (1,)\n'
            'main()\n')

    async def run_queued(self, predecessor, command, timeout):
        process = await asyncio.create_subprocess_exec(
            str(self.console), 'busy', 'run', '--label', 'queued', '--after-unit', predecessor,
            '--dispatch-token-file', str(self.private / 'queued'), '--', *command, cwd=self.work, env=self.env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
        self.addAsyncCleanup(self.stop_process, process)
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        self.assertEqual(process.returncode, 0, (stdout, stderr))

    async def test_queued_echo_starts_after_predecessor_despite_other_input(self):
        real = os.environ.get('VR_AFTER_REAL_UNIT')
        predecessor = real or 'vr-before-fixture'
        marker = self.work / 'predecessor.running'
        if not real:
            marker.touch()
        cmd = ['/bin/sh', '-c', 'date +%s.%N > started; echo queued-echo > echo.out']
        line = shlex.join(self.reg_argv('queued', cmd, '--after-unit', predecessor)) + '; printf "%d\\n" "$?"\n'
        self.harness.stdin.write(line.encode())
        await self.harness.stdin.drain()
        self.assertEqual(0, int(await asyncio.wait_for(self.harness.stdout.readline(), 10)))
        self.end_turn()
        job = asyncio.ensure_future(self.run_queued(predecessor, cmd, float(os.environ.get('VR_AFTER_WAIT', 60))))
        await asyncio.sleep(3)
        # The main session's own Monitor / a CEO message arrives while the order waits.
        continuation.accepted(self.agent, Send('say', 'fixture', 9, source={'kind': 'system', 'role': 'owner'}))
        self.assertIsNone(continuation.current(self.host))
        await asyncio.sleep(2)
        self.assertFalse((self.work / 'started').exists(), 'started before its predecessor ended')
        ended = time.time()
        if not real:
            marker.unlink()
        await job
        started = float((self.work / 'started').read_text())
        if real:   # the real `sleep 60` unit writes its own end time as its last step
            ended = float(Path(os.environ['VR_AFTER_PRED_END']).read_text())
        self.assertGreaterEqual(started, ended)
        self.assertEqual('queued-echo\n', (self.work / 'echo.out').read_text())
        if real:
            Path(os.environ['VR_AFTER_EVIDENCE']).write_text(json.dumps(
                {'predecessor': predecessor, 'predecessor_ended': ended, 'queued_started': started,
                 'echo': (self.work / 'echo.out').read_text().strip()}))


if __name__ == '__main__':
    unittest.main()
