"""0311 system-report-journey: a background completion that no owner turn launched only reports.

jfj7 (continuation.begin) added 「后台任务已结束。请回复「继续」确认下一步。」 to every completion without a live
owner chain, so the phone showed the reminder instead of the report. The reminder stays for owner-launched work
whose chain can no longer continue (DECISION-1204 兜底) until 董事长 12-06 removed the generic reminder."""
import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from agentj import background_done, busy, continuation


class CompletionReminder(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.agent = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False, kind="claude")
        self.agent.submit = self.agent.q.put_nowait
        self.h = SimpleNamespace(st=SimpleNamespace(root=self.root, log=Mock()), lang="zh", preferences={},
                                 agent=self.agent, busy=busy.Board(self.root), stopped=lambda: False,
                                 _open_question=lambda: False, hist_add=Mock(return_value={"id": 2}),
                                 hist_update=Mock())
        self.agent.host = self.h
        self.h.background_done = background_done.Notifier(self.h)

    def completion(self, **extra):
        job = busy.item("run:journey", "fixture", "ceo", "QA completed job", since=998)
        self.h.busy.finish({**job, "foreign": False, **extra}, 0, 1000)
        send = self.h.background_done.tick(now=1000)
        self.assertIsNotNone(send)
        self.h.hist_add.reset_mock()
        self.agent.cur_send = send
        continuation.begin(self.h, send)
        return send

    def reminders(self):
        return [c for c in self.h.hist_add.call_args_list if "继续" in c.args[1]]

    def test_completion_no_owner_turn_launched_has_no_reminder(self):
        send = self.completion()
        self.assertIsNone(send.continuation)
        self.assertEqual([], self.reminders())
        self.assertFalse(send.owner_launched)

    def test_owner_launched_completion_whose_chain_ended_reports_without_a_reminder(self):
        """董事长 12-06: nothing for the owner to do at the completion itself → nothing posted; a step refused later in this
        turn names itself (test_0312_continue_card)."""
        send = self.completion(chain="c-owner")
        self.assertTrue(send.owner_launched)
        self.assertIsNone(getattr(send, "owner_chain", None))      # no live launch record → no grant
        self.assertIsNone(send.continuation)
        self.assertEqual([], self.reminders())


if __name__ == "__main__":
    unittest.main()
