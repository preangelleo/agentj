"""0.31.19 M3 code:sudo-uv-0319 (audit 026#1 P0 + Fable N4/N6; Jarvis ruling: UV and cwd are the fix, the list is depth).

The root admin helper (agentj sudo-helper) used to run any signed argv after a bare 「同意」 tap; its "interpreter needs the
password" check looked at basename(argv[0]) only, so env / timeout / nice / xargs / find -exec / busybox / awk system() /
./x.sh and absolute /usr/bin/find -exec, tar --checkpoint-action, git -c core.pager, systemctl edit, vim -c, rsync -e,
make all ran as root without a password. Now:

- UV: the helper itself (root, the shipped bytes run under -I -S here) verifies the phone's passkey assertion (user
  verified) over THIS card (id, nonce, shown digest) against the passkey in its root-owned allowlist; serve forwards it.
- cwd: the working folder is the last line of the signed, shown `effect`; the helper refuses another folder and runs there.
- depth: argv[0] must resolve (absolute, or a bare name on the helper's fixed root PATH) to a root-owned file whose
  folders only root can change; the shared wrapper list (one source: elevate_helper.HELPER_SOURCE) means the sudo password.
- N6: the request id is exactly 32 lowercase hex.

Fake HOME (_hermetic + the runner), stand-in sudo and stand-in programs; nothing here runs as root.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from _testtmp import TEST_TMP  # noqa: E402
from agentj import elevate, elevate_helper as eh, passkey, wire  # noqa: E402
from test_f17 import PW, fake_sudo, fake_sudo_n, sandbox_helper  # noqa: E402
from test_l1 import Phone, _owner_host, _ready, _state  # noqa: E402
from test_p57_passkey import Authenticator, pk_record  # noqa: E402

CWD = eh.RULES["CWD"]
# 026#1 (audit) and Fable N4: every wrapper / exec-capable form named there
AUDIT = [["env", "bash", "-c", "true"], ["timeout", "9", "sh", "-c", "true"], ["nice", "sh", "-c", "true"],
         ["xargs", "sh", "-c", "true"], ["find", "/etc/hostname", "-exec", "sh", "-c", "true", ";"],
         ["busybox", "sh", "-c", "true"], ["awk", 'BEGIN{system("true")}']]
N4 = [["/usr/bin/find", "/etc/hostname", "-exec", "/bin/sh", "-c", "true", ";"],
      ["/usr/bin/tar", "--checkpoint=1", "--checkpoint-action=exec=sh -c true", "-cf", "/dev/null", "/etc/hostname"],
      ["/usr/bin/git", "-c", "core.pager=sh -c true", "log"], ["/usr/bin/systemctl", "edit", "x.service"],
      ["/usr/bin/vim", "-c", "!true"], ["/usr/bin/rsync", "-e", "sh -c true", "/etc/hostname", "h:/tmp/"],
      ["/usr/bin/make", "-f", "/dev/null"], ["/usr/bin/awk", 'BEGIN{system("true")}']]
# the rest of the brief's wrapper chain (+ getopt abbreviations, clustered short options)
MORE = [["ionice", "-c3", "sh"], ["nohup", "sh"], ["stdbuf", "-o0", "sh"], ["setsid", "sh"], ["chrt", "0", "sh"],
        ["taskset", "1", "sh"], ["flock", "/tmp/l", "sh"], ["find", ".", "-execdir", "sh", ";"], ["find", ".", "-ok", "sh", ";"],
        ["sudo", "sh"], ["doas", "sh"], ["su", "-c", "true"], ["/usr/bin/tar", "--to-command=sh", "-xf", "/dev/null"],
        ["tar", "--use-compress-program=sh", "-cf", "/dev/null", "/etc/hostname"],
        ["tar", "--checkpoint-a=exec=sh", "-cf", "/dev/null", "x"], ["tar", "xIf", "sh", "/dev/null"],
        ["git", "--exec-path=/tmp", "status"], ["nvim", "-c", "!true"], ["vi", "-c", "!true"], ["gawk", "BEGIN{}"],
        ["perl", "-e", "1"], ["python3", "-c", "1"], ["/usr/bin/env", "true"], ["rsync", "-avze", "sh", "a", "b:"],
        ["rsync", "--rsh=sh", "a", "b:"], ["rsync", "--rs=sh", "a", "b:"], ["apt-get", "-o", "APT::Update::Pre-Invoke::=sh", "update"],
        ["systemctl", "link", "/home/u/x.service"]]
WRAPPERS = AUDIT + N4 + MORE


def tmpdir(case) -> str:
    d = tempfile.TemporaryDirectory(prefix="t0319uv-", dir=TEST_TMP)
    case.addCleanup(d.cleanup)
    return os.path.realpath(d.name)


def enroll(st, ph, alg=passkey.ALG_ES256):
    ph.auth = Authenticator(alg)
    assert st.set_passkey(ph.pub, pk_record(ph.auth))
    return ph


def fa_of(ph, rid, n, digest, *, flags=0x05, auth=None) -> dict:
    a = (auth or ph.auth).assert_(passkey.elevate_challenge(ph.channel, ph.did, rid, "sudo", n, digest), b"0", nonce=b"0",
                                  flags=flags)
    return {k: a[k] for k in ("id", "cd", "ad", "sig")}


def helper_req(ph, argv, cwd, *, rid=None, why="0319 helper test", effect=None, fa=True, flags=0x05, fa_rid=None,
               fa_auth=None, sk=None) -> dict:
    """What serve hands the helper for a phone's approve-only answer (signature + passkey assertion)."""
    effect = CWD + cwd if effect is None else effect
    dg = elevate.shown_digest("sudo", elevate.shown_fields({"kind": "sudo", "cmd": shlex.join(argv), "why": why,
                                                           "effect": effect}))
    rid, n, ts = rid or os.urandom(16).hex(), os.urandom(16).hex(), int(time.time() * 1000)
    sig = (sk or ph.sk).sign(elevate.signed_message(ph.channel, ph.did, rid, "sudo", "allow", n, ts, dg, None))
    req = {"channel": ph.channel, "device": ph.did, "id": rid, "n": n, "ts": ts, "sig": wire.b64u(sig), "argv": argv,
           "why": why, "effect": effect, "cwd": cwd}
    if fa:
        req["fa"] = fa_of(ph, fa_rid or rid, n, dg, flags=flags, auth=fa_auth)
    return req


