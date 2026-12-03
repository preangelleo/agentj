"""0394: a reply written while the host's relay link is being taken away still reaches the remote, once.

Field case (2026-12-03): serve's event loop stalled, the rescue watchdog took the channel's host socket, the relay closed
serve's own socket with 4001 "replaced", serve reconnected two seconds later and both remotes resumed. This drives the real
`serve.Host.run()` against the stand-in relay with a paired p33 remote and takes the host link away in three ways —
4001 replaced, a relay restart (1012, every socket), a cut network (TCP abort, no close frame) — at the moment a reply is
written:

- turn A is open on the remote; its reply + end=done are written right after the relay has closed the host socket and
  before the host has noticed (the frame goes into a dead socket);
- turn B is added, complete, while the host has no relay link at all.

After the host is back and the remote resumes, the remote's history has both replies, each on exactly one turn, done.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import pathlib
import shutil
import sys
import tempfile
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from fakerelay import FakeRelay  # noqa: E402

from agentj import serve, wire  # noqa: E402
from agentj.noise import IK, Handshake, Keypair  # noqa: E402
from agentj.state import State  # noqa: E402

REPLY_A, REPLY_B = "reply-A written as the link was replaced", "reply-B written while the link was down"


class Relay(FakeRelay):
    async def _handler(self, ws):
        with contextlib.suppress(Exception):   # a socket this test takes away ends its handler: expected, not noise
            await super()._handler(ws)

    def take_host(self, ch, how):
        """Returns once the relay side has let go of the host socket (and, for restart / cut, of every remote)."""
        async def go():
            host = self.hosts[ch]
            devs = [d for c, d in self.devs.values() if c == ch]
            if how == "replaced":
                await host.close(4001, "replaced")
            elif how == "restart":
                await asyncio.gather(*(w.close(1012, "restart") for w in (host, *devs)), return_exceptions=True)
            else:
                for w in (host, *devs):
                    w.transport.abort()
        asyncio.run_coroutine_threadsafe(go(), self.loop).result(10)


class Remote:
    """A paired p33 remote that resumes like web/public/js/session.js and keeps the last copy of every history turn."""

    def __init__(self, relay_url, st):
        self.relay_url, self.st, self.kp, self.turns, self.frames = relay_url, st, Keypair.generate(), {}, 0

    def resume(self, want, timeout=20.0, settle=1.0):
        """Connect, RESUME, then read until `want(self.turns)` holds and nothing more arrived for `settle` s."""
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect
        ch, end = self.st.config()["channel"], time.monotonic() + timeout
        ws = connect(f"{self.relay_url}/v1/dev/{ch}", open_timeout=10).__enter__()
        try:
            while True:
                m = ws.recv(end - time.monotonic())
                if isinstance(m, str) and json.loads(m) == {"t": "host", "up": True}:
                    break
            hs = Handshake(IK, True, self.kp, prologue=wire.resume_prologue(ch), rs=self.st.host_keypair().pub)
            ws.send(bytes([wire.RESUME_INIT]) + hs.write_message(b"{}"))
            m = self._bin(ws, end - time.monotonic())
            hs.read_message(m[1:])
            send, recv, _ = hs.split()
            ws.send(bytes([wire.DATA]) + send.encrypt(b"", wire.pad_json({"t": "hello", "caps": [wire.CAP_P33]})))
            while True:
                try:
                    m = self._bin(ws, settle if want(self.turns) else max(0.05, end - time.monotonic()))
                except TimeoutError:
                    return want(self.turns)
                except ConnectionClosed:
                    return False
                obj = wire.unpad_json(recv.decrypt(b"", m[1:]), wire.MAX_JSON_P33)
                if obj.get("t") == "hist_turn":
                    self.frames += 1
                    self.turns[obj["turn"]["id"]] = obj["turn"]
        finally:
            with contextlib.suppress(Exception):
                ws.close()

    @staticmethod
    def _bin(ws, timeout):
        while True:
            m = ws.recv(timeout)
            if isinstance(m, bytes):
                return m


class ReplyWhileTheHostLinkIsTaken(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aj394-", dir="/tmp")           # short: AF_UNIX paths ≤ ~107 bytes
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.relay = Relay().__enter__()
        self.addCleanup(self.relay.__exit__)
        self.st = State(pathlib.Path(self.tmp) / "st")
        self.st.init(relay=self.relay.url, web="https://m.agentj.app")

    def _run(self, how):
        remote = Remote(self.relay.url, self.st)
        self.st.pair_device(remote.kp.pub, "0394 remote")
        ch = self.st.config()["channel"]

        async def up(host, want=True):
            end = time.monotonic() + 20
            while (host.relay_up and host.ws is not None) != want and time.monotonic() < end:
                await asyncio.sleep(0.002)
            self.assertEqual(host.relay_up, want, f"relay_up never became {want}")

        async def go():
            host = serve.Host(self.st, events="quiet", read_stdin=False)
            run = asyncio.create_task(host.run())
            try:
                await up(host)
                a = host.hist_add({"k": "host", "text": "question A"}, "", "open")["id"]
                self.assertTrue(await asyncio.to_thread(remote.resume, lambda t: a in t), "the remote never got turn A")
                self.assertEqual(remote.turns[a]["end"], "open")
                reader = asyncio.create_task(asyncio.to_thread(      # the remote stays connected while the link goes
                    remote.resume, lambda t: False, 3.0))
                await asyncio.sleep(0.5)
                await asyncio.to_thread(self.relay.take_host, ch, how)
                host.hist_update(a, append=REPLY_A, end="done")       # the host has not noticed yet: a dead socket
                await up(host, False)
                b = host.hist_add({"k": "host", "text": "question B"}, REPLY_B, "done")["id"]
                await up(host)
                await reader
                done = lambda t: all(i in t and t[i]["end"] == "done" for i in (a, b))   # noqa: E731
                got = await asyncio.to_thread(remote.resume, done, 15.0)
                return a, b, got
            finally:
                host.stopping.set()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(run, 20)

        a, b, got = asyncio.run(go())
        seen = {i: (t["reply"]["text"], t["end"]) for i, t in remote.turns.items()}
        self.assertTrue(got, f"{how}: the remote is missing a finished reply after it resumed: {seen}")
        self.assertEqual(seen[a], (REPLY_A, "done"))
        self.assertEqual(seen[b], (REPLY_B, "done"))
        for text in (REPLY_A, REPLY_B):                                # once: no second turn carries the same reply
            self.assertEqual([i for i, (r, _) in seen.items() if text in r].__len__(), 1, seen)
        events = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if x.strip()]
        downs = [e for e in events if e.get("ev") == "relay_down" and e.get("phase") == "up"]
        self.assertEqual(len(downs), 1, downs)
        return downs[0]

    def test_replaced_4001(self):
        down = self._run("replaced")
        self.assertEqual((down["code"], down["why"]), (4001, "replaced"))

    def test_relay_restart(self):
        self.assertEqual(self._run("restart")["code"], 1012)

    def test_network_cut(self):
        self.assertIsNone(self._run("cut")["code"])


if __name__ == "__main__":
    unittest.main()
