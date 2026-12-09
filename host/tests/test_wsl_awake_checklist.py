"""WSL AC-policy readback and the owner's signed checklist fallback."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import subprocess
import tempfile
import unittest
from unittest import mock

from agentj import first_run, keep_awake, serve
from test_l1 import Phone, _host, _state
from test_p115 import sign

CONFIRM = "confirm_windows_awake"
READ = ["/mnt/c/Windows/System32/powercfg.exe", "/qh", "SCHEME_CURRENT"]


def powercfg(*, standby=0, hibernate=0, lid=0, include_lid=True, encoding="utf-8"):
    """Localized text, including nonzero DC values and range metadata before AC/DC."""
    def setting(guid, ac, metadata):
        return (f"    GUID de configuración: {guid} (Ajuste)\r\n" + metadata
                + f"      Índice CA actual: 0x{ac:08x}\r\n"
                + "      Índice CC actual: 0x00000009\r\n")
    limits = ("      Mínimo: 0x00000000\r\n"
              "      Máximo: 0xffffffff\r\n"
              "      Incremento: 0x00000001\r\n"
              "      Unidades: segundos\r\n")
    output = ("GUID de plan: 381b4222-f694-41f0-9685-ff5bb260df2e (Equilibrado)\r\n"
              "  GUID de subgrupo: 238c9fa8-0aad-41ed-83f4-97be242c8f20 (Suspender)\r\n")
    output += setting("29f6c1db-86da-48c5-9fdb-f2b67b1f44da", standby, limits)
    output += setting("9d7815a6-7ee4-497e-8888-515a05f02364", hibernate, limits)
    output += "  GUID de subgrupo: 4f971e89-eebd-4455-a8de-9e59040e7347 (Botones)\r\n"
    if include_lid:
        output += setting("5CA83367-6E45-459F-A27B-476B1D01C936", lid, "      Opción: 000\r\n")
    return subprocess.CompletedProcess(READ, 0, output.encode(encoding), b"")


def awake(snap):
    return next(row for row in snap["items"] if row["id"] == "awake")


class WindowsAwake(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = _state(tmp.name)
        self.enterContext(mock.patch.object(keep_awake, "system", return_value="wsl"))
        real_probe = first_run.probe

        def probe(st, item, ctx):
            return real_probe(st, item, ctx) if item in ("awake", "exit") else ("verified", None)

        self.enterContext(mock.patch.object(first_run, "probe", side_effect=probe))

    def test_readback_verifies_and_unblocks_exit(self):
        with mock.patch.object(keep_awake.subprocess, "run", return_value=powercfg(encoding="utf-16")) as query:
            snap = first_run.resume(self.st)
            self.assertEqual((awake(snap)["state"], awake(snap).get("source")), ("verified", "host_readback"))
            self.assertIsNone(awake(snap)["explain"])
            self.assertEqual(snap["blocking"], ["exit"])
            self.assertEqual(snap["current"], "exit")
            query.assert_called_once_with(READ, capture_output=True, timeout=3, stdin=subprocess.DEVNULL)
            first_run.mark(self.st, "exit", "start_exit", snap["revision"], "exit-ref")
            snap = first_run.phone_round_trip(self.st, "phone", "cellular")
            self.assertTrue(snap["remote_ready"])

    def test_missing_interop_offers_a_signed_owner_confirmation_and_exit(self):
        sent = []
        phone = Phone(self.st, "网页 · iOS Safari")
        host = _host(self.st, sent)
        session = serve.Session(cid=11, state="ready", device=phone.did, name="网页 · iOS Safari", pub=phone.pub)
        host.sessions[11] = session

        async def flow():
            snap = first_run.resume(self.st, host.setup_serve())
            self.assertEqual(awake(snap)["explain"]["next"], ["check", CONFIRM])
            self.assertIn("awake", snap["blocking"])
            target = {"item": "awake", "choice": CONFIRM, "rev": snap["revision"]}
            await host._app(session, {"t": "setup_mark", "r": "unsigned", **target})
            self.assertIn("awake", first_run.status_(self.st)["blocking"])
            signed = sign(phone, target, {"t": "setup_mark", "r": "signed"})
            await host._app(session, signed)
            await asyncio.sleep(0)
            snap = first_run.check(self.st, ["awake"])
            row = awake(snap)
            self.assertEqual((row["state"], row.get("source")), ("verified", "owner_confirmed"))
            self.assertEqual(snap["blocking"], ["exit"])
            self.assertTrue(any(m.get("r") == "signed" and m.get("ok") is True for _, m in sent))
            self.assertEqual(first_run.read(self.st)["items"]["awake"]["owner_decision_ref"],
                             signed["n"])
            target = {"item": "exit", "choice": "start_exit", "rev": snap["revision"]}
            await host._app(session, sign(phone, target, {"t": "setup_mark", "r": "exit"}))
            await host._app(session, {"t": "setup_get", "r": "net", "net": "cellular"})
            await host._setup_round_trip(session)
            self.assertTrue(first_run.status_(self.st)["remote_ready"])

        # Keep journal and existing signed-control audit checks real.
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=FileNotFoundError):
            asyncio.run(flow())
        log = [json.loads(line) for line in self.st.controls_path.read_text().splitlines()]
        self.assertTrue(any(c.get("action") == "setup_mark" and c.get("result") == "ok" for c in log))

    def test_known_nonzero_ac_never_offers_or_accepts_manual_verification(self):
        for policy in (powercfg(standby=600), powercfg(hibernate=30), powercfg(lid=1),
                       powercfg(standby=600, include_lid=False)):
            with self.subTest(policy=policy.stdout), mock.patch.object(keep_awake.subprocess, "run", return_value=policy):
                snap = first_run.resume(self.st)
                row = awake(snap)
                self.assertEqual((row["state"], row["reason"], row["explain"]["next"]),
                                 ("waiting_local", "windows_sleep_enabled", ["check"]))
                first_run.mark(self.st, "awake", CONFIRM, snap["revision"], "stale-card-ref")
                self.assertIn("awake", first_run.status_(self.st)["blocking"])

    def test_existing_windows_host_journal_is_rechecked_in_place(self):
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=FileNotFoundError):
            first_run.resume(self.st)
        rec = first_run.read(self.st)
        rec["items"]["awake"].update(state="waiting_local", reason="windows_host")
        first_run._save(self.st, rec)
        with mock.patch.object(keep_awake.subprocess, "run", return_value=powercfg()):
            snap = first_run.check(self.st, ["awake"])
        self.assertEqual(awake(snap).get("source"), "host_readback")
        self.assertEqual(snap["blocking"], ["exit"])

    def test_stale_confirmation_prefers_automatic_readback_at_the_same_revision(self):
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=FileNotFoundError):
            snap = first_run.resume(self.st)
        self.assertIn(CONFIRM, awake(snap)["explain"]["next"])
        with mock.patch.object(keep_awake.subprocess, "run", return_value=powercfg()):
            snap = first_run.mark(self.st, "awake", CONFIRM, snap["revision"], "owner-ref")
        self.assertEqual(awake(snap).get("source"), "host_readback")
        self.assertIsNone(first_run.read(self.st)["items"]["awake"]["owner_decision_ref"])

    def test_custom_mount_root_still_prefers_automatic_readback(self):
        map_cmd = ["/usr/bin/wslpath", "-u", r"C:\Windows\System32\powercfg.exe"]
        mapped = "/windows/c/Windows/System32/powercfg.exe"
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=[
                FileNotFoundError(), subprocess.CompletedProcess(map_cmd, 0, mapped.encode() + b"\n"), powercfg()]) as calls:
            self.assertEqual(awake(first_run.resume(self.st)).get("source"), "host_readback")
        self.assertEqual([call.args[0] for call in calls.call_args_list], [READ, map_cmd, [mapped, *READ[1:]]])

    def test_incomplete_or_timed_out_readback_offers_fallback(self):
        for policy in (powercfg(include_lid=False), subprocess.CompletedProcess(READ, 1, b"", b"")):
            with mock.patch.object(keep_awake.subprocess, "run", return_value=policy):
                self.assertIn(CONFIRM, awake(first_run.resume(self.st))["explain"]["next"])
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=subprocess.TimeoutExpired(READ, 3)):
            self.assertIn(CONFIRM, awake(first_run.check(self.st, ["awake"]))["explain"]["next"])

    def test_owner_confirmation_expires_and_is_replaced_by_new_evidence(self):
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=OSError), \
                mock.patch.object(first_run, "_now", return_value=100):
            snap = first_run.resume(self.st)
            first_run.mark(self.st, "awake", CONFIRM, snap["revision"], "owner-ref")
            expires = first_run.read(self.st)["items"]["awake"]["expires_at"]
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=OSError), \
                mock.patch.object(first_run, "_now", return_value=expires - 1):
            self.assertEqual(awake(first_run.check(self.st, ["awake"])).get("source"), "owner_confirmed")
            self.assertEqual(first_run.read(self.st)["items"]["awake"]["expires_at"], expires)
        with mock.patch.object(keep_awake.subprocess, "run", side_effect=OSError), \
                mock.patch.object(first_run, "_now", return_value=expires):
            snap = first_run.check(self.st, ["awake"])
            self.assertIn(CONFIRM, awake(snap)["explain"]["next"])
            first_run.mark(self.st, "awake", CONFIRM, snap["revision"], "second-ref")
        with mock.patch.object(keep_awake.subprocess, "run", return_value=powercfg()):
            self.assertEqual(awake(first_run.check(self.st, ["awake"])).get("source"), "host_readback")
        with mock.patch.object(keep_awake.subprocess, "run", return_value=powercfg(lid=1)):
            self.assertIn("awake", first_run.check(self.st, ["awake"])["blocking"])

    def test_on_and_off_never_write_windows_settings(self):
        with mock.patch.object(keep_awake.subprocess, "run", return_value=powercfg()) as query:
            for action in ("on", "off"):
                self.assertTrue(keep_awake.execute(action, st=self.st, lid=True)["guidance_only"])
        self.assertTrue(all(call.args[0] == READ for call in query.call_args_list))
        self.assertFalse((self.st.root / "keep-awake.json").exists())


class NativeAwake(unittest.TestCase):
    def test_native_linux_macos_use_their_existing_readbacks(self):
        def read(argv):
            if argv[0] == "/usr/bin/pmset":
                return 0, "AC Power:\n sleep 0\n" if "custom" in argv else "", ""
            return 0, "masked" if argv[1] == "is-enabled" else "", ""

        with tempfile.TemporaryDirectory() as tmp:
            st = _state(tmp)
            for system in ("linux", "macos"):
                with self.subTest(system=system), mock.patch.object(keep_awake, "system", return_value=system), \
                        mock.patch.object(keep_awake, "read", side_effect=read), \
                        mock.patch.object(keep_awake.subprocess, "run") as interop:
                    row = first_run.probe(st, "awake", {"system": system})
                    self.assertEqual(row, ("verified", None))
                    first_run._save(st, first_run._blank(st))
                    with self.assertRaises(first_run.SetupError):
                        first_run.mark(st, "awake", CONFIRM, 1, "native")
                    interop.assert_not_called()
