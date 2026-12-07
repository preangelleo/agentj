"""flap-1206: two live copies of one host identity (two `agentj serve`, or a state directory cloned / migrated to a second
computer) keep replacing each other at the relay (close 4001). Before: every 4001 arrived while the link was "up", so the
fast-retry counter reset and both copies took the channel back about once a second for as long as both ran (relay saw
353 replacements in 15 minutes on one channel); `relay_last` stayed empty and doctor said "host leg up".

- the first 4001 is still taken back at once (rescue watchdog handback, a stale socket of our own);
- a second 4001 inside REPLACED_WINDOW backs off (doubling, ≤ REPLACED_MAX) and the status carries `relay_replaced`;
- doctor names the duplicate even while the link happens to be up between kicks.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from websockets.asyncio.server import serve as ws_serve  # noqa: E402

from agentj import doctor, serve  # noqa: E402
from agentj.state import State  # noqa: E402

NONCE = "A" * 43


class KickingRelay:
    """Every host connection authenticates, then is replaced (close 4001) after `hold` s — the other copy took it."""

    def __init__(self, kicks: int, hold: float = 0.05):
        self.kicks, self.hold, self.times = kicks, hold, []

    async def handler(self, ws):
        with contextlib.suppress(Exception):
            self.times.append(time.monotonic())
            await ws.send(json.dumps({"t": "challenge", "n": NONCE}))
            await ws.recv()
            await ws.send(json.dumps({"t": "ok"}))
            if len(self.times) <= self.kicks:
                await asyncio.sleep(self.hold)
                return await ws.close(4001, "replaced")
            await ws.wait_closed()


class ReplacedDuel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = State(pathlib.Path(self.tmp.name) / "state")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, kicks: int, conns: int, timeout: float):
        relay = KickingRelay(kicks)

        async def go():
            async with ws_serve(relay.handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                self.st.init(relay=f"ws://127.0.0.1:{port}")
                host = serve.Host(self.st, events="jsonl", read_stdin=False)
                host.credential_revocations.sync = _noop
                task = asyncio.create_task(host.relay_loop())
                t0 = time.monotonic()
                while time.monotonic() - t0 < timeout and len(relay.times) < conns:
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.1)
                recent = getattr(host, "replaced_recent", lambda: None)()   # red run: pre-fix serve has no such method
                host.stopping.set()
                if host.ws is not None:
                    await host.ws.close()
                await asyncio.wait_for(task, 5)
                return host, recent

        with patch.object(serve, "FAST_RETRY", 0.1), contextlib.redirect_stdout(io.StringIO()):
            host, recent = asyncio.run(go())
        return relay, host, recent

    def test_repeated_4001_backs_off_and_is_named(self):
        relay, host, recent = self._run(kicks=4, conns=5, timeout=6.0)
        gaps = [b - a for a, b in zip(relay.times, relay.times[1:])]
        self.assertGreaterEqual(len(gaps), 3, gaps)
        self.assertLess(gaps[0], 0.4, f"the first 4001 is taken back at once: {gaps}")
        self.assertGreaterEqual(gaps[1], 0.4 + 0.05, f"the second 4001 waits FAST_RETRY × 4: {gaps}")
        self.assertGreaterEqual(gaps[2], 0.8 + 0.05, f"and doubles: {gaps}")
        self.assertIsNotNone(recent, "status carries relay_replaced while the duel is fresh")
        self.assertGreaterEqual(recent["count"], 2)
        downs = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if '"relay_down"' in x]
        self.assertTrue(downs and all(d.get("why") == "replaced" and d.get("code") == 4001 for d in downs), downs)

    def test_single_4001_is_quiet(self):
        relay, host, recent = self._run(kicks=1, conns=2, timeout=3.0)
        self.assertEqual(len(relay.times), 2)
        self.assertLess(relay.times[1] - relay.times[0], 0.4, "one replacement (watchdog handback) costs one fast retry")
        self.assertIsNone(recent, "one 4001 is not a duplicate identity")

    def test_old_streak_ages_out(self):
        self.st.init(relay="ws://127.0.0.1:1")
        host = serve.Host(self.st, events="jsonl", read_stdin=False)
        host.relay_replaced = {"at": int(time.time()) - int(serve.REPLACED_SHOW) - 5, "count": 9}
        self.assertIsNone(host.replaced_recent())
        host.relay_replaced = {"at": int(time.time()), "count": 3}
        self.assertEqual(host.replaced_recent()["count"], 3)


class DoctorNamesDuplicate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = State(pathlib.Path(self.tmp.name) / "state")
        self.st.init(relay="ws://127.0.0.1:1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_up_between_kicks_is_not_ok(self):
        res = {"relay_up": True, "relay_state": "up", "relay_replaced": {"at": int(time.time()), "count": 37}}
        with patch.object(doctor, "_serve_status", return_value=res), patch.object(doctor, "_fenced", return_value=False), \
                patch.object(doctor, "probe_host_leg", side_effect=AssertionError("never probe: it would replace serve")):
            status, summary, hint = doctor._host_leg(self.st, "ws://127.0.0.1:1")
        self.assertEqual(status, doctor.FAIL)
        self.assertIn("37", summary)
        self.assertIn("另一个 Agent J", summary)
        self.assertIn("agentj serve", hint)
        self.assertIn("另一台 Agent J 主机", hint)

    def test_plain_up_stays_ok(self):
        with patch.object(doctor, "_serve_status", return_value={"relay_up": True, "relay_replaced": None}), \
                patch.object(doctor, "_fenced", return_value=False):
            self.assertEqual(doctor._host_leg(self.st, "ws://127.0.0.1:1")[0], doctor.OK)


async def _noop(*a, **k):
    return None


if __name__ == "__main__":
    unittest.main()
