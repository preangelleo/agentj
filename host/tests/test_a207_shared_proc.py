"""Olares Market A-207 (2026-12-02, chairman-approved; ADR-A207-shared-proc): the Market chart no longer sets procMount,
so in that pod bubblewrap cannot mount a fresh /proc. Only on the Olares image and only for that exact bwrap error the
fence keeps the container's /proc ("fence: shared-proc"), after a self-check through the same argv. Everything else —
other Linux hosts, other errors, macOS — keeps the old answer. All state hermetic (fake HOME / state under TEST_TMP)."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP  # noqa: E402
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from agentj import doctor, fence
from agentj.state import State

PROC_ERR = b"bwrap: Can't mount proc on /newroot/proc: Operation not permitted\n"


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-a207-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        d = pathlib.Path(self.tmp.name)
        self.work = d / "work"
        self.work.mkdir()
        self.st = State(d / "state")
        self.st.init()
        for flag, val in ((fence.SHARED_PROC, False), (fence.PRIVATE_DEV, True)):
            old = flag[0]
            flag[0] = val
            self.addCleanup(flag.__setitem__, 0, old)
        fence._probe_cache.clear()
        self.addCleanup(fence._probe_cache.clear)
        self.runs = []
        self.logged = []
        self.st.log = lambda ev, **kw: self.logged.append((ev, kw))   # noqa: E731
        self.olares = False
        gate = mock.patch.object(fence, "shared_proc_allowed", side_effect=lambda: self.olares)
        gate.start()
        self.addCleanup(gate.stop)

    def fake_bwrap(self, *, proc_ok: bool, other_error: bool = False):
        """bwrap stand-in: the fresh /proc mount fails unless proc_ok; other_error = a failure that is not the proc mount."""
        def run(argv, **kw):
            self.runs.append(list(argv))
            if other_error:
                return subprocess.CompletedProcess(argv, 1, b"", b"bwrap: No permissions to creating new namespace\n")
            if "--proc" in argv and not proc_ok:
                return subprocess.CompletedProcess(argv, 1, b"", getattr(self, "err", PROC_ERR))
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return mock.patch.object(fence.subprocess, "run", side_effect=run)

    def problem(self, *, olares: bool, proc_ok: bool = False, check_ok=True, other_error: bool = False, err=PROC_ERR):
        self.olares = olares
        self.err = err
        chk_kw = {"side_effect": check_ok} if isinstance(check_ok, BaseException) else {"return_value": check_ok}
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(fence.shutil, "which", return_value="/usr/bin/bwrap"), \
                mock.patch.object(fence, "shared_proc_check", **chk_kw) as chk, \
                mock.patch.object(fence, "apparmor_userns_restricted", return_value=False), \
                self.fake_bwrap(proc_ok=proc_ok, other_error=other_error):
            why = fence.problem(self.st, str(self.work))
        return why, chk

    def argv(self):
        return fence.bwrap_argv(self.st, str(self.work))


class Decision(Fixture):
    def test_non_olares_linux_unchanged(self):
        """Regression: an ordinary Linux host with the same proc-mount error stays bwrap_failed, argv keeps --proc."""
        why, chk = self.problem(olares=False)
        self.assertEqual(why, "bwrap_failed")
        self.assertFalse(fence.SHARED_PROC[0])
        chk.assert_not_called()
        self.assertTrue(all("--proc" in a for a in self.runs))
        self.assertIn("--proc", self.argv())
        self.assertEqual(fence.mode(), "full")

    def test_full_fence_still_preferred_on_olares(self):
        """An Olares pod that can mount /proc (old chart, procMount) keeps the full fence: no fallback, no self-check."""
        why, chk = self.problem(olares=True, proc_ok=True)
        self.assertIsNone(why)
        self.assertFalse(fence.SHARED_PROC[0])
        chk.assert_not_called()
        a = self.argv()
        self.assertEqual(a[a.index("--proc") + 1], "/proc")

    def test_olares_proc_error_takes_shared_proc_after_check(self):
        why, chk = self.problem(olares=True)
        self.assertIsNone(why)
        self.assertTrue(fence.SHARED_PROC[0])
        chk.assert_called_once()
        self.assertEqual(fence.mode(), "shared-proc")
        a = self.argv()
        self.assertNotIn("--proc", a)
        for kept in ("--unshare-pid", "--as-pid-1", "--die-with-parent", "--new-session"):
            self.assertIn(kept, a, kept)
        tmpfs = [a[i + 1] for i, x in enumerate(a) if x == "--tmpfs"]
        self.assertIn(os.path.realpath(self.st.root), tmpfs, "the state directory stays hidden")
        self.assertIn(("fence_shared_proc", {"result": "on"}), self.logged)

    def test_check_exception_or_second_start_error_leaves_flags_off(self):
        """Security review L-2: no path leaves SHARED_PROC on without a passed check; PRIVATE_DEV is restored, not forced."""
        fence.PRIVATE_DEV[0] = False
        with self.assertRaises(ValueError):          # (the real check catches everything; this proves the finally)
            self.problem(olares=True, proc_ok=False, check_ok=ValueError("boom"))
        self.assertFalse(fence.SHARED_PROC[0])
        self.assertFalse(fence.PRIVATE_DEV[0], "a host without devpts keeps the PTY block")
        fence._probe_cache.clear()
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            if "--proc" in argv:
                return subprocess.CompletedProcess(argv, 1, b"", PROC_ERR)
            raise subprocess.TimeoutExpired(argv, 10)
        self.olares = True
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(fence.shutil, "which", return_value="/usr/bin/bwrap"), \
                mock.patch.object(fence, "apparmor_userns_restricted", return_value=False), \
                mock.patch.object(fence.subprocess, "run", side_effect=run):
            self.assertEqual(fence.problem(self.st, str(self.work)), "bwrap_failed")
        self.assertFalse(fence.SHARED_PROC[0])

    def test_verified_shared_proc_survives_a_later_failing_key(self):
        """Security review R2-1: key A verified → key B fails → A's argv keeps shared-proc (no stale "OK" + --proc)."""
        why, _ = self.problem(olares=True)
        self.assertIsNone(why)
        other = self.work.parent / "gone"
        with mock.patch.object(sys, "platform", "linux"), mock.patch.object(fence.shutil, "which", return_value="/usr/bin/bwrap"), \
                mock.patch.object(fence, "apparmor_userns_restricted", return_value=False), \
                mock.patch.object(fence, "shared_proc_check", return_value=False), self.fake_bwrap(proc_ok=False):
            self.assertEqual(fence.problem(self.st, str(other)), "bwrap_failed")
        self.assertTrue(fence.SHARED_PROC[0])
        self.assertIsNone(fence.problem(self.st, str(self.work)))
        self.assertNotIn("--proc", self.argv())

    def test_only_bwraps_own_proc_line_counts(self):
        """Security review I-1: the error must be bwrap's own line, not the words anywhere (a path, a later message)."""
        why, chk = self.problem(olares=True, err=b"bwrap: Can't chdir to /x/Can't mount proc on /newroot/proc: \n")
        self.assertEqual(why, "bwrap_failed")
        chk.assert_not_called()

    def test_argv_needs_the_olares_gate_too(self):
        """A stray flag alone never drops --proc (second line of defence); on Olares the image's /usr/bin/bwrap is used."""
        fence.SHARED_PROC[0] = True
        self.assertIn("--proc", self.argv())
        self.olares = True
        a = self.argv()
        self.assertNotIn("--proc", a)
        self.assertEqual(a[0], "/usr/bin/bwrap")

    def test_failed_self_check_never_runs_unfenced(self):
        why, _ = self.problem(olares=True, check_ok=False)
        self.assertEqual(why, "bwrap_failed")
        self.assertFalse(fence.SHARED_PROC[0])
        self.assertIn("--proc", self.argv())

    def test_other_bwrap_errors_do_not_degrade(self):
        why, chk = self.problem(olares=True, other_error=True)
        self.assertEqual(why, "bwrap_failed")
        self.assertFalse(fence.SHARED_PROC[0])
        chk.assert_not_called()

    def test_shared_proc_only_on_the_olares_image(self):
        mock.patch.stopall()           # the real gate, not the fixture's stand-in
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertFalse(fence.shared_proc_allowed())
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch("agentj.olares_supervisor.enabled", return_value=False):
            self.assertFalse(fence.shared_proc_allowed())
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch("agentj.olares_supervisor.enabled", return_value=True):
            self.assertTrue(fence.shared_proc_allowed())
        for var in ("AGENTJ_OLARES", "OLARES_ROUTER_URL", "AGENTJ_SHARED_PROC"):     # a variable never grants it
            with mock.patch.dict(os.environ, {var: "1"}), mock.patch.object(sys, "platform", "linux"):
                self.assertFalse(fence.shared_proc_allowed(), var)

    def test_macos_profile_untouched(self):
        fence.SHARED_PROC[0] = True        # even a stray flag never reaches the macOS profile
        prof, _ = fence.sbpl_profile(self.st, str(self.work))
        self.assertIn("(deny process-info*)", prof)
        self.assertIn("(deny signal)", prof)


