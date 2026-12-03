"""Paid ticket IUrh: isolated real Host paths; no customer command or real sudo is run."""
import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
import secrets
import unittest

from agentj import approval_review, refusal_intent, wire
import test_p541_approval_review
import test_p414_vault


class TicketApproval(unittest.IsolatedAsyncioTestCase):
    setUp = test_p541_approval_review.Review.setUp
    asyncSetUp = test_p541_approval_review.Review.asyncSetUp
    open = test_p541_approval_review.Review.open
    stop = test_p541_approval_review.Review.stop

    COMMAND = 'ffprobe -v quiet original.mp4; git push --force origin synthetic'
    TRIGGER = 'git push --force'

    async def signed_uv(self, *, valid):
        task, ask = await self.open(self.COMMAND)
        frame = self.h._ask_msg(ask, self.s)
        self.assertTrue(frame['passkey_required'])
        obj = self.ph.answer(frame, True)
        if not valid:
            obj['fa']['id'] = wire.b64u(b'different-device-key')
        await self.h._app(self.s, obj)
        return task, ask, frame

    async def test_uv_correct_passes(self):
        task, _, _ = await self.signed_uv(valid=True)
        self.assertEqual((await task)['behavior'], 'allow')

    async def test_uv_rejected_assertion_ends_without_reoffering_card(self):
        task, ask, _ = await self.signed_uv(valid=False)
        self.assertTrue(ask.fut.done(), 'host left the same card waiting after rejecting an authenticated answer')
        result = await task
        self.assertEqual(result['reason'], 'verification_failed')
        self.assertFalse(self.agent.submit.called)
        done = next(frame for _, frame in self.sent if frame.get('t') == 'ask_done' and frame['id'] == ask.rid)
        self.assertEqual(done['why'], 'passkey_credential')
        self.assertFalse(any(frame.get('t') == 'answer_refused' and frame.get('ask') for _, frame in self.sent))

    async def test_signed_close_releases_waiter_without_review_turn(self):
        task, ask = await self.open(self.COMMAND)
        allow = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        eid = secrets.token_hex(16)
        obj = {'t':'approval_review', 'id':ask.rid, 'op':'dismiss', 'revision':ask.review_revision,
               'event_id':eid, 'envelope_sha256':ask.envelope_digest}
        message = '\n'.join((approval_review.REVIEW_CONTEXT, self.h.channel, self.ph.did, ask.rid, 'dismiss',
                            str(ask.review_revision), eid, ask.envelope_digest)).encode()
        obj['sig'] = wire.b64u(self.ph.sk.sign(message))
        await self.h._app(self.s, {**obj, 'sig':wire.b64u(b'invalid')})
        self.assertFalse(ask.fut.done())
        await self.h._app(self.s, obj)
        self.assertTrue(ask.fut.done(), 'the close did not reach the waiting tool')
        result = await task
        self.assertEqual(result['reason'], 'dismissed')
        self.assertFalse(self.agent.submit.called)
        await self.h._app(self.s, allow)
        self.assertEqual((await task)['behavior'], 'deny')
        self.assertIn('closed', refusal_intent.model_note(result, '').lower())

    async def test_device_can_report_incomplete_passkey_without_authorizing(self):
        task, ask = await self.open(self.COMMAND)
        event = test_p541_approval_review.Review.intent(self, ask, 'verify_failed')
        await self.h._app(self.s, event)
        result = await task
        self.assertEqual((result['behavior'], result['outcome']), ('deny', 'verification_failed'))
        self.assertFalse(self.agent.submit.called)
        frame = next(m for _, m in self.sent if m.get('t') == 'ask_done' and m['id'] == ask.rid)
        self.assertEqual(frame['why'], 'passkey_incomplete')

    async def test_protected_operand_is_the_trigger_in_a_compound_command(self):
        target = self.st.root / 'devices.json'
        task, ask = await self.open(f'cp clip.mp4 copy.mp4; touch {target}')
        frame = self.h._ask_msg(ask, self.s)
        self.assertEqual(frame['envelope'].get('confirmation_trigger'), str(target))
        await self.h._app(self.s, self.ph.answer(frame, False))
        self.assertEqual((await task)['outcome'], 'denied')

    async def test_trigger_is_the_matching_operation(self):
        task, ask = await self.open(self.COMMAND)
        frame = self.h._ask_msg(ask, self.s)
        self.assertEqual(frame['envelope'].get('confirmation_trigger'), self.TRIGGER)
        await self.h._app(self.s, self.ph.answer(frame, False))
        self.assertEqual((await task)['reason'], 'device')
        self.assertTrue(self.agent.submit.called)

    async def test_ticket_workloads_without_a_protected_operand_do_not_add_a_host_card(self):
        commands = (
            'ffprobe clip.mp4; ffmpeg -i clip.mp4 -frames:v 1 thumbnail.png',
            'cp clip.mp4 copy.mp4; mv copy.mp4 renamed.mp4',
            "sed -i 's/old/new/' process-video.sh",
            'curl -I https://example.invalid/public-video',
        )
        for command in commands:
            with self.subTest(command=command):
                result = await self.h.ask('shell_command', {'command':command}, _harness_permission=True)
                self.assertEqual(result['behavior'], 'allow')
                self.assertFalse(self.h.asks)

    async def test_expiry_is_neither_close_nor_failure(self):
        self.h.ask_ttl = 0.2
        task, _ = await self.open(self.COMMAND)
        result = await task
        self.assertEqual((result['reason'], result['outcome']), ('timeout', 'timeout'))
        self.assertFalse(self.agent.submit.called)

    async def test_existing_unresolved_refusal_is_typed_without_opening_card(self):
        res = await self.h.ask('shell_command', {'command':'nohup ' * 20 + 'ls'}, _harness_permission=True)
        self.assertEqual(res['reason'], 'unresolved_execution')
        self.assertEqual(res.get('outcome'), 'undecidable')
        self.assertIn('could not determine', refusal_intent.model_note(res, '').lower())
        self.assertFalse(self.h.asks)


