"""A verified background Claude request waits for a fresh phone decision."""
import _hermetic
import asyncio
import copy
import json
import os
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from agentj import approval_review, approvals, list_approval, wire
from agentj.list_approval import PermissionContext
import test_p0zhh_claude_children as native
import test_rtaj_permtool as link
import test_p541_approval_review as paired


class ChildExpiry(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fixture = native.Base()
        with mock.patch.object(native, "Base", return_value=fixture):
            await native.Sources.asyncSetUp(self)
        self.phone = fixture.phone

    note = native.Sources.note
    tool = native.Sources.tool
    launch = native.Sources.launch

    async def until(self, condition):
        for _ in range(250):
            if value := condition():
                return value
            await asyncio.sleep(.004)
        self.fail('approval lifecycle did not reach the expected state')

    async def sign_native(self, command='printf protected-fixture'):
        # Agent J's approval and the original Claude prompt are separate signed decisions.
        await self.until(lambda: self.host.questions)
        q, = self.host.questions.values()
        row, = q.qs
        self.assertTrue(q.choices_only)
        self.assertEqual(row['q'], 'Bash')
        self.assertEqual(json.loads(row['h']), {'command': command})
        self.assertEqual([o['l'] for o in row['o']], ['allow', 'deny'])
        self.assertFalse(any(f['t'] == 'answer' for f in self.link_frames))
        msg = approvals.question_message(self.host.channel, self.phone.did, q.qid, 'answer', q.qs, [[1]])
        self.host._q_answer(self.remote, dict(id=q.qid, pick=[[1]], sig=wire.b64u(self.phone.sk.sign(msg))))
        self.assertEqual(q.fut.result()[:3], ('answer', [[1]], self.phone.did))

    async def begin(self, command='printf protected-fixture', ttl=.05, *, child=True):
        if child:
            self.launch()
            self.agent.cur_send = None
        else:
            self.roster.sent('main-nonce', self.owner)
            self.note('user', uuid='main-nonce', isReplay=True)
        self.host.ask_ttl = ttl
        inp = {'command': command}
        if child:
            self.tool('native-write', 'Bash', inp, child=True)
        self.writer = self.host.perm_w = object()
        scope = PermissionContext(self.host, self.writer, self.host.agent_cfg['dir'])
        self.gone = {7: asyncio.get_running_loop().create_future()}
        messages = []

        async def send(writer, msg):
            self.assertIs(writer, self.writer)
            messages.append(msg)

        self.link_frames = messages
        patch = mock.patch.object(self.host, '_perm_send', side_effect=send)
        patch.start()
        self.addCleanup(patch.stop)
        task = asyncio.create_task(self.host._perm_ask(self.writer, {
            'id': 7, 'tool': 'Bash', 'input': inp, 'tool_use_id': 'native-write'}, self.gone, launch_context=scope))
        self.addCleanup(task.cancel)
        if not child:
            await asyncio.sleep(0)  # MCP can reach the Host before the matching native stream event.
            self.tool('native-write', 'Bash', inp)
        return task, await self.until(lambda: next(iter(self.host.asks.values()), None))

    def setUp(self):
        from _listed_cards import listed
        listed(self, 'Bash')

    async def test_offline_expiry_refreshes_exact_request_on_reconnect(self):
        task, old = await self.begin()
        stale_allow = self.phone.answer(self.host._ask_msg(old, self.remote), True)
        session = self.host.sessions.pop(self.remote.cid)
        await self.until(lambda: old.review_state == 'expired')
        self.assertFalse(task.done(), 'the old card expires while the original native waiter stays alive')
        self.assertFalse(self.host.asks, 'there is no actionable card while the phone is away')
        self.host.ask_ttl = 2
        self.host.sessions[session.cid] = session
        self.agent.cur_send = SimpleNamespace(failover_job='unrelated', approval_origin={'text': 'different request'})
        fresh = await self.until(lambda: next(iter(self.host.asks.values()), None))
        self.assertNotEqual(fresh.rid, old.rid)
        self.assertEqual(fresh.summary, old.summary)
        self.assertEqual(fresh.input_sha, old.input_sha)
        self.assertIn(fresh.rid, {card.get('id') for card in self.host.open_cards(session)})
        await self.host._answer(session, stale_allow)
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        await self.host._answer(session, self.phone.answer(self.host._ask_msg(fresh, session), True))
        await asyncio.wait_for(asyncio.gather(self.sign_native(), task), 2)
        self.assertEqual([wire['behavior'] for wire in self.link_frames if wire['t'] == 'answer'], ['allow'])
        rows = approvals.read_log(self.host.st)
        self.assertEqual([(row['id'], row['reason'], row['decision']) for row in rows if row['id'] in (old.rid, fresh.rid)],
                         [(old.rid, 'timeout', 'deny'), (fresh.rid, 'device', 'allow')])

    async def renew(self, old, session=None):
        self.ph = self.phone
        self.h = self.host
        intent = paired.Review.intent(self, old, 'renew')
        await approval_review.on_phone(self.host, session or self.remote, intent)
        return next(frame for _, frame in reversed(self.sent) if frame['t'] == 'approval_review_result')

    async def test_expired_then_fresh_signature_resumes_original_waiter(self):
        await self.check_signed_renewal(child=True)

    async def test_expired_then_fresh_signature_resumes_original_main_waiter(self):
        await self.check_signed_renewal(child=False)

    async def check_signed_renewal(self, *, child):
        command = 'printf fixture-frame > render-step.txt'
        self.agent.submit = mock.Mock()
        task, old = await self.begin(command, child=child)
        old_signature = self.phone.answer(self.host._ask_msg(old, self.remote), True)
        await self.until(lambda: old.review_state == 'expired')
        self.assertFalse(task.done())
        self.assertFalse(self.host.asks)
        self.assertTrue(list_approval.unavailable_receipt(self.host, old)['renewable'])
        self.host._approval_finished.pop(old.rid)  # live waiter can outlast the bounded history cache
        await self.host._answer(self.remote, old_signature)
        self.assertEqual(self.sent[-1][1]['t'], 'ask_done')
        self.assertTrue(self.sent[-1][1]['renewable'])
        self.assertFalse(task.done())
        self.host.ask_ttl = 2
        stale_session = copy.copy(self.remote)
        rejected = await self.renew(old, stale_session)
        self.assertEqual((rejected['ok'], rejected['why']), (False, 'authority_changed'))
        self.assertFalse(self.host.asks)
        intent = await self.renew(old)
        self.assertEqual((intent['ok'], intent['state']), (True, 'restart_requested'))
        fresh = await self.until(lambda: next(iter(self.host.asks.values()), None))
        self.assertNotEqual(fresh.rid, old.rid)
        self.assertNotEqual(fresh.envelope['nonce'], old.envelope['nonce'])
        self.assertEqual(fresh.input_sha, old.input_sha)
        await self.host._answer(self.remote, old_signature)
        self.assertFalse(task.done())
        await self.host._answer(self.remote, self.phone.answer(self.host._ask_msg(fresh, self.remote), True))
        await asyncio.wait_for(asyncio.gather(self.sign_native(command), task), 2)
        self.assertEqual([frame for frame in self.link_frames if frame['t'] == 'answer'],
                         [{'t': 'answer', 'id': 7, 'behavior': 'allow', 'updatedInput': {'command': command}}])
        self.agent.submit.assert_not_called()

    async def test_proven_root_question_keeps_existing_review_projection(self):
        task, old = await self.begin(ttl=5, child=False)
        projection = old.display_normalizer
        self.assertTrue(callable(projection))
        self.ph, self.h = self.phone, self.host
        await approval_review.on_phone(self.host, self.remote, paired.Review.intent(self, old, 'question'))
        await asyncio.wait_for(task, 2)
        self.assertTrue(old.parked)
        self.assertIs(old.display_normalizer, projection)

    async def test_root_waiter_requires_echoed_owner_and_exact_one_use_call(self):
        self.roster.sent('main-nonce', self.owner)
        inp = {'command': 'printf fixture'}
        self.tool('before-echo', 'Bash', inp)
        self.note('user', uuid='main-nonce', isReplay=True)
        self.assertIsNone(self.roster.root_wait('before-echo', 'Bash', inp))
        self.tool('after-echo', 'Bash', inp)
        self.assertIsNone(self.roster.root_wait('after-echo', 'Bash', {'command': 'printf drift'}))
        live = self.roster.root_wait('after-echo', 'Bash', inp)
        self.assertTrue(live())
        self.assertIsNone(self.roster.root_wait('after-echo', 'Bash', inp))
        self.note('result')
        self.assertFalse(live())

    async def test_native_cancellation_ends_parked_waiter(self):
        task, old = await self.begin()
        self.host.sessions.pop(self.remote.cid)
        await self.until(lambda: old.review_state == 'expired')
        self.assertFalse(task.done())
        self.gone[7].set_result(True)
        await asyncio.wait_for(task, 2)
        self.assertFalse(self.host.asks)
        self.assertEqual([wire['reason'] for wire in self.link_frames if wire['t'] == 'answer'], ['agent_gone'])


    async def test_fresh_fingerprint_card_still_requires_passkey(self):
        from test_l1 import _ready

        approver = paired.Phone(self.host.st, with_passkey=True)
        session = _ready(self.host, approver, cid=42)
        session.sign_pub = self.host.st.sign_key(approver.did)
        task, old = await self.begin('rm -rf ~')
        self.assertTrue(old.require_passkey)
        self.host.ask_ttl = 2
        await self.until(lambda: old.review_state == 'expired')
        self.assertTrue((await self.renew(old))['ok'])
        fresh = await self.until(lambda: next((a for a in self.host.asks.values() if a.rid != old.rid), None))
        self.assertTrue(fresh.require_passkey)
        frame = self.host._ask_msg(fresh, session)
        without_passkey = approver.answer(frame, True)
        without_passkey.pop('fa')
        await self.host._answer(session, without_passkey)
        await asyncio.wait_for(task, 2)
        self.assertEqual([wire['reason'] for wire in self.link_frames if wire['t'] == 'answer'], ['verification_failed'])

    async def test_refresh_checks_for_newly_registered_secret_fragments(self):
        synthetic = 'wordmark-for-inventory-regression'
        task, old = await self.begin('printf ' + synthetic)
        session = self.host.sessions.pop(self.remote.cid)
        await self.until(lambda: old.review_state == 'expired')
        self.assertFalse(task.done())
        with mock.patch.dict(os.environ, {'SYNTHETIC_API_KEY': synthetic}):
            self.host.sessions[session.cid] = session
            await self.until(task.done)
            await task
        self.assertEqual([wire['reason'] for wire in self.link_frames if wire['t'] == 'answer'], ['invalid_display'])
        replacements = [frame for _, frame in self.sent if frame['t'] == 'ask' and frame['id'] != old.rid]
        self.assertEqual(replacements, [])

    async def test_signed_answer_committed_before_deadline_survives_delayed_waiter(self):
        task, old = await self.begin(ttl=1)
        answer = self.phone.answer(self.host._ask_msg(old, self.remote), True)
        await self.host._answer(self.remote, answer)
        # Advance the waiter side of the clock after the phone-side commitment.
        clock = SimpleNamespace(monotonic=lambda: old.deadline + .1, time=time.time)
        with mock.patch.object(list_approval, 'time', clock):
            await asyncio.wait_for(asyncio.gather(self.sign_native(), task), 2)
        self.assertEqual([wire['behavior'] for wire in self.link_frames if wire['t'] == 'answer'], ['allow'])
        self.assertEqual(old.review_state, 'executing')
        self.assertFalse(self.host.asks)

    async def test_explicit_withdrawal_ends_parked_waiter(self):
        from agentj import card_turn

        task, old = await self.begin()
        self.host.sessions.pop(self.remote.cid)
        await self.until(lambda: old.review_state == 'expired')
        self.assertFalse(task.done())
        self.assertTrue(card_turn.owner_said(self.host, '撤回那张卡'))
        await asyncio.wait_for(task, 2)
        self.assertFalse(self.host.asks)
        self.assertEqual([wire['reason'] for wire in self.link_frames if wire['t'] == 'answer'], ['authority_changed'])


class LocalLink(unittest.TestCase):
    setUp = link.PermissionLink.setUp
    frame = link.PermissionLink.frame
    answer = link.PermissionLink.answer
    call = link.PermissionLink.call

    def test_host_parks_only_identified_native_waiter(self):
        parked, old, parked_result = self.call('child', .07)
        ordinary, live, live_result = self.call('ordinary', .07)
        self.host.sendall((json.dumps({'t': 'park', 'id': old['id']}) + '\n').encode())
        ordinary.join(1)
        self.assertEqual(live_result[0]['behavior'], 'deny')
        self.assertEqual(self.frame(), {'t': 'cancel', 'id': live['id']})
        self.assertTrue(parked.is_alive())
        self.answer(old)
        parked.join(1)
        self.assertEqual(parked_result[0]['behavior'], 'allow')
