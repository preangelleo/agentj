"""0311-lesson-regressions: the owner-receipt lesson must not mask P326 or crash an unattached OpenCode adapter."""
import _hermetic  # noqa: F401
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from _testtmp import TEST_TMP
from agentj import compose, provenance, serve, silent
from agentj.same_owner import ForwardSend
from agentj.serve import Host
from agentj.shared import SharedOpenCodeAgent
from agentj.state import State


class Base(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        st = State(self.root / 'state')
        st.init(relay='ws://127.0.0.1:1')
        self.h = Host(st, events='jsonl', read_stdin=False)
        self.h._post = Mock()
        self.h.push_notify = Mock()
        self.h.emit = Mock()
        self.h.agent = SimpleNamespace(kind='opencode', cur_send=None, halting=False)
        self.events = []
        log = st.log
        st.log = lambda ev, **kw: (self.events.append(ev), log(ev, **kw))

    def owner_turn(self):
        page = self.h.hist_add({'k': 'phone', 'text': 'hello'}, '', 'open')
        send = compose.Send('fixture', 'fixture-sid', page['id'], text='hello', source=provenance.phone(),
                            state='delivered')
        self.h.agent.cur_send = send
        self.h.agent_turn_start(send.text, send)
        self.h.agent.cur_send = None
        return page


class EmptyOwnerTurn(Base):
    def test_instant_wordless_owner_turn_is_p326_error_not_receipt(self):
        page = self.owner_turn()
        self.h.agent_turn_end()
        self.assertEqual(self.events.count('turn_empty'), 1)
        self.assertEqual(page['end'], 'failed')
        self.assertNotEqual(page['reply']['text'], silent.receipt(self.h.lang))
        notices = [p for p in self.h.hist.turns.values() if p['src'].get('k') == 'sys']
        # 0.31.1 (0311-failure-notices): on the owner's own page the P326 line is that turn's reply, not a background notice
        self.assertEqual([p['reply']['text'] for p in notices], [])
        self.assertIn('一个字也没回', page['reply']['text'])

    def test_owner_marker_inside_window_still_gets_receipt(self):
        page = self.owner_turn()
        self.h.agent_text(silent.MARKER)
        self.h.agent_turn_end()
        self.assertNotIn('turn_empty', self.events)
        self.assertEqual(page['reply']['text'], silent.receipt(self.h.lang))
        self.assertEqual(page['end'], 'done')

    def test_wordless_owner_turn_past_window_gets_receipt(self):
        page = self.owner_turn()
        self.h.turn_t0 -= serve.EMPTY_TURN
        self.h.agent_turn_end()
        self.assertNotIn('turn_empty', self.events)
        self.assertEqual(page['reply']['text'], silent.receipt(self.h.lang))


class SameOwnerEmptyTurn(Base):
    """ForwardSend.completed runs before agent_turn_end, so it must apply P326 itself (security review M1)."""
    def run_forward(self, *, said=None, late=False):
        svc = SimpleNamespace(host=self.h, lang='zh', guards=SimpleNamespace(row=lambda *a: {}),
                              tell=AsyncMock(return_value={'ok': True}))
        peer = SimpleNamespace(svc=svc, active=lambda fid: True, row=lambda fid: {'token': 'fixture'})
        self.h.stopped = lambda: False
        page = self.h.hist_add({'k': 'task', 'text': '好的'}, '', 'open')
        send = ForwardSend(peer, 'fixture-peer', 'fixture', page['id'], '好的', data={'mid': 'fixture-mid'})
        send.state = 'delivered'
        self.h.agent.cur_send = send
        self.h.agent_turn_start(send.text, send)
        if said is not None:
            self.h.agent_text(said)
        if late:
            self.h.turn_t0 -= serve.EMPTY_TURN
        asyncio.run(send.completed())
        self.h.agent.cur_send = None
        self.h.agent_turn_end()
        return svc.tell.await_args.args[1]

    def test_instant_wordless_forward_is_not_a_receipt(self):
        self.assertEqual(self.run_forward(), '处理已结束，没有返回结果，请在接收设备核实。')

    def test_marker_forward_gets_receipt_and_wordless_stays_honest(self):
        self.assertEqual(self.run_forward(said=silent.MARKER), silent.receipt('zh'))
        self.assertEqual(self.run_forward(late=True), '处理已结束，没有返回结果，请在接收设备核实。')


class UnattachedOpenCode(Base):
    def test_events_before_prime_do_not_raise(self):
        a = SharedOpenCodeAgent(self.h, {'dir': str(self.root)})
        a.sid, a.message_roles = 's', {}
        self.assertNotIn('desktop_turn', vars(a))     # not primed yet
        a.on_event({'type': 'message.updated', 'properties': {'info': {
            'sessionID': 's', 'id': 'm1', 'role': 'assistant', 'finish': 'stop', 'parentID': 'u1'}}})
        self.assertEqual(a.message_roles['m1'], 'assistant')
        self.assertFalse(getattr(a, 'desktop_finished', False))


if __name__ == '__main__':
    unittest.main()
