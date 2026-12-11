"""R-0098 item 2 (paid st_HF_SI2): when a background job ends, the host pushes the VERDICT on the last line of that job's
own report to the owner's phone as one notice, even when the main Agent never replies this turn.

Only the exact report path frozen in the host's launch record (busy_launch first sight) is read: same job, regular file
opened O_NOFOLLOW, size cap, written after the job started, last non-empty line `VERDICT: …` only (redacted, bounded)."""
import _hermetic  # noqa: F401
import asyncio
import os
import pwd
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from agentj import background_done, busy, busy_launch

KEY = "run:0123456789ab"


class Verdict(unittest.TestCase):
    def setUp(self):
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.agent = SimpleNamespace(status="working", q=asyncio.Queue(), is_down=lambda: False)   # main Agent busy
        self.agent.submit = self.agent.q.put_nowait
        board = busy.Board(self.root)
        board.launch = busy_launch.Launch(self.root)
        self.h = SimpleNamespace(st=SimpleNamespace(root=self.root, log=Mock()), lang="zh", agent=self.agent, busy=board,
                                 stopped=lambda: False, _open_question=lambda: False,
                                 hist_add=Mock(return_value={"id": 1}), hist_update=Mock(),
                                 task_notice=Mock())
        self.n = background_done.Notifier(self.h)
        self.report = self.root / "REPORT-job.md"
        self.since = time.time() - 60

    def launch(self, report=None, key=KEY):
        self.h.busy.launch.jobs[key] = {"who": "QA", "label": "夜间回填", "report": str(report or self.report)}

    def write(self, text, path=None):
        (path or self.report).write_text(text, encoding="utf-8")

    def end(self, report=None, key=KEY, label="夜间回填", prepare=True):
        job = busy.item(key, "QA", "ceo", label, since=self.since, report=str(report or self.report))
        self.h.busy.finish({**job, "foreign": False}, 0, time.time())
        if prepare:
            asyncio.run(self.n.prepare())

    def notices(self):
        return [c.args[0] for c in self.h.task_notice.call_args_list]

    def test_verdict_is_pushed_once_while_agent_is_busy(self):
        self.write("# 报告\n第一节内容，不该推\n\nVERDICT: PASS — 3 项全绿\n")
        self.launch()
        self.end()
        self.assertEqual(len(self.notices()), 1)
        self.assertIn("PASS — 3 项全绿", self.notices()[0])
        self.assertIn("夜间回填", self.notices()[0])
        self.assertNotIn("第一节内容", self.notices()[0])
        asyncio.run(self.n.prepare())
        self.assertEqual(len(self.notices()), 1, "one push per job end")

    def test_verdict_is_redacted_and_bounded(self):
        self.write("VERDICT: FAIL 详见 /home/alice/logs/run.log " + "x" * 600 + "\n")
        self.launch()
        self.end()
        text, = self.notices()
        self.assertNotIn("/home/alice", text)
        self.assertLess(len(text), 400)

    def test_no_verdict_line_pushes_nothing(self):
        self.write("VERDICT: PASS\n后来又写了一行\n")
        self.launch()
        self.end()
        self.assertEqual(self.notices(), [])

    def test_other_jobs_report_is_not_read(self):
        other = self.root / "REPORT-other.md"
        self.write("VERDICT: PASS\n", other)
        self.launch()                                   # this job's record names its own report (missing)
        self.end(report=other)                          # the receipt claims the other job's report
        self.assertEqual(self.notices(), [])

    def test_report_shared_with_a_running_job_is_not_read(self):
        self.write("VERDICT: PASS\n")
        self.launch()
        self.h.busy.outside = [busy.item("run:aaaaaaaaaaaa", None, "ceo", "another", since=self.since, report=str(self.report))]
        self.end()
        self.assertEqual(self.notices(), [])

    def test_report_older_than_the_job_is_not_read(self):
        self.write("VERDICT: PASS\n")
        old = self.since - 3600
        os.utime(self.report, (old, old))
        self.launch()
        self.end()
        self.assertEqual(self.notices(), [])

    def test_changed_path_is_not_read(self):
        moved = self.root / "REPORT-moved.md"
        self.write("VERDICT: PASS\n", moved)
        self.write("VERDICT: PASS\n")
        self.launch()
        self.end(report=moved)                          # item rewritten after first sight
        self.assertEqual(self.notices(), [])

    def test_unrecorded_job_is_not_read(self):
        self.write("VERDICT: PASS\n")
        self.end()                                      # no host launch record (foreign)
        self.assertEqual(self.notices(), [])

    def test_symlink_is_not_followed(self):
        real = self.root / "real.md"
        self.write("VERDICT: PASS\n", real)
        self.report.symlink_to(real)
        self.launch()
        self.end()
        self.assertEqual(self.notices(), [])

    def test_oversize_report_is_not_read(self):
        self.write("x\n" * (background_done.VERDICT_FILE_MAX // 2 + 10) + "VERDICT: PASS\n")
        self.launch()
        self.end()
        self.assertEqual(self.notices(), [])

    def test_relative_path_is_not_read(self):
        self.write("VERDICT: PASS\n")
        self.launch(report="REPORT-job.md")
        self.end(report="REPORT-job.md")
        self.assertEqual(self.notices(), [])

    def test_secret_on_the_verdict_line_is_hidden(self):
        fake = "AKIA" + "Q3EGRKX7" + "PLM2VN4B"   # access-key shape privacy.redact hides (as test_p0388)
        self.write(f"VERDICT: FAIL key {fake} leaked into the log\n")
        self.launch()
        self.end()
        text, = self.notices()
        self.assertNotIn(fake, text)
        self.assertIn("FAIL", text)

    def test_owner_switched_completion_reports_off_pushes_nothing(self):
        self.h.preferences = {"background_done": {"enabled": False}}
        self.write("VERDICT: PASS\n")
        self.launch()
        self.end()
        self.assertEqual(self.notices(), [])

    def test_two_jobs_ending_together_on_one_report_read_nothing(self):
        self.write("VERDICT: PASS\n")
        other = "run:aaaaaaaaaaaa"
        self.launch()
        self.launch(key=other)
        self.end(prepare=False)
        self.end(key=other)                             # both receipts drained in the same poll
        self.assertEqual(self.notices(), [])

    def test_label_comes_from_first_sight_not_the_receipt(self):
        self.write("VERDICT: PASS\n")
        self.launch()
        self.end(label="改写后的标签")
        text, = self.notices()
        self.assertIn("夜间回填", text)
        self.assertNotIn("改写后的标签", text)

    def test_english_owner_gets_english_notice(self):
        self.h.lang = "en"
        self.write("VERDICT: PASS\n")
        self.launch()
        self.end()
        text, = self.notices()
        self.assertTrue(text.startswith("Background job"), text)
        self.assertIn("PASS", text)


if __name__ == "__main__":
    unittest.main()
