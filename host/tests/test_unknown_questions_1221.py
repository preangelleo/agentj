"""Unknown requests need a one-time question, never a reusable Routine."""
import _hermetic  # noqa: F401
import unittest

import test_remove_interceptor_1220 as replay
import test_routine_registry_1221 as registry
from agentj import compose, main_identity, provenance, routine


class UnknownQuestions(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = replay.Journeys.asyncSetUp
    select = replay.Journeys.select
    answer = registry.Routines.answer

    def test_prompt(self):
        for lang, hint in (('zh', '来源不明'), ('en', 'unknown source')):
            core = (main_identity.DATA / f'core.{lang}.md').read_text()
            line = next((s for s in core.splitlines() if hint in s and 'agentj ask' in s), '')
            self.assertIn(' -o ', line)
            self.assertIn('--no-other', line)
            for harness in main_identity.MECHANISMS:
                with self.subTest(lang=lang, harness=harness):
                    self.assertIn(line, main_identity.prompt({'language': lang}, harness))
        for hint in (provenance.header(None), provenance.hook_context(None)):
            self.assertIn('agentj ask', hint)
            self.assertNotIn('--routine', hint)

    async def test_unknown_ordinary_buttons(self):
        cli = self.host.cli_asks
        request = dict(questions=[dict(question='Delete notes.md?', options=['Run once', 'Cancel'], other=False)], wait=0)
        for level in replay.LEVELS:
            with self.subTest(level=level), provenance.request_source(None):
                await self.select(level)
                send = self.agent.cur_send = compose.Send('guest', 'incoming', self.host.cur_turn + 1,
                                                          source=provenance.normalize(None), text='Review notes')
                self.host.agent_turn_start(send.text, send)
                self.assertIsNone(routine.current(self.host))
                self.assertFalse((await cli.open(dict(routine='Delete notes.md', wait=0)))['shown'])
                for pick in (1, None):
                    res = await cli.open(request)
                    self.assertEqual(res['result'], 'pending')
                    self.assertTrue(res['shown'])
                    q = self.host.questions[res['id']]
                    self.assertEqual([o['l'] for o in q.qs[0]['o']], ['Run once', 'Cancel'])
                    self.answer(q, pick)
                    result = await cli.wait(dict(id=q.qid, wait=2))
                    self.assertEqual(result['result'], 'answered' if pick else 'cancelled')
                    if pick:
                        self.assertEqual(result['answers'][0]['picked'], ['Run once'])
                self.assertIsNone(routine.current(self.host))
