"""relay-backoff-0313: a 4001 duel that lasts must never fall back to fast retries.

flap-1206 measured the streak window (REPLACED_WINDOW, 120 s) from one 4001 to the next, but at the cap the host itself
waits min(2ⁿ, 120) × (1 + 0…0.5) ≥ 120 s before taking the channel back. So in a duel that went on, every gap was ≥ the
window: the count fell back to 1 about every five minutes, the copies took the channel back once a second again
(1 · 4 · 8 · … s), and `relay_replaced` (count > 1) vanished from status / doctor each time.

Fix: the window runs from the end of our own takeback wait (so our wait no longer counts), and it is wider than the other
copy's longest wait plus both reconnects (REPLACED_WINDOW = 3 × REPLACED_MAX).

Two copies of the same build duel for 30 virtual minutes on an event loop whose clock jumps instead of sleeping.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import io
import pathlib
import selectors
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from websockets.exceptions import ConnectionClosedError  # noqa: E402
from websockets.frames import Close  # noqa: E402

from agentj import clone_guard, serve  # noqa: E402
from agentj.state import State  # noqa: E402

DUEL = 30 * 60.0
EPOCH = 1_800_000_000.0


class _JumpSelector:
    """Nothing ready → the loop's clock jumps to the next timer instead of sleeping."""

    def __init__(self, loop, inner):
        self.loop, self.inner = loop, inner

    def select(self, timeout=None):
        ready = self.inner.select(0)
        if not ready:
            if timeout is None:
                raise AssertionError("virtual loop idle with no timer")
            self.loop.vt += timeout
        return ready

    def __getattr__(self, name):
        return getattr(self.inner, name)


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        super().__init__(selectors.DefaultSelector())
        self.vt = 1000.0
        self._selector = _JumpSelector(self, self._selector)

    def time(self):
        return self.vt


class _Clock:
    """`serve.time`: monotonic / time follow the virtual loop, everything else is the real module."""

    def __init__(self, loop):
        self.loop = loop

    def monotonic(self):
        return self.loop.vt

    def time(self):
        return EPOCH + self.loop.vt

    def __getattr__(self, name):
        return getattr(time, name)


class FakeWS:
    def __init__(self, relay, name):
        self.relay, self.name, self.kicked = relay, name, asyncio.Event()

    async def __aenter__(self):
        await asyncio.sleep(self.relay.connect_s)
        return self

    async def __aexit__(self, *a):
        if self.relay.holder is self:
            self.relay.holder = None
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        await self.kicked.wait()
        raise ConnectionClosedError(Close(4001, "replaced"), None)

    async def close(self):
        self.kicked.set()


class DuelRelay:
    """One channel: the copy that authenticates takes it, the holder is closed 4001 (relay/src/wire.ts)."""

    def __init__(self, connect_s=0.3):
        self.connect_s, self.holder, self.takes = connect_s, None, []

    def take(self, ws):
        self.takes.append((asyncio.get_running_loop().time(), ws.name))
        old, self.holder = self.holder, ws
        if old is not None and old is not ws:
            old.kicked.set()


async def _noop(*a, **k):
    return None


async def _inline(fn, *a, **k):
    return fn(*a, **k)


