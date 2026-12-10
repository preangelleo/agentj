"""R-0085: heartbeat edits are scoped to the queued beat, outside the cached prefix."""
import _hermetic  # noqa: F401
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import agent_opencode, heartbeat, main_identity, provenance


class ScopedPromptInjection(unittest.TestCase):
    def test_bilingual_heartbeat_scope_keeps_identity_bytes_stable(self):
        for lang, scope in (("zh", "仅本次心跳"), ("en", "this heartbeat only")):
            with self.subTest(lang=lang), tempfile.TemporaryDirectory() as work:
                path = Path(work) / "heartbeat.md"
                cfg = {"language": lang, "dir": work, "instructions": "Standing owner preference."}
                with patch.object(heartbeat, "prompt_path", return_value=path):
                    identity = main_identity.prompt(cfg).encode()
                    heartbeat.write_prompt("old scheduled checks", path)
                    old, old_digest = heartbeat.read_prompt(path)
                    first = heartbeat.message(lang, old, old_digest, True, 30)
                    heartbeat.write_prompt("new scheduled checks", path)
                    new, new_digest = heartbeat.read_prompt(path)
                    second = heartbeat.message(lang, new, new_digest, True, 30)
                    short = heartbeat.message(lang, new, new_digest, False, 30)
                    send = heartbeat.HeartbeatSend(1, second, "heartbeat:test", new_digest)
                    self.assertEqual(send.source, provenance.system())
                    self.assertNotIn(old, send.text)
                    self.assertIn(new, send.text)
                    self.assertNotIn(new, short)
                    self.assertNotEqual(old_digest, new_digest)
                    self.assertEqual(main_identity.prompt(cfg).encode(), identity)

                    # OpenCode v1 sends a system field on each request. New
                    # heartbeat text changes only the appended turn input.
                    earlier = agent_opencode.turn_body(first, cfg, True)
                    later = agent_opencode.turn_body(send.text, cfg, True)
                    self.assertEqual(earlier["system"].encode(), identity)
                    self.assertEqual(later["system"].encode(), identity)
                    self.assertEqual(earlier["parts"][1], later["parts"][1])
                    self.assertNotEqual(earlier["parts"][0], later["parts"][0])
                    self.assertIn(scope, send.text)
                    self.assertIn(scope, short)

    def test_hidden_reminder_is_scoped_and_outside_identity(self):
        for lang, scope in (("zh", "本轮"), ("en", "per-turn")):
            with self.subTest(lang=lang):
                cfg = {"language": lang}
                reminder = main_identity.turn_reminder(cfg)
                self.assertIn(scope, reminder)
                self.assertNotIn(reminder, main_identity.prompt(cfg))
