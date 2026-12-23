"""The cases of the independent security review of vr-cloud-unlink-false-change-1223 (PR #79), kept as tests: what may be left
out of the comparison, both sides alone, replayed / late / unsigned answers, the two sibling confirmations. `iN` = its point N.
Left out: the two cases that showed a known gap between the last look and the removal (its L1, closed by the rebind ticket)."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import copy
import io
import json
import os
import tempfile
import time
import types
import unittest
from unittest import mock

import test_p547_peer as p547
import test_p57_passkey as p57
import test_vr_unlink_false_change_1223 as pr
from _p541_device import Phone, _owner_host
from agentj import cli, cloud, list_approval, names, unlink_subject, wire
from test_l1 import _state

ID = {"api": "https://cp.example", "host_id": "h_1", "tenant": {"slug": "acme-co", "name": "Acme"}, "linked_at": 1700000000,
      "last_seq": 5, "via": "seat"}


def target(st):
    """The hash the command line sends."""
    return unlink_subject.digest(unlink_subject.of(st, cloud.read_cloud(st)))


class Unit(unittest.IsolatedAsyncioTestCase):
    """The two real functions (serve: list_approval.security; command: cli.cmd_unlink), each alone, so that one side cannot
    hide a hole of the other."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-rv-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.st = _state(tmp.name)
        self.other = self.st.add_device(os.urandom(32), "tablet")
        self.raw(ID)

    def raw(self, rec):
        self.st.write_private(self.st.cloud_path, rec if isinstance(rec, bytes) else json.dumps(rec).encode())

    def ready(self):
        self.h = _owner_host(self.st, [])
        self.ph = Phone(self.st, with_passkey=True)

    async def serve(self, during=lambda: None, before=None, **proof):
        """security() with the owner's verified yes; `during` runs while the card is open."""
        sha = before or target(self.st)
        info = {"uv": True, "device": self.ph.did, "sign_pub": self.st.sign_key(self.ph.did), **proof}

        async def ask(*a, **k):
            during()
            return {"behavior": "allow", "grant_info": info}
        with mock.patch.object(self.h, "ask", side_effect=ask) as m:
            r = await list_approval.security(self.h, {"command": "agentj unlink", "target_sha256": sha})
        return r, m.await_count

    def command(self, during=lambda: None, reply=None, leave=lambda: None):
        """cmd_unlink in this process; serve always says yes. → (exit text or None, was the record removed, seat-leaves sent)."""
        sent = []

        def ctl(st, req, ttl):
            during()
            return reply or {"ok": True, "error": None}

        def seat_leave(st, base, **k):
            sent.append(base)
            leave()
            return {"status": "left", "http": "2xx"}
        out = io.StringIO()
        with mock.patch.object(cli, "State", lambda: self.st), mock.patch.object(names, "ctl_call", ctl), \
                mock.patch.object(cloud, "seat_leave", seat_leave), contextlib.redirect_stdout(out):
            try:
                cli.cmd_unlink(types.SimpleNamespace())
                why = None
            except SystemExit as e:
                why = str(e.code)
        return why, not self.st.cloud_path.exists(), sent


