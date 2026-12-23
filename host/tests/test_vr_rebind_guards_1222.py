"""vr-cloud-rebind-revocation-1222: decisions around a seat change that nothing else watches — a revoked remote in the old
host's handover, and four short guards of the unlink path (security review of PR #35: F1, F5)."""
import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from agentj import cli, cloud, credential_revoke, diskq, seat_leave, seat_transfer, wire
from agentj.state import State

API, OLD, NEW = "https://agentj.app/api", wire.b64u(b"a" * 16), wire.b64u(b"b" * 16)


def passkey(size=32):
    spki = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.DER,
                                                                             serialization.PublicFormat.SubjectPublicKeyInfo)
    return {"id": wire.b64u(os.urandom(size)), "alg": -7, "spki": wire.b64u(spki), "rp": "m.agentj.app", "sc": 0}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.st = self.host("s")

    def host(self, name):
        st = State(self.root / name)
        st.init()
        return st

    def remote(self, st, name, pk=None):
        pub = os.urandom(32)
        st.pair_device(pub, name, os.urandom(32))
        if pk:
            self.assertTrue(st.set_passkey(pub, pk))
        return wire.device_id(pub)

    def link(self, host):
        cloud.write_cloud(self.st, {"api": API, "host_id": host, "tenant": {"slug": "acme", "name": "x"}, "linked_at": 1, "last_seq": 0, "via": "seat"})
        return cloud.read_cloud(self.st)


class Handover(Case):
    """F1: the old host hands its remotes over with its own code. One whose passkey was revoked HERE does not come back."""

    def names(self, one, **journal):
        """What this host lists after a move from `one` with the revocations in `journal`."""
        self.st.write_private(self.st.root / "credential_revocations.json",
                              json.dumps({"epoch": 0, "fingerprints": [], "devices": [], **journal}).encode())
        code = seat_transfer.new_token()
        n = seat_transfer.apply_handover(self.st, code, seat_transfer.handover(one, code))
        got = sorted(v["name"] for v in self.st.devices().values())
        self.assertEqual(n, len(got))
        return got

    def test_a_revoked_passkey_stays_out_whatever_its_device_key_is(self):
        for journal in (lambda pk: {"local_fingerprints": [credential_revoke.fingerprint(pk["id"])]},     # of an earlier seat
                        lambda pk: {"epoch": 1, "fingerprints": [credential_revoke.target(pk)]}):         # of this one
            one, key, other = self.host("one" + os.urandom(4).hex()), passkey(), passkey()
            self.remote(one, "revoked", key)
            self.remote(one, "phone", other)
            self.remote(one, "no Face ID")
            self.st = self.host("two" + os.urandom(4).hex())
            with self.subTest(journal=journal(key)):
                self.assertEqual(self.names(one, **journal(key)), ["no Face ID", "phone"])
                self.assertIn('"revoked"', self.st.log_path.read_text())

    def test_a_handover_without_room_for_the_keys_still_says_which_they_were(self):
        one, keys = self.host("one"), [passkey(1000) for _ in range(10)]
        for i, k in enumerate(keys):
            self.remote(one, f"r{i}", k)
        code = seat_transfer.new_token()
        rows = seat_transfer.verify_handover(code, seat_transfer.handover(one, code))
        self.assertEqual((len(rows), [r for r in rows if "pk" in r]), (10, []), "this is the case without the keys")
        self.assertEqual(self.names(one, local_fingerprints=[credential_revoke.fingerprint(keys[3]["id"])]), [f"r{i}" for i in range(10) if i != 3])
        self.revoke_here(keys[5])        # and the same key revoked only after the move
        self.assertEqual(sorted(v["name"] for v in self.st.devices().values()), [f"r{i}" for i in range(10) if i not in (3, 5)])

    def revoke_here(self, pk):
        """The state the journal is in when a snapshot revoked `pk`: State.devices() filters by it."""
        p = self.st.root / "credential_revocations.json"
        self.st.write_private(p, json.dumps({**json.loads(p.read_text()), "epoch": 1, "fingerprints": [credential_revoke.target(pk)]}).encode())

    def test_a_remote_that_changed_its_passkey_on_the_old_host_is_still_recognised(self):
        """X had K1 on both hosts and K1 was revoked here; on the old host X has replaced K1 with K2 since."""
        k1, k2, one = passkey(), passkey(), self.host("one")
        for name, first in (("X", k1), ("Y", passkey())):
            pub = os.urandom(32)
            one.pair_device(pub, name, os.urandom(32))
            self.assertTrue(one.set_passkey(pub, first))
            self.assertTrue(one.set_passkey(pub, k2 if name == "X" else passkey(), peer_ok=True))
        self.assertEqual(self.names(one, local_fingerprints=[credential_revoke.fingerprint(k1["id"])]), ["Y"])
        self.st = self.host("three")     # nothing revoked yet: both move; then K1 is revoked here and takes X out
        self.assertEqual(self.names(one), ["X", "Y"])
        self.revoke_here(k1)
        self.assertEqual([v["name"] for v in self.st.devices().values()], ["Y"])

    def test_one_remote_with_a_very_long_history_does_not_keep_the_others_behind(self):
        one = self.host("one")
        for i in range(4):
            did = self.remote(one, f"r{i}", passkey())
            if not i:
                raw = json.loads(one.devices_path.read_text())
                raw[did]["pk_ancestors"] = [f"m.agentj.app:{n:064x}" for n in range(200)]
                one.write_private(one.devices_path, json.dumps(raw).encode())
        self.assertEqual(self.names(one), ["r1", "r2", "r3"])
        self.assertIn('"too_long"', one.log_path.read_text())

    def test_a_handover_of_an_older_host_or_with_odd_fields_is_read_as_before(self):
        code = seat_transfer.new_token()
        key = passkey()
        pub, sign = os.urandom(32), os.urandom(32)

        def seal(**more):
            b = seat_transfer.seal(code, json.dumps({"v": 1, "from": "x", "devices": [{"pub": wire.b64u(pub), "sign": wire.b64u(sign), "name": "A", **more}]}))
            return seat_transfer.verify_handover(code, {"b": b, "mac": seat_transfer.mac(code, seat_transfer.HANDOVER_LABEL, b)})
        plain = {"pub": pub, "sign": sign, "name": "A"}
        self.assertEqual(seal(), [plain])
        for odd in ({"fps": "nonsense"}, {"fps": [7, "x", {}]}, {"pk": {**key, "id": "***"}}, {"pk": {**key, "rp": "Bad:RP"}}):
            self.assertEqual(seal(**odd), [plain], odd)
        row = seal(pk=key)[0]
        self.assertEqual((row["pk"]["id"], row["fps"]), (key["id"], [credential_revoke.target(key)]))


