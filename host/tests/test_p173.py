"""P173: install Step 9 asks only what the owner must decide — no "is your browser signed in to a bank?" question.
Paying / ordering / moving money on any website always asks on the phone first, so that answer would change nothing."""
import _hermetic  # noqa: F401
import re
import unittest
from pathlib import Path

from agentj import main_identity

ROOT = Path(__file__).resolve().parents[1] / "agentj"
REPO = ROOT.parents[2]


def step(text: str, n: int) -> str:
    m = re.search(rf"^## {n}\. .*?(?=^## {n + 1}\. )", text, re.S | re.M)
    assert m, n
    return m.group(0)


class InstallStep9(unittest.TestCase):
    def install(self) -> str:
        p = REPO / "documentation/product/install.md"
        if not p.exists():
            self.skipTest("no documentation/ (public export ships host/ alone)")
        return p.read_text()

    def test_no_browser_signin_question(self):
        s9 = step(self.install(), 9)
        self.assertNotIn("ask whether browsers", s9)
        self.assertIn("Do not ask whether their browsers are signed in to email, shops or banking", s9)
        self.assertIn("always stops and asks them on the phone first", s9)

    def test_one_message_with_defaults(self):
        s9 = step(self.install(), 9)
        self.assertIn("Detect first, then ask once, with defaults", s9)
        self.assertIn("Mark one as recommended", s9)
        self.assertIn("never pick it for them", s9)          # the tool line stays without a default

    def test_phone_type_moves_to_step_11(self):
        t = self.install()
        self.assertNotIn("ask your human: iPhone or Android?", step(t, 3))
        self.assertIn("iPhone or Android?", step(t, 11))

    def test_public_copy_matches(self):
        t = self.install()
        pub = REPO / "agentjarvis/site/public/install.md"
        self.assertEqual(pub.read_text(), t)

    def test_docs_explain_why(self):
        d = REPO / "agentjarvis/site/content/docs/02-install"
        if not d.exists():
            self.skipTest("no site/ (public export ships host/ alone)")
        en, zh = (d / "en.md").read_text(), (d / "zh.src.md").read_text()
        self.assertIn("It doesn't ask whether your browsers are signed in to email, shops or your bank", en)
        self.assertIn("它不会问你浏览器里有没有登录邮箱、购物网站或银行", zh)
        self.assertIn("第 11 步", zh)


class BrowserPaymentRule(unittest.TestCase):
    def test_skill_preserves_payment_mode_and_bank_privacy(self):
        s = (ROOT / "skills/agentj-browser/SKILL.md").read_text()
        self.assertIn("Paying, placing an order or moving money on any website", s)
        self.assertIn("follows the current permission mode", s)
        self.assertIn("decision without extra checks", s)
        self.assertIn("For privacy, avoid asking about bank sign-ins.", s)

    def test_identity_line(self):
        # #520: ordinary browser actions follow the signed mode; UV and outside-content limits remain.
        for lang, needles in {
            "zh": ("登录不等于授权", "按当前权限档执行", "只有 UV 等手机批准", "发信、发布、付款、删除按业务授权办，风险用身份确认卡"),
            "en": ("Being signed in is not permission", "current permission mode", "only UV waits for phone approval",
                   "Keep business approvals for these actions. Use the identity card for risks"),
        }.items():
            for needle in needles:
                self.assertIn(needle, main_identity.BROWSER_LINE[lang])
        # 0313-open ruling 11: v30 = shipped core (55eaf7c478); browser line unchanged since #520.
        self.assertEqual(main_identity.verify_core()["version"], 34)



if __name__ == "__main__":
    unittest.main()
