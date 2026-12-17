"""vr-support-jinghai-1216 ② (st__GxTRaYoa, co-22aee8, 0.31.20 macOS, independent Claude Code): installing a plaza
package kept failing with 「没有安装：认不出是主人会话……重说一次」 and saying it again never helped.

Mechanism: Agent J's own Claude cannot count its in-process leftovers, so one non-owner turn (webhook, automation,
friend …) taints the running Claude generation (`approval_material._anchor_tainted` → background_nonowner_overlap) and
`plaza_host.handle` refuses every later owner request. test_0311_switch_peer added the cure (the owner's next turn renews
own Claude, `ClaudeAgent._clean_generation`) but only `host_diagnostics.feedback_refusal` asked for it, and since ADR-0311b
nothing calls that any more. Fix: the plaza ingress refusal of an owner turn asks for the same renewal, so the printed
advice ("ask again") works. Proofs are unchanged; a guest turn's refusal asks nothing.

Real processes and the real ClaudeAgent / application_ingress / approval_material code (test_0311 fixture), Linux and the
macOS branch (darwin_row backed by /proc).
"""
import _hermetic  # noqa: F401
import asyncio
import os
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_0311_switch_peer as sp
from agentj import application_ingress, plaza_host, provenance

RENEW = sp.RENEW


class PlazaAfterGuestTurn(sp.OwnClaudeAfterGuestTurn):
    darwin = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        h = self.host
        h.stopping, h.lang, h.channel, h.kp = asyncio.Event(), 'zh', 'ch', NS(pub=b'k')
        h._approvers = lambda: []                      # after the ingress gate: "no_device" proves the gate passed
        h._online_approvers = h._online = lambda: set()
        h._agent_pids = lambda: [self.agent.proc.pid] if self.agent.proc else []
        from agentj.core.process_evidence import now
        h._nonowner_floor = now() - 5             # serve's history start (set at serve start), before this anchor

    async def install(self, peer=None):
        peer = peer or await self.command()
        w = mock.Mock()
        w.is_closing.return_value = False
        with self.platform(), mock.patch.object(application_ingress, '_process', return_value='tok'), \
                application_ingress.native(self.host, w, b'{}', peer, os.getuid()):
            return await plaza_host.handle(self.host, {'name': 'demo-skill'})

    async def test_ask_again_after_a_guest_turn_installs(self):
        await self.guest_turn()
        await asyncio.sleep(.2)                                   # the owner's message comes later (clear of SPAN_MARGIN)
        old = self.agent.proc
        await self.turn(provenance.phone())                       # 「帮我装 demo-skill」
        first = await self.install()
        self.assertEqual(first['rc'], 6)
        self.assertIn(first['why'], ('application_ingress_unverified', 'ingress_background_running'))
        self.assertIs(self.host.__dict__.get(RENEW), old, 'the refusal never asked to renew own Claude')
        self.end_turn()
        await self.turn(provenance.phone())                       # 「重说一次」— the printed advice
        self.assertIsNot(self.agent.proc, old)
        self.assertFalse(sp.alive(old.pid))
        again = await self.install()
        self.assertEqual(again['why'], 'no_device', again)         # past the ingress gate
        self.host.st.log.assert_any_call('agent_restart', agent='claude', reason='nonowner_generation')

    async def test_guest_turn_refusal_asks_nothing(self):
        await self.guest_turn()
        await self.turn(provenance.automation('qa-webhook'))
        refused = await self.install()
        self.assertEqual(refused['rc'], 6)
        self.assertNotIn(RENEW, self.host.__dict__)

    async def test_guest_leftover_in_owner_turn_asks_nothing(self):
        # security review F1-1: a process the guest turn left running calls install inside the owner's turn
        await self.turn(provenance.automation('qa-webhook'))
        leftover = await self.command()
        self.end_turn()
        await self.turn(provenance.phone())
        refused = await self.install(leftover)
        self.assertEqual(refused['rc'], 6)
        self.assertNotIn(RENEW, self.host.__dict__)

    async def test_untainted_refusal_asks_nothing(self):
        await self.turn(provenance.phone())
        refused = await self.install(await self.spawn_stray(None))  # not under own Claude: refused, but not for taint
        self.assertEqual(refused['rc'], 6)
        self.assertNotIn(RENEW, self.host.__dict__)


for _name in [n for n in dir(sp.OwnClaudeAfterGuestTurn) if n.startswith('test_')]:
    setattr(PlazaAfterGuestTurn, _name, None)                     # run only this ticket's cases here


@unittest.skipUnless(sp.LINUX, 'macOS branch exercised with /proc-backed rows')
class PlazaAfterGuestTurnDarwin(PlazaAfterGuestTurn):
    darwin = True


if __name__ == '__main__':
    unittest.main()
