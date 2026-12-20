"""Task directory probes must distinguish missing definitions from I/O failures."""
import _hermetic  # noqa: F401
import errno
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agentj import doctor, tasks


class TaskDirectories(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.st = mock.Mock(tasks_path=self.root / "state.json")
        self.st.exists.return_value = True
        self.st.agent_config.return_value = {"dir": str(self.root)}
        self.locked = self.task("locked")
        self.task("ok")
        digest = tasks.find(str(self.root), "ok")["tsha"]
        self.assertTrue(digest)
        self.st.tasks_path.write_text(json.dumps({"on": {"ok": {"tsha": digest}}}))

    def task(self, name):
        folder = self.root / name
        folder.mkdir(parents=True)
        spec = dict(v=1, id=folder.name, title={"zh": "日报", "en": "Daily"}, schedule="0 8 * * *",
                    tz="local", prompt_file="RUN.md", dry_run_prompt_file="DRYRUN.md", mode="normal",
                    enabled=False, needs=[], outputs=["reports/report.md"])
        (folder / "task.json").write_text(json.dumps(spec))
        (folder / "RUN.md").write_text("Daily report")
        return folder

    @unittest.skipUnless(os.name == "posix", "requires POSIX directory permissions")
    def test_chmod_zero_and_file_failures(self):
        self.assertEqual(doctor.check_tasks(self.st)["status"], doctor.OK)
        self.assertTrue(tasks.find(str(self.root), "locked")["tsha"])
        self.addCleanup(self.locked.chmod, self.locked.stat().st_mode & 0o777)
        self.locked.chmod(0)
        if os.access(self.locked, os.X_OK):
            self.skipTest("process can traverse mode 000 directories")
        with self.assertRaises(PermissionError) as denied:
            (self.locked / "task.json").read_bytes()
        self.assertEqual(denied.exception.errno, errno.EACCES)
        check = doctor.check_tasks(self.st)
        self.assertEqual(check["status"], doctor.WARN)
        self.assertIn("2 tasks, 1 enabled", check["summary"])
        self.assertIn("locked/task.json (EACCES)", check["summary"])

        errors = {(self.task("busy") / "task.json").stat().st_ino: errno.EDEADLK,
                  (self.task("workflows/later") / "RUN.md").stat().st_ino: errno.EAGAIN}
        read = os.read

        def fail(fd, size):
            code = errors.get(os.fstat(fd).st_ino)
            if code:
                raise OSError(code, "private")
            return read(fd, size)

        with mock.patch("os.read", fail):
            check = doctor.check_tasks(self.st)
            rows = {r["id"]: r for r in tasks.rows(self.st, str(self.root))}
        self.assertEqual(check["status"], doctor.WARN)
        self.assertIn("4 tasks, 1 enabled", check["summary"])
        self.assertTrue(rows["ok"]["enabled"])
        for name, detail in (("locked", "locked/task.json (EACCES)"), ("busy", "busy/task.json (EDEADLK)"),
                             ("later", "workflows/later/RUN.md (EAGAIN)")):
            problem = rows[name]["problems"][0]
            self.assertIn("读取失败", problem)
            self.assertIn(detail, problem)
            self.assertIn(problem, check["summary"])
            self.assertIsNone(rows[name]["tsha"])
            self.assertFalse(rows[name]["enabled"])

    def test_directory_stat_failure_and_duplicate(self):
        self.task("workflows/locked")
        real = os.lstat

        def stat(path, *args, **kwargs):
            if path == str(self.locked):
                raise OSError(errno.EIO, "private")
            return real(path, *args, **kwargs)

        with mock.patch("os.lstat", stat):
            check = doctor.check_tasks(self.st)
            copies = [r for r in tasks.discover(str(self.root)) if r["id"] == "locked"]
        self.assertEqual(check["status"], doctor.WARN)
        self.assertIn("locked (EIO)", check["summary"])
        self.assertNotIn("private", check["summary"])
        self.assertNotIn(str(self.root), check["summary"])
        self.assertEqual(len(copies), 2)
        self.assertTrue(all(r["problems"] and r["tsha"] is None for r in copies))

    def test_failed_probe_does_not_echo_invalid_folder_name(self):
        folder = self.root / "private\ntext"
        folder.mkdir()
        real = os.lstat

        def stat(path, *args, **kwargs):
            if path == str(folder / "task.json"):
                raise PermissionError(errno.EACCES, "private", path)
            return real(path, *args, **kwargs)

        with mock.patch("os.lstat", stat):
            check = doctor.check_tasks(self.st)
            rows = tasks.rows(self.st, str(self.root))
        self.assertEqual(check["status"], doctor.WARN)
        self.assertIn("[invalid]/task.json (EACCES)", check["summary"])
        self.assertNotIn("private", json.dumps([check, rows]))
        self.assertNotIn("\n", check["summary"])

    def test_missing_marker_and_symlinks(self):
        (self.root / "empty").mkdir()
        (self.root / "alias").symlink_to(self.locked, target_is_directory=True)
        marker = self.locked / "task.json"
        marker.unlink()
        marker.symlink_to(self.root / "ok/task.json")
        rows = tasks.discover(str(self.root))
        self.assertEqual([r["id"] for r in rows], ["locked", "ok"])
        self.assertIsNone(rows[0]["tsha"])
        self.assertIn("not a regular file", rows[0]["problems"][0])
