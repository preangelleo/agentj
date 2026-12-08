"""Inspector regression from check-037.log (baseline ae7fac6d87)."""

import unittest
from datetime import datetime, timezone
from itertools import permutations
import time

from agentj import event_inbox, preferences
from test_0313_inbox_digest_boundaries import Fixture, THREAD_A

class Independence(Fixture):
    async def test_identical_failed_ticket_renumbered_by_sender(self):
        h = await self.hook('ticket-watch')
        for attempt in ('delivery-a', 'delivery-b'):
            await self.webhook(h, attempt, unit='support-ticket-watch', status='failed',
                               summary=f'新工单 {THREAD_A} 自动处理失败', run_id='ticket-job-1',
                               run_url='https://example.test/runs/ticket-job-1')
            await self.flush()
        print(f'first failure and identical retry: {len(self.host.agent.sent)} turns, window={event_inbox.WINDOW}s')
        self.assertEqual(len(self.host.agent.sent), 1)
        self.assertEqual(self.rows(), [])

    async def test_identical_failure_with_owner_action_folds_but_changed_action_wakes(self):
        h = await self.hook('ticket-watch')
        for i, (action, turns) in enumerate((('检查失败日志', 1), ('检查失败日志', 1), ('决定是否回退', 2))):
            await self.webhook(h, f'action-{i}', unit='support-ticket-watch', status='failed',
                               summary=f'新工单 {THREAD_A}', decision=action)
            self.assertEqual(await self.flush(), turns)
        self.assertEqual(self.rows(), [])

    async def test_failure_dedupe_is_scoped_to_source_ticket_status_and_window(self):
        watch = await self.hook('ticket-watch')
        failures = await self.hook('automation-failure')
        ib = self.host.notice_inbox
        now = time.time()
        ib.clock = self.svc.clock = lambda: now
        for i, (hook, ticket, status, expected) in enumerate((
            (watch, THREAD_A, 'partial', 1),
            (watch, THREAD_A, 'failed', 2),
            (watch, THREAD_A, 'error', 2),
            (failures, THREAD_A, 'failed', 3),
            (watch, 'st_' + 'B' * 22, 'failed', 4),
        )):
            await self.webhook(hook, f'delivery-{i}', unit='support-ticket-watch',
                               status=status, summary=f'新工单 {ticket}')
            self.assertEqual(await self.flush(), expected)
        now += event_inbox.WINDOW
        await self.webhook(watch, 'delivery-next-window', unit='support-ticket-watch',
                           status='failed', summary=f'新工单 {THREAD_A}')
        self.assertEqual(await self.flush(), 5)
        self.assertEqual(self.rows(), [])

    async def test_all_orders_and_simultaneous_ticket_arrival(self):
        h = await self.hook('ticket-watch')
        from asyncio import gather
        for i, order in enumerate((*permutations(('local', 'bug', 'watch')), ('simultaneous',))):
            thread = 'st_' + f'{i:022d}'
            async def send(route):
                if route == 'watch':
                    await self.webhook(h, f'watch-{i}', unit='support-ticket-watch', status='partial',
                                       summary=f'新工单 {thread}')
                elif route == 'local':
                    self.support(thread)
                else:
                    self.support(thread, '新的 bug 报告')
            self.svc.minute.clear()  # each fixture order represents a fresh source burst
            if order == ('simultaneous',):
                await gather(*(send(route) for route in ('local', 'bug', 'watch')))
            else:
                for route in order:
                    await send(route)
            self.assertEqual(await self.flush(), i + 1, order)
        print('all six arrival orders, and concurrent arrival: one turn each')

    async def test_default_publications_and_owner_routine(self):
        h = await self.hook('publishing')
        owner = await self.hook('owner-routine', target='owner')
        await self.webhook(h, 'youtube-linked', unit='youtube-status', run_url='https://example.test/work/1')
        await self.webhook(h, 'youtube-unlinked', unit='youtube-status', run_url='')
        await self.webhook(h, 'other-work', unit='other', publish_url='https://example.test/work/2')
        await self.webhook(owner, 'owner-routine')
        self.assertEqual(len(self.host.agent.sent), 2)
        self.assertEqual(self.host.pushed, [])
        self.assertIn('/work/1', self.host.agent.sent[0].text)
        self.assertIn('/work/2', self.host.agent.sent[1].text)
        self.assertEqual(sorted(r['unit'] for r in self.rows()), ['nightly-backup', 'youtube-status'])
        result = await self.svc.cli({'t': 'wait', 'id': owner['id'], 'timeout': 1})
        self.assertIn('无需单独回复', result['text'])
        self.assertNotIn('必须给一条人话回执', result['text'])

    def test_long_queue_keeps_every_accepted_entry(self):
        ib = self.host.notice_inbox
        count = 1250
        for i in range(count):
            rep = {'unit': f'unit-{i%65:02d}', 'status': 'ok',
                   'summary': f'case-{i:04d} ' + '长'*126,
                   'run_url': f'https://example.test/run/{i:04d}/' + 'x'*210}
            ib.queue(event_inbox.row('fixture', rep, f'd{i}'))
        result = ib.run_digest('2026-12-08')
        self.assertEqual(result, 'queued')
        text = self.host.pages[-1]['text']
        present = sum(f'case-{i:04d} ' in text for i in range(count))
        print(f'valid rows={count}; delivered={present}; missing={count-present}; last-present={"case-1249 " in text}')
        self.assertEqual(present, count)
        self.assertIn('另有 455 条', text)

    def test_dec08_local_schedule_and_repeat(self):
        ib = self.host.notice_inbox
        ib.queue(event_inbox.row('fixture', {'unit':'backup', 'status':'ok', 'summary':'12 files'}, 'run1'))
        check = lambda h, m: datetime(2026, 12, 8, h, m, tzinfo=timezone.utc).timestamp()
        self.assertIsNone(ib.due(check(11, 59)))
        self.assertEqual(ib.due(check(12, 0)), '2026-12-08')
        self.assertEqual(ib.run_digest('2026-12-08'), 'queued')
        self.assertIn('12 files', self.host.agent.sent[0].text)
        self.assertIsNone(ib.due(check(12, 1)))
        self.assertEqual(len(self.host.agent.sent), 1)
        self.host.preferences = preferences.validate({'notify': {'digest_timezone': 'America/New_York'}})
        self.assertIsNone(ib.due(datetime(2026, 12, 10, 1, 59, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(ib.due(datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc).timestamp()), '2026-12-09')

if __name__ == '__main__':
    unittest.main(verbosity=2)
