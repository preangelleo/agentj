"""vr-0334-integ1-1224: a poll that comes while a busy disk still holds the notice's record must not call it failed."""
import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agentj import background_done, busy, diskq


class NoticeOnABusyDisk(unittest.IsolatedAsyncioTestCase):
    async def test_polls_during_the_write_do_not_lose_the_notice(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        sent = []
        agent = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False, submit=sent.append)
        h = SimpleNamespace(st=SimpleNamespace(root=root, log=Mock()), lang="en", agent=agent, busy=busy.Board(root),
                            stopped=lambda: False, _open_question=lambda: False, hist_add=Mock(return_value={"id": 1}),
                            hist_update=Mock())
        n = background_done.Notifier(h)
        job = busy.item("run:0123456789ab", "QA", "ceo", "QA completed", since=100)
        h.busy.finish({**job, "foreign": False}, 0, 125)
        disk, write = threading.Event(), background_done._write_private
        self.addCleanup(disk.set)

        def slow(path, data):
            disk.wait(20)
            write(path, data)
        with patch.object(background_done, "_write_private", slow):
            send = n.tick(now=1000)
            self.assertIsNotNone(send)
            self.assertEqual(sent, [], "not before its record is on the disk")
            for now in (1002, 1004, 1100):
                self.assertIsNone(n.tick(now=now))
            self.assertEqual(send.state, "pending")
            disk.set()
            await n._waiting
            self.assertTrue(await diskq.aflush())
        self.assertEqual(sent, [send])


if __name__ == "__main__":
    unittest.main()
