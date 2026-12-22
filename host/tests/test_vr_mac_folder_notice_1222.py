"""vr-0332-integ2-1222 a: a folder notice without a page never replaces the result of the work it was about."""
import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agentj import mac_folders


class NoticeWithoutPage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict('os.environ', HOME=tmp.name))
        self.enterContext(patch.object(sys, 'platform', 'darwin'))
        self.enterContext(patch.object(mac_folders, '_WAIT', .05))
        self.folder = Path(tmp.name, 'Downloads')
        # An older or stand-in Host whose notice reports no page id.
        self.host = SimpleNamespace(lang='zh', hist={}, hist_update=Mock(), system_notice=Mock(return_value=None))

    def slow(self, end):
        with mac_folders.access(self.folder):
            deadline = time.monotonic() + 5
            while not self.host.system_notice.called and time.monotonic() < deadline:
                time.sleep(.01)
            time.sleep(.05)                             # the notice is up: the wait ends after it
        return end()

    async def test_the_result_survives(self):
        self.assertEqual(await mac_folders.io(self.host, self.slow, lambda: 'done'), 'done')
        self.host.system_notice.assert_called_once()
        self.host.hist_update.assert_not_called()

    async def test_the_works_own_error_survives(self):
        def fail():
            raise PermissionError('the work itself')
        with self.assertRaisesRegex(PermissionError, 'the work itself'):
            await mac_folders.io(self.host, self.slow, fail)
        self.host.system_notice.assert_called_once()


if __name__ == '__main__':
    unittest.main()
