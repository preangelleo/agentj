"""0.28.3 bridge regression: native child approval after parent turn closes."""
import _hermetic  # noqa: F401
import asyncio
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock, patch
from agentj import provenance, approval_review
from agentj.agent_codex import CodexAgent


async def assert_no_native_question(case, command):
    """0.33.0 zero-intercept tunnel: a Codex command approval is answered by the tunnel (or a listed card),
    never re-asked on the phone as a native accept / acceptForSession / decline / cancel question."""
    for _ in range(400):
        if case.h.questions or case.h.asks or case.agent._answer.called:
            break
        await asyncio.sleep(.005)
    case.assertFalse(case.h.questions, command)


class Children(unittest.IsolatedAsyncioTestCase):
    def make(self, source=None, *, rebound=False):
        a = object.__new__(CodexAgent)
        origin = dict(message_id=1, root_message_id=1, session='epoch', channel='phone',
                      verified=True, suspicious=False, task_record='message:epoch:1', chain=[])
        send = NS(source=source or provenance.phone(), approval_origin=origin, device='phone', state='delivered')
        h = NS(hist=NS(epoch='epoch'), st=NS(sign_key=lambda _: b'key', log=Mock()), estop={},
               stopped=lambda: False, stopping=asyncio.Event(), agent=a, peers=None, lang='zh')
        a.host, a.tid, a.turn_id, a.proc = h, 'parent', 'turn1', NS(returncode=None)
        a.cfg = dict(dir='/tmp', high_risk_warnings=True)
        a.cur_send, a.tasks, a.pending = send, set(), {}
        a.thread, a.items, a.research, a.halting = {'sandbox': {'type': 'dangerFullAccess'}}, {}, False, False
        a.touch, a._answer, a._busy = Mock(), Mock(), Mock()
        a.first_output = Mock()
        a.collect, a.quiet, a.persist = [], True, False
        a.call = AsyncMock()
        a.local_only = Mock()
        a.host.agent_notice = Mock()
        h._classify = lambda tool, inp: NS(danger='rm ' in inp.get('command', ''), cats=['delete'] if 'rm ' in inp.get('command', '') else [])
        async def ask(*args, **kwargs):
            src = provenance.turn_source(a)
            if provenance.untrusted_turn(a):
                return {'behavior': 'deny', 'message': 'Unverified source'}
            if rebound:
                self.assertEqual(approval_review.snapshot(h)['task_record'], 'message:epoch:2')
            else:
                self.assertEqual(approval_review.snapshot(h)['task_record'], 'message:epoch:1')
            self.cards.append(args[0])
            return {'behavior': 'allow'}
        self.cards = []
        # This tiny harness mocks the paired endpoint. The real Host below verifies its signature.
        h.agent_cfg, h._approvers = a.cfg, lambda: ['phone']
        h._task_id = lambda: origin['task_record']
        h._approval_live_authority = lambda: origin['task_record']
        async def select(qs, *, gone, native_menu, meta):
            self.assertTrue(native_menu)
            self.assertEqual([o['l'] for o in qs[0]['o']], ['accept', 'acceptForSession', 'decline', 'cancel'])
            meta['device'] = 'phone'
            return 'answer', [[1]]
        h.question = select
        h.ask = AsyncMock(side_effect=ask)
        return a, send

    def spawn(self, a, child='child', parent='parent'):
        a._on_note('item/completed', dict(threadId=parent, turnId='turn1', item=dict(
            type='collabAgentToolCall', id='spawn', tool='spawnAgent', senderThreadId=parent, status='completed', receiverThreadIds=[child])))

    async def request(self, a, command='ls /tmp', child='child'):
        a._on_request(dict(id=100, method='item/commandExecution/requestApproval', params=dict(
            threadId=child, turnId='childturn', itemId='call', command=command, cwd='/tmp')))
        if a is getattr(self, 'agent', None):
            await assert_no_native_question(self, command)
        while a.tasks:
            for t in (await asyncio.wait(a.tasks))[0]:   # gather of finished tasks never yields (3.12+): their clean-up could not run
                t.result()
        return a._answer.call_args.args[1]

    async def test_parent_done_child_read_passes(self):
        # Host.ask also handles automatic decisions. Count actual phone frames, not calls into policy.
        await RealHost.asyncSetUp(self)
        a = self.agent
        self.spawn(a)
        a.cur_send = None
        ask = self.h.ask
        origins = []
        async def record(*args, **kwargs):
            origins.append(approval_review.snapshot(self.h)['task_record'])
            return await ask(*args, **kwargs)
        with patch.object(self.h, 'ask', side_effect=record) as routed, \
                patch.object(self.st, 'log', wraps=self.st.log) as logged:
            self.assertEqual(await self.request(a), {'decision': 'accept'})
        routed.assert_awaited_once()
        self.assertEqual(routed.await_args.args[0], 'Bash')
        self.assertEqual(origins, [self.origin['task_record']])
        self.assertEqual([tuple(c.kwargs[k] for k in ('tool', 'source_type', 'decision', 'reason', 'card'))
                          for c in logged.call_args_list if c.args == ('ask_done',)],
                         [('Bash', 'owner_remote', 'allow', 'harness', False)])
        self.assertFalse(self.h.asks)
        self.cards = [frame for _, frame in self.sent if frame.get('t') == 'ask']
        self.assertEqual(self.cards, [])

    async def test_danger_child_still_uses_normal_card_and_task_origin(self):
        a, _ = self.make(); self.spawn(a); a.cur_send = None
        self.assertEqual(await self.request(a, 'rm /tmp/example'), {'decision': 'accept'})
        self.assertEqual(self.cards, ['Bash'])

    async def test_unknown_child_cannot_borrow_current_owner(self):
        a, _ = self.make()
        self.assertEqual(await self.request(a), {'decision': 'decline'})

    async def test_foreign_child_cannot_borrow_next_owner(self):
        a, send = self.make(dict(kind='unknown', role='group')); self.spawn(a)
        a.cur_send = NS(source=provenance.phone())
        self.assertEqual(await self.request(a), {'decision': 'decline'})

    async def test_no_rebind_old_child_to_new_task(self):
        a, send = self.make(); self.spawn(a)
        send.state = 'cancelled'; a.cur_send = NS(source=provenance.phone())
        self.spawn(a)
        self.assertEqual(await self.request(a), {'decision': 'decline'})

    async def test_cancel_expire_process_session_pairing_and_stop_refuse(self):
        from agentj import codex_children
        for reason in ('cancel', 'expire', 'process', 'session', 'pairing', 'stop'):
            with self.subTest(reason=reason):
                a, send = self.make(); self.spawn(a); a.cur_send = None
                binding = a._child_sources['child']
                if reason == 'cancel': send.state = 'cancelled'
                if reason == 'expire': binding['until'] = time.monotonic() - 1
                if reason == 'process': a.proc = NS(returncode=None)
                if reason == 'session': a.host.hist.epoch = 'next'
                if reason == 'pairing': a.host.st.sign_key = lambda _: b'new'
                if reason == 'stop': a.host.estop = {'on': False}  # stop+resume changed marker
                self.assertEqual(await self.request(a), {'decision': 'decline'})

    async def test_child_cannot_inherit_from_wrong_parent_turn(self):
        a, _ = self.make()
        a._on_note('item/completed', dict(threadId='parent', turnId='oldturn', item=dict(
            type='collabAgentToolCall', id='spawn', tool='spawnAgent', senderThreadId='parent', status='completed', receiverThreadIds=['child'])))
        a.cur_send = None
        self.assertEqual(await self.request(a), {'decision': 'decline'})

    async def test_late_allow_after_revoke_declines(self):
        for reason in ('cancel', 'expire', 'session', 'stop'):
            with self.subTest(reason=reason):
                a, send = self.make(); self.spawn(a); a.cur_send = None
                entered, release = asyncio.Event(), asyncio.Event()
                async def late(*args, **kwargs):
                    entered.set(); await release.wait(); return {'behavior': 'allow'}
                a.host.ask.side_effect = late
                job = asyncio.create_task(self.request(a, 'rm /tmp/example'))
                await entered.wait()
                if reason == 'cancel': send.state = 'cancelled'
                if reason == 'expire': a._child_sources['child']['until'] = 0
                if reason == 'session': a.host.hist.epoch = 'new'
                if reason == 'stop': a.host.estop = {'on': False}
                release.set()
                self.assertEqual(await job, {'decision': 'decline'})

    async def test_thread_started_before_spawn_complete_and_nested_child(self):
        a, _ = self.make()
        a._on_note('item/started', dict(threadId='parent', turnId='turn1', item=dict(
            type='collabAgentToolCall', id='start', tool='spawnAgent', senderThreadId='parent',
            status='inProgress', receiverThreadIds=[])))
        a._on_note('thread/started', {'thread': {'id': 'child', 'source': {'subAgent': {
            'thread_spawn': {'parent_thread_id': 'parent', 'depth': 1}}}}})
        self.spawn(a, 'grandchild', 'child'); a.cur_send = None
        self.assertEqual(await self.request(a, child='grandchild'), {'decision': 'accept'})

    async def test_closing_one_child_keeps_sibling_but_revokes_descendants(self):
        a, _ = self.make(); self.spawn(a, 'one'); self.spawn(a, 'two'); self.spawn(a, 'grand', 'one')
        a.cur_send = None
        a._on_note('item/completed', dict(threadId='parent', turnId='turn1', item=dict(
            type='collabAgentToolCall', id='close', tool='closeAgent', senderThreadId='parent',
            status='completed', receiverThreadIds=['one'])))
        self.assertEqual(await self.request(a, child='two'), {'decision': 'accept'})
        self.assertEqual(await self.request(a, child='one'), {'decision': 'decline'})
        self.assertEqual(await self.request(a, child='grand'), {'decision': 'decline'})

    async def test_more_than_128_completed_spawns_still_bind_and_process_restart_resets(self):
        a, _ = self.make()
        for i in range(140): self.spawn(a, str(i))
        a.cur_send = None
        self.assertEqual(await self.request(a, child='139'), {'decision': 'accept'})
        a.proc = NS(returncode=None)
        a._on_note('thread/started', {'thread': {'id': 'new-main'}})
        self.assertEqual(a._child_sources, {})
        self.assertEqual(await self.request(a, child='139'), {'decision': 'decline'})

    async def test_child_never_uses_new_parent_secret_broker(self):
        a, _ = self.make(); self.spawn(a)
        broker = NS(register=Mock(), execute=AsyncMock(return_value={'behavior': 'allow'}))
        a.host.peers = NS(xfer=NS(broker=broker))
        a.cur_send = NS(source=provenance.phone())
        self.assertEqual(await self.request(a), {'decision': 'accept'})
        broker.register.assert_not_called(); broker.execute.assert_not_called()

    async def test_child_secret_call_keeps_native_hard_deny(self):
        a, _ = self.make(); self.spawn(a); a.cur_send = None
        self.assertEqual(await self.request(a, 'agentj secret grants'), {'decision': 'decline'})
        a.host.ask.assert_not_called()

    async def test_unreasonable_native_nesting_fails_closed_without_recursion_error(self):
        a, _ = self.make(); self.spawn(a, 'level0')
        for i in range(1, 32): self.spawn(a, f'level{i}', f'level{i-1}')
        a.cur_send = None
        self.assertEqual(await self.request(a, child='level31'), {'decision': 'decline'})
        self.assertEqual(await self.request(a, child='level0'), {'decision': 'accept'})
        self.assertEqual(await self.request(a, child='level1'), {'decision': 'accept'})


