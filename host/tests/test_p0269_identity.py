"""0.26.9 selfheal E5 (backlog #473 + #469, chairman 11-04 「尽可能少的让用户来操作…直接开干」 and 18:4x 「必须让我回复一个字…非常的
stupid」): identity core v26. The owner's task is the authorisation — follow-up steps (dispatching, installing dependencies, changing
Agent J's own configuration) are done directly, the Agent never asks the owner to reply 「开 / 确认 / 再发」, only real business
trade-offs go to the owner, an owner-authorised follow-up also runs in a background-completion / system-notice turn (the host cards a
dangerous one), and a host card gets one line saying what it is for. Keep business approvals and protect owner credentials without refusing direct input."""
import _hermetic  # noqa: F401
import unittest
from pathlib import Path

from agentj import main_identity

AJ = Path(__file__).resolve().parents[2]


def core(lang):
    return (main_identity.DATA / f"core.{lang}.md").read_text()


class CoreV25(unittest.TestCase):
    def test_version_and_manifest(self):
        self.assertEqual((main_identity.VERSION, main_identity.verify_core()["version"]), (35, 35))
        for lang in ("zh", "en"):
            self.assertTrue(core(lang).splitlines()[0].endswith("v35"))

    def test_owner_task_is_the_authorisation(self):
        rules = {
            # v35 (0.33.0 zero-intercept): the UV-list / business-approval / host-card sentences were deleted.
            "zh": ("主人交代的事即授权", "派活、补装工具、改自己的配置", "直接做", "不让主人回「开/确认/再发」",
                   "技术、业务细节自定并记录", "主人原话已授权的后续动作", "后台完成或系统提示那一轮也照做"),
            "en": ("The owner's task is the authorization", "dispatching, installing missing tools, changing your own configuration",
                   'never make the owner reply "go", "confirm" or "send again"',
                   "Decide and record technical and business details yourself", "authorized in their own words",
                   "background-completion or system-notice turn"),
        }
        for lang, needles in rules.items():
            text = core(lang)
            for needle in needles:
                with self.subTest(lang=lang, needle=needle):
                    self.assertIn(needle, text)

    def test_old_ask_more_wording_is_gone(self):
        for lang, gone in (("zh", ("新装可多请示", "只有没把握或规则要求才请示", "一句话确认就开工")),
                           ("en", ("Fresh installs may ask more", "Ask only when truly unsure",
                                   "confirm in one line and start"))):
            for phrase in gone:
                with self.subTest(lang=lang, phrase=phrase):
                    self.assertNotIn(phrase, core(lang))

    def test_security_wording_kept(self):
        """Negative control: fewer questions never widens a red line."""
        for lang, needles in (
            # v35 (0.33.0 zero-intercept): security belongs to the harness; the owner's own deny rules and sandbox apply.
            ("zh", ("安全归 harness：主人设的禁止规则和沙箱照常生效", "不越权",
                    "要主人提供密钥，建议用 `agentj secret request`", "主人扫指纹领取", "不写凭据")),
            ("en", ("Security belongs to the harness: the owner's deny rules and sandbox still apply", "Never overstep",
                    "To get a secret from the owner, `agentj secret request` is recommended", "picked up with a fingerprint",
                    "never credentials")),
        ):
            for needle in needles:
                with self.subTest(lang=lang, needle=needle):
                    self.assertIn(needle, core(lang))

    def test_per_turn_reminder_carries_it(self):
        self.assertIn("交代的事直接做完，不要主人回「开/确认/再发」", main_identity.IDENTITY_REMINDER["zh"])
        self.assertIn('without making them reply "go", "confirm" or "send again"', main_identity.IDENTITY_REMINDER["en"])
        for lang in ("zh", "en"):
            self.assertLess(len(main_identity.IDENTITY_REMINDER[lang]), 600)

    def test_reply_buttons_only_for_business_trade_offs(self):
        self.assertIn("只为真正的业务取舍问主人", main_identity.REPLY_LINE["zh"])
        self.assertIn("only for real business trade-offs", main_identity.REPLY_LINE["en"])
        for lang, example in (("zh", "派不派"), ("en", "Dispatch it?")):   # the old example taught asking whether to dispatch
            self.assertNotIn(example, main_identity.REPLY_LINE[lang])
            self.assertNotIn(example, main_identity.REPLY_LINE_CLAUDE[lang])

    def test_switch_harness_installs_what_the_owner_asked_for(self):
        text = (AJ / "host/agentj/skills/agentj-switch-harness/SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("Install only after the owner says yes", text)
        self.assertNotIn("没装的经主人", text)
        self.assertIn("install it directly, no extra yes", text)
        self.assertIn("直接按\nsetup-agents 文档帮装", text)
        self.assertIn("Login is the owner's own act", text)   # login stays the owner's


if __name__ == "__main__":
    unittest.main()
