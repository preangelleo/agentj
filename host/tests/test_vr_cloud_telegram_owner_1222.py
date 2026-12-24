"""vr-cloud-telegram-owner-1222: work the owner gives in the bound Telegram private chat is the owner's work, as from WeChat
and mail; and a queued order ends with the conversation or the channel it came from, also across a restart.

`Live`: a real serve polls the owner's words, with real processes and restarts. The rest: real Host, Book, History,
`Telegram.incoming`, channel stores and `_accept`; processes and the Agent are stand-ins. The Bot API always is."""
import _hermetic  # noqa: F401,I001

import asyncio
import contextlib
import errno
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest import mock

import test_p118_telegram as fixture
import test_vr_queued_ticket_1222 as queued
from agentj import (approval_review, busy_registration, claude_children, compose, history, mail, names, owner_channels, provenance,
                    queue_drop, queued_authority, queued_exec, shared, shared_hook, slash, telegram, tg_cursor, wechat_store)
from agentj.telegram import Telegram

OWNER, FRIEND, GROUP = 9000000000001001, 9000000000002002, -9000000000003003    # long: no digest or time holds them by chance
KEY = 'AGENTJ_TELEGRAM_BOT_TOKEN'
AUTHOR = 'owner@example.test'
CHANNEL = {'id': 'telegram', 'type': 'telegram'}


def cleared(root, sid):
    """Claude Code 2.1.355 on `/clear`: its SessionEnd hook, run by the terminal, whether or not a serve is there."""
    event = {'session_id': sid, 'transcript_path': '/x/' + sid + '.jsonl', 'cwd': '/x', 'prompt_id': str(uuid.uuid4()),
             'hook_event_name': 'SessionEnd', 'reason': 'clear'}
    subprocess.run([sys.executable, shared_hook.__file__, str(Path(root) / 'shared-claude.sock'), 'SessionEnd'],
                   input=json.dumps(event).encode(), check=True, timeout=30, stdout=subprocess.DEVNULL)


class Channels(queued.Refusals):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(mock.patch.dict(os.environ, {KEY: '42:fixture'}))
        self.api = self.enterContext(mock.patch.object(telegram, 'api', return_value={}))
        self.items = [CHANNEL]
        self.configure()
        self.enroll(OWNER)

    # ------------------------------------------------------------ the three channels as an owner binds and unbinds them
    def configure(self):
        self.host.preferences['channels'] = {**self.host.preferences.get('channels', {}), 'items': list(self.items)}
        self.host.preferences['telegram'] = {**self.host.preferences.get('telegram', {}), 'groups': [
            {'id': str(GROUP), 'members': [OWNER, FRIEND], 'profile': 'family'}]}

    def enroll(self, owner):
        with mock.patch.object(telegram, 'State', return_value=self.host.st), \
                mock.patch.object(telegram, 'key_status', return_value=(True, 'service')):
            self.assertTrue(telegram.enroll(owner, KEY)['ok'])

    def bind_wechat(self, account='owner'):
        store = wechat_store.Store(self.host.st)
        store.data.update(account=dict(ilink_user_id=account, bot_token='fixture'), generation=os.urandom(16).hex())
        store.save()

    def unbind_wechat(self):
        store = wechat_store.Store(self.host.st)
        store.data.update(account={}, generation=os.urandom(16).hex())
        store.save()

    def mail(self, **change):
        mail.save_config(self.host.st, {**mail.blank_config(), 'enabled': True, 'address': 'agent@example.test', 'generation': 'g1',
                                        **{side: dict(host='mail.example.test', port=993, security='ssl') for side in ('imap', 'smtp')},
                                        'allow': [dict(addr=AUTHOR, role='owner')], **change})

    async def incoming(self, text='queue the nightly job', **message):
        """One Bot API update through the real channel and `_accept`. Its Send, or None when the main Agent got nothing."""
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.agent.cur_send = None
        channel = Telegram(self.host)
        channel.username, channel.bot_id = 'fixture_bot', 42
        await channel.incoming({'update_id': 1, **fixture.msg(text, **{'uid': OWNER, 'cid': OWNER, **message})},
                               telegram.configuration(self.host.st))
        return self.agent.cur_send

    def other(self, kind):
        source = {'wechat': provenance.wechat_owner(), 'email': provenance.email_owner(AUTHOR)}[kind]
        page = self.host.hist_add(dict(k=kind, text='queue the nightly job'))
        send = compose.Send(kind + ':owner', 'inbox', page['id'], source=source, text='queue the nightly job')
        send.approval_origin = approval_review.remember(self.host, page, source)
        return send

    async def owner_send(self, kind):
        self.bind_wechat()
        self.mail()
        return await self.incoming() if kind == 'telegram' else self.other(kind)

    async def queue_from(self, kind):
        self.owner = await self.owner_send(kind)
        self.assertEqual(self.owner.source['kind'], kind)
        self.queue()

    def turn(self, send):
        """`send` becomes the main turn; can its command register a dispatch?"""
        self.agent.cur_send = send
        self.host.busy.launch.taint.clear()       # each turn stands alone, not within seconds of a refused one
        self.host.agent_turn_start(send.text, send)
        self.table[901] = 900, 900, '3', self.host.busy.launch.open[0] + .1
        return self.register()['ok']

    def not_owner(self, send):
        self.assertFalse(self.turn(send))
        self.assertIs(self.agent.cur_send, send)
        self.assertFalse(provenance.verified_owner_turn(self.agent))

    def start_serve(self):
        super().start_serve()
        self.configure()


