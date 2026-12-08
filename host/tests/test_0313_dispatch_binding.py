"""Detached dispatch grants are issued and completed only by their verified processes."""
import _hermetic  # noqa: F401,I001

import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import test_0311_continuation as prior
from agentj import approval_review, busy, busy_launch, busy_registration as registration, continuation, provenance
from agentj.compose import Send

UNIT = 'fixture-dispatch.service'


class Binding(prior.Flow):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.host.st.set_agent_session(self.agent.kind, prior.SESSION)
        self.agent.proc.pid = 900
        self.host.busy.context['own'] = {'pid': 900, 'proc_start': '1'}
        self.host.agent_turn_start(self.owner.text, self.owner)
        opened = self.host.busy.launch.open[0]
        self.table = {900: (1, 900, '1', opened - 10), 901: (900, 900, '2', opened + .1)}
        self.book = self.host.dispatch_registrations
        self.contract = dict(argv='0' * 64, cwd=str(self.workdir()), who='fixture', kind='ceo',
                             label='write a fixture', report=None, harness='codex', ok_exit=None)
        self.enterContext(mock.patch.object(self.book, '_cwd', return_value=True))
        self.wrapper = self.enterContext(mock.patch.object(registration, '_matches_wrapper', return_value=True))
        self.enterContext(mock.patch.object(busy, 'current_unit_of', return_value=UNIT))

    def control(self, operation, pid, **payload):
        return self.book.handle(dict(cmd='busy_dispatch_' + operation, **payload), pid, os.getuid(), self.table)

    def register(self, pid=901, inspection=False, repair=False):
        return self.control('register', pid, contract=self.contract, inspection=inspection, repair=repair, unit=UNIT)

    def spawn(self, pid, parent=1):
        tick = int(time.clock_gettime(time.CLOCK_BOOTTIME) * busy_launch.HZ)
        self.table[pid] = parent, pid, str(tick + pid), time.time()

    def claim(self, reply, pid=902, contract=None):
        return self.control('claim', pid, ticket=reply['ticket'], contract=contract or self.contract)

    def end_turn(self):
        self.note('result')
        self.idle()
        self.host.agent_turn_end()

    def notification(self):
        notifier = self.host.background_done
        notifier.last_sent = 0
        with mock.patch.object(notifier, 'ready', return_value=True), mock.patch.object(self.agent, 'submit'):
            send = notifier.tick()
        self.assertIsNotNone(send)
        self.agent.cur_send = send
        self.host.agent_turn_start(send.text, send)
        self.roster.sent(f'host-notice-{send.turn}', send)
        self.note('user', uuid=f'host-notice-{send.turn}', isReplay=True,
                  message={'role': 'user', 'content': send.text})
        return send

    async def test_detached_finish_opens_permission_and_followup_registration(self):
        ticket = self.register()
        self.assertTrue(ticket['ok'])
        self.spawn(902)
        run = self.claim(ticket)
        self.assertTrue(run['ok'])  # systemd can start before the owner turn has returned
        self.assertFalse(self.claim(ticket)['ok'])
        self.spawn(903)
        self.assertFalse(self.control('finish', 903, key=run['key'], code=0)['ok'])
        self.assertTrue(self.control('finish', 902, key=run['key'], code=1)['ok'])
        self.assertFalse(self.control('finish', 902, key=run['key'], code=0)['ok'])
        self.end_turn()
        self.notification()
        await self.continues()
        _, result = await self.call('Bash', {'command': '~/bin/dispatch-ceo --unit followup --prompt-file brief.md'})
        self.assertEqual('allow', result['behavior'])
        self.table[901] = 900, 900, '3', self.host.busy.launch.open[0] + .1
        origin = approval_review.ORIGIN.set({})
        try:
            followup = self.register()
            self.assertEqual(approval_review.ORIGIN.get(), {})
        finally:
            approval_review.ORIGIN.reset(origin)
        self.assertTrue(followup['ok'])
        self.spawn(904)
        next_run = self.claim(followup, 904)
        self.assertTrue(next_run['ok'])
        self.end_turn()
        self.assertTrue(self.control('finish', 904, key=next_run['key'], code=0)['ok'])
        self.notification()
        await self.continues()
        await self.refused('Bash', {'command': 'stripe charges create --amount 100 --currency usd'})

    async def test_only_live_inspector_supervisor_can_register_a_bounded_repair(self):
        inspection = self.register(inspection=True)
        leaf = self.register()
        self.spawn(902)
        self.spawn(903)
        inspector = self.claim(inspection)
        construction = self.claim(leaf, 903)
        self.assertTrue(inspector['ok'] and construction['ok'])
        self.end_turn()
        self.spawn(904, 902)
        self.spawn(905, 903)
        self.assertFalse(self.register(904, repair=True)['ok'])
        self.assertFalse(self.control('start', 903, key=inspector['key'], child=904)['ok'])
        self.assertTrue(self.control('start', 902, key=inspector['key'], child=904)['ok'])
        self.assertFalse(self.register(905, repair=True)['ok'])
        self.spawn(906, 904)
        self.assertTrue(self.register(906, repair=True)['ok'])
        self.assertFalse(self.register(906, repair=True)['ok'])
        child_inspection = self.register(906, inspection=True, repair=True)
        self.assertTrue(child_inspection['ok'])
        child_ticket = self.book.tickets[registration._digest(child_inspection['ticket'])]
        original = self.book.runs[inspector['key']].ticket
        self.assertIs(child_ticket.grant, original.grant)
        self.assertEqual(child_ticket.depth, original.depth + 1)
        child_ticket.depth = registration.MAX_REPAIRS
        self.spawn(907)
        child_run = self.claim(child_inspection, 907)
        self.spawn(908, 907)
        self.spawn(909, 908)
        self.assertTrue(self.control('start', 907, key=child_run['key'], child=908)['ok'])
        self.assertFalse(self.register(909, repair=True)['ok'])

    async def test_forgeries_mismatch_expiry_and_foreign_ingress(self):
        self.spawn(902)
        self.assertFalse(self.control('claim', 902, ticket='0' * 64, contract=self.contract)['ok'])
        ticket = self.register()
        self.spawn(902)
        self.assertFalse(self.claim(ticket, contract=dict(self.contract, argv='1' * 64))['ok'])
        self.assertFalse(self.claim(ticket)['ok'])
        ticket = self.register()
        self.spawn(902)
        self.wrapper.return_value = False
        self.assertFalse(self.claim(ticket)['ok'])
        self.wrapper.return_value = True
        ticket = self.register()
        self.spawn(902)
        with mock.patch.object(busy, 'current_unit_of', return_value='another.service'):
            self.assertFalse(self.claim(ticket)['ok'])
        ticket = self.register()
        self.spawn(902)
        row = self.book.tickets[registration._digest(ticket['ticket'])]
        row.grant.roots[0].until = time.monotonic() - 1
        self.assertFalse(self.claim(ticket)['ok'])
        self.assertFalse(self.register(902)['ok'])
        self.end_turn()
        hook = Send('say', 'webhook', 3, text='external', source=provenance.system())
        hook.hook_notice = {'hook': 'fixture'}
        self.agent.cur_send = hook
        self.host.agent_turn_start(hook.text, hook)
        self.table[901] = 900, 900, '9', self.host.busy.launch.open[0] + .1
        self.assertFalse(self.register()['ok'])

    async def test_unbound_receipt_cannot_claim_a_registered_generation(self):
        ticket = self.register()
        self.spawn(902)
        claimed = self.claim(ticket)
        self.assertTrue(claimed['ok'])
        self.end_turn()
        it = busy.item(claimed['key'], 'outsider', 'ceo', since=claimed['since'], cwd=self.contract['cwd'])
        it.update(dispatch_bound=True, chain=self.book.runs[claimed['key']].ticket.chain)
        busy.write_finished(self.host.st.root, it, 0)
        self.host.busy.refresh_outside(units=False)
        self.notification()
        self.assertIsNone(continuation.current(self.host))
        _, result = await self.call('Bash', {'command': 'python3 -m unittest test_acceptance'})
        self.assertEqual('deny', result['behavior'])


class TicketFile(unittest.TestCase):
    def test_private_single_use_file_and_no_follow(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ticket'
            args = SimpleNamespace(token_file=path, dispatch_token_file=path, who='fixture', kind='ceo',
                                   label='line', report=None, harness='codex', inspection=False, repair=False,
                                   unit=UNIT)
            token = '5' * 64
            with mock.patch.object(registration, '_ctl', side_effect=[{'ok': True, 'ticket': token}, {'ok': True}]) as ctl:
                self.assertEqual(registration.register_cli(folder, args, ['printf', 'fixture']), 0)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(registration.claim_cli(folder, args, ['printf', 'fixture']), {'ok': True})
                self.assertFalse(path.exists())
                self.assertEqual(registration.claim_cli(folder, args, ['printf', 'fixture']), {})
                self.assertEqual(ctl.call_count, 2)
            other = path.with_name('other')
            other.touch(mode=0o600)
            path.symlink_to(other)
            with mock.patch.object(registration, '_ctl') as ctl:
                self.assertEqual(registration.claim_cli(folder, args, ['printf', 'fixture']), {})
                ctl.assert_not_called()
            self.assertTrue(other.exists())
