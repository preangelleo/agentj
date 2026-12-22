"""vr-cloud-hook-update-atomic-1222: a webhook command that answers with an error has changed nothing, in memory or on disk.

Every refusal of `agentj hook update` × every other field it can carry, the owner's card (allowed, denied, timed out, host
restarted while it waits), a temporary hook that could not become resident, the same rule for create / rotate / the phone's
pause, and writes that fail half way."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import argparse
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentj import application_ingress, hook_service, hooks
import test_0300_application_ingress as frames
import test_0315b_r0081_owner_channel as owner_channel
from test_p366_hooks import FakeOrders, meta_for, run, svc, verified

UNVERIFIED = {"ok": False, "why": "application_ingress_unverified"}
WAKE = {"field": "action", "values": ["opened"]}
RULE = {"field": "type", "values": ["paid"]}
NET, NET2, ELSEWHERE = "198.51.100.0/24", "203.0.113.0/24", "100.64.0.0/10"
OID = "o20261222-120000-abcd"
# every field `hook update` can carry that needs no approval by itself
QUIET = {"name": {"name": "new name"}, "note": {"note": "new note"}, "wake": {"wake": WAKE}, "wake off": {"wake": None},
         "notify": {"notify": "digest"}, "notify_units": {"notify_units": ["unit-a=immediate"]}, "e2e": {"e2e": True},
         "pause": {"enabled": False}, "ip": {"ip_allow": [NET]}}


def together(*skip):
    out = {}
    for name, fields in QUIET.items():
        if name != "wake off" and not set(fields) & set(skip):
            out.update(fields)
    return out


def combos(*skip):
    """Each quiet field alone, then all of them at once; never one the refusal itself uses."""
    rows = [(name, fields) for name, fields in QUIET.items() if not set(fields) & set(skip)]
    return [("alone", {}), *rows, ("all", together(*skip))]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.tmp, self.now = tmp.name, time.time()
        self.host, self.s = svc(self.tmp, clock=lambda: self.now)

    def make(self, life="ttl", order=None, secret=None, **spec):
        async def create():
            with verified():
                return await self.s.cli({"t": "create", **({"order": order} if order else {}), "hook": {
                    "preset": "callback", "auth": {"signed": "ts.body"}, "life": life, "ip_allow": [NET, NET2], "wake": RULE,
                    **({} if order else {"target": "main"}), **spec}})
        res = run(create())
        self.assertTrue(res["ok"], res)
        self.host.broadcasts.clear()
        return self.s.store.get(res["hook"]["id"])

    def state(self):
        """Memory and disk, byte for byte (key order included)."""
        root = Path(self.tmp) / "hooks"
        return json.dumps(self.s.store.doc), {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def update(self, h, fields, frame=True, **req):
        async def go():
            with verified() if frame else contextlib.nullcontext():
                return await self.s.cli({"t": "update", "id": h["id"], "set": fields, **req})
        return run(go())

    def refused(self, h, fields, want, **kw):
        before = self.state()
        self.assertIn(h["id"].encode(), before[1]["hooks.json"])
        res = self.update(h, fields, **kw)
        self.assertEqual({k: res.get(k) for k in want}, want, res)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.host.broadcasts, [], "nothing changed: the phone is not told to re-read")

    def post(self, h, body, ip="198.51.100.7"):
        body = json.dumps(body).encode()
        hd, tok = hooks.sign_test(h, self.s.store.keys(h["id"])[0], body, self.now)
        return run(self.s.handle(meta_for(h, hd, tok, ip=ip), body))

    def works(self, h):
        """The hook still takes a signed delivery under its own (old) wake rule, addresses and secret."""
        n = self.s.store.get(h["id"]).get("count") or 0
        self.assertEqual(self.post(h, {"type": "paid", "n": self.now}), (200, {"ok": True}))
        self.assertEqual(self.post(h, {"type": "other", "action": "opened", "n": self.now}), (200, {"ok": True, "skipped": True}))
        self.assertEqual(self.post(h, {"type": "paid"}, ip="192.0.2.1")[0], 403)
        self.assertEqual(self.s.store.get(h["id"])["count"], n + 2)


class EveryRefusal(Base):
    WIDEN = {"target": {"target": "wait"}, "no ip": {"ip_allow": []}, "other ip": {"ip_allow": [NET, ELSEWHERE]}}

    def test_a_widening_outside_the_owners_frame(self):
        h = self.make("resident")
        for why, wide in self.WIDEN.items():
            for name, fields in combos(*wide):
                with self.subTest(widen=why, with_=name):
                    self.refused(h, {**fields, **wide}, UNVERIFIED, frame=False)
        self.host.ask.assert_not_called()
        self.works(h)

    def test_turning_back_on_and_plain_again_outside_the_owners_frame(self):
        off = self.make("resident")
        self.assertTrue(self.update(off, {"enabled": False})["ok"])
        sealed = self.make("resident", e2e=True)
        self.host.broadcasts.clear()
        for h, wide in ((off, {"enabled": True}), (sealed, {"e2e": False})):
            for name, fields in combos(*wide):
                with self.subTest(widen=wide, with_=name):
                    self.refused(h, {**fields, **wide}, UNVERIFIED, frame=False)
        self.assertTrue(self.s.store.seal_keys(sealed["id"]))

    def test_another_card_is_open(self):
        h = self.make("resident")
        self.s.widening.add(h["id"])
        for why, wide in self.WIDEN.items():
            for name, fields in combos(*wide):
                with self.subTest(widen=why, with_=name):
                    self.refused(h, {**fields, **wide}, {"ok": False, "why": "pending"})
        self.host.ask.assert_not_called()

    def test_a_hook_that_waits_for_its_first_approval(self):
        h = self.make("ttl")
        h["state"] = "pending"
        self.s.store.save()
        for name, fields in combos():
            with self.subTest(with_=name):
                self.refused(h, fields, {"ok": False, "why": "pending"})

    def test_the_owner_says_no_or_nothing(self):
        h = self.make("resident")
        for answer in ({"behavior": "deny"}, {"behavior": "deny", "reason": "timeout"}, {}):
            self.host.ask.return_value = answer
            for why, wide in self.WIDEN.items():
                for name, fields in combos(*wide):
                    with self.subTest(answer=answer, widen=why, with_=name):
                        self.refused(h, {**fields, **wide}, UNVERIFIED)
        self.assertEqual(self.s.widening, set())
        self.works(h)

    def test_a_card_that_cannot_be_sent(self):
        h = self.make("resident")
        self.host.ask.side_effect = RuntimeError("no card")
        before = self.state()
        with self.assertRaises(RuntimeError):
            self.update(h, {**together("target"), "target": "wait"})
        self.assertEqual((self.state(), self.s.widening), (before, set()))

    def test_one_bad_field(self):
        temp, res = self.make("ttl"), self.make("resident")
        bad = [({"note": "x" * (hooks.NOTE_MAX + 1)}, "too_long"), ({"target": "nowhere"}, "bad_target"),
               ({"ip_allow": ["x"]}, "bad_ip"), ({"notify": "sometimes"}, "bad_notify"),
               ({"notify_units": ["bad unit"]}, "bad_notify"), ({"wake": {"field": ""}}, "bad_wake"),
               ({"notify_units": [f"u{i}=digest" for i in range(1000)]}, "too_many")]
        rows = [(h, f, w) for h in (temp, res) for f, w in bad] + [(temp, {"ttl": "soon"}, "bad_duration"),
                                                                   (res, {"ttl": "1d"}, "bad_life")]
        for h, fields, why in rows:
            for name, more in combos(*fields):
                with self.subTest(life=h["life"], bad=fields if len(str(fields)) < 80 else why, with_=name):
                    self.refused(h, {**more, **fields}, {"ok": False, "why": why})
                    if h is temp:
                        self.refused(h, {**more, **fields, "life": "resident"}, {"ok": False, "why": why})
        plain = self.make("ttl", preset="github", auth={})
        for name, more in combos("e2e"):
            with self.subTest(bad="e2e", with_=name):
                self.refused(plain, {**more, "e2e": True}, {"ok": False, "why": "e2e_needs_hmac"})

    def test_an_order_asks_for_too_much(self):
        self.s.orders = FakeOrders({OID: {"max": 2, "life": ["once", "ttl"]}})
        h = self.make("ttl", order=OID)
        for fields, why in (({"life": "resident"}, "resident_needs_owner"), ({"target": "main"}, "bad_target")):
            for name, more in combos(*fields):
                with self.subTest(bad=fields, with_=name):
                    self.refused(h, {**more, **fields}, {"ok": False, "why": why}, order=OID)


class TheOwnersCard(Base):
    ALL = {**together("ip_allow", "enabled"), "target": "wait", "ip_allow": []}

    def waiting(self, h, fields, during):
        """Run `during` while the card is open; then the card gets what it returns."""
        async def go():
            shown, answer = asyncio.Event(), asyncio.get_running_loop().create_future()

            async def ask(*a, **k):
                shown.set()
                return await answer
            self.host.ask.side_effect = ask
            with verified():
                task = asyncio.ensure_future(self.s.cli({"t": "update", "id": h["id"], "set": fields}))
                await asyncio.wait_for(shown.wait(), 5)
                got = await asyncio.to_thread(during)
                if got is None:                       # the host goes away with the card open
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
                    return None
                answer.set_result(got)
                return await task
        return run(go())

    def test_allowed_every_field_takes_effect_together(self):
        h = self.make("resident")
        before = self.state()

        def during():
            self.assertEqual(self.state(), before, "nothing is saved while the card waits")
            self.works(h)                             # old rules, old addresses
            self.saves = []
            real = self.s.store.save
            self.s.store.save = lambda: (real(), self.saves.append(json.loads((Path(self.tmp) / "hooks/hooks.json").read_text())))
            return {"behavior": "allow"}
        res = self.waiting(h, self.ALL, during)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(self.saves), 1, "one save, never a half")
        for row in (self.saves[0]["hooks"][h["id"]], self.s.store.get(h["id"])):
            self.assertEqual((row["target"], row["ip_allow"], row["wake"], row["notify"], row["notify_units"], row["name"], row["note"]),
                             ("wait", [], WAKE, "digest", {"unit-a": "immediate"}, "new name", "new note"))
            self.assertTrue(row["e2e"] and row["seal"]["pub"])
        self.assertEqual(self.s.store.seal_keys(h["id"])[0][0], h["seal"]["kid"])
        self.assertEqual(h["count"], 2, "deliveries counted while the card waited are kept")
        card = self.host.ask.call_args.args[1]["card"]
        for shown in ("new name", "wait", "opened", "端到端加密"):
            self.assertIn(shown, card)

    def test_denied_and_timed_out_nothing_takes_effect(self):
        for answer in ({"behavior": "deny"}, {"behavior": "deny", "reason": "timeout"}):
            with self.subTest(answer=answer):
                h = self.make("resident")
                before = self.state()
                self.assertEqual(self.waiting(h, self.ALL, lambda: answer), UNVERIFIED)
                self.assertEqual(self.state(), before)
                self.works(h)

    def test_host_restarts_while_the_card_waits(self):
        h = self.make("resident")
        before = self.state()
        self.assertIsNone(self.waiting(h, self.ALL, lambda: None))
        self.assertEqual(self.state(), before)
        self.host, self.s = svc(self.tmp, clock=lambda: self.now)          # the next serve reads the disk
        self.assertEqual(json.loads(self.state()[0]), json.loads(before[0]))
        h = self.s.store.get(h["id"])
        self.assertEqual((h["state"], h["target"], h["wake"]), ("active", "main", RULE))
        self.works(h)
        self.assertTrue(self.update(h, self.ALL)["ok"], "the command can simply be run again")

    def test_a_field_changed_meanwhile_wins_and_the_rest_stays_out(self):
        h = self.make("resident")

        def during():
            self.assertTrue(run(self.s.cli({"t": "update", "id": h["id"], "set": {"wake": None}}))["ok"])
            self.after = self.state()
            return {"behavior": "allow"}
        self.assertEqual(self.waiting(h, self.ALL, during), UNVERIFIED)
        self.assertEqual(self.state(), self.after)

    def test_revoked_while_the_card_waits_stays_revoked(self):
        h = self.make("resident")

        def during():
            run(self.s.cli({"t": "revoke", "id": h["id"]}))
            self.after = self.state()
            return {"behavior": "allow"}
        self.assertEqual(self.waiting(h, self.ALL, during), UNVERIFIED)
        self.assertEqual(self.state(), self.after)

    def test_plain_again_deletes_the_private_key_only_when_allowed(self):
        h = self.make("resident", e2e=True)
        self.assertTrue(self.waiting(h, {"e2e": False, "wake": WAKE}, lambda: {"behavior": "allow"})["ok"])
        self.assertEqual((h["e2e"], h["seal"], h["wake"], self.s.store.seal_keys(h["id"])), (False, None, WAKE, []))

    def test_what_needs_no_card_still_needs_none(self):
        h = self.make("resident")
        self.assertTrue(self.update(h, together(), frame=False)["ok"])
        before = self.state()
        self.assertTrue(self.update(h, ["not an object"], frame=False)["ok"], "no fields, no change, no crash")
        self.assertEqual(self.state(), before)
        self.host.ask.assert_not_called()
        self.assertEqual((h["wake"], h["enabled"], h["e2e"], h["notify"]), (WAKE, False, True, "digest"))

    def test_the_command_line_waits_as_long_as_the_card(self):
        """The card stays open 2 minutes; a command that gave up earlier said "not running" and voided the later yes."""
        ap, seen = argparse.ArgumentParser(), []
        hook_service.add_parser(ap.add_subparsers())
        h = self.make("resident")

        def ask(req, timeout=30):
            seen.append(timeout)
            return {"ok": True, "hook": self.s.view(h)}
        with patch.object(hook_service, "ask", ask), contextlib.redirect_stdout(io.StringIO()):
            a = ap.parse_args(["hook", "update", h["id"], "--target", "wait"])
            a.fn(a)
        self.assertGreater(seen[0], 120)


class TemporaryToResident(Base):
    def test_refused_keeps_the_temporary_hook_until_its_own_expiry(self):
        for life in ("ttl", "once"):
            h = self.make(life, ttl="2h")
            for name, fields in combos():
                with self.subTest(life=life, with_=name):
                    self.refused(h, {**fields, "life": "resident"}, UNVERIFIED, frame=False)
                    self.refused(h, {**fields, "life": "resident", "ttl": "7d", "target": "wait"}, UNVERIFIED, frame=False)
        h = self.make("ttl", ttl="2h")
        self.refused(h, {"life": "resident", "wake": WAKE}, UNVERIFIED, frame=False)
        self.now += 7100
        self.works(h)
        self.now += 101
        self.assertEqual(self.post_expired(h), 410)
        self.assertEqual(self.s.store.get(h["id"])["state"], "expired")

    def post_expired(self, h):
        return run(self.s.handle({"h": h["id"], "m": "POST"}, b"{}"))[0]

    def test_refused_keeps_it_across_a_restart_too(self):
        h = self.make("ttl", ttl="2h")
        self.refused(h, {"life": "resident", "wake": WAKE}, UNVERIFIED, frame=False)
        self.host, self.s = svc(self.tmp, clock=lambda: self.now)
        self.works(self.s.store.get(h["id"]))

    def test_refused_leaves_its_send_grants_alone(self):
        h, gone = self.make("ttl"), []
        self.s.store.on_end = gone.append
        self.refused(h, {"life": "resident"}, UNVERIFIED, frame=False)
        self.assertEqual(gone, [])

    def test_admitted_all_fields_in_one_save(self):
        h, saved = self.make("ttl", e2e=True), []
        real = self.s.store.save
        self.s.store.save = lambda: (real(), saved.append(json.loads((Path(self.tmp) / "hooks/hooks.json").read_text())))
        res = self.update(h, {"life": "resident", "wake": WAKE, "e2e": False, "target": "wait", "name": "n"})
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(saved), 1)
        for row in (saved[0]["hooks"][h["id"]], h):
            self.assertEqual((row["life"], row["state"], row["expires"], row["wake"], row["target"], row["e2e"], row["seal"]),
                             ("resident", "active", None, WAKE, "wait", False, None))
            self.assertEqual(row["approved"]["actor"], "paired")
        self.assertEqual(self.s.store.seal_keys(h["id"]), [], "no private key is left behind")


class OtherCommands(Base):
    def test_a_refused_create_leaves_nothing_behind(self):
        self.make("ttl")
        self.s.orders = FakeOrders({OID: {"max": 1, "life": ["once"]}})
        rows = [({"life": "resident"}, {}, "application_ingress_unverified"),
                ({"life": "resident", "e2e": True}, {}, "application_ingress_unverified"),
                ({"notify": "sometimes"}, {}, "bad_notify"), ({"wake": {}}, {}, "bad_wake"), ({"target": "nowhere"}, {}, "bad_target"),
                ({"target": "order:" + OID[:-1] + "e"}, {}, "bad_target"), ({}, {"secret": "short"}, "bad_secret"),
                ({"life": "resident"}, {"order": OID}, "resident_needs_owner"), ({"life": "ttl"}, {"order": OID}, "no_grant")]
        for spec, req, why in rows:
            with self.subTest(spec=spec, req=req):
                before = self.state()
                res = run(self.s.cli({"t": "create", "hook": {"preset": "callback", **spec}, **req}))
                self.assertEqual((res["ok"], res["why"]), (False, why))
                self.assertEqual(self.state(), before)

    def test_a_full_list_is_said_before_anything_is_written(self):
        for _ in range(hooks.RESIDENT_MAX):
            self.make("resident")
        before = self.state()
        res = run(self.s.cli({"t": "create", "hook": {"preset": "callback", "life": "resident"}}))
        self.assertEqual((res["why"], self.state()), ("quota_resident", before))

    def test_a_refused_rotate_changes_nothing(self):
        temp, res = self.make("ttl"), self.make("resident")
        sealed = self.make("resident", e2e=True)
        self.host.ask.return_value = {"behavior": "deny"}
        for h, req, why in ((temp, {"secret": "short"}, "bad_secret"), (temp, {"enc_key": True}, "not_e2e"),
                            (temp, {"grace": "soon"}, "bad_duration"), (sealed, {"enc_key": True, "grace": "soon"}, "bad_duration"),
                            (res, {}, "not_approved"), (res, {"secret": "a-new-secret-value"}, "not_approved")):
            with self.subTest(req=req, why=why):
                before = self.state()
                out = run(self.s.cli({"t": "rotate", "id": h["id"], **req}))
                self.assertEqual((out["ok"], out["why"], self.state()), (False, why, before))
        self.works(temp)


class AWriteFails(Base):
    """The disk refuses the record after a key file was already replaced: all of it goes back, in memory and on disk."""

    @contextlib.contextmanager
    def disk_full(self):
        real = os.replace

        def replace(src, dst):
            if str(dst).endswith("/hooks/hooks.json"):
                raise OSError(28, "No space left on device")
            return real(src, dst)
        with patch.object(hooks.os, "replace", replace):
            yield

    def fails(self, req):
        before = self.state()
        with self.disk_full(), self.assertRaises(OSError):
            async def go():
                with verified():
                    return await self.s.cli(req)
            run(go())
        self.assertEqual(self.state(), before)

    def test_update_create_rotate(self):
        temp, res, sealed = self.make("ttl"), self.make("resident"), self.make("ttl", e2e=True)
        stripe = self.make("resident", preset="stripe", auth={})
        rows = [{"t": "update", "id": temp["id"], "set": together()},
                {"t": "update", "id": temp["id"], "set": {**together(), "life": "resident"}},
                {"t": "update", "id": sealed["id"], "set": {**together("e2e"), "e2e": False}},
                {"t": "update", "id": res["id"], "set": {**together("target"), "target": "wait"}},
                {"t": "create", "hook": {"preset": "callback", "e2e": True}},
                {"t": "create", "hook": {"preset": "callback", "life": "resident"}},
                {"t": "rotate", "id": temp["id"], "secret": "a-new-secret-value"},
                {"t": "rotate", "id": sealed["id"], "enc_key": True},
                {"t": "rotate", "id": stripe["id"], "secret": "a-new-secret-value"},
                {"t": "rotate", "id": res["id"], "secret": "a-new-secret-value"}]
        for req in rows:
            with self.subTest(req=req):
                self.fails(req)
        self.works(temp)
        self.works(res)

    def test_pause_and_resume_on_the_phone(self):
        h, s = self.make("resident"), SimpleNamespace(device="dev1")
        self.host.send_app = AsyncMock()
        for op, on in (("pause", True), ("resume", False)):
            h["enabled"] = on
            self.s.store.save()
            before = self.state()
            with self.subTest(op=op), self.disk_full(), self.assertRaises(OSError):
                run(self.s.on_phone(s, "hook_set", {"r": "r" * 22, "id": h["id"], "op": op}))
            self.assertEqual(self.state(), before)


class AnOwnerChannel(owner_channel.Base):
    """The registration of an owner channel lives in the record and in the append-only owner-off.log."""
    disk_full = AWriteFails.disk_full

    async def test_a_failed_save_keeps_the_registration_and_every_earlier_revocation(self):
        self.assertTrue((await self.register())["ok"])
        self.assertTrue((await self.register(on=False))["ok"])                  # rid-1 is revoked for good
        self.assertTrue((await self.register())["ok"])
        off = self.svc.store.dir / "owner-off.log"
        log = off.read_bytes()
        self.assertIn(b"rid-1", log)
        for req in ({"t": "update", "set": {"target": "wait"}}, {"t": "update", "set": {"note": "n"}},
                    {"t": "rotate", "secret": "a-new-secret-value"}, {"t": "rotate", "enc_key": True}):
            with self.subTest(req=req):
                with self.disk_full(), self.assertRaises(OSError):
                    await self.svc.cli({**req, "id": self.h["id"]})
                self.assertEqual(off.read_bytes(), log)
                await self.assert_owner_turn()
        self.assertTrue((await self.svc.cli({"t": "update", "id": self.h["id"], "set": {"target": "wait"}}))["ok"])
        self.assertTrue(self.svc.store.owner_revoked("rid-2"), "a change that is saved still ends the registration")


class RealHostFrame(unittest.IsolatedAsyncioTestCase):
    """The real Host, a real paired frame and the real `Host.ask` instead of stand-ins."""
    asyncSetUp = frames.ApplicationFrames.asyncSetUp
    frame = frames.ApplicationFrames.frame

    async def test_refused_without_the_frame_applied_with_it(self):
        s = hook_service.HookService(self.h)
        s.ensure_net = lambda: None
        h = hooks.build({"preset": "bearer", "life": "resident", "target": "main"}, "main", s.clock())
        temp = hooks.build({"preset": "bearer", "life": "ttl", "target": "main"}, "main", s.clock())
        h["state"] = "active"
        s.store.add(h, b"fixture-key-one")
        s.store.add(temp, b"fixture-key-two")
        path = s.store.dir / "hooks.json"
        change = {"wake": WAKE, "target": "wait", "notify": "digest"}
        for hid, fields in ((h["id"], change), (temp["id"], {**change, "life": "resident"})):
            before = json.dumps(s.store.doc), path.read_bytes()
            self.assertEqual(await s.cli({"t": "update", "id": hid, "set": fields}), UNVERIFIED)
            self.assertEqual((json.dumps(s.store.doc), path.read_bytes()), before)
            got = []

            async def framed(*_):
                self.assertTrue(application_ingress.allowed(self.h))
                got.append(await asyncio.wait_for(s.cli({"t": "update", "id": hid, "set": fields}), 10))
            await self.frame(framed)
            self.assertTrue(got[0]["ok"], got)
            row = json.loads(path.read_text())["hooks"][hid]
            self.assertEqual((row["wake"], row["target"], row["notify"], row["life"], row["state"]),
                             (WAKE, "wait", "digest", "resident", "active"))


if __name__ == "__main__":
    unittest.main()
