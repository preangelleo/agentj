"""upgrade-uv-hotfix-1209: from 0.31.1 (SECURITY-1205 r3, faa173274e) serve and its upgrade jobs run only the pinned uv in
the hidden state folder or a root-owned system copy. A host whose only uv was the owner's ~/.local/bin/uv (the standard
install) had neither: 0.31.1/0.31.2 failed already at the version check (update.check → command_text → installer_binary →
FileNotFoundError('verified uv unavailable')), /update said 「主机未能启动后台升级任务」, every nightly run ended at
download with FileNotFoundError.

Pinned here, in the service environment (AGENTJ_OWNER_PATH set, minimal PATH, no root-owned uv, no repair seed, the
owner's own ~/.local/bin/uv present and never executed):
- the whole nightly upgrade succeeds with the pinned uv fetched into <state>/install-artifacts/upgrade-runtime;
- installer_binary('uv', fetch=True) downloads and checks both pins; without fetch it stays offline (serve loop);
- rollback / repair / local installs (ready_install_commands) fetch the pinned uv instead of raising;
- an archive or binary that does not match the pins is refused, nothing is kept, the owner's uv never runs;
- the recovery hint never downloads.
The FakeDownload fixture serves agentj.app/dl bytes; nothing reaches the network or the real HOME."""
import _hermetic  # noqa: F401
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_0313_daemon_update_tools as daemon
from agentj import auto_update, update, upgrade_uv


