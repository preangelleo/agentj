"""co-086342 (2026-12-10): 0.30.55 → 0.31.5 failed at «升级重启任务未启动 / Could not launch upgrade recovery» on an
Omarchy host. `launch_job` hid why `systemd-run --user` and the `busctl --user` fallback both failed, and a terminal whose
XDG_RUNTIME_DIR belongs to another uid (`su` without a login keeps the caller's) was never corrected: the unit file exists,
so the upgrade got as far as the restart hand-off, then neither launcher could reach this user's manager."""
import _hermetic  # noqa: F401
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agentj import service, service_recovery  # noqa: E402


def _fake_lstat(uid, other):
    own = mock.Mock(st_uid=uid, st_mode=stat.S_IFSOCK | 0o600)
    theirs = mock.Mock(st_uid=uid + 1, st_mode=stat.S_IFDIR | 0o700)

    def lstat(p):
        if p == f"/run/user/{uid}/bus":
            return own
        if p == other:
            return theirs
        raise OSError(2, "missing")
    return lstat


class ForeignRuntimeDir(unittest.TestCase):
    def test_another_users_runtime_dir_is_replaced_with_ours(self):
        uid, other = os.getuid(), f"/run/user/{os.getuid() + 1}"
        env = {"XDG_RUNTIME_DIR": other, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={other}/bus"}
        with mock.patch("agentj.service.platform", lambda: "linux"), mock.patch("os.lstat", _fake_lstat(uid, other)):
            self.assertEqual(service.user_runtime_dir(env), f"/run/user/{uid}")
        self.assertEqual(env, {"XDG_RUNTIME_DIR": f"/run/user/{uid}",
                               "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{uid}/bus"})

    def test_own_runtime_dir_is_kept(self):
        uid = os.getuid()
        mine = mock.Mock(st_uid=uid, st_mode=stat.S_IFDIR | 0o700)
        env = {"XDG_RUNTIME_DIR": "/srv/mine", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/srv/mine/bus"}
        with mock.patch("agentj.service.platform", lambda: "linux"), mock.patch("os.lstat", lambda p: mine):
            self.assertIsNone(service.user_runtime_dir(env))
        self.assertEqual(env["XDG_RUNTIME_DIR"], "/srv/mine")
        self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], "unix:path=/srv/mine/bus")


class LaunchFailureSaysWhy(unittest.TestCase):
    def test_both_launchers_failing_name_their_error_and_use_our_runtime_dir(self):
        uid, other = os.getuid(), f"/run/user/{os.getuid() + 1}"
        seen = []

        def run(cmd, **kw):
            seen.append((os.path.basename(cmd[0]), (kw.get("env") or os.environ).get("XDG_RUNTIME_DIR")))
            return subprocess.CompletedProcess(cmd, 1, b"", b"Failed to connect to user scope bus via local transport: "
                                                            b"Permission denied\nsecond line\n")
        with tempfile.TemporaryDirectory() as d:
            st = mock.Mock(root=Path(d))
            env = {**os.environ, "XDG_RUNTIME_DIR": other, "HOME": d}
            env.pop("DBUS_SESSION_BUS_ADDRESS", None)
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("agentj.service.platform", lambda: "linux"), \
                    mock.patch("agentj.olares_supervisor.enabled", lambda: False), \
                    mock.patch("agentj.service.service_env", lambda: ({"PATH": "/usr/bin"}, [])), \
                    mock.patch("agentj.service.systemd_problem", lambda: None), \
                    mock.patch("os.lstat", _fake_lstat(uid, other)), \
                    mock.patch("subprocess.run", run):
                with self.assertRaises(service.ServiceError) as cm:
                    service_recovery.launch_job(st, ["/bin/true"])
        self.assertEqual(cm.exception.reason, "recovery_launch_failed")
        self.assertIn("systemd-run: Failed to connect to user scope bus via local transport: Permission denied", cm.exception.detail)
        self.assertIn("busctl: Failed to connect", cm.exception.detail)
        self.assertNotIn("second line", cm.exception.detail)
        self.assertEqual([x for _, x in seen], [f"/run/user/{uid}"] * 2)   # both launchers reach this uid's manager


if __name__ == "__main__":
    unittest.main()
