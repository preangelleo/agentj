"""vr-cloud-owner-queue-tail-1223: orders queued under 0.33.2 survive the upgrade, and six small ends of PR #55 (review-1223
N1 to N7).

`Upgrade`: fixtures/orders_0332 is that version's own `busy_registration.py` and `queued_authority.py`, unchanged (main
409dc4edf9). They take, check and store the order here, so orders.json is written by the released code, never by hand. Then
today's serve starts over the same state folder. Messages come in through the real WeChat and mail adapters."""
import _hermetic  # noqa: F401,I001

import asyncio
import contextlib
import copy
from datetime import datetime, timezone
from email.message import EmailMessage
import functools
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
import uuid
from unittest import mock

import test_vr_cloud_telegram_owner_1222 as owner
from agentj import (approval_review, claude_children, compose, history, mail, owner_channels, provenance, shared, shared_hook,
                    state_paths, wechat, wechat_store)

OLD = Path(__file__).parent / 'fixtures' / 'orders_0332'
AUTHOR, OTHER = owner.AUTHOR, 'second@example.test'
KINDS = ('phone', 'terminal', 'wechat', 'email')


def released():
    """The two modules as 0.33.2 shipped them, next to today's."""
    made = []
    # They import `_present` from state_paths, where it was then; main has moved it since.
    with mock.patch.dict(sys.modules), mock.patch.object(state_paths, '_present', owner.queued_authority._present, create=True):
        for name in ('queued_authority', 'busy_registration'):
            spec = importlib.util.spec_from_file_location('agentj.' + name, OLD / (name + '.py'))
            sys.modules[spec.name] = module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            made.append(module)
    return made[1]


def cases(*values):
    """One test, on a host of its own, per value."""
    return lambda test: setattr(test, 'cases', values) or test


def clear_event(sid):
    return {'hook_event_name': 'SessionEnd', 'reason': 'clear', 'session_id': sid}


class Tail(owner.Channels):
    def __init_subclass__(cls):
        for name, test in list(vars(cls).items()):
            if values := getattr(test, 'cases', ()):
                setattr(cls, name, None)
                for number, value in enumerate(values, 1):
                    setattr(cls, f'{name}_{number}', functools.partialmethod(test, value))

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sid = str(uuid.uuid4())
        self.enterContext(mock.patch.object(owner.queued.a2.binding.prior, 'SESSION', self.sid))
        self.enterContext(mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.host.st.root.parent / 'claude')}))
        self.number = 0

    # ------------------------------------------------------------ the owner's words, through the real way in
    def mail(self, **change):
        super().mail(**{'auth_servid': 'mx.example.test', **change})

    async def say_wechat(self):
        self.number += 1
        channel = wechat.WeChat(self.host)
        try:
            await channel.receive(None, {'from_user_id': 'owner', 'message_type': 1, 'message_id': self.number, 'item_list': [
                {'type': 1, 'text_item': {'text': 'queue the nightly job'}}]}, channel.store.data['generation'])
        finally:
            channel.store.close()

    async def say_mail(self):
        words = EmailMessage()
        words['From'], words['To'], words['Subject'], words['Message-ID'] = AUTHOR, 'agent@example.test', 'job', f'<{uuid.uuid4()}@x>'
        words.set_content('queue the nightly job')
        verdict = mail.Verdict(ok=True, reason='ok', detail='', addr=AUTHOR, role='owner', auth='dkim', name='', notice=None)
        self.assertTrue(await mail.Mail(self.host).deliver(mail.read_config(self.host.st), words, verdict))

    async def message(self, kind):
        if kind == 'phone':
            return self.owner
        if kind == 'terminal':
            page = self.host.hist_add(dict(k='host', text='queue the nightly job'))
            send = compose.Send('terminal', 'inbox', page['id'], source=provenance.terminal(), text='queue the nightly job')
            send.approval_origin = approval_review.remember(self.host, page, send.source)
            return send
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.agent.cur_send = None
        if kind == 'telegram':
            return await self.incoming()
        self.bind_wechat() if kind == 'wechat' else self.mail()
        await (self.say_wechat() if kind == 'wechat' else self.say_mail())
        self.assertEqual(self.agent.cur_send.source['kind'], kind)
        return self.agent.cur_send

    def notices(self):
        return [t['reply']['text'] for t in self.host.hist.turns.values()
                if (t.get('src') or {}).get('k') == 'sys' and '读不出来' in t['reply']['text']]

    def hook(self, sid, **run):
        return subprocess.run([sys.executable, shared_hook.__file__, str(self.host.st.root / 'shared-claude.sock'), 'SessionEnd'],
                              input=json.dumps(clear_event(sid)).encode(), timeout=30, capture_output=True, **run)


