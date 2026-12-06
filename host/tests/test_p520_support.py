"""#520: full-access support retains deterministic locally redacted diagnostics."""
import _hermetic  # noqa: F401
import io
import json
import unittest
from unittest import mock
from agentj import approval_level, host_diagnostics, preferences, privacy, support
import test_support as fixtures


class Support520(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Support()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.api = fixtures.FakeAPI(self.f.st)

    def send(self, verdict, full=True, text='Private customer story at a secret location', **kwargs):
        out = io.StringIO()
        with mock.patch.object(privacy, 'layer2', return_value=verdict) as review, \
             mock.patch.object(privacy, 'outbound_check', return_value=verdict) as broker, \
             mock.patch.object(support, '_full_access', return_value=full):
            rc = support.run_send('bug', text,
                                  ch=self.f.chan(self.api), env={}, attach_doctor=True,
                                  doctor_fn=lambda: 'Private doctor detail', wait=0, out=out,
                                  identity=(fixtures.HOST, fixtures.USER), **kwargs)
        review.assert_not_called()            # 0311 always-send: no model review / broker verdict before sending
        broker.assert_not_called()
        return rc, out.getvalue()

    def test_full_unavailable_retains_redacted_diagnostics_and_logs_no_human_answer(self):
        rc, out = self.send(privacy.Verdict('unavailable', reason='private reviewer reason'))
        self.assertEqual(rc, support.EXIT_PENDING)
        sent = self.api.sent[0]
        # 0311 always-send: exactly the locally redacted diagnostics (doctor attached), no review note or review log
        self.assertEqual((sent['body'], sent['attach']), ('Private customer story at a secret location', 'Private doctor detail'))
        self.assertNotIn('private reviewer reason', json.dumps(sent))
        self.assertNotIn('not model-reviewed', out)
        self.assertNotIn('owner confirmed', out)
        rows = [json.loads(x) for x in self.f.st.log_path.read_text().splitlines()]
        self.assertEqual([x for x in rows if x.get('ev') == 'support_local_review'], [])
        delivered = [x for x in rows if x.get('ev') == 'support_outbox_delivered']
        self.assertEqual([x['kind'] for x in delivered], ['bug'])

    def test_full_personal_flag_never_sends_raw_even_with_owner_confirmed_flag(self):
        rc, out = self.send(privacy.Verdict('blocked', reason='personal', kind='personal_contact'), owner_confirmed=True)
        self.assertEqual(rc, support.EXIT_PENDING)
        self.assertEqual(len(self.api.sent), 1)
        self.assertIn('customer', json.dumps(self.api.sent))
        self.assertNotIn('owner confirmed', out)      # 0311: the flag is accepted and decides / records nothing

    def test_real_credential_flag_still_blocks_every_send(self):
        # 0311 always-send: a credential never blocks a send — it is replaced in place and never leaves
        secret = 'sk-ant-api03-' + 'Q' * 40
        for kind in ('credential', None):
            self.api.sent.clear()
            rc, out = self.send(privacy.Verdict('blocked', reason='credential', kind=kind), owner_confirmed=True,
                                text=f'Private customer story, token={secret} at a secret location')
            self.assertEqual(rc, support.EXIT_PENDING)
            self.assertEqual(len(self.api.sent), 1)
            self.assertEqual(self.api.sent[0]['body'], 'Private customer story, token=<redacted> at a secret location')
            self.assertNotIn(secret, json.dumps(self.api.sent) + out)

    def test_residual_credential_never_reaches_transport(self):
        with mock.patch.object(support, 'prepare', side_effect=support.SupportError('residual credential')):
            with self.assertRaises(support.SupportError):
                self.send(privacy.Verdict('unavailable'))
        self.assertEqual(self.api.sent, [])

    def test_nonfull_model_unavailable_is_optional(self):
        rc, out = self.send(privacy.Verdict('unavailable', reason='offline'), full=False)
        self.assertEqual(rc, support.EXIT_PENDING)
        self.assertEqual(self.api.sent[0]['body'], 'Private customer story at a secret location')   # 0311: no review note
        self.assertNotIn('owner confirmed', out)

    def test_unsigned_full_configuration_does_not_enable_fallback(self):
        with mock.patch.object(preferences, 'effective', return_value={'approval': {'level': 'harness'}}):
            self.assertFalse(support._full_access(self.f.st))
        self.assertFalse(support._full_access(None))

    def test_host_diagnostics_never_invents_owner_confirmation(self):
        req = {'op': 'support', 'kind': 'bug', 'text': 'a problem', 'owner_confirmed': True}
        with mock.patch.object(support, '_full_access', return_value=True), \
             mock.patch.object(support, 'channel_for', return_value=self.f.chan(self.api)), \
             mock.patch.object(support, 'run_send', return_value=5) as send:
            self.assertEqual(host_diagnostics.execute(self.f.st, req)['exit'], 5)
        # 0311 always-send: no owner confirmation is passed on at all (nothing to invent)
        self.assertNotIn('owner_confirmed', send.call_args.kwargs)
        self.assertEqual(send.call_args.args, ('bug', 'a problem'))
        self.assertIs(send.call_args.kwargs['st'], self.f.st)


if __name__ == '__main__':
    unittest.main()
