"""0.31.13 QA rerun V1 (reports/qa/0.31.13/e2e-default-agent/flowB-visual2 B-02w-next*): every 「好了」 of the zero-harness
install turn showed 「（无文字回复）」 on the owner's page while the progress line went to background activity. The install
turn's own lines (still / login / receipt) are that page's reply now — serve's owner_failure path, no new element kind."""
import _hermetic  # noqa: F401,I001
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

from agentj import default_agent as da, default_agent_install as dai, serve  # noqa: E402
from agentj.history import History  # noqa: E402


class PageHost(Host):
    """The wiring stand-in plus the phone history; owner_failure is serve's own."""
    owner_failure = serve.Host.owner_failure

    def __init__(self, st):
        super().__init__(st)
        self.hist = History(st, on=False)
        self.auth_rescue = SimpleNamespace(_health_mark=lambda *a: None, pending_login=None)
        self.cur_turn = self.hist.add({'k': 'phone', 'text': '好了'}, '', 'open')['id']
        self.turn_shown = False

    def hist_update(self, tid, **kw):
        return self.hist.update(tid, **kw)

    def agent_text(self, text):
        super().agent_text(text)
        self.turn_shown = True
        self.hist_update(self.cur_turn, append=text)

    def agent_notice(self, text, **kw):
        super().agent_notice(text, **kw)
        self.turn_shown = True

    def page(self):
        return self.hist.get(self.cur_turn)


class Reply(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='qav1-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = mk_state(self.tmp, 'claude')
        for p in (mock.patch.object(da, 'adapter_class', lambda: FakeOC),
                  mock.patch.dict(os.environ, {'AGENTJ_SCRATCH_DIR': str(self.tmp / 'scratch')}),
                  mock.patch('agentj.fallback.zero_retention_today', lambda: {'m'})):
            p.start()
            self.addCleanup(p.stop)

    def session(self, run):
        host = PageHost(self.st)
        a = agent(host, '好了')
        s = da.Session(host, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        s.inst = {**dai.new(), 'pick': 'claude', 'done': True}
        host._da = s

        async def install():
            s.step = 'login'
            await run(host, s)
        s.install = install
        return host, a

    async def test_no_progress_line_is_the_page_reply(self):
        async def nothing(host, s):
            pass
        host, a = self.session(nothing)
        self.assertIsNone(await da.route(a, a.cur_send))
        self.assertIn('登录 Claude Code 还没有新进展', host.page()['reply']['text'])
        self.assertEqual(host.notices, [])

    async def test_login_line_and_button_on_the_page(self):
        async def login(host, s):
            await dai.login(host, s.inst, {'step': 'login', 'harness': 'claude'}, {})
        host, a = self.session(login)
        self.assertIsNone(await da.route(a, a.cur_send))
        p = host.page()
        self.assertIn('登录 Claude Code：点下面的「重新登录」', p['reply']['text'])
        self.assertEqual(p.get('login', {}).get('agent'), 'claude')
        self.assertEqual(host.notices, [])

    async def test_receipt_on_the_page(self):
        async def doctor(host, s):
            s.inst.update(installed=['Claude Code'], logged=['Claude Code'], route={'x': 1}, cur='claude')
            f = {'current': 'claude', 'subs': ['claude'], 'installed': ['claude'], 'logged_in': ['claude']}
            await dai.run(host, s.inst, None, {'facts': lambda h, x: f, 'doctor': self.rows})
        host, a = self.session(doctor)
        self.assertIsNone(await da.route(a, a.cur_send))
        self.assertTrue(host.page()['reply']['text'].startswith('安装回执'))
        self.assertEqual(host.notices, [])

    async def rows(self, host):
        return [{'status': 'ok', 'summary': 'x'}]

    async def test_background_run_stays_a_notice(self):
        host = PageHost(self.st)               # the take-over's install job: not the owner's install turn
        agent(host, 'x')
        await dai.login(host, dai.new(), {'step': 'login', 'harness': 'claude'}, {})
        self.assertEqual(len(host.notices), 1)
        self.assertEqual(host.page()['reply']['text'], '')


if __name__ == '__main__':
    unittest.main()