class Upgrade(Tail):
    """N1."""

    async def queue_old(self, kind):
        """The order as 0.33.2 left it: its serve is stopped, the wrapper still waits."""
        old = released()
        self.book = self.host.dispatch_registrations = old.Book(self.host)
        for target, name in ((old.Book, '_cwd'), (old, '_matches_wrapper')):
            self.enterContext(mock.patch.object(target, name, return_value=True))
        self.owner = await self.message(kind)
        self.queue()
        self.assertIsInstance(self.run.ticket.order, old.Order)
        self.stop_serve()
        row, = json.loads(self.orders.read_text())['runs'].values()
        self.assertEqual(set(row['pins']), {'contract', 'unit', 'source', 'device', 'key', 'seat', 'boot', 'estop', 'until', 'wall'})
        self.assertEqual(row['pins']['source'], kind)

    @cases(*KINDS)
    async def test_starts_once_and_only_once(self, kind):
        await self.queue_old(kind)
        kept = self.orders.read_bytes()
        self.start_serve()
        self.assertTrue(self.checkpoint()['ok'])
        row, = json.loads(self.orders.read_text())['runs'].values()
        self.assertEqual(set(row['pins']), set(owner.queued_authority.Order.PINS), 'stored again as one of today\'s')
        self.restart_serve()
        self.admitted_once()
        self.stop_serve()                        # not even with the old file back: that wrapper is gone with its command
        self.orders.write_bytes(kept)
        del self.table[902]
        self.start_serve()
        self.spawn(902)
        self.refused()

    async def ends(self, kind, change, *, starts=False):
        await self.queue_old(kind)
        kept = self.orders.read_bytes()
        self.start_serve()
        self.assertTrue(self.checkpoint()['ok'], 'the control: without the change it would start')
        self.stop_serve()
        self.orders.write_bytes(kept)
        change()
        self.start_serve()
        self.admitted_once() if starts else self.refused()

    # ------------------------------------------------------------ cleared while the new version was put in
    def transcript(self, sid, first, at=None):
        """What Claude Code 2.1.356 writes at once when a conversation opens (checked with the real one)."""
        path = shared.claude_transcript(self.host.agent_cfg['dir'], sid)
        path.parent.mkdir(parents=True, exist_ok=True)
        at = at or datetime.now(timezone.utc)
        rows = [{'type': 'mode', 'mode': 'normal', 'sessionId': sid},
                {'type': 'user', 'message': {'role': 'user', 'content': '<local-command-caveat>x</local-command-caveat>'}},
                {'type': 'user', 'message': {'role': 'user', 'content': first}, 'timestamp': at.isoformat().replace('+00:00', 'Z')}]
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))

    CLEAR = '<command-name>/clear</command-name>\n            <command-message>clear</command-message>'

    @cases(*KINDS)
    async def test_cleared_meanwhile(self, kind):
        await self.ends(kind, lambda: self.hook(self.sid))

    @cases(*KINDS)
    async def test_cleared_where_the_old_hook_recorded_nothing(self, kind):
        await self.ends(kind, lambda: self.transcript(str(uuid.uuid4()), self.CLEAR))

    @cases(*KINDS)
    async def test_history_cleared_by_the_old_command_line(self, kind):
        def purge():
            kept = self.orders.read_bytes()
            history.History(self.host.st).purge()
            self.orders.write_bytes(kept)        # that version left the orders where they were
        await self.ends(kind, purge)

    async def test_unsaved_history_cleared_by_the_old_command_line(self):
        owner.Cleared.history_off(self)
        await self.test_history_cleared_by_the_old_command_line_3()

    async def test_a_new_conversation_is_not_a_clear(self):
        def opened():
            self.transcript(str(uuid.uuid4()), 'hello')
            self.transcript(str(uuid.uuid4()), 'say <command-name>/clear</command-name>')
            self.transcript(str(uuid.uuid4()), self.CLEAR, datetime(2026, 1, 1, tzinfo=timezone.utc))      # long before the order
        await self.ends('wechat', opened, starts=True)

    async def test_cleared_later_ends_it_as_any_order(self):
        """After the change of form the order knows its conversation."""
        await self.queue_old('phone')
        self.start_serve()
        self.assertTrue(self.checkpoint()['ok'])
        self.stop_serve()
        self.hook(self.sid)
        self.start_serve()
        self.refused()

    @cases(False, True)
    async def test_cleared_where_no_file_can_be_made(self, beside_another):
        """Also with an order of today's, from some other conversation, in the same file."""
        await self.queue_old('phone')
        if beside_another:
            data = json.loads(self.orders.read_text())
            row = data['runs'][self.key]
            data['runs']['run:other'] = {**row, 'pins': {**row['pins'], 'channel': None, 'process': [1, '1', str(uuid.uuid4())]}}
            self.orders.write_text(json.dumps(data))
        (self.host.st.root / shared_hook.CLEARED).write_text('')
        self.hook(self.sid)
        (self.host.st.root / shared_hook.CLEARED).unlink()
        self.start_serve()
        self.refused()
        self.assertFalse(self.orders.exists())

    async def test_not_attached_yet(self):
        """The terminal is closed: the conversation is the one the old serve followed last."""
        await self.queue_old('phone')
        self.host.st.set_agent_session('claude', self.sid)
        self.start_serve()
        session, self.agent.session = self.agent.session, None
        with mock.patch.object(shared, 'claude_sessions', return_value=[]):
            self.assertTrue(self.checkpoint()['ok'])
            self.assertEqual(self.book.runs[self.key].ticket.order.process, [None, None, self.sid])
            self.assertTrue(self.checkpoint()['ok'])
            self.stop_serve()
            self.hook(self.sid)
            self.agent.session = session
            self.start_serve()
            self.agent.session = None
            self.refused()

    # ------------------------------------------------------------ unbound while the new version was put in
    @cases(None, 'owner', 'other')
    async def test_wechat_unbound_meanwhile(self, then):
        await self.ends('wechat', lambda: (self.unbind_wechat(), then and self.bind_wechat(then)))

    async def test_wechat_goes_on(self):
        """That file is written at every message; only a new binding counts."""
        def busy():
            store = wechat_store.Store(self.host.st)
            store.count('received')
            store.close()
        await self.ends('wechat', busy, starts=True)

    @cases(dict(enabled=False), dict(address='new@example.test', generation='g2'), dict(allow=[dict(addr=OTHER, role='owner')]),
           dict(allow=[dict(addr=AUTHOR, role='guest')]),
           dict(poll_minutes=9))                       # only this changed: 0.33.2 left nothing to tell it from the others
    async def test_mail_unbound_meanwhile(self, change):
        await self.ends('email', lambda: self.mail(**change))

    async def test_phone_unpaired_meanwhile(self):
        await self.ends('phone', lambda: self.assertTrue(self.host.st.remove_device(self.remote.device)))

    @cases((AUTHOR, OTHER), (AUTHOR,), (OTHER,))
    async def test_mail_with_two_owner_addresses(self, left):
        """0.33.2 did not write down which one it was, so both have to stay."""
        real = self.mail
        with mock.patch.object(self, 'mail', lambda: real(allow=[dict(addr=a, role='owner') for a in (AUTHOR, OTHER)])):
            await self.queue_old('email')
        self.start_serve()
        self.assertTrue(self.checkpoint()['ok'])
        self.mail(allow=[dict(addr=a, role='owner') for a in left])
        self.admitted_once() if len(left) == 2 else self.refused()

    # ------------------------------------------------------------ what is no order of that version
    async def test_telegram_gave_no_work_then(self):
        await self.queue_old('wechat')
        self.orders.write_text(self.orders.read_text().replace('"source": "wechat"', '"source": "telegram"'))
        self.start_serve()
        self.refused()

    async def test_todays_order_with_its_newer_pins_taken_out(self):
        self.owner = await self.message('wechat')
        self.queue()
        self.stop_serve()
        data = json.loads(self.orders.read_text())
        for name in owner.queued_authority.Order.LATER:
            del data['runs'][self.key]['pins'][name]
        self.orders.write_text(json.dumps(data))
        self.start_serve()
        self.refused()

    @cases('wechat', 'email')
    async def test_unreadable_for_a_moment(self, kind):
        """Nothing is decided then: neither started nor given up."""
        await self.queue_old(kind)
        self.start_serve()
        with owner.Unreadable.busy_disk(self, owner.Unreadable.FILES[kind]):
            self.assertEqual(self.control('ready', 902, key=self.key)['error'], 'host_starting')
        self.assertTrue(self.orders.exists())
        self.restart_serve()
        self.admitted_once()


