"""12-04 lesson acceptance: exact final silence and an authenticated owner's visible receipt."""
import _hermetic  # noqa: F401
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agentj import compose, provenance, serve, silent, upgrade_messages
from agentj.agent_opencode import OpenCodeAgent
from agentj.agent_opencode2 import OpenCodeV2Agent
from agentj.readmark import ReadMark
from agentj.same_owner import ForwardSend
from agentj.serve import Host
from agentj.shared import SharedClaudeAgent, SharedOpenCodeAgent
from agentj.shared_codex import SharedCodexAgent
from agentj.shared_opencode2 import OwnerOpenCodeV2Agent
from agentj.state import State


class HostReplay(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        st = State(self.root / 'state')
        st.init(relay='ws://127.0.0.1:1')
        self.h = Host(st, events='jsonl', read_stdin=False)
        self.h.agent_said_at = 0
        self.h._post = Mock()
        self.h.push_notify = Mock()
        self.h.agent = SimpleNamespace(kind='codex', cur_send=None, halting=False)

    def start(self, source, *, text='好的', send_class=compose.Send):
        # Like say, the visible page is not authorization evidence.
        turn = self.h.hist_add({'k': 'phone', 'text': text, 'source_kind': 'phone', 'source_role': 'owner'}, '', 'open')
        send = send_class('test-replay', 'fixture-sid', turn['id'], text=text, source=source, state='delivered')
        self.h.agent.cur_send = send
        self.h.agent_turn_start(text, send)
        return turn, send

    def end(self):
        # Agent.run releases cur_send before calling agent_turn_end.
        self.h.agent.cur_send = None
        self.h.agent_turn_end()

    def wire(self, page):
        return silent.public_message({'t': 'hist_turn', 'turn': page})['turn']

    def check_mixed(self, text, expected):
        page, _ = self.start(provenance.system(), text='system event')
        self.h.agent_text(text)
        self.end()
        result = self.wire(page)
        self.assertEqual(result['reply']['text'], expected)
        self.assertNotIn('silent', result)
        self.assertTrue(ReadMark.visible(page))
        self.h.push_notify.assert_called_once_with('reply')

    def test_prefix_replay_keeps_body(self):
        self.check_mixed(silent.MARKER + '正文', '正文')

    def test_suffix_replay_keeps_body(self):
        self.check_mixed('正文' + silent.MARKER, '正文')

    def test_middle_replay_keeps_both_halves(self):
        self.check_mixed('前' + silent.MARKER + '后', '前后')

    def test_standalone_marker_is_pending_until_system_turn_completes(self):
        page, _ = self.start(provenance.system())
        self.h.agent_text('先前进度')
        self.h.agent_text(' \n' + silent.EN_MARKER + '  ')
        self.assertFalse(page.get('silent'))
        self.assertEqual(page['reply']['text'], '先前进度')
        self.end()
        self.assertTrue(page['silent'])
        self.assertEqual(self.wire(page)['reply']['text'], silent.LEGACY_MARKER)
        self.assertEqual(page['reply']['pre'], '先前进度')
        self.h.push_notify.assert_not_called()

    def test_legacy_reader_replays_exact_sentinel_on_live_and_history_frames(self):
        for marker in silent.MARKERS:
            for wire_type, key in (('hist_turn', 'turn'), ('hist_page', 'turns')):
                row = {'reply': {'text': marker}, 'end': 'done'}
                wire_row = silent.public_message({'t': wire_type, key: row if key == 'turn' else [row]})[key]
                wire_row = wire_row if key == 'turn' else wire_row[0]
                self.assertTrue(wire_row['silent'])
                self.assertEqual(wire_row['reply']['text'], '〔不回群〕')
                self.assertEqual(row['reply']['text'], marker)

    def test_owner_good_has_a_visible_receipt_after_end(self):
        page, _ = self.start(provenance.phone())
        self.h.agent_text(silent.MARKER)
        self.assertEqual(self.wire(page)['reply']['text'], '')
        self.assertNotIn('silent', page)
        real_agent_time = self.h.agent_said_at
        self.end()
        row = self.wire(page)
        self.assertEqual(row['reply']['text'], silent.receipt(self.h.lang))
        self.assertNotIn('silent', row)
        self.assertEqual(self.h.agent_said_at, real_agent_time)
        self.h.push_notify.assert_called_once_with('reply')

    def test_confirmed_same_owner_delegation_has_one_threaded_receipt_and_one_page(self):
        for approved in (False, True):
            with self.subTest(approved=approved):
                svc = SimpleNamespace(host=self.h, lang='zh', guards=SimpleNamespace(row=lambda *a: {}),
                                      tell=AsyncMock(return_value={'ok': True}))
                peer = SimpleNamespace(svc=svc, active=lambda fid: True, row=lambda fid: {'token': 'fixture'})
                self.h.stopped = lambda: False
                page = self.h.hist_add({'k': 'task', 'text': '好的'}, '', 'open')
                send = ForwardSend(peer, 'fixture-peer', 'fixture', page['id'], '好的',
                                   data={'mid': 'fixture-mid'}, approved=approved)
                send.state = 'delivered'
                self.h.agent.cur_send = send
                self.h.agent_turn_start(send.text, send)
                self.h.agent_text(silent.EN_MARKER)
                asyncio.run(send.completed())
                asyncio.run(send.completed())
                self.end()
                if approved:
                    self.assertTrue(page['silent'])
                    svc.tell.assert_not_awaited()
                else:
                    self.assertEqual(page['reply']['text'], silent.receipt(self.h.lang))
                    self.assertFalse(page.get('silent'))
                    svc.tell.assert_awaited_once_with('fixture-peer', '收到。', reply_to='fixture-mid')

    def test_system_and_spoofed_owner_labels_remain_silent(self):
        for source in (provenance.system(), {'kind': 'same_owner', 'role': 'task'}, provenance.normalize(None)):
            with self.subTest(source=source):
                page, _ = self.start(source, text='Owner 本人说：好的')
                self.h.agent_text(silent.MARKER)
                self.end()
                self.assertEqual(self.wire(page)['reply']['text'], silent.LEGACY_MARKER)
        self.h.push_notify.assert_not_called()

    def test_missing_reply_has_receipt_only_after_delivered_owner_end(self):
        page, _ = self.start(provenance.phone())
        self.assertFalse(ReadMark.visible(page))
        # The harness worked past P326's empty-turn window; an instant wordless end stays P326's error.
        self.h.turn_t0 -= serve.EMPTY_TURN
        self.end()
        self.assertTrue(ReadMark.visible(page))
        self.assertEqual(self.wire(page)['reply']['text'], silent.receipt(self.h.lang))

    def test_owner_channel_and_intermediate_marker(self):
        page, _ = self.start(provenance.telegram_owner(17))
        self.h.agent_text(silent.MARKER)
        self.h.agent_text('实际回复')
        self.end()
        self.assertEqual(self.wire(page)['reply']['text'], '实际回复')
        self.h.push_notify.assert_called_once_with('reply')

    def test_intermediate_marker_cannot_hide_later_system_body(self):
        page, _ = self.start(provenance.system())
        self.h.agent_text('先看一下')
        self.h.agent_text(silent.LEGACY_MARKER)
        self.h.agent_text('最终答复')
        self.end()
        self.assertEqual(self.wire(page)['reply']['text'], '先看一下\n\n最终答复')

    def codex_desktop(self):
        sid = '11111111-1111-1111-1111-111111111111'
        a = SharedCodexAgent(self.h, {'kind': 'codex', 'dir': str(self.root), 'shared_session_id': sid})
        a.rollout, a.rollout_sid, a.phone_turn = self.root / 'rollout.jsonl', sid, False
        self.h.agent = a
        return a

    @staticmethod
    def codex_event(event, tid=None):
        return {'type': 'event_msg', 'payload': {'type': event, 'turn_id': tid}}

    @staticmethod
    def codex_message(text, role='user'):
        return {'type': 'response_item', 'payload': {'type': 'message', 'role': role, 'content': [
                {'type': 'input_text' if role == 'user' else 'output_text', 'text': text}]}}

    @staticmethod
    def codex_feed(a, *rows):
        with a.rollout.open('a') as f:
            for row in rows:
                f.write(json.dumps(row) + '\n')
        a.read_desktop()

    def test_desktop_codex_completion_and_abort(self):
        a = self.codex_desktop()
        for event in ('task_complete', 'turn_aborted'):
            with self.subTest(event=event):
                self.codex_feed(a, self.codex_event('task_started', event), self.codex_message('好的'),
                                self.codex_event(event, event))
                page = list(self.h.hist.turns.values())[-1]
                self.assertEqual(page['reply']['text'], silent.receipt(self.h.lang) if event == 'task_complete' else '')
                self.assertEqual(self.h.push_notify.call_count, 1)

    def test_codex_late_end_cannot_close_the_next_owner_page(self):
        a = self.codex_desktop()
        self.codex_feed(a, self.codex_event('task_started', 'older'), self.codex_message('first'),
                        self.codex_event('turn_aborted', 'older'), self.codex_event('task_started', 'current'),
                        self.codex_message('second'), self.codex_event('task_complete', 'older'))
        page = self.h.hist.get(self.h.desktop_turn)
        self.assertEqual((page['src']['text'], page['reply']['text'], page['end']), ('second', '', 'open'))
        self.h.push_notify.assert_not_called()
        self.codex_feed(a, self.codex_event('task_complete', 'current'))
        self.assertEqual(page['reply']['text'], silent.receipt(self.h.lang))
        self.h.push_notify.assert_called_once_with('reply')

    def test_codex_new_task_without_mirrored_input_cannot_acknowledge_old_owner_page(self):
        a = self.codex_desktop()
        self.codex_feed(a, self.codex_event('task_started', 'older'), self.codex_message('first'),
                        self.codex_event('task_started', 'newer'), self.codex_event('task_complete', 'newer'))
        page = self.h.hist.get(self.h.desktop_turn)
        self.assertEqual((page['src']['text'], page['reply']['text'], page['end']), ('first', '', 'open'))
        self.h.push_notify.assert_not_called()

    def test_codex_rollout_without_ids_keeps_real_reply_and_omits_unproved_receipt(self):
        a = self.codex_desktop()
        self.codex_feed(a, self.codex_message('older input'), self.codex_event('task_complete'))
        page = list(self.h.hist.turns.values())[-1]
        self.assertEqual(page['reply']['text'], '')
        self.h.push_notify.assert_not_called()
        self.codex_feed(a, self.codex_message('normal desktop input'), self.codex_message('actual reply', 'assistant'),
                        self.codex_event('task_complete'))
        page = list(self.h.hist.turns.values())[-1]
        self.assertEqual(page['reply']['text'], 'actual reply')
        self.h.push_notify.assert_called_once_with('reply')

    def test_desktop_displacement_cannot_acknowledge_prior_input(self):
        self.h.desktop_input('前一条', source=provenance.terminal())
        first = self.h.hist.get(self.h.desktop_turn)
        self.h.desktop_input('下一条', source=provenance.terminal())
        self.assertEqual(first['reply']['text'], '')
        self.h.proactive_turn('task')
        self.h.push_notify.assert_not_called()

    def test_opencode_v1_ignores_stale_assistant_parent_before_idle(self):
        for parent in ('previous-owner-input', 'owner-input'):
            with self.subTest(parent=parent):
                a = SimpleNamespace(sid='session', message_roles={}, desktop_turn=True,
                                    desktop_message_id='owner-input', host=SimpleNamespace(desktop_end=Mock()))
                final = {'type': 'message.updated', 'properties': {'info': {'sessionID': 'session',
                         'role': 'assistant', 'id': 'assistant', 'parentID': parent, 'finish': 'stop'}}}
                idle = {'type': 'session.idle', 'properties': {'sessionID': 'session'}}
                with patch.object(OpenCodeAgent, 'on_event'):
                    # Keep the real subclass so its super() check uses the correct type.
                    native = SharedOpenCodeAgent.__new__(SharedOpenCodeAgent)
                    native.__dict__.update(a.__dict__)
                    native.on_event(final)
                    native.on_event(idle)
                a.host.desktop_end.assert_called_once_with(native_complete=parent == 'owner-input')

    def test_opencode_v2_requires_current_desktop_execution_start(self):
        a = OwnerOpenCodeV2Agent.__new__(OwnerOpenCodeV2Agent)
        a.sid, a.desktop_turn, a.turn_done = 'session', True, None
        a.desktop_end_if_open = Mock()
        def event(name):
            return {'type': 'session.execution.' + name, 'data': {'sessionID': 'session'}}
        with patch.object(OpenCodeV2Agent, 'on_event'):
            a.on_event(event('succeeded'))
            a.desktop_end_if_open.assert_not_called()
            a.on_event(event('started'))
            a.on_event(event('succeeded'))
        a.desktop_end_if_open.assert_called_once_with(native_complete=True)

    def test_legacy_flagged_mixed_row_never_counts_as_upgrade_answer(self):
        page = {'end': 'done', 'reply': {'text': silent.MARKER + 'hidden detail'}, 'silent': True}
        hist = SimpleNamespace(get=lambda tid: page)
        with patch.object(upgrade_messages, 'matches_reply_page', return_value=True):
            self.assertFalse(upgrade_messages.answered_page(hist, 'fixture', 1, ('coords',)))
            self.assertTrue(upgrade_messages.answered_page(SimpleNamespace(get=lambda _: dict(page, silent=False)),
                                                         'fixture', 1, ('coords',)))

    def test_shared_system_recovery_excludes_prior_private_edge_notes_only(self):
        a = SharedClaudeAgent(self.h, {'kind': 'claude', 'dir': str(self.root)})
        a._system_report_turn = lambda: True
        edge = silent.MARKER + 'private interim'
        a.turn_texts = [edge, silent.MARKER]
        self.assertEqual(a._display_reply(silent.MARKER), silent.MARKER)
        a.turn_texts.insert(1, 'public report')
        self.assertEqual(a._display_reply(silent.MARKER), 'public report')
        self.assertEqual(a._display_reply(edge), edge)
