"""vr-ticket-g44-upgrade-1212 (ticket st_G44Ibc, co-aa0545, paid macOS host, 0.31.3 → 0.31.11 rolled back at the service step).

The 0.31.3 updater raised ValueError('restart_failed') (its auto_update.py:1720) on the recovery receipt
{status: failed, reason: maintenance_busy}; its rollback restart was refused the same way and reported
`rollback failure: service_restart_failed` although 0.31.3 kept serving. 0.31.5 fixed that for a refused *upgrade*
restart only. Still open on main (the 0.31.12 updater):
- a rollback after any other failure (version check, a restart the worker refused for another reason) waited for the
  busy host's refusal and reported the rollback as failed while the previous version was still serving;
- the rollback restart's own closed code was nowhere in the report.
The metadata-only report carries both codes since the Jarvis ruling of 2026-12-12 (test_p475 LOCKED; class Metadata).
Self-heal for pre-R-0102 serves on the night upgrade: class NightBridge (option A, Jarvis 2026-12-12)."""
import _hermetic  # noqa: F401
import subprocess
from unittest.mock import patch

from agentj import __version__, auto_update, service, service_recovery, upgrade_diag
from test_p277_upgrade_diag import _Env, NEW
import test_p397_upgrade_recovery as p397


class RollbackRestart(_Env):
    prepare = p397.Worker.prepare

    def _run(self, *, upgrade=None, rollback='maintenance_busy', live=__version__, version_ok=True):
        """upgrade: the new worker's receipt reason (None = ok). rollback: the previous version's worker's receipt reason
        (None = ok). live: the version the running serve reports."""
        self.prepare('installed')
        deferred = []

        def run(argv):
            if '--version' in argv:
                back = auto_update.read(self.st, auto_update.JOB)['phase'] == 'rollback'
                v = __version__ if back or not version_ok else NEW
                return subprocess.CompletedProcess(argv, 0, f'agentj {v}', '')
            if '--deferred' in argv:
                deferred.append(argv[-1])
                why = upgrade if argv[-1] == NEW else rollback
                service_recovery.record(self.st, 'failed' if why else 'ok', argv[-1], why)
            elif 'doctor' in argv:
                return subprocess.CompletedProcess(argv, 0, '{"checks":[{"id":"version","status":"ok"}]}', '')
            return subprocess.CompletedProcess(argv, 0, '', '')

        with patch.object(service, 'status', return_value={'active': 'active'}), \
                patch.object(service_recovery, 'process_version', return_value=live):
            result = auto_update.run(self.st, runner=run)
        return result, deferred, upgrade_diag.read(self.st), (self.sent[0] if self.sent else {})

    def test_busy_old_serve_is_no_rollback_failure_after_any_upgrade_failure(self):
        for name, kw in (('refused_for_another_reason', {'upgrade': 'recovery_version_mismatch'}),
                         ('version_check_failed', {'version_ok': False}),
                         ('upgrade_refused_busy', {'upgrade': 'maintenance_busy'})):
            with self.subTest(name):
                self.setUp()
                result, deferred, last, _ = self._run(**kw)
                self.assertEqual(result['result'], 'rolled_back', last)
                self.assertNotIn('rollback_failure', last, last)
                self.assertEqual(deferred[-1], __version__)

    def test_rollback_restart_failure_says_its_code(self):
        result, _, last, sent = self._run(upgrade='maintenance_busy', rollback='recovery_inactive', live=None)
        self.assertEqual(last['rollback_failure'], 'service_restart_failed', last)
        self.assertEqual(last.get('rollback_restart_code'), 'recovery_inactive', last)
        body = upgrade_diag.body(sent)
        self.assertIn('restart_code: maintenance_busy', body)
        self.assertIn('rollback failure: service_restart_failed · restart_code: recovery_inactive', body)

    def test_rollback_refused_while_the_new_version_serves_is_still_a_failure(self):
        # the new serve came up (live = NEW); a refused rollback restart leaves the new version running: say so
        result, _, last, _ = self._run(upgrade='recovery_version_mismatch', live=NEW)
        self.assertEqual(last.get('rollback_failure'), 'service_restart_failed', last)
        self.assertEqual(last.get('rollback_restart_code'), 'maintenance_busy', last)


