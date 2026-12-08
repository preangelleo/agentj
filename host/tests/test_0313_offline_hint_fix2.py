"""Pairing preflight must direct a stopped service back to the host."""
import _hermetic  # noqa: F401,I001
import argparse
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from agentj import cli, cloud, main_identity
from test_p127_pair import Base, FakeServe


class PairServicePreflight(Base):
    def check(self, *, json_out):
        args = argparse.Namespace(check=True, json=json_out)
        out = io.StringIO()
        with patch.object(cli, "State", return_value=self.st), contextlib.redirect_stdout(out):
            cli.cmd_pair(args)
        return json.loads(out.getvalue()) if json_out else out.getvalue()

    def test_stopped_service_suppresses_account_url(self):
        self.bind()
        result = self.check(json_out=True)
        self.assertEqual((result["serve"], result["why"]), (False, "service"))
        self.assertFalse(result["account"])
        self.assertNotEqual(result["route"], "account")
        self.assertIsNone(result["account_url"])

    def test_stopped_service_guides_status_then_install_in_both_languages(self):
        self.bind()
        result = self.check(json_out=False)
        zh, en = result.split("/ Agent J", 1)
        for message in (zh, en):
            self.assertLess(message.index("agentj service status"), message.index("agentj service install"))
            self.assertNotIn(cloud.app_url(self.st), message)

    def test_running_service_keeps_account_url(self):
        self.bind()
        serve = FakeServe(self.st)
        self.addCleanup(serve.close)
        result = self.check(json_out=True)
        self.assertEqual((result["serve"], result["route"], result["account"]), (True, "account", True))
        self.assertEqual(result["account_url"], cloud.app_url(self.st))


class PairIdentityGuidance(unittest.TestCase):
    def test_bilingual_identity_gates_account_page_on_running_service_and_route(self):
        guards = {
            "zh": ("serve: false 按 agentj-pair 第 3 步恢复服务后重查", "只有 serve: true 且 route: account 才开账号页"),
            "en": ("For serve: false, follow agentj-pair step 3 to recover the service, then recheck",
                   "Open the account page only with serve: true and route: account"),
        }
        for lang, (recover, allow) in guards.items():
            with self.subTest(lang=lang):
                guidance = main_identity.PAIRING_LINE[lang]
                self.assertIn(guidance, main_identity.prompt({"language": lang}, harness="claude"))
                self.assertIn(recover, guidance)
                self.assertIn(allow, guidance)
                self.assertIn("Ubuntu/WSL", guidance)
                self.assertLess(guidance.index("agentj pair --check --json"), guidance.index(recover))
                self.assertLess(guidance.index(recover), guidance.index(allow))
                self.assertLess(guidance.index(allow), guidance.index("account_url"))
                self.assertNotIn("配对页用账号页", guidance)
                self.assertNotIn("Pairing page: the account page", guidance)
