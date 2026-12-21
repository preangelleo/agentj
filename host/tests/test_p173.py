"""P173: install Step 9 asks only what the owner must decide — no "is your browser signed in to a bank?" question.
Paying / ordering / moving money on any website follows the task and the AI coding tool's own permissions (0.33.0)."""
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
        # 0.33.0 zero-intercept: Agent J does not stop website payments; the old "asks on the phone first" promise is gone.
        self.assertIn("follows their task and their AI coding tool's own permissions (built-in skill `agentj-browser`)", s9)
        self.assertNotIn("always stops and asks them on the phone first", s9)
        self.assertNotIn("still asks them on the phone", s9)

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
        # 0.33.0: website actions follow the owner's task and the harness's own permissions (no Agent J permission mode).
        self.assertIn("Publishing, sending, paying and deleting on a website follow", s)
        self.assertIn("the owner's task and the harness's own permissions", s)
        self.assertIn("网页上的发布、发信、付款、删除按主人的任务和 harness 自己的权限办", s)
        self.assertIn("For privacy, avoid asking about bank sign-ins.", s)

    def test_identity_line(self):
        # 0.33.0: the browser line no longer carries permission wording (signed-in ≠ permission, UV, business approvals).
        for lang, needles in {
            "zh": ("agentj-browser", "是否已登录看 `agentj browser check`", "二维码可用手机登录卡发给主人"),
            "en": ("agentj-browser", "Whether a site is signed in is shown by `agentj browser check`",
                   "QR codes can go to the owner with the phone sign-in card"),
        }.items():
            for needle in needles:
                self.assertIn(needle, main_identity.BROWSER_LINE[lang])
            for gone in ("登录不等于授权", "只有 UV", "Being signed in is not permission", "only UV waits"):
                self.assertNotIn(gone, main_identity.BROWSER_LINE[lang])
        self.assertEqual(main_identity.verify_core()["version"], 35)



if __name__ == "__main__":
    unittest.main()
