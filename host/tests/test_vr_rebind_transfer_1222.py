"""vr-cloud-rebind-revocation-1222 (second security review of PR #35, R1-R4): the seat transfer code and a revocation that
happens around it — which code an answer is about, the size limit in bytes, a revocation the account page still has open."""
import _hermetic  # noqa: F401,I001
import argparse
import contextlib
import io
import json
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

from agentj import admin, cli, cloud, seat_transfer as X, wire
from agentj.state import State


class Transfer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = State(pathlib.Path(tmp.name) / "s")
        self.st.init()
        cloud.write_cloud(self.st, {"api": "https://agentj.app/api", "host_id": wire.b64u(b"a" * 16), "tenant": {"slug": "acme", "name": "x"},
                                    "linked_at": 1, "last_seq": 0, "via": "seat"})
        self.rows = []

    def phone(self, name="phone"):
        pub = os.urandom(32)
        self.st.pair_device(pub, name, os.urandom(32))
        return wire.device_id(pub)

    def post(self, url, env, *a, **k):
        q, exp = json.loads(wire.unb64u(env["body"])), int(time.time() * 1000) + 86_400_000
        live = [r for r in self.rows if r["s"] == "issued"]
        if url.endswith("/seat-transfer"):
            for r in live:
                r["s"] = "revoked"
            self.rows.append({"h": q["token_hash"], "s": "issued"})
            return 201, {"setup_id": wire.b64u(os.urandom(16)), "expires_at": exp, "tenant": {"slug": "acme", "name": "x"}}
        if url.endswith("/cancel"):
            for r in live:
                r["s"] = "revoked"
            return 200, {"status": "cancelled" if live else "bound" if self.rows and self.rows[-1]["s"] == "bound" else "none"}
        return 200, {"status": self.rows[-1]["s"], "expires_at": exp}

    def test_x7_a_full_list_never_gives_a_place_to_a_moved_remote(self):
        mine = {self.phone(f"P{i}") for i in range(10)}
        code = X.new_token()
        b = X.seal(code, json.dumps({"v": 1, "from": "x", "devices": [{"pub": wire.b64u(os.urandom(32)), "sign": wire.b64u(os.urandom(32)), "name": "n"}]}))
        X.apply_handover(self.st, code, {"b": b, "mac": X.mac(code, X.HANDOVER_LABEL, b)})
        self.assertEqual(set(self.st.devices()), mine)

    def test_d9_a_revocation_before_an_older_hosts_code_does_not_end_it(self):
        gone = self.phone()
        self.st.remove_device(gone)
        X.issue(self.st, "", post=self.post)
        d = X.read(self.st)
        d.pop("remotes")
        X.write(self.st, {**d, "issued_at": d["issued_at"] + 5})
        self.assertFalse(X.stale(self.st))

    def test_d10_d11_ending_the_old_code_never_ends_the_one_being_made(self):
        lost = self.phone("lost")
        X.issue(self.st, "", post=self.post)
        self.st.remove_device(lost)
        other = threading.Thread(target=lambda: X.drop_stale(self.st, post=self.post))

        def slow(url, *a, **k):
            r = self.post(url, *a, **k)
            other.start()
            other.join(0.5)
            return r
        X.issue(self.st, "", post=slow)
        other.join(5)
        self.assertEqual((self.rows[-1]["s"], X.view(self.st)["state"]), ("issued", "issued"))

    def test_d14_a_reset_ends_the_code(self):
        self.phone()
        with mock.patch.object(X, "drop_stale") as drop, mock.patch.object(admin.names, "ctl_call", return_value=None), \
                mock.patch.object(cli, "State", return_value=self.st), mock.patch("builtins.input", return_value="RESET"), \
                mock.patch.object(cli.gate, "reset"), contextlib.redirect_stdout(io.StringIO()):
            cli.cmd_passphrase(argparse.Namespace(mode="reset", phone=False))
        drop.assert_called_once()

    def test_r2_a_late_answer_about_the_old_code_leaves_the_new_one_watched(self):
        lost = self.phone("lost")
        X.issue(self.st, "", post=self.post)
        self.rows[-1]["s"] = "revoked"                  # taken back on the account page

        def slow(url, *a, **k):
            r = self.post(url, *a, **k)
            X.issue(self.st, "", post=self.post)       # the terminal issues a new one before the answer is written down
            return r
        X.poll(self.st, post=slow)
        self.assertEqual(X.view(self.st)["state"], "issued")
        self.st.remove_device(lost)
        X.drop_stale(self.st, post=self.post)
        self.assertEqual(self.rows[-1]["s"], "revoked")

    def test_r3_the_limit_counts_bytes(self):
        ids = [self.phone("机" * 63 + str(i)) for i in range(10)]
        for n in range(1, 40):                          # so many replaced passkeys each
            d = json.loads(self.st.devices_path.read_text())
            for did in ids:
                d[did]["pk_ancestors"] = sorted("m.agentj.app:" + os.urandom(32).hex() for _ in range(n))
            self.st.write_private(self.st.devices_path, json.dumps(d).encode())
            self.assertLessEqual(len(X.handover(self.st, X.new_token())["b"]), X.MAX_B, n)

    # ------------------------------------------------------------ N1 (third review): revoked while the code is being issued
    def test_n1_a_revocation_that_lands_after_the_list_was_sealed_ends_the_code_unseen(self):
        lost, kept = self.phone("lost"), self.phone("kept")

        def synced(url, *a, **k):
            if url.endswith("/seat-transfer"):
                self.st.remove_device(lost)             # taken over and confirmed before the request arrives: the cloud sees no debt
            return self.post(url, *a, **k)
        with self.assertRaises(X.TransferError) as e:
            X.issue(self.st, "", post=synced)
        self.assertEqual((e.exception.why, self.rows[-1]["s"], X.view(self.st)["state"]), ("revocation_pending", "revoked", "cancelled"))
        X.issue(self.st, "", post=self.post)
        self.assertEqual((self.rows[-1]["s"], list(X.read(self.st)["remotes"])), ("issued", [kept]))

    # ------------------------------------------------------------ R1: 409 revocation_pending
    def test_r1_the_terminal_says_why_and_what_to_do_in_both_languages(self):
        self.phone()
        with mock.patch.object(X, "admin_check", return_value=True), mock.patch("agentj.state.State", return_value=self.st), \
                mock.patch.object(cloud, "post_json", return_value=(409, {"error": "revocation_pending"})), \
                self.assertRaises(SystemExit) as e:
            X.cmd(argparse.Namespace(seat_cmd="transfer", status=False, cancel=False, show=False, out=None, json=False))
        for part in ("吊销或解绑还没同步", "agentj service start", "先升级再转移", "has not reached this Agent J host yet", "Start the Agent J service",
                     "upgrade it first"):
            self.assertIn(part, e.exception.code)
        self.assertEqual(X.read(self.st), {}, "no code was written down")

    def test_r1_only_that_answer_is_called_so(self):
        for status, err, why in ((409, "revocation_pending", "revocation_pending"), (409, "billing_busy", "billing_busy"), (409, "x", "error"),
                                 (404, "revocation_pending", "not_found"), (429, "revocation_pending", "rate_limited")):
            with self.assertRaises(X.TransferError) as e:
                X.issue(self.st, "", post=lambda *a, **k: (status, {"error": err}))
            self.assertEqual(e.exception.why, why)

    # ------------------------------------------------------------ a late answer writes nothing about another code
    def test_r2_no_late_answer_ends_the_new_code(self):
        def bound(status):
            return {"status": "bound", "arrival": None} if status == "bound" else {"status": status}
        for answer in ("bound", "revoked", "expired", "none"):
            with self.subTest(answer):
                X.issue(self.st, "", post=self.post)

                def slow(url, *a, **k):
                    X.issue(self.st, "", post=self.post)
                    return 200, bound(answer)
                self.assertIsNone(X.poll(self.st, post=slow))
                self.assertEqual((X.view(self.st)["state"], "token" in X.read(self.st)), ("issued", True))

    def test_r2_a_late_arrival_or_expiry_leaves_the_new_code_alone(self):
        def again(answer):
            def post(url, *a, **k):
                X.issue(self.st, "", post=self.post)
                return 200, answer
            return post

        def poll_moved():
            new = State(self.st.root.parent / "new")
            new.init(relay="wss://relay2.example.test")
            return X.poll(self.st, post=again({"status": "bound", "arrival": X.arrival(new, X.read(self.st)["token"]), "agent_name": "N"}))

        def expire():
            old = {**X.read(self.st), "expires_at": 1}
            X.issue(self.st, "", post=self.post)
            real, seen = X.read, []
            with mock.patch.object(X, "read", side_effect=lambda st: seen.append(1) or (old if len(seen) == 1 else real(st))):
                X.expire_due(self.st)
        for name, act in (("moved", poll_moved), ("expired", expire)):
            with self.subTest(name):
                X.issue(self.st, "", post=self.post)
                old = X.read(self.st)["token"]
                act()
                now = X.read(self.st)
                self.assertEqual((now["state"], "moved" in now), ("issued", False))
                self.assertNotEqual(now.get("token", old), old)

    def test_taking_a_code_back_and_issuing_one_never_cross(self):
        X.issue(self.st, "", post=self.post)
        other = threading.Thread(target=lambda: X.issue(self.st, "", post=self.post))

        def slow(url, *a, **k):
            other.start()                               # a new code is asked for before the cancellation reaches the Dashboard
            other.join(0.5)
            return self.post(url, *a, **k)
        self.assertEqual(X.cancel(self.st, post=slow), "cancelled")
        other.join(5)
        self.assertEqual((self.rows[-1]["s"], X.view(self.st)["state"]), ("issued", "issued"))

    def test_r2_the_check_and_the_write_are_one_step(self):
        """Another process holds transfer.json while it writes a new code: the answer about the old one waits, then finds it changed."""
        X.issue(self.st, "", post=self.post)
        old, got = X.read(self.st), []
        with self.st.file_lock("seat_transfer"):
            t = threading.Thread(target=lambda: got.append(X.settle(self.st, "revoked", of=old["token"])))
            t.start()
            t.join(0.3)
            self.assertEqual(got, [])
            X.write(self.st, {**old, "token": X.new_token()})
        t.join(5)
        self.assertEqual((got, X.view(self.st)["state"]), ([None], "issued"))

    # ------------------------------------------------------------ the code is used, and then a remote is revoked here
    def test_a_revocation_after_the_move_says_to_repeat_it_on_the_new_host(self):
        def revoke():
            did, out = self.phone("lost"), io.StringIO()
            with mock.patch.object(cli, "State", return_value=self.st), mock.patch.object(cli, "_ctl_quiet", return_value={}), \
                    mock.patch.object(cli.names, "ctl_call", return_value={"ok": True, "closed": 0}), contextlib.redirect_stdout(out):
                cli.cmd_revoke(argparse.Namespace(device=did))
            return out.getvalue()
        self.assertNotIn("新主机上再吊销一次", revoke(), "no transfer")
        X.issue(self.st, "", post=self.post)
        self.assertNotIn("新主机上再吊销一次", revoke(), "the code still waits: it is ended instead")
        self.rows[-1]["s"] = "bound"
        self.assertEqual(X.poll(self.st, post=self.post), "bound")
        said = revoke()
        self.assertIn("要到新主机上再吊销一次", said)
        self.assertIn("revoke that remote on the new host as well", said)
        cloud.write_cloud(self.st, {**cloud.read_cloud(self.st), "linked_at": int(time.time()) + 5})
        self.assertNotIn("新主机上再吊销一次", revoke(), "this host holds a seat of its own again")

    def test_a_reset_after_the_move_says_so_too(self):
        self.phone()
        X.issue(self.st, "", post=self.post)
        self.rows[-1]["s"] = "bound"                    # used, and this host has not heard of it yet
        with mock.patch.object(cloud, "post_json", self.post), mock.patch.object(admin.names, "ctl_call", return_value=None), \
                mock.patch.object(cli, "State", return_value=self.st), mock.patch("builtins.input", return_value="RESET"), \
                mock.patch.object(cli.gate, "reset"), contextlib.redirect_stdout(io.StringIO()) as out:
            cli.cmd_passphrase(argparse.Namespace(mode="reset", phone=False))
        self.assertIn("要到新主机上再吊销一次", out.getvalue())


if __name__ == "__main__":
    unittest.main()