class _HelperCase(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tmpdir(self))
        self.cwd = tmpdir(self)
        self.st = _state(str(self.d / "state"))
        self.ph = enroll(self.st, Phone(self.st))

    def helper(self, src_patch=None):
        cmd = sandbox_helper(self.d, eh.keys_doc(self.st))
        if src_patch:
            h = pathlib.Path(cmd[-1])
            h.write_text(src_patch(h.read_text()))
        return cmd

    def run_helper(self, cmd, req):
        return subprocess.run(cmd, input=json.dumps(req).encode(), capture_output=True, timeout=60)

    def refused(self, cmd, req, *why):
        r = self.run_helper(cmd, req)
        self.assertEqual(r.returncode, 126, (req["argv"], r.stdout, r.stderr))
        self.assertTrue(any(f"refused ({w})".encode() in r.stderr for w in why), (req["argv"], r.stderr))
        self.assertEqual(r.stdout, b"")
        return r


class WrapperList(unittest.TestCase):
    """One list: serve's interpreter_command / helper_runnable decide with the helper's own functions."""

    def test_every_wrapper_needs_the_password_in_serve_and_helper(self):
        need = eh.RULES["password_needed"]
        for argv in WRAPPERS:
            with self.subTest(argv=argv):
                self.assertTrue(need(argv, ()), "the helper's list (by name, whatever PATH holds)")
                self.assertTrue(elevate.interpreter_command(argv))
                self.assertFalse(elevate.helper_runnable(argv))
                card = elevate.norm_sudo({"argv": argv, "why": "0319 wrapper classification", "cwd": "/"})
                self.assertTrue(card["interpreter"], "the phone gets the password field, never approve-only")

    def test_single_source(self):
        self.assertFalse(hasattr(elevate, "_INTERP"), "serve keeps no second list")
        self.assertIn("def password_needed(argv, reals=()):", eh.HELPER_SOURCE)
        self.assertIs(eh.RULES["password_needed"].__globals__, eh.RULES, "compiled from the installed helper bytes")

    def test_direct_commands_are_not_wrappers(self):
        for argv in (["/usr/bin/systemctl", "restart", "x.service"], ["systemctl", "status", "x"],
                     ["/usr/bin/apt-get", "install", "-y", "y"], ["apt-get", "update"], ["/usr/bin/tar", "-czf", "/tmp/a.tgz", "/etc"],
                     ["rsync", "-avz", "/etc/", "/srv/backup/"], ["/usr/bin/cp", "a", "b"], ["find", "/etc", "-name", "x"]):
            with self.subTest(argv=argv):
                self.assertFalse(elevate.interpreter_command(argv))

    @unittest.skipUnless(os.path.isfile("/usr/bin/systemctl") and eh.RULES["root_safe"]("/usr/bin/systemctl"),
                         "needs a root-owned /usr/bin/systemctl")
    def test_root_owned_absolute_program_is_helper_runnable(self):
        self.assertTrue(elevate.helper_runnable(["/usr/bin/systemctl", "restart", "x.service"]))
        self.assertTrue(elevate.helper_runnable(["systemctl", "restart", "x.service"]), "bare name on the fixed root PATH")


