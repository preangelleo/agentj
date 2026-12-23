"""btrfs: the first listing of a folder through a handle that was open before the files were written shows the folder as it was
when it was opened (Linux 6.5 and later), until the handle is rewound. `tasks create` and the local record both write through
such a handle and then check what they wrote. The rule is played here, so that it is tested on every file system."""
import _hermetic  # noqa
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentj import local_record, task_create

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class Btrfs:
    """os.open / lseek / listdir / close as they behave on btrfs for a folder handle."""

    def __enter__(self):
        self.seen, real = {}, {k: getattr(os, k) for k in ("open", "lseek", "listdir", "close")}
        self.stale = 0

        def open_(*a, **k):
            fd = real["open"](*a, **k)
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                self.seen[fd] = set(real["listdir"](fd))
            return fd

        def lseek(fd, pos, how):
            if (pos, how) == (0, os.SEEK_SET):
                self.seen.pop(fd, None)
            return real["lseek"](fd, pos, how)

        def listdir(path="."):
            names = real["listdir"](path)
            old = self.seen.pop(path, None) if isinstance(path, int) else None      # Python rewinds after each listing
            if old is None:
                return names
            self.stale += set(names) != old
            return [n for n in names if n in old]

        def close(fd):
            self.seen.pop(fd, None)
            return real["close"](fd)
        self.patches = [mock.patch.object(os, k, f) for k, f in (("open", open_), ("lseek", lseek), ("listdir", listdir), ("close", close))]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *_):
        for p in self.patches:
            p.stop()


class HeldFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-i3-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "work"
        self.root.mkdir(mode=0o700)

    def test_the_stand_in_shows_the_folder_as_it_was_opened(self):
        with Btrfs() as fs:
            fd = os.open(self.root, DIR)
            (self.root / "a").write_text("x")
            self.assertEqual((os.listdir(fd), os.listdir(fd), fs.stale), ([], ["a"], 1))
            os.close(fd)

    def test_tasks_create_publishes_on_btrfs(self):
        value = {"task": {"v": 1, "id": "new-work", "title": {"zh": "新任务", "en": "New work"}, "schedule": "0 8 * * *", "tz": "local",
                          "prompt_file": "PROMPT.md", "dry_run_prompt_file": "PROMPT.md", "mode": "normal", "enabled": False, "needs": [],
                          "outputs": ["reports/result.md"]}, "prompt": "Do the requested work, then verify and report."}
        prepared = task_create.contract(value)
        with Btrfs():
            fd, identity = task_create._open_root(str(self.root))
            try:
                task_create._publish_unlocked(str(self.root), fd, identity, prepared, lambda: True)
            finally:
                os.close(fd)
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / "new-work").iterdir()},
                         {"task.json": prepared["task_raw"], "PROMPT.md": prepared["prompt_raw"]})
        self.assertEqual(list((self.root / ".agentj-task-staging").iterdir()), [])

    def test_a_local_record_reads_back_what_it_wrote_on_btrfs(self):
        content = {"record.json": b"{}\n", "source/one.txt": b"1"}
        with Btrfs():
            held = os.open(self.root, DIR)
            try:
                for path, body in content.items():
                    local_record.write(held, path, body)
                self.assertEqual(local_record.inventory(held), content)
            finally:
                os.close(held)


if __name__ == "__main__":
    unittest.main()
