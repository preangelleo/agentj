"""0311 (st_JP9V, co-22aee8): after Codex -> Claude Code, `agentj support feedback|ask` said NOT SENT (peer_unverified).

Mechanism (reproduced with the real Host, relay, paired Chromium and Claude 2.1.323): Agent J's own (independent) Claude
cannot count its in-process leftovers (`approval_material._harness_leftovers`: no `busy_scope`, no Stop inventory), so
one non-owner turn (webhook, automation post, friend, scheduled data ...) on the running Claude process taints that
process generation for its whole life: every later owner turn's caller proof ends in `background_nonowner_overlap`.
Codex / OpenCode count their leftovers and shared Claude reconciles from Claude Code's own Stop inventory, so the owner
only met it after switching to independent Claude. The switch itself (hello / handoff system turns) opens no span.

Fix (agent.ClaudeAgent._clean_generation): at the OWNER's turn start, when the generation lived through a closed
non-owner span and nothing the Host counts is running in it, end the process; the turn resumes the same conversation in
a new process born after the span. The proofs themselves are unchanged and still refuse everything they refused.

Real processes: the anchor is a real asyncio child (as `ClaudeAgent.proc` is serve's), commands are its children; the
agent is the real ClaudeAgent class; the turn bookkeeping is the real application_ingress / approval_material code.
"""
import _hermetic  # noqa: F401
import asyncio
import os
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agentj import application_ingress, approval_material, busy_launch, host_diagnostics, privacy_host, provenance
from agentj.agent import ClaudeAgent

RENEW = '_renew_own_claude'   # set by host_diagnostics.feedback_refusal, consumed by ClaudeAgent._clean_generation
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


def alive(pid):
    try:
        with open(f'/proc/{pid}/stat', 'rb') as fh:
            return fh.read().decode().rsplit(')', 1)[1].split()[0] not in ('Z', 'X')
    except OSError:
        return False


