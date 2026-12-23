"""vr-cloud-unlink-false-change-1223: `agentj unlink` was refused with "Account changed during approval" when nothing had changed.

The confirmation compared the whole account record, and this host's own reports write `last_seq` into it every minute and at
every phone connection. What is compared now is unlink_subject.of: account, host, seat, binding, list of remotes.

Real here: `agentj unlink` as its own process, serve's control socket, Host.ask, the signed + Face ID answer of a paired remote,
the Reporter, and a control plane that verifies every report. Stand-ins: the remote's browser and authenticator (test_l1 /
test_p57_passkey), and in `CliRecheck` serve's answer on the socket."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

HOST = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import test_p366_hooks as p366  # noqa: E402
import test_p547_peer as p547  # noqa: E402
import test_p57_passkey as p57  # noqa: E402
from _p541_device import Phone, _owner_host  # noqa: E402
from agentj import cloud, hooks  # noqa: E402
from fakecp import FakeCP  # noqa: E402
from test_l1 import _ready, _state  # noqa: E402

WAIT = 60          # upper bound of every wait; each ends as soon as its condition holds
NOT_VERIFIED = "主人验证未完成，未解绑账号 / Fresh owner verification unavailable; account unchanged."
NAMED = {"account": "账号（acme-co → other-co）", "host": "主机身份", "seat": "席位", "generation": "绑定代次",
         "remotes": "遥控器名单（新增 1 个）"}


def rewrite(st, **fields):
    """The account record with some fields changed, by its one writer."""
    cloud.write_cloud(st, {**cloud.read_cloud(st), **fields})


def new_identity(st):
    raw = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                     serialization.NoEncryption())
    st.write_private(st.ed25519_path, raw)


CHANGE = {"account": lambda st: rewrite(st, tenant={"slug": "other-co", "name": "Acme"}),
          "host": new_identity,
          "seat": lambda st: rewrite(st, host_id="h_other"),
          "generation": lambda st: rewrite(st, linked_at=cloud.read_cloud(st)["linked_at"] + 1),
          "remotes": lambda st: st.add_device(os.urandom(32), "another remote")}


class Linked(unittest.IsolatedAsyncioTestCase):
    """A linked host with one paired remote, serve's control socket, and the control plane its reports go to."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-1223-", dir="/tmp", ignore_cleanup_errors=True)   # short: unix socket paths
        self.addCleanup(tmp.cleanup)
        self.cp = FakeCP().__enter__()
        self.addCleanup(self.cp.__exit__)
        self.st = _state(tmp.name)
        cloud.write_cloud(self.st, {"api": self.cp.url, "host_id": "h_1", "tenant": {"slug": "acme-co", "name": "Acme"},
                                    "linked_at": int(time.time() * 1000) - 5000, "last_seq": 0, "via": "seat"})
        self.cp.seat_host = "h_1"                                     # MERGE: #35 removes the remotes when the account page has no such seat
        self.cp.seat_channel_bound.add(cloud.channel_of(self.st))
        self.h = _owner_host(self.st, [])
        self.h.ask_ttl = WAIT
        self.ph = Phone(self.st, with_passkey=True)
        self.s = _ready(self.h, self.ph)
        self.h.relay_up = True                                       # MERGE: #35 says so on stdout when no card can arrive
        self.h.credential_revocations.for_unlink = mock.AsyncMock(return_value={"ok": True})     # MERGE: #35 syncs first
        server = await asyncio.start_unix_server(self.h.on_ctl, str(self.st.sock_path))
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)

    async def unlink(self):
        """`agentj unlink` in its own process → a task that ends as (exit code, stdout, stderr)."""
        env = {**os.environ, "AGENTJ_STATE_DIR": str(self.st.root), "PYTHONPATH": str(HOST), "no_proxy": "127.0.0.1"}
        env.pop("AGENTJ_API_URL", None)
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", "agentj.cli", "unlink", cwd=HOST, env=env,
                                                 stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.PIPE)

        async def end():
            out, err = await p.communicate()
            return p.returncode, out.decode(), err.decode()
        t = asyncio.create_task(end())
        self.addAsyncCleanup(self._kill, p, t)
        return t

    @staticmethod
    async def _kill(p, t):
        if p.returncode is None:
            p.kill()
        await asyncio.gather(t, return_exceptions=True)

    async def card(self, task):
        """The card on the remote, once `agentj unlink` has asked."""
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            live = [a for a in self.h.asks.values() if not a.fut.done()]
            if live:
                self.assertEqual(live[0].tool, "agentj unlink")
                return live[0]
            if task.done():
                self.fail(f"no card: {task.result()}")
            await asyncio.sleep(.01)
        self.fail("no card")

    def signed(self, card, ok=True):
        return self.ph.answer(self.h._ask_msg(card, self.s), ok)

    async def answer(self, card, ok=True):
        await self.h._answer(self.s, self.signed(card, ok))

    async def heartbeat(self):
        res = await self.h.reporter.send_once("heartbeat")
        self.assertEqual(res.kind, "ok", res)

    def kept(self, code, out):
        """Refused, nothing told to the account, the record still there."""
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(self.cp.seat_leaves, [])
        self.assertTrue(self.st.cloud_path.exists())

    def unlinked(self, res):
        code, out, err = res
        self.assertEqual(code, 0, err)
        self.assertIn("已删掉这台Agent J 主机上的账号记录（账号 acme-co）", out)
        self.assertEqual(len(self.cp.seat_leaves), 1)
        self.assertFalse(self.st.cloud_path.exists())


