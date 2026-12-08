"""0.31.3 · support bots on AgentsRelay, and the owner's free choice of provider.

Chairman 2026-12-07 10:2x: 「客服以后只走 AgentsRelay」; 14:3x clarified that this binds Agent J's own customer service only,
not what owners pick for their own bots (code:0313-bot-vendors restores the OpenAI direct preset, adds Gemini). Kept here:
a bot on AgentsRelay answers with no OpenAI key anywhere, a failing AgentsRelay call is reported to the owner and only the
owner's own next chain entry is tried, and Agent J's own support desk / help window never call OpenAI direct.
No real provider is contacted; HOME / XDG are fake (_hermetic + tmp dirs)."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agentj.bots import provider as bp
from agentj.bots.engine import Engine
from agentj.bots.store import BotError, Store

BOTS = Path(bp.__file__).resolve().parent
KEY = "relay-only-" + "synthetic-value-" * 3
USER = [{"role": "system", "content": "You answer questions about the shop."}, {"role": "user", "content": "营业到几点？"}]
LEGACY_OWN = {"vendor": "openai", "base_url": "https://api.openai.com/v1", "api": "responses", "model": "gpt-6.1-terra",
              "daily_tokens": 200000}   # exactly what 0.31.0–0.31.2 saved for the OpenAI preset


def relay_answer(text="我们营业到晚上九点。"):
    return {"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 4242}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / "bots")
        self.seen = []
        self.alerts = []

    def tearDown(self):
        self.s.close(); self.tmp.cleanup()

    def bot(self, own, chain=(), bid="a" * 32):
        self.s.db.execute("INSERT OR REPLACE INTO bots(id,config) VALUES (?,?)", (bid, json.dumps(
            {"slug": "relay-only", "title": "Shop", "provider": {"source": "own", "chain": list(chain)}, "own_model": own})))
        return bid

    def key(self, bid, name):
        from agentj.provider_profiles import atomic
        atomic(self.s.secrets(bid) / name, KEY.encode())

    def transport(self, fail_relay=False):
        def send(url, method, body, headers, **kw):
            self.seen.append(url)
            if fail_relay and "agentsrelay" in url:
                raise OSError("relay down")
            if "agentsrelay.net" in url:
                return relay_answer()
            if url == "https://api.openai.com/v1/responses":   # only ever as the owner's own chosen route
                return {"output": [{"type": "message", "content": [{"type": "output_text", "text": "OpenAI answer"}]}],
                        "usage": {"input_tokens": 30, "output_tokens": 5}}
            raise AssertionError("unexpected upstream " + url)
        return send

    def generate(self, bid, fail_relay=False):
        send = self.transport(fail_relay)
        engine = Engine(self.s, "codex", model_call=lambda p, m, t, mo: bp.invoke(p, m, t, mo, transport=send),
                        alert=lambda b, code: self.alerts.append((b, code)))
        return asyncio.run(engine.generate_call(self.s.get(bid), bid, "v" * 32, "r" * 32, USER, None))


class NoOpenAIDirect(Base):
    def test_support_bot_answers_with_no_openai_key(self):
        # The user journey: an owner's support bot on AgentsRelay, no OpenAI key in the environment or the bot's secrets.
        bid = self.bot({"vendor": "agentsrelay", "daily_tokens": 200000})
        self.key(bid, "BOT_AGENTSRELAY_API_KEY")
        clean = {k: v for k, v in os.environ.items() if "OPENAI" not in k.upper()}
        with mock.patch.dict(os.environ, clean, clear=True):
            r = self.generate(bid)
        self.assertEqual(r.text, "我们营业到晚上九点。")
        self.assertEqual(self.seen, ["https://agentsrelay.net/v1/chat/completions"])
        self.assertFalse(any(p.name.startswith("BOT_OPENAI") for p in self.s.secrets(bid).iterdir()))
        self.assertEqual(self.alerts, [])

    def test_preset_list_offers_openai_and_gemini_again(self):
        ids = [v["id"] for v in bp.vendors_public()]
        self.assertIn("openai", ids); self.assertIn("gemini", ids)
        self.assertFalse(hasattr(bp, "RETIRED_VENDORS"))
        # the relay's saved retired ids (both spellings) run on its current default
        for saved in ("gpt-5-mini", "gpt-5-mini-2025-08-07", None):
            self.assertEqual(bp.vendor_route("agentsrelay", saved), (bp.RELAY_BOT_MODEL, "chat"))

    def test_agent_j_own_desks_never_call_openai_direct(self):
        # gate: Agent J's own customer service (support desk, public help window) stays off OpenAI direct
        aj = BOTS.parents[2]
        named = [aj / "support" / "support_desk.py", aj / "support" / "help-runner" / "server.py",
                 aj / "support" / "help-runner" / "opencode-entry.sh", aj / "dashboard" / "src" / "help_models.ts"]
        for f in named:   # a move must not turn this gate silently green
            self.assertTrue(f.is_file(), f)
        files = {*named, *(f for f in (aj / "support").rglob("*") if f.is_file() and not f.name.startswith("test_"))}
        self.assertGreater(len(files), 20)
        for f in sorted(files):
            text = f.read_bytes().decode("utf-8", "replace")
            self.assertNotIn("api.openai.com", text, f)
            self.assertNotIn("OPENAI_API_KEY", text, f)


class OwnerChosenOpenAI(Base):
    def test_saved_openai_bot_answers_on_openai_again(self):
        bid = self.bot(dict(LEGACY_OWN))
        self.key(bid, "BOT_OPENAI_API_KEY")
        self.assertEqual(self.generate(bid).text, "OpenAI answer")
        self.assertEqual(self.seen, ["https://api.openai.com/v1/responses"])
        self.assertEqual(self.alerts, [])

    def test_relay_down_tries_the_owners_openai_backup_and_tells_the_owner(self):
        bid = self.bot({"vendor": "agentsrelay", "daily_tokens": 200000}, chain=[{"vendor": "openai", "model": "gpt-5-mini"}])
        self.key(bid, "BOT_AGENTSRELAY_API_KEY"); self.key(bid, "BOT_OPENAI_API_KEY")
        self.assertEqual(self.generate(bid, fail_relay=True).text, "OpenAI answer")
        self.assertEqual(self.seen, ["https://agentsrelay.net/v1/chat/completions", "https://api.openai.com/v1/responses"])
        self.assertEqual(self.alerts, [(bid, "relay_unavailable")])
        events = [r[0] for r in self.s.db.execute("SELECT outcome FROM activity WHERE bot=? AND kind='provider_alert'", (bid,))]
        self.assertEqual(events, ["relay_unavailable"])

    def test_relay_down_without_backup_fails_plainly(self):
        bid = self.bot({"vendor": "agentsrelay", "daily_tokens": 200000})
        self.key(bid, "BOT_AGENTSRELAY_API_KEY")
        with self.assertRaises(BotError) as e:
            self.generate(bid, fail_relay=True)
        self.assertEqual(str(e.exception), "model_unavailable")
        self.assertEqual(self.seen, ["https://agentsrelay.net/v1/chat/completions"])
        self.assertEqual(self.alerts, [(bid, "relay_unavailable")])


class OwnerSide(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from agentj.bots.owner import Manager
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name) / "state"; root.mkdir()
        self.notes = []
        self.el = SimpleNamespace(request=mock.AsyncMock(return_value={"result": "saved"}))
        host = SimpleNamespace(st=SimpleNamespace(root=root, perm_dir=root / "perm"), channel="p0313", elevate=self.el, agent=None,
                               agent_cfg={"kind": "codex"}, agent_notice=lambda text, **k: self.notes.append(text))
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name + "/config"}); self.env.start()
        self.m = Manager(host); self.s = self.m.state()

    async def asyncTearDown(self):
        self.s.close(); self.env.stop(); self.tmp.cleanup()

    async def refused(self, req):
        with self.assertRaises(BotError) as e:
            await self.m.write(req)
        return str(e.exception)

    async def test_owner_can_create_openai_and_gemini_bots_and_get_their_key_cards(self):
        ids = [v["id"] for v in self.m.read({"op": "list"})["vendors"]]
        self.assertIn("openai", ids); self.assertIn("gemini", ids)
        for vendor, url, name in (("openai", "https://api.openai.com/v1", "BOT_OPENAI_API_KEY"),
                                  ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "BOT_GEMINI_API_KEY")):
            await self.m.write({"op": "create", "config": {"slug": "shop-" + vendor, "provider": {"source": "own"},
                                                          "own_model": {"vendor": vendor, "daily_tokens": 100}}})
            bid = next(b["id"] for b in self.s.listing() if b["slug"] == "shop-" + vendor)
            self.assertEqual(self.s.get(bid)["own_model"]["base_url"], url)
            self.assertEqual((await self.m.write({"op": "model_key", "id": bid}))["name"], name)
        # either may also be a backup entry with its own key card
        await self.m.write({"op": "create", "config": {"slug": "shop-chain", "provider": {"source": "own",
                           "chain": [{"vendor": "openai", "model": "gpt-5-mini"}, {"vendor": "gemini", "model": "gemini-3.5-flash-lite"}]},
                           "own_model": {"vendor": "agentsrelay", "daily_tokens": 100}}})
        bid = next(b["id"] for b in self.s.listing() if b["slug"] == "shop-chain")
        for vendor, name in (("openai", "BOT_OPENAI_API_KEY"), ("gemini", "BOT_GEMINI_API_KEY")):
            self.assertEqual((await self.m.write({"op": "model_key", "id": bid, "vendor": vendor}))["name"], name)
        self.assertEqual(self.el.request.await_count, 4)

    async def test_owner_alert_is_plain_and_rate_limited(self):
        bid = "c" * 32
        self.s.db.execute("INSERT INTO bots(id,config) VALUES (?,?)", (bid, json.dumps(
            {"slug": "alerts", "title": "Shop", "provider": {"source": "own"}, "own_model": dict(LEGACY_OWN)})))
        self.assertTrue(self.m.alert(bid, "relay_unavailable"))
        self.assertFalse(self.m.alert(bid, "relay_unavailable"))       # same problem within 6 h: once
        self.assertFalse(self.m.alert(bid, "vendor_retired"))          # 0.31.3 bot-vendors: no retired preset, no such notice
        self.assertFalse(self.m.alert(bid, "unknown_code"))
        self.assertEqual(len(self.notes), 1)
        self.assertIn("AgentsRelay", self.notes[0]); self.assertNotIn("OpenAI", self.notes[0])
        for note in self.notes:   # P128: one language per notice
            self.assertNotIn(" / ", note); self.assertNotRegex(note, r"[A-Za-z]{4,} [a-z]{3,} [a-z]{3,}")
        self.s.db.execute("UPDATE activity SET created=created-21601 WHERE kind='provider_alert_sent'")
        self.m.host.lang = "en"
        self.assertTrue(self.m.alert(bid, "relay_unavailable"))
        self.assertIn("AgentsRelay", self.notes[-1])
        self.assertNotRegex(self.notes[-1], r"[一-鿿]")

    def test_unknown_backup_vendor_is_invalid_not_retired(self):
        bid = "d" * 32
        self.s.db.execute("INSERT INTO bots(id,config) VALUES (?,?)", (bid, json.dumps(
            {"slug": "unknown", "provider": {"source": "own"}, "own_model": {"vendor": "agentsrelay", "daily_tokens": 100}})))
        with self.assertRaises(BotError) as e:
            bp.resolve_backup(self.s, bid, {"vendor": "no-such-vendor", "model": "m"})
        self.assertEqual(str(e.exception), "invalid_provider")


if __name__ == "__main__":
    unittest.main()
