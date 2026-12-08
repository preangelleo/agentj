"""Upgrade failures explain what happened and offer a host upgrade guide."""
import _hermetic  # noqa: F401
import unittest
from unittest.mock import patch

from agentj import auto_update, phone_update, upgrade_diag
from test_p551_confirm_levels import Base


class FailureCopy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Base()
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.host = self.base.host

    def test_nightly_missing_file_copy(self):
        rec = {
            "result": "failed", "from": auto_update.__version__, "reason": "download_failed",
            "exception_type": "FileNotFoundError", "subreason": "internal_error",
            "step": "download", "failure_stage": "download", "detail": "PRIVATE_PATH",
        }
        for lang, words in (("zh", "找不到准备升级所需的文件或工具"),
                            ("en", "a file or tool needed to prepare the upgrade was missing")):
            with self.subTest(lang=lang):
                msg = auto_update.notice(rec, lang)
                self.assertIn(words, msg)
                for internal in ("download_failed", "internal_error", "FileNotFoundError", "PRIVATE_PATH",
                                 "修复连接", "Repair connection", "网络", "network"):
                    self.assertNotIn(internal, msg)
                auto_update.write(self.host.st, {"result": rec, "notice_pending": True})
                self.assertEqual(auto_update.take_notice(self.host.st, lang, with_repair=True),
                                 (msg, "upgrade_guide"))

    def test_phone_package_download_failure_copy(self):
        rec = {"result": "failed", "reason": "download_failed", "exception_type": "TimeoutError",
               "step": "download", "failure_stage": "download"}
        for lang, words in (("zh", "下载安装包超时"), ("en", "the release download timed out")):
            with self.subTest(lang=lang):
                msg = phone_update.text(rec, lang)
                self.assertIn(words, msg)
                self.assertIn(upgrade_diag.UPGRADE_REPAIR_GUIDE, msg)
                self.assertNotRegex(msg, r"修复连接|Repair connection|TimeoutError|download_failed")

    async def test_live_phone_launch_failure_uses_guide_action(self):
        for lang, words in (("zh", "找不到启动升级所需的文件或工具"),
                            ("en", "could not find a file or tool needed to start the upgrade")):
            self.host.lang = lang
            with self.subTest(lang=lang), patch("agentj.update.market_managed", return_value=False), \
                    patch("agentj.update.check", return_value={"status": "newer"}), \
                    patch("agentj.phone_update.launch", side_effect=FileNotFoundError("PRIVATE_PATH")):
                await self.host.phone_upgrade(None, None)
                turn = self.host.hist.get(self.host.hist.meta()["last"])
                msg = turn["reply"]["text"]
                self.assertIn(words, msg)
                self.assertIn(upgrade_diag.UPGRADE_REPAIR_GUIDE, msg)
                self.assertNotRegex(msg, r"重新连上后|host reconnects|PRIVATE_PATH")
                self.assertEqual(turn["card"]["repair"], "upgrade_guide")
                self.assertNotIn("open", turn["card"])
