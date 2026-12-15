"""Only the exact wrapper which entered a queue while authorized may leave it after expiry."""
import _hermetic  # noqa: F401,I001
import argparse
import asyncio
import shlex
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import test_0313_dispatch_binding as binding
import test_0313_dispatch_repair_order as inspector
from agentj import busy, busy_registration as dispatch, continuation


class Hold(binding.Binding):
    def later(self, hours=48):
        return mock.patch.multiple(time, time=mock.Mock(return_value=time.time() + hours * 3600),
                                   monotonic=mock.Mock(return_value=time.monotonic() + hours * 3600))

    def queue(self):
        ticket = self.register(inspection=True)
        self.spawn(902)
        key = self.claim(ticket)['key']
        self.assertTrue(self.control('wait', 902, key=key)['ok'])
        self.assertFalse(self.control('wait', 902, key=key)['ok'])
        return key

    async def test_only_original_waiter_can_start_once_and_never_renew(self):
        key = self.queue()
        stale = self.register()
        self.spawn(903)
        self.end_turn()
        with self.later():
            self.host.busy.launch.save()  # the older chain is no longer available
            self.assertFalse(self.claim(stale, 903)['ok'])
            self.assertFalse(self.control('ready', 903, key=key)['ok'])
            self.assertTrue(self.control('ready', 902, key=key)['ok'])
            self.assertFalse(self.control('ready', 902, key=key)['ok'])
            self.spawn(904, 902)
            self.assertFalse(self.control('start', 902, key=key, child=904)['ok'])
            self.assertFalse(self.control('finish', 902, key=key, code=0)['ok'])
            self.assertFalse(self.host.busy.drain_finished())

    async def test_waiting_check_never_slides_the_72_hour_cap(self):
        key = self.queue()
        with self.later(71):
            self.assertTrue(self.control('wait', 902, key=key, poll=True)['ok'])
        with self.later(73):
            self.assertEqual(self.control('wait', 902, key=key, poll=True)['error'], 'queue_timeout')
            self.assertFalse(self.control('ready', 902, key=key)['ok'])

    async def test_late_claim_cannot_fake_waiting(self):
        ticket = self.register()
        self.spawn(902)
        key = self.claim(ticket)['key']
        with self.later():
            self.assertFalse(self.control('wait', 902, key=key)['ok'])
            self.assertFalse(self.control('ready', 902, key=key)['ok'])

    async def test_queued_command_revoked_or_replaced(self):
        key = self.queue()
        with self.later():
            with mock.patch.object(busy, 'current_unit_of', return_value='replaced.service'):
                self.assertFalse(self.control('ready', 902, key=key)['ok'])

    async def test_queued_command_argv_replaced(self):
        key = self.queue()
        with self.later():
            self.wrapper.return_value = b'changed'
            self.assertFalse(self.control('ready', 902, key=key)['ok'])

    async def test_queued_command_revoked(self):
        key = self.queue()
        with self.later():
            restarted = dispatch.Book(self.host)
            self.assertFalse(restarted.ready({'key': key}, 902, self.table)['ok'])
            continuation.invalidate(self.agent)
            self.assertFalse(self.control('ready', 902, key=key)['ok'])

    async def test_queued_command_loses_source(self):
        key = self.queue()
        self.owner.state = 'cancelled'
        with self.later():
            self.assertFalse(self.control('ready', 902, key=key)['ok'])


