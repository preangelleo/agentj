"""0395 (integration of the two candidates): the held download report and the `not_owner` receipt do not interfere.

A scheduled worker that is refused for ownership is refused before any download and has no same-night retry, so it is
never held: its fixed-field receipt and the owner's notice go at once. A held download report is replaced by a later
`not_owner` result, and a `not_owner` receipt does not use up the report of a later download failure.

Fake home, fake clock, no network: the download raises, `support.run_send` is a recorded seam (the real
`upgrade_diag.after_failure` / `report` run)."""
import _hermetic  # noqa: F401
import os
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from agentj import auto_update as au, phone_update, support, update, upgrade_diag, upgrade_owner
from agentj.state import State

NEW = '99.0.0'
THREAD = 'st_' + 'M' * 22
REFUSED = {'owner_kind': 'root', 'paths': ['<entry>'], 'fix': 'agentj sudo --reason x -- chown -R -h me <entry>',
           'kinds': ['entry']}


class HoldAndReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TEST_TMP'))
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'HOME': self.tmp.name, 'AGENTJ_STATE_DIR': self.tmp.name + '/st',
                                      'XDG_CONFIG_HOME': self.tmp.name + '/cfg', 'XDG_CACHE_HOME': self.tmp.name + '/cache',
                                      'XDG_DATA_HOME': self.tmp.name + '/data', 'TZ': 'UTC', upgrade_diag.REPORT_ENV: ''})
        env.start()
        self.addCleanup(env.stop)
        time.tzset()
        self.addCleanup(time.tzset)
        self.st = State()
        self.st.init()
        self.clock = time.mktime((2026, 10, 9, 10, 0, 0, 0, 0, -1))
        self.refused = None                     # what upgrade_owner.blocked answers
        self.sent = []                          # one dict per support send
        info = {'kind': 'pip', 'where': self.tmp.name + '/venv'}
        for p in (patch('time.time', side_effect=lambda: self.clock),
                  patch.object(support, 'run_send', side_effect=self.send),
                  patch.object(update, 'install_kind', return_value=info),
                  patch.object(update, 'new_argv', return_value=['agentj']),
                  patch.object(upgrade_owner, 'blocked', side_effect=lambda *a, **kw: self.refused)):
            p.start()
            self.addCleanup(p.stop)
        au.touch(self.st, self.clock - au.IDLE - 1)

    def send(self, kind, text, *, out=None, metadata_only=False, attach_doctor=False, **kw):
        self.sent.append({'text': text, 'metadata_only': metadata_only, 'attach_doctor': attach_doctor})
        out.write(THREAD + '\n')
        return 0

    def due(self):
        return au.due(self.st, now=self.clock, rand=lambda _: 0, newer=True)

    def cached(self, st, version, **kw):
        if version == NEW:
            self.downloads += 1
            e = TimeoutError()
            e.download_attempts = 3
            e.artifact_diagnostic = {'artifact_stage': 'wheel', 'cache_status': 'miss'}
            raise e
        return self.tmp.name + '/old.whl'

    downloads = 0

    def worker(self):
        """One worker run as the scheduler starts it (schedule id in the environment)."""
        self.assertTrue(self.due())
        request = au.read(self.st)['schedule']['id']
        self.assertTrue(phone_update.reserve(self.st, holder=request))
        (self.st.root / au.JOB).unlink(missing_ok=True)
        with patch.dict(os.environ, {au.SCHEDULE_ENV: request}):
            return au.run(self.st, check_fn=lambda: {'status': 'newer', 'latest': NEW}, cache=self.cached,
                          runner=Mock(side_effect=AssertionError('no installer')), restart=lambda v: None)

    def later(self):
        self.clock = au.read(self.st)['retry_at'] + 1

    def held(self):
        return au.read(self.st).get(au.HELD)

    def test_scheduled_not_owner_is_never_held(self):
        self.refused = REFUSED
        result = self.worker()
        self.assertEqual((result['result'], result['reason'], result['step']), ('failed', 'not_owner', 'download'))
        self.assertTrue(result['attempt'])      # the worker's own attempt: the case a hold could apply to
        self.assertEqual(self.downloads, 0, 'refused before any download')
        self.assertIsNone(self.held())
        rec = au.read(self.st)
        self.assertNotIn('retry_at', rec)       # no same-night retry, so nothing to wait for
        self.assertTrue(rec['notice_pending'])
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0]['metadata_only'])
        self.assertFalse(self.sent[0]['attach_doctor'])
        lines = self.sent[0]['text'].split('\n')
        self.assertEqual(lines[0], upgrade_diag.META_HEAD)
        self.assertEqual({ln.split(': ', 1)[0] for ln in lines[1:]}, {'from', 'to', 'result', 'reason', 'step', 'owner_paths'})
        self.assertIn('reason: not_owner', lines)
        self.assertIn('owner_paths: entry', lines)
        self.assertIn(upgrade_owner.sentence(result, 'zh'), au.take_notice(self.st))
        for _ in range(4):                      # nothing more follows it that night
            self.clock += 1800
            self.due()
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.held())

    def test_not_owner_on_a_retry_replaces_the_held_download_report(self):
        result = self.worker()
        self.assertEqual(result['reason'], 'download_failed')
        self.assertEqual(self.sent, [])
        self.assertEqual(self.held()['reason'], 'download_failed')
        self.assertIsNone(au.take_notice(self.st))
        self.later()
        self.refused = REFUSED                  # a path changed owner between the two attempts
        result = self.worker()
        self.assertEqual(result['reason'], 'not_owner')
        self.assertIsNone(self.held())
        self.assertNotIn('retry_at', au.read(self.st))
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0]['metadata_only'])
        self.assertIn('reason: not_owner', self.sent[0]['text'].split('\n'))
        self.assertNotIn('download_failed', self.sent[0]['text'])
        self.assertIn(upgrade_owner.sentence(result, 'zh'), au.take_notice(self.st))
        for _ in range(4):
            self.clock += 1800
            self.due()
        self.assertEqual(len(self.sent), 1, 'the replaced download report is never sent afterwards')

    def test_receipt_does_not_use_up_the_later_download_report(self):
        self.refused = REFUSED
        self.assertEqual(self.worker()['reason'], 'not_owner')
        self.assertEqual(len(self.sent), 1)
        self.assertIsNotNone(au.take_notice(self.st))
        self.refused = None                     # the owner repaired it; the next day the network stalls
        self.clock += 86400
        au.touch(self.st, self.clock - au.IDLE - 1)
        self.worker()
        for n in range(len(au.DISPATCH_BACKOFF)):
            self.assertEqual(len(self.sent), 1, f'attempt {n + 1} still has a retry after it')
            self.assertEqual(self.held()['reason'], 'download_failed')
            self.assertIsNone(au.take_notice(self.st))
            self.later()
            self.worker()
        self.assertIsNone(self.held())
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(self.sent[1]['metadata_only'])     # the full report, not the fixed-field receipt
        self.assertTrue(self.sent[1]['attach_doctor'])
        self.assertIn('download_failed', self.sent[1]['text'])
        self.assertNotIn('owner_paths', self.sent[1]['text'])
        self.assertIn('download_failed', au.take_notice(self.st))


if __name__ == '__main__':
    unittest.main()
