"""vr-cloud-rebind-revocation-1222, second independent review: the owner can always get out, and nothing but the Dashboard's own
answer counts as an unbind.

Same bench as test_vr_linked_host_1222 (real `agentj`, real `agentj serve`, test relay, fake control plane with signed
snapshots); nothing outside this repository is used and nothing leaves the loopback.
"""
from __future__ import annotations

import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import fakecp  # noqa: E402
import test_vr_linked_host_1222 as bench  # noqa: E402
from agentj import cloud, credential_revoke, names, wire  # noqa: E402
from agentj.noise import IK, Handshake  # noqa: E402

HOST, REVOKE, WAIT, LEAVE = bench.HOST, bench.REVOKE, bench.WAIT, "/v1/host/seat-leave"
SKIP = ("unlink", "--skip-revocation-sync")

# where `agentj unlink` is killed: five points between its steps
KILL = """
import os, pathlib, signal
from agentj import cloud, diskq, seat_leave
at = {at!r}
def die(): os.kill(os.getpid(), signal.SIGKILL)
if at == "after the sync":
    seat_leave.unlink = lambda *a, **k: die()
if at in ("after the marker", "after the record is gone"):
    real, n = diskq.sync_dir, [0]
    def sync(p):
        real(p); n[0] += 1
        if n[0] == (1 if at == "after the marker" else 2): die()
    diskq.sync_dir = sync
if at == "after the answer":
    leave = cloud.seat_leave
    def answered(*a, **k): leave(*a, **k); die()
    cloud.seat_leave = answered
if at == "before the marker goes":
    unlink = pathlib.Path.unlink
    def gone(self, *a, **k):
        if self.name == "seat_leave_pending.json" and self.exists(): die()
        return unlink(self, *a, **k)
    pathlib.Path.unlink = gone
"""
NO_MARKER = """
import errno
from agentj import state
write = state.State.write_private
def full(self, path, data):
    if path.name == "seat_leave_pending.json": raise OSError(errno.ENOSPC, "no space")
    return write(self, path, data)
state.State.write_private = full
"""


