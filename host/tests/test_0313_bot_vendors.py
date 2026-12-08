"""0.31.3 · code:0313-bot-vendors — an owner's support bot can run on every pay-as-you-go provider the website lists.

Chairman 2026-12-07 14:3x: 「这个客服应该尽可能支持更多的 API，不光是 Open AI，也要支持 Claude、Gemini、Open Router…然后豆包、
Kimi、千问……官网列出过的这些都支持」. OpenAI direct is back, Google Gemini (AI Studio's OpenAI-compatible endpoint) is new.
Each preset is driven through the real resolve_bot → invoke path against a protocol-level fake of its API: endpoint path,
auth header, body shape (thinking off), answer and usage parsing. The website's bots pages must name every preset.
No real provider is contacted; HOME / XDG are fake (_hermetic + tmp dirs)."""
import _hermetic  # noqa: F401
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from agentj.bots import provider as bp
from agentj.bots.store import BotError, Store

KEY = "bot-vendors-" + "synthetic-value-" * 3
AJ = Path(bp.__file__).resolve().parents[3]
MESSAGES = [{"role": "system", "content": "You answer questions about the shop."}, {"role": "user", "content": "营业到几点？"}]

# Every provider named on agentj.app (home / pricing / models / bots pages) that sells pay-as-you-go API access → preset id.
WEBSITE = {"Volcano Ark / Doubao": "ark", "Alibaba Bailian / Qwen": "dashscope", "DeepSeek": "deepseek",
           "Kimi / Moonshot": "moonshot", "Zhipu GLM": "zhipu", "MiniMax": "minimax", "OpenRouter": "openrouter",
           "AgentsRelay": "agentsrelay", "OpenAI": "openai", "Anthropic / Claude": "anthropic", "Google Gemini": "gemini",
           "Tianyi Cloud TokenHub": "tianyi", "TeleAI": "teleai"}


