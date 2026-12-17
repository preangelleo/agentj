"""vr-stale-queue-1216: an owner message the native already took never stays in the phone's queue.

12-16 19:43 / 19:50: Claude Code 2.1.296 took both phone messages mid-turn as an `attachment` / `queued_command`
(no UserPromptSubmit, no user item). received() only knew the user item, so the 10 s input wait timed out and held.note
marked the page `held: pending` 10 s AFTER the native took it — no later event could match, the rows stayed for good.
② `agentj queue` / `clear`: serve's control socket gets the phone's queue_drop rules.
"""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from agentj import claude_inbound, provenance, queue_drop, shared, shared_turn_origin
import test_p424_held as fixture


def queued_command(a, session, text, source, **over):
    """The transcript row Claude Code 2.1.29x writes when a message arrives while the model is working."""
    att = a.native_request
    origin = {'kind': 'peer', 'from': 'uds:' + session['messagingSocketPath'], 'msg_id': att.record_id}
    now = datetime.now(timezone.utc).isoformat()
    row = {'type': 'attachment', 'sessionId': session['sessionId'], 'isSidechain': False, 'timestamp': now,
           'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'isMeta': True, 'timestamp': now,
                          'origin': origin, 'prompt': provenance.envelope(session['messagingSocketPath'], text, source)}}
    for k, v in over.items():
        if k == 'item_timestamp':
            row['timestamp'] = v
        else:
            row['attachment'][k] = v
    return row


class MidTurnQueuedCommand(unittest.IsolatedAsyncioTestCase):
    agent = fixture.Held.agent

    async def run_turn(self, over=None, late=False):
        temp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(temp.cleanup)
        h = fixture.Host424(temp.name)
        a = self.agent(h)
        h.agent = a
        page = fixture.send(h, 'Shorts 也做 4K 吧')
        page.sid, page.source = 'request-vsq', provenance.phone()
        a.cur_send = page
        h.agent_turn_start(page.text, page)
        a.transcript = Path(temp.name) / 'native.jsonl'
        a.transcript.write_text('')
        a.state.status = 'working'                      # the native is busy: the message waits in its queue
        h.agent_text = lambda text: h.hist_update(page.turn, text=text)
        h.desktop_text = h.desktop_end = lambda *x: None
        h.turn_queued_note = lambda on: None
        rows = []

        def transport(session, text, source):
            rows.append(queued_command(a, session, text, source, **(over or {})))

        async def observe():
            while not rows:
                await asyncio.sleep(.001)
            a.transcript.write_text(json.dumps(rows[0]) + '\n')
            a.read_transcript()
            if a.native_request.received:
                a._finish_stop('收到。')

        observer = None if late else asyncio.create_task(observe())
        try:
            with patch.object(shared, 'claude_send', side_effect=transport), \
                 patch.object(shared, 'claude_sessions', return_value=[a.session]), \
                 patch.object(shared, 'CLAUDE_INPUT_WAIT', .04), patch.object(shared, 'DESKTOP_IDLE_WAIT', .04), \
                 patch.object(claude_inbound, 'hold_reason', return_value=None), \
                 patch.object(claude_inbound, 'effective', return_value=('user', None, 'accept')):
                await asyncio.wait_for(a.turn(page.text), 2)
        finally:
            if observer:
                observer.cancel()
                await asyncio.gather(observer, return_exceptions=True)
        return h, a, page, rows

    async def test_mid_turn_queued_command_is_a_receipt_no_held_marker(self):
        h, a, page, _ = await self.run_turn()
        self.assertNotIn('held', h.hist.get(page.turn).get('card') or {})
        self.assertFalse(any(ev == 'shared_input_unaccepted' for ev, _ in h.logs))
        self.assertTrue(a.native_request.received)
        # display receipt only: never strict owner attestation / turn authority
        self.assertFalse(a.native_request.consumed)
        self.assertFalse(a.input_seen.is_set())
        self.assertFalse(a.phone_anchored)

    async def test_late_queued_command_clears_existing_marker(self):
        h, a, page, rows = await self.run_turn(late=True)
        self.assertEqual(h.hist.get(page.turn)['card']['held'], 'pending')
        a.transcript.write_text(json.dumps(rows[0]) + '\n')
        with patch.object(shared, 'claude_sessions', return_value=[a.session]):
            a.read_transcript()
        self.assertNotEqual((h.hist.get(page.turn).get('card') or {}).get('held'), 'pending')

    async def test_other_record_or_other_attachment_is_not_a_receipt(self):
        for over in ({'origin': {'kind': 'peer', 'msg_id': 'another-record'}}, {'type': 'nested_memory'},
                     {'origin': {'kind': 'peer'}},                  # security review N1: our record id is required
                     {'isMeta': False}, {'timestamp': '2000-01-01T00:00:00Z'}, {'timestamp': 'not-a-time'}, {'timestamp': '0001-01-01T00:00:00'},
                     {'item_timestamp': '2000-01-01T00:00:00Z'},     # N2: an old row-level stamp also refuses
                     {'prompt': 'Shorts 也做 4K 吧'}):
            with self.subTest(over=over):
                h, a, page, _ = await self.run_turn(over)
                self.assertEqual(h.hist.get(page.turn)['card']['held'], 'pending')
                self.assertFalse(a.native_request.received)


