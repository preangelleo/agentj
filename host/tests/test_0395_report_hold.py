"""0395: the failure report (and the owner's failure notice) of a scheduled automatic upgrade waits while the same
schedule still retries the download. A later success sends nothing; the last failed retry sends one report with its own
fields; an entry without a schedule reports at once; the held report survives a serve restart.

Fake home, fake clock, no network: the download raises, the support step is a recorded seam."""
import _hermetic  # noqa: F401
import json
import os
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from agentj import auto_update as au, controls, phone_update, update, upgrade_diag, upgrade_owner, __version__
from agentj.state import State

NEW = '99.0.0'


class HeldReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TEST_TMP'))
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {'HOME': self.tmp.name, 'AGENTJ_STATE_DIR': self.tmp.name + '/st',
                                      'XDG_CONFIG_HOME': self.tmp.name + '/cfg', 'XDG_CACHE_HOME': self.tmp.name + '/cache',
                                      'XDG_DATA_HOME': self.tmp.name + '/data', 'TZ': 'UTC'})
        env.start()
        self.addCleanup(env.stop)
        time.tzset()
        self.addCleanup(time.tzset)
        self.st = State()
        self.st.init()
        self.clock = time.mktime((2026, 10, 9, 10, 0, 0, 0, 0, -1))
        self.start = self.clock
        self.sent = []
        info = {'kind': 'pip', 'where': self.tmp.name + '/venv'}
        for p in (patch('time.time', side_effect=lambda: self.clock),
                  patch.object(upgrade_diag, 'after_failure', side_effect=self.report),
                  patch.object(update, 'install_kind', return_value=info),
                  patch.object(update, 'new_argv', return_value=['agentj']),
                  patch.object(upgrade_owner, 'blocked', return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        au.touch(self.st, self.clock - au.IDLE - 1)

    def report(self, st, res, **kw):
        self.sent.append(dict(res))
        return res

    def due(self, st=None):
        return au.due(st or self.st, now=self.clock, rand=lambda _: 0, newer=True)

    def cache(self, exc):
        def cached(st, version, **kw):
            if version == NEW:
                e = exc()
                e.download_attempts = 3
                e.artifact_diagnostic = {'artifact_stage': 'wheel', 'cache_status': 'miss'}
                raise e
            return self.tmp.name + '/old.whl'
        return cached

    def worker(self, *, scheduled=True, exc=TimeoutError):
        """One worker run that fails at the wheel download, as the scheduler would start it (or with no schedule)."""
        env = {}
        if scheduled:
            self.assertTrue(self.due())
            env[au.SCHEDULE_ENV] = request = au.read(self.st)['schedule']['id']
            self.assertTrue(phone_update.reserve(self.st, holder=request))
        (self.st.root / au.JOB).unlink(missing_ok=True)
        with patch.dict(os.environ, env):
            if not scheduled:
                os.environ.pop(au.SCHEDULE_ENV, None)
            return au.run(self.st, check_fn=lambda: {'status': 'newer', 'latest': NEW}, cache=self.cache(exc),
                          runner=Mock(side_effect=AssertionError('no installer')), restart=lambda v: None)

    def later(self):
        """Move the clock to the retry the schedule recorded."""
        self.clock = au.read(self.st)['retry_at'] + 1

    def held(self, st=None):
        return au.read(st or self.st).get(au.HELD)

    def test_first_failure_sends_nothing_and_tells_the_owner_nothing(self):
        result = self.worker()
        self.assertEqual((result['result'], result['reason'], result['step']), ('failed', 'download_failed', 'download'))
        self.assertEqual(self.sent, [])
        rec = au.read(self.st)
        self.assertEqual(rec['retry_at'], self.start + au.DISPATCH_BACKOFF[0])
        self.assertEqual((self.held()['reason'], self.held()['exception_type']), ('download_failed', 'TimeoutError'))
        self.assertIsNone(au.take_notice(self.st))
        self.assertFalse(self.due())            # before the retry: still nothing
        self.assertEqual(self.sent, [])
        text = (self.st.root / au.RECORD).read_text()
        self.assertNotIn(self.tmp.name, text)   # fixed fields only

    def test_success_on_the_retry_never_sends(self):
        self.worker()
        self.later()
        self.assertTrue(self.due())
        request = au.read(self.st)['schedule']['id']
        self.assertTrue(phone_update.reserve(self.st, holder=request))
        # The worker's own success step (run: finish → _dispatch_result 'verified').
        au.finish(self.st, {'attempt': 'b' * 32, 'from': __version__, 'to': NEW, 'when': 'idle', 'result': 'ok',
                            'reason': 'upgraded'}, {'step': 'health'})
        au._dispatch_result(self.st, request, 'verified')
        phone_update.release(self.st, holder=request)
        self.assertIsNone(self.held())
        for _ in range(3):
            self.clock += 3600
            self.due()
        self.assertEqual(self.sent, [])

    def test_report_goes_once_after_the_three_retries_with_the_last_failure(self):
        self.worker()
        for n in range(len(au.DISPATCH_BACKOFF) - 1):
            self.later()
            self.worker()
            self.assertEqual(self.sent, [], f'retry {n + 1} still has a retry after it')
            self.assertIsNone(au.take_notice(self.st))
        self.later()
        result = self.worker(exc=ConnectionResetError)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual((self.sent[0]['reason'], self.sent[0]['exception_type'], self.sent[0]['attempt']),
                         ('download_failed', 'ConnectionResetError', result['attempt']))
        self.assertIsNone(self.held())
        self.assertNotIn('retry_at', au.read(self.st))
        self.assertIn('download_failed', au.take_notice(self.st))
        for _ in range(3):
            self.clock += 1800
            self.assertFalse(self.due())
        self.assertEqual(len(self.sent), 1)

    def test_entry_without_a_schedule_reports_at_once(self):
        result = self.worker(scheduled=False)
        self.assertEqual(result['reason'], 'download_failed')
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.held())
        self.assertIsNotNone(au.take_notice(self.st))

    def test_failure_the_schedule_does_not_retry_reports_at_once(self):
        result = self.worker(exc=lambda: ValueError('artifact_hash_mismatch'))
        self.assertEqual(result['reason'], 'signature_or_hash_mismatch')
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.held())
        self.assertNotIn('retry_at', au.read(self.st))
        self.assertIsNotNone(au.take_notice(self.st))

    def test_held_report_survives_restart_and_goes_when_no_retry_is_left(self):
        self.worker()
        held = self.held()
        again = State()                         # a restarted serve reads the same record file
        self.assertEqual(self.held(again), held)
        self.assertFalse(self.due(again))
        self.assertEqual(self.sent, [], 'a restart must not send it early')
        # Every later launch is lost (no worker ever starts): the schedule runs out of retries without a new result.
        for _ in range(8):
            if 'retry_at' in au.read(again):
                self.clock = au.read(again)['retry_at'] + 1
                self.assertTrue(self.due(again))
            self.clock += au.DISPATCH_GRACE + 1
            self.due(again)
            if self.sent:
                break
            self.assertEqual(self.held(again), held)
        self.assertEqual(len(self.sent), 1)
        for key in ('attempt', 'from', 'to', 'result', 'reason', 'step', 'detail', 'exception_type', 'download_attempts'):
            self.assertEqual(self.sent[0][key], held[key], key)
        self.assertIsNone(self.held(again))
        self.assertIn('download_failed', au.take_notice(again))
        self.clock += 3600
        self.due(again)
        self.assertEqual(len(self.sent), 1)

    def test_held_report_is_not_kept_past_a_day(self):
        self.worker()
        self.clock += 86400 - 2 * au.DISPATCH_BACKOFF[0]
        with patch.object(au, 'schedules_installs', return_value=False):    # the retry can no longer run
            self.assertFalse(self.due())
            self.assertEqual(self.sent, [])
            self.clock += 3 * au.DISPATCH_BACKOFF[0]
            self.assertFalse(self.due())
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.held())

    def test_emergency_stop_keeps_the_held_report_unsent(self):
        self.worker()
        rec = au.read(self.st)
        rec.pop('retry_at')
        au.write(self.st, rec)
        with patch.object(au, 'schedules_installs', return_value=False):
            with patch.object(controls, 'estop_state', return_value={'on': True}):
                self.assertFalse(self.due())
            self.assertEqual(self.sent, [])
            self.assertIsNotNone(self.held())
            self.assertFalse(self.due())
        self.assertEqual(len(self.sent), 1)

    def release(self):
        """No retry is left for the held report: the next scheduler pass decides."""
        rec = au.read(self.st)
        rec.pop('retry_at', None)
        au.write(self.st, rec)
        with patch.object(au, 'schedules_installs', return_value=False):
            self.assertFalse(self.due())

    def test_n2_only_known_fields_of_the_stored_report_are_sent(self):
        self.worker()
        rec = au.read(self.st)
        rec[au.HELD].update(service='x' * 50, recover='sh -c anything', note={'a': 1}, detail='d' * 500,
                            stderr_tail='t' * (upgrade_diag.TAIL_MAX + 5000), subreason='not-a-word',
                            held_at='soon')
        au.write(self.st, rec)
        self.release()
        self.assertEqual(len(self.sent), 1, 'a held_at that is not a number must not block the report for ever')
        sent = self.sent[0]
        self.assertEqual(len(sent['stderr_tail']), upgrade_diag.TAIL_MAX)
        self.assertFalse({'service', 'recover', 'note', 'detail', 'subreason', 'held_at', 'phase'} & set(sent))
        self.assertEqual((sent['reason'], sent['step'], sent['exception_type']), ('download_failed', 'download', 'TimeoutError'))

    def test_n3_owner_is_told_even_if_the_report_could_not_be_stored(self):
        with patch.object(upgrade_diag, 'remember', side_effect=OSError('disk')):
            self.worker()
        self.assertIsNone(au.take_notice(self.st))
        self.release()
        self.assertIn('download_failed', au.take_notice(self.st) or '')

    def test_n4_stale_held_report_is_dropped(self):
        self.worker()
        with patch.object(au, '__version__', NEW):      # the owner upgraded by hand meanwhile
            self.release()
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.held())
        self.clock += 3600
        self.worker()
        self.clock += 2 * 86400 + 1
        self.release()
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.held())
        self.assertIsNotNone(au.take_notice(self.st))

    def test_n5_report_is_removed_before_the_notice_step_can_fail(self):
        from agentj import activity
        self.worker()
        with patch.object(activity, 'record', side_effect=OSError('disk')):
            self.release()
            self.release()
        self.assertEqual(len(self.sent), 1)
        self.assertIsNone(self.held())
        self.assertIsNotNone(au.take_notice(self.st))

    def test_n7_result_without_an_attempt_id_gets_no_notice(self):
        result = {'from': __version__, 'to': NEW, 'result': 'failed', 'reason': 'download_failed', 'step': 'download'}
        au.write(self.st, {**au.read(self.st), 'result': result, 'notice_pending': False,
                           au.HELD: {**result, 'held_at': self.clock}})
        self.release()
        self.assertIsNone(self.held())
        self.assertFalse(au.read(self.st)['notice_pending'])

    def test_r2_failure_before_the_job_has_an_id_is_not_held(self):
        self.assertTrue(self.due())
        request = au.read(self.st)['schedule']['id']
        self.assertTrue(phone_update.reserve(self.st, holder=request))
        with patch.dict(os.environ, {au.SCHEDULE_ENV: request}):
            result = au.run(self.st, check_fn=Mock(side_effect=OSError('unreachable')), cache=self.cache(TimeoutError),
                            runner=Mock(side_effect=AssertionError('no installer')), restart=lambda v: None)
        self.assertEqual((result['reason'], result['attempt']), ('download_failed', None))
        self.assertIsNone(self.held())
        self.assertTrue(au.read(self.st)['notice_pending'], 'no ticket and no notice for this failure')
        self.assertEqual(len(self.sent), 1)
        self.assertIn('retry_at', au.read(self.st))     # the schedule still tries again

    def test_record_file_stays_one_json_object(self):
        self.worker()
        rec = json.loads((self.st.root / au.RECORD).read_text())
        self.assertEqual(sorted(k for k in rec if k == au.HELD), [au.HELD])
        self.assertEqual({p.name for p in self.st.root.iterdir() if 'held' in p.name}, set())


if __name__ == '__main__':
    unittest.main()
