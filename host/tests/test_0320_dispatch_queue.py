"""Pending predecessor and capacity queues retain the original, revocable dispatch."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import sys
import time
import unittest
from unittest import mock

from agentj import application_ingress, busy, busy_registration, claude_children, continuation
import test_0313_dispatch_binding as binding
import test_0313_dispatch_repair_order as inspector


class Wait(binding.Binding):
    def later(self, seconds):
        return mock.patch.multiple(time, time=mock.Mock(return_value=time.time() + seconds),
                                   monotonic=mock.Mock(return_value=time.monotonic() + seconds))

    def rotate(self):
        # Normal new owner windows reaching the host's bounded continuation cache.
        for i in range(claude_children.KEEP):
            continuation.remember(self.agent, self.owner, f'next-{i}')
        self.assertLessEqual(len(self.agent._continuation_chains), claude_children.KEEP)

    async def test_after_queue_61_minutes_under_cache_pressure(self):
        ticket = self.register()
        self.spawn(902)  # systemd starts bash and later execs the CLI with this same birth tick
        self.rotate()
        self.end_turn()
        with self.later(3660):
            run = self.claim(ticket)
            self.assertTrue(run['ok'])
            self.assertFalse(self.claim(ticket)['ok'])
            self.assertTrue(self.control('ready', 902, key=run['key'])['ok'])
            self.assertFalse(self.control('ready', 902, key=run['key'])['ok'])

    async def test_resource_queue_31_minutes_and_recheck_generation(self):
        ticket = self.register()
        self.spawn(902)
        key = self.claim(ticket)['key']
        self.rotate()
        self.end_turn()
        stop = mock.Mock()
        stop.is_set.return_value = False
        elapsed = []
        stop.wait.side_effect = elapsed.append
        with mock.patch.object(busy, 'capacity', side_effect=[{'can_start': 0}, {'can_start': 1}]):
            self.assertTrue(busy.wait_capacity(stop, interval=1860))
            stop.wait.assert_called_once_with(1860)
        with self.later(sum(elapsed)):
            self.spawn(903)
            self.assertFalse(self.control('ready', 903, key=key)['ok'])
            self.assertTrue(self.control('ready', 902, key=key)['ok'])
            self.assertTrue(self.control('finish', 902, key=key, code=0)['ok'])

    async def test_queue_does_not_renew_the_original_deadline(self):
        one, two = self.register(), self.register()
        self.spawn(902)
        self.spawn(903)
        key = self.claim(one)['key']
        self.end_turn()
        with self.later(continuation.TTL + 1):
            self.assertFalse(self.control('ready', 902, key=key)['ok'])
            self.assertFalse(self.claim(two, 903)['ok'])

    async def test_controller_replaced_or_authority_withdrawn_while_queued(self):
        one, two = self.register(), self.register()
        self.spawn(902)
        self.spawn(903)
        key = self.claim(one)['key']
        with self.later(3660):
            restarted = busy_registration.Book(self.host)
            self.assertFalse(restarted.claim({'ticket': two['ticket'], 'contract': self.contract}, 903, self.table)['ok'])
            continuation.invalidate(self.agent)
            self.assertFalse(self.control('ready', 902, key=key)['ok'])
            self.assertFalse(self.claim(two, 903)['ok'])

    async def test_diagnostics_do_not_conflate_age_revocation_and_stale_process(self):
        early, expired, revoked = self.register(), self.register(), self.register()
        self.spawn(902)
        self.table[903] = 1, 903, '0', time.time()
        with mock.patch.object(self.host.st, 'log') as log:
            self.assertFalse(self.claim(early, 903)['ok'])
            log.assert_called_with('busy_dispatch_refused', reason='wrapper_predates_ticket')
            with self.later(continuation.TTL + 1):
                self.assertFalse(self.claim(expired)['ok'])
                log.assert_called_with('busy_dispatch_refused', reason='grant_expired')
            continuation.invalidate(self.agent)
            self.assertFalse(self.claim(revoked)['ok'])
            log.assert_called_with('busy_dispatch_refused', reason='grant_inactive')

    async def test_reused_pid_does_not_release_a_resource_waiter(self):
        ticket = self.register()
        self.spawn(902)
        key = self.claim(ticket)['key']
        self.table[902] = 1, 902, '1', time.time()
        self.assertFalse(self.control('ready', 902, key=key)['ok'])


@unittest.skipUnless(sys.platform.startswith('linux'), 'kernel binding uses Linux /proc')
class Wrapper(inspector.DispatchFixture):
    async def test_claim_can_wait_for_busy_control_socket(self):
        cmd = ['/usr/bin/touch', 'launched']
        await self.register_inspection(cmd)
        original = application_ingress.frames

        async def delayed(*args):
            async for frame in original(*args):
                if json.loads(frame).get('cmd') == 'busy_dispatch_claim':
                    await asyncio.sleep(5.25)
                yield frame
        with mock.patch.object(application_ingress, 'frames', delayed):
            await self.run_job('inspect', cmd, 0)
        self.assertTrue((self.work / 'launched').is_file())

    def assert_notice(self):
        self.host.busy.refresh_outside(units=False)
        notice = self.notification()
        self.assertRegex(notice.text, '派单票据|[Dd]ispatch ticket')
        self.assertRegex(notice.text, '未启动|not started')
        self.assertIsNone(continuation.current(self.host))
        self.assertNotIn('sensitive-placeholder', notice.text)
        self.assertNotIn(str(self.private), notice.text)
        self.assertFalse((self.work / 'sensitive-placeholder').exists())

    async def test_claim_refusal_leaves_a_status_notice(self):
        cmd = ['/usr/bin/touch', 'sensitive-placeholder']
        await self.register_inspection(cmd)
        await self.run_job('inspect', cmd + ['tampered'], 1)
        self.assert_notice()

    async def test_revoke_after_claim_blocks_spawn_and_notifies(self):
        cmd = ['/usr/bin/touch', 'sensitive-placeholder']
        await self.register_inspection(cmd)
        book = self.host.dispatch_registrations
        claim = book.claim

        def revoke(*args):
            result = claim(*args)
            self.assertTrue(result['ok'])
            continuation.invalidate(self.agent)
            return result

        with mock.patch.object(book, 'claim', revoke):
            await self.run_job('inspect', cmd, 1)
        self.assert_notice()
