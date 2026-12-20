"""Native Claude permission choices use the original signed, live question."""
import _hermetic  # noqa: F401
import asyncio
import unittest
from unittest.mock import patch

import test_shared_read_dialog as read
from agentj import shared_menu
from agentj import shared_dialog as dialog

SWITCH = """● earlier reply
  1. unrelated history
  Switch model?
  Your next response will be slower
  ❯ 1. Yes, switch to Opus 5.5
    2. No, go back"""
COMMAND = 'echo fixture'
BASH = """❯ older history
────────────────────────────────────────
 Bash command
   echo fixture
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for echo fixture
   3. No
 Esc to cancel · Tab to amend"""
SUGGESTION = dict(type='addRules', rules=[dict(toolName='Bash', ruleContent=COMMAND)],
                  behavior='allow', destination='localSettings')


class Parser(unittest.TestCase):
    def test_raw_rows(self):
        for text in (BASH, BASH.replace('again for', 'again\n      for')):
            self.assertIsNone(shared_menu.detect(text))
            info = dialog.parse(text)
            q, = shared_menu.questions(info, 'en')
            self.assertEqual(q['q'], 'Bash command')
            self.assertIn(COMMAND, q['h'])
            self.assertIn('Do you want to proceed?', q['h'])
            self.assertNotIn('older history', str(q))
            self.assertEqual([o['l'] for o in q['o']], ['Yes', "Yes, and don't ask again for echo fixture", 'No'])
            self.assertFalse(q['m'])

    def test_unknown_row_text_is_data(self):
        info = dialog.parse(BASH.replace("Yes, and don't ask again for echo fixture", 'Keep 5 mins'))
        self.assertEqual(info['labels'][1], 'Keep 5 mins')
        self.assertIsNone(dialog.official(info['labels'][1], 'Bash', [SUGGESTION]))
        self.assertIsNone(dialog.official(info['labels'][0], 'ExitPlanMode', []))

    def test_no_unbound_rule(self):
        label = dialog.parse(BASH)['labels'][1]
        for bad in ([], [SUGGESTION, SUGGESTION], [dict(SUGGESTION, rules=[dict(toolName='Bash')])],
                    [dict(SUGGESTION, destination='userSettings')], [dict(SUGGESTION, type='replaceRules')],
                    [dict(SUGGESTION, rules=SUGGESTION['rules']*2)]):
            self.assertIsNone(dialog.official(label, 'Bash', bad))

    def test_incomplete_or_history_is_not_actionable(self):
        for text in (BASH+BASH, BASH+'\n❯ prompt', BASH.replace('❯ 1.', '1.'),
                     BASH.replace('  2.', '❯ 2.'), BASH.replace('  2.', '  3.'),
                     BASH.replace('fixture', '\u202efixture'), read.SCREEN.replace('block reads','block other reads')):
            self.assertIsNone(dialog.parse(text))

    def test_fallback_is_only_the_visible_modal(self):
        raw = BASH.replace('1.', 'a)').replace('2.', 'b)').replace('3.', 'c)')
        self.assertIsNone(dialog.parse(raw))
        body = dialog.fallback(raw)
        self.assertIn('a) Yes', body)
        self.assertIn('c) No', body)
        self.assertNotIn('older history', body)
        self.assertFalse(dialog.fallback(raw + '\n❯ next input'))


