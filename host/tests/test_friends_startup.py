"""Friends must survive delayed reply recovery without admitting early ingress."""
import _hermetic  # noqa: F401
import asyncio
import json
import tempfile
import time
import unittest
from unittest.mock import patch

from agentj import diskq, doctor, peer_service
from agentj.peer_service import PeerService
from test_p71_peer_service import FakeHost, FakeNet, FakeSessions, cli_env, run_cli


class Startup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.host = FakeHost(tmp.name)
        self.svc = PeerService(self.host, sessions=FakeSessions(), net_factory=FakeNet)
        self.addAsyncCleanup(self.svc.stop)

    async def test_timeout_then_drain_starts_once_without_replaying(self):
        svc = self.svc
        release = asyncio.Event()
        entered = asyncio.Event()

        async def flush():
            if not entered.is_set():
                entered.set()
                return False
            await release.wait()
            return True

        with patch.object(diskq, "aflush", side_effect=flush), \
                patch.object(svc.guards, "recover_replies", wraps=svc.guards.recover_replies) as recover, \
                patch.object(svc, "_start_sock", wraps=svc._start_sock) as bind:
            await asyncio.wait_for(svc.start(), 2)
            self.assertEqual(svc.status_view()["state"], "recovering")
            await svc.apply()
            self.assertEqual(svc.state, "recovering")
            self.assertIsNone(svc.net)
            self.assertFalse(svc.sock_path.exists())
            self.assertIsNone(svc.house)
            release.set()
            await asyncio.wait_for(asyncio.shield(svc._recovery), 2)
            recover.assert_called_once_with()
            bind.assert_awaited_once_with()
            self.assertIsNotNone(svc.house)
            self.assertTrue(svc.sock_path.is_socket())
        r = await asyncio.to_thread(run_cli, ["list", "--json"], cli_env(self.host.st.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["ok"])

    async def test_stop_cancels_recovery_before_bind(self):
        with patch.object(diskq, "aflush", return_value=False):
            await self.svc.start()
            task = self.svc._recovery
            await asyncio.sleep(0)
            await self.svc.stop()
            self.assertTrue(task.cancelled())
            self.assertFalse(self.svc.sock_path.exists())

    async def test_shutdown_during_binding_closes_listener(self):
        started = asyncio.Event()
        real_start = asyncio.Server.start_serving

        async def hold(server):
            await real_start(server)
            started.set()
            await asyncio.Event().wait()

        with patch.object(diskq, "aflush", side_effect=[False, True]), \
                patch.object(asyncio.Server, "start_serving", hold):
            await self.svc.start()
            await asyncio.wait_for(started.wait(), 2)
            server = self.svc.server
            await self.svc.stop()
            self.assertFalse(server.is_serving())
            self.assertFalse(self.svc.sock_path.exists())

    async def test_shutdown_before_drain_does_not_bind(self):
        self.host.stopping = asyncio.Event()
        with patch.object(diskq, "aflush", side_effect=[False, True]):
            await self.svc.start()
            self.host.stopping.set()
            await asyncio.wait_for(self.svc._recovery, 2)
            self.assertIsNone(self.svc.server)
            self.assertIsNone(self.svc.house)

    async def test_lost_reply_never_replays_on_second_path(self):
        calls = []

        async def drop(reader, writer):
            calls.append(json.loads(await reader.readline())["t"])
            writer.close()
            await writer.wait_closed()

        paths = [str(self.host.st.root / name) for name in ("a.sock", "b.sock")]
        first = await asyncio.start_unix_server(drop, path=paths[0])
        second = await asyncio.start_unix_server(drop, path=paths[1])
        async with first, second:
            with patch.object(peer_service, "sock_paths", return_value=paths):
                self.assertIsNone(await asyncio.to_thread(peer_service.ask, {"t": "tell"}))
                self.assertEqual(calls, ["tell"])
            with patch.object(peer_service, "sock_paths", return_value=[paths[0] + ".missing", paths[1]]):
                await asyncio.to_thread(peer_service.ask, {"t": "list"})
                self.assertEqual(calls, ["tell", "list"])

    async def test_reconciliation_error_stays_closed(self):
        with patch.object(self.svc.guards, "recover_replies", side_effect=OSError):
            with self.assertRaises(OSError):
                await self.svc.start()
        await self.svc.apply()
        self.assertEqual(self.svc.status_view()["state"], "start_failed")
        self.assertIsNone(self.svc.net)
        self.assertFalse(self.svc.sock_path.exists())

    async def test_hidden_control_cannot_prove_host_is_down(self):
        env = cli_env(self.host.st.root)
        env["AGENTJ_FENCED"] = "1"
        r = await asyncio.to_thread(run_cli, ["list", "--json"], env)
        self.assertEqual(json.loads(r.stdout)["why"], "friends_unavailable")

    async def test_live_control_without_friends_socket(self):
        commands = []

        async def status(reader, writer):
            commands.append(json.loads(await reader.readline()))
            writer.write(b'{"ok":true,"friends":null}\n')
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_unix_server(status, path=str(self.host.st.sock_path))
        async with server:
            env = cli_env(self.host.st.root)
            for args in (["list"], ["tell", "fixture", "never-forward", "--json"]):
                r = await asyncio.to_thread(run_cli, args, env)
                self.assertNotEqual(r.returncode, 0)
                if args[0] == "list":
                    self.assertIn("好友通道", r.stderr)
                else:
                    self.assertEqual(json.loads(r.stdout)["why"], "friends_unavailable")
        self.assertEqual(commands, [{"cmd": "status"}] * 2)

    def test_doctor_warns_when_enabled_but_unavailable(self):
        with patch("agentj.cloud.read_cloud", return_value=True):
            for state in ("off", "recovering", "start_failed", None):
                fr = {"state": state, "mbox_up": False, "cert_exp": int(time.time()) + 500} if state else None
                row = doctor.check_friends(self.host.st, {"ok": True, "friends": fr})
                self.assertEqual(row["status"], doctor.WARN)
                self.assertNotIn("serve not running", row["summary"])
