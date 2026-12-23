"""vr-cloud-rebind-revocation-1222: the revocation epoch only counts within one binding, and nobody can fake a new binding.

Real State, real signatures (a test key as the cloud's), the real `Revocations.sync`. The two-ended story (revoke → unlink →
new seat → the old phone reconnects) is in test_vr_linked_host_1222.py."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentj import cloud, notices, relaydiag, seat_leave, serve, wire
from agentj import credential_revoke as cr
from agentj.state import State

A, B, C = (wire.b64u(x * 16) for x in (b"a", b"b", b"c"))      # host ids: the cloud makes a random one for every bind


def fp(n):
    return "m.agentj.app:" + f"{n:064x}"


class Rebind(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = State(Path(tmp.name) / "s")
        self.st.init()
        self.key = Ed25519PrivateKey.generate()
        pin = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        p = patch.object(notices, "official_keys", lambda: [pin])
        p.start()
        self.addCleanup(p.stop)
        self.host = serve.Host(self.st, events="jsonl", read_stdin=False)
        self.host._drop_device = AsyncMock()
        self.rev = self.host.credential_revocations
        self.polls = []
        self.path = self.st.root / "credential_revocations.json"
        self.link(A)

    # ------------------------------------------------------------ helpers
    def link(self, host, slug=None):
        cloud.write_cloud(self.st, {"api": "https://agentj.app/api", "host_id": host, "tenant": {"slug": slug or self.slug(host), "name": "x"},
                                    "linked_at": 1, "last_seq": 0, "via": "seat"})

    @staticmethod
    def slug(host):
        return {A: "acct-a", B: "acct-b", C: "acct-c"}[host]

    def body(self, host, epoch, fps, seq, **over):
        now = int(time.time() * 1000)
        return {"v": 1, "host": host, "seat": host, "account": self.slug(host), "channel": self.st.config()["channel"], "seq": seq,
                "nonce": wire.b64u(os.urandom(16)), "created_at": now, "expires_at": now + 300000, "epoch": epoch,
                "fingerprints": list(fps), "queries": [], **over}

    def signed(self, q, key=None):
        body = wire.b64u(json.dumps(q).encode())
        return {"body": body, "sig": wire.b64u((key or self.key).sign((cr.CONTEXT + "\n" + body).encode()))}

    async def poll(self, host, epoch, fps=(), *, env=None):
        """One real sync round; the cloud answers as the Dashboard does (409 to an ACK above its epoch)."""
        def post(url, envelope, **kw):
            inner = json.loads(wire.unb64u(envelope["body"]))
            self.polls.append(inner["epoch"])
            if inner["epoch"] > epoch:
                return 409, {"error": "epoch_mismatch"}
            return 200, {"snapshot": env(inner["seq"]) if env else self.signed(self.body(host, epoch, fps, inner["seq"]))}
        self.rev.backoff.reset()
        return await self.rev.sync(post=post)

    async def refused(self, why, *a, kept=(), **kw):
        """The round fails and the journal is the same, byte for byte. `kept`: the fingerprints a snapshot that IS signed for
        this host names; those stay refused from now on (F2), and still nothing else changed."""
        before = self.path.read_bytes() if self.path.exists() else None
        with self.assertRaisesRegex(ValueError, why):
            await self.poll(*a, **kw)
        if not kept:
            return self.assertEqual(self.path.read_bytes() if self.path.exists() else None, before)
        was, now = json.loads(before), self.journal()
        self.assertEqual(set(now.pop("local_fingerprints")) - set(was.pop("local_fingerprints", [])), {x.split(":")[1] for x in kept})
        self.assertEqual(now, was, "neither the counted state nor who is allowed")

    def journal(self):
        return json.loads(self.path.read_text())

    def legacy(self, epoch, fps, **more):
        """The journal as 0.33.1 writes it: no binding."""
        self.st.write_private(self.path, json.dumps({"epoch": epoch, "fingerprints": list(fps), "devices": [], "ack_epoch": epoch, **more}).encode())

    def phone(self, name):
        pk, pub = {"id": wire.b64u(os.urandom(32)), "sc": 0}, os.urandom(32)
        self.st.pair_device(pub, name, os.urandom(32))
        self.assertTrue(self.st.set_passkey(pub, pk))
        return wire.device_id(pub), pk

    # ------------------------------------------------------------ a refused snapshot still revokes
    async def test_a_revocation_in_a_refused_snapshot_is_kept(self):
        """The number cannot move on, but the snapshot is signed for this host: whoever it revokes here is out for good."""
        async def capacity():
            await self.poll(A, 1, [fp(1)])
            self.st.write_private(self.path, json.dumps({**self.journal(), "local_fingerprints": [f"{i:064x}" for i in range(1600)]}).encode())
            self.link(B)

        async def unowned():
            self.legacy(5, [fp(1)])

        async def binding():
            await self.poll(A, 1, [fp(1)])
            self.link(B)
            await self.poll(B, 0)
            self.link(A)                                         # a binding that was left

        for setup, why, host in ((capacity, "revocation_capacity", B), (unowned, "revocation_unowned", A), (binding, "revocation_binding", A)):
            with self.subTest(why=why):
                self.path.unlink(missing_ok=True)
                self.st.write_private(self.st.devices_path, b"{}")
                self.link(A)
                (x, pk), (y, _) = self.phone("X"), self.phone("Y")
                await setup()
                before = self.journal()
                self.host._drop_device.reset_mock()
                with self.assertRaisesRegex(ValueError, why):
                    await self.poll(host, 1, [cr.target(pk), fp(77)])
                after = self.journal()
                self.assertEqual(list(self.st.devices()), [y])
                self.assertEqual(set(after["local_fingerprints"]) - set(before.get("local_fingerprints", [])),
                                 {cr.fingerprint(pk["id"])} | (set() if setup is capacity else {fp(77).split(":")[1]}),
                                 "everything the snapshot names; without room for that, what is on the allowlist")
                self.assertEqual([after[k] for k in ("epoch", "fingerprints")], [before[k] for k in ("epoch", "fingerprints")])
                self.host._drop_device.assert_awaited_once_with(x, "credential_revoked", True)
                self.assertNotIn(x, json.loads(self.st.devices_path.read_text()))
                data = self.path.read_bytes()
                with self.assertRaisesRegex(ValueError, why):
                    await self.poll(host, 1, [cr.target(pk), fp(77)])
                self.assertEqual(self.path.read_bytes(), data, "nothing new: nothing written")
                pub = os.urandom(32)
                self.st.pair_device(pub, "again", os.urandom(32))
                self.assertFalse(self.st.set_passkey(pub, pk))

    async def test_a_revocation_in_a_refused_snapshot_is_kept_for_a_remote_that_is_not_here_now(self):
        """F2: the journal has no owner yet, and the snapshot revokes a passkey no remote here has. The same person pairs again
        before the binding is settled: the passkey stays refused."""
        self.legacy(5, [fp(1)])
        pk = {"id": wire.b64u(os.urandom(32)), "sc": 0}
        with self.assertRaisesRegex(ValueError, "revocation_unowned"):
            await self.poll(A, 1, [cr.target(pk)])
        self.assertEqual(self.journal()["fingerprints"], [fp(1)])
        pub = os.urandom(32)
        self.st.pair_device(pub, "back", os.urandom(32))
        self.assertFalse(self.st.set_passkey(pub, pk))

    async def test_remembering_a_refused_snapshot_never_costs_a_later_seat(self):
        """However much a refused snapshot names, the next binding still has its room and the journal can still be read."""
        await self.poll(A, 1, [fp(1)])
        for size in range(1100, 1500, 20):
            local = [f"{i:064x}" for i in range(10_000, 10_000 + size)]
            self.link(A)
            self.st.write_private(self.path, json.dumps({**self.journal(), "local_fingerprints": local}).encode())
            with patch.object(cr, "acked", return_value=0), self.assertRaisesRegex(ValueError, "revocation_epoch"):
                await self.poll(A, 1, [fp(n) for n in range(1, 257)])
            full = len(self.journal()["local_fingerprints"]) == size + 255
            fits = len(json.dumps({**self.journal(), "local_fingerprints": local + [f"{i:064x}" for i in range(255)]})) + cr.NEW_BINDING_ROOM
            self.assertEqual(full, fits <= cr.MAX_JOURNAL, size)
            if not full:
                self.assertEqual(self.journal()["local_fingerprints"], local)
                break
            saved = self.path.read_bytes()
            self.link(B)
            await self.poll(B, 0)
            self.st.write_private(self.path, saved)
        else:
            self.fail("the limit was never reached")

    async def test_a_snapshot_that_is_not_for_this_host_revokes_nobody(self):
        x, pk = self.phone("X")
        self.legacy(5, [fp(1)])
        other = Ed25519PrivateKey.generate()
        for env in (lambda n: self.signed(self.body(A, 1, [cr.target(pk)], n), other), lambda n: self.signed(self.body(B, 1, [cr.target(pk)], n)),
                    lambda n: self.signed(self.body(A, 1, [cr.target(pk)], n, account="acct-b")),
                    lambda n: self.signed(self.body(A, 1, [cr.target(pk)], n - 1)),
                    lambda n: self.signed(self.body(A, 1, [cr.target(pk)], n, channel="A" * 22))):
            await self.refused("revocation_sync", A, 1, env=env)
        self.assertEqual(list(self.st.devices()), [x])

    async def test_no_revocation_is_lost_when_the_seat_changes_during_a_poll(self):
        """60 rounds: the old seat's answer, which revokes X, is on its way while the host moves to the new seat."""
        lost = []
        for n in range(60):
            self.path.unlink(missing_ok=True)
            self.st.write_private(self.st.devices_path, b"{}")
            (x, pk), (y, _) = self.phone("X"), self.phone("Y")
            self.link(C if n % 3 else A)                          # two of three: the old seat itself never got to sync before
            await self.poll(C if n % 3 else A, 1, [fp(1)])
            self.link(A)
            rng, seen = random.Random(n), []
            early, late = rng.uniform(0, .004), rng.uniform(0, .004)

            def post(url, envelope, **kw):
                inner = json.loads(wire.unb64u(envelope["body"]))
                q = self.body(A, 2, [fp(1), cr.target(pk)] if not n % 3 else [cr.target(pk)], inner["seq"])
                seen.append(1)
                time.sleep(early)
                return 200, {"snapshot": self.signed(q)}

            def move():
                while not seen:
                    time.sleep(.0002)
                time.sleep(late)
                self.link(B)
            t = threading.Thread(target=move)
            t.start()
            self.rev.backoff.reset()
            try:
                await self.rev.sync(post=post)
            except ValueError:
                pass
            await asyncio.to_thread(t.join)
            await self.poll(B, 0)
            j = self.journal()
            if x in self.st.devices() or cr.fingerprint(pk["id"]) not in j["local_fingerprints"]:
                lost.append(n)
            self.assertEqual((list(self.st.devices())[-1], j["binding"], j["epoch"]), (y, B, 0))
        self.assertEqual(lost, [], f"{len(lost)} of 60 lost")

    async def test_the_relay_waits_for_the_new_seats_own_answer(self):
        """The old seat's answer is applied, but it does not count as the new seat's: that round fails."""
        x, pk = self.phone("X")
        def env(seq):
            self.link(B)
            return self.signed(self.body(A, 1, [cr.target(pk)], seq))
        with self.assertRaises(ValueError):
            await self.poll(A, 1, env=env)
        self.assertEqual((self.st.devices(), self.journal()["binding"]), ({}, A))

    # ------------------------------------------------------------ what `agentj unlink` stands on
    async def test_the_owner_sees_on_the_card_that_the_sync_is_skipped(self):
        from agentj import list_approval, unlink_subject
        from agentj.agent import summarize
        req = {"command": "agentj unlink", "target_sha256": unlink_subject.digest(unlink_subject.of(self.st, cloud.read_cloud(self.st)))}
        for extra, shown in (({}, False), ({"skip_revocation_sync": True}, True)):
            with patch.object(self.host, "ask", AsyncMock(return_value={"behavior": "deny"})) as ask:
                self.assertFalse((await list_approval.security(self.host, {**req, **extra}))["ok"])
            text = summarize(*ask.await_args.args)
            self.assertEqual(("不先同步吊销" in text, "revocations are not synced first" in text), (shown, shown), text)

    async def test_the_owners_yes_holds_while_only_this_hosts_own_reports_change_the_record(self):
        from agentj import list_approval, unlink_subject
        phone = next(iter(self.st.devices()), None) or self.phone("P")[0]
        link = cloud.read_cloud(self.st)
        req = {"command": "agentj unlink", "target_sha256": unlink_subject.digest(unlink_subject.of(self.st, link))}
        yes = {"behavior": "allow", "grant_info": {"uv": True, "device": phone, "sign_pub": self.st.sign_key(phone)}}
        def during(change):
            async def ask(*a, **kw):
                change()
                return yes
            return ask
        def field(**kw):
            return lambda: cloud.write_cloud(self.st, {**cloud.read_cloud(self.st), **kw})
        for name, change, ok in (("a report", lambda: cloud._store_seq(self.st, A, link["last_seq"] + 1), True),
                                 ("another account", field(tenant={"slug": "other", "name": "Other"}), False),
                                 ("another way in", field(via="code"), False), ("bound anew", field(linked_at=link["linked_at"] + 1), False),
                                 ("another host", lambda: self.link(B), False), ("no record", self.st.cloud_path.unlink, False)):
            with self.subTest(name):
                cloud.write_cloud(self.st, link)
                with patch.object(self.host, "ask", during(change)):
                    self.assertIs((await list_approval.security(self.host, dict(req)))["ok"], ok)

    def test_only_the_record_the_owner_confirmed_is_removed(self):
        mark, link = self.st.root / "seat_leave_pending.json", cloud.read_cloud(self.st)
        self.link(B)
        self.assertFalse(seat_leave.unlink(self.st, link))
        self.assertEqual((cloud.read_cloud(self.st)["host_id"], mark.exists()), (B, False))
        link = cloud.read_cloud(self.st)
        cloud._store_seq(self.st, B, 9)                          # a report meanwhile is not another binding
        order = []
        with patch.object(seat_leave.diskq, "sync_dir", lambda p: order.append((p.exists(), self.st.cloud_path.exists()))):
            self.assertTrue(seat_leave.unlink(self.st, link))
        self.assertEqual(order, [(True, True), (True, False)], "the marker is on the disk before the record goes, and that before the cloud is told")
        self.assertEqual((seat_leave.pending(self.st)["host_id"], os.stat(mark).st_mode & 0o777), (B, 0o600))
        for bad in ("", "[]", '{"api":1,"host_id":"x","slug":"y"}', '{"api":"http://evil.example","host_id":"%s","slug":"acct-b"}' % B):
            mark.write_text(bad)
            self.assertIsNone(seat_leave.finish(self.st), bad)

    def test_the_remotes_go_before_the_marker(self):
        mark = self.st.root / "seat_leave_pending.json"
        self.assertTrue(seat_leave.unlink(self.st, cloud.read_cloud(self.st)))
        with patch.object(cloud, "seat_leave", lambda *a, **k: {"status": "not_found"}):
            def crash():
                self.assertTrue(mark.exists())
                raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                seat_leave.finish(self.st, crash)
            self.assertTrue(mark.exists(), "the next run does it again")
            done = []
            seat_leave.finish(self.st, lambda: done.append(1))
        self.assertEqual((done, mark.exists()), ([1], False))

    def test_the_marker_is_a_protected_state_file_and_a_new_link_does_not_drop_it(self):
        from agentj import uv_list
        self.assertIn("seat_leave_pending.json", uv_list.STATE_FILES)
        seat_leave.unlink(self.st, cloud.read_cloud(self.st))
        self.link(B)
        self.assertEqual(seat_leave.pending(self.st)["host_id"], A)
        self.assertIs(seat_leave.own(self.st, cloud.read_cloud(self.st)), False, "another binding: the cloud is not even asked")

    def test_only_the_accounts_own_server_can_say_that_it_was_this_hosts_leave(self):
        link, asked = cloud.read_cloud(self.st), []
        mark = {"api": link["api"], "host_id": link["host_id"], "slug": link["tenant"]["slug"]}
        with patch.object(cloud, "seat_leave", lambda st, api, host: asked.append(api) or {"status": "left"}):
            cloud.leave_path(self.st).write_text(json.dumps({**mark, "api": "https://elsewhere.example"}))
            self.assertIs(seat_leave.own(self.st, link), False)
            self.assertEqual(asked, [])
            cloud.leave_path(self.st).write_text(json.dumps(mark))
            self.assertIs(seat_leave.own(self.st, link), True)

    def test_what_was_removed_is_reported_although_the_round_failed(self):
        x, pk = self.phone("X")
        self.legacy(5, [fp(1)])
        link, gone, urls = {**cloud.read_cloud(self.st), "api": "https://old.example/api"}, [], []
        self.st.cloud_path.unlink()
        def post(url, envelope, **kw):
            urls.append(url)
            return 200, {"snapshot": self.signed(self.body(A, 1, [cr.target(pk)], json.loads(wire.unb64u(envelope["body"]))["seq"]))}
        with patch.object(cloud, "post_json", post), patch.dict(os.environ, {"AGENTJ_API_URL": "https://other.example"}):
            with self.assertRaisesRegex(ValueError, "revocation_unowned"):
                cr.before_leaving(self.st, link, gone.extend)
        self.assertEqual((gone, urls), ([x], ["https://old.example/api/v1/host/credential-revoke"]))

    async def test_the_owners_round_does_not_wait_for_the_background_delay(self):
        x, pk = self.phone("X")
        self.rev.backoff.failed("http_5xx", 60)
        with self.assertRaisesRegex(ValueError, "revocation_sync"):
            await self.rev.sync()
        def post(url, envelope, **kw):
            return 200, {"snapshot": self.signed(self.body(A, 1, [cr.target(pk)], json.loads(wire.unb64u(envelope["body"]))["seq"]))}
        with patch.object(cloud, "post_json", post):
            self.assertEqual(await self.rev.for_unlink(B), {"ok": False, "why": "changed"})
            self.assertEqual(await self.rev.for_unlink(A), {"ok": True})
        self.assertEqual(self.st.devices(), {})

    async def test_success_is_only_said_when_the_revocations_are_on_the_disk(self):
        """After it the CLI lets the cloud forget this host: a power cut must not bring X back (review E2)."""
        import errno
        from agentj import diskq
        x, pk = self.phone("X")
        names, real, synced, broken = ("credential_revocations.json", "devices.json"), os.fsync, set(), False
        def fsync(fd):
            name = os.path.basename(os.readlink(f"/proc/self/fd/{fd}"))
            if name in names:
                time.sleep(0.4)
                if broken:
                    raise OSError(errno.EIO, "disk")
                synced.add(name)
            real(fd)
        def post(url, envelope, **kw):
            return 200, {"snapshot": self.signed(self.body(A, 1, [cr.target(pk)], json.loads(wire.unb64u(envelope["body"]))["seq"]))}
        with patch.object(cloud, "post_json", post), patch.object(os, "fsync", fsync):
            self.assertEqual(await self.rev.for_unlink(A), {"ok": True})
            self.assertEqual(synced, set(names))
            broken = True                                                  # the disk refuses: never "it is there"
            self.assertEqual(await self.rev.for_unlink(A), {"ok": False, "why": "disk"})
            broken = False
            self.assertFalse(await diskq.aon_disk(self.path, timeout=0.05), "too slow is no success either")
        self.assertEqual(self.st.devices(), {})
        self.assertTrue(diskq.on_disk(self.st.root / "never-written"))

    async def test_the_owners_yes_to_an_unfinished_unlink_is_for_that_old_seat(self):
        from agentj import list_approval, unlink_subject
        phone = self.phone("P")[0]
        seat_leave.unlink(self.st, cloud.read_cloud(self.st))
        marker = json.loads(cloud.leave_path(self.st).read_text())
        def write(**kw):
            self.st.write_private(cloud.leave_path(self.st), json.dumps({**marker, **kw}).encode())
        yes = {"behavior": "allow", "grant_info": {"uv": True, "device": phone, "sign_pub": self.st.sign_key(phone)}}
        for name, change, ok in (("the same", lambda: None, True), ("another host", lambda: write(host_id=B, slug="acct-b"), False),
                                 ("another server", lambda: write(api="https://other.example/api"), False)):
            with self.subTest(name):
                write()
                async def ask(tool, inp, **kw):
                    self.assertEqual(inp["account"], "acct-a")               # the card names the old account
                    change()
                    return yes
                with patch.object(self.host, "ask", ask):
                    r = await list_approval.security(self.host, {"command": "agentj unlink", "target_sha256": unlink_subject.digest(
                        unlink_subject.of(self.st, seat_leave.subject(self.st)))})
                self.assertIs(r["ok"], ok)

    async def test_nine_replayed_or_forged_snapshots_remove_nobody(self):
        """All nine name L's passkey. None is this binding's answer to this very request, so none reaches the allowlist."""
        x, pk = self.phone("L")
        await self.poll(A, 5)
        first = self.signed(self.body(A, 9, [cr.target(pk)], 1))
        other = Ed25519PrivateKey.generate()
        def of(seq, epoch=0, key=None, **over):
            return self.signed({**self.body(A, epoch, [cr.target(pk)], seq), **over}, key)
        def another_kind(seq):
            q = of(seq)
            return {**q, "sig": wire.b64u(self.key.sign(("agentj-official-notice-v1\n" + q["body"]).encode()))}
        for name, env in {
            "an old seq, a higher epoch": lambda seq: first, "an old seq, a lower epoch": lambda seq: of(seq - 1),
            "another host": lambda seq: of(seq, 9, host=B, seat=B), "another channel": lambda seq: of(seq, 9, channel="C" * 22),
            "another account": lambda seq: of(seq, 9, account="acct-b"), "another key": lambda seq: of(seq, key=other),
            "a signature of another kind of message": another_kind,
            "a changed body": lambda seq: {**of(seq, 5), "body": of(seq)["body"]}, "a boolean seq": lambda seq: of(True),
        }.items():
            with self.subTest(name):
                before = self.path.read_bytes()
                with self.assertRaises(ValueError):
                    await self.poll(A, 9, env=env)
                self.assertEqual((set(self.st.devices()), self.path.read_bytes()), ({x}, before))

    async def test_the_cli_can_only_report_remotes_that_are_gone(self):
        x, _ = self.phone("X")
        for ids in ([x], ["nobody"], None, [7, None, [], {}]):
            self.assertEqual(await self.host.removed_elsewhere(ids), 0)
        self.host._drop_device.assert_not_awaited()
        self.assertTrue(self.st.remove_device(x))
        self.host._drop_device.return_value = 1
        self.assertEqual(await self.host.removed_elsewhere([x, x]), 1)

    # ------------------------------------------------------------ a new binding
    async def test_a_new_binding_starts_at_zero_and_keeps_every_revocation(self):
        lost, kept = {"id": wire.b64u(b"lost" * 8), "sc": 0}, {"id": wire.b64u(b"kept" * 8), "sc": 0}
        ids = {}
        for name, pk in (("lost", lost), ("kept", kept)):
            pub = os.urandom(32)
            self.st.pair_device(pub, name, os.urandom(32))
            self.assertTrue(self.st.set_passkey(pub, pk))
            ids[name] = wire.device_id(pub)
        await self.poll(A, 3, [cr.target(lost)])
        await self.poll(A, 3, [cr.target(lost)])
        self.assertEqual((self.polls, list(self.st.devices())), ([0, 3], [ids["kept"]]))
        self.st.write_private(self.path, json.dumps({**self.journal(), "cutoff": 7}).encode())
        self.link(B)
        await self.poll(B, 0)
        self.assertEqual(self.polls[-1], 0, "the old binding's acknowledgement is never sent to the new one")
        j = self.journal()
        self.assertEqual((j["binding"], j["epoch"], j["ack_epoch"], j["fingerprints"], j["past_bindings"]), (B, 0, 0, [], [A]))
        self.assertEqual((j["local_fingerprints"], j["cutoff"]), ([cr.fingerprint(lost["id"])], 7))
        self.assertEqual(j["devices"], [ids["lost"]])
        self.assertEqual(list(self.st.devices()), [ids["kept"]])
        pub = os.urandom(32)
        self.st.pair_device(pub, "again", os.urandom(32))
        self.assertFalse(self.st.set_passkey(pub, lost), "a new pairing does not bring the revoked passkey back")
        raw = json.loads(self.st.devices_path.read_text())       # nor does a record put back by hand / from a backup
        raw[wire.device_id(pub)]["pk"] = lost
        self.st.write_private(self.st.devices_path, json.dumps(raw).encode())
        self.assertNotIn(wire.device_id(pub), self.st.devices())
        await self.poll(B, 1, [fp(9)])
        self.link(C)
        await self.poll(C, 0)
        self.assertEqual(self.journal()["local_fingerprints"], sorted([cr.fingerprint(lost["id"]), fp(9).split(":")[1]]))
        self.assertEqual(list(self.st.devices()), [ids["kept"]])

    async def test_the_new_binding_only_goes_forward_too(self):
        await self.poll(A, 5, [fp(1)])
        self.link(B)
        await self.poll(B, 2, [fp(2)])
        await self.refused("revocation_sync", B, 1, [fp(2)])            # the cloud itself refuses the ACK of 2
        for epoch, fps, why in ((1, [fp(2)], "revocation_regression"), (2, [], "revocation_regression"), (3, [], "revocation_regression"),
                                (2, [fp(2), fp(3)], "revocation_epoch")):
            with self.subTest(epoch=epoch, fps=fps), patch.object(cr, "acked", return_value=0):
                await self.refused(why, B, epoch, fps, kept=[fp(3)] if fp(3) in fps else ())
        await self.poll(B, 3, [fp(2), fp(3)])

    async def test_a_crash_after_the_journal_write_is_applied_again(self):
        await self.poll(A, 2, [fp(1)])
        self.link(B)
        real, n = self.st.write_private, []

        def crash(path, data):
            if path == self.st.devices_path:
                n.append(1)
                raise OSError("power")
            return real(path, data)
        self.st.devices_path.write_bytes(b"{ }")                         # so the allowlist write is not skipped
        with patch.object(self.st, "write_private", crash), self.assertRaises(OSError):
            await self.poll(B, 1, [fp(2)])
        self.assertEqual((n, self.journal()["binding"], "ack_epoch" in self.journal()), ([1], B, False))
        self.assertEqual(self.journal()["local_fingerprints"], [fp(1).split(":")[1]])
        await self.poll(B, 1, [fp(2)])
        self.assertEqual((self.polls[-1], self.journal()["ack_epoch"], self.journal()["past_bindings"]), (0, 1, [A]))

    async def test_a_binding_that_would_overflow_the_journal_is_refused_not_written(self):
        await self.poll(A, 1, [fp(1)])
        self.st.write_private(self.path, json.dumps({**self.journal(), "local_fingerprints": [f"{n:064x}" for n in range(1760)]}).encode())
        self.link(B)
        await self.refused("revocation_capacity", B, 0)
        self.assertEqual(cr.read(self.st)["binding"], A, "still readable: the allowlist is not lost")
        self.link(A)                                                     # within a binding a revocation always lands: all closed
        pub = os.urandom(32)
        self.st.pair_device(pub, "phone", os.urandom(32))
        self.assertEqual(len(self.st.devices()), 1)
        self.st.write_private(self.path, json.dumps({**self.journal(), "local_fingerprints": [f"{n:064x}" for n in range(1870)]}).encode())
        with self.assertRaisesRegex(ValueError, "revocation_journal"):
            await self.poll(A, 2, [fp(n) for n in range(1, 257)])
        self.assertEqual((self.st.devices(), self.st.is_allowed(pub)), ({}, False))

    async def test_a_full_binding_fits_after_the_largest_move_that_is_accepted(self):
        await self.poll(A, 1)
        size = 1700
        while True:                                                      # the largest journal a move still takes
            self.st.write_private(self.path, json.dumps({**self.journal(), "local_fingerprints": [f"{n:064x}" for n in range(size)]}).encode())
            self.link(B)
            try:
                await self.poll(B, 0)
                break
            except ValueError as e:
                self.assertEqual(str(e), "revocation_capacity")
                size -= 20
        await self.poll(B, 1, [fp(n) for n in range(5000, 5256)])
        self.assertEqual((cr.read(self.st)["ack_epoch"], len(cr.read(self.st)["fingerprints"])), (1, 256))

    # ------------------------------------------------------------ the same binding, replays, forgeries
    async def test_within_one_binding_the_epoch_never_goes_back(self):
        await self.poll(A, 4, [fp(1), fp(2)])
        with patch.object(cr, "acked", return_value=0):                  # past the cloud's own 409
            await self.refused("revocation_regression", A, 0)
            await self.refused("revocation_regression", A, 3, [fp(1), fp(2)])
            await self.refused("revocation_regression", A, 9, [fp(1)])
            await self.refused("revocation_epoch", A, 4, [fp(1), fp(2), fp(3)], kept=[fp(3)])
            self.link(A, "acct-a")                                       # linking the same binding again changes nothing
            await self.refused("revocation_regression", A, 0)

    async def test_the_old_bindings_signed_data_is_refused_after_the_move(self):
        await self.poll(A, 1, [fp(1)])
        old = self.signed(self.body(A, 2, [fp(1), fp(2)], 11))           # signed for A, kept by somebody
        self.link(B)
        await self.poll(B, 0)
        await self.refused("revocation_sync", B, 0, env=lambda seq: old)
        await self.refused("revocation_sync", B, 0, env=lambda seq: self.signed(self.body(A, 2, [fp(1), fp(2)], seq)))
        self.link(A)                                                     # even with the local record of A put back
        with patch.object(cr, "acked", return_value=0):
            await self.refused("revocation_binding", A, 0)
            await self.refused("revocation_binding", A, 9, [fp(1), fp(2)], kept=[fp(2)])

    async def test_a_forged_binding_never_resets_the_epoch(self):
        await self.poll(A, 6, [fp(1)])
        with patch.object(cr, "acked", return_value=0):
            for name, link, env in (
                    ("another key signs B", B, lambda seq: self.signed(self.body(B, 0, [], seq), Ed25519PrivateKey.generate())),
                    ("the signed body is A's, the envelope says B", B, lambda seq: {**self.signed(self.body(A, 0, [], seq)), "host": B}),
                    ("host changed after signing", B, lambda seq: {**self.signed(self.body(A, 0, [], seq)), "body": self.signed(self.body(B, 0, [], seq))["body"]}),
                    ("host B, seat A", B, lambda seq: self.signed(self.body(B, 0, [], seq, seat=A))),
                    ("B's account is not the linked one", B, lambda seq: self.signed(self.body(B, 0, [], seq, account="acct-a"))),
                    ("signed for B, this host is linked to A", A, lambda seq: self.signed(self.body(B, 0, [], seq))),
                    ("B, another request", B, lambda seq: self.signed(self.body(B, 0, [], seq - 1))),
                    ("no signature", B, lambda seq: {"body": self.signed(self.body(B, 0, [], seq))["body"], "sig": ""})):
                with self.subTest(name):
                    self.link(link)
                    await self.refused("revocation_sync", link, 0, env=env)
        self.link(B)                                                     # the local record alone changes nothing either
        self.assertEqual((cr.read(self.st)["binding"], cr.read(self.st)["epoch"]), (A, 6))
        self.link(A)
        await self.poll(A, 6, [fp(1)])

    async def test_apply_itself_refuses_a_binding_the_host_is_not_linked_to(self):
        """`snapshot` checked the link before; it can change until the lock is held."""
        await self.poll(A, 1, [fp(1)])
        for unlinked in (False, True):
            if unlinked:
                cloud.delete_cloud(self.st)
            before = self.path.read_bytes()
            with self.assertRaisesRegex(ValueError, "revocation_binding"):
                await self.rev.apply(self.body(B, 0, [], 1))
            self.assertEqual(self.path.read_bytes(), before)

    def test_a_damaged_binding_field_closes_the_allowlist(self):
        self.st.pair_device(os.urandom(32), "phone", os.urandom(32))
        for bad in ({"binding": None}, {"binding": 1}, {"binding": "a b"}, {"unowned_seen": ""}, {"past_bindings": "x"}, {"past_bindings": [1]},
                    {"past_bindings": [A] * (cr.MAX_BINDINGS + 1)}):
            with self.subTest(bad=bad):
                self.legacy(0, [], **bad)
                self.assertEqual(self.st.devices(), {})

    # ------------------------------------------------------------ a journal written by an older host
    async def test_an_old_journal_is_adopted_and_then_refuses_to_go_back(self):
        self.legacy(4, [fp(1)], cutoff=7, local_fingerprints=["f" * 64])
        await self.poll(A, 4, [fp(1)])
        j = self.journal()
        self.assertEqual((j["binding"], j["epoch"], j["cutoff"], j["local_fingerprints"]), (A, 4, 7, ["f" * 64]))
        with patch.object(cr, "acked", return_value=0):
            await self.refused("revocation_regression", A, 3, [fp(1)])
            await self.refused("revocation_regression", A, 0)
        self.link(B)
        await self.poll(B, 0)
        self.assertEqual((self.journal()["binding"], self.journal()["epoch"]), (B, 0))
        self.assertEqual(self.journal()["local_fingerprints"], sorted(["f" * 64, fp(1).split(":")[1]]))

    async def test_an_old_journal_refuses_to_go_back_before_it_is_adopted(self):
        """Nothing signed says whose epoch it is: the first answer that would go back is refused, however often it comes."""
        self.legacy(4, [fp(1)])
        for _ in range(3):
            with self.assertRaisesRegex(ValueError, "revocation_unowned"):
                await self.poll(A, 0)
        j = self.journal()
        self.assertEqual((j["epoch"], j["fingerprints"], j["unowned_seen"], "binding" in j), (4, [fp(1)], A, False))
        await self.poll(A, 4, [fp(1)])                                   # the cloud is right again: adopted as ever
        self.assertEqual((self.journal()["binding"], "unowned_seen" in self.journal()), (A, False))

    async def test_an_old_journal_stuck_on_a_new_seat_recovers_with_the_next_binding(self):
        """Moved by an older host (journal of A, linked to B): B cannot be told from a rollback; C came after B, so it can."""
        self.legacy(4, [fp(1)])
        self.link(B)
        with self.assertRaisesRegex(ValueError, "revocation_unowned"):
            await self.poll(B, 0)
        self.link(C)
        await self.poll(C, 0)
        j = self.journal()
        self.assertEqual((j["binding"], j["epoch"], j["past_bindings"], j["local_fingerprints"]), (C, 0, [B], [fp(1).split(":")[1]]))
        self.assertNotIn("unowned_seen", j)

    async def test_a_journal_an_older_host_moved_on_is_unowned_again(self):
        """This version on A, downgrade, a new seat B counted up to 5 (the old code keeps `binding: A`), upgrade: B at 2 goes back."""
        await self.poll(A, 0)
        self.st.write_private(self.path, json.dumps({**self.journal(), "epoch": 5, "fingerprints": [fp(1)], "ack_epoch": 5}).encode())
        self.link(B)
        with self.assertRaisesRegex(ValueError, "revocation_unowned"):
            await self.poll(B, 2, [fp(1)])
        await self.poll(B, 5, [fp(1)])
        self.assertEqual((self.journal()["binding"], self.journal()["past_bindings"]), (B, [A]))
        with patch.object(cr, "acked", return_value=0):
            await self.refused("revocation_regression", B, 2, [fp(1)])

    async def test_the_mark_covers_the_epoch_and_the_fingerprints(self):
        for name, start, moved in (("epoch", (1, [fp(1)]), {"epoch": 5}), ("fingerprints", (1, [fp(1)]), {"fingerprints": [fp(1), fp(2)]})):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.link(A)
                await self.poll(A, *start)
                self.st.write_private(self.path, json.dumps({**self.journal(), **moved}).encode())
                self.link(B)
                with self.assertRaisesRegex(ValueError, "revocation_unowned"):
                    await self.poll(B, 0)

    async def test_unowned_seen_ends_when_an_older_host_moves_the_journal_on(self):
        """Refused on B, downgrade, C counted up to 6 by the old code, upgrade: C at 2 goes back and is not a new binding."""
        self.legacy(4, [fp(1)])
        self.link(B)
        with self.assertRaisesRegex(ValueError, "revocation_unowned"):
            await self.poll(B, 0)
        self.st.write_private(self.path, json.dumps({**self.journal(), "epoch": 6}).encode())
        self.link(C)
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "revocation_unowned"):
                await self.poll(C, 2, [fp(1)])

    async def test_the_acknowledgement_belongs_to_the_binding_that_was_applied(self):
        pub = os.urandom(32)
        pk = {"id": wire.b64u(b"lost" * 8), "sc": 0}
        self.st.pair_device(pub, "lost", os.urandom(32))
        self.st.set_passkey(pub, pk)

        async def moved(*_):
            self.st.write_private(self.path, json.dumps({**self.journal(), "binding": B}).encode())
        self.host._drop_device.side_effect = moved
        with self.assertRaisesRegex(ValueError, "revocation_binding"):
            await self.poll(A, 1, [cr.target(pk)])
        self.assertNotIn("ack_epoch", self.journal())

    async def test_every_binding_that_was_left_is_remembered(self):
        """A here, an older host moves the journal on, refused on B, then C: neither A nor B comes back."""
        await self.poll(A, 1, [fp(1)])
        self.st.write_private(self.path, json.dumps({**self.journal(), "epoch": 5}).encode())
        self.link(B)
        with self.assertRaisesRegex(ValueError, "revocation_unowned"):
            await self.poll(B, 0)
        self.link(C)
        await self.poll(C, 0)
        self.assertEqual((self.journal()["binding"], self.journal()["past_bindings"]), (C, [A, B]))

    def test_the_two_states_that_need_a_person_have_their_own_reason(self):
        for why in ("revocation_unowned", "revocation_capacity"):
            self.assertEqual(relaydiag.classify(ValueError(why), "revocations")["why"], why)
            self.assertIn(why, relaydiag.TEXT)
        for why in ("revocation_regression", "revocation_binding", "revocation_sync"):
            self.assertEqual(relaydiag.classify(ValueError(why), "revocations")["why"], "revocation_sync")


if __name__ == "__main__":
    unittest.main()
