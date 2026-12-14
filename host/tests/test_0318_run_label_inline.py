"""0.31.18 code:run-label-inline-0318 (chairman 12-14 14:14 on M1, second miss after INCOMING-0317-run-button-on-block).

The Agent wrote the host label at the END of a longer paragraph (「拦截的原因是：……要加载的话，在 Agent J 主机上运行：」) right above
a `bash` block, so the page drew no 「执行」 button. Fixed on both sides (Jarvis 12-14, 「复发即重设计」):
  · the page: the paragraph right above the block only has to END with the label (negated labels and words after it fail);
  · the host: `run_block.rewrite` (same place as the 0.31.17 `!` rewrite) splits that trailing label onto its own line.
End to end through the real `serve.Host.agent_text`, the web's real md.js and termcommands.paint (harness of test_0317).
"""
import _hermetic  # noqa: F401
import json
import shutil
import subprocess
import unittest

from agentj.run_block import rewrite
from test_0317_run_button_on_block import PAINT, WEB, RunButtonEndToEnd

CMD = "install -m 644 ~/work/pipeline/launchd/net.acmestudio.weekly.plist ~/Library/LaunchAgents/"
SHOT = ("拦截的原因是：往系统里加一个开机常驻的定时任务，算是改动系统的操作，需要您本人同意。要加载的话，在 Agent J 主机上运行：\n\n"
        f"```bash\n{CMD}\n```\n\n您也可以直接回我「加载」，我再试一次。")
SHOT_EN = ("Adding a login-time scheduled task changes the system, so it needs your consent. To load it, run it on the Agent J host:\n\n"
           f"```bash\n{CMD}\n```\n\nOr just reply \"load\" and I will try again.")
TRAILING = f"要加载的话，在 Agent J 主机上运行：然后把输出发给我\n\n```bash\n{CMD}\n```"
NEGATED = f"这条命令不要在 Agent J 主机上运行：\n\n```bash\n{CMD}\n```"
QUOTED = f"> 要加载的话，在 Agent J 主机上运行：\n> ```bash\n> {CMD}\n> ```"


def paint_raw(text, source=None):
    """The page alone (no host rewrite): md.js + termcommands.paint over `text`."""
    page = {"id": 7, "end": "done", "source": source or {"k": "phone"}}
    r = subprocess.run(["node", "--input-type=module", "-e", PAINT], capture_output=True, text=True, timeout=60,
                       input=json.dumps({"web": str(WEB), "text": text, "page": page}))
    if r.returncode:
        raise AssertionError(r.stderr[-2000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


class HostSplit(unittest.TestCase):
    def test_trailing_label_moves_to_its_own_line(self):
        out = rewrite(SHOT)
        self.assertIn("要加载的话，\n\n在 Agent J 主机上运行：\n\n```bash\n", out)
        self.assertTrue(out.startswith("拦截的原因是："))
        self.assertTrue(out.endswith("您也可以直接回我「加载」，我再试一次。"))
        self.assertIn("To load it,\n\nrun it on the Agent J host:\n\n```bash\n", rewrite(SHOT_EN, "en"))

    def test_words_after_negation_quote_and_other_languages_stay(self):
        for text in (TRAILING, NEGATED, QUOTED, "要加载的话，在 Agent J 主机上运行：\n\n```python\nprint(1)\n```",
                     "在 Agent J 主机上运行：\n\n```bash\nls\n```"):
            with self.subTest(text=text[:20]):
                self.assertEqual(rewrite(text), text)


@unittest.skipUnless(shutil.which("node") and (WEB / "public/js/termcommands.js").is_file(), "node / web sources not here")
class PageRule(unittest.TestCase):
    def test_the_page_alone_accepts_a_label_ending_the_paragraph(self):
        self.assertEqual(paint_raw(SHOT), [{"code": CMD, "lang": "bash", "run": True}])
        self.assertEqual(paint_raw(SHOT_EN), [{"code": CMD, "lang": "bash", "run": True}])

    def test_the_page_alone_refuses_words_after_negated_and_quoted(self):
        for name, text in (("trailing", TRAILING), ("negated", NEGATED), ("quoted", QUOTED)):
            with self.subTest(name=name):
                self.assertFalse(any(b["run"] for b in paint_raw(text)))


class EndToEnd(RunButtonEndToEnd):
    def test_bang_block_gets_the_run_button_without_the_bang(self):   # inherited 0.31.17 case still holds here
        super().test_bang_block_gets_the_run_button_without_the_bang()

    def test_chairman_shot_gets_the_run_button(self):
        for lang, text in (("zh", SHOT), ("en", SHOT_EN)):
            with self.subTest(lang=lang):
                self.assertEqual(self.paint(self.reply(text, lang)), [{"code": CMD, "lang": "bash", "run": True}])

    def test_words_after_the_label_or_a_quoted_owner_turn_get_no_button(self):
        for name, text in (("trailing", TRAILING), ("negated", NEGATED), ("quoted", QUOTED)):
            with self.subTest(name=name):
                self.assertFalse(any(b["run"] for b in self.paint(self.reply(text))))

    def test_other_sources_still_get_no_button(self):
        wire = self.reply(SHOT)
        for k in ("friend_report", "telegram", "task"):
            with self.subTest(k=k):
                self.assertFalse(any(b["run"] for b in self.paint(wire, {"k": k})))


del RunButtonEndToEnd

if __name__ == "__main__":
    unittest.main()