class Fields(Unit):
    async def test_i1_only_non_identity_fields_are_ignored(self):
        """Every key of the record, changed alone: the two report counters and the display name pass, all others do not."""
        self.ready()
        passed = []
        full = {**ID, "no_language": {"at": 1, "agent": "a", "api": "https://cp.example"}}
        for k, v in (("api", "https://other.example"), ("host_id", "h_2"), ("slug", "other-co"), ("name", "New"),
                     ("linked_at", ID["linked_at"] + 1), ("via", "code"), ("last_seq", 99), ("no_language", None)):
            self.raw(full)
            new = copy.deepcopy(full)
            (new["tenant"] if k in ("slug", "name") else new)[k] = v
            r, _ = await self.serve(lambda: self.raw(new))
            if r["ok"]:
                passed.append(k)
        self.assertEqual(passed, ["name", "last_seq", "no_language"])

    async def test_i1_remote_record_a_swapped_key_of_a_listed_remote_is_not_a_list_change(self):
        """Known limit: ids are compared, so another remote's signing key / passkey replaced in place is not seen. The remote that
        says yes is checked by its own signing key (second half)."""
        self.ready()

        def swap(did, **new):
            d = json.loads(self.st.devices_path.read_text())
            d[did].update(new)
            self.st.write_private(self.st.devices_path, json.dumps(d).encode())
        r, _ = await self.serve(lambda: swap(self.other, sk=wire.b64u(os.urandom(32)), pk=p57.pk_record(p57.Authenticator())))
        self.assertTrue(r["ok"])
        r, _ = await self.serve(lambda: swap(self.ph.did, sk=wire.b64u(os.urandom(32))))
        self.assertFalse(r["ok"], "the approver's own key was replaced")

    async def test_i2_each_change_is_refused_by_serve_alone(self):
        self.ready()
        for what, change in pr.CHANGE.items():
            with self.subTest(what):
                keep = [(p, p.read_bytes()) for p in (self.st.cloud_path, self.st.devices_path, self.st.ed25519_path)]
                r, n = await self.serve(lambda: change(self.st))
                self.assertEqual((r, n), ({"ok": False, "error": "target_changed", "changed": [what]}, 1))
                for p, b in keep:
                    self.st.write_private(p, b)
        self.assertTrue((await self.serve())[0]["ok"], "control: nothing changed")

    def test_i2_each_change_is_refused_by_the_command_alone(self):
        for what, change in pr.CHANGE.items():
            with self.subTest(what):
                keep = [(p, p.read_bytes()) for p in (self.st.cloud_path, self.st.devices_path, self.st.ed25519_path)]
                why, gone, sent = self.command(lambda: change(self.st))
                self.assertIn("没有解绑", why)
                self.assertEqual((gone, sent), (False, []))
                for p, b in keep:
                    self.st.write_private(p, b)
        self.assertEqual(self.command(), (None, True, [ID["api"]]), "control: nothing changed")

    async def test_i2_missing_wrong_type_and_empty_values(self):
        """From a good record to a broken one: never the same, on both sides. Broken = missing, null, "", wrong types."""
        self.ready()
        bad = [None, "", 0, True, -1, 1.5, [], {}, "x y"]
        n = 0
        for k in ("api", "host_id", "slug", "tenant", "linked_at", "via"):
            for v in ["<missing>", *bad]:
                rec = copy.deepcopy(ID)
                d = rec["tenant"] if k == "slug" else rec
                d.pop(k) if v == "<missing>" else d.__setitem__(k, v)
                with self.subTest(k=k, v=v):
                    self.raw(ID)
                    r, _ = await self.serve(lambda: self.raw(rec))
                    self.assertFalse(r["ok"])
                    self.raw(ID)
                    why, gone, sent = self.command(lambda: self.raw(rec))
                    self.assertTrue(why)
                    self.assertEqual((gone, sent), (False, []))
                    n += 1
        for raw in (b"", b"[]", b"null", b"{", b"\xff"):
            self.raw(ID)
            self.assertFalse((await self.serve(lambda: self.raw(raw)))[0]["ok"])
            n += 1
        self.assertEqual(n, 65)

    async def test_i2_values_that_are_the_same_only_because_both_are_broken(self):
        """read_cloud turns a broken linked_at into 0: two broken ones are equal (as before the PR). Only a record that was
        already broken before the card gets there; the writers always store a real time."""
        subject = lambda: unlink_subject.of(self.st, cloud.read_cloud(self.st))
        self.raw({**ID, "linked_at": "a"})
        a = subject()
        self.raw({**ID, "linked_at": None})
        self.assertEqual(a, subject())
        self.raw(ID)
        self.assertNotEqual(a, subject())

    async def test_i2_a_broken_list_of_remotes_is_never_a_yes(self):
        self.ready()
        good = self.st.devices_path.read_bytes()
        journal = self.st.root / "credential_revocations.json"
        for raw in (b"{", b"", b"null", b"[]", b'"x"', b"{}", None):
            for when in ("during", "before and during"):
                with self.subTest(raw=raw, when=when):
                    self.st.write_private(self.st.devices_path, good)
                    sign_pub = self.st.sign_key(self.ph.did)

                    def spoil():
                        self.st.devices_path.unlink(missing_ok=True) if raw is None else self.st.write_private(self.st.devices_path, raw)
                    if when != "during":
                        spoil()
                    try:
                        r, _ = await self.serve(spoil, before=None, device=self.ph.did, sign_pub=sign_pub)
                        self.assertFalse(r["ok"])
                    except (ValueError, AttributeError, TypeError):
                        pass                        # on_ctl drops the connection: the command reads "no answer"
        self.st.write_private(self.st.devices_path, good)
        r, _ = await self.serve(lambda: journal.write_text("{"))
        self.assertEqual(r.get("changed"), ["remotes"], "a damaged revocation journal lists nobody")

    def test_i2_an_unreadable_list_is_not_an_empty_one(self):
        """The command's side alone (serve never says yes to an unreadable list): nobody listed → unreadable, and the reverse."""
        for a, b in ((b"{", b"{}"), (b"{}", b"{")):
            self.st.write_private(self.st.devices_path, a)
            why, gone, _ = self.command(lambda: self.st.write_private(self.st.devices_path, b))
            self.assertIn("遥控器名单", why or "")
            self.assertFalse(gone)

    def test_i2_a_list_that_is_no_object_ends_the_command_with_words(self):
        """devices.json = [] during the confirmation: named as the changed list, no traceback, nothing unlinked."""
        why, gone, _ = self.command(lambda: self.st.write_private(self.st.devices_path, b"[]"))
        self.assertIn("遥控器名单", why or "")
        self.assertNotIn("新增", why)
        self.assertFalse(gone)

    async def test_i3_a_yes_without_face_id_or_of_an_unknown_remote(self):
        self.ready()
        for proof in ({"uv": False}, {"uv": None}, {"uv": 1}, {"uv": "true"}, {"sign_pub": None}, {"device": "gone"},
                      {"sign_pub": os.urandom(32)}, {"uv": False, "full_access": "made-up"}):
            with self.subTest(proof):
                self.assertFalse((await self.serve(**proof))[0]["ok"])
        for stop in ("stopped", "stopping"):
            with mock.patch.object(self.h, "stopped", return_value=True) if stop == "stopped" else \
                    mock.patch.object(self.h, "stopping", types.SimpleNamespace(is_set=lambda: True)):
                self.assertFalse((await self.serve())[0]["ok"], stop)


