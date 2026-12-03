"""P0389 (paid ticket st_Pu-w7, 2026-12-03): China Telecom 天翼 AI as a model service — the customer's three scenarios.

- harness switch / writing: `agentj provider add tianyi` (no --base-url) declares the official OpenAI-compatible TokenHub
  address in OpenCode's config with the key as a NAME ({env:TIANYI_API_KEY}); the secret card verifies it read-only against
  <base>/models; the OpenCode environment Agent J starts reads that name from the service key file;
- customer-service bot: 「主人自带模型 key」 lists 天翼 AI with its own BOT_ key, a chat-completions call goes to the
  official address with a Bearer header; the 编程 Token Plan address is refused for bots (coding tools only);
- the phone's 「模型和 API Key」 page lists both names, so the key is only ever pasted on the phone's secret card.
Fake HOME / XDG dirs, no network, no real keys."""
import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import shlex
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import harness, keys, opencode_provider as ocp, provider_runtime  # noqa: E402
from agentj.bots import provider as bp  # noqa: E402
from agentj.bots.store import BotError, config  # noqa: E402

TOKENHUB = "https://ai.ctaigw.cn/v1"
TELEAI = "https://api-maas.teleai.com.cn/v1"


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.xdg = root / "config"
        self.env_file = root / "agentj.env"
        patch = mock.patch.dict(os.environ, {"HOME": str(root / "home"), "XDG_CONFIG_HOME": str(self.xdg)})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)
        svc = mock.patch("agentj.service.env_file", return_value=str(self.env_file))
        svc.start()
        self.addCleanup(svc.stop)

    def opencode_config(self):
        return json.loads((self.xdg / "opencode" / "opencode.json").read_text())


class OpenCodePreset(Isolated):
    def test_add_tianyi_without_base_url_uses_the_official_address(self):
        r = ocp.add("tianyi", None, [])
        block = self.opencode_config()["provider"]["tianyi"]
        self.assertEqual(block["npm"], "@ai-sdk/openai-compatible")
        self.assertEqual(block["options"], {"baseURL": TOKENHUB, "apiKey": "{env:TIANYI_API_KEY}"})
        self.assertEqual(list(block["models"]), ["GLM-5"])
        self.assertEqual(r["models"], ["tianyi/GLM-5"])
        self.assertEqual(r["key_env"], "TIANYI_API_KEY")
        card = shlex.split(r["next"][0])
        self.assertEqual(card[card.index("--name") + 1], "TIANYI_API_KEY")
        self.assertEqual(card[card.index("--verify-url") + 1], TOKENHUB + "/models")
        self.assertEqual(card[card.index("--verify-header") + 1], "Authorization: Bearer {value}")
        self.assertEqual(card[card.index("--dest") + 1], f"env:{self.env_file}#TIANYI_API_KEY")
        self.assertIn("ctyun.cn", card[card.index("--purpose") + 1])
        self.assertIn("--model tianyi/GLM-5", r["next"][1])

    def test_owner_model_and_address_win_and_merge(self):
        ocp.add("tianyi", None, [])
        ocp.add("tianyi", None, ["DeepSeek-V3.2-Standard"])
        self.assertEqual(sorted(self.opencode_config()["provider"]["tianyi"]["models"]), ["DeepSeek-V3.2-Standard", "GLM-5"])
        r = ocp.add("myrelay", "https://relay.example/v1", ["m1"])     # any other compatible service: unchanged
        self.assertIn("--verify-url https://relay.example/v1/models", r["next"][0])
        own = ocp.add("tianyi", "https://ai.ctaigw.cn/coding/v1", ["GLM-5.2"])   # owner's own address: generic card
        self.assertEqual(self.opencode_config()["provider"]["tianyi"]["options"]["baseURL"], "https://ai.ctaigw.cn/coding/v1")
        self.assertIn("tianyi 模型服务的 key", own["next"][0])
        ocp.add("tianyi", None, ["GLM-5.1"])   # preset without --base-url keeps the owner's address (security note N3)
        self.assertEqual(self.opencode_config()["provider"]["tianyi"]["options"]["baseURL"], "https://ai.ctaigw.cn/coding/v1")

    def test_teleai_card_skips_the_unverified_model_list(self):
        r = ocp.add("teleai", None, [])
        b = self.opencode_config()["provider"]["teleai"]
        self.assertEqual(b["options"], {"baseURL": TELEAI, "apiKey": "{env:TELEAI_API_KEY}"})
        self.assertEqual(list(b["models"]), ["TeleChat3-438B-A24B"])
        self.assertNotIn("--verify-url", r["next"][0])
        self.assertIn("--name TELEAI_API_KEY", r["next"][0])

    def test_anthropic_shape_or_unknown_id_still_needs_a_base_url(self):
        with self.assertRaises(ocp.ProviderError):
            ocp.add("tianyi", None, [], api="anthropic")
        with self.assertRaises(ocp.ProviderError):
            ocp.add("nobody", None, ["m"])

    def test_cli_dry_run(self):
        out = []
        a = SimpleNamespace(action="add", id="tianyi", base_url=None, model=None, api="openai", name=None, key_env=None,
                            dry_run=True, vision=None, max_output=None, context=None, json=True)
        with mock.patch("builtins.print", lambda *x, **k: out.append(" ".join(map(str, x)))):
            self.assertEqual(ocp.cmd(a), 0)
        r = json.loads(out[-1])
        self.assertEqual((r["ok"], r["written"], r["models"]), (True, False, ["tianyi/GLM-5"]))
        a.id = "myrelay"
        with mock.patch("builtins.print", lambda *x, **k: out.append(" ".join(map(str, x)))):
            self.assertEqual(ocp.cmd(a), 2)

    def test_harness_switch_scenario_model_routes_and_key_reaches_opencode(self):
        ocp.add("tianyi", None, [])
        providers = {p["provider"] for p in ocp.listing()}
        self.assertEqual(ocp.validate_model("tianyi/GLM-5", providers), ("tianyi", "GLM-5"))
        self.env_file.write_text("TIANYI_API_KEY=validation-value\nOTHER_SECRET=x\n")
        with mock.patch.object(provider_runtime, "env_path", return_value=str(self.env_file)):
            env = provider_runtime.fresh_environment({}, extra=harness.OPENCODE_KEY_ENV)
        self.assertEqual(env.get("TIANYI_API_KEY"), "validation-value")
        self.assertNotIn("OTHER_SECRET", env)


