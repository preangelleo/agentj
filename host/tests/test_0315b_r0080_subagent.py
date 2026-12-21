"""R-0083 item 2 (st_L59cK): work the owner's turn launched keeps its attribution when the MAIN thread's turn ends or the
conversation is compacted; a real cancellation of that work (TaskStop / its own stop notification) still ends it.

Shared Claude: a compaction is SessionStart(source=compact) in the same session — it ended nothing, so the owner's
native task launches (and their cancellations) must survive it (red before: shared_turn_origin.launched wiped them).
Independent Claude: a sub-agent's permission request in flight while the main thread's turn ends and the host's own
completion notice starts is still the owner's; after its own stop notification a new request is no longer the owner's.
0.33.0 zero-intercept tunnel: every harness call is passed on (allow, reason "harness") whatever its source, so these
tests pin the source attribution only, not a refusal.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import unittest
from unittest import mock

import test_0313_systurn_autonomy as autonomy
from agentj import approval_offlist, host_turns, shared_turn_origin
from agentj.background_done import CompletionSend
import test_0313_systurn_ux as ux
from test_0315b_r0080_task_scope import only_own_tests

STEP = ('Bash', {'command': 'python3 -m unittest test_acceptance'})


class SharedCompaction(autonomy.SharedOwnerAutomation):
    def compact(self, source='compact'):
        self.actor._note_background('SessionStart', {'hook_event_name': 'SessionStart', 'session_id': self.sid,
                                                     'source': source})

    def complete(self):
        with mock.patch.object(self.actor, 'read_transcript'):
            self.actor._finish_stop('Fixture Stop')
        self.actor.cur_send = None
        self.actor.phone_turn = False
        self.actor._host_turn('running')
        self.actor._turn_begins('completion-prompt')
        trusted = shared_turn_origin.notification_trusted(self.actor, ['own'])
        shared_turn_origin.completed(self.actor, ['own'], trusted, finished=True, prompt='completion-prompt')
        return trusted

    async def follow_up(self):
        with host_turns.native_completion_request(self.h):
            return (await self.h.ask(*STEP, _harness_permission=True))['behavior']

    async def test_compaction_keeps_the_owner_launch(self):
        self.launch()
        self.compact()
        self.assertTrue(self.complete())
        self.assertEqual('allow', await self.follow_up())

    async def test_clear_still_ends_it(self):
        self.launch()
        self.compact('clear')
        self.assertFalse(self.complete())
        self.assertEqual('allow', await self.follow_up())      # 0.33.0: not trusted, but the tunnel never refuses

    async def test_real_cancellation_survives_compaction(self):
        self.launch()
        self.actor._note_background('PostToolUse', {'hook_event_name': 'PostToolUse', 'session_id': self.sid,
                                                    'tool_use_id': 'stop-own', 'tool_name': 'TaskStop',
                                                    'tool_input': {'task_id': 'own'}, 'tool_response': {}})
        self.compact()
        self.assertFalse(self.complete())
        self.assertEqual('allow', await self.follow_up())      # 0.33.0: not trusted, but the tunnel never refuses


class HostedChildAcrossTurns(ux.HostedChild):
    async def inflight(self, during):
        self.launch()
        self.agent.cur_send = None
        entered, resume = asyncio.Event(), asyncio.Event()
        actual = asyncio.to_thread

        async def hold(fn, *a, **k):
            if fn is approval_offlist._record:      # 0.33.0: the tunnel's audit write (decide() is gone)
                entered.set()
                await resume.wait()
            return await actual(fn, *a, **k)
        with mock.patch.object(asyncio, 'to_thread', hold):
            task = asyncio.create_task(self.child_asks('late', 'Bash', {'command': 'printf x > child.txt'}, 0.0))
            await asyncio.wait_for(entered.wait(), 3)
            during()
            resume.set()
            return await task

    def host_notice_turn(self):
        notice = CompletionSend(0, '[Agent J system notice] done', ['k'])
        self.agent.cur_send = notice
        self.roster.sent('notice', notice)
        self.note('system', subtype='init', user_message_uuids=['notice'])
        self.note('user', uuid='notice', isReplay=True)

    async def test_main_turn_end_does_not_end_the_owner_sub_agent(self):
        def during():
            self.note('result')
            self.host_notice_turn()
        src, res = await self.inflight(during)
        self.assertEqual((src['type'], res['behavior']), ('owner_remote', 'allow'), res.get('message'))

    async def test_real_sub_agent_cancellation_still_ends_it(self):
        src, res = await self.inflight(lambda: self.note(
            'system', subtype='task_notification', status='stopped', tool_use_id='agent-call',
            task_id='native-child', run_id='native-run'))
        self.assertEqual(res['behavior'], 'allow')     # 0.33.0: the in-flight call is passed on, no state re-check
        src, res = await self.child_asks('after', 'Bash', {'command': 'printf x > child-2.txt'}, 0.0)
        self.assertNotEqual('owner_remote', src['type'])


only_own_tests(SharedCompaction, autonomy.SharedOwnerAutomation)
only_own_tests(HostedChildAcrossTurns, ux.HostedChild)

if __name__ == '__main__':
    unittest.main()
