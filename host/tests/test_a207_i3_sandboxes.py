"""A-207 review I-3 (0.30.88): the five other bubblewrap sandboxes — market install.verify, acceptance research,
channel_free, report_local, seat workflow — take the fence's shared-proc decision and its four-part check, each through
its own argv. Only on the Olares image and only when that sandbox's bwrap reports `Can't mount proc`; a failed check keeps
`--proc /proc` (fails closed as before). The seat workflow replaces --disable-userns (needs a writable /proc/sys) with a
seccomp program refusing nested user namespaces, and its check also proves that. Other platforms: no probe, no change.
All state hermetic (fake state / config under TEST_TMP)."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP  # noqa: E402
import json
import os
import pathlib
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from agentj import acceptance, channel_free, fence, market, report_local
from agentj.seat_api import workflow

PROC_ERR = b"bwrap: Can't mount proc on /newroot/proc: Operation not permitted\n"
FRESH = list(fence.FRESH_PROC)
BIND = list(fence.SHARED_PROC_BIND)
# name, probe start, shared /proc args, extra check options (security review r4 M-1: the two sandboxes whose output can
# leave the host — report_local, seat workflow — get no /proc at all under shared-proc)
SANDBOXES = [
    ("market_verify", market._verify_proc_start, [], ()),
    ("acceptance", acceptance._proc_start, BIND, ()),
    ("channel_free", channel_free._proc_start, BIND, ()),
    ("report_local", report_local._proc_start, [], ("noproc",)),
    ("seat_workflow", workflow._proc_start, [], ("nouserns", "noproc")),
]


def done(rc=0, err=b"", out=b""):
    return subprocess.CompletedProcess([], rc, out, err)


def options(fd):
    """The NUL-separated bwrap options a seat job sends through its --args pipe."""
    data = b""
    while chunk := os.read(fd, 65536):
        data += chunk
    return [x.decode() for x in data.split(b"\0")[:-1]]


class Fixture(unittest.TestCase):
    def setUp(self):
        fence._SANDBOX_PROC.clear()
        self.addCleanup(fence._SANDBOX_PROC.clear)
        self.olares = False
        gate = mock.patch.object(fence, "shared_proc_allowed", side_effect=lambda: self.olares)
        gate.start()
        self.addCleanup(gate.stop)
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-i3-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)


class Decision(Fixture):
    def decide(self, *, olares, first, check=(True, ""), nouserns=False, name="x"):
        self.olares = olares
        starts = []

        def start(proc, cmd):
            starts.append((list(proc), list(cmd)))
            return first if len(starts) == 1 else done()
        with mock.patch.object(fence, "_shared_check", return_value=check) as chk:
            got = fence.sandbox_proc(name, start, BIND, nouserns=nouserns)
        return got, starts, chk

    def test_other_platforms_never_probe(self):
        """Regression: off the Olares image nothing runs and every sandbox keeps --proc /proc."""
        got, starts, chk = self.decide(olares=False, first=done(1, PROC_ERR))
        self.assertEqual((got, starts), (FRESH, []))
        chk.assert_not_called()

    def test_fresh_proc_preferred_on_olares(self):
        """Olares with procMount (chart 0.2.39): the fresh /proc starts, no shared-proc, no check."""
        got, starts, chk = self.decide(olares=True, first=done())
        self.assertEqual(got, FRESH)
        self.assertEqual(starts[0][0], FRESH)
        chk.assert_not_called()

    def test_proc_error_takes_shared_after_check(self):
        got, _, chk = self.decide(olares=True, first=done(1, PROC_ERR))
        self.assertEqual(got, BIND)
        chk.assert_called_once()
        self.assertEqual(chk.call_args.args[3], ("absent-ok",))

    def test_seat_check_needs_userns_refused(self):
        _, _, chk = self.decide(olares=True, first=done(1, PROC_ERR), nouserns=True)
        self.assertEqual(chk.call_args.args[3], ("absent-ok", "nouserns"))

    def test_failed_check_keeps_fresh_proc(self):
        """Fail closed: a failed check keeps --proc, so the sandbox still refuses to start (never unfenced)."""
        got, _, _ = self.decide(olares=True, first=done(1, PROC_ERR), check=(False, "environ"))
        self.assertEqual(got, FRESH)

    def test_other_errors_and_foreign_lines_do_not_degrade(self):
        for err in (b"bwrap: No permissions to creating new namespace\n",
                    b"python: bwrap: Can't mount proc on /newroot/proc: x\n"):
            fence._SANDBOX_PROC.clear()
            got, _, chk = self.decide(olares=True, first=done(1, err))
            self.assertEqual(got, FRESH, err)
            chk.assert_not_called()

    def test_start_exception_keeps_fresh(self):
        self.olares = True

        def boom(proc, cmd):
            raise OSError("no bwrap")
        self.assertEqual(fence.sandbox_proc("x", boom), FRESH)

    def test_cached_per_sandbox(self):
        self.decide(olares=True, first=done(1, PROC_ERR), name="a")
        got, starts, _ = self.decide(olares=True, first=done(), name="a")
        self.assertEqual((got, starts), (BIND, []))
        got, starts, _ = self.decide(olares=True, first=done(), name="b")
        self.assertEqual((got, len(starts)), (FRESH, 1))

    def test_check_runs_through_the_shared_argv(self):
        """The check's command goes through `start` with the shared args (the sandbox's own argv), not a generic one."""
        self.olares = True
        seen = []

        def start(proc, cmd):
            seen.append((list(proc), cmd))
            return done(1, PROC_ERR) if len(seen) == 1 else done(0)
        self.assertEqual(fence.sandbox_proc("x", start, BIND), BIND)
        proc, cmd = seen[1]
        self.assertEqual(proc, BIND)
        self.assertEqual(cmd[:5], [fence.SANDBOX_PYTHON, "-I", "-S", "-c", fence._SHARED_CHECK])
        self.assertEqual(cmd[-1], "absent-ok")


class Builders(Fixture):
    """Each sandbox puts the decided /proc args in its argv; the default (non-Olares) argv is unchanged."""

    def shared(self, value):
        return mock.patch.object(fence, "sandbox_proc", return_value=list(value))

    def test_market_verify(self):
        s = self.d / "s"
        (s / "pkg").mkdir(parents=True)
        a = market.verify_bwrap_argv(s, s / "pkg", homes=[])
        self.assertEqual(a[a.index("--dev") + 2:a.index("--dev") + 4], FRESH)
        with self.shared([]):
            a = market.verify_bwrap_argv(s, s / "pkg", homes=[])
        self.assertNotIn("--proc", a)
        self.assertEqual(a[1:6], ["--ro-bind", "/", "/", "--dev", "/dev"])

    def test_acceptance(self):
        fresh = acceptance._prefix("/usr/bin/bwrap", self.d, FRESH)
        shared = acceptance._prefix("/usr/bin/bwrap", self.d, BIND)
        self.assertEqual(fresh[5:9], ["--tmpfs", "/", *FRESH])
        self.assertNotIn("--proc", shared)
        self.assertEqual(shared[5:10], ["--tmpfs", "/", *BIND])
        self.assertEqual(fresh[9:], shared[10:])

    def test_acceptance_research_argv_uses_the_decision(self):
        with mock.patch.object(acceptance, "bubblewrap", return_value="/usr/bin/bwrap"), \
                mock.patch.object(fence, "kind", return_value="bubblewrap"), mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(acceptance, "command", return_value="true"), self.shared(BIND) as sp:
            a = acceptance.research_argv(self.d, {})
        self.assertEqual(sp.call_args.args[:2], ("acceptance", acceptance._proc_start))
        self.assertNotIn("--proc", a)
        self.assertIn("/proc", a)

    def test_channel_free(self):
        (self.d / "models.json").write_text("{}")
        exe = self.d / "opencode"
        exe.write_text("")
        with mock.patch.object(channel_free.shutil, "which", return_value="/usr/bin/bwrap"), \
                mock.patch.object(sys, "platform", "linux"):
            fresh, _ = channel_free.command(exe, self.d, 1234, "pw", {})
            with self.shared(BIND) as sp:
                shared, env = channel_free.command(exe, self.d, 1234, "pw", {})
        self.assertEqual(sp.call_args.args[0], "channel_free")
        self.assertIn("--proc", fresh)
        self.assertNotIn("--proc", shared)
        i = shared.index("--ro-bind", shared.index("usr/lib64"))
        self.assertEqual(shared[i:i + 3], BIND)
        self.assertNotIn("pw", " ".join(shared))            # the password still travels in env only
        self.assertEqual(fresh[-6:], shared[-6:])

    def test_report_local(self):
        out = self.d / "o"
        out.mkdir()
        fresh = report_local._prefix(self.d, out, FRESH)
        shared = report_local._prefix(self.d, out, [])
        i = fresh.index("--proc")
        self.assertNotIn("/proc", shared)
        self.assertEqual(fresh[:i] + fresh[i + 2:], shared)

    def test_outbound_sandboxes_ask_for_no_proc(self):
        """M-1: report_local and the seat workflow ask for the no-/proc form (and its check), never the container /proc."""
        out = self.d / "o"
        out.mkdir()
        with self.shared(FRESH) as sp:
            _, fds = workflow._command(self.d, out, {"knowledge_read": False, "output_files": False},
                                       {"timeout_seconds": 5, "cpu_seconds": 5, "memory_mb": 64, "output_bytes": 10})
        for fd in fds:
            os.close(fd)
        self.assertEqual((sp.call_args.args[2], sp.call_args.kwargs), ((), {"nouserns": True, "noproc": True}))
        src = pathlib.Path(report_local.__file__).read_text()
        self.assertIn("fence.sandbox_proc('report_local', _proc_start, (), noproc=True)", src)

    def test_seat_workflow_fresh_keeps_disable_userns(self):
        d, out = self.d / "w", self.d / "o"
        d.mkdir(), out.mkdir()
        with self.shared(FRESH):
            argv, fds = workflow._command(d, out, {"knowledge_read": False, "output_files": False},
                                          {"timeout_seconds": 5, "cpu_seconds": 5, "memory_mb": 64, "output_bytes": 10})
        try:
            self.assertEqual(len(fds), 1)
            opts = options(fds[0])
        finally:
            for f in fds:
                os.close(f)
        self.assertIn("--disable-userns", opts)
        self.assertNotIn("--seccomp", opts)
        self.assertEqual(opts[opts.index("--dev") - 2:opts.index("--dev")], FRESH)

    def test_seat_workflow_shared_uses_seccomp(self):
        d, out = self.d / "w", self.d / "o"
        d.mkdir(), out.mkdir()
        limits = {"timeout_seconds": 5, "cpu_seconds": 5, "memory_mb": 64, "output_bytes": 10}
        with self.shared([]) as sp, mock.patch.object(platform, "machine", return_value="x86_64"):
            argv, fds = workflow._command(d, out, {"knowledge_read": False, "output_files": False}, limits)
        try:
            self.assertEqual(sp.call_args.kwargs, {"nouserns": True, "noproc": True})
            self.assertEqual(len(fds), 2)
            opts = options(fds[0])
            prog = os.read(fds[1], 4096)
        finally:
            for f in fds:
                os.close(f)
        self.assertNotIn("--disable-userns", opts)
        self.assertEqual(opts[opts.index("--seccomp") + 1], str(fds[1]))
        self.assertEqual(prog, fence.userns_seccomp("x86_64"))
        self.assertNotIn("/proc", opts)
        self.assertEqual(argv[:4], [workflow._bwrap(), "--args", str(fds[0]), "--"])

    def test_seat_workflow_unknown_arch_refuses(self):
        d, out = self.d / "w", self.d / "o"
        d.mkdir(), out.mkdir()
        before = set(os.listdir("/proc/self/fd"))
        with self.shared([]), mock.patch.object(fence, "userns_seccomp", return_value=None):
            with self.assertRaises(workflow.BotError) as e:
                workflow._command(d, out, {"knowledge_read": False, "output_files": False},
                                  {"timeout_seconds": 5, "cpu_seconds": 5, "memory_mb": 64, "output_bytes": 10})
        self.assertEqual(str(e.exception), "workflow_unsupported")
        self.assertEqual(set(os.listdir("/proc/self/fd")) - before, set())


class CancelledCommand(Fixture):
    """Security review r4 L-1: a seat job cancelled while _command runs in its thread must not leak the pipe fds."""

    def test_fds_closed_after_cancel(self):
        import asyncio
        import threading
        gate, made = threading.Event(), []

        def slow(*a, **k):
            gate.wait(5)
            r, w = os.pipe()
            os.close(w)
            made.append(r)
            return ["bwrap"], (r,)

        async def main():
            with mock.patch.object(workflow, "_command", side_effect=slow):
                t = asyncio.ensure_future(workflow._command_async(1, 2, 3, 4))
                await asyncio.sleep(0.05)
                t.cancel()
                gate.set()
                with self.assertRaises(asyncio.CancelledError):
                    await t
                for _ in range(100):
                    await asyncio.sleep(0.01)
                    if made:
                        break
                await asyncio.sleep(0.05)
        asyncio.run(main())
        self.assertEqual(len(made), 1)
        with self.assertRaises(OSError):
            os.fstat(made[0])


class Seccomp(unittest.TestCase):
    def test_program_shape(self):
        self.assertIsNone(fence.userns_seccomp("riscv64"))
        for m, arch, nrs in (("x86_64", 0xC000003E, (272, 56)), ("aarch64", 0xC00000B7, (97, 220))):
            prog = fence.userns_seccomp(m)
            ins = [struct.unpack("=HBBI", prog[i:i + 8]) for i in range(0, len(prog), 8)]
            self.assertEqual(ins[0], (0x20, 0, 0, 4))                       # load arch
            self.assertEqual(ins[1][0::3], (0x15, arch))
            ks = {k for code, _, _, k in ins if code == 0x15}
            self.assertTrue({435, *nrs} <= ks, m)
            self.assertIn((0x45, 1, 0, 0x10000000), ins)                     # CLONE_NEWUSER → skip ALLOW → EPERM
            rets = [k for code, _, _, k in ins if code == 0x06]
            self.assertEqual(set(rets), {0x7FFF0000, 0x00050001, 0x00050026})
            for i, (code, jt, jf, _) in enumerate(ins):                       # every jump lands inside the program
                if code in (0x15, 0x35, 0x45):
                    self.assertLess(i + 1 + max(jt, jf), len(ins))
            self.assertEqual(ins[-1][0], 0x06)

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("bwrap") and platform.machine() in ("x86_64", "aarch64"),
                         "bubblewrap seccomp needs Linux x86_64 / aarch64")
    def test_live_userns_refused_processes_still_work(self):
        r, w = os.pipe()
        os.write(w, fence.userns_seccomp())
        os.close(w)
        inner = ("import os, ctypes, subprocess\nl = ctypes.CDLL(None, use_errno=True)\n"
                 "print(l.syscall(435, 0, 0), ctypes.get_errno())\n"
                 "try:\n    os.unshare(os.CLONE_NEWUSER); print('unshared')\nexcept OSError as e:\n    print(e.errno)\n"
                 "print(subprocess.run(['/bin/sh', '-c', 'echo ok'], capture_output=True, text=True).stdout.strip())\n")
        try:
            p = subprocess.run(["bwrap", "--unshare-all", "--unshare-user", "--seccomp", str(r), "--ro-bind", "/", "/",
                                "--proc", "/proc", "--dev", "/dev", "--", fence.SANDBOX_PYTHON, "-I", "-S", "-c", inner],
                               pass_fds=(r,), capture_output=True, text=True, timeout=30)
        finally:
            os.close(r)
        if p.returncode and "namespace" in p.stderr:
            self.skipTest("unprivileged user namespaces unavailable here")
        self.assertEqual(p.stdout.split("\n")[:3], ["-1 38", "1", "ok"], p.stderr)


class CheckScript(unittest.TestCase):
    def run_check(self, *opts):
        with tempfile.TemporaryDirectory(prefix="aj-i3c-", dir=TEST_TMP) as t:
            r = subprocess.run([sys.executable, "-I", "-S", "-c", fence._SHARED_CHECK, os.path.join(t, "absent"), "",
                                str(os.getpid()), *opts], capture_output=True, text=True, timeout=30)
        return set(r.stdout.strip().split(","))

    def test_absent_state_only_with_absent_ok(self):
        """The main fence (no option) still needs its tmpfs-hidden state directory; the five sandboxes never mount it."""
        self.assertIn("state", self.run_check())
        self.assertNotIn("state", self.run_check("absent-ok"))

    def test_noproc_needs_proc_absent_and_witness_unsignallable(self):
        """Outside any sandbox /proc is there and our own pid answers kill(0): both refusals fire."""
        self.assertTrue({"proc", "signal"} <= self.run_check("absent-ok", "noproc"))

    def test_nouserns_flags_an_open_userns(self):
        """Outside any sandbox clone3 answers EINVAL (not the filter's ENOSYS): the seat check refuses."""
        self.assertIn("clone3", self.run_check("absent-ok", "nouserns"))


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bwrap") and os.access(fence.SANDBOX_PYTHON, os.X_OK),
                     "live bubblewrap + /usr/bin/python3 needed")
