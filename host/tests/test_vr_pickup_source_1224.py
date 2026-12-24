"""vr-cloud-pickup-source-1224: a signed / fingerprint-confirmed card never fails because its source is unknown.

The host is a tunnel: a pickup card depends on the card (still open), the recipient (registered when the card was made,
pairing unchanged), the nonce and the fingerprint, never on who or what started the turn. A refusal names its real
reason. Real Host, real sealed controller and real WebAuthn assertions; synthetic values and a temporary HOME only.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import test_p541_special as fixture
from _p541_device import Phone
from test_f17 import answer, enroll
from test_l1 import _ready
from test_p57_passkey import Authenticator
from test_p73_secret import fa_out

from agentj import approval_material, approval_review, card_turn, elevate, provenance
from agentj.core import process_evidence

NOT_FOUND = ('找不到是谁发起的', '无法核证这条外部材料是谁发起的')


class Base(unittest.TestCase):
    setUp = fixture.Special.setUp
    messages = fixture.Special.messages
    pickup = fixture.Special.pickup
    wait_card = fixture.Special.wait_card

    async def open(self, session, phone, card, **change):
        await self.host._app(session, {'t': 'secret_out_open', 'id': card['id'], 'n': card['n'],
                                       'fa': fa_out(phone.auth, phone, card), **change})

    def whys(self):
        return [m['why'] for m in self.messages('secret_out_err')]

    async def picked(self, card):
        await self.open(self.sa, self.a, card)
        self.assertEqual(self.whys(), [])
        self.assertEqual([m['id'] for m in self.messages('secret_out_val')], [card['id']])
        self.assertNotIn(card['id'], self.host.elevate.out.cards)
        await asyncio.sleep(.02)


class OwnerPicksUp(Base):
    """Acceptance 1: the three source situations all deliver after a real fingerprint."""

    def test_source_not_found(self):
        async def run():
            with approval_review.origin_scope({}):
                card = await self.pickup()
            self.mutate_turn()
            await self.picked(card)
        asyncio.run(run())

    def mutate_turn(self):
        self.host.agent.phone_turn = True
        self.host.agent.cur_send = SimpleNamespace(approval_origin=None)

    def test_source_recorded_as_unverified_material(self):
        async def run():
            origin = approval_material._unknown({'session': str(self.host.hist.epoch)}, 'pickup_lineage_unverified')
            with approval_review.origin_scope(origin):
                card = await self.pickup()
            await self.picked(card)
        asyncio.run(run())

    def test_source_is_a_system_message(self):
        async def run():
            turn = self.host.hist_add({'k': 'heartbeat', 'name': 'Agent J', 'text': '定时巡检'}, '', 'done')
            origin = approval_review.remember(self.host, turn, provenance.system())
            with approval_review.origin_scope(origin):
                card = await self.pickup()
            await self.picked(card)
        asyncio.run(run())

    def test_turn_that_asked_has_ended(self):
        async def run():
            for origin in (None, {}, {**approval_review.snapshot(self.host), 'verified': False, 'suspicious': True,
                                      'channel': 'support'}):
                with self.subTest(origin=origin and 'external' or origin):
                    self.sent.clear()
                    if origin is None:
                        card = await self.pickup()
                    else:
                        with approval_review.origin_scope(origin):
                            card = await self.pickup()
                    self.mutate_turn()
                    self.host.task_epoch = 'next-task'
                    await self.picked(card)
        asyncio.run(run())

    def test_agent_switched_after_the_card(self):
        async def run():
            card = await self.pickup()
            self.host.agent = SimpleNamespace(kind='other')
            await self.picked(card)
        asyncio.run(run())


class Refusals(Base):
    """Acceptance 2: the checks stay, and each refusal says what happened."""

    async def refused(self, card, why, *, session=None, phone=None, still_open=True, **change):
        await self.open(session or self.sa, phone or self.a, card, **change)
        self.assertEqual(self.messages('secret_out_val'), [])
        self.assertEqual(self.whys(), [why])
        self.assertEqual(card['id'] in self.host.elevate.out.cards, still_open)
        self.host.elevate.out.end_all('stopped')
        await asyncio.sleep(.02)

    def test_wrong_fingerprint(self):
        async def run():
            card = await self.pickup()
            other = Authenticator()                       # another key that claims this device's credential id
            fa = {**fa_out(other, self.a, card), 'id': card['fa']}
            await self.refused(card, 'passkey', fa=fa)
        asyncio.run(run())

    def test_replayed_nonce(self):
        async def run():
            card = await self.pickup()
            c = self.host.elevate.out.cards[card['id']]
            c['nonce'] = 'f' * 32
            await self.refused(card, 'replay')
        asyncio.run(run())

    def test_expired(self):
        async def run():
            card = await self.pickup()
            self.host.elevate.out.cards[card['id']]['deadline'] = time.monotonic() - 1
            await self.refused(card, 'expired')
        asyncio.run(run())

    def test_expired_and_already_cleared(self):
        async def run():
            card = await self.pickup()
            c = self.host.elevate.out.cards[card['id']]
            self.host.elevate.out._end(c, 'expired')
            await self.refused(card, 'expired', still_open=False)
        asyncio.run(run())

    def test_already_handled(self):
        async def run():
            for result in ('picked', 'declined', 'stopped', 'unknown'):
                with self.subTest(result=result):
                    self.sent.clear()
                    card = await self.pickup()
                    self.host.elevate.out._end(self.host.elevate.out.cards[card['id']], result)
                    await self.refused(card, 'gone', still_open=False)
        asyncio.run(run())

    def test_paired_after_the_card(self):
        async def run():
            card = await self.pickup()
            late = enroll(self.st, Phone(self.st, name='C'))
            session = _ready(self.host, late, cid=13)
            await self.refused(card, 'pairing', session=session, phone=late)
        asyncio.run(run())

    def test_pairing_key_replaced(self):
        async def run():
            card = await self.pickup()
            real = self.st.sign_key
            with mock.patch.object(self.st, 'sign_key',
                                   side_effect=lambda d: b'replaced-key' if d == self.a.did else real(d)):
                await self.refused(card, 'pairing')
        asyncio.run(run())

    def test_no_fingerprint_registered(self):
        async def run():
            card = await self.pickup()
            real = self.st.passkey_of_device
            with mock.patch.object(self.st, 'passkey_of_device',
                                   side_effect=lambda d: None if d == self.a.did else real(d)):
                await self.refused(card, 'no_passkey')
        asyncio.run(run())

    def test_answer_without_a_fingerprint_is_not_called_a_failed_fingerprint(self):
        async def run():
            card = await self.pickup()
            await self.host._app(self.sa, {'t': 'secret_out_open', 'id': card['id'], 'n': card['n']})
            self.assertEqual((self.messages('secret_out_val'), self.whys()), ([], ['shape']))
            self.host.elevate.out.end_all('stopped')
            await asyncio.sleep(.02)
        asyncio.run(run())

    def test_card_under_question(self):
        async def run():
            card = await self.pickup()
            await self.host._app(self.sa, fixture.intent(self.a, card, 'question'))
            fresh = self.messages('approval_review_result')[-1]['ask']
            await self.refused(fresh, 'questioned')
        asyncio.run(run())

    def test_owner_withdrew_the_card(self):
        async def run():
            card = await self.pickup()
            self.assertTrue(card_turn.owner_said(self.host, '撤回那张卡'))
            await self.refused(card, 'gone')
        asyncio.run(run())

    def test_second_open_after_the_value_left_says_handled(self):
        async def run():
            card = await self.pickup()
            await self.open(self.sa, self.a, card)
            await self.open(self.sb, self.b, card)
            self.assertEqual(len(self.messages('secret_out_val')), 1)
            self.assertEqual(self.whys(), ['gone'])
            await asyncio.sleep(.02)
        asyncio.run(run())


class SignedAdminCard(Base):
    """The same rule for the password cards: an unknown source does not void what the owner signed."""

    def test_sudo_card_from_an_unknown_source_runs_after_its_turn(self):
        async def run(origin):
            calls = []

            async def execute(c, session, obj, signed, nonce, priv):
                calls.append(c['id'])
                c['busy'] = False
                self.host.elevate._finish(c, {'result': 'done', 'code': 0, 'stdout': '', 'stderr': ''})
            self.host.elevate._execute = execute
            spec = elevate.norm_sudo({'argv': ['/usr/bin/true'], 'why': '核对管理员操作'})
            with approval_review.origin_scope(origin):
                task = asyncio.create_task(self.host.elevate.request(spec))
                card = await self.wait_card('elev')
            self.host.desktop_turn += 1                        # the turn that asked is over; a later one runs
            await self.host._app(self.sa, answer(self.a, card, True, 'synthetic-password'))
            self.assertEqual(self.messages('elev_refused'), [])
            self.assertEqual((await asyncio.wait_for(task, 2))['result'], 'done')
            self.assertEqual(calls, [card['id']])
            self.sent.clear()

        async def every():
            await run({})
            await run(approval_material._unknown({}, 'unverified_tool_material'))
            await self.host.elevate.stop()
        asyncio.run(every())


class CardSource(Base):
    """Goal 4 / 5: the original message when the host has it, nothing when it does not."""

    def test_unknown_source_carries_no_alarm_text(self):
        async def run():
            for origin in ({}, approval_material._unknown({}, 'pickup_lineage_unverified')):
                with approval_review.origin_scope(origin):
                    card = await self.pickup()
                source = card['envelope']['source']
                self.assertEqual((source['text'], source['message_id']), ('', None))
                shown = json.dumps(card, ensure_ascii=False)
                for text in NOT_FOUND:
                    self.assertNotIn(text, shown)
                self.assertEqual((card['name'], card['purpose']), ('TEST_ITEM', '取回自己的链接'))
                self.assertEqual(card['envelope']['action'], '取回自己的链接')
                self.assertEqual(card['envelope_sha256'], approval_review.digest(card['envelope']))
            self.host.elevate.out.end_all('stopped')
            await asyncio.sleep(.02)
        asyncio.run(run())

    def test_owner_message_survives_a_web_read_in_the_same_turn(self):
        """Root cause A: PostToolUse of curl / a web tool replaced the owner's record with 「通道未记录」."""
        async def run():
            owner = approval_review.snapshot(self.host)
            self.assertTrue(owner['verified'])
            event = {'session_id': 's', 'tool_name': 'Bash', 'tool_use_id': 'tool-1',
                     'tool_input': {'command': 'curl -s https://example.test/list'}}
            approval_material.observe(self.host, self.host.agent, {**event, 'hook_event_name': 'PreToolUse'})
            approval_material.observe(self.host, self.host.agent,
                                      {**event, 'hook_event_name': 'PostToolUse', 'tool_response': 'synthetic'})
            self.assertEqual(approval_review.snapshot(self.host)['material_unknown'], 'unverified_tool_material')
            card = await self.pickup()
            source = card['envelope']['source']
            self.assertEqual([source[k] for k in ('channel', 'text', 'message_id', 'sender', 'time')],
                             [owner[k] for k in ('channel', 'text', 'message_id', 'sender', 'time')])
            self.assertFalse(source['verified'], 'the display never restores owner authority')
            await self.host._app(self.sa, fixture.intent(self.a, card, 'question'))
            again = self.messages('approval_review_result')[-1]['ask']
            self.assertEqual(again['envelope']['source']['text'], owner['text'])
            await self.host._app(self.sa, fixture.intent(self.a, again, 'reopen'))
            await self.picked(self.messages('approval_review_result')[-1]['ask'])
        asyncio.run(run())


