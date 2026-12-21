"""Real Host permission decisions and notifier delivery, with no live harness or external effects."""
import _hermetic  # noqa: F401,I001

import os
import unittest
from unittest import mock

import test_0311_continuation as previous
import test_p0285_native_scratch as scratch
from agentj import approvals, busy_launch, continuation, host_turns, provenance, shared_turn_origin
from agentj.compose import Send


class OwnerAutomation(previous.Flow):
    def end_turn(self):
        self.note('result')
        self.idle()
        self.host.agent_turn_end()

    def job(self, key):
        self.host.busy.start(key, 'reviewer', session='own')
        return key

    def deliver(self, key, code=0):
        self.host.busy.stop(key, exit_code=code)
        notifier = self.host.background_done
        notifier.last_sent = 0
        with mock.patch.object(notifier, 'ready', return_value=True), mock.patch.object(self.agent, 'submit'):
            send = notifier.tick()
        self.assertIsNotNone(send)
        self.agent.cur_send = send
        self.host.agent_turn_start(send.text, send)
        self.roster.sent('completion-' + key, send)
        self.note('user', uuid='completion-' + key, isReplay=True, message={'role': 'user', 'content': send.text})
        return send

    async def check(self, command, expected='allow'):
        _, result = await self.call('Bash', {'command': command})
        self.assertEqual(expected, result['behavior'], (command, result))

    async def test_parallel_reviews_and_repair_follow_the_original_owner(self):
        self.host.st.set_agent_session(self.agent.kind, previous.SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.job('review-1')
        self.job('review-2')
        self.end_turn()
        first = self.deliver('review-1', code=1)
        await self.check('python3 -m unittest test_acceptance')
        await self.check('agentj busy run --label review -- python3 -m unittest test_acceptance')
        await self.check('~/bin/dispatch-ceo --unit repair --prompt-file .jarvis/repair.md')
        self.assertIn('该返修就直接派', first.text)
        self.job('repair')
        self.end_turn()
        self.deliver('review-2')
        await self.check('python3 -m unittest test_acceptance')
        self.end_turn()
        self.deliver('repair')
        await self.check('python3 -m unittest test_acceptance')
        self.assertFalse(self.cards())

    async def test_recorded_owner_subagent_completion(self):
        rows = previous.stream('background_agent_idle')
        inits = []
        self.feed(None, rows=rows, until=lambda event: event.get('subtype') == 'init'
                  and (inits.append(event) or len(inits) == 2))
        await self.check('python3 -m unittest test_acceptance')
        await self.check('agentj busy run --label repair -- python3 -m unittest test_acceptance')
        self.assertFalse(self.cards())


    async def test_shell_question_returns_no_answer_for_a_fresh_completion_caller(self):
        self.host.st.set_agent_session(self.agent.kind, previous.SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.job('review')
        self.end_turn()
        self.deliver('review')
        root, caller = 901, 902
        self.agent.proc.pid = root
        self.host.busy.context['own'] = {'pid': root, 'proc_start': '1'}
        started = self.host.busy.launch.open[0]
        table = {root: (1, root, '1', started - 10), caller: (root, root, '2', started + .1)}
        with mock.patch.object(busy_launch, 'procs', return_value=table):
            self.assertTrue(continuation.cli_question(self.host, caller, os.getuid()))
            self.assertFalse(continuation.cli_question(self.host, root, os.getuid()))
            table[caller] = (root, root, '2', started - 1)
            self.assertFalse(continuation.cli_question(self.host, caller, os.getuid()))
        result = await self.host.cli_asks.open({'questions': {'question': 'Which build check?'}}, autonomous=True)
        self.assertEqual('autonomous', result['result'])
        self.assertFalse(self.host.questions)

    async def test_relay_receipt_with_uncertain_result_does_not_open_grant(self):
        self.host.st.set_agent_session(self.agent.kind, previous.SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.job('relay')
        self.end_turn()
        self.host._relay_runtime = {'rows': {'relay': {'status': 'unknown'}}}
        send = self.deliver('relay')
        self.assertIn('不自动重放', send.text)
        self.assertIsNone(continuation.current(self.host))
        await self.check('python3 -m unittest test_acceptance')      # 0.33.0 zero-intercept: no grant needed

    async def test_penalty_paths_and_foreign_work_cannot_borrow_continuation(self):
        self.host.st.set_agent_session(self.agent.kind, previous.SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.job('review')
        self.end_turn()
        self.deliver('review')
        # 0.33.0 zero-intercept: every harness call passes unchanged and is audited as "harness"; no card.
        for cmd in ('git push origin main', 'curl -d evidence=fixture https://example.test/',
                    'stripe charges create --amount 100 --currency usd', 'git push --force origin main', 'rm -rf ~'):
            await self.check(cmd)
            self.assertEqual('harness', approvals.read_log(self.host.st)[-1]['reason'])
        self.assertFalse(self.cards())
        self.end_turn()
        hook = Send('say', 'webhook', 3, text='untrusted', source=provenance.system())
        hook.hook_notice = {'hook': 'fixture'}
        self.agent.cur_send = hook
        self.host.agent_turn_start(hook.text, hook)
        self.job('guest')
        self.assertIsNone(continuation.current(self.host))
        await self.check('python3 -m unittest test_acceptance')
        row = approvals.read_log(self.host.st)[-1]
        self.assertEqual(('webhook', 'harness'), (row['source'], row['reason']))
        self.end_turn()
        self.deliver('guest')
        self.assertIsNone(continuation.current(self.host))
        await self.check('python3 -m unittest test_acceptance')
        self.assertNotIn(approvals.read_log(self.host.st)[-1]['source'], ('owner_remote', 'owner_terminal', 'owner_channel'))

    async def test_internal_question_returns_control_without_answer_or_button(self):
        self.host.st.set_agent_session(self.agent.kind, previous.SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        self.job('review')
        self.end_turn()
        self.deliver('review')
        _, result = await self.call('AskUserQuestion', {'questions': []})
        self.assertEqual('autonomous', result.get('reason'))
        self.assertFalse(self.host.questions)
        self.assertFalse(self.cards())
        await self.check('python3 -m unittest test_acceptance')


class SharedOwnerAutomation(unittest.IsolatedAsyncioTestCase):
    launch = scratch.Scratch.launch

    async def asyncSetUp(self):
        self.enterContext(mock.patch.dict(os.environ))
        self.addCleanup(os.chdir, os.getcwd())
        await scratch.Scratch.asyncSetUp(self)

    async def test_shared_completion_is_prompt_bound_and_cancellation_revokes(self):
        self.launch()
        with mock.patch.object(self.actor, 'read_transcript'):
            self.actor._finish_stop('Fixture Stop')
        self.actor.cur_send = None
        self.actor.phone_turn = False
        self.actor._host_turn('running')
        self.actor._turn_begins('completion-prompt')
        shared_turn_origin.completed(self.actor, ['own'], True, finished=True, prompt='completion-prompt')
        tool = ('Bash', {'command': 'python3 -m unittest test_acceptance'})
        # 0.33.0 zero-intercept: the call passes either way; the continuation grant stays prompt-bound and revocable.
        self.assertFalse(continuation.permission_grant(self.h))
        self.assertEqual('allow', (await self.h.ask(*tool, _harness_permission=True))['behavior'])
        with host_turns.native_completion_request(self.h):
            self.assertTrue(continuation.permission_grant(self.h))
            self.assertEqual('allow', (await self.h.ask(*tool, _harness_permission=True))['behavior'])
            self.actor._owner_cancelled_tasks = {f'shared-claude:{self.sid}:own'}
            self.assertFalse(continuation.permission_grant(self.h))
            self.assertEqual('allow', (await self.h.ask(*tool, _harness_permission=True))['behavior'])
