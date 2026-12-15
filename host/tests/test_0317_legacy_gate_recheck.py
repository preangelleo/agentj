"""co-086342 (2026-12-10), st_ajMn9bFuNAcv8Pnvz2cMzg: 0.30.55 → 0.31.6 still rolled back (service_restart_failed,
ValueError). For a serve older than 0.31.2 the restart gate took ONE sample (6 s control calls) right after the recovery
job's idle wait: a single busy or unanswered reply — a WeChat turn starting, a stalled loop — refused the restart
(maintenance_busy), and the old 0.30.55 worker turned that record into ValueError('restart_failed') and rolled back.
Now the gate samples again for LEGACY_RECHECK s with every fail-closed check intact, and host.log names the refusal.
Second half: a commit whose reply timed out (6 s) counted as «accepted», so the job then waited 30 s for a restart that a
0.30.55 serve — no commit protocol — never queues (maintenance_restart_unconfirmed). A legacy answer to a second ask now
sends it down the legacy path."""
import _hermetic  # noqa: F401
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agentj import names, restart_gate, service, service_recovery  # noqa: E402

IDLE = {'ok': True, 'agent_status': 'idle', 'asks': 0, 'task_running': None, 'version': '0.30.55'}
BUSY = {**IDLE, 'agent_status': 'busy'}


def legacy(statuses):
    """A 0.30.55 serve: `upgrade_ready` without `purpose`, then `status`. Each probe takes the next entry (the last one
    repeats); None = no reply to that probe."""
    seq, cur = list(statuses), [IDLE]

    def call(req):
        if req['cmd'] == 'upgrade_ready':
            cur[0] = seq.pop(0) if len(seq) > 1 else seq[0]
            return None if cur[0] is None else {'ok': True, 'ready': cur[0].get('agent_status') == 'idle'}
        return cur[0]
    return call


def no_scopes(*args):
    return 'BoundBy=\nConsistsOf=\n'


