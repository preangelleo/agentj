"""vr-cloud-ledger-upgrade-1223: a ledger lock held by someone else costs one attempt, never the whole host.

Before: any sqlite3.Error — a 0.1 s lock wait included — set `_failed`, and from then on every approval was refused until
the host restarted. The lock is always held by ANOTHER process here: closing a descriptor of the ledger file inside this
process would silently drop this process's own POSIX locks and make the test pass for the wrong reason.
"""
import _hermetic  # noqa: F401
import asyncio
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from agentj import bounded_plan as bp, serve
from _listed_cards import listed
import test_audit1122_relay_lanes as lanes
import test_p541_approval_review as fixture
import test_p541_bounded_plan as bounded

HOLDER = """
import sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=10)
db.execute('BEGIN EXCLUSIVE')
print('held', flush=True)
import select
select.select([sys.stdin], [], [], float(sys.argv[2]))
db.close()
"""


class Held:
    """Another process owns the ledger's write lock for `secs` seconds, or until released."""

    def __init__(self, path, secs):
        self.p = subprocess.Popen([sys.executable, '-I', '-c', HOLDER, str(path), str(secs)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        assert self.p.stdout.readline() == 'held\n'

    def release(self):
        if self.p.stdin and not self.p.stdin.closed:
            self.p.stdin.close()
        self.p.wait(10)
        self.p.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


def rows(path):
    db = sqlite3.connect(path)
    try:
        return dict(db.execute('SELECT operation, state FROM operation_once'))
    finally:
        db.close()


def until(check, secs=12):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(.05)
    return False


class Fixture:
    def ledger_setup(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = pathlib.Path(tmp.name) / 'once.sqlite3'
        self.ledger = bp.OperationOnce(self.path)
        self.assertTrue(self.ledger.reserve('warm-up', 'rid'))


class BusyLedger(Fixture, unittest.TestCase):
    def setUp(self):
        self.ledger_setup()

    def test_lock_held_one_second_completes(self):
        with Held(self.path, 1):
            self.assertTrue(self.ledger.reserve('op', 'rid'))
        self.assertFalse(self.ledger.reserve('op', 'other'))

    def test_lock_held_five_seconds_fails_once_then_the_retry_works(self):
        with Held(self.path, 5) as lock:
            began = time.monotonic()
            with self.assertRaises(ValueError) as e:
                self.ledger.reserve('op', 'rid')
            self.assertLess(time.monotonic() - began, 4.5)
            self.assertEqual(str(e.exception), 'operation_ledger_busy')
            lock.p.wait(10)
            self.assertTrue(self.ledger.reserve('op', 'rid'), 'the very next attempt is an ordinary one')
        self.assertFalse(self.ledger.consumed('never-used'))
        self.assertTrue(self.ledger.consumed('op'))

    def test_busy_read_is_a_failure_not_an_answer(self):
        with Held(self.path, 30):
            with self.assertRaises(ValueError):
                self.ledger.consumed('unused')
        self.assertFalse(self.ledger.consumed('unused'))

    def test_a_broken_file_stays_refused(self):
        good = self.path.read_bytes()
        self.path.write_bytes(b'not a database, not a database, not a database' * 40)
        with self.assertRaises(ValueError) as e:
            self.ledger.reserve('op', 'rid')
        self.assertEqual(str(e.exception), 'operation_ledger_unavailable')
        self.path.write_bytes(good)
        # 0.33.4 release review: a full disk after that is one more failure, not a sign that the file is good again
        full = sqlite3.OperationalError('made up')
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
        with mock.patch.object(self.ledger, '_connect', side_effect=full), self.assertRaises(ValueError):
            self.ledger.finish('ended', 'rid', 'completed')
        self.assertFalse(self.ledger.reserve('op', 'rid'))
        self.assertTrue(self.ledger.consumed('anything'))

    def test_an_unwritable_ledger_stays_refused(self):
        real = sqlite3.connect

        def read_only(path, **kw):
            return real(f'file:{path}?mode=ro', uri=True, **kw)
        with mock.patch.object(sqlite3, 'connect', read_only):
            with self.assertRaises(ValueError) as e:
                self.ledger.reserve('op', 'rid')
        self.assertEqual(str(e.exception), 'operation_ledger_unavailable')
        self.assertFalse(self.ledger.reserve('op', 'rid'))

    def test_one_free_file_handle_costs_one_attempt(self):
        """vr-0334-integ1-1224: the ledger takes two handles. With one left SQLite cannot open the file, and the host then
        refused every approval until its restart although the file was fine."""
        import os
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        top = os.open(os.devnull, os.O_RDONLY)
        os.close(top)
        resource.setrlimit(resource.RLIMIT_NOFILE, (top + 40, hard))
        taken = []
        try:
            while True:
                try:
                    taken.append(os.open(os.devnull, os.O_RDONLY))
                except OSError:
                    break
            os.close(taken.pop())
            try:
                self.ledger.reserve('op', 'rid')
                why = None
            except ValueError as e:
                why = str(e)
        finally:
            for fd in taken:
                os.close(fd)
        self.assertEqual(why, 'operation_ledger_unavailable')
        self.assertTrue(self.ledger.reserve('op', 'rid'), 'handles are free again')
        self.assertFalse(self.ledger.reserve('op', 'other'))

    def test_a_full_disk_or_a_failed_read_costs_one_attempt(self):
        real = sqlite3.connect
        for name in ('SQLITE_FULL', 'SQLITE_IOERR', 'SQLITE_CANTOPEN'):
            class Failing(sqlite3.Connection):
                def execute(self, sql, *args, code=getattr(sqlite3, name)):
                    if sql.startswith('INSERT'):
                        e = sqlite3.OperationalError('made up')
                        e.sqlite_errorcode = code
                        raise e
                    return super().execute(sql, *args)
            with self.subTest(name):
                with mock.patch.object(sqlite3, 'connect', lambda path, **kw: real(path, factory=Failing, **kw)):
                    with self.assertRaises(ValueError):
                        self.ledger.reserve(name, 'rid')
                self.assertTrue(self.ledger.reserve(name, 'rid'))
                self.assertFalse(self.ledger.reserve(name, 'other'))

    def test_two_hundred_concurrent_submissions_execute_once(self):
        ledgers = [self.ledger] + [bp.OperationOnce(self.path) for _ in range(3)]
        start, executed, odd = threading.Barrier(200), [], []

        def submit(n):
            start.wait()
            try:
                if ledgers[n % 4].reserve('same-operation', f'rid-{n}'):
                    executed.append(n)
            except ValueError as e:         # a busy answer decides nothing: it is not an execution
                if str(e) != 'operation_ledger_busy':
                    odd.append(e)
        with ThreadPoolExecutor(200) as pool:
            list(pool.map(submit, range(200)))
        self.assertEqual((len(executed), odd), (1, []))
        for ledger in ledgers:
            self.assertFalse(ledger.reserve('same-operation', 'late'))

    def test_a_second_ledger_in_this_process_never_drops_the_first_ones_lock(self):
        # serve and the plan manager each own one: closing any descriptor of the file drops all POSIX locks on it.
        entered, gate = threading.Event(), threading.Event()
        probe = ("import sqlite3, sys\ndb = sqlite3.connect(sys.argv[1], timeout=0, isolation_level=None)\n"
                 "try:\n    db.execute('BEGIN IMMEDIATE')\nexcept sqlite3.OperationalError:\n    sys.exit(9)\n")
        with ThreadPoolExecutor(2) as pool:
            inside = pool.submit(self.ledger._run, lambda db: (entered.set(), gate.wait(10)))
            self.assertTrue(entered.wait(5))
            other = pool.submit(bp.OperationOnce(self.path).consumed, 'op')
            time.sleep(.3)
            held = subprocess.run([sys.executable, '-I', '-c', probe, str(self.path)]).returncode
            gate.set()
            inside.result(10)
            self.assertFalse(other.result(10))
        self.assertEqual(held, 9, 'another process got the lock in the middle of a transaction')

    def test_unwritten_end_state_blocks_only_its_own_operation_and_is_written_later(self):
        self.assertTrue(self.ledger.reserve('op', 'rid'))
        with Held(self.path, 30):
            self.ledger.finish('op', 'rid', 'completed')
            self.ledger.finish('denied-op', 'rid-2', 'denied')
            self.assertFalse(self.ledger.reserve('op', 'rid-3'), 'refused from memory, no lock needed')
            self.assertFalse(self.ledger.reserve('denied-op', 'rid-3'))
        self.assertTrue(self.ledger.reserve('another', 'rid-4'))
        self.assertEqual(rows(self.path), {'warm-up': 'executing', 'op': 'completed', 'denied-op': 'denied', 'another': 'executing'})

    def test_owed_state_is_written_without_another_operation(self):
        with Held(self.path, 30):
            self.ledger.finish('op', 'rid', 'revoked')
        self.assertTrue(until(lambda: rows(self.path).get('op') == 'revoked'))

    def test_unwritten_release_does_not_consume_the_operation(self):
        self.assertTrue(self.ledger.reserve('op', 'rid'))
        with Held(self.path, 30):
            self.ledger.release('op', 'rid')
        self.assertTrue(self.ledger.reserve('op', 'rid'), 'the refused answer can be given again')
        self.assertFalse(self.ledger.reserve('op', 'rid'))
        time.sleep(2.5)                      # a late retry of the old release must not free the new reservation
        self.assertFalse(self.ledger.reserve('op', 'rid'))

    def test_revocation_during_the_wait_wins(self):
        with ThreadPoolExecutor(1) as pool:
            with Held(self.path, 30):
                waiting = pool.submit(self.ledger.reserve, 'op', 'rid')
                time.sleep(.4)
                self.ledger.finish('op', 'rid', 'revoked')
            self.assertFalse(waiting.result(10))
        self.assertTrue(bp.OperationOnce(self.path).consumed('op'))


class BusyLoop(Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ledger_setup()

    async def test_deferred_finish_never_stops_the_loop_or_other_operations(self):
        real, threads, gaps = sqlite3.connect, set(), []

        def connect(*a, **kw):
            threads.add(threading.current_thread())
            return real(*a, **kw)

        async def pulse():
            last = time.monotonic()
            while True:
                await asyncio.sleep(.01)
                gaps.append(time.monotonic() - last)
                last = time.monotonic()
        beat = asyncio.create_task(pulse())
        with mock.patch.object(sqlite3, 'connect', connect):
            lock = await asyncio.to_thread(Held, self.path, 30)
            try:
                for n in range(12):
                    self.ledger.defer_finish(f'plan:{n}', 'rid', 'revoked')
                self.assertTrue(all(self.ledger.consumed(f'plan:{n}') for n in range(12)), 'at once, without the file')
                await asyncio.sleep(1)
            finally:
                await asyncio.to_thread(lock.release)
            self.assertTrue(await asyncio.to_thread(self.ledger.reserve, 'other', 'rid'), 'others are not affected')
            done = await asyncio.to_thread(until, lambda: sum(v == 'revoked' for v in rows(self.path).values()) == 12)
        beat.cancel()
        self.assertTrue(done, rows(self.path))
        self.assertNotIn(threading.main_thread(), threads)
        self.assertLess(max(gaps), .5)


class PhoneAnswer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        listed(self, 'Bash')

    asyncSetUp = fixture.Review.asyncSetUp
    open = fixture.Review.open
    stop = fixture.Review.stop

    def refused(self):
        return [o.get('why') for _, o in self.sent if o.get('t') == 'answer_refused']

    async def locked(self):
        ledger = self.h._approval_operation_once = bp.OperationOnce(self.st.root / 'approval-operation-once.sqlite3')
        await asyncio.to_thread(ledger.reserve, 'warm-up', 'rid')
        lock = await asyncio.to_thread(Held, ledger.path, 30)
        self.addCleanup(lock.release)
        return lock

    async def test_allow_under_a_held_lock_can_be_tapped_again(self):
        self.h.ask_ttl = 30
        _, ask = await self.open()
        lock = await self.locked()
        await self.h._app(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), True))
        self.assertEqual(self.refused(), ['operation_ledger_busy'])
        self.assertFalse(ask.fut.done(), 'the card stays open')
        await asyncio.to_thread(lock.release)
        await self.h._app(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), True))
        self.assertEqual(self.refused(), ['operation_ledger_busy'])
        self.assertEqual(ask.fut.result()[0], 'allow')

    async def test_deny_takes_effect_under_a_held_lock(self):
        _, ask = await self.open()
        await self.locked()
        began = time.monotonic()
        await self.h._app(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), False))
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual((self.refused(), ask.fut.result()[0]), ([], 'deny'))


