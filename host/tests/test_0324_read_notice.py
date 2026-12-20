"""A protected shared read may only surface a fixed, local verification hint."""
import unittest
from unittest.mock import patch

import test_shared_read_dialog as read
from agentj import shared_read_dialog


class ProtectedReadNotice(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = read.Paired.asyncSetUp
    card = read.Paired.card
    tap = read.Paired.tap

    async def test_signed_choice_then_protection_stays_local(self):
        self.h.lang = 'zh'
        seen = []

        def record(text):
            seen.append((getattr(self.h, 'notice_local', False), text))

        with patch.object(self.h, 'agent_notice', side_effect=record):
            await self.desk.poll()
            self.tap(await self.card(self.desk.task), 1)
            with patch.object(shared_read_dialog, '_protected', return_value=True):
                await self.desk.task
        self.send.assert_not_called()
        self.assertEqual(seen, [(True, '这次读取需要额外验证，请在 Agent J 主机上处理。')])
        self.assertFalse(getattr(self.h, 'notice_local', False))
