"""0311 (st_JP9V, co-22aee8): the owner's request after an outsider's turn on Agent J's own (independent) Claude.

The old rule tainted the whole process generation after one non-owner turn (webhook, automation, friend ...), so every
later owner turn was refused until Claude was restarted. vr-cloud-owner-false-reject-1224 removed that rule together with
the restart that worked around it: only the turn that is running now is asked for, and the process is kept.

Real processes: the anchor is a real asyncio child (as `ClaudeAgent.proc` is serve's), commands are its children; the
agent is the real ClaudeAgent class; the caller proof is the real approval_material code.
"""
import _hermetic  # noqa: F401
import asyncio
import contextlib
import os
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agentj import approval_material, privacy_host, provenance
from agentj.agent import ClaudeAgent
from agentj.core import process_evidence
from agentj.switch_harness import HelloSend

LINUX = sys.platform.startswith('linux') and hasattr(time, 'CLOCK_BOOTTIME')
_TICK = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100
_BOOT = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME) if LINUX else 0.0
ANCHOR = ("import subprocess,sys\n"
          "for line in sys.stdin:\n"
          "    p=subprocess.Popen(['sleep','30']);print(p.pid,flush=True)\n")


def darwin_rows(pid):
    """/proc rendered the way process_evidence.darwin_row returns it (parent, wall start, token) — macOS twin."""
    try:
        with open(f'/proc/{pid}/stat', 'rb') as fh:
            s = fh.read().decode('utf-8', 'replace').rsplit(')', 1)[1].split()
        if os.stat(f'/proc/{pid}').st_uid != os.getuid() or s[0] in ('Z', 'X'):
            return None
        return int(s[1]), _BOOT + int(s[19]) / _TICK, 'start-' + s[19]
    except (OSError, ValueError, IndexError):
        return None


@unittest.skipUnless(LINUX, 'real /proc processes')
class OwnClaudeAfterGuestTurn(unittest.IsolatedAsyncioTestCase):
    darwin = False

    async def asyncSetUp(self):
        self.anchors, self.pids, self.turn_id = [], [], 40
        self.agent = object.__new__(ClaudeAgent)          # the real class: no `session` dict, a Host-owned process
        self.agent.cfg = {'session_mode': 'independent', 'fence': True, 'dir': os.getcwd()}
        self.agent.ended, self.agent.halting, self.agent.cur_send, self.agent.kind = set(), False, None, 'claude'
        self.host = NS(agent=self.agent, hist=NS(epoch=7), desktop_turn=None, st=NS(log=mock.Mock()),
                       stopped=lambda: False, agent_notice=mock.Mock(), peer_launch=None, busy=NS(mem={}, context={}))
        self.agent.host = self.host
        self.agent.proc = await self.spawn()
        if self.darwin:
            p = mock.patch.object(process_evidence, 'darwin_row', side_effect=darwin_rows)
            p.start()
            self.addCleanup(p.stop)

    async def asyncTearDown(self):
        for p in self.anchors:
            if p.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, 9)
                await p.wait()

    def platform(self):
        return mock.patch.object(sys, 'platform', 'darwin') if self.darwin else contextlib.nullcontext()

    async def spawn(self):
        p = await asyncio.create_subprocess_exec(sys.executable, '-c', ANCHOR, stdin=asyncio.subprocess.PIPE,
                                                 stdout=asyncio.subprocess.PIPE, start_new_session=True)
        self.anchors.append(p)
        return p

    async def command(self, anchor=None):
        anchor = anchor or self.agent.proc
        anchor.stdin.write(b'go\n')
        await anchor.stdin.drain()
        return int(await anchor.stdout.readline())

    async def turn(self, source, send=None):
        self.turn_id += 1
        owner = provenance.is_owner(source)
        origin = {'session': '7', 'message_id': self.turn_id, 'root_message_id': self.turn_id, 'verified': owner,
                  'suspicious': not owner, 'channel': 'phone' if owner else 'automation', 'text': 'x', 'chain': []}
        send = send or NS(source=source, turn=self.turn_id, device='d1')
        send.created, send.approval_origin, send.state = time.monotonic(), origin, 'delivered'
        self.agent.cur_send = send
        with self.platform():
            await self.agent._identity_refresh()

    def end_turn(self):
        self.agent.cur_send = None

    def origin(self, peer):
        with self.platform():
            return approval_material.verified_caller_origin(self.host, peer)

    def refusal(self, peer):
        with self.platform():
            return privacy_host._refusal(self.host, privacy_host._origin(self.host, peer))

    async def test_owner_turn_after_guest_turn_proves(self):
        first = self.agent.proc
        await self.turn(provenance.phone())
        self.assertEqual(self.origin(await self.command())['channel'], 'phone')
        self.end_turn()
        await self.turn(provenance.automation('qa-webhook'))
        self.assertIsNotNone(self.refusal(await self.command()))       # the guest turn never proves the owner
        self.end_turn()
        self.host.busy.mem['own:task:b1'] = {'session': 'own', 'bg_task': True}     # its background task is still there
        await self.turn(provenance.phone())
        peer = await self.command()
        self.assertEqual(self.origin(peer)['channel'], 'phone')
        self.assertIsNone(self.refusal(peer))
        self.assertIs(self.agent.proc, first)                          # the owner's own Claude is never restarted for it
        self.assertIsNone(first.returncode)
        self.host.agent_notice.assert_not_called()

    async def test_switch_hello_turn_is_not_a_guest_turn(self):
        await self.turn(provenance.system(), HelloSend('hello'))
        self.end_turn()
        first = self.agent.proc
        await self.turn(provenance.phone())
        self.assertIsNotNone(self.origin(await self.command()))
        self.assertIs(self.agent.proc, first)

    async def test_a_process_outside_the_agent_cannot_borrow_the_owner_turn(self):
        await self.turn(provenance.phone())
        stray = await self.spawn()                                     # same user, not below the Agent
        self.assertIsNone(self.origin(await self.command(stray)))
        self.assertEqual(self.refusal(stray.pid), 'peer_unverified')

    async def test_no_turn_and_guest_turn_after_guest_turn_stay_refused(self):
        self.assertIsNotNone(self.refusal(await self.command()))
        for _ in range(2):
            await self.turn(provenance.automation('qa-webhook'))
            self.assertIsNotNone(self.refusal(await self.command()))
            self.end_turn()


@unittest.skipUnless(LINUX, 'macOS branch exercised with /proc-backed rows')
class OwnClaudeAfterGuestTurnDarwin(OwnClaudeAfterGuestTurn):
    darwin = True


if __name__ == '__main__':
    unittest.main()
