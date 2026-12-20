"""Native pipe ordering and negative controls. Synthetic requests only."""
import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
import unittest
from unittest.mock import patch

import test_provenance_readonly_1219 as base
from agentj import claude_children, trust_taint


class Reads(unittest.IsolatedAsyncioTestCase):
    for name in ('setUp', 'note', 'tool', 'owner_turn', 'ask', 'start_background_agent',
                 'finish', 'echo', 'system_turn', 'check'):
        locals()[name] = getattr(base.Turns, name)

    def start(self, call='dispatch', task='helper', run='run', **extra):
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=True,
                  tool_use_id=call, task_id=task, run_id=run, **extra)

    def early(self, ident='early', tool='Read', args=None):
        self.tool(ident, tool, args or self.read, parent='dispatch', agent_id='helper')

    async def offer(self):
        send = await self.owner_turn('Check report', 'first')
        self.tool('dispatch', 'Agent', {'prompt': 'review', 'run_in_background': True})
        self.early()
        return send

    async def allowed(self, ident, args=None):
        typed, result = await self.ask(ident, 'Read', args or self.read)
        self.assertEqual((typed['trust'], result['behavior']), ('host_read', 'allow'), result)

    async def denied(self, ident='early', tool='Read', args=None):
        _, result = await self.ask(ident, tool, args or self.read)
        self.assertEqual('deny', result['behavior'], result)

    async def negatives(self, **parent):
        for i, (tool, inp) in enumerate([
                ('Read', {'file_path': str(self.report.parent / '.env')}),
                ('Write', {'file_path': 'new.md', 'content': 'x'}),
                *[('Bash', {'command': s}) for s in ('cat .env', 'curl https://example.invalid',
                                                      'echo x > out', 'sudo ls')]]):
            self.tool(f'unsafe{i}', tool, inp, **parent)
            await self.denied(f'unsafe{i}', tool, inp)

    async def test_wait_once_for_same_child(self):
        await self.offer()
        asyncio.get_running_loop().call_later(.03, self.start)
        await self.allowed('early')
        await self.denied()

    async def test_start_between_call_and_permission(self):
        await self.offer()
        self.start()
        await self.allowed('early')

    async def test_wrong_task_and_conflicting_parent(self):
        await self.offer()
        self.start(task='other')
        await self.denied()

    async def test_late_start_after_timeout_cannot_reopen(self):
        await self.offer()
        with patch.object(claude_children, 'CHILD_WAIT', .01):
            await self.denied()
        self.start()
        await self.denied()

    async def test_cancel_after_start(self):
        owner = await self.offer()
        self.start()
        owner.state = 'cancelled'
        await self.denied()

    async def test_end_or_change_of_turn_prevents_repair(self):
        await self.offer()
        self.note('result')
        await self.owner_turn('Different work', 'second')
        self.start()
        await self.denied()

    async def test_no_other_effects_before_start(self):
        await self.offer()
        await self.negatives(parent='dispatch', agent_id='helper')

    async def test_system_child_gets_only_registered_report(self):
        self.system_turn()
        self.tool('dispatch', 'Task', {'prompt': 'review', 'run_in_background': True})
        self.early()
        asyncio.get_running_loop().call_soon(self.start)
        await self.allowed('early')
        self.early('next')
        await self.allowed('next')
        other = self.report.with_name('unrelated.md')
        other.write_text('another job')
        inp = {'file_path': str(other)}
        self.early('other', args=inp)
        await self.denied('other', args=inp)
        await self.negatives(parent='dispatch', agent_id='helper')

    async def test_inserted_completion_keeps_preexisting_read_only(self):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Check report', 'second')
        self.tool('in-flight', 'Read', self.read)
        self.finish()
        await self.allowed('in-flight')
        self.assertTrue(trust_taint.tainted(self.agent))
        await self.negatives()
        other = self.report.with_name('other.md')
        other.write_text('other')
        await self.check('other', 'Read', {'file_path': str(other)}, 'unknown', 'deny')
        self.echo('bg-run')
        await self.check('repeat', 'Read', self.read, 'unknown', 'deny')

    async def test_recall_requires_a_new_native_run(self):
        await self.owner_turn('Check', 'first')
        self.start_background_agent()
        self.finish()
        self.note('result')
        await self.owner_turn('Continue', 'second')
        self.tool('resume', 'SendMessage', {'to': 'bg-child', 'message': 'check'})
        self.start('resume', 'bg-child', 'new-run')
        parent = dict(parent='resume', agent_id='bg-child')
        self.tool('resumed', 'Read', self.read, **parent)
        await self.allowed('resumed')
        await self.negatives(**parent)
        self.tool('old', 'Read', self.read, parent='bg-call', agent_id='bg-child')
        await self.denied('old')

    async def test_foreground_bash_finished_without_backgrounding(self):
        await self.owner_turn('Run report', 'first')
        self.tool('shell', 'Bash', {'command': 'make report', 'run_in_background': True})
        self.note('system', subtype='task_started', task_type='local_bash', is_backgrounded=False,
                  tool_use_id='shell', task_id='job', run_id='job-run')
        self.finish('job-run', call='shell', task='job', task_type='local_bash')
        await self.check('result', 'Read', {'file_path': 'report.md'}, 'host_system', 'deny')
        await self.negatives()

    async def test_interrupted_owner_can_repeat_verified_file_only(self):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Review', 'second')
        await self.check('a', 'Read', self.read, 'owner_remote', 'allow')
        self.finish()
        self.tool('b', 'Read', self.read)
        await self.allowed('b')
        self.echo('bg-run')
        await self.check('c', 'Read', self.read, 'unknown', 'deny')

    async def test_stop_cycle_before_echo_invalidates_pending_read(self):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Review', 'second')
        self.tool('waiting', 'Read', self.read)
        import copy
        self.host.estop = copy.deepcopy(self.host.estop)
        self.finish()
        await self.denied('waiting')

    async def test_recall_missing_id_duplicate_and_revoked_parent(self):
        owner = await self.owner_turn('Check', 'first')
        self.start_background_agent()
        self.finish()
        self.note('result')
        await self.owner_turn('Continue', 'second')
        for call in ('resume', 'again'):
            self.tool(call, 'SendMessage', {'to': 'bg-child', 'message': 'check'})
            self.start(call, 'bg-child', 'run-' + call)
        for missing in (None, 'missing'):
            await self.denied(missing, 'Bash', {'command': 'echo x > out'})
        self.tool('second-read', 'Read', self.read, parent='again', agent_id='bg-child')
        await self.denied('second-read')
        owner.state = 'cancelled'
        self.tool('stale', 'Read', self.read, parent='resume', agent_id='bg-child')
        await self.denied('stale')

    async def test_changed_digest_conflict_and_ended_run(self):
        await self.offer()
        self.start()
        await self.denied(args={'file_path': str(self.report) + 'x'})
        self.early('two')
        self.tool('two', 'Read', self.read, parent='other', agent_id='helper')
        await self.denied('two')
        self.note('system', subtype='task_notification', tool_use_id='dispatch',
                  task_id='helper', run_id='run', status='completed')
        await self.denied()

    async def test_only_one_concurrent_claim(self):
        await self.offer()
        asyncio.get_running_loop().call_later(.03, self.start)
        answers = await asyncio.gather(*(self.ask('early', 'Read', self.read) for _ in range(2)))
        self.assertEqual(['allow', 'deny'], sorted(result['behavior'] for _, result in answers))

    async def test_old_run_and_bad_links_are_not_read_evidence(self):
        await self.offer()
        alias = self.report.with_name('linked.md')
        alias.symlink_to(self.report)
        args = {'file_path': str(alias)}
        self.early('link', args=args)
        self.start()
        await self.denied('link', args=args)
        self.start()
        await self.denied()

    async def test_duplicate_start_does_not_clear_missing_id_protection(self):
        await self.owner_turn('Check', 'first')
        self.start_background_agent()
        self.finish()
        self.note('result')
        await self.owner_turn('Continue', 'second')
        self.tool('resume', 'SendMessage', {'to': 'bg-child', 'message': 'check'})
        for _ in range(2):
            self.start('resume', 'bg-child', 'run-resume')
        await self.denied(None, 'Bash', {'command': 'echo x > out'})

    async def test_malformed_second_completion_invalidates_cached_receipt(self):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Review', 'second')
        self.tool('in-flight', 'Read', self.read)
        for task in ('bg-child', None):
            self.note('system', subtype='task_notification', tool_use_id='bg-call',
                      task_id=task, run_id='bg-run', status='completed')
        self.echo('bg-run')
        await self.denied('in-flight')

    async def test_session_change_does_not_let_stale_id_use_owner_fallback(self):
        await self.offer()
        self.note('system', subtype='init', session_id='second')
        self.start()
        await self.denied()

    async def test_no_regression_for_existing_workspace_source_read(self):
        await self.offer()
        path = Path(self.host.agent_cfg['dir']) / 'file.py'
        path.write_text('# workspace')
        inp = {'file_path': str(path)}
        self.early('ordinary', args=inp)
        self.start()
        await self.allowed('ordinary', inp)

    async def test_background_bash_finishes_in_foreground_and_labels_shell_read(self):
        await self.owner_turn('Run report', 'first')
        self.tool('shell', 'Bash', {'command': 'make report', 'run_in_background': True})
        self.note('system', subtype='task_started', task_type='local_bash', is_backgrounded=True,
                  tool_use_id='shell', task_id='job', run_id='job-run')
        self.note('system', subtype='task_notification', is_backgrounded=False, status='completed',
                  tool_use_id='shell', task_id='job', run_id='job-run')
        self.echo('job-run')
        await self.check('list', 'Bash', {'command': 'ls'}, 'host_system', 'allow')
        await self.check('unrelated', 'Read', self.read, 'host_system', 'deny')
        await self.negatives()
        self.echo('job-run')
        await self.check('replay', 'Read', self.read, 'unknown', 'deny')
