"""vr-cloud-install-linked-host-1222: a linked host whose owner brings a second seat code (install.md "First check").

Two real ends on loopback: `agentj` CLI + `agentj serve` processes, the test relay, a control plane that verifies every
signature, and a remote that reconnects with its own Noise key (IK). Way A adds instance 2 and must leave instance 1's
state byte for byte as it was; way B unlinks, binds another account's seat, and shows what happens to a paired remote.

Stand-ins, on purpose: the control plane's snapshot trust root (a test key), the owner's passkey answer to `agentj unlink`
(the real one is tests/test_cloud_flow.py `unlink_with_fresh_uv`), and `systemctl` (starts / stops the same serve)."""
import _hermetic  # noqa: F401,I001
import hashlib
import json
import os
import pathlib
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
HOST = HERE.parent
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(HERE))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import fakecp  # noqa: E402
from agentj import cloud, credential_revoke, gate, instance, names, wire  # noqa: E402
from agentj.noise import IK, Handshake, Keypair  # noqa: E402
from agentj.state import State  # noqa: E402
from fakerelay import FakeRelay, PyDevice  # noqa: E402

WAIT = 90          # upper bound of every wait below; each one ends as soon as its condition holds
REVOKE = "/v1/host/credential-revoke"
PASSPHRASE = "linked-host-test-pass"

# `agentj serve` with the two stand-ins; argv: instance, relay, control-plane key, the owner's answer to the unlink
SERVE = """
import json, sys
from agentj import cli, instance, list_approval, notices, wire
from agentj.state import State
n, relay, pin, approve = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
st = State(instance.state_root(n))
cfg = st.config()
if cfg["relay"] != relay:                       # instance 2 was created with the public relay: never reach it from a test
    st.write_private(st.config_path, json.dumps({**cfg, "relay": relay}).encode())
notices.official_keys = lambda: [wire.unb64u(pin)]
async def owner(host, req):
    return {"ok": approve == "yes" and req.get("command") == "agentj unlink"}
list_approval.security = owner
sys.argv = ["agentj", "--instance", str(n), "serve", "--events", "quiet", "--no-stdin"]
cli.main()
"""

# a `systemctl --user` stand-in: agentj[-N].service = the script above; everything else is accepted and does nothing
SYSTEMCTL = """#!{python}
import os, pathlib, re, signal, subprocess, sys, time
run = pathlib.Path({run!r})
args = [x for x in sys.argv[1:] if x != "--user"]
verb = args[0] if args else ""
unit = next((x for x in args[1:] if re.fullmatch(r"agentj(-\\d+)?\\.service", x)), None)
pidf = run / ((unit or "none") + ".pid")
def pid():
    try:
        p = int(pidf.read_text()); os.kill(p, 0)
        return 0 if pathlib.Path(f"/proc/{{p}}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z" else p
    except (OSError, ValueError):
        return 0
if unit and verb == "show":
    print(pid())
elif unit and verb == "is-active":
    print("active" if pid() else "inactive"); sys.exit(0 if pid() else 3)
elif verb == "is-enabled":
    print("enabled")
elif unit and verb in ("start", "restart", "stop"):
    p = pid()
    if p and verb != "start":
        os.kill(p, signal.SIGTERM)
        end = time.monotonic() + {wait}
        while pid() and time.monotonic() < end:
            time.sleep(.05)
    if verb != "stop" and not pid():
        n = (re.search(r"-(\\d+)\\.", unit) or [0, "1"])[1]
        env = {{k: v for k, v in os.environ.items() if k not in ("AGENTJ_STATE_DIR", "AGENTJ_SERVICE_NAME", "AGENTJ_INSTANCE")}}
        child = subprocess.Popen([{python!r}, str(run / "serve.py"), n, *(run / "serve.args").read_text().split()], env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=(run / f"serve{{n}}.err").open("ab"),
                                 start_new_session=True)
        pidf.write_text(str(child.pid))
"""


