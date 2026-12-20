"""L0 owner autonomy. Replay native Claude frames against Host, never execute a command."""
import _hermetic  # noqa: F401
import argparse
import asyncio
import os
import shlex
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import approvals, busy, busy_launch, busy_native, busy_registration, names
from agentj import claude_children, compose, continuation, provenance, trust_taint
from agentj.browser_login import RequestPhone
from _p541_device import Phone
from autonomy_cards_1219 import OwnerCards  # noqa: F401  unittest loads these journeys too

import test_provenance_core_1219 as core
import test_p551_confirm_levels as levels


DISPATCH = '~/bin/dispatch-ceo --unit repair --prompt-file .jarvis/repair.md'
DETACH = 'agentj busy run --detach --who reviewer --label repair --report {} -- codex exec "Review the draft"'
PIPE = "cat {} | head -n 20 | tail -n 10 | grep review | sed -n '1,3p'"


class Native(unittest.IsolatedAsyncioTestCase):
    # Reuse the native event encoder and real Host.ask path, without inheriting other test cases.
    for name in ('note', 'tool', 'owner_turn', 'ask', 'start_background_agent', 'finish',
                 'echo', 'system_turn', 'check', 'start', 'allowed'):
        locals()[name] = getattr(core.Reads, name)

    def setUp(self):
        fixture = levels.Base()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.harness()
        self.host, self.remote, self.cards = fixture.host, fixture.s, fixture.cards
        self.phone = fixture.phone
        self.remote.p33 = True
        self.agent = self.host.agent
        self.agent.host, self.agent.halting = self.host, False
        self.agent.proc = SimpleNamespace(returncode=None)
        self.agent.submit = lambda send: setattr(self.agent, 'cur_send', send)
        self.remote.sign_pub = self.host.st.sign_key(self.remote.device)
        self.remote.login_phone = RequestPhone.from_session(self.host, self.remote)
        self.roster = self.agent.claude_children = claude_children.Roster(self.agent, self.agent.proc)
        self.note('system', subtype='init')
        self.report = Path.cwd().parent / 'report.md'
        self.report.write_text('review failed')
        self.read = {'file_path': str(self.report)}

    async def begin(self):
        await self.owner_turn('Review the draft, then send for repair', 'owner')
        self.start_background_agent()
        self.finish()
        self.assertTrue(trust_taint.tainted(self.agent))

    async def recall(self, call):
        self.note('result')
        await self.owner_turn('Continue the review', 'owner-' + call)
        self.tool(call, 'SendMessage', {'to': 'bg-child', 'message': 'Review again'})
        self.start(call, 'bg-child', 'run-' + call)


