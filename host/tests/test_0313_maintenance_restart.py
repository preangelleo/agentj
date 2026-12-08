"""Shared idle gate. All manager commands are stand-ins."""
import _hermetic  # noqa: F401,I001

import asyncio
import os
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import __version__, restart_gate, service, service_recovery, update
from agentj.state import State


class IdleGate(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="aj-0313-maint-")
        self.addCleanup(tmp.cleanup)
        self.st = State(Path(tmp.name))
        self.st.init()

    def test_busy_or_unknown_worker_does_not_apply_restart(self):
        for result in ("timeout", "handoff_unknown"):
            with self.subTest(result=result), patch.object(service_recovery, "time"), patch.object(
                service_recovery, "record"
            ) as record, patch.object(service_recovery, "cleanup_job"):
                with patch.object(service, "install") as install:
                    self.assertEqual(service_recovery.run(self.st, __version__, ready=lambda _: result), 1)
                install.assert_not_called()
                self.assertFalse((self.st.root / update.UPGRADED).exists())
                self.assertEqual(record.call_args.args[3], "maintenance_busy")

    def test_active_manager_with_missing_socket_is_not_idle(self):
        result = service_recovery.wait_ready(
            self.st, limit=0, ctl=lambda *_: None, purpose=restart_gate.PURPOSE,
            manager_status=lambda: {"active": "active"},
        )
        self.assertEqual(result, "timeout")

    def test_polls_maintenance_until_the_turn_finishes(self):
        states = iter([False, True])
        calls = []

        def ctl(st, message, timeout):
            calls.append(message)
            return {"ok": True, "ready": next(states), "purpose": "maintenance"}

        self.assertEqual(service_recovery.wait_ready(
            self.st, limit=1, poll=0, ctl=ctl, purpose=restart_gate.PURPOSE,
        ), "idle")
        self.assertEqual(calls, [{"cmd": "upgrade_ready", "purpose": "maintenance"}] * 2)

    def test_legacy_readiness_rejects_stale_idle_and_never_requests_exemptions(self):
        calls = []

        def call(message):
            calls.append(message)
            if message["cmd"] == "status":
                return {"ok": True, "agent_status": "working", "asks": 0, "task_running": None}
            return {"ok": True, "ready": True}

        self.assertFalse(restart_gate.readiness(call))
        self.assertEqual(calls, [{"cmd": "upgrade_ready", "purpose": "maintenance"}, {"cmd": "status"}])

    def test_install_rechecks_after_daemon_reload_and_defers_restart(self):
        manager_calls = []

        def manager(*args, **kwargs):
            manager_calls.append(args)
            return CompletedProcess(args, 0, "", "")

        with patch.object(service, "platform", return_value="linux"), patch.object(
            service, "unit_dir", return_value=str(self.st.root)
        ), patch.object(service, "prepare_binary_env", return_value=({}, [])), patch.object(
            service, "previous_binary_selection", return_value={}
        ), patch.object(service, "remove_legacy"), patch.object(service, "_systemctl", side_effect=manager), patch.object(
            service_recovery, "require_maintenance", side_effect=["idle", service.ServiceError("maintenance_busy")]
        ):
            with self.assertRaisesRegex(service.ServiceError, "maintenance_busy"):
                service.install(self.st)
        self.assertIn(("daemon-reload",), manager_calls)
        self.assertFalse(any(call[0] == "restart" for call in manager_calls))

    def test_manager_child_killed_during_restart_closes_admission_and_checks_generation(self):
        from agentj import auto_update, ctl_auth, names
        from agentj.serve import Host

        host = SimpleNamespace(estop={}, stopping=asyncio.Event(), _agent_pids=set)
        unit = "agentj-fixture.service"
        with patch.object(service, "name", return_value="agentj-fixture"), patch.object(
            service_recovery.Path, "read_text", return_value="0::/user.slice/" + unit
        ), patch.object(ctl_auth, "refusal", return_value=None), patch.object(
            auto_update, "maintenance_ready", return_value=True
        ), patch.object(service, "_systemctl", return_value=CompletedProcess([], -15)) as manager:
            self.assertIsNone(service_recovery.issue_systemd_maintenance(host, 42, os.getuid()))
            manager.assert_called_once_with("--no-block", "restart", unit, timeout=5)
            self.assertTrue(Host.stopped(host))
            self.assertTrue(host.stopping.is_set())

        with patch.object(names, "ctl_call", return_value={"purpose": "maintenance", "scheduled": None}), patch.object(
            service, "_systemctl", side_effect=[CompletedProcess([], 0, "42\n"), CompletedProcess([], 0, "43\n")]
        ) as manager:
            service_recovery.restart_systemd(self.st, unit)
            self.assertEqual(manager.call_count, 2)
            self.assertTrue(all(call.args[0] == "show" for call in manager.call_args_list))

    def test_native_work_scope_schedules_its_own_install_outside_the_turn(self):
        with patch.object(service, "platform", return_value="linux"):
            self.assertTrue(service.needs_deferred_install("0::/user.slice/app.slice/agentj-work-129.scope"))
            self.assertTrue(service.needs_deferred_install("0::/user.slice/app.slice/agentj-shared-129.scope"))
            self.assertFalse(service.needs_deferred_install("0::/user.slice/app.slice/other-install.service"))


class LiveControl(unittest.IsolatedAsyncioTestCase):
    async def test_even_an_idle_display_does_not_override_the_native_registry(self):
        from agentj.names import ctl_call
        from agentj.serve import Host

        with TemporaryDirectory(prefix="aj-0313-native-") as root:
            st = State(Path(root))
            st.init()
            host = Host(st, read_stdin=False)
            agent = SimpleNamespace(status="idle", attach_lock=asyncio.Lock(),
                                    _reconnect_busy=lambda: False, _registry_idle=lambda: False)
            host.agent = agent
            server = await asyncio.start_unix_server(host.on_ctl, path=str(st.sock_path))
            async with server:
                request = {"cmd": "upgrade_ready", "purpose": "maintenance"}
                busy = await asyncio.to_thread(ctl_call, st, request)
                self.assertEqual(busy, {"ok": True, "purpose": "maintenance", "ready": False})
                agent._registry_idle = lambda: True
                idle = await asyncio.to_thread(ctl_call, st, request)
                self.assertEqual(idle, {"ok": True, "purpose": "maintenance", "ready": True})


if __name__ == "__main__":
    unittest.main()