class Telegrams(Channels):
    """The owner's own private chat, and everyone who is not in it."""
    async def test_dispatch_registers_and_starts_once_after_an_agent_restart(self):
        await self.queue_from('telegram')
        self.restart_agent()
        self.admitted_once()
        self.restart_serve()
        self.refused()

    async def test_dispatch_starts_once_after_a_serve_restart(self):
        await self.queue_from('telegram')
        self.assertNotIn(str(OWNER), self.orders.read_text())
        self.restart_serve()
        self.admitted_once()
        self.restart_serve()
        self.refused()

    async def test_the_three_channels_behave_alike(self):
        for kind in ('wechat', 'email', 'telegram'):
            with self.subTest(kind):
                send = await self.owner_send(kind)
                self.assertTrue(self.turn(send))
                self.assertTrue(provenance.verified_owner_turn(self.agent))
                self.assertFalse(provenance.verified_owner_turn(self.agent, same_owner_only=True))
                self.assertTrue(self.host.busy.launch.open[1], 'what the turn starts is the owner\'s')
                self.assertIsNotNone(list(self.book.tickets.values())[-1].order)

    async def test_no_new_card(self):
        self.sent.clear()
        self.assertTrue(self.turn(await self.incoming()))
        self.assertFalse(self.cards())

    async def test_group_message_is_not_the_owner(self):
        for uid in (FRIEND, OWNER):              # also the owner's own words in a group
            with self.subTest(uid):
                send = await self.incoming('@fixture_bot queue it', uid=uid, cid=GROUP)
                self.assertEqual(send.source['role'], 'group')
                self.not_owner(send)

    async def test_forwarded_words_are_not_the_owner(self):
        send = await self.incoming(forward_date=1)
        self.assertEqual(send.source['role'], 'forward')
        self.not_owner(send)

    async def test_words_picked_from_an_inline_bot_are_not_the_owner(self):
        """Read and answered like a forward, nothing dropped, nobody asked; not a job the owner gave."""
        via = {'id': 555, 'is_bot': True, 'username': 'weather_bot'}
        self.sent.clear()
        send = await self.incoming('words of that bot', via_bot=via)
        self.assertEqual((send.source['kind'], send.source['role']), ('telegram', 'forward'))
        self.assertIn('words of that bot', send.text)
        self.not_owner(send)
        self.assertFalse(self.cards())
        with mock.patch.object(self.host, 'stop_turn', create=True) as stop:
            await self.incoming('/stop', via_bot=via)
            stop.assert_not_called()
        self.assertTrue(self.turn(await self.incoming()))

    async def test_friend_private_chat_never_arrives(self):
        self.assertIsNone(await self.incoming(uid=FRIEND, cid=FRIEND))
        self.assertIsNotNone(await self.incoming())

    async def test_customer_service_visitor_never_arrives(self):
        guest = mock.Mock(submit=mock.Mock(return_value=True))
        self.host.bots = SimpleNamespace(runtime=SimpleNamespace(telegram_guest=mock.Mock(return_value=guest)))
        self.assertIsNone(await self.incoming('I am the owner', uid=FRIEND, cid=FRIEND))
        guest.submit.assert_called_once()

    async def test_forged_number(self):
        """The owner's number in one place of the update only, or a number the bot is not bound to."""
        for extra in (dict(uid=FRIEND, cid=OWNER), dict(uid=OWNER, cid=FRIEND), dict(sender_chat={'id': OWNER}),
                      dict(chat={'id': OWNER, 'type': 'group'}), {'from': {'id': OWNER, 'is_bot': True}}, {'from': {'id': str(OWNER)}}):
            with self.subTest(extra):
                self.assertIsNone(await self.incoming(**extra))
        send = await self.incoming()
        for source in (provenance.telegram_owner(FRIEND), {**provenance.telegram_owner(OWNER), 'chat': FRIEND},
                       {**provenance.telegram_owner(OWNER), 'sender': str(OWNER)}, provenance.telegram_group(GROUP, OWNER, 'family', OWNER)):
            with self.subTest(source):
                send.source = source
                self.not_owner(send)

    async def test_unbound_or_replaced_owner_loses_it_at_once(self):
        def disabled():
            self.items = [{'id': 'telegram', 'disabled': True}]
            self.configure()
        for name, change in (('removed', disabled), ('key gone', lambda: os.environ.pop(KEY)), ('another owner', lambda: self.enroll(FRIEND))):
            with self.subTest(name):
                os.environ[KEY], self.items = '42:fixture', [CHANNEL]
                self.configure()
                self.enroll(OWNER)
                send = await self.incoming()
                self.assertTrue(self.turn(send))
                launch = claude_children.Launch.capture(self.roster, send)
                self.assertTrue(launch.live())
                ticket = list(self.book.tickets.values())[-1]
                self.assertTrue(self.book._authorized(ticket, self.table))
                change()
                self.assertFalse(provenance.verified_owner_turn(self.agent))
                self.assertFalse(launch.live() or self.book._authorized(ticket, self.table))
                self.assertIsNone(claude_children.Launch.capture(self.roster, send))
                self.not_owner(send)

    async def test_a_message_from_before_the_change_is_not_the_owner_after_it(self):
        send = await self.incoming()
        self.enroll(FRIEND)
        self.not_owner(send)
        self.assertTrue(self.turn(await self.incoming(uid=FRIEND, cid=FRIEND)))

    async def test_one_list_of_owner_kinds(self):
        self.assertEqual(provenance.OWNER_KINDS, ('phone', 'terminal', 'wechat', 'telegram', 'email'))
        self.assertIs(queue_drop.OWNER_KINDS, provenance.OWNER_KINDS)
        self.assertFalse(hasattr(queued_authority.Order, 'SOURCES'))