class SameSecond(Unit):
    async def test_i4_bound_again_in_the_same_second(self):
        """The account page gives every new binding a new random host_id, so equal seconds do not matter."""
        self.ready()
        sha = target(self.st)
        self.raw({**ID, "last_seq": 0, "host_id": "h_new"})
        r, n = await self.serve(before=sha)
        self.assertEqual((r["ok"], r["error"], n), (False, "target_changed", 0))
        self.raw(ID)
        r, _ = await self.serve(lambda: self.raw({**ID, "last_seq": 0, "host_id": "h_new"}))
        self.assertFalse(r["ok"])

    async def test_i4_same_second_and_same_host_id_is_taken_for_the_same_binding(self):
        """The one thing linked_at (whole seconds) cannot tell apart. At the base last_seq told it, once a report had gone out."""
        self.ready()
        r, _ = await self.serve(lambda: self.raw({**ID, "last_seq": 0}))
        self.assertTrue(r["ok"])

    def test_i4_the_writers_store_whole_seconds(self):
        code = "ajt_" + "A" * 43
        got = []
        for t in (1700000000.01, 1700000000.99):
            self.st.cloud_path.unlink(missing_ok=True)
            r = cloud.seat_bind(self.st, "https://cp.example", code, "Wren", now=lambda: t, post=lambda *a, **k: (
                200, {"status": "bound", "host_id": "h_1", "tenant": {"slug": "acme-co", "name": "Acme"}, "agent_name": "Wren"}))
            self.assertEqual(r["status"], "bound", r)
            got.append(cloud.read_cloud(self.st)["linked_at"])
        self.assertEqual(got, [1700000000, 1700000000])


