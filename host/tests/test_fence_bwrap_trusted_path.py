"""Bubblewrap is never taken from PATH: serve's PATH starts with ~/.cargo/bin and ~/.local/bin, which a fenced Agent
can write, so a planted `bwrap` there would run unfenced at the next Agent start (2026-12-04 review of ADR-0311)."""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401  (never the real ~/.local/state)
from agentj import fence, market  # noqa: E402
from agentj.seat_api import workflow  # noqa: E402
from agentj.state import State  # noqa: E402


class TrustedBwrap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.planted = pathlib.Path(self.tmp.name) / "agent-bin"
        self.planted.mkdir()
        fake = self.planted / "bwrap"
        fake.write_text("#!/bin/sh\nexec \"$@\"\n")
        fake.chmod(0o755)
        poisoned = str(self.planted) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
        p = mock.patch.dict(os.environ, {"PATH": poisoned})
        p.start()
        self.addCleanup(p.stop)

    def outside(self, path):
        self.assertTrue(path, "a trusted bubblewrap was expected on this machine")
        self.assertFalse(os.path.realpath(path).startswith(os.path.realpath(self.planted)), path)
        self.assertTrue(os.path.isabs(path), path)

    @unittest.skipUnless(sys.platform == "linux" and os.path.realpath("/usr/bin/bwrap") and os.access("/usr/bin/bwrap", os.X_OK),
                         "needs the system bubblewrap")
    def test_planted_bwrap_first_in_path_is_ignored(self):
        self.outside(fence.bwrap_exe())
        self.outside(workflow._bwrap())
        self.outside(market.verify_bwrap_argv(self.tmp.name, self.tmp.name, homes=[])[0])
        st = State(pathlib.Path(self.tmp.name) / "s")
        st.init(relay="ws://127.0.0.1:1")
        work = pathlib.Path(self.tmp.name) / "work"
        work.mkdir()
        with mock.patch.object(fence, "control_sockets", return_value=[]), \
             mock.patch.object(fence, "other_states", return_value=[]), \
             mock.patch.object(fence, "service_mounts", return_value=[]), \
             mock.patch.object(fence, "shared_proc_allowed", return_value=False):
            argv = fence.bwrap_argv(st, str(work), home=self.tmp.name, runtime="", environ=dict(os.environ))
        self.outside(argv[0])

    def test_only_planted_bwrap_means_no_bwrap(self):
        with mock.patch.object(fence, "SYS_DIRS", (str(pathlib.Path(self.tmp.name) / "empty"),)), \
             mock.patch.object(sys, "platform", "linux"):
            self.assertIsNone(fence.bwrap_exe())
            st = State(pathlib.Path(self.tmp.name) / "s")
            self.assertEqual(fence.problem(st, self.tmp.name), "no_bwrap")
            with self.assertRaises(fence.Untrusted):              # refused: never a PATH lookup, never an unchecked fallback
                fence.exe("bwrap")

    def test_user_owned_bwrap_in_a_listed_dir_is_refused(self):
        if os.getuid() == 0:
            self.skipTest("root owns every file it creates")
        with mock.patch.object(fence, "SYS_DIRS", (str(self.planted),)):
            self.assertIsNone(fence.bwrap_exe())


if __name__ == "__main__":
    unittest.main()