@unittest.skipUnless(LINUX, 'real /proc processes')
class OwnClaudeAfterGuestTurn(unittest.IsolatedAsyncioTestCase):
    darwin = False

    async def asyncSetUp(self):
        self.anchors, self.pids, self.turn_id = [], [], 40
        self.agent = object.__new__(ClaudeAgent)          # the real class: no `session` dict, a Host-owned process
        self.agent.cfg = {'session_mode': 'independent', 'fence': True, 'dir': os.getcwd()}
        self.agent.ended, self.agent.halting, self.agent.cur_send, self.agent.kind = set(), False, None, 'claude'
        self.host = NS(agent=self.agent, hist=NS(epoch=7), desktop_turn=None, st=NS(log=mock.Mock()),
                       stopped=lambda: False, agent_notice=mock.Mock(), peer_launch=None, turn_shown='kept',
                       busy=NS(mem={}, context={}))
        self.agent.host = self.host
        await self.spawn_anchor()
        if self.darwin:
            for target, value in ((process_evidence, 'darwin_row'),):
                p = mock.patch.object(target, value, side_effect=darwin_rows)
                p.start()
                self.addCleanup(p.stop)

    async def asyncTearDown(self):
        for p in self.anchors:
            if p.returncode is None:
                with __import__('contextlib').suppress(ProcessLookupError):
                    os.killpg(p.pid, 9)
                await p.wait()
        for pid in self.pids:
            with __import__('contextlib').suppress(ProcessLookupError, PermissionError):
                os.kill(pid, 9)

    def platform(self):
        return mock.patch.object(sys, 'platform', 'darwin') if self.darwin else __import__('contextlib').nullcontext()

    async def spawn_anchor(self):
        """What ClaudeAgent._spawn does for the next turn: a new process (serve's own child, its own session)."""
        p = await asyncio.create_subprocess_exec(sys.executable, '-c', ANCHOR, stdin=asyncio.subprocess.PIPE,
                                                 stdout=asyncio.subprocess.PIPE, start_new_session=True)
        self.anchors.append(p)
        self.agent.proc = p
        row = busy_launch.procs().get(p.pid)
        self.host.busy.context['own'] = {'pid': p.pid, 'proc_start': row[2] if row else None}   # busy.set_context('own')
        await asyncio.sleep(2.0 / _TICK + .02)
        return p

    async def command(self, anchor=None):
        anchor = anchor or self.agent.proc
        anchor.stdin.write(b'go\n')
        await anchor.stdin.drain()
        pid = int(await anchor.stdout.readline())
        self.pids.append(pid)
        for _ in range(100):
            if busy_launch.procs().get(pid):
                break
            await asyncio.sleep(.01)
        return pid

    async def turn(self, source, cls=None):
        """agent.py queue loop: cur_send, serve.agent_turn_start (span bookkeeping + R-0052 stamp), _identity_refresh,
        then the turn itself spawns the process when the previous one was ended."""
        self.turn_id += 1
        origin = {'session': '7', 'message_id': self.turn_id, 'root_message_id': self.turn_id,
                  'verified': provenance.is_owner(source), 'suspicious': not provenance.is_owner(source),
                  'channel': 'phone' if source == provenance.phone() else 'automation', 'text': 'x', 'chain': [],
                  'host_received_monotonic': str(time.monotonic())}
        send = cls if cls is not None else NS(created=time.monotonic(), approval_origin=origin, source=source,
                                               turn=self.turn_id, state='delivered', device='d1')
        if cls is not None:
            send.created, send.approval_origin, send.state = time.monotonic(), origin, 'delivered'
        self.agent.cur_send = send
        with self.platform():
            application_ingress.note_turn(self.host, send)
            approval_material.turn_start(self.host, send)
        await asyncio.sleep(2.0 / _TICK + .02)
        with self.platform():
            await self.agent._identity_refresh()
        if self.agent.proc is None:
            await self.spawn_anchor()
        return send

    def end_turn(self):
        with self.platform():
            application_ingress.close_span(self.host)       # serve.agent_turn_end
        self.agent.cur_send = None

    def prove(self, peer):
        with self.platform():
            return approval_material.probe_secret_source(approval_material.verified_caller_origin, self.host, peer)

    def refusal(self, peer):
        with self.platform():
            return privacy_host._refusal(self.host, privacy_host._origin(self.host, peer))

    async def renewal_asked(self):
        host_diagnostics.feedback_refusal(self.host, 'peer_unverified')

    async def guest_turn(self):
        await self.turn(provenance.automation('qa-webhook'))
        guest_child = await self.command()
        self.assertIsNotNone(self.refusal(guest_child))          # the guest turn never proves the owner
        self.end_turn()
        return guest_child

    # -- the customer's path -------------------------------------------------------------------------------------
    async def test_owner_turn_after_guest_turn_proves(self):
        await self.turn(provenance.phone())
        origin, code = self.prove(await self.command())
        self.assertEqual(code, 'proved')
        self.assertEqual(origin['channel'], 'phone')
        self.end_turn()
        old = self.agent.proc
        guest_child = await self.guest_turn()
        await self.turn(provenance.phone())                      # the owner asks: "submit this feedback"
        self.assertIs(self.agent.proc, old)                       # security r2 F1: no renewal before a refusal
        refused = await self.command()
        self.assertEqual(self.refusal(refused), 'peer_unverified')
        self.assertIn('NOT SENT', host_diagnostics.feedback_refusal(self.host, 'peer_unverified')['output'])
        self.host.agent_notice.assert_not_called()
        self.end_turn()
        await self.turn(provenance.phone())                      # "send it again" — the printed guidance
        peer = await self.command()
        origin, code = self.prove(peer)
        self.assertEqual(code, 'proved', 'own Claude stayed tainted by the earlier non-owner turn')
        self.assertIsNone(self.refusal(peer))
        self.assertIsNot(self.agent.proc, old)
        self.assertFalse(alive(old.pid))                          # the old generation (and its guest work) ended
        self.assertFalse(alive(guest_child))
        self.host.st.log.assert_any_call('agent_restart', agent='claude', reason='nonowner_generation')
        self.host.agent_notice.assert_called_once()                # r1 F6: the owner sees the renewal
        self.assertEqual(self.host.agent_notice.call_args.kwargs, {'login': {}})   # r2 F2: no pending login consumed
        self.assertEqual(self.host.turn_shown, 'kept')             # r2 F2: the empty-turn fallback still applies
        self.assertNotIn(RENEW, self.host.__dict__)

    async def test_switch_hello_turn_is_not_a_guest_turn(self):
        hello = await self.turn(provenance.system(), cls=HelloSend('hello'))
        self.assertIsNotNone(hello)
        self.end_turn()
        first = self.agent.proc
        await self.turn(provenance.phone())
        self.assertEqual(self.prove(await self.command())[1], 'proved')
        self.assertIs(self.agent.proc, first)                    # no span: the hello-started process is kept

    # -- never wider ----------------------------------------------------------------------------------------------
    async def test_clean_generation_is_kept(self):
        await self.turn(provenance.phone())
        self.end_turn()
        first = self.agent.proc
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        self.assertEqual(self.prove(await self.command())[1], 'proved')

    async def test_guest_turn_after_guest_turn_does_not_restart(self):
        await self.guest_turn()
        await self.renewal_asked()
        first = self.agent.proc
        await self.turn(provenance.automation('qa-webhook'))
        self.assertIs(self.agent.proc, first)
        self.assertIsNotNone(self.refusal(await self.command()))
        self.host.agent_notice.assert_not_called()

    async def test_counted_inprocess_work_keeps_the_taint(self):
        await self.guest_turn()
        await self.renewal_asked()
        first = self.agent.proc
        self.host.busy.mem['own:task:b1'] = {'session': 'own', 'bg_task': True}     # live background task
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        peer = await self.command()
        self.assertEqual(self.prove(peer)[1], 'background_nonowner_overlap')
        self.assertEqual(self.refusal(peer), 'peer_unverified')
        self.host.agent_notice.assert_not_called()

    async def test_old_generation_child_cannot_borrow_the_owner_turn(self):
        await self.turn(provenance.phone())
        self.end_turn()
        old = self.agent.proc
        await self.guest_turn()
        await self.renewal_asked()
        await self.turn(provenance.phone())
        self.assertIsNot(self.agent.proc, old)
        stray = await self.spawn_stray(old)
        self.assertNotEqual(self.prove(stray)[1], 'proved')
        self.assertEqual(self.refusal(stray), 'peer_unverified')

    async def spawn_stray(self, old):
        """A same-uid process born now outside the new generation (the old one is gone)."""
        p = await asyncio.create_subprocess_exec('sleep', '30', start_new_session=True)
        self.anchors.append(p)
        return p.pid

    async def test_shared_mode_is_never_restarted(self):
        self.agent.cfg['session_mode'] = 'shared'
        await self.guest_turn()
        await self.renewal_asked()
        first = self.agent.proc
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        self.host.agent_notice.assert_not_called()

    async def test_open_span_does_not_restart(self):
        await self.turn(provenance.phone())
        self.end_turn()
        first = self.agent.proc
        with self.platform():
            application_ingress.open_span(self.host)           # a guest turn still running (merged / native)
        await self.renewal_asked()
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        self.host.agent_notice.assert_not_called()

    async def test_stale_or_consumed_request_never_renews_later(self):
        # security r3 F1: a refusal is bound to the generation it hit and one owner turn consumes it
        await self.turn(provenance.phone())
        await self.renewal_asked()                               # refused while nothing was tainted
        self.end_turn()
        first = self.agent.proc
        await self.turn(provenance.phone())                      # consumes the request (no span → kept)
        self.end_turn()
        self.assertNotIn(RENEW, self.host.__dict__)
        await self.guest_turn()
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        self.host.agent_notice.assert_not_called()
        self.end_turn()
        self.host.__dict__[RENEW] = object()                     # a request for another (older) generation
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        self.host.agent_notice.assert_not_called()

    def test_only_the_broker_peer_unverified_refusal_asks_for_renewal(self):
        # security r3 F2: only peer_unverified asks. 0311 always-send (ADR-0311b): support no longer refuses
        # peer_unverified, so elevate's host_diagnostics branch no longer calls feedback_refusal (renewal inert).
        from pathlib import Path
        import agentj.elevate as elevate
        self.assertNotIn('feedback_refusal(', Path(elevate.__file__).read_text())
        for why in ('source_denied', 'session_changed', 'stopped'):
            host_diagnostics.feedback_refusal(self.host, why)
            self.assertNotIn(RENEW, self.host.__dict__)
        host_diagnostics.feedback_refusal(self.host, 'peer_unverified')
        self.assertIs(self.host.__dict__[RENEW], self.agent.proc)

    async def test_guest_turn_without_a_refusal_never_renews(self):
        # security r2 F1: a webhook / friend turn alone must not end the owner's own Claude (and its background work)
        await self.turn(provenance.phone())
        self.end_turn()
        first = self.agent.proc
        await self.guest_turn()
        await self.turn(provenance.phone())
        self.assertIs(self.agent.proc, first)
        self.host.agent_notice.assert_not_called()


@unittest.skipUnless(LINUX, 'macOS branch exercised with /proc-backed rows')
class OwnClaudeAfterGuestTurnDarwin(OwnClaudeAfterGuestTurn):
    darwin = True


if __name__ == '__main__':
    unittest.main()
