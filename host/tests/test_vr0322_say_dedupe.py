"""vr-0322 (2026-12-16): the chairman's phone said 「Agent J 主机没回应，没发出去」 while the host had the message: its event
loop was stalled 20–30 s (completion_recovery.capture_due waiting on a lock a worker held across a slow disk write), the
page's 30 s say_res wait ran out, the words stayed in the field and each new tap sent them under a NEW sid — the Agent got
the same 238-character message three times (turns 18874 / 18879 / 18880).

- after a LATE first answer (>= say_dedupe.LATE s at the host, or a loop stall right after it), the same words from the
  same device within say_dedupe.WINDOW under a new sid reach the Agent once; the page is told `delivered` with the
  first copy's turn, and the new sid is used (a later resend of it is `dup`)
- an answer that went out on time keeps every sid its own message (existing contracts send the same words twice);
  short words, other devices, different quotes and copies after the window still go through
- capture_due never waits for the recovery lock on the event loop"""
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
from agentj import completion_recovery, say_dedupe, serve, wire  # noqa: E402

from test_l1 import Phone, _host, _state  # noqa: E402

LONG = "请把今天下午那份发布报告再核对一遍，确认中继和主机两边的版本号都对得上，然后告诉我结论。"


def sid() -> str:
    return wire.b64u(os.urandom(16))


class _Agent:
    kind = "claude"
    halting = False
    cur_send = None

    def __init__(self):
        self.got = []

    def submit(self, send):
        self.got.append(send)

    def passthrough(self, name):
        return False


class SameWordsNewSid(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = _state(self.tmp.name)
        self.ph, self.pad = Phone(self.st), Phone(self.st, "平板")

    def tearDown(self):
        self.tmp.cleanup()

    def boot(self):
        sent = []
        host = _host(self.st, sent)
        host.agent = _Agent()
        s = serve.Session(cid=11, state="ready", device=self.ph.did, name="手机", pub=self.ph.pub, p33=True)
        t = serve.Session(cid=12, state="ready", device=self.pad.did, name="平板", pub=self.pad.pub, p33=True)
        host.sessions[11], host.sessions[12] = s, t
        return host, s, t, sent

    async def say(self, host, s, sent, x, text=LONG, **extra):
        with mock.patch.object(host, "_setup_round_trip", new=mock.AsyncMock()), \
                mock.patch.object(host, "_model_set_flush", new=mock.AsyncMock()):
            await host.on_say(s, {"t": "say", "sid": x, "text": text, "ts": 0, **extra})
            for _ in range(20):
                await asyncio.sleep(0)
        return [o for _, o in sent if o.get("t") == "say_res" and o.get("sid") == x][-1]

    def test_resend_under_a_new_sid_reaches_the_agent_once(self):
        async def go():
            host, s, _, sent = self.boot()
            a, b, c = sid(), sid(), sid()
            first = await self.say(host, s, sent, a)
            self.assertTrue(first["ok"])
            say_dedupe.stalled(host, 19.9)                     # 17:08:55 busy_loop stall right after the answer
            again = await self.say(host, s, sent, b)
            self.assertEqual((again["ok"], again["state"], again["turn"]), (True, "delivered", first["turn"]),
                             "the page lands the words on the turn it already has")
            third = await self.say(host, s, sent, c, text=LONG + "  ")
            self.assertEqual(third["turn"], first["turn"], "trailing spaces are the same words")
            self.assertEqual(len(host.agent.got), 1, "the Agent gets the message once")
            self.assertEqual((await self.say(host, s, sent, b))["why"], "dup", "the folded sid is used")
            self.assertTrue(host.receipts.used(s.device, b))
        asyncio.run(go())

    def test_what_still_goes_through(self):
        async def go():
            host, s, t, sent = self.boot()
            self.assertTrue((await self.say(host, s, sent, sid()))["ok"])
            await self.say(host, s, sent, sid())                                     # answered on time: a second message
            say_dedupe.stalled(host, 20)
            await self.say(host, t, sent, sid())                                     # another device
            for _ in range(2):
                await self.say(host, s, sent, sid(), text="继续")                    # short words, on purpose
            await self.say(host, s, sent, sid(), text=LONG + "（补充：先看中继）")   # different words
            return host
        host = asyncio.run(go())
        self.assertEqual(len(host.agent.got), 6)

    def test_window(self):
        host = type("H", (), {})()
        k = say_dedupe.key(LONG)
        say_dedupe.remember(host, "D", k, 6, started=99.0, now=100.0)
        self.assertIsNone(say_dedupe.earlier(host, "D", k, now=101.0), "answered in 1 s: the page had it")
        say_dedupe.stalled(host, 20, now=100.0 + 20 + say_dedupe.REACH + 1)
        self.assertIsNone(say_dedupe.earlier(host, "D", k, now=160.0), "a stall long after the answer changes nothing")
        say_dedupe.remember(host, "D", k, 7, started=100.0 - say_dedupe.LATE, now=100.0)
        self.assertEqual(say_dedupe.earlier(host, "D", k, now=100.0 + say_dedupe.WINDOW), 7)
        self.assertIsNone(say_dedupe.earlier(host, "D", k, now=101.0 + say_dedupe.WINDOW), "after the window: a new message")
        self.assertIsNone(say_dedupe.earlier(host, "E", k, now=100.0))
        self.assertIsNone(say_dedupe.key("继续"))
        self.assertNotEqual(say_dedupe.key(LONG), say_dedupe.key(LONG, reply_to=3), "a different quote = different words")


class CaptureDueNeverWaits(unittest.TestCase):
    def test_held_lock_defers_instead_of_blocking(self):
        with tempfile.TemporaryDirectory() as d:
            host = type("H", (), {})()
            host.st = type("St", (), {"root": pathlib.Path(d), "log": lambda *a, **k: None})()
            book = completion_recovery.Book(host)
            self.assertTrue(book.capture_due())
            held, release = threading.Event(), threading.Event()

            def writer():                    # a worker thread inside a slow disk write
                with book.lock:
                    held.set()
                    release.wait(5)
            th = threading.Thread(target=writer)
            th.start()
            held.wait(5)
            t0 = time.monotonic()
            self.assertFalse(book.capture_due(), "busy lock: defer to the next poll")
            self.assertLess(time.monotonic() - t0, 0.5, "the event loop never waits for the lock")
            release.set()
            th.join()
            self.assertTrue(book.capture_due())


if __name__ == "__main__":
    unittest.main()