class Autonomy(Native):
    async def test_owner_and_fresh_child_keep_working_after_completion(self):
        await self.begin()
        for who, context in [('root', {}), ('child', dict(parent='fresh', agent_id='helper'))]:
            if context:
                self.start_background_agent('fresh', 'helper', 'next')
            for tool, inp in [('Read', self.read),
                              ('Write', {'file_path': str(Path.cwd() / (who + '.md')), 'content': 'review'}),
                              ('Bash', {'command': DISPATCH})]:
                await self.check(who + tool, tool, inp, 'owner_remote', 'allow', **context)
        self.assertFalse(self.cards())
        self.echo('bg-run')
        await self.check('replayed', 'Bash', {'command': DISPATCH}, 'unknown', 'allow')
        self.assertEqual(approvals.read_log(self.host.st)[-1]['reason'], 'off_list')

    def caller(self):
        # Fresh process in the current launch window. No fabricated Grant or source.
        root, peer = 900001, os.getpid()
        self.agent.proc.pid = root
        self.host.busy.context['own'] = dict(pid=root, proc_start='1')
        started = self.host.busy.launch.open[0]
        return peer, {root: (1, root, '1', started - 10), peer: (root, root, '2', started + .1)}

    async def completion(self, native=True):
        self.host.st.set_agent_session(self.agent.kind, 'native')
        if native:
            owner = await self.owner_turn('Review, verify and repair', 'start-review')
        else:
            await self.host._app(self.remote, {'t': 'msg', 'text': 'Review, verify and repair'})
            owner = self.agent.cur_send
        self.host.agent_turn_start(owner.text, owner)
        self.host.busy.start('review', 'reviewer', session='own')
        if native:
            self.note('result')
        self.agent.cur_send = None
        self.agent.native_source = provenance.normalize(None)
        self.host.agent_turn_end()
        self.host.busy.stop('review', exit_code=1)
        notifier = self.host.background_done
        with patch.object(notifier, 'ready', return_value=True):
            send = notifier.tick()
        self.assertIsNotNone(send)
        self.host.agent_turn_start(send.text, send)
        if native:
            self.roster.sent('done', send)
            self.note('system', subtype='init', user_message_uuids=['done'])
            self.note('user', uuid='done', isReplay=True, message={'role': 'user', 'content': send.text})
        self.assertIsNotNone(continuation.current(self.host))
        return send

    async def test_verified_completion_reads_report_then_dispatches_without_reply(self):
        send = await self.completion()
        path = Path.cwd() / 'report.md'
        path.write_text('review failed')
        for n, cmd in enumerate([PIPE.format(path), DISPATCH]):
            ident = f'follow-{n}'
            self.tool(ident, 'Bash', {'command': cmd})
            _, result = await self.ask(ident, 'Bash', {'command': cmd})
            self.assertEqual('allow', result['behavior'], (cmd, result))
            self.assertIs(self.agent.cur_send, send)
        pid, table = self.caller()
        contract = busy_registration._contract(SimpleNamespace(kind='ceo'), shlex.split(DISPATCH), str(Path.cwd()))
        result = self.host.dispatch_registrations.register(
            dict(contract=contract, inspection=False, repair=False, unit='vr-repair.service'), pid, table)
        self.assertTrue(result.get('ok') and bool(result.get('ticket')), result.get('error'))
        self.assertFalse(self.cards())

    async def test_completion_busy_run_detach_reaches_host_queue(self):
        # Claude uses Agent / dispatch. The registered native --detach adapter requires
        # matching Codex or OpenCode, so drive its CLI and Host in a separate session.
        self.agent.kind = 'codex'
        self.agent.cfg = dict(kind='codex', dir=str(Path.cwd()))
        self.agent.thread = {'sandbox': {'type': 'readOnly'}}
        self.agent.claude_children = None
        await self.completion(native=False)
        path = Path.cwd() / 'report.md'
        path.write_text('review failed')
        result = await self.host.ask('Bash', {'command': PIPE.format(path)}, _harness_permission=True)
        self.assertEqual('allow', result['behavior'])
        pid, table = self.caller()
        parser = argparse.ArgumentParser()
        busy.add_parser(parser.add_subparsers())
        args = parser.parse_args(shlex.split(DETACH.format(path.with_name('repair.md')))[1:])
        loop = asyncio.get_running_loop()
        replies = []

        def ipc(state, request, **kwargs):
            self.assertEqual('busy_native', request['cmd'])
            future = asyncio.run_coroutine_threadsafe(busy_native.start(self.host, request, pid, os.getuid()), loop)
            replies.append(future.result(5))
            return replies[-1]

        with patch.object(busy, '_root', return_value=self.host.st.root), patch.object(names, 'ctl_call', ipc), \
                patch.object(busy_launch, 'procs', return_value=table), patch.object(busy_native, 'run') as run:
            self.assertEqual(0, await asyncio.to_thread(busy.cmd_busy, args))
            receipt, = replies
            self.assertEqual(('queued', 'read-only'), (receipt['state'], receipt['sandbox']))
            self.assertEqual(self.host.busy.launch.current_chain(),
                             self.host.busy.launch.jobs[receipt['key']]['chain'])
            await self.host._busy_native[receipt['key']]['task']
            run.assert_awaited_once()
        self.assertFalse(self.cards())

    async def test_report_only_reads_and_no_ambient_dispatch(self):
        self.system_turn()
        await self.check('report', 'Read', self.read, 'host_system', 'allow')
        for n, cmd in enumerate([f'cat {self.report} | head -n 10', f'tail -n 5 {self.report}']):
            await self.check(f'read{n}', 'Bash', {'command': cmd}, 'host_system', 'allow')
        for n, cmd in enumerate([DISPATCH, DETACH.format(self.report), f'cat {self.report} > copy',
                                 f'cat {self.report} | head && touch copy', 'cat $(pwd)/report.md',
                                 f"cat {self.report} | sed -n '1w copy'", f'cat {self.report} | grep review > copy']):
            await self.check(f'blocked{n}', 'Bash', {'command': cmd}, 'host_system', 'deny')
        self.assertFalse(self.cards())

    async def test_first_sendmessage_requires_a_fresh_run(self):
        await self.begin()
        await self.recall('resume')
        self.tool('fresh', 'Read', self.read, parent='resume', agent_id='bg-child')
        await self.allowed('fresh')
        self.tool('stale', 'Read', self.read, parent='bg-call', agent_id='bg-child')
        _, result = await self.ask('stale', 'Read', self.read)
        self.assertEqual(result['behavior'], 'deny')
        self.assertFalse(self.cards())

    async def test_untrusted_turn_cannot_dispatch_or_write(self):
        for i, source in enumerate((provenance.normalize(None), provenance.HostFriend(kind='friend_task'))):
            send = compose.Send('other', 'test', i + 1, text='Repair', source=source)
            self.agent.cur_send = send
            nonce = 'other-' + str(i)
            self.roster.sent(nonce, send)
            self.note('system', subtype='init', user_message_uuids=[nonce])
            self.note('user', uuid=nonce, isReplay=True)
            for n, cmd in enumerate([DISPATCH, DETACH.format(self.report), 'printf x > draft.md']):
                ident = f'other-{i}-{n}'
                self.tool(ident, 'Bash', {'command': cmd})
                typed, result = await self.ask(ident, 'Bash', {'command': cmd})
                self.assertEqual(result['behavior'], 'allow', (i,n,typed['type'],result.get('reason')))
                row = approvals.read_log(self.host.st)[-1]
                self.assertEqual((row['source'], row['reason']), (typed['type'], 'off_list'))
                self.assertNotIn(typed['trust'], ('owner', 'host'))
            self.note('result')
        self.assertFalse(self.cards())

    async def test_full_access_ordinary_actions_no_card_but_trust_root_requires_uv(self):
        await self.owner_turn('Prepare draft', 'owner')
        await self.check('read', 'Read', self.read, 'owner_remote', 'allow')
        await self.check('write', 'Write', {'file_path': 'draft.md', 'content': 'draft'}, 'owner_remote', 'allow')
        await self.check('verify', 'Bash', {'command': 'python3 -m unittest test_review'}, 'owner_remote', 'allow')
        self.assertFalse(self.cards())
        # vr-full-allow-zero-card-1220c (2026-12-20): Full access shows no card here either. Trust-root changes made
        # through Agent J's own commands run card-free (test_p550_harness_four); a raw write into Agent J's private state
        # directory stays a hard refusal (no card, not executed) so the audit log cannot be rewritten. Name kept for the
        # test id.
        inp = {'file_path': str(self.host.st.root / 'devices.json'), 'content': '{}'}
        result = await self.check('protected', 'Write', inp, 'owner_remote', 'deny')
        self.assertEqual(result.get('reason'), 'off_list_private_state')
        self.assertFalse(self.cards())
        log = self.host.st.approvals_path
        result = await self.check('audit', 'Bash', {'command': 'rm -f ' + shlex.quote(str(log))}, 'owner_remote', 'deny')
        self.assertEqual(result.get('reason'), 'off_list_private_state')
        self.assertFalse(self.cards())