class QueueOptions(unittest.TestCase):
    def args(self, op, *names):
        parser = argparse.ArgumentParser()
        busy.add_parser(parser.add_subparsers())
        flags = (['--unit', 'fixture.service', '--token-file', 'ticket'] if op == 'register'
                 else ['--dispatch-token-file', 'ticket'])
        return parser.parse_args(['busy', op, *flags, *[w for n in names for w in ('--after-unit', n)],
                                  '--', 'printf', 'hello'])

    def test_registered_order_and_wait_list_bound(self):
        def contract(op, *names):
            args = self.args(op, *names)
            return dispatch._contract(args, args.command[1:], '/tmp')
        original = contract('register', 'one', 'two.service')
        self.assertTrue(dispatch._valid_contract(original))
        self.assertEqual(original, contract('run', 'one', 'two.service'))
        self.assertNotEqual(original, contract('run', 'two.service', 'one'))
        self.assertNotEqual(original, contract('run'))
        self.assertFalse(dispatch._valid_contract(dict(original, after=['../escape'])))
        self.assertFalse(dispatch._valid_contract(dict(original, after=['ok'] * 33)))

    def test_wait_predecessor_then_reserve_capacity_on_same_wrapper(self):
        stop = mock.Mock()
        stop.is_set.return_value = False
        records = []
        stop.wait.side_effect = records.append
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'task'
            path.touch()
            with mock.patch.object(dispatch, 'predecessor', side_effect=[True, False, False]) as probe:
                self.assertTrue(dispatch.wait_after(['one', 'two.service'], stop, path, lambda: records.append('hold')))
            self.assertEqual(probe.call_args_list, [mock.call('one'), mock.call('one'), mock.call('two.service')])
            self.assertEqual(records, ['hold', 30])
            stop.is_set.return_value = True
            self.assertFalse(dispatch.wait_after(['one'], stop, path, self.fail))

    def test_unknown_or_failed_bus_cannot_release(self):
        with mock.patch('subprocess.run', return_value=mock.Mock(stdout='', returncode=1)):
            with self.assertRaises(OSError):
                dispatch.predecessor('one')
        with mock.patch('subprocess.run', return_value=mock.Mock(stdout='LoadState=not-found\nActiveState=inactive\n', returncode=0)):
            self.assertFalse(dispatch.predecessor('one.service'))

    def test_capacity_queue_checks_each_wait(self):
        stop, entered = mock.Mock(), mock.Mock()
        stop.is_set.return_value = False
        with mock.patch.object(busy, 'capacity', side_effect=[{'can_start': n} for n in (0, 0, 1)]):
            self.assertTrue(busy.wait_capacity(stop, interval=1860, on_wait=entered))
        self.assertEqual(entered.call_count, 2)


class RealQueue(inspector.DispatchFixture):
    async def invoke(self, expected, probe):
        cmd = ['bash', '-c', 'date +%s > since; exec "$@"', '_', '/usr/bin/touch', 'payload']
        flags = ['--after-unit', 'first', '--after-unit', 'second.service']
        self.console.write_text(self.console.read_text().replace(
            'main()', 'from agentj import busy_registration as br\n'
            'from unittest.mock import Mock\n'
            f'br.predecessor=Mock(side_effect={probe})\n'
            'original=br.wait_after\nbr.wait_after=lambda *args: original(*args,interval=.02)\nmain()'))
        line = shlex.join(self.reg_argv('job', cmd, *flags)) + '; echo $?\n'
        self.harness.stdin.write(line.encode())
        await self.harness.stdin.drain()
        self.assertEqual(int(await asyncio.wait_for(self.harness.stdout.readline(), 10)), 0)
        self.end_turn()
        process = await asyncio.create_subprocess_exec(
            str(self.console), 'busy', 'run', '--label', 'job', '--dispatch-token-file', str(self.private / 'job'),
            *flags, '--', *cmd, cwd=self.work, env=self.env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True)
        self.addAsyncCleanup(self.stop_process, process)
        await asyncio.wait_for(process.communicate(), 25)
        self.assertEqual(process.returncode, expected)
        self.assertEqual((self.work / 'since').exists(), expected == 0)
        self.assertEqual((self.work / 'payload').exists(), expected == 0)

    async def test_claim_precedes_wait_and_payload(self):
        book = self.host.dispatch_registrations
        original, order = book.ready, []

        def check(req, *args):
            order.append(req['cmd'])
            self.assertFalse((self.private / 'job').exists())
            self.assertFalse((self.work / 'since').exists())
            return original(req, *args)
        with mock.patch.object(book, 'ready', check):
            await self.invoke(0, '[True, False, False]')
        self.assertEqual(order, ['busy_dispatch_wait', 'busy_dispatch_ready'])

    async def test_timeout_notifies(self):
        book = self.host.dispatch_registrations
        original = book.claim

        def stale(*args):
            result = original(*args)
            book.runs[result['key']].deadline -= 73 * 3600
            return result
        with mock.patch.object(book, 'claim', stale):
            await self.invoke(1, '[True]')
        self.host.busy.refresh_outside(units=False)
        self.assertIn('72', self.notification().text)
        self.assertIsNone(continuation.current(self.host))

    async def test_query_failure_notifies(self):
        await self.invoke(1, '[OSError()]')
        self.host.busy.refresh_outside(units=False)
        self.assertRegex(self.notification().text, '前序|[Pp]redecessor')
        self.assertIsNone(continuation.current(self.host))
