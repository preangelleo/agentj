"""R-0109 R3: Default Agent switch-back — S1/S2 probe after the reset, others every 15 min or on the owner's word; the phone
gets ≤ 5 lines, the main Agent exactly one host notice (system provenance), never the stand-in's conversation."""
import _hermetic  # noqa: F401
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentj import default_agent as da, provenance
from test_0312_r2_default_agent import FREE, Base, FakeOC, Host, owner_agent


class Back(Base):
    def setUp(self):
        super().setUp()
        self.probes = []
        self.ok = True
        p = patch.object(da, 'probe', lambda kind, model: self.probes.append((kind, model)) or {'ok': self.ok})
        p.start()
        self.addCleanup(p.stop)

    def session(self, signal='S1', reason='rate_limit_5h', retry_at=None):
        self.host = h = Host(self.tmp)
        a = owner_agent(h)
        h._da = s = da.Session(h, a, {'signal': signal, 'reason': reason, 'retry_at': retry_at}, FREE)
        return h, a, s

    async def test_window_expiry_switches_back_with_summary_and_one_notice(self):
        h, a, s = self.session(retry_at=time.time() + 3600)
        for i in range(6):
            await da.route(a, SimpleNamespace(source=provenance.phone(), text=f'问题 {i}'))
        self.assertFalse(s.due())                                       # before the reset: no probe
        with patch.object(da, 'TICK', 0.01):
            s.sig['retry_at'] = time.time() - 1                          # the fake 5-hour window has ended
            s.watch = asyncio.create_task(s._watch())
            for _ in range(200):
                if h._da is None:
                    break
                await asyncio.sleep(0.01)
        self.assertIsNone(h._da)
        self.assertEqual(self.probes, [('claude', 'claude-x')])
        summary = h.notices[-1]
        self.assertLessEqual(len(summary.splitlines()), 5)
        self.assertIn('Claude Code', summary)
        self.assertIn('6', summary)
        self.assertNotRegex(summary, r'(?i)deepseek|openrouter|glm|qwen|kimi|opencode')
        seen = []
        with patch('agentj.compactprep.decorate', lambda ag, sd: sd.text):
            for t in ('下一条', '再下一条'):
                seen.append(await da.route(a, SimpleNamespace(source=provenance.phone(), text=t)))
        self.assertEqual(sum(x.count('<cross-session-message') for x in seen), 1)
        self.assertIn('source-kind="system"', seen[0])
        self.assertTrue(seen[0].endswith('下一条'))
        self.assertEqual(seen[1], '再下一条')
        self.assertNotIn('agentj doctor', seen[0])                       # never the stand-in's conversation

    async def test_window_reached_but_probe_fails_waits_15_minutes(self):
        h, a, s = self.session(retry_at=time.time() - 1)
        self.ok = False
        self.assertTrue(s.due())
        self.assertFalse(await s.back())
        self.assertIs(h._da, s)
        self.assertFalse(s.due())
        self.assertTrue(s.due(time.time() + da.PROBE + 1))

    async def test_login_problem_probes_every_15_minutes(self):
        h, a, s = self.session('S3', 'login')
        self.assertFalse(s.due())
        self.assertTrue(s.due(time.time() + da.PROBE + 1))

    async def test_owner_says_ok_probes_now(self):
        h, a, s = self.session('S4', 'plan')
        self.ok = False
        await da.route(a, SimpleNamespace(source=provenance.phone(), text='好了'))
        self.assertEqual(len(self.probes), 1)
        self.assertIs(h._da, s)
        self.assertIn('还没恢复', h.notices[-1])
        self.assertEqual(len(FakeOC.made[0].prompts), 1)                 # the stand-in still answers
        self.ok = True
        with patch('agentj.compactprep.decorate', lambda ag, sd: sd.text):
            out = await da.route(a, SimpleNamespace(source=provenance.phone(), text='回到 Claude'))
        self.assertIsNone(h._da)
        self.assertTrue(out.endswith('回到 Claude'))
        self.assertIn('<cross-session-message', out)
        self.assertEqual(len(FakeOC.made[0].prompts), 1)

    async def test_non_owner_turn_does_not_take_the_note(self):
        h, a, s = self.session()
        await s.finish()
        a.cur_send = SimpleNamespace(source={'kind': 'unknown', 'role': 'group'}, text='x')
        with patch('agentj.compactprep.decorate', lambda ag, sd: sd.text):
            self.assertEqual(await da.route(a, a.cur_send), 'x')
            a.cur_send = SimpleNamespace(source=provenance.phone(), text='y')
            self.assertIn('<cross-session-message', await da.route(a, a.cur_send))


if __name__ == '__main__':
    unittest.main()
