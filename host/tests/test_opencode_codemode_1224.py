"""OpenCode Code Mode (`full_codemode`): one `execute` script carries the shell / read / write calls.

fixtures/opencode_codemode_2_6_7.jsonl was recorded on 2026-12-23 from `opencode serve` (@opencode/cli 2.6.7,
experimental.full_codemode = true) with a local stand-in model: `event` rows come from /api/event, `hook` rows are the
arguments of the native execute.before / execute.after plugin hooks. Ids and folders are renamed, nothing else."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from agentj import agent_opencode2 as oc2, busy, harness, main_opencode_hook, main_thread, shared_hook, shared_risk

ROWS = [json.loads(x) for x in
        (Path(__file__).parent / 'fixtures/opencode_codemode_2_6_7.jsonl').read_text(encoding='utf-8').splitlines()]
EVENTS = [r for r in ROWS if r['source'] == 'event']
HOOKS = [r for r in ROWS if r['source'] == 'hook']
MAIN = [e for e in EVENTS if e['data'].get('sessionID') == 'ses_main']
SHOW = 'agentj file show two.txt --json'
OUTER = next(e['data']['id'] for e in MAIN if e['data'].get('name') == 'execute')
MESSAGE = next(e['data']['assistantMessageID'] for e in MAIN if e['data'].get('name') == 'execute')
INNER = next(h['id'] for h in HOOKS if h['input'].get('command') == SHOW)

DRIVER = r"""
import plugin from './.opencode/plugins/agentj-dispatch/index.js';
import {readFileSync} from 'node:fs';
const handlers={}, on=async(key,callback)=>{handlers[key]=callback};
await plugin.setup({location:{directory:process.cwd()},session:{hook:on},tool:{hook:on}});
for(const row of JSON.parse(readFileSync('rows.json'))){
  const {source,hook,...event}=row;
  await handlers['execute.'+hook]?.(event);
}
"""


class Adapter(oc2.OpenCodeV2Agent):
    def __init__(self, root, broker):                 # the fields the tool path reads; no server, no native process
        self.cfg = {'dir': str(root), 'shared_session_id': 'ses_main'}
        self.research, self.sid, self.kind = False, 'ses_main', 'opencode'
        self.turn_done, self.turn_t0 = asyncio.Event(), 0
        self.cur_send, self.client = object(), None
        self.proc = NS(pid=os.getpid(), returncode=None)
        self.host = NS(agent=self, peers=NS(xfer=NS(broker=broker)), st=mock.Mock(), stopped=lambda: False,
                       emit=lambda *a, **k: None, preferences={}, busy=None, lang='zh')

    def _bg(self, coro):
        coro.close()


def broker():
    b = mock.Mock()
    b.register.return_value = {}
    b.execute = mock.AsyncMock()
    return b


class Script(unittest.IsolatedAsyncioTestCase):
    """The shipped plugin replays the recorded hook calls against the real channel and the real guard."""
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.broker = broker()
        self.agent = Adapter(self.root, self.broker)

    async def replay(self, rows, guard=shared_risk.RiskGuard, script=True):
        if script:
            for e in MAIN:
                self.agent._owner_tool_event(e, e['data'])
        channel = shared_hook.Channel(guard(self.agent), self.root / 'c.sock')
        seen, hook_event = [], channel.adapter.hook_event

        async def spy(event):
            seen.append(dict(event))
            return await hook_event(event)
        channel.adapter.hook_event = spy
        await channel.start()
        try:
            main_opencode_hook.install(self.root, channel.path)
            (self.root / 'package.json').write_text('{"type":"module"}')
            (self.root / 'run.mjs').write_text(DRIVER)
            (self.root / 'rows.json').write_text(json.dumps(rows))
            p = await asyncio.create_subprocess_exec('node', 'run.mjs', cwd=self.root, stdout=asyncio.subprocess.DEVNULL,
                                                     stderr=asyncio.subprocess.PIPE)
            _, err = await asyncio.wait_for(p.communicate(), 30)
            self.assertEqual(p.returncode, 0, err.decode())
        finally:
            await channel.stop()
        return seen

    async def test_the_wrapper_is_not_a_second_tool_call(self):
        seen = await self.replay(HOOKS)
        used = [e['tool_input'].get('command') for e in seen if e['hook_event_name'] == 'PreToolUse']
        self.assertEqual(used, ['echo one', 'echo two', SHOW, 'echo end'])
        # The same four commands as direct shell calls cost one work call (the file command); the script costs the same.
        self.assertEqual(main_thread.of(self.agent).calls, 1)

    async def test_a_read_only_script_costs_nothing(self):
        script = {**HOOKS[0], 'input': {'code': 'return await tools.read({path:"note.txt"})'}}
        read = {**HOOKS[1], 'tool': 'read', 'input': {'path': 'note.txt'}}
        await self.replay([script, read])
        self.assertEqual(main_thread.of(self.agent).calls, 0)

    async def test_direct_tools_are_forwarded_as_before(self):
        rows = [{'hook': 'before', 'tool': 'shell', 'sessionID': 'ses_main', 'messageID': 'm', 'id': 'c',
                 'input': {'command': SHOW}},
                {'hook': 'after', 'tool': 'shell', 'sessionID': 'ses_main', 'messageID': 'm', 'id': 'c',
                 'input': {'command': SHOW}, 'status': 'completed', 'result': {}}]
        seen = await self.replay(rows, script=False)
        self.assertEqual([e['hook_event_name'] for e in seen], ['SharedGuardReady', 'PreToolUse'])
        self.assertEqual(seen[1]['tool_name'], 'Bash')
        self.assertNotIn('code_call', seen[1])
        self.broker.register.assert_not_called()          # a direct call is registered from its own native events

    async def test_an_agentj_command_in_a_script_is_registered_and_completed(self):
        for guard in (shared_risk.RiskGuard, shared_risk.NativePathGuard):       # shared / independent sessions
            with self.subTest(guard=guard.__name__):
                self.broker.reset_mock()
                await self.replay(HOOKS, guard)
                self.broker.register.assert_called_once()
                args, kw = self.broker.register.call_args
                key = json.dumps(['ses_main', MESSAGE, INNER], separators=(',', ':'))
                self.assertEqual((args[0], args[1], args[2]['command']), (key, 'Bash', SHOW))
                self.assertEqual((kw['native'], kw['native_shell']), (('ses_main', MESSAGE), (SHOW, str(self.root))))
                self.broker.complete.assert_called_once()           # the recorded command exited 1
                self.assertEqual(self.broker.complete.call_args.args[:2], (key, False))

    async def test_success_needs_the_inner_exit_code_and_carries_its_output(self):
        for code, ok in ((0, True), (None, False), (True, False), (127, False)):
            with self.subTest(code=code):
                self.broker.reset_mock()
                rows = json.loads(json.dumps(HOOKS))
                for r in rows:
                    if r['hook'] == 'after' and r['id'] == INNER:
                        r['result'] = {**r['result'], 'metadata': {'exit': code}, 'content': [{'type': 'text', 'text': 'ticket'}]}
                await self.replay(rows)
                self.assertEqual(self.broker.complete.call_args.args[1:], (ok, ['ticket']))

    async def test_refused_without_a_live_script_of_this_session_and_turn(self):
        rows = [h for h in HOOKS if h['id'] == INNER]
        with mock.patch.object(oc2, 'SCRIPT_WAIT', 0.1, create=True):
            await self.replay(rows, script=False)                                   # no `execute` seen on the event stream
            await self.replay([{**r, 'sessionID': 'ses_child'} for r in rows])       # a sub-agent's script
            for e in MAIN:
                self.agent._owner_tool_event(e, e['data'])
            self.agent.turn_done = asyncio.Event()                                   # a script left over from an older turn
            await self.replay(rows, script=False)
            self.agent.proc = NS(pid=1 << 30, returncode=None)                       # not the server Agent J started
            await self.replay(rows)
        self.broker.register.assert_not_called()

    async def test_permission_names_the_script_and_is_bound_by_its_exact_command(self):
        rows = [h for h in HOOKS if h['id'] == INNER and h['hook'] == 'before']
        await self.replay(rows)
        ask = {'action': 'shell', 'sessionID': 'ses_main', 'resources': [SHOW],
               'source': {'type': 'tool', 'messageID': MESSAGE, 'id': OUTER}}

        def found(**change):
            return self.agent._owner_permission_shell(oc2.to_v1_request({**ask, **change}), 'ses_main')
        self.assertEqual(found()[4], (SHOW, str(self.root)))
        self.assertIsNone(found(resources=['touch other']))
        self.assertIsNone(found(source={'type': 'tool', 'messageID': MESSAGE, 'id': 'call_other'}))
        self.assertIsNone(self.agent._owner_permission_shell(oc2.to_v1_request(ask), 'ses_child'))
        await self.replay([{**rows[0], 'id': 'call_twin'}])      # the same command twice in one script: no guess
        self.assertIsNone(found())


class SubAgentProgress(unittest.TestCase):
    def test_the_board_shows_the_call_inside_the_script(self):
        board, seen = busy.Board(None), []
        for e in EVENTS:
            if e['data'].get('sessionID') == 'ses_child':
                board.opencode2_event(e, 'ses_main', 'opencode')
                seen.append((board.last.get('opencode:s:ses_child') or {}).get('text'))
        self.assertIn('execute', seen)
        self.assertEqual(seen[-1], 'shell · demo RUN')

    def test_the_running_call_wins_and_odd_shapes_are_ignored(self):
        board = busy.Board(None)
        board.opencode2_event(next(e for e in EVENTS if e['type'] == 'session.created'), 'ses_main', 'opencode')

        def progress(meta):
            board.opencode2_event({'type': 'session.tool.progress', 'data': {'sessionID': 'ses_child', 'metadata': meta}},
                                  'ses_main', 'opencode')
            return (board.last.get('opencode:s:ses_child') or {}).get('text')
        for odd in (None, [], {'toolCalls': None}, {'toolCalls': []}, {'toolCalls': [None, 'x']}):
            self.assertIsNone(progress(odd))
        self.assertEqual(progress({'toolCalls': [{'tool': 'read', 'status': 'running', 'input': {'path': 'a.txt'}},
                                                 {'tool': 'glob', 'status': 'completed', 'input': {'pattern': '*'}}]}),
                         'read · a.txt')


class Version(unittest.TestCase):
    def test_v2_preview_channels_speak_v2(self):
        # `opencode --version`, measured: v2 images print the name, 1.x prints the bare number.
        for shown in ('opencode v2.6.7', 'opencode v2.0.23', 'opencode v0.0.0-dev-1606', 'opencode v0.0.0-beta-19507'):
            self.assertTrue(harness.opencode_v2(shown), shown)
        for shown in ('1.19.6', '0.0.0-dev-202612010000', 'opencode v1.19.6', '', None):
            self.assertFalse(harness.opencode_v2(shown), shown)


if __name__ == '__main__':
    unittest.main()
