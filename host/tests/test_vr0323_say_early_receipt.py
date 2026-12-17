"""vr-0323 (2026-12-16, follow-up of vr-0322): under IO pressure the host took 22–42 s from a phone `say` frame to its
`say_res` (the P313 receipt fsync, worker-pool contention, loop stalls); the page waited 30 s and treated a received
message as lost. Now the host answers an early receipt the moment it has a valid say from a paired phone, BEFORE the
durable receipt is written and before the Agent gets it:

    {"t": "say_state", "sid": <sid>, "s": "recv"}

- exactly these three keys: no words, quote, attachment or turn
- only for a say that passed the shape / size checks, whose sid is new (a used sid still gets only `dup`) and that
  came from a paired phone session (allowlisted key, phone provenance, p33); nothing new for anything else
- it does not change dedupe (sid / receipts / say_dedupe), the P313 order (durable receipt before the Agent) or any
  answer: say_res and the hand-over stay exactly as before
- a failed early send never costs the message"""
import _hermetic  # noqa: F401,I001  (never the real ~/.local/state; see _hermetic.py)
import asyncio
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import provenance, say_dedupe, serve, wire  # noqa: E402

from test_l1 import Phone, _host, _state  # noqa: E402

LONG = "请把今天下午那份发布报告再核对一遍，确认中继和主机两边的版本号都对得上，然后告诉我结论。"


def sid() -> str:
    return wire.b64u(os.urandom(16))


class _Agent:
    kind = "claude"
    halting = False
    cur_send = None

    def __init__(self, sent):
        self.got, self.sent, self.seen_at_submit = [], sent, None

    def submit(self, send):
        self.seen_at_submit = list(self.sent)
        self.got.append(send)

    def passthrough(self, name):
        return False


def recvs(sent, x=None):
    return [o for _, o in sent if o.get("t") == "say_state" and o.get("s") == "recv" and (x is None or o.get("sid") == x)]


def res(sent, x):
    return [o for _, o in sent if o.get("t") == "say_res" and o.get("sid") == x]


