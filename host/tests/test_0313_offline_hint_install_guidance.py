"""Installation handoff must wait for a running service before offering account pairing."""
from pathlib import Path
import unittest


PRODUCT = Path(__file__).resolve().parents[2]
PRIVATE_INSTALL = PRODUCT.parent / "documentation/product/install.md"
PRIVATE_TREE = PRIVATE_INSTALL.is_file()
ROOT = PRODUCT.parent if PRIVATE_TREE else PRODUCT
SKILL = PRODUCT / "host/agentj/skills/agentj-pair/SKILL.md"
INSTALL = PRIVATE_INSTALL if PRIVATE_TREE else ROOT / "install.md"
INSTALL_DOCS = PRODUCT / "site/content/docs/02-install" if PRIVATE_TREE else ROOT / "docs/install"
PUBLIC_INSTALL = PRODUCT / "site/public/docs/install" if PRIVATE_TREE else INSTALL_DOCS


class OfflineInstallGuidance(unittest.TestCase):
    def test_bilingual_install_handoff_checks_service_before_account_page(self):
        sources = (
            (SKILL, "**有账号**"),
            (SKILL, "**Own account**"),
            (INSTALL, "**有账号**"),
            (INSTALL, "**Own account**"),
            (INSTALL_DOCS / "zh.md", "**有账号**"),
            (INSTALL_DOCS / "en.md", "**Own account**"),
            (INSTALL, "**绑定成功后不要停下来"),
            (INSTALL, "**Do not finish installation at account binding"),
        )
        delegated_account = (
            ("zh", "**账号是别人开的**", "在账号页"),
            ("en", "**Someone else opened the account**", "on the account page"),
        )
        approval_page = {label: page for _, label, page in delegated_account}
        for lang, label, _ in delegated_account:
            sources += ((SKILL, label), (INSTALL, label), (PUBLIC_INSTALL / f"{lang}.md", label))
            if PRIVATE_TREE:
                source = INSTALL_DOCS / f"{lang}.md"
                sources += ((source, label), (PRODUCT / "site/public/install.md", label))
                if lang == "zh":
                    sources += ((source.with_name("zh.src.md"), label),)
        for path, label in sources:
            with self.subTest(path=path.relative_to(ROOT), branch=label):
                branch = next(line for line in path.read_text(encoding="utf-8").splitlines() if label in line)
                checkpoints = (
                    "`agentj pair --check --json`", "`serve: false`",
                    "`agentj service status`", "`agentj service install`",
                    "`serve: true`", "`route: account`", "`account_url`",
                )
                offset = 0
                for checkpoint in checkpoints:
                    offset = branch.find(checkpoint, offset)
                    self.assertNotEqual(offset, -1, f"{checkpoint} missing or out of order")
                    offset += len(checkpoint)
                if label in approval_page:
                    self.assertGreaterEqual(branch.find(approval_page[label]), offset)
                terminal = branch.split("`agentj pair --check --json`", 1)[0]
                self.assertRegex(terminal, r"Windows.*Ubuntu")
                self.assertIn("PowerShell", terminal)
                self.assertIn("`wsl`", terminal)


if __name__ == "__main__":
    unittest.main()
