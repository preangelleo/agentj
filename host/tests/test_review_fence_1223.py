"""vr-cloud-fence-review-1223 (security review of PR #83, T1): the judgements that no test of that change turns red for."""
import _hermetic  # noqa: F401,I001
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import test_vr_fence_socket_1223 as pr

fence, Base = pr.fence, pr.NothingLeftOnTheHost.__dict__


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bwrap"), "needs bubblewrap")
class Review(unittest.TestCase):
    setUp, listen, run_in = Base["setUp"], Base["listen"], Base["run_in"]

    def fenced(self):
        p = os.path.join(self.app, "x.sock")
        self.listen(p)
        a = fence.bwrap_argv(self.st, self.work)
        self.assertIn(fence._COVER, a)
        return a

    def test_a_cover_that_fails_stops_the_start(self):
        a = self.fenced()
        os.rename(self.app, self.app + "2")
        os.symlink(self.app, self.app)                  # ELOOP: neither "missing" nor "not a folder"
        r = subprocess.run([*a, "echo", "ran"], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode != 0, r.stdout), (True, ""))

    def test_a_parent_that_became_a_file_is_skipped(self):
        a = self.fenced()
        os.rename(self.app, self.app + "2")
        open(self.app, "w").close()
        self.assertEqual(self.run_in(a, "echo", "ran"), ["ran"])

    def test_nobody_elses_python_runs_before_the_cover(self):
        a = self.fenced()
        for d in (self.work, self.home):
            for m in ("ctypes", "os", "sitecustomize", "usercustomize"):
                with open(f"{d}/{m}.py", "w") as f:
                    f.write(f"open({self.home + '/ran'!r}, 'w').close()\n")
        env = {"PATH": os.environ["PATH"], "HOME": self.home, "PYTHONPATH": self.work, "PYTHONSTARTUP": self.work + "/os.py"}
        for e in (env, {k: v for k, v in env.items() if not k.startswith("PYTHON")}):
            subprocess.run([*a, "true"], env=e, cwd=self.work, capture_output=True, timeout=60)
            self.assertFalse(os.path.exists(self.home + "/ran"), e)

    def test_the_order_check_sees_the_order_that_runs(self):
        os.mkdir(os.path.join(self.app, "agentperm"))
        self.listen(os.path.join(self.app, "control.sock"))
        with mock.patch.object(fence, "_check_order", side_effect=fence._check_order) as c:
            fence.bwrap_argv(self.st, self.work)
        seen = c.call_args.args[0]                      # other programs' sockets of this machine may follow
        self.assertGreater(list(zip(seen, seen[1:])).index(("--tmpfs", self.app)), seen.index("--setenv"))

    def test_a_program_under_tmp(self):
        self.fenced()
        d = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, d, True)
        p = shutil.copy(shutil.which("echo"), d + "/prog")
        self.assertEqual(self.run_in(fence.wrap(self.st, [p, "ran"], self.work)), ["ran"])

    def test_ignored_signals_folder_and_pwd(self):
        a = self.fenced()
        a[-2] = self.home                               # secret_run and others replace the folder of the last --chdir
        ignored = int(self.run_in(a, "grep", "SigIgn", "/proc/self/status")[1], 16)
        self.assertEqual(ignored & (1 << 12 | 1 << 24), 0, "SIGPIPE and SIGXFSZ, which Python ignores")
        self.assertEqual(self.run_in(a, "/bin/pwd", "-P"), [self.home])
        self.assertIn("PWD=" + self.home, self.run_in(a, "env"))


if __name__ == "__main__":
    unittest.main()
