"""clone-guard 1206: a host identity copied to another computer (Migration Assistant / Time Machine / a copied state
directory) must not take the relay channel from the original. Customer report flap-1206: two Macs ran one identity and
kicked each other off the relay about once a second.

- this computer's fingerprint (Linux /etc/machine-id, macOS IOPlatformUUID, Windows / WSL MachineGuid) is recorded at
  `agentj init` and, for hosts that predate it, at the first start (record only, never refuse);
- a mismatch → no host link to the relay (a report-only connection when the relay offers `clone1`), doctor FAIL with
  the re-pair command; the same computer restarting is never refused;
- relay close 4008 (another computer's copy keeps taking the channel) → long back-off, never a 1 s takeback;
- `agentj pair --new-host` archives the copied state and starts a new identity on this computer.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from websockets.asyncio.server import serve as ws_serve  # noqa: E402

from agentj import doctor, serve  # noqa: E402
from agentj.state import State  # noqa: E402

try:
    from agentj import clone_guard, machine_fp  # noqa: E402
except ImportError:       # red run: the pre-fix tree has neither module
    clone_guard = machine_fp = None

NONCE = "A" * 43
ID_A, ID_B = "0123456789abcdef0123456789abcdef", "fedcba9876543210fedcba9876543210"


def on_machine(mid: str | None, src: str = "machine-id"):
    """Pretend this process runs on the computer whose raw machine id is `mid`."""
    if machine_fp is None:
        return contextlib.nullcontext()
    return patch.object(machine_fp, "machine_id", lambda **_: (mid, src))


async def _noop():
    return None


class FakeRelay:
    """Answers the host auth like the relay. caps → offers clone1; close_with → closes every authenticated host with it."""

    def __init__(self, caps=False, close_with=None, hold=0.05):
        self.caps, self.close_with, self.hold = caps, close_with, hold
        self.auths, self.conns = [], []

    async def handler(self, ws):
        with contextlib.suppress(Exception):
            self.conns.append(time.monotonic())
            ch = {"t": "challenge", "n": NONCE}
            if self.caps:
                ch["caps"] = ["clone1"]
            await ws.send(json.dumps(ch))
            auth = json.loads(await ws.recv())
            self.auths.append(auth)
            if auth.get("mode") == "cloned":
                return await ws.close(4008, "cloned")
            if self.close_with:
                return await ws.close(self.close_with, "duplicate")
            await ws.send(json.dumps({"t": "ok"}))
            await ws.wait_closed()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        self.st = State(self.home / "state")

    def tearDown(self):
        self.tmp.cleanup()

    def copy_to_other_computer(self) -> State:
        dst = self.home / "copied"
        shutil.copytree(self.st.root, dst, symlinks=True)
        return State(dst)

    def run_relay_loop(self, st: State, relay: FakeRelay, until, timeout=3.0, fast=0.1):
        async def go():
            async with ws_serve(relay.handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                cfg = st.config()
                cfg["relay"] = f"ws://127.0.0.1:{port}"
                st.config_path.write_text(json.dumps(cfg))
                host = serve.Host(st, events="jsonl", read_stdin=False)
                host.credential_revocations.sync = _noop
                task = asyncio.create_task(host.relay_loop())
                t0 = time.monotonic()
                while time.monotonic() - t0 < timeout and not until(relay, host):
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.1)
                snap = {"duplicate": (getattr(host, "duplicate_recent", lambda: None))(), "state": host.relay_state()}
                host.stopping.set()
                if host.ws is not None:
                    await host.ws.close()
                await asyncio.wait_for(task, 5)
                return host, snap

        with patch.object(serve, "FAST_RETRY", fast), contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(go())


class MachineIds(unittest.TestCase):
    """Three platforms (+ WSL and containers), every probe injected — nothing on this computer is read."""

    def runner(self, out: str, rc: int = 0):
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            return types.SimpleNamespace(returncode=rc, stdout=out, stderr="")
        run.calls = calls
        return run

    def test_macos_ioplatformuuid(self):
        out = '+-o J316sAP  <class IOPlatformExpertDevice>\n    "IOPlatformUUID" = "1A2B3C4D-1111-2222-3333-444455556666"\n'
        run = self.runner(out)
        self.assertEqual(machine_fp.machine_id(system="Darwin", runner=run),
                         ("1A2B3C4D-1111-2222-3333-444455556666", "ioplatformuuid"))
        self.assertEqual(run.calls[0][:2], ["/usr/sbin/ioreg", "-rd1"])
        self.assertEqual(machine_fp.machine_id(system="Darwin", runner=self.runner("no uuid here")), (None, "ioplatformuuid"))

    def test_windows_machineguid(self):
        out = ("\r\nHKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Cryptography\r\n"
               "    MachineGuid    REG_SZ    6f1e2d3c-aaaa-bbbb-cccc-0123456789ab\r\n")
        run = self.runner(out)
        self.assertEqual(machine_fp.machine_id(system="Windows", runner=run),
                         ("6f1e2d3c-aaaa-bbbb-cccc-0123456789ab", "machineguid"))
        self.assertIn("MachineGuid", run.calls[0])
        self.assertEqual(machine_fp.machine_id(system="Windows", runner=self.runner("", rc=1)), (None, "machineguid"))

    def test_linux_machine_id(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "machine-id"
            p.write_text(ID_A + "\n")
            got = machine_fp.machine_id(system="Linux", env={}, paths=(str(p),), wsl=False, exists=lambda _: False)
            self.assertEqual(got, (ID_A, "machine-id"))
            for bad in ("", "uninitialized\n", "0" * 32):         # first boot / an image template: no identity yet
                p.write_text(bad)
                self.assertEqual(machine_fp.machine_id(system="Linux", env={}, paths=(str(p),), wsl=False,
                                                       exists=lambda _: False)[0], None)

    def test_wsl_prefers_windows_machineguid(self):
        """A WSL distro exported to another PC keeps /etc/machine-id; the Windows MachineGuid does not travel."""
        out = "    MachineGuid    REG_SZ    6f1e2d3c-aaaa-bbbb-cccc-0123456789ab\r\n"
        run = self.runner(out)
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "machine-id"
            p.write_text(ID_A)
            got = machine_fp.machine_id(system="Linux", env={}, paths=(str(p),), wsl=True, runner=run,
                                        exists=lambda q: q == machine_fp.WSL_REG)
            self.assertEqual(got, ("6f1e2d3c-aaaa-bbbb-cccc-0123456789ab", "wsl-machineguid"))
            self.assertEqual(run.calls[0][0], machine_fp.WSL_REG)
            # interop off → the distro's own id, under its own source name (never compared with the Windows one)
            got = machine_fp.machine_id(system="Linux", env={}, paths=(str(p),), wsl=True, runner=self.runner("", 1),
                                        exists=lambda q: q == machine_fp.WSL_REG)
            self.assertEqual(got, (ID_A, "machine-id"))

    def test_containers_have_no_fingerprint(self):
        """A pod / container gets a fresh machine id on every restart (Olares): never a basis for refusing."""
        for env, ex in (({"KUBERNETES_SERVICE_HOST": "192.0.2.1"}, lambda _: False), ({}, lambda q: q == "/.dockerenv"),
                        ({}, lambda q: q == "/run/.containerenv")):
            self.assertEqual(machine_fp.machine_id(system="Linux", env=env, paths=(), wsl=False, exists=ex), (None, "container"))

    def test_fingerprint_is_keyed_not_the_raw_id(self):
        with on_machine(ID_A):
            a = machine_fp.current()
        with on_machine(ID_B):
            b = machine_fp.current()
        self.assertRegex(a[0], r"^[0-9a-f]{32}$")
        self.assertNotEqual(a[0], b[0])
        self.assertNotIn(ID_A, a[0])
        r1, r2 = machine_fp.relay_fp(a[0], "C" * 22, b"s1"), machine_fp.relay_fp(a[0], "D" * 22, b"s1")
        self.assertRegex(r1, r"^[A-Za-z0-9_-]{22}$")
        self.assertNotEqual(r1, r2)                 # channel-scoped: the relay cannot link one computer across channels
        # security F6: keyed by the identity's own secret — the relay cannot test it against a machine id known elsewhere
        self.assertNotEqual(r1, machine_fp.relay_fp(a[0], "C" * 22, b"s2"))

    def test_transient_systemd_machine_id_is_unknown(self):
        """security F4: a read-only / stateless /etc gets a fresh id mounted over /etc/machine-id every boot."""
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "machine-id"
            p.write_text(ID_A)
            mi = pathlib.Path(d) / "mountinfo"
            mi.write_text(f"36 25 0:32 /machine-id {os.path.realpath(p)} rw,nosuid shared:7 - tmpfs tmpfs rw\n")
            self.assertTrue(machine_fp._transient(str(p), str(mi)))
            mi.write_text("36 25 0:32 / / rw - ext4 /dev/sda1 rw\n")
            self.assertFalse(machine_fp._transient(str(p), str(mi)))


class Guard(Base):
    def test_init_records_this_computer(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        rec = json.loads((self.st.root / "machine.json").read_text())
        self.assertEqual(rec["how"], "init")
        self.assertEqual(oct((self.st.root / "machine.json").stat().st_mode & 0o777), "0o600")
        with on_machine(ID_A):
            self.assertEqual(clone_guard.check(self.st)["state"], "ok")

    def test_old_host_upgrade_records_first_then_compares(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        (self.st.root / "machine.json").unlink()                     # a host from before this version
        with on_machine(ID_B):                                       # even a different computer: nothing to compare yet
            self.assertEqual(clone_guard.check(self.st)["state"], "recorded")
            self.assertEqual(json.loads((self.st.root / "machine.json").read_text())["how"], "first_start")
            self.assertEqual(clone_guard.check(self.st)["state"], "ok")
        with on_machine(ID_A):
            self.assertEqual(clone_guard.check(self.st)["state"], "cloned")

    def test_copy_on_another_computer_is_cloned(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        before = (cp.root / "machine.json").read_bytes()
        with on_machine(ID_B):
            self.assertEqual(clone_guard.check(cp)["state"], "cloned")
        self.assertEqual((cp.root / "machine.json").read_bytes(), before)   # never re-recorded on the copy
        with on_machine(ID_A):
            self.assertEqual(clone_guard.check(self.st)["state"], "ok")     # the original is untouched

    def test_damaged_record_is_no_record(self):
        """security F5: a damaged / foreign machine.json never refuses and never crashes serve."""
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        for bad in ('{"v":1,"fp":"","src":"machine-id"}', '{"v":1,"fp":"\u00e9\u00e9","src":"machine-id"}', '{"fp":"' + "a" * 32 + '","src":"x"}',
                    "not json", '["x"]'):
            (self.st.root / "machine.json").write_text(bad)
            with on_machine(ID_B):
                self.assertIn(clone_guard.check(self.st, record_missing=False)["state"], ("unknown",), bad)

    def test_machine_id_reader_crash_is_unknown(self):
        """security F5: whatever the id reader raises, serve and pair go on as an unknown computer."""
        def boom(**_):
            raise RuntimeError("ioreg vanished")
        with patch.object(machine_fp, "machine_id", boom):
            self.assertEqual(clone_guard.check(self.st)["state"], "unknown")

    def test_unknown_source_never_refuses(self):
        with on_machine(ID_A, "wsl-machineguid"):
            self.st.init(relay="ws://127.0.0.1:9")
        for mid, src in ((ID_B, "machine-id"), (None, "container"), (None, "unsupported")):
            with on_machine(mid, src):
                self.assertEqual(clone_guard.check(self.st)["state"], "unknown", (mid, src))


class RelayLink(Base):
    def test_copied_state_never_takes_the_channel(self):
        """RED before: the copy on computer B authenticated as the host (and replaced the original)."""
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        relay = FakeRelay(caps=False)
        with on_machine(ID_B), patch.object(clone_guard or types.SimpleNamespace(), "REPORT_EVERY", 0.2, create=True):
            host, snap = self.run_relay_loop(cp, relay, until=lambda r, h: len(r.conns) >= 2, timeout=1.5)
        self.assertEqual(relay.auths, [], "a copy must never authenticate as the host")
        self.assertEqual(snap["state"], "cloned")

    def test_copied_state_reports_to_a_clone1_relay(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        relay = FakeRelay(caps=True)
        with on_machine(ID_B), patch.object(clone_guard or types.SimpleNamespace(), "REPORT_EVERY", 0.2, create=True):
            host, snap = self.run_relay_loop(cp, relay, until=lambda r, h: len(r.auths) >= 2, timeout=2.0)
        self.assertGreaterEqual(len(relay.auths), 1)
        self.assertTrue(all(a.get("mode") == "cloned" for a in relay.auths), relay.auths)
        self.assertRegex(relay.auths[0].get("fp", ""), r"^[A-Za-z0-9_-]{22}$")

    def test_same_computer_restart_connects_and_sends_fp(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
            relay = FakeRelay(caps=True)
            host, snap = self.run_relay_loop(self.st, relay, until=lambda r, h: h.relay_up)
        self.assertEqual(len(relay.auths), 1)
        self.assertNotIn("mode", relay.auths[0])
        self.assertRegex(relay.auths[0].get("fp", ""), r"^[A-Za-z0-9_-]{22}$")
        with on_machine(ID_A):
            mine = machine_fp.current()[0]
        self.assertEqual(relay.auths[0]["fp"], machine_fp.relay_fp(mine, host.channel, host.sk.sign(machine_fp.SALT_TAG)))

    def test_old_host_upgrade_connects_and_records(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        (self.st.root / "machine.json").unlink(missing_ok=True)
        relay = FakeRelay()
        with on_machine(ID_B):
            host, snap = self.run_relay_loop(self.st, relay, until=lambda r, h: h.relay_up)
        self.assertEqual(len(relay.auths), 1)
        self.assertTrue((self.st.root / "machine.json").exists())

    def test_stray_cloned_close_never_backs_off(self):
        """security F7: a real host never sends mode:cloned, so a 4008 "cloned" (tampered auth) is not a duplicate."""
        class Closer(FakeRelay):
            async def handler(self, ws):
                with contextlib.suppress(Exception):
                    self.conns.append(time.monotonic())
                    await ws.send(json.dumps({"t": "challenge", "n": NONCE}))
                    self.auths.append(json.loads(await ws.recv()))
                    await ws.close(4008, "cloned")
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
            relay = Closer()
            host, snap = self.run_relay_loop(self.st, relay, until=lambda r, h: len(r.conns) >= 2, timeout=2.0)
        self.assertGreaterEqual(len(relay.conns), 2)
        self.assertIsNone(snap["duplicate"])

    def test_duplicate_close_backs_off_long(self):
        """Relay close 4008: another computer holds this identity — no 1 s takeback, status says so."""
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
            relay = FakeRelay(close_with=4008)
            host, snap = self.run_relay_loop(self.st, relay, until=lambda r, h: len(r.conns) >= 2, timeout=1.5)
        self.assertEqual(len(relay.conns), 1, "a 4008 must not be retried within seconds")
        self.assertIsInstance(snap["duplicate"], dict)
        self.assertEqual(host.relay_last["why"], "duplicate")


class Doctor(Base):
    def test_cloned_serve_is_fail_with_repair_command(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        with patch.object(doctor, "_serve_status", lambda st: {"ok": True, "relay_up": False, "relay_state": "cloned"}):
            status, summary, hint = doctor._host_leg(self.st, "ws://127.0.0.1:9")
        self.assertEqual(status, doctor.FAIL)
        self.assertIn("复制", summary)
        self.assertIn("agentj pair --new-host", hint)

    def test_cloned_without_serve_is_fail(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        with on_machine(ID_B), patch.object(doctor, "_serve_status", lambda st: None), \
                patch.object(doctor, "probe_host_leg", lambda *a, **k: self.fail("a copy must not probe (it would replace)")):
            status, summary, hint = doctor._host_leg(cp, "ws://127.0.0.1:9")
        self.assertEqual(status, doctor.FAIL)
        self.assertIn("agentj pair --new-host", hint)

    def test_duplicate_is_fail(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        res = {"ok": True, "relay_up": False, "relay_state": "reconnecting", "relay_duplicate": {"at": int(time.time()), "count": 1}}
        with on_machine(ID_A), patch.object(doctor, "_serve_status", lambda st: res):
            status, summary, hint = doctor._host_leg(self.st, "ws://127.0.0.1:9")
        self.assertEqual(status, doctor.FAIL)
        self.assertIn("另一台 Agent J 主机", summary)

    def test_serve_row_names_the_copy_even_when_the_relay_row_fails(self):
        """The live repro showed the host leg skipped behind a failing relay row: the serve row must say it itself."""
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        with patch.object(doctor.names, "ctl_call", lambda *a, **k: {"ok": True, "relay_up": False, "relay_state": "cloned"}):
            row = doctor.check_serve(cp)
        self.assertEqual(row["status"] if "status" in row else row.get("level"), doctor.FAIL, row)
        self.assertIn("agentj pair --new-host", json.dumps(row, ensure_ascii=False))
        with on_machine(ID_B), patch.object(doctor.names, "ctl_call", lambda *a, **k: None):
            row = doctor.check_serve(cp)
        self.assertIn("agentj pair --new-host", json.dumps(row, ensure_ascii=False))

    def test_same_computer_up_is_ok(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
            with patch.object(doctor, "_serve_status", lambda st: {"ok": True, "relay_up": True, "relay_state": "up"}):
                self.assertEqual(doctor._host_leg(self.st, "ws://127.0.0.1:9")[0], doctor.OK)


class ClonedServe(Base):
    def test_cloned_server_answers_status_and_refuses_the_rest(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()

        async def go():
            relay = FakeRelay(caps=True)
            async with ws_serve(relay.handler, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                cfg = cp.config()
                cfg["relay"] = f"ws://127.0.0.1:{port}"
                cp.config_path.write_text(json.dumps(cfg))
                stop = asyncio.Event()
                task = asyncio.create_task(clone_guard.serve_cloned(cp, clone_guard.check(cp), events="quiet", stopping=stop))
                for _ in range(100):
                    if cp.sock_path.exists() and relay.auths:
                        break
                    await asyncio.sleep(0.02)

                async def ask(req):
                    r, w = await asyncio.open_unix_connection(str(cp.sock_path))
                    w.write((json.dumps(req) + "\n").encode())
                    await w.drain()
                    line = await r.readline()
                    w.close()
                    return json.loads(line)
                st_res, pair_res = await ask({"cmd": "status"}), await ask({"cmd": "pair_start"})
                stop.set()
                await asyncio.wait_for(task, 5)
                return st_res, pair_res, relay
        with on_machine(ID_B), contextlib.redirect_stdout(io.StringIO()):
            st_res, pair_res, relay = asyncio.run(go())
        self.assertEqual(st_res["relay_state"], "cloned")
        self.assertIs(st_res["relay_up"], False)
        self.assertIs(pair_res["ok"], False)
        self.assertEqual([a.get("mode") for a in relay.auths], ["cloned"])


class NewHost(Base):
    def _args(self, **kw):
        return types.SimpleNamespace(new_host=True, yes=True, check=False, json=False, no_qr=False, link=False, **kw)

    def test_new_host_on_the_copy(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        old_ch = cp.config()["channel"]
        (cp.root / "devices.json").write_text('{"dev1": {}}')
        with on_machine(ID_B):
            res = clone_guard.new_host(cp)
            self.assertEqual(clone_guard.check(cp)["state"], "ok")
        new = State(cp.root)
        self.assertNotEqual(new.config()["channel"], old_ch)
        self.assertEqual(new.config()["relay"], "ws://127.0.0.1:9")
        self.assertEqual(json.loads(new.devices_path.read_text()), {})
        arch = pathlib.Path(res["archive"])
        self.assertTrue(arch.is_dir() and arch.parent == cp.root)       # security F1: inside the new state root …
        from agentj import fence
        self.assertEqual(fence.host_write_refusal(new, str(arch / "host_ed25519.key"), home=str(self.home)), "guarded")
        g = fence.guard_parts(new, str(self.home))
        self.assertTrue(str(arch).startswith(g["root"] + os.sep))            # … which the Agent's fence hides whole
        self.assertFalse(str(arch).startswith(g["perm"]))
        self.assertEqual([p.name for p in self.home.iterdir() if ".copied-" in p.name], [])
        self.assertEqual(json.loads((arch / "config.json").read_text())["channel"], old_ch)   # nothing deleted
        self.assertEqual(oct(arch.stat().st_mode & 0o777), "0o700")
        self.assertEqual(json.loads((cp.root / "machine.json").read_text())["how"], "new_host")
        with on_machine(ID_A):                                        # the original keeps its identity
            self.assertEqual(clone_guard.check(self.st)["state"], "ok")
            self.assertEqual(self.st.config()["channel"], old_ch)

    def assert_nothing_outside_the_root(self, cp):
        """security r2 N1: the copied identity is never anywhere the Agent's fence does not hide."""
        from agentj import fence
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["copied", "state"])
        g = fence.guard_parts(State(cp.root), str(self.home))
        for f in self.home.rglob("host_ed25519.key"):
            self.assertTrue(str(f).startswith(g["root"] + os.sep) or str(f).startswith(str(self.st.root) + os.sep), f)

    def test_new_host_disk_full_keeps_the_copy_inside_the_root(self):
        """security r2 N1: a write failure (ENOSPC / EIO / Ctrl-C) half-way never leaves the copied keys beside the root."""
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        old_ch = cp.config()["channel"]
        key = (cp.root / "host_ed25519.key").read_bytes()
        for exc in (OSError(28, "No space left on device"), KeyboardInterrupt()):
            def boom(st, how, cur=None, _e=exc):
                if how == "init":
                    raise _e
                return real(st, how, cur)
            real = clone_guard.record
            with on_machine(ID_B), patch.object(clone_guard, "record", boom), self.assertRaises(type(exc)):
                clone_guard.new_host(cp)
            self.assert_nothing_outside_the_root(cp)
            self.assertEqual(State(cp.root).config()["channel"], old_ch)          # rolled back to the copy, as it was
            self.assertEqual((cp.root / "host_ed25519.key").read_bytes(), key)
            self.assertEqual([p.name for p in cp.root.iterdir() if p.name.startswith(clone_guard.ARCHIVE)], [])
            with on_machine(ID_B):
                self.assertEqual(clone_guard.check(cp, record_missing=False)["state"], "cloned")   # and can retry
        with on_machine(ID_B):
            clone_guard.new_host(cp)
        self.assert_nothing_outside_the_root(cp)
        self.assertNotEqual(State(cp.root).config()["channel"], old_ch)

    def test_new_host_move_failure_deletes_nothing(self):
        """security r3 N5: a move that fails half-way (EBUSY mount point, EACCES root-owned dir, Ctrl-C) restores the copy
        byte for byte; nothing not made by the failed init is ever deleted."""
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        (cp.root / "accounts" / "codex").mkdir(parents=True)
        (cp.root / "accounts" / "codex" / "auth.json").write_text("{}")
        (cp.root / "approver.json").write_text('{"h": 1}')

        def snap():
            return {str(p.relative_to(cp.root)): (p.read_bytes() if p.is_file() else None) for p in sorted(cp.root.rglob("*"))}
        before = snap()
        n = len(list(cp.root.iterdir()))
        real = os.replace
        for k in (1, n // 2, n):
            for exc in (OSError(16, "Device or resource busy"), KeyboardInterrupt()):
                calls = []

                def flaky(src, dst, _k=k, _e=exc):
                    if str(src).startswith(str(cp.root) + os.sep) and str(dst).startswith(str(cp.root / clone_guard.ARCHIVE)):
                        calls.append(src)
                        if len(calls) == _k:
                            raise _e
                    return real(src, dst)
                with on_machine(ID_B), patch.object(clone_guard.os, "replace", flaky), self.assertRaises(type(exc)):
                    clone_guard.new_host(cp)
                self.assertEqual(snap(), before, f"k={k} {exc!r}")
                self.assert_nothing_outside_the_root(cp)

    def test_cli_failure_never_starts_the_service_on_a_half_state(self):
        """security r2 N1: after a failed --new-host the service is restarted only on the untouched copy (it stays cloned)."""
        from agentj import cli, names, service
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        started = []

        def boom(st):
            raise OSError(28, "No space left on device")
        with on_machine(ID_B), patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(cp.root)}), \
                patch.object(service, "status", lambda: {"installed": True}), patch.object(service, "stop", lambda *a: None), \
                patch.object(service, "start", lambda *a: started.append(State(cp.root).config()["channel"])), \
                patch.object(names, "ctl_call", lambda *a, **k: None), patch.object(clone_guard, "new_host", boom):
            with self.assertRaises(SystemExit):
                cli._pair_new_host(self._args())
            self.assertEqual(clone_guard.check(cp, record_missing=False)["state"], "cloned")
        self.assert_nothing_outside_the_root(cp)

    def test_new_host_refused_on_the_original(self):
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
            before = self.st.config()["channel"]
            with self.assertRaises(clone_guard.NotCloned):
                clone_guard.new_host(self.st)
        self.assertEqual(self.st.config()["channel"], before)
        self.assertEqual([p.name for p in self.home.iterdir()], ["state"])

    def test_cli_new_host_refuses_while_agent_j_still_runs(self):
        """security F3: a still-running serve / watchdog on the copied state → nothing moves."""
        from agentj import cli, names, service
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        ch = cp.config()["channel"]
        with on_machine(ID_B), patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(cp.root)}), \
                patch.object(service, "status", lambda: {"installed": False}), \
                patch.object(names, "ctl_call", lambda *a, **k: {"ok": True, "relay_state": "cloned"}):
            with self.assertRaises(SystemExit) as e:
                cli._pair_new_host(self._args())
        self.assertIn("还在运行", str(e.exception.code))
        self.assertEqual(State(cp.root).config()["channel"], ch)

    def test_cli_pair_new_host_flag_exists(self):
        from agentj import cli
        out = subprocess.run([sys.executable, "-c", "import sys; from agentj import cli; sys.argv=['agentj','pair','--help']; cli.main()"],
                             cwd=str(HERE.parent), capture_output=True, text=True, timeout=60,
                             env={**os.environ, "HOME": str(self.home), "AGENTJ_STATE_DIR": str(self.home / "none")})
        self.assertIn("--new-host", out.stdout)
        self.assertTrue(hasattr(cli, "cmd_pair"))


