"""`agentj data … --members` (members content at double credits) and page-slug libraries: the request carries `members: true`,
the owner confirms the doubled maximum (the paid-query card's shape check accepts exactly that), `get` takes a page name,
members items print their 「会员内容·已扣 N 点」 label, a page-library item prints its page name and date.
Offline: the Dashboard is a fake. Run (in host/): .venv/bin/python -m unittest tests.test_r0094_library_members
"""
import _hermetic  # noqa: F401,I001
import argparse
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import cloud, library  # noqa: E402
from agentj.state import State  # noqa: E402
from test_l1 import _ready  # noqa: E402
from _p541_device import _owner_host, Phone  # noqa: E402
import test_p513_policy  # noqa: E402


class MembersCLI(unittest.TestCase):
    def setUp(self):
        self.proposals = []
        confirm = mock.patch("agentj.action_policy.confirm_cli", side_effect=lambda kind, p, **kw: self.proposals.append(p) or True)
        confirm.start(); self.addCleanup(confirm.stop)
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.st = State(pathlib.Path(self.tmp.name) / "s")
        self.st.init(relay="ws://127.0.0.1:1")
        cloud.write_cloud(self.st, {"api": "http://127.0.0.1:9", "host_id": "h_1", "tenant": {"slug": "acme-co", "name": "Acme"}, "linked_at": 1, "last_seq": 0})

    def run_cli(self, argv, answer):
        seen = []

        def post(url, env, **kw):
            import base64
            seen.append(json.loads(base64.urlsafe_b64decode(env["body"] + "=" * (-len(env["body"]) % 4))))
            return answer
        p = argparse.ArgumentParser(prog="agentj")
        library.add_parser(p.add_subparsers(dest="cmd"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stderr", err):
            code = library.cmd(p.parse_args(["data", *argv]), st=self.st, post=post, out=out)
        return code, out.getvalue(), err.getvalue(), seen

    def test_members_flag_doubles_the_confirmed_maximum(self):
        self.assertEqual(library.price({"op": "search"}), 2)
        self.assertEqual(library.price({"op": "search", "members": True}), 4)
        self.assertEqual(library.price({"op": "get", "members": True}), 2)
        self.assertEqual(library.price({"op": "get", "members": "yes"}), 1)
        ok = (200, {"ok": True, "op": "search", "charged": 4, "balance": 96, "members": "open", "result": {"hits": [
            {"id": 6, "title": "会员集", "access": "members", "snippet": "会员片段", "source_url": "https://example.com/ep6/",
             "members_label": "会员内容·已扣 4 点 / Members content · 4 credits"}]}})
        code, out, _, seen = self.run_cli(["search", "会员", "话题", "--members"], ok)
        self.assertEqual(code, 0)
        self.assertIs(seen[0]["members"], True)
        self.assertEqual(self.proposals[-1]["credits_max"], 4)
        self.assertIn("│ ── 会员内容·已扣 4 点 / Members content · 4 credits", out)
        self.assertIn("出处 source: https://example.com/ep6/", out)
        _, _, _, seen = self.run_cli(["search", "公开 话题"], (200, {"ok": True, "op": "search", "charged": 2, "balance": 94, "result": {"hits": []}}))
        self.assertNotIn("members", seen[0])
        self.assertEqual(self.proposals[-1]["credits_max"], 2)

    def test_get_takes_a_page_name_and_renders_it(self):
        page = {"slug": "concept--佛性", "title": "佛性", "updatedAt": "2026-12-10T00:00:00.000Z", "pageType": "concept", "access": "free",
                "excerpt": "摘要", "body": "正文", "charCount": 2, "source_url": "https://example.com/wiki/x/"}
        code, out, _, seen = self.run_cli(["get", "concept--佛性", "--source", "demo-wiki"], (200, {"ok": True, "op": "get", "charged": 1, "balance": 9, "result": page}))
        self.assertEqual(code, 0)
        self.assertEqual(seen[0]["id"], "concept--佛性")
        self.assertIn("│ ── concept--佛性 · 2026-12-10 · concept", out)
        self.assertIn("│    ┆ 正文", out)
        _, _, _, seen = self.run_cli(["get", "7"], (200, {"ok": True, "op": "get", "charged": 1, "balance": 9, "result": {"id": 7}}))
        self.assertEqual(seen[0]["id"], 7)                                  # a number stays a number (episode ids)

    def test_members_closed_says_how(self):
        code, _, err, _ = self.run_cli(["get", "8"], (403, {"error": "members_closed", "charged": 0, "balance": 90}))
        self.assertEqual(code, library.EXIT_MEMBERS)
        self.assertIn("--members", err)
        self.assertIn("没有扣点数", err)


class MembersCard(unittest.IsolatedAsyncioTestCase):
    async def test_card_shape_accepts_exactly_the_doubled_maximum(self):
        for cmax, shown in ((4, True), (2, False), (5, False)):
            with self.subTest(credits_max=cmax), tempfile.TemporaryDirectory() as d:
                root = pathlib.Path(d); st = State(root / "state"); st.init()
                cfg = {"api": "http://127.0.0.1:9", "host_id": "fixture-host", "tenant": {"slug": "fixture", "name": "Fixture"}, "linked_at": 1, "last_seq": 0}
                cloud.write_cloud(st, cfg)
                h = _owner_host(st, []); ph = Phone(st); _ready(h, ph)
                proposal = {"request": {"op": "search", "text": "fixture query", "source": "fixture-library", "members": True},
                            "destination": {"url": cloud.api_url(st, cfg) + "/v1/host/data", "channel": cloud.channel_of(st),
                                            "host_id": cfg["host_id"], "tenant": cfg["tenant"]},
                            "credits_max": cmax, "currency": "Agent J credits"}
                body = """import json
from agentj import elevate,names
from agentj.state import State
st=State();print(json.dumps(elevate.client_request(st,{'t':'policy_cli','action':'payment','params':PROPOSAL},timeout=3,path=names.elevate_sock(st))))
""".replace("PROPOSAL", repr(proposal))
                _, seen = await test_p513_policy.PaidLibrary.native_call(self, st, h, body)
                self.assertEqual(len(seen) == 1, shown)


if __name__ == "__main__":
    unittest.main()
