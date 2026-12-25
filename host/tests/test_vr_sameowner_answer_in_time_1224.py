"""vr-cloud-sameowner-turns-1224 r1: the owner's signed answer that reached the host before the card expired takes effect,
however long the host then needs to write it down.

The delay is made, not waited for: the ledger write (or the pause after it) ends only once the card's own deadline has
passed, so every run crosses it at the same step. Real Host, card and device signature; nothing is executed.
"""
import _hermetic  # noqa: F401
import asyncio
import threading
import time
import unittest
from unittest import mock

from agentj import approval_level, approval_trace, approvals, bounded_plan
from _listed_cards import listed
from _p541_device import Phone as V2Phone
import test_0300_avon as settings
import test_0313_child_approval_expiry as child
import test_p541_approval_review as fixture

TTL = .4


class Slow:
    """The real ledger; a write ends only when the test lets it."""

    def __init__(self, host):
        self.real = bounded_plan.OperationOnce(host.st.root / 'approval-operation-once.sqlite3')
        self.entered, self.go = threading.Event(), threading.Event()
        self.error = None
        host._approval_operation_once = self

    def _hold(self):
        self.entered.set()
        assert self.go.wait(10), 'the test never let the ledger write end'
        if self.error:
            raise self.error

    def reserve(self, operation, rid):
        self._hold()
        return self.real.reserve(operation, rid)

    def finish(self, operation, rid, state):
        if state == 'denied':
            self._hold()
        return self.real.finish(operation, rid, state)

    def __getattr__(self, name):
        return getattr(self.real, name)


async def past(deadline):
    while time.monotonic() <= deadline:
        await asyncio.sleep(.01)
    await asyncio.sleep(.05)          # and whoever waits on that deadline has run


class Answer(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.Review.asyncSetUp
    open = fixture.Review.open
    stop = fixture.Review.stop
    intent = fixture.Review.intent

    def setUp(self):
        listed(self, 'Bash')

    def last(self):
        row = approvals.read_log(self.st)[-1]
        return row['decision'], row['reason'], row.get('device')

    async def tap(self, ok=True):
        """Tapped in time; the write is still running when the card's deadline passes."""
        self.h.ask_ttl = TTL
        slow = Slow(self.h)
        self.addCleanup(slow.go.set)
        task, ask = await self.open()
        answer = asyncio.create_task(self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), ok)))
        self.assertTrue(await asyncio.to_thread(slow.entered.wait, 5))
        self.assertLess(time.monotonic(), ask.deadline, 'the signed answer was in time')
        await past(ask.deadline)
        return task, ask, answer, slow

    async def test_allow_while_the_ledger_writes_past_the_deadline(self):
        task, ask, answer, slow = await self.tap()
        self.assertFalse(task.done(), 'the request waits for the answer being written')
        slow.go.set()
        await answer
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'allow')
        self.assertEqual(self.last(), ('allow', 'device', self.ph.did))
        self.assertEqual(ask.review_state, 'executing')

    async def test_deny_while_the_ledger_writes_past_the_deadline(self):
        task, ask, answer, slow = await self.tap(ok=False)
        self.assertFalse(task.done())
        slow.go.set()
        await answer
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'deny')
        self.assertEqual(self.last(), ('deny', 'device', self.ph.did))

    async def test_a_pause_right_after_the_answer_was_accepted(self):
        # Python 3.14: one garbage collection stops the whole process; the waiter then wakes after the deadline
        self.h.ask_ttl = TTL
        task, ask = await self.open()
        real = approval_trace.receipt

        def receipt(*args, **kw):
            if args[5] == 'accepted':
                time.sleep(max(0, ask.deadline - time.monotonic()) + .05)
            return real(*args, **kw)
        with mock.patch.object(approval_trace, 'receipt', side_effect=receipt):
            await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), True))
        self.assertGreater(time.monotonic(), ask.deadline)
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'allow')
        self.assertEqual(self.last(), ('allow', 'device', self.ph.did))

    async def test_a_parked_card(self):
        with mock.patch.object(approval_level, 'PARK_SECS', TTL):
            slow = Slow(self.h)
            self.addCleanup(slow.go.set)
            task, ask = await self.open()
            base = dict(rid=ask.rid, agent='claude', tool='Bash', input_sha256=ask.input_sha, shown_sha256=ask.digest, cats=[])
            self.h._park(ask, base, ask.summary, self.h._park_key('Bash', ask.input_sha))
            answer = asyncio.create_task(self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), True)))
            self.assertTrue(await asyncio.to_thread(slow.entered.wait, 5))
            self.assertLess(time.monotonic(), ask.deadline)
            await past(ask.deadline)
            self.assertFalse(ask.fut.done())
            slow.go.set()
            await answer
            await asyncio.sleep(0)
            self.assertEqual((ask.fut.result()[0], ask.fut.result()[1]), ('allow', self.ph.did))
            self.assertIn(('allow', 'device', self.ph.did),
                          [(r['decision'], r['reason'], r.get('device')) for r in approvals.read_log(self.st)])

    # ------------------------------------------------------------ what still ends the card
    async def test_a_tap_after_the_deadline_is_late(self):
        self.h.ask_ttl = .1
        task, ask = await self.open()
        frame = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        await past(ask.deadline)
        await self.h._answer(self.s, frame)
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'deny')
        self.assertEqual(self.last(), ('deny', 'timeout', None))

    async def test_a_bad_signature_does_not_hold_the_card(self):
        self.h.ask_ttl = TTL
        task, ask = await self.open()
        frame = self.ph.answer(self.h._ask_msg(ask, self.s), False)
        await self.h._answer(self.s, {**frame, 'ok': True})
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'deny')
        self.assertEqual(self.last(), ('deny', 'timeout', None))

    async def test_a_write_that_fails_after_the_deadline_expires_the_card(self):
        task, ask, answer, slow = await self.tap()
        slow.error = bounded_plan.LedgerBusy('operation_ledger_busy')
        slow.go.set()
        await answer
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'deny')
        self.assertEqual(self.last(), ('deny', 'timeout', None))

    async def test_a_remote_removed_during_the_write_is_refused(self):
        task, ask, answer, slow = await self.tap()
        with mock.patch.object(self.h.st, 'sign_key', return_value=None):
            slow.go.set()
            await answer
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'deny')
        self.assertNotEqual(self.last()[:2], ('allow', 'device'))

    async def test_a_new_session_during_the_write_is_refused(self):
        task, ask, answer, slow = await self.tap()
        self.h.hist.epoch = str(self.h.hist.epoch) + 'x'
        slow.go.set()
        await answer
        self.assertEqual((await asyncio.wait_for(task, 5))['behavior'], 'deny')
        self.assertNotEqual(self.last()[:2], ('allow', 'device'))


