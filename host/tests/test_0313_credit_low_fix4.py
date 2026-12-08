"""The independent inspector's 0.31.3 LaunchAgent reload regression."""
import asyncio
import os
import plistlib
import subprocess
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import accounts, claude_auth, service, service_recovery, wire
import test_0313_credit_low_fix3 as prior
from test_p57_passkey import Authenticator, pk_record


class LaunchAgentRestart(unittest.IsolatedAsyncioTestCase):
    setUp = prior.LaunchAgentOverride.setUp
    launchctl = prior.LaunchAgentOverride.launchctl
    install_plist = prior.LaunchAgentOverride.install_plist

    async def _approve_repair(self, authenticator, view):
        offer = view["claude"]["items"][0]["launchd_repair"]
        signed = authenticator.assert_(wire.unb64u(offer["challenge"]), b"", flags=0x05, nonce=b"")
        return await accounts.phone(self.host, self.remote, "acct_use", {
            "harness": "claude", "id": prior.SLOT, "repair_launchd": True,
            "fa": {key: signed[key] for key in ("id", "cd", "ad", "sig")},
        })

    async def _account_view(self):
        return (await accounts.phone(self.host, self.remote, "acct_get", {}))["view"]

    async def _restart_fixture(self, *, busy=False):
        original = self.install_plist(plistlib.FMT_BINARY)
        names = (prior.KEY, prior.BEARER)
        os.environ.update({name: original["EnvironmentVariables"][name] for name in names})
        claude_auth.select_subscription(self.home)
        authenticator = Authenticator()
        jobs, manager_calls, busy_view = {}, [], []
        loaded = True
        elapsed = 0
        loop = asyncio.get_running_loop()

        def launchctl(*args, **kwargs):
            nonlocal loaded
            cmd = args[0]
            if cmd == "getenv":
                return self.launchctl(*args, **kwargs)
            if cmd == "print":
                label = args[1].rsplit("/", 1)[-1]
                if label in jobs:
                    path = service.job_plist_path(label)
                    return subprocess.CompletedProcess(args, 0, f"fixture = {{\n\tpath = {path}\n\tpid = {os.getpid()}\n}}\n", "")
                if loaded and label == service.name():
                    return self.launchctl(*args, **kwargs)
                return subprocess.CompletedProcess(args, 1, "", "")
            if cmd == "bootout":
                if args[1] == f"{service._gui()}/{service.name()}":
                    self.assertFalse(busy and elapsed < 602, "busy service was interrupted")
                    manager_calls.append("host bootout")
                    loaded = False
                else:
                    manager_calls.append("worker cleanup")
            if cmd == "bootstrap":
                if args[2] == str(self.plist):
                    manager_calls.append("host bootstrap")
                    loaded = True
                    self.assertTrue(all(name not in plistlib.loads(self.plist.read_bytes())["EnvironmentVariables"]
                                        for name in names))
                else:
                    manager_calls.append("worker bootstrap")
                    job = plistlib.loads(Path(args[2]).read_bytes())
                    jobs[job["Label"]] = job
            return subprocess.CompletedProcess(args, 0, "", "")

        def clock_sleep(seconds):
            nonlocal elapsed
            elapsed += seconds

        def ctl(_state, request, _timeout):
            # The service is still busy at the final poll of the production 600-second window.
            if busy and elapsed >= 601 and not busy_view:
                self.assertEqual(manager_calls, ["worker bootstrap"])
                busy_view.append(asyncio.run_coroutine_threadsafe(self._account_view(), loop).result(5))
            ready = not busy or elapsed >= 602
            if ready and request.get("job"):
                # The detached worker asks serve to issue bootout at the final idle check.
                launchctl("bootout", f"{service._gui()}/{service.name()}")
            return {"ok": True, "ready": ready, "purpose": request.get("purpose")}

        clock = SimpleNamespace(time=service_recovery.time.time, sleep=clock_sleep, monotonic=lambda: elapsed)
        with (patch.object(type(self.state), "passkey_of_device", return_value=pk_record(authenticator)),
              patch.object(service, "_launchctl", side_effect=launchctl),
              patch.object(service, "job_plist_path", side_effect=lambda label: str(self.home / (label + ".plist")))):
            response = await self._approve_repair(authenticator, await self._account_view())
            self.assertEqual(response, {"ok": True, "restart": "requested"})
            self.assertEqual(manager_calls, ["worker bootstrap"])
            for name in names:
                original["EnvironmentVariables"].pop(name)
            self.assertTrue(plistlib.loads(self.plist.read_bytes()) == original)
            self.assertTrue(self.plist.read_bytes().startswith(b"bplist00"))
            job, = jobs.values()
            self.assertEqual(job["ProgramArguments"][-3:], ["service", "restart", "--launchd-reload-worker"])
            with (patch.dict(os.environ, job["EnvironmentVariables"]),
                  patch.object(service_recovery, "time", clock),
                  patch.object(service_recovery, "wait_ready",
                               partial(service_recovery.wait_ready, ctl=ctl, sleep=clock_sleep))):
                rc = await asyncio.to_thread(service_recovery.launchd_reload_claude_worker, self.state)
            after = await self._account_view()

        self.assertEqual(manager_calls, ["worker bootstrap", "host bootout", "host bootstrap", "worker cleanup"],
                         "the acknowledged repair never reloaded the running host")
        self.assertEqual(rc, 0)
        if busy:
            self.assertGreaterEqual(elapsed, 602)
            during, = busy_view
            self.assertTrue(during.get("claude_launchd_restart_pending"))
            self.assertIn("launchd_repair", during["claude"]["items"][0])
            self.assertFalse(during.get("managed_claude_launchd"))
        self.assertFalse(after.get("claude_launchd_restart_pending"))
        self.assertNotIn("launchd_repair", after["claude"]["items"][0])

    async def test_idle_restart(self):
        await self._restart_fixture()

    async def test_busy_timeout_restart(self):
        await self._restart_fixture(busy=True)

    async def test_retry_after_scheduler_failure_keeps_passkey_gate(self):
        self.install_plist()
        claude_auth.select_subscription(self.home)
        authenticator = Authenticator()
        with (patch.object(type(self.state), "passkey_of_device", return_value=pk_record(authenticator)),
              patch.object(service, "schedule_launchd_claude_restart",
                           side_effect=[service.ServiceError("restart_failed"), None]) as schedule):
            first = await self._approve_repair(authenticator, await self._account_view())
            self.assertEqual(first.get("why"), "restart_failed")
            edited = self.plist.read_bytes()
            view = await self._account_view()
            self.assertTrue(view.get("claude_launchd_restart_pending"))
            self.assertFalse(view.get("managed_claude_launchd"))
            with patch.object(self.host, "_paired_live", return_value=False):
                denied = await self._approve_repair(authenticator, view)
            self.assertEqual(denied.get("why"), "denied")
            schedule.assert_called_once_with(self.state)

            retry = await self._approve_repair(authenticator, await self._account_view())
            self.assertEqual(retry, {"ok": True, "restart": "requested"})
            self.assertEqual(schedule.call_count, 2)
            self.assertEqual(self.plist.read_bytes(), edited)