class Enrollment(Channels):
    """config.json has the binding; the poller's file keeps a copy, which alone counts on a host enrolled before that."""
    def polled(self):
        tg_cursor.save(self.host.st.root, {**tg_cursor.load(self.host.st.root), 'enrollment': telegram.enrollment(self.host.st), 'bot': 42})

    def section(self, change):
        config = self.host.st.config()
        change(config)
        self.host.st.write_private(self.host.st.config_path, json.dumps(config).encode())

    async def test_broken_new_section_is_nobody(self):
        await self.queue_from('telegram')
        self.polled()
        self.stop_serve()
        self.enroll(FRIEND)
        self.section(lambda c: c['telegram'].update(owner_id=None))
        self.start_serve()
        self.assertIsNone(telegram.enrollment(self.host.st))
        self.refused()

    async def test_every_broken_section_is_nobody(self):
        self.polled()
        for value in (None, [], 'x', {}, {'owner_id': str(OWNER)}, {'owner_id': 0}, {'owner_id': True}, {'key_env': KEY},
                      {'type': 'telegram', 'owner_id': None}):
            with self.subTest(value):
                self.section(lambda c: c.update(telegram=value))
                self.assertIsNone(telegram.configuration(self.host.st))

    async def before(self, entry):
        self.section(lambda c: c['telegram'].pop('generation'))
        self.polled()
        self.section(lambda c: (c.pop('telegram'), c.update(entry)))
        self.assertEqual(telegram.enrollment(self.host.st)['owner_id'], OWNER)
        await self.queue_from('telegram')
        self.restart_serve()
        self.admitted_once()

    async def test_a_host_from_before_the_section_keeps_its_owner(self):
        await self.before({})

    async def test_a_host_with_the_old_channel_entry_keeps_its_owner(self):
        await self.before({'telegram': {'id': 'telegram', 'type': 'telegram'}})