class EarlyReceipt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = _state(self.tmp.name)
        self.ph = Phone(self.st)

    def tearDown(self):
        self.tmp.cleanup()

    def boot(self, *, pub=None, prov=True, p33=True):
        sent = []
        host = _host(self.st, sent)
        host.agent = _Agent(sent)
        s = serve.Session(cid=11, state="ready", device=self.ph.did, name="手机", pub=pub or self.ph.pub, p33=p33,
                          provenance=provenance.phone() if prov else None)
        host.sessions[11] = s
        return host, s, sent

    async def say(self, host, s, x, text=LONG, **extra):
        with mock.patch.object(host, "_setup_round_trip", new=mock.AsyncMock()), \
                mock.patch.object(host, "_model_set_flush", new=mock.AsyncMock()):
            await host.on_say(s, {"t": "say", "sid": x, "text": text, "ts": 0, **extra})
            for _ in range(20):
                await asyncio.sleep(0)

    @staticmethod
    def post_queue(host):
        """The production post queue (Host.run): one serial writer for every _post."""
        host.post_q = asyncio.Queue()
        posted = []
        real = host._post

        def post(fn, *args):
            posted.append((getattr(fn, "__name__", ""), args))
            real(fn, *args)
        host._post = post
        return posted, asyncio.create_task(host.post_loop())

    def test_receipt_before_durable_write_and_agent(self):
        async def go():
            host, s, sent = self.boot()
            posted, loop = self.post_queue(host)
            gate, at_persist = asyncio.Event(), []
            real = host.receipts.persist

            async def slow_persist(device, sid_, state, turn=None):
                at_persist.append(list(posted))
                await gate.wait()                          # the fsync that took 20 s on 12-16
                return await real(device, sid_, state, turn)
            host.receipts.persist = slow_persist
            x = sid()
            task = asyncio.create_task(self.say(host, s, x))
            for _ in range(50):
                await asyncio.sleep(0)
            self.assertEqual(len(at_persist), 1)
            self.assertEqual(at_persist[0], [("_say_recv", (s, x))], "dispatched before the durable write starts")
            self.assertEqual(recvs(sent, x), [{"t": "say_state", "sid": x, "s": "recv"}],
                             "the receipt is out while the durable write still waits — sid and state only")
            self.assertEqual(res(sent, x), [], "say_res still comes only after the durable receipt")
            self.assertEqual(host.agent.got, [], "the Agent has nothing yet (P313 order)")
            gate.set()
            await task
            for _ in range(20):
                await asyncio.sleep(0)
            self.assertEqual(len(host.agent.got), 1)
            self.assertTrue(host.receipts.used(s.device, x), "the durable receipt still exists before the hand-over")
            self.assertEqual(recvs(host.agent.seen_at_submit, x), [{"t": "say_state", "sid": x, "s": "recv"}])
            r = res(sent, x)
            self.assertEqual((len(r), r[0]["ok"], r[0]["state"]), (1, True, "queued"))
            order = [o.get("t") + ":" + str(o.get("s", "")) for _, o in sent if o.get("sid") == x]
            self.assertEqual(order[:2], ["say_state:recv", "say_res:"], "receipt first, then the answer (one queue)")
            loop.cancel()
        asyncio.run(go())

    def test_a_stuck_wire_never_delays_the_receipt_write_or_the_agent(self):
        async def go():
            host, s, sent = self.boot()
            _, loop = self.post_queue(host)
            stuck, real = asyncio.Event(), host.send_app

            async def wire(sess, obj):                     # send_lock held / the socket not draining
                if obj.get("t") == "say_state" and obj.get("s") == "recv":
                    await stuck.wait()
                return await real(sess, obj)
            host.send_app = wire
            x = sid()
            try:
                await asyncio.wait_for(self.say(host, s, x), 5)
            except asyncio.TimeoutError:
                self.fail("the say waited for the wire before its receipt write / hand-over")
            self.assertTrue(host.receipts.used(s.device, x), "the durable receipt is written")
            self.assertEqual(len(host.agent.got), 1, "the Agent has it")
            stuck.set()
            for _ in range(20):
                await asyncio.sleep(0)
            self.assertEqual(len(recvs(sent, x)), 1, "the receipt still goes out once the wire moves")
            self.assertTrue(res(sent, x)[-1]["ok"])
            loop.cancel()
        asyncio.run(go())

    def test_dedupe_and_answers_unchanged(self):
        async def go():
            host, s, sent = self.boot()
            x = sid()
            await self.say(host, s, x)
            await self.say(host, s, x)                     # the outbox re-send of the same sid
            self.assertEqual(res(sent, x)[-1]["why"], "dup", "a used sid is still dup")
            self.assertEqual(len(recvs(sent, x)), 1, "a dup gets no second receipt")
            self.assertEqual(len(host.agent.got), 1)
            say_dedupe.stalled(host, 20)                    # vr-0322 fold: a late first answer, same words, new sid
            y = sid()
            await self.say(host, s, y)
            self.assertEqual(len(recvs(sent, y)), 1, "the folded re-send is received too")
            self.assertEqual((res(sent, y)[-1]["state"], res(sent, y)[-1]["turn"]), ("delivered", res(sent, x)[0]["turn"]))
            self.assertEqual(len(host.agent.got), 1, "still one hand-over")
        asyncio.run(go())

    def test_invalid_or_unpaired_get_nothing_new(self):
        async def go():
            host, s, sent = self.boot()
            await host.on_say(s, {"t": "say", "sid": "short", "text": LONG, "ts": 0})          # not a sid: silence
            await self.say(host, s, sid(), text=123)                                           # shape
            await self.say(host, s, sid(), text="   ")                                         # empty
            await self.say(host, s, sid(), text="x" * (wire.MAX_TEXT_P33 + 10))                # too long
            self.assertEqual(recvs(sent), [], "a refused frame gets its say_res only")
            self.assertEqual([o["why"] for _, o in sent if o.get("t") == "say_res"], ["shape", "shape", "too_long"])
            for kw in ({"pub": os.urandom(32)}, {"prov": False}, {"p33": False}):            # not a paired phone session
                host, s, sent = self.boot(**kw)
                await self.say(host, s, sid())
                self.assertEqual(recvs(sent), [], kw)
        asyncio.run(go())

    def test_a_failed_early_send_never_costs_the_message(self):
        async def go():
            host, s, sent = self.boot()
            real = host.send_app

            async def flaky(sess, obj):
                if obj.get("t") == "say_state" and obj.get("s") == "recv":
                    raise ConnectionError("socket went")
                return await real(sess, obj)
            host.send_app = flaky
            x = sid()
            await self.say(host, s, x)
            self.assertEqual(len(host.agent.got), 1)
            self.assertTrue(res(sent, x)[-1]["ok"])
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
