"""0.31.23 headline (chairman 12-16 21:26 「这个问题挺烦人的」, paid customer co-22aee8 on macOS): the owner sends a message,
a host background-completion notice lands inside that turn, and from then on the turn is judged as the notice — writes
and `agentj plaza install` are refused (「这一轮来自『已核实 · 主机系统提示（后台活结束）』……」, or 「认不出是主人会话」).

Independent Claude (agent.ClaudeAgent): Claude Code 2.1.336 (recorded, test_0311_continuation RecordedLaterInputs) runs
a frame written while a bare-init (native) turn is open as its OWN next turn, after that native turn's root result. The
queue loop ended the owner's turn on that foreign result, the Notifier saw the host idle and the completion Send became
the current Send while Claude was starting the owner's turn (Claude merges it at the next tool boundary). Fix: a root
result that closes a native turn while the current Send's frame is still untaken does not end that Send's turn.

Shared Claude (shared.SharedClaudeAgent) is NOT changed here (security review F1): P135 still lets the next committed
Stop claim a phone message delivered to a busy native — SharedP135 pins that; the gap is an ADR GAP line.

The host notice keeps its own turn. An automation Send and a frame absorbed into a bare native turn make ordinary
harness calls (0.33.0 zero-intercept: passed on, audited "harness"), but none acquires owner attribution.
"""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import asyncio
import contextlib
import tempfile
from pathlib import Path
import json
import os
import sys
import unittest
from unittest import mock

from agentj import application_ingress, approvals, claude_children, claude_inbound, plaza_perms, provenance, shared
from agentj.agent import ClaudeAgent
from agentj.background_done import CompletionSend
from agentj.browser_login import RequestPhone
from agentj.compose import Send
from test_p551_confirm_levels import Base
import test_p424_held as held_fixture

SESSION = 'native-0323'


class Proc:
    """The Host-owned Claude process as the queue loop sees it: stdin frames are recorded, events are fed by the test."""
    def __init__(self):
        self.returncode, self.pid, self.frames, self.stdin = None, os.getpid(), [], self

    def write(self, line):
        self.frames.append(json.loads(line))

    async def drain(self):
        pass