class WaysOut(bench.LinkedHost):
    # the cases of the bench module itself run there
    for _n in [n for n in dir(bench.LinkedHost) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def down_for_good(self):
        self.cp.httpd.shutdown()
        self.cp.httpd.server_close()

    def another_server(self):
        other = bench.Accounts()
        other.sk, other.pin = self.cp.sk, self.cp.pin                      # the one trust root of this bench
        other.__enter__()
        self.addCleanup(other.__exit__)
        os.environ["AGENTJ_API_URL"] = other.url
        return other

    def try_login(self, code):
        return self.agentj("login", "--seat-file", self.seat_file(code), "--name", "Moved")

    def restart_without_relay(self):
        self.service("restart")
        def answers():
            try:
                return names.ctl_call(self.st, {"cmd": "status"}, WAIT)
            except names.ServeBusy:
                return None
        self.until("serve answers", answers)

    # ------------------------------------------------------------ A: the server is gone for good
    def test_a_seat_on_another_server_after_the_old_one_is_gone_for_good(self):
        self.start(self.st)
        devices = self.remotes()
        self.down_for_good()
        self.assertEqual(self.agentj("unlink").returncode, 1)
        self.assertIsNotNone(cloud.read_cloud(self.st))
        out = self.ok(*SKIP)
        for text in ("没有收到通知", "请账号管理员在那里把它移除", "was not told", "Ask an account admin to remove", "agentj revoke"):
            self.assertIn(text, out)
        for text in ("旧遥控器也可能还留着", "old remotes may still be here"):
            self.assertIn(text, out)
        self.assertNotIn("过一会儿再运行一次", out)
        self.assertEqual((cloud.read_cloud(self.st), self.pending().exists(), self.remotes()), (None, False, devices))
        other = self.another_server()
        self.login(self.st, other.code("new-account"), "Moved")
        self.restart(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "the same key, no new pairing")

    def test_an_unlink_that_was_cut_short_is_ended_by_the_owner_when_the_server_is_gone(self):
        """Only the marker is left. Without the owner's yes it stays and `login` stops; every text names the way out."""
        self.start(self.st)
        self.killed()
        self.down_for_good()
        other = self.another_server()
        code = other.code("new-account")
        for args in (("unlink",), ("login", "--seat-file", self.seat_file(code), "--name", "Moved")):
            r = self.agentj(*args)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("--skip-revocation-sync", r.stdout)
            self.assertTrue(self.pending().exists())
        self.approve("no")
        self.restart_without_relay()
        self.assertEqual(self.agentj(*SKIP).returncode, 1)
        self.assertTrue(self.pending().exists(), "only the owner's own yes ends it")
        self.approve("yes")
        self.restart_without_relay()
        self.assertIn("was not told", self.ok(*SKIP))
        self.assertFalse(self.pending().exists())
        self.login(self.st, code, "Moved")

    def test_the_flag_still_tells_a_server_that_answers(self):
        self.start(self.st)
        self.cp.down.add(REVOKE)
        out = self.ok(*SKIP)
        self.assertIn("已经把这台Agent J 主机移出账号 old-account", out)
        self.assertNotIn("没有收到通知", out)
        self.assertEqual((self.cp.bound, self.pending().exists()), ({}, False))

    # ------------------------------------------------------------ B: a 404 that is not the Dashboard's
    def test_another_404_is_not_an_unbind_on_the_account_page(self):
        self.start(self.st)
        devices = self.remotes()
        self.cp.other_404 = "<html>404 Not Found</html>"
        out = self.ok("unlink")
        self.assertIn("没能通知账号后台", out)
        self.assertNotIn("账户页已经先解绑", out)
        for body in ("<html>404 Not Found</html>", {}, {"error": "no_route"}, {"status": "not_found"}, []):
            with self.subTest(body=body):
                self.cp.other_404 = body
                self.assertEqual(self.agentj("unlink").returncode, 1)
                self.assertEqual((self.remotes(), self.pending().exists()), (devices, True))
        self.assertIn(self.st.config()["channel"], self.cp.bound)
        self.cp.other_404 = None                                           # the route is back: finished, nobody has to pair again
        self.ok("unlink")
        self.assertEqual((self.cp.bound, self.remotes(), self.pending().exists()), ({}, devices, False))

    def test_another_404_does_not_hold_the_owner_either(self):
        self.start(self.st)
        devices = self.remotes()
        self.cp.other_404 = {}
        self.assertIn("was not told", self.ok(*SKIP))
        self.assertEqual((self.pending().exists(), self.remotes()), (False, devices))
        self.cp.other_404 = None
        self.assertEqual(self.try_login(self.cp.code("new-account")).returncode, 1, "still bound there, as the text says")
        self.cp.remove(self.st.config()["channel"])                        # the admin removes it
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.assertEqual(self.remotes(), devices)

    # ------------------------------------------------------------ C: the phone cannot get the card
    def test_without_a_relay_link_the_reason_is_said_at_once_and_the_card_comes_later(self):
        """The product's own verification. The cloud's revocation route is down and serve was restarted: no relay link."""
        self.approve("real")
        self.start(self.st)
        self.cp.down.add(REVOKE)
        self.restart_without_relay()
        out = self.run / "unlink.txt"
        with out.open("wb") as f:
            p = subprocess.Popen([sys.executable, "-u", self.cli, *SKIP], cwd=HOST, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                 preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))   # a background test run ignores Ctrl-C, and so would this
        self.addCleanup(p.kill)
        began = time.monotonic()
        self.until("the hint", lambda: "contact support" in out.read_text() or p.poll() is not None or time.monotonic() - began > 30)
        for text in ("手机现在收不到确认卡", "没连上中继", "Ctrl-C", "agentj doctor", "Your phone cannot get the confirmation card", "Why:"):
            self.assertIn(text, out.read_text())
        self.assertIsNone(p.poll(), "it still waits for the owner: nothing else may answer")
        self.assertIsNotNone(cloud.read_cloud(self.st))
        self.cp.down.clear()
        self.relay_up(self.st)
        self.assertEqual(self.card(self.phone), "agentj unlink", "as the hint says: the card comes with the link")
        p.send_signal(signal.SIGINT)
        self.assertEqual(p.wait(WAIT), 1)
        self.assertIn("已停下，没有解绑", out.read_text())
        self.assertNotIn("Traceback", out.read_text())
        self.assertIsNotNone(cloud.read_cloud(self.st))

    def test_with_a_relay_link_nothing_is_said_about_it(self):
        self.start(self.st)
        self.assertNotIn("收不到确认卡", self.ok("unlink"))

    def test_a_report_during_the_confirmation_does_not_void_it(self):
        """The host reports every minute and counts that in its record; an owner may take longer to say yes."""
        self.approve("slow")
        self.start(self.st)
        self.ok("unlink")
        self.assertEqual((cloud.read_cloud(self.st), self.cp.bound), (None, {}))

    def card(self, kp) -> str:
        """The tool of the first card this remote gets after it opened its saved pairing."""
        from websockets.sync.client import connect
        ch = self.st.config()["channel"]
        with connect(f"{self.relay.url}/v1/dev/{ch}", open_timeout=WAIT) as ws:
            def binary():
                while isinstance(m := ws.recv(WAIT), str):
                    pass
                return m
            while json.loads(ws.recv(WAIT)) != {"t": "host", "up": True}:
                pass
            hs = Handshake(IK, True, kp, prologue=wire.resume_prologue(ch), rs=self.st.host_keypair().pub)
            ws.send(bytes([wire.RESUME_INIT]) + hs.write_message(b"{}"))
            hs.read_message(binary()[1:])
            send, recv, _ = hs.split()
            ws.send(bytes([wire.DATA]) + send.encrypt(b"", wire.pad_json({"t": "hello"})))
            chunks = {}
            end = time.monotonic() + WAIT
            while time.monotonic() < end:
                got = wire.unpad_json(recv.decrypt(b"", binary()[1:]))
                chunks[got.get("t")] = chunks.get(got.get("t"), 0) + 1
                if "agentj unlink" in json.dumps(got):
                    return "agentj unlink"
        self.fail(chunks)

    # ------------------------------------------------------------ D: added with the 8-character code
    def test_a_host_added_with_the_8_character_code_is_told_what_it_will_not_hear(self):
        self.start(self.st)
        link = cloud.read_cloud(self.st)
        cloud.write_cloud(self.st, {**link, "via": "code"})
        out = self.ok("unlink")
        for text in ("8 位码", "还要在账号后台里把这台Agent J 主机移除", "这台主机都收不到", "agentj revoke",
                     "8-character code", "hears of no revocation", "Remove this Agent J host"):
            self.assertIn(text, out)
        self.assertEqual((cloud.read_cloud(self.st), self.pending().exists(), self.cp.seat_leaves), (None, False, []))
        self.login_again_after_removal()
        self.assertNotIn("8 位码", self.ok("unlink"), "a seat does tell the cloud")

    def login_again_after_removal(self):
        self.cp.remove(self.st.config()["channel"])
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)

    # ------------------------------------------------------------ E1: what a refused snapshot did
    def test_a_stopped_unlink_does_not_claim_that_nothing_changed(self):
        x, key = self.with_passkey("X")
        self.start(self.st)
        host, _ = self.revoke()                                            # a round that went through; nothing revoked yet
        self.service("stop")
        journal = self.st.root / "credential_revocations.json"
        old = json.loads(journal.read_text())
        old.pop("binding_mark")                                            # as an older version left it, further on than this seat
        self.st.write_private(journal, json.dumps({**old, "epoch": 7}).encode())
        self.cp.down.add(REVOKE)
        self.restart_without_relay()
        self.cp.revoked[host] = [credential_revoke.target(key)]
        self.cp.down.clear()
        r = self.agentj("unlink")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn(wire.device_id(x.pub), self.remotes())
        self.assertNotIn("什么都没改", r.stderr)
        self.assertNotIn("nothing was changed", r.stderr)
        self.assertIn("已被吊销的遥控器仍会移除", r.stderr)
        self.assertIn("already revoked are still removed", r.stderr)
        self.cp.down.add(REVOKE)                                           # no list this time: nothing is said about it
        r = self.agentj("unlink")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("账号没变。", r.stderr)
        self.assertNotIn("仍会移除", r.stderr)
        self.assertNotIn("still removed", r.stderr)

    # ------------------------------------------------------------ E3: the marker is damaged
    def test_a_damaged_marker_never_holds_an_unlink_or_a_login(self):
        self.start(self.st)
        p = self.pending()
        def folder():
            p.mkdir()
            (p / "kept.txt").write_text("not ours")
        damage = {"noise": lambda: self.st.write_private(p, b"\xff\x00{"), "empty": lambda: self.st.write_private(p, b""),
                  "deep": lambda: self.st.write_private(p, b"[" * 200000), "types": lambda: self.st.write_private(p, b'{"api":1,"host_id":[]}'),
                  "folder": folder}
        for name, make in damage.items():
            with self.subTest(linked=True, marker=name):
                make()
                r = self.agentj("unlink")
                self.assertEqual((r.returncode, "Traceback" in r.stderr), (0, False), r.stderr[-600:])
                self.assertEqual((cloud.read_cloud(self.st), self.cp.bound, os.path.lexists(p)), (None, {}, False))
            with self.subTest(linked=False, marker=name):
                make()
                r = self.agentj("unlink")
                self.assertNotIn("Traceback", r.stderr)
                self.login(self.st, self.cp.code("old-account"), f"Again {name}")
                self.restart(self.st)
            if p.is_file():                                                # a login does not need it gone
                p.unlink()
            if p.is_dir():
                for f in p.iterdir():
                    f.unlink()
                p.rmdir()
        aside = [d for d in self.st.root.glob("seat_leave_pending.json.folder-*")]
        self.assertEqual([(d / "kept.txt").read_text() for d in aside], ["not ours"], "moved aside, not emptied")

    def test_an_unbind_on_the_account_page_removes_the_remotes_whatever_the_marker_is(self):
        self.start(self.st)
        self.pending().mkdir()
        self.cp.remove(self.st.config()["channel"])
        self.until("serve found out", lambda: not self.st.cloud_path.exists())
        self.until("the remotes are gone", lambda: self.remotes() == {})

    def test_a_marker_that_cannot_be_written_is_said_and_the_owner_can_go_on(self):
        self.start(self.st)
        r = self.agentj("unlink", patch=NO_MARKER)
        self.assertEqual((r.returncode, "Traceback" in r.stderr), (1, False), r.stderr[-600:])
        for text in ("写不了", "磁盘空间", "cannot be written"):
            self.assertIn(text, r.stderr)
        self.assertIsNotNone(cloud.read_cloud(self.st))
        r = self.agentj(*SKIP, patch=NO_MARKER)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("was not told", r.stdout)
        self.assertIsNone(cloud.read_cloud(self.st))

    def test_an_older_marker_goes_too_when_no_new_one_can_be_written(self):
        self.start(self.st)
        self.assertEqual(self.agentj("unlink", patch=KILL.format(at="after the marker")).returncode, -signal.SIGKILL)
        self.assertTrue(self.pending().exists())
        self.down_for_good()
        r = self.agentj(*SKIP, patch=NO_MARKER)
        self.assertEqual((r.returncode, self.pending().exists()), (0, False), r.stderr)
        other = self.another_server()
        self.login(self.st, other.code("new-account"), "Moved")

    def test_an_unbind_on_the_account_page_is_not_given_up_while_remotes_are_left(self):
        """The cloud did answer: the remotes go, and until they are gone neither the flag nor a login gets past it."""
        self.start(self.st)
        for fault in ('OSError(28, "no space")', "KeyboardInterrupt()"):
            self.cp.remove(self.st.config()["channel"])
            broken = f"from agentj import state\ndef no(*a, **k): raise {fault}\nstate.State.remove_device = no"
            self.cp.down |= {REVOKE, "/v1/host/sync"}                      # serve does not find out first
            for _ in range(2):
                r = self.agentj(*SKIP, patch=broken)
                self.assertEqual((r.returncode, self.pending().exists(), len(self.remotes())), (1, True, 1), r.stdout)
                self.assertNotIn("没有收到通知", r.stdout)
                self.assertIn("遥控器没有清理完", r.stdout)
                self.assertIn("not all removed yet", r.stdout)
        self.cp.down |= {LEAVE}                                            # and now the cloud does not answer: it did already
        self.assertNotIn("没有收到通知", self.ok(*SKIP))
        self.assertEqual((self.pending().exists(), self.remotes()), (False, {}))

    def test_a_damaged_list_of_remotes_does_not_hold_an_unlink_the_account_page_was_first_with(self):
        self.start(self.st)
        for damage in (b"{", b"\xff", b"[]"):
            with self.subTest(damage):
                self.killed() if cloud.read_cloud(self.st) else None
                self.cp.remove(self.st.config()["channel"])
                self.st.write_private(cloud.leave_path(self.st), json.dumps(
                    {"api": self.cp.url, "host_id": "h" * 22, "slug": "old-account"}).encode())
                self.st.write_private(self.st.devices_path, damage)
                r = self.agentj("unlink")
                self.assertEqual((r.returncode, "Traceback" in r.stderr), (0, False), r.stdout + r.stderr[-600:])
                self.assertEqual((self.pending().exists(), self.remotes()), (False, {}))
                kept = [p for p in self.st.root.glob("devices.json.damaged-*")]
                self.assertEqual([p.read_bytes() for p in kept], [damage])
                kept[0].unlink()
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)                                              # waits for the relay link: a phone can pair again
        self.assertEqual(self.remotes(), {})

    def test_a_list_of_remotes_that_is_gone_is_written_anew(self):
        """Power lost after the damaged list was moved aside and before the empty one was there."""
        self.start(self.st)
        self.killed()
        self.st.devices_path.unlink()
        out = self.ok("unlink")
        self.assertNotIn("损坏", out)
        self.assertEqual((self.pending().exists(), self.st.devices_path.read_bytes()), (False, b"{}"))
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)                                              # waits for the relay link
        self.assertEqual(self.remotes(), {})

    def test_a_damaged_list_of_remotes_does_not_keep_a_new_revocation_out(self):
        x, key = self.with_passkey("X")
        self.start(self.st)
        host = self.killed()
        self.cp.revoked[host], self.cp.epochs[host] = [credential_revoke.target(key)], 1
        self.st.write_private(self.st.devices_path, b"{")
        self.assertIn("已经把这台Agent J 主机移出账号", self.ok("unlink"))
        journal = json.loads((self.st.root / "credential_revocations.json").read_text())
        self.assertIn(credential_revoke.target(key), journal["fingerprints"])
        self.assertEqual((self.pending().exists(), self.cp.bound), (False, {}))

    def test_a_service_of_another_version_is_named_as_the_reason(self):
        self.approve("stale")
        self.start(self.st)
        r = self.agentj("unlink")
        self.assertEqual(r.returncode, 1)
        self.assertIn("agentj service restart", r.stderr)
        self.assertIn("another version", r.stderr)
        self.assertIsNotNone(cloud.read_cloud(self.st))

    # ------------------------------------------------------------ the review's interruption table: 7 points, 2 ways to go on
    def interrupted(self, at, how):
        x, xk = self.with_passkey("X")
        y, yk = self.with_passkey("Y")
        self.start(self.st)
        host, _ = self.revoke(xk)                                          # not heard of yet
        if at == "the request is lost":
            self.cp.down.add(LEAVE)
            self.agentj("unlink")
            self.cp.down.clear()
        elif at == "the answer is lost":
            self.cp.on_leave = lambda: time.sleep(3)
            self.agentj("unlink", patch="from agentj import cloud\nreal = cloud.post_json\ncloud.post_json = lambda u, p, *a, **k: "
                        "real(u, p, *a, **{**k, **({'timeout': 1} if u.endswith('seat-leave') else {})})\n"
                        "leave = cloud.seat_leave\ncloud.seat_leave = lambda *a, **k: leave(*a, **{**k, 'post': cloud.post_json})")
            self.cp.on_leave = None
        else:
            self.assertEqual(self.agentj("unlink", patch=KILL.format(at=at)).returncode, -signal.SIGKILL)
        linked, bound = cloud.read_cloud(self.st) is not None, bool(self.cp.bound)
        self.assertEqual((linked, self.pending().exists(), bound), {
            "after the sync": (True, False, True), "after the marker": (True, True, True), "after the record is gone": (False, True, True),
            "after the answer": (False, True, False), "before the marker goes": (False, True, False),
            "the request is lost": (False, True, True), "the answer is lost": (False, True, False)}[at])
        if bound:                                                          # the account page still shows the seat: Y goes there
            self.cp.revoked[host].append(credential_revoke.target(yk))
            self.cp.epochs[host] += 1
        self.stop_all()                                                    # serve is killed as well
        if linked:
            self.start(self.st)
        if linked or how == "unlink":
            self.ok("unlink")
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)
        self.assertFalse(self.pending().exists())
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        self.assertNotEqual(self.reconnect(self.st, x), "connected")
        if bound:
            self.assertNotEqual(self.reconnect(self.st, y), "connected")

    # ------------------------------------------------------------ hosts and Dashboards of before and after
    def test_a_dashboard_that_does_not_know_host_keeps_the_marker_until_it_is_updated(self):
        self.start(self.st)
        devices = self.remotes()
        with bench.mock.patch.dict(fakecp.OPTIONAL, {"seat_leave": set()}):
            self.assertIn("没能通知账号后台", self.ok("unlink"))
            self.assertEqual(self.try_login(self.cp.code("new-account")).returncode, 1)
            self.assertEqual((self.pending().exists(), self.remotes()), (True, devices))
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.assertEqual((self.pending().exists(), self.remotes()), (False, devices))


for _at in ("after the sync", "after the marker", "after the record is gone", "after the answer", "before the marker goes",
            "the request is lost", "the answer is lost"):
    for _how in ("unlink", "login"):
        setattr(WaysOut, f"test_interrupted_{_at.replace(' ', '_')}_then_{_how}",
                lambda self, at=_at, how=_how: self.interrupted(at, how))
del _at, _how

if __name__ == "__main__":
    unittest.main()