class CliRollback(_Env):
    """举一反三: `agentj update rollback` printed `rollback: service_restart_failed` for a refused (busy) restart too."""

    def _rollback(self, restart):
        import argparse
        import contextlib
        import io
        from agentj import cli, reset
        a = argparse.Namespace(mode='rollback', reinstall=False, authorization=None, from_email=None, version=None, wheel=None)
        out = io.StringIO()
        with patch.object(cli, '_upgrade_guard'), patch.object(reset, 'run_rollback', return_value={'ok': True}), \
                patch.object(reset, 'run_restart_serve', return_value=restart), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as end:
            cli.cmd_update(a)
        return end.exception.code, out.getvalue().strip()

    def test_refused_restart_names_its_code(self):
        self.assertEqual(self._rollback({'ok': False, 'why': 'maintenance_busy', 'detail': 'ServiceError'}),
                         (1, 'rollback: service_restart_failed · restart_code: maintenance_busy'))

    def test_unknown_reason_stays_closed(self):
        self.assertEqual(self._rollback({'ok': False, 'why': 'failed', 'detail': 'OSError'}),
                         (1, 'rollback: service_restart_failed'))
        self.assertEqual(self._rollback({'ok': True}), (0, 'rollback: ok'))


class Metadata(_Env):
    """Jarvis ruling 2026-12-12: the metadata-only report carries the closed restart codes too."""
    prepare = p397.Worker.prepare
    _run = RollbackRestart._run

    def test_metadata_report_carries_the_codes(self):
        _, _, _, sent = self._run(upgrade='maintenance_busy', rollback='recovery_inactive', live=None)
        meta = upgrade_diag.metadata_body(sent)
        for line in ('restart_code: maintenance_busy', 'rollback_failure: service_restart_failed',
                     'rollback_restart_code: recovery_inactive'):
            self.assertIn(line, meta.splitlines())
        self.assertNotIn('rollback_tail', meta)

    def test_metadata_lines_are_closed(self):
        for key in ('restart_code', 'rollback_restart_code'):
            self.assertTrue(upgrade_diag.meta_line_ok(f'{key}: maintenance_busy'))
            for bad in ('some/path/x', 'ValueError', 'maintenance_busy x'):
                self.assertFalse(upgrade_diag.meta_line_ok(f'{key}: {bad}'))
        self.assertTrue(upgrade_diag.meta_line_ok('rollback_failure: service_restart_failed'))
        self.assertFalse(upgrade_diag.meta_line_ok('rollback_failure: anything else'))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class OldServe:
    """A pre-R-0102 serve: its maintenance gate says busy whenever its board has work."""

    def __init__(self, version='0.31.3', impact=(), tasks=1, generic=True, status=None, maint_ready=None):
        self.version, self.impact, self.tasks, self.generic = version, list(impact), tasks, generic
        self.maint_ready = tasks == 0 if maint_ready is None else maint_ready
        self.status = {'agent_status': 'idle', 'asks': 0, 'task_running': None} if status is None else status
        self.asked = []

    def __call__(self, st, req, timeout):
        self.asked.append(req)
        cmd, purpose = req.get('cmd'), req.get('purpose')
        if cmd == 'upgrade_ready' and purpose == 'maintenance':
            return {'ok': True, 'ready': self.maint_ready, 'purpose': 'maintenance'}
        if cmd == 'upgrade_ready' and purpose is None:
            return {'ok': True, 'ready': self.generic}
        if cmd == 'status':
            return {'ok': True, 'version': self.version, **self.status}
        if cmd == 'upgrade_impact':
            return {'ok': True, 'items': self.impact}
        if cmd == 'busy_list':
            return {'ok': True, 'busy': {'t': 'busy', 'tasks': [{'id': f'w{i}'} for i in range(self.tasks)]}}
        raise AssertionError(req)