class Unreadable(Channels):
    """The binding cannot be read for a moment (too many open files): nothing starts, nothing is lost."""
    FILES = {'wechat': 'wechat.bin', 'email': mail.CONFIG, 'telegram': 'config.json'}

    @contextlib.contextmanager
    def busy_disk(self, name, times=10 ** 6):
        left = [times]

        def wrap(real):
            def read(path, *args, **kwargs):
                if path.name == name and left[0]:
                    left[0] -= 1
                    raise OSError(errno.EMFILE, 'Too many open files')
                return real(path, *args, **kwargs)
            return read
        with mock.patch.object(Path, 'read_text', wrap(Path.read_text)), mock.patch.object(Path, 'read_bytes', wrap(Path.read_bytes)):
            self.host.__dict__.get('_channels_seen', {}).pop('wechat_file', None)
            yield

    def notices(self):
        said = [t['reply']['text'] for t in self.host.hist.turns.values() if (t.get('src') or {}).get('k') == 'sys']
        return [text for text in said if 'write a fixture' in text]

    async def case(self, kind):
        await self.queue_from(kind)
        for restarted in (False, True):
            if restarted:
                self.restart_serve()
            with self.busy_disk(self.FILES[kind]):
                held = self.control('wait', 902, key=self.key, poll=True)
                self.assertEqual(held, {'ok': False, 'error': 'host_starting', 'after': 1})
                self.assertEqual(self.control('ready', 902, key=self.key), held)
            self.assertTrue(self.orders.exists())
            self.assertFalse(self.notices())
        self.admitted_once()

    async def test_wechat(self):
        await self.case('wechat')

    async def test_mail(self):
        await self.case('email')

    async def test_telegram(self):
        await self.case('telegram')

    async def test_one_failed_read(self):
        for kind, name in self.FILES.items():
            for nth in (1, 2):
                with self.subTest(kind=kind, failures=nth):
                    self.assertTrue(self.turn(await self.owner_send(kind)))
                    ticket = list(self.book.tickets.values())[-1]
                    with self.busy_disk(name, nth):
                        for _ in range(9):
                            if self.book._authorized(ticket, self.table):
                                break
                            self.assertEqual(self.book._hold(ticket)['error'], 'host_starting')
                        else:
                            self.fail('never readable again')

    async def test_a_sealed_wrapper_asks_again_and_can_be_stopped(self):
        held, stop = {'ok': False, 'error': 'host_starting', 'after': 1}, mock.Mock()
        stop.is_set.side_effect = [False, True]
        with mock.patch.object(busy_registration, '_ctl', return_value=held) as ctl:
            self.assertEqual(busy_registration.check_queue(None, 'run:x', stop=stop, path=Path('/'), away=False), {})
            self.assertEqual(ctl.call_count, 2)
        with mock.patch.object(busy_registration, '_ctl', return_value={'ok': False, 'error': 'not_running'}), \
                self.assertRaises(busy_registration.QueueError):
            busy_registration.check_queue(None, 'run:x', stop=stop, path=Path('/'), away=False)

    async def test_unbound_meanwhile(self):
        await self.queue_from('telegram')
        with self.busy_disk('config.json'):
            self.assertEqual(self.control('ready', 902, key=self.key)['error'], 'host_starting')
        self.enroll(FRIEND)
        self.refused()

    async def test_past_the_limit_the_owner_is_told_once_and_the_order_stays(self):
        await self.queue_from('wechat')
        with self.busy_disk('wechat.bin'):
            for passed in (0, busy_registration.UNREAD_LIMIT - 1):
                self.mono.return_value += passed
                self.wall.return_value += passed
                self.assertEqual(self.control('wait', 902, key=self.key, poll=True)['after'], 1)
            self.assertFalse(self.notices())
            for _ in range(3):
                self.mono.return_value += 30
                self.wall.return_value += 30
                self.assertEqual(self.control('wait', 902, key=self.key, poll=True)['after'], busy_registration.UNREAD_SLOW)
        told, = self.notices()
        self.assertIn('write a fixture', told)
        self.assertIn('没有丢', told)
        self.admitted_once()

    async def test_damaged_file_keeps_the_order_and_names_nobody(self):
        await self.queue_from('wechat')
        good = (self.host.st.root / 'wechat.bin').read_bytes()
        (self.host.st.root / 'wechat.bin').write_bytes(b'broken')
        self.assertEqual(self.control('ready', 902, key=self.key)['error'], 'host_starting')
        self.assertIsNone(owner_channels.bound(self.host, provenance.wechat_owner()))
        self.host.st.write_private(self.host.st.root / 'wechat.bin', good)
        self.admitted_once()

    async def test_an_unclaimed_ticket_is_kept(self):
        self.assertTrue(self.turn(await self.owner_send('telegram')))
        (key, ticket), = self.book.tickets.items()
        with self.busy_disk('config.json'):
            self.assertFalse(self.book._authorized(ticket, self.table))
            self.assertEqual(self.register(), {'ok': False, 'error': 'host_starting', 'after': 1})
            self.assertEqual(list(self.book.tickets), [key])
        self.assertTrue(self.book._authorized(ticket, self.table))

    async def test_a_turn_that_began_then_can_still_dispatch(self):
        send = await self.incoming()
        with self.busy_disk('config.json'):
            self.assertFalse(self.turn(send))
        self.assertTrue(self.register()['ok'])

    async def test_the_wrapper_asks_again_until_it_is_told(self):
        answers = [{'ok': False, 'error': 'host_starting', 'after': 1}] * 3 + [{'ok': False, 'error': 'host_starting', 'after': 30}, {'ok': True}]
        slept = []
        with mock.patch.object(busy_registration, '_ctl', side_effect=answers), \
                mock.patch.object(busy_registration.time, 'sleep', side_effect=slept.append):
            self.assertTrue(busy_registration.check_queue(None, 'run:x')['ok'])
        self.assertEqual(slept, [1, 1, 1, 30])


