"""Full-access Host.ask with synthetic Claude events. No commands are executed."""
import _hermetic  # noqa: F401
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import approvals, background_done, claude_children, compactprep, compose, handoff, provenance
from agentj.browser_login import RequestPhone
import test_0318_owner_side_holes as shared
import test_ebcn_owner_turn_source as events
import test_p477_assistant_principle as wording
import test_p551_confirm_levels as levels


class Turns(unittest.IsolatedAsyncioTestCase):
    note = events.OwnerTurnKeepsSource.note
    tool = events.OwnerTurnKeepsSource.tool
    owner_turn = events.OwnerTurnKeepsSource.owner_turn

    async def ask(self, ident, tool, inp):
        before = len(approvals.read_log(self.host.st))
        typed, result = await events.OwnerTurnKeepsSource.ask(self, ident, tool, inp)
        if typed['trust'] == 'unknown' and result['behavior'] == 'allow':
            rows = approvals.read_log(self.host.st)[before:]
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row['source'], 'unknown')
            self.assertEqual(row['tool'], tool)
            self.assertEqual(row['input_sha256'], approvals.input_digest(inp))
            self.assertEqual(row['decision'], 'allow')
            self.assertIn(row['reason'], ('off_list', 'off_list_read'))
            self.assertNotIn('message', result)
        return typed, result

    start_background_agent = events.OwnerTurnKeepsSource.start_background_agent
    finish = events.OwnerTurnKeepsSource.finish
    echo = events.OwnerTurnKeepsSource.echo

    def setUp(self):
        fixture = levels.Base()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.harness()
        self.host, self.remote = fixture.host, fixture.s
        self.agent = self.host.agent
        self.agent.host, self.agent.halting = self.host, False
        self.agent.proc = SimpleNamespace(returncode=None)
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.remote.sign_pub = self.host.st.sign_key(self.remote.device)
        self.remote.login_phone = RequestPhone.from_session(self.host, self.remote)
        self.roster = self.agent.claude_children = claude_children.Roster(self.agent, self.agent.proc)
        self.note('system', subtype='init')
        self.report = Path.cwd().parent / 'report.md'
        self.report.write_text('review complete')
        self.read = {'file_path': str(self.report)}

    def system_turn(self, compact=False):
        if compact:
            send = compose.Send('compact', 'test', 2, text='checkpoint', by='compact_resume')
            send.source = provenance.system()
            send.compact_resume = True
        else:
            send = background_done.CompletionSend(2, 'check', ['job'])
            send.report_paths = [str(self.report)]
        self.agent.cur_send = send
        self.roster.sent('sys', send)
        self.note('system', subtype='init', user_message_uuids=['sys'])
        self.note('user', uuid='sys', isReplay=True)

    async def check(self, ident, tool, inp, source, outcome, **parent):
        self.tool(ident, tool, inp, **parent)
        typed, result = await self.ask(ident, tool, inp)
        self.assertEqual((typed['type'], result['behavior']), (source, outcome), result.get('reason'))
        return result

    async def test_owner_completion_then_duplicate_and_first_child_read(self):
        await self.owner_turn('Start review', 'first')
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Read the report', 'second')
        self.finish()
        await self.check('matched', 'Read', self.read, 'owner_remote', 'allow')
        self.echo('bg-run')
        await self.check('duplicate', 'Read', self.read, 'unknown', 'allow')
        await self.check('listing', 'Bash', {'command': f'ls {self.report.parent}'}, 'unknown', 'allow')
        await self.check('plain', 'Bash', {'command': 'ls'}, 'unknown', 'allow')
        self.start_background_agent('later', 'new', 'next')
        await self.check('first-read', 'Read', self.read, 'unknown', 'allow', parent='later', agent_id='new')

    async def test_owner_first_read_before_and_after_child_start_evidence(self):
        await self.owner_turn('Check the report', 'start')
        self.tool('dispatch', 'Agent', {'prompt': 'review', 'run_in_background': True})
        child = dict(parent='dispatch', agent_id='helper')
        await self.check('before', 'Read', self.read, 'unknown', 'allow', **child)
        self.note('system', subtype='task_started', task_type='local_agent', is_backgrounded=True,
                  tool_use_id='dispatch', task_id='helper', run_id='run')
        await self.check('after', 'Read', self.read, 'owner_remote', 'allow', **child)

    async def test_completion_report_before_and_after_unmatched_notice(self):
        self.system_turn()
        await self.check('original', 'Read', self.read, 'host_system', 'allow')
        self.echo('unmatched')
        for i, (tool, inp) in enumerate([('Read', self.read), ('Bash', {'command': f'tail {self.report}'})]):
            await self.check(f'check-{i}', tool, inp, 'unknown', 'allow')

    async def test_compaction_due_before_and_after_unmatched_notice(self):
        self.system_turn(compact=True)
        due = {'command': 'agentj card todo due'}
        await self.check('due', 'Bash', due, 'host_system', 'allow')
        self.echo('unmatched')
        await self.check('blocked', 'Bash', due, 'unknown', 'allow')

    async def test_shared_recovery_cannot_read_private_handoff(self):
        rig = shared.Rig(Path.cwd())
        self.addCleanup(rig.close)
        agent = rig.agent('shared')
        shared.native_host_turn(agent, 'turn()')
        self.assertEqual(await rig.aact('read compact.md'), 'deny/off_list_private_state')

    async def test_live_system_child_does_not_gain_an_owner_launch(self):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Continue review', 'resume')
        self.tool('message', 'SendMessage', {'to': 'bg-child', 'message': 'Check report'})
        await self.check('running', 'Read', self.read, 'unknown', 'allow', parent='bg-call', agent_id='bg-child')

    async def test_ended_system_child_recalled_vs_new_owner_child(self):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        await self.owner_turn('Check review', 'next')
        self.finish()
        self.assertEqual(self.roster.merged, 'bg-run')
        self.note('result')
        await self.owner_turn('Continue review', 'resume')
        self.tool('resume-call', 'SendMessage', {'to': 'bg-child', 'message': 'Check report'})
        old = await self.check('old-read', 'Read', self.read, 'unknown', 'deny',
                               parent='bg-call', agent_id='bg-child')
        self.assertEqual(old['reason'], 'state_authority_changed')
        self.start_background_agent('fresh', 'new', 'new-run')
        await self.check('new-read', 'Read', self.read, 'owner_remote', 'allow', parent='fresh', agent_id='new')

    async def test_no_sensitive_effects_on_system_or_unmatched_turn(self):
        self.system_turn()
        for source in ('host_system', 'unknown'):
            if source == 'unknown':
                self.echo('unmatched')
            for n, command in enumerate(('cat .env', 'curl https://example.invalid', 'echo x > out', 'sudo ls')):
                expected = 'deny' if source == 'host_system' or command == 'cat .env' else 'allow'
                await self.check(f'{source}-{n}', 'Bash', {'command': command}, source, expected)


