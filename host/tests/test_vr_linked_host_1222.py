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
import threading
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
HOST = HERE.parent
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(HERE))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import fakecp  # noqa: E402
from agentj import cloud, credential_revoke, gate, instance, names, seat_transfer, wire  # noqa: E402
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
    from agentj import cloud, unlink_subject
    link = cloud.read_cloud(host.st)
    if approve == "stale":                      # an older serve that reckons the target otherwise
        return {"ok": False, "error": "target_changed"}
    if approve == "slow":                       # says yes, but only after the next report was counted in the record
        if req.get("target_sha256") != unlink_subject.digest(unlink_subject.of(host.st, link)):
            return {"ok": False, "error": "target_changed"}
        cloud._store_seq(host.st, link["host_id"], cloud.MAX_SEQ - 1)
    return {"ok": approve in ("yes", "slow") and req.get("command") == "agentj unlink"}
if approve != "real":                           # "real": the product's own card, which goes to a phone over the relay
    list_approval.security = owner
sys.argv = ["agentj", "--instance", str(n), "serve", "--events", "quiet", "--no-stdin"]
cli.main()
"""

# the `agentj` command line with the same trust root: an unlink that is finished later verifies a snapshot itself
CLI = """
import os, sys
from agentj import cli, notices, wire
notices.official_keys = lambda: [wire.unb64u({pin!r})]
exec(os.environ.get("AGENTJ_TEST_CLI_PATCH", ""))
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
        self.revoked: dict[str, list] = {}      # host id → revoked passkeys ("rp:fingerprint") of that binding only
        self.acks: list[tuple] = []             # (host id, acknowledged epoch) of every accepted safety poll
        self.on_leave = None                    # called after the seat is gone, before `seat-leave` is answered
        self.lose_leave = None                  # an event: the next `seat-leave` is held until it is set and then lost, unread
        self.down: set[str] = set()             # routes that answer 503
        self.other_404: object = None           # not the Dashboard: `seat-leave` answers 404 with this body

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

    def host_of(self, channel):
        return (self.bound.get(channel) or {}).get("host_id")

    def handle(self, path, inner):
        ch = inner["channel"]
        if path in self.down:
            return 503, {"error": "unavailable"}
        if path == "/v1/host/seat-leave" and self.other_404 is not None:
            self.seat_leaves.append(inner)
            return 404, self.other_404
        if path == "/v1/host/seat-leave" and self.lose_leave:
            gone, self.lose_leave = self.lose_leave, None
            self.seat_leaves.append(inner)
            gone.wait(WAIT)
            return 503, {"error": "unavailable"}
        if path in (REVOKE, "/v1/host/sync", "/v1/host/report"):
            with self.lock:
                b = self.bound.get(ch)
            if not b:
                return 403, {"error": "not_bound"}
            if path == REVOKE:
                if inner["epoch"] > self.epochs.get(b["host_id"], 0):      # dashboard credential_revoke.ts hostCredentialPoll
                    return 409, {"error": "epoch_mismatch"}
                self.acks.append((b["host_id"], inner["epoch"]))
                now = int(time.time() * 1000)
                q = {"v": 1, "host": b["host_id"], "seat": b["host_id"], "account": b["slug"], "channel": ch, "seq": inner["seq"],
                     "nonce": wire.b64u(os.urandom(16)), "created_at": now, "expires_at": now + 300000,
                     "epoch": self.epochs.get(b["host_id"], 0), "fingerprints": self.revoked.get(b["host_id"], []),
                     "queries": []}
                body = wire.b64u(json.dumps(q).encode())
                sig = self.sk.sign((credential_revoke.CONTEXT + "\n" + body).encode())
                return 200, {"snapshot": {"body": body, "sig": wire.b64u(sig)}}
        with self.lock:
            current = inner.get("host") in (None, self.host_of(ch))        # a repeat for an older binding touches nothing
        code, obj = super().handle(path, inner)
        if path == "/v1/host/seat-bind" and code == 200:
            slug = self.account[inner["token"]]
            with self.lock:
                self.bound[ch] = {"host_id": wire.b64u(os.urandom(16)), "slug": slug}
            obj = {**obj, "host_id": self.bound[ch]["host_id"], "tenant": {"slug": slug, "name": slug}}
        if path == "/v1/host/seat-leave" and code == 200 and current:
            self.remove(ch)
            if self.on_leave:
                self.on_leave()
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
        self.cli = str(self.run / "command.py")
        pathlib.Path(self.cli).write_text(CLI.format(pin=self.cp.pin))
        self.approve("yes")
        self.st = State(instance.state_root(1))
        self.st.init(relay=self.relay.url, web="https://m.agentj.app")
        work = self.home / "work"
        work.mkdir()
        self.st.write_private(self.st.config_path, json.dumps(
            {**self.st.config(), "agent": {"kind": "codex", "dir": str(work), "model": None, "fence": True}}).encode())
        for n in (1, 2):                           # no daily heartbeat: 20 s after the start, any time after 08:00, it begins a turn of an
            prefs = self.home / ".config" / ("agentj" if n == 1 else f"agentj-{n}") / "config.json5"     # agent that is not there,
            prefs.parent.mkdir(parents=True, exist_ok=True)        # and `agentj login` waits up to 600 s for that turn to end
            prefs.write_text('{"heartbeat": {"enabled": false}}')
        self.phone = Keypair.generate()
        self.st.pair_device(self.phone.pub, "phone", os.urandom(32))
        self.login(self.st, self.cp.code("old-account"), "First")
        self.service("stop")                       # the login started it: every test begins with a linked host at rest

    # ------------------------------------------------------------ helpers
    def approve(self, answer):
        (self.run / "serve.args").write_text(f"{self.relay.url} {self.cp.pin} {answer}")

    def agentj(self, *args, input=None, patch=""):
        return subprocess.run([sys.executable, self.cli, *args], cwd=HOST, capture_output=True, text=True, timeout=300,
                              env={**os.environ, "AGENTJ_TEST_CLI_PATCH": patch},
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

    def reconnect(self, st, kp, during=None) -> str:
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
                if during:
                    during(ws)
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
        def record():                                                      # a running serve counts `last_seq` on with every report
            return {k: v for k, v in json.loads(self.st.cloud_path.read_text()).items() if k != "last_seq"}
        link = record()
        self.approve("no")
        for running in (False, True):                                      # nobody can be asked / the owner says no
            with self.subTest(running=running):
                if running:
                    self.start(self.st)
                r = self.agentj("unlink")
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("主人验证未完成", r.stderr)
                self.assertEqual((record(), self.cp.seat_leaves), (link, []))

    def test_unbinding_on_the_account_page_removes_every_remote(self):
        self.start(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        self.cp.remove(self.st.config()["channel"])
        self.until("the host saw that its seat is gone", lambda: not self.st.cloud_path.exists() and not self.st.devices())
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)
        self.assertNotEqual(self.reconnect(self.st, self.phone), "connected", "this phone has to be paired again")

    def test_way_b_after_a_revoked_passkey_the_host_comes_back(self):
        """A passkey is revoked for the old seat, the host moves to a new seat whose epoch starts at 0: the phone that was not
        revoked reconnects with its old pairing, and the revoked passkey stays refused although the new account never heard of it."""
        lost, key = Keypair.generate(), {"id": wire.b64u(os.urandom(32)), "sc": 0}
        self.st.pair_device(lost.pub, "lost phone", os.urandom(32))
        self.assertTrue(self.st.set_passkey(lost.pub, key))
        self.start(self.st)
        self.assertEqual((self.reconnect(self.st, self.phone), self.reconnect(self.st, lost)), ("connected", "connected"))
        old = self.cp.bound[self.st.config()["channel"]]["host_id"]
        self.cp.revoked[old], self.cp.epochs[old] = [credential_revoke.target(key)], 1
        self.until("the revocation was applied and acknowledged", lambda: (old, 1) in self.cp.acks)
        self.assertNotEqual(self.reconnect(self.st, lost), "connected")
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        self.ok("unlink")
        self.login(self.st, self.cp.code("new-account"), "Moved")
        new = self.cp.bound[self.st.config()["channel"]]["host_id"]
        self.assertNotEqual(new, old)
        self.restart(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "the same key, no new pairing")
        self.assertNotEqual(self.reconnect(self.st, lost), "connected", "the revoked remote stays out")
        again = Keypair.generate()                                         # a fresh pairing that brings the revoked passkey back
        self.st.pair_device(again.pub, "again", os.urandom(32))
        self.assertFalse(self.st.set_passkey(again.pub, key))
        self.cp.epochs[new] = 1                                            # the new seat's own revocations count from its own 0
        self.until("a revocation of the new seat", lambda: (new, 1) in self.cp.acks)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        self.assertNotEqual(self.reconnect(self.st, lost), "connected")

    def test_unlink_keeps_the_remotes_when_a_sync_runs_right_after_the_seat_is_gone(self):
        """The cloud has removed the seat, `agentj unlink` is still waiting for that answer, and the running serve syncs every
        second: "not bound" now is the owner's own unlink, not an unbind on the account page."""
        self.start(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")
        devices, log, began = self.remotes(), self.st.log_path.stat().st_size, time.monotonic()
        self.cp.on_leave = lambda: time.sleep(5)
        self.assertIn("已经把这台Agent J 主机移出账号 old-account", self.ok("unlink"))
        self.assertGreaterEqual(time.monotonic() - began, 5, "the window was open")
        self.assertIsNone(cloud.read_cloud(self.st))
        self.assertNotIn('"seat_unbound"', self.st.log_path.read_text()[log:])
        self.assertEqual(self.remotes(), devices)
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "the same key, no new pairing")

    # ------------------------------------------------------------ the unlink itself (second round of the review)
    def with_passkey(self, name, **more):
        kp, key = Keypair.generate(), {"id": wire.b64u(os.urandom(32)), "sc": 0, **more}
        self.st.pair_device(kp.pub, name, os.urandom(32))
        self.assertTrue(self.st.set_passkey(kp.pub, key))
        return kp, key

    def revoke(self, *keys):
        """The account page revokes these passkeys; the host has not heard of it yet: its last safety poll was just answered
        and the next one is about 4 s away."""
        host = self.cp.bound[self.st.config()["channel"]]["host_id"]
        polls = len(self.cp.acks)
        self.until("a safety poll", lambda: len(self.cp.acks) > polls)
        self.cp.revoked[host] = self.cp.revoked.get(host, []) + [credential_revoke.target(k) for k in keys]
        self.cp.epochs[host] = self.cp.epochs.get(host, 0) + 1
        return host, self.cp.epochs[host]

    def pending(self):
        return self.st.root / "seat_leave_pending.json"

    def test_unlink_takes_over_what_the_account_page_just_revoked(self):
        """X is revoked on the account page and the owner unlinks before the next safety poll: X never connects again."""
        first, k1 = self.with_passkey("lost first")
        x, k2 = self.with_passkey("X")
        self.start(self.st)
        applied = self.revoke(k1)                                          # this host has revoked before: the case that let X in
        self.until("the first revocation", lambda: applied in self.cp.acks)
        self.assertEqual(self.reconnect(self.st, x), "connected")
        self.revoke(k2)
        self.assertIn("已经把这台Agent J 主机移出账号 old-account", self.ok("unlink"))
        self.assertEqual(self.reconnect(self.st, x), "removed")
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)
        self.assertNotEqual(self.reconnect(self.st, x), "connected")
        self.assertNotEqual(self.reconnect(self.st, first), "connected")
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "nobody else has to pair again")

    def test_a_revoked_phone_does_not_come_back_with_the_old_hosts_transfer_code(self):
        """The same phone X, one passkey, one device key per host. This host revoked X; then it takes over the other host's seat
        with the code that host made (`ajh_`), whose handover still names X."""
        spki = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        x1, (x2, key) = Keypair.generate(), self.with_passkey("X", alg=-7, spki=wire.b64u(spki), rp="m.agentj.app")
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        one = State(pathlib.Path(other.name) / "one")
        one.init()
        one.pair_device(x1.pub, "X", os.urandom(32))
        self.assertTrue(one.set_passkey(x1.pub, key))
        friend = Keypair.generate()
        one.pair_device(friend.pub, "tablet", os.urandom(32))
        self.start(self.st)
        applied = self.revoke(key)
        self.until("the revocation", lambda: applied in self.cp.acks)
        self.ok("unlink")
        code = seat_transfer.new_token()
        self.cp.seat_tokens.add(code)
        self.cp.account[code] = "new-account"
        self.cp.bound_extra = {"handover": seat_transfer.handover(one, code)}
        self.login(self.st, code, "Moved")
        self.restart(self.st)
        for who, want in ((x1, "removed"), (x2, "removed"), (friend, "connected"), (self.phone, "connected")):
            self.assertEqual(self.reconnect(self.st, who), want)

    def test_unlink_stops_when_the_revocations_cannot_be_read(self):
        x, key = self.with_passkey("X")
        self.start(self.st)
        self.revoke(key)
        self.cp.down.add(REVOKE)
        devices, host = self.remotes(), cloud.read_cloud(self.st)["host_id"]
        r = self.agentj("unlink")
        self.assertEqual(r.returncode, 1, r.stdout)
        for text in ("没有解绑", "账号没变", "--skip-revocation-sync", "The account is unchanged"):
            self.assertIn(text, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual((cloud.read_cloud(self.st)["host_id"], self.remotes(), self.cp.seat_leaves), (host, devices, []))
        self.assertFalse(self.pending().exists())
        self.cp.down.clear()                                               # and the next step it names works
        self.ok("unlink")
        self.assertEqual(self.reconnect(self.st, x), "removed")

    def test_only_the_owners_flag_goes_on_without_the_revocations(self):
        self.start(self.st)
        self.cp.down.add(REVOKE)
        out = self.ok("unlink", "--skip-revocation-sync")
        self.assertIn("风险", out)
        self.assertIn("Risk", out)
        self.assertIsNone(cloud.read_cloud(self.st))
        self.assertEqual(len(self.cp.seat_leaves), 1)
        self.approve("no")                                                 # it replaces the sync, never the owner
        self.cp.down.clear()
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.restart(self.st)
        r = self.agentj("unlink", "--skip-revocation-sync")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIsNotNone(cloud.read_cloud(self.st))

    def killed(self):
        """`agentj unlink` is killed after it removed the local record; the cloud never took the message and still has the seat."""
        lost = self.cp.lose_leave = threading.Event()
        self.addCleanup(lost.set)
        host = cloud.read_cloud(self.st)["host_id"]
        out = self.run / "killed-unlink.txt"
        with out.open("wb") as f:
            p = subprocess.Popen([sys.executable, self.cli, "unlink"], cwd=HOST, stdin=subprocess.DEVNULL,
                                 stdout=f, stderr=subprocess.STDOUT)
        self.addCleanup(p.kill)
        self.until("the message is on its way, or the unlink stopped", lambda: self.cp.seat_leaves or p.poll() is not None)
        self.assertTrue(self.cp.seat_leaves, out.read_text())
        p.kill()
        p.wait(WAIT)
        lost.set()
        self.assertIsNone(cloud.read_cloud(self.st))
        self.assertIn(self.st.config()["channel"], self.cp.bound)
        return host

    def test_an_unlink_that_was_killed_is_finished_by_the_next_unlink(self):
        self.start(self.st)
        host, devices = self.killed(), self.remotes()
        self.approve("no")                                                 # the owner said yes already: no second card
        self.restart(self.st)
        self.assertIn("已经把这台Agent J 主机移出账号 old-account", self.ok("unlink"))
        self.assertNotIn(self.st.config()["channel"], self.cp.bound)
        self.assertEqual([x.get("host") for x in self.cp.seat_leaves], [host, host])
        self.assertFalse(self.pending().exists())
        self.assertEqual(self.remotes(), devices)

    def test_a_remote_revoked_while_the_unlink_was_unfinished_stays_out(self):
        """The account page still shows the old seat, so that is where the owner revokes X; this host has no record of it any more."""
        x, key = self.with_passkey("X")
        self.start(self.st)
        host = self.killed()
        self.cp.revoked[host], self.cp.epochs[host] = [credential_revoke.target(key)], 1
        self.assertEqual(self.reconnect(self.st, x), "connected")
        self.cp.down.add(REVOKE)                                           # not known: the old seat is not left yet
        r = self.agentj("unlink")
        self.assertEqual(r.returncode, 1)
        self.assertIn("没能通知账号后台", r.stdout)
        self.assertTrue(self.pending().exists())
        self.assertIn(self.st.config()["channel"], self.cp.bound)
        self.cp.down.clear()
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.assertFalse(self.pending().exists())
        self.assertEqual(self.reconnect(self.st, x), "removed")
        self.restart(self.st)
        self.assertNotEqual(self.reconnect(self.st, x), "connected")
        self.assertEqual(self.reconnect(self.st, self.phone), "connected")

    def test_an_unlink_whose_answer_was_lost_keeps_the_remotes(self):
        self.start(self.st)
        devices, killed = self.remotes(), threading.Event()
        self.cp.on_leave = lambda: killed.wait(WAIT)
        self.addCleanup(killed.set)
        p = subprocess.Popen([sys.executable, self.cli, "unlink"], cwd=HOST, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        self.until("the cloud took the host out", lambda: not self.cp.bound)
        p.kill()
        p.wait(WAIT)
        killed.set()
        self.cp.on_leave = None
        self.assertTrue(self.pending().exists())
        self.assertIn("已经把这台Agent J 主机移出账号 old-account", self.ok("unlink"))
        self.assertEqual((self.remotes(), self.pending().exists()), (devices, False))

    def test_a_seat_taken_back_while_the_unlink_was_unfinished_removes_the_remotes(self):
        self.start(self.st)
        self.killed()
        self.cp.remove(self.st.config()["channel"])
        self.assertIn("遥控器也移除了", self.ok("unlink"))
        self.assertEqual((self.st.devices(), self.pending().exists()), ({}, False))
        self.assertEqual(self.reconnect(self.st, self.phone), "removed")

    def test_an_unlink_that_was_killed_is_finished_by_the_next_login(self):
        self.start(self.st)
        self.killed()
        self.login(self.st, self.cp.code("new-account"), "Moved")
        self.assertFalse(self.pending().exists())
        self.assertEqual(cloud.read_cloud(self.st)["tenant"]["slug"], "new-account")
        self.restart(self.st)
        self.assertEqual(self.reconnect(self.st, self.phone), "connected", "the same key, no new pairing")

    def test_a_login_never_goes_past_an_unfinished_unlink(self):
        """Killed in the middle; the owner then revokes X on the account page and takes the seat back. As long as this host cannot
        learn that, it takes no new seat, and once it can, the seat counts as unbound there: no remote stays."""
        x, key = self.with_passkey("X")
        self.start(self.st)
        host = self.killed()
        self.cp.revoked[host], self.cp.epochs[host] = [credential_revoke.target(key)], 1
        self.cp.remove(self.st.config()["channel"])
        code = self.cp.code("new-account")
        for down in ({REVOKE}, {"/v1/host/seat-leave"}):
            self.cp.down = set(down)
            r = self.agentj("login", "--seat-file", self.seat_file(code), "--name", "Moved")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("上一次解绑还没完成", r.stderr)
            self.assertIn("setup code is still unused", r.stderr)
            self.assertEqual((cloud.read_cloud(self.st), self.pending().exists(), code in self.cp.seat_tokens), (None, True, True))
        self.cp.down = set()
        self.login(self.st, code, "Moved")
        self.assertEqual((self.st.devices(), self.pending().exists()), ({}, False))
        self.restart(self.st)
        self.assertNotEqual(self.reconnect(self.st, x), "connected")

    def test_a_late_message_never_takes_the_new_seat(self):
        self.start(self.st)
        old = self.killed()
        self.login(self.st, self.cp.code("new-account"), "Moved")
        new = cloud.read_cloud(self.st)["host_id"]
        self.assertEqual(cloud.seat_leave(self.st, self.cp.url, host=old)["status"], "left", "the old one is left already")
        self.cp.seats_left.clear()
        self.assertEqual(cloud.seat_leave(self.st, self.cp.url, host=old)["status"], "not_found")
        self.assertEqual(self.cp.bound[self.st.config()["channel"]]["host_id"], new)

    def test_the_flag_also_finishes_an_unlink_and_a_failure_is_an_error(self):
        self.start(self.st)
        self.killed()
        devices, sent = self.remotes(), len(self.cp.seat_leaves)
        self.cp.down.add(REVOKE)
        r = self.agentj("unlink")
        self.assertEqual((r.returncode, len(self.cp.seat_leaves)), (1, sent), r.stdout)
        self.assertIn("--skip-revocation-sync", r.stdout)
        self.approve("no")                                                 # skipping is a new decision: the owner's, on the card
        self.restart_offline()
        self.assertEqual(self.agentj("unlink", "--skip-revocation-sync").returncode, 1)
        self.assertEqual(len(self.cp.seat_leaves), sent)
        self.approve("yes")
        self.restart_offline()
        self.assertIn("风险", self.ok("unlink", "--skip-revocation-sync"))
        self.assertEqual((self.pending().exists(), self.remotes(), self.cp.bound), (False, devices, {}))

    def restart_offline(self):
        """serve without a relay link (its safety poll is down); the control socket is all that `unlink` needs."""
        self.service("restart")
        def up():
            try:
                return names.ctl_call(self.st, {"cmd": "status"}, WAIT)
            except names.ServeBusy:
                return None
        self.until("serve answers", up)

    def test_a_record_that_comes_back_after_a_power_cut_is_not_an_unbind(self):
        """The cloud took the host out, then the power went: the marker and, on some disks, the old record are both there."""
        self.start(self.st)
        record, devices, down = self.st.cloud_path.read_bytes(), self.remotes(), threading.Event()
        self.cp.on_leave = lambda: down.wait(WAIT)
        self.addCleanup(down.set)
        p = subprocess.Popen([sys.executable, self.cli, "unlink"], cwd=HOST, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        self.until("the cloud took the host out", lambda: not self.cp.bound)
        p.kill()
        p.wait(WAIT)
        down.set()
        self.cp.on_leave = None
        self.service("stop")
        self.st.write_private(self.st.cloud_path, record)
        self.service("start")
        self.until("serve found out", lambda: not self.st.cloud_path.exists())
        self.until("the marker is done with", lambda: not self.pending().exists())
        self.assertEqual(self.remotes(), devices)

    def test_a_leftover_record_waits_for_the_clouds_answer_and_unlink_says_what_happened(self):
        """Marker and record are both there. No answer to "was it my own unlink?": nothing changes. Then each of the two answers."""
        self.start(self.st)
        for own in (True, False):
            with self.subTest(own=own):
                link, channel = cloud.read_cloud(self.st), self.st.config()["channel"]
                self.st.write_private(cloud.leave_path(self.st), json.dumps(
                    {"api": link["api"], "host_id": link["host_id"], "slug": link["tenant"]["slug"]}).encode())
                self.cp.down |= {"/v1/host/seat-leave", "/v1/host/sync", "/v1/host/report"}   # only `unlink` asks
                if own:
                    self.cp.seats_left.add(link["host_id"])
                self.cp.remove(channel)
                devices = self.remotes()
                self.assertEqual(self.agentj("unlink").returncode, 1)
                self.assertEqual((self.remotes(), self.st.cloud_path.exists(), self.pending().exists()), (devices, True, True))
                self.cp.down.discard("/v1/host/seat-leave")
                said = self.ok("unlink")
                self.assertEqual((self.st.cloud_path.exists(), self.pending().exists()), (False, False))
                self.assertEqual(self.remotes(), devices if own else type(devices)())
                self.assertIn("遥控器都保留" if own else "遥控器都已移除", said)
                self.cp.down.clear()
                if own:
                    self.login(self.st, self.cp.code("old-account"), "Again")
                    self.restart(self.st)

    def test_a_remote_removed_by_the_command_line_is_disconnected(self):
        x, key = self.with_passkey("X")
        self.start(self.st)
        host = self.killed()
        self.cp.revoked[host], self.cp.epochs[host] = [credential_revoke.target(key)], 1

        def sessions():
            return [y["device"] for y in names.ctl_call(self.st, {"cmd": "status"}, WAIT)["sessions"]]

        def during(ws):
            self.assertIn(wire.device_id(x.pub), sessions())
            self.ok("unlink")
            self.assertNotIn(wire.device_id(x.pub), sessions())
        self.reconnect(self.st, x, during)

    def test_unlink_after_the_account_page_unbound_the_seat_removes_the_remotes(self):
        """The host has not noticed yet (its sync does not get through); both ways the unlink can learn it."""
        for flags in ((), ("--skip-revocation-sync",)):
            with self.subTest(flags=flags):
                if flags:
                    self.st.pair_device(self.phone.pub, "phone", os.urandom(32))
                    self.login(self.st, self.cp.code("old-account"), "Again")
                    self.restart(self.st)
                else:
                    self.start(self.st)
                self.assertEqual(self.reconnect(self.st, self.phone), "connected")
                self.cp.down |= {"/v1/host/sync", "/v1/host/report"}
                self.cp.remove(self.st.config()["channel"])
                out = self.ok("unlink", *flags)
                self.assertIn("遥控器", out)
                self.assertEqual((self.st.devices(), cloud.read_cloud(self.st)), ({}, None))
                self.assertFalse(self.pending().exists())
                self.assertEqual(self.reconnect(self.st, self.phone), "removed")
                self.cp.down.clear()


if __name__ == "__main__":
    unittest.main()
