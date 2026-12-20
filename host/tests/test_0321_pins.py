"""Additional revocation boundaries. Transport records here are synthetic, as in the original red tests."""
import _hermetic  # noqa: F401,I001
import asyncio
import copy
from dataclasses import replace
from unittest import mock

import test_0313_dispatch_binding as binding
import test_0321_queued_peer as fixture
from agentj import continuation


class Pins(binding.Binding):
    queue = fixture.QueuedPeer.queue
    peer = staticmethod(fixture.QueuedPeer.peer)
    deliver = fixture.QueuedPeer.deliver
    notice = fixture.QueuedPeer.notice
    advance = fixture.QueuedPeer.advance
    poll = fixture.QueuedPeer.poll
    checkpoint = fixture.QueuedPeer.checkpoint
    reject = fixture.QueuedPeer.reject
    held = fixture.QueuedPeer.held

    def changed(self, **fields):
        msg = self.notice()
        mid = msg['origin']['msg_id']
        sent = self.host.queued_notice_receipts[mid]
        self.host.queued_notice_receipts[mid] = replace(sent, **fields)
        self.host.queued_notice_acks[mid] = replace(sent, **fields)
        self.deliver(msg)
        self.held()  # vr-dispatch-after-ticket-1220: a bad receipt is no transport proof, not a withdrawal

    async def test_out_of_order(self):
        self.queue()
        self.changed(sequence=2)

    async def test_expired_wall(self):
        self.queue()
        self.changed(wall=self.wall.return_value)

    async def test_expired_monotonic(self):
        self.queue()
        self.changed(mono=self.mono.return_value)

    async def test_receipt_from_previous_boot(self):
        self.queue()
        self.changed(boot=object())

    async def test_stale_epoch(self):
        self.queue()
        self.changed(epoch=object())

    async def test_unknown_meta_and_proactive_claim(self):
        self.queue()
        msg = self.peer()
        msg.update(turnOrigin='scheduled')
        self.deliver(msg)
        self.held()

    async def test_non_peer_unverified_meta(self):
        self.queue()
        msg = self.peer()
        del msg['origin']
        self.deliver(msg, None)
        self.held()

    async def test_revoke_then_restore_after_receipt(self):
        self.queue()
        self.deliver(self.notice())
        self.assertTrue(self.poll()['ok'])
        continuation.invalidate(self.agent)
        self.reject()

    async def test_replaced_source_even_when_equal(self):
        self.queue()
        self.deliver(self.notice())
        self.owner.source = copy.copy(self.owner.source)
        self.reject()

    async def test_lost_record_after_receipt_is_permanent(self):
        self.queue()
        self.deliver(self.notice())
        origin = self.host._approval_origins.pop(self.owner.turn)
        self.assertFalse(self.poll()['ok'])
        self.host._approval_origins[self.owner.turn] = origin
        self.reject()

    async def test_same_key_new_pair_revision(self):
        self.queue()
        self.deliver(self.notice())
        devices = self.host.st.devices()
        devices[self.owner.device]['pair_revision'] = 'new-pair'
        with mock.patch.object(self.host.st, 'devices', return_value=devices):
            self.assertFalse(self.poll()['ok'])
        self.reject()

    async def test_stopping_then_clear_between_polls(self):
        self.queue()
        self.deliver(self.notice())
        self.host.stopping.set()
        self.host.stopping.clear()
        self.reject()

    async def test_task_epoch_change(self):
        self.queue()
        self.deliver(self.notice())
        self.host.task_epoch = "different-generation"
        self.reject()

    async def test_changed_owner_directory(self):
        self.queue()
        self.deliver(self.notice())
        self.host.agent_cfg = dict(self.host.agent_cfg, dir="/different")
        self.reject()

    async def test_account_switch(self):
        self.queue()
        self.deliver(self.notice())
        with mock.patch('agentj.accounts.load', return_value={'harness': {'claude': {'switched': 1}}}):
            self.assertFalse(self.poll()['ok'])
        self.reject()

    async def test_pid_reused_in_process_table(self):
        self.queue()
        self.deliver(self.notice())
        self.table[900] = (1, 900, '2', 0)
        self.reject()

    async def test_cannot_change_predecessor_order(self):
        self.queue()
        self.deliver(self.notice())
        self.run.ticket.contract['after'].append('another.service')
        self.reject()

    async def test_rollback_after_notice(self):
        self.queue()
        self.deliver(self.notice())
        self.assertTrue(self.poll()['ok'])
        self.wall.return_value -= 1
        self.assertFalse(self.poll()['ok'])
        self.reject()

    async def test_claim_gap_and_unclaimed(self):
        self.queue()
        self.agent.cur_send = self.owner
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.table[901] = (900, 900, '2', self.host.busy.launch.open[0] + .1)
        before, late, unclaimed, inspector = self.register(), self.register(), self.register(), self.register(inspection=True)
        self.assertTrue(all(t['ok'] for t in (before, late, unclaimed, inspector)))
        for pid in range(903, 907):
            self.spawn(pid)
        first = self.claim(before, 903)['key']
        second = self.claim(late, 904)['key']
        extra = self.claim(inspector, 906)['key']
        self.idle()
        self.host.agent_turn_end()
        self.deliver(self.notice())
        self.assertFalse(self.claim(unclaimed, 905)['ok'])
        self.assertFalse(self.control('wait', 906, key=extra)['ok'])
        self.assertTrue(self.control('wait', 903, key=first)['ok'])
        self.wall.return_value += continuation.TTL
        self.assertFalse(self.control('wait', 904, key=second)['ok'])
        self.assertTrue(self.control('wait', 903, key=first, poll=True)['ok'])

    async def test_concurrent_ready_only_prepares_once(self):
        self.queue()
        self.deliver(self.notice())

        async def prepare():
            await asyncio.sleep(0)
            return self.control('ready', 902, key=self.key)
        results = await asyncio.gather(prepare(), prepare())
        self.assertEqual(sum(r['ok'] for r in results), 1)
        prepared, = [r for r in results if r['ok']]
        self.assertTrue(prepared['controlled'])
        self.assertFalse(prepared['sealed'])
        self.spawn(903, 902)
        self.assertFalse(self.control('execute', 903, key=self.key)['ok'])

    def read_bytes(self, data):
        with self.agent.transcript.open('ab') as out:
            out.write(data)
        self.agent.read_transcript()

    def bad_record(self, data):
        self.queue()
        self.deliver(self.notice())
        self.assertTrue(self.poll()['ok'])
        self.read_bytes(data)
        self.reject()

    async def test_bad_json_after_notice(self):
        self.bad_record(b'{"type":\n')

    async def test_nonobject_after_notice(self):
        self.bad_record(b'[]\n')

    async def test_oversize_after_notice(self):
        self.bad_record(b' ' * 1048576 + b'{}\n')

    async def test_unknown_user_after_notice(self):
        self.bad_record(b'{"type":"user","message":{"content":[]}}\n')

    async def test_tool_result_and_partial_record(self):
        self.queue()
        self.deliver(self.notice())
        self.read_bytes(b'{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"abc","content":"ok"}]}}\n')
        self.assertTrue(self.poll()['ok'])
        offset = self.agent.offset
        self.read_bytes(b'{"type":"user"')
        self.assertEqual(self.agent.offset, offset)
        self.assertTrue(self.poll()['ok'])
        self.read_bytes(b'}\n')
        self.reject()