class Confirm(Linked):
    async def test_100_heartbeats_during_the_confirmation_unlink_at_the_first_try(self):
        t = await self.unlink()
        card = await self.card(t)
        first = cloud.read_cloud(self.st)["last_seq"]
        for _ in range(100):
            await self.heartbeat()
        self.assertEqual(len(self.cp.reports), 100)
        self.assertGreaterEqual(cloud.read_cloud(self.st)["last_seq"], first + 100)
        await self.answer(card)
        self.unlinked(await t)

    async def test_what_a_connected_phone_writes_is_no_change_either(self):
        cloud._store_no_language(self.st, "h_1", {"at": 1, "agent": cloud.AGENT, "api": self.cp.url})
        t = await self.unlink()
        card = await self.card(t)
        before = self.st.devices()[self.ph.did]
        self.st.touch_seen(self.ph.did)                                             # the phone connected
        self.assertTrue(self.st.passkey_count(self.ph.did, before["pk"]["id"], 7))   # … and used Face ID
        self.assertNotEqual(self.st.devices()[self.ph.did], before)
        cloud._store_no_language(self.st, "h_1", None)                              # … and the server learned a report key
        rewrite(self.st, tenant={"slug": "acme-co", "name": "Acme Inc."})           # … and shows another display name
        self.ph.auth.count = 7
        await self.answer(card)
        self.unlinked(await t)

    async def test_each_real_change_is_refused_and_named(self):
        """One change at a time while the card is open; the owner then says yes."""
        for what, change in CHANGE.items():
            with self.subTest(what=what):
                record, devices, key = (p.read_bytes() for p in (self.st.cloud_path, self.st.devices_path, self.st.ed25519_path))
                t = await self.unlink()
                card = await self.card(t)
                sig = self.signed(card)
                change(self.st)
                changed = self.st.cloud_path.read_bytes()
                await self.h._answer(self.s, sig)
                code, out, err = await t
                self.kept(code, out)
                self.assertEqual(self.st.cloud_path.read_bytes(), changed)
                self.assertIn("没有解绑：确认期间变了的是：" + NAMED[what], err)
                self.assertEqual([n for n in ("账号（", "主机身份", "席位", "绑定代次", "遥控器名单（") if n in err],
                                 [{"account": "账号（", "remotes": "遥控器名单（"}.get(what, NAMED[what])], "only that one is named")
                for s in ("agentj status", "agentj devices", "agentj unlink", "agentj revoke", "Not unlinked"):
                    self.assertIn(s, err)
                for p, b in ((self.st.cloud_path, record), (self.st.devices_path, devices), (self.st.ed25519_path, key)):
                    self.st.write_private(p, b)

    async def test_another_remote_removed_or_swapped_is_refused(self):
        other = self.st.add_device(os.urandom(32), "tablet")
        for new, words in ((False, "遥控器名单（移除 1 个）"), (True, "遥控器名单（新增 1 个，移除 1 个）")):
            with self.subTest(new=new):
                devices = self.st.devices_path.read_bytes()
                t = await self.unlink()
                card = await self.card(t)
                self.st.remove_device(other)
                if new:
                    self.st.add_device(os.urandom(32), "tablet")             # the same name, another remote
                await self.answer(card)
                code, out, err = await t
                self.kept(code, out)
                self.assertIn(words, err)
                self.st.write_private(self.st.devices_path, devices)

    async def test_a_record_that_went_away_says_so(self):
        t = await self.unlink()
        card = await self.card(t)
        cloud.delete_cloud(self.st)
        await self.answer(card)
        code, out, err = await t
        self.assertEqual((code, out, self.cp.seat_leaves), (1, "", []))
        self.assertIn("账号记录已经没有了", err)
        self.assertIn("agentj login", err)

    async def test_an_old_confirmation_does_not_count_for_what_is_there_now(self):
        """The request with the hash of the former binding opens no card; the former signed answer opens nothing either."""
        from agentj import names
        t = await self.unlink()
        card = await self.card(t)
        old = json.loads(json.dumps(self.signed(card)))
        asked = [a for a in self.h.asks.values()][0].envelope
        await self.answer(card, False)
        await t
        from agentj import unlink_subject
        digest = unlink_subject.digest(unlink_subject.of(self.st, cloud.read_cloud(self.st)))
        # the same subject: the second request is a new card, and the first card's yes does not answer it
        t = await self.unlink()
        card = await self.card(t)
        self.assertNotEqual(card.envelope["nonce"], asked["nonce"])
        await self.h._answer(self.s, old)
        await self.h._answer(self.s, {**old, "id": card.rid})
        self.assertFalse(card.fut.done())
        await self.answer(card, False)
        self.kept(*(await t)[:2])
        # another binding: the old hash is refused before anybody is asked
        CHANGE["generation"](self.st)
        res = await asyncio.to_thread(names.ctl_call, self.st, {"cmd": "uv_security", "command": "agentj unlink",
                                                                "target_sha256": digest}, WAIT)
        self.assertEqual(res, {"ok": False, "error": "target_changed"})
        self.assertFalse([a for a in self.h.asks.values() if not a.fut.done()])

    async def test_an_expired_confirmation_is_refused_and_a_new_one_works(self):
        t = await self.unlink()
        card = await self.card(t)
        late = self.signed(card)
        card.deadline = time.monotonic() - 1
        await self.h._answer(self.s, late)
        self.assertFalse(card.fut.done())
        card.fut.set_result(("deny", None, None, None))                       # what the timeout does
        code, out, err = await t
        self.kept(code, out)
        self.assertEqual(err.strip(), NOT_VERIFIED)
        t = await self.unlink()                                                # started by the owner, not by us
        await self.answer(await self.card(t))
        self.unlinked(await t)

    async def test_the_card_timing_out_by_itself_unlinks_nothing(self):
        self.h.ask_ttl = 1
        t = await self.unlink()
        late = self.signed(await self.card(t))
        code, out, err = await t
        self.kept(code, out)
        self.assertEqual(err.strip(), NOT_VERIFIED)
        await self.h._answer(self.s, late)                                     # the owner's yes, too late
        await asyncio.sleep(.1)
        self.kept(1, "")

    async def test_the_owners_no_is_said_as_that_and_asks_once(self):
        t = await self.unlink()
        card = await self.card(t)
        CHANGE["remotes"](self.st)
        with mock.patch.object(self.h, "ask", side_effect=AssertionError("a second card")):
            await self.answer(card, False)
            code, out, err = await t
        self.kept(code, out)
        self.assertEqual(err.strip(), NOT_VERIFIED)

    async def test_a_yes_without_face_id_unlinks_nothing(self):
        t = await self.unlink()
        card = await self.card(t)
        obj = self.signed(card)
        obj.pop("fa")
        await self.h._answer(self.s, obj)
        self.assertFalse(card.fut.done())
        await self.answer(card, False)
        code, out, err = await t
        self.kept(code, out)
        self.assertEqual(err.strip(), NOT_VERIFIED)


