"""Agent J delete names the failed step without printing raw exception details."""
import contextlib
import errno
import io
import json
import shutil
from unittest import mock

from test_p0308_trashbin import Base

from agentj import cli, trash


class DeleteDiagnostics(Base):
    def delete(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            cli.main(["delete", *map(str, args)])
        self.assertEqual(raised.exception.code, 1)
        return output.getvalue()

    def test_directory_failure_identifies_step_and_errno(self):
        source = self.file("render/clip.txt")
        for step, operation, error, phrase, reason in (
            ("open_trash", "ensure", errno.EROFS, "打开回收站", "文件系统为只读"),
            ("inspect_source", "measure", errno.EACCES, "检查原路径", "权限不足"),
            ("move_to_trash", "_rename", errno.ENOSPC, "移入回收站", "磁盘空间不足"),
        ):
            with self.subTest(operation=operation), mock.patch.object(
                trash, operation, side_effect=OSError(error, "private backend details", "/private/path")
            ):
                text = self.delete(source.parent)
                self.assertIn(phrase, text)
                self.assertIn(reason, text)
                self.assertNotIn("private", text)
                [row] = json.loads(self.delete("--json", source.parent))["results"]
                self.assertEqual((row["status"], row["stage"], row["why"]),
                                 ("failed", step, errno.errorcode[error]))
                self.assertTrue(source.is_file())

    def test_refusal_in_plain_language_preserves_json(self):
        missing = self.work / "missing"
        self.assertIn("原路径不存在", self.delete(missing))
        self.assertEqual(json.loads(self.delete("--json", missing)),
                         {"results": [{"status": "refused", "why": "missing"}]})

    def test_failed_entry_write_keeps_source_and_continues_batch(self):
        first = self.file("first/a.txt")
        second = self.file("second/b.txt")
        save_meta = trash._save_meta

        def save(entry, meta):
            if meta["path"] == str(first.parent):
                raise OSError(errno.ENOSPC, "private backend details")
            save_meta(entry, meta)

        with mock.patch.object(trash, "_save_meta", side_effect=save):
            output = json.loads(self.delete("--json", first.parent, second.parent))
        failure, success = output["results"]
        self.assertEqual((failure["status"], failure["stage"], failure["why"]),
                         ("failed", "create_entry", "ENOSPC"))
        self.assertEqual(success["status"], "trashed")
        self.assertTrue(first.is_file())
        self.assertFalse(second.exists())
        self.assertEqual(len(trash.entries()), 1)

    def test_failed_final_record_points_to_recoverable_item(self):
        source = self.file("render/clip.txt", "content")
        save_meta = trash._save_meta

        def save(entry, meta):
            if meta["method"]:
                raise OSError(errno.EROFS, "private backend details")
            save_meta(entry, meta)

        with mock.patch.object(trash, "_save_meta", side_effect=save):
            [row] = json.loads(self.delete("--json", source.parent))["results"]
        self.assertEqual((row["status"], row["stage"], row["why"]),
                         ("metadata_failed", "save_entry", "EROFS"))
        self.assertFalse(source.exists())
        self.assertEqual(trash.restore(row["id"])["status"], "restored")
        self.assertEqual(source.read_text(), "content")

    def test_verified_copy_reports_source_removal_denial(self):
        source = self.file("render/clip.txt")
        with mock.patch.object(trash, "_rename", side_effect=OSError(errno.EXDEV, "cross-device")), \
             mock.patch.object(trash, "_remove", side_effect=OSError(errno.EACCES, "private backend details")):
            [row] = json.loads(self.delete("--json", source.parent))["results"]
        self.assertEqual((row["status"], row["stage"], row["why"]),
                         ("source_left", "remove_source", "EACCES"))
        self.assertTrue(source.exists())
        self.assertEqual((self.base / trash.ENTRIES / row["id"] / trash.ITEM / source.name).read_text(), "x")

    def test_cross_device_copy_reports_aggregated_os_error_without_paths(self):
        source = self.file("render/clip.txt")
        error = shutil.Error([("/private/source", "/private/destination", "[Errno 13] private backend details")])
        with mock.patch.object(trash, "_rename", side_effect=OSError(errno.EXDEV, "cross-device")), \
             mock.patch.object(trash, "_copy", side_effect=error):
            text = self.delete(source.parent)
        self.assertIn("权限不足", text)
        self.assertNotIn("private", text)
        self.assertTrue(source.exists())
