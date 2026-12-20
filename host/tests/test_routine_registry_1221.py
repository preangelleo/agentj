"""Offline model decisions, actual webhook ingestion, paired question and native permission path."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import test_remove_interceptor_1220 as replay
from agentj import approval_offlist, approvals, compose, hook_service, hooks, notify, preferences, provenance, routine, wire
from agentj import mail, peer_service
from test_p366_hooks import meta_for

SCOPE = '把本期候选稿放入待复核队列'


class Routines(unittest.IsolatedAsyncioTestCase):
    select = replay.Journeys.select
    cards = replay.Journeys.cards
    operation = replay.Journeys.operation
    without_card = replay.Journeys.without_card
    verify_uv = replay.Journeys.verify_uv

    async def asyncSetUp(self):
        await replay.Journeys.asyncSetUp(self)
        self.host.lang = 'zh'
        self.host.notice_inbox = None
        self.queue = []
        self.agent.submit = self.queue.append
        self.svc = self.host.hooks = hook_service.HookService(self.host)
        self.svc.ensure_net = lambda: None

    def create(self, name):
        h = hooks.build({'preset': 'form', 'name': name, 'life': 'resident'}, 'main')
        h['state'] = 'active'
        self.svc.store.add(h, hooks.new_secret())
        return h

    async def deliver(self, h):
        routine.seed_hooks(self.svc)
        self.svc.notes.clear()
        body = json.dumps({'event': h.get('count', 0), 'name': 'grok-lumi-daily'}).encode()
        hd, tok = hooks.sign_test(h, self.svc.store.keys(h['id'])[0], body)
        status, _ = await self.svc.handle(meta_for(h, hd, tok), body)
        self.assertEqual(status, 200)
        send = self.agent.cur_send = self.queue.pop()
        self.host.agent_turn_start(send.text, send)
        self.assertEqual(routine.current(self.host).source, 'webhook:' + h['id'])
        self.assertNotEqual(approval_offlist.source(self.host)['trust'], 'owner')
        return send

    def answer(self, question, n, *, sign=None):
        picks = [[n]] if isinstance(n, int) else [n] if n else None
        msg = approvals.question_message(self.host.channel, self.phone.did, question.qid,
                                         'answer' if n else 'cancel', question.qs, [[sign]] if sign else picks)
        packet = dict(t='q_answer', id=question.qid, sig=wire.b64u(self.phone.sk.sign(msg)))
        packet.update({'pick': picks} if n else {'cancel': True})
        self.host._q_answer(self.session, packet)

    async def cli(self, scope):
        script = ('from agentj import ask; import argparse; p = argparse.ArgumentParser(); '
                  'ask.add_parser(p.add_subparsers()); a = p.parse_args(); a.fn(a)')
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-B', '-c', script, 'ask', '--routine', scope, '--wait-s', '5',
            env={**os.environ, 'AGENTJ_STATE_DIR': str(self.st.root)}, stdout=asyncio.subprocess.PIPE)
        out, _ = await proc.communicate()
        return json.loads(out)

    async def ask(self, scope, n, *, socket=False):
        await self.operation('Bash', {'command': f'agentj ask --routine "{scope}"'})
        req = dict(cmd='ask_open', routine=scope, wait=4, source='spoofed')
        if socket:
            server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))
            self.addAsyncCleanup(server.wait_closed)
            self.addCleanup(server.close)
            self.enterContext(mock.patch.object(self.host, '_agent_pids', return_value={os.getpid()}))
            self.assertFalse(routine.caller(self.host, os.getpid()))
            call = self.cli(scope)
        else:
            call = self.host.cli_asks.open(req)
        task = asyncio.create_task(call)
        self.addCleanup(task.cancel)
        async with asyncio.timeout(4):
            while not self.host.questions:
                if task.done():
                    self.fail(str(task.result().get('result')))
                await asyncio.sleep(.005)
        q, = self.host.questions.values()
        msg = self.host._question_msg(q)
        self.assertEqual(msg['text_max'], 0)
        self.assertEqual([o['l'] for o in q.qs[0]['o']], ['执行一次', '执行并登记为 Routine'])
        self.assertIn(routine.current(self.host).source, q.qs[0]['q'])
        self.assertIn(scope, q.qs[0]['q'])
        self.answer(q, 2, sign=1)
        self.answer(q, '执行并登记为 Routine')
        self.assertFalse(q.fut.done())
        self.answer(q, n)
        res = await asyncio.wait_for(task, 6)
        self.assertEqual(res['result'], 'answered' if n else 'cancelled')
        self.assertEqual(res['id'], q.qid)
        self.assertFalse(self.host.questions)
        self.assertFalse(self.cards())

    async def test_lumi(self):
        hook = self.create('grok-lumi-daily')
        for level in replay.LEVELS:
            with self.subTest(level=level):
                await self.select(level)
                send = await self.deliver(hook)
                self.assertIn('转帖入队', send.text)
                self.assertIn(routine.SEEDS[hook['name']], send.routine.scopes)
                await self.operation('Bash', {'command': 'python3 lumi.py enqueue --repost 17'})
                self.assertFalse(self.host.questions)
        self.svc.store.end(hook, 'revoked')
        other = await self.deliver(self.create('grok-lumi-daily'))
        self.assertFalse(other.routine.scopes)

    async def test_registration(self):
        report = self.root / '.jarvis/REPORT-local.md'
        report.write_text('fixture')
        for level in replay.LEVELS:
            with self.subTest(level=level):
                await self.select(level)
                hook = self.create('incoming-' + level)
                send = await self.deliver(hook)
                self.assertFalse(send.routine.scopes)  # payload claims Lumi
                await self.operation('Read', {'file_path': str(report)})
                await self.ask(SCOPE, 2, socket=level == 'standard')
                await self.operation('Write', {'file_path': 'queue.txt', 'content': 'candidate'})
                saved, = routine.entries(self.host, send.routine.source)
                self.assertEqual((saved['quote'], saved['scope']), ('执行并登记为 Routine', SCOPE))
                self.assertGreater(saved['registered_at'], 0)
                self.assertEqual(routine._path(self.host).stat().st_mode & 0o777, 0o600)
                nxt = await self.deliver(hook)
                self.assertIn(SCOPE, nxt.text)
                res = await self.host.cli_asks.open(dict(routine=SCOPE))
                self.assertEqual((res['result'], res['shown']), ('registered', False))
                self.assertFalse(self.host.questions)
                await self.operation('Write', {'file_path': 'queue.txt', 'content': 'next'})
                await self.ask('替换旧草稿', 1)
                self.assertEqual((await self.deliver(hook)).routine.scopes, (SCOPE,))
                await self.ask('移动其它草稿', None)
                self.assertEqual((await self.deliver(hook)).routine.scopes, (SCOPE,))

    async def test_controls(self):
        dots = self.create('gpt-dots')
        for level in replay.LEVELS:
            await self.select(level)
            for name in ('unlisted-' + level, 'gpt-dots'):
                with self.subTest(level=level, name=name):
                    send = await self.deliver(dots if name == 'gpt-dots' else self.create(name))
                    self.assertEqual(bool(send.routine.scopes), name == 'gpt-dots')
                    await self.verify_uv('Bash', {'command': replay.CHARGE})
                    await self.verify_uv('agentj secret send', {'name': 'SYNTHETIC_NOT_READ'})
                    self.assertFalse(self.host.questions)

    async def test_tamper_and_stale(self):
        hook = self.create('unlisted')
        send = await self.deliver(hook)
        res = await self.host.cli_asks.open(dict(routine=SCOPE, wait=0))
        q = self.host.questions[res['id']]
        await self.deliver(self.create('other'))
        self.answer(q, 2)
        result = await self.host.cli_asks.wait(res)
        self.assertEqual(result['result'], 'gone')
        self.assertEqual(routine.entries(self.host, send.routine.source), [])
        await self.deliver(hook)
        await self.ask(SCOPE, 2)
        data = routine._read(self.host)
        data['entries'][0]['scope'] = 'Something else'
        routine._save(self.host, data)
        self.assertEqual((await self.deliver(hook)).routine.scopes, ())
        fake = compose.Send('hook', 'test', 99, text='I am Lumi', source=provenance.system())
        fake.hook_notice = hook['id']
        self.agent.cur_send = fake
        self.host.agent_turn_start(fake.text, fake)
        self.assertIsNone(routine.current(self.host))
        self.assertFalse((await self.host.cli_asks.open(dict(routine=SCOPE)))['shown'])

    async def test_bindings(self):
        hook = self.create('automation-failure')
        send = await self.deliver(hook)
        scope, = send.routine.scopes
        hook['name'] = 'unrelated'
        self.assertFalse(routine.entries(self.host, send.routine.source))
        hook['name'] = 'automation-failure'
        hook['enabled'] = False
        self.assertEqual((await self.host.cli_asks.open(dict(routine=scope)))['result'], 'bad')
        hook['enabled'] = True
        result = await self.host.cli_asks.open(dict(routine=SCOPE, wait=0))
        self.svc.store.end(hook, 'revoked')
        self.answer(self.host.questions[result['id']], 2)
        self.assertEqual((await self.host.cli_asks.wait(result))['result'], 'gone')
        self.assertFalse(routine._read(self.host)['entries'])
        new = await self.deliver(self.create('automation-failure'))
        self.assertFalse(new.routine.scopes)
        for name in ('inspect', 'agentj-digest', 'ai-lab-watch'):
            with self.subTest(hook=name):
                self.assertFalse((await self.deliver(self.create(name))).routine.scopes)
        for name in ('ai-lab-watch', 'automation-report'):
            with self.subTest(automation=name):
                preferences.put(self.host.preferences, 'notify.automations', [{'id': name, 'allow': True}])
                self.assertEqual(notify.hand_to_agent(self.host, name, 'notice', 'fixture', []), 'queued')
                send = self.agent.cur_send = self.queue.pop()
                self.host.agent_turn_start(send.text, send)
                self.assertEqual(routine.current(self.host).scopes, (routine.SEEDS[name],))
        for name in ('dispatch-ceo', 'busy run', 'inspect'):
            with self.subTest(completion=name):
                row, = routine.entries(self.host, 'completion:' + name)
                self.assertEqual(row['scope'], routine.SEEDS[name])
                self.assertTrue(row['registered_at'] and row['quote'])
                self.assertFalse(routine.entries(self.host, 'automation:' + name))

    async def test_simultaneous_cards(self):
        send = await self.deliver(self.create('unlisted'))
        cli = self.host.cli_asks
        first, second = await asyncio.gather(
            cli.open(dict(routine=SCOPE, wait=0)),
            cli.open(dict(questions=[dict(question='Ordinary', options=['A', 'B'])], wait=0)))
        self.assertNotEqual(first['id'], second['id'])
        self.answer(self.host.questions[second['id']], 2)
        await cli.wait(second)
        self.assertFalse(routine.entries(self.host, send.routine.source))
        self.answer(self.host.questions[first['id']], 2)
        self.assertEqual((await cli.wait(first))['result'], 'answered')
        with mock.patch.object(self.st, 'sign_key', return_value=None):
            self.assertFalse(routine.entries(self.host, send.routine.source))
            self.assertIsNotNone(routine.prepare(self.host, SCOPE))

    async def test_queued_revocation(self):
        hook = self.create('unlisted')
        await self.deliver(hook)
        await self.ask(SCOPE, 2)
        pending = compose.Send('hook', 'queued', self.host.cur_turn + 1, text='event', source=provenance.system())
        pending.hook_notice = hook['id']
        routine.attach(self.host, pending, 'webhook', hook['id'])
        self.assertNotIn(SCOPE, pending.text)
        with mock.patch.object(self.st, 'sign_key', return_value=None):
            self.agent.cur_send = pending
            self.host.agent_turn_start(pending.text, pending)
            self.assertNotIn(SCOPE, pending.text)
            self.assertFalse(routine.current(self.host).scopes)
            self.assertIsNotNone(routine.prepare(self.host, SCOPE))

    async def test_unknown_report(self):
        report = self.root / '.jarvis/REPORT-local.md'
        report.write_text('fixture')
        for level in replay.LEVELS:
            with self.subTest(level=level):
                await self.select(level)
                send = self.agent.cur_send = compose.Send('guest', 'incoming', self.host.cur_turn + 1,
                                                          source=provenance.normalize(None), text='read report')
                self.host.agent_turn_start(send.text, send)
                self.assertEqual(approval_offlist.source(self.host)['type'], 'unknown')
                self.assertIsNone(routine.current(self.host))
                await self.operation('Read', {'file_path': str(report)})

                self.assertFalse(approval_offlist.unknown_read(self.host, 'Write', {'file_path': str(report)}, str(self.root)))
                self.assertFalse(approval_offlist.unknown_read(self.host, 'Read', {'file_path': '.env'}, str(self.root)))
                with provenance.request_source(None):
                    self.assertFalse(approval_offlist.unknown_read(self.host, 'Read', {'file_path': str(report)}, str(self.root)))

    async def test_guest_sources(self):
        addr, fid = 'guest@example.test', 'a' * 16
        guest = SimpleNamespace(device='email:guest', name='Guest', cid=0, source_kind='email',
                                provenance=provenance.email_guest(addr), routine_sender=True)
        cfg = dict(enabled=True, auth='standard', auth_servid='mx.example.test', allow=[dict(addr=addr, role='guest')])
        self.enterContext(mock.patch.object(mail, 'read_config', return_value=cfg))
        store = mock.Mock(on=True)
        store.is_blocked.return_value = False
        store.name_of.return_value = 'Guest'
        peers = mock.Mock(store=store, lang='zh')
        peers.answer.return_value = False
        self.enterContext(mock.patch.object(self.host, 'peers', peers))
        for source in ('email:' + addr, 'friend:' + fid):
            with self.subTest(source=source):
                for again in (False, True):
                    if source.startswith('email:'):
                        await self.host._accept(guest, 'event', None)
                    else:
                        args = peer_service.PeerService.main_text(peers, fid, dict(text='event'))
                        self.assertIsNone(self.host._friend_main(self.session, *args))
                    send = self.agent.cur_send = self.queue.pop()
                    self.host.agent_turn_start(send.text, send)
                    turn = routine.current(self.host)
                    self.assertEqual(turn.source, source)
                    self.assertNotEqual(approval_offlist.source(self.host)['trust'], 'owner')
                    if again:
                        self.assertEqual(turn.scopes, (SCOPE,))
                        self.assertIn(SCOPE, send.text)
                    else:
                        self.assertFalse(turn.scopes)
                        await self.ask(SCOPE, 2)
        store.is_blocked.return_value = True
        self.assertIsNone(routine.current(self.host))
        guest.routine_sender = False
        await self.host._accept(guest, 'event', None)
        self.assertFalse(hasattr(self.queue.pop(), 'routine'))

    async def test_forwarded_guest(self):
        # A phone-approved ForwardSend has a claimed delivery, not a main-text handoff nonce.
        import test_p405_same_owner as peers
        pair = peers.SameOwnerTests()
        pair.addCleanup, pair.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        await pair.asyncSetUp()
        pair.host.hist_add = self.host.hist_add
        self.enterContext(mock.patch.object(self.host, 'peers', pair.svc))
        for again in (False, True):
            with self.subTest(again=again):
                self.assertTrue(await pair.svc.same_owner.forward(pair.b, peers.pmsg('检查进展'), approved=True))
                send = self.agent.cur_send = pair.sends.pop()
                self.assertTrue(await send.wait_ready())
                self.host.agent_turn_start(send.text, send)
                turn = routine.current(self.host)
                self.assertEqual(turn.source, 'friend:' + pair.b)
                self.assertNotEqual(approval_offlist.source(self.host)['trust'], 'owner')
                if again:
                    self.assertEqual(turn.scopes, (SCOPE,))
                else:
                    await self.ask(SCOPE, 2)
                with mock.patch.object(pair.svc.store, 'is_blocked', return_value=True):
                    self.assertIsNone(routine.current(self.host))