class CliRecheck(Linked):
    """A change between serve's answer and the removal: the command's own second look. serve is a stand-in here."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.reply, self.then, self.asked = {"ok": True, "error": None}, None, 0
        from agentj import list_approval

        async def security(host, req):
            self.asked += 1
            if self.then:
                self.then(self.st)
            return self.reply
        p = mock.patch.object(list_approval, "security", security)
        p.start()
        self.addCleanup(p.stop)

    async def test_each_change_after_the_answer_is_refused(self):
        for what, change in CHANGE.items():
            with self.subTest(what=what):
                record, devices, key = (p.read_bytes() for p in (self.st.cloud_path, self.st.devices_path, self.st.ed25519_path))
                self.then = change
                code, out, err = await (await self.unlink())
                self.kept(code, out)
                self.assertIn(NAMED[what], err)
                for p, b in ((self.st.cloud_path, record), (self.st.devices_path, devices), (self.st.ed25519_path, key)):
                    self.st.write_private(p, b)
        self.assertEqual(self.asked, len(CHANGE), "one request each: never tried again by itself")

    async def test_a_heartbeat_after_the_answer_is_no_change(self):
        self.then = lambda st: cloud._store_seq(st, "h_1", int(time.time() * 1000))
        self.unlinked(await (await self.unlink()))

    async def test_a_serve_that_reads_the_record_differently_is_named(self):
        """serve of another version during an upgrade: its hash never matches; that is no change of the account."""
        self.reply = {"ok": False, "error": "target_changed"}
        code, out, err = await (await self.unlink())
        self.kept(code, out)
        self.assertIn("agentj service restart", err)
        self.assertNotIn("确认期间变了", err)
        self.assertEqual(self.asked, 1)


class HookSecret(unittest.TestCase):
    """The same mistake in the card for a webhook's new secret: every request to its URL counted as a change of the hook."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.host, self.s = p366.svc(tmp.name)
        self.host.ask.return_value = {"behavior": "allow", "grant": {"device": "d"}}
        with p366.verified():
            r = p366.run(self.s.cli({"t": "create", "hook": {"preset": "alert"}}))
        self.hid = r["hook"]["id"]
        self.old = self.s.store.keys(self.hid)

    def rotate(self, during):
        async def ask(*a, **k):
            await during()
            return {"behavior": "allow", "grant": {"device": "d"}}
        self.host.ask.side_effect = ask

        async def flow():
            r = await self.s.cli({"t": "rotate", "id": self.hid, "grace": 0})
            await asyncio.gather(*self.s.cards)
            return r
        return p366.run(flow())

    async def deliver(self, key, n):
        h = self.s.store.get(self.hid)
        body = json.dumps({"i": n}).encode()
        hd, tok = hooks.sign_test(h, key, body)
        return (await self.s.handle(p366.meta_for(h, hd, tok), body))[0]

    def test_requests_to_the_hook_during_the_card_are_no_change(self):
        async def during():
            before = dict(self.s.store.get(self.hid))
            self.assertEqual(await self.deliver(self.old[0], 1), 200)
            self.assertNotEqual(await self.deliver(hooks.new_secret(), 2), 200)       # a stranger's, refused
            after = self.s.store.get(self.hid)
            self.assertNotEqual((before.get("count"), before.get("fails")), (after.get("count"), after.get("fails")))
        r = self.rotate(during)
        self.assertTrue(r["ok"], r)
        self.assertNotEqual(self.s.store.keys(self.hid), self.old)

    def test_a_changed_hook_is_still_refused(self):
        async def during():
            self.s.store.get(self.hid)["target"] = "wait"
        self.assertEqual(self.rotate(during)["why"], "changed")
        self.assertEqual(self.s.store.keys(self.hid), self.old)


