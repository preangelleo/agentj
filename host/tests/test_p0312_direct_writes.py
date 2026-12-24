"""Prevent new, unreviewed conversation-feed writers.

The baseline is a closed inventory of existing call shapes, not approval of legacy
writers. Removing a writer is allowed; adding or changing one requires a reviewed
exception in agentjarvis/ARCHITECTURE.md and an explicit inventory update.
"""
from __future__ import annotations

import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, call

from agentj import local_service_notice as entry

ROOT = Path(__file__).resolve().parents[1] / "agentj"
ALLOW = Path(__file__).with_name("p0312_direct_writes_allowlist.json")
WRITERS = frozenset({"hist_add", "agent_notice", "local_notice", "channel_notice", "task_notice", "_send_legacy"})


def is_writer(node):
    fn = node.func
    name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
    return (name in WRITERS
            or name == "add" and isinstance(fn, ast.Attribute)
            and isinstance(fn.value, ast.Attribute) and fn.value.attr == "hist"
            or name == "emit" and node.args and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "agent_notice"
            or name == "_remember" and node.args and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "notice")


def inventory():
    found = {}
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        hits = Counter()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not is_writer(node):
                continue
            shape = ast.dump(node, annotate_fields=True, include_attributes=False)
            hits[hashlib.sha256(shape.encode()).hexdigest()[:20]] += 1
        if hits:
            found[str(path.relative_to(ROOT))] = hits
    return found


class DirectWriteAllowlist(unittest.TestCase):
    def test_no_unreviewed_direct_message_writer(self):
        expected = json.loads(ALLOW.read_text(encoding="utf-8"))
        additions = {}
        for path, hits in inventory().items():
            for fingerprint, count in hits.items():
                previous = expected.get(path, {}).get(fingerprint, 0)
                if count > previous:
                    additions.setdefault(path, {})[fingerprint] = count - previous
        self.assertFalse(additions, f"New direct message writers need a documented exception: {additions}")

    def test_inventory_detects_new_writer(self):
        sample = ast.parse("host.agent_notice('new background message')")
        shape = ast.dump(sample.body[0].value, annotate_fields=True, include_attributes=False)
        fingerprint = hashlib.sha256(shape.encode()).hexdigest()[:20]
        self.assertNotIn(fingerprint, json.loads(ALLOW.read_text(encoding="utf-8")).get("serve.py", {}))


def calls(names):
    """(file, enclosing function, name, node) of every call to one of `names`, by attribute or bare name."""
    for path in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def walk(node, where):
            for child in ast.iter_child_nodes(node):
                inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
                if isinstance(child, ast.Call):
                    fn = child.func
                    name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
                    if name in names:
                        yield str(path.relative_to(ROOT)), inside, name, child
                yield from walk(child, inside)

        yield from walk(tree, "")


class ControlledEntry(unittest.TestCase):
    """The host-composed entry (local_service_notice.open_page / host_notice) must not become a way round the inventory."""

    def test_each_kind_is_fixed_and_has_one_caller(self):
        seen = {"open_page": [], "host_notice": []}
        for path, where, name, node in calls(set(seen)):
            kind = node.args[1] if len(node.args) > 1 else None
            self.assertIsInstance(kind, ast.Constant, f"{path}:{node.lineno} must name its kind literally")
            seen[name].append((kind.value, path, where))
        # A new kind, or a second place using an existing one, is a new writer: review it before changing this.
        self.assertEqual(sorted(seen["open_page"]), [
            ("attachment_retry", "attachment_delivery.py", "__init__"),
            ("busy_wait", "busy.py", "notify_queue"),
            ("card_rewrite", "reply_cards.py", "__init__"),
            ("owner_file", "owner_channel.py", "notify")])
        self.assertEqual(sorted(seen["host_notice"]), [
            ("attachment_failed", "attachment_delivery.py", "finish"),
            ("folder_wait", "mac_folders.py", "check"),
            ("order_unread", "busy_registration.py", "_hold")])
        self.assertEqual({k for k, *_ in seen["open_page"]}, set(entry.PAGES))
        self.assertEqual({k for k, *_ in seen["host_notice"]}, set(entry.NOTICES))

    def test_only_the_entry_reaches_the_unlisted_host_method(self):
        self.assertEqual(sorted((p, w) for p, w, *_ in calls({"system_notice"})),
                         [("local_service_notice.py", "host_notice"), ("serve.py", "local_notice")])
        for path in sorted(ROOT.rglob("*.py")):
            if path.name != "local_service_notice.py":
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"local_service_notice\._|\bsn\._(?:write|reserve)\b")

    def test_unknown_kind_writes_nothing(self):
        host = Mock()
        for write in (entry.open_page, entry.host_notice):
            with self.assertRaises(KeyError):
                write(host, "local_service", "text")
        self.assertEqual(host.mock_calls, [])

    def test_pages_keep_the_shape_they_had_as_direct_writes(self):
        host = Mock()
        entry.open_page(host, "attachment_retry")
        entry.open_page(host, "busy_wait", "w")
        entry.open_page(host, "owner_file", "f")
        self.assertEqual(host.mock_calls, [
            call.hist_add({"k": "agent", "text": ""}, "", "open"),
            call.hist_add({"k": "agent", "via": "auto", "name": "agentj", "text": "w"}, "", "open"),
            call.hist_add({"k": "agent", "via": "auto", "name": "Agent J", "text": "f"}, "", "open")])


if __name__ == "__main__":
    unittest.main()
