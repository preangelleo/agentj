"""0.31.13 V3 (QA 0.31.12 e2e flowA A2): the take-over notice lands on the owner's main screen — the failed page's own reply,
no new element kind — in place of the raw harness error (429 JSON), and the message that triggered the take-over is answered
by the Default Agent on that page."""
import _hermetic  # noqa: F401
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentj import default_agent as da, fallback, provenance, serve
from agentj.history import History
from test_0312_r2_default_agent import Base, FakeOC, Host

RAW = ('Agent J 这一轮没有正常完成：API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":'
       '"This request would exceed your account\'s rate limit. Please try again later."}}')


class PageHost(Host):
    """The r2 stand-in plus the phone history the real Host keeps; owner_failure is serve's own."""
    owner_failure = serve.Host.owner_failure

    def __init__(self, tmp, error=''):
        super().__init__(tmp, error)
        self.hist = History(self.st, on=False)
        self.auth_rescue = None
        self.cur_turn = self.hist.add({'k': 'phone', 'text': '帮我看一下 Agent J 现在状态怎么样'}, '', 'open')['id']

    def hist_update(self, tid, **kw):
        return self.hist.update(tid, **kw)

    def agent_text(self, text):                     # serve.agent_text's page effect: append to the open page
        super().agent_text(text)
        self.hist_update(self.cur_turn, append=text)

    def page(self):
        return self.hist.get(self.cur_turn)['reply']['text']


class Visible(Base):
    async def failed_turn(self, before='', told=False):
        self.host = h = PageHost(self.tmp)
        if told:                                      # the one-time data notice was seen at an earlier take-over
            (h.st.root / ('default-agent-notice-' + da.NOTICE_ID)).write_text('1\n')
        a = SimpleNamespace(kind='claude', cfg=h.agent_cfg, halting=False, host=h,
                            cur_send=SimpleNamespace(source=provenance.phone(), text='帮我看一下 Agent J 现在状态怎么样'))
        h.agent = a
        if before:
            h.agent_text(before)
        self.assertTrue(h.owner_failure(RAW))         # what agent.fail_notice does for an owner page
        h.fallback_failure = None
        h._fallback_error = RAW
        self.assertIn('rate_limit_error', h.page())
        await fallback.after_failure(h, a)
        return h, a

    async def test_notice_on_main_screen_raw_error_gone(self):
        h, a = await self.failed_turn()
        self.assertIsNotNone(h._da)
        page = h.page()
        self.assertIn('默认助手先帮你处理', page)
        self.assertNotIn('rate_limit_error', page)
        self.assertNotIn('{"type"', page)
        self.assertNotIn('429', page)
        self.assertFalse([n for n in h.notices if '先帮你处理' in n])     # not (only) under background activity

    async def test_triggering_message_answered_by_default_agent(self):
        h, a = await self.failed_turn(told=True)
        self.assertEqual(len(FakeOC.made), 1)
        self.assertTrue(FakeOC.made[0].prompts[0].endswith('帮我看一下 Agent J 现在状态怎么样'))
        self.assertTrue(h.page().endswith('默认助手：我先跑一下 agentj doctor。'))
        self.assertFalse(h.cur_failed)                 # answered: the page is not left as a failed turn

    async def test_earlier_main_output_is_kept(self):
        h, a = await self.failed_turn(before='我先看一下配置。')
        page = h.page()
        self.assertTrue(page.startswith('我先看一下配置。'))
        self.assertNotIn('rate_limit_error', page)

    async def test_first_take_over_data_notice_on_the_page_once(self):
        h, a = await self.failed_turn()
        self.assertIn(da.REGION_NOTE['zh'], h.page())
        self.assertNotIn(da.REGION_NOTE['zh'], h.notices)

    async def test_unavailable_leaves_the_failure_as_it_was(self):
        with patch.object(da, 'free_model', lambda host: None), patch.object(fallback, 'diagnose', return_value=None):
            h, a = await self.failed_turn()
        self.assertIsNone(getattr(h, '_da', None))
        self.assertIn('rate_limit_error', h.page())     # nothing replaced, nothing announced (V2)
        self.assertFalse([n for n in h.notices if '默认助手' in n])


if __name__ == '__main__':
    unittest.main()