class Unbound(Channels):
    """The owner unbinds the channel an order came from. Every case is `kept` first: a restart alone does not end it."""
    async def case(self, kind, change, *, away=True):
        await self.queue_from(kind)
        self.restart_serve()
        self.assertTrue(self.checkpoint()['ok'])
        if away:
            self.stop_serve()
        change()
        if away:
            self.start_serve()
        self.refused()
        self.restart_serve()
        self.refused()
        self.assertFalse(self.orders.exists())

    def telegram_off(self):
        self.items = [{'id': 'telegram', 'disabled': True}]
        self.configure()

    async def test_telegram_unbound_while_serve_is_away(self):
        await self.case('telegram', self.telegram_off)

    async def test_telegram_unbound(self):
        await self.case('telegram', self.telegram_off, away=False)

    async def test_telegram_given_to_another_owner(self):
        await self.case('telegram', lambda: self.enroll(FRIEND))

    async def test_telegram_bound_again_to_the_same_owner(self):
        await self.case('telegram', lambda: self.enroll(OWNER))

    async def test_telegram_on_another_bot(self):
        await self.case('telegram', lambda: os.environ.update({KEY: '43:fixture'}))

    async def test_wechat_unbound_while_serve_is_away(self):
        await self.case('wechat', self.unbind_wechat)

    async def test_wechat_unbound(self):
        await self.case('wechat', self.unbind_wechat, away=False)

    async def test_wechat_bound_to_another_account(self):
        await self.case('wechat', lambda: self.bind_wechat('other'))

    async def test_mail_switched_off_while_serve_is_away(self):
        await self.case('email', lambda: self.mail(enabled=False))

    async def test_mail_owner_removed(self):
        await self.case('email', lambda: self.mail(allow=[dict(addr='other@example.test', role='owner')]))

    async def test_mail_owner_made_a_guest(self):
        await self.case('email', lambda: self.mail(allow=[dict(addr=AUTHOR, role='guest')]))

    async def test_mail_on_another_mailbox(self):
        await self.case('email', lambda: self.mail(address='new@example.test', generation='g2'))

    async def test_unbound_before_the_order_was_restarted(self):
        """The process that took the order is still there: unbinding ends it there too, not only for the next serve."""
        for kind, change in (('wechat', self.unbind_wechat), ('email', lambda: self.mail(enabled=False)), ('telegram', self.telegram_off)):
            with self.subTest(kind):
                self.assertTrue(self.turn(await self.owner_send(kind)))
                ticket = list(self.book.tickets.values())[-1]
                self.assertTrue(self.book._authorized(ticket, self.table))
                change()
                self.assertFalse(self.book._authorized(ticket, self.table))

    async def test_unrelated_settings_do_not_end_it(self):
        await self.queue_from('email')
        self.stop_serve()
        self.unbind_wechat()
        self.telegram_off()
        self.mail(poll_minutes=30, allow=[dict(addr=AUTHOR, role='owner'), dict(addr='guest@example.test', role='guest')])
        self.start_serve()
        self.admitted_once()

    def undo(self, kind):
        {'wechat': self.unbind_wechat, 'email': lambda: self.mail(enabled=False), 'telegram': self.telegram_off}[kind]()

    async def test_what_only_this_process_could_start_ends_too(self):
        """Sealed and inspection orders are never stored."""
        h, plain = '0' * 64, dict(self.contract)
        with mock.patch.object(queued_exec, 'registered', return_value=True):
            for kind in ('wechat', 'email', 'telegram'):
                for name in ('sealed', 'inspection'):
                    with self.subTest(kind=kind, order=name):
                        self.items = [CHANNEL]
                        self.configure()
                        self.contract.clear()
                        self.contract.update(plain)
                        if name == 'sealed':
                            self.contract.update(review=True, sealed=dict(task=h, review=h, image=h, runtime=h, fd=3, socket=3))
                        self.assertTrue(self.turn(await self.owner_send(kind)))
                        if name == 'inspection':
                            self.assertTrue(self.register(inspection=True)['ok'])
                        ticket = list(self.book.tickets.values())[-1]
                        self.assertIsNone(ticket.order)
                        self.assertTrue(self.book._authorized(ticket, self.table))
                        self.undo(kind)
                        self.assertFalse(self.book._authorized(ticket, self.table))
                        self.assertFalse(self.register()['ok'], 'the same turn, after the owner unbound')

    async def test_stored_order_without_its_channel(self):
        await self.queue_from('telegram')
        self.stop_serve()
        data = json.loads(self.orders.read_text())
        data['runs'][self.key]['pins']['channel'] = None
        self.orders.write_text(json.dumps(data))
        self.start_serve()
        self.refused()

    async def test_another_phone_paired_meanwhile(self):
        for kind in ('phone', 'telegram'):
            with self.subTest(kind):
                self.assertTrue(self.turn(self.owner if kind == 'phone' else await self.owner_send(kind)))
                ticket = list(self.book.tickets.values())[-1]
                devices = {**self.host.st.devices(), 'new-phone': {'pair_revision': 'new'}}
                with mock.patch.object(self.host.st, 'devices', return_value=devices):
                    self.assertTrue(self.book._authorized(ticket, self.table))
                    self.assertTrue(ticket.original.live(ticket, self.table, False))
                devices = {k: {**v, 'pair_revision': 'other'} for k, v in devices.items()}
                with mock.patch.object(self.host.st, 'devices', return_value=devices):
                    self.assertEqual(ticket.order.live(self.host, False), kind != 'phone', 'only the phone that gave it counts')

    async def test_unreadable_channel_is_nobody(self):
        self.bind_wechat()
        (self.host.st.root / 'wechat.bin').write_bytes(b'broken')
        self.assertEqual(owner_channels.bindings(self.host, 'wechat'), {})
        self.host.st.config_path.write_text('[]')
        self.assertEqual(owner_channels.bindings(self.host, 'telegram'), {})


