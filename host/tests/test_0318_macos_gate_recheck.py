"""co-aa0545 (ticket st_cGnLX, paid macOS host, 0.31.3 → 0.31.6 rolled back at the service step, ValueError).

On macOS the new version's recovery worker took the last idle sample right before `launchctl bootout` exactly once
(`require_maintenance(st, limit=0)` in service.install): a single busy answer or a single unanswered control call
refused the restart (maintenance_busy), the 0.31.3 worker turned that into ValueError('restart_failed') and rolled back.
The same single sample sat in restart_systemd for a unit without a main PID. Now that last check samples again within
restart_gate.LEGACY_RECHECK, like the Linux legacy gate (co-086342, 0.31.7), and host.log names the refusing check.
Second half: inside the worker, service.install waited a fresh READY_LIMIT after run() had already waited one, so the
job could outlive the 0.31.3 updater's receipt window (90 s + READY_LIMIT) and race its rollback. One budget now."""
import _hermetic  # noqa: F401
from contextlib import ExitStack
from functools import partial
import os
import subprocess
import unittest
from unittest.mock import patch

from agentj import __version__, names, restart_gate, service, service_recovery
from test_p277_upgrade_diag import _Env

IDLE = {'ok': True, 'ready': True, 'purpose': restart_gate.PURPOSE}
BUSY = {'ok': True, 'ready': False, 'purpose': restart_gate.PURPOSE}
SILENT = 'silent'      # the control call times out (names.ServeBusy)


def serve(*answers):
    """A ≥ 0.31.2 serve's `upgrade_ready purpose=maintenance` answers, one per probe (the last one repeats)."""
    seq, probes = list(answers), []

    def ctl_call(st, req, timeout=None, **kw):
        if req.get('cmd') != 'upgrade_ready':
            return {'ok': True, 'version': __version__}
        answer = seq.pop(0) if len(seq) > 1 else seq[0]
        probes.append(answer)
        if answer == SILENT:
            raise names.ServeBusy('timeout')
        return dict(answer)
    return ctl_call, probes