class ParkedWait(unittest.IsolatedAsyncioTestCase):
    """The wait that opens a fresh card when one expires: an answer in time ends it on the first card."""
    asyncSetUp = child.ChildExpiry.asyncSetUp
    setUp = child.ChildExpiry.setUp
    note, tool, launch = child.ChildExpiry.note, child.ChildExpiry.tool, child.ChildExpiry.launch
    until, begin = child.ChildExpiry.until, child.ChildExpiry.begin

    async def test_allow_while_the_ledger_writes_past_the_deadline(self):
        slow = Slow(self.host)
        self.addCleanup(slow.go.set)
        task, ask = await self.begin(ttl=TTL)
        signed = V2Phone.answer(self.phone, self.host._ask_msg(ask, self.remote), True)
        answer = asyncio.create_task(self.host._answer(self.remote, signed))
        self.assertTrue(await asyncio.to_thread(slow.entered.wait, 5))
        self.assertLess(time.monotonic(), ask.deadline)
        await past(ask.deadline)
        slow.go.set()
        await answer
        await asyncio.wait_for(task, 5)
        self.assertEqual([f['behavior'] for f in self.link_frames if f['t'] == 'answer'], ['allow'])
        rows = approvals.read_log(self.host.st)
        self.assertEqual([(r['decision'], r['reason']) for r in rows if r['id'] == ask.rid], [('allow', 'device')])


class SettingsCard(unittest.IsolatedAsyncioTestCase):
    """A card opened from the remote's settings carries its own deadline beside the card's."""
    asyncSetUp = settings.Settings.asyncSetUp
    request, finish = settings.Settings.request, settings.Settings.finish

    async def test_allow_while_the_ledger_writes_past_the_deadline(self):
        slow = Slow(self.h)
        self.addCleanup(slow.go.set)
        task, ask = await self.request()
        answer = asyncio.create_task(self.h._answer(self.session, self.phone.answer(self.h._ask_msg(ask, self.session), True)))
        self.assertTrue(await asyncio.to_thread(slow.entered.wait, 5))
        self.assertLess(time.monotonic(), ask.deadline)
        await past(ask.deadline)
        slow.go.set()
        await answer
        self.assertEqual(await asyncio.wait_for(task, 5), {'ok': True})
        await asyncio.sleep(.01)
        self.ar._codex.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
