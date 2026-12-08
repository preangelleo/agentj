"""0313-open ruling 2, as decided by the chairman: a plaza package that asks for a secret gets NO fingerprint (UV) card.

董事长 2026-12-07 19:57 决定（经贾维斯）：广场包要密钥不弹 Face ID，安全放在广场审核 —
「只要他都是正常的业务逻辑……就不要谈这个指纹了」. The owner is not made to take responsibility by scanning a fingerprint:
the plaza review owns that risk. So `agentj plaza` keeps its one ordinary signed card (no passkey_required) whether or
not the package is granted a secret, and uv_list.required has no plaza clause (byte-equivalent to main 65cf4f100b).
Kept from security r2 A-1, UV-independent: plaza_perms.excess() never cuts a secret off the card's item list — the
owner always sees the secret on the card, even past 40 tools + network.
Synthetic phone + real Host.ask; fake HOME (market_fixtures / _hermetic); no network, no user packages.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
from unittest import mock

import test_plaza_host_install as hi
from agentj import market, plaza_host, plaza_perms, uv_list

SECRET = {"requires": {"harness": ["codex", "claude_code"], "env": [
    {"name": "DEMO_TOKEN", "required": False, "secret": True, "description_zh": "合成", "how_to_get": "example.com"}]},
    "permissions": {"tools": ["WebFetch"], "secrets": ["DEMO_TOKEN"]}}
SECRET_ITEM = {"kind": "secret", "name": "DEMO_TOKEN"}


class Inventory(hi.HostRequest):
    for _n in [n for n in dir(hi.HostRequest) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def shown(self):
        return json.loads(self.cards()[-1]["summary"].split("\n", 1)[1])

    def test_uv_list_names_no_plaza_grant(self):
        tool = {"kind": "tool", "name": "WebFetch"}
        for inp in ({}, {"items": [tool]}, {"items": [tool, SECRET_ITEM]}, {"items": [tool], "secret_grant": True}):
            self.assertFalse(uv_list.required(plaza_perms.CARD_TOOL, inp), inp)
        self.assertFalse([e for e in uv_list.entries() if "plaza" in e["command"]])

    def test_ordinary_package_keeps_the_plain_signed_card(self):
        self.package()
        res, _ = self.run_host(self.req())
        self.assertEqual(res["rc"], 0, res)
        self.assertEqual(len(self.cards()), 1)
        self.assertNotIn("passkey_required", self.cards()[-1])

    def test_secret_scope_plain_signed_tap_installs(self):
        self.package(**SECRET)
        res, _ = self.run_host(self.req())
        self.assertEqual(res["rc"], 0, res)
        self.assertEqual(len(self.cards()), 1)
        self.assertNotIn("passkey_required", self.cards()[-1])
        self.assertIn(SECRET_ITEM, self.shown()["items"])
        self.assertNotIn("secret_grant", self.shown())
        self.assertTrue(self.installed())
        rec, = market.read_installed(self.st)
        self.assertEqual(rec["permissions"]["secrets"], ["DEMO_TOKEN"])
        self.assertEqual(rec["perm_grant"]["device"], self.phone.did)

    def test_cli_card_with_a_secret_item_is_plain(self):
        req = {"cmd": "plaza_perm", "name": "demo-flow", "version": "1.2.0", "sha256": "c" * 64,
               "items": [SECRET_ITEM], "under": False}
        res = asyncio.run(self.framed(plaza_perms.serve_card, req))
        self.assertEqual(len(self.cards()), 1)
        self.assertNotIn("passkey_required", self.cards()[-1])
        self.assertEqual((res["ok"], res["why"]), (False, "timeout"))

    def test_group_secret_beyond_the_display_limit_gets_no_uv(self):
        infos = [dict(name="synthetic", version="1.0.0", sha256="a" * 64, digest="b" * 64, target="/tmp/synthetic",
                      certified=False, publisher={"fp": None},
                      extra=[{"kind": "tool", "name": "WebFetch"}] * plaza_perms.MAX_ITEMS + [{"kind": "secret", "name": "X_TOKEN"}])]
        asked = []

        async def ask(tool, inp, **kw):
            asked.append((tool, inp))
            return {"behavior": "deny", "reason": "timeout"}
        with mock.patch.object(self.host, "ask", new=ask), \
             mock.patch.object(plaza_perms, "group_card_text", return_value="synthetic group"):
            asyncio.run(self.framed(lambda host, _r: plaza_host._card(host, infos, True, [], {"gated": False}, None, None, False), {}))
        (tool, inp), = asked
        self.assertNotIn("secret_grant", inp)
        self.assertFalse(uv_list.required(tool, inp))

    # security r2 A-1, kept UV-independent: excess() capped the list at MAX_ITEMS with secrets last, so 40 tools + network
    # pushed the secret off the card while installed.json kept it as approved. The secret now always stays listed.
    WIDE = {"requires": SECRET["requires"],
            "permissions": {"tools": ["Tool%02d" % n for n in range(40)], "network": True, "secrets": ["DEMO_TOKEN"]}}

    def test_secret_past_forty_tools_is_still_on_the_card_host_path(self):
        self.package(**self.WIDE)
        res, _ = self.run_host(self.req())
        items = self.shown()["items"]
        self.assertEqual(len(items), plaza_perms.MAX_ITEMS)
        self.assertEqual(items[-1], SECRET_ITEM)
        self.assertNotIn("passkey_required", self.cards()[-1])
        self.assertEqual(res["rc"], 0, res)                              # plain signed tap installs
        self.assertEqual(market.read_installed(self.st)[0]["permissions"]["secrets"], ["DEMO_TOKEN"])

    def test_secret_past_forty_tools_is_still_on_the_card_cli_path(self):
        self.package(**self.WIDE)
        rc, text = self.install_flow("allow")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.requests[-1]["items"]), plaza_perms.MAX_ITEMS)
        self.assertEqual(self.requests[-1]["items"][-1], SECRET_ITEM)
        self.assertNotIn("passkey_required", self.cards()[-1])
        self.assertEqual(rc, 0, text)

    def test_excess_never_cuts_a_secret(self):
        decl = {"tools": ["Tool%02d" % n for n in range(40)], "network": True, "exec": True, "secrets": ["A_KEY", "B_KEY"]}
        out = plaza_perms.excess(decl, None)
        self.assertEqual(len(out), plaza_perms.MAX_ITEMS)
        self.assertEqual(out[-2:], [{"kind": "secret", "name": "A_KEY"}, {"kind": "secret", "name": "B_KEY"}])
        small = {"tools": ["WebFetch"], "network": True, "exec": False, "secrets": ["A_KEY"]}
        self.assertEqual(plaza_perms.excess(small, None), [{"kind": "tool", "name": "WebFetch"},
                         {"kind": "network", "name": "network"}, {"kind": "secret", "name": "A_KEY"}], "order unchanged")
        self.assertEqual(plaza_perms.excess(decl, None, {"secrets": ["A_KEY"]})[-1:], [{"kind": "secret", "name": "B_KEY"}])
        self.assertEqual(plaza_perms.excess(decl, plaza_perms.ALL), [], "full access unchanged (chairman: no re-ask)")


if __name__ == "__main__":
    import unittest
    unittest.main()
