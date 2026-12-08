"""The subscription repair boundary edits only the installed Agent J LaunchAgent."""

import asyncio
import json
import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentj import service, service_recovery, state


API = "ANTHROPIC_API_KEY"


class LaunchdClaudeService(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}, clear=True))
        self.enterContext(patch.object(service, "platform", return_value="macos"))
        self.name = service.name()
        self.path = Path(service.plist_path(self.name))
        self.path.parent.mkdir(parents=True)
        self.doc = plistlib.loads(service.plist_bytes(self.name, service.agentj_argv(), {}, str(home / "service.log")))
        self.doc["EnvironmentVariables"].update({API: "test-fixture", "OTHER_SETTING": "present"})
        self.write()

    def write(self):
        self.path.write_bytes(plistlib.dumps(self.doc))

    def test_ownership_and_live_approval_are_rechecked(self):
        source = service.managed_launchd_claude()
        self.assertIn(API, source)
        self.doc["EnvironmentVariables"]["OTHER_SETTING"] = "updated"
        self.write()
        with self.assertRaisesRegex(service.ServiceError, "launchd_override_changed"):
            service.disable_launchd_claude(source)
        self.assertEqual(plistlib.loads(self.path.read_bytes()), self.doc)

        source = service.managed_launchd_claude()
        with self.assertRaisesRegex(service.ServiceError, "launchd_override_changed"):
            service.disable_launchd_claude(source, live=lambda: False)
        self.assertEqual(plistlib.loads(self.path.read_bytes()), self.doc)

        self.path.chmod(0o640)
        self.doc["ProgramArguments"].insert(0, str(service.macapp.exe_path()))
        self.write()
        source = service.managed_launchd_claude()
        self.assertTrue(service.disable_launchd_claude(source, live=lambda: True))
        self.doc["EnvironmentVariables"].pop(API)
        self.assertEqual(plistlib.loads(self.path.read_bytes()), self.doc)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)

    def test_foreign_program_and_symlink_are_never_offered(self):
        source = service.managed_launchd_claude()
        self.doc["Program"] = "/owner/other-launcher"
        self.write()
        self.assertFalse(service.managed_launchd_claude())
        with self.assertRaisesRegex(service.ServiceError, "launchd_override_changed"):
            service.disable_launchd_claude(source)
        self.assertEqual(plistlib.loads(self.path.read_bytes()), self.doc)

        foreign = self.path.with_name("owner.plist")
        self.path.rename(foreign)
        self.path.symlink_to(foreign)
        self.assertFalse(service.managed_launchd_claude())
        with self.assertRaisesRegex(service.ServiceError, "launchd_override_changed"):
            service.disable_launchd_claude(source)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(plistlib.loads(foreign.read_bytes()), self.doc)

    def test_reload_loads_new_file_and_refuses_foreign_loaded_service(self):
        service.disable_launchd_claude(service.managed_launchd_claude())
        commands = []
        loaded_from = "/owner/elsewhere.plist"
        loaded = True

        def launchctl(*args, **_):
            nonlocal loaded
            commands.append(args[0])
            if args[0] == "print":
                # A matching string inside a nested stanza does not identify the loaded definition.
                out = f"\tpath = {loaded_from}\n\tother = {{\n\t\tpath = {self.path}\n\t}}\n"
                return subprocess.CompletedProcess(args, 0 if loaded else 1, out, "")
            if args[0] == "bootout":
                loaded = False
            if args[0] == "bootstrap":
                self.assertEqual(args[2], str(self.path))
                self.assertNotIn(API, plistlib.loads(self.path.read_bytes())["EnvironmentVariables"])
                loaded = True
            return subprocess.CompletedProcess(args, 0, "", "")

        with patch.object(service, "_launchctl", launchctl):
            with self.assertRaisesRegex(service.ServiceError, "launchd_override_changed"):
                service.reload_launchd_claude()
            self.assertEqual(commands, ["print"])
            commands.clear()
            loaded_from = str(self.path)
            service.reload_launchd_claude()
        self.assertEqual(commands, ["print", "bootout", "print", "bootstrap"])

    def test_service_process_proof_requires_current_pid_at_the_top_level(self):
        my_pid = os.getpid()
        status = subprocess.CompletedProcess([], 0, f"\tpath = {self.path}\n\tpid = {my_pid + 1}\n\t\tpid = {my_pid}\n", "")
        with patch.object(service, "_launchctl", return_value=status) as launchctl:
            self.assertFalse(service.launchd_claude_service_process())
            status.stdout = f"\tpath = {self.path}\n\tpid = {my_pid}\n"
            self.assertTrue(service.launchd_claude_service_process())
            self.assertEqual(launchctl.call_args.args, ("print", f"{service._gui()}/{self.name}"))

    def test_accepted_handoff_waits_for_delayed_unload_and_retries_bootstrap(self):
        st = state.State(self.path.parent)
        service.disable_launchd_claude(service.managed_launchd_claude(), st=st)
        snapshot = service.launchd_claude_pending(st.root)["plist"]
        now = 0
        bootstraps = []

        def sleep(seconds):
            nonlocal now
            now += seconds

        def launchctl(*args, **_):
            if args[0] == "print":
                pid = f"\tpid = {os.getpid()}\n" if now == 0 else ""
                return subprocess.CompletedProcess(args, int(now >= 11), f"\tpath = {self.path}\n{pid}", "")
            self.assertEqual(args[0], "bootstrap")
            self.assertGreaterEqual(now, 11)
            bootstraps.append(now)
            if len(bootstraps) == 1:
                raise subprocess.TimeoutExpired(args, 5)
            return subprocess.CompletedProcess(args, int(len(bootstraps) < 3), "", "")

        handoff = Mock(return_value="idle")
        with (patch.object(service, "_launchctl", side_effect=launchctl),
              patch.object(service, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))):
            self.assertTrue(service.reload_launchd_claude(snapshot=snapshot, handoff=handoff))
        handoff.assert_called_once_with()
        self.assertEqual(len(bootstraps), 3)

    def test_detached_worker_waits_for_idle_and_cleans_its_job(self):
        st = state.State(self.path.parent)
        self.assertTrue(service.disable_launchd_claude(service.managed_launchd_claude(), st=st))
        label = "net.agentj.recovery." + "0" * 32
        rec = service.launchd_claude_pending(st.root)
        rec["job"] = label
        st.write_private(service._claude_restart_path(st.root), json.dumps(rec).encode())
        self.enterContext(patch.dict(os.environ, {"AGENTJ_JOB_LABEL": label}))
        self.enterContext(patch.object(service_recovery.time, "sleep"))
        with (patch.object(service, "launchd_claude_worker_registered", return_value=True),
              patch.object(service_recovery, "wait_ready", side_effect=["timeout", "idle"]) as ready,
              patch.object(service_recovery, "cleanup_job") as cleanup,
              patch.object(service, "reload_launchd_claude", return_value=True) as reload):
            self.assertEqual(service_recovery.launchd_reload_claude_worker(st), 0)
            reload.assert_called_once()
        self.assertEqual(ready.call_count, 2)
        cleanup.assert_called_once_with(st)
        self.assertIsNone(service.launchd_claude_pending(st.root))

    def test_host_rechecks_busy_after_worker_identity_io(self):
        async def run():
            st = state.State(self.path.parent)
            self.assertTrue(service.disable_launchd_claude(service.managed_launchd_claude(), st=st))
            label = "net.agentj.recovery." + "0" * 32
            rec = service.launchd_claude_pending(st.root)
            rec["job"] = label
            st.write_private(service._claude_restart_path(st.root), json.dumps(rec).encode())
            host = SimpleNamespace(st=st, stopped=lambda: False, stopping=asyncio.Event(), turn_lock=asyncio.Lock(),
                                   agent=None, scheduler=SimpleNamespace(waiting=[]), term_desk=SimpleNamespace(term=None, opening=None),
                                   _bg=lambda coro, _: asyncio.create_task(coro))
            with (patch.object(service, "launchd_claude_service_process", return_value=True),
                  patch.object(service, "launchd_claude_worker_registered", return_value=False) as worker,
                  patch.object(service, "issue_launchd_claude_bootout") as bootout,
                  patch("agentj.auto_update.busy", side_effect=lambda h: bool(h.agent))):
                self.assertFalse(await service_recovery.launchd_claude_readiness(host, label, os.getpid(), os.getuid()))
                bootout.assert_not_called()

                def work_arrives(*_):
                    host.agent = object()
                    return True

                worker.side_effect = work_arrives
                self.assertFalse(await service_recovery.launchd_claude_readiness(host, label, os.getpid(), os.getuid()))
                bootout.assert_not_called()
                self.assertFalse(host.stopping.is_set())

                worker.side_effect = None
                worker.return_value = True
                host.agent = None
                host.auth_rescue = SimpleNamespace(_busy=lambda: True)
                self.assertFalse(await service_recovery.launchd_claude_readiness(host, label, os.getpid(), os.getuid()))
                bootout.assert_not_called()

                host.auth_rescue = SimpleNamespace(_busy=lambda: False)
                bootout.return_value.wait.return_value = 0
                self.assertTrue(await service_recovery.launchd_claude_readiness(host, label, os.getpid(), os.getuid()))
                bootout.assert_called_once_with()
                self.assertEqual(host._claude_launchd_handoff[0], label)

        asyncio.run(run())
