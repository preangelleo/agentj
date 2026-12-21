"""Independent 0.31.3 workflow capacity and parked-wait regressions."""
import asyncio
import json
import socket
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import test_0313_child_approval_expiry as child_approval
import test_p0zhh_claude_children as native
import test_rtaj_permtool as permissions
from agentj import claude_children, permtool


class RosterCapacity(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = native.Sources.asyncSetUp
    note = native.Sources.note
    tool = native.Sources.tool
    launch = native.Sources.launch
    complete = native.Sources.complete
    ask = native.Sources.ask

    def start_child(self, index):
        call, task, run = f'call-{index}', f'child-{index}', f'run-{index}'
        self.tool(call, 'Agent', {'run_in_background': True})
        self.note('system', subtype='task_started', task_type='local_agent',
                  tool_use_id=call, task_id=task, run_id=run)
        return dict(tool_use_id=call, task_id=task, run_id=run)

    async def test_live_child_keeps_local_write_after_roster_rolls_over(self):
        self.launch()
        first = self.roster.children['agent-call']
        self.roster.sent('later-nonce', self.owner)
        self.note('user', uuid='later-nonce', isReplay=True)
        for index in range(claude_children.KEEP):
            ids = self.start_child(index)
            self.note('system', subtype='task_notification', status='completed', **ids)
        self.note('result')
        self.agent.cur_send = None
        first.launch.until = time.monotonic() - 1
        first.launch.wall = time.time() - 1
        self.assertFalse(first.ended)
        self.assertTrue(first.launch.authority_live())

        inp = {'command': 'printf fixture > rollout.txt'}
        self.tool('first-child-write', 'Bash', inp, child=True)
        source, result = await self.ask('first-child-write', 'Bash', inp)
        self.assertEqual((source['type'], result['behavior'], result.get('reason')),
                         ('owner_remote', 'allow', None))
        self.assertIs(self.roster.children.get('agent-call'), first)
        self.assertLessEqual(len(self.roster.children), claude_children.KEEP)

    async def test_full_live_roster_trims_only_as_children_finish(self):
        with mock.patch.object(claude_children, 'KEEP', 2):
            self.launch()
            self.roster.sent('later-nonce', self.owner)
            self.note('user', uuid='later-nonce', isReplay=True)
            ids = [self.start_child(index) for index in range(3)]
            self.assertEqual(set(self.roster.children), {'agent-call', 'call-0', 'call-1', 'call-2'})
            self.agent.cur_send = None
            inputs = {'write-a': {'command': 'printf fixture > a.txt'},
                      'write-b': {'command': 'printf fixture > b.txt'}}
            for ident, inp in inputs.items():
                self.tool(ident, 'Bash', inp, child=True)
            for ident, inp in inputs.items():
                _, result = await self.ask(ident, 'Bash', inp)
                self.assertEqual(result['behavior'], 'allow')
            self.note('system', subtype='task_notification', status='completed', **ids[1])
            self.complete()
            self.assertEqual(set(self.roster.children), {'call-0', 'call-2'})


class ParkedCallDeadline(unittest.TestCase):
    setUp = permissions.PermissionLink.setUp
    frame = permissions.PermissionLink.frame
    answer = permissions.PermissionLink.answer
    call = permissions.PermissionLink.call

    def park(self):
        waiter, request, result = self.call('original', .15)
        barrier, marker, marker_result = self.call('barrier', 2)
        self.host.sendall((json.dumps({'t': 'park', 'id': request['id']}) + '\n').encode())
        self.answer(marker)
        barrier.join(1)
        self.assertEqual(marker_result[0]['behavior'], 'allow')
        return waiter, request, result

    def test_parked_call_can_receive_owner_answer_after_old_deadline(self):
        with mock.patch.object(permtool, 'CHILD_PARK_MAX', .30, create=True):
            waiter, request, result = self.park()
            waiter.join(.45)  # Past both the initial wait and the shortened legacy ceiling.
            if result:
                self.assertEqual(self.frame(), {'t': 'cancel', 'id': request['id']})
            self.answer(request)
            waiter.join(1)
        self.assertEqual(result, [{'behavior': 'allow', 'updatedInput': {'fixture': True}}])

    def test_parked_call_still_ends_on_deny_abort_or_host_close(self):
        waiter, request, result = self.park()
        self.answer(request, 'deny')
        waiter.join(1)
        self.assertEqual(result[0]['behavior'], 'deny')

        waiter, request, result = self.park()
        self.link.cancel('original')
        self.assertEqual(self.frame(), {'t': 'cancel', 'id': request['id']})
        self.answer(request)
        waiter.join(1)
        self.assertEqual(result[0]['behavior'], 'deny')

        waiter, _, result = self.park()
        self.host.shutdown(socket.SHUT_WR)
        waiter.join(1)
        self.assertEqual(result, [{'behavior': 'deny', 'message': permtool.DENY_NO_SERVE}])

    def test_outer_idle_and_call_timeout_is_scoped_to_managed_permission_server(self):
        from agentj.agent import ClaudeAgent

        host = SimpleNamespace()
        agent = host.agent = ClaudeAgent(host, {'kind': 'claude', 'dir': '/tmp'})
        for research in (False, True):
            argv = agent.argv(None, research=research)
            servers = json.loads(argv[argv.index('--mcp-config') + 1])['mcpServers']
            with self.subTest(research=research):
                self.assertEqual(servers['agentj'].get('timeout'), None if research else 2**31 - 1)


class ParkedCallRoster(unittest.IsolatedAsyncioTestCase):
    setUp = child_approval.ChildExpiry.setUp
    asyncSetUp = child_approval.ChildExpiry.asyncSetUp
    begin = child_approval.ChildExpiry.begin
    until = child_approval.ChildExpiry.until
    no_native_question = child_approval.ChildExpiry.no_native_question
    renew = child_approval.ChildExpiry.renew
    note = native.Sources.note
    tool = native.Sources.tool
    launch = native.Sources.launch

    async def test_signed_renewal_resumes_the_same_call_after_stream_churn(self):
        task, old = await self.begin()
        await self.until(lambda: getattr(old, 'parked_renewal', None))
        self.host.ask_ttl = 2
        for index in range(claude_children.KEEP):
            self.tool(f'other-read-{index}', 'Bash', {'command': 'ls'}, child=True)
        self.assertFalse(task.done())
        receipt = await self.renew(old)
        self.assertEqual((receipt['ok'], receipt.get('original_call_waiting')), (True, True))
        fresh = await self.until(lambda: next(iter(self.host.asks.values()), None))
        self.assertNotEqual(old.rid, fresh.rid)
        self.assertNotEqual(old.envelope['nonce'], fresh.envelope['nonce'])
        self.assertEqual(old.input_sha, fresh.input_sha)
        await self.host._answer(self.remote, self.phone.answer(self.host._ask_msg(fresh, self.remote), True))
        await asyncio.gather(self.no_native_question(), self.until(task.done))
        await task
        self.assertEqual([frame for frame in self.link_frames if frame['t'] == 'answer'],
                         [{'t': 'answer', 'id': 7, 'behavior': 'allow',
                           'updatedInput': {'command': 'printf protected-fixture'}}])
