"""Exercise the rollback cache miss before the target GET, and actual downloader failures."""
import _hermetic  # noqa: F401
import base64
import hashlib
import http.client
import importlib.metadata
import io
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import Mock, patch

from agentj import auto_update as au, update, upgrade_diag as diag, upgrade_owner
from agentj.state import State


class Preparation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.st = State(self.root / 'state')
        self.st.init(relay='ws://127.0.0.1:1')
        self.runner = Mock()
        self.target = '99.0.0'

    def worker(self, cache):
        with patch.object(update, 'install_kind', return_value={'kind': 'uv', 'where': str(self.root)}), \
                patch.object(update, 'new_argv', return_value=['fixture']), \
                patch.object(upgrade_owner, 'blocked', return_value=False), patch.object(diag, 'after_failure'):
            res = au.run(self.st, check_fn=lambda: {'status': 'newer', 'latest': self.target},
                         runner=self.runner, restart=Mock(), cache=cache)
        self.runner.assert_not_called()
        self.assertEqual(res['result'], 'failed')
        self.assertEqual(diag.read(self.st)['reason'], res['reason'])
        return res

    def test_cold_rollback_distinguishes_all_three_local_errors_before_network(self):
        meta = self.root / f'agentj-{au.__version__}.dist-info'
        meta.mkdir()
        pkg = self.root / 'agentj'
        pkg.mkdir()
        (pkg / '__init__.py').write_bytes(b'changed')
        for code, version, record in (
                ('installed_record_mismatch', au.__version__, 'agentj/__init__.py,sha256=wrong,7'),
                ('installed_record_missing', au.__version__, ''),
                ('rollback_version_mismatch', '0.1.0', '')):
            with self.subTest(code=code):
                (meta / 'METADATA').write_text(f'Name: agentj\nVersion: {version}\n')
                (meta / 'RECORD').write_text(record)
                fetch = Mock(side_effect=AssertionError('no download'))
                def cache(*args, **kw):
                    return au.cached_wheel(*args, **kw, fetch=fetch)
                with patch.object(importlib.metadata, 'distribution', return_value=importlib.metadata.PathDistribution(meta)):
                    res = self.worker(cache)
                fetch.assert_not_called()
                self.assertEqual((res['artifact_stage'], res['cache_status']), ('cache', 'miss'))
                self.assertEqual((res['reason'], res['subreason']), ('rollback_prepare_failed', code))
                self.assertEqual(res['detail'], 'ValueError: ' + code)
                self.assertIn('subreason: ' + code, diag.metadata_body(res))
                self.assertIn('回滚', au.notice(res))
                self.assertIn('rollback', au.notice(res, 'en'))

    def test_unexpected_error_stays_private_in_worker_and_cli(self):
        hidden = 'private/path'
        during_parse = ValueError(hidden)
        during_parse.artifact_diagnostic = {'artifact_stage': 'signature', 'subreason': 'signature_invalid'}
        for exc in (ValueError(hidden), RuntimeError(hidden), KeyError(hidden), during_parse):
            with self.subTest(exc=type(exc).__name__):
                res = self.worker(Mock(side_effect=exc))
                self.assertEqual((res['reason'], res['subreason']), ('upgrade_internal_error', 'internal_error'))
                self.assertIn('reason: upgrade_internal_error', diag.metadata_body(res))
                self.assertNotIn(hidden, diag.body(res))
                self.assertNotIn('签名', au.notice(res))
                self.assertTrue(diag.install_unchanged({'reason': res['reason']}))
        with patch.object(update, 'install_kind', return_value={'kind': 'uv', 'where': str(self.root)}), \
                patch.object(update, 'writable', return_value=True), patch.object(upgrade_owner, 'blocked', return_value=False):
            res = update.apply(self.st, check_fn=lambda: {'status': 'newer', 'latest': self.target},
                               run=self.runner, plan_fn=Mock(side_effect=ValueError(hidden)), svc_on=False)
        self.runner.assert_not_called()
        self.assertEqual(res['reason'], 'upgrade_internal_error')
        self.assertIn('内部错误', update.result_block(res))
        self.assertNotIn(hidden, update.result_block(res))

    def test_cold_target_transport_and_revalidation(self):
        for case, error, reads, reason, subreason, stage in (
                ('short', http.client.IncompleteRead, 3, 'download_failed', 'truncated', 'wheel'),
                ('html', ValueError, 4, 'signature_or_hash_mismatch', 'hash_mismatch', 'sha256'),
                ('403', urllib.error.HTTPError, 1, 'download_failed', 'http_error', 'wheel'),
                ('timeout', TimeoutError, 3, 'download_failed', 'timeout', 'wheel'),
                ('wrapped', urllib.error.URLError, 3, 'download_failed', 'timeout', 'wheel')):
            with self.subTest(case=case):
                def opener(req, *, timeout):
                    if case == '403':
                        raise urllib.error.HTTPError(req.full_url, 403, 'forbidden', {}, None)
                    if case == 'timeout':
                        raise TimeoutError()
                    if case == 'wrapped':
                        raise urllib.error.URLError(TimeoutError())
                    body = b'0' * 64 if '.sha256' in req.full_url else b'<html>landing page</html>'
                    answer = io.BytesIO(body)
                    answer.headers = {'Content-Length': str(len(body) + (case == 'short'))}
                    return answer
                get = Mock(side_effect=opener)
                def fetch(url, limit):
                    return au.download(url, limit, opener=get, sleep=lambda _: None)
                with self.assertRaises(error) as caught:
                    au.cached_wheel(self.st, self.target, fetch=fetch)
                exc = caught.exception
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                self.assertEqual(get.call_count, reads)
                fields = diag.plan_fields(exc)
                self.assertEqual((diag.plan_reason(exc), fields['subreason'], fields['artifact_stage']),
                                 (reason, subreason, stage))
                self.assertEqual(fields['cache_status'], 'miss')
                self.assertFalse((self.st.root / 'upgrade-cache').exists())

    def test_repaired_record_allows_cold_signed_target_before_install(self):
        from test_p83_auto_update import Artifacts
        old, target = '0.31.23', '0.32.0'
        meta = self.root / f'agentj-{old}.dist-info'
        meta.mkdir()
        (meta / 'METADATA').write_text(f'Name: agentj\nVersion: {old}\n')
        (self.root / 'agentj').mkdir()
        (self.root / 'agentj/__init__.py').write_bytes(b'clean')
        value = base64.urlsafe_b64encode(hashlib.sha256(b'clean').digest()).decode().rstrip('=')
        (meta / 'RECORD').write_text(f'agentj/__init__.py,sha256={value},5\n')
        body, digest, signature, keys = Artifacts().signed(target)
        files = {'whl': body, 'sha256': digest.encode(), 'minisig': signature.encode()}
        reads = []

        def fetch(url, limit):
            reads.append(url)
            return files[url.rsplit('.', 1)[1]]

        def cache(*args, **kw):
            return au.cached_wheel(*args, **kw, fetch=fetch)

        with patch.object(au, '__version__', old), patch.object(au.minisign, 'keyring', return_value=keys), \
                patch.object(importlib.metadata, 'distribution', return_value=importlib.metadata.PathDistribution(meta)), \
                patch.object(update, 'install_kind', return_value={'kind': 'uv', 'where': str(self.root)}), \
                patch.object(update, 'new_argv', return_value=['fixture']), \
                patch.object(upgrade_owner, 'blocked', return_value=False), \
                patch.object(au, 'enabled', side_effect=[True, False]):  # stop at the final readiness check
            au.run(self.st, check_fn=lambda: {'status': 'newer', 'latest': target},
                   runner=self.runner, restart=Mock(), cache=cache)
            self.assertEqual(au.signed_cached_bytes(self.st, target), body)
        self.assertEqual(reads, [au.ORIGIN + au.artifact_name(target) + ext for ext in ('', '.sha256', '.minisig')])
        self.runner.assert_not_called()