class LastLook(Unit):
    def test_i7_cost_of_the_last_look(self):
        """Time from reading cloud.json for the last time to the end of the comparison, with a full list of remotes."""
        from agentj.state import MAX_DEVICES
        while len(self.st.devices()) < MAX_DEVICES:
            self.st.add_device(os.urandom(32), "r")
        times = []
        for _ in range(200):
            self.st._devices_cache = None
            link = cloud.read_cloud(self.st)
            t = time.perf_counter()
            unlink_subject.of(self.st, link)
            times.append((time.perf_counter() - t) * 1000)
        times.sort()
        self.assertLess(times[100], 50)



class Say(Unit):
    async def test_i8_serve_tells_the_command_only_names(self):
        self.ready()

        def all_():
            for c in pr.CHANGE.values():
                c(self.st)
        r, _ = await self.serve(all_)
        self.assertEqual(r, {"ok": False, "error": "target_changed", "changed": ["account", "host", "seat", "generation", "remotes"]})

    def test_i8_the_refusal_shows_no_ids_keys_or_names(self):
        secret = ["h_1", "h_secret", "Acme", "tablet", "evil name", self.other, cloud.channel_of(self.st), str(ID["linked_at"])]

        def change():
            for c in pr.CHANGE.values():
                c(self.st)
            self.raw({**ID, "host_id": "h_secret", "tenant": {"slug": "other-co", "name": "evil name\x1b[31m"}, "linked_at": 1700000009})
            secret.append(cloud.channel_of(self.st))
            secret.extend(self.st.devices())
        why, _, _ = self.command(change)
        for s in secret:
            self.assertNotIn(s, why)
        self.assertIn("acme-co → other-co", why)
        self.assertTrue(all(c.isprintable() or c == "\n" for c in why))

    def test_i8_no_control_characters_or_url_credentials_reach_the_text(self):
        for api in ("https://u:p@cp.example", "https://cp.example/?token=x", "https://cp.example/\x1b[31m"):
            why, _, _ = self.command(lambda: self.raw({**ID, "api": api}))
            self.assertNotIn(api, why)
            self.raw(ID)
        why, _, _ = self.command(lambda: self.raw({**ID, "api": "https://other.example"}))
        self.assertIn("acme-co @ https://cp.example → acme-co @ https://other.example", why)   # = what `agentj status` shows

    def test_i8_an_odd_answer_on_the_socket_prints_nothing_of_it(self):
        why, gone, _ = self.command(reply={"ok": False, "error": "target_changed", "changed": ["\x1b[31mx", "seat"]})
        self.assertNotIn("\x1b", why)
        self.assertIn("席位", why)
        self.assertFalse(gone)
        for ok in (1, "true", [True]):
            why, gone, _ = self.command(reply={"ok": ok})
            self.assertFalse(gone, ok)


