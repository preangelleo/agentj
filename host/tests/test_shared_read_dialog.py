"""1218: local Claude Code 2.1.330/336 permission prompt. Synthetic path, no live user data."""
import _hermetic  # noqa: F401
import asyncio
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import approvals, native_advisory, provenance, shared, shared_menu, shared_read_dialog as dialog, wire
from test_l1 import Phone, _host, _ready, _state

PATH = '/var/folders/example/T/pick/sheet.jpg'
SCREEN = """❯ read the fixture
────────────────────────────────────────────
 Read outside the working directories
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Read(/var/folders/example/T/pick/sheet.jpg)
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Auto mode and the sandbox read outside the working directories without asking.
 Allow this read outside the working directories?
 ❯ 1. Yes, and keep allowing any reads outside the working directories
   2. No, and block reads outside the working directories from now on
   3. No, and ask again next time
   4. Yes, but ask again next time

 Esc to cancel · Tab to amend
"""


class Reader(unittest.TestCase):
    def test_actual_words_not_a_generic_keypad(self):
        for s in (SCREEN, SCREEN.replace('❯ ', '  ').replace('  4.', '❯ 4.'),
                  SCREEN.replace('allowing any', 'allowing\n     any')):
            self.assertIsNone(shared_menu.detect(s))
            info = dialog.parse(s)
            q, = shared_menu.questions(info, 'zh')
            self.assertIn(PATH, q['h'])
            self.assertFalse(q['m'])
            self.assertEqual([o['l'] for o in q['o']], list(dialog.LABELS))
            self.assertEqual([o['d'] for o in q['o']], ['会改以后设置'] * 2 + ['', ''])
            self.assertIn('future', shared_menu.questions(info, 'en')[0]['o'][1]['d'])

    def test_not_a_live_four_way_read(self):
        for bad in (SCREEN+'❯ new input', SCREEN+SCREEN, SCREEN.replace('❯ 1.', '1.'),
                    SCREEN.replace('  3.', '❯ 3.'), SCREEN.replace('  4.', '  5.'),
                    SCREEN.replace('block reads', 'block writes'), SCREEN.replace('Read(', 'Bash('),
                    SCREEN.replace('sheet', '\u202esheet'), SCREEN.replace('Tab to amend', '')):
            self.assertIsNone(dialog.parse(bad))


