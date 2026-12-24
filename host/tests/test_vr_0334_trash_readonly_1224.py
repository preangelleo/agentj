"""The daily sweep deletes read-only directories in our own trash (a 0555 directory kept its files, and every day reported an
error), and nothing outside the trash changes for it."""
import _hermetic  # noqa: F401
import os
import stat
import time
import unittest

import test_p0308_trashbin as p0308
from agentj import trash


class ReadOnly(p0308.Base):
    def bin(self, *modes):
        """Trashes work/d with a chain of directories of these modes, each with a file; returns the sweep a week later."""
        top = d = self.work / "d"
        for i in range(len(modes)):
            d = d / f"n{i}"; d.mkdir(parents=True); (d / "f").write_text("x")
        for link, to in getattr(self, "links", {}).items():
            (top / "n0" / link).symlink_to(to)
        for i, mode in reversed(list(enumerate(modes))):
            os.chmod(top.joinpath(*(f"n{j}" for j in range(i + 1))), mode)
        self.eid = trash.put(str(top))["id"]
        trash.confirm(self.eid)
        return trash.sweep(now=time.time() + 7 * p0308.DAY)

    def test_read_only_directories_are_deleted(self):
        for modes in ((0o555,), (0o555, 0o755, 0o500)):
            with self.subTest(modes=[oct(m) for m in modes]):
                r = self.bin(*modes)
                self.assertEqual((r["purged"], r["errors"]), (1, 0))
                self.assertFalse((self.base / trash.ENTRIES / self.eid).exists())

    def test_a_link_in_a_read_only_directory_leaves_its_target_alone(self):
        out = self.home / "outside"; (out / "sub").mkdir(parents=True); (out / "keep").write_text("mine")
        os.chmod(out / "sub", 0o555); os.chmod(out, 0o555)
        self.links = {"dir": out, "file": out / "keep", "dangling": self.home / "nowhere"}
        r = self.bin(0o555)
        self.assertEqual((r["purged"], r["errors"]), (1, 0))
        self.assertEqual((out / "keep").read_text(), "mine")
        self.assertEqual([stat.S_IMODE(os.stat(p).st_mode) for p in (out, out / "sub")], [0o555, 0o555])


if __name__ == "__main__":
    unittest.main()