class RealHost(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import test_p541_approval_review as fixture
        await fixture.Review.asyncSetUp(self)
        old = self.h.agent
        a = object.__new__(CodexAgent)
        a.__dict__.update(old.__dict__)
        a.host = self.h
        a.tid, a.turn_id, a.proc = 'parent', 'turn1', NS(returncode=None)
        a.cfg = dict(self.h.agent_cfg, high_risk_warnings=True, session_mode='independent')
        a.tasks, a.pending, a.items = set(), {}, {}
        a.thread = {'sandbox': {'type': 'dangerFullAccess'}}
        a.research, a.halting, a.quiet, a.persist = False, False, True, False
        a.touch, a._answer, a._busy, a.first_output = Mock(), Mock(), Mock(), Mock()
        a.collect = []; a.call = AsyncMock(); a.local_only = Mock()
        a.cur_send.device = self.ph.did; a.cur_send.state = 'delivered'
        self.h.agent = self.agent = a
        self.h.agent_cfg = a.cfg

    async def test_child_danger_real_signed_card_after_parent_done(self):
        # 0.30.7 ADR-0307-offlist: the subject is the child card's bound source; keep the Bash vehicle a listed card.
        from _listed_cards import listed
        listed(self, 'Bash')
        a = self.agent
        Children.spawn(self, a); a.cur_send = None
        a._on_request(dict(id=101, method='item/commandExecution/requestApproval', params=dict(
            threadId='child', turnId='childturn', command='rm /tmp/synthetic-stella', cwd=a.cfg['dir'])))
        await assert_no_native_question(self, 'rm /tmp/synthetic-stella')
        for _ in range(100):
            if self.h.asks and any(frame.get('t') == 'ask' for _, frame in self.sent): break
            await asyncio.sleep(.005)
        self.assertTrue(self.h.asks)
        self.assertEqual(len(self.h.asks), 1)
        self.assertEqual(len([frame for _, frame in self.sent if frame.get('t') == 'ask']), 1)
        ask = next(iter(self.h.asks.values()))
        self.assertEqual(ask.envelope['source']['task_record'], self.origin['task_record'])
        await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), True))
        while a.tasks:
            for t in (await asyncio.wait(a.tasks))[0]:   # gather of finished tasks never yields (3.12+): their clean-up could not run
                t.result()
        self.assertEqual(a._answer.call_args.args, (101, {'decision': 'accept'}))
