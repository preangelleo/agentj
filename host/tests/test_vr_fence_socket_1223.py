"""vr-cloud-fence-socket-1223: starting the fence leaves nothing on the host's disk.

bwrap has no "skip a missing mount point": `--ro-bind /dev/null <socket>` for a socket that went away after it was listed
made a 0-byte 0444 file (and its missing parent folders) at the path. The owner then got EADDRINUSE, its temp-dir cleanup
"Directory not empty". Each case runs the real bwrap at a fixed point of the race: no sleeps, no luck.
"""
import _hermetic  # noqa: F401,I001
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentj import fence  # noqa: E402
from agentj.state import State  # noqa: E402

CONNECT = """
import socket, sys
for p in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX)
    try:
        s.connect(p)
        print("open")
    except OSError as e:
        print(type(e).__name__)
"""


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bwrap"), "needs bubblewrap")
class NothingLeftOnTheHost(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="ajs-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.home = os.path.join(self.dir, "h")
        self.work = os.path.join(self.home, "w")
        self.app = os.path.join(self.home, "app")       # another program's folder, seen from inside (HOME is bound back)
        os.makedirs(self.work)
        os.makedirs(self.app)
        for d in (".config/systemd", ".local/share/systemd"):   # else HOME is a view of its present children
            os.makedirs(os.path.join(self.home, d))
        self.st = State(pathlib.Path(self.dir) / "own")
        self.st.init(relay="ws://127.0.0.1:1")
        self.st.perm_dir.mkdir(mode=0o700, exist_ok=True)
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        fence.bwrap_argv(self.st, self.work)            # start-up files the fence makes on purpose exist before a snapshot

    def listen(self, path):
        s = socket.socket(socket.AF_UNIX)
        self.addCleanup(s.close)
        s.bind(path)
        s.listen(8)
        return s

    def gone(self, s, path):
        s.close()
        os.unlink(path)

    def files(self):
        return sorted(os.path.join(d, n) for d, dirs, names in os.walk(self.home) for n in dirs + names)

    def run_in(self, argv, *cmd):
        r = subprocess.run([*argv, *cmd], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.split()

    def connect(self, argv, *paths):
        return self.run_in(argv, sys.executable, "-c", CONNECT, *paths)

    def test_closed_before_the_list(self):
        p = os.path.join(self.app, "x.sock")
        self.gone(self.listen(p), p)
        before = self.files()
        a = fence.bwrap_argv(self.st, self.work)
        self.assertNotIn(p, a)
        self.run_in(a, "true")
        self.assertEqual(self.files(), before)

    def test_closed_after_the_list(self):
        p = os.path.join(self.app, "x.sock")
        s = self.listen(p)
        a = fence.bwrap_argv(self.st, self.work)
        self.assertIn(p, a, "listed")
        self.gone(s, p)
        before = self.files()
        self.run_in(a, "true")
        self.assertEqual(self.files(), before)
        self.listen(p)                                  # its owner binds again
        self.assertEqual(self.connect(fence.bwrap_argv(self.st, self.work), p), ["ConnectionRefusedError"])

    def test_folder_removed_after_the_list(self):
        p = os.path.join(self.app, "x.sock")
        s = self.listen(p)
        a = fence.bwrap_argv(self.st, self.work)
        s.close()
        shutil.rmtree(self.app)
        self.run_in(a, "true")
        self.assertFalse(os.path.lexists(self.app), "no folder made again")

    def test_another_state_removed_after_the_list(self):
        os.mkdir(os.path.join(self.app, "agentperm"))
        p = os.path.join(self.app, "control.sock")
        s = self.listen(p)
        a = fence.bwrap_argv(self.st, self.work)
        self.assertIn(("--tmpfs", self.app), list(zip(a, a[1:])))
        self.assertEqual(self.connect(a, p), ["FileNotFoundError"])
        s.close()
        shutil.rmtree(self.app)
        self.run_in(a, "true")
        self.assertFalse(os.path.lexists(self.app), "no folder made again")

    def test_opened_while_starting(self):
        old, new = os.path.join(self.app, "old.sock"), os.path.join(self.app, "new.sock")
        s = self.listen(old)
        a = fence.bwrap_argv(self.st, self.work)
        self.gone(s, old)
        self.listen(old)                                # the listed path, restarted
        self.listen(new)                                # a path nobody listed
        before = self.files()
        self.assertEqual(self.connect(a, old), ["ConnectionRefusedError"])
        self.assertEqual(self.files(), before)
        for p in (old, new):                            # still their owners' own sockets
            with socket.socket(socket.AF_UNIX) as c:
                c.connect(p)

    def test_listed_sockets_stay_unreachable(self):
        paths = [os.path.join(self.app, f"{i}.sock") for i in range(4)] + [os.path.join(self.home, "top.sock"),
                                                                          os.path.join(self.work, "work.sock")]
        for p in paths:
            self.listen(p)
        shut = ["ConnectionRefusedError"] * len(paths)
        self.assertEqual(self.connect(fence.bwrap_argv(self.st, self.work), *paths), shut)
        self.assertEqual(self.run_in(fence.wrap(self.st, [sys.executable, "-c", CONNECT, *paths], self.work)), shut)
        with mock.patch.object(fence, "_COVERS", set()), mock.patch.object(fence, "_COVER", "raise SystemExit(1)"):
            a = fence.bwrap_argv(self.st, self.work)    # a machine that refuses the nested namespace: bwrap's own covers
            self.assertNotIn(fence._COVER, a)
            self.assertEqual(self.connect(a, *paths), shut)
            with mock.patch.object(fence, "_COVER", "import os, sys; os.execvp('true', ['true'])"):
                self.assertIn(fence._COVER, fence.bwrap_argv(self.st, self.work), "one failed check is not remembered")
        for p in paths:                                 # positive control: outside they answer
            with socket.socket(socket.AF_UNIX) as c:
                c.connect(p)

    def test_the_program_cannot_take_a_cover_off(self):
        p = os.path.join(self.app, "x.sock")
        self.listen(p)
        a = fence.bwrap_argv(self.st, self.work)
        self.assertIn(fence._COVER, a)
        undo = ("import ctypes, os, sys\nc = ctypes.CDLL(None)\np = sys.argv[1].encode()\n"
                "print(c.umount2(p, 2), c.unshare(0x10020000), c.umount2(p, 2))\n"
                "try:\n    os.unlink(p)\nexcept OSError as e:\n    print(type(e).__name__)\n") + CONNECT
        out = self.run_in(a, sys.executable, "-c", undo, p)
        self.assertEqual((out[0], out[2:]), ("-1", ["-1", "OSError", "ConnectionRefusedError"]))

    def test_the_program_starts_as_before(self):
        """Same privileges, signals, folder and PID with and without a cover; its exit code comes back."""
        probe = ("import os, sys\nfor x in open('/proc/self/status'):\n    if x[:3] in ('Cap', 'Sig', 'NoN', 'Uid', 'Gid'): print(x.strip())\n"
                 "print(os.getpid(), os.getcwd(), sorted(os.environ.items()))")
        plain = self.run_in(fence.bwrap_argv(self.st, self.work), sys.executable, "-c", probe)
        fds = self.run_in(fence.bwrap_argv(self.st, self.work), "ls", "/proc/self/fd")
        self.listen(os.path.join(self.app, "x.sock"))
        a = fence.bwrap_argv(self.st, self.work)
        self.assertIn(fence._COVER, a)
        self.assertEqual(self.run_in(a, sys.executable, "-c", probe), plain)
        self.assertEqual(self.run_in(a, "ls", "/proc/self/fd"), fds)
        exe = os.open(sys.executable, os.O_RDONLY)      # some builds of Python 3.14 hold one on themselves: the program never gets it
        self.addCleanup(os.close, exe)
        r = subprocess.run([*a, "ls", "/proc/self/fd"], pass_fds=(exe,), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), fds)
        self.assertEqual(subprocess.run([*a, "sh", "-c", "exit 7"], timeout=60).returncode, 7)

    def test_a_script_without_an_interpreter_line_runs(self):
        p = os.path.join(self.work, "plain")
        with open(p, "w") as f:
            f.write("echo ran $#\n")
        os.chmod(p, 0o755)
        self.listen(os.path.join(self.app, "x.sock"))
        a = fence.bwrap_argv(self.st, self.work)
        self.assertIn(fence._COVER, a)
        self.assertEqual(self.run_in(a, p, "a", "b"), ["ran", "2"])
        r = subprocess.run([*a, "no-such-program"], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, len(r.stderr.splitlines())), (1, 1), r.stderr)

    def test_the_first_check_mounts_something_that_is_there(self):
        """Every listed socket gone before the check: "missing" came before the kernel's "not permitted", and the machine counted as able."""
        p = os.path.join(self.app, "x.sock")
        self.listen(p)
        real, seen = subprocess.run, []

        def run(argv, **k):
            if fence._COVER in argv:
                seen.append(argv)
                os.path.exists(p) and os.unlink(p)
            return real(argv, **k)
        # the new user namespace without a mount namespace: a machine that allows the one and refuses mount(2)
        refused = fence._COVER.replace("0x10020000", "0x10000000")
        with mock.patch.object(fence, "_COVERS", set()), mock.patch.object(fence, "_COVER", refused), \
                mock.patch.object(fence, "control_sockets", return_value=[p]), mock.patch.object(fence.subprocess, "run", run):
            a = fence.bwrap_argv(self.st, self.work)
        self.assertEqual(len(seen), 1)
        self.assertNotIn(refused, a)

    def test_a_file_already_there_is_not_touched(self):
        """An older version's leftover carries no mark of who made it: another program's empty file looks the same."""
        p = os.path.join(self.app, "x.sock")
        os.close(os.open(p, os.O_CREAT | os.O_WRONLY, 0o444))
        self.listen(os.path.join(self.app, "y.sock"))
        old = os.lstat(p)
        self.run_in(fence.bwrap_argv(self.st, self.work), "true")
        self.assertEqual(os.lstat(p), old)


if __name__ == "__main__":
    unittest.main()