class HelperRefuses(_HelperCase):
    """The shipped helper bytes, given a VALID signature and a VALID user-verified passkey assertion, still refuse."""

    def test_audit_and_n4_wrappers_refused_even_with_signature_and_uv(self):
        cmd = self.helper()
        for argv in AUDIT + N4 + MORE:
            with self.subTest(argv=argv):
                self.refused(cmd, helper_req(self.ph, argv, self.cwd), "password_required")

    def test_relative_user_writable_and_unknown_argv0_refused(self):
        cmd = self.helper()
        mine = pathlib.Path(self.cwd) / "x.sh"
        mine.write_text("#!/bin/sh\necho ran >&2\n")
        mine.chmod(0o755)
        link = pathlib.Path(self.cwd) / "true-link"
        link.symlink_to("/usr/bin/true")
        for argv in (["./x.sh"], ["sub/x.sh"], [str(mine)], [str(link)], ["/nonexistent/prog"], ["no-such-prog-0319"]):
            with self.subTest(argv=argv):
                self.refused(cmd, helper_req(self.ph, argv, self.cwd), "argv0")
                self.assertFalse(elevate.helper_runnable(argv))

    def test_no_or_bad_user_verification_refused(self):
        cmd = self.helper()
        argv = ["/usr/bin/true"]
        other = Authenticator()
        for label, req in (("no assertion", helper_req(self.ph, argv, self.cwd, fa=False)),
                           ("UP without UV", helper_req(self.ph, argv, self.cwd, flags=0x01)),
                           ("assertion for another card", helper_req(self.ph, argv, self.cwd, fa_rid=os.urandom(16).hex())),
                           ("another authenticator", helper_req(self.ph, argv, self.cwd, fa_auth=other))):
            with self.subTest(label):
                self.refused(cmd, req, "uv")
        req = helper_req(self.ph, argv, self.cwd)
        req["fa"]["ad"] = wire.b64u(b"\0" * 32 + wire.unb64u(req["fa"]["ad"])[32:])
        self.refused(cmd, req, "uv")                                             # rp hash of another site
        st2 = _state(str(self.d / "state2"))
        nopk = Phone(st2)
        self.assertNotIn(nopk.did, eh.keys_doc(st2)["uv"])
        cmd2 = sandbox_helper(self.d, eh.keys_doc(st2))
        req = helper_req(nopk, argv, self.cwd, fa_auth=other)
        self.refused(cmd2, req, "uv")                                            # a phone without a passkey: never the helper
        self.assertFalse((self.d / "hstate" / "log").exists(), "nothing logged as run")

    def test_cwd_is_signed_and_enforced(self):
        cmd = self.helper()
        other = tmpdir(self)
        good = helper_req(self.ph, ["/usr/bin/pwd"], self.cwd)
        self.refused(cmd, dict(good, cwd=other), "cwd")                         # same argv, another folder: old signature fails
        moved = dict(good, cwd=other, effect=CWD + other)
        self.refused(cmd, moved, "signature")                                   # rewrite the shown line: signature no longer fits
        self.refused(cmd, helper_req(self.ph, ["/usr/bin/pwd"], self.cwd, effect="x"), "cwd")
        self.refused(cmd, helper_req(self.ph, ["/usr/bin/pwd"], self.cwd, effect=CWD + "/\n" + CWD + self.cwd), "cwd")
        link = pathlib.Path(other) / "l"
        link.symlink_to(self.cwd)
        self.refused(cmd, helper_req(self.ph, ["/usr/bin/pwd"], str(link)), "cwd")
        r = self.run_helper(cmd, good)
        self.assertEqual((r.returncode, r.stdout.decode().strip()), (0, self.cwd), r.stderr)

    def test_cwd_swapped_after_the_check_is_refused(self):
        """Security review M2: the folder is swapped for a symlink / another folder between the check and the run."""
        other = tmpdir(self)
        for swap in (f"os.rename(cwd, cwd + '.x'); os.symlink({other!r}, cwd)", "os.rename(cwd, cwd + '.x'); os.mkdir(cwd)"):
            with self.subTest(swap=swap):
                cwd = os.path.join(tmpdir(self), "proj")
                os.mkdir(cwd)
                cmd = self.helper(lambda src: src.replace("        cst = os.stat(cwd)\n", f"        cst = os.stat(cwd); {swap}\n", 1))
                self.refused(cmd, helper_req(self.ph, ["/usr/bin/pwd"], cwd), "cwd")

    def test_n6_request_id_is_32_lowercase_hex(self):
        cmd = self.helper()
        for rid in ("A" * 32, "a" * 31, "a" * 33, "0" * 31 + "\n", "0" * 16 + "\nforged: line" + "0" * 4, "../" + "0" * 29):
            with self.subTest(rid=rid):
                self.refused(cmd, helper_req(self.ph, ["/usr/bin/true"], self.cwd, rid=rid, fa=False), "id")
        self.assertFalse((self.d / "hstate" / "log").exists())


