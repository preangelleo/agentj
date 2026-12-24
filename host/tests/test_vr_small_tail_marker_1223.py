"""A Claude login that succeeded stays a success when only its subscription marker could not be written."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from agentj import auth_rescue as ar
from agentj import claude_auth
from agentj.state import State
import _rescue_phone
import test_p258_auth_rescue as base


class Marker(base.Manager):
    def setUp(self):
        super().setUp()
        claude_auth.DUE.clear() if hasattr(claude_auth, "DUE") else None
        self.marker = self.st.root / claude_auth.SUBSCRIPTION
        os.environ["FAKE258_SCREENS"] = "ready"
        self.writes = []

    def disk(self, broken=True, meta=False):
        """Only the marker (and with `meta` auth-rescue.json too) cannot be written: a full or read-only disk."""
        write, note = claude_auth.select_subscription, ar.write_meta

        def select(root):
            self.writes.append("marker")
            if self.broken:
                raise OSError(28, "No space left on device")
            return write(root)

        def save(st, d):
            if self.broken and meta:
                raise OSError(28, "No space left on device")
            return note(st, d)
        self.broken = broken
        for target, name, fn in ((claude_auth, "select_subscription", select), (ar, "write_meta", save)):
            p = mock.patch.object(target, name, fn)
            p.start()
            self.addCleanup(p.stop)

    async def login(self, route):
        self.host.agent = base._Agent(owns=True)
        if route == "paste":
            self.host.elevate = base._Elev(base.GOOD.encode())
        with self.probe(True):
            self.assertEqual(await self.r.start("claude", route, remote=self.remote), {"ok": True})
            await self.drain()
        return self.r.last["claude"]

    def shown(self):
        return next(h for h in self.r.view()["harnesses"] if h["kind"] == "claude")["last"]["result"]

    def logged_marker(self):
        return [r["status"] for r in map(json.loads, self.st.log_path.read_text().splitlines()) if r["ev"] == "subscription_marker"]

    async def test_every_route_shows_success_and_the_marker_follows(self):
        self.disk()
        for route in ("login", "setup_token", "paste"):
            with self.subTest(route):
                self.broken = True
                self.assertEqual((await self.login(route))["result"], "recovered")
                self.assertEqual(self.shown(), "recovered")
                self.assertIn("已重新登录并恢复", self.host.notices[-1])
                self.assertFalse(self.marker.exists())
                self.assertTrue(claude_auth.subscription_selected(self.st.root))    # the child gets the subscription meanwhile
                self.assertTrue(self.r._settle_subscription())                       # still broken: due, no second log line
                self.broken = False
                self.assertFalse(self.r._settle_subscription())
                self.assertEqual(self.marker.read_bytes(), b"1\n")
                self.assertEqual(self.logged_marker(), ["pending", "written"])
                self.marker.unlink()
                self.st.log_path.unlink()

    async def test_a_disk_that_takes_nothing_does_not_fail_the_login_either(self):
        self.disk(meta=True)
        self.assertEqual((await self.login("paste"))["result"], "recovered")
        self.assertTrue(claude_auth.subscription_selected(self.st.root))
        self.broken = False
        self.assertFalse(self.r._settle_subscription())
        self.assertTrue(self.marker.is_file())
        self.assertEqual(ar.read_meta(self.st)["claude"]["route"], "setup_token")    # the expiry reminder keeps its date
        self.assertIn("minted", ar.read_meta(self.st)["claude"])

    async def test_the_host_writes_it_by_itself_even_offline_and_at_night(self):
        self.disk()
        await self.login("login")
        self.broken = False
        offline = mock.patch("socket.socket.connect", side_effect=OSError(101, "Network is unreachable"))
        with offline, mock.patch("agentj.browser_login.quiet", return_value=True):
            loop = asyncio.create_task(self.r.loop())
            for _ in range(100):
                if self.marker.exists():
                    break
                await asyncio.sleep(.02)
            loop.cancel()
        self.assertTrue(self.marker.is_file())

    async def test_the_loop_comes_back_soon_only_while_it_is_due(self):
        self.disk()
        await self.login("login")
        waits = []

        async def sleep(seconds):
            waits.append(seconds)
            self.broken = len(waits) < 2
            if len(waits) == 3:
                raise asyncio.CancelledError
        with mock.patch("agentj.browser_login.quiet", return_value=True), mock.patch.object(ar.asyncio, "sleep", sleep), \
                self.assertRaises(asyncio.CancelledError):
            await self.r.loop()
        self.assertEqual(waits, [ar.MARKER_RETRY, ar.MARKER_RETRY, 3600])

    async def test_a_restart_remembers_and_writes_it(self):
        self.disk()
        await self.login("login")
        code = ("import sys;sys.path[:0]=sys.argv[1:3]\nfrom agentj import auth_rescue,claude_auth\nfrom agentj.state import State\n"
                "from types import SimpleNamespace\nst=State();print(claude_auth.subscription_selected(st.root))\n"
                "r=auth_rescue.Rescue(SimpleNamespace(st=st,lang='zh',agent_cfg={}));print(r._settle_subscription(),r._settle_subscription())")
        out = subprocess.run([sys.executable, "-c", code, str(base.HERE.parent), str(base.HERE)], capture_output=True, text=True, env=dict(os.environ))
        self.assertEqual(out.stdout.split(), ["True", "False", "False"], out.stderr)
        self.assertTrue(self.marker.is_file())
        self.assertNotIn("subscription_due", ar.read_meta(self.st))

    async def test_repeats_write_once(self):
        self.disk()
        await self.login("login")
        self.broken = False
        self.writes.clear()
        results = await asyncio.gather(*(asyncio.to_thread(self.r._settle_subscription) for _ in range(8)))
        self.assertEqual((results, self.writes), ([False] * 8, ["marker"]))
        before = self.marker.stat().st_mtime_ns, (self.st.root / ar.META).stat().st_mtime_ns
        for _ in range(3):
            self.r._settle_subscription()
        self.r.view()
        self.assertEqual((self.marker.stat().st_mtime_ns, (self.st.root / ar.META).stat().st_mtime_ns), before)

    async def test_looking_at_the_page_never_writes(self):
        self.disk()
        await self.login("login")
        self.writes.clear()
        for _ in range(3):
            self.r.view()
            claude_auth.subscription_selected(self.st.root)
        self.assertEqual(self.writes, [])

    async def test_a_login_that_really_failed_still_says_so_and_selects_nothing(self):
        self.host.elevate = base._Elev(b"not-a-token")
        await self.r.start("claude", "paste", remote=self.remote)
        await self.drain()
        self.assertEqual((self.r.last["claude"]["result"], self.r.last["claude"]["why"]), ("failed", "bad_token"))
        self.assertFalse(self.marker.exists())
        self.assertFalse(claude_auth.subscription_selected(self.st.root))


for _name in tuple(n for n in dir(base.Manager) if n.startswith("test_")):
    setattr(Marker, _name, None)

if __name__ == "__main__":
    unittest.main()