@unittest.skipUnless(sys.platform.startswith('linux') and Path('/proc/self/fdinfo').is_dir(), 'Linux /proc only')
class LegacyGateRecheck(unittest.TestCase):
    def setUp(self):
        p = subprocess.Popen(['sleep', '60'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.pid = str(p.pid)
        for name, value in (('LEGACY_POLL', 0.01), ('LEGACY_RECHECK', 1.0)):
            patcher = mock.patch.object(restart_gate, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def gate(self, call, why=None):
        return restart_gate.prepare_legacy_restart(call, no_scopes, 'agentj.service', self.pid, state=Path('/nonexistent'),
                                                   read_pid=lambda: self.pid, poll_call=call,
                                                   **({} if why is None else {'why': why}))

    def test_one_busy_sample_no_longer_refuses(self):
        self.assertTrue(self.gate(legacy([BUSY, BUSY, IDLE])))

    def test_one_unanswered_sample_no_longer_refuses(self):
        self.assertTrue(self.gate(legacy([None, IDLE])))

    def test_busy_for_the_whole_window_still_refuses_and_says_why(self):
        why = []
        self.assertFalse(self.gate(legacy([BUSY]), why))
        self.assertEqual(why[-1], 'not_idle')

    def test_open_ask_still_refuses(self):
        why = []
        self.assertFalse(self.gate(legacy([{**IDLE, 'asks': 1}]), why))
        self.assertEqual(why[-1], 'not_idle')

    def test_pty_child_still_refuses_and_says_why(self):
        why = []
        with mock.patch.object(restart_gate, '_owns_pty', return_value=True):
            self.assertFalse(self.gate(legacy([IDLE]), why))
        self.assertEqual(why[-1], 'pty_child')

    # security review r1 (SECURITY-review-r1.md) F4: the window never outlives the serve it sampled
    def test_a_replaced_serve_is_never_restarted_by_this_window(self):
        why, pids = [], iter(['999999'] * 10)        # systemd already runs another MainPID
        self.assertFalse(restart_gate.prepare_legacy_restart(
            legacy([BUSY, IDLE]), no_scopes, 'agentj.service', self.pid, state=Path('/nonexistent'),
            read_pid=lambda: next(pids), poll_call=None, why=why))
        self.assertEqual(why[-1], 'serve_replaced')

    # F3: a 0.31.2 serve whose first probe went unanswered still gets its own cutover branch (identity checks, receipt)
    def test_an_unanswered_first_probe_of_a_0312_serve_takes_the_cutover_branch(self):
        v0312 = {**IDLE, 'version': '0.31.2'}
        seen = []

        def confirm(*a, end=None, **kw):
            seen.append(end)
            return True
        with mock.patch.object(restart_gate, '_preserve_and_confirm_idle', side_effect=confirm), \
                mock.patch.object(restart_gate, 'LEGACY_WAIT', 5):
            self.assertTrue(self.gate(legacy([None, v0312])))
        self.assertIsNotNone(seen[-1])      # the cutover branch passes its phase deadline; the generic path does not


class RefusalIsLogged(unittest.TestCase):
    def test_restart_systemd_logs_the_refusing_check(self):
        logged = []
        st = mock.Mock()
        st.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        st.log = lambda ev, **kw: logged.append((ev, kw))

        def refuse(*a, why=None, **kw):
            why.append('pty_child')
            return False
        main_pid = subprocess.CompletedProcess([], 0, stdout='4242\n')
        with mock.patch.object(service, '_systemctl', return_value=main_pid), \
                mock.patch.object(restart_gate, 'commit', return_value=None), \
                mock.patch.object(restart_gate, 'prepare_legacy_restart', side_effect=refuse):
            with self.assertRaises(service.ServiceError) as cm:
                service_recovery.restart_systemd(st, 'agentj.service')
        self.assertEqual(cm.exception.reason, 'maintenance_busy')
        self.assertIn(('upgrade_gate', {'status': 'refused', 'reason': 'pty_child', 'where': 'commit'}), logged)

    # F1: a failing host.log write never turns the refusal into another error (another error = rollback branch)
    def test_a_log_write_failure_keeps_maintenance_busy(self):
        st = mock.Mock()
        st.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        st.log = mock.Mock(side_effect=OSError(28, 'No space left on device'))
        main_pid = subprocess.CompletedProcess([], 0, stdout='4242\n')
        with mock.patch.object(service, '_systemctl', return_value=main_pid), \
                mock.patch.object(restart_gate, 'commit', return_value=None), \
                mock.patch.object(restart_gate, 'prepare_legacy_restart', return_value=False):
            with self.assertRaises(service.ServiceError) as cm:
                service_recovery.restart_systemd(st, 'agentj.service')
        self.assertEqual(cm.exception.reason, 'maintenance_busy')


LEGACY_ANSWER = {'ok': True, 'ready': True}
CURRENT_ANSWER = {'ok': True, 'ready': False, 'purpose': 'maintenance'}


class UnansweredCommit(unittest.TestCase):
    def setUp(self):
        for name, value in (('LEGACY_POLL', 0.01), ('LEGACY_RECHECK', 0.5)):
            patcher = mock.patch.object(restart_gate, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, *answers):
        seq = list(answers)
        return lambda req: seq.pop(0) if len(seq) > 1 else seq[0]

    def test_a_legacy_serve_cannot_have_queued_it(self):
        self.assertIsNone(restart_gate.unanswered_commit(self.ask(None, LEGACY_ANSWER)))

    def test_a_current_serve_may_have_queued_it(self):
        self.assertIs(restart_gate.unanswered_commit(self.ask(None, CURRENT_ANSWER)), True)

    def test_no_answer_keeps_the_old_reading(self):
        self.assertIs(restart_gate.unanswered_commit(self.ask(None)), True)

    def test_restart_systemd_takes_the_legacy_path_after_a_timed_out_commit(self):
        st = mock.Mock()
        st.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        calls = []

        def systemctl(*args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess([], 0, stdout='4242\n')

        def ctl(st_, req, timeout=None, **kw):
            if req.get('commit'):
                raise names.ServeBusy('timeout')
            return LEGACY_ANSWER
        with mock.patch.object(service, '_systemctl', side_effect=systemctl), \
                mock.patch.object(names, 'ctl_call', side_effect=ctl), \
                mock.patch.object(restart_gate, 'wait_restarted', return_value=False), \
                mock.patch.object(restart_gate, 'prepare_legacy_restart', return_value=True) as legacy_gate:
            service_recovery.restart_systemd(st, 'agentj.service')
        legacy_gate.assert_called_once()
        self.assertIn(('restart', 'agentj.service'), calls)

    # F2: a timed-out commit, then a legacy answer from a serve the manager already replaced → nothing left to restart
    def test_a_replaced_serve_after_a_timed_out_commit_is_not_restarted_again(self):
        st = mock.Mock()
        st.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        calls, pids = [], iter(['4242\n'] + ['5555\n'] * 10)

        def systemctl(*args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess([], 0, stdout=next(pids) if 'MainPID' in args else '')

        def ctl(st_, req, timeout=None, **kw):
            if req.get('commit'):
                raise names.ServeBusy('timeout')
            return LEGACY_ANSWER
        with mock.patch.object(service, '_systemctl', side_effect=systemctl), \
                mock.patch.object(names, 'ctl_call', side_effect=ctl), \
                mock.patch.object(restart_gate, 'prepare_legacy_restart', return_value=True) as legacy_gate:
            service_recovery.restart_systemd(st, 'agentj.service')
        legacy_gate.assert_not_called()
        self.assertNotIn(('restart', 'agentj.service'), calls)


if __name__ == '__main__':
    unittest.main()