class Watchdog(Base):
    def test_watchdog_never_takes_over_on_a_copy(self):
        from agentj import rescue_watchdog
        with on_machine(ID_A):
            self.st.init(relay="ws://127.0.0.1:9")
        cp = self.copy_to_other_computer()
        with on_machine(ID_B):
            w = rescue_watchdog.Watchdog(cp, poll=0.01, probe_fn=lambda: "down", stopped_fn=lambda: False, load_fn=None)
            started = []
            w.relay_loop = lambda: started.append(1) or _noop()

            async def go():
                t = asyncio.create_task(w.run())
                await asyncio.sleep(0.3)
                w.stopping.set()
                await asyncio.wait_for(t, 5)
            asyncio.run(go())
        self.assertEqual(started, [], "the rescue watchdog of a copy must not open the host link")

    def test_watchdog_never_takes_over_with_a_replaced_identity(self):
        """security F3: after `--new-host` moved the state, a watchdog still holding the old key never takes over."""
        from agentj import rescue_watchdog
        with on_machine(ID_B):
            self.st.init(relay="ws://127.0.0.1:9")
            w = rescue_watchdog.Watchdog(self.st, poll=0.01, probe_fn=lambda: "down", stopped_fn=lambda: False, load_fn=None)
            cfg = self.st.config()
            cfg["channel"] = "X" * 22                     # the directory now belongs to another identity
            self.st.config_path.write_text(json.dumps(cfg))
            self.assertTrue(w._cloned())
            self.st.config_path.unlink()                  # security r2 N2: no readable identity → nothing to rescue
            self.assertTrue(w._cloned())



class MoveGuidance(unittest.TestCase):
    """st_4RaO ② (净海): after Migration Assistant the owner is told what to do on the OLD computer — `agentj service
    uninstall` there, or 「转移席位到另一台 Agent J 主机」 — on every surface: the host notice, doctor and pair refusal."""

    def test_notice_names_both_ways_to_retire_the_original(self):
        zh, en = clone_guard.TEXT
        for needle in ("迁移助理", "agentj pair --new-host", "agentj service uninstall", "「转移席位到另一台 Agent J 主机」"):
            self.assertIn(needle, zh)
        for needle in ("Migration Assistant", "agentj pair --new-host", "agentj service uninstall",
                       "Move this seat to another Agent J host"):
            self.assertIn(needle, en)

    def test_doctor_hint_names_both_ways_to_retire_the_original(self):
        hint = doctor._clone_row(None, {"relay_state": "cloned"})[2]
        for needle in ("agentj pair --new-host", "agentj service uninstall", "转移席位到另一台 Agent J 主机",
                       "Move this seat to another Agent J host"):
            self.assertIn(needle, hint)


if __name__ == "__main__":
    unittest.main()
