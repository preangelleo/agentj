"""vr-0334-integ1-1224 (#90 inspection): a resident hook is made and widened in the owner's own turn without a card. No text says
that the owner approves it. Only a rotated secret still has its card."""
import _hermetic  # noqa: F401
from pathlib import Path
import re
import unittest

AJ = Path(__file__).resolve().parents[2]
SHIPPED = ("host/agentj/hook_service.py", "host/agentj/skills/agentj-hooks/SKILL.md",
           "host/agentj/skills/agentj-manual/manual.en.md", "host/agentj/skills/agentj-manual/manual.zh.md")
DOCS = ("docs/CLI.md", "site/cli-data.json", *(f"site/content/docs/{page}/{name}" for page in ("14-manual", "18-cli", "46-webhooks")
                                              for name in ("en.md", "zh.md", "zh.src.md", "zh.override.json")))
HOOK = re.compile(r"常驻|\bresident\b", re.I)
WAITS = re.compile(r"批准|审批|确认卡|approv|owner's card|confirm(?:s|ed)? (?:it )?on (?:the|your) phone", re.I)
NO_CARD = re.compile(r"不用再?批准|不再?发审批卡|(?:without an?|no) (?:approval )?card|hook_approved|\"approved\"|_approval|_approved", re.I)
ROTATE = re.compile(r"rotat|密钥", re.I)


def stale(text: str) -> list[str]:
    return [s.strip()[:160] for s in re.split(r"[。；;|\n]|\\n|\. ", text)
            if HOOK.search(s) and WAITS.search(NO_CARD.sub("", s)) and not ROTATE.search(s)]


class ResidentHookWords(unittest.TestCase):
    def test_no_text_says_the_owner_approves_a_resident_hook(self):
        files = [AJ / f for f in SHIPPED] + [p for f in DOCS if (p := AJ / f).is_file()]
        self.assertEqual({str(p.relative_to(AJ)): bad for p in files if (bad := stale(p.read_text(encoding="utf-8")))}, {})

    def test_the_old_wordings_are_caught(self):
        for old in ("resident 常驻（要主人手机批准）", "改名字 / 目标；放宽常驻要主人批准", "改回明文经过中继（常驻要批准）",
                    "Creating a resident hook sends an approval card to the owner's phone", "常驻的 hook 要你在手机上批准一次",
                    "opening up a resident hook again → the owner's card"):
            self.assertTrue(stale(old), old)


if __name__ == "__main__":
    unittest.main()
