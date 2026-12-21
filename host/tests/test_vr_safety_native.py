"""vr-safety-adjudicate-1219. Exercise the actual pre-tool hooks. No command runs.

0.33.0 zero-intercept: harness calls (git push --force, stripe charges, credential reads, opaque wrappers) no longer
open a fingerprint card or get a host/offline deny, so those tests were removed. CHARGE, FORCE and event() stay:
other suites use them as sample harness calls.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from unittest import mock

import test_p541_material as p541
from _p541_device import finish_phone_touch
from agentj import shared_hook

CHARGE = "stripe charges create --amount 5"
FORCE = "git push --force origin main"


def event(command):
    return {"hook_event_name": "PreToolUse", "session_id": "material-session", "tool_name": "Bash",
            "tool_input": {"command": command}}


class NativeBoundary(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await p541.Material.asyncSetUp(self)
        self.addAsyncCleanup(finish_phone_touch, self.host)

    async def test_approved_off_list_actions_remain_native(self):
        # DECISION-vr-safety-adjudicate-1219 §2: keep off-list native decisions (0.33.0: every harness call is off-list).
        with mock.patch.object(self.host, "ask", side_effect=AssertionError("off-list card")) as ask:
            for command in ("ls", "git status", "git push origin main", "sudo ls", FORCE, CHARGE):
                with self.subTest(command=command):
                    self.assertEqual(await self.agent.hook_event(event(command)), {})
                    self.assertIsNone(shared_hook.fallback("PreToolUse", "claude", event(command), True))
            ask.assert_not_called()
        self.assertFalse([o for _, o in self.sent if o["t"] == "ask"])

    async def test_rejected_authentication_never_opens_fingerprint(self):
        import json
        channel = shared_hook.Channel(self.agent, self.st.root / 'shared-claude.sock')
        for command in (FORCE, 'ls'):
            reader = asyncio.StreamReader()
            reader.feed_data(json.dumps(event(command)).encode() + b'\n')
            reader.feed_eof()
            writer = mock.Mock()
            writer.drain = mock.AsyncMock()
            writer.wait_closed = mock.AsyncMock()
            with mock.patch.object(shared_hook, 'peer_pid', return_value=(None, None)):
                await channel.receive(reader, writer)
            response = json.loads(writer.write.call_args.args[0])
            self.assertEqual(response, {}, command)   # 0.33.0: no host decision either way; the harness decides
        self.assertFalse(self.host.asks)
