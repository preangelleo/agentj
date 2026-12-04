"""0395: a published wheel download that stalls, is reset or crawls keeps what it received and resumes.

A loopback server with a real-size body, a strong ETag, Content-Length and single-suffix Range support plays the link.
The socket timeout is shortened so that a stall costs a fraction of a second.
"""
import _hermetic  # noqa: F401
import hashlib
import http.client
import http.server
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

from agentj import auto_update, upgrade_diag

SIZE = 5_400_000
BODY = (b''.join(i.to_bytes(4, 'big') for i in range(SIZE // 4)))
OTHER = bytes(reversed(BODY))
MB = 1_000_000
TIMEOUT = 0.4
REAL_TIMEOUT = auto_update.DOWNLOAD_TIMEOUT
WHEEL = '/agentj-0.30.95-py3-none-any.whl'
BROKEN = (OSError, http.client.HTTPException)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


class Handler(http.server.BaseHTTPRequestHandler):
    """Each request asks the test's `plan(n)` what this connection does (n counts connections from 0)."""

    def do_GET(self):
        srv = self.server
        with srv.lock:
            n = len(srv.hits)
            srv.hits.append((self.path, self.headers.get('Range'), self.headers.get('If-Range')))
        plan = srv.plan(n)
        self.close_connection = True
        if plan.get('silent'):                 # accepted, never answered
            srv.done.wait(TIMEOUT * 8)
            return
        if plan.get('drop'):                   # closed before any answer
            return
        if plan.get('status'):
            self.send_response(plan['status'])
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        body, etag = plan.get('body', BODY), plan.get('etag', '"v1"')
        start = 0
        wanted = self.headers.get('Range')
        if wanted and self.headers.get('If-Range') == etag and not plan.get('ignore_range'):
            start = int(wanted.removeprefix('bytes=').removesuffix('-'))
        if start:
            self.send_response(206)
            self.send_header('Content-Range', plan.get('content_range') or f'bytes {start}-{len(body) - 1}/{len(body)}')
        else:
            self.send_response(200)
        if not plan.get('no_length'):
            self.send_header('Content-Length', str(len(body) - start))
        self.send_header('ETag', plan.get('sent_etag', etag))
        self.end_headers()
        rest = (plan.get('suffix_body') or body)[start:]
        cut = plan.get('cut')
        end = plan.get('end') if cut is not None and cut < len(rest) else None
        if end:
            rest = rest[:cut]
        try:
            pace = plan.get('pace')
            if pace:
                step = max(1, len(rest) // pace[0])
                for at in range(0, len(rest), step):
                    self.wfile.write(rest[at:at + step])
                    self.wfile.flush()
                    time.sleep(pace[1])
            else:
                self.wfile.write(rest)
                self.wfile.flush()
            if end == 'stall':                 # the link goes quiet; the connection stays open
                srv.done.wait(TIMEOUT * 8)
            elif end == 'reset':
                time.sleep(0.25)               # let the reader drain what was sent before the RST
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
                self.connection.close()
        except OSError:
            pass

    def log_message(self, *args):
        pass


class StalledDownloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TEST_TMP'))
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {
            'HOME': self.tmp.name, 'XDG_CONFIG_HOME': self.tmp.name + '/config',
            'XDG_CACHE_HOME': self.tmp.name + '/cache', 'XDG_DATA_HOME': self.tmp.name + '/data',
        })
        env.start()
        self.addCleanup(env.stop)
        short = mock.patch.object(auto_update, 'DOWNLOAD_TIMEOUT', TIMEOUT)
        short.start()
        self.addCleanup(short.stop)

    def serve(self, plan, path=WHEEL):
        srv = Server(('127.0.0.1', 0), Handler)
        srv.plan, srv.hits, srv.lock, srv.done = plan, [], threading.Lock(), threading.Event()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.done.set)
        return srv, f'http://127.0.0.1:{srv.server_port}{path}'

    def get(self, url, limit=auto_update.MAX_WHEEL):
        return auto_update.download(url, limit, sleep=lambda _: None)

    def same(self, got, want):
        self.assertTrue(got == want, f'{len(got)} bytes differ from the {len(want)} published')

    def assert_resumed(self, srv):
        """Every request after the first continues where the previous one stopped."""
        offsets = [int(r.removeprefix('bytes=').removesuffix('-')) for _, r, _ in srv.hits[1:]]
        self.assertTrue(offsets and all(r is not None for _, r, _ in srv.hits[1:]), srv.hits)
        self.assertEqual(offsets, sorted(set(offsets)), 'a resume went backwards or repeated')
        self.assertTrue(all(v == '"v1"' for _, _, v in srv.hits[1:]))
        self.assertTrue(all(path == WHEEL for path, _, _ in srv.hits))

    # The three links customers reported.

    def test_a_stall_mid_body_on_every_connection(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'stall'})
        self.same(self.get(url), BODY)
        self.assert_resumed(srv)
        self.assertGreater(len(srv.hits), auto_update.DOWNLOAD_TRIES)

    def test_b_reset_mid_body_on_every_connection(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'})
        self.same(self.get(url), BODY)
        self.assert_resumed(srv)
        self.assertGreater(len(srv.hits), auto_update.DOWNLOAD_TRIES)

    def test_c_slow_steady_link_is_never_cut_for_being_slow(self):
        srv, url = self.serve(lambda n: {'pace': (60, TIMEOUT / 8)})       # whole body takes ~7 socket timeouts
        began = time.monotonic()
        with mock.patch.object(auto_update, 'DOWNLOAD_WALL', TIMEOUT / 2, create=True):
            self.same(self.get(url), BODY)
        self.assertGreater(time.monotonic() - began, TIMEOUT * 3)
        self.assertEqual(len(srv.hits), 1)

    # What must still be refused, and where the budget ends.

    def test_changed_validator_mid_resume_downloads_the_new_file_whole(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'} if n == 0 else {'body': OTHER, 'etag': '"v2"'})
        self.same(self.get(url), OTHER)
        self.assertEqual([(r, v) for _, r, v in srv.hits], [(None, None), (f'bytes={srv_offset(srv)}-', '"v1"')])

    def test_partial_answer_with_another_validator_is_not_stitched(self):
        def plan(n):
            if n == 0:
                return {'cut': MB, 'end': 'reset'}
            return {'sent_etag': '"v2"', 'suffix_body': OTHER} if n == 1 else {}
        srv, url = self.serve(plan)
        self.same(self.get(url), BODY)
        self.assert_fresh_third(srv)

    def test_wrong_content_range_is_rejected(self):
        for lie in ('bytes 0-5399999/5400000', 'bytes 1-5399999/5400000', 'bytes 7-5399999/5400001', 'bytes */5400000'):
            with self.subTest(content_range=lie):
                def plan(n):
                    if n == 0:
                        return {'cut': MB, 'end': 'reset'}
                    return {'content_range': lie, 'suffix_body': OTHER} if n == 1 else {}
                srv, url = self.serve(plan)
                self.same(self.get(url), BODY)
                self.assert_fresh_third(srv)

    def assert_fresh_third(self, srv):
        self.assertEqual(len(srv.hits), 3)
        self.assertIsNotNone(srv.hits[1][1])
        path, wanted, validator = srv.hits[2]
        self.assertTrue(path.startswith(WHEEL + '?r='))
        self.assertEqual((wanted, validator), (None, None))

    def test_oversize_is_rejected_without_retry(self):
        srv, url = self.serve(lambda n: {})
        with self.assertRaisesRegex(ValueError, '^artifact_too_large$'):
            self.get(url, SIZE - 1)
        self.assertEqual(len(srv.hits), 1)
        srv, url = self.serve(lambda n: {'no_length': True})
        with self.assertRaisesRegex(ValueError, '^artifact_too_large$'):
            self.get(url, SIZE - 1)
        self.assertEqual(len(srv.hits), 1)

    def test_resumed_file_cannot_grow_past_its_declared_size(self):
        def plan(n):
            return {'cut': MB, 'end': 'reset'} if n == 0 else {'no_length': True, 'suffix_body': BODY + b'more'}
        srv, url = self.serve(plan)
        with self.assertRaisesRegex(ValueError, '^artifact_too_large$'):
            self.get(url)
        self.assertEqual(len(srv.hits), 2)

    def test_permanent_404_is_not_retried(self):
        srv, url = self.serve(lambda n: {'status': 404})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get(url)
        self.assertEqual((cm.exception.code, cm.exception.download_attempts, len(srv.hits)), (404, 1, 1))
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'} if n == 0 else {'status': 404})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get(url)
        self.assertEqual((cm.exception.code, cm.exception.download_attempts, len(srv.hits)), (404, 2, 2))

    def test_total_stall_gives_up_within_the_no_progress_limit(self):
        for plan in ({'silent': True}, {'cut': 0, 'end': 'stall'}):
            with self.subTest(plan=plan):
                srv, url = self.serve(lambda n: plan)
                with self.assertRaises(TimeoutError) as cm:
                    self.get(url)
                self.assertEqual(cm.exception.download_attempts, auto_update.DOWNLOAD_TRIES)
                self.assertEqual(len(srv.hits), auto_update.DOWNLOAD_TRIES)
                self.assertEqual(upgrade_diag.plan_reason(cm.exception), 'download_failed')

    def test_stall_after_progress_still_ends_after_three_empty_attempts(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'} if n < 2 else {'cut': 0, 'end': 'stall'})
        with self.assertRaises(TimeoutError) as cm:
            self.get(url)
        self.assertEqual(cm.exception.download_attempts, 2 + auto_update.DOWNLOAD_TRIES)
        self.assertEqual(len({r for _, r, _ in srv.hits[2:]}), 1, 'the received prefix was dropped by an empty attempt')

    def test_prefix_survives_an_attempt_that_never_got_an_answer(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'} if n == 0 else {'drop': True} if n == 1 else {})
        self.same(self.get(url), BODY)
        self.assertEqual(len(srv.hits), 3)
        self.assertEqual(srv.hits[1][1:], srv.hits[2][1:])
        self.assertIsNotNone(srv.hits[2][1])

    def test_hard_attempt_cap_ends_a_link_that_only_trickles(self):
        srv, url = self.serve(lambda n: {'cut': 100_000, 'end': 'reset'})
        with self.assertRaises(BROKEN) as cm:
            self.get(url)
        self.assertEqual(cm.exception.download_attempts, auto_update.DOWNLOAD_MAX_TRIES)
        self.assertEqual(len(srv.hits), auto_update.DOWNLOAD_MAX_TRIES)
        self.assertIn(upgrade_diag.plan_fields(cm.exception).get('download_attempts'), range(1, 10))

    def test_no_new_attempt_after_the_wall_clock_cap(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'})
        with mock.patch.object(auto_update, 'DOWNLOAD_WALL', 0):
            with self.assertRaises(BROKEN) as cm:
                self.get(url)
        self.assertEqual((cm.exception.download_attempts, len(srv.hits)), (1, 1))

    def test_small_companion_files_keep_three_plain_attempts(self):
        srv, url = self.serve(lambda n: {'cut': MB, 'end': 'reset'}, path=WHEEL + '.sha256')
        with self.assertRaises(BROKEN) as cm:
            self.get(url)
        self.assertEqual(cm.exception.download_attempts, auto_update.DOWNLOAD_TRIES)
        self.assertTrue(all(r is None for _, r, _ in srv.hits))

    def test_n1_all_fetches_of_one_release_share_one_deadline(self):
        from pathlib import Path
        from agentj.state import State
        digest = hashlib.sha256(BODY).hexdigest().encode()

        def plan(n):
            path = srv.hits[n][0]
            if path.endswith('.whl'):
                return {'pace': (40, TIMEOUT / 8)}           # one slow, steady connection that outlasts the deadline
            return {'status': 503} if n == 1 else {'body': digest, 'etag': '"s"'}
        srv, url = self.serve(plan)
        st = State(Path(self.tmp.name) / 'state')
        with mock.patch.object(auto_update, 'ORIGIN', url.rsplit('/', 1)[0] + '/'), \
                mock.patch.object(auto_update, 'DOWNLOAD_WALL', TIMEOUT):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                auto_update.cached_wheel(st, '0.30.95', fetch=lambda u, limit: auto_update.download(u, limit, sleep=lambda _: None))
        self.assertEqual((cm.exception.code, cm.exception.download_attempts), (503, 1))
        self.assertEqual([path.rsplit('.', 1)[-1] for path, _, _ in srv.hits], ['whl', 'sha256'])
        self.assertIsNone(auto_update._series)
        self.assertFalse((st.root / 'upgrade-cache').exists())

    def test_budget_leaves_the_install_its_window_inside_the_worker_lease(self):
        from agentj import phone_update
        worst = auto_update.DOWNLOAD_WALL + auto_update.DOWNLOAD_BACKOFF[-1] + REAL_TIMEOUT
        self.assertLessEqual(auto_update.DOWNLOAD_MAX_TRIES, 9)      # upgrade_diag reports 1..9 attempts
        self.assertGreaterEqual(phone_update.LEASE - auto_update.INSTALL_TIMEOUT - worst, auto_update.ROLLBACK_RESERVE)


def srv_offset(srv):
    return int(srv.hits[1][1].removeprefix('bytes=').removesuffix('-'))


if __name__ == '__main__':
    unittest.main()
