"""Offline replay of the three owner inputs, native tools and actual dispatch admission."""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from email.parser import Parser
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_0313_dispatch_binding as binding
import test_remove_interceptor_1220 as replay
from agentj import approval_level, approval_offlist, approval_review, approvals, compose, mail, provenance, same_owner
from test_autonomy_journeys_1219 import DISPATCH

AUTHOR = 'owner@example.test'
FID = 'e' * 16
TEXT = 'Write the repair brief, dispatch it, then remove the draft.'


def owner_mail(server='mail.example.test', verdict='pass'):
    config = mail.blank_config()
    config.update(enabled=True, address='agent@example.test', allow=[dict(addr=AUTHOR, role='owner')],
                  auth='standard', auth_servid=server)
    message = Parser().parsestr(f'From: {AUTHOR}\nTo: agent@example.test\nSubject: Repair\n'
                                f'Authentication-Results: mail.example.test; dmarc={verdict} header.from=example.test\n\n{TEXT}')
    return mail.owner_source(mail.judge(message, config, []), servid=server)


def incoming(case, channel):
    host = case.host
    if channel == 'same_owner':
        svc = SimpleNamespace(host=host, guards=SimpleNamespace(row=lambda *_: {'state': 'claimed'}))
        relation = same_owner.SameOwner(svc)
        relation.active = lambda fid: fid == FID and case.connected
        relation.row = lambda fid: {'token': case.generation}
        case.connected, case.generation = True, 'generation-1'
        old = host.peers
        host.peers = SimpleNamespace(same_owner=relation, answer=Mock(return_value=False),
                                     xfer=SimpleNamespace(begin_execution=Mock(), end_execution=Mock(), broker=None))
        case.addCleanup(setattr, host, 'peers', old)
        page = host.hist_add(dict(k='task', via='same-owner', friend=FID, mid='fixture', text=TEXT))
        send = same_owner.ForwardSend(relation, FID, case.generation, page['id'], TEXT, data={'mid': 'fixture'})
        send.delivery_allowed = lambda: case.connected and case.generation == send.token
    else:
        source = provenance.wechat_owner() if channel == 'wechat' else owner_mail()
        page = host.hist_add(dict(k=channel, text=TEXT))
        send = compose.Send(channel + ':owner', 'inbox', page['id'], source=source, text=TEXT)
        send.approval_origin = approval_review.remember(host, page, source)
    case.agent.cur_send = send
    host.agent_turn_start(send.text, send)
    return send