def answer(api, text="我们营业到晚上九点。"):
    if api == "anthropic":
        return {"content": [{"type": "text", "text": text}], "usage": {"input_tokens": 40, "output_tokens": 9}}
    if api == "responses":
        return {"output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
                "usage": {"input_tokens": 40, "output_tokens": 9}}
    return {"choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 9, "total_tokens": 49}}


class EveryPreset(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / "bots")

    def tearDown(self):
        self.s.close(); self.tmp.cleanup()

    def call(self, vendor, model=None):
        bid = hashlib.md5(vendor.encode()).hexdigest()
        own = {"vendor": vendor, "daily_tokens": 100000, **({"model": model} if model else {})}
        from agentj.bots.store import config
        saved = config({"slug": "shop-" + vendor, "title": "Shop", "provider": {"source": "own"}, "own_model": own})
        self.s.db.execute("INSERT OR REPLACE INTO bots(id,config) VALUES (?,?)", (bid, json.dumps(saved)))
        from agentj.provider_profiles import atomic
        atomic(self.s.secrets(bid) / bp.VENDORS[vendor][5], KEY.encode())
        p = bp.resolve_bot(self.s, bid, "codex")
        sent = []

        def transport(url, method, body, headers, **kw):
            sent.append((url, method, body, headers))
            return answer(p.api)
        r = bp.invoke(p, MESSAGES, transport=transport)
        self.assertEqual(len(sent), 1)
        self.assertNotIn(KEY, repr(p)); self.assertNotIn(KEY, json.dumps(p.public()))
        return p, r, sent[0]

    def test_presets_cover_the_website(self):
        self.assertEqual(sorted(set(WEBSITE.values())), sorted(bp.VENDORS))
        names = [v[5] for v in bp.VENDORS.values()]
        self.assertEqual(len(names), len(set(names)))                     # each provider keeps its own key name
        for vendor, v in bp.VENDORS.items():
            self.assertTrue(v[2].startswith("https://") and v[6].startswith("https://"), vendor)
            self.assertFalse(bp.coding_plan(v[2]), vendor)                 # presets are pay-as-you-go addresses
        ids = [v["id"] for v in bp.vendors_public()]                        # what the phone's /bots list shows
        self.assertEqual(ids, list(bp.VENDORS))
        self.assertLessEqual(len(ids), 30)                                  # bots.js keeps the first 30

    def test_every_preset_speaks_its_protocol(self):
        for vendor, v in bp.VENDORS.items():
            with self.subTest(vendor=vendor):
                p, r, (url, method, body, headers) = self.call(vendor)
                self.assertEqual(r.text, "我们营业到晚上九点。")
                self.assertEqual(r.usage, 49)
                self.assertEqual(method, "POST")
                self.assertEqual(body["model"], v[4])
                if v[3] == "anthropic":
                    self.assertEqual(url, v[2] + "/messages")
                    self.assertEqual(headers["x-api-key"], KEY); self.assertNotIn("Authorization", headers)
                    self.assertEqual(body["system"], "You answer questions about the shop.")
                elif v[3] == "responses":
                    self.assertEqual(url, v[2] + "/responses")
                    self.assertEqual(headers["Authorization"], "Bearer " + KEY)
                    self.assertIs(body["store"], False)
                else:
                    self.assertEqual(url, v[2] + "/chat/completions")
                    self.assertEqual(headers["Authorization"], "Bearer " + KEY)
                    self.assertEqual(body["messages"], MESSAGES)

    def test_gemini_preset(self):
        p, r, (url, _, body, headers) = self.call("gemini")
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(body["model"], "gemini-3.5-flash-lite")
        self.assertEqual(body["reasoning_effort"], "minimal")             # Gemini 3 cannot turn thinking off
        self.assertNotIn("enable_thinking", body); self.assertNotIn("reasoning", body); self.assertNotIn("thinking", body)
        self.assertEqual(bp.vendor_key({"vendor": "gemini"}), "BOT_GEMINI_API_KEY")
        self.assertIn("aistudio.google.com", bp.vendor_card({"vendor": "gemini"}))
        p, _, (_, _, body, _) = self.call("gemini", "gemini-3.8-flash")    # the owner may pick another Gemini model
        self.assertEqual(body["model"], "gemini-3.8-flash")

    def test_openai_preset_is_back_with_its_route(self):
        p, r, (url, _, body, _) = self.call("openai")
        self.assertEqual(url, "https://api.openai.com/v1/responses")
        self.assertEqual((body["model"], body["reasoning"]), ("gpt-6.1-terra", {"effort": "none"}))
        for saved in ("gpt-5-mini", "gpt-5-mini-2025-08-07"):
            self.assertEqual(bp.vendor_route("openai", saved), ("gpt-6.1-terra", "responses"))
        self.assertEqual(bp.vendor_route("openai", "gpt-4.1-mini"), ("gpt-4.1-mini", "chat"))
        p, r, (url, _, body, _) = self.call("openai", "gpt-4.1-mini")
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertNotIn("reasoning", body)

    def test_thinking_off_field_per_provider(self):
        # Ark ignores enable_thinking (live 2026-12-07: 477 reasoning tokens on a one-line reply); its own field is thinking.type
        want = {"ark": ("thinking", {"type": "disabled"}), "deepseek": ("thinking", {"type": "disabled"}),
                "dashscope": ("enable_thinking", False), "openrouter": ("reasoning", {"enabled": False}),
                "gemini": ("reasoning_effort", "minimal"), "openai": ("reasoning", {"effort": "none"})}
        for vendor, (field, value) in want.items():
            with self.subTest(vendor=vendor):
                body = self.call(vendor)[2][2]
                self.assertEqual(body[field], value)
        self.assertNotIn("enable_thinking", self.call("ark")[2][2])

    def test_defaults_taken_offline_move_to_todays_default(self):
        # 2026-12-07 provider model pages: these preset defaults are offline; saved bots run on the current default
        for vendor, gone in (("ark", "doubao-seed-1-6-flash-250828"), ("minimax", "MiniMax-M2"), ("agentsrelay", "gpt-5-mini"), ("openai", "gpt-5-mini-2025-08-07")):
            with self.subTest(vendor=vendor):
                self.assertEqual(bp.vendor_route(vendor, gone)[0], bp.VENDORS[vendor][4])
                self.assertEqual(self.call(vendor, gone)[2][2]["model"], bp.VENDORS[vendor][4])
        self.assertEqual(bp.VENDORS["ark"][4], "doubao-seed-2-0-mini-260428")
        self.assertEqual(bp.vendor_route("ark", "doubao-seed-2-1-lite-260915"), ("doubao-seed-2-1-lite-260915", "chat"))
        self.assertEqual(bp.vendor_route("dashscope", "qwen-flash"), ("qwen-flash", "chat"))   # legacy but still served
        # security review 12-07: Moonshot's successor default is its flagship — a saved Kimi model is never moved up silently
        self.assertEqual(bp.vendor_route("moonshot", "kimi-k2-turbo-preview"), ("kimi-k2-turbo-preview", "chat"))
        self.assertEqual(self.call("moonshot", "kimi-k2-turbo-preview")[2][2]["model"], "kimi-k2-turbo-preview")

    def test_backup_entries_resolve_for_every_preset(self):
        bid = "e" * 32
        self.s.db.execute("INSERT INTO bots(id,config) VALUES (?,?)", (bid, json.dumps(
            {"slug": "chain", "provider": {"source": "own"}, "own_model": {"vendor": "agentsrelay", "daily_tokens": 100}})))
        from agentj.provider_profiles import atomic
        for vendor, v in bp.VENDORS.items():
            with self.subTest(vendor=vendor):
                with self.assertRaises(BotError) as e:                     # no key yet: asks for that provider's key
                    bp.resolve_backup(self.s, bid, {"vendor": vendor, "model": v[4]})
                self.assertEqual(str(e.exception), "key_provider_required")
                atomic(self.s.secrets(bid) / v[5], KEY.encode())
                p = bp.resolve_backup(self.s, bid, {"vendor": vendor, "model": v[4]})
                self.assertEqual((p.base_url, p.name), (v[2], vendor))

    def test_website_bots_pages_name_every_preset(self):
        docs = AJ / "site" / "content" / "docs"
        en = (docs / "21-bots" / "en.md").read_text(encoding="utf-8")
        zh = (docs / "21-bots" / "zh.md").read_text(encoding="utf-8")
        for word in ("Volcano Ark", "Bailian", "DeepSeek", "Kimi", "Zhipu", "MiniMax", "OpenRouter", "AgentsRelay",
                     "OpenAI", "Anthropic", "Gemini", "Tianyi", "TeleAI"):
            self.assertIn(word, en)
        for word in ("火山方舟", "百炼", "DeepSeek", "Kimi", "智谱", "MiniMax", "OpenRouter", "AgentsRelay",
                     "OpenAI", "Anthropic", "Gemini", "天翼"):
            self.assertIn(word, zh)
        self.assertNotIn("no longer offered", en)


if __name__ == "__main__":
    unittest.main()
