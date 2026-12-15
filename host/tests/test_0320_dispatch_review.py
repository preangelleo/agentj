"""The reviewer is out of band. Command identity must survive the pre-launch barrier."""
import _hermetic
import asyncio
import os
import shlex
import socket
import unittest
from agentj import busy_registration as br, peer_origin
import test_0313_dispatch_repair_order as fixtures


class Review(unittest.TestCase):
    def test_socket_only(self):
        with open(os.devnull, 'wb') as f, self.assertRaises(br.QueueError):
            br.review(f.fileno())

    def test_dispatch_queue_preserves_harness_pin(self):
        cmd = ['opencode', 'run', 'sample']
        self.assertEqual(peer_origin.pin_name(cmd), 'opencode')
        self.assertIsNone(peer_origin.pin_name(['bash','-c','exec "$@"','_',*cmd]))


class Barrier(fixtures.DispatchFixture):
    async def launch(self, acknowledge):
        parent, child = socket.socketpair()
        with parent, child:
            parent.setblocking(False)
            flags = ['--review-fd', str(child.fileno())]
            cmd = ['/usr/bin/touch', 'ran']
            reg = shlex.join(self.reg_argv('job',cmd,*flags))
            self.harness.stdin.write((reg+'; echo $?\n').encode())
            await self.harness.stdin.drain()
            self.assertEqual(int(await asyncio.wait_for(self.harness.stdout.readline(),12)), 0)
            self.end_turn()
            proc = await asyncio.create_subprocess_exec(str(self.console), 'busy','run','--label','job',
                '--dispatch-token-file', str(self.private/'job'), *flags, '--', *cmd,
                cwd=self.work, env=self.env, pass_fds=(child.fileno(),), start_new_session=True,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            self.addAsyncCleanup(self.stop_process,proc)
            child.close()
            loop = asyncio.get_running_loop()
            self.assertEqual(await asyncio.wait_for(loop.sock_recv(parent,64),12), b'READY\n')
            self.assertFalse((self.work/'ran').exists())
            self.assertFalse((self.private/'job').exists())
            await loop.sock_sendall(parent, acknowledge)
            await asyncio.wait_for(proc.communicate(),20)
            ran = acknowledge == b'1'
            self.assertEqual(await loop.sock_recv(parent,64), b'STARTED\n' if ran else b'')
            self.assertEqual(proc.returncode, 0 if ran else 1)
            self.assertEqual((self.work/'ran').exists(), ran)
            if not ran:
                self.host.busy.refresh_outside(units=False)
                self.assertRegex(self.notification().text, '快照|[Rr]eview')

    async def test_original_argv_starts_only_after_snapshot(self):
        await self.launch(b'1')

    async def test_snapshot_failure_notifies_and_blocks(self):
        await self.launch(b'0')
