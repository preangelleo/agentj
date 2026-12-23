"""vr-cloud-host-test-env-1222: a stop asked in the moment an order ends is answered with the order's state, not `order_busy`.

The CEO writes result.json first; its guardian then holds the order's claim for some milliseconds to write the exit proof. A stop
through the `dispatch` tool or `agentj order stop` in that moment answered "Error: order_busy" (1 of 180 real stops). Only stop
waits: launch and resume still refuse at once (test_p359_core)."""
import _hermetic  # noqa: F401,I001
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from _testtmp import TEST_TMP  # noqa: E402
from agentj.core import dispatcher, orders  # noqa: E402

BRIEF = {"goal": "g", "scope": {"write": ["r.txt"]}, "verify": ["v"], "timebox": 1, "report": "head"}


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux directory-flock contract")
class StopWhileClaimed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ajbusy-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "p").mkdir()
        self.o = orders.create(project=str(self.root / "p"), prompt_text="x", title="t", brief=BRIEF, parent={"kind": "cli"},
                               st_root=self.root / "st")
        self.o.write_result({"state": "done", "exit_code": 0, "head": {}, "verdict": "done"})
        self.held, self.release = threading.Event(), threading.Event()

        def hold():                                   # its own descriptor, as the guardian process has
            with dispatcher._claim(self.o):
                self.held.set()
                self.release.wait(20)
        self.holder = threading.Thread(target=hold)
        self.holder.start()
        self.addCleanup(self.holder.join, 20)
        self.addCleanup(self.release.set)
        self.assertTrue(self.held.wait(10))

    def stop(self):
        return dispatcher.tool({"action": "stop", "id": self.o.id}, parent={"kind": "cli"}, allowed_roots=[],
                               st_root=self.root / "st")

    def test_stop_waits_for_the_exit_proof(self):
        answers = []
        asked = threading.Thread(target=lambda: answers.append(self.stop()))
        asked.start()
        time.sleep(0.3)
        early = list(answers)
        self.release.set()
        asked.join(20)
        self.assertEqual((early, answers), ([], [f"order {self.o.id}: done"]))

    def test_a_claim_that_never_ends_is_still_reported(self):
        with mock.patch.object(dispatcher, "_STOP_CLAIM", 0.2, create=True):
            self.assertEqual(self.stop(), "Error: order_busy")


if __name__ == "__main__":
    unittest.main()
