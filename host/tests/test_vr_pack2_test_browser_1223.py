"""vr-cloud-small-pack2-1223 #1: the four real-browser login-card cases of test_p114 were red on every run when the test
browser sat in a Chrome for Testing / Playwright folder: browser.runtime() refuses such a path, chrome_path() gave it out.
"""
import _hermetic  # noqa: F401
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_p114
from agentj import browser


class TestBrowser(unittest.TestCase):
    def test_path_is_one_agentj_accepts(self):
        for folder in ("chrome-linux64", "chrome-linux-arm64", "chrome-headless-shell", "system"):
            with self.subTest(folder=folder), tempfile.TemporaryDirectory(prefix="aj-tb-") as d:
                exe = Path(d, folder, "chrome")
                exe.parent.mkdir()
                exe.write_text("#!/bin/sh\n")
                exe.chmod(0o755)
                with patch.dict(os.environ, {"AGENTJ_TEST_CHROME": str(exe)}):
                    got = test_p114.chrome_path()
                self.assertFalse(browser._testing_binary(got), got)
                self.assertEqual(os.path.realpath(got), os.path.realpath(exe))


if __name__ == "__main__":
    unittest.main()
