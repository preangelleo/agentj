"""The self-edit exception belongs only to a live, direct owner's request."""
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock

from agentj import approval_level, fence, owner_call, provenance as p, self_unlock, state


class OwnerScope(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory(dir=os.environ.get("TEST_TMP")))
        self.enterContext(mock.patch.dict(os.environ, {"HOME": home, "PATH": "/usr/bin:/bin"}, clear=True))
        pkg = Path(home) / ".local/share/uv/tools/agentj"
        pkg.mkdir(parents=True)
        self.edit = {"file_path": str(pkg / "example.py"), "source": p.phone()}
        self.enterContext(mock.patch.object(state, "State", return_value=types.SimpleNamespace(root=Path(home))))
        self.enterContext(mock.patch.object(self_unlock, "unlocked", return_value=1))
        self.enterContext(mock.patch.object(fence, "self_code_paths", return_value=[str(pkg)]))

    def protected(self):
        return approval_level._own_code("Edit", self.edit)

    async def test_only_direct_owner(self):
        for source in (p.phone(), p.terminal()):
            with self.subTest(source=source["kind"]), p.request_source(source), owner_call.request(lambda: True):
                self.assertFalse(self.protected())
        with p.paired_request(lambda: True):
            self.assertFalse(self.protected())
        with p.paired_request(lambda: False):
            self.assertTrue(self.protected())

    async def test_other_turns_keep_self_protection(self):
        for source in (None, p.HostFriend(kind="friend_task"), p.hook_owner("a"*22, "test", "0"*64),
                       p.email_owner("x@example.org"), p.email_guest("x@example.org"), p.system(),
                       p.wechat_task("test"), p.automation("demo"), p.telegram_forward(1)):
            with self.subTest(source=p.normalize(source)["kind"]), p.request_source(source), owner_call.request(lambda: True):
                self.assertTrue(self.protected())

    async def test_missing_stale_or_task_authority(self):
        self.assertTrue(self.protected())
        with p.request_source(p.phone()), owner_call.request(lambda: False):
            self.assertTrue(self.protected())
        with p.task_run(owner=True), p.request_source(p.phone()), owner_call.request(lambda: True):
            self.assertTrue(self.protected())
