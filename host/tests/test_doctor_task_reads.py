"""A failed task read must not abort doctor, hide siblings or authorize a partial task."""
import _hermetic  # noqa: F401
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agentj import capability, cli, doctor, tasks
from test_l1 import _state
from test_p113_long_tasks import workflow


class TaskReads(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = _state(tmp.name)
        self.root = Path(tmp.name) / "work"
        self.bad = workflow(self.root, "locked")
        self.good = workflow(self.root, "ok")
        self.enterContext(mock.patch.object(self.st, "agent_config", return_value={"dir": str(self.root)}))

    def test_read_retry_and_close(self):
        path = self.bad / "brief.json"
        for code, attempts in ((errno.EDEADLK, 2), (errno.EAGAIN, 2), (errno.EACCES, 1), (errno.EIO, 1)):
            with self.subTest(code=code), mock.patch("os.read", side_effect=OSError(code, "private")) as read:
                self.assertIsNone(capability._regular(path))
                self.assertEqual(read.call_count, attempts)
                with self.assertRaises(OSError) as closed:
                    os.fstat(read.call_args.args[0])
                self.assertEqual(closed.exception.errno, errno.EBADF)

    def test_transient_read_recovers(self):
        path = self.bad / "brief.json"
        data = path.read_bytes()
        for code in (errno.EAGAIN, errno.EDEADLK):
            with self.subTest(code=code), mock.patch("os.read", side_effect=[OSError(code, "busy"), data]) as read:
                self.assertEqual(capability.brief_raw(self.bad), data)
                self.assertEqual(read.call_count, 2)
                self.assertEqual(read.call_args.args[1], 256 * 1024 + 1)

    def fail_reads(self, failures):
        real_read = os.read
        by_inode = {path.stat().st_ino: code for path, code in failures.items()}

        def read(fd, size):
            code = by_inode.get(os.fstat(fd).st_ino)
            if code is not None:
                raise OSError(code, "private error detail")
            return real_read(fd, size)

        return mock.patch("os.read", read)

    def test_doctor_and_list_keep_siblings(self):
        legacy = workflow(self.root / "workflows", "legacy")
        broken = workflow(self.root, "aaa")
        (broken / "task.json").write_text("{")
        other = workflow(self.root, "other")
        failures = {self.bad / "brief.json": errno.EDEADLK, legacy / "RUN.md": errno.EAGAIN,
                    other / "task.json": errno.EACCES}
        tasks.set_enabled(self.st, str(self.root), "locked", True, "test")
        tasks.set_enabled(self.st, str(self.root), "ok", True, "test")
        out = io.StringIO()
        with self.fail_reads(failures):
            check = doctor.check_tasks(self.st)
            self.assertEqual(cli.tasks_list(self.st, as_json=True, out=out), 0)
        self.assertEqual(check["status"], doctor.WARN)
        rows = {row["id"]: row for row in json.loads(out.getvalue())}
        self.assertTrue(rows["ok"]["enabled"])
        self.assertTrue(rows["locked"]["stale"])
        self.assertIn("JSON", rows["aaa"]["problems"][0])
        for path, name in zip(failures, ("EDEADLK", "EAGAIN", "EACCES")):
            row = rows[path.parent.name]
            self.assertFalse(row["enabled"])
            self.assertIsNone(row["tsha"])
            for msg in (row["problems"][0], check["summary"]):
                self.assertIn("读取失败", msg)
                self.assertIn(str(path.relative_to(self.root)), msg)
                self.assertIn(name, msg)
                self.assertNotIn("private", msg)
                self.assertNotIn(str(self.root), msg)

    def test_doctor_json_continues_after_task_directory_error(self):
        real_brief = capability.brief_raw

        def brief(folder, **kwargs):
            if Path(folder) == self.bad:
                raise OSError(errno.EIO, "private")
            return real_brief(folder, **kwargs)

        # Exercise the real offline check sequence and JSON renderer with unrelated probes stubbed.
        from agentj import auto_update
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for name in vars(doctor):
                if name.startswith("check_") and name != "check_tasks":
                    result = [] if name in ("check_asr", "check_preferences", "check_main_identity") else doctor._c(name, doctor.OK, "")
                    stack.enter_context(mock.patch.object(doctor, name, return_value=result))
            for module, name, value in ((doctor, "State", self.st), (doctor, "_serve_status", {}),
                                        (doctor, "_seen", {}), (doctor.service, "status", {}),
                                        (doctor.service, "legacy_status", {}), (auto_update, "read", {}),
                                        (auto_update, "enabled", False)):
                stack.enter_context(mock.patch.object(module, name, return_value=value))
            stack.enter_context(mock.patch.object(capability, "brief_raw", brief))
            with contextlib.redirect_stdout(out):
                self.assertEqual(doctor.main(as_json=True, offline=True), 0)
        checks = {row["id"]: row for row in json.loads(out.getvalue())["checks"]}
        self.assertIn("check_activity", checks)
        self.assertEqual(checks["tasks"]["status"], doctor.WARN)
        self.assertIn("locked (EIO)", checks["tasks"]["summary"])
        self.assertIn("2 tasks", checks["tasks"]["summary"])

    def test_absent_brief_and_unsafe_files(self):
        brief = self.bad / "brief.json"
        brief.unlink()
        self.assertTrue(tasks.find(str(self.root), "locked")["tsha"])
        for create in (lambda: brief.symlink_to(self.good / brief.name), brief.mkdir,
                       lambda: brief.write_bytes(b"x" * (256 * 1024 + 1))):
            with self.subTest(create=create):
                create()
                self.assertIsNone(capability._regular(brief))
                self.assertIsNone(tasks.find(str(self.root), "locked")["tsha"])
                if brief.is_dir():
                    brief.rmdir()
                else:
                    brief.unlink()
