"""CLI card journeys, imported by test_autonomy_journeys_1219. Synthetic peers only."""
import _hermetic  # noqa: F401
import asyncio
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from agentj import approval_material, approvals, claude_children, cloud, library, names, provenance, wire
from agentj.browser_login import RequestPhone
from _p541_device import Phone
import test_ebcn_owner_turn_source as events
import test_f17
import test_p551_confirm_levels as levels


# Keep the same native process across turns. The actual CLI peer must be born after
# the Host's turn stamp, before there's any busy-board pin. Never shell out to a CLI.
_PARENT = """
import subprocess, sys
for line in sys.stdin:
    subprocess.run([sys.executable, '-I', '-c', sys.argv[1], sys.argv[2]], input=line, text=True, check=True)
"""
_PEER = """
import socket, sys
with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(8)
    sock.connect(sys.argv[1])
    sock.sendall(sys.stdin.buffer.readline())
    print(sock.makefile().readline().strip(), flush=True)
"""


_INTEGRATED = Path(__file__).with_name('test_owner_turn_cards_1219c.py').is_file()


def owner_card(op):
    """vr-provenance-owner-turn-1219c. Only the final assertion may xfail until integration."""
    def decorate(test):
        test.operation = op
        if not _INTEGRATED:
            return unittest.expectedFailure(test)
        return test
    return decorate


