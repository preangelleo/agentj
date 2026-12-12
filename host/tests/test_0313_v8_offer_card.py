"""0.31.13 V8 (R-0109 R14/R15): the install offer card and the stuck report are not labelled as a scheduled task (the
phone shows a question's `task` as 「定时任务「…」」), and the offer card's header is ONE line — the phone renders a
multi-line single-question header as a terminal screen (<pre class="qscreen">, no wrap), which overflowed at 390 px.
The guide stays on the card: every item's name in the header (in order, "coming soon" tagged), each option carries its
link (with the invite disclosure) and, first, the 「从官方源安装」 line, so it shows before 「…展开」."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_0312_r14_install_assist import route  # noqa: E402
from test_p155_switch_harness import mk_state  # noqa: E402

from agentj import ai_route, approvals, default_agent_install as dai, default_agent_stuck as ds  # noqa: E402

RELAY_JS = HERE.parents[1] / 'web' / 'public' / 'js' / 'relay.js'


class Host:
    def __init__(self, st, lang='zh'):
        self.st, self.lang, self.preferences, self.calls = st, lang, {}, []

    def _approvers(self):
        return ['phone-1']

    def agent_notice(self, text, **kw):
        pass

    async def question(self, qs, gone=None, task=None, **kw):
        self.calls.append((qs, task))
        return 'timeout', None


class OfferCard(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='v8-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = mk_state(self.tmp, 'claude')

    def offer(self, res, lang='zh'):
        host, s = Host(self.st, lang), dai.new()
        s['route'] = res
        f = {'guide': res['guide'], 'subs': [], 'installed': [], 'logged_in': [], 'current': 'claude', 'switched': None}
        asyncio.run(dai.offer(host, s, f))
        (qs, task), = host.calls
        return qs, task

    def test_not_a_scheduled_task_and_one_line_header(self):
        for res in (route(), route('CN', ())):
            for lang in ('zh', 'en'):
                qs, task = self.offer(res, lang)
                self.assertIsNone(task)
                (q,) = qs
                self.assertNotIn('\n', q['h'])
                items = res['guide']['items']
                names = [i.get('name_zh' if lang == 'zh' else 'name', i['name']) for i in items]
                at = [q['h'].index(n) for n in names]
                self.assertEqual(at, sorted(at))                       # recommended order kept
                g = ai_route.GUIDE[lang == 'en']
                self.assertTrue(q['h'].startswith(g[0]))
                for i, o in zip([i for i in items if not i['soon']][:3], q['o']):
                    self.assertIn(i['url'], o['d'])
                    if i['id'] in dai.CLIS:                            # the install disclosure leads the description
                        self.assertTrue(o['d'].startswith(dai.T[lang]['inst_ok'].format(h=dai.LABEL[i['id']])))
                for i in items:
                    if i['soon']:
                        self.assertIn(f"{i.get('name_zh' if lang == 'zh' else 'name', i['name'])} [{g[2]}]", q['h'])

    def test_invite_disclosure_rides_with_the_link(self):
        res = route('CN', ())
        for i in res['guide']['items']:
            i['invite'] = i['id'] == 'kimi'
        qs, _ = self.offer(res)
        d = next(o['d'] for o in qs[0]['o'] if o['l'].startswith('Kimi'))
        self.assertIn(ai_route.link_line({'link': 'https://www.kimi.com/', 'invite': True}, 'zh'), d)
        self.assertNotEqual(approvals.question_digest(qs), approvals.question_digest(
            [{**qs[0], 'o': [{**o, 'd': ''} for o in qs[0]['o']]}]))   # signed with the card

    def test_stuck_report_not_a_scheduled_task(self):
        host, tr = Host(self.st), ds.Tracker()
        for _ in range(3):
            tr.feed('install', False, 'install_failed')
        asyncio.run(ds.report(host, tr))
        (_, task), = host.calls
        self.assertIsNone(task)

    @unittest.skipUnless(RELAY_JS.is_file(), 'no web tree')
    def test_phone_renders_one_line_header_as_wrapping_heading(self):
        """The page rule this relies on: only a header WITH a newline becomes the no-wrap terminal screen."""
        src = RELAY_JS.read_text()
        self.assertRegex(src, re.escape('if (qs.length === 1 && item.header.includes("\\n")){'))


if __name__ == '__main__':
    unittest.main()
