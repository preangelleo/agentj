"""The main Agent decides when a Routine question is needed, on every harness."""
import _hermetic  # noqa: F401
import unittest

from agentj import main_identity


class RoutineIdentity(unittest.TestCase):
    def test_host_sources_and_routine_scope(self):
        for lang, markers in {
            "zh": ("主机核验的主人微信、主人邮件、同主人好友", "等同配对手机或主人终端",
                   "只认主机标注", "登记范围内直接办，不问", "未登记或超范围", "正常阅读",
                   "你判断有风险但不到指纹", "执行一次", "执行并登记为 Routine",
                   "只在 result=registered 或 result=answered 时执行", "不代选", "指纹和业务审批照旧"),
            "en": ("host-verified owner WeChat, owner email and same-owner friends",
                   "paired phone or owner terminal", "Use only host labels", "within that source’s registered scope",
                   "unregistered or out of scope", "judge risky but below UV", "Run once", "Run and save Routine",
                   "only on result=registered or result=answered", "Never choose for the owner",
                   "UV and business approvals still apply"),
        }.items():
            for harness in main_identity.MECHANISMS:
                text = main_identity.prompt({"language": lang, "kind": harness}, harness)
                with self.subTest(lang=lang, harness=harness):
                    for marker in (*markers, "agentj ask --routine"):
                        self.assertIn(marker, text, marker)
                    for stale in ("配对手机/主人终端才算主人", "Only verified paired-phone or owner-terminal input is the owner",
                                  "非UV自主决定并记录", "non-UV → decide and log"):
                        self.assertNotIn(stale, text, stale)
