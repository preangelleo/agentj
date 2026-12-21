"""Security follow-up: channel binding and off-list awaited audit boundaries.
0.33.0 zero-intercept tunnel: a harness call is no longer decided, so the off-list decide / audit-thread / own-handoff
state-retarget refusals are gone; the card / question / host-command state-subject checks stay."""
import _hermetic
import json
import unittest
from unittest import mock
from agentj import application_ingress, approvals, list_approval, provenance
import test_p0271_state_subject_current as fixture


class StateSubjectEdges(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.StateSubject.asyncSetUp
    open = fixture.StateSubject.open
    close = fixture.StateSubject.close
    review_intent = fixture.StateSubject.review_intent
    question_approve = fixture.StateSubject.question_approve
    other_state = fixture.StateSubject.other_state
    replace_root = fixture.StateSubject.replace_root

    def change_channel(self):
        config = self.st.config()
        config['channel'] = 'synthetic-replaced-channel'
        self.st.config_path.write_text(json.dumps(config))

    def audit(self, state):
        return state.approvals_path.read_bytes() if state.approvals_path.exists() else b''

    async def test_config_channel_change_invalidates_genuine_uv_card(self):
        task, card = await self.open()
        self.change_channel()
        before = self.audit(self.st)
        await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(card, self.s), True))
        if not card.fut.done():
            card.fut.set_result(('deny', None, None, None))
        self.assertEqual(((await task)['behavior'], self.audit(self.st)), ('deny', before))

    async def test_host_channel_change_invalidates_subject(self):
        subject = list_approval.StateSubject.capture(self.h)
        self.h.channel = 'synthetic-replaced-channel'
        self.assertFalse(subject.live(self.h))

    async def test_config_channel_change_invalidates_current_question_continuation(self):
        card, resume = await self.question_approve('agentj fn run', {'name':'synthetic'})
        self.change_channel()
        self.assertIsNone(list_approval.take_resume(self.h, card.tool, card.tool_input, True,
                                                   card.list_resume_context, None))
        self.assertFalse(self.h.__dict__.get('_uv_list_resumes'))


    async def test_ordinary_host_allow_rechecks_after_admission(self):
        real = application_ingress.ordinary
        def admitted(*args):
            result = real(*args)
            self.assertEqual(result['behavior'], 'allow')
            self.replace_root()
            return result
        with provenance.paired_request(lambda: self.h._paired_live(self.s)):
            with application_ingress.paired(self.h, self.s, {'t':'synthetic-ordinary'}):
                with mock.patch.object(application_ingress, 'ordinary', side_effect=admitted):
                    result = await self.h.ask('agentj config', {'changes':{'language':'en'}})
        self.assertEqual(result['behavior'], 'deny')
        self.assertEqual(result.get('reason'), 'state_authority_changed')

    async def test_unchanged_offlist_owner_allows_and_audits_without_card(self):
        answer = await self.h.ask('Bash', {'command':'pwd'})
        self.assertEqual(answer['behavior'], 'allow')
        self.assertFalse(self.h.asks)
        rows = approvals.read_log(self.st)
        self.assertTrue(rows)
        self.assertEqual((rows[-1]['channel'], rows[-1]['decision']), (self.h.channel, 'allow'))

    async def test_unrelated_config_change_does_not_cancel_current_uv(self):
        task, card = await self.open()
        config = self.st.config()
        config['synthetic_non_authority_metadata'] = 'changed'
        self.st.config_path.write_text(json.dumps(config))
        await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(card, self.s), True))
        self.assertEqual((await task)['behavior'], 'allow')
        self.assertEqual(approvals.read_log(self.st)[-1]['channel'], self.h.channel)

    async def test_malformed_current_channel_record_fails_closed(self):
        task, card = await self.open()
        self.st.config_path.write_text('[]')
        before = self.audit(self.st)
        await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(card, self.s), True))
        if not card.fut.done():
            card.fut.set_result(('deny', None, None, None))
        self.assertEqual(((await task)['behavior'], self.audit(self.st)), ('deny', before))