class OwnerCards(unittest.IsolatedAsyncioTestCase):
    note = events.OwnerTurnKeepsSource.note
    owner_turn = events.OwnerTurnKeepsSource.owner_turn
    tool = events.OwnerTurnKeepsSource.tool

    def setUp(self):
        fixture = levels.Base()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.harness()
        self.host, self.remote, self.phone, self.sent = fixture.host, fixture.s, fixture.phone, fixture.sent
        self.host.ask_ttl = 5
        self.remote.p33 = True
        self.remote.sign_pub = self.host.st.sign_key(self.remote.device)
        self.remote.login_phone = RequestPhone.from_session(self.host, self.remote)
        self.agent = self.host.agent
        self.agent.halting = False
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.file = Path.cwd().parent / 'draft.md'
        self.file.write_text('draft')
        self.cfg = dict(api='http://127.0.0.1:9', host_id='fixture', tenant=dict(slug='demo', name='Demo'),
                        linked_at=1, last_seq=0)
        cloud.write_cloud(self.host.st, self.cfg)

    async def asyncSetUp(self):
        await self.host.elevate.start()
        self.agent.proc = await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-c', _PARENT, _PEER, str(names.elevate_sock(self.host.st)),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.reap)
        self.addAsyncCleanup(self.host.elevate.stop)
        self.roster = self.agent.claude_children = claude_children.Roster(self.agent, self.agent.proc)
        self.note('system', subtype='init')
        self.send = await self.owner_turn('Check coverage, the list, volume ownership and the draft.', 'owner')
        approval_material.turn_start(self.host, self.send)
        self.assertIs(self.roster.send, self.send)
        self.assertTrue(self.roster.live())
        await asyncio.sleep(.08)  # cross the /proc start-time tick
        method = getattr(self, self._testMethodName)
        if hasattr(method, 'operation'):
            # unittest never treats a setup exception as an expected failure. The
            # wire, refusal, evidence and side-effect checks below are always hard.
            self.correct = await self.exercise(method.operation)

    async def reap(self):
        self.agent.proc.stdin.close()
        await self.agent.proc.wait()

    def request(self, op):
        if op == 'sudo':
            return dict(t='sudo', argv=['diskutil', 'enableOwnership', '/Volumes/Example'],
                        why='Enable volume file ownership', cwd=str(Path.cwd()))
        if op == 'fetch':
            return dict(t='files', op='fetch', path=str(self.file))
        fields = dict(op=op, source='demo')
        fields.update(dict(text='review', max_matches=5) if op == 'coverage' else dict(page_size=10))
        dest = dict(url=cloud.api_url(self.host.st, self.cfg) + '/v1/host/data',
                    channel=cloud.channel_of(self.host.st), host_id='fixture', tenant=self.cfg['tenant'])
        return dict(t='policy_cli', action='payment', params=dict(request=fields, destination=dest,
                    credits_max=library.price(fields), currency='Agent J credits'))

    async def exchange(self, op):
        req = self.request(op)
        self.sent.clear()
        proc = self.agent.proc
        proc.stdin.write(json.dumps(req).encode() + b'\n')
        await proc.stdin.drain()
        reply = asyncio.create_task(proc.stdout.readline())
        async with asyncio.timeout(7):
            while True:
                cards = [m for _, m in self.sent if m['t'] in ('ask', 'question', 'elev')]
                if cards or reply.done():
                    break
                await asyncio.sleep(.01)
            if not cards:
                return None, json.loads(await reply)
            self.assertFalse(reply.done())
            card, = cards
            self.assertEqual(card['t'], {'sudo': 'elev', 'fetch': 'question'}.get(op, 'ask'))
            if op == 'fetch':
                self.assertIn(str(self.file), card['qs'][0]['q'])
                msg = approvals.question_message(self.host.channel, self.remote.device, card['id'],
                                                 'answer', card['qs'], [[3]])
                obj = dict(t='q_answer', id=card['id'], pick=[[3]], sig=wire.b64u(self.phone.sk.sign(msg)))
            elif op == 'sudo':
                self.assertEqual(card['cmd'], 'diskutil enableOwnership /Volumes/Example')
                obj = test_f17.answer(self.phone, card, False)
            else:
                self.assertEqual(card['tool'], 'agentj data')
                self.assertEqual(json.loads(card['envelope']['details'].split('\n', 1)[1]), req['params'])
                self.assertIn('spend', card['envelope']['effects'])
                obj = Phone.answer(self.phone, card, False)
            await self.host._app(self.remote, obj)
            result = json.loads(await reply)
            self.assertEqual(result['why' if op == 'fetch' else 'result'], 'denied')
            return card, result

    async def exercise(self, op):
        cmd = {'fetch': f'files fetch {self.file}', 'sudo': 'sudo -- diskutil enableOwnership /Volumes/Example',
               'coverage': 'data coverage review', 'list': 'data list --source demo'}[op]
        self.tool(op, 'Bash', dict(command='agentj ' + cmd))
        with patch('agentj.elevate.run_sudo') as run:
            card, result = await self.exchange(op)
            run.assert_not_called()
        if op == 'fetch':
            # A signed question binds the path and choices. It has no review envelope.
            origin = self.send.approval_origin
            self.assertEqual((origin['channel'], origin['message_id'], origin['verified'], origin['suspicious']),
                             ('phone', self.send.turn, True, False))
            if card is None:
                self.assertTrue(result['ok'])
                self.assertEqual(Path(result['path']).read_text(), 'draft')
                return False
            self.assertFalse(result['ok'])
            self.assertFalse(list(Path.cwd().rglob('draft.md')))
            return True
        if op != 'sudo' and card is None:
            self.assertEqual(result, {'result': 'approved'})  # legacy ordinary ingress, no charge executed
            return False
        self.assertIsNotNone(card)
        src = card['envelope']['source']
        observed = (src['channel'], src['message_id'], src['verified'], src['suspicious'])
        if op == 'sudo' and observed == ('unknown', None, False, True):
            self.assertIn('credentials', card['envelope']['effects'])
            return False
        self.assertEqual(observed, ('phone', self.send.turn, True, False))
        self.assertNotIn('credentials', card['envelope']['effects'])
        return True

    @owner_card('coverage')
    def test_coverage_confirmation(self):
        self.assertTrue(self.correct, 'vr-provenance-owner-turn-1219c: missing coverage card')

    @owner_card('list')
    def test_list_confirmation(self):
        self.assertTrue(self.correct, 'vr-provenance-owner-turn-1219c: missing list card')

    @owner_card('sudo')
    def test_admin_source_and_effects(self):
        self.assertTrue(self.correct, 'vr-provenance-owner-turn-1219c: unknown admin source')

    @owner_card('fetch')
    def test_fetch_confirmation(self):
        self.assertTrue(self.correct, 'vr-provenance-owner-turn-1219c: missing file question')

    async def test_unknown_cannot_borrow_owner(self):
        self.send.source = provenance.normalize(None)
        await self.check_untrusted('unknown')

    async def test_friend_handoff_has_no_owner_authority(self):
        self.note('result')
        self.assertIsNone(self.host._friend_main(self.remote, 'Review the draft', 'Friend request'))
        self.send = self.agent.cur_send
        self.assertIs(type(self.send.source), provenance.HostFriend)
        self.assertFalse(self.send.approval_origin['verified'])
        self.roster.sent('friend', self.send)
        self.note('system', subtype='init', user_message_uuids=['friend'])
        self.note('user', uuid='friend', isReplay=True)
        approval_material.turn_start(self.host, self.send)
        await asyncio.sleep(.08)
        await self.check_untrusted('friend')

    async def check_untrusted(self, kind):
        with patch('agentj.elevate.run_sudo') as run:
            for op in ('fetch', 'coverage', 'list', 'sudo'):
                with self.subTest(source=kind, op=op):
                    self.assertIs(self.agent.cur_send, self.send)
                    self.assertEqual(provenance.turn_source(self.agent)['kind'], kind)
                    self.assertTrue(provenance.untrusted_turn(self.agent))
                    card, result = await self.exchange(op)
                    if op == 'fetch' and not _INTEGRATED:
                        self.assertEqual(result.get('why'), 'owner_turn_required')
                    else:
                        self.assertIn(result.get('result'), ('denied', 'refused'))
                    self.assertFalse(result.get('ok'))
                    if _INTEGRATED:
                        self.assertIsNone(card)
                    if card:
                        self.assertEqual(op, 'sudo')
                        self.assertFalse(card['envelope']['source']['verified'])
                        self.assertTrue(card['envelope']['source']['suspicious'])
                    self.assertFalse(list(Path.cwd().rglob('draft.md')))
            run.assert_not_called()