class OwnerJourneys(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = replay.Journeys.asyncSetUp
    select = replay.Journeys.select
    cards = replay.Journeys.cards
    operation = replay.Journeys.operation
    without_card = replay.Journeys.without_card
    verify_uv = replay.Journeys.verify_uv

    async def test_verified_owners(self):
        (self.root / 'draft.txt').touch()
        for level in replay.LEVELS:
            await self.select(level)
            for channel in ('wechat', 'email', 'same_owner'):
                send = incoming(self, channel)
                typed = approval_offlist.source(self.host)
                with self.subTest(level=level, channel=channel, step='source'):
                    self.assertEqual((typed['type'], typed['trust']), ('owner_channel', 'owner'))
                    self.assertIn("owner's", provenance.hook_context(send.source))
                    self.assertIn("主人回合", provenance.header(send.source))
                for step, tool, args in (
                        ('write', 'Write', dict(file_path='.jarvis/repair.md', content='Repair the report')),
                        ('dispatch', 'Bash', dict(command=DISPATCH)),
                        ('rm', 'Bash', dict(command='rm draft.txt'))):
                    with self.subTest(level=level, channel=channel, step=step):
                        await self.operation(tool, args)

    async def test_bound_wechat_delivery(self):
        from agentj.wechat import WeChat
        from test_p501_wechat import ACCOUNT
        channel = self.host.wechat = WeChat(self.host)
        self.addAsyncCleanup(channel.stop)
        channel.store.data['account'] = dict(ACCOUNT)
        channel.store.save()
        await self.select('standard')
        message = dict(from_user_id='owner', message_type=1, message_id=1,
                       item_list=[dict(type=1, text_item=dict(text=TEXT))])
        with patch.object(self.agent, 'submit') as submit, patch.object(self.host, 'push_notify'):
            for extra in (dict(from_user_id='other'), dict(group_id='group'), dict(delete_time_ms=1)):
                await channel.receive(None, dict(message, **extra), channel.store.data['generation'])
                submit.assert_not_called()
            await channel.receive(None, message, channel.store.data['generation'])
            submit.assert_called_once()
            send = self.agent.cur_send = submit.call_args.args[0]
            self.host.agent_turn_start(send.text, send)
            self.assertEqual(approval_offlist.source(self.host)['trust'], 'owner')
            await self.operation('Bash', {'command': DISPATCH})

    async def test_bilateral_friend_delivery(self):
        # Receive an actual signed two-way confirmation, then claim the forwarded
        # task. Both peers and their transport are local test fixtures.
        import test_p405_same_owner as peers
        pair = peers.SameOwnerTests()
        pair.addCleanup, pair.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        await pair.asyncSetUp()
        await pair.confirm()
        await self.select('standard')
        pair.host.hist_add = self.host.hist_add
        self.assertTrue(await pair.svc.same_owner.forward(pair.b, peers.pmsg('检查后台任务进展')))
        send, = pair.sends
        ready = asyncio.create_task(send.wait_ready())
        await peers.settle()
        await pair.pump()
        self.assertTrue(await asyncio.wait_for(ready, 3))
        self.addCleanup(setattr, pair.svc, 'host', pair.host)
        self.addCleanup(setattr, self.host, 'peers', self.host.peers)
        pair.svc.host = self.host
        self.host.peers = pair.svc
        self.agent.cur_send = send
        self.host.agent_turn_start(send.text, send)
        self.assertEqual(approval_offlist.source(self.host)['trust'], 'owner')
        await self.operation('Bash', {'command': DISPATCH})
        pair.svc.same_owner.consent(pair.b, False)
        self.assertNotEqual(approval_offlist.source(self.host)['trust'], 'owner')

    async def test_fingerprint_rules(self):
        for level in replay.LEVELS:
            await self.select(level)
            for channel in ('wechat', 'email', 'same_owner'):
                with self.subTest(level=level, channel=channel):
                    incoming(self, channel)
                    payment = {'command': replay.CHARGE}
                    self.sent.clear()
                    if level == 'harness':
                        answer = await self.without_card(self.host.ask('Bash', payment, _harness_permission=True,
                                                                       grant_info=True))
                        self.assertEqual(answer['behavior'], 'allow')
                        self.assertTrue(approval_level.zero_card_proof(self.host, answer['grant_info']))
                        self.assertEqual(approvals.read_log(self.st)[-1]['reason'], 'level_harness')
                    else:
                        await self.verify_uv('Bash', payment)
                    await self.verify_uv('agentj secret request', {'name': 'SYNTHETIC_NOT_READ'})

    async def test_sender_verification_and_revocation(self):
        await self.select('standard')
        self.assertIsNone(provenance.owner_channel(owner_mail('')))
        self.assertIsNone(provenance.owner_channel(owner_mail(verdict='fail')))
        self.assertIsNone(provenance.owner_channel(provenance.wechat_task('forwarded')))
        for change in ('revoke', 'generation', 'friend', 'reply', 'end', 'wire'):
            with self.subTest(change=change):
                send = incoming(self, 'same_owner')
                typed = approval_offlist.source(self.host)
                self.assertIs(typed['verified_same_owner'], True)
                self.assertEqual(typed['trust'], 'owner')
                if change == 'revoke':
                    self.connected = False
                elif change == 'generation':
                    self.generation = object()
                elif change == 'wire':
                    send.source = dict(send.source)
                elif change == 'friend':
                    send.approved = True
                else:
                    send.data['irt' if change == 'reply' else 'end'] = True
                self.assertNotEqual(approval_offlist.source(self.host)['trust'], 'owner')
                self.assertEqual(approval_offlist.decide(self.host, 'Bash', {'command': DISPATCH},
                                                        str(self.root), typed)[0], 'deny')
        self.assertFalse(self.cards())


class DispatchJourneys(binding.Binding):
    async def test_verified_dispatch(self):
        for channel in ('wechat', 'email', 'same_owner'):
            with self.subTest(channel=channel):
                self.end_turn()
                send = incoming(self, channel)
                self.table[901] = 900, 900, '3', self.host.busy.launch.open[0] + .1
                self.roster.sent('source-' + channel, send)
                self.note('user', uuid='source-' + channel, isReplay=True)
                typed, result = await self.call('Bash', {'command': DISPATCH})
                self.assertEqual((typed['type'], result['behavior']), ('owner_channel', 'allow'))
                ticket = self.register()
                self.assertTrue(ticket['ok'])
                self.spawn(902)
                self.assertTrue(self.claim(ticket)['ok'])
                if channel == 'same_owner':
                    unclaimed = self.register()
                    self.assertTrue(unclaimed['ok'])
                    self.connected = False
                    self.spawn(903)
                    self.assertFalse(self.claim(unclaimed, 903)['ok'])


for _name in dir(binding.Binding):
    if _name.startswith('test_'):
        setattr(DispatchJourneys, _name, None)
