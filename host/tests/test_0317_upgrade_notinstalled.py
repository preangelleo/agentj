"""vr-0316-notinstalled-1210 (co-bd5b27, st_IpT1v39PkuuXkbdSLEJo8A): 0.31.4 → 0.31.6 on a uv host without an installed
service failed with `doctor_failed · step: health · service: not_installed · failed checks: upgrade-restart`.

Cause: a failed restart record left in service-recovery.json / <unit dir>/<name>.recovery.json (written by
`service install --deferred` when there is no systemd — reason no_systemd — or left behind by `service uninstall`
after an earlier failed restart). With no installed service the updater only writes the marker, nothing ever clears
that record, and `agentj service start` cannot either where there is no service manager: every later upgrade failed
its health step. A restart record says nothing about a service that does not exist, so with no service installed (the
manager answered, outside the Agent fence, no legacy unit) the row is a warning. Fake HOME; systemctl is never run."""
import _hermetic  # noqa: F401
import json
from unittest.mock import patch
from agentj import doctor, fence, service, service_recovery as sr, update
from test_p142_update import Base

NO_SYSTEMD = {'kind': 'none', 'installed': False, 'active': 'no_systemctl'}
UNINSTALLED = {'kind': 'systemd', 'installed': False, 'active': 'inactive', 'enabled': 'not-found'}
NO_LEGACY = {'name': None, 'installed': False, 'active': None}


class NotInstalled(Base):
    def upgrade_rows(self):
        return doctor.run_upgrade(self.st)

    def restart_row(self, rows):
        return next(r for r in rows if r['id'] == 'upgrade-restart')

    def test_customer_shape_no_systemd_record_does_not_block_upgrade(self):
        # The real flow that wrote the customer's record: `service install --deferred` with no systemd user manager.
        sr.record(self.st, 'failed', '0.31.4', 'no_systemd', external=True)
        with patch.object(fence, 'syswhich', return_value=None):      # no systemctl: real service.status() → kind none
            self.assertEqual(service.status()['kind'], 'none')
            rows = self.upgrade_rows()
        row = self.restart_row(rows)
        self.assertEqual(row['status'], 'warn')
        self.assertIn('没有安装后台服务', row['summary'])
        self.assertIn('no background service is installed', row['summary'])
        self.assertNotIn('upgrade-restart', update.upgrade_blockers(rows)[0])

    def test_record_left_by_uninstall_after_failed_restart(self):
        for status, reason in (('failed', 'maintenance_busy'), ('rolled_back', 'rolled_back'), ('pending', None)):
            with self.subTest(status=status):
                sr.record(self.st, status, '0.31.4', reason)
                if status == 'pending':      # an in-flight record counts as a failure after 90 s
                    rec = sr.read(self.st); rec['at'] -= 600
                    self.st.write_private(self.st.root / sr.RECORD, json.dumps(rec).encode())
                with patch.object(service, 'status', return_value=UNINSTALLED), \
                        patch.object(service, 'legacy_status', return_value=NO_LEGACY):
                    rows = self.upgrade_rows()
                self.assertEqual(self.restart_row(rows)['status'], 'warn')
                self.assertFalse(update.upgrade_blockers(rows)[0])

    def test_full_doctor_row_is_warning_too(self):
        sr.record(self.st, 'failed', '0.31.4', 'no_systemd')
        with patch.object(service, 'legacy_status', return_value=NO_LEGACY):
            self.assertEqual(doctor.check_upgrade_restart(self.st, NO_SYSTEMD)['status'], 'warn')

    def test_installed_or_unknown_service_still_fails(self):
        sr.record(self.st, 'failed', '0.31.4', 'launch_failed')
        cases = {
            'installed, inactive': ({'kind': 'systemd', 'installed': True, 'active': 'failed'}, NO_LEGACY, False),
            'manager unreadable (fenced doctor)': ({'kind': 'unknown', 'installed': False}, NO_LEGACY, False),
            'no installed key (older callers)': ({'active': 'failed'}, NO_LEGACY, False),
            'legacy unit still installed': (UNINSTALLED, {'name': 'old', 'installed': True, 'active': 'failed'}, False),
            'service name unusable': ({'kind': 'none', 'name': None, 'installed': False, 'active': 'bad_name'}, NO_LEGACY, False),
            'inside the Agent fence': (NO_SYSTEMD, NO_LEGACY, True),
        }
        for label, (svc, legacy, fenced) in cases.items():
            with self.subTest(label), patch.object(service, 'legacy_status', return_value=legacy), \
                    patch.object(fence, 'inside', return_value=fenced):
                self.assertEqual(doctor.check_upgrade_restart(self.st, svc)['status'], 'fail')

    def test_legacy_status_error_keeps_the_failure(self):
        sr.record(self.st, 'failed', '0.31.4', 'no_systemd')
        with patch.object(service, 'legacy_status', side_effect=OSError('unreadable')):
            self.assertEqual(doctor.check_upgrade_restart(self.st, NO_SYSTEMD)['status'], 'fail')

    def test_no_record_no_row(self):
        with patch.object(service, 'legacy_status', return_value=NO_LEGACY):
            self.assertIsNone(doctor.check_upgrade_restart(self.st, NO_SYSTEMD))


if __name__ == '__main__':
    import unittest
    unittest.main()