class Gate(_Env):
    def setUp(self):
        super().setUp()
        for name, value in (('LEGACY_POLL', 0.01), ('LEGACY_RECHECK', 0.5)):
            p = patch.object(restart_gate, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.logged = []
        log = self.st.log
        p = patch.object(self.st, 'log', side_effect=lambda ev, **kw: (self.logged.append((ev, kw)), log(ev, **kw))[1])
        p.start()
        self.addCleanup(p.stop)

    def refusals(self):
        return [kw for ev, kw in self.logged if ev == 'upgrade_gate' and kw.get('status') == 'refused']


class MacFinalCheck(Gate):
    """service_recovery.run → service.install (macOS) with a live serve behind the control socket."""

    def upgrade(self, *answers):
        ctl, probes = serve(*answers)
        with ExitStack() as stack:
            stack.enter_context(patch.object(service, 'platform', return_value='macos'))
            stack.enter_context(patch.dict(os.environ, {'AGENTJ_MACAPP': 'off'}))
            stack.enter_context(patch.object(names, 'ctl_call', side_effect=ctl))
            for name in ('stays_up', 'cleanup_job', 'restart_siblings'):
                stack.enter_context(patch.object(service_recovery, name))
            stack.enter_context(patch.object(service_recovery, 'process_version', return_value=__version__))
            for name in ('_register_pair_protocol', '_browser_note', '_rescue_note', 'sweep_jobs'):
                stack.enter_context(patch.object(service, name, return_value=None))
            stack.enter_context(patch.object(service, 'remove_legacy', return_value=None))
            stack.enter_context(patch.object(service, 'launchd_disabled', return_value=False))
            stack.enter_context(patch.object(service, '_launchctl', return_value=subprocess.CompletedProcess([], 1, '', '')))
            boot = stack.enter_context(patch.object(service, '_bootstrap', return_value=subprocess.CompletedProcess([], 0)))
            rc = service_recovery.run(self.st, __version__)
        return rc, service_recovery.read(self.st), boot, probes

    def test_one_busy_answer_before_bootout_no_longer_refuses(self):
        # probe 1 = run()'s wait, 2 = install's wait, 3 = the last check before bootout (busy once), 4 = idle again
        rc, rec, boot, probes = self.upgrade(IDLE, IDLE, BUSY, IDLE)
        self.assertEqual((rc, rec['status']), (0, 'ok'), rec)
        boot.assert_called_once()
        self.assertEqual(len(probes), 4)

    def test_one_unanswered_call_before_bootout_no_longer_refuses(self):
        rc, rec, boot, _ = self.upgrade(IDLE, IDLE, SILENT, IDLE)
        self.assertEqual((rc, rec['status']), (0, 'ok'), rec)
        boot.assert_called_once()

    def test_busy_for_the_whole_window_still_refuses_and_says_why(self):
        rc, rec, boot, probes = self.upgrade(IDLE, IDLE, BUSY)
        self.assertEqual((rc, rec['status'], rec.get('reason')), (1, 'failed', 'maintenance_busy'))
        boot.assert_not_called()
        self.assertGreater(len(probes), 3)
        self.assertEqual([r.get('reason') for r in self.refusals()], ['not_idle'])

    def test_silent_for_the_whole_window_still_refuses_and_says_why(self):
        rc, rec, boot, _ = self.upgrade(IDLE, IDLE, SILENT)
        self.assertEqual((rc, rec.get('reason')), (1, 'maintenance_busy'))
        boot.assert_not_called()
        self.assertEqual([r.get('reason') for r in self.refusals()], ['no_answer'])

    def test_a_host_busy_for_the_whole_first_wait_says_why(self):
        short = partial(service_recovery.wait_ready, limit=0.3, poll=0.05)     # READY_LIMIT, shortened
        with patch.object(service_recovery, 'wait_ready', side_effect=lambda st, **kw: short(st, **kw)):
            rc, rec, boot, _ = self.upgrade(BUSY)
        self.assertEqual((rc, rec.get('reason')), (1, 'maintenance_busy'))
        boot.assert_not_called()
        self.assertEqual([(r.get('reason'), r.get('where')) for r in self.refusals()], [('not_idle', 'wait')])

    def test_a_refused_wait_says_why_too(self):
        with patch.object(service_recovery, 'wait_ready', return_value='timeout'):
            with self.assertRaises(service.ServiceError) as cm:
                service_recovery.require_maintenance(self.st)
        self.assertEqual(cm.exception.reason, 'maintenance_busy')
        self.assertEqual(len(self.refusals()), 1)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def time(self):
        return 1.8e9 + self.now

    def sleep(self, s):
        self.now += s


class OneBudget(Gate):
    def test_install_waits_only_what_is_left_of_the_worker_budget(self):
        clock, limits = FakeClock(), []

        def wait_ready(st, *, limit=service_recovery.READY_LIMIT, **kw):
            limits.append(limit)
            if len(limits) == 1:
                clock.now += service_recovery.READY_LIMIT - 10     # run()'s own wait found idle after 590 s
            return 'idle'
        with ExitStack() as stack:
            stack.enter_context(patch.object(service_recovery, 'time', clock))
            stack.enter_context(patch.object(service_recovery, 'wait_ready', side_effect=wait_ready))
            stack.enter_context(patch.object(service, 'platform', return_value='macos'))
            stack.enter_context(patch.dict(os.environ, {'AGENTJ_MACAPP': 'off'}))
            for name in ('stays_up', 'cleanup_job', 'restart_siblings'):
                stack.enter_context(patch.object(service_recovery, name))
            stack.enter_context(patch.object(service_recovery, 'process_version', return_value=__version__))
            for name in ('_register_pair_protocol', '_browser_note', '_rescue_note', 'sweep_jobs'):
                stack.enter_context(patch.object(service, name, return_value=None))
            stack.enter_context(patch.object(service, 'remove_legacy', return_value=None))
            stack.enter_context(patch.object(service, 'launchd_disabled', return_value=False))
            stack.enter_context(patch.object(service, '_launchctl', return_value=subprocess.CompletedProcess([], 1, '', '')))
            stack.enter_context(patch.object(service, '_bootstrap', return_value=subprocess.CompletedProcess([], 0)))
            self.assertEqual(service_recovery.run(self.st, __version__), 0)
        self.assertGreaterEqual(len(limits), 2)
        self.assertEqual(limits[0], service_recovery.READY_LIMIT)
        self.assertTrue(all(lim <= 10 for lim in limits[1:]), limits)


class SystemdWithoutMainPid(Gate):
    def restart(self, *answers):
        ctl, probes = serve(*answers)
        calls = []

        def systemctl(*args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess([], 0, stdout='0\n' if 'MainPID' in args else '')
        with patch.object(service, '_systemctl', side_effect=systemctl), patch.object(names, 'ctl_call', side_effect=ctl):
            service_recovery.restart_systemd(self.st, 'agentj.service')
        return calls

    def test_one_busy_answer_no_longer_refuses(self):
        self.assertIn(('restart', 'agentj.service'), self.restart(BUSY, IDLE))

    def test_busy_for_the_whole_window_still_refuses(self):
        with self.assertRaises(service.ServiceError) as cm:
            self.restart(BUSY)
        self.assertEqual(cm.exception.reason, 'maintenance_busy')
        self.assertEqual([r.get('reason') for r in self.refusals()], ['not_idle'])


if __name__ == '__main__':
    unittest.main()
