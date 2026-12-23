"""vr-cloud-small-pack2-1223 #4: four test files left aj-tests-account-home-* folders in the temp directory.

Each starts a helper process that imports _hermetic, then ends it by signal (or it ends itself with os._exit): atexit never
runs there. One case of each runs here with its own TMPDIR, next to a folder of somebody else's that must survive.
"""
import _hermetic  # noqa: F401
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _testtmp import TEST_TMP

HERE = Path(__file__).resolve().parent
CASES = ("test_p248_run_ledger.Ledger.test_crash_matrix_no_replay_and_report_survives",
         "test_p0308_local_record.Record.test_wrong_baseline_or_path_escape_has_zero_writes",
         "test_p0308_local_relink.Relink.test_legacy_arbitrary_package_entry_is_not_relinked",
         "test_p0322_task_create.Create.test_unverified_nonterminal_source_cannot_create_even_ordinary",
         "test_p0329_relay_full.Journey.test_no_key_refuses_before_any_card_or_child")


class Leftover(unittest.TestCase):
    def test_nothing_of_ours_stays(self):
        for case in CASES:
            with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="aj-lo-", dir=TEST_TMP) as d:
                other = Path(d, "aj-tests-account-home-somebody")
                other.mkdir()
                r = subprocess.run([sys.executable, "-m", "unittest", case], cwd=HERE, env={**os.environ, "TMPDIR": d},
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                self.assertEqual([p.name for p in Path(d).glob("aj-*")], [other.name])


if __name__ == "__main__":
    unittest.main()
