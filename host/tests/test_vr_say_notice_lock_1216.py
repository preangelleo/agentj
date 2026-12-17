"""vr-input-stuck-1216 (2026-12-16 21:27 / 21:30 / 21:44): every owner message from the paired phone waited behind the
background-completion book: `_accept` awaited `recovery.notice()` before say_res, and notice() takes the book lock that a
worker holds across a 2.7 MB rewrite of busy/completion.json on a slow disk (load ≈ 16). say_res came 20–30 s late, past
the page's 30 s wait, and the page kept the sent words, quote and files.

- notice() is bookkeeping only since #505 (it never has words for this turn): say_res never waits for it
- it still runs for the owner's phone message, after the answer, once the lock is free
- one run at a time: a burst of messages does not stack threads behind the lock"""
import _hermetic  # noqa: F401,I001  (never the real ~/.local/state; see _hermetic.py)
import asyncio
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import provenance, serve, wire  # noqa: E402

from test_l1 import Phone, _host, _state  # noqa: E402
from test_vr0322_say_dedupe import _Agent  # noqa: E402

HOLD = 3.0          # the worker's slow write; production held it 8–15 s


def sid() -> str:
    return wire.b64u(os.urandom(16))


class SayNeverWaitsForTheRecoveryBook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = _state(self.tmp.name)
        self.ph = Phone(self.st)

    def tearDown(self):
        self.tmp.cleanup()

    def boot(self):
        sent = []
        host = _host(self.st, sent)
        host.agent = _Agent()
        s = serve.Session(cid=11, state="ready", device=self.ph.did, name="手机", pub=self.ph.pub, p33=True)
        s.provenance = provenance.phone()                  # as the handshake sets it for a paired phone (serve.py)
        host.sessions[11] = s
        return host, s, sent

    def test_say_res_does_not_wait_for_a_held_book_lock(self):
        async def go():
            host, s, sent = self.boot()
            book = host.background_done.recovery
            calls = []
            real = book.notice
            book.notice = lambda: (calls.append(time.monotonic()), real())[1]
            from agentj import report_actions
            self.assertIsNotNone(report_actions.phone_source(host, s), "the owner's paired phone: notice() is due")
            held, release = threading.Event(), threading.Event()

            def writer():                                  # a worker inside a slow disk write, holding the book
                with book.lock:
                    held.set()
                    release.wait(10)
            th = threading.Thread(target=writer)
            th.start()
            held.wait(5)
            threading.Timer(HOLD, release.set).start()
            x = sid()
            t0 = time.monotonic()
            with mock.patch.object(host, "_setup_round_trip", new=mock.AsyncMock()), \
                    mock.patch.object(host, "_model_set_flush", new=mock.AsyncMock()):
                await host.on_say(s, {"t": "say", "sid": x, "text": "都用这个规范，优先调用 Astra 来做每天的日更", "ts": 0})
                for _ in range(20):
                    await asyncio.sleep(0)
            took = time.monotonic() - t0
            res = [o for _, o in sent if o.get("t") == "say_res" and o.get("sid") == x]
            self.assertTrue(res and res[-1]["ok"], res)
            self.assertLess(took, 1.0, f"say_res waited {took:.1f} s for the recovery book lock")
            self.assertEqual(len(host.agent.got), 1)
            for _ in range(int((HOLD + 3) / 0.05)):          # the bookkeeping still happens, after the lock frees
                if calls and not getattr(book, "notice_running", False):
                    break
                await asyncio.sleep(0.05)
            th.join()
            self.assertEqual(len(calls), 1, "notice() still runs for the owner's message")
            self.assertGreaterEqual(calls[0], t0)
        asyncio.run(go())

    def test_a_burst_runs_notice_once_at_a_time(self):
        async def go():
            host, s, sent = self.boot()
            book = host.background_done.recovery
            gate, running, peak, calls = threading.Event(), [0], [0], []

            def slow():
                running[0] += 1
                peak[0] = max(peak[0], running[0])
                calls.append(1)
                gate.wait(5)
                running[0] -= 1
                return ''
            book.notice = slow
            with mock.patch.object(host, "_setup_round_trip", new=mock.AsyncMock()), \
                    mock.patch.object(host, "_model_set_flush", new=mock.AsyncMock()):
                for i in range(4):
                    await host.on_say(s, {"t": "say", "sid": sid(), "text": f"第 {i} 条消息，内容不同", "ts": 0})
                    await asyncio.sleep(0.05)
            gate.set()
            for _ in range(100):
                if not getattr(book, "notice_running", False):
                    break
                await asyncio.sleep(0.05)
            self.assertEqual(len([o for _, o in sent if o.get("t") == "say_res" and o.get("ok")]), 4)
            self.assertEqual(peak[0], 1, "never two notice() threads at once")
            self.assertGreaterEqual(len(calls), 1)
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