class Replay(pr.Linked):
    async def test_i3_the_yes_to_another_card_does_not_unlink(self):
        async def other():
            return await self.h.ask("agentj revoke", {"device": "x"}, grant_info=True)
        o = asyncio.create_task(other())
        while not self.h.asks:
            await asyncio.sleep(.01)
        first = next(iter(self.h.asks.values()))
        t = await self.unlink()
        while len([a for a in self.h.asks.values() if not a.fut.done()]) < 2:
            await asyncio.sleep(.01)
        card = next(a for a in self.h.asks.values() if a.tool == "agentj unlink")
        yes = self.signed(first)
        await self.h._answer(self.s, {**yes, "id": card.rid})
        self.assertFalse(card.fut.done())
        await self.h._answer(self.s, yes)                              # where it belongs it counts
        self.assertEqual((await o)["behavior"], "allow")
        self.assertFalse(card.fut.done())
        mine = self.signed(card)
        fa = {**mine, "fa": yes["fa"]}                                 # the right signature with the other card's Face ID
        await self.h._answer(self.s, fa)
        self.assertFalse(card.fut.done())
        await self.answer(card, False)
        self.kept(*(await t)[:2])

    async def test_i3_i4_the_yes_of_a_finished_unlink_does_not_unlink_the_next_binding(self):
        record = self.st.cloud_path.read_bytes()
        t = await self.unlink()
        card = await self.card(t)
        yes = self.signed(card)
        await self.h._answer(self.s, yes)
        self.unlinked(await t)
        self.st.write_private(self.st.cloud_path, record)              # the very same record again: the hardest case for i4
        self.cp.seat_leaves.clear()
        t = await self.unlink()
        card = await self.card(t)
        await self.h._answer(self.s, yes)
        await self.h._answer(self.s, {**yes, "id": card.rid})
        self.assertFalse(card.fut.done())
        await self.answer(card, False)
        self.kept(*(await t)[:2])

    async def test_i3_late_and_unsigned_answers(self):
        t = await self.unlink()
        card = await self.card(t)
        yes = self.signed(card)
        for bad in ({**yes, "sig": "A" * 86}, {k: v for k, v in yes.items() if k != "fa"}, {**yes, "envelope_sha256": "0" * 64}):
            await self.h._answer(self.s, bad)
            self.assertFalse(card.fut.done())
        card.deadline = time.monotonic() - 1
        await self.h._answer(self.s, yes)
        self.assertFalse(card.fut.done())
        card.fut.set_result(("deny", None, None, None))
        self.kept(*(await t)[:2])


class Hook(pr.HookSecret):
    def test_i5_every_other_field_of_the_hook_is_compared(self):
        """Each key the hook has (and one it has not), changed alone while the card is open."""
        self.host.ask.side_effect = None
        h = self.s.store.get(self.hid)
        saved = copy.deepcopy(h)
        passed = []
        for k in [*saved, "brand_new"]:
            async def during(k=k):
                h[k] = int(time.time()) + 999 if k == "expires" else {"changed": k}
            if k in ("last", "count", "fails", "id"):     # id = the key it is looked up by, random and never written again
                continue
            r = self.rotate(during)
            if r["ok"]:
                passed.append(k)
            h.clear()
            h.update(copy.deepcopy(saved))
        self.assertEqual(passed, [])
        self.assertEqual(self.s.store.keys(self.hid), self.old)

    def test_i5_another_key_file_or_a_closed_hook(self):
        async def newkey():
            self.s.store.set_key(self.hid, b"z" * 32, 0)
        self.assertEqual(self.rotate(newkey)["why"], "changed")
        self.assertEqual(self.s.store.keys(self.hid), [b"z" * 32])

        async def ended():
            self.s.store.end(self.s.store.get(self.hid), "revoked")
        self.assertEqual(self.rotate(ended)["why"], "changed")

    def test_i5_one_yes_one_rotation(self):
        async def nothing():
            pass
        self.assertTrue(self.rotate(nothing)["ok"])
        n = self.host.ask.await_count
        self.host.ask.side_effect = None
        self.host.ask.return_value = {"behavior": "deny"}

        async def flow():
            await self.s.cli({"t": "rotate", "id": self.hid, "grace": 0})
            await asyncio.gather(*self.s.cards)
        now = self.s.store.keys(self.hid)
        pr.p366.run(flow())
        self.assertEqual(self.host.ask.await_count, n + 1, "asked again")
        self.assertEqual(self.s.store.keys(self.hid), now)


