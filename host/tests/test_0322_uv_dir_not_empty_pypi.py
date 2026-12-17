"""0.31.22: PyPI-source (non-offline) sealed uv tool installs also detach on ENOTEMPTY once,
classify dir_not_empty in uv_failure_class, and preserve rollback integrity."""
import _hermetic  # noqa: F401
import subprocess
from unittest.mock import patch

import test_0334_upgrade_retry as fixtures
from agentj import auto_update as au, support, update, upgrade_diag, upgrade_wheels as wheels


class PyPiToolRace(fixtures._Env):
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
        # PyPI / non-offline command: offline is False / unset, UV_TOOL_DIR is pinned.
        self.cmd = au.Command(["uv", "tool", "install", "--force", "verified.whl"], au.install_env(fixtures.INFO))

    def _pypi_prepare(self, cmd, *a, **kw):
        # Simulate _prepare_update when lock_for(pin.path) is None: returns cmd without offline=True.
        return cmd

    def _manual(self, message, *, sealed=True, rc=2, second_rc=0, second_err=""):
        calls = []
        pin = au.pin_artifact(b"wheel", fixtures.NEW, self.st.root, signed=True) if sealed else None

        def run(cmd, **kw):
            calls.append(list(cmd))
            if len(calls) == 1:
                return subprocess.CompletedProcess(cmd, rc, "", message)
            self.assertFalse(self.prefix.exists())
            self.assertIn("timeout", kw)
            return subprocess.CompletedProcess(cmd, second_rc, "", second_err)

        out = {}
        with patch.object(update, "_install_sleep"):
            status, tail, fields = update._install_attempts(
                run, self.cmd, lambda s: None, out, pin, wheels.PreparationRetry()
            )
        return status, len(calls), {**out, **fields}, tail

    def test_pypi_idle_worker_recovers_once_and_keeps_concurrent_writes(self):
        with patch.object(wheels, "prepare_update", side_effect=self._pypi_prepare):
            result = self.attempt([(2, self.error), 0])
        self.assertEqual((result["result"], result["retry_count"]), ("ok", 1))
        self.assertFalse(self.prefix.exists())
        self.assertEqual(len(self.installs), 2)
        self.assertEqual(self.installs[0], self.installs[1])
        self.assertEqual(self.rollbacks, [])
        saved, = self.prefix.parent.glob(".agentj-interrupted-*/previous/late")
        self.assertEqual(saved.read_text(), "owner")
        self.assertEqual(saved.parents[1].stat().st_mode & 0o777, 0o700)

    def test_pypi_manual_recovers_once_macos_and_linux(self):
        for err in (self.error, self.error.replace("error 66", "error 39")):
            with self.subTest(err=err):
                # Reset prefix between subtests
                for p in self.prefix.parent.glob(".agentj-interrupted-*"):
                    for child in p.rglob("*"):
                        if child.is_file():
                            child.unlink()
                    for child in sorted(p.rglob("*"), reverse=True):
                        if child.is_dir():
                            child.rmdir()
                    p.rmdir()
                self.prefix.mkdir(parents=True, exist_ok=True)
                self.late.write_text("owner")
                self.cmd = au.Command(["uv", "tool", "install", "--force", "verified.whl"], au.install_env(fixtures.INFO))
                rc, count, result, _ = self._manual(err, sealed=True)
                self.assertEqual((rc, count, result["retry_count"]), (0, 2, 1))
                saved, = self.prefix.parent.glob(".agentj-interrupted-*/previous/late")
                self.assertEqual(saved.read_text(), "owner")

    def test_pypi_second_failure_rolls_back_once_and_records_dir_not_empty(self):
        with patch.object(wheels, "prepare_update", side_effect=self._pypi_prepare):
            result = self.attempt([(2, self.error)] * 3)
        self.assertEqual((result["result"], len(self.installs), len(self.rollbacks)), ("rolled_back", 2, 1))
        self.assertEqual(result.get("uv_failure_class"), "dir_not_empty")
        saved, = self.prefix.parent.glob(".agentj-interrupted-*/previous/late")
        self.assertEqual(saved.read_text(), "owner")

    def test_pypi_network_after_fresh_retry_rolls_back_without_third_install(self):
        net_err = "error: Failed to fetch: dns error: failed to lookup address information\n"
        with patch.object(wheels, "prepare_update", side_effect=self._pypi_prepare):
            result = self.attempt([(2, self.error), (1, net_err), 0])
        self.assertEqual((result["result"], len(self.installs), len(self.rollbacks)), ("rolled_back", 2, 1))
        self.assertEqual(result.get("uv_failure_class"), "dns")

    def test_unsealed_pypi_never_detaches(self):
        rc, count, result, _ = self._manual(self.error, sealed=False)
        self.assertEqual((rc, count), (2, 1))
        self.assertTrue(self.late.exists())
        self.assertEqual(list(self.prefix.parent.glob(".agentj-interrupted-*")), [])
        self.assertEqual(result.get("uv_failure_class"), "dir_not_empty")

    def test_uv_failure_class_dir_not_empty_and_metadata(self):
        samples = (
            "error: failed to remove directory `/tmp/x`: Directory not empty (os error 66)",
            "error: failed to remove directory `/tmp/x`: Directory not empty (os error 39)",
            "OSError: [Errno 66] ENOTEMPTY",
        )
        for text in samples:
            with self.subTest(text=text):
                self.assertEqual(upgrade_diag.uv_failure_class(text), "dir_not_empty")
        self.assertIn("dir_not_empty", upgrade_diag.UV_CLASSES)
        self.assertTrue(upgrade_diag.meta_line_ok("uv_failure_class: dir_not_empty"))
        res = {
            "from": "0.31.17",
            "to": fixtures.NEW,
            "result": "rolled_back",
            "rollback": "ok",
            "reason": "uv_failed",
            "step": "install",
            "dependency_source": "pypi",
            "uv_failure_class": "dir_not_empty",
            "retry_count": 1,
        }
        meta = upgrade_diag.metadata_body(res)
        self.assertIn("uv_failure_class: dir_not_empty", meta)
        self.assertTrue(support.metadata_ok(meta))
        full = upgrade_diag.body(res, kind="uv")
        self.assertIn("uv_failure_class: dir_not_empty", full)
