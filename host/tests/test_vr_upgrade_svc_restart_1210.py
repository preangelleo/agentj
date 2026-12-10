"""vr-upgrade-svc-restart-1210 (ticket st_3iACt, paid macOS host, 0.31.3 → 0.31.4 rolled back at the service step).

The fingerprint: the upgrade's restart was refused (maintenance_busy: the 0.31.3 maintenance gate never saw the host idle),
the rollback's restart was refused the same way ten minutes later (failure_at → report = 620 s = READY_LIMIT + reinstall),
and the report only said ValueError. Secondary: a damaged LaunchAgent plist must not stop `service install`."""
import _hermetic  # noqa: F401
from contextlib import ExitStack
import os
from pathlib import Path
import plistlib
import subprocess
from unittest.mock import patch

from agentj import __version__, auto_update, service, service_recovery, upgrade_diag
import unittest
from test_p277_upgrade_diag import _Env, NEW
import test_p397_upgrade_recovery as p397


class LaunchAgent(_Env):
    def _restart(self, damaged=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(service, 'platform', return_value='macos'))
            stack.enter_context(patch.dict(os.environ, {'AGENTJ_MACAPP': 'off'}))
            for name in ('require_maintenance', 'stays_up', 'cleanup_job', 'restart_siblings'):
                stack.enter_context(patch.object(service_recovery, name))
            stack.enter_context(patch.object(service_recovery, 'wait_ready', return_value='idle'))
            stack.enter_context(patch.object(service_recovery, 'process_version', return_value=__version__))
            for name in ('_register_pair_protocol', '_browser_note', '_rescue_note'):
                stack.enter_context(patch.object(service, name))
            stack.enter_context(patch.object(service, 'launchd_disabled', return_value=False))
            bootstrap = stack.enter_context(patch.object(service, '_bootstrap', return_value=subprocess.CompletedProcess([], 0)))
            plist = Path(service.plist_path(service.name()))
            plist.parent.mkdir(parents=True, exist_ok=True)
            plist.write_bytes(damaged if damaged is not None else service.plist_bytes(
                service.name(), service.agentj_argv(), {'PATH': '/usr/bin'}, '/dev/null'))
            original = plist.read_bytes()
            if damaged is None:
                self.assertEqual(service.installed_environment(service.name()), {'PATH': '/usr/bin'})
            rc = service_recovery.run(self.st, __version__)
            receipt = service_recovery.read(self.st)
            self.assertEqual((rc, receipt['status']), (0, 'ok'), receipt)
            bootstrap.assert_called_once_with(service.name(), str(plist))
            self.assertNotEqual(plist.read_bytes(), original)
            self.assertEqual(plistlib.loads(plist.read_bytes())['Label'], service.name())

    def test_valid_plist_still_installs(self):
        self._restart()

    def test_rebuilds_malformed_xml_or_wrong_plist_shape(self):
        for damaged in (b'<plist><dict></plist>', plistlib.dumps(['old-setting']),
                        plistlib.dumps({'EnvironmentVariables': ['old-setting']})):
            with self.subTest(damaged=damaged):
                self._restart(damaged)


class BusyHostUpgrade(_Env):
    """auto_update.run with the restart gate refusing every restart (a host that stays busy for the whole night)."""
    prepare = p397.Worker.prepare

    def _run(self, live_version):
        self.prepare('installed')
        deferred = []

        def run(argv):
            if '--version' in argv:
                version = __version__ if auto_update.read(self.st, auto_update.JOB)['phase'] == 'rollback' else NEW
                return subprocess.CompletedProcess(argv, 0, f'agentj {version}', '')
            if '--deferred' in argv:
                deferred.append(argv[-1])
                busy = argv[-1] == NEW or live_version is not None   # the old serve keeps running: still busy
                service_recovery.record(self.st, 'failed' if busy else 'ok', argv[-1], 'maintenance_busy' if busy else None)
            elif 'doctor' in argv:
                return subprocess.CompletedProcess(argv, 0, '{"checks":[{"id":"version","status":"ok"}]}', '')
            return subprocess.CompletedProcess(argv, 0, '', '')

        with patch.object(service, 'status', return_value={'active': 'inactive'}), \
                patch.object(service_recovery, 'process_version', return_value=live_version):
            result = auto_update.run(self.st, runner=run)
        return result, deferred, upgrade_diag.read(self.st)

    def test_refused_restart_rolls_back_without_a_second_wait(self):
        result, deferred, last = self._run(live_version=__version__)
        self.assertEqual(result['result'], 'rolled_back')
        # the previous version's own worker still rewrites the service definition and restarts once idle, but the
        # rollback does not wait for the same busy host to refuse again
        self.assertEqual(deferred, [NEW, __version__])
        self.assertNotIn('rollback_failure', last, last)
        self.assertEqual(last['detail'], 'maintenance_busy')
        self.assertNotIn('detail', upgrade_diag.heartbeat_field(self.st))
        for lang, words in (('en', 'stayed busy'), ('zh', '一直有任务在运行')):
            text = auto_update.notice(result, lang)
            self.assertIn(words, text)
            self.assertIn('/update', text)
        # later, idle: the previous version's worker restarts the service — completing the rollback, not an upgrade
        from agentj import update
        with patch.object(service_recovery, 'stays_up'), patch.object(service_recovery, 'restart_siblings'), \
                patch.object(service_recovery, 'process_version', return_value=__version__):
            self.assertEqual(service_recovery.run(self.st, __version__, install=lambda st: None, ready=lambda st: 'idle'), 0)
        self.assertIsNone(update.take_marker(self.st), 'no "upgraded to the previous version" receipt')

    def test_rollback_still_restarts_when_the_old_service_is_gone(self):
        result, deferred, last = self._run(live_version=None)
        self.assertEqual(result['result'], 'rolled_back')
        self.assertEqual(deferred, [NEW, __version__])
        self.assertNotIn('rollback_failure', last, last)

    def test_unknown_receipt_reason_is_a_closed_code(self):
        self.assertEqual(upgrade_diag.restart_code('ExpatError'), 'restart_worker_failed')
        self.assertEqual(upgrade_diag.restart_code(['x']), 'restart_worker_failed')
        self.assertEqual(upgrade_diag.restart_code('maintenance_busy'), 'maintenance_busy')


class InstallGate(unittest.TestCase):
    """The unattended install starts only when the restart gate would let it finish."""

    def test_install_waits_for_the_restart_gate(self):
        host = object()
        for busy, impact, maintenance, ready in ((False, [], True, True), (False, [], False, False),
                                                 (True, [], True, False), (False, [{'k': 'task'}], True, False)):
            with self.subTest(busy=busy, impact=impact, maintenance=maintenance), \
                    patch.object(auto_update, 'busy', return_value=busy), \
                    patch.object(auto_update, 'impact', return_value=impact), \
                    patch.object(auto_update, 'maintenance_ready', return_value=maintenance):
                self.assertIs(bool(auto_update.install_ready(host)), ready)

    def test_both_serve_gates_use_it(self):
        source = (Path(auto_update.__file__).parent / 'serve.py').read_text()
        self.assertEqual(source.count('auto_update.install_ready(self)'), 2)
