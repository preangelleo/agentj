"""Inspector boundary regressions from vr-inbox-digest-fix3-0313 checks 045 and 048."""

import asyncio
import errno
import json
import os
import time
from datetime import datetime, timezone
from unittest.mock import patch

from agentj import event_inbox, hooks
from test_0313_inbox_digest_boundaries import Fixture, THREAD_A
from test_p366_hooks import meta_for


class InspectionEdges(Fixture):
    async def test_retry_at_window_edges(self):
        hook = await self.hook('ticket-watch')
        start = time.time()
        clock = [start]
        self.host.notice_inbox.clock = self.svc.clock = lambda: clock[0]
        actual = []
        for i, seconds in enumerate((0, 1799, 1800)):
            clock[0] = start + seconds
            await self.webhook(hook, f'edge-{i}', unit='support-ticket-watch', status='failed',
                               summary=f'工单 {THREAD_A} 自动处理失败', run_url='https://example.test/run/same')
            actual.append(await self.flush())
        print(f'At 0, 1799, 1800 seconds: {actual}', flush=True)
        self.assertEqual(actual, [1, 1, 2])

    async def test_identical_failure_retried_after_a_distinct_action(self):
        hook = await self.hook('ticket-watch')
        instant = time.time()
        self.host.notice_inbox.clock = self.svc.clock = lambda: instant
        actual = []
        for i, action in enumerate(('查看失败日志', '人工确认回滚', '查看失败日志')):
            await self.webhook(hook, f'only-event-id-{i}', unit='support-ticket-watch', status='failed',
                               summary=f'工单 {THREAD_A} 自动处理失败', decision=action,
                               run_url='https://example.test/run/same')
            actual.append(await self.flush())
        print(f'Identical first/third business report, intervening distinct action: {actual}', flush=True)
        self.assertEqual(actual, [1, 2, 2])

    async def test_overflow_disk_write_rejection_and_exact_retry(self):
        ib = self.host.notice_inbox
        hook = await self.hook('fixture-capacity')
        ib.queue(event_inbox.row('fixture-capacity', {'status': 'ok', 'unit': 'backup'}, 'seed'))
        queue = ib.dir / 'digest.jsonl'
        seed = {'status': 'ok', 'unit': 'backup', 'summary': '长' * 140,
                'run_url': 'https://example.test/run/' + 'x' * 210}
        i = 0
        while queue.stat().st_size <= event_inbox.DIGEST_OVERFLOW_BYTES:
            ib.queue(event_inbox.row('fixture-capacity', seed, f'seed-{i}'))
            i += 1
        before_size = queue.stat().st_size
        target = 'capacity-edge-unique'
        report = {'schema': 'automation-report.v1', 'source': 'automation-report', 'status': 'ok',
                  'event_id': target, 'unit': 'backup', 'summary': target,
                  'run_url': f'https://example.test/run/{target}'}
        body = json.dumps(report).encode()
        headers, token = hooks.sign_test(hook, self.svc.store.keys(hook['id'])[0], body)
        headers.pop('X-Request-Id', None)
        meta = meta_for(hook, headers, token)
        with patch.object(hooks, 'HOOK_DAY_MAX', 1):
            with patch.object(ib, '_write', side_effect=OSError(errno.ENOSPC, 'fixture quota exhausted')) as write:
                first_code, _ = await self.svc.handle(meta, body)
            self.assertEqual(write.call_count, 1)
            retry_code, retry_result = await self.svc.handle(meta, body)
        due = ib.due(datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(due, '2026-12-08')
        digest = ib.run_digest(due)
        shown = target in self.host.pages[-1]['text']
        print(f'Queue bytes before overflow: {before_size}; write=ENOSPC; first HTTP={first_code}; '
              f'exact retry HTTP={retry_code}, duplicate={retry_result.get("duplicate", False)}; '
              f'21:00 digest={digest}, affected report present={shown}', flush=True)
        self.assertTrue(shown or not (200 <= first_code < 300), 'HTTP success with report missing from digest')
        self.assertEqual(first_code, 503)
        self.assertEqual((retry_code, retry_result), (200, {'ok': True}))
        self.assertEqual(digest, 'queued')
        self.assertEqual(self.host.pages[-1]['text'].count(f'https://example.test/run/{target}'), 1)

    async def test_overlap_cannot_ack_a_digest_write_that_fails(self):
        ib = self.host.notice_inbox
        hook = await self.hook('overlap')
        body = b'{"schema":"automation-report.v1","status":"ok","event_id":"overlap"}'
        headers, token = hooks.sign_test(hook, self.svc.store.keys(hook['id'])[0], body)
        meta = meta_for(hook, headers, token)
        reached_disk, resume = asyncio.Event(), asyncio.Event()
        to_thread = asyncio.to_thread

        async def pause_disk(fn, *args):
            reached_disk.set()
            await resume.wait()
            return await to_thread(fn, *args)

        with (patch.object(asyncio, 'to_thread', side_effect=pause_disk),
              patch.object(ib, '_write', side_effect=OSError(errno.ENOSPC, 'fixture quota exhausted'))):
            async with asyncio.TaskGroup() as group:
                first = group.create_task(self.svc.handle(meta, body))
                await reached_disk.wait()
                overlap, _ = await asyncio.wait_for(self.svc.handle(meta, body), 2)
                resume.set()
        self.assertEqual((first.result()[0], overlap), (503, 503))
        self.assertEqual(self.rows(), [])
        self.assertEqual(await self.svc.handle(meta, body), (200, {'ok': True}))
        self.assertEqual(await self.svc.handle(meta, body), (200, {'ok': True, 'duplicate': True}))
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(await self.flush(), 0)

    def test_short_digest_append_preserves_next_row(self):
        ib = self.host.notice_inbox
        report = {'status': 'ok', 'unit': 'backup'}
        before = event_inbox.row('overlap', report, 'before')
        failed = event_inbox.row('overlap', report, 'failed-write')
        after = event_inbox.row('overlap', report, 'after')
        ib.queue(before)
        write = os.write
        with patch.object(os, 'write', side_effect=lambda fd, data: write(fd, data[:12])):
            ib.queue(failed)
        ib.queue(after)
        self.assertEqual(self.rows(), [before, after])


if __name__ == '__main__':
    import unittest
    unittest.main(verbosity=2)
