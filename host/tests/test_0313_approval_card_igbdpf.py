"""Compare the actual hosted Claude waiter and local approval audit."""
import _hermetic
import asyncio
import subprocess
from pathlib import Path
from unittest import mock

from agentj import approvals
import test_0313_child_approval_expiry as fixture


class HostedApproval(fixture.ChildExpiry):
    async def assert_delivered_once(self, task, ask, output, command):
        answer = self.phone.answer(self.host._ask_msg(ask, self.remote), True)
        await asyncio.gather(self.host._answer(self.remote, answer), self.host._answer(self.remote, answer))
        await asyncio.wait_for(asyncio.gather(self.no_native_question(command), task), 2)
        answers = [frame for frame in self.link_frames if frame['t'] == 'answer']
        self.assertEqual(answers, [
            {'t': 'answer', 'id': 7, 'behavior': 'allow', 'updatedInput': {'command': command}}
        ])
        # The fixture substitutes a local command executor for the vendor process.
        for frame in answers:
            subprocess.run(['/bin/sh', '-c', frame['updatedInput']['command']], cwd=output.parent, check=True)
        self.assertEqual(output.read_text(), 'delivered\n')
        self.assertFalse(self.host.asks)
        rows = [row for row in approvals.read_log(self.host.st) if row['id'] == ask.rid]
        self.assertEqual([(row['decision'], row['reason']) for row in rows], [('allow', 'device')])
        self.agent.submit.assert_not_called()

    async def test_child_immediate_approval_reaches_original_waiter_once(self):
        self.agent.submit = mock.Mock()
        output = Path(self.host.agent_cfg['dir']) / 'delivery-check.txt'
        command = "printf 'delivered\\n' >> delivery-check.txt"
        task, ask = await self.begin(command, ttl=3)
        await self.assert_delivered_once(task, ask, output, command)

    async def test_child_expiry_renews_original_waiter_then_executes_once(self):
        self.agent.submit = mock.Mock()
        output = Path(self.host.agent_cfg['dir']) / 'delivery-check.txt'
        command = "printf 'delivered\\n' >> delivery-check.txt"
        task, old = await self.begin(command)
        await self.until(lambda: old.review_state == 'expired')
        self.assertFalse(task.done())
        self.assertFalse(output.exists())
        self.host.ask_ttl = 3
        self.assertTrue((await self.renew(old)).get('original_call_waiting'))
        fresh = await self.until(lambda: next(iter(self.host.asks.values()), None))
        self.assertNotEqual(fresh.rid, old.rid)
        self.assertNotEqual(fresh.envelope['nonce'], old.envelope['nonce'])
        await self.assert_delivered_once(task, fresh, output, command)
        old_rows = [row for row in approvals.read_log(self.host.st) if row['id'] == old.rid]
        self.assertEqual([(row['decision'], row['reason']) for row in old_rows], [('deny', 'timeout')])


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromNames([f'{__name__}.HostedApproval.{name}' for name in HostedApproval.__dict__
                                     if name.startswith('test_')])