class Accounts(fakecp.FakeCP):
    """The control plane with one account per setup code: every bind gets its own host id, as the Dashboard does, and the
    relay-side safety poll (`credential-revoke`) gets a snapshot signed for the current binding."""

    def __init__(self):
        super().__init__()
        self.sk = Ed25519PrivateKey.generate()
        raw = self.sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.pin = wire.b64u(raw)
        self.account: dict[str, str] = {}       # setup code → account
        self.bound: dict[str, dict] = {}        # channel → {"host_id", "slug"}
        self.epochs: dict[str, int] = {}        # host id → credential epoch (a new binding starts at 0)

    def code(self, account: str) -> str:
        c = "ajt_" + secrets.token_urlsafe(32)
        self.seat_tokens.add(c)
        self.account[c] = account
        return c

    def remove(self, channel: str) -> None:
        """The account page's "Unbind and keep the empty seat"."""
        with self.lock:
            self.seat_channel_bound.discard(channel)
            self.seat_bound_token.pop(channel, None)
            self.bound.pop(channel, None)

    def handle(self, path, inner):
        ch = inner["channel"]
        if path in (REVOKE, "/v1/host/sync", "/v1/host/report"):
            with self.lock:
                b = self.bound.get(ch)
            if not b:
                return 403, {"error": "not_bound"}
            if path == REVOKE:
                now = int(time.time() * 1000)
                q = {"v": 1, "host": b["host_id"], "seat": b["host_id"], "account": b["slug"], "channel": ch, "seq": inner["seq"],
                     "nonce": wire.b64u(os.urandom(16)), "created_at": now, "expires_at": now + 300000,
                     "epoch": self.epochs.get(b["host_id"], 0), "fingerprints": [], "queries": []}
                body = wire.b64u(json.dumps(q).encode())
                sig = self.sk.sign((credential_revoke.CONTEXT + "\n" + body).encode())
                return 200, {"snapshot": {"body": body, "sig": wire.b64u(sig)}}
        code, obj = super().handle(path, inner)
        if path == "/v1/host/seat-bind" and code == 200:
            slug = self.account[inner["token"]]
            with self.lock:
                self.bound[ch] = {"host_id": wire.b64u(os.urandom(16)), "slug": slug}
            obj = {**obj, "host_id": self.bound[ch]["host_id"], "tenant": {"slug": slug, "name": slug}}
        if path == "/v1/host/seat-leave" and code == 200:
            self.remove(ch)
        return code, obj


def tree(root) -> dict:
    """Every file under root: mode + sha256 (sockets by mode only)."""
    out = {}
    for p in sorted(pathlib.Path(root).rglob("*")):
        s = p.lstat()
        out[str(p.relative_to(root))] = (oct(s.st_mode), hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "")
    return out


