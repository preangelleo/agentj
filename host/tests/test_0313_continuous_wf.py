"""Approval authority for a live, independently identified Claude child."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import approval_offlist, compose
from test_p0zhh_claude_children import Sources


class LiveChild(Sources):
    async def test_child_ignores_unrelated_foreground_failover(self):
        self.launch()
        self.agent.cur_send = None
        for tool, inp in (
            ('Bash', {'command': 'ls -1'}),
            ('Read', {'file_path': '/tmp/workflow/script.txt'}),
            ('Write', {'file_path': '/tmp/workflow/draft.txt', 'content': 'fixture'}),
            ('Bash', {'command': 'python3 render.py'}),
        ):
            with self.subTest(tool=tool, inp=inp):
                ident = f'child-{len(self.roster.calls)}'
                self.tool(ident, tool, inp, child=True)
                unauthorised = compose.Send('unrelated', 'fixture', 0, text='fixture')
                unauthorised.failover_job = 'unrelated'
                self.agent.cur_send = None
                run = asyncio.to_thread

                async def drift(fn, *args, **kwargs):
                    if fn is approval_offlist.decide:
                        self.agent.cur_send = unauthorised
                    return await run(fn, *args, **kwargs)

                with patch.object(asyncio, 'to_thread', drift):
                    src, result = await self.ask(ident, tool, inp)
                self.assertEqual(src['type'], 'owner_remote')
                self.assertEqual(result, {'behavior': 'allow', 'updatedInput': inp})
        self.assertFalse(any(frame.get('t') == 'ask' for _, frame in self.sent))

    async def test_child_cannot_use_expired_launch_failover_authority(self):
        self.owner.failover_job = 'launch-job'
        self.owner.delivery_allowed = lambda: False
        self.host.failover = SimpleNamespace(delivery=(None, self.owner))
        self.launch()
        self.agent.cur_send = None
        inp = {'command': 'python3 render.py'}
        self.tool('old-child', 'Bash', inp, child=True)
        _, result = await self.ask('old-child', 'Bash', inp)
        self.assertEqual((result['behavior'], result.get('reason')), ('deny', 'authority_changed'))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(LiveChild(name) for name in LiveChild.__dict__ if name.startswith('test_'))
