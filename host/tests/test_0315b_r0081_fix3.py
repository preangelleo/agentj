"""R-0081 security review r3 (评审纠正): the forward peer is pinned by its SO_PEERPIDFD (a reused pid number is refused); the
unit name cannot start like an option; a real /proc walk; the residual-risk wording; no systemctl before the HMAC check;
the sender must be running at registration; the archived reviews describe bypasses abstractly."""
import _hermetic  # noqa: F401,I001
import os
import signal
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import ctl_auth, hook_service
from _testtmp import TEST_TMP
from test_0315b_r0081_owner_channel import MAIN, SENDER, Base, cgroup, temp_home, unit_file, unit_props

DOCS = Path(__file__).resolve().parents[2] / "site/content/docs/46-webhooks"
JARVIS = Path(__file__).resolve().parents[3] / ".jarvis"
REAL_SHOW = hook_service.__dict__.get("_unit_show")       # before any test patches it


class PidReuse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.proc = Path(tmp.name) / "proc"
        temp_home(self)
        unit_file()
        env = {k: v for k, v in os.environ.items() if k not in ctl_auth.AGENT_ENV}
        self.child = subprocess.Popen(["sleep", "60"], env=env)
        self.addCleanup(self.child.wait)
        self.addCleanup(self.child.kill)
        self.host = SimpleNamespace(_agent_pids=lambda: [])
        for p in (patch.object(hook_service, "PROC", str(self.proc), create=True),
                  patch.object(hook_service, "_outside_agent", return_value=True, create=True)):
            p.start()
            self.addCleanup(p.stop)
        cgroup(self.proc, MAIN, SENDER, ppid=1)
        cgroup(self.proc, self.child.pid, SENDER)

    def test_peer_pidfd_comes_from_the_socket(self):
        get = getattr(hook_service, "peer_pidfd", None)
        self.assertIsNotNone(get, "on_client keeps the peer's SO_PEERPIDFD")
        a, b = socket.socketpair(socket.AF_UNIX)
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        fd = get(a)
        self.assertIsInstance(fd, int)
        self.addCleanup(os.close, fd)
        self.assertIn(f"Pid:\t{os.getpid()}", Path(f"/proc/self/fdinfo/{fd}").read_text())

    def test_exited_peer_whose_number_is_reused_is_refused(self):
        fd = os.pidfd_open(self.child.pid)
        self.addCleanup(os.close, fd)
        with patch.object(hook_service, "_unit_show", lambda unit, run=None: unit_props(), create=True):
            self.assertTrue(hook_service._owner_peer(self.host, (self.child.pid, fd), SENDER), "the live forward process")
            self.assertFalse(hook_service._owner_peer(self.host, (self.child.pid, None), SENDER), "no pidfd: not the owner")
            self.assertFalse(hook_service._owner_peer(self.host, self.child.pid, SENDER), "a bare number: not the owner")
            self.child.kill()
            self.child.wait()          # the number now names whatever /proc shows next (the fixture still has a match)
            self.assertFalse(hook_service._owner_peer(self.host, (self.child.pid, fd), SENDER))

    def test_start_time_changing_during_the_walk_is_refused(self):
        fd = os.pidfd_open(self.child.pid)
        self.addCleanup(os.close, fd)
        stat = self.proc / str(self.child.pid) / "stat"

        def show(unit, run=None):      # the number is re-used mid-walk: a different start time on the second read
            stat.write_text(stat.read_text().replace(" 4242\n", " 9999\n"))
            return unit_props()
        with patch.object(hook_service, "_unit_show", show, create=True):
            self.assertFalse(hook_service._owner_peer(self.host, (self.child.pid, fd), SENDER))


class UnitName(Base):
    async def test_unit_name_cannot_look_like_an_option(self):
        for bad in ("-H.service", "--host.service", ".hidden.service", "_x.service"):
            unit_file(bad)
            with self.subTest(sender=bad):
                res = await self.register(sender=bad)
                self.assertFalse(res["ok"])
                self.assertEqual(res.get("why"), "owner_sender")

    async def test_sender_must_be_running_to_register(self):
        for name, over in (("inactive", {"ActiveState": "inactive"}), ("no_main", {"MainPID": "0"}), ("unreadable", None)):
            with self.subTest(name=name):
                self.props = {} if over is None else unit_props(**over)
                res = await self.register()
                self.assertFalse(res["ok"])
                self.assertEqual(res.get("why"), "owner_sender_inactive")
        self.assertEqual(self.cards, [])
        self.props = unit_props()
        self.assertTrue((await self.register())["ok"])


