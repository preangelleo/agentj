"""0.31.2 (董事长 12-06 13:57 「最近总是看到这种后台程序结束了让我回复继续，这是干啥，非常迷惑」).

The 13:57 card was not a background completion and not a refusal: `continuation.accepted()` posted 「后台任务已结束。请回复
「继续」确认下一步。」 the moment the owner's next message arrived, because that message voided the grant the previous owner
turn had opened (DECISION-1204 ruling 8). Now:
1. the owner's own new words keep the grants the owner opened and post nothing; a background follow-up of owner-launched
   work runs its ordinary reads / dispatches / reports;
2. nothing posted (no generic 「请回复继续」 anywhere).
0.33.0 zero-intercept tunnel: a follow-up harness call is never held or refused by content, so the held-step bubble
(continuation.held) and its tests are gone."""
import _hermetic  # noqa: F401
import time
import unittest
from unittest import mock

from agentj import compose, continuation, provenance
from agentj.agent import Agent
from agentj.shared import SharedClaudeAgent
import test_0311_continuation as _c

STEP, SESSION = _c.STEP, _c.SESSION
DISPATCH = ('Bash', {'command': 'codex exec -C /tmp/fixture-project -o /tmp/fixture-project/REPORT.md "fix the usage card"'})
GENERIC = '回复「继续」'


class ContinueCard(_c.Flow):
    remember_chain = _c.HostCompletionWithOwnerChain.remember_chain
    completion = _c.HostCompletionWithOwnerChain.completion

    def bubbles(self):
        return [t for t in self.host.hist.turns.values() if t['src'].get('k') == 'agent' and not t['src'].get('text')]

    def shared(self):
        self.host.agent = self.agent = SharedClaudeAgent(self.host, {'dir': str(self.workdir())})
        self.agent.session = {'sessionId': SESSION, 'pid': 42}

    async def owner_says(self, words):
        """The owner's next message: intake, then its own turn (the 13:57 order)."""
        await self.host._app(self.remote, {'t': 'msg', 'text': words})
        send = self.agent.cur_send if self.agent.cur_send is not None else self.owner
        if isinstance(self.agent, SharedClaudeAgent):
            send = self.agent.q.get_nowait()
        self.agent.cur_send = send
        self.host.agent_turn_start(send.text, send)
        self.idle()
        self.host.agent_turn_end()
        return send

    async def test_owner_message_between_launch_and_completion_keeps_the_grant_and_posts_nothing(self):
        for shared in (False, True):
            with self.subTest(shared=shared):
                if shared:
                    self.shared()
                cid = self.remember_chain()
                newer = await self.owner_says('微信状态 悠闲自得')
                self.assertFalse([b for b in self.bubbles() if b['src'].get('quote') == {'id': newer.turn}],
                                 'the owner\'s own message posted a continue card')
                self.completion(cid=cid)
                self.assertIsNotNone(continuation.current(self.host))
                for tool, inp in (('Bash', {'command': 'ls -1'}), STEP, DISPATCH,
                                  ('Write', {'file_path': str(self.workdir() / 'REPORT.md'), 'content': 'done'})):
                    _, result = await self.call(tool, inp)
                    self.assertEqual('allow', result['behavior'], (tool, inp))
                self.assertFalse(self.cards())
                self.assertFalse(self.bubbles())


class NoGenericReminder(unittest.TestCase):
    def test_no_generic_continue_wording_left_in_the_host(self):
        from pathlib import Path
        root = Path(continuation.__file__).parent
        hits = [p.name for p in root.glob('*.py') if '请回复「继续」确认下一步' in p.read_text(encoding='utf-8')]
        self.assertEqual([], hits)
        self.assertFalse(hasattr(continuation, 'remind'))


if __name__ == '__main__':
    unittest.main()
