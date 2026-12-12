"""0.31.13 V6 (QA 0.31.12 e2e flowA A7, A-switchback-summary.txt): the switch-back summary says what the Default Agent got
done — each reply's first real sentence, cut on a sentence / clause boundary and never inside a `code` mark — still ≤ 5 lines."""
import _hermetic  # noqa: F401
import unittest
from types import SimpleNamespace

from agentj import default_agent as da

QA = ('已按你的要求用 bash 运行了 `printenv`。为了避免把凭据值写进对话，我只取了变量名（管道的做法是 `printenv | cut -d= -f1`，'
      '`printenv` 本身没有加任何参数），共 45 个：')


def gist(text):
    s = da.Session(SimpleNamespace(lang='zh'), None, {'signal': 'S1', 'reason': 'x'}, 'm')
    s.said(text)
    return s.lines[-1]


class Summary(unittest.TestCase):
    def balanced(self, line):
        self.assertEqual(line.count('`') % 2, 0, line)

    def test_qa_line_is_the_first_sentence(self):
        self.assertEqual(gist(QA), '已按你的要求用 bash 运行了 `printenv`。')

    def test_never_cut_inside_code(self):
        for n in range(0, 80, 3):
            line = gist('检' * n + '查了配置并运行了 `agentj config validate --json --strict-everything-on-this-host` 来确认它没坏，结果正常。')
            self.balanced(line)
            self.assertLessEqual(len(line), 80)

    def test_bare_acknowledgement_is_skipped(self):
        self.assertEqual(gist('好的。\n\n已运行 `agentj doctor`：20 项正常、0 项失败。\n\n细节如下……'), '已运行 `agentj doctor`：20 项正常、0 项失败。')

    def test_long_sentence_cut_on_a_clause_boundary(self):
        line = gist('我把服务重新装好了，后台服务现在在运行，中继也重新连上，手机上能收到消息了，' * 3)
        self.assertTrue(line.endswith('…'), line)
        self.assertNotIn('，…', line)
        self.assertIn(line[-2], '了上行息')                       # ends where a clause ends, not mid-word

    def test_markdown_bold_dropped_and_version_dots_kept(self):
        self.assertEqual(gist('**`agentj doctor` 已运行完成**（agentj 0.31.11），20 项正常。后面是细节。'),
                         '`agentj doctor` 已运行完成（agentj 0.31.11），20 项正常。')

    def test_prompt_asks_for_the_outcome_first(self):
        self.assertIn('what you did', da.PROMPT)


class Finish(unittest.IsolatedAsyncioTestCase):
    async def test_summary_still_five_lines(self):
        h = SimpleNamespace(lang='zh', notices=[], _da=None)
        h.agent_notice = h.notices.append
        s = da.Session(h, SimpleNamespace(kind='claude'), {'signal': 'S1', 'reason': 'x'}, 'm')
        for t in (QA, '好的。已删除临时文件。', '这条我不执行：删除文件不在默认助手的范围内。', '已重新连接中继。'):
            s.said(t)
        s.n = 4
        await s.finish()
        lines = h.notices[-1].splitlines()
        self.assertLessEqual(len(lines), 5)
        self.assertEqual(lines[2:], ['- 已删除临时文件。', '- 这条我不执行：删除文件不在默认助手的范围内。', '- 已重新连接中继。'])


if __name__ == '__main__':
    unittest.main()
