"""R-0056 items 1–2 (chairman 11-18), as of the 0.33 tunnel.

The closed diagnostic list and its off_list_diag label are gone: every ordinary harness call from any turn source is
allowed with audit reason "harness" and no card. What stays: the host types a forwarded same-owner task as
verified_same_owner only for this host's own live relation (plaza envelope, audit source_type), own-command UV cards
still come on site, and peer replies still pass the outbound credential gate.

Real Host + real Host.ask → list_approval → approval_offlist; nothing here executes a command (approvals only).
Synthetic state, HOME, device and same-owner relation.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import shlex
import unittest
from types import SimpleNamespace
from unittest import mock

from agentj import approval_offlist, approval_review, approvals, compose, peer_guard, provenance
from agentj.same_owner import ForwardSend, SameOwner
import test_heartbeat_readonly_cards_0306 as hb

FID = 'e' * 16
SYSTEM_PATH = '/usr/bin:/bin'


class _Fixture(hb._Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        env = mock.patch.dict(os.environ, {'PATH': SYSTEM_PATH}); env.start(); self.addCleanup(env.stop)
        os.environ.pop('AGENTJ_SERVICE_NAME', None)
        (self.cwd / 'notes.md').write_text('synthetic line\n')
        (self.cwd / 'sub').mkdir()
        (self.cwd / 'sub' / 'a.md').write_text('synthetic\n')
        self.st.log('synthetic', note='host log line')          # host.log exists (host-written, redacted)
        self.log = str(self.st.log_path)
        self.assertTrue(os.path.isfile(self.log))
        # A live same-owner relation (SameOwner.active / row are the host's own reads of same-owner.json).
        self.relation = {'on': True}
        self.so = SameOwner(SimpleNamespace())
        self.so.active = lambda fid: self.relation['on'] and fid == FID
        self.so.row = lambda fid: {'token': 'tok'} if fid == FID else {}
        old = self.h.peers
        self.h.peers = SimpleNamespace(same_owner=self.so, xfer=SimpleNamespace(broker=None))
        self.addCleanup(setattr, self.h, 'peers', old)
        self.h.cur_turn = 1
        # A stand-in agentj program the executable check accepts (owner-uid, not group/other-writable, outside cwd).
        self.bindir = self.root / 'bin'; self.bindir.mkdir()
        exe = self.bindir / 'agentj'; exe.write_text('#!/bin/sh\nexit 0\n'); exe.chmod(0o755)
        os.environ['PATH'] = SYSTEM_PATH + ':' + str(self.bindir)

    # ---- turn sources, built exactly as their injectors build them
    def same_owner(self, **kw):
        return ForwardSend(self.so, FID, 'tok', 1, 'synthetic', **kw)

    def sources(self):
        phone = compose.Send(self.ph.did, 'sid', 1, text='owner', by=None); phone.source = provenance.phone()
        same_host = compose.Send('dev', 'sid', 1, text='x', by=None)
        same_host.source = provenance.SameHost(kind='same_host', role='peer', unit='synthetic.service')
        plain = compose.Send('dev', 'sid', 1, text='x', by=None); plain.source = {'kind': 'same_owner', 'role': 'task'}
        forged = compose.Send('dev', 'sid', 1, text='x', by=None)
        forged.source = type('HostDelegated', (dict,), {})({'kind': 'same_owner', 'role': 'task'})   # look-alike class
        return {'same_owner': (self.same_owner(), 'diag'),
                'friend_task': (self.same_owner(approved=True), 'external'),
                'irt_reply': (self.same_owner(data={'irt': 'm1', 'mid': 'm1'}), 'external'),
                'end_message': (self.same_owner(data={'end': True}), 'external'),
                'same_host': (same_host, 'external'),
                'plain_dict': (plain, 'external'),
                'forged_class': (forged, 'external'),
                'host_read': (self.completion(), 'host_read'),
                'unknown': (self.unknown(), 'unknown'),
                'owner': (phone, 'owner')}

    async def ask(self, send, tool, inp):
        self.h.agent.cur_send = send
        src = approval_offlist.source(self.h)
        offset = self.st.log_path.stat().st_size
        task = asyncio.create_task(self.h.ask(tool, inp, batch=False, _harness_permission=True))
        kind, result = await self.outcome(task)
        if kind == 'none' and result['behavior'] == 'allow':
            events = [json.loads(line) for line in self.st.log_path.read_bytes()[offset:].splitlines()]
            row, = [e for e in events if e['ev'] == 'ask_done']
            self.assertEqual((row['decision'], row['reason'], row['card'], row['source_type'], row['tool']),
                             ('allow', 'harness', False, src['type'], tool))
            self.assertEqual(row['detail'], dict(turn=self.h.cur_turn, target_sha256=approvals.input_digest(inp)))
        return kind, (result or {}).get('behavior') if kind == 'none' else result, (result or {}).get('reason') if kind == 'none' else None

    async def bash(self, send, command):
        return await self.ask(send, 'Bash', {'command': command})


COMMANDS = ('tail -n 50 {log}', 'ls -lt', 'agentj status', 'touch made.txt', 'git status')


class Matrix(_Fixture):
    async def plaza_source(self, send):
        # The forwarded task has its own turn and no local owner-message record.
        send.turn = self.h.cur_turn = 2
        self.h.agent.cur_send = send
        task = asyncio.create_task(self.h.ask('agentj plaza', {'package': 'demo-flow'}, batch=False))
        try:
            for _ in range(400):
                if self.h.asks or task.done():
                    break
                await asyncio.sleep(.005)
            self.assertEqual(len(self.h.asks), 1, 'Plaza still needs a card')
            ask = next(iter(self.h.asks.values()))
            message = self.h._ask_msg(ask, self.s)
            self.assertEqual(message['envelope_sha256'], approval_review.digest(message['envelope']))
            self.assertFalse(ask.fut.done(), 'device decision remains pending')
            self.assertNotIn('verified_same_owner', ask.review_origin)
            self.assertNotIn('verified_same_owner', ask.review_record)
            return message['envelope']['source']
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_plaza_marks_verified_forwarded_device_without_owner_authority(self):
        source = await self.plaza_source(self.same_owner())
        self.assertIs(source['verified_same_owner'], True)
        self.assertEqual((source['source_type'], source['source_trust']), ('same_owner', 'external'))
        self.assertEqual(source['source_label'], '同主人设备 ' + FID[:12])
        self.assertFalse(source['verified'])
        self.assertTrue(source['suspicious'])
        self.assertIsNone(source['message_id'])

    async def test_plaza_never_marks_unverified_or_conflicting_source_as_same_owner(self):
        for name in ('friend_task', 'irt_reply', 'end_message', 'same_host', 'plain_dict', 'forged_class'):
            with self.subTest(source=name):
                source = await self.plaza_source(self.sources()[name][0])
                self.assertNotIn('verified_same_owner', source)
        src_fn = approval_offlist.source
        def revoked_after_capture(host, **kwargs):
            typed = src_fn(host, **kwargs)
            self.assertIs(typed['verified_same_owner'], True)
            self.relation['on'] = False
            return typed
        with mock.patch.object(approval_offlist, 'source', side_effect=revoked_after_capture):
            source = await self.plaza_source(self.same_owner())
        self.assertNotIn('verified_same_owner', source)
        self.relation['on'] = True
        origin = {'session': str(self.h.hist.epoch), 'channel': 'unknown', 'suspicious': True,
                  'source_type': 'same_owner', 'source_trust': 'external', 'verified_same_owner': True}
        with approval_review.origin_scope(origin):
            source = await self.plaza_source(self.same_owner())
        self.assertNotIn('verified_same_owner', source)
        with approval_review.origin_scope({**origin, 'material_unknown': 'synthetic_external_receipt'}):
            source = await self.plaza_source(self.same_owner())
        self.assertTrue(source['suspicious'])
        self.assertNotIn('verified_same_owner', source)
        self.assertTrue(origin['verified_same_owner'], 'the original record was not mutated')

    async def test_every_source_runs_ordinary_commands_as_harness_with_its_own_audit_source(self):
        # ask() checks the ask_done row: allow, reason harness, no card, source_type of the turn that asked.
        for name, (send, _tier) in self.sources().items():
            for template in COMMANDS:
                command = template.format(log=shlex.quote(self.log))
                with self.subTest(source=name, command=command):
                    self.assertEqual(('none', 'allow'), (await self.bash(send, command))[:2])
            with self.subTest(source=name, tool='Read host.log'):
                self.assertEqual(('none', 'allow'), (await self.ask(send, 'Read', {'file_path': self.log}))[:2])

    async def test_only_this_hosts_live_forward_is_verified_same_owner(self):
        send = self.same_owner()
        self.h.agent.cur_send = send
        self.assertIs(approval_offlist.source(self.h).get('verified_same_owner'), True)
        self.relation['on'] = False              # revoked / legacy-ended between turn start and the decision
        self.assertIsNone(approval_offlist.source(self.h).get('verified_same_owner'))
        self.relation['on'] = True
        # A request_source() / shared-child scope carrying a HostDelegated same_owner but no forwarded Send: no seat.
        self.h.agent.cur_send = self.unknown()
        with provenance.request_source(provenance.HostDelegated({'kind': 'same_owner', 'role': 'task'})):
            src = approval_offlist.source(self.h)
        self.assertEqual(('same_owner', None), (src['type'], src.get('verified_same_owner')))
        # A ForwardSend from another SameOwner object (not this host's peer service) is no seat either.
        foreign = ForwardSend(SameOwner(SimpleNamespace()), FID, 'tok', 1, 'synthetic')
        self.h.agent.cur_send = foreign
        self.assertIsNone(approval_offlist.source(self.h).get('verified_same_owner'))
        # Wrong token for the relation generation.
        self.h.agent.cur_send = ForwardSend(self.so, FID, 'old-token', 1, 'synthetic')
        self.assertIsNone(approval_offlist.source(self.h).get('verified_same_owner'))


class Kept(_Fixture):
    """Own-command UV cards and the outbound credential gate still apply to same-owner tasks."""

    async def test_uv_list_still_takes_the_on_site_card(self):
        # A listed own command (security config key) still takes the on-site fingerprint card from a same-owner turn.
        kind, uv, _ = await self.ask(self.same_owner(), 'agentj config', {'changes': {'agent.isolation': False}})
        self.assertEqual(('card', True), (kind, uv))

    def test_peer_reply_still_passes_the_outbound_gate(self):
        # Diagnostic output reaches the other computer only through PeerService.tell → peer_guard.outbound (unchanged).
        leaked = 'journal: token ghp_' + ''.join(chr(65 + (i * 7) % 26) for i in range(36))   # built, not a literal
        self.assertFalse(peer_guard.outbound(leaked, None).ok)
        self.assertTrue(peer_guard.outbound('agentj.service: active (running)', None).ok)


if __name__ == '__main__':
    unittest.main()
