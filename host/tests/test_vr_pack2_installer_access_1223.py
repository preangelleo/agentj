"""vr-cloud-small-pack2-1223 #5: "not allowed to look" is not "does not exist" (`agentj` owner installation code).

Python ≤ 3.13: Path.exists() raises PermissionError → a traceback instead of a reason. Python 3.14: it answers False → the
command goes on as if there were no file / no unfinished request. Both must end with one named reason and send nothing.
Run as an ordinary user: root may look anywhere, so the folder below hides nothing from it.
"""
import _hermetic  # noqa: F401
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agentj import installer


class NoAccess(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.locked = self.dir / "locked"
        self.locked.mkdir()
        self.addCleanup(self.locked.chmod, 0o700)          # before tmp.cleanup
        env = patch.dict(os.environ, {"AGENTJ_INSTALLER_OWNER_ISSUER_TOKEN": "fixture"})
        env.start()
        self.addCleanup(env.stop)

    def why(self, output):
        with self.assertRaises(ValueError) as e:
            installer.issue_owner(output, opener=lambda *a, **k: self.fail("network"))
        return e.exception.args[0]

    def test_an_output_folder_it_may_not_look_into(self):
        (self.locked / "code").write_text("an earlier code")
        self.locked.chmod(0o600)                            # private, but no search permission
        self.assertEqual(self.why(self.locked / "code"), "output_path_not_accessible")
        self.assertEqual(self.why(self.locked / "absent"), "output_path_not_accessible")   # it cannot know which one it is

    def test_an_unfinished_request_that_leads_there(self):
        (self.locked / "id").write_text("a" * 32)
        (self.dir / "code.request").symlink_to(self.locked / "id")
        self.locked.chmod(0)
        self.assertEqual(self.why(self.dir / "code"), "unsafe_pending_request")

    def test_missing_and_present_stay_what_they_were(self):
        self.assertFalse(installer._there(self.dir / "absent"))
        self.assertFalse(installer._there(self.dir / "absent" / "below"))
        (self.dir / "file").write_text("")
        self.assertFalse(installer._there(self.dir / "file" / "below"))
        (self.dir / "dangling").symlink_to(self.dir / "absent")
        for name in ("file", "dangling"):
            self.assertEqual(self.why(self.dir / name), "output_exists")


if __name__ == "__main__":
    unittest.main()