class HelperRuns(_HelperCase):
    """Positive: a properly approved (signature + UV) root-owned direct command runs, in the signed folder, for every alg."""

    def test_signed_uv_command_runs_in_signed_cwd_es256_and_eddsa(self):
        for alg in (passkey.ALG_ES256, passkey.ALG_EDDSA):
            with self.subTest(alg=alg):
                ph = enroll(self.st, Phone(self.st), alg)
                cmd = self.helper()
                r = self.run_helper(cmd, helper_req(ph, ["/usr/bin/pwd"], self.cwd))
                self.assertEqual((r.returncode, r.stdout.decode().strip()), (0, self.cwd), r.stderr)
                r = self.run_helper(cmd, helper_req(ph, ["printf", "bare-name-ok"], self.cwd))
                self.assertEqual((r.returncode, r.stdout), (0, b"bare-name-ok"), r.stderr)

    def test_rs256_passkey_phone_is_refused_by_the_helper(self):
        ph = enroll(self.st, Phone(self.st), passkey.ALG_RS256)
        self.refused(self.helper(), helper_req(ph, ["/usr/bin/true"], self.cwd), "uv")

    def test_systemctl_restart_and_apt_get_install_run_through_stand_ins(self):
        """The real decision code; only the fixed root PATH points at stand-ins (a test cannot own files as root)."""
        bin_ = pathlib.Path(tmpdir(self))
        rec = bin_ / "record.jsonl"
        for name in ("systemctl", "apt-get"):
            p = bin_ / name
            p.write_text(f"#!{sys.executable}\nimport json, os, sys\nopen({str(rec)!r}, 'a').write(json.dumps("
                         "[os.path.basename(sys.argv[0])] + sys.argv[1:] + [os.getcwd()]) + '\\n')\n")
            p.chmod(0o755)
        def stand_ins(src):
            src = src.replace(f'SAFE_PATH = "{eh.RULES["SAFE_PATH"]}"', f"SAFE_PATH = {str(bin_)!r}")
            return src.replace("def root_safe(p):\n", f"def root_safe(p):\n    return p.startswith({str(bin_)!r})\n"
                                                       "def _root_safe_unused(p):\n", 1)
        cmd = self.helper(stand_ins)
        for argv in (["systemctl", "restart", "x.service"], ["apt-get", "install", "-y", "y"]):
            with self.subTest(argv=argv):
                r = self.run_helper(cmd, helper_req(self.ph, argv, self.cwd))
                self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([json.loads(x) for x in rec.read_text().splitlines()],
                         [["systemctl", "restart", "x.service", self.cwd], ["apt-get", "install", "-y", "y", self.cwd]])
        self.refused(cmd, helper_req(self.ph, ["systemctl", "restart", "x.service"], self.cwd, fa=False), "uv")
        self.refused(cmd, helper_req(self.ph, ["systemctl", "edit", "x.service"], self.cwd), "password_required")


