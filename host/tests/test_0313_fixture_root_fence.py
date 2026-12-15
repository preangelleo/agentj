"""0.31.3: on Linux a test fixture root on disk is /tmp (with room), not /var/tmp.

The Agent J fence hides /tmp and /var/tmp and binds a fake HOME back only from under /tmp. Olares has /tmp on disk and no
XDG_RUNTIME_DIR, so the P202 rule fell back to /var/tmp and every fenced host test failed there ("the stand-in runs inside
the fence where bubblewrap works", "fence mount order") while the same bytes passed on a developer Linux box (tmpfs /tmp)."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import _hermetic  # noqa: F401,I001
import _testtmp as T

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


class FixtureRoot(unittest.TestCase):
    def test_linux_disk_tmp_with_room_beats_var_tmp(self):
        with patch.object(T, "in_memory", return_value=False), patch.object(T.platform, "system", return_value="Linux"), \
                patch.object(T, "disk_room", side_effect=lambda d, need=T.NEED: d == "/tmp"):
            self.assertEqual(T.test_tmp_root({}), "/tmp")
        with patch.object(T, "in_memory", return_value=False), patch.object(T.platform, "system", return_value="Linux"), \
                patch.object(T, "disk_room", return_value=False):       # no room on /tmp: disk /var/tmp as before
            self.assertEqual(T.test_tmp_root({}), "/var/tmp" if os.path.isdir("/var/tmp") else tempfile.gettempdir())
        with patch.object(T, "in_memory", return_value=False), patch.object(T.platform, "system", return_value="Darwin"), \
                patch.object(T, "disk_room", return_value=True):        # macOS keeps /var/tmp (its fence is sandbox-exec)
            self.assertEqual(T.test_tmp_root({}), "/var/tmp" if os.path.isdir("/var/tmp") else tempfile.gettempdir())

    def test_memory_and_explicit_choice_still_come_first(self):
        with patch.object(T, "in_memory", side_effect=lambda d, need=T.NEED: d == "/tmp"), \
                patch.object(T, "disk_room", side_effect=AssertionError("disk is not consulted when memory has room")):
            self.assertEqual(T.test_tmp_root({}), "/tmp")
        with tempfile.TemporaryDirectory(dir="/tmp" if os.path.isdir("/tmp") else None) as d:
            if len(d) <= T.MAX_ROOT:
                with patch.object(T, "disk_room", side_effect=AssertionError("explicit choice wins")):
                    self.assertEqual(T.test_tmp_root({"AGENTJ_TEST_TMP": d}), d)

    def test_disk_room_needs_writable_space(self):
        with patch.object(T, "free_bytes", return_value=T.NEED):
            self.assertEqual(T.disk_room("/tmp"), os.access("/tmp", os.W_OK | os.X_OK))
        with patch.object(T, "free_bytes", return_value=T.NEED - 1):
            self.assertFalse(T.disk_room("/tmp"))
        self.assertFalse(T.disk_room("/definitely/not/here"))

    def test_fake_home_under_the_chosen_root_starts_the_fence(self):
        """The reason for the rule, on this machine: a fake HOME under the root the rule picks starts the real fence."""
        if not (sys.platform.startswith("linux") and shutil.which("bwrap")):
            self.assertNotEqual(sys.platform, "linux", "Linux test hosts have bubblewrap")
            return
        from agentj import fence
        from agentj.state import State
        root = T.test_tmp_root(need=1 << 20)
        self.assertNotEqual(root, "/var/tmp", "a fake HOME under /var/tmp cannot start the fence")
        with tempfile.TemporaryDirectory(dir=root) as d:
            home = pathlib.Path(d) / "h"
            work = home / "work"
            work.mkdir(parents=True)
            with patch.dict(os.environ, {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
                                         "XDG_STATE_HOME": str(home / ".local/state"), "XDG_DATA_HOME": str(home / ".local/share")}):
                st = State(home / ".local/state/agentj")
                st.init(relay="ws://127.0.0.1:1")
                fence._probe_cache.clear()
                self.assertIsNone(fence.problem(st, str(work)))


if __name__ == "__main__":
    unittest.main()