class Paired(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        st = _state(tmp.name)
        h = self.h = _host(st, [])
        self.phone = Phone(st)
        self.client = _ready(h, self.phone)
        self.client.p33 = True
        h.agent_cfg = {'kind': 'claude', 'dir': tmp.name, 'session_mode': 'shared'}
        a = self.a = h.agent = shared.SharedClaudeAgent(h, h.agent_cfg)
        a.session = dict(sessionId='fixture', pid=os.getpid(), startedAt=1, procStart=dialog.process_evidence.row(os.getpid())[2])
        self.row = dict(a.session, status='waiting', waitingFor='permission prompt', statusUpdatedAt=42)
        a.native_source = provenance.terminal()
        a._reg_status = 'waiting'
        self.desk = a.menu_desk
        self.addAsyncCleanup(self.desk.stop)
        self.enterContext(patch.object(native_advisory, 'registry', return_value=self.row))
        self.enterContext(patch.object(dialog.shared_interrupt, 'herdr_bin', return_value='herdr-fixture'))
        self.panes = [dict(pane_id='w1:p1', agent_session={'value':'fixture'}, terminal_id='original')]
        self.enterContext(patch.object(dialog.shared_interrupt, '_agents', return_value=self.panes))
        self.enterContext(patch.object(dialog.shared_interrupt, '_pane_from_env', return_value='w1:p1'))
        self.send = self.enterContext(patch.object(dialog.shared_interrupt, '_run', return_value={}))
        self.screen = self.enterContext(patch.object(dialog.shared_modelswitch, 'screen', return_value=SCREEN))
        self.enterContext(patch('agentj.shared_tmux_read.read', return_value=None))

    async def card(self, task):
        for _ in range(100):
            if self.h.questions:
                return next(iter(self.h.questions.values()))
            if task and task.done():
                self.fail(f'missing question, result={task.result()}')
            await asyncio.sleep(.01)
        self.fail('no question')

    def tap(self, q, n):
        picks = [[n]] if isinstance(n, int) else [n]
        obj = dict(t='q_answer', id=q.qid, pick=picks)
        self.h._q_answer(self.client, obj)
        self.assertFalse(q.fut.done())
        signed = approvals.question_message(self.h.channel, self.phone.did, q.qid, 'answer', q.qs, picks)
        obj['sig'] = wire.b64u(self.phone.sk.sign(signed))
        self.h._q_answer(self.client, obj)
        self.h._q_answer(self.client, obj)  # replay

    async def test_herdr_terminal_id_or_process_pane_required(self):
        self.panes[0]['terminal_id'] = None
        with patch.object(dialog.shared_interrupt, '_pane_from_env', return_value=None):
            self.assertIsNone(dialog._pane('herdr-fixture', self.a.session))
        self.assertEqual(dialog._pane('herdr-fixture', self.a.session)[2], 'w1:p1')
        self.panes.append(self.panes[0].copy())
        self.assertIsNone(dialog._pane('herdr-fixture', self.a.session))

    async def test_herdr_each_signed_choice_is_one_digit(self):
        for n in range(1, 5):
            self.row['statusUpdatedAt'] += 1
            await self.desk.poll()
            q = await self.card(self.desk.task)
            self.tap(q, n)
            await self.desk.task
            self.send.assert_called_once_with('herdr-fixture', 'pane', 'send-text', 'w1:p1', str(n))
            self.send.reset_mock()
        self.assertNotIn('sheet.jpg', self.h.st.log_path.read_text())
        self.assertNotIn('sheet.jpg', self.h.st.approvals_path.read_text())

    async def test_no_key_when_live_binding_changes(self):
        for change in ('path','pane','episode','session','stop','device','text','withdraw','uv','hook'):
            with self.subTest(change=change):
                self.row['statusUpdatedAt'] += 1
                await self.desk.poll()
                q = await self.card(self.desk.task)
                self.tap(q, 'free text' if change == 'text' else 1)
                with patch.object(self.h.st, 'sign_key', return_value=None) if change == 'device' else patch.object(
                        self.h, 'stopped', return_value=change == 'stop'), patch.object(dialog, '_protected', return_value=change=='uv'):
                    if change == 'path': self.screen.return_value = SCREEN.replace('sheet.jpg','different.jpg')
                    if change == 'pane': self.panes[0]['terminal_id'] = 'new'
                    if change == 'episode': self.row['statusUpdatedAt'] += 1
                    if change == 'session': self.a.session = dict(self.a.session)
                    if change == 'withdraw': self.desk.withdraw()
                    if change == 'hook': self.a.open_cards['read'] = [1]
                    await self.desk.task
                self.send.assert_not_called()
                self.screen.return_value = SCREEN
                self.panes[0]['terminal_id'] = 'original'
                self.a.open_cards.clear()

    async def test_unrecognised_is_text_only(self):
        self.screen.return_value = SCREEN.replace('block reads', 'block other reads')
        await self.desk.poll()
        self.assertIsNone(self.desk.current)
        self.assertIn('block other reads', dialog.hint(self.a, self.row))
        self.assertNotIn('read the fixture', dialog.hint(self.a, self.row))
        self.send.assert_not_called()

    async def test_native_pty(self):
        a = self.a
        a.native = SimpleNamespace(pid=os.getpid(), returncode=None)
        read, a.master = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, a.master)
        self.desk.surface.feed(SCREEN.replace('\n','\r\n').encode())
        await self.desk.poll()
        self.tap(await self.card(self.desk.task), 4)
        await self.desk.task
        os.set_blocking(read, False)
        self.assertEqual(os.read(read, 10), b'4')
        self.send.assert_not_called()

    async def test_permission_request_round_trip(self):
        for n in (3, 4, 1, 2):
            self.row['statusUpdatedAt'] += 1
            event = dict(session_id='fixture', hook_event_name='PermissionRequest', tool_name='Read',
                         tool_input={'file_path': PATH}, _agentj_gone=asyncio.get_running_loop().create_future())
            task = asyncio.create_task(self.a.hook_event(event))
            q = await self.card(task)
            await self.desk.poll()
            self.assertEqual(len(self.h.questions), 1)
            self.tap(q, n)
            result = await task
            if n in (1, 2):
                self.assertEqual(result, {})
                self.send.assert_called_once_with('herdr-fixture', 'pane', 'send-text', 'w1:p1', str(n))
                self.send.reset_mock()
            else:
                decision = result['hookSpecificOutput']['decision']
                self.assertEqual(decision['behavior'], 'allow' if n == 4 else 'deny')
                self.assertNotIn('updatedPermissions', decision)
                self.send.assert_not_called()
            if n == 4:
                self.a.state.handle(dict(hook_event_name='PostToolUse', tool_name='Read'))
            else:
                self.assertNotEqual(self.a.state.status, 'waiting')

    async def test_hook_does_not_allow_unreadable_or_substituted_targets(self):
        for screen in (None, SCREEN.replace('sheet.jpg','other.jpg')):
            self.screen.return_value = screen
            r = await self.a.hook_event(dict(session_id='fixture', hook_event_name='PermissionRequest',
                                             tool_name='Read', tool_input={'file_path': PATH}))
            self.assertEqual(r, {})
            self.assertNotEqual(self.a.state.status, 'waiting')
        self.assertFalse(self.h.questions)
        self.send.assert_not_called()

    async def test_paths_without_a_visible_prompt(self):
        self.row.clear()
        os.symlink('..', os.path.join(self.a.cfg['dir'], 'outside'))
        for path, allowed in (('../example.jpg', False), ('outside/example.jpg', False), ('example.jpg', True)):
            result = await dialog.hook_answer(self.a, {'file_path': path}, {'behavior': 'allow'},
                                              {'approval_card_shown': False}, asyncio.get_running_loop().create_future())
            self.assertEqual(result, {'behavior': 'allow'} if allowed else None)
        self.send.assert_not_called()

    async def test_missing_stamp_no_keypad_or_rewind(self):
        self.row.pop('statusUpdatedAt')
        self.screen.return_value = 'Rewind\n Restore the code and/or conversation\n Esc to cancel'
        with patch.object(self.desk, 'snapshot', side_effect=AssertionError('generic menu')):
            await self.desk.poll()
        self.assertIsNone(self.desk.task)
        self.send.assert_not_called()

    async def test_late_protection_also_blocks_hook_allow(self):
        task = asyncio.create_task(self.a.hook_event(dict(session_id='fixture', hook_event_name='PermissionRequest',
                                                          tool_name='Read', tool_input={'file_path': PATH})))
        self.tap(await self.card(task), 4)
        with patch.object(dialog, '_protected', return_value=True):
            self.assertEqual((await task)['hookSpecificOutput']['decision']['behavior'], 'deny')
        self.send.assert_not_called()

    async def test_permission_never_falls_through_to_menu_or_rewind(self):
        for text in ('❯ 1. Continue\n  2. Stop\n Esc to cancel',
                     'Rewind\n Restore the code and/or conversation\n Esc to cancel'):
            self.screen.return_value = text
            await self.desk.poll()
            self.assertIsNone(self.desk.current)
            self.assertIsNone(self.desk.task)
        self.send.assert_not_called()

    async def test_background_refresh_needs_two_stable_reads(self):
        refreshed = 'Working...\n' + SCREEN
        for last, sent in ((SCREEN, False), (refreshed, True)):
            self.row['statusUpdatedAt'] += 1
            self.screen.side_effect = [SCREEN, SCREEN, refreshed, last]
            await self.desk.poll()
            self.tap(await self.card(self.desk.task), 4)
            await self.desk.task
            self.assertEqual(self.send.call_count, int(sent))
            self.send.reset_mock()

    async def test_herdr_last_read_reused_pane_and_stale_birth(self):
        self.a.session['procStart'] = self.row['procStart'] = 'different'
        await self.desk.poll()
        self.assertIsNone(self.desk.task)
        self.a.session['procStart'] = self.row['procStart'] = dialog.process_evidence.row(os.getpid())[2]
        await self.desk.poll()
        q = await self.card(self.desk.task)
        def reuse(*args):
            if self.screen.call_count >= 3:
                self.panes[0]['terminal_id'] = 'reused'
            return SCREEN
        self.screen.side_effect = reuse
        self.tap(q, 4)
        await self.desk.task
        self.send.assert_not_called()