class PhoneKeysAndBots(unittest.TestCase):
    def test_key_names_are_on_the_phone_page_and_in_the_service_list(self):
        for pid in ocp.KNOWN:
            name = ocp.key_env(pid)
            with self.subTest(pid=pid):
                self.assertIn(name, keys.CATALOG_NAMES)
                self.assertIn(name, harness.OPENCODE_KEY_ENV)
                self.assertNotIn(pid, ocp.RESERVED)
                self.assertTrue(ocp.KNOWN[pid]["base_url"].startswith("https://"))
                self.assertLessEqual(len(ocp.KNOWN[pid]["name"]), 60)
        self.assertEqual(keys._purpose(SimpleNamespace(lang="zh"), "TIANYI_API_KEY"), "天翼云 TokenHub · 天翼 AI API Key")

    def test_bot_vendors(self):
        for vid, base, key in (("tianyi", TOKENHUB, "BOT_TIANYI_API_KEY"), ("teleai", TELEAI, "BOT_TELEAI_API_KEY")):
            with self.subTest(vid=vid):
                v = bp.VENDORS[vid]
                self.assertEqual((v[2], v[3], v[5]), (base, "chat", key))
                self.assertFalse(bp.coding_plan(v[2]))
                self.assertLessEqual(len(bp.vendor_card({"vendor": vid})), 300)
                self.assertIn(vid, {x["id"] for x in bp.vendors_public()})
                c = config({"slug": "p0389-" + vid, "provider": {"source": "own"},
                            "own_model": {"vendor": vid, "base_url": "https://evil.example/v1", "daily_tokens": 100}})
                self.assertEqual((c["own_model"]["base_url"], c["own_model"]["model"]), (base, v[4]))

    def test_tianyi_coding_plan_is_never_a_bot(self):
        for url in ("https://ai.ctaigw.cn/coding/v1", "https://ai.ctaigw.cn/coding"):
            self.assertTrue(bp.coding_plan(url))
        self.assertFalse(bp.coding_plan(TOKENHUB))

    def test_support_bot_and_writing_call_shape(self):
        seen = []

        def transport(url, method, body, headers, timeout):
            seen.append((url, method, body, headers))
            return {"choices": [{"message": {"content": "您好，已收到。"}}], "usage": {"total_tokens": 12}}

        p = bp._valid(TOKENHUB, "DeepSeek-V3-0324", "chat", "validation-value", "tianyi")
        r = bp.invoke(p, [{"role": "system", "content": "你是客服"}, {"role": "user", "content": "写一段开场白"}],
                      transport=transport)
        self.assertEqual(r.text, "您好，已收到。")
        url, method, body, headers = seen[0]
        self.assertEqual((url, method), (TOKENHUB + "/chat/completions", "POST"))
        self.assertEqual(headers, {"Authorization": "Bearer validation-value"})
        self.assertEqual(set(body), {"model", "messages", "max_tokens"})   # no vendor-specific thinking switch
        self.assertNotIn("validation-value", repr(p))
        with self.assertRaises(BotError):
            bp._valid("http://ai.ctaigw.cn/v1", "GLM-5", "chat", "k", "tianyi")


if __name__ == "__main__":
    unittest.main()