class PlanStep(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = bounded.Bounded.asyncSetUp
    stop = bounded.Bounded.stop
    approve = bounded.Bounded.approve
    execute = bounded.Bounded.execute
    STEPS = [{'kind': 'https_auth', 'credential': 'secret:SYNTHETIC_AUTH', 'url': 'https://api.stripe.com/v1/customers'}]

    async def test_a_busy_step_is_not_spent(self):
        plan, _ = await self.approve(self.STEPS)
        lock = await asyncio.to_thread(Held, self.manager.operation_once.path, 30)
        try:
            busy = await self.execute(plan, 0)
            again = await self.svc.approve_actions([{**self.STEPS[0], 'url': 'https://api.stripe.com/v1/refunds'}])
        finally:
            await asyncio.to_thread(lock.release)
        self.assertEqual((busy['ok'], busy['why'], self.calls), (False, 'operation_ledger_busy', []))
        self.assertIn('try again', busy['message'])
        self.assertEqual((again['ok'], again['why']), (False, 'operation_ledger_busy'))
        self.assertTrue((await self.execute(plan, 0))['ok'])
        self.assertFalse((await self.execute(plan, 0))['ok'])
        self.assertEqual(len(self.calls), 1)

    async def test_a_full_disk_costs_the_step_one_attempt_and_never_hides_a_done_one(self):
        """vr-0334-integ1-1224: the claim could not be written → nothing ran, the step can be tried again; the end could not be → it ran."""
        real, ledger = sqlite3.connect, self.manager.operation_once

        def full(verb):
            class Full(sqlite3.Connection):
                def execute(self, sql, *args):
                    if sql.startswith(verb):
                        e = sqlite3.OperationalError('made up')
                        e.sqlite_errorcode = sqlite3.SQLITE_FULL
                        raise e
                    return super().execute(sql, *args)
            return mock.patch.object(sqlite3, 'connect', lambda path, **kw: real(path, factory=Full, **kw))
        plan, sealed = await self.approve(self.STEPS + [{**self.STEPS[0], 'url': 'https://api.stripe.com/v1/subscriptions'}])
        with full('INSERT'):
            said = await self.execute(plan, 0)
        self.assertEqual((said['ok'], said['why'], self.calls, sealed.states[0]), (False, 'operation_ledger_unavailable', [], 'pending'))
        with full('UPDATE'):
            self.assertTrue((await self.execute(plan, 0))['ok'])
        self.assertEqual((len(self.calls), sealed.states[0]), (1, 'completed'))
        self.assertFalse((await self.execute(plan, 0))['ok'])
        self.assertTrue((await self.execute(plan, 1))['ok'], 'the next step is not held back')
        self.assertEqual({rows(ledger.path)[f'{sealed.operation_once_key}:{i}'] for i in (0, 1)}, {'completed'})
        self.assertEqual(len(self.calls), 2)

    async def test_plan_ended_while_waiting_is_revoked(self):
        plan, sealed = await self.approve(self.STEPS)
        lock = await asyncio.to_thread(Held, self.manager.operation_once.path, 30)
        try:
            step = asyncio.create_task(self.execute(plan, 0))
            await asyncio.sleep(.3)
            self.manager.end_all()
            self.assertFalse((await step)['ok'])
        finally:
            await asyncio.to_thread(lock.release)
        self.assertEqual((sealed.states, self.calls), (['revoked'], []))
        ledger = self.manager.operation_once
        self.assertFalse(await asyncio.to_thread(ledger.reserve, sealed.operation_once_key + ':0', 'later'))


class StopIsNotBehindAnAnswer(unittest.TestCase):
    """An answer may now wait seconds for the ledger; the same phone's emergency stop must not wait with it."""

    def run_frames(self, frames, held):
        async def scenario():
            h, release, seen = lanes.host(), asyncio.Event(), []

            async def _app(s, obj):
                if obj.get('id', obj['t']) == held:
                    await release.wait()
                seen.append(obj.get('id', obj['t']))
            h._app = _app
            h._paired_live = lambda s: True
            phone = lanes._Phone(h, 7, 'dev-a')
            for obj in frames:
                await serve.Host._queue_relay_frame(h, phone.frame(obj))
            await asyncio.sleep(.05)
            before = list(seen)
            release.set()
            await serve.Host._settle_relay_frames(h)
            return before, seen
        return asyncio.run(scenario())

    def test_stop_and_other_cards_pass_a_waiting_answer(self):
        frames = [{'t': 'answer', 'id': 'c1'}, {'t': 'answer', 'id': 'c2'}, {'t': 'estop'}]
        before, seen = self.run_frames(frames, 'c1')
        self.assertEqual((sorted(before), seen[-1]), (['c2', 'estop'], 'c1'))

    def test_an_answer_never_passes_an_earlier_stop(self):
        before, seen = self.run_frames([{'t': 'estop'}, {'t': 'answer', 'id': 'c1'}], 'estop')
        self.assertEqual((before, seen), ([], ['estop', 'c1']))

    def test_answers_to_one_card_stay_in_order(self):
        before, seen = self.run_frames([{'t': 'answer', 'id': 'c1'}, {'t': 'answer', 'id': 'c1'}], 'c1')
        self.assertEqual((before, seen), ([], ['c1', 'c1']))


if __name__ == '__main__':
    unittest.main()