class Live(owner.queued.Restarts):
    """The whole way: a real serve with that version's order book, its control socket and a real wrapper; then today's serve."""
    async def upgraded(self, meanwhile=None):
        real, old = owner.queued._host, released()

        def host(st, sent):
            made = real(st, sent)
            made.dispatch_registrations = old.Book(made)
            return made
        with mock.patch.object(owner.queued, '_host', host), mock.patch.object(old, 'sys', owner.queued.registration.sys):
            await self.up()
            await self.queue()
            sid = self.host.agent.session['sessionId']
            await self.down()
        row, = json.loads((self.st.root / 'busy' / 'orders.json').read_text())['runs'].values()
        self.assertNotIn('process', row['pins'])
        if meanwhile:
            meanwhile(self.st.root, sid)
        await self.up()

    async def test_upgrade(self):
        await self.upgraded()
        await self.started_once()

    async def test_upgrade_after_a_clear(self):
        await self.upgraded(owner.cleared)
        (self.work / 'predecessor.running').unlink()
        await asyncio.wait_for(self.wrapper.communicate(), owner.queued.LIMIT)
        self.assertEqual((self.wrapper.returncode, (self.work / 'payload').exists()), (1, False))


class Received(Tail):
    """N3: the owner unbinds or binds again while the message still waits for its turn."""
    CHANGES = {'wechat': (lambda self: self.unbind_wechat(), lambda self: (self.unbind_wechat(), self.bind_wechat('other')),
                          lambda self: (self.unbind_wechat(), self.bind_wechat())),
               'email': (lambda self: self.mail(enabled=False), lambda self: self.mail(address='new@example.test', generation='g2'),
                         lambda self: self.mail(allow=[dict(addr=OTHER, role='owner')]))}

    @cases(*[(kind, number) for kind in CHANGES for number in range(3)])
    async def test_unbound_while_it_waits(self, case):
        kind, number = case
        self.assertTrue(self.turn(await self.message(kind)), 'the control')
        send = await self.message(kind)
        before, pages, trust = dict(vars(send)), len(self.host.hist.turns), provenance.untrusted_turn(self.agent)
        self.CHANGES[kind][number](self)
        self.not_owner(send)
        self.assertIsNone(claude_children.Launch.capture(self.roster, send))
        # Delivered and read as always, nobody asked, nothing said.
        self.assertIs(self.agent.cur_send, send)
        self.assertEqual({k: before[k] for k in ('text', 'source', 'state')}, {k: vars(send)[k] for k in ('text', 'source', 'state')})
        self.assertIn('queue the nightly job', send.text)
        self.assertEqual(provenance.untrusted_turn(self.agent), trust)
        self.assertEqual((self.cards(), len(self.host.hist.turns)), ([], pages))
        self.assertTrue(self.turn(await self.message(kind)), 'the next message, under the binding of now')


    @cases('wechat', 'email')
    async def test_binding_not_known_when_it_came_in(self, kind):
        """Not known is not "none", which is what an unbound channel reads as when the turn begins."""
        send = await self.message(kind)
        for unread in (False, True):
            self.host.__dict__.update(_channel_received={}, _channels_seen={})
            with owner.Unreadable.busy_disk(self, owner.Unreadable.FILES[kind]) if unread else contextlib.nullcontext():
                owner_channels.received(self.host, send.turn, send.source)
            self.assertEqual(owner_channels.still_bound(self.host, send, send.source), not unread)
        self.unbind_wechat() if kind == 'wechat' else self.mail(enabled=False)
        self.not_owner(send)