class Card(unittest.TestCase):
    """serve side: the folder is on the card (inside the signed effect line); same argv + other folder = other digest."""

    def test_cwd_line_shown_and_signed(self):
        a, b = tmpdir(self), tmpdir(self)
        ca = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "0319 cwd on the card", "effect": "nothing", "cwd": a})
        cb = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "0319 cwd on the card", "effect": "nothing", "cwd": b})
        self.assertEqual(ca["effect"], "nothing\n" + CWD + a)
        self.assertIn(a, "\n".join(elevate.shown_fields(ca)))
        self.assertNotEqual(elevate.shown_digest("sudo", elevate.shown_fields(ca)),
                            elevate.shown_digest("sudo", elevate.shown_fields(cb)))
        self.assertEqual(elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "0319 cwd on the card"})["effect"], CWD + "/")
        link = pathlib.Path(b) / "l"
        link.symlink_to(a)
        self.assertEqual(elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "0319 cwd on the card", "cwd": str(link)})["cwd"], a)

    def test_line_cannot_be_forged_and_fits_the_phone(self):
        for k in ("why", "effect"):
            with self.subTest(k), self.assertRaises(elevate.Refused):
                elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "0319 cwd on the card", k: "x " + CWD + "/safe"})
        c = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "0319 cwd on the card", "effect": "e" * 300, "cwd": "/"})
        self.assertLessEqual(len(c["effect"].encode("utf-16-le")) // 2, 300, "phone elevate.js drops an effect > 300")
        self.assertTrue(c["effect"].endswith("\n" + CWD + "/"))


class Serve(unittest.TestCase):
    """End to end over a real serve Host: approve-only reaches the helper only with UV; serve forwards the assertion."""

    def setUp(self):
        self.d = pathlib.Path(tmpdir(self))
        self.cwd = tmpdir(self)
        self.st = _state(str(self.d / "state"))
        self.sent = []

    def host(self, ph):
        host = _owner_host(self.st, self.sent)
        host.elevate.sudo = str(fake_sudo_n(self.d))
        host.elevate.helper_cmd = sandbox_helper(self.d, eh.keys_doc(self.st))
        host.elevate.helper_status = lambda: {"installed": True, "channel": self.st.config()["channel"], "devices": [ph.did]}
        return host, _ready(host, ph)

    def drive(self, host, s, argv, make_answer):
        async def go():
            await host.elevate.start()
            try:
                card = elevate.norm_sudo({"argv": argv, "why": "0319 serve helper path", "cwd": self.cwd, "timeout": 30})
                with mock.patch.dict(elevate.TTL, {"sudo": 3}):
                    t = asyncio.create_task(host.elevate.request(card))
                    for _ in range(500):
                        cards = [o for _, o in self.sent if o.get("t") == "elev"]
                        if cards:
                            break
                        await asyncio.sleep(0.01)
                    c = cards[0]
                    await host._app(s, make_answer(c))
                    return c, await asyncio.wait_for(t, 20)
            finally:
                await host.elevate.stop()
        return asyncio.run(go())

    def approve_only(self, ph, c, with_fa=True):
        ts = int(time.time() * 1000)
        dg = elevate.shown_digest("sudo", elevate.shown_fields(c))
        sig = ph.sk.sign(elevate.signed_message(ph.channel, ph.did, c["id"], "sudo", "allow", c["n"], ts, dg, None))
        m = {"t": "elev_answer", "id": c["id"], "ok": True, "n": c["n"], "ts": ts, "sig": wire.b64u(sig)}
        if with_fa:
            m["fa"] = fa_of(ph, c["id"], c["n"], dg)
        return m

    def test_approve_with_uv_runs_in_the_shown_folder(self):
        ph = enroll(self.st, Phone(self.st))
        host, s = self.host(ph)
        c, res = self.drive(host, s, ["/usr/bin/pwd"], lambda c: self.approve_only(ph, c))
        self.assertEqual((c["helper"], c["helper_uv"], c["effect"]), ([ph.did], 1, CWD + self.cwd))
        self.assertEqual((res["result"], res["code"], res["stdout"].strip()), ("done", 0, self.cwd), res)

    def test_approve_without_uv_never_reaches_the_helper(self):
        ph = enroll(self.st, Phone(self.st))
        host, s = self.host(ph)
        c, res = self.drive(host, s, ["/usr/bin/true"], lambda c: self.approve_only(ph, c, with_fa=False))
        self.assertNotEqual(res["result"], "done", res)
        self.assertFalse((self.d / "sudo-n-record.jsonl").exists(), "sudo -n <helper> never ran")

    def test_wrapper_card_offers_no_helper_and_refuses_approve_only(self):
        ph = enroll(self.st, Phone(self.st))
        host, s = self.host(ph)
        c, res = self.drive(host, s, ["/usr/bin/env", "true"], lambda c: self.approve_only(ph, c))
        self.assertEqual((c["helper"] if "helper" in c else [], c["interpreter"], c["helper_uv"]), ([], True, 0))
        self.assertNotEqual(res["result"], "done", res)
        self.assertFalse((self.d / "sudo-n-record.jsonl").exists())

    def test_phone_without_passkey_is_not_a_helper_device(self):
        ph = Phone(self.st)
        host, s = self.host(ph)
        self.assertEqual(host.elevate.helper_devices(), [])

    def test_owner_password_path_unchanged(self):
        """The password card (P573: password + one tap, no Face ID on top) still runs a wrapper — the owner's own path."""
        ph = Phone(self.st)
        host = _owner_host(self.st, self.sent)
        host.elevate.sudo = str(fake_sudo(self.d, PW))
        s = _ready(host, ph)
        from test_f17 import answer
        c, res = self.drive(host, s, ["/usr/bin/env", "printf", "pw-ok"], lambda c: answer(ph, c, True, PW))
        self.assertEqual((res["result"], res["code"], res["stdout"]), ("done", 0, "pw-ok"), res)
        rec = json.loads((self.d / "sudo-record.jsonl").read_text().splitlines()[0])
        self.assertEqual(rec["argv"][-3:], ["/usr/bin/env", "printf", "pw-ok"])


class Install(unittest.TestCase):
    def test_keys_doc_carries_each_phone_passkey_and_status_lists_only_those(self):
        st = _state(tmpdir(self))
        a, b = enroll(st, Phone(st), passkey.ALG_EDDSA), Phone(st)
        rsa = enroll(st, Phone(st), passkey.ALG_RS256)          # RS256 passkeys stay on the password card (no stdlib RSA here)
        doc = eh.keys_doc(st)
        self.assertEqual((doc["version"], set(doc["devices"]), set(doc["uv"])), (2, {a.did, b.did, rsa.did}, {a.did}))
        self.assertEqual((doc["uv"][a.did]["alg"], doc["uv"][a.did]["rp"]), (passkey.ALG_EDDSA, "m.agentj.app"))
        src = eh.files(st, "someone")["agentj-elevate"].decode()
        self.assertTrue(src.startswith("#!/usr/bin/python3 -I -S"))
        self.assertNotIn("agentj", "".join(x for x in src.splitlines() if x.startswith(("import", "from"))))


if __name__ == "__main__":
    unittest.main()