class Live(Fixture):
    """Through each sandbox's real argv on this machine: the shared form passes the four-part check (plus userns refusal
    for the seat workflow); the fresh-/proc form cannot even see the witness, so the check is not vacuous."""

    def setUp(self):
        super().setUp()
        p = subprocess.run(["bwrap", "--dev-bind", "/", "/", "--unshare-pid", "--", "true"], capture_output=True)
        if p.returncode:
            self.skipTest("unprivileged user namespaces unavailable here")

    def test_each_sandbox_shared_form_passes_the_check(self):
        from agentj.state import state_dir
        root = fence._real(str(state_dir()))
        for name, start, shared, extra in SANDBOXES:
            opts = ("absent-ok", *extra)
            run = lambda args, start=start, shared=shared: start(shared, [fence.SANDBOX_PYTHON, "-I", "-S", "-c",  # noqa: E731
                                                                          fence._SHARED_CHECK, *args])
            ok, why = fence._shared_check(run, root, (), opts)
            self.assertTrue(ok, (name, why))
            run = lambda args, start=start: start(FRESH, [fence.SANDBOX_PYTHON, "-I", "-S", "-c",  # noqa: E731
                                                          fence._SHARED_CHECK, *args])
            ok, why = fence._shared_check(run, root, (), opts)
            self.assertFalse(ok, name)
            self.assertIn("proc" if "noproc" in extra else "witness", why, name)

    def test_seat_isolation_probe_passes_under_shared_proc(self):
        """The seat workflow's own isolation probe (HOME, env, loopback, unix socket, writes, /tmp) under shared-proc."""
        with mock.patch.object(fence, "sandbox_proc", return_value=[]):
            self.assertIsNone(workflow._probe())

    def test_report_engine_runs_without_proc(self):
        """The no-/proc report sandbox still runs a Python program (the report engine needs no /proc)."""
        out = self.d / "o"
        out.mkdir()
        p = subprocess.run(report_local._prefix(self.d, out, []) + [fence.SANDBOX_PYTHON, "-I", "-B", "-c",
                           "import json, os; print(json.dumps([os.path.exists('/proc'), os.getpid()]))"],
                           capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(json.loads(p.stdout)[0])


if __name__ == "__main__":
    unittest.main()
