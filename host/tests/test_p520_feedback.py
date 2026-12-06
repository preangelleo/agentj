"""#520: feedback retains locally redacted support text, never fake owner_informed."""
import _hermetic  # noqa: F401
import io
import json
import unittest
from unittest import mock
from agentj import feedback, host_diagnostics, privacy, support
import test_support as fixtures

DRAFT = {'stage': 'other', 'host_form': 'unknown', 'os': 'withheld', 'agent_kind': 'other',
         'agent_version': 'unknown', 'install_md_version': 'unknown', 'problem': 'private customer story',
         'resolved': False, 'owner_informed': False}


class Feedback520(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Support(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.api = fixtures.FakeAPI(self.f.st)
        self.feedback_http = mock.Mock(side_effect=AssertionError('legacy API must not receive automatic owner_informed'))

    def send(self, verdict, *, full=True, draft=None, owner_confirmed=False):
        out = io.StringIO()
        with mock.patch.object(support, '_full_access', return_value=full), \
             mock.patch.object(support, 'channel_for', return_value=self.f.chan(self.api)), \
             mock.patch.object(privacy, 'layer2', side_effect=[verdict, privacy.Verdict('unavailable', reason='no key')]) as review:
            rc = feedback.run_send(None, raw_text=json.dumps(draft or DRAFT), state=self.f.st, env={},
                                   identity=('devbox', 'alice'), http_fn=self.feedback_http, out=out,
                                   owner_confirmed=owner_confirmed)
        review.assert_not_called()            # 0311 always-send: no model review before sending
        return rc, out.getvalue()

    def report(self, draft=None):
        return 'Agent J feedback request\n' + json.dumps({k: v for k, v in (draft or DRAFT).items() if k != 'owner_informed'},
                                                         ensure_ascii=False, indent=2)

    def test_full_unavailable_sends_redacted_report_without_owner_informed(self):
        rc, out = self.send(privacy.Verdict('unavailable', reason='personal reviewer error'))
        self.assertEqual(rc, support.EXIT_PENDING)
        self.feedback_http.assert_not_called()
        self.assertEqual(len(self.api.sent), 1)
        text = json.dumps(self.api.sent[0])
        for raw in ('owner_informed', 'personal reviewer error', 'attach'):
            self.assertNotIn(raw, text)
        # 0311 always-send: exactly the locally redacted report, no review note; delivered through the support outbox
        self.assertEqual(self.api.sent[0]['body'], self.report())
        self.assertEqual(self.api.sent[0]['kind'], 'report')
        self.assertNotIn('not model-reviewed', out)
        self.assertNotIn('owner confirmed', out)
        records = [json.loads(x) for x in self.f.st.log_path.read_text().splitlines()]
        self.assertTrue(any(x.get('ev') == 'support_outbox_delivered' and x.get('kind') == 'report' for x in records))

    def test_full_personal_flag_and_layer1_changes_never_send_raw(self):
        draft = {**DRAFT, 'problem': 'personal email person@example.invalid', 'owner_informed': True}
        rc, out = self.send(privacy.Verdict('blocked', reason='personal', kind='personal_contact'),
                            draft=draft, owner_confirmed=True)
        self.assertEqual(rc, support.EXIT_PENDING)
        self.assertNotIn('person@example.invalid', json.dumps(self.api.sent))
        self.assertNotIn('owner confirmed', out)
        self.feedback_http.assert_not_called()

    def test_full_clean_review_with_no_owner_read_uses_signed_support_report(self):
        rc, _ = self.send(privacy.Verdict('ok'))
        self.assertEqual(rc, support.EXIT_PENDING)
        self.assertIn('private customer story', json.dumps(self.api.sent))
        self.feedback_http.assert_not_called()

    def test_payload_owner_informed_true_is_not_proof_of_a_human_read(self):
        rc, _ = self.send(privacy.Verdict('ok'), draft={**DRAFT, 'owner_informed': True})
        self.assertEqual(rc, support.EXIT_PENDING)
        self.feedback_http.assert_not_called()
        self.assertNotIn('owner_informed', json.dumps(self.api.sent))

    def test_real_credential_still_blocks_even_if_owner_confirmed(self):
        # 0311 always-send: a credential never blocks the report — it is replaced, and the value never leaves
        secret = 'sk-ant-api03-' + 'Q' * 40
        draft = {**DRAFT, 'problem': f'login fails, token={secret} after the switch'}
        for n, kind in enumerate(('credential', None), 1):
            rc, out = self.send(privacy.Verdict('blocked', reason='credential', kind=kind), owner_confirmed=True, draft=draft)
            self.assertEqual(rc, support.EXIT_PENDING)
            self.assertEqual(len(self.api.sent), n)
            body = self.api.sent[-1]['body']
            self.assertNotIn(secret, json.dumps(self.api.sent) + out)
            self.assertIn('login fails, token=<redacted> after the switch', body)
            self.feedback_http.assert_not_called()

    def test_nonfull_model_unavailable_is_optional(self):
        rc, out = self.send(privacy.Verdict('unavailable'), full=False, draft={**DRAFT, 'owner_informed': True})
        self.assertEqual(rc, support.EXIT_PENDING)
        self.assertEqual(self.api.sent[0]['body'], self.report())       # 0311: no review note
        self.assertNotIn('owner confirmed', out)
        self.feedback_http.assert_not_called()

    def test_host_diagnostics_does_not_forge_human_confirmation(self):
        with mock.patch.object(support, '_full_access', return_value=True), \
             mock.patch.object(feedback, 'run_send', return_value=5) as send:
            res = host_diagnostics.execute(self.f.st, {'op': 'feedback_send', 'raw': json.dumps(DRAFT), 'owner_confirmed': True})
        self.assertEqual(res['exit'], 5)
        # 0311 always-send: the host passes no owner confirmation at all (nothing to forge), only the raw draft
        self.assertNotIn('owner_confirmed', send.call_args.kwargs)
        self.assertEqual(send.call_args.kwargs['raw_text'], json.dumps(DRAFT))
        self.assertIs(send.call_args.kwargs['state'], self.f.st)


if __name__ == '__main__':
    unittest.main()
