"""R-0087: the held queue binds a post to its caller's host-observed origin. Fixtures for Linux systemd (user / system
service, login session, cron) and macOS launchd (XPC_SERVICE_NAME label); a real Linux read of this process's cgroup."""
import _hermetic  # noqa: F401
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

USER_SVC = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/push.service\n"
SYS_SVC = "0::/system.slice/backup.service\n"
SESSION = "0::/user.slice/user-1000.slice/session-7.scope\n"
CRON_SVC = "0::/system.slice/cronie.service\n"
V1_MIXED = "12:pids:/user.slice\n0::/user.slice/user-1000.slice/user@1000.service/app.slice/push.service\n"


def np(test):
    try:
        from agentj import notify_pending
    except ImportError:
        test.fail("R-0087: no caller origin for held notify posts (agentj.notify_pending missing)")
    return notify_pending


class Fixtures(unittest.TestCase):
    def test_linux_systemd_units(self):
        m = np(self)
        self.assertEqual(m.origin_from(cgroup=USER_SVC), "systemd-user:push.service")
        self.assertEqual(m.origin_from(cgroup=V1_MIXED), "systemd-user:push.service")
        self.assertEqual(m.origin_from(cgroup=SYS_SVC), "systemd:backup.service")
        self.assertEqual(m.origin_from(cgroup=SESSION), "session")
        self.assertEqual(m.origin_from(cgroup=SESSION, comms=("bash", "crond")), "cron")
        self.assertEqual(m.origin_from(cgroup=CRON_SVC, comms=("sh", "crond")), "cron")
        self.assertEqual(m.origin_from(cgroup="0::/user.slice/user-1000.slice/user@1000.service/init.scope\n"), "session")
        self.assertIsNone(m.origin_from(cgroup=None))
        self.assertEqual(m.origin_from(cgroup="0::/system.slice/bad name$(x).service\n"), "session")

    def test_macos_launchd_labels(self):
        m = np(self)
        self.assertEqual(m.origin_from(env={"XPC_SERVICE_NAME": "com.example.push"}, mac=True), "launchd:com.example.push")
        self.assertEqual(m.origin_from(env={"XPC_SERVICE_NAME": "0"}, mac=True), "session")
        self.assertEqual(m.origin_from(env={"XPC_SERVICE_NAME": "application.com.apple.Terminal.123"}, mac=True), "session")
        self.assertEqual(m.origin_from(env={}, mac=True, comms=("cron",)), "cron")
        self.assertEqual(m.origin_from(env={"XPC_SERVICE_NAME": "x;rm -rf"}, mac=True), "session")
        self.assertIsNone(m.origin_from(env=None, mac=True))

    def test_origin_of_reads_the_platform_facts(self):
        m = np(self)
        with patch.object(m.sys, "platform", "darwin"), patch.object(m, "_mac_env", return_value={"XPC_SERVICE_NAME": "com.ex.a"}), \
                patch.object(m, "_comms", return_value=()):
            self.assertEqual(m.origin_of(4242), "launchd:com.ex.a")
        with patch.object(m.sys, "platform", "linux"), patch.object(m, "_cgroup", return_value=USER_SVC), \
                patch.object(m, "_comms", return_value=()):
            self.assertEqual(m.origin_of(4242), "systemd-user:push.service")
        self.assertIsNone(m.origin_of(None))
        self.assertIsNone(m.origin_of(1))


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux /proc")
class RealLinux(unittest.TestCase):
    def test_real_process_origin_matches_its_cgroup_and_its_child(self):
        m = np(self)
        mine = m.origin_of(os.getpid())
        self.assertIsInstance(mine, str)
        with open("/proc/self/cgroup") as f:
            self.assertEqual(mine, m.origin_from(cgroup=f.read(), comms=m._comms(os.getpid())))
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
        try:
            self.assertEqual(m.origin_of(p.pid), mine)
        finally:
            p.kill()
            p.wait()


if __name__ == "__main__":
    unittest.main()
