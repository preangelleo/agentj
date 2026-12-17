"""Verified offline tool installs only. Keep concurrent writes out of the replacement."""
import _hermetic  # noqa: F401
import subprocess
from unittest.mock import patch

import test_0334_upgrade_retry as fixtures
from agentj import auto_update as au, update, upgrade_wheels as wheels


class ToolRace(fixtures._Env):
    def setUp(self):
        super().setUp()
        self.prefix = self.root / "tools/agentj"
        self.prefix.mkdir(parents=True)
        self.late = self.prefix / "late"
        self.late.write_text("owner")
        self.error = f"error: failed to remove directory `{self.prefix}`: Directory not empty (os error 66)\n"
        self.info = patch.dict(fixtures.INFO, where=str(self.prefix))
        self.info.start()
        self.addCleanup(self.info.stop)
        self.cmd = au.Command(["uv", "tool", "install", "--force", "verified.whl"], au.install_env(fixtures.INFO))
        self.cmd.offline = True

    def test_idle_worker_recovers_once_and_keeps_concurrent_writes(self):
        with patch.object(wheels, "prepare_update", side_effect=lambda cmd,*a,**kw: self.offline(cmd)):
            result = self.attempt([(2, self.error), 0])
        self.assertEqual((result["result"], result["retry_count"]), ("ok", 1))
        self.assertFalse(self.prefix.exists())
        self.assertEqual(self.installs[0], self.installs[1])
        self.assertEqual(self.rollbacks, [])
        saved, = self.prefix.parent.glob(".agentj-interrupted-*/previous/late")
        self.assertEqual(saved.read_text(), "owner")
        self.assertEqual(saved.parents[1].stat().st_mode & 0o777, 0o700)

    def test_second_failure_rolls_back_once(self):
        with patch.object(wheels, "prepare_update", side_effect=lambda cmd,*a,**kw: self.offline(cmd)):
            result = self.attempt([(2, self.error)] * 3)
        self.assertEqual((result["result"], len(self.installs), len(self.rollbacks)), ("rolled_back", 2, 1))

    def offline(self, cmd):
        cmd.offline = True
        return cmd

    def manual(self, message, *, change=None, allowed=None, rc=2, sealed=True):
        calls = []
        pin = au.pin_artifact(b"wheel", fixtures.NEW, self.st.root, signed=True) if sealed else None
        def run(cmd, **kw):
            calls.append(list(cmd))
            if len(calls) == 1:
                if change:
                    change(pin)
                return subprocess.CompletedProcess(cmd, rc, "", message)
            self.assertFalse(self.prefix.exists())
            self.assertIn("timeout", kw)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        out = {}
        with patch.object(update, "_install_sleep"):
            status, _, fields = update._install_attempts(run, self.cmd, lambda s: None, out, pin,
                                                         wheels.PreparationRetry(), start_allowed=allowed)
        return status, len(calls), {**out, **fields}

    def test_manual_or_phone_linux_empty_destination(self):
        rc, count, result = self.manual(self.error.replace("error 66", "error 39"))
        self.assertEqual((rc, count, result["retry_count"]), (0, 2, 1))

    def test_other_directory_permission_and_wrong_exit_are_not_retried(self):
        for text, code in [(self.error.replace(str(self.prefix), "/elsewhere"), 2),
                           (self.error.replace("error 66", "error 13"), 2), (self.error, 1)]:
            self.assertEqual(self.manual(text, rc=code)[:2], (code, 1))
            self.assertTrue(self.late.exists())

    def test_replaced_prefix_not_moved(self):
        def swap(pin):
            self.prefix.rename(self.root / "original")
            self.prefix.mkdir()
        self.assertEqual(self.manual(self.error, change=swap)[:2], (2, 1))
        self.assertTrue(self.prefix.is_dir())

    def test_retry_rechecks_artifact(self):
        rc, calls, fields = self.manual(self.error, change=lambda pin: pin.path.unlink())
        self.assertEqual((rc, calls, fields["reason"]), (1, 1, au.ARTIFACT_CHANGED))

    def test_retry_obeys_stop(self):
        checks = iter([True, False])
        self.assertEqual(self.manual(self.error, allowed=lambda: next(checks))[:2], (2, 1))
        self.assertEqual(list(checks), [])

    def test_no_unsealed_fallback(self):
        self.cmd.offline = False
        self.assertEqual(self.manual(self.error, sealed=False)[:2], (2, 1))
        self.assertTrue(self.late.exists())

    def test_network_after_fresh_retry_does_not_start_a_third_install(self):
        with patch.object(wheels, "prepare_update", side_effect=lambda cmd, *a, **kw: self.offline(cmd)):
            result = self.attempt([(2, self.error), 1, 0])
        self.assertEqual((result["result"], len(self.installs), len(self.rollbacks)), ("rolled_back", 2, 1))

    def test_rollback_after_runtime_preparation_never_detaches(self):
        recovery = au.recovery_commands
        def repair(info, path, *, fetch=False, retry=None):
            if retry is not None:
                retry.used = True
            return recovery(info, path, fetch=fetch, retry=retry)
        def child(argv, **kw):
            if "--python" not in argv:
                return subprocess.CompletedProcess(argv, 1, "", "install failed\n")
            return subprocess.CompletedProcess(argv, 2, "", self.error)
        with patch.object(au, "recovery_commands", side_effect=repair), \
             patch.object(au.subprocess, "run", side_effect=child), \
             patch.object(wheels, "for_rollback", side_effect=lambda cmd, pin: self.offline(cmd)), \
             patch.object(wheels, "run_tool", wraps=wheels.run_tool) as installs:
            self.attempt([], runner_extra=lambda _: au.quiet)
        self.assertEqual(installs.call_count, 1)
        self.assertTrue(self.late.is_file())