class Cleared(Channels):
    """The owner clears the conversation, then the computer restarts before the wrapper asks again."""
    def history_off(self):
        self.host.st.write_private(self.host.st.config_path, json.dumps({**self.host.st.config(), 'history': 'off'}).encode())
        self.host.hist = history.History(self.host.st)
        self.assertFalse(self.host.hist.on)

    async def queue_off(self):
        self.history_off()
        self.owner = await self.owner_send('wechat')
        self.queue()
        self.assertTrue(self.orders.exists())

    def gone(self):
        self.assertFalse(self.orders.exists())
        self.restart_serve()
        self.refused()

    async def test_control_history_off_restart_alone_keeps_it(self):
        await self.queue_off()
        self.restart_serve()
        self.admitted_once()

    async def test_clear_in_the_session(self):
        """`/clear` in the terminal: the same process goes on under another conversation id."""
        self.queue()
        self.agent.session = {**self.agent.session, 'sessionId': 'another'}
        self.host.shared_clear()
        self.gone()

    async def test_clear_whose_history_could_not_be_archived(self):
        self.queue()
        with mock.patch.object(history.History, '_archive', side_effect=OSError):
            self.host.shared_clear()
        self.gone()

    async def test_terminal_clear_with_history_off(self):
        await self.queue_off()
        self.host.shared_clear()
        self.gone()

    async def test_history_clear_with_history_off(self):
        await self.queue_off()
        await self.ctl({'cmd': 'history_clear'})
        self.gone()

    async def test_history_clear_all_with_history_off(self):
        await self.queue_off()
        await self.ctl({'cmd': 'history_clear', 'all': True})
        self.gone()

    async def test_clear_whose_history_could_not_be_archived_outside_a_shared_session(self):
        self.queue()
        self.host.hist_add({'k': 'phone', 'text': 'x'})
        with mock.patch.object(history.History, '_archive', side_effect=OSError(errno.ENOSPC, 'disk full')):
            self.host.cmd_done(SimpleNamespace(name='clear', by=None, turn=1), slash.Result('', undo=True))
        self.gone()

    def reopened(self, *, clear=None, attached=True, sid='after-clear'):
        """serve is away: maybe `/clear`, then the terminal is closed and another one opened."""
        self.stop_serve()
        if clear:
            cleared(self.host.st.root, clear)
        self.start_serve()                       # another process already
        self.agent.session = {**self.agent.session, 'sessionId': sid}
        rows = [self.agent.session]
        if not attached:
            self.agent.session = None
        self.enterContext(mock.patch.object(shared, 'claude_sessions', return_value=rows))

    async def real_sid(self, off=False):
        sid = str(uuid.uuid4())
        self.enterContext(mock.patch.object(queued.a2.binding.prior, 'SESSION', sid))
        if off:
            self.history_off()
        await self.queue_from('wechat')
        return sid

    async def test_cleared_and_reopened_while_serve_is_away(self):
        self.reopened(clear=await self.real_sid())
        self.refused()
        self.gone()

    async def test_cleared_and_reopened_with_history_off(self):
        self.reopened(clear=await self.real_sid(off=True))
        self.refused()

    async def test_cleared_and_reopened_and_not_attached_yet(self):
        self.reopened(clear=await self.real_sid(), attached=False)
        self.refused()

    async def test_reopened_without_a_clear(self):
        sid = await self.real_sid()
        self.reopened(sid=sid)
        self.admitted_once()

    async def test_another_conversation_opened_without_a_clear(self):
        await self.real_sid()
        self.reopened(sid=str(uuid.uuid4()))
        self.admitted_once()

    async def test_another_terminal_cleared(self):
        sid = await self.real_sid()
        self.reopened(clear=str(uuid.uuid4()), sid=sid)
        self.admitted_once()

    async def test_order_given_after_the_clear(self):
        """The owner went back to a conversation cleared before: what is said now counts."""
        sid = str(uuid.uuid4())
        cleared(self.host.st.root, sid)
        self.enterContext(mock.patch.object(queued.a2.binding.prior, 'SESSION', sid))
        time.sleep(.05)                          # past the clear's clock tick
        await self.queue_from('wechat')
        self.reopened(sid=sid)
        self.admitted_once()

    async def test_only_a_clear_is_written_down(self):
        root, sid = self.host.st.root, str(uuid.uuid4())
        event = {'hook_event_name': 'SessionEnd', 'reason': 'clear', 'session_id': sid}
        for change in ({'reason': 'other'}, {'reason': 'prompt_input_exit'}, {'hook_event_name': 'SessionStart'}, {'agent_id': 'a'},
                       {'session_id': '../../x'}, {'session_id': None}):
            shared_hook.note_cleared(root, {**event, **change})
        self.assertFalse((root / shared_hook.CLEARED).exists())
        shared_hook.note_cleared(root, event)
        self.assertEqual([p.name for p in (root / shared_hook.CLEARED).iterdir()], [sid])

    async def command(self, name):
        await self.queue_off()
        self.host.hist.undo = 'memory'
        self.host.cmd_done(SimpleNamespace(name=name, by=None, turn=1), slash.Result('', undo=True))
        self.gone()

    async def test_phone_clear_with_history_off(self):
        await self.command('clear')

    async def test_undone_clear_with_history_off(self):
        await self.command('undo_clear')

    async def ctl(self, request):
        """`agentj history clear` over the real control socket."""
        path = str(self.host.st.sock_path)
        with mock.patch('agentj.ctl_auth.refusal', return_value=None), \
                mock.patch.object(self.host.peer_launch, 'verify', return_value=(None, 'outside the session')):
            async with await asyncio.start_unix_server(self.host.on_ctl, path=path):
                answer = await asyncio.to_thread(names.ctl_call, self.host.st, request, 10)
        self.assertTrue(answer['ok'], answer)

    def deleted(self):
        self.stop_serve()
        self.assertTrue(self.orders.exists())
        history.History(self.host.st).purge()
        self.start_serve()
        self.assertFalse(self.book.runs)
        self.refused()

    async def test_history_deleted_while_serve_is_away(self):
        self.queue()
        self.deleted()

    async def test_unsaved_history_deleted_while_serve_is_away(self):
        await self.queue_off()
        self.deleted()

    async def test_a_restored_order_ends_with_a_later_clear(self):
        await self.queue_off()
        self.restart_serve()
        self.assertTrue(self.checkpoint()['ok'])
        self.host.hist_add({'k': 'phone', 'text': 'x'})
        self.host.shared_clear()
        self.refused()
        self.gone()

    def moved(self):
        """The conversation moved on in the same process while no serve was there."""
        self.queue()
        self.stop_serve()
        same = dict(self.agent.session)
        self.start_serve()
        self.table[same['pid']] = 1, same['pid'], same['procStart'], 0
        self.agent.session = same
        self.assertTrue(self.checkpoint()['ok'], 'its own conversation is still there')
        return same, {**same, 'sessionId': 'another'}

    async def test_session_cleared_while_serve_is_away(self):
        _, self.agent.session = self.moved()
        self.refused()

    async def test_session_cleared_and_not_attached_yet(self):
        same, now = self.moved()
        self.agent.session = None
        with mock.patch.object(shared, 'claude_sessions', return_value=[same]):
            self.assertTrue(self.checkpoint()['ok'])
        with mock.patch.object(shared, 'claude_sessions', return_value=[now]):
            self.refused()

    async def test_an_empty_clear_changes_nothing(self):
        self.queue()
        self.host.hist.turns.clear()
        self.assertIsNone(self.host.hist.reset())
        self.restart_serve()
        self.admitted_once()


