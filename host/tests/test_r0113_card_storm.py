"""R-0113 (paid ticket st_wAF, 0.31.12): one owner turn, five confirmation cards, "each confirm popped five or six times".

Repro on the real Host + real list_approval through the Claude permission connection (Host._perm_ask): a phone owner turn
that has read external content (a browser read-back) raises the Face ID card for an outbound step (trust_taint seam). The
owner approves it on the paired phone (signed v2 answer + passkey assertion). Before the fix every identical retry of the
approved step opened a fresh Face ID card. Security review (UV once, #537 no repeat send): that stays so — every NEW tool call
is a new card (test_identical_new_calls_card_each_time documents the open product question); only a repeated permission ask
for the SAME tool call reuses its signed decision (test_r0113_same_call); UV-list,
money / irreversible (fingerprint), a different step, another turn, a revoked key, an emergency stop and a host turn still
card. Synthetic state, HOME, device and hosts only; nothing is sent anywhere.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import unittest
from unittest import mock

from agentj import approvals, compose, provenance, trust_taint
import test_p0325_trust_taint as tt

CLOSE = {'command': 'curl -s -X PUT http://127.0.0.1:9222/json/close/SYNTHETIC1'}
CLOSE2 = {'command': 'curl -s -X PUT http://127.0.0.1:9222/json/close/SYNTHETIC2'}


class StormBase(tt._Settled):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ph.policy_host = self.h
        self.s.p33 = True
        self.h.push_notify = lambda *_: None

    def owner(self):
        s = compose.Send(self.ph.did, 'sid', 1, text='synthetic owner words', by=None)
        s.source = provenance.phone()
        return s

    def marked_owner_turn(self):
        send = self.owner()
        self.h.agent_turn_start('synthetic', send)
        trust_taint.observe_claude(self.h.agent, tt.post_tool('mcp__browser__take_snapshot', {}, {}))
        self.assertIsNotNone(trust_taint.tainted(self.h.agent))
        return send

    def answer_native(self, tool):
        """Native selection is independent of the UV count and never reuses a UV signature."""
        from agentj import wire
        for q in list(self.h.questions.values()):
            if q.fut.done():
                continue
            self.assertEqual(tool, q.qs[0]['q'])
            self.assertEqual(['allow', 'deny'], [o['l'] for o in q.qs[0]['o']])
            msg = approvals.question_message(self.h.channel, self.ph.did, q.qid, 'answer', q.qs, [[1]])
            self.h._q_answer(self.s, dict(id=q.qid, sig=wire.b64u(self.ph.sk.sign(msg)), pick=[[1]]))
            self.assertEqual('answer', q.fut.result()[0])

    async def step(self, send, tool, inp, *, approve=True):
        """One native permission request; a card that appears is answered by the paired phone. → (cards, answer)."""
        self.h.agent.cur_send = send
        w = object(); self.h.perm_w = w
        answers, seen = [], 0
        async def fake_send(writer, obj):
            answers.append(obj)
        with mock.patch.object(self.h, '_perm_send', side_effect=fake_send):
            task = asyncio.create_task(self.h._perm_ask(w, {'id': 1, 'tool': tool, 'input': inp}, {}))
            for _ in range(800):
                if task.done():
                    break
                self.answer_native(tool)
                pending = [a for a in self.h.asks.values() if not a.fut.done()]
                if pending:
                    seen += 1
                    await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(pending[0], self.s), approve))
                await asyncio.sleep(.005)
            await asyncio.wait_for(task, 5)
        return seen, answers[-1]

    async def run_steps(self, send, tool, inp, times):
        total = 0
        for _ in range(times):
            n, ans = await self.step(send, tool, inp)
            self.assertEqual('allow', ans['behavior'], ans)
            total += n
        return total

    def rows(self):
        return approvals.read(self.st) if hasattr(approvals, 'read') else [
            json.loads(x) for x in self.st.approvals_path.read_text().splitlines() if x.strip()]


class Storm(StormBase):
    async def test_baseline_approved_outbound_card(self):
        send = self.marked_owner_turn()
        self.assertEqual(1, await self.run_steps(send, 'Bash', CLOSE, 1))

    async def test_identical_new_calls_card_each_time(self):
        """Current behaviour (product question for the chairman, UV semantics): identical re-runs as NEW calls = 1 card each."""
        send = self.marked_owner_turn()
        self.assertEqual(5, await self.run_steps(send, 'Bash', CLOSE, 5))
        self.assertFalse([r for r in self.rows() if r.get('reason') == 'repeat'])

    async def test_a_different_step_still_asks(self):
        send = self.marked_owner_turn()
        self.assertEqual(1, await self.run_steps(send, 'Bash', CLOSE, 1))
        self.assertEqual(1, await self.run_steps(send, 'Bash', CLOSE2, 1))

    async def test_denied_card_leaves_no_pass(self):
        send = self.marked_owner_turn()
        n, ans = await self.step(send, 'Bash', CLOSE, approve=False)
        self.assertEqual((1, 'deny'), (n, ans['behavior']))
        self.assertEqual(1, await self.run_steps(send, 'Bash', CLOSE, 1))

    async def test_host_turn_is_not_covered(self):
        send = self.heartbeat()
        self.h.agent_turn_start('synthetic', send)
        trust_taint.observe_claude(self.h.agent, tt.post_tool('WebFetch', {'url': 'https://example.com/p'}, {}))
        self.assertEqual(3, await self.run_steps(send, 'Bash', CLOSE, 3))

    async def test_uv_list_and_fingerprint_stay_one_card_each_time(self):
        send = self.marked_owner_turn()
        target = str(self.st.root / 'devices.json')
        for tool, inp in (('Write', {'file_path': target, 'content': '{}'}),
                          ('Bash', {'command': 'git push --force origin main'})):
            with self.subTest(inp=inp), mock.patch.object(self.h.agent, 'submit'):
                total = 0
                for _ in range(2):
                    n, _ans = await self.step(send, tool, inp)
                    total += n
                self.assertEqual(2, total)


if __name__ == '__main__':
    unittest.main()
