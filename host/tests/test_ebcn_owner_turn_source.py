"""st_EBCNrk (0.31.12): an owner's turn keeps its source when a background completion lands inside it.

Customer evidence (0.31.8, Claude Code): the owner sends a task from the phone, Claude Code starts the owner's turn,
and a few seconds later an earlier background job finishes. Claude Code injects its task-notification into the
running owner turn. Before the fix the Host relabelled the whole remaining turn as a completion turn: root reads
were treated as host_system and sub-agents started afterwards had no owner launch, so their Read/Bash/Write were
refused with off_list_write_unknown and the owner had to send the message again.
"""
import _hermetic
import copy
from types import SimpleNamespace
import unittest
from unittest import mock

from agentj import approvals, approval_offlist, claude_children
from agentj.browser_login import RequestPhone
from test_p551_confirm_levels import Base


class OwnerTurnKeepsSource(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fixture = Base()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.host, self.remote, self.sent = fixture.host, fixture.s, fixture.sent
        self.agent = self.host.agent
        self.agent.host, self.agent.halting = self.host, False
        self.agent.proc = SimpleNamespace(returncode=None)
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.remote.sign_pub = self.host.st.sign_key(self.remote.device)
        self.remote.login_phone = RequestPhone.from_session(self.host, self.remote)
        self.roster = self.agent.claude_children = claude_children.Roster(self.agent, self.agent.proc)
        self.note('system', subtype='init')

    def note(self, typ, **kwargs):
        self.roster.note({'type': typ, 'session_id': 'native', **kwargs})

    def tool(self, ident, name, inp, *, parent=None, agent_id=None):
        self.note('assistant', uuid='message-' + ident,
                  **({'parent_tool_use_id': parent, 'agent_id': agent_id} if parent else {}),
                  message={'content': [{'type': 'tool_use', 'name': name, 'input': inp, 'id': ident}]})

    async def owner_turn(self, text, nonce):
        await self.host._app(self.remote, {'t': 'msg', 'text': text})
        send = self.agent.cur_send
        self.roster.sent(nonce, send)
        self.note('system', subtype='init', user_message_uuids=[nonce])
        self.note('user', uuid=nonce, isReplay=True)
        return send

    async def ask(self, ident, tool, inp):
        binding = await self.roster.find(ident, tool, inp)
        with claude_children.scope(self.roster, binding):
            typed = approval_offlist.source(self.host)
            result = await self.host.ask(tool, inp, _harness_permission=True)
            return typed, result

    def start_background_agent(self, call='bg-call', task='bg-child', run='bg-run'):
        self.tool(call, 'Agent', {'prompt': 'review', 'run_in_background': True})
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=True,
                  tool_use_id=call, task_id=task, run_id=run)

    def finish(self, run='bg-run', *, call='bg-call', task='bg-child', status='completed', echo_run=None,
               producer='session-task', task_type='local_agent'):
        self.note('system', subtype='task_notification', status=status, task_type=task_type,
                  tool_use_id=call, task_id=task, run_id=run)
        self.echo(echo_run or run, producer=producer)

    def echo(self, run, producer='session-task'):
        self.note('user', isReplay=True, origin={'kind': 'task-notification', 'producer': producer, 'runId': run})

    async def completion_lands_in_the_owner_turn(self, **finish):
        # Turn 1: the owner starts a background sub-agent; the turn ends.
        self.first = await self.owner_turn('Start the long background review.', 'n1')
        self.start_background_agent()
        self.note('result')
        # Turn 2: the owner's next order; seconds later the earlier job finishes inside this turn.
        owner = await self.owner_turn('Edit the two draft documents.', 'n2')
        self.finish(**finish)
        return owner

    async def demoted(self, label):
        inp = {'command': 'printf %s > demoted.txt' % label}
        self.tool('w-' + label, 'Bash', inp)
        typed, result = await self.ask('w-' + label, 'Bash', inp)
        self.assertFalse(typed['type'].startswith('owner'), (label, typed))
        if typed['type'] == 'unknown':
            self.assertEqual(result['behavior'], 'allow', label)
            row = approvals.read_log(self.host.st)[-1]
            self.assertEqual((row['source'], row['reason'], row['input_sha256']),
                             ('unknown', 'off_list', approvals.input_digest(inp)))
        else:
            self.assertEqual('deny', result['behavior'], label)
        return result

    async def test_root_read_keeps_the_owner_source(self):
        await self.completion_lands_in_the_owner_turn()
        draft = self.host.agent_cfg['dir'] + '/draft.md'
        self.tool('root-read', 'Read', {'file_path': draft})
        typed, result = await self.ask('root-read', 'Read', {'file_path': draft})
        self.assertEqual(('owner_remote', 'allow'), (typed['type'], result['behavior']), result)

    async def test_sub_agent_dispatched_after_the_completion_keeps_the_owner_source(self):
        """Customer: 「派子 Agent 改两份文稿」 → the sub-agent's Read/Bash/Write were refused off_list_write_unknown."""
        await self.completion_lands_in_the_owner_turn()
        draft = self.host.agent_cfg['dir'] + '/draft.md'
        self.tool('edit-call', 'Agent', {'prompt': 'edit the drafts', 'run_in_background': False})
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=False,
                  tool_use_id='edit-call', task_id='edit-child', run_id='edit-run')
        for seq, (tool, inp) in enumerate((('Read', {'file_path': draft}),
                                           ('Bash', {'command': 'cat draft.md'}),
                                           ('Bash', {'command': 'printf report > child-write.txt'}))):
            ident = 'child-%d' % seq
            self.tool(ident, tool, inp, parent='edit-call', agent_id='edit-child')
            typed, result = await self.ask(ident, tool, inp)
            self.assertEqual(('owner_remote', 'allow'), (typed['type'], result['behavior']), (tool, result))

    async def test_the_completion_still_marks_the_turn_external(self):
        """Category guard: the notification's text is data inside the owner's turn — external writes need a card."""
        from agentj import trust_taint
        await self.completion_lands_in_the_owner_turn()
        self.assertIsNotNone(trust_taint.tainted(self.agent))

    # ---- Jarvis 2026-12-11 condition 2: every other notice inside the owner's turn still demotes it.

    async def test_forged_or_mismatched_run_id_still_demotes(self):
        await self.completion_lands_in_the_owner_turn(echo_run='other-run')
        result = await self.demoted('forged')
        self.assertNotIn('message', result)  # no false owner-refusal message

    async def test_other_producer_still_demotes(self):
        await self.completion_lands_in_the_owner_turn(producer='another-producer')
        await self.demoted('producer')

    async def test_sub_agent_not_launched_by_an_owner_turn_still_demotes(self):
        from agentj.background_done import CompletionSend
        completion = CompletionSend(2, 'Synthetic job finished', ['x'])
        self.agent.cur_send = completion
        self.roster.sent('c1', completion)
        self.note('system', subtype='init', user_message_uuids=['c1'])
        self.note('user', uuid='c1', isReplay=True)
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.finish()
        await self.demoted('nonowner')

    async def test_background_command_started_by_a_sub_agent_still_demotes(self):
        await self.owner_turn('Start the helper.', 'n1')
        self.tool('helper-call', 'Agent', {'prompt': 'help', 'run_in_background': False})
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=False,
                  tool_use_id='helper-call', task_id='helper', run_id='helper-run')
        self.tool('child-bash', 'Bash', {'command': 'sleep 30', 'run_in_background': True},
                  parent='helper-call', agent_id='helper')
        self.note('system', subtype='task_started', task_type='local_bash', is_backgrounded=True,
                  tool_use_id='child-bash', task_id='child-bash-task', run_id='child-bash-run',
                  parent_tool_use_id='helper-call', agent_id='helper')
        self.note('result')
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.finish('child-bash-run', call='child-bash', task='child-bash-task', task_type='local_bash')
        await self.demoted('childbash')

    async def test_second_echo_of_the_same_run_demotes(self):
        await self.completion_lands_in_the_owner_turn()
        self.assertEqual(self.agent.cur_send, self.roster.send)           # first echo: kept
        self.echo('bg-run')
        await self.demoted('second')

    async def test_foreground_command_notification_still_demotes(self):
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.tool('fg', 'Bash', {'command': 'make'})
        self.note('system', subtype='task_started', task_type='local_bash', is_backgrounded=False,
                  tool_use_id='fg', task_id='fg-task', run_id='fg-run')
        self.finish('fg-run', call='fg', task='fg-task', task_type='local_bash')
        await self.demoted('foreground')

    async def test_failed_sub_agent_still_demotes(self):
        await self.completion_lands_in_the_owner_turn(status='failed')
        await self.demoted('failed')

    async def test_launch_whose_owner_authority_ended_still_demotes(self):
        self.first = await self.owner_turn('Start the long background review.', 'n1')
        self.start_background_agent()
        self.note('result')
        self.first.state = 'cancelled'                    # the owner stopped the earlier request
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.finish()
        await self.demoted('cancelled')

    # ---- security review r1 (N1, N2, N4)

    async def test_nested_background_sub_agent_still_demotes(self):
        """N1: a background sub-agent a sub-agent started is not the owner's launch."""
        await self.owner_turn('Start the helper.', 'n1')
        self.tool('helper-call', 'Agent', {'prompt': 'help', 'run_in_background': False})
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=False,
                  tool_use_id='helper-call', task_id='helper', run_id='helper-run')
        self.tool('nest-call', 'Agent', {'prompt': 'nested', 'run_in_background': True}, parent='helper-call', agent_id='helper')
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=True,
                  tool_use_id='nest-call', task_id='nest', run_id='nest-run', parent_task_id='helper')
        self.assertIn('nest-call', self.roster.children)            # the nested child is tracked …
        self.note('result')
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.finish('nest-run', call='nest-call', task='nest')
        self.assertIsNone(self.roster.send)                          # … and its echo still demotes
        await self.demoted('nested')

    async def test_foreground_sub_agent_echo_still_demotes(self):
        """N2: only a backgrounded sub-agent's completion is a notice the owner's turn may absorb."""
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.tool('fg-agent', 'Agent', {'prompt': 'edit', 'run_in_background': False})
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=False,
                  tool_use_id='fg-agent', task_id='fg-child', run_id='fg-agent-run')
        self.finish('fg-agent-run', call='fg-agent', task='fg-child')
        await self.demoted('fgagent')

    async def test_turn_opened_by_a_host_send_that_is_not_the_owners_still_demotes(self):
        from agentj.background_done import CompletionSend
        await self.owner_turn('Start the long background review.', 'n1')
        self.start_background_agent()
        self.note('result')
        completion = CompletionSend(3, 'Synthetic job finished', ['x'])
        self.agent.cur_send = completion
        self.roster.sent('c2', completion)
        self.note('system', subtype='init', user_message_uuids=['c2'])
        self.note('user', uuid='c2', isReplay=True)
        self.finish()
        result = await self.demoted('hostsend')
        self.assertNotIn('主人发起', result['message'])

    async def test_unpaired_device_between_the_turns_still_demotes(self):
        await self.owner_turn('Start the long background review.', 'n1')
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Edit the two draft documents.', 'n2')
        with mock.patch.object(type(self.host.st), 'sign_key', lambda st, device: b'x' * 32):
            self.finish()                     # the launch's key no longer matches: authority ended
        self.assertIsNone(self.roster.send)

    async def test_emergency_stop_object_change_between_the_turns_still_demotes(self):
        await self.owner_turn('Start the long background review.', 'n1')
        self.start_background_agent()
        self.note('result')
        self.host.estop = copy.deepcopy(self.host.estop)     # a stop/clear cycle replaces the controller's estop
        await self.owner_turn('Edit the two draft documents.', 'n2')
        self.finish()
        self.assertIsNone(self.roster.send)

    async def test_the_explanation_clears_when_the_owner_echo_restores_the_turn(self):
        """N5: the refusal explanation belongs to the demoted stretch only."""
        await self.completion_lands_in_the_owner_turn(echo_run='other-run')
        self.assertEqual('other-run', self.roster.merged)
        await self.host._app(self.remote, {'t': 'msg', 'text': 'One more thing.'})
        self.roster.sent('n3', self.agent.cur_send)
        self.note('user', uuid='n3', isReplay=True)
        self.assertIsNone(self.roster.merged)
        self.assertEqual('', claude_children.merged_note(self.host))

    async def test_a_completion_turn_without_an_owner_message_stays_restricted(self):
        """Not loosened: a turn the completion opened by itself still cannot write."""
        await self.owner_turn('Start the long background review.', 'n1')
        self.start_background_agent()
        self.note('result')
        self.agent.cur_send = None
        self.note('system', subtype='task_notification', status='completed',
                  tool_use_id='bg-call', task_id='bg-child', run_id='bg-run')
        self.note('system', subtype='init')
        self.note('user', isReplay=True, origin={'kind': 'task-notification', 'producer': 'session-task', 'runId': 'bg-run'})
        inp = {'command': 'printf new > child-write.txt'}
        self.tool('w', 'Bash', inp)
        typed, result = await self.ask('w', 'Bash', inp)
        self.assertFalse(typed['type'].startswith('owner'), typed)
        self.assertEqual('deny', result['behavior'])
        self.assertNotIn('主人发起', result['message'])       # no owner message → no owner-turn explanation


if __name__ == '__main__':
    unittest.main()
