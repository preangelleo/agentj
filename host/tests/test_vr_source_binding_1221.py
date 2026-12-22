"""Real local socket and signed test phone only. No privileged command runs."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from agentj import compose, elevate, provenance, serve, shared_turn_origin
import test_owner_turn_cards_1219c as cards
import test_p262_done_notify as notifications


@unittest.skipUnless(sys.platform.startswith('linux'), 'kernel socket peer')
class Sudo(unittest.IsolatedAsyncioTestCase):
    setUp = cards.Cards.setUp
    asyncSetUp = cards.Cards.asyncSetUp
    reap = cards.Cards.reap

    async def preflight(self, respond=None):
        self.sent.clear()
        request = dict(t='sudo', argv=['id', '-u'], why='检查主机管理员身份', cwd=os.getcwd())
        self.a.proc.stdin.write(json.dumps(request).encode() + b'\n')
        await self.a.proc.stdin.drain()
        reply = asyncio.create_task(self.a.proc.stdout.readline())
        for _ in range(400):
            if reply.done():
                return None, json.loads(reply.result())
            frames = [msg for _, msg in self.sent if msg['t'] == 'elev']
            if frames:
                card, = frames
                self.assertFalse(reply.done())
                if respond:
                    await respond(card, reply)
                else:
                    await self.h._app(self.s, cards.answer(self.phone, card, False))
                return card, json.loads(await asyncio.wait_for(reply, 3))
            await asyncio.sleep(.01)
        self.fail('missing sudo response')

    def parallel_codex(self):
        self.a.kind = 'codex'
        self.a.busy_scope = lambda: 'codex:fixture'
        self.a.turn_done = asyncio.Event()
        self.a._child_source_proc = self.a.proc
        self.a._phone_child_turns = {'parallel'}
        self.assertEqual(provenance.turn_source(self.a), provenance.phone())

    async def test_codex_phone_with_parallel_thread_waits_for_phone(self):
        self.parallel_codex()
        with patch.object(elevate, 'run_sudo') as run, patch.object(
                self.h.elevate.grants, 'auto', side_effect=AssertionError('unexpected grant lookup')):
            card, result = await self.preflight()
            self.assertEqual(result['result'], 'denied', result.get('why'))
            self.assertEqual(card['cmd'], 'id -u')
            origin = card['envelope']['source']
            self.assertEqual((origin['channel'], origin['message_id']), ('phone', self.send.turn))
            self.assertTrue(origin['verified'])
            self.assertFalse(card.get('grant'))
            self.assertFalse(card['helper_uv'])
            self.assertNotIn('v', card)
            run.assert_not_called()

    async def test_single_use_never_looks_up_or_offers_grants(self):
        self.parallel_codex()
        with patch.object(self.h.elevate.grants, 'auto') as lookup, \
                patch.object(self.h.elevate.grants, 'offer') as offer, \
                patch.object(self.h.elevate, 'helper_devices') as helpers:
            card, result = await self.preflight()
            self.assertIsNotNone(card)
            self.assertEqual(result['result'], 'denied')
            lookup.assert_not_called()
            offer.assert_not_called()
            helpers.assert_not_called()

    async def test_single_use_requires_signed_phone_input(self):
        import test_f17
        self.parallel_codex()
        test_f17.enroll(self.h.st, self.phone)
        self.assertTrue(self.h.st.set_passkey(self.phone.pub, test_f17.pk_record(self.phone.auth), peer_ok=True))
        with patch.object(elevate, 'run_sudo', return_value=dict(result='done', code=0, prompts=1)) as run:
            async def respond(card, reply):
                signed = cards.answer(self.phone, card, True, 'fixture')
                await self.h._app(self.s, dict(signed, sig=''))
                await self.h._app(self.s, {k: v for k, v in signed.items() if k not in ('epk', 'ct')})
                self.assertFalse(reply.done())
                run.assert_not_called()
                await self.h._app(self.s, signed)
            _, result = await self.preflight(respond)
            self.assertEqual(result['result'], 'done')
            self.assertEqual(run.call_count, 1)

    async def test_replaced_harness_invalidates_single_use_card(self):
        import test_f17
        self.parallel_codex()
        test_f17.enroll(self.h.st, self.phone)
        self.assertTrue(self.h.st.set_passkey(self.phone.pub, test_f17.pk_record(self.phone.auth), peer_ok=True))
        with patch.object(elevate, 'run_sudo', return_value=dict(result='done', code=0, prompts=1)) as run:
            async def respond(card, reply):
                with patch.object(self.a, 'proc', None):
                    await self.h._app(self.s, cards.answer(self.phone, card, True, 'fixture'))
                    await asyncio.wait_for(asyncio.shield(reply), 3)
            _, result = await self.preflight(respond)
            self.assertEqual(run.call_count, 0)
            self.assertEqual(result.get('why'), 'authority_changed')

    async def test_cancelled_request_explains_no_card(self):
        self.send.state = 'cancelled'
        card, result = await self.preflight()
        self.assertIsNone(card)
        self.assertEqual(result['result'], 'refused')
        self.assertIn('取消', elevate._say(result))


class Refusal(unittest.TestCase):
    def test_legacy_refusal_is_readable(self):
        self.assertIn('没有发卡', elevate._say(dict(result='refused', why='group_source')))


class Delivery(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = notifications.hbtests.SharedClaude.asyncSetUp

    async def test_queue_labels_only_host_completion_as_system(self):
        for send, expected in (
                (notifications.done.CompletionSend(1, 'status', ['job']), ('system', 'owner')),
                (compose.Send('external', 'id', 2, by='background_done'), ('unknown', 'group'))):
            send.source = provenance.normalize(None)
            send.background_done_ids = ['job']
            page = {'src': {}, 'end': 'open'}
            self.host.hist.get.return_value = page
            serve.Host.queue_pending(self.host, send)
            self.assertEqual((page['src']['source_kind'], page['src']['source_role']), expected)
            self.assertFalse(provenance.unattended_send(send))

    def test_only_notifier_batches_override_the_wire_sender(self):
        source = provenance.normalize(None)
        notice = notifications.done.CompletionSend(1, 'status', ['job'])
        notice.source = source
        self.assertEqual(provenance.delivery_source(notice, source), source)
        notice.host_notification = True
        self.assertEqual(provenance.delivery_source(notice, source), provenance.system())
        self.assertEqual(notice.source, source)
        del notice.background_done_ids
        self.assertEqual(provenance.delivery_source(notice, source, queued=True), source)
        ordinary = compose.Send('external', 'id', 2, by='background_done')
        ordinary.host_notification = True
        ordinary.background_done_ids = ['job']
        self.assertEqual(provenance.delivery_source(ordinary, source), source)

    async def test_completion_batch_sender_and_readback(self):
        f = notifications.Completion()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.finish('run:one')
        f.finish('run:two')
        send = f.n.tick(now=1000)
        self.assertEqual(len(send.background_done_ids), 2)
        self.assertFalse(provenance.unattended_send(send))
        self.assertFalse(getattr(send, 'owner_chain', None))
        self.a.cur_send = send
        task = asyncio.create_task(self.a.turn(send.text))
        try:
            for _ in range(100):
                if self.sent:
                    break
                await asyncio.sleep(.01)
            (text, source), = self.sent
            addr = self.a.session['messagingSocketPath']
            envelope = provenance.envelope(addr, text, source)
            self.assertIn('from-name="' + provenance.SYSTEM + '" source-kind="system" source-role="owner"',
                          envelope.splitlines()[0])
            self.assertEqual(self.a._pending_envelope, envelope)
            out = await self.a.hook_event(dict(hook_event_name='UserPromptSubmit', session_id=self.sid, prompt=envelope))
            self.assertIn(provenance.hook_context(provenance.system()), out['hookSpecificOutput']['additionalContext'])
            att = self.a.native_request
            row = dict(sessionId=self.sid, isMeta=True, origin=dict(kind='peer', msg_id=att.record_id))
            row.update(type='user', timestamp=datetime.now(timezone.utc).isoformat())
            shared_turn_origin.received(self.a, row, envelope)
            self.assertTrue(att.received)
            shared_turn_origin.delivered(self.a, row, envelope)
            self.assertTrue(att.consumed)
            self.assertFalse(provenance.owner_speaking(self.a))
            self.assertIsNone(provenance.unattended_turn(self.a))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