class ReplacedDuelLasts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _host(self, relay, name):
        st = State(pathlib.Path(self.tmp.name) / name)
        st.init(relay="ws://127.0.0.1:1")
        host = serve.Host(st, events="jsonl", read_stdin=False)
        host.credential_revocations.sync = _noop
        host.seat.cert = lambda: "cert"
        host.duel_name = name

        async def auth(ws, cert):
            await asyncio.sleep(0.05)
            relay.take(ws)
        host._auth = auth
        return host

    def _duel(self, spread_ms: int, seconds: float = DUEL):
        relay = DuelRelay()
        loop = VirtualLoop()
        samples = {"A": [], "B": []}
        emits = {"A": [], "B": []}

        def connect(url, **kw):
            return relay.current_ws()

        async def go():
            a, b = self._host(relay, "A"), self._host(relay, "B")
            for h in (a, b):
                h.emit = (lambda name: lambda kind, **kw: emits[name].append((loop.vt, kind, kw)))(h.duel_name)
            # connect() is called synchronously inside each host's own task; route by the task that calls it
            names = {}
            relay.current_ws = lambda: FakeWS(relay, names[asyncio.current_task()])
            ta = asyncio.create_task(a.relay_loop())
            names[ta] = "A"
            await asyncio.sleep(5)          # A holds the channel; then B (a copy of the same identity) starts
            tb = asyncio.create_task(b.relay_loop())
            names[tb] = "B"
            t0 = loop.vt
            while loop.vt - t0 < seconds:
                await asyncio.sleep(5)
                for name, h in (("A", a), ("B", b)):
                    samples[name].append((loop.vt - t0, h._replaced_n, h.replaced_recent()))
            for h in (a, b):
                h.stopping.set()
            for ws in list(filter(None, [relay.holder])):
                ws.kicked.set()
            done = await asyncio.wait_for(asyncio.gather(ta, tb, return_exceptions=True), 600)
            crashed = [r for r in done if isinstance(r, BaseException)]
            self.assertFalse(crashed, f"relay_loop died mid-duel: {crashed!r}")
            return t0

        with patch.object(serve, "connect", connect), patch.object(serve, "time", _Clock(loop)), \
                patch.object(serve.secrets, "randbelow", lambda n: min(spread_ms, n - 1)), \
                patch.object(clone_guard, "check", lambda st, **k: {"state": "unknown", "src": "test"}), \
                patch.object(asyncio, "to_thread", _inline), contextlib.redirect_stdout(io.StringIO()):
            try:
                t0 = loop.run_until_complete(go())
            finally:
                loop.close()
        takes = [(t - t0, n) for t, n in relay.takes if t >= t0]
        return takes, samples, emits

    def _check(self, spread_ms):
        takes, samples, emits = self._duel(spread_ms)
        gaps = [b[0] - a[0] for a, b in zip(takes, takes[1:])]
        self.assertGreater(len(takes), 10, takes)
        # after the first minutes the copies back off to the cap and stay there: no takeback within 1·2ⁿ fast steps again
        settled = [g for (t, _), g in zip(takes[1:], gaps[1:]) if t > 600]
        self.assertTrue(settled, takes)
        self.assertGreaterEqual(min(settled), serve.REPLACED_MAX,
                                f"spread {spread_ms}: a takeback came back to fast retries mid-duel: {takes}")
        for name in ("A", "B"):
            ns = [n for _, n, _ in samples[name] if n]
            self.assertEqual(ns, sorted(ns), f"{name}: the streak count fell back mid-duel: {samples[name]}")
            late = [(t, rec) for t, n, rec in samples[name] if t > 120]
            missing = [t for t, rec in late if not rec]
            self.assertFalse(missing, f"{name}: status lost relay_replaced at t={missing[:5]} (spread {spread_ms})")
            said = [kw for _, kind, kw in emits[name] if kind == "relay_fail" and "doctor" in kw.get("line", "")]
            self.assertEqual(len(said), 1, f"{name}: the duplicate is announced once per duel, not every few minutes: {said}")
        rate = len([t for t, _ in takes if t > 600]) / ((DUEL - 600) / 60)
        self.assertLess(rate, 1.0, f"spread {spread_ms}: {rate:.2f} takeovers/min at the cap")

    def test_duel_worst_jitter(self):
        self._check(500)      # both copies wait 1.5 × the cap: the widest gaps

    def test_duel_no_jitter(self):
        self._check(0)

    def test_duel_mid_jitter(self):
        self._check(250)

    def test_window_covers_other_copy_wait(self):
        """The window must outlast the other copy's longest wait plus both reconnects (seat + open + auth each)."""
        reconnect = serve.RELAY_OPEN_TIMEOUT + serve.resource_policy.OPEN_TIMEOUT + serve.AUTH_TIMEOUT
        self.assertGreater(serve.REPLACED_WINDOW, serve.REPLACED_MAX * 1.5 + 2 * reconnect)
        self.assertGreater(serve.REPLACED_SHOW, 2 * serve.REPLACED_MAX * 1.5 + 2 * reconnect,
                           "status keeps naming the duplicate across one full round of both copies' waits")

    def test_other_window_pairs(self):
        """Same class elsewhere on the relay leg: every 'is it still going on' window must outlast the wait in between."""
        reconnect = serve.RELAY_OPEN_TIMEOUT + serve.resource_policy.OPEN_TIMEOUT + serve.AUTH_TIMEOUT
        # clone-guard 4008: refused copies retry after DUPLICATE_RETRY × (1 + 0…0.5); status keeps the refusal 2 × that long
        at = EPOCH - (clone_guard.DUPLICATE_RETRY * 1.5 + reconnect)
        with patch.object(clone_guard.time, "time", lambda: EPOCH):
            self.assertIsNotNone(clone_guard.recent({"at": at, "count": 3}), "4008 status lapses between two refusals")
        # the relay's duel detector (relay/src/wire.ts DUEL_WINDOW_MS 60 s, DUEL_MAX 3) only sees a burst of takebacks; after a
        # refused copy's DUPLICATE_RETRY both copies must start a new streak (fast takebacks), so the window stays shorter
        self.assertLess(serve.REPLACED_WINDOW, clone_guard.DUPLICATE_RETRY)

    def test_long_duel_wait_stays_finite(self):
        """Days of duel: the streak count grows without bound; the wait must not overflow a float FAST_RETRY."""
        takes, samples, _ = self._duel_long()
        self.assertTrue(takes)
        self.assertTrue(all(n >= 1100 for _, n, _ in samples["A"] if n), samples["A"][:5])

    def _duel_long(self):
        with patch.object(serve, "FAST_RETRY", 0.5):
            relay_n = 1100
            orig = serve.Host.relay_loop

            async def seeded(h):     # a duel that has run for days: the count is past 2¹⁰²⁴ in FAST_RETRY × 2ⁿ
                h._replaced_n, h._replaced_t = relay_n, serve.time.monotonic()
                return await orig(h)
            with patch.object(serve.Host, "relay_loop", seeded):
                return self._duel(500, seconds=600)


if __name__ == "__main__":
    unittest.main()