class ServiceWithOwnerUvOnly(unittest.TestCase):
    """daemon.DaemonUpdateTools' fixture: service env, ~/.local/bin/uv = the owner's uv (a marker script), no system uv."""
    setUp = daemon.DaemonUpdateTools.setUp
    runtime_archive = daemon.DaemonUpdateTools.runtime_archive
    cache = daemon.DaemonUpdateTools.cache
    runner = daemon.DaemonUpdateTools.runner
    run_nightly = daemon.DaemonUpdateTools.run_nightly

    def hidden(self):
        return self.st.root / 'install-artifacts' / 'upgrade-runtime'

    def serve_runtime(self, operating_system='Linux', code=None):
        self.expected_runtime = self.runtime_archive(operating_system, code)
        return self.expected_runtime

    def test_full_nightly_upgrade_fetches_pinned_uv(self):
        # 0.31.1/0.31.2 stopped at the version check; the real check (no patched installer) must not need uv at all
        runtime = self.serve_runtime('Darwin')
        with patch.object(update, 'installer_binary', wraps=update.installer_binary) as resolve:
            self.assertEqual(update.check()['status'], 'newer')
            resolve.assert_not_called()
        result = self.run_nightly()
        self.assertEqual((result['result'], result['reason']), ('ok', 'upgraded'), result)
        self.assertEqual(self.install_calls, [daemon.TARGET])
        self.assertTrue(runtime.is_file())
        self.assertEqual(os.path.dirname(runtime), str(self.hidden()))
        self.assertTrue(self.runtime_marker.is_file())
        self.assertFalse(self.untrusted_marker.is_file())

    def test_installer_binary_fetches_only_when_asked(self):
        runtime = self.serve_runtime()
        with self.assertRaises(FileNotFoundError) as offline:
            update.installer_binary('uv')             # the serve loop: never a download
        self.assertEqual(getattr(offline.exception, 'program', None), 'uv')
        self.runtime_download.assert_not_called()
        got = update.installer_binary('uv', fetch=True)
        self.assertEqual(got, str(runtime))
        self.assertEqual(Path(got).read_bytes(), self.runtime)
        self.assertEqual(Path(got).stat().st_mode & 0o777, 0o500)
        self.runtime_download.assert_called_once()
        self.assertEqual(update.installer_binary('uv'), got)   # now offline too, no second download
        self.runtime_download.assert_called_once()
        first = self.runtime_download.call_args.args[0].full_url
        self.assertEqual(first, 'https://agentj.app/dl/uv-x86_64-unknown-linux-gnu.tar.gz')
        self.assertFalse(self.untrusted_marker.is_file())

    def test_rollback_and_repair_commands_get_the_pinned_uv(self):
        runtime = self.serve_runtime()
        info = update.install_kind()
        wheel = self.st.root / 'fixture.whl'
        # 评审纠正 #1: offline unless the caller is an upgrade worker / the explicit repair (serve-thread rollbacks stay offline)
        for offline in (lambda: auto_update.ready_install_commands(info, wheel),
                        lambda: auto_update.recovery_commands(info, wheel)):
            with self.assertRaises(FileNotFoundError):
                offline()
        self.runtime_download.assert_not_called()
        cmds = auto_update.ready_install_commands(info, wheel, fetch=True)
        self.assertEqual(cmds[0][0], str(runtime))
        self.assertEqual(cmds[0][1:4], ['tool', 'install', '--force'])
        self.assertEqual(cmds[0].env, auto_update.install_env(info))
        rec = auto_update.recovery_commands(info, wheel)          # now offline finds the kept copy
        self.assertEqual(rec[0][0], str(runtime))
        self.runtime_download.assert_called_once()

    def test_fetch_uses_the_callers_lease_bound_retry(self):
        # 评审纠正 #2: the worker's PreparationRetry (lease-bound) is used, never a fresh unbounded one
        runtime = self.serve_runtime()
        calls = []

        class Lease(_OneShot):
            def call(self, operation, timeout, *, phase='resolve', step=None):
                calls.append((phase, step))
                return operation(timeout)
        with patch('agentj.upgrade_wheels.PreparationRetry', side_effect=AssertionError('fresh retry')):
            got = auto_update.ready_install_commands(update.install_kind(), self.st.root / 'x.whl', fetch=True,
                                                     retry=Lease())
        self.assertEqual(got[0][0], str(runtime))
        self.assertEqual(calls, [('download', 'runtime')])

    def test_recovery_hint_never_downloads(self):
        self.serve_runtime()
        with self.assertRaises(FileNotFoundError):
            auto_update.ready_install_commands(update.install_kind(), self.st.root / 'x.whl', fetch=False)
        with patch('agentj.credential_revoke.require_compatible_version'):
            self.assertEqual(update.recover_of(update.install_kind(), str(self.old), 'failed', st=self.st), {})
        self.runtime_download.assert_not_called()

    def test_archive_off_pin_is_refused_and_nothing_kept(self):
        from agentj.upgrade_wheels import PreparationFailure
        runtime = self.serve_runtime()
        target = 'x86_64-unknown-linux-gnu'
        archive_pin, binary_pin = upgrade_uv.PINS[target]
        for pins in (('0' * 64, binary_pin), (archive_pin, '0' * 64)):
            with self.subTest(pins=pins), patch.dict(upgrade_uv.PINS, {target: pins}):
                with self.assertRaises(PreparationFailure) as caught:
                    update.installer_binary('uv', fetch=True)
                # 评审纠正 #3: a changed file keeps its own reason (never "uv missing")
                self.assertEqual(str(caught.exception), 'install_artifact_changed')
                self.assertIn(str(caught.exception), auto_update.fixed_reasons())
                self.assertEqual([p.name for p in self.hidden().iterdir()], [])
        self.assertFalse(runtime.exists())
        self.assertFalse(self.untrusted_marker.is_file())
        self.assertFalse(self.runtime_marker.is_file())

    def test_owner_uv_of_the_pinned_bytes_is_adopted_offline(self):
        # the self-rescue: the Agent places the verified uv in ~/.local/share/agentj/upgrade-bin/uv; serve adopts its
        # own copy without any download (0.31.1–0.31.3 hosts take the same seed)
        runtime = self.serve_runtime()
        seed = self.home / '.local/share/agentj/upgrade-bin/uv'
        seed.parent.mkdir(parents=True)
        seed.write_bytes(self.runtime)
        seed.chmod(0o755)
        self.assertEqual(update.installer_binary('uv'), str(runtime))
        self.runtime_download.assert_not_called()
        self.assertNotEqual(os.path.realpath(runtime), os.path.realpath(seed))

    def test_download_failure_keeps_its_reason(self):
        from agentj.upgrade_wheels import PreparationFailure
        self.serve_runtime()
        self.runtime_download.side_effect = OSError(101, 'Network is unreachable')
        with self.assertRaises(PreparationFailure) as caught:
            update.installer_binary('uv', fetch=True, retry=_OneShot())
        self.assertEqual(str(caught.exception), 'dependency_download_failed')   # 评审纠正 #3: network, not "missing"
        self.assertIn(str(caught.exception), auto_update.fixed_reasons())

    def test_growing_seed_is_not_adopted(self):
        # 评审纠正 #4: the copy reads at most the size it checked; a seed that grows meanwhile is not taken
        runtime = self.serve_runtime()
        self.seed.unlink()                       # only the growing seed is read in this case
        seed = self.home / '.local/share/agentj/upgrade-bin/uv'
        seed.parent.mkdir(parents=True)
        seed.write_bytes(self.runtime + b'#appended by an Agent')
        real = os.fstat

        def shrunk(fd):
            info = real(fd)
            return os.stat_result((*info[:6], info.st_size - len(b'#appended by an Agent'), *info[7:]))
        read = []
        real_fdopen = os.fdopen

        def counted(fd, *a, **k):
            stream = real_fdopen(fd, *a, **k)
            raw_read = stream.read

            def read_some(n=-1):
                data = raw_read(n)
                read.append(len(data))
                return data
            stream.read = read_some
            return stream
        with patch.object(upgrade_uv.os, 'fstat', shrunk), patch.object(upgrade_uv.os, 'fdopen', counted):
            self.assertIsNone(upgrade_uv.serve_uv(self.st.root))
        self.assertLessEqual(sum(read), len(self.runtime) + 1)     # never the appended tail
        self.assertFalse(runtime.exists())
        self.runtime_download.assert_not_called()


class _OneShot:
    """A PreparationRetry with no retries: the failure of the first attempt is the result."""
    def call(self, operation, timeout, *, phase='resolve', step=None):
        return operation(timeout)


if __name__ == '__main__':
    unittest.main()
