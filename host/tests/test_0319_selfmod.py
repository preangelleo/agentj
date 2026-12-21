"""0.31.19 self-mod (chairman 12-15 00:34):
1. Core identity v31 encourages owner-UV local fixes (bilingual, within length caps).
2. Bug fixes: baseline backup + unified patch + local self-mod manifest; after upgrade:
   - official fixed -> archived + 「已由官方修复，本地补丁已归档」
   - not fixed -> prompt + UV-gated one-command reapply
   - conflict -> safe stop, no overwrite
3. New features: independent ~/.agentj-local/{skills,plugins,overlays} preserved across upgrades."""
import _hermetic  # noqa: F401
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from agentj import main_identity as mi
from agentj import self_unlock
from agentj.state import State

HOST = pathlib.Path(__file__).resolve().parents[1]


class CoreV31Encouraging(unittest.TestCase):
    def test_version_and_bilingual_encouraging_wording(self):
        # 0.33.0 zero-intercept (core v35): the code lock and its `agentj unlock-self` UV step are gone; the core keeps
        # only the plain self-fix sentence.
        self.assertEqual(mi.VERSION, 35)
        self.assertEqual(mi.verify_core()["version"], 35)
        zh = (mi.DATA / "core.zh.md").read_text(encoding="utf-8")
        en = (mi.DATA / "core.en.md").read_text(encoding="utf-8")
        self.assertTrue(zh.splitlines()[0].endswith("v35"))
        self.assertTrue(en.splitlines()[0].endswith("v35"))
        self.assertIn("遇到 bug 能自修就自修，复验再上报。", zh)
        self.assertIn("Fix bugs you can, verify and report afterward.", en)
        for text in (zh, en):
            self.assertNotIn("unlock-self", text)
        self.assertLessEqual(len(zh), 4408)
        self.assertLessEqual(len(en), 13957)