class LinkedHost(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-1222-", dir="/tmp", ignore_cleanup_errors=True)   # short: unix socket paths
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.run = self.home / "run"
        (self.home / "bin").mkdir()
        self.run.mkdir()
        shim = self.home / "bin" / "systemctl"
        shim.write_text(SYSTEMCTL.format(python=sys.executable, run=str(self.run), wait=WAIT))
        shim.chmod(0o755)
        (self.run / "serve.py").write_text(SERVE)
        (self.home / "bin" / "loginctl").write_text("#!/bin/sh\nexit 1\n")
        (self.home / "bin" / "loginctl").chmod(0o755)
        routes = mock.patch.dict(fakecp.CONTEXTS, {REVOKE: credential_revoke.POLL_CONTEXT})
        keys = mock.patch.dict(fakecp.KEYS, {"credential_revoke": {"v", "t", "channel", "ts", "seq", "epoch", "results", "rotation"}})
        paths = mock.patch.dict(fakecp.PATH_OF, {"credential_revoke": REVOKE})
        for p in (routes, keys, paths):
            p.start()
            self.addCleanup(p.stop)
        self.cp = Accounts().__enter__()
        self.addCleanup(self.cp.__exit__)
        self.relay = FakeRelay().__enter__()
        self.addCleanup(self.relay.__exit__)
        self.addCleanup(self.stop_all)
        drop = ("AGENTJ_STATE_DIR", "AGENTJ_SERVICE_NAME", "AGENTJ_INSTANCE", "AGENTJ_SEATS_ROOT", "XDG_CONFIG_HOME", "XDG_DATA_HOME")
        env = {k: v for k, v in os.environ.items() if k not in drop and not k.lower().endswith("_proxy")}
        env.update(HOME=str(self.home), PATH=f"{self.home / 'bin'}{os.pathsep}{os.environ['PATH']}", PYTHONPATH=str(HOST),
                   AGENTJ_API_URL=self.cp.url, AGENTJ_TEST_SYNC_EVERY="1",
                   https_proxy="http://127.0.0.1:9", no_proxy="127.0.0.1,localhost")    # nothing leaves this computer
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.approve("yes")
        self.st = State(instance.state_root(1))
        self.st.init(relay=self.relay.url, web="https://m.agentj.app")
        work = self.home / "work"
        work.mkdir()
        self.st.write_private(self.st.config_path, json.dumps(
            {**self.st.config(), "agent": {"kind": "codex", "dir": str(work), "model": None, "fence": True}}).encode())
        self.phone = Keypair.generate()
        self.st.pair_device(self.phone.pub, "phone", os.urandom(32))
        self.login(self.st, self.cp.code("old-account"), "First")
        self.service("stop")                       # the login started it: every test begins with a linked host at rest

    # ------------------------------------------------------------ helpers
    def approve(self, answer):
        (self.run / "serve.args").write_text(f"{self.relay.url} {self.cp.pin} {answer}")

    def agentj(self, *args, input=None):
        return subprocess.run([sys.executable, "-m", "agentj.cli", *args], cwd=HOST, capture_output=True, text=True, timeout=300,
                              **({"input": input} if input is not None else {"stdin": subprocess.DEVNULL}))

    def ok(self, *args, **kw):
        r = self.agentj(*args, **kw)
        self.assertEqual(r.returncode, 0, (args, r.stdout, r.stderr, self.errors()))
        return r.stdout

    def errors(self):
        return {p.name: p.read_text()[-1500:] for p in self.run.glob("*.err")}

    def seat_file(self, code):
        p = self.home / "seat-code"
        p.write_text(code + "\n")
        p.chmod(0o600)
        return str(p)

    def login(self, st, code, name, n=1):
        out = self.ok("--instance", str(n), "login", "--seat-file", self.seat_file(code), "--name", name)
        self.assertIsNotNone(cloud.read_cloud(st), out)

    def until(self, what, cond):
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            v = cond()
            if v:
                return v
            time.sleep(0.05)
        self.fail(f"not within {WAIT} s: {what} {self.errors()}")

    def relay_up(self, st):
        def up():
            try:
                return (names.ctl_call(st, {"cmd": "status"}, WAIT) or {}).get("relay_up")
            except names.ServeBusy:
                return False
        self.until("the relay link is up", up)

    def used(self) -> dict:
        """Instance 1 in daily use: it ran, its phone connected, it stopped (so nothing of its own writes from here on).
        → its state, to compare byte for byte."""
        self.start(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        self.service("stop")
        self.ok("devices")
        return tree(self.st.root)

    def same(self, before):
        now = tree(self.st.root)
        self.assertEqual({k: (before.get(k), now.get(k)) for k in before.keys() | now.keys() if before.get(k) != now.get(k)}, {})
        self.assertIn("devices.json", now)

    def remotes(self) -> dict:
        """The pairing records without `seen` (the last time each remote was here)."""
        return {d: {k: v for k, v in rec.items() if k != "seen"} for d, rec in self.st.devices().items()}

    def service(self, verb, n=1):
        subprocess.run(["systemctl", "--user", verb, instance.service_name(n, "linux") + ".service"], check=True, timeout=WAIT + 30)

    def start(self, st, n=1):
        self.service("start", n)
        self.relay_up(st)

    def restart(self, st, n=1):
        """What `agentj login` does under a real service manager: its restart gate needs the service's own cgroup, so with
        this stand-in it leaves the running serve alone and the test restarts it."""
        self.service("restart", n)
        self.relay_up(st)

    def stop_all(self):
        for f in self.run.glob("*.pid"):
            try:
                os.killpg(int(f.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass

    def reconnect(self, st, kp) -> str:
        """The remote opens its saved pairing again: "connected" | "removed" | "closed" (as TwoHosts in test_p180_instances)."""
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect
        ch = st.config()["channel"]
        with connect(f"{self.relay.url}/v1/dev/{ch}", open_timeout=WAIT) as ws:
            def binary():
                while isinstance(m := ws.recv(WAIT), str):
                    pass
                return m
            try:
                while json.loads(ws.recv(WAIT)) != {"t": "host", "up": True}:
                    pass
                hs = Handshake(IK, True, kp, prologue=wire.resume_prologue(ch), rs=st.host_keypair().pub)
                ws.send(bytes([wire.RESUME_INIT]) + hs.write_message(b"{}"))
                hs.read_message(binary()[1:])
                send, recv, _ = hs.split()
                ws.send(bytes([wire.DATA]) + send.encrypt(b"", wire.pad_json({"t": "hello"})))
                got = wire.unpad_json(recv.decrypt(b"", binary()[1:]))
            except ConnectionClosed:
                return "closed"
        return "removed" if got.get("t") == "removed" else "connected"

    # ------------------------------------------------------------ the refusal
    def test_login_on_a_linked_host_refuses_and_names_both_ways(self):
        code = self.cp.code("new-account")
        file, before, sent = self.seat_file(code), self.used(), len(self.cp.seat_binds)
        r = self.agentj("login", "--seat-file", file, "--name", "Second")
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        for s in ("已经加到 Agent J 账号 old-account", "agentj instances", "agentj --instance N pair --check",
                  "agentj --instance N login --seat-file", "docs/multi-seat/zh.md", "docs/multi-seat/en.md", "`agentj unlink`",
                  "先问主人", "Ask your human", "already in the Agent J account old-account"):
            self.assertIn(s, r.stderr)
        self.assertNotIn(code, r.stderr)
        self.assertEqual(len(self.cp.seat_binds), sent, "nothing was sent")
        self.assertIn(code, self.cp.seat_tokens, "the code is still unused")
        self.same(before)

    def test_the_refusal_names_the_instance_and_the_older_link(self):
        from agentj import cli
        link = cloud.read_cloud(self.st)
        self.assertNotIn("账号后台", cli._already_linked(link), "a seat link: unlink tells the account itself")
        self.assertIn("账号后台把这台Agent J 主机移除", cli._already_linked({**link, "via": "code"}))
        with mock.patch.dict(os.environ, {"AGENTJ_INSTANCE": "3"}):
            self.assertEqual(cli._already_linked(link).count("`agentj --instance 3 unlink`"), 2)

    # ------------------------------------------------------------ way A
    def test_way_a_adds_instance_2_and_leaves_instance_1_byte_for_byte(self):
        before, prefs = self.used(), tree(instance.prefs_dir(1))
        self.assertIn("config.json5", prefs)
        self.assertEqual([x["instance"] for x in json.loads(self.ok("instances", "--json"))], [1])
        self.ok("--instance", "2", "pair", "--check")
        st2 = State(instance.state_root(2))
        self.relay_up(st2)
        self.login(st2, self.cp.code("new-account"), "Second", n=2)
        self.relay_up(st2)
        check = json.loads(self.ok("--instance", "2", "pair", "--check", "--json"))
        self.assertEqual((check["serve"], check["bound"], check["route"]), (True, True, "account"))
        phone = self.pair(st2, 2)
        self.assertEqual(list(st2.devices()), [phone.id])
        self.assertEqual(self.reconnect(st2, phone.kp), "connected")
        rows = {x["instance"]: x for x in json.loads(self.ok("instances", "--json"))}
        self.assertEqual({n: (x["seat"], x["remotes"]) for n, x in rows.items()}, {1: ("old-account", 1), 2: ("new-account", 1)})
        self.same(before)                                                  # state and paired remotes, byte for byte
        self.assertEqual(tree(instance.prefs_dir(1)), prefs)
        self.start(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "instance 1's phone still connects")
        self.assertNotEqual(self.reconnect(st2, self.phone), "connected", "and only to instance 1")

    def pair(self, st, n) -> PyDevice:
        """`agentj --instance N pair` with the person's two inputs: the phone's code and the remote pairing password."""
        gate.set_passphrase(st, PASSPHRASE)
        p = subprocess.Popen([sys.executable, "-u", "-m", "agentj.cli", "--instance", str(n), "pair", "--no-qr"], cwd=HOST,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)
        seen, link = "", None
        for line in p.stdout:
            seen += line
            link = next((w for w in line.split() if w.startswith("https://") and "#" in w), None)
            if link:
                break
        self.assertIsNotNone(link, seen)
        phone = PyDevice("second phone")
        self.addCleanup(phone.close)
        code = phone.pair(link, timeout=WAIT)
        out, _ = p.communicate(f"{code}\n{PASSPHRASE}\n", timeout=WAIT)
        self.assertEqual(p.returncode, 0, seen + out)
        phone.close()
        return phone

    # ------------------------------------------------------------ way B
    def test_way_b_unlink_then_a_new_seat_keeps_the_paired_phone(self):
        self.start(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        devices, channel = self.remotes(), self.st.config()["channel"]
        out = self.ok("unlink")
        self.assertIn("已经把这台Agent J 主机移出账号 old-account", out)
        self.assertIsNone(cloud.read_cloud(self.st))
        self.assertEqual(self.remotes(), devices)
        syncs = len(self.cp.syncs)                                         # unlinked: nothing syncs until the new link
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.relay_up(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "the serve that was running all along")
        self.restart(self.st)
        self.until("a sync with the new account", lambda: len(self.cp.syncs) > syncs)
        self.assertEqual(cloud.read_cloud(self.st)["tenant"]["slug"], "new-account")
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "the same key, no new pairing")
        self.assertEqual(self.st.config()["channel"], channel, "same channel: the phone's address does not change")
        self.assertEqual(self.remotes(), devices)

    def test_way_b_without_the_owner_nothing_is_unlinked(self):
        link = json.loads(self.st.cloud_path.read_text())
        seq = link.pop("last_seq")                                         # serve's own request counter: it only grows
        self.approve("no")
        for running in (False, True):                                      # nobody can be asked / the owner says no
            with self.subTest(running=running):
                if running:
                    self.start(self.st)
                r = self.agentj("unlink")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("主人验证未完成", r.stderr)
                now = json.loads(self.st.cloud_path.read_text())
                self.assertGreaterEqual(now.pop("last_seq"), seq)
                self.assertEqual((now, self.cp.seat_leaves), (link, []))

    def test_unbinding_on_the_account_page_removes_every_remote(self):
        self.start(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        self.cp.remove(self.st.config()["channel"])
        self.until("the host saw that its seat is gone", lambda: not self.st.cloud_path.exists() and not self.st.devices())
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)
        self.assertNotEqual(self.reconnect(self.st, self.phone), "connected", "this phone has to be paired again")

    def test_way_b_after_a_revoked_passkey_the_host_cannot_come_back(self):
        """The limit install.md states: the host keeps the highest revocation epoch it saw, a new binding starts at 0, and
        the safety check before the relay link refuses to go back. When this is fixed, drop the warning there too."""
        channel = self.st.config()["channel"]
        self.cp.epochs[self.cp.bound[channel]["host_id"]] = 1              # a passkey was revoked for the old seat
        self.start(self.st)
        epoch = self.st.root / "credential_revocations.json"
        self.until("the revocation reached the host", lambda: epoch.exists() and json.loads(epoch.read_text())["epoch"] == 1)
        self.ok("unlink")
        self.login(self.st, self.cp.code("new-account"), "Moved")
        log = self.st.log_path.stat().st_size
        self.service("restart")
        self.until("the relay link is refused again and again",
                   lambda: self.st.log_path.read_text()[log:].count('"why": "revocation_sync"') >= 3)
        self.assertNotIn('"relay_up"', self.st.log_path.read_text()[log:])


if __name__ == "__main__":
    unittest.main()
