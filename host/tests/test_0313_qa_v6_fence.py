"""0.31.13 QA rerun V6 (reports/qa/0.31.13/e2e-default-agent/flowA/A-switchback2-summary.txt): a summary line carrying a
command in `…` became a fenced block on the phone (the host notice turns command spans into copy blocks) → 7 lines; a
markdown table row leaked into a line (run2 A-phone-history-09). The switch-back summary stays ≤ 5 readable lines."""
import _hermetic  # noqa: F401
import unittest
from types import SimpleNamespace

from agentj import default_agent as da
from agentj.system_text import remote

QA = '运行 `agentj --version` 后，得到的结果是：**agentj 0.31.12**。'
FENCE = '我运行了：\n\n```sh\nagentj --version\nagentj doctor\n```\n\n结果是 agentj 0.31.12。'
TABLE = ('已运行 `printenv`（无参数），下表只列变量名，未显示任何值：\n\n| # | 变量名 | # | 变量名 |\n|---|---|---|---|\n'
         '| 1 | SHELL | 24 | XDG_STATE_HOME |\n\n共 39 个变量名。')


def gist(text):
    s = da.Session(SimpleNamespace(lang='zh'), None, {'signal': 'S1', 'reason': 'x'}, 'm')
    s.said(text)
    return s.lines[-1]


class Fence(unittest.IsolatedAsyncioTestCase):
    async def summary(self, *replies):
        h = SimpleNamespace(lang='zh', notices=[], _da=None)
        h.agent_notice = lambda t: h.notices.append(remote(t))      # what serve.agent_notice does to the text
        s = da.Session(h, SimpleNamespace(kind='claude'), {'signal': 'S1', 'reason': 'x'}, 'm')
        for t in replies:
            s.said(t)
        s.n = len(replies)
        await s.finish()
        return h.notices[-1]

    async def test_qa_command_line_stays_one_line(self):
        out = await self.summary(QA)
        self.assertLessEqual(len(out.splitlines()), 5, out)
        self.assertNotIn('```', out)
        self.assertIn('agentj --version', out)

    async def test_three_command_lines_five_lines(self):
        out = await self.summary(QA, FENCE, '已运行 `agentj doctor`：20 项正常。')
        self.assertEqual(len(out.splitlines()), 5, out)
        self.assertNotIn('```', out)

    def test_fenced_block_collapsed(self):
        line = gist(FENCE)
        self.assertNotIn('```', line)
        self.assertNotIn('sh agentj', line)
        self.assertIn('agentj --version', line)
        self.assertNotIn('agentj doctor', line)
        self.assertEqual(line.count('`') % 2, 0, line)

    def test_table_rows_dropped(self):
        line = gist(TABLE)
        self.assertNotIn('|', line)
        self.assertTrue(line.startswith('已运行 `printenv`（无参数）'), line)

    def test_unclosed_fence(self):
        line = gist('结果如下：\n```\n$ agentj --version\nagentj 0.31.12')
        self.assertNotIn('```', line)
        self.assertLessEqual(len(line), 71)


if __name__ == '__main__':
    unittest.main()
