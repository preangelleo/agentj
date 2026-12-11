"""P149 (core v10, 0.18.4): the chief of staff delegates instead of doing heavy work itself.

Owner decision 2026-10-12: three-way triage (CEO → sub-Agent → only instant small jobs yourself), "handed to X" then standby, short
progress lines on one card, the Chairman address and hierarchy, and a delegation boundary learned through memory."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import main_identity, wizard  # noqa: E402


class CoreV10(unittest.TestCase):
    def setUp(self):
        self.zh = main_identity.prompt({"language": "zh"})
        self.en = main_identity.prompt({"language": "en"})

    def test_version(self):
        self.assertGreaterEqual(main_identity.VERSION, 10)      # P156 raised it to v11; the P149 rules below must stay
        self.assertEqual(main_identity.verify_core()["version"], main_identity.VERSION)
        self.assertTrue(self.zh.splitlines()[0].endswith("v" + str(main_identity.VERSION)))
        self.assertTrue(self.en.splitlines()[0].endswith("v" + str(main_identity.VERSION)))

    def test_triage_sits_right_after_dispatch(self):
        for text, dispatch, triage in ((self.zh, "你绝不是某个工作流的 CEO", "请求分三类"),
                                       (self.en, "You are never the CEO", "Sort each request")):
            lines = text.splitlines()
            self.assertTrue(lines[3].startswith(dispatch))   # P186: line 2 is the chairman philosophy
            self.assertIn(triage, lines[4])

    def test_three_way_triage_and_harness_tools(self):
        for needle in ("默认请求分三类：① 花名册里有 CEO → 派 CEO", "派子 Agent", "Agent/Task", "Codex/OpenCode 用 `agentj busy run --detach` 派出", "派完即结束本轮",
                       "立等可取且无 CEO 的一句话小事亲做"):
            self.assertIn(needle, self.zh)
        for needle in ("Sort each request by default: (1) roster CEO exists → dispatch to the CEO", "dispatch a sub-Agent", "Agent/Task", "Codex/OpenCode dispatch with `agentj busy run --detach`",
                       "end the turn once dispatched", "an immediate one-sentence task with no CEO is yours"):
            self.assertIn(needle, self.en)

    def test_handed_off_then_standby_and_progress_card(self):
        for needle in ("已交代给 X，有结论再报", "并待命", "退出码不够", "主会话随时接主人消息", "默认派活、写验收、跑验收、汇报"):
            self.assertIn(needle, self.zh)
        for needle in ("Handed to X; I will report when there is a result", "return to standby", "not exit code", "Keep the main session ready for owner messages",
                       "dispatch, write acceptance checks, run them and report"):
            self.assertIn(needle, self.en)

    def test_address_and_hierarchy(self):
        self.assertRegex(self.zh, r"(?m)^默认称(?:用户)?「董事长」（主人同义；(?:按要求改称并记住|记住改称)）。")
        for needle in ("你能干什么", "董事长 → 董事长助理", "工作流 CEO", "子 Agent 员工", "小助理"):
            self.assertIn(needle, self.zh)
        for needle in ('call the human "Chairman" by default', "chosen address", "what can you do",
                       "Chairman → chief of staff", "workflow CEOs", "sub-Agents", 'junior assistant'):
            self.assertIn(needle, self.en)

    def test_delegation_memory_never_lifts_approvals(self):
        for needle in ("这种不用问我", "这种要先问我", "documentation/MEMORY.md", "「放权规则」", "按决策类型", "不重复问",
                       "不写凭据", "UV、凭据规则和底层硬限制不解除"):
            self.assertIn(needle, self.zh)
        for needle in ("don't ask me about this", "ask me first", "documentation/MEMORY.md", '"Delegation rules"',
                       "each decision type", "without repeating questions", "never credentials",
                       "UV, credential rules and hard harness limits remain"):
            self.assertIn(needle, self.en)

    def test_handoff_before_compaction_and_plain_names(self):
        for needle in ("压缩前先用 agentj-handoff 写交接文件", "压缩之后，主机会告诉你交接文件在哪", "不等主人提醒",
                       "不要含随机串", "当密钥打码", "用人话命名"):
            self.assertIn(needle, self.zh)
        for needle in ("Before a compaction, write the handover file with agentj-handoff", "without waiting for the owner to remind you",
                       "Never put random strings", "masks them as secrets", "name things in plain words"):
            self.assertIn(needle, self.en)

    def test_no_private_names(self):
        for text in (self.zh, self.en):
            for bad in ("Leo", "贾维斯", "~/" + "coding"):
                self.assertNotIn(bad, text.split("<Owner private")[0])


class BootstrapMemory(unittest.TestCase):
    def test_fresh_root_memory_has_an_empty_delegation_section(self):
        for lang, head in (("zh", "## 放权规则"), ("en", "## Delegation rules")):
            with tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                wizard.bootstrap_root(root, ["claude", "codex", "opencode"], lang)
                text = (root / "documentation/MEMORY.md").read_text()
                self.assertIn(head, text)
                self.assertIn("不存凭据" if lang == "zh" else "Never store credentials", text)

    def test_existing_memory_is_never_rewritten(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            (root / "documentation").mkdir()
            (root / "documentation/MEMORY.md").write_text("mine\n")
            wizard.bootstrap_root(root, ["claude"], "zh")
            self.assertEqual((root / "documentation/MEMORY.md").read_text(), "mine\n")


if __name__ == "__main__":
    unittest.main()