class HistoryOff(Tail):
    """N8: `agentj history off` while serve runs counts the pages from 1 again."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        server = await asyncio.start_unix_server(self.host.on_ctl, path=str(self.host.st.sock_path))      # as serve starts it
        self.addCleanup(server.close)

    async def history_off(self):
        """The real command, which tells the running serve through its control socket."""
        before = self.host.hist
        command = await asyncio.create_subprocess_exec(
            sys.executable, '-m', 'agentj.cli', 'history', 'off', stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            env={**os.environ, 'AGENTJ_STATE_DIR': str(self.host.st.root), 'PYTHONPATH': os.pathsep.join(sys.path)})
        _, err = await asyncio.wait_for(command.communicate(), 60)
        self.assertEqual(command.returncode, 0, err.decode())
        self.assertIsNot(self.host.hist, before)
        self.assertFalse(self.host.hist.on)

    async def say(self, kind):
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.agent.cur_send = None
        await {'wechat': self.say_wechat, 'email': self.say_mail, 'telegram': self.incoming}[kind]()
        return self.agent.cur_send

    @cases(('wechat', 'telegram'), ('telegram', 'email'), ('wechat', 'wechat'))       # the last one bound again
    async def test_new_messages_give_work(self, case):
        first, then = case
        self.enroll(owner.OWNER)
        self.bind_wechat()
        self.mail()
        pages = []
        for _ in range(3):
            send = await self.say(first)
            self.assertTrue(self.turn(send), 'the control')
            pages.append(send.turn)
        await self.history_off()
        if first == then:
            self.bind_wechat()
        again = []
        for _ in range(5):
            send = await self.say(then)
            again.append(send.turn)
            self.assertTrue(self.turn(send), (pages, again))
        self.assertTrue(set(pages) & set(again), 'a page number came back')

    @cases('wechat', 'email', 'telegram')
    async def test_unbound_while_it_waits_still_gives_none(self, kind):
        """Also for a message whose page number an older one had, and for that older one."""
        self.enroll(owner.OWNER)
        self.bind_wechat()
        self.mail()
        old = [await self.say(kind) for _ in range(3)]
        await self.history_off()
        self.bind_wechat() if kind == 'wechat' else self.mail(generation='g2') if kind == 'email' else self.enroll(owner.OWNER)
        new = [await self.say(kind) for _ in range(3)]
        self.assertTrue({s.turn for s in old} & {s.turn for s in new}, 'a page number came back')
        for send in old:
            self.assertFalse(self.turn(send))
        self.assertTrue(self.turn(new[0]), 'the control')
        self.unbind_wechat() if kind == 'wechat' else self.mail(enabled=False) if kind == 'email' else self.enroll(owner.OWNER + 1)
        for send in new:
            self.not_owner(send)


class Ends(Tail):
    async def queued(self, kind='wechat'):
        self.owner = await self.message(kind)
        self.queue()

    def reopened(self):
        self.start_serve()
        self.agent.session = {**self.agent.session, 'sessionId': str(uuid.uuid4())}

    # ------------------------------------------------------------ N2
    async def test_clear_on_a_full_disk(self):
        """Files can be made but nothing can be written into them."""
        await self.queued()
        self.stop_serve()
        code = ('import resource,runpy,signal,sys;signal.signal(signal.SIGXFSZ,signal.SIG_IGN);'
                'resource.setrlimit(resource.RLIMIT_FSIZE,(0,0));sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name="__main__")')
        subprocess.run([sys.executable, '-c', code, shared_hook.__file__, str(self.host.st.root / 'shared-claude.sock'), 'SessionEnd'],
                       input=json.dumps(clear_event(self.sid)).encode(), check=True, timeout=30)
        self.reopened()
        self.refused()

    @cases(None, str(uuid.uuid4()))              # its own conversation, another one
    async def test_clear_where_no_file_can_be_made(self, other):
        await self.queued()
        self.stop_serve()
        (self.host.st.root / shared_hook.CLEARED).write_text('')       # in the way of the folder
        self.assertEqual(self.hook(other or self.sid).returncode, 0)
        (self.host.st.root / shared_hook.CLEARED).unlink()
        self.reopened()
        self.admitted_once() if other else self.refused()

    # ------------------------------------------------------------ N4
    async def test_each_order_is_told_once(self):
        """Two orders whose own conversations' records cannot be read, and one that is fine."""
        await self.queued()
        first = self.book.runs[self.key]
        first.ticket.contract['label'] = 'job one'
        first.ticket.order.contract = owner.queued_authority.digest(first.ticket.contract).hex()
        for number, key in ((2, 'run:two'), (3, 'run:fine')):
            run = self.book.runs[key] = copy.copy(first)
            run.ticket = copy.copy(first.ticket)
            run.ticket.contract = {**first.ticket.contract, 'label': f'job {number}'}
            order = run.ticket.order = copy.copy(first.ticket.order)
            order.ticket, order.original, order.process = run.ticket, None, [1, '1', str(uuid.uuid4())]
            order.contract = owner.queued_authority.digest(run.ticket.contract).hex()
        broken = [self.host.st.root / shared_hook.CLEARED / self.book.runs[k].ticket.order.process[2] for k in (self.key, 'run:two')]
        for turn in range(2):                    # the same trouble again, after it was over, is told again
            for path in broken:
                path.mkdir(parents=True)
            for _ in range(20):
                self.wall.return_value += 16
                self.mono.return_value += 16
                answers = [self.control('wait', 902, key=k, poll=True) for k in (self.key, 'run:two', 'run:fine')]
                self.assertEqual([a['ok'] for a in answers], [False, False, True])
            self.assertEqual([sum(f'「{name}」' in text for text in self.notices()) for name in ('job one', 'job 2', 'job 3')],
                             [turn + 1, turn + 1, 0])
            for path in broken:
                path.rmdir()
            self.assertTrue(all(self.control('wait', 902, key=k, poll=True)['ok'] for k in (self.key, 'run:two')))

    # ------------------------------------------------------------ N5
    async def test_wechat_file_away_and_back(self):
        self.bind_wechat()
        source, file = provenance.wechat_owner(), self.host.st.root / 'wechat.bin'
        before = owner_channels.bound(self.host, source)
        self.assertIsNotNone(before)
        file.rename(file.with_name('away'))
        self.assertIsNone(owner_channels.bound(self.host, source))
        file.with_name('away').rename(file)
        self.assertEqual(owner_channels.bound(self.host, source), before)

    # ------------------------------------------------------------ N6
    async def test_a_left_over_hook_makes_no_state_folder(self):
        root = self.host.st.root.parent / 'removed'
        for made in (False, True):
            if made:
                root.mkdir(mode=0o700)
            subprocess.run([sys.executable, shared_hook.__file__, str(root / 'shared-claude.sock'), 'SessionEnd'],
                           input=json.dumps(clear_event(self.sid)).encode(), check=True, timeout=30)
            self.assertEqual((root.exists(), (root / shared_hook.CLEARED / self.sid).exists()), (made, made))
        shutil.rmtree(root)

    # ------------------------------------------------------------ N7
    @cases(*[(kind, withdrawn) for kind in owner.Unreadable.FILES for withdrawn in (False, True)])
    async def test_one_failed_read_after_the_handover_notice(self, case):
        kind, withdrawn = case
        await self.queued(kind)
        self.assertTrue(self.checkpoint()['ok'])
        self.book.notified(self.agent)
        self.assertTrue(self.book.runs[self.key].detached)
        with owner.Unreadable.busy_disk(self, owner.Unreadable.FILES[kind]):
            self.assertEqual(self.control('wait', 902, key=self.key, poll=True)['error'], 'host_starting')
            if withdrawn:
                owner.queued.continuation.invalidate(self.agent)
        self.assertFalse(self.orders.exists(), 'never for the next serve')
        self.assertEqual(self.control('wait', 902, key=self.key, poll=True)['ok'], not withdrawn)


for _case, _base in ((Tail, owner.queued.Refusals), (Upgrade, owner.queued.Refusals), (Received, owner.queued.Refusals),
                     (HistoryOff, owner.queued.Refusals), (Ends, owner.queued.Refusals), (Live, owner.queued.Restarts)):
    for _name in dir(_base):
        if _name.startswith('test_'):
            setattr(_case, _name, None)          # they run in their own module
del _case, _base                                 # or the loader runs those classes too

if __name__ == '__main__':
    unittest.main()
