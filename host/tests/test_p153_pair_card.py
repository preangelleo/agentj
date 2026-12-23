"""P153: add a remote from a remote. A paired remote asks for a QR (signed `pair_new`); the new device that completes the
handshake waits; every paired remote that renders it (`pair1`) gets ONE `pair_device` card showing the 6-digit code; the first
signed answer decides (+ the remote's passkey when it has one); the others fold it away (`ask_done`); the opening remote hears
the outcome (`pair_ev`); the new device gets `approved`. Nothing is typed; the terminal / account routes keep working."""
import _hermetic  # noqa: F401,I001  (never the real ~/.local/state; see _hermetic.py)
import asyncio
import json
import os
import pathlib
import secrets
import sys
import tempfile
import time
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import approvals, controls, gate, pair_card, passkey, serve, wire  # noqa: E402
from agentj.noise import IKPSK2, CipherState, Handshake, Keypair  # noqa: E402

PASS = "test-passphrase-P153"
NEW = "网页 · Android Chrome"


def _raw(sk):
    return sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


class Remotes:
    """The far end of the relay socket: opens every frame the host writes with that connection's own Noise state (a frame that
    is out of order, for another connection or not encrypted fails right here)."""

    def __init__(self):
        self.recv, self.defrag, self.sent, self.ops, self.hs, self.out = {}, {}, [], [], {}, {}

    async def send(self, data):
        op, cid, payload = data[0], int.from_bytes(data[1:5], "big"), data[5:]
        self.ops.append((op, cid, payload))
        if op != wire.OP_DATA:
            return
        if payload[0] == wire.HS_RESP:
            self.hs[cid].read_message(payload[1:])
            return
        assert payload[0] == wire.DATA
        m = wire.unpad_json(self.recv[cid].decrypt(b"", payload[1:]), wire.MAX_JSON_P33)
        m = self.defrag.setdefault(cid, wire.Defrag()).feed(m)
        if m is not None:
            self.sent.append((cid, m))


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        st = serve.State(pathlib.Path(self.tmp.name) / "s")
        st.init(relay="ws://127.0.0.1:1")
        gate.set_passphrase(st, PASS)
        self.st = st
        self.host = serve.Host(st, events="jsonl", read_stdin=False)
        self.host.cfg = {**getattr(self.host, "cfg", {}), "web": "https://m.agentj.app", "relay": "wss://relay.agentj.app"}
        self.host.relay_up = True
        # The host's own send_app, encryption and relay framing run; only the socket is ours.
        self.wire = self.host.ws = Remotes()
        self.sent, self.ops = self.wire.sent, self.wire.ops
        self.keys = {}
        # two paired remotes that render the card (A = this computer's browser, B = the phone) and one old page (C)
        self.A = self._remote(10, "网页 · Linux Chrome", pair1=True)
        self.B = self._remote(11, "网页 · iOS Safari", pair1=True)
        self.C = self._remote(12, "网页 · iPad Safari", pair1=False)

    def tearDown(self):
        self.tmp.cleanup()

    def _remote(self, cid, name, pair1):
        pub, sk = os.urandom(32), Ed25519PrivateKey.generate()
        did = self.st.pair_device(pub, name, _raw(sk))["device"]
        self.keys[did] = sk
        k = os.urandom(32)
        self.wire.recv[cid] = CipherState(k)
        self.host.sessions[cid] = serve.Session(cid=cid, state="ready", device=did, pub=pub, name=name, p33=True, pair1=pair1,
                                                send=CipherState(k))
        return did

    def to(self, cid, t=None):
        return [o for c, o in self.sent if c == cid and (t is None or o.get("t") == t)]

    def _sign_control(self, did):
        n, ts = secrets.token_hex(16), int(time.time() * 1000)
        msg = controls.signed_message(self.host.channel, did, "pair_new", n, ts, controls.object_digest("pair_new", {}))
        return {"t": "pair_new", "r": "r1", "n": n, "ts": ts, "sig": wire.b64u(self.keys[did].sign(msg))}

    def _answer(self, did, card, ok=True, **extra):
        msg = approvals.signed_message(self.host.channel, did, card["id"], "allow" if ok else "deny",
                                       approvals.shown_digest(card["tool"], card["summary"]))
        return {"t": "answer", "id": card["id"], "ok": ok, "sig": wire.b64u(self.keys[did].sign(msg)), **extra}

    async def _open(self, by=None):
        by = by or self.A
        cid = next(c for c, s in self.host.sessions.items() if s.device == by)
        await self.host._app(self.host.sessions[cid], self._sign_control(by))
        return self.to(cid, "pair_link")[-1]

    async def _arrive(self, cid=20, name=NEW, caps=("p33", "lt1", "pair1")):
        """A new device: the real IKpsk2 handshake on the open pairing, then its encrypted hello, as relay frames."""
        p = self.host.pairing
        hs = self.wire.hs[cid] = Handshake(IKPSK2, True, Keypair.generate(), prologue=wire.pair_prologue(self.host.channel, p.pid),
                                           rs=self.host.kp.pub, psk=p.psk)
        await self._frame(cid, bytes([wire.PAIR_INIT]) + p.pid + hs.write_message(json.dumps({"v": 1, "name": name}).encode()))
        self.wire.out[cid], self.wire.recv[cid], h = hs.split()
        send = self.wire.out[cid]
        s = self.host.sessions[cid]
        self.assertEqual(s.h, h)
        hello = {"t": "hello", "caps": list(caps)}
        await self._frame(cid, bytes([wire.DATA]) + send.encrypt(b"", wire.pad_json(hello)))
        await self._settle()
        return s

    async def _frame(self, cid, data):
        await self.host.on_frame(bytes([wire.OP_DATA]) + cid.to_bytes(4, "big") + data)

    async def _settle(self):
        """Everything the host has started is out: real sends use worker threads, so wait for its tasks, not for spins of the
        loop. A card nobody has decided and a pairing that is still open may keep their waiters."""
        def busy(t):
            name, v = t.get_coro().__name__, getattr(t.get_coro().cr_frame, "f_locals", {})
            on = {"_pair_card_wait": lambda: v["a"].fut, "_pair_outcome": lambda: v["p"].done}.get(name)
            return not v or on is None or on().done()        # no locals: it has just returned
        end = time.monotonic() + 30
        await asyncio.sleep(0)
        while tasks := [t for t in self.host._bg_tasks if busy(t)]:
            self.assertLess(time.monotonic(), end, f"never finished: {tasks}")
            await asyncio.wait(tasks, timeout=0.05)

    # ------------------------------------------------------------------ the target flow
    def _with_passkey(self, cid):
        """230e3d150f (0.30.0 approved UV list, 'pair_device': "Add a remote with control over this host."): the pair
        card is require_passkey, so the approving remote answers with its own Face ID assertion over the card."""
        import test_p57_passkey as p57
        auth = p57.Authenticator()
        self.assertTrue(self.st.set_passkey(self.host.sessions[cid].pub, p57.pk_record(auth)))
        return auth

    def _answer_uv(self, did, auth, card):
        challenge = passkey.elevate_challenge(self.host.channel, did, card["id"], pair_card.PK_KIND, card["id"],
                                              approvals.shown_digest(card["tool"], card["summary"]))
        self.assertEqual(card["fa_ch"], wire.b64u(challenge))
        a = auth.assert_(challenge, b"u", ts=0, nonce=b"\0" * 16)
        return self._answer(did, card, fa={k: a[k] for k in ("id", "cd", "ad", "sig")})

    def test_scan_card_on_every_remote_any_one_confirms(self):
        bkey = self._with_passkey(11)

        async def go():
            link = await self._open()
            self.assertTrue(link["ok"])
            self.assertTrue(link["qr"].startswith("data:image/png;base64,"))
            self.assertRegex(link["link"], r"^https://m\.agentj\.app/[a-z2-7]{8}/#p=")   # P545: the seat's own page
            self.assertEqual(self.host.pairing.phone, self.A)
            s = await self._arrive()
            code = wire.safety_code(s.h)
            cards = {cid: self.to(cid, "ask") for cid in (10, 11, 12)}
            self.assertEqual(len(cards[10]), 1)
            self.assertEqual(len(cards[11]), 1)
            self.assertEqual(cards[12], [], "an old page that cannot render the card never gets it")
            card = cards[11][0]
            self.assertEqual(card["tool"], pair_card.TOOL)
            self.assertIn(f"{code[:3]} {code[3:]}", card["summary"], "the code is shown on the card, to compare")
            self.assertIn(NEW, card["summary"])
            self.assertGreater(card["ttl"], 200, "five minutes, not the old 120 s to type a code")
            self.assertEqual(self.to(20, "pair_wait")[0]["t"], "pair_wait", "the new device is told to wait, no code to type")
            self.assertEqual(self.to(10, "pair_ev")[0], {"t": "pair_ev", "ev": "pending", "name": NEW})
            self.assertTrue(cards[10][0]["passkey_required"])
            await self.host._app(self.host.sessions[11], self._answer_uv(self.B, bkey, card))
            # P525 state fanout checks the existing journal in a thread: await completion, not 20 scheduler spins.
            waiting = [t for t in self.host._bg_tasks if t.get_coro().__name__ == '_pair_card_wait']
            await asyncio.wait_for(asyncio.gather(*waiting), 3)
            await self._settle()
            return s
        s = asyncio.run(go())
        self.assertIn(s.device, self.st.devices())
        self.assertEqual(s.state, "ready")
        self.assertEqual(self.to(20, "approved")[0]["t"], "approved")
        for cid in (10, 11, 12):
            self.assertIn({"t": "ask_done", "id": self.to(11, "ask")[0]["id"], "result": "allow"}, self.to(cid),
                          "every remote folds the card (the old page ignores an unknown id)")
        self.assertEqual(self.to(10, "pair_ev")[-1], {"t": "pair_ev", "ev": "approved", "name": NEW})
        self.assertIsNone(self.host.pairing)
        log = self.st.root.joinpath("approvals.log").read_text() if self.st.root.joinpath("approvals.log").exists() else ""
        self.assertIn(pair_card.TOOL, log)
        self.assertIn(self.B, log, "the approving remote and its signature are on record")
        self.assertNotIn(wire.safety_code(s.h), log, "the code itself is never logged")

    def test_cancel_on_a_remote_refuses_the_new_device(self):
        async def go():
            await self._open()
            s = await self._arrive()
            card = self.to(10, "ask")[0]
            await self.host._app(self.host.sessions[10], self._answer(self.A, card, ok=False))
            await self._settle()
            return s
        s = asyncio.run(go())
        self.assertNotIn(s.device, self.st.devices())
        self.assertNotIn(20, self.host.sessions)
        self.assertIn((wire.OP_CLOSE, 20, b""), self.ops)
        self.assertEqual(self.to(10, "pair_ev")[-1]["ev"], "denied")
        self.assertIn("deny", [o.get("result") for o in self.to(11, "ask_done")])

    # ------------------------------------------------------------------ the bar is not lowered
    def test_bad_or_missing_signature_and_old_pages_decide_nothing(self):
        async def go():
            await self._open()
            s = await self._arrive()
            card = self.to(11, "ask")[0]
            bad = self._answer(self.B, card)
            bad["sig"] = wire.b64u(os.urandom(64))
            await self.host._app(self.host.sessions[11], bad)
            await self.host._app(self.host.sessions[12], self._answer(self.C, card))   # signed, but never shown the card
            await self._settle()
            self.assertEqual(s.state, "pending")
            self.assertNotIn(s.device, self.st.devices())
            self.host._pair_card_end(s)
            await self._settle()
        asyncio.run(go())
        log = self.st.log_path.read_text()
        self.assertIn('"reason": "bad_signature"', log)
        self.assertIn('"reason": "no_pair1"', log)

    def test_a_remote_with_a_passkey_must_use_it(self):
        self.st.set_passkey(self.host.sessions[11].pub,
                            {"id": wire.b64u(b"\x07" * 16), "pub": wire.b64u(os.urandom(77)), "alg": -7, "count": 0,
                             "rp": "m.agentj.app", "at": int(time.time())})
        self.assertIsNotNone(self.st.passkey_of_device(self.B))

        async def go():
            await self._open()
            s = await self._arrive()
            card = self.to(11, "ask")[0]
            self.assertTrue(card.get("passkey_required"))
            want = passkey.elevate_challenge(self.host.channel, self.B, card["id"], pair_card.PK_KIND, card["id"],
                                             approvals.shown_digest(card["tool"], card["summary"]))
            self.assertEqual(card["fa_ch"], wire.b64u(want))
            # 230e3d150f (0.30.0 UV list): pairing needs Face ID on every remote; one without a key gets no challenge
            other = self.to(10, "ask")[0]
            self.assertTrue(other.get("passkey_required"))
            self.assertNotIn("fa_ch", other)
            await self.host._app(self.host.sessions[11], self._answer(self.B, card))     # no Face ID
            await self._settle()
            self.assertEqual(s.state, "pending")
            self.host._pair_card_end(s)
            await self._settle()
        asyncio.run(go())
        self.assertIn('"reason": "passkey_required"', self.st.log_path.read_text())

    def test_pair_new_needs_a_valid_signature_and_a_pair1_page(self):
        async def go():
            obj = self._sign_control(self.A)
            obj["sig"] = wire.b64u(os.urandom(64))
            await self.host._app(self.host.sessions[10], obj)
            self.assertEqual(self.to(10, "pair_link")[-1], {"t": "pair_link", "r": "r1", "ok": False, "why": "bad_signature"})
            await self.host._app(self.host.sessions[12], self._sign_control(self.C))
            self.assertEqual(self.to(12, "pair_link"), [])
            self.assertIsNone(self.host.pairing)
        asyncio.run(go())

    def test_one_pairing_at_a_time(self):
        async def go():
            await self._open(self.A)
            link = await self._open(self.B)
            self.assertEqual((link["ok"], link["why"]), (False, "busy"))
            again = await self._open(self.A)                 # the same remote may simply open a fresh QR
            self.assertTrue(again["ok"])
            await self._settle()
            self.assertEqual(self.to(10, "pair_ev")[-1]["ev"], "replaced")
        asyncio.run(go())

    def test_closing_the_qr_sheet_ends_the_pairing(self):
        async def go():
            await self._open()
            s = await self._arrive()
            await self.host._app(self.host.sessions[10], {"t": "pair_stop"})
            await self._settle()
            return s
        s = asyncio.run(go())
        self.assertIsNone(self.host.pairing)
        self.assertNotIn(20, self.host.sessions)
        self.assertIn("gone", [o.get("result") for o in self.to(11, "ask_done")])

    def test_the_new_device_leaving_is_logged_and_folds_the_card(self):
        """10-12 09:52 Leo's Mac Chrome was dropped by the relay (4029) while pending: `agentj pair` said 「手机断开了」 but
        host.log had no line for the newcomer itself. Now `pair_gone` names it."""
        async def go():
            await self._open()
            s = await self._arrive()
            await self.host.on_frame(bytes([wire.OP_GONE]) + (20).to_bytes(4, "big"))
            await self._settle()
            return s
        s = asyncio.run(go())
        self.assertIsNone(self.host.pairing)
        self.assertIn("gone", [o.get("result") for o in self.to(11, "ask_done")])
        evs = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if x.strip()]
        gone = [e for e in evs if e.get("ev") == "pair_gone"]
        self.assertEqual([(e["cid"], e["device"], e["phase"]) for e in gone], [(20, s.device, "pending")])
        self.assertNotIn("dev_gone", [e.get("ev") for e in evs], "dev_gone stays for ready remotes only")

    # ------------------------------------------------------------------ the other routes still work, and fold the card
    def test_terminal_code_still_works_and_folds_the_card(self):
        async def go():
            p = serve.Pairing(os.urandom(16), os.urandom(32), time.time() + 60, time.monotonic() + 60, ctl=None)
            self.host.pairing = p
            s = await self._arrive()
            self.assertEqual(len(self.to(11, "ask")), 1, "a terminal `agentj pair` pairing also reaches the remotes")
            res = await self.host.decide(p, wire.safety_code(s.h), PASS)
            await self._settle()
            return res
        res = asyncio.run(go())
        self.assertEqual(res["ev"], "approved")
        self.assertIn("gone", [o.get("result") for o in self.to(11, "ask_done")])

    def test_no_remote_yet_no_card(self):
        for did in list(self.st.devices()):
            asyncio.run(self.host.revoke(did))

        async def go():
            p = serve.Pairing(os.urandom(16), os.urandom(32), time.time() + 60, time.monotonic() + 60, ctl=None)
            self.host.pairing = p
            s = await self._arrive()
            self.assertEqual(s.card, "")
            self.assertEqual(self.to(20, "pair_wait"), [], "the first remote still uses the terminal / account page")
            self.assertLessEqual(s.deadline - time.monotonic(), serve.APPROVE_TTL + 1)
        asyncio.run(go())

    # ------------------------------------------------------------------ pair_wait: one fixed notice, to one device (§3.3)
    def _to_new(self, cid=20):
        """Every app frame the new device got, plus how many frames of any kind."""
        return self.to(cid), sum(1 for o, c, _ in self.ops if o == wire.OP_DATA and c == cid)

    async def _waiting(self):
        """A device that waits with its card out and has been told so: (session, its card, frames so far)."""
        await self._open()
        s = await self._arrive()
        got, frames = self._to_new()
        self.assertEqual([m["t"] for m in got], ["pair_wait"])
        self.assertEqual(frames, 2, "the handshake answer and the notice, nothing else")
        return s, self.host.asks[s.card], frames

    async def _quiet(self, s, frames, why):
        await self.host._send_pair_wait(s)
        self.assertEqual(self._to_new()[1], frames, why)

    async def _end(self, s):
        self.host._pair_card_end(s)
        await self._settle()

    def test_pair_wait_is_only_the_word_and_the_seconds_left(self):
        async def go():
            s, a, _ = await self._waiting()
            m = self.to(20)[0]
            self.assertEqual(set(m), {"t", "ttl"})
            self.assertIs(type(m["ttl"]), int)
            self.assertTrue(serve.APPROVE_TTL < m["ttl"] <= pair_card.CARD_TTL, m)
            self.assertEqual(sum(1 for _, o in self.sent if o.get("t") == "pair_wait"), 1, "no other connection gets it")
            self.assertEqual(s.state, "pending", "the notice approves nothing")
            self.assertNotIn(s.device, self.st.devices())
            await self._end(s)
        asyncio.run(go())

    def test_no_card_no_pair_wait(self):
        async def go():
            s, a, frames = await self._waiting()
            rid, s.card = s.card, ""
            await self._quiet(s, frames, "no card on this session")
            s.card = secrets.token_hex(16)
            await self._quiet(s, frames, "a card id nobody holds")
            other = self._foreign_card(a)
            s.card = other
            await self._quiet(s, frames, "a card of another kind")
            self.host.asks.pop(other)
            s.card = rid
            await self._end(s)
        asyncio.run(go())

    def _foreign_card(self, a):
        """A live card of the host's own, of the same shape, that is not a pairing's (the approval-password reset)."""
        from agentj import pass_reset
        rid = secrets.token_hex(16)
        x = self.host.asks[rid] = serve.Ask(rid, pass_reset.TOOL, a.summary, a.digest, a.tool_input, a.input_sha, a.deadline,
                                            asyncio.get_running_loop().create_future())
        self.host._bind_native_ask(x, "pass_reset", 1)
        self.assertTrue(self.host._native_ask_live(x))
        return rid

    def test_a_page_without_pair1_gets_no_pair_wait(self):
        """PROTOCOL §3 item 10: without the capability on either side none of these messages is sent; the card is out all the same."""
        async def go():
            await self._open()
            s = await self._arrive(caps=("p33", "lt1"))
            self.assertEqual(len(self.to(10, "ask")), 1)
            self.assertEqual(self._to_new(), ([], 1), "only the handshake answer")
            await self._end(s)
        asyncio.run(go())

    def test_refused_no_pair_wait(self):
        async def go():
            s, a, frames = await self._waiting()
            await self.host._app(self.host.sessions[10], self._answer(self.A, self.to(10, "ask")[0], ok=False))
            self.assertTrue(a.fut.done())
            self.assertIs(self.host.sessions.get(20), s, "refused, the connection not closed yet")
            await self._quiet(s, frames, "refused a moment ago")
            await self._settle()
            self.assertNotIn(20, self.host.sessions)
            await self._quiet(s, frames, "refused and closed")
        asyncio.run(go())

    def test_refused_while_the_notice_waits_for_the_wire(self):
        async def go():
            s, a, frames = await self._waiting()
            async with self.host.send_lock:                       # another frame is on its way out
                late = asyncio.create_task(self.host._send_pair_wait(s))
                await asyncio.sleep(0)
                a.fut.set_result(("deny", self.A, self.st.sign_key(self.A), None))
            await late
            self.assertEqual(self._to_new()[1], frames, "checked again once the wire is free")
            await self._settle()
        asyncio.run(go())

    def test_timed_out_no_pair_wait(self):
        async def go():
            s, a, frames = await self._waiting()
            card, mine = a.deadline, s.deadline
            s.deadline = time.monotonic() - 1
            await self._quiet(s, frames, "the device's own time is up")
            s.deadline, a.deadline = mine, time.monotonic() - 1
            await self._quiet(s, frames, "the card's time is up")
            a.deadline = card
            await self._end(s)
        asyncio.run(go())

    def test_another_session_no_pair_wait(self):
        async def go():
            s, a, frames = await self._waiting()
            p = self.host.pairing
            twin = serve.Session(cid=20, state="pending", mode="pair", device=s.device, pub=s.pub, name=s.name, h=s.h, send=s.send,
                                 deadline=s.deadline, card=s.card)
            self.host.sessions[20] = twin                          # the same connection number, another session
            await self._quiet(s, frames, "the session that opened the card is gone")
            await self._quiet(twin, frames, "the new session has no card of its own")
            self.host.sessions[20] = s
            self.host.pairing = None
            await self._quiet(s, frames, "this pairing is over")
            self.host.pairing = p
            s.state = "ready"
            await self._quiet(s, frames, "no longer waiting")
            s.state = "pending"
            await self._end(s)
        asyncio.run(go())

    def test_a_waiting_device_gets_no_other_app_message(self):
        async def go():
            s, a, frames = await self._waiting()
            for m in ({"t": "msg", "text": "secret"}, {"t": "approved"}, {"t": "ready"}, {"t": "pair_wait", "ttl": 9},
                      {"t": "ask_done", "id": s.card, "result": "allow"}):
                self.assertFalse(await self.host.send_app(s, m), m)
            await self.host._send_ready(lambda x: {"t": "msg", "text": "secret"})
            await self.host._send_device(s.device, {"t": "msg", "text": "secret"})
            self.assertEqual(len(self.to(10, "msg")), 1, "the paired remotes do get it")
            send = self.wire.out[20]
            for m in ({"t": "say", "text": "hi"}, {"t": "hist_get"}, {"t": "pair_new"}, {"t": "ping"}):
                await self._frame(20, bytes([wire.DATA]) + send.encrypt(b"", wire.pad_json(m)))
            await self._settle()
            self.assertEqual(self._to_new()[1], frames, "and nothing it says is answered")
            self.assertEqual(s.state, "pending")
            await self._end(s)
        asyncio.run(go())

    def test_card_text_is_one_language(self):
        zh = pair_card.summary("zh", NEW, "123456", {"evict": {"name": "旧手机"}, "limit": 5}, when=0)
        en = pair_card.summary("en", "Web · Android Chrome", "123456", {"replaces": {"name": "old"}}, when=0)
        self.assertIn("对照码：123 456", zh)
        self.assertIn("旧手机", zh)
        self.assertNotRegex(en, "[一-鿿]")
        self.assertIn("Match code: 123 456", en)


if __name__ == "__main__":
    unittest.main()
