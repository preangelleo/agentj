"""Mac temporary unlock notices, including owner close and expiry after restart."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from agentj.text import one
from agentj import doctor, elevate, fence, self_unlock as su, state


class MacRelockNotice(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMP")))
        self.root = Path(tmp)
        self.st = types.SimpleNamespace(root=self.root, log=mock.Mock(), exists=lambda: True,
            agent_config=lambda: {"fence": False, "dir": tmp})
        self.host = types.SimpleNamespace(st=self.st, agent_notice=mock.Mock())
        self.enterContext(mock.patch.object(su, "record_edits", return_value=None))
        self.enterContext(mock.patch.object(sys, "platform", "darwin"))

    def check_end(self, text):
        self.assertIn("解锁期间新开的会话，重启后才恢复隔离", text)
        self.assertIn("请现在重启这些会话", text)
        self.assertIn("Please restart those sessions", text)
        self.assertNotIn("已恢复只读", text)
        self.assertIn("请现在重启这些会话", one("zh", text))
        self.assertNotIn("Please restart", one("zh", text))
        self.assertIn("Please restart those sessions", one("en", text))
        self.assertNotIn("请现在重启", one("en", text))

    def test_mac_card(self):
        zh = su._summary(False, 1800, ["/synthetic"])
        en = su._summary(True, 1800, ["/synthetic"])
        self.assertIn("批准后 30 分钟", zh)
        self.assertIn("解锁期间新开的会话，重启后才恢复隔离", zh)
        self.assertNotIn("自动恢复只读", zh)
        self.assertIn("Sessions started while unlocked", en)
        self.assertIn("only after you restart them", en)
        self.assertNotIn("Re-locks", en)

    async def test_expired_on_resume(self):
        su._write(self.st, {"until": time.time()-1})
        await su.resume(self.host)
        self.assertFalse((self.root/su.FILE).exists())
        self.host.agent_notice.assert_called_once()
        self.check_end(self.host.agent_notice.call_args.args[0])

    async def test_timer(self):
        end = time.time()-1
        su._write(self.st, {"until": end})
        await su._relock_at(self.host, end)
        self.host.agent_notice.assert_called_once()
        self.check_end(self.host.agent_notice.call_args.args[0])

    async def test_owner(self):
        su._write(self.st, {"until": time.time()+300})
        reply = await su.request(self.host, {"op":"off"}, None)
        self.assertTrue(reply["ok"])
        self.host.agent_notice.assert_called_once()
        self.check_end(self.host.agent_notice.call_args.args[0])
        await su._relock_at(self.host, time.time()-1)
        self.host.agent_notice.assert_called_once()
        out = io.StringIO()
        with mock.patch.object(state, "State", return_value=self.st), mock.patch.object(elevate, "client_request", return_value=reply), contextlib.redirect_stdout(out):
            su.cmd(types.SimpleNamespace(off=True, status=False))
        self.check_end(out.getvalue())

    def test_status(self):
        with mock.patch.object(state, "State", return_value=self.st), mock.patch.object(fence, "ro_problem", return_value=None):
            for until in (time.time()+300, time.time()-1):
                su._write(self.st, {"until": until})
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    su.cmd(types.SimpleNamespace(off=False, status=True))
                for text in (out.getvalue(), doctor.check_fence(self.st)["summary"]):
                    self.assertIn("解锁期间新开的会话，重启后才恢复隔离", text)
                    self.assertIn("only after you restart them", text)

    def test_linux_still_dynamic(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertIn("批准后 30 分钟自动恢复只读", su._summary(False,1800,[]))
            self.assertIn("Re-locks 30 min after you allow", su._summary(True,1800,[]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