class Guards(Case):
    def setUp(self):
        super().setUp()
        self.remote(self.st, "phone")

    def test_a_200_that_does_not_say_left_is_no_answer(self):
        for body in ({}, {"status": "ok"}, {"status": "not_found"}, {"status": None}):
            r = cloud.seat_leave(self.st, API, host=OLD, post=lambda *a, body=body, **k: (200, body))
            self.assertEqual(r["status"], "fail", body)

    def test_an_ended_seat_is_never_asked_about_again(self):
        link = self.link(OLD)
        self.st.write_private(cloud.leave_path(self.st), json.dumps({"api": API, "host_id": OLD, "slug": "acme", "ended": True}).encode())
        with mock.patch.object(cloud, "seat_leave", return_value={"status": "left"}) as ask:
            self.assertIs(seat_leave.own(self.st, link), False)
        ask.assert_not_called()

    def test_the_round_before_a_late_leave_ends_on_the_disk(self):
        async def ok(*_, **__):
            return True
        with mock.patch.object(credential_revoke.Revocations, "sync", ok), mock.patch.object(diskq, "on_disk", return_value=False), \
                self.assertRaises(ValueError):
            credential_revoke.before_leaving(self.st, {"api": API, "host_id": OLD}, lambda ids: None)

    def test_the_remotes_of_a_new_seat_are_not_the_old_seats(self):
        self.link(NEW)
        self.assertEqual(cli._forget_remotes(self.st), 0)
        self.assertEqual(len(self.st.devices()), 1)


if __name__ == "__main__":
    unittest.main()