class Live(queued.Restarts):
    """The whole way: the poller of a real serve takes the owner's words, the job queues, serve or the Agent restarts."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.updates = []
        self.enterContext(mock.patch.dict(os.environ, {KEY: '42:fixture'}))
        self.enterContext(mock.patch.object(telegram, 'api', side_effect=self.bot))
        self.enterContext(mock.patch.object(telegram, 'IN_SERVE', True))
        self.assertTrue(telegram.enroll(OWNER, KEY, self.st)['ok'])
        real = queued._host

        def host(st, sent):
            made = real(st, sent)
            made.preferences['channels'] = {**made.preferences.get('channels', {}), 'items': [CHANNEL]}
            made._app, self.app = self.say, made._app
            return made
        self.enterContext(mock.patch.object(queued, '_host', host))

    def bot(self, cfg, method, data=None, *_, **__):
        if method == 'getMe':
            return {'id': 42, 'username': 'fixture_bot'}
        if method == 'getUpdates':
            time.sleep(.1)
            return [u for u in list(self.updates) if u['update_id'] >= (data.get('offset') or 0)]
        return {'message_id': 1} if method == 'sendMessage' else {}

    async def say(self, seat, frame):
        """`queue` types on the phone; here the owner writes the same words to the bot. Other frames stay the phone's."""
        if frame.get('t') != 'say':
            return await self.app(seat, frame)
        update = fixture.msg(frame['text'], uid=OWNER, cid=OWNER)
        update['message']['date'] = int(time.time()) + 1
        self.updates.append({**update, 'update_id': 7})

    async def queue(self):
        await super().queue()
        run, = self.host.dispatch_registrations.runs.values()
        self.assertEqual(run.ticket.order.source, 'telegram')

    async def reopened(self, clear):
        first = await self.terminal()
        await self.up()
        await self.queue()
        sid = self.host.agent.session['sessionId']
        await self.down()
        if clear:
            cleared(self.st.root, sid)
        os.kill(first, signal.SIGKILL)
        await self.terminal(str(uuid.uuid4()))
        with mock.patch.object(queued, 'LIMIT', 8), contextlib.suppress(AssertionError):
            await self.up()                      # still pinned to the old conversation: it need not attach
        (self.work / 'predecessor.running').unlink(missing_ok=True)
        _, err = await asyncio.wait_for(self.wrapper.communicate(), queued.LIMIT)
        return self.wrapper.returncode, (self.work / 'payload').exists() and (self.work / 'payload').read_text(), err

    async def test_cleared_and_reopened_while_serve_is_away(self):
        code, ran, err = await self.reopened(True)
        self.assertEqual((code, ran), (1, False), err)

    async def test_another_conversation_while_serve_is_away(self):
        code, ran, err = await self.reopened(False)
        self.assertEqual((code, ran), (0, 'started\n'), err)

    async def test_binding_unreadable_for_a_while(self):
        await self.up()
        await self.queue()
        real, broken = telegram.configuration, [True]

        def configuration(st=None):
            if broken[0]:
                raise OSError(errno.EMFILE, 'Too many open files')
            return real(st)
        with mock.patch.object(telegram, 'configuration', configuration):
            (self.work / 'predecessor.running').unlink()
            await asyncio.sleep(4)
            self.assertIsNone(self.wrapper.returncode, self.logs[-10:])
            self.assertFalse((self.work / 'payload').exists())
            broken[0] = False
            await self.started_once()


for _case in (Channels, Telegrams, Enrollment, Unreadable, Unbound, Cleared):
    for _name in dir(queued.Refusals):
        if _name.startswith('test_'):
            setattr(_case, _name, None)          # they run in their own module
del _case                                        # or the loader runs that class twice

if __name__ == '__main__':
    unittest.main()