class PeerKey(p547.Peer):
    """The same mistake in "set up a remote's Face ID with another remote's yes": the approver's next use of its own key (which
    counts up) took back the yes already given."""

    def test_the_approvers_next_face_id_keeps_the_approval_another_key_ends_it(self):
        phone = p57.Authenticator(count=5)
        _, D, sD = self.device("Mac Chrome", p57.Authenticator(count=3))
        kpB, B, sB = self.device("iPhone", phone)
        rid = self.req(sD)["id"]
        self.assertTrue(self.answer(sB, phone, self.to(sB, "pk_peer_ask")[-1])["ok"])
        self.assertTrue(self.host.pkpeer.approved(D, rid))
        for did, n in ((B, 40), (D, 41)):
            self.assertTrue(self.st.passkey_count(did, self.st.devices()[did]["pk"]["id"], n))
            self.assertTrue(self.host.pkpeer.approved(D, rid), did)
        d = json.loads(self.st.devices_path.read_text())
        d[B]["pk"] = p57.pk_record(p57.Authenticator())
        self.st.write_private(self.st.devices_path, json.dumps(d).encode())
        self.assertFalse(self.host.pkpeer.approved(D, rid))


for _name in [n for n in dir(p547.Peer) if n.startswith("test_")]:      # only the setup is wanted from it
    setattr(PeerKey, _name, None)


if __name__ == "__main__":
    unittest.main()
