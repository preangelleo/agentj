"""0.31.17 upgrade-gate-stale-background: a leftover Claude background entry (held Stop + lost SubagentStop) must not
hold the upgrade / restart gate forever once Claude Code's own registry has said idle for BUSY_FALLBACK_S; real
background or foreground sub-agents keep it busy."""
import _hermetic  # noqa: F401,I001

import asyncio
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from agentj import auto_update, busy, provenance, shared
from agentj.shared import SharedClaudeAgent
from agentj.shared_state import AgentState
from agentj.state import State

TEST_TMP = os.environ.get('TEST_TMP') or tempfile.gettempdir()


class _NoTimers:
    def now(self):
        return time.time()

    def call_later(self, delay, fn):
        return NS(cancel=lambda: None)


class _Clock:
    """shared.time with a controllable monotonic clock (no real sleeping)."""
    def __init__(self):
        self.t = 10_000.0

    def monotonic(self):
        return self.t

    def __getattr__(self, name):
        return getattr(time, name)


class UpgradeGateStaleBackground(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=TEST_TMP))).resolve()
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home / 'cfg'),
                                                   'XDG_STATE_HOME': str(self.home / 'st'),
                                                   'CLAUDE_CONFIG_DIR': str(self.home / 'claude')}))
        self.st = State(self.home / 'state')
        self.st.root.mkdir(mode=0o700)
        self.clock = _Clock()
        self.enterContext(patch.object(shared, 'time', self.clock))
        self.host = NS(
            st=self.st, agent=None, peers=None, asks={}, _open_question=lambda: False,
            elevate=NS(cards={}, out=None, login=None, contacts=None), capabilities=NS(cards={}),
            scheduler=NS(current_id=None, waiting=[], workdir=lambda: None),
            busy=busy.Board(self.st.root, verify_sources=True), stopping=asyncio.Event(),
            turn_lock=asyncio.Lock(), term_desk=NS(term=None, opening=None))
        a = object.__new__(SharedClaudeAgent)
        a.kind, a.cfg, a.host = 'claude', {'session_mode': 'shared', 'dir': str(self.home)}, self.host
        a.session = {'sessionId': 'u0317-session', 'pid': 4242, 'procStart': '777'}
        a.phone_turn = a.phone_seen = False
        a.cur_send, a.proc, a.sub_pending, a.status = None, None, [], 'idle'
        a.bg_live, a.bg_parent, a.bg_known, a.bg_nested, a.bg_clean = {}, {}, None, {}, None
        a.bg_live_gen = a._generation()
        a.main_seen_at = time.monotonic()
        a.untrusted_state, a.untrusted_foreign, a.untrusted_at, a.peer_low = None, False, 0.0, False
        a.state = AgentState(scheduler=_NoTimers(), on_drop=a._bg_unresolved)
        a.sub_agents, a.tool_agent = {}, {}
        a.pending_source = a.native_source = provenance.normalize(None)
        a.attach_lock = asyncio.Lock()
        a._reconnect_busy = lambda: False
        a._registry_idle = lambda: self.reg == 'idle'
        self.reg = None
        self.host.agent = self.a = a

    def hook(self, **event):
        event = {'session_id': 'u0317-session', **event}
        name = event['hook_event_name']
        self.a._note_agent(name, event)
        self.a._note_background(name, event)
        self.a.state.handle(event)
        self.a.status = 'idle' if self.a.state.status == 'idle' else 'working'

    def registry(self, status):
        """What SharedClaudeAgent.observe records each poll: the registry row's status and since when it said it."""
        self.reg = status
        self.a._reg_status, self.a._reg_since = status, self.clock.t

    def gate(self):
        return auto_update._maintenance_busy(self.host)[0]

    def held_stop_then_watchdog(self):
        self.hook(hook_event_name='UserPromptSubmit', prompt='x')
        self.hook(hook_event_name='SubagentStart', agent_id='fg-lost', agent_type='worker')
        self.hook(hook_event_name='Stop', background_tasks=[])           # fake Stop: held (foreground open)
        self.assertIsNotNone(self.a.state._deferred_stop)
        self.a.state._on_stale()                                          # no SubagentStop ever arrives
        self.a.state._commit_idle()
        self.a.status = 'idle'
        self.assertEqual(self.a._nested_now(), {'fg-lost': 'unresolved'})

    def test_held_stop_without_subagent_stop_and_idle_registry_clears_in_bounded_time(self):
        self.held_stop_then_watchdog()
        self.registry('idle')
        self.assertEqual(self.gate(), 'native_background')
        self.clock.t += shared.BUSY_FALLBACK_S - 1
        self.assertEqual(self.gate(), 'native_background', 'registry idle alone is not enough before the bound')
        self.clock.t += 1
        self.assertIsNone(self.gate(), 'stale entry held the upgrade gate past BUSY_FALLBACK_S of registry idle')
        self.assertTrue(auto_update.maintenance_ready(self.host))
        self.assertEqual(self.a._nested_now(), {'fg-lost': 'unresolved'}, 'the approval inventory is untouched')
        self.registry('busy')                                             # a new turn / background work
        self.assertEqual(self.gate(), 'native_background')

    def test_unseen_agent_without_subagent_stop_clears_in_bounded_time(self):
        self.hook(hook_event_name='UserPromptSubmit', prompt='x')
        self.hook(hook_event_name='Stop', background_tasks=[])
        self.a.state._commit_idle()
        self.a.status = 'idle'
        self.hook(hook_event_name='PreToolUse', agent_id='ghost', tool_name='Read', tool_input={'file_path': '/x'})
        self.a.status = 'idle'
        self.assertEqual(self.a._nested_now(), {'ghost': 'unseen'})
        self.registry('idle')
        self.clock.t += 3600
        self.assertIsNone(self.gate())

    def test_live_background_subagent_keeps_gate_busy(self):
        self.hook(hook_event_name='UserPromptSubmit', prompt='x')
        self.hook(hook_event_name='PostToolUse', tool_name='Agent', tool_input={},
                  tool_response={'agentId': 'bg-1', 'isAsync': True, 'status': 'async_launched'})
        self.hook(hook_event_name='SubagentStart', agent_id='bg-1', agent_type='worker')
        self.hook(hook_event_name='Stop', background_tasks=[{'id': 'bg-1', 'type': 'subagent', 'status': 'running'}])
        self.a.state._commit_idle()
        self.a.status = 'idle'
        self.assertEqual(self.a.bg_live, {'bg-1': 'subagent'})
        self.registry('busy')                                             # Claude Code: background sub-agent → busy
        self.clock.t += 3600
        self.assertEqual(self.gate(), 'native_background')
        self.hook(hook_event_name='SubagentStop', agent_id='bg-1')
        self.registry('idle')
        self.assertIsNone(self.gate())

    def test_background_shell_registry_shell_keeps_gate_busy(self):
        self.hook(hook_event_name='UserPromptSubmit', prompt='x')
        self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_input={'command': 'sleep 9'},
                  tool_response={'backgroundTaskId': 'sh-1'})
        self.hook(hook_event_name='Stop', background_tasks=[{'id': 'sh-1', 'type': 'shell', 'status': 'running'}])
        self.a.state._commit_idle()
        self.a.status = 'idle'
        self.registry('shell')
        self.clock.t += 3600
        self.assertEqual(self.gate(), 'native_background')

    def test_foreground_subagent_running_keeps_gate_busy(self):
        self.hook(hook_event_name='UserPromptSubmit', prompt='x')
        self.hook(hook_event_name='SubagentStart', agent_id='fg-1', agent_type='worker')
        self.a._nested_now()['seen-late'] = 'unseen'
        self.registry('busy')
        self.clock.t += 3600
        self.assertEqual(self.gate(), 'turn')
        self.hook(hook_event_name='Stop', background_tasks=[])            # held: fg-1 still open
        self.assertEqual(self.gate(), 'turn')
        self.a.status = 'idle'                                            # even if the label lagged, inventory holds
        self.assertEqual(self.gate(), 'native_background')


if __name__ == '__main__':
    unittest.main()