class Doctor(Fixture):
    def row(self):
        with mock.patch.object(fence, "problem", return_value=None), mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(doctor.shutil, "which", return_value="/usr/bin/bwrap"):
            return doctor.check_fence(self.st)

    def test_doctor_names_shared_proc(self):
        fence.SHARED_PROC[0] = True
        r = self.row()
        self.assertEqual(r["status"], doctor.OK)
        self.assertIn("fence: shared-proc", r["summary"])
        self.assertEqual(r["mode"], "shared-proc")

    def test_doctor_full_fence_unchanged(self):
        r = self.row()
        self.assertEqual(r["summary"], "bubblewrap 可用 / bubblewrap works (unprivileged user namespaces)")
        self.assertNotIn("mode", r)


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("bwrap"), "needs Linux bubblewrap")
class RealCheck(Fixture):
    """The self-check itself on this kernel: through the shared-proc argv it passes; run without the fence the same
    script must fail (negative control: it can see and read the witness, same pid namespace)."""

    def setUp(self):
        super().setUp()
        probe = subprocess.run(["bwrap", "--dev-bind", "/", "/", "--unshare-pid", "--", "true"], capture_output=True)
        if probe.returncode:
            self.skipTest("unprivileged user namespaces unavailable here")

    def test_check_passes_through_shared_proc_fence(self):
        self.olares = True
        fence.SHARED_PROC[0] = True
        fence.PRIVATE_DEV[0] = False       # this test only checks /proc; the host /dev keeps it independent of devpts
        self.st.perm_dir.mkdir(mode=0o700, exist_ok=True)       # problem() creates it before any start
        self.assertTrue(fence.shared_proc_check(self.st, str(self.work)), self.logged)

    def test_check_fails_without_the_fence(self):
        w = subprocess.Popen(["sleep", "30"], env={"PATH": "/usr/bin:/bin", "AGENTJ_FENCE_WITNESS": "1"})
        try:
            r = subprocess.run([sys.executable, "-I", "-S", "-c", fence._SHARED_CHECK, str(self.st.root), "agentperm",
                                str(w.pid)], capture_output=True, text=True, timeout=10)
        finally:
            w.kill()
            w.wait()
        self.assertEqual(r.returncode, 3)
        bad = set(r.stdout.strip().split(","))
        self.assertTrue({"pidns", "environ", "root", "state"} <= bad, bad)