class PromptContract(unittest.TestCase):
    def test_completion(self):
        for lang, guard in [('zh', '主机核实'), ('en', 'host verifies')]:
            for grant in (False, True):
                with self.subTest(lang=lang, grant=grant):
                    text = wording.BackgroundDone().notice(lang, granted=grant)
                    self.assertIn(guard, text)
                    if grant:
                        self.assertIn('SendMessage', text)
                    elif lang == 'zh':
                        self.assertIn('只有主机核实本轮来源、路径和文件安全后，这一轮可以直接读报告', text)
                    else:
                        self.assertNotIn('This turn can read the reports', text)
                    self.assertIn('未核实' if lang == 'zh' else 'unverified', text)

    def test_foreign_completion(self):
        for lang, scope, evidence in [('zh', '符合主机检查', '实际报告与证据'),
                                      ('en', 'only where permitted', 'actual reports and evidence')]:
            with self.subTest(lang=lang):
                text = wording.BackgroundDone().notice(lang, foreign=True)
                self.assertIn(scope, text)
                self.assertIn(evidence, text)
                self.assertIn('未核实' if lang == 'zh' else 'unverified', text)

    def test_compact(self):
        for lang, guard in [('zh', '读取受阻'), ('en', 'read is blocked')]:
            with patch.object(handoff, 'fresh', return_value=True):
                for text in (handoff.recover_text(lang, 'compact', True),
                             handoff.recover_text(lang, 'compact', False), compactprep.NOTE[lang]):
                    with self.subTest(lang=lang, text=text[:24]):
                        self.assertIn(guard, text)
                        self.assertIn('agentj card todo due', text)
                        self.assertIn('主机允许时' if lang == 'zh' else 'If permitted', text)
                self.assertIn('主机允许时先读' if lang == 'zh' else 'If permitted, read', compactprep.NOTE[lang])