# vr-provenance-owner-turn-1219c. unittest treats errors in asyncSetUp as hard failures.
# vr-full-allow-zero-card-1220b integrated 1219c. Every journey must pass.
class PendingOwnerTurn(Native):
    async def asyncSetUp(self):
        readers = {
            'test_registered_report_pipeline': PIPE,
            'test_registered_report_grep': 'cat {} | grep review',
            'test_registered_report_sed': "tail -n 10 {} | sed -n '1,3p'",
        }
        if self._testMethodName in readers:
            self.system_turn()
            cmd = readers[self._testMethodName].format(self.report)
            ident, tool, inp = 'pipeline', 'Bash', {'command': cmd}
            self.tool(ident, tool, inp)
            old = 'off_list_write_host_read'
        else:
            await self.begin()
            await self.recall('resume')
            ident, tool, inp = 'resumed', 'Read', self.read
            if self._testMethodName == 'test_second_sendmessage':
                self.finish('run-resume', call='resume')
                await self.recall('again')
                self.tool(ident, tool, inp, parent='again', agent_id='bg-child')
                old = 'off_list_write_unknown'
            else:
                self.note('assistant', uuid='msg-resumed', parent_tool_use_id='bg-call', agent_id='bg-child',
                          run_id='run-resume', message={'content': [
                              dict(type='tool_use', id=ident, name=tool, input=inp)]})
                old = 'state_authority_changed'
        typed, result = await self.ask(ident, tool, inp)
        self.assertFalse(self.cards())
        self.actual = result['behavior']
        if self.actual != 'allow':
            self.assertEqual(('deny', old), (self.actual, result['reason']))
        else:
            self.assertEqual('host_read', typed['trust'])

    def test_registered_report_pipeline(self):
        self.assertEqual('allow', self.actual)

    def test_registered_report_grep(self):
        self.assertEqual('allow', self.actual)

    def test_registered_report_sed(self):
        self.assertEqual('allow', self.actual)

    def test_second_sendmessage(self):
        self.assertEqual('allow', self.actual)

    def test_original_parent_with_exact_new_run(self):
        self.assertEqual('allow', self.actual)