class IndependentInsert(unittest.IsolatedAsyncioTestCase):
    darwin = False

    async def asyncSetUp(self):
        fixture = Base()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.host, self.remote, self.sent = fixture.host, fixture.s, fixture.sent
        self.remote.sign_pub = self.host.st.sign_key(self.remote.device)
        self.remote.login_phone = RequestPhone.from_session(self.host, self.remote)
        self.host.ask_ttl = 0.05
        agent = self.agent = ClaudeAgent(self.host, dict(self.host.agent_cfg, session_mode='independent'))
        self.host.agent = agent
        agent.proc = self.proc = Proc()
        agent.claude_children = self.roster = claude_children.Roster(agent, self.proc)
        agent.got_init = agent.native_goal_checked = True
        agent.context_meter = mock.AsyncMock()
        for p in (mock.patch.object(claude_children, 'HOLD_SILENCE', 0.1),     # the native turn went quiet (tool / thinking)
                  mock.patch.object(type(self.host), 'agent_text', lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        if self.darwin:
            p = mock.patch.object(sys, 'platform', 'darwin')
            p.start()
            self.addCleanup(p.stop)
        agent.start()
        self.addCleanup(agent.task.cancel)
        self.calls = 0

    def emit(self, typ, **kw):
        ev = {'type': typ, 'session_id': SESSION, **kw}
        self.roster.note(ev)                 # ClaudeAgent._read: roster first, then on_event
        self.agent.on_event(ev)

    async def frame(self, n):
        for _ in range(300):
            frames = [f for f in self.proc.frames if f.get('type') == 'user']
            if len(frames) >= n:
                return frames[n - 1]['uuid']
            await asyncio.sleep(0.01)
        self.fail("frame %d was never written: %r" % (n, self.proc.frames))

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0.02)

    async def owner_message(self, text):
        await self.host._app(self.remote, {'t': 'msg', 'text': text})

    def notice(self):
        """The Host's completion notice (background_done.Notifier.tick). macOS: busy_launch has no /proc, the job is
        foreign and the Send's source unknown (「主机系统提示（后台活结束 · 非主人派发）」)."""
        send = CompletionSend(990 + self.calls, '〔Agent J 系统提示〕后台活『render』已结束（用时 30 秒，退出码 0）。', ['job'])
        if self.darwin:
            send.source = provenance.normalize(None)
        return send

    def notifier_submits(self):
        """Notifier.tick's gate (ready(): idle, empty queue, no current Send) — then agent.submit."""
        a = self.agent
        if a.status != 'idle' or not a.q.empty() or a.cur_send is not None:
            return None
        send = self.notice()
        a.submit(send)
        return send

    async def held_result(self):
        """Turn 1 (owner) brackets the stream; turn 2: a native (bare-init) turn runs when the owner writes again, and
        that native turn's result arrives before Claude takes the owner's frame."""
        await self.owner_message('Start the render.')
        first = await self.frame(1)
        self.emit('system', subtype='init', user_message_uuids=[first])
        self.emit('user', uuid=first, isReplay=True, message={'role': 'user', 'content': 'x'})
        self.emit('result', subtype='success', result='started')
        await self.settle()
        self.emit('system', subtype='task_notification', status='completed', task_type='local_bash',
                  tool_use_id='bg-0', task_id='bg-task', run_id='bg-run')
        self.emit('system', subtype='init')                                    # the notification's own turn
        self.emit('assistant', uuid='a-native', message={'role': 'assistant', 'content': [{'type': 'text', 'text': '…'}]})
        await asyncio.sleep(0.15)                                              # quiet longer than HOLD_SILENCE
        await self.owner_message('Write the two draft files now.')            # 「主人消息」
        owner = await self.frame(2)
        send = self.agent.cur_send
        self.assertTrue(provenance.is_owner(send.source))
        self.emit('result', subtype='success', result='native done',          # the native turn's own result
                  origin={'kind': 'task-notification', 'producer': 'session-task', 'runId': 'bg-run'})
        await self.settle()
        return send, owner

    async def owner_opened_turn(self):
        send, owner = await self.held_result()
        inserted = self.notifier_submits()                                     # 「中途插进一条后台完成提示」
        await self.settle()
        self.emit('system', subtype='init', user_message_uuids=[owner])        # Claude now runs the owner's frame
        self.emit('user', uuid=owner, isReplay=True, message={'role': 'user', 'content': 'x'})
        return send, inserted

    async def call(self, tool, inp):
        self.calls += 1
        ident = 'tool-%d' % self.calls
        self.emit('assistant', uuid='m-%d' % self.calls,
                  message={'role': 'assistant', 'content': [{'type': 'tool_use', 'id': ident, 'name': tool, 'input': inp}]})
        binding = await self.roster.find(ident, tool, inp)
        with claude_children.scope(self.roster, binding):
            from agentj import approval_offlist
            typed = approval_offlist.source(self.host)
            return typed, await self.host.ask(tool, inp, _harness_permission=True)

    def write(self, name):
        return 'Bash', {'command': 'printf draft > %s' % name}

    # -- the customer's path ------------------------------------------------------------------------------------------
    async def test_owner_writes_after_a_completion_notice_is_queued(self):
        owner, inserted = await self.owner_opened_turn()
        typed, result = await self.call(*self.write('draft-a.md'))
        self.assertEqual(('owner_remote', 'allow'), (typed['type'], result['behavior']), result.get('message'))
        _, edit = await self.call('Write', {'file_path': os.path.join(self.agent.cfg['dir'], 'draft-b.md'), 'content': 'x'})
        self.assertEqual('allow', edit['behavior'], edit.get('message'))
        self.assertIsNone(inserted, 'the owner turn ended on the native turn\'s result; the notice became current')
        self.assertIs(self.agent.cur_send, owner)

    async def test_plaza_install_gate_keeps_the_owner_turn(self):
        owner, _ = await self.owner_opened_turn()
        gate = plaza_perms.turn_gate(self.host)
        self.assertEqual((False, None), (gate['gated'], gate['via']), gate)
        self.assertTrue(provenance.owner_speaking(self.agent))
        self.assertTrue(application_ingress._owner_turn(self.agent))
        self.assertIs(self.agent.cur_send, owner)

    # -- never wider ----------------------------------------------------------------------------------------------
    async def test_the_notice_gets_its_own_turn_and_stays_restricted(self):
        owner, _ = await self.owner_opened_turn()
        self.emit('result', subtype='success', result='drafts written')        # the owner's own turn ends
        await self.settle()
        self.assertIsNone(self.agent.cur_send)
        notice = self.notifier_submits()
        self.assertIsNotNone(notice)
        uuid = await self.frame(3)
        self.assertIs(self.agent.cur_send, notice)
        self.emit('system', subtype='init', user_message_uuids=[uuid])
        self.emit('user', uuid=uuid, isReplay=True, message={'role': 'user', 'content': 'x'})
        typed, result = await self.call(*self.write('notice-asked.md'))
        self.assertFalse(typed['type'].startswith('owner'), typed)
        # 0.33.0 zero-intercept tunnel: the notice turn is still never the owner's, but its ordinary harness call is
        # passed on (audited "harness") instead of refused as a read-only turn.
        self.assertEqual('allow', result['behavior'])
        self.assertEqual('harness', approvals.read_log(self.host.st)[-1]['reason'])
        self.assertFalse(provenance.owner_speaking(self.agent))

    async def test_a_guest_send_queued_behind_the_owner_never_borrows_it(self):
        owner, _ = await self.owner_opened_turn()
        guest = Send('hook', 'guest-0323', 5000, text='webhook body', by='qa-webhook', source=provenance.automation('qa-webhook'))
        self.agent.submit(guest)
        await self.settle()
        self.assertIs(self.agent.cur_send, owner, 'a guest Send never becomes current inside the owner\'s turn')
        self.emit('result', subtype='success', result='done')
        uuid = await self.frame(3)
        self.assertIs(self.agent.cur_send, guest)
        self.emit('system', subtype='init', user_message_uuids=[uuid])
        self.emit('user', uuid=uuid, isReplay=True, message={'role': 'user', 'content': 'x'})
        typed, result = await self.call(*self.write('guest.md'))
        self.assertEqual('automation', typed['type'])
        self.assertFalse(provenance.owner_speaking(self.agent))
        row = approvals.read_log(self.host.st)[-1]
        self.assertEqual(('allow', 'automation', 'harness'), (result['behavior'], row['source'], row['reason']))

    async def test_a_second_native_turn_before_the_owner_frame_releases_the_turn(self):
        """Security review F2: Claude opens another bare-init native turn before taking the held owner frame — that
        turn must not run under the owner's Send (turn gate / owner_speaking); the turn ends as before. It is still the
        Agent going on by itself after the owner's turn, so it may ask for a card (vr-cloud-owner-false-reject-1224)."""
        owner, _ = await self.held_result()
        self.assertIs(self.agent.cur_send, owner)
        self.emit('system', subtype='init')                                    # N2: another notification turn
        await self.settle()
        self.assertTrue(self.agent.turn_done is None or self.agent.turn_done.is_set())
        self.assertIsNot(self.agent.cur_send, owner)
        gate = plaza_perms.turn_gate(self.host)
        self.assertNotEqual((False, None), (gate['gated'], gate['via']), gate)
        self.assertTrue(application_ingress._owner_turn(self.agent))
        self.assertFalse(provenance.owner_speaking(self.agent))

    async def test_owner_frame_absorbed_into_the_native_turn_ends_with_it_without_owner_authority(self):
        """Recorded `input_just_after_notification`: the frame is echoed inside the bare-init turn — that native result
        is its end (no hang), and calls in the notification-opened turn remain unattributed."""
        await self.owner_message('Start the render.')
        first = await self.frame(1)
        self.emit('system', subtype='init', user_message_uuids=[first])
        self.emit('user', uuid=first, isReplay=True, message={'role': 'user', 'content': 'x'})
        self.emit('result', subtype='success', result='started')
        await self.settle()
        self.emit('system', subtype='task_notification', status='completed', task_type='local_bash',
                  tool_use_id='bg-0', task_id='bg-task', run_id='bg-run')
        self.emit('system', subtype='init')
        await asyncio.sleep(0.15)
        await self.owner_message('Write the draft.')
        owner = await self.frame(2)
        self.emit('user', uuid=owner, isReplay=True, message={'role': 'user', 'content': 'x'})    # absorbed
        typed, result = await self.call(*self.write('absorbed.md'))
        self.assertEqual(('unknown', 'unknown'), (typed['type'], typed['trust']))
        row = approvals.read_log(self.host.st)[-1]
        self.assertEqual(('allow', 'unknown', 'harness'), (result['behavior'], row['source'], row['reason']))
        self.emit('result', subtype='success', result='done',
                  origin={'kind': 'task-notification', 'producer': 'session-task', 'runId': 'bg-run'})
        await self.settle()
        self.assertIsNone(self.agent.cur_send, 'the native result that carried the frame ends its turn')

    async def test_own_result_still_ends_the_turn(self):
        await self.owner_message('Hello.')
        uuid = await self.frame(1)
        self.emit('system', subtype='init', user_message_uuids=[uuid])
        self.emit('user', uuid=uuid, isReplay=True, message={'role': 'user', 'content': 'x'})
        self.emit('result', subtype='success', result='hi')
        await self.settle()
        self.assertIsNone(self.agent.cur_send)
        self.assertEqual('idle', self.agent.status)


class IndependentInsertDarwin(IndependentInsert):
    """The customer's macOS branch: every Agent J job is foreign there, so the notice's Send has an unknown source."""
    darwin = True


class SharedP135(unittest.IsolatedAsyncioTestCase):
    """Shared Claude is unchanged (security review F1, ADR GAP): a phone message delivered while the native is busy is
    still claimed by the next committed Stop, whichever turn that Stop belongs to."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        h = self.h = held_fixture.Host424(tmp.name)
        a = self.a = held_fixture.Held.agent(self, h)
        a.transcript = Path(tmp.name) / 'native.jsonl'
        a.transcript.write_text('')
        a.state.status = 'working'                      # an earlier native turn (desktop / notification) is running
        h.agent_text = lambda text: h.hist_update(h.cur_turn, text=text) if h.cur_turn else None
        h.desktop_text = h.desktop_end = lambda *x, **k: None
        h.turn_queued_note = h.background_done_readback = lambda *x: None
        self.tasks = []
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for p in (mock.patch.object(shared, 'claude_send'), mock.patch.object(shared, 'claude_sessions', return_value=[a.session]),
                  mock.patch.object(shared, 'CLAUDE_INPUT_WAIT', .2), mock.patch.object(shared, 'DESKTOP_IDLE_WAIT', 5),
                  mock.patch.object(claude_inbound, 'hold_reason', return_value=None),
                  mock.patch.object(claude_inbound, 'effective', return_value=('user', None, 'accept'))):
            stack.enter_context(p)

    async def asyncTearDown(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def test_the_next_stop_claims_the_phone_message_at_once(self):
        page = held_fixture.send(self.h, '你看得到吗')
        page.sid, page.source = 'request-%d' % page.turn, provenance.phone()
        self.a.cur_send = page
        self.h.agent_turn_start(page.text, page)
        task = asyncio.create_task(self.a.turn(page.text))
        self.tasks.append(task)
        await asyncio.sleep(.35)                         # past CLAUDE_INPUT_WAIT: waiting in the busy native's queue
        self.assertTrue(self.a.phone_claim)
        self.a._finish_stop('两件事都办好了')
        await asyncio.wait_for(task, .1)
        self.assertEqual('两件事都办好了', self.h.hist.get(page.turn)['reply']['text'])


if __name__ == '__main__':
    unittest.main()
