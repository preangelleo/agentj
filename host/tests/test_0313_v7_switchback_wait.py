"""0.31.13 V7 (QA 0.31.12 e2e flowA A6/A7): once the main harness has recovered the Default Agent steps down within two
minutes (was ~885 s with QUIET = PROBE = 900), and the owner's 「好了」 probes at once without pushing the schedule out."""
import _hermetic  # noqa: F401
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentj import default_agent as da, provenance
from test_0312_r2_default_agent import FREE, Base, Host, owner_agent

LIMIT = 120
REAL_TICK = da.TICK          # Base slows the watcher down; this test runs the real period on a virtual clock


class Clock:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t


class Wait(Base):
    def setUp(self):
        super().setUp()
        self.clock = Clock(1_000_000.0)
        fake_time = SimpleNamespace(time=self.clock.time, strftime=time.strftime, localtime=time.localtime)
        real_sleep = asyncio.sleep

        async def sleep(s, *a):
            self.clock.t += s
            await real_sleep(0)
        fake_asyncio = SimpleNamespace(**{k: getattr(asyncio, k) for k in dir(asyncio) if not k.startswith('__')})
        fake_asyncio.sleep = sleep
        for p in (patch.object(da, 'time', fake_time), patch.object(da, 'asyncio', fake_asyncio),
                  patch.object(da, 'TICK', REAL_TICK)):
            p.start()
            self.addCleanup(p.stop)

    def session(self, signal='S3', reason='login'):
        self.host = h = Host(self.tmp)
        a = owner_agent(h)
        h._da = s = da.Session(h, a, {'signal': signal, 'reason': reason, 'retry_at': None}, FREE)
        return h, a, s

    async def switch_back_after(self, recover_in, fail_s, ok_s):
        h, a, s = self.session()
        recover_at = self.clock.t + recover_in

        def probe(kind, model):
            up = self.clock.t >= recover_at
            self.clock.t += ok_s if up else fail_s           # the probe call itself takes time
            return {'ok': up}
        with patch.object(da, 'probe', probe):
            await asyncio.wait_for(s._watch(), 5)
        self.assertIsNone(h._da)
        return self.clock.t - recover_at

    async def test_back_within_two_minutes_of_recovery(self):
        worst = 0
        for fail_s, ok_s in ((2, 5), (60, 15)):              # a fast refusal, a probe that ran into its own timeout
            for recover_in in range(1, 400, 7):
                worst = max(worst, await self.switch_back_after(recover_in, fail_s, ok_s))
        self.assertLessEqual(worst, LIMIT)

    async def test_owner_word_probes_now_and_never_postpones(self):
        h, a, s = self.session()
        planned = s.next_at
        probes = []
        self.clock.t += 5
        with patch.object(da, 'probe', lambda kind, model: probes.append(self.clock.t) or {'ok': False}):
            await da.route(a, SimpleNamespace(source=provenance.phone(), text='好了'))
        self.assertEqual(probes, [self.clock.t])                # one probe, at once
        self.assertIs(h._da, s)
        self.assertLessEqual(s.next_at, planned)                # the scheduled probe is not pushed out
        self.assertIn('还没恢复', h.notices[-1])

    async def test_owner_word_after_a_due_probe_keeps_the_normal_period(self):
        h, a, s = self.session()
        self.clock.t = s.next_at + 1                            # a scheduled probe is due as well
        with patch.object(da, 'probe', lambda kind, model: {'ok': False}):
            await da.route(a, SimpleNamespace(source=provenance.phone(), text='好了'))
        self.assertGreater(s.next_at, self.clock.t)             # not a busy loop of probes
        self.assertLessEqual(s.next_at - self.clock.t, da.PROBE)


if __name__ == '__main__':
    unittest.main()
