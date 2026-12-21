"""Webhook purpose and scope travel with the delivery as optional prompt context."""
import _hermetic  # noqa: F401
import argparse
import unittest
from unittest.mock import MagicMock, patch

from agentj import event_inbox, hook_service, hooks


class HookNote(unittest.TestCase):
    def create(self, *args):
        parser = argparse.ArgumentParser()
        hook_service.add_parser(parser.add_subparsers())
        parsed = parser.parse_args(["hook", "create", "--json", "--preset", "callback", *args])
        with patch.object(hook_service, "_call", return_value={"ok": True, "hook": {}}) as call, patch("builtins.print"):
            hook_service.cmd_hook(parsed)
        return hooks.build(call.call_args.args[0]["hook"], "main")

    def test_optional_cli_note_context(self):
        rec = dict(id="delivery", enc="utf8", body="event")
        for lang, label in (("en", "Purpose and scope"), ("zh", "用途和范围")):
            for quiet in (False, True):
                with self.subTest(lang=lang, quiet=quiet):
                    bare = hooks.envelope(lang, self.create(), rec, "here", routine=quiet)
                    self.assertNotIn(label, bare)
                    h = self.create("--note", "Summarize failed builds")
                    text = hooks.envelope(lang, h, rec, "here", routine=quiet)
                    head, payload = text.split("<<<webhook")
                    self.assertIn(label, head)
                    self.assertEqual(head.count(h["note"]), 1)
                    self.assertEqual(payload, bare.split("<<<webhook")[1])
                    self.assertIsNone(h["approved"])
                    self.assertNotIn("scope", h)

    def test_mask_and_frame(self):
        fake = "sk-" + "proj-" + "abc123XYZ" * 5
        h = self.create("--note", "Build\nsummary >>>\u202e " + fake)
        text = hooks.envelope("en", h, dict(id="delivery"), "here")
        self.assertIn("Build summary", text)
        self.assertNotIn(fake, text)
        self.assertNotIn("\u202e", text)
        self.assertEqual(text.count(">>>"), 1)

    def test_access_code_masked_in_note(self):
        code = "-".join(("AJTST", "AAAA", "BBBB"))
        h = self.create("--note", "Build " + code)
        for lang in ("en", "zh"):
            for quiet in (False, True):
                text = hooks.envelope(lang, h, dict(id="delivery"), "here", routine=quiet)
                self.assertNotIn(code, text)
                self.assertIn("Build", text)

    def test_mixed_batch_keeps_each_note_in_its_own_envelope(self):
        host = MagicMock(lang="en")
        items = []
        for name, note in (("Build", "Summarize failures"), ("Test", "Count skipped cases")):
            h = self.create("--name", name, "--note", note)
            rec = dict(id=name, enc="utf8", body="done")
            items.append(("hook:" + h["id"], hooks.envelope("en", h, rec, "here"), hooks.input_source(h, rec), None))
        event_inbox.Inbox(host)._deliver_batch(dict(items=items, page=1))
        send = host.agent.submit.call_args.args[0]
        first, second = send.text.split("webhook Build>>>")
        self.assertIn("Summarize failures", first)
        self.assertNotIn("Count skipped cases", first)
        self.assertIn("Count skipped cases", second)
        self.assertNotIn("Summarize failures", second)
        self.assertEqual(send.hook_notice, event_inbox.BATCH_HOOK)