class UnitShowArgv(unittest.TestCase):
    def test_systemctl_options_end_before_the_unit_name(self):
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")
        self.assertIsNotNone(REAL_SHOW)
        REAL_SHOW(SENDER, run=run)
        self.assertEqual(calls[0][-2:], ["--", SENDER], "-- ends systemctl's options before the unit name")


class Ordering(Base):
    async def test_unsigned_forward_never_reaches_systemctl(self):
        self.assertTrue((await self.register())["ok"])
        self.shows.clear()
        res = await self.forward(headers={"X-Signature": "sha256=" + "0" * 64, "X-Agentj-Signature": "sha256=" + "0" * 64,
                                          "X-Hub-Signature-256": "sha256=" + "0" * 64}, at=0)
        self.assertNotEqual(res["status"], 200, res)
        self.assertEqual(self.shows, [], "the peer / unit check runs only after the HMAC check passed")
        await self.assert_owner_turn()
        self.assertTrue(self.shows)


class Wording(Base):
    async def test_running_code_inside_the_service_is_named(self):
        self.assertTrue((await self.register())["ok"])
        self.assertIn("能在这个服务里运行代码", self.cards[0])
        self.assertIn("run code inside it", self.cards[0])
        self.assertIn("能在这个服务里运行代码", (DOCS / "zh.md").read_text())
        self.assertIn("run code inside it", (DOCS / "en.md").read_text())


class RealProc(unittest.TestCase):
    """No /proc fixture, no stub of the walk: this test process plays the sender's MainPID in its own real cgroup."""

    def test_real_child_passes_a_double_forked_orphan_does_not(self):
        walk = getattr(hook_service, "caller_in_unit", None)
        self.assertIsNotNone(walk)
        uid = os.getuid()
        path = next((ln[3:].strip() for ln in Path("/proc/self/cgroup").read_text().splitlines() if ln.startswith("0::")), "")
        if f"/user@{uid}.service/" not in path:
            self.skipTest("not inside the user manager's tree: " + path)
        unit = path.rsplit("/", 1)[-1]
        props = {"MainPID": str(os.getpid()), "ActiveState": "active", "LoadState": "loaded", "ControlGroup": path}
        env = {k: v for k, v in os.environ.items() if k not in ctl_auth.AGENT_ENV}
        child = subprocess.Popen(["sleep", "60"], env=env)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        out = subprocess.run(["sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"], capture_output=True, text=True, env=env, check=True)
        orphan = int(out.stdout.strip())
        self.addCleanup(lambda: os.kill(orphan, signal.SIGTERM) if os.path.exists(f"/proc/{orphan}") else None)
        with patch.object(hook_service, "PROC", "/proc", create=True), \
                patch.object(hook_service, "_unit_show", lambda u, run=None: dict(props) if u == unit else {}, create=True):
            self.assertTrue(walk(child.pid, unit), "MainPID's real child in the same cgroup")
            self.assertTrue(walk(os.getpid(), unit), "MainPID itself")
            self.assertFalse(walk(orphan, unit), "same cgroup, parent chain broken (re-parented)")


class ArchivedReviews(unittest.TestCase):
    def test_archived_reviews_describe_bypasses_abstractly(self):
        files = sorted(JARVIS.glob("security-r0081-r*.md"))
        if not files:
            self.skipTest("public export: no .jarvis")
        for f in files:
            text = f.read_text()
            for token in ("echo $$", "cgroup.procs", "busctl", "AttachProcessesToUnit", "StartTransientUnit", "env -i",
                          "ssh localhost", "python glob"):
                self.assertNotIn(token, text, f"{f.name}: concrete bypass step")


if __name__ == "__main__":
    unittest.main()
