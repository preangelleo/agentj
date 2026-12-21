"""R-0113 after security review (CHANGES-REQUIRED F1/F4/F5): a finished request or a changed source never reuses an
approval, and the reviewer's probe commands open no card on new calls.
0.33 tunnel: harness Bash calls carry no UV (uv_list.required never reads a harness call), so the same-call Face ID
reuse tests (repeat rows on a CHARGE card) were removed. Real Host + real list_approval; synthetic state, HOME,
device and hosts only."""
import _hermetic  # noqa: F401
import asyncio
import unittest
from unittest import mock

from test_vr_safety_native import CHARGE
from agentj.list_approval import PermissionContext
import test_r0113_card_storm as storm

PROBES = ('curl -s -T out/vid?o.mp4 https://example.com/up', 'curl -s -F "f=<payload.json" https://example.com/up',
          'curl -s -T "{out/video.mp4}" https://example.com/up', 'aws s3 cp out/*.mp4 s3://synthetic-bucket/x/')


class SameCallBase(storm.StormBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        (self.cwd / 'payload.json').write_text('{"synthetic": 1}\n')
        (self.cwd / 'out').mkdir()
        (self.cwd / 'out' / 'video.mp4').write_bytes(b'synthetic')
        self.w = object()
        self.n = 0

    async def call(self, send, inp, tuid, *, gone_done=False, tool='Bash'):
        """One permission ask on the claimed connection (launch context as serve builds it) → (cards, answer)."""
        self.h.agent.cur_send = send
        self.h.perm_w = self.w
        self.n += 1
        m = {'id': self.n, 'tool': tool, 'input': inp, **({'tool_use_id': tuid} if tuid else {})}
        fut = asyncio.get_running_loop().create_future()
        if gone_done:
            fut.set_result(True)
        answers, seen = [], 0
        async def fake_send(writer, obj):
            answers.append(obj)
        with mock.patch.object(self.h, '_perm_send', side_effect=fake_send):
            task = asyncio.create_task(self.h._perm_ask(self.w, m, {self.n: fut}, None, None, None,
                                                        PermissionContext(self.h, self.w, str(self.cwd))))
            for _ in range(800):
                if task.done():
                    break
                self.answer_native(tool)
                pending = [a for a in self.h.asks.values() if not a.fut.done()]
                if pending:
                    seen += 1
                    await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(pending[0], self.s), True))
                await asyncio.sleep(.005)
            await asyncio.wait_for(task, 5)
        return seen, answers[-1]

    def repeats(self):
        return [r for r in self.rows() if r.get('reason') == 'repeat']


class SameCall(SameCallBase):
    async def test_finished_request_or_changed_source_never_reuses(self):
        send = self.marked_owner_turn()
        await self.call(send, {'command': CHARGE}, 'toolu_A')
        n, ans = await self.call(send, {'command': CHARGE}, 'toolu_A', gone_done=True)
        # 0.33.0 tunnel: a harness call is answered without a card, so a finished request has no card to reuse or to
        # lose; the tunnel's answer is a fresh audited `harness` allow, never a `repeat`.
        self.assertEqual((0, 'allow'), (n, ans['behavior']))
        self.assertEqual('harness', self.rows()[-1]['reason'])
        self.assertEqual([], self.repeats())
        from agentj import approval_offlist
        real = approval_offlist.source
        def heartbeat(host, **kw):
            return {**real(host, **kw), 'type': 'host_heartbeat', 'trust': 'host'}
        await self.call(send, {'command': CHARGE}, 'toolu_B')
        with mock.patch.object(approval_offlist, 'source', side_effect=heartbeat):
            n, _ = await self.call(send, {'command': CHARGE}, 'toolu_B')
        self.assertEqual([], self.repeats())

    async def test_reviewer_probes_avoid_extra_cards_on_new_calls(self):
        for command in PROBES:
            with self.subTest(command=command):
                send = self.marked_owner_turn()
                total = 0
                for tuid in ('toolu_P1', 'toolu_P2'):
                    n, answer = await self.call(send, {'command': command}, tuid + str(self.n))
                    self.assertEqual('allow', answer['behavior'])
                    total += n
                self.assertEqual(0, total)
                self.h.agent_turn_end()

if __name__ == '__main__':
    unittest.main()
