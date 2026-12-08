"""0313 offline hint: the pairing guide checks the service before it sends anyone to the account page.

Chairman 12-07: a friend's Windows seat showed 「离线」 with 「添加遥控器」 greyed out, while her own Agent had already told her
to go to the account page and add a remote. `agentj pair --check` asked serve for its status, got no answer and treated that
as "not known" — so it still answered `route: account`. Now:
- no serve answers the check → `serve: false`, `why: "service"`, never `route: account`; the text says what `agentj pair`
  itself says without serve (SERVE_NOT_RUNNING: `agentj service install`, check with `agentj service status`) and offers no
  account page — zh and en both say `install` now (zh said `start`);
- a busy serve is a running serve (`serve: true`), and a serve that answers keeps the old routes;
- the agentj-pair skill puts the service check before the route switch.
pairprep is unchanged: P118 core had 97 B left on main, so the check reuses the sentence already in the wheel.
"""
import _hermetic  # noqa: F401,I001
import argparse
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
HOST = HERE.parent
sys.path.insert(0, str(HOST))

from agentj import cli, cloud, names  # noqa: E402
from agentj.state import State  # noqa: E402
from test_p127_pair import LINK, FakeServe  # noqa: E402

STATUS, INSTALL = "agentj service status", "agentj service install"


class OfflineHint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-0313oh-", dir="/tmp")
        self.st = State(pathlib.Path(self.tmp.name) / "s")
        self.st.init()
        cloud.write_cloud(self.st, LINK)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, json_out=True):
        out = io.StringIO()
        a = argparse.Namespace(no_qr=True, link=False, check=True, json=json_out)
        with patch.object(cli, "State", return_value=self.st), contextlib.redirect_stdout(out):
            cli.cmd_pair(a)
        return json.loads(out.getvalue()) if json_out else out.getvalue()

    def test_no_serve_is_service_first_never_the_account_route(self):
        c = self.check()
        self.assertEqual((c["serve"], c["why"]), (False, "service"))
        self.assertNotEqual(c["route"], "account")
        self.assertFalse(c["account"])
        text = self.check(json_out=False)
        self.assertEqual(text.strip(), cli.SERVE_NOT_RUNNING)
        for s in (STATUS, INSTALL):
            self.assertIn(s, text)
        for s in ("添加遥控器", "Add a remote", cloud.app_url(self.st)):
            self.assertNotIn(s, text, "no account page while the service is down")

    def test_serve_not_running_says_install_in_both_languages(self):
        zh, en = cli.SERVE_NOT_RUNNING.split("/ Agent J", 1)
        for half in (zh, en):
            self.assertIn(INSTALL, half)
            self.assertIn(STATUS, half)
        self.assertNotIn("agentj service start", cli.SERVE_NOT_RUNNING)

    def test_running_serve_keeps_the_account_route(self):
        fs = FakeServe(self.st, relay_up=True)
        try:
            c = self.check()
        finally:
            fs.close()
        self.assertEqual((c["serve"], c["route"], c["why"]), (True, "account", None))

    def test_running_serve_without_relay_says_offline_not_service(self):
        fs = FakeServe(self.st, relay_up=False)
        try:
            c = self.check()
        finally:
            fs.close()
        self.assertEqual((c["serve"], c["why"]), (True, "offline"))
        self.assertNotEqual(c["route"], "account")

    def test_busy_serve_is_running(self):
        with patch.object(names, "ctl_call", side_effect=names.ServeBusy()):
            c = self.check()
        self.assertTrue(c["serve"])
        self.assertNotEqual(c["why"], "service")

    def test_skill_checks_the_service_before_the_account_page(self):
        skill = (HOST / "agentj/skills/agentj-pair/SKILL.md").read_text(encoding="utf-8")
        step3 = skill[skill.index("3. Before any pairing step"):skill.index("\n4. ")]
        self.assertIn("serve: false", step3)
        self.assertLess(step3.index("serve: false"), step3.index(STATUS))
        self.assertLess(step3.index(STATUS), step3.index(INSTALL))
        self.assertLess(step3.index(INSTALL), step3.index("account page"))
        self.assertLess(step3.index(INSTALL), step3.index("Its `route`"), "service before the route switch")


if __name__ == "__main__":
    unittest.main()
