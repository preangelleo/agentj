"""Real Linux adapter, console, control socket, sealed execution. No user bus or live sessions."""
import _hermetic  # noqa: F401,I001

import asyncio
import json
import os
import socket
import struct
import sys
from unittest import mock

import test_0313_dispatch_repair_order as fixture
from test_0321_exec import TASK, REVIEW, digest
from agentj import busy_launch, queued_exec, shared, peer_origin, queued_transport


SESSION = 'isolated-queue'
ADAPTER = """
import json, os, sys, subprocess
from agentj.queued_transport import Receiver
host, birth, fd, session, journal, mode = sys.argv[1:]
adapter = Receiver(session, int(host), birth)
print('listening', flush=True)
print(subprocess.call(json.loads(input()), pass_fds=(int(fd),)), flush=True)

def commit(line):
    with open(journal, 'ab') as out:
        offset = out.tell()
        out.write(line)
    return offset + int(mode == 'offset')

adapter.receive(commit)
print('committed', flush=True)
input()
"""


class Transport(fixture.DispatchFixture):
    async def journey(self, mode='ok'):
        self.end_turn()
        review, endpoint = socket.socketpair()
        self.addCleanup(review.close)
        self.addCleanup(endpoint.close)
        fd = endpoint.fileno()
        review.setblocking(False)
        journal = self.work / 'journal'
        journal.touch()
        # Drive one capacity wait locally. The normal control and execution protocol is unchanged.
        self.console.write_text(self.console.read_text().replace('main()\n', '''
import pathlib, time
real_wait = busy.wait_capacity
def capacity_wait(stop, path, on_wait=None):
    on_wait()
    for _ in range(500):
        if pathlib.Path("release").exists():
            return real_wait(stop, path, on_wait=on_wait)
        time.sleep(.02)
    return False
busy.wait_capacity = capacity_wait
main()
'''))
        host_pid, birth = queued_exec.identity()
        adapter = await asyncio.create_subprocess_exec(
            sys.executable, '-B', '-c', ADAPTER, str(host_pid), birth, str(fd), SESSION, str(journal), mode,
            cwd=self.work, env=self.env, pass_fds=(fd,), start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.stop_process, adapter)
        self.assertEqual(await asyncio.wait_for(adapter.stdout.readline(), 10), b'listening\n')
        pid = adapter.pid
        agent = shared.SharedClaudeAgent(self.host, {'kind': 'claude', 'dir': str(self.work)})
        self.host.agent = self.agent = agent
        self.host.peer_launch = peer_origin.Launches()
        agent.session = {'sessionId': SESSION, 'pid': pid, 'procStart': busy_launch.procs()[pid][2],
                         'pidDomain': 'linux:pid:' + peer_origin._ns()}
        self.enterContext(mock.patch.object(shared, 'claude_sessions', return_value=[agent.session]))
        agent.transcript, agent.cur_send = journal, self.owner
        self.host.busy.trusted = lambda: True
        self.host.agent_turn_start(self.owner.text, self.owner)
        await asyncio.sleep(.05)
        flags = ['--review-fd', str(fd), '--sealed-task', digest(TASK), '--sealed-review', digest(REVIEW)]
        cmd = ['/usr/bin/sha256sum']
        adapter.stdin.write((json.dumps(self.reg_argv('queue', cmd, *flags)) + '\n').encode())
        await adapter.stdin.drain()
        self.assertEqual(await asyncio.wait_for(adapter.stdout.readline(), 15), b'0\n')
        self.idle()
        self.host.agent_turn_end()
        proc = await asyncio.create_subprocess_exec(
            str(self.console), 'busy', 'run', '--label', 'queue', '--dispatch-token-file', str(self.private/'queue'),
            *flags, '--', *cmd, cwd=self.work, env=self.env, pass_fds=(fd,), start_new_session=True,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.stop_process, proc)
        endpoint.close()
        self.assertEqual(await asyncio.wait_for(adapter.stdout.readline(), 15), b'committed\n')
        book = self.host.dispatch_registrations
        run, = book.runs.values()
        record, = self.host.queued_notice_receipts.values()
        self.assertEqual((record.producer[0], record.sender[0], record.receiver[0]), (proc.pid, os.getpid(), pid))
        frame = journal.read_bytes()
        self.assertEqual(json.loads(frame)['message']['content'], queued_transport.TEXT)
        self.assertNotIn(TASK, frame)
        if mode == 'rewrite':
            journal.write_bytes(frame.replace(b'waiting', b'running'))
        agent.read_transcript()
        self.assertFalse(run.ticket.grant.live())
        self.assertFalse(self.host.queued_notice_receipts)
        self.assertFalse(self.host.queued_notice_acks)
        self.assertTrue(agent.peer_low)
        self.assertEqual(run.detached, mode not in ('offset', 'rewrite'))
        if mode in ('replay', 'unread', 'malformed'):
            with journal.open('ab') as out:
                out.write(b'{"type":\n' if mode == 'malformed' else frame)
            if mode != 'unread':
                agent.read_transcript()
        log = self.enterContext(mock.patch.object(self.host.st, 'log', wraps=self.host.st.log))
        with mock.patch.object(queued_exec, '_scoped', return_value=True):
            (self.work / 'release').touch()
            loop = asyncio.get_running_loop()
            self.assertEqual(await asyncio.wait_for(loop.sock_recv(review, 32), 10), b'READY\n')
            await loop.sock_sendall(review, b'1' + struct.pack('!II', len(TASK), len(REVIEW)) + TASK + REVIEW)
            review.shutdown(socket.SHUT_WR)
            out, err = await asyncio.wait_for(proc.communicate(), 25)
        self.assertEqual(proc.returncode, int(mode != 'ok'), [c for c in log.call_args_list if c.args[0].startswith("busy_dispatch")])
        self.assertEqual(digest(TASK).encode() in out, mode == 'ok')
        self.assertFalse(book.runs)
        self.assertFalse(self.host.busy.drain_finished())

    async def test_kernel_ack_then_one_exec(self):
        await self.journey()

    async def test_actual_receiver_reports_wrong_offset(self):
        await self.journey('offset')

    async def test_replay_after_kernel_ack(self):
        await self.journey('replay')

    async def test_consumed_bad_record_blocks_release(self):
        await self.journey('malformed')

    async def test_unread_input_blocks_release(self):
        await self.journey('unread')

    async def test_edited_after_kernel_ack(self):
        await self.journey('rewrite')