class Signed(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, card, tap = read.Paired.asyncSetUp, read.Paired.card, read.Paired.tap

    def prompt(self, command=COMMAND):
        self.screen.return_value = BASH
        event = dict(session_id='fixture', hook_event_name='PermissionRequest', tool_name='Bash',
                     tool_input={'command': command}, permission_suggestions=[SUGGESTION],
                     _agentj_gone=asyncio.get_running_loop().create_future())
        return asyncio.create_task(self.a.hook_event(event))

    async def test_signed_native_decision(self):
        for number in (1, 2, 3):
            self.row['statusUpdatedAt'] += 1
            task = self.prompt()
            self.tap(await self.card(task), number)
            decision = (await task)['hookSpecificOutput']['decision']
            self.assertEqual(decision['behavior'], 'deny' if number == 3 else 'allow')
            self.assertEqual(decision.get('updatedPermissions'), [SUGGESTION] if number == 2 else None)
            self.send.assert_not_called()
            self.a.state.handle(dict(hook_event_name='PostToolUse', tool_name='Bash'))

    async def test_changed_screen(self):
        task = self.prompt()
        self.tap(await self.card(task), 1)
        self.screen.return_value = BASH.replace(COMMAND, 'echo other')
        self.assertEqual(await task, {})
        self.send.assert_not_called()

    async def test_substitution(self):
        self.assertEqual(await self.prompt('echo different'), {})
        self.assertFalse(self.h.questions)
        self.send.assert_not_called()

    async def test_missing_hook_uses_same_card(self):
        self.screen.return_value = BASH
        with patch.object(dialog, 'deliver', return_value=True) as accepted:
            await self.desk.poll()
            self.tap(await self.card(self.desk.task), 1)
            await self.desk.task
            accepted.assert_awaited_once()
            self.assertEqual(accepted.await_args.args[3], 1)

    async def test_unknown_modal_is_forwarded_without_input(self):
        self.screen.return_value = BASH.replace('1. Yes', 'A. New option')
        with patch.object(self.h, 'agent_notice') as notice:
            await self.desk.poll()
            await self.desk.poll()
            notice.assert_called_once()
            self.assertIn('A. New option', notice.call_args.args[0])
            self.assertNotIn('older history', notice.call_args.args[0])
            self.send.assert_not_called()

    async def test_notification_without_permission_hook_does_not_swallow_question(self):
        self.a.state.handle(dict(hook_event_name='Notification', notification_type='permission_prompt'))
        self.screen.return_value = BASH
        with patch.object(dialog, 'deliver', return_value=True) as accepted:
            await self.desk.poll()
            self.tap(await self.card(self.desk.task), 3)
            await self.desk.task
            accepted.assert_awaited_once()

    async def test_terminal_without_permission_hook_does_not_bypass_uv(self):
        self.screen.return_value = BASH
        with patch.object(dialog, 'deliver') as accepted, patch.object(dialog, '_protected', return_value=True):
            await self.desk.poll()
            self.tap(await self.card(self.desk.task), 1)
            await self.desk.task
            accepted.assert_not_called()

    async def test_session_permission_uses_the_native_rule(self):
        path = '/tmp/invoices/invoice.txt'
        self.screen.return_value = """────────────────────────────────────────
 Read file
╌╌╌╌╌╌╌╌╌╌╌
 Read(/tmp/invoices/invoice.txt)
╌╌╌╌╌╌╌╌╌╌╌
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, allow reading from /tmp/invoices during this session
   3. No
 Tab to amend · Esc to cancel"""
        rule = dict(type='addRules', rules=[dict(toolName='Read', ruleContent='//tmp/invoices/**')],
                    behavior='allow', destination='session')
        task = asyncio.create_task(self.a.hook_event(dict(session_id='fixture', hook_event_name='PermissionRequest',
                   tool_name='Read', tool_input={'file_path': path}, permission_suggestions=[rule])))
        self.tap(await self.card(task), 2)
        decision = (await task)['hookSpecificOutput']['decision']
        self.assertEqual(decision, {'behavior': 'allow', 'updatedPermissions': [rule]})
        self.send.assert_not_called()

    async def test_unknown_dialog_open_uses_visible_text(self):
        self.row['waitingFor'] = 'dialog open'
        self.screen.return_value = BASH.replace('1. Yes', 'Yes').replace('2.', ' b)').replace('3.', ' c)')
        with patch.object(self.h, 'agent_notice') as notice:
            await self.desk.poll()
            self.assertIn('Do you want to proceed?', notice.call_args.args[0])
            self.assertIn('b)', notice.call_args.args[0])
            self.send.assert_not_called()

    async def test_confirmation_withdrawal_and_free_text_are_not_numeric_choices(self):
        for change in ('withdraw', 'revoke', 'unpair', 'stop', 'wait', 'new_prompt', 'route', 'text'):
            with self.subTest(change=change), patch.object(dialog, 'deliver') as accepted:
                task = self.prompt()
                self.tap(await self.card(task), 'Yes' if change == 'text' else 2)
                with patch.object(self.h.st, 'sign_key', return_value=None) if change == 'unpair' else patch.object(
                        self.h, 'stopped', return_value=(change == 'stop')):
                    if change == 'withdraw':
                        next(iter(self.a.open_cards.values()))[0].set_result(True)
                    if change == 'revoke':
                        dialog.card_turn.owner_said(self.h, '撤回')
                    if change == 'wait':
                        self.row['statusUpdatedAt'] += 1
                    if change == 'new_prompt':
                        self.row['waitingFor'] = 'sandbox request'
                    if change == 'route':
                        self.panes[0]['terminal_id'] = 'changed'
                    result = await task
                    self.assertNotEqual(result.get('hookSpecificOutput', {}).get('decision', {}).get('behavior'), 'allow')
                    accepted.assert_not_called()
                self.panes[0]['terminal_id'] = 'original'
                self.row['waitingFor'] = 'permission prompt'

    async def test_long_list_plan_and_mcp_show_all_text(self):
        from test_p538_model_menu import PLAN, MCP
        long = BASH.replace('   3. No', '\n'.join(f'   {n}. Choice {n}' for n in range(3, 14)))
        for text, final in [(long, '13. Choice 13'), (PLAN, 'No, keep planning'), (MCP, 'Continue without using')]:
            self.row['statusUpdatedAt'] += 1
            self.screen.return_value = text
            with patch.object(self.h, 'agent_notice') as notice:
                await self.desk.poll()
                self.assertIn(final, notice.call_args.args[0])
                self.assertNotIn('older history', notice.call_args.args[0])
                self.send.assert_not_called()

    async def test_model_warning_requires_its_own_signed_choice(self):
        self.row['waitingFor'] = 'dialog open'
        for number, title in ((1, 'Switch model?'), (2, 'Change effort level?')):
            self.row['statusUpdatedAt'] += 1
            self.screen.return_value = SWITCH.replace('Switch model?', title)
            await self.desk.poll()
            q = await self.card(self.desk.task)
            self.assertEqual(q.qs[0]['q'], title)
            self.assertEqual(q.qs[0]['h'], 'Your next response will be slower')
            self.assertEqual([o['l'] for o in q.qs[0]['o']], ['Yes, switch to Opus 5.5', 'No, go back'])
            self.send.assert_not_called()
            self.tap(q, number)
            await self.desk.task
            self.send.assert_called_once_with('herdr-fixture', 'pane', 'send-text', 'w1:p1', str(number))
            self.send.reset_mock()

    async def test_changed_model_warning_never_receives_the_previous_choice(self):
        self.row['waitingFor'] = 'dialog open'
        for change in ('target', 'cursor', 'episode', 'permission', 'route'):
            self.row['statusUpdatedAt'] += 1
            self.screen.return_value = SWITCH
            await self.desk.poll()
            q = await self.card(self.desk.task)
            self.tap(q, 1)
            if change == 'target':
                self.screen.return_value = SWITCH.replace('Opus 5.5', 'Sonnet')
            elif change == 'cursor':
                self.screen.return_value = SWITCH.replace('❯ 1.', '1.').replace('2.', '❯ 2.')
            elif change == 'episode':
                self.row['statusUpdatedAt'] += 1
            elif change == 'permission':
                self.screen.return_value = BASH
            elif change == 'route':
                self.panes[0]['terminal_id'] = 'replacement'
            await self.desk.task
            self.send.assert_not_called()

    async def test_switch_without_wait_stamp_is_read_only(self):
        self.row.update(waitingFor='dialog open', statusUpdatedAt=None)
        self.screen.return_value = SWITCH
        with patch.object(self.h, 'agent_notice') as notice:
            await self.desk.poll()
            await self.desk.poll()
            notice.assert_called_once()
            self.assertIn('2. No, go back', notice.call_args.args[0])
            self.assertFalse(self.h.questions)
            self.send.assert_not_called()

    async def test_unbound_model_warning_is_text_only(self):
        for waiting, text in (('permission prompt', SWITCH), ('dialog open', SWITCH.replace('❯ ', '')),
                              ('dialog open', SWITCH.replace('No, go back', 'No, go back\n  3. Other'))):
            self.row.update(waitingFor=waiting, statusUpdatedAt=self.row['statusUpdatedAt'] + 1)
            self.screen.return_value = text
            with patch.object(self.h, 'agent_notice') as notice:
                await self.desk.poll()
                notice.assert_called_once()
                body = notice.call_args.args[0]
                self.assertIn('Switch model?', body)
                self.assertIn('Yes, switch to Opus 5.5', body)
                self.assertIn(text.splitlines()[-1].strip(), body)
                self.assertNotIn('unrelated history', body)
                self.assertFalse(self.h.questions)
                self.send.assert_not_called()

    async def test_rewind_and_compaction_wait_for_a_signed_action(self):
        from test_p0378_compact_stall import OFFER
        from test_p451_menu import REWIND
        self.row['waitingFor'] = 'dialog open'
        for text, title in ((OFFER, 'We recommend compacting earlier'), (REWIND, 'Rewind')):
            self.row['statusUpdatedAt'] += 1
            self.screen.return_value = text
            with patch.object(self.desk, '_keys', return_value=True) as sent:
                await self.desk.poll()
                q = await self.card(self.desk.task)
                self.assertIn(title, str(q.qs))
                sent.assert_not_called()
                self.tap(q, len(q.qs[0]['o']))
                await self.desk.task
                sent.assert_awaited_once()
                self.assertEqual(sent.await_args.args[1], ['esc'])

    async def test_compaction_select_and_recheck(self):
        from test_p0378_compact_stall import OFFER
        self.row['waitingFor'] = 'dialog open'
        for stale in (False, True):
            self.screen.return_value = OFFER if not stale else OFFER.replace('400k', '500k')
            with patch.object(self.desk, '_keys', return_value=True) as sent:
                await self.desk.poll()
                q = await self.card(self.desk.task)
                self.assertEqual(q.qs[0]['o'][0]['l'], 'Keep auto (1m tokens)')
                self.tap(q, 1)
                if stale:
                    self.screen.return_value = OFFER
                await self.desk.task
                if stale:
                    sent.assert_not_called()
                else:
                    self.assertEqual(sent.await_args.args[1], ['enter'])

    async def test_password_has_no_keypad_and_redacted_fallback(self):
        text = BASH.replace('echo fixture', 'Password: synthetic-marker')
        self.assertIsNone(shared_menu.detect(text))
        self.assertIsNone(dialog.parse(text))
        self.assertNotIn('synthetic-marker', dialog.fallback(text))

    async def test_wide_options_remain_intact(self):
        label = 'long option ' * 15 + 'final'
        info = shared_menu.detect('Select a color\n❯ 1. ' + label + '\n  2. Blue\nEsc to cancel')
        self.assertIn(label, shared_menu.questions(info, 'zh')[0]['o'][0]['l'])

    async def test_specialized_menu_keeps_native_options(self):
        from test_p539_flag import PAUSED
        from test_p451_menu import QUOTA
        for text, row in ((PAUSED, 'Edit prompt and retry with Opus 5.5'), (QUOTA, 'Use extra usage credits')):
            self.screen.return_value = text
            info, _ = await self.desk.snapshot()
            self.assertIn(row, shared_menu.questions(info, 'zh')[0]['h'])
