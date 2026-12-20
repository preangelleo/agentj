"""R-0113 after security review (CHANGES-REQUIRED F1/F4/F5): the only reuse of a Face ID approval is a repeated permission
ask for the SAME native tool call (same tool_use_id, same claimed permission connection), which cannot run twice. A new tool
call with identical text is a new card; no tool_use_id → no reuse; a child request, a finished request or a non-owner source
never reuses. Audit: a `repeat` row verifies only against a signed device `allow` of the same device, tool and input, inside
the window, and at most one per grant. Real Host + real list_approval; synthetic state, HOME, device and hosts only."""
import _hermetic  # noqa: F401
import asyncio
import copy
import unittest
from unittest import mock

from agentj import approvals, trust_taint
import test_verified_once_1220b as verified
from test_vr_safety_native import CHARGE, event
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


class SharedRepeat(unittest.IsolatedAsyncioTestCase):
    """Use a real fingerprint operation to exercise the surviving shared Claude receipt path."""
    asyncSetUp = verified.NativeOnce.asyncSetUp
    signed = verified.NativeOnce.signed

    async def reuse(self):
        trust_taint.mark(self.agent, 'web')
        first = dict(event(CHARGE), tool_use_id='toolu_A')
        _, out = await self.signed(self.agent.hook_event(first))
        self.assertEqual(out, {})
        second = dict(first, hook_event_name='PermissionRequest')
        response = await asyncio.wait_for(self.agent.hook_event(dict(second)), 2)
        self.assertEqual(response['hookSpecificOutput']['decision']['behavior'], 'allow')
        rows = approvals.read_log(self.st)
        repeats = [r for r in rows if r.get('reason') == 'repeat']
        self.assertEqual(1, len(repeats))
        return rows, {r['id']: r for r in rows}, repeats[0]


class SharedCall(SharedRepeat):
    async def test_repeated_ask_for_the_same_call_reuses_the_signed_decision_once(self):
        await self.reuse()
        second = dict(event(CHARGE), hook_event_name='PermissionRequest', tool_use_id='toolu_A')
        _, out = await self.signed(self.agent.hook_event(second), False)
        self.assertEqual(out['hookSpecificOutput']['decision']['behavior'], 'deny')

    async def test_audit_repeat_rows(self):
        _, index, rep = await self.reuse()
        grant = index[rep['grant']]
        self.assertEqual(('allow', 'device'), (grant['decision'], grant['reason']))
        self.assertEqual('auto', approvals.check_record(self.st, rep, index))
        second = {**copy.deepcopy(rep), 'id': 'f' * 32}                    # a forged second repeat of the same grant
        self.assertEqual('bad', approvals.check_record(self.st, rep, {**index, second['id']: second}))
        for change in ({'device': 'other-device'}, {'ts': grant['ts'] + 3600}):
            self.assertEqual('bad', approvals.check_record(self.st, {**rep, **change}, index))
        batch = {**grant, 'decision': 'allow_batch'}
        self.assertEqual('bad', approvals.check_record(self.st, rep, {**index, grant['id']: batch}))


class SameCall(SameCallBase):
    async def test_new_tool_call_with_identical_text_cards(self):
        send = self.marked_owner_turn()
        for tuid in ('toolu_A', 'toolu_B', 'toolu_C'):
            n, ans = await self.call(send, {'command': CHARGE}, tuid)
            self.assertEqual((1, 'allow'), (n, ans['behavior']))
        self.assertEqual([], self.repeats())

    async def test_no_tool_use_id_no_reuse(self):
        send = self.marked_owner_turn()
        self.assertEqual(1, (await self.call(send, {'command': CHARGE}, None))[0])
        self.assertEqual(1, (await self.call(send, {'command': CHARGE}, None))[0])

    async def test_finished_request_or_changed_source_never_reuses(self):
        send = self.marked_owner_turn()
        await self.call(send, {'command': CHARGE}, 'toolu_A')
        n, ans = await self.call(send, {'command': CHARGE}, 'toolu_A', gone_done=True)
        self.assertEqual('deny', ans['behavior'])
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
