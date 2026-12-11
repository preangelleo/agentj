"""R-0109 R17 (0.31.12, DESIGN-default-agent-1211 §5.2): `agentj agent route` also says where to sign up, in order —
mainland China Ark / Bailian / Kimi; Hong Kong / Macau Antigravity (coming soon) then Kimi; elsewhere Claude Code / Codex /
Antigravity. Measured reach wins over the time zone; every link sits on its entry's hosts; prices older than 60 days
carry "check the official site"."""
import _hermetic  # noqa: F401,I001
import io
import json
import pathlib
import re
import sys
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import ai_route  # noqa: E402

BLOCKED = {"anthropic": "region", "openai": "region", "kimi": "ok"}
UNKNOWN = {"anthropic": "unknown", "openai": "unknown", "kimi": "unknown"}
OK = {"anthropic": "ok", "openai": "ok", "kimi": "ok"}
DAY = 86400
CHECKED = time.mktime(time.strptime("2026-12-11", "%Y-%m-%d"))
BANNED = ("试用", "trial", "Trial", "代理", "VPN", "vpn", "proxy", "DeepSeek", "OpenRouter", "GLM", "Qwen", "千问")


def _res(zone, signals):
    with mock.patch.object(ai_route, "_zone", return_value=zone), mock.patch.object(ai_route, "_locale", return_value=None):
        return ai_route.run(None, environ={}, signals=signals, use_platform=False)


def _ids(res):
    return [it["id"] for it in res["guide"]["items"]]


class Order(unittest.TestCase):
    def test_mainland(self):
        for sig in (BLOCKED, UNKNOWN):
            r = _res("Asia/Shanghai", sig)
            self.assertEqual(r["route"], "kimi")               # decide() unchanged
            self.assertEqual(_ids(r), ["ark", "bailian", "kimi"])
            self.assertEqual(r["guide"]["main"], "ark")

    def test_hong_kong_macau(self):
        for zone in ("Asia/Hong_Kong", "Asia/Macau"):
            for sig in (BLOCKED, UNKNOWN):
                r = _res(zone, sig)
                self.assertEqual(r["route"], "kimi")
                self.assertEqual(_ids(r), ["antigravity", "kimi"])
                self.assertTrue(r["guide"]["items"][0]["soon"])
                self.assertFalse(r["guide"]["items"][1]["soon"])
                self.assertEqual(r["guide"]["main"], "kimi")    # not switchable before R18b

    def test_elsewhere(self):
        for sig in (UNKNOWN, OK):
            r = _res("America/Los_Angeles", sig)
            self.assertEqual(_ids(r), ["claude", "codex", "antigravity"])
            self.assertEqual(r["guide"]["main"], "claude")
            self.assertEqual([it["rank"] for it in r["guide"]["items"]], [1, 2, 3])

    def test_measured_reach_wins(self):
        r = _res("America/Los_Angeles", {"anthropic": "region", "openai": "ok", "kimi": "ok"})
        self.assertEqual(r["route"], "official")
        self.assertEqual(_ids(r), ["codex", "antigravity"])     # a region answer drops Claude Code
        r = _res("Asia/Shanghai", OK)                            # the zone only orders; reach decides
        self.assertEqual(r["route"], "official")
        self.assertEqual(_ids(r), ["claude", "codex"])           # Antigravity does not serve the mainland
        r = _res(None, BLOCKED)                                  # blocked, zone unknown: the mainland order (as before)
        self.assertEqual(_ids(r), ["ark", "bailian", "kimi"])


