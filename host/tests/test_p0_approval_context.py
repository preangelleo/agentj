"""P0 actual Host cross-context phone decisions; no operation executes."""
import _hermetic
import copy
import unittest
from agentj import approval_review as review
import test_p541_approval_review as fixture

from _p541_device import finish_phone_touch


async def _set_up_context_review(case):
    await fixture.Review.asyncSetUp(case)
    case.addAsyncCleanup(finish_phone_touch, case.h)


class ContextSubmission(unittest.IsolatedAsyncioTestCase):
    setUp=fixture.Review.setUp   # 0.30.7 ADR-0307-offlist: card-context machinery; Bash vehicle stays a listed card
    asyncSetUp = _set_up_context_review
    open=fixture.Review.open
    stop=fixture.Review.stop

    async def scoped(self, **kwargs):
        child = copy.deepcopy(self.origin)
        child['chain'] = [{'kind':'subagent','id':'synthetic-child'}]
        with review.origin_scope(child):
            task, ask = await self.open(**kwargs)
        self.assertNotEqual(ask.review_request_source, review.digest(review.snapshot(self.h)))
        return task, ask

    async def test_hook_context_valid_signed_uv_allow(self):
        task, ask = await self.scoped(command='git push --force origin synthetic')
        self.assertTrue(ask.require_passkey)
        await self.h._app(self.s,self.ph.answer(self.h._ask_msg(ask,self.s),True))
        self.assertTrue(ask.fut.done(),self.sent)
        self.assertEqual((await task)['behavior'],'allow')

    async def test_hook_context_valid_signed_deny(self):
        task, ask = await self.scoped()
        await self.h._app(self.s,self.ph.answer(self.h._ask_msg(ask,self.s),False))
        self.assertTrue(ask.fut.done(),self.sent)
        self.assertEqual((await task)['behavior'],'deny')

    async def test_live_root_change_before_submission_refused(self):
        task, ask = await self.scoped()
        self.agent.cur_send.approval_origin = {**self.origin, 'root_message_id': 99999}
        await self.h._app(self.s,self.ph.answer(self.h._ask_msg(ask,self.s),True))
        self.assertFalse(ask.fut.done())
        self.assertEqual(self.sent[-1][1]['why'],'authority_changed')

    async def test_live_cwd_change_before_submission_refused(self):
        task, ask = await self.scoped()
        self.h.agent_cfg = {**self.h.agent_cfg, 'dir':'/synthetic/replaced-work'}
        await self.h._app(self.s,self.ph.answer(self.h._ask_msg(ask,self.s),True))
        self.assertFalse(ask.fut.done())
        self.assertEqual(self.sent[-1][1]['why'],'authority_changed')

    async def test_live_desktop_turn_change_before_submission_refused(self):
        task, ask = await self.scoped()
        self.h.desktop_turn = 99999
        await self.h._app(self.s,self.ph.answer(self.h._ask_msg(ask,self.s),True))
        self.assertFalse(ask.fut.done())
        self.assertEqual(self.sent[-1][1]['why'],'authority_changed')

    async def test_live_same_root_source_trust_change_refused(self):
        task, ask = await self.scoped()
        self.agent.cur_send.approval_origin = {**self.origin, 'verified':False, 'suspicious':True}
        await self.h._app(self.s,self.ph.answer(self.h._ask_msg(ask,self.s),True))
        self.assertFalse(ask.fut.done())
        self.assertEqual(self.sent[-1][1]['why'],'authority_changed')

    async def test_hook_context_forged_signature_refused(self):
        task, ask = await self.scoped()
        obj=self.ph.answer(self.h._ask_msg(ask,self.s),True)
        obj['sig']='AA'
        await self.h._app(self.s,obj)
        self.assertFalse(ask.fut.done())
        self.assertEqual(self.sent[-1][1]['why'],'bad_signature')

    async def test_hook_context_missing_uv_refused(self):
        # c6252b4a42 (ADR-0308): Review.open's default rm is blocked before a native ask.
        # Exercise that boundary, then use a real fingerprint operation for the UV pair.
        from agentj import danger
        from test_p551_confirm_levels import HookHarness
        self.assertEqual(HookHarness.run_hook(self, [danger.encode_extra([]), 'policy-only'], 'Bash',
                                              {'command': 'rm -rf /synthetic/old'}), 'deny')
        task, ask = await self.scoped(command='git push --force origin synthetic')
        self.assertTrue(ask.require_passkey)
        signed = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        obj = dict(signed)
        self.assertTrue(obj.pop('fa'))
        await self.h._app(self.s, obj)
        # 799ada7b66, Command card close and verification outcomes: failed owner UV retires the request.
        self.assertTrue(ask.fut.done())
        self.assertEqual(ask.fut.result()[0], 'deny')
        result = await task
        self.assertEqual((result['behavior'], result['reason']), ('deny', 'verification_failed'))
        self.assertFalse(ask.uv_ok)
        await self.h._app(self.s, signed)
        self.assertNotIn(ask.rid, self.h.asks)
        self.assertEqual(ask.fut.result()[0], 'deny')
        self.assertFalse(ask.uv_ok)

class ReservationRelease(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from agentj.bounded_plan import OperationOnce
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.ledger=OperationOnce(Path(tmp.name)/'once.sqlite3')

    def test_exact_unresolved_rid_can_retry(self):
        self.assertTrue(self.ledger.reserve('operation','first'))
        self.ledger.release('operation','first')
        self.assertTrue(self.ledger.reserve('operation','first'))

    def test_other_rid_cannot_release(self):
        self.assertTrue(self.ledger.reserve('operation','first'))
        self.ledger.release('operation','other')
        self.assertTrue(self.ledger.consumed('operation'))
        self.assertFalse(self.ledger.reserve('operation','other'))

    def test_terminal_cannot_release_even_after_reopen(self):
        from agentj.bounded_plan import OperationOnce
        self.assertTrue(self.ledger.reserve('operation','first'))
        for terminal in ('completed','denied','revoked','unknown'):
            self.ledger.finish('operation','first',terminal)
            self.ledger.release('operation','first')
            reopened=OperationOnce(self.ledger.path)
            reopened.release('operation','first')
            self.assertTrue(reopened.consumed('operation'))
            self.assertFalse(reopened.reserve('operation','first'))

class LiveAuthorityRace(unittest.IsolatedAsyncioTestCase):
    setUp=fixture.Review.setUp   # 0.30.7 ADR-0307-offlist: card-context machinery; Bash vehicle stays a listed card
    import test_p541_answer_race as _race
    asyncSetUp = _set_up_context_review
    open=fixture.Review.open
    stop=fixture.Review.stop
    race=_race.AnswerRace.race

    async def test_cwd_change_during_reserve_refused(self):
        await self.race(lambda ask:setattr(self.h,'agent_cfg',{**self.h.agent_cfg,'dir':'/synthetic/new-work'}))