if __name__ == "__main__":
    unittest.main()


class PeerPrompt(Fixture):
    """Security review M-1: a Claude peer takes its system prompt (owner profile, friend context) on argv; under shared-proc
    the main Agent could read it from /proc, so that turn is refused (fenced Codex / OpenCode keep file / env)."""

    def test_claude_peer_refused_under_shared_proc(self):
        import asyncio
        from types import SimpleNamespace as NS
        from agentj import peer_session
        fence.SHARED_PROC[0] = True
        ps = object.__new__(peer_session.PeerSessions) if hasattr(peer_session, "PeerSessions") else None
        if ps is None:
            self.skipTest("no PeerSession class")
        ps.host = NS(st=self.st, agent_cfg={"kind": "claude", "dir": str(self.work)})
        ps.store = NS(session_id=lambda *a: None)
        with mock.patch.object(peer_session.PeerSessions, "_exe", return_value="/usr/bin/true"), \
                mock.patch.object(fence, "problem", return_value=None), \
                mock.patch.object(peer_session, "sandbox_dir", return_value=self.work / "box"), \
                mock.patch.object(peer_session.PeerSessions, "system_prompt", return_value="PROFILE-SECRET"), \
                mock.patch.object(peer_session.PeerSessions, "_claude_argv", side_effect=AssertionError("prompt on argv")):
            r = asyncio.run(ps._turn("f1", {"id": "f1"}, {}, "hi", 0))
        self.assertEqual((r.error, r.detail), ("fence", "shared_proc_prompt"))

    def test_peer_refusal_reads_the_real_argv(self):
        """Security review R2-3: the last word is the wrapped argv itself — a Claude prompt never runs without --proc."""
        import asyncio
        from types import SimpleNamespace as NS
        from agentj import peer_session
        ps = object.__new__(peer_session.PeerSessions)
        ps.host = NS(st=self.st)
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(peer_session, "fenced", return_value=["/usr/bin/bwrap", "--unshare-pid", "--", "claude"]), \
                mock.patch.object(peer_session.PeerSessions, "_run", side_effect=AssertionError("ran")):
            out = asyncio.run(ps._execute("claude", ["claude", "--system-prompt", "P"], str(self.work), {}, "hi", 0, {}))
        self.assertEqual(out[2], "shared_proc_prompt")
        with mock.patch.object(peer_session, "fenced", return_value=["/usr/bin/bwrap", "--proc", "/proc", "--", "claude"]), \
                mock.patch.object(peer_session.PeerSessions, "_run", return_value=("o", "", 0)):
            out = asyncio.run(ps._execute("claude", ["claude", "--system-prompt", "P"], str(self.work), {}, "hi", 0, {}))
        self.assertEqual(out[2], 0, "full fence: the turn runs")