class NightBridge(_Env):
    """Option A (Jarvis 2026-12-12): on the unattended night upgrade, a pre-R-0102 serve busy only with board work that
    its own restart_split says survives the restart is restarted after the proof held for LEGACY_RECHECK s."""

    def setUp(self):
        super().setUp()
        service_recovery._BRIDGES.clear()
        self.addCleanup(service_recovery._BRIDGES.clear)

    def _wait(self, serve, *, when='night', hour=3, phase='installed', to=__version__, limit=120):
        from types import SimpleNamespace
        import time as real
        auto_update.write(self.st, {'phase': phase, 'when': when, 'to': to, 'from': '0.31.3'}, auto_update.JOB)
        clock = Clock()
        fake_time = SimpleNamespace(monotonic=clock, sleep=clock.sleep, time=real.time,
                                    localtime=lambda now=None: real.struct_time((2026, 12, 12, hour, 10, 0, 5, 346, 0)))
        logged = []
        with patch.object(service_recovery, 'time', fake_time), \
                patch.object(self.st, 'log', side_effect=lambda *a, **k: logged.append((a, k))):
            result = service_recovery.wait_ready(self.st, limit=limit, purpose='maintenance', ctl=serve,
                                                 sleep=clock.sleep, manager_status=lambda: {'active': 'active'})
        return result, clock.t - 1000.0, logged

    def test_surviving_board_work_passes_after_the_hold(self):
        result, waited, logged = self._wait(OldServe())
        self.assertEqual(result, 'idle')
        self.assertGreaterEqual(waited, 30)
        self.assertEqual([k for a, k in logged if a == ('upgrade_gate',)],
                         [{'status': 'bridged', 'reason': 'board_only', 'serve': '0.31.3', 'count': 1, 'held': '30'}])

    def test_work_the_restart_would_interrupt_still_refuses(self):
        for impact in ([{'k': 'bg', 'n': 1}], [{'k': 'turn', 'n': 1}], [{'k': 'ask', 'n': 1}], [{'k': 'friend', 'n': 1}],
                       [{'k': 'task', 'n': 1}], [{'k': 'bg', 'n': 1}, {'k': 'task_soon', 'n': 1}]):
            with self.subTest(impact=impact):
                service_recovery._BRIDGES.clear(), service_recovery._NOTED.clear()
                result, _, logged = self._wait(OldServe(impact=impact))
                self.assertEqual(result, 'timeout')
                self.assertEqual(logged, [(('upgrade_gate',), {'status': 'not_bridged', 'reason': 'impact'})])

    def test_unexplained_or_unseen_busy_still_refuses(self):
        cases = {'unseen_busy_no_board_work': (OldServe(tasks=0, maint_ready=False), 'board_empty'),
                 'generic_busy': (OldServe(generic=False), 'generic_busy'),
                 'turn': (OldServe(status={'agent_status': 'busy', 'asks': 0, 'task_running': None}), 'status_busy'),
                 'card': (OldServe(status={'agent_status': 'idle', 'asks': 1, 'task_running': None}), 'status_busy'),
                 'task': (OldServe(status={'agent_status': 'idle', 'asks': 0, 'task_running': 't1'}), 'status_busy'),
                 'full_list': (OldServe(tasks=32), 'board_full')}
        for name, (serve, code) in cases.items():
            with self.subTest(name):
                service_recovery._BRIDGES.clear(), service_recovery._NOTED.clear()
                result, _, logged = self._wait(serve)
                self.assertEqual(result, 'timeout')
                self.assertEqual(logged, [(('upgrade_gate',), {'status': 'not_bridged', 'reason': code})])

    def test_only_the_unattended_night_upgrade_of_this_version(self):
        for kw in ({'when': 'idle'}, {'hour': 14}, {'hour': 2}, {'phase': 'rollback'}, {'to': '9.9.9'}):
            with self.subTest(**kw):
                service_recovery._BRIDGES.clear()
                self.assertEqual(self._wait(OldServe(), **kw)[0], 'timeout')

    def test_r0102_serves_judge_for_themselves(self):
        for version in ('0.31.11', '0.31.12', '0.32.0', '0.31.3+local1', None):
            with self.subTest(version=version):
                service_recovery._BRIDGES.clear()
                self.assertEqual(self._wait(OldServe(version=version))[0], 'timeout')

    def test_a_broken_proof_restarts_the_hold(self):
        serve = OldServe()
        flips = iter([None] * 10 + [[{'k': 'bg', 'n': 1}]] + [None] * 100)
        real = OldServe.__call__

        def call(st, req, timeout):
            if req.get('cmd') == 'upgrade_impact':
                bad = next(flips)
                return {'ok': True, 'items': bad or []}
            return real(serve, st, req, timeout)
        result, waited, _ = self._wait(call)
        self.assertEqual(result, 'idle')
        self.assertGreaterEqual(waited, 50)     # ~20 s good, one interrupting sample, then a fresh 30 s hold

    def test_an_unanswered_sample_restarts_the_hold(self):
        from agentj.names import ServeBusy
        serve, calls = OldServe(), {'n': 0}

        def call(st, req, timeout):
            if req.get('cmd') == 'busy_list':
                calls['n'] += 1
                if calls['n'] == 8:
                    raise ServeBusy()
            return serve(st, req, timeout)
        result, waited, _ = self._wait(call)
        self.assertEqual(result, 'idle')
        self.assertGreaterEqual(waited, 44)     # 7 good samples (~14 s), no answer, then a fresh 30 s hold

    def test_proofs_far_apart_hold_again(self):
        bridge = service_recovery._Bridge(self.st)
        serve = OldServe()
        ask = lambda req: serve(self.st, req, 10)  # noqa: E731
        clock = Clock()
        from types import SimpleNamespace
        import time as real
        with patch.object(service_recovery, 'time', SimpleNamespace(monotonic=clock, time=real.time)):
            self.assertFalse(bridge.sample(ask))
            clock.sleep(service_recovery.BRIDGE_GAP + 1)
            self.assertFalse(bridge.sample(ask), 'an unobserved gap is no hold')
            clock.sleep(2)
            self.assertFalse(bridge.sample(ask))
            clock.sleep(29)
            self.assertTrue(bridge.sample(ask))
