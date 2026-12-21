"""Synthetic Claude output and Host.ask. No tool or customer device is used."""
import _hermetic  # noqa: F401
from pathlib import Path
from unittest.mock import patch
import unittest

from agentj import claude_children, compose, provenance, trust_taint
import test_provenance_core_1219 as core


class OwnerTurnChildren(unittest.IsolatedAsyncioTestCase):
    for name in ('setUp', 'note', 'tool', 'owner_turn', 'ask', 'start_background_agent',
                 'finish', 'echo', 'system_turn', 'start', 'allowed', 'unbound', 'negatives', 'check'):
        locals()[name] = getattr(core.Reads, name)

    async def begin(self):
        owner = await self.owner_turn('Start a background review', 'first')
        self.start_background_agent()
        self.finish()
        self.assertTrue(trust_taint.tainted(self.agent))
        return owner

    async def test_owner_completion_keeps_root_and_fresh_child(self):
        await self.begin()
        await self.check('root', 'Read', self.read, 'owner_remote', 'allow')
        self.start_background_agent('dispatch', 'helper', 'next')
        await self.check('new', 'Read', self.read, 'owner_remote', 'allow',
                         parent='dispatch', agent_id='helper')
        self.echo('bg-run')
        await self.check('replay', 'Read', self.read, 'unknown', 'allow')

    async def test_system_tail_and_list_only_verified_report_directory(self):
        home = Path.cwd().parent
        fake = patch.dict('os.environ', HOME=str(home))
        fake.start()
        self.addCleanup(fake.stop)
        self.report = home / 'jobs' / 'review' / 'report.md'
        self.report.parent.mkdir(parents=True)
        self.report.write_text('review complete')
        self.system_turn()
        for ident, cmd in [('tail', f'tail -n 10 {self.report}'), ('ls', f'ls -la {self.report.parent}')]:
            await self.check(ident, 'Bash', {'command': cmd}, 'host_system', 'allow')
        # 0.33.0 zero-intercept tunnel: outside the report directory is passed on too (the label stays host_system).
        await self.check('other', 'Bash', {'command': f'ls {self.report.parent.parent}'}, 'host_system', 'allow')
        self.echo('unverified')
        await self.check('changed', 'Bash', {'command': f'tail {self.report}'}, 'unknown', 'allow')

    async def recall(self, call):
        self.note('result')
        owner = await self.owner_turn('Continue review', 'turn-' + call)
        self.tool(call, 'SendMessage', {'to': 'bg-child', 'message': 'check'})
        self.start(call, 'bg-child', 'run-' + call)
        return owner

    def read_from(self, call, ident):
        self.tool(ident, 'Read', self.read, parent=call, agent_id='bg-child')

    async def stale_read(self, ident):
        # An explicit stale binding never inherits the owner: unknown trust. 0.33.0 zero-intercept tunnel: the call is
        # passed on (no authority re-check for a harness call) and audited by Turns.ask as "harness".
        typed, result = await self.ask(ident, 'Read', self.read)
        self.assertEqual((typed['trust'], result['behavior']), ('unknown', 'allow'))

    async def test_separate_completed_recalls_with_new_owner_runs(self):
        await self.begin()
        for call in ('second', 'third', 'fourth'):
            await self.recall(call)
            self.read_from(call, 'read-' + call)
            await self.allowed('read-' + call)
            self.read_from('bg-call', 'stale-' + call)
            typed, stale = await self.ask('stale-' + call, 'Read', self.read)
            self.assertEqual(('unknown', 'allow'), (typed['trust'], stale['behavior']))     # 0.33.0: passed on
            self.finish('run-' + call, call=call)

    async def test_failed_recall_cannot_be_reused(self):
        await self.begin()
        await self.recall('second')
        self.finish('run-second', call='second', status='failed')
        await self.recall('third')
        self.read_from('third', 'refused')
        await self.unbound('refused')

    async def test_recalled_workspace_shell_uses_existing_limits(self):
        await self.begin()
        await self.recall('second')
        Path('draft.md').write_text('draft')
        parent = dict(parent='second', agent_id='bg-child')
        for command in ('tail -n 3 draft.md', 'ls -la'):
            self.tool(command, 'Bash', {'command': command}, **parent)
            _, result = await self.ask(command, 'Bash', {'command': command})
            self.assertEqual('allow', result['behavior'], result)
        await self.negatives(notice=True, **parent)

    async def test_prior_completion_must_remain_unambiguous(self):
        await self.begin()
        await self.recall('second')
        self.finish('run-second', call='second')
        await self.recall('third')
        self.read_from('third', 'read')
        binding = await self.roster.find('read', 'Read', self.read)
        with claude_children.scope(self.roster, binding):
            request = claude_children.request(self.host)
            self.assertIsNone(request.launch)
            self.assertTrue(request.live())
            self.start('second', 'bg-child', 'run-second')
            self.assertFalse(request.live())

    async def test_revoked_recall_stays_closed(self):
        await self.begin()
        owner = await self.recall('second')
        self.finish('run-second', call='second')
        await self.recall('third')
        owner.state = 'cancelled'
        self.read_from('third', 'read')
        await self.unbound('read')

    async def test_fresh_owner_required_after_each_recall(self):
        await self.begin()
        await self.recall('second')
        self.note('system', subtype='task_notification', status='completed', task_type='local_agent',
                  tool_use_id='second', task_id='bg-child', run_id='run-second')
        self.tool('duplicate', 'SendMessage', {'to': 'bg-child', 'message': 'check'})
        self.start('duplicate', 'bg-child', 'duplicate-run')
        self.read_from('duplicate', 'read')
        await self.unbound('read')

    async def test_unverified_or_colleague_recall_cannot_inherit_owner(self):
        await self.begin()
        await self.recall('second')
        self.finish('run-second', call='second')
        for i, source in enumerate((provenance.normalize(None), provenance.HostFriend(kind='friend_task'))):
            self.note('result')
            call = f'other-{i}'
            send = compose.Send('other', 'test', 10 + i, text='Continue review', source=source)
            self.agent.cur_send = send
            self.roster.sent(call, send)
            self.note('system', subtype='init', user_message_uuids=[call])
            self.note('user', uuid=call, isReplay=True)
            self.tool(call, 'SendMessage', {'to': 'bg-child', 'message': 'check'})
            self.start(call, 'bg-child', 'run-' + call)
            self.read_from(call, 'read-' + call)
            await self.unbound('read-' + call)

    async def test_original_parent_requires_exact_active_recall_run(self):
        await self.begin()
        await self.recall('second')
        def call(ident, run, tool='Read', inp=None, **extra):
            self.note('assistant', uuid='msg-' + ident, parent_tool_use_id='bg-call', agent_id='bg-child',
                      run_id=run, message={'content': [dict(type='tool_use', name=tool,
                                                          input=inp or self.read, id=ident)]}, **extra)
        for run in ('bg-run', 'unrelated', ''):
            call('stale' + run, run)
            await self.stale_read('stale' + run)
        call('side', 'run-second', isSidechain=True)
        await self.stale_read('side')
        call('bound', 'run-second')
        await self.allowed('bound')
        await self.unbound('bound')
        call('again', 'run-second')
        await self.allowed('again')
        for i, command in enumerate(('ls -la', 'cat .env', 'echo x > out', 'sudo ls')):
            inp = {'command': command}
            ident = 'cmd' + str(i)
            call(ident, 'run-second', 'Bash', inp)
            _, result = await self.ask(ident, 'Bash', inp)
            self.assertEqual('allow', result['behavior'], result)     # 0.33.0 zero-intercept: no content refusal
        call('held', 'run-second')
        self.finish('run-second', call='second')
        await self.unbound('held')
