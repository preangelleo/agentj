"""Native path guard on an Agent J-owned native server; synthetic isolated paths.

0.33.0 zero-intercept tunnel: the fixed control-file target list (uv_list.protected_targets) and its
cards are removed; Agent J's own files are the harness's call (ADR vr-033-zero-intercept-1221)."""
import _hermetic  # noqa: F401
import unittest
from types import SimpleNamespace
from unittest import mock


class NativeGuard(unittest.IsolatedAsyncioTestCase):
    def make(self):
        from agentj.shared_risk import NativePathGuard
        host=SimpleNamespace(st=SimpleNamespace(root='/synthetic/state'),
                             ask=mock.AsyncMock(return_value={'behavior':'allow'}))
        adapter=SimpleNamespace(host=host,cfg={'dir':'/synthetic/project'},kind='codex',tid='owner',proc=SimpleNamespace(pid=123))
        return NativePathGuard(adapter),host
    async def test_native_ordinary_tool_keeps_native_permissions(self):
        guard,host=self.make()
        event={'hook_event_name':'PreToolUse','tool_name':'Edit','tool_input':{'file_path':'/synthetic/project/notes.md'}}
        self.assertEqual(await guard.hook_event(event),{})
        host.ask.assert_not_awaited()
