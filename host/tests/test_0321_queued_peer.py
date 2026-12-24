"""A2 contract. Synthetic processes and delivery receipts, real Host, Book and transcript reader."""
import _hermetic  # noqa: F401,I001

import copy
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time
from unittest import mock
import uuid

import test_0313_dispatch_binding as binding
from agentj import busy_registration, continuation, peer_origin, provenance, shared, shared_turn_origin
from agentj.compose import Send


@dataclass(frozen=True)
class TransportRecord:
    """Proposed test input from a trusted status transport, never parsed from message fields."""
    boot: object
    epoch: object
    producer: tuple
    sender: tuple
    receiver: tuple
    task: str
    sequence: int
    offset: int
    msg_id: str
    content_digest: bytes
    frame_digest: bytes
    wall: float
    mono: float


class QueuedPeer(binding.Binding):
    def queue(self):
        self.end_turn()
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        agent = shared.SharedClaudeAgent(self.host, {'kind': 'claude', 'dir': str(path)})
        self.host.agent = self.agent = agent
        agent.session = {'sessionId': binding.prior.SESSION, 'pid': 900, 'procStart': '1',
                         'pidDomain': 'fixture:pid:[1001]'}
        agent.transcript = path / 'record.jsonl'
        agent.transcript.touch()
        self.host.peer_launch = peer_origin.Launches()
        proc = path / 'proc'
        for pid, start in ((900, '1'), (900001, '500')):
            d = proc / str(pid)
            d.mkdir(parents=True)
            (d / 'stat').write_text(f'{pid} (mock) S 1 ' + '0 ' * 17 + start)
            (d / 'status').write_text('Uid: ' + ' '.join([str(os.getuid())] * 4))
        verify = self.host.peer_launch.verify

        def sample(origin, session, busy):
            return verify(origin, session, proc=proc, ns='[1001]', busy=busy)

        self.enterContext(mock.patch.object(self.host.peer_launch, 'verify', side_effect=sample))
        self.enterContext(mock.patch.object(shared, 'claude_sessions', return_value=[agent.session]))
        self.enterContext(mock.patch.object(self.host.busy.launch, 'known_process', return_value=False))
        self.host.busy.trusted = lambda: True
        agent.cur_send = self.owner
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.table[901] = (900, 900, '2', self.host.busy.launch.open[0] + .1)
        self.contract['after'] = ['fixture-predecessor.service']
        ticket = self.register()
        self.assertTrue(ticket['ok'], ticket.get('error'))
        self.spawn(902)
        self.key = self.claim(ticket)['key']
        self.run = self.book.runs[self.key]
        self.grant = self.run.ticket.grant
        self.assertTrue(self.control('wait', 902, key=self.key)['ok'])
        self.idle()
        self.host.agent_turn_end()
        # Whole seconds (up: a clock never goes back), so `mono + 30` stays exactly 30 s away from the frozen clock. With a
        # fraction, (mono + 30) - mono rounds to more than 30 when the sum crosses a power of two (uptime near 7, 24, 58 min).
        self.wall = self.enterContext(mock.patch.object(time, 'time', return_value=float(math.ceil(time.time()))))
        self.mono = self.enterContext(mock.patch.object(time, 'monotonic', return_value=float(math.ceil(time.monotonic()))))
        self.advance(570)
        self.assertTrue(self.grant.live())
        self.wall.return_value += 14  # A2 peer at +584 s, poll at +600 s
        self.mono.return_value += 14

    def poll(self):
        return self.control('wait', 902, key=self.key, poll=True)

    def advance(self, seconds):
        for _ in range(seconds // 30):
            self.wall.return_value += 30
            self.mono.return_value += 30
            self.assertTrue(self.poll()['ok'])

    def checkpoint(self):
        self.wall.return_value += 16
        self.mono.return_value += 16
        return self.poll()

    def reject(self):
        self.assertFalse(self.checkpoint()['ok'])
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    @staticmethod
    def peer():
        return {'type': 'user', 'isMeta': True, 'sessionId': binding.prior.SESSION,
                'origin': {'kind': 'peer', 'fromMode': 'prompting',
                           'verifiedPeerPid': 900001, 'verifiedPeerProcStart': '500'},
                'message': {'role': 'user', 'content': 'Synthetic progress notice'}}

    def deliver(self, msg, why='no_owner_launch'):
        with self.agent.transcript.open('a') as out:
            print(json.dumps(msg), file=out)
        with mock.patch.object(self.host.st, 'log') as log:
            self.agent.read_transcript()
        if why:
            log.assert_any_call('shared_peer_source', result='unknown', reason=why)
            self.assertTrue(self.agent.peer_low)
            self.assertFalse(provenance.owner_intent(self.agent.native_source))
            self.assertFalse(self.grant.live())
            self.assertIsNone(continuation.current(self.host))

    def held(self):
        """vr-dispatch-after-ticket-1220: unattested input proves nothing and ends the session's continuation
        (deliver() asserts that), but the owner's fixed queued order is withdrawn only by a withdrawal: it is
        admitted once, never as a controlled transport run, and its finish restores no authority."""
        self.assertFalse(self.run.detached)
        self.assertTrue(self.checkpoint()['ok'])
        self.assertEqual({'ok': True}, self.control('ready', 902, key=self.key))
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])
        self.assertFalse(self.control('finish', 902, key=self.key, code=0)['ok'])
        self.assertIsNone(continuation.current(self.host))

    def ready_once(self):
        self.assertTrue(self.checkpoint()['ok'])
        self.advance(3720 - 600)
        self.assertTrue(self.control('ready', 902, key=self.key)['ok'])
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    async def test_a2_without_receipt_keeps_only_the_owner_order(self):
        self.queue()
        self.deliver(self.peer())
        with mock.patch.object(self.host.st, 'log') as log:
            self.held()
        self.assertNotIn('grant_inactive', [c.kwargs.get('reason') for c in log.call_args_list])

    async def test_missing(self):
        self.queue()
        msg = self.peer()
        msg['origin'] = {'kind': 'peer'}
        self.deliver(msg, 'relayed_or_mode')
        self.held()

    async def test_spoof(self):
        self.queue()
        msg = self.peer()
        msg['origin']['name'] = next(iter(provenance.FROM_NAMES))
        self.deliver(msg, 'agentj_names')
        self.held()

    async def test_peer_then_revoke(self):
        self.queue()
        self.deliver(self.peer())
        continuation.invalidate(self.agent)
        self.reject()

    async def test_revoke_then_peer(self):
        self.queue()
        continuation.invalidate(self.agent)
        self.deliver(self.peer())
        self.reject()

    async def test_fake_system(self):
        self.queue()
        send = Send('say', 'fixture', 2, source={'kind': 'system', 'role': 'owner'})
        continuation.accepted(self.agent, send)
        self.assertFalse(self.grant.live())
        self.held()

    async def test_host_system_delivery(self):
        self.queue()
        a = self.agent
        send = Send('say', 'fixture', 2, text='Synthetic progress notice', source=provenance.system())
        continuation.accepted(a, send)
        a.cur_send, a.pending_source, a.pending_text = send, send.source, send.text
        att = a.native_request = shared_turn_origin.mint(a, send, send.text)
        msg = self.peer()
        msg['origin'] = {'kind': 'peer', 'msg_id': att.record_id}
        msg['message']['content'] = provenance.envelope('fixture', send.text, send.source)
        self.deliver(msg, None)
        self.assertTrue(att.consumed)
        self.assertFalse(shared_turn_origin.delivered(a, msg, msg['message']['content']))
        self.assertFalse(provenance.owner_intent(a.native_source))
        self.assertIsNone(continuation.current(self.host))
        self.assertTrue(self.grant.live())  # existing Host Send semantics, not an A2 exception
        self.ready_once()

    async def test_none(self):
        self.queue()
        self.ready_once()

    async def test_revoked(self):
        self.queue()
        continuation.invalidate(self.agent)
        self.reject()

    async def test_lost_source(self):
        self.queue()
        self.owner.source = provenance.normalize(None)
        self.reject()

    async def test_replaced_valid_owner_source(self):
        self.queue()
        self.assertEqual(self.owner.source, provenance.phone())
        self.owner.source = provenance.terminal()
        self.reject()

    async def test_original_host_record_removed(self):
        self.queue()
        self.host._approval_origins.pop(self.owner.turn)
        self.reject()

    async def test_original_host_record_replaced_with_equal_copy(self):
        self.queue()
        records = self.host._approval_origins
        records[self.owner.turn] = copy.deepcopy(records[self.owner.turn])
        self.reject()

    async def test_session_process_reused(self):
        self.queue()
        # Until vr-queued-ticket-1222 this refused: the order was pinned to the session process. An Agent restart or a
        # terminal resume replaces that process and withdraws nothing (PRODUCT_SPEC 「不替用户拦截」). The order is bound
        # to its command, folder, owner and host instead, and still starts only once.
        self.agent.session['procStart'] = '2'
        self.assertTrue(self.checkpoint()['ok'])
        self.assertEqual({'ok': True}, self.control('ready', 902, key=self.key))
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    async def test_wall_limit(self):
        self.queue()
        self.wall.return_value = self.run.wall
        self.assertEqual(self.poll()['error'], 'queue_timeout')
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    async def test_monotonic_limit(self):
        self.queue()
        self.mono.return_value = self.run.deadline
        self.assertEqual(self.poll()['error'], 'queue_timeout')
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    def notice(self):
        # Proposed private transport boundary, not a field provided by the peer.
        # Supply only the transport observation. No patch to verify, grant, invalidate or Book.
        msg = self.peer()
        mid = msg['origin']['msg_id'] = str(uuid.uuid4())
        digest = hashlib.sha256(msg['message']['content'].encode()).digest()
        frame = json.dumps(msg, sort_keys=True, separators=(',', ':')).encode()
        observation = TransportRecord(
            self.book, self.grant.epoch, (901, '2', '[1001]', 'fixture-status'),
            (900001, '500', '[1001]', 'fixture-producer'), (900, '1', '[1001]', binding.prior.SESSION),
            'fixture-predecessor.service', 1, self.agent.transcript.stat().st_size, mid,
            digest, hashlib.sha256(frame).digest(), self.wall.return_value + 30, self.mono.return_value + 30)
        self.host.queued_notice_receipts = {mid: observation}
        # Separate authenticated receiver observation. The product has no such transport yet.
        self.host.queued_notice_acks = {mid: replace(observation)}
        return msg

    async def test_attested_peer_retains_only_one_start(self):
        self.queue()
        msg = self.notice()
        self.deliver(msg)
        self.assertNotIn(msg['origin']['msg_id'], self.host.queued_notice_receipts)
        self.assertNotIn(msg['origin']['msg_id'], self.host.queued_notice_acks)
        self.assertFalse(self.book._live(self.run.ticket))
        self.assertFalse(self.register(902, repair=True)['ok'])
        self.ready_once()
        self.spawn(903, 902)
        self.assertFalse(self.control('start', 902, key=self.key, child=903)['ok'])
        self.assertFalse(self.register(903, repair=True)['ok'])
        self.assertFalse(self.control('finish', 902, key=self.key, code=0)['ok'])
        self.assertFalse(self.host.busy.drain_finished())
        self.assertFalse(self.register(902, repair=True)['ok'])

    async def test_changed_message(self):
        self.queue()
        msg = self.notice()
        msg['message']['content'] += ' changed'
        self.deliver(msg)
        self.held()

    async def test_forwarded_id(self):
        self.queue()
        msg = self.notice()
        msg['origin']['msg_id'] = str(uuid.uuid4())
        self.deliver(msg)
        self.held()

    async def test_proof_never_overrides_revocation(self):
        self.queue()
        msg = self.notice()
        continuation.invalidate(self.agent)
        self.deliver(msg)
        self.reject()

    async def test_replay_never_preserves_wait(self):
        self.queue()
        msg = self.notice()
        self.deliver(msg)
        self.assertNotIn(msg['origin']['msg_id'], self.host.queued_notice_receipts)
        self.assertTrue(self.poll()['ok'])
        self.deliver(msg, 'untrusted_turn_live')
        self.reject()

    async def test_root_replaced_with_equivalent_object(self):
        self.queue()
        root, = self.grant.roots
        self.grant.roots = (copy.copy(root),)
        self.reject()

    async def test_session_changed(self):
        self.queue()
        self.agent.session['sessionId'] = 'another-session'
        self.reject()

    async def test_stop_flag_cannot_be_cleared_to_resume(self):
        self.queue()
        self.host.stopping.set()
        self.reject()
        self.host.stopping.clear()
        self.assertFalse(self.poll()['ok'])

    async def test_new_book_has_no_wait_record(self):
        self.queue()
        restarted = busy_registration.Book(self.host)
        self.assertFalse(restarted.ready({'key': self.key}, 902, self.table)['ok'])

    async def test_missing_receiver_ack(self):
        self.queue()
        msg = self.notice()
        self.host.queued_notice_acks.clear()
        self.deliver(msg)
        self.held()

    async def test_forwarded_between_sessions(self):
        self.queue()
        msg = self.notice()
        mid = msg['origin']['msg_id']
        ack = self.host.queued_notice_acks[mid]
        self.host.queued_notice_acks[mid] = replace(ack, receiver=(*ack.receiver[:3], 'other-session'))
        self.deliver(msg)
        self.held()

    async def test_changed_frame_with_identical_content(self):
        self.queue()
        msg = self.notice()
        msg['promptId'] = 'different'
        self.deliver(msg)
        self.held()

    async def test_review_revocation_before_ready(self):
        self.queue()
        self.assertTrue(self.poll()['ok'])
        continuation.invalidate(self.agent)
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])

    async def test_predecessor_and_capacity_then_expiry(self):
        self.queue()
        self.assertTrue(self.checkpoint()['ok'])
        self.advance(3660 - 600)
        self.advance(1860)
        self.wall.return_value = self.grant.roots[0].wall
        self.assertFalse(self.grant.live())
        self.assertTrue(self.poll()['ok'])
        self.assertTrue(self.control('ready', 902, key=self.key)['ok'])
        self.assertFalse(self.control('ready', 902, key=self.key)['ok'])
        self.assertFalse(self.control('finish', 902, key=self.key, code=0)['ok'])