class QueueCommand(unittest.IsolatedAsyncioTestCase):
    """② `agentj queue` / `clear`: serve's control socket gets the phone's queue_drop rules, nothing more."""

    def host(self, root):
        h = fixture.Host424(root)
        h.agent, h.sends, h.changed = None, SimpleNamespace(items={}), 0
        h._paired_live = lambda s: False                 # no phone in this test: only the control socket path
        h.status_changed = lambda: setattr(h, 'changed', h.changed + 1)
        n = provenance.normalize(provenance.phone())
        mk = lambda text, end='open', card=None, **src: h.hist.add(
            {'k': 'phone', 'text': text, 'source_kind': n['kind'], 'source_role': n['role'], **src}, '', end,
            card={'queued': True} if card is None else card)['id']
        return h, mk

    async def test_list_and_clear_follow_queue_drop_rules(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as root:
            h, mk = self.host(root)
            waiting = mk('还在排队')
            handed = mk('已交给主会话', card={'queued': True, 'held': 'pending'})
            ended = mk('Shorts 也做 4K 吧', end='done', card={'queued': True, 'held': 'pending', 'stuck': True})
            running = mk('正在执行')
            hook = mk('hook notice', via='hook')
            h.cur_turn = running
            # 0378: a held page stays queued after the busy turn ended (it may still run) — the incident's shape
            self.assertEqual([x['id'] for x in queue_drop.listing(h)], [waiting, handed, ended])
            self.assertTrue(queue_drop.listing(h)[1]['held'])
            res = await queue_drop.on_ctl(h, {'cmd': 'queue_clear', 'turns': [running, ended, hook, waiting]})
            self.assertEqual((res['turns'], res['skipped']), ([ended, waiting], [running, hook]))
            self.assertEqual((h.hist.get(waiting)['end'], h.hist.get(waiting)['card']), ('stopped', {'dropped': True}))
            self.assertEqual(h.hist.get(ended)['card'], {'unconfirmed': True})     # said 「可能仍会被执行」, never silent
            self.assertEqual(h.hist.get(running)['end'], 'open')
            res = await queue_drop.on_ctl(h, {'cmd': 'queue_clear', 'all': True})
            self.assertEqual(res['turns'], [handed])
            self.assertTrue(h.hist.get(handed)['card'].get('unconfirmed'))     # may still run: said so, never silently
            self.assertEqual(queue_drop.listing(h), [])
            self.assertIn(('queue_drop', {'count': 1, 'by': 'control', 'all': True}), h.logs)

    async def test_message_still_on_its_way_is_never_cleared_from_control(self):
        """security review B1: only the owner's paired phone may take back a message the Agent has not received."""
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as root:
            h, mk = self.host(root)
            tid = mk('停下，别删那个目录')
            send = SimpleNamespace(sid='s-1', turn=tid, state='pending', lock=asyncio.Lock())
            h.sends.items = {'s-1': send}
            self.assertEqual([x['id'] for x in queue_drop.listing(h)], [tid])
            for req in ({'turns': [tid]}, {'all': True}):
                res = await queue_drop.on_ctl(h, req)
                self.assertEqual(res['turns'], [])
                self.assertEqual(send.state, 'pending')
                self.assertEqual(h.hist.get(tid)['end'], 'open')
                self.assertNotIn('dropped', h.hist.get(tid)['card'])

    async def test_bad_args_change_nothing(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as root:
            h, mk = self.host(root)
            tid = mk('还在排队')
            for req in ({'turns': []}, {'turns': ['1']}, {'turns': list(range(65))}, {}):
                self.assertEqual(await queue_drop.on_ctl(h, req), {'ok': False, 'error': 'args'})
            self.assertEqual(h.hist.get(tid)['end'], 'open')

    async def test_waiting_command_page_stays_cmd_cancels(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as root:
            h, _ = self.host(root)
            tid = h.hist.add({'k': 'cmd', 'text': '/compact'}, '', 'open', card={'queued': True})['id']
            self.assertFalse(await queue_drop._drop(h, None, tid, True, via='control'))

    def test_cli_parser_has_one_queue_subcommand(self):
        import ast, pathlib
        src = (pathlib.Path(queue_drop.__file__).parent / 'cli.py').read_text()
        names = [n.args[0].value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
                 and getattr(n.func, 'attr', '') == 'add_parser' and n.args and isinstance(n.args[0], ast.Constant)]
        self.assertEqual(names.count('queue'), 1)