@unittest.skipUnless(sys.platform.startswith('linux'), 'uses real Linux Unix-socket peer credentials')
class QuotedReply(Base):
    """Root cause B: a reply that quotes outside material, whose CLI process outlives a turn boundary."""

    def test_real_cli_socket_after_a_turn_boundary(self):
        async def run():
            path = self.st.root / 'pickup.sock'
            server = await asyncio.start_unix_server(self.host.elevate.on_client, path=str(path))
            frame = json.dumps({'t': 'secret_out', 'name': 'TEST_ITEM', 'purpose': 'Synthetic pickup',
                                'kind': 'text', 'value': 'synthetic-pickup-value'}) + '\n'
            client = ('import socket,sys; s=socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); '
                      's.sendall(sys.argv[2].encode()); print(s.makefile().readline(), end="")')
            parent = ('import subprocess,sys; sys.stdin.readline(); '
                      'sys.exit(subprocess.call([sys.executable, "-c", *sys.argv[1:]]))')
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-c', parent, client, str(path), frame, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                mail = self.host.hist_add({'k': 'email', 'name': 'guest', 'text': 'Synthetic outside mail'}, '', 'done')
                reply = self.host.hist_add({'k': 'phone', 'name': '你', 'text': '把链接发给我',
                                            'quote': {'id': mail['id']}}, '', 'done')
                self.host.desktop_turn = reply['id']
                origin = approval_review.remember(self.host, reply, provenance.phone())
                self.assertTrue(origin['suspicious'])
                self.host.agent.session = {'pid': proc.pid, 'procStart': process_evidence.row(proc.pid)[2]}
                self.host.agent.phone_turn = False
                self.host._nonowner_floor = 0
                self.host._nonowner_spans = [(process_evidence.now() - 1, None)]     # the turns overlapped
                out, err = await asyncio.wait_for(proc.communicate(b'go\n'), 10)
                self.assertEqual(json.loads(out)['result'], 'sent', err.decode())
                card = self.messages('secret_out')[-1]
                source = card['envelope']['source']
                self.assertNotEqual(source.get('role'), 'unknown_external', 'an unproven caller is not outside material')
                self.assertEqual(source['text'], '')                                 # nor is it claimed to be the owner's
                await self.picked(card)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                self.host.elevate.out.end_all('stopped')
                server.close()
                await server.wait_closed()
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
