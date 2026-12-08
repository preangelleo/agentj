"""Exercise nightly and phone upgrades without the owner's shell PATH."""
import _hermetic  # noqa: F401
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import test_p83_auto_update
from agentj import __version__, auto_update, fence, phone_update, service, state_paths, update, upgrade_uv, upgrade_wheels
from agentj.state import State


TARGET = '9.31.3'
MINIMAL_PATH = '/usr/bin:/bin:/usr/sbin:/sbin'


class DaemonUpdateTools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.st = State(self.home / 'state')
        self.st.init()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            'HOME': str(self.home), 'PATH': MINIMAL_PATH,
            'AGENTJ_OWNER_PATH': f'{self.home}/.local/bin:/opt/homebrew/bin:{MINIMAL_PATH}',
            'AGENTJ_STATE_DIR': str(self.st.root), 'XDG_CONFIG_HOME': str(self.home / 'config'),
            'XDG_CACHE_HOME': str(self.home / 'cache'),
        }))
        self.stack.enter_context(patch.object(state_paths, 'account_home', return_value=str(self.home)))
        self.stack.enter_context(patch.object(fence, 'syswhich', return_value=None))
        self.stack.enter_context(patch.object(update, 'install_kind', return_value={
            'kind': 'uv', 'where': str(self.home / 'tools' / 'agentj'), 'legacy': False,
        }))
        self.stack.enter_context(patch.object(update, 'writable', return_value=True))
        self.stack.enter_context(patch.object(update, 'new_argv', return_value=['fixture-cli']))
        self.stack.enter_context(patch.object(update, 'fetch_latest', return_value=(TARGET, 'ok')))
        self.stack.enter_context(patch.object(auto_update, 'enabled', return_value=True))
        self.stack.enter_context(patch('agentj.service_recovery.cleanup_job'))
        self.stack.enter_context(patch.object(upgrade_wheels, 'lock_for', return_value=None))
        self.stack.enter_context(patch('agentj.upgrade_diag.after_failure'))

        self.runtime_marker = self.home / 'runtime-ran'
        self.untrusted_marker = self.home / 'untrusted-ran'
        self.seed = self.home / '.local' / 'bin' / 'uv'
        self.seed.parent.mkdir(parents=True)
        self.seed.write_text(f'#!/bin/sh\ntouch "{self.untrusted_marker}"\n')
        self.seed.chmod(0o700)
        self.runtime = f'#!/bin/sh\ntouch "{self.runtime_marker}"\n'.encode()
        body, digest, signature, keys = test_p83_auto_update.Artifacts.signed(self, TARGET)
        self.wheel_response = body, digest.encode(), signature.encode()
        self.stack.enter_context(patch.object(auto_update.minisign, 'keyring', return_value=keys))
        self.old = self.st.root / f'agentj-{__version__}-py3-none-any.whl'
        self.old.write_bytes(b'previous wheel')
        self.old.with_suffix('.verified.json').write_text(json.dumps({
            'sha256': hashlib.sha256(self.old.read_bytes()).hexdigest(), 'signed': False,
        }))
        self.installed = __version__
        self.fail_first_install = False
        self.install_calls = []
        self.runtime_download = None

    def runtime_archive(self, operating_system, archive_code=None):
        target = 'aarch64-apple-darwin' if operating_system == 'Darwin' else 'x86_64-unknown-linux-gnu'
        machine = 'arm64' if operating_system == 'Darwin' else 'x86_64'
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode='w:gz') as out:
            code = self.runtime if archive_code is None else archive_code
            member = tarfile.TarInfo(f'uv-{target}/uv')
            member.size = len(code)
            out.addfile(member, io.BytesIO(code))
        blob = archive.getvalue()
        self.stack.enter_context(patch.object(upgrade_uv.platform, 'system', return_value=operating_system))
        self.stack.enter_context(patch.object(upgrade_uv.platform, 'machine', return_value=machine))
        pin = hashlib.sha256(blob).hexdigest(), hashlib.sha256(self.runtime).hexdigest()
        self.stack.enter_context(patch.dict(upgrade_uv.PINS, {target: pin}))
        self.runtime_download = self.stack.enter_context(patch.object(
            update, 'open_download', side_effect=lambda request, *, timeout: io.BytesIO(blob)))
        return self.st.root / 'install-artifacts' / 'upgrade-runtime' / f'uv-{pin[1]}'

    def cache(self, store, version, *, require_signature=True):
        if not require_signature:
            self.assertEqual(version, __version__)
            return self.old
        body, digest, signature = self.wheel_response
        def fetch(url, limit):
            return digest if url.endswith('.sha256') else signature if url.endswith('.minisig') else body
        return auto_update.cached_wheel(store, version, fetch=fetch)

    def runner(self, argv, **kwargs):
        if '--version' in argv:
            return subprocess.CompletedProcess(argv, 0, f'agentj {self.installed}', '')
        if 'doctor' in argv:
            return subprocess.CompletedProcess(argv, 0, '{"checks":[{"id":"main-core","status":"ok"}]}', '')
        self.assertEqual(argv[0], str(self.expected_runtime))
        self.assertTrue(Path(argv[0]).is_absolute())
        wheel = next(Path(arg) for arg in argv[1:] if arg.endswith('.whl'))
        self.assertEqual(wheel.parent, self.st.root / 'install-artifacts')
        version = TARGET if wheel.name == auto_update.artifact_name(TARGET) else __version__
        self.install_calls.append(version)
        res = subprocess.run(argv, capture_output=True, text=True, check=True)
        self.installed = version
        if self.fail_first_install and version == TARGET:
            return subprocess.CompletedProcess(argv, 1, '', 'fixture installer failure')
        return res

    def run_nightly(self):
        restart = Mock()
        result = auto_update.run(self.st, cache=self.cache, runner=self.runner, restart=restart)
        if result and result['result'] == 'ok':
            restart.assert_called_once_with(TARGET)
        elif result and result['result'] == 'rolled_back':
            restart.assert_called_once_with(__version__)
        else:
            restart.assert_not_called()
        return result

    def run_phone(self):
        restart = Mock()
        with patch.object(update, 'verified_wheel', side_effect=lambda to: self.cache(self.st, to)), \
                patch.object(update, 'rollback_wheel', return_value=self.old), \
                patch.object(update, '_pre_snapshot'), patch('agentj.doctor.run', return_value=[]):
            def apply(st, **kwargs):
                return update.apply(st, **{**kwargs, 'run': self.runner}, fenced=False)
            phone_update.run(self.st, apply_fn=apply, restart_fn=restart)
        result = json.loads((self.st.root / phone_update.RESULT).read_text())
        if result['result'] == 'ok':
            restart.assert_called_once_with()
        else:
            restart.assert_not_called()
        return result

    def test_daemon_check_finds_the_version_without_resolving_uv(self):
        with patch.object(update, 'installer_binary', wraps=update.installer_binary) as installer:
            self.assertEqual(update.check()['status'], 'newer')
        installer.assert_not_called()

    def test_launchd_nightly_uses_verified_runtime_with_minimal_path(self):
        self.expected_runtime = self.runtime_archive('Darwin')
        result = self.run_nightly()
        self.assertEqual((result['result'], result['reason']), ('ok', 'upgraded'), result)
        self.runtime_download.assert_called_once()
        self.assertTrue(self.runtime_marker.is_file())
        self.assertFalse(self.untrusted_marker.is_file())

    def test_systemd_phone_uses_verified_runtime_with_minimal_path(self):
        self.expected_runtime = self.runtime_archive('Linux')
        result = self.run_phone()
        self.assertEqual((result['result'], result['reason']), ('ok', 'upgraded'), result)
        self.runtime_download.assert_called_once()
        self.assertTrue(self.runtime_marker.is_file())
        self.assertFalse(self.untrusted_marker.is_file())

    def test_wsl_systemd_reuses_absolute_verified_runtime(self):
        self.expected_runtime = self.runtime_archive('Linux')
        self.expected_runtime.parent.mkdir(mode=0o700, parents=True)
        self.expected_runtime.parent.parent.chmod(0o700)
        self.expected_runtime.write_bytes(self.runtime)
        self.expected_runtime.chmod(0o500)
        with patch.object(service, 'is_wsl', return_value=True):
            result = self.run_nightly()
        self.assertEqual((result['result'], result['reason']), ('ok', 'upgraded'), result)
        self.runtime_download.assert_not_called()
        self.assertTrue(self.runtime_marker.is_file())
        self.assertFalse(self.untrusted_marker.is_file())

    def test_daemon_rollback_uses_the_same_absolute_verified_uv(self):
        self.expected_runtime = self.runtime_archive('Darwin')
        self.fail_first_install = True
        with patch.object(service, 'status', return_value={'active': 'inactive'}):
            result = self.run_nightly()
        self.assertEqual(result['result'], 'rolled_back', result)
        self.assertEqual(self.install_calls, [TARGET, __version__])
        self.runtime_download.assert_called_once()
        self.assertFalse(self.untrusted_marker.is_file())

    def test_missing_uv_only_repaired_for_sealed_private_install(self):
        runner = Mock()
        cmd = ['', 'tool', 'install', '/fixture.whl']
        self.expected_runtime = self.runtime_archive('Linux')
        for store, sealed in ((None, True), (self.st.root, False)):
            with self.subTest(store=store, sealed=sealed):
                rc, _, fields = update.install_step(runner, cmd, Mock(), {}, TARGET, store, sealed=sealed)
                self.assertEqual((rc, fields['reason']), (1, 'installer_missing'))
                self.assertTrue(fields['_untouched'])
        runner.assert_not_called()
        self.runtime_download.assert_not_called()

    def test_checkout_resolves_git_from_fixed_directories_when_path_lacks_it(self):
        if not shutil.which('git', path=update.INSTALLER_PATH):
            self.skipTest('requires git in a standard system directory')
        with patch.dict(os.environ, {'PATH': str(self.home / 'empty-bin')}), \
                patch.object(fence, 'serving', return_value=False):
            command = update.commands({'kind': 'checkout', 'where': '/owner/repo'})[0]
        self.assertTrue(Path(command[0]).is_absolute())
        self.assertEqual(command[1:], ['-C', '/owner/repo', 'pull', '--ff-only'])
        self.assertEqual(subprocess.run([command[0], '--version'], capture_output=True).returncode, 0)

    def test_invalid_runtime_cannot_reach_the_installer(self):
        self.expected_runtime = self.runtime_archive('Darwin', self.seed.read_bytes())
        result = self.run_phone()
        self.assertEqual((result['result'], result['reason'], result['step'], result['phase']),
                         ('failed', 'install_artifact_changed', 'install', 'prepared'), result)
        self.runtime_download.assert_called_once()
        self.assertFalse(self.untrusted_marker.is_file())
        self.assertFalse(self.expected_runtime.exists())

    def test_bad_wheel_is_refused_before_runtime_download(self):
        self.expected_runtime = self.runtime_archive('Linux')
        body, digest, _ = self.wheel_response
        self.wheel_response = body, digest, b'bad signature'
        result = self.run_phone()
        self.assertEqual((result['result'], result['reason']), ('failed', 'signature_or_hash_mismatch'), result)
        self.runtime_download.assert_not_called()
        self.assertFalse(self.runtime_marker.is_file())
        self.assertFalse(self.untrusted_marker.is_file())