class TicketSudo(test_p414_vault.CardRig):
    def test_no_prompt_command_error_does_not_look_like_wrong_password(self):
        root = Path(self.tmp.name)
        sudo = root / 'sudo-no-prompt'
        sudo.write_text('#!/bin/sh\nshift 5\nexec "$@"\n')
        sudo.chmod(0o700)
        result = test_p414_vault.elevate.run_sudo(
            ['sh', '-c', 'echo "Sorry, try again" >&2; exit 7'],
            bytearray(test_p414_vault.PW.encode()), str(root), 5, str(sudo))
        self.assertEqual((result['result'], result['code'], result.get('prompts')), ('done', 7, 0))

    def test_password_failure_closes_same_card_and_reports_why(self):
        async def scene():
            task = asyncio.create_task(self.host.elevate.request(self.req(('cp', 'clip.mp4', 'copy.mp4'))))
            card = await self.card()
            try:
                await self.host._app(self.s, test_p414_vault.sudo_answer(self.ph, card, test_p414_vault.OTHER.encode()))
                await asyncio.wait_for(asyncio.shield(task), 2)
                return task.result(), card
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        result, card = asyncio.run(scene())
        self.assertEqual(result['result'], 'bad_password')
        self.assertEqual(result['outcome'], 'verification_failed')
        self.assertEqual(self.done(card['id'])[-1]['why'], 'password_rejected')
        same = [o for _, o in self.sent if o.get('t') == 'elev' and o['id'] == card['id']]
        self.assertEqual({o['n'] for o in same}, {card['n']})

    def test_signed_admin_close_does_not_call_sudo_or_review(self):
        async def scene():
            task = asyncio.create_task(self.host.elevate.request(self.req()))
            card = await self.card()
            eid = secrets.token_hex(16)
            revision, digest = card['revision'], card['envelope_sha256']
            msg = approval_review.review_message(self.ch, self.ph.did, card['id'], 'dismiss', revision, eid, digest)
            await self.host._app(self.s, {'t':'approval_review', 'id':card['id'], 'op':'dismiss',
                'revision':revision, 'event_id':eid, 'envelope_sha256':digest,
                'sig':wire.b64u(self.ph.sk.sign(msg))})
            return await asyncio.wait_for(task, 2)
        result = asyncio.run(scene())
        self.assertEqual((result['result'], result['outcome']), ('dismissed', 'dismissed'))
        self.assertFalse((self.st.root / 'sudo-record.jsonl').exists())
        self.assertFalse(any(frame.get('t') == 'approval_questioned' for _, frame in self.sent))
