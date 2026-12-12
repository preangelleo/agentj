"""0.31.13 QA rerun V1 / V6 / item 3 — security review nits (APPROVE-WITH-NITS): F1 _gist linear on untrusted text; F2 the
install-assistant status flag never sticks (main harness raising, install raising); F3 clearing pushes the status, a newly
paired phone with no Agent does not crash on_ready; F5 install lines off the owner's own page stay background notices."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_0312_r14_r15_wiring import FakeOC, Host, agent  # noqa: E402
from test_0313_qa_v1_reply import PageHost  # noqa: E402
from test_p155_switch_harness import mk_state  # noqa: E402

from agentj import default_agent as da, default_agent_install as dai, provenance, serve  # noqa: E402
from agentj.state import State  # noqa: E402


class Linear(unittest.TestCase):
    def test_whitespace_flood_is_fast_tables_still_dropped(self):
        s = da.Session(SimpleNamespace(lang='zh'), None, {'signal': 'S1', 'reason': 'x'}, 'm')
        for t in ('\n' * 200000 + '| a |', ' \n\t' * 70000, '\n|' * 100000):
            t0 = time.perf_counter()
            s.said('已完成。' + t)
            self.assertLess(time.perf_counter() - t0, 0.5)
        s.said('已运行检查：\n\n| # | 名 |\n|---|---|\n| 1 | A |\n\n共 1 项。')
        self.assertNotIn('|', s.lines[-1])


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='qanit-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = mk_state(self.tmp, 'claude')
        for p in (mock.patch.object(da, 'adapter_class', lambda: FakeOC),
                  mock.patch.dict(os.environ, {'AGENTJ_SCRATCH_DIR': str(self.tmp / 'scratch')})):
            p.start()
            self.addCleanup(p.stop)

    def host(self, cls=Host):
        h = cls(self.st)
        h.pushed = []
        h.status_changed = lambda: h.pushed.append(getattr(h, '_da_r14', None))
        return h


class Sticky(Base):
    async def test_main_harness_turn_clears_before_it_runs(self):
        h = self.host()
        h._da, h._da_r14 = None, True
        a = agent(h, '你好')
        self.assertEqual(await da.route(a, a.cur_send), '你好')   # the main harness runs (and may raise) after this
        self.assertFalse(h._da_r14)
        self.assertEqual(h.pushed, [False])

    async def test_route_into_a_running_install_assistant_keeps_it(self):
        h = self.host()
        a = agent(h, 'x', source=provenance.automation('daily'))
        s = da.Session(h, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        h._da, h._da_r14 = s, True
        await da.route(a, a.cur_send)
        self.assertTrue(h._da_r14)

    async def test_install_exception_clears(self):
        h = self.host()
        a = agent(h, '好了')
        s = da.Session(h, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        h._da, s.tr = s, SimpleNamespace(feed=lambda *x: None)

        async def boom(*x, **k):
            raise RuntimeError('x')
        with mock.patch.object(dai, 'run', boom):
            await s.install()
        self.assertFalse(h._da_r14)
        self.assertEqual(h.pushed, [True, False])

    async def test_end_and_replied_push(self):
        h = self.host()
        a = agent(h, 'x')
        s = da.Session(h, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        h._da, h._da_r14, s.inst, s.step = s, True, dai.new(), 'manual'
        await s.end()
        self.assertEqual(h.pushed, [False])
        h._da_r14, h.cur_failed = True, False
        with mock.patch.object(dai, 'load', lambda st: None):
            await da.replied(a, a.cur_send)
        self.assertEqual(h.pushed, [False, False])


class NewDevice(unittest.TestCase):
    def test_newly_paired_without_agent(self):
        tmp = tempfile.mkdtemp(prefix='qanit-nd-', dir=os.environ.get('AGENTJ_TEST_TMP'))
        self.addCleanup(shutil.rmtree, tmp, True)
        st = State(pathlib.Path(tmp) / 'state')
        st.init(relay='ws://127.0.0.1:1')
        host = serve.Host(st, events='jsonl', read_stdin=False)
        host.agent, host._da_r14, got = None, True, []

        async def send_app(s, obj):
            got.append(obj)
            return True
        host.send_app = send_app
        s = SimpleNamespace(cid='c', p33=False, state='ready', pub=b'', device='d')
        host.sessions = {'c': s}
        asyncio.run(host.on_ready(s, 0, newly_paired=True))
        m = next(m for m in got if m.get('t') == 'status')
        self.assertIs(m['session_help'], False)


class NotOwnerPage(Base):
    async def say(self, k='phone', source=None):
        h = self.host(PageHost)
        h.hist.get(h.cur_turn)['src']['k'] = k
        agent(h, '好了', source=source)
        h._da_say = True
        dai.say(h, '安装回执：x')
        return h

    async def test_owner_page_control(self):
        h = await self.say()
        self.assertEqual(h.notices, [])

    async def test_scheduled_or_friend_page_stays_a_notice(self):
        for k in ('task', 'friend', 'telegram'):
            h = await self.say(k)
            self.assertEqual(h.notices, ['安装回执：x'], k)
            self.assertEqual(h.page()['reply']['text'], '')

    async def test_non_owner_source_stays_a_notice(self):
        for src in (provenance.email_guest('guest@example.com'), provenance.automation('daily')):
            h = await self.say(source=src)
            self.assertEqual(h.notices, ['安装回执：x'])
            self.assertEqual(h.page()['reply']['text'], '')


if __name__ == '__main__':
    unittest.main()