class PeerFlow(p547.Peer):
    def yes(self):
        self.phone = p57.Authenticator(count=5)
        self.kD, self.D, self.sD = self.device("Mac Chrome", p57.Authenticator(count=3))
        _, self.B, self.sB = self.device("iPhone", self.phone)
        self.rid = self.req(self.sD)["id"]
        self.ask_ = self.to(self.sB, "pk_peer_ask")[-1]
        self.assertTrue(self.answer(self.sB, self.phone, self.ask_)["ok"])

    def ok(self):
        return self.host.pkpeer.approved(self.D, self.rid)

    def edit(self, did, **new):
        d = json.loads(self.st.devices_path.read_text())
        d[did]["pk"].update(new)
        self.st.write_private(self.st.devices_path, json.dumps(d).encode())

    def test_i6_every_other_field_of_either_key_is_compared(self):
        self.yes()
        good = self.st.devices_path.read_bytes()
        ignored = set()
        for did in (self.D, self.B):
            for k in {*self.st.devices()[did]["pk"], "sc", "local", "brand_new"}:
                self.edit(did, **{k: False if k == "local" else 77 if k == "sc" else "other"})
                if self.ok():
                    ignored.add(k)
                self.st.write_private(self.st.devices_path, good)
                self.assertTrue(self.ok())
        self.assertEqual(ignored, {"sc", "local"})

    def test_i6_the_yes_is_used_once_also_after_the_counter_moved(self):
        self.yes()
        self.assertTrue(self.st.passkey_count(self.B, self.st.devices()[self.B]["pk"]["id"], 40))
        self.st.passkey_local(self.B, self.st.devices()[self.B]["pk"]["id"], False)
        offer = self.to(self.sD, "pk_offer")[-1]
        new = p57.Authenticator()
        self.run_(self.host._app(self.sD, new.register(wire.unb64u(offer["n"]))))
        self.assertTrue(self.to(self.sD, "pk_reg_res")[-1]["ok"])
        self.assertFalse(self.ok())
        n = os.urandom(32)
        self.sD.pk_offer = (n, time.monotonic(), self.rid)
        self.run_(self.host._app(self.sD, p57.Authenticator().register(n)))
        self.assertFalse(self.to(self.sD, "pk_reg_res")[-1]["ok"])
        self.assertEqual(self.st.devices()[self.D]["pk"]["id"], wire.b64u(new.id))
        fa = self.fa(self.phone, wire.unb64u(self.ask_["fa_ch"]))      # the same card again
        self.run_(self.host._app(self.sB, {"t": "pk_peer_answer", "id": self.rid, "ok": True, "fa": fa}))
        self.assertEqual(self.to(self.sB, "pk_peer_answer_res")[-1]["why"], "expired")

    def test_i6_a_counter_that_goes_back_is_still_refused(self):
        clone = p57.Authenticator(count=5)
        _, D, sD = self.device("Mac Chrome", p57.Authenticator(count=3))
        _, B, sB = self.device("iPhone", clone)
        self.edit(B, sc=40)
        rid = self.req(sD)["id"]
        self.assertEqual(self.answer(sB, clone, self.to(sB, "pk_peer_ask")[-1])["why"], "passkey_failed")
        self.assertFalse(self.host.pkpeer.approved(D, rid))
        clone.count = 41
        self.assertTrue(self.answer(sB, clone, self.to(sB, "pk_peer_ask")[-1])["ok"])
        self.assertGreater(self.st.devices()[B]["pk"]["sc"], 40)


for _cls in (Hook, PeerFlow):                       # only the fixtures of the parents, not their tests
    for _n in [n for n in dir(_cls) if n.startswith("test_") and n not in vars(_cls)]:
        setattr(_cls, _n, None)

if __name__ == "__main__":
    unittest.main()
