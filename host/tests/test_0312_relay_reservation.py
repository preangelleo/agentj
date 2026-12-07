"""0.31.2 · gpt-5-mini cutover check (2026-12-07): the AgentsRelay support-bot route must keep a short turn's answer.

The relay bills a fixed prefix of its own on every request — 4,242 tokens for a one-word reply, measured on TensorBook,
M1 and Olares through the shipped route. A short support-bot turn reserved less than that, so Store.settle threw the paid
answer away as provider_exceeded_reservation and the visitor read 'unavailable'. Other providers keep the tight bound.
No real provider is contacted."""
import _hermetic  # noqa: F401
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentj.bots import provider as bp
from agentj.bots.engine import Engine
from agentj.bots.store import BotError, Store

KEY = "relay-reserve-" + "synthetic-value-" * 3
USER = [{"role": "system", "content": "rules"}, {"role": "user", "content": "hi"}]
RELAY_BILL = 4242   # measured 2026-12-07, total tokens for the smallest relay request


class RelayReservation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / "bots")

    def tearDown(self):
        self.s.close(); self.tmp.cleanup()

    def _call(self, base_url, model, name, billed, vendor="agentsrelay"):
        bid = "e" * 32
        self.s.db.execute("INSERT OR REPLACE INTO bots(id,config) VALUES (?,?)", (bid, json.dumps(
            {"slug": "relay-reserve", "provider": {"source": "own"}, "own_model": {"vendor": vendor, "daily_tokens": 200000,
                                                       **({"base_url": base_url, "model": model} if vendor == "other" else {})}})))
        p = bp.Provider(base_url, model, "chat", KEY, name)
        engine = Engine(self.s, "codex", model_call=lambda *a, **k: bp.Result("OK", billed))
        return asyncio.run(engine.call(p, bid, "v" * 32, "r" * 32, USER))

    def test_short_relay_turn_survives_the_relay_prefix(self):
        self.assertEqual(self._call(bp.VENDORS["agentsrelay"][2], bp.RELAY_BOT_MODEL, "agentsrelay", RELAY_BILL).text, "OK")

    def test_relay_address_counts_whatever_the_preset_name(self):
        # a pre-P348 bot ('other' preset) or a backup entry pointed at the relay is billed the same prefix
        self.assertEqual(self._call("https://agentsrelay.net/v1", "gpt-6.1-sol", "own", RELAY_BILL, vendor="other").text, "OK")

    def test_other_providers_keep_the_tight_reservation(self):
        with self.assertRaises(BotError) as e:
            self._call(bp.VENDORS["deepseek"][2], "deepseek-chat", "deepseek", RELAY_BILL, vendor="deepseek")
        self.assertEqual(str(e.exception), "provider_exceeded_reservation")

    def test_lookalike_host_gets_no_extra_room(self):
        with self.assertRaises(BotError):
            self._call("https://agentsrelay.net.example.com/v1", "gpt-6.1-sol", "own", RELAY_BILL, vendor="other")


if __name__ == "__main__":
    unittest.main()
