"""0.31.13 QA rerun item 3 (reports/qa/0.31.13/e2e-default-agent/flowB/B-02-after-install-390-light.png): the provisional
Claude Code entry (V9, independent mode) reports status down with no session_help, and the phone's session-help.js offers
「会话没接上 · 修复会话连接」 for any named, down Agent without a `false` reason — over the install assistant's login card.
While the R14 install assistant runs (and until the main harness's first owner turn after its receipt) the host says
session_help: false — no session repair to offer; the install assistant is the path."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_0312_r14_r15_wiring import FakeOC, Host, agent  # noqa: E402
from test_p155_switch_harness import mk_state  # noqa: E402

from agentj import default_agent as da, default_agent_install as dai  # noqa: E402
from agentj.serve import Host as Serve  # noqa: E402


def status(**kw):
    h = SimpleNamespace(phase_now=None, stopped=lambda: False, agent=SimpleNamespace(kind='claude', status='down'),
                        asks={}, questions={}, telegram=None, st=SimpleNamespace(agent_name=lambda: None), **kw)
    h.eff_status = Serve.eff_status.__get__(h)
    h._open_question = Serve._open_question.__get__(h)
    return Serve._status_msg(h)


class Status(unittest.TestCase):
    def test_down_agent_without_install_keeps_old_message(self):
        self.assertNotIn('session_help', status())

    def test_install_assistant_says_no_session_repair(self):
        m = status(_da_r14=True)
        self.assertEqual((m['s'], m['agent']), ('down', 'claude'))
        self.assertIs(m['session_help'], False)


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='qadlg-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = mk_state(self.tmp, 'claude')
        for p in (mock.patch.object(da, 'adapter_class', lambda: FakeOC),
                  mock.patch.dict(os.environ, {'AGENTJ_SCRATCH_DIR': str(self.tmp / 'scratch')})):
            p.start()
            self.addCleanup(p.stop)

    async def test_flag_set_by_install_kept_for_receipt_cleared_by_main_reply(self):
        host = Host(self.st)
        pushed = []
        host.status_changed = lambda: pushed.append(getattr(host, '_da_r14', None))
        a = agent(host, '好了')
        s = da.Session(host, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        host._da = s

        async def run(h, inst, tr=None):
            return {'step': 'wait_reply'}
        with mock.patch.object(dai, 'run', run):
            await s.install()
        self.assertTrue(pushed and pushed[0] is True)
        self.assertIsNone(host._da)                      # wait_reply: the session ended, the receipt awaits the main reply
        self.assertTrue(host._da_r14)
        host.cur_failed = False
        with mock.patch.object(dai, 'load', lambda st: None):
            await da.replied(a, a.cur_send)
        self.assertFalse(host._da_r14)

    async def test_discarded_install_clears(self):
        host = Host(self.st)
        a = agent(host, 'x')
        s = da.Session(host, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        host._da, host._da_r14, s.inst, s.step = s, True, dai.new(), 'manual'
        await s.end()
        self.assertFalse(host._da_r14)
        await asyncio.sleep(0)


if __name__ == '__main__':
    unittest.main()
