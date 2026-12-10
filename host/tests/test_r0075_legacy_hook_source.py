"""Legacy Webhook history retains its message when the rule cannot be identified."""
import _hermetic  # noqa: F401,I001
import unittest

from agentj import hooks


class LegacyHookSource(unittest.TestCase):
    def test_missing_and_invalid_rule_ids_keep_the_legacy_display(self):
        sources = (
            {"name": "Deploy"},
            {"name": "Deploy", "id": None},
            {"name": "Deploy", "id": 42},
            {"name": "Deploy", "id": "invalid-rule-id"},
            {"name": "Deploy", "id": "not/valid".ljust(22, "x")},
        )
        record = {"enc": "utf8", "body": "Build report delivered", "id": "d123456789abc"}
        expected = {"k": "agent", "via": "hook", "name": "Deploy", "text": "Build report delivered"}
        for source in sources:
            with self.subTest(rule_id=source.get("id")):
                self.assertEqual(hooks.input_source(source, record), expected)
