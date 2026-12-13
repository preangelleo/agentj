"""0.31.15 · code:deepseek-1017-unify-0315 — DeepSeek defaults and preset lists point at V4.1-Flash-1017.

Evidence (read-only, the deepseek-1017 audit of 2026-12-12, experimental/deepseek-1017-audit/runs/): the official
`GET /models` lists only `deepseek-flash` and `deepseek-v4-pro` (`deepseek-chat` is a deprecated alias); OpenRouter's
`deepseek/deepseek-chat` is V3 while `deepseek/deepseek-v4.1-flash-1017` answers; Ark answers `deepseek-v4-1-flash-261017`
and its short `deepseek-v4-flash` is still 0731. Only newly written presets / defaults change: a model the owner already
saved (a bot's own_model, an OpenCode provider block) is left as it is. Fake HOME and XDG dirs, no network."""
import _hermetic  # noqa: F401
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agentj import ark, bailian, opencode_provider as op  # noqa: E402
from agentj.bots import provider as bp  # noqa: E402
from agentj.bots.store import config  # noqa: E402

REAL_HOME = _hermetic._REAL_HOME                  # the passwd entry, not $HOME


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        fake = {"HOME": str(t / "home"), "XDG_CONFIG_HOME": str(t / ".config"), "XDG_DATA_HOME": str(t / ".data"),
                "XDG_STATE_HOME": str(t / ".state"), "XDG_CACHE_HOME": str(t / ".cache"), "AGENTJ_STATE_DIR": str(t / "state")}
        p = mock.patch.dict("os.environ", fake)
        p.start()
        self.addCleanup(p.stop)
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), REAL_HOME)
        self.env = {"XDG_CONFIG_HOME": fake["XDG_CONFIG_HOME"]}
        self.file = Path(op.config_file(self.env))
        self.assertTrue(str(self.file).startswith(self.tmp.name))
        s = mock.patch("agentj.service.env_file", lambda name: "/svc/agentj.env")
        s.start()
        self.addCleanup(s.stop)

    def saved(self, vendor, model=None):
        own = {"vendor": vendor, "daily_tokens": 100, **({"model": model} if model else {})}
        return config({"slug": "ds-" + vendor, "provider": {"source": "own"}, "own_model": own})["own_model"]["model"]

    def owner_block(self, pid, models):
        mine = {"npm": "@ai-sdk/openai-compatible", "options": {"apiKey": "{env:MINE}"}, "models": {m: {} for m in models}}
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps({"provider": {pid: mine}}))
        return mine


class BotDefaults(Home):
    def test_deepseek_bot_default_is_deepseek_flash(self):
        self.assertEqual(bp.VENDORS["deepseek"][4], "deepseek-flash")
        self.assertEqual(next(v["model"] for v in bp.vendors_public() if v["id"] == "deepseek"), "deepseek-flash")
        self.assertEqual(self.saved("deepseek"), "deepseek-flash")
        self.assertEqual(self.saved("deepseek", "deepseek-chat"), "deepseek-chat")       # the owner's saved model stays
        self.assertEqual(bp.vendor_route("deepseek", "deepseek-chat")[0], "deepseek-chat")

    def test_openrouter_bot_default_is_pinned_1017(self):
        self.assertEqual(bp.VENDORS["openrouter"][4], "deepseek/deepseek-v4.1-flash-1017")
        self.assertEqual(next(v["model"] for v in bp.vendors_public() if v["id"] == "openrouter"),
                         "deepseek/deepseek-v4.1-flash-1017")
        self.assertEqual(self.saved("openrouter"), "deepseek/deepseek-v4.1-flash-1017")
        self.assertEqual(self.saved("openrouter", "deepseek/deepseek-chat"), "deepseek/deepseek-chat")
        self.assertEqual(bp.vendor_route("openrouter", "deepseek/deepseek-chat")[0], "deepseek/deepseek-chat")


class PresetLists(Home):
    def test_ark_payg_261017_and_plans_drop_v4_flash(self):
        payg = ark.plan_data("payg")["block"]["models"]
        self.assertIn("deepseek-v4-1-flash-261017", payg)
        self.assertIn("261017", payg["deepseek-v4-1-flash-261017"]["name"])
        self.assertFalse([m for m in payg if "260910" in m])
        for plan in ("coding", "agent"):
            ms = ark.plan_data(plan)["block"]["models"]
            self.assertIn("deepseek-v4.1-flash", ms, plan)
            self.assertNotIn("deepseek-v4-flash", ms, plan)                              # Ark's short id = 0731
        r = ark.install(environ=self.env, plan="payg")
        self.assertIn("ark-api/deepseek-v4-1-flash-261017", r["models"])
        written = json.loads(self.file.read_text())["provider"]["ark-api"]["models"]
        self.assertIn("deepseek-v4-1-flash-261017", written)
        self.assertNotIn("deepseek-v4-1-flash-260910", written)
        mine = self.owner_block("ark-coding-plan", ["deepseek-v4-flash"])
        self.assertTrue(ark.install(environ=self.env, plan="coding")["kept"])
        self.assertEqual(json.loads(self.file.read_text())["provider"]["ark-coding-plan"], mine)

    def test_bailian_drops_v4_flash_0731(self):
        ms = bailian.plan("token-plan")["block"]["models"]
        self.assertIn("deepseek-v4.1-flash", ms)
        self.assertNotIn("deepseek-v4-flash-0731", ms)
        r = bailian.install(environ=self.env)
        self.assertNotIn("bailian-token-plan-personal/deepseek-v4-flash-0731", r["models"])
        self.assertNotIn("deepseek-v4-flash-0731", json.loads(self.file.read_text())["provider"]["bailian-token-plan-personal"]["models"])
        mine = self.owner_block("bailian-token-plan-personal", ["deepseek-v4-flash-0731"])
        self.assertTrue(bailian.install(environ=self.env)["kept"])
        self.assertEqual(json.loads(self.file.read_text())["provider"]["bailian-token-plan-personal"], mine)


if __name__ == "__main__":
    unittest.main()
