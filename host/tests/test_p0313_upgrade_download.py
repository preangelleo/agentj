"""0313: truncated published downloads and bounded same-origin hash recovery."""
import _hermetic  # noqa: F401
import hashlib
import http.client
import http.server
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

from agentj import auto_update, minisign, support, update, upgrade_diag


class ShortServer(http.server.ThreadingHTTPServer):
    daemon_threads = True


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        payload = self.server.payload
        self.server.requests.append(self.path)
        self.send_response(200)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        if len(self.server.requests) <= self.server.short_count:
            payload = payload[:7]
        self.wfile.write(payload)
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, *args):
        pass


class ScriptedHandler(Handler):
    def do_GET(self):
        self.server.requests.append((self.path, self.headers))
        status, headers, payload = self.server.responses.pop(0) if self.server.responses else (500, {}, b'')
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)
        self.close_connection = True


class Downloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TEST_TMP'))
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {
            'HOME': self.tmp.name, 'XDG_CONFIG_HOME': self.tmp.name + '/config',
            'XDG_CACHE_HOME': self.tmp.name + '/cache', 'XDG_DATA_HOME': self.tmp.name + '/data',
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def serve(self, handler):
        srv = ShortServer(('127.0.0.1', 0), handler)
        srv.requests = []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def server(self, payload, short_count):
        srv = self.serve(Handler)
        srv.payload, srv.short_count = payload, short_count
        return srv, f'http://127.0.0.1:{srv.server_port}/wheel'

    def wheel(self, *responses):
        srv = self.serve(ScriptedHandler)
        srv.responses = list(responses)
        return srv, f'http://127.0.0.1:{srv.server_port}/agentj-0.30.84-py3-none-any.whl'

    def test_short_content_length_retries_then_succeeds(self):
        srv, url = self.server(b'published wheel', 2)
        self.assertEqual(auto_update.download(url, 100, sleep=lambda _: None), srv.payload)
        self.assertEqual(len(srv.requests), 3)

    def test_persistent_truncation_is_download_failure_with_closed_subreason(self):
        srv, url = self.server(b'published wheel', 3)
        with self.assertRaises(http.client.IncompleteRead) as cm:
            auto_update.download(url, 100, sleep=lambda _: None)
        exc = cm.exception
        self.assertEqual(exc.download_attempts, 3)
        self.assertEqual(upgrade_diag.plan_reason(exc), 'download_failed')
        self.assertEqual(upgrade_diag.plan_fields(exc)['subreason'], 'truncated')
        body = upgrade_diag.metadata_body({'from': '0.30.6', 'to': '0.30.12', 'result': 'failed',
            'reason': 'download_failed', 'step': 'download', 'subreason': 'truncated'}, 'uv')
        self.assertTrue(support.metadata_ok(body))
        self.assertFalse(support.metadata_ok(body.replace('truncated', 'truncated /private/key')))

    def test_wheel_resumes_from_validated_suffix(self):
        srv, url = self.wheel(
            (200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'),
            (206, {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}, b'456789'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'0123456789')
        self.assertEqual(len(srv.requests), 2)
        self.assertIsNone(srv.requests[0][1].get('Range'))
        self.assertEqual(srv.requests[1][1].get('Range'), 'bytes=4-')
        self.assertEqual(srv.requests[1][1].get('If-Range'), '"original"')
        self.assertEqual(srv.requests[1][1].get('Accept-Encoding'), 'identity')

    def test_wheel_discards_prefix_if_server_sends_a_full_response(self):
        srv, url = self.wheel(
            (200, {'Content-Length': '10', 'ETag': '"original"'}, b'xxxx'),
            (200, {'Content-Length': '10', 'ETag': '"other"'}, b'0123456789'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'0123456789')
        self.assertEqual(len(srv.requests), 2)
        self.assertEqual(srv.requests[1][1].get('Range'), 'bytes=4-')

    def test_unusable_resume_falls_back_to_full_same_origin_request(self):
        suffix = {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}
        for reason, changed, body in (
            ('validator', {'ETag': '"other"'}, b'xxxxxx'),
            ('offset', {'Content-Range': 'bytes 3-8/10'}, b'xxxxxx'),
            ('total', {'Content-Range': 'bytes 4-9/11'}, b'xxxxxx'),
            ('encoding', {'Content-Encoding': 'gzip'}, b'xxxxxx'),
            ('length', {'Content-Length': '7'}, b'xxxxxxx'),
        ):
            with self.subTest(reason=reason):
                srv, url = self.wheel(
                    (200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'),
                    (206, {**suffix, **changed}, body),
                    (200, {'Content-Length': '10'}, b'abcdefghij'),
                )
                self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'abcdefghij')
                self.assertEqual(len(srv.requests), 3)
                (first, _), (second, resume), (third, fallback) = srv.requests
                self.assertEqual(first, second)
                self.assertEqual(resume.get('Range'), 'bytes=4-')
                self.assertTrue(third.startswith(first + '?r='))
                self.assertIsNone(fallback.get('Range'))
                self.assertIsNone(fallback.get('If-Range'))
                self.assertEqual(fallback.get('Cache-Control'), 'no-cache')

    def test_resume_refuses_suffix_of_another_resource_after_redirect(self):
        srv, url = self.wheel(
            (200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'),
            (302, {'Location': '/another.whl'}, b''),
            (206, {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}, b'xxxxxx'),
            (200, {'Content-Length': '10'}, b'abcdefghij'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'abcdefghij')
        self.assertEqual(srv.requests[2][0], '/another.whl')
        self.assertEqual(srv.requests[2][1].get('If-Range'), '"original"')
        self.assertTrue(srv.requests[3][0].startswith(srv.requests[0][0] + '?r='))

    def test_unsolicited_partial_response_is_never_a_full_download(self):
        partial = (206, {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}, b'456789')
        srv, url = self.wheel(partial, partial, partial)
        with self.assertRaises(http.client.IncompleteRead) as cm:
            auto_update.download(url, 10, sleep=lambda _: None)
        self.assertEqual(cm.exception.download_attempts, 3)
        self.assertTrue(all('Range' not in headers for _, headers in srv.requests))

    def test_repeat_truncation_without_strong_validator_restarts_from_zero(self):
        short = (200, {'Content-Length': '10', 'ETag': 'W/"original"'}, b'0123')
        srv, url = self.wheel(short, short, short)
        with self.assertRaises(http.client.IncompleteRead) as cm:
            auto_update.download(url, 10, sleep=lambda _: None)
        self.assertEqual(cm.exception.download_attempts, 3)
        self.assertEqual(upgrade_diag.plan_fields(cm.exception)['subreason'], 'truncated')
        first, second, third = srv.requests
        self.assertEqual(first[0], second[0])
        self.assertTrue(third[0].startswith(first[0] + '?r='))
        self.assertTrue(all('Range' not in headers for _, headers in srv.requests))

    def test_unsatisfiable_range_falls_back_to_last_full_request(self):
        srv, url = self.wheel(
            (200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'),
            (416, {'Content-Range': 'bytes */10'}, b''),
            (200, {'Content-Length': '10'}, b'abcdefghij'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'abcdefghij')
        self.assertEqual(len(srv.requests), 3)
        self.assertEqual(srv.requests[1][1].get('Range'), 'bytes=4-')
        self.assertIsNone(srv.requests[2][1].get('Range'))
        self.assertTrue(srv.requests[2][0].startswith(srv.requests[0][0] + '?r='))

    def test_ordinary_416_and_range_403_stop_without_retry(self):
        plain, url = self.wheel((416, {}, b''))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            auto_update.download(url, 10, sleep=lambda _: None)
        self.assertEqual(cm.exception.code, 416)
        self.assertEqual(cm.exception.download_attempts, 1)
        self.assertEqual(len(plain.requests), 1)
        ranged, url = self.wheel((200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'), (403, {}, b''))
        with self.assertRaises(urllib.error.HTTPError) as cm:
            auto_update.download(url, 10, sleep=lambda _: None)
        self.assertEqual(cm.exception.code, 403)
        self.assertEqual(cm.exception.download_attempts, 2)
        self.assertEqual(len(ranged.requests), 2)
        self.assertEqual(ranged.requests[1][1].get('Range'), 'bytes=4-')

    def test_short_validated_suffix_extends_the_prefix(self):
        # 0395: a cut-short but validated suffix is kept; the next request continues after it (was: discarded, full fetch).
        suffix = {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}
        srv, url = self.wheel(
            (200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'),
            (206, suffix, b'45'),
            (206, {'Content-Length': '4', 'Content-Range': 'bytes 6-9/10', 'ETag': '"original"'}, b'6789'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'0123456789')
        self.assertEqual([headers.get('Range') for _, headers in srv.requests], [None, 'bytes=4-', 'bytes=6-'])
        self.assertEqual(len({path for path, _ in srv.requests}), 1)

    def test_short_body_on_second_attempt_resumes_on_the_third(self):
        # 0395: the resumable prefix of the second attempt is continued (was: the last slot always read the whole wheel).
        srv, url = self.wheel(
            (503, {}, b''),
            (200, {'Content-Length': '10', 'ETag': '"original"'}, b'0123'),
            (206, {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}, b'456789'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'0123456789')
        self.assertEqual([headers.get('Range') for _, headers in srv.requests], [None, None, 'bytes=4-'])

    def test_unresumable_short_body_on_second_attempt_reserves_last_for_full_fetch(self):
        srv, url = self.wheel(
            (503, {}, b''),
            (200, {'Content-Length': '10'}, b'0123'),
            (200, {'Content-Length': '10'}, b'abcdefghij'),
        )
        self.assertEqual(auto_update.download(url, 10, sleep=lambda _: None), b'abcdefghij')
        self.assertTrue(srv.requests[2][0].startswith(srv.requests[0][0] + '?r='))
        self.assertTrue(all('Range' not in headers for _, headers in srv.requests))

    def test_resumed_bytes_still_require_release_signature_before_caching(self):
        from agentj.state import State

        st = State(Path(self.tmp.name) / 'state')
        body = b'0123456789'
        digest = hashlib.sha256(body).hexdigest().encode()
        signature = b'not a release signature'
        srv, url = self.wheel(
            (200, {'Content-Length': '10', 'ETag': '"original"'}, body[:4]),
            (206, {'Content-Length': '6', 'Content-Range': 'bytes 4-9/10', 'ETag': '"original"'}, body[4:]),
            (200, {'Content-Length': str(len(digest))}, digest),
            (200, {'Content-Length': str(len(signature))}, signature),
        )
        with mock.patch.object(auto_update, 'ORIGIN', url.rsplit('/', 1)[0] + '/'):
            with self.assertRaises(minisign.MinisignError) as cm:
                auto_update.cached_wheel(st, '0.30.84',
                                         fetch=lambda url, limit: auto_update.download(url, limit, sleep=lambda _: None))
        self.assertEqual(upgrade_diag.plan_fields(cm.exception)['subreason'], 'signature_invalid')
        self.assertEqual([path.rsplit('.', 1)[-1] for path, _ in srv.requests], ['whl', 'whl', 'sha256', 'minisig'])
        self.assertEqual(srv.requests[1][1].get('Range'), 'bytes=4-')
        self.assertFalse((st.root / 'upgrade-cache').exists())

    def test_full_length_wrong_hash_reloads_wheel_and_checksum_once(self):
        from agentj.state import State
        st = State(Path(self.tmp.name) / 'state')
        wheel = b'wrong bytes'
        stated = hashlib.sha256(b'expected bytes').hexdigest().encode() + b'\n'
        urls = []
        def fetch(url, limit):
            urls.append(url)
            return wheel if url.split('?')[0].endswith('.whl') else stated
        with mock.patch.object(auto_update, 'ORIGIN', 'https://agentj.app/dl/'):
            with self.assertRaisesRegex(ValueError, '^artifact_hash_mismatch$') as cm:
                auto_update.cached_wheel(st, '0.30.12', fetch=fetch)
        self.assertEqual(upgrade_diag.plan_reason(cm.exception), 'signature_or_hash_mismatch')
        self.assertEqual(upgrade_diag.plan_fields(cm.exception)['subreason'], 'hash_mismatch')
        self.assertEqual(len(urls), 4)
        self.assertEqual([u.split('?')[0] for u in urls[2:]], urls[:2])
        self.assertTrue(all('?r=' in u for u in urls[2:]))
        self.assertTrue(all(u.startswith('https://agentj.app/dl/') for u in urls))

    def test_cache_bust_can_recover_hash_without_changing_signature_boundary(self):
        from agentj.state import State
        st = State(Path(self.tmp.name) / 'state')
        good = b'correct bytes'
        wrong = b'wrong bytes'
        stated = hashlib.sha256(good).hexdigest().encode()
        values = iter((wrong, stated, good, stated, b'not a valid signature'))
        urls = []
        def fetch(url, limit):
            urls.append(url)
            return next(values)
        with self.assertRaises(Exception) as cm:
            auto_update.cached_wheel(st, '0.30.12', fetch=fetch)
        self.assertNotEqual(str(cm.exception), 'artifact_hash_mismatch')
        self.assertEqual(len(urls), 5)
        self.assertNotIn('?', urls[4])  # existing signature source and verifier unchanged

    def test_latest_short_read_is_not_a_version(self):
        srv, url = self.server(b'0.30.12\n', 1)
        with mock.patch.object(update, 'latest_url', return_value=url):
            self.assertEqual(update.fetch_latest(), (None, 'network'))
        self.assertEqual(len(srv.requests), 1)

    def test_oversized_declared_length_does_not_retry(self):
        srv, url = self.server(b'a' * 128, 0)
        with self.assertRaisesRegex(ValueError, 'artifact_too_large'):
            auto_update.download(url, 10, sleep=lambda _: None)
        self.assertEqual(len(srv.requests), 1)

    def test_manual_upgrade_uses_shared_verified_wheel(self):
        with mock.patch.object(auto_update, 'cached_wheel', return_value=Path(self.tmp.name) / 'signed.whl') as shared:
            self.assertEqual(update.verified_wheel('0.30.12'), Path(self.tmp.name) / 'signed.whl')
        self.assertTrue(shared.call_args.kwargs['require_signature'])
