"""Host-owned Claude process, real socket peer and paired test session. No external services."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
import time
import sys
import unittest
from unittest.mock import patch

from agentj import approval_material, approvals, cloud, library, names, provenance, wire
from agentj.browser_login import RequestPhone
import test_p551_confirm_levels as levels
from _p541_device import Phone
from test_f17 import answer

# A long-lived native parent spawns a fresh caller only after Host starts the turn.
PARENT = """
import subprocess, sys
for line in sys.stdin:
    subprocess.run([sys.executable, '-I', '-c', sys.argv[1], sys.argv[2]], input=line, text=True, check=True)
"""
CALLER = """
import socket, sys
with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(7)
    sock.connect(sys.argv[1])
    sock.sendall(sys.stdin.buffer.readline())
    print(sock.makefile().readline().strip(), flush=True)
"""


@unittest.skipUnless(sys.platform.startswith('linux'), 'kernel peer fixture')
class Cards(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = levels.Base()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.harness()
        self.h, self.s, self.phone, self.sent = f.host, f.s, f.phone, f.sent
        self.h.ask_ttl = 4
        self.s.p33 = True
        self.s.sign_pub = self.h.st.sign_key(self.s.device)
        self.s.login_phone = RequestPhone.from_session(self.h, self.s)
        self.a = self.h.agent
        self.a.submit = lambda s: setattr(self.a, 'cur_send', s)
        self.file = Path.cwd().parent / 'Cloud' / 'draft.md'
        self.file.parent.mkdir()
        self.file.write_text('draft')
        self.cfg = {'api': 'http://127.0.0.1:9', 'host_id': 'fixture', 'tenant': {'slug': 'demo', 'name': 'Demo'},
                    'linked_at': 1, 'last_seq': 0}
        cloud.write_cloud(self.h.st, self.cfg)

    async def asyncSetUp(self):
        await self.h.elevate.start()
        self.a.proc = await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-c', PARENT, CALLER, str(names.elevate_sock(self.h.st)),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.reap)
        self.addAsyncCleanup(self.h.elevate.stop)
        await self.h._app(self.s, {'t': 'msg', 'text': '用点数查'})
        self.send = self.a.cur_send
        approval_material.turn_start(self.h, self.send)
        await asyncio.sleep(.08)

    async def reap(self):
        self.a.proc.stdin.close()
        await self.a.proc.wait()

    def data(self, op):
        fields = {'op': op, 'source': 'demo'}
        fields.update({'text': 'review', 'max_matches': 5} if op == 'coverage' else {'page_size': 10})
        dest = dict(url=cloud.api_url(self.h.st, self.cfg) + '/v1/host/data', channel=cloud.channel_of(self.h.st),
                    host_id='fixture', tenant=self.cfg['tenant'])
        return dict(t='policy_cli', action='payment', params=dict(request=fields, destination=dest,
                    credits_max=library.price(fields), currency='Agent J credits'))

    def sudo(self):
        return dict(t='sudo', argv=['diskutil', 'enableOwnership', '/Volumes/Example'],
                    why='Enable volume file ownership', cwd=os.getcwd())

    def files(self):
        return dict(t='files', op='fetch', path=str(self.file))

    async def request(self, req, expected=None, approve=False):
        proc = self.a.proc
        self.sent.clear()
        proc.stdin.write(json.dumps(req).encode() + b'\n')
        await proc.stdin.drain()
        reply = asyncio.create_task(proc.stdout.readline())
        for _ in range(400):
            await asyncio.sleep(.01)
            cards = [m for _, m in self.sent if m['t'] in ('ask', 'question', 'elev')]
            if cards or reply.done():
                break
        if cards and not expected and cards[0]['t'] == 'elev':
            await self.h._app(self.s, answer(self.phone, cards[0], False))
            await asyncio.wait_for(reply, 3)
        self.assertEqual([m['t'] for m in cards], [expected] if expected else [])
        if cards:
            self.assertFalse(reply.done())
            card, = cards
            if expected == 'question':
                self.assertIn(str(self.file), card['qs'][0]['q'])
                picks = [[1 if approve else 3]]
                msg = approvals.question_message(self.h.channel, self.s.device, card['id'], 'answer', card['qs'], picks)
                obj = dict(t='q_answer', id=card['id'], pick=picks, sig=wire.b64u(self.phone.sk.sign(msg)))
            else:
                env = card['envelope']
                src = env['source']
                self.assertEqual((src['message_id'], src['verified'], src['suspicious']), (self.send.turn, True, False))
                if expected == 'ask':
                    self.assertEqual('agentj data', card['tool'])
                    self.assertIn('spend', env['effects'])
                    self.assertEqual(json.loads(env['details'].split('\n', 1)[1]), req['params'])
                    obj = Phone.answer(self.phone, card, approve)
                else:
                    self.assertNotIn('credentials', env['effects'])
                    self.assertEqual(card['cmd'], 'diskutil enableOwnership /Volumes/Example')
                    obj = answer(self.phone, card, False)
            await self.h._app(self.s, obj)
        return json.loads(await asyncio.wait_for(reply, 3))

    async def test_paid_queries_wait_for_signed_decision(self):
        for op, approved in [('list', True), ('coverage', False)]:
            result = await self.request(self.data(op), 'ask', approved)
            self.assertEqual(result['result'], 'approved' if approved else 'denied')

    async def test_sudo_before_busy_board_pin(self):
        with patch('agentj.elevate.run_sudo') as run:
            result = await self.request(self.sudo(), 'elev')
            self.assertEqual(result['result'], 'denied')
            run.assert_not_called()

    async def test_file_choice_even_in_harness_mode(self):
        self.assertEqual((await self.request(self.files(), 'question'))['why'], 'denied')
        self.assertFalse(list(Path.cwd().rglob('draft.md')))
        result = await self.request(self.files(), 'question', True)
        self.assertEqual(Path(result['path']).read_text(), 'draft')

    async def test_unknown_friend_and_revoked_never_get_owner_cards(self):
        for source in (provenance.normalize(None), provenance.HostFriend(kind='friend_task'), provenance.phone()):
            self.send.source = source
            if source == provenance.phone():
                self.send.state = 'cancelled'
            for req in (self.data('coverage'), self.files(), self.sudo()):
                with self.subTest(source=source['kind'], tool=req['t']):
                    result = await self.request(req)
                    self.assertNotEqual(result.get('result'), 'approved')
                    self.assertFalse(result.get('ok'))

    async def test_stale_desktop_record_and_sandbox_cannot_issue(self):
        from agentj import codex_procs
        self.a.research = True
        for req in (self.sudo(), self.files(), self.data('list')):
            await self.request(req)
        self.a.research = False
        self.a.cur_send = None
        self.a.session = dict(pid=self.a.proc.pid, procStart=codex_procs.start_token(self.a.proc.pid))
        self.h.desktop_turn = self.send.turn
        for src in (provenance.normalize(None), provenance.HostFriend(kind='friend_task')):
            self.a.native_source = src
            for req in (self.sudo(), self.files(), self.data('list')):
                result = await self.request(req)
                self.assertNotIn(result.get('result'), ('approved', 'done'))
                self.assertFalse(result.get('ok'))

    async def test_unproved_caller_with_terminal_label(self):
        self.a.cur_send = None
        self.a.native_source = provenance.terminal()
        await self.request(self.sudo())

    async def test_cancel_while_card_is_open(self):
        import test_f17
        test_f17.enroll(self.h.st, self.phone)
        self.assertTrue(self.h.st.set_passkey(self.phone.pub, test_f17.pk_record(self.phone.auth), peer_ok=True))
        orig = self.h._app
        async def revoke(*args):
            self.send.state = 'cancelled'
            return await orig(*args)
        self.h._app = revoke
        state = self.send.state
        self.assertEqual((await self.request(self.data('list'), 'ask', True))['result'], 'denied')
        self.send.state = state
        self.assertFalse((await self.request(self.files(), 'question', True)).get('ok'))
        self.assertFalse(list(Path.cwd().rglob('draft.md')))
        self.send.state = state
        with patch('agentj.elevate.run_sudo') as run, patch(__name__ + '.answer',
                side_effect=lambda ph, card, _: test_f17.answer(ph, card, True, 'dummy')):
            self.assertEqual((await self.request(self.sudo(), 'elev'))['why'], 'authority_changed')
            run.assert_not_called()

    async def test_shared_mac_payment(self):
        await self.shared_mac(self.data('list'), 'ask')

    async def test_shared_mac_sudo(self):
        await self.shared_mac(self.sudo(), 'elev')

    async def test_shared_mac_file(self):
        await self.shared_mac(self.files(), 'question')

    async def shared_mac(self, req, expected):
        from agentj.core import process_evidence
        from agentj import shared
        from test_0311_switch_peer import darwin_rows
        a, pid = self.a, self.a.proc.pid
        a.session = dict(pid=pid, procStart=darwin_rows(pid)[2], sessionId='fixture')
        a.host, a.phone_turn, a.native_source, a.transcript = self.h, True, provenance.phone(), 'fixture'
        a.bg_known, a.bg_live = (pid, a.session['procStart']), {}
        a.native_request = SimpleNamespace(send=self.send, created_at=time.time())
        a._pending_phone_record = lambda: a.native_request
        a.read_transcript = lambda: setattr(a, 'phone_seen', True)
        a.observe_phone_delivery = shared.SharedClaudeAgent.observe_phone_delivery.__get__(a)
        self.h._nonowner_floor = time.time() - 10
        mac = SimpleNamespace(platform='darwin')
        with patch.object(process_evidence, 'darwin_row', darwin_rows), patch.object(process_evidence, 'sys', mac), \
                patch.object(approval_material, 'sys', mac), patch.object(shared, 'sys', mac):
            approval_material.turn_start(self.h, self.send)
            await asyncio.sleep(.08)
            a.phone_seen = False
            await self.request(req, expected)
            self.assertTrue(a.phone_seen)

    async def test_file_receipt_checks_revocation_and_original_owner(self):
        from agentj import card_turn
        orig, old = self.h._app, self.send.approval_origin
        for change in ('withdraw', 'rebind', 'next'):
            async def update(*args):
                if change == 'withdraw':
                    self.assertTrue(card_turn.owner_said(self.h, '取消这张卡'))
                elif change == 'rebind':
                    self.send.approval_origin = {}
                else:
                    self.a.cur_send = SimpleNamespace(source=provenance.system())
                return await orig(*args)
            self.h._app = update
            self.send.approval_origin = old
            result = await self.request(self.files(), 'question', True)
            if change == 'next':
                self.assertEqual(Path(result['path']).read_text(), 'draft')
            else:
                self.assertFalse(result.get('ok'))
                self.assertFalse(list(Path.cwd().rglob('draft.md')))

    async def test_socket_cannot_claim_internal_import_or_start_service(self):
        self.send.source = provenance.system()
        result = await self.request(self.files())
        self.assertFalse(result.get('ok'))
        self.assertFalse(list(Path.cwd().rglob('draft.md')))
        result = await self.request(dict(self.sudo(), argv=['agentj', 'service', 'start']))
        self.assertEqual(result['why'], 'agentj_service')
