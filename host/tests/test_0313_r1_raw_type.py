"""0.31.13 R1 raw failure type (R-0109): the S0–S5 classifier first reads the failure TYPE the adapter detected from the
harness's own error (Codex: codex_failure's kind; Claude: a login failure), and only falls back to the text Agent J showed
the owner. Path: adapter sets `fail_kind` → Agent.fail_notice → host.fallback_failure(text, kind) → host._fallback_kind
(reset at every turn start) → default_agent.take_over → classify(raw=…)."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_0312_r14_r15_wiring import FakeOC, Host as FakeHost, agent  # noqa: E402
from test_p155_switch_harness import mk_state  # noqa: E402

from agentj import default_agent as da, default_agent_signals as das  # noqa: E402
from agentj.agent import Agent, codex_failure  # noqa: E402
from agentj.agent_codex import CodexAgent  # noqa: E402
from agentj.serve import Host  # noqa: E402

NOW = datetime(2026, 12, 11, 10, 0).timestamp()
H = 3600
RAW = "You've hit your usage limit. Upgrade to Plus to continue using Codex, or try again later."


class Classify(unittest.TestCase):
    def sig(self, text, **kw):
        kw.setdefault('now', NOW)
        kw.setdefault('harness', 'codex')
        return das.classify(text, **kw)

    def test_chinese_codex_notice_without_a_reading(self):
        kind, notice, _ = codex_failure(RAW, None, 'zh')
        self.assertEqual(kind, 'usage')
        notice = notice.split('\n\n')[0]                              # Agent J's own sentence, without the 详情 block
        self.assertNotIn('usage limit', notice.lower())
        self.assertIsNone(self.sig(notice))                            # 0.31.12: the notice alone is not recognised
        self.assertEqual(self.sig(notice, raw=kind), {'signal': 'S1', 'reason': 'usage_limit', 'retry_at': None})
        week = {'week': {'pct': 100, 'reset': NOW + 30 * H}}            # the week reading names the window
        self.assertEqual(self.sig(notice, raw=kind, quota=week)['signal'], 'S2')
        kind, notice, _ = codex_failure(RAW, None, 'en')
        self.assertEqual(self.sig(notice.split('\n\n')[0], raw=kind)['signal'], 'S1')

    def test_raw_type_first_text_second(self):
        for raw, want in (('rate', ('S1', 'rate_limit_429')), ('quota', ('S4', 'credit_low')), ('plan', ('S4', 'plan')),
                          ('workspace', ('S4', 'plan')), ('auth', ('S3', 'login')), ('login', ('S3', 'login'))):
            with self.subTest(raw=raw):
                r = self.sig('Agent J 这一轮没有正常完成。', raw=raw)
                self.assertEqual((r['signal'], r['reason']), want)
        used = {'week': {'pct': 100, 'reset': NOW + 30 * H}}
        self.assertEqual(self.sig('x', quota=used)['signal'], 'S2')     # text fallback: a used-up reading
        for raw in ('region', 'network'):                              # provider unreachable: never a used-up window
            self.assertIsNone(self.sig('x', raw=raw, quota=used))
        self.assertEqual(self.sig('x', raw='context', quota=used)['signal'], 'S2')   # unknown type → the text rules
        self.assertIsNone(self.sig('x', raw='usage', owner_turn=False))
        self.assertEqual(self.sig('x', raw='usage', harness_ready=False)['signal'], 'S0')
        self.assertEqual(self.sig('x', raw='usage', started=False)['signal'], 'S5')


class Plumbing(unittest.TestCase):
    def test_codex_adapter_hands_the_kind_to_the_host(self):
        seen = []
        h = SimpleNamespace(lang='zh', auth_rescue=None, failover=None, agent_notice=lambda t, **k: None,
                            fallback_failure=lambda text, kind=None: seen.append((text, kind)))
        a = object.__new__(CodexAgent)
        a.host, a.cfg, a._quota_no_replay = h, {}, True
        a.own_turns = lambda: False
        a.failure = lambda text: codex_failure(text, None, 'zh')
        a.fail_notice(RAW)
        (text, kind), = seen
        self.assertEqual(kind, 'usage')
        self.assertNotIn('fail_kind', a.__dict__)                      # one failure, one kind
        Agent.fail_notice(a, 'other')                                  # a failure without a detected type
        self.assertEqual(seen[-1], ('other', None))

    def test_host_keeps_the_kind_until_the_next_failure(self):
        h = SimpleNamespace()
        Host.fallback_failure(h, 'notice', 'usage')
        self.assertEqual((h._fallback_error, h._fallback_kind), ('notice', 'usage'))
        Host.fallback_failure(h, 'notice 2')
        self.assertIsNone(h._fallback_kind)


class TakeOver(unittest.IsolatedAsyncioTestCase):
    async def test_take_over_classifies_the_raw_kind(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix='r1raw-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, tmp, True)
        host = FakeHost(mk_state(tmp, 'codex'))
        host._fallback_error = codex_failure(RAW, None, 'zh')[1].split('\n\n')[0]
        host._fallback_kind = 'usage'
        a = agent(host, '帮我写个脚本', kind='codex')
        with mock.patch.object(da, '_v2', lambda: True), mock.patch.object(da, 'free_model', lambda host: 'm'), \
                mock.patch.object(da, 'adapter_class', lambda: FakeOC), mock.patch.object(da, '_told', lambda st: True):
            self.assertTrue(await da.take_over(host, a))
            s = host._da
            self.addAsyncCleanup(s.end)
        self.assertEqual((s.sig['signal'], s.sig['reason']), ('S1', 'usage_limit'))


if __name__ == '__main__':
    unittest.main()