class Data(unittest.TestCase):
    def test_every_link_on_its_hosts(self):
        seen = set()
        for zone, sig in (("Asia/Shanghai", BLOCKED), ("Asia/Hong_Kong", BLOCKED), ("America/Los_Angeles", UNKNOWN)):
            r = _res(zone, sig)
            for it in r["guide"]["items"]:
                seen.add(it["id"])
                self.assertTrue(it["url"], it["id"])
                text = json.dumps(it, ensure_ascii=False)
                urls = re.findall(r"https?://[^\s\"'`)）|]+", text.replace(json.dumps(it["hosts"]), ""))
                self.assertIn(it["url"], urls)
                for u in urls:
                    p = urllib.parse.urlsplit(u)
                    self.assertEqual(p.scheme, "https", u)
                    self.assertIn(p.hostname, it["hosts"], (it["id"], u))
        self.assertEqual(seen, {"ark", "bailian", "kimi", "antigravity", "claude", "codex"})

    def test_off_host_link_dropped(self):
        g = json.loads(ai_route.DATA.read_text(encoding="utf-8"))
        g["guide"]["items"]["claude"]["url"] = "https://evil.example/pricing"
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "ai_route.json"
            f.write_text(json.dumps(g), encoding="utf-8")
            with mock.patch.object(ai_route, "DATA", f):
                r = _res("America/Los_Angeles", UNKNOWN)
        self.assertNotIn("claude", _ids(r))

    def test_overseas_fields(self):
        items = {it["id"]: it for it in _res("America/Los_Angeles", UNKNOWN)["guide"]["items"]}
        for k in ("claude", "codex", "antigravity"):
            it = items[k]
            self.assertEqual(it["checked"], "2026-12-11")
            for f in ("fit", "price", "login"):
                self.assertTrue(it[f]["zh"] and it[f]["en"], (k, f))
            self.assertTrue(it["cmd"].startswith("curl -fsSL https://"), k)
        self.assertIn("$20", items["claude"]["price"]["en"])
        self.assertIn("$8", items["codex"]["price"]["en"])
        self.assertEqual(items["antigravity"]["name"], "Google Antigravity CLI")

    def test_wording(self):
        for zone, sig in (("Asia/Shanghai", BLOCKED), ("Asia/Hong_Kong", BLOCKED), ("America/Los_Angeles", UNKNOWN)):
            r = _res(zone, sig)
            text = json.dumps(r["guide"], ensure_ascii=False) + "\n".join(ai_route.guide_lines(r, "zh") + ai_route.guide_lines(r, "en"))
            self.assertNotIn("model", json.dumps(r["guide"]))        # sign-up guide: products, never model ids
            for w in BANNED:
                self.assertNotIn(w, text, (zone, w))


class Stale(unittest.TestCase):
    def _items(self, now):
        r = _res("America/Los_Angeles", UNKNOWN)
        return ai_route.guide(r, now=now)["items"], r

    def test_fresh_has_no_note(self):
        items, r = self._items(CHECKED + 60 * DAY - 60)
        for it in items:
            self.assertFalse(it["stale"])
            self.assertNotIn("价格以官网为准", it["price"]["zh"])
            self.assertNotIn("check the official site", it["price"]["en"])

    def test_old_has_note(self):
        items, r = self._items(CHECKED + 61 * DAY)
        for it in items:
            self.assertTrue(it["stale"])
            self.assertIn("价格以官网为准", it["price"]["zh"])
            self.assertIn("check the official site for current prices", it["price"]["en"])
        with mock.patch.object(ai_route.time, "time", return_value=CHECKED + 61 * DAY):
            r = _res("America/Los_Angeles", UNKNOWN)
        self.assertIn("价格以官网为准", ai_route.render(r, "zh"))
        self.assertIn("check the official site for current prices", ai_route.render(r, "en"))

    def test_domestic_prices_follow_their_dates(self):
        r = _res("Asia/Shanghai", BLOCKED)
        items = {it["id"]: it for it in ai_route.guide(r, now=CHECKED)["items"]}
        self.assertEqual(items["ark"]["checked"], ai_route.ark_info()["prices_checked"])
        self.assertIn("49.9", items["ark"]["price"]["zh"])
        self.assertEqual(items["ark"]["stale"],
                         CHECKED - time.mktime(time.strptime(items["ark"]["checked"], "%Y-%m-%d")) > 60 * DAY)


class Json(unittest.TestCase):
    def test_route_json_has_guide(self):
        buf = io.StringIO()
        with mock.patch.object(ai_route, "reach", return_value=BLOCKED), \
                mock.patch.object(ai_route, "_zone", return_value="Asia/Hong_Kong"), \
                mock.patch.object(ai_route, "_locale", return_value=None):
            self.assertEqual(ai_route.main(None, as_json=True, out=buf), 0)
        out = json.loads(buf.getvalue())
        self.assertEqual([it["id"] for it in out["guide"]["items"]], ["antigravity", "kimi"])
        self.assertEqual(out["guide"]["main"], "kimi")
        kimi = out["guide"]["items"][1]
        self.assertEqual(kimi["url"], out["link"]["link"])       # the invite link; its disclosure rides in out["disclosure"]
        if kimi["invite"]:
            self.assertTrue(out["disclosure"])

    def test_render_lists_order(self):
        r = _res("Asia/Hong_Kong", BLOCKED)
        for lang, soon in (("zh", "即将支持"), ("en", "coming soon")):
            text = ai_route.render(r, lang)
            self.assertLess(text.index("Google Antigravity CLI"), text.index("2. Kimi"))
            self.assertIn(soon, text)
            self.assertIn(ai_route.DISCLOSURE[lang], text)


if __name__ == "__main__":
    unittest.main()