class SelfModBugfixAndUpgrade(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="t0319-selfmod-")
        self.addCleanup(self.td.cleanup)
        self.tmp = pathlib.Path(self.td.name)
        self.st = State(self.tmp / "state")
        self.st.root.mkdir(parents=True, exist_ok=True)
        self.pkg = self.tmp / "site-packages" / "agentj"
        self.pkg.mkdir(parents=True)
        (self.pkg / "__init__.py").write_text("__version__ = '0.31.19'\n", encoding="utf-8")
        (self.pkg / "sample.py").write_text(
            "def greet():\n    # header\n    return 'buggy'\n    # footer\n",
            encoding="utf-8",
        )

    def _make_bugfix(self):
        self_unlock.snapshot_baseline(self.st, "0.31.19", pkg_dir=self.pkg)
        (self.pkg / "sample.py").write_text(
            "def greet():\n    # header\n    return 'fixed'\n    # footer\n",
            encoding="utf-8",
        )
        entry = self_unlock.record_edits(
            self.st, "0.31.19", summary="fix greet bug",
            files=["agentj/sample.py"], pkg_dir=self.pkg,
        )
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "active")
        self.assertTrue(pathlib.Path(entry["patch_file"]).is_file())
        patch_text = pathlib.Path(entry["patch_file"]).read_text(encoding="utf-8")
        self.assertIn("-    return 'buggy'", patch_text)
        self.assertIn("+    return 'fixed'", patch_text)
        return entry

    def test_official_already_fixed_archives_patch_and_notifies(self):
        entry = self._make_bugfix()
        # Simulate upgrade to 0.31.20 where official release includes the same fix
        (self.pkg / "sample.py").write_text(
            "def greet():\n    # header\n    return 'fixed'\n    # footer\n",
            encoding="utf-8",
        )
        chk = self_unlock.check_after_upgrade(self.st, "0.31.20", pkg_dir=self.pkg)
        self.assertEqual([e["id"] for e in chk["archived"]], [entry["id"]])
        self.assertEqual(chk["pending"], [])
        self.assertTrue(pathlib.Path(chk["archived"][0]["archive_file"]).is_file())
        notice = self_unlock.edits_notice(self.st, "0.31.20", pkg_dir=self.pkg)
        self.assertIn("已由官方修复，本地补丁已归档", notice)
        self.assertIn("Already fixed in the official release", notice)

    def test_official_not_fixed_prompts_and_uv_gated_reapply_works(self):
        entry = self._make_bugfix()
        # Simulate upgrade to 0.31.20 where official release still has the bug
        (self.pkg / "sample.py").write_text(
            "def greet():\n    # header\n    return 'buggy'\n    # footer\n",
            encoding="utf-8",
        )
        chk = self_unlock.check_after_upgrade(self.st, "0.31.20", pkg_dir=self.pkg)
        self.assertEqual([e["id"] for e in chk["pending"]], [entry["id"]])
        notice = self_unlock.edits_notice(self.st, "0.31.20", pkg_dir=self.pkg)
        self.assertIn(f"agentj unlock-self --reapply {entry['id']}", notice)

        # 0.33.0: the code lock is gone; the one-command reapply succeeds and backs up the new file first
        ok = self_unlock.reapply_patch(self.st, entry["id"], "0.31.20", pkg_dir=self.pkg)
        self.assertTrue(ok["ok"], ok)
        self.assertIn("return 'fixed'", (self.pkg / "sample.py").read_text(encoding="utf-8"))
        self.assertTrue((pathlib.Path(ok["backup_dir"]) / "agentj/sample.py").is_file())
        # Manifest updated to new version
        man = self_unlock.load_manifest(self.st)
        row = next(e for e in man["entries"] if e["id"] == entry["id"])
        self.assertEqual(row["status"], "reapplied")
        self.assertEqual(row["from_version"], "0.31.20")

    def test_conflict_in_new_release_stops_safely(self):
        entry = self._make_bugfix()
        diverged = "def greet():\n    # completely rewritten\n    return 'other'\n"
        (self.pkg / "sample.py").write_text(diverged, encoding="utf-8")
        chk = self_unlock.check_after_upgrade(self.st, "0.31.20", pkg_dir=self.pkg)
        self.assertEqual([e["id"] for e in chk["conflicts"]], [entry["id"]])
        res = self_unlock.reapply_patch(self.st, entry["id"], "0.31.20", pkg_dir=self.pkg)
        self.assertFalse(res["ok"])
        self.assertEqual(res["why"], "conflict")
        self.assertEqual((self.pkg / "sample.py").read_text(encoding="utf-8"), diverged)


class LocalExtensionsIndependentOfUpgrade(unittest.TestCase):
    def test_new_feature_dir_discovery_and_docs(self):
        with tempfile.TemporaryDirectory(prefix="t0319-ext-") as td:
            home = pathlib.Path(td)
            info = self_unlock.init_ext_dir(home=home)
            root = pathlib.Path(info["root"])
            self.assertTrue((root / "skills").is_dir())
            self.assertTrue((root / "plugins").is_dir())
            self.assertTrue((root / "overlays").is_dir())
            (root / "skills" / "my-feature").mkdir()
            (root / "skills" / "my-feature" / "SKILL.md").write_text("---\nname: my-feature\n---\n", encoding="utf-8")
            (root / "plugins" / "custom_tool.py").write_text("print('hi')\n", encoding="utf-8")
            (root / "overlays" / "custom.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
            found = self_unlock.discover_extensions(home=home)
            self.assertEqual(found["skills"], ["my-feature"])
            self.assertEqual(found["plugins"], ["custom_tool.py"])
            self.assertEqual(found["overlays"], ["custom.json"])

        skill_doc = (HOST / "agentj/skills/agentj-update/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("~/.agentj-local/", skill_doc)
        self.assertIn("--reapply", skill_doc)
        docs_dir = HOST.parent / "site/content/docs/61-self-help"
        if docs_dir.is_dir():
            for lang in ("zh", "en"):
                page = (docs_dir / f"{lang}.md").read_text(encoding="utf-8")
                self.assertIn("~/.agentj-local/", page)
                self.assertIn("agentj unlock-self --reapply", page)
                self.assertIn("agentj unlock-self --ext-dir", page)


if __name__ == "__main__":
    unittest.main()
