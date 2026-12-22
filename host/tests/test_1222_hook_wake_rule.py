"""vr-cloud-hook-action-filter-1222: a hook's wake rule. A verified delivery outside the rule is logged as skipped and wakes
nobody; anything unclear, and every hook without a rule, behaves as before."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import argparse
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from agentj import event_inbox, hook_service, hooks
from test_p366_hooks import FakeOrders, meta_for, run, svc

GITHUB = {"preset": "github", "life": "ttl", "wake": {"field": "action", "values": ["opened", "ready_for_review", "closed"]}}


def event(action, n=1):
    return json.dumps({"action": action, "number": n}).encode()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.host, self.s = svc(self.tmp)

    def make(self, spec, s=None):
        s = s or self.s
        res = run(s.cli({"t": "create", "hook": spec}))
        self.assertTrue(res["ok"], res)
        return s.store.get(res["hook"]["id"])

    def post(self, h, body, s=None):
        s = s or self.s
        hd, tok = hooks.sign_test(h, s.store.keys(h["id"])[0], body)
        return run(s.handle(meta_for(h, hd, tok), body))

    def results(self, h):
        return sorted(d["result"] for d in run(self.s.cli({"t": "logs", "id": h["id"]}))["deliveries"])

    def assert_asleep(self):
        self.assertEqual((self.host.agent.sent, self.host.pages, self.host.pushed, self.host.notices), ([], [], [], []))


class WakeRule(Base):
    def test_listed_actions_wake_and_the_rest_are_logged_only(self):
        h = self.make(GITHUB)
        for a in ("edited", "labeled", "synchronize", "Opened"):
            self.assertEqual(self.post(h, event(a)), (200, {"ok": True, "skipped": True}), a)
        self.assert_asleep()
        self.assertEqual(self.results(h), ["skipped"] * 4)
        self.assertEqual(self.s.store.get(h["id"])["last"]["result"], "skipped")
        for i, a in enumerate(("opened", "ready_for_review", "closed"), 1):
            self.assertEqual(self.post(h, event(a)), (200, {"ok": True}), a)
            self.assertEqual(len(self.host.agent.sent), i)
        self.assertEqual(self.results(h), ["ok"] * 3 + ["skipped"] * 4)

    def test_missing_field_and_unreadable_bodies_wake(self):
        for body in (b'{"ref":"refs/heads/main"}', b"", b"not json", b"\xff\xfe\x00", b"[1]", b'"labeled"', b"null",
                     b"payload=%7B%22action%22%3A%22labeled%22%7D", b'{"action":null}', b'{"action":""}', b'{"action":["labeled"]}',
                     b'{"action":{"a":1}}', b'{"nested":{"action":"labeled"}}'):
            with self.subTest(body=body[:40]):
                host, s = svc(tempfile.mkdtemp(dir=self.tmp))
                h = self.make(GITHUB, s)
                self.assertEqual(self.post(h, body, s), (200, {"ok": True}))
                self.assertEqual(len(host.agent.sent), 1)
                self.assertEqual(s.store.deliveries(h["id"])[0]["result"], "ok")

    def test_without_a_rule_nothing_changes(self):
        h = self.make({"preset": "github", "life": "ttl"})
        self.assertNotIn("wake", h)
        self.assertNotIn("wake", self.s.view(h))
        self.assertEqual(self.post(h, event("labeled")), (200, {"ok": True}))
        self.assertEqual(len(self.host.agent.sent), 1)
        row = self.s.store.deliveries(h["id"])[0]
        self.assertEqual(set(row), {"id", "hook", "at", "method", "bytes", "result", "triage"})
        self.assertNotIn("skip", self.s.store.delivery(row["id"]))
        self.assertIn("收到的投递都会转给 Agent。", hooks.card_text(h, "u"))
        self.assertIn("Every delivery goes to your Agent.", hooks.card_text(h, "u", "en"))

    def test_the_signature_is_checked_first_and_a_replay_stays_a_duplicate(self):
        h = self.make(GITHUB)
        for a in ("labeled", "opened"):
            body = event(a)
            hd, _ = hooks.sign_test(h, hooks.new_secret(), body)
            with patch.object(hooks, "wake_skip", side_effect=AssertionError("read before the signature")):
                self.assertEqual(run(self.s.handle(meta_for(h, hd), body))[0], 401)
        self.assertEqual(self.results(h), ["refused signature"] * 2)
        self.assertEqual(self.post(h, event("labeled"))[1].get("skipped"), True)
        self.assertEqual(self.post(h, event("labeled"))[1], {"ok": True, "duplicate": True})
        self.assert_asleep()

    def test_every_target_stays_quiet(self):
        oid = "o20261222-120000-abcd"
        orders = FakeOrders({oid: {"max": 1, "life": ["once"]}})
        self.s.orders = orders
        for target in ("main", "owner", "wait", "order:" + oid, "bot:" + "a" * 32):
            with self.subTest(target=target):
                h = self.make({**GITHUB, "target": target})
                self.assertTrue(self.post(h, event("labeled"))[1].get("skipped"))
                self.assert_asleep()
                self.assertEqual(orders.inbox, [])
                self.assertNotIn(h["id"], self.s.queues)      # nothing for `agentj hook wait`

    def test_a_skipped_delivery_does_not_start_a_sleeping_main_agent(self):
        self.host.agent.readiness = lambda: {"ready": False}
        self.host.agent.wake = AsyncMock(return_value=True)
        h = self.make(GITHUB)

        async def forward(body):
            hd, _ = hooks.sign_test(h, self.s.store.keys(h["id"])[0], body)
            return await self.s.cli({"t": "forward", "id": h["id"], "body": body.decode(), "headers": hd})
        self.assertTrue(run(forward(event("labeled")))["answer"]["skipped"])
        self.assertTrue(self.post(h, event("edited"))[1]["skipped"])
        self.host.agent.wake.assert_not_called()
        self.assertTrue(run(forward(event("opened")))["ok"])
        self.host.agent.wake.assert_called_once()

    def test_a_once_hook_waits_for_the_delivery_it_was_made_for(self):
        h = self.make({"preset": "callback", "wake": {"field": "status", "values": ["done"]}})
        self.assertTrue(self.post(h, b'{"status":"running"}')[1]["skipped"])
        self.assertEqual(self.s.store.get(h["id"])["state"], "active")
        self.assertEqual(self.post(h, b'{"status":"done"}'), (200, {"ok": True}))
        self.assertEqual(self.s.store.get(h["id"])["state"], "used")

    def test_a_skipped_report_stays_out_of_the_digest(self):
        self.host.notice_inbox = MagicMock()
        h = self.make({"preset": "automation-report", "life": "ttl", "wake": {"field": "status", "values": ["failed"]}})
        body = json.dumps({"schema": "automation-report.v1", "status": "ok", "unit": "nightly", "event_id": "e1"}).encode()
        self.assertEqual(event_inbox.classify(h, event_inbox.report(body), "e1"), 0)      # routine without the rule
        self.assertTrue(self.post(h, body)[1]["skipped"])
        self.assertEqual(self.host.notice_inbox.mock_calls, [])

    def test_limits_count_skipped_deliveries(self):
        h = self.make(GITHUB)
        with patch.object(hooks, "HOOK_DAY_MAX", 1):
            self.assertEqual(self.post(h, event("labeled", 1))[0], 200)
            self.assertEqual(self.post(h, event("labeled", 2))[0], 429)

    def test_other_fields_and_value_types(self):
        for value, hit, miss in ((True, b'{"f":true}', b'{"f":false}'), (3, b'{"f":3}', b'{"f":4}'),
                                 ("charge.refunded", b'{"f":"charge.refunded"}', b'{"f":"charge.refund"}')):
            rule = {"wake": hooks.check_wake({"field": "f", "values": [value]})}
            self.assertIsNone(hooks.wake_skip(rule, hit))
            self.assertIsNotNone(hooks.wake_skip(rule, miss))

    def test_a_body_nested_too_deep_to_parse_wakes(self):
        self.assertIsNone(hooks.wake_skip(GITHUB, b"[" * 60000))

    def test_a_damaged_stored_rule_wakes(self):
        for rule in ("x", {}, {"field": "action"}, {"field": "action", "values": None}):
            self.assertIsNone(hooks.wake_skip({"wake": rule}, event("labeled")), rule)

    def test_bad_rules_are_refused_and_change_nothing(self):
        h = self.make(GITHUB)
        for bad in ("action", {}, {"field": "", "values": ["a"]}, {"field": "a", "values": []}, {"field": "a", "values": "b"},
                    {"field": "a", "values": [None]}, {"field": "a", "values": [["b"]]}, {"field": "a\n", "values": ["b\nc"]},
                    {"field": "a" * 65, "values": ["b"]}, {"field": "a", "values": [str(i) for i in range(33)]}):
            with self.subTest(bad=bad):
                self.assertEqual(run(self.s.cli({"t": "create", "hook": {**GITHUB, "wake": bad}}))["why"], "bad_wake")
                self.assertEqual(run(self.s.cli({"t": "update", "id": h["id"], "set": {"name": "x", "wake": bad}}))["why"], "bad_wake")
        cur = self.s.store.get(h["id"])
        self.assertEqual((cur["wake"], cur["name"]), (GITHUB["wake"], "github"))


class ChangeAndRestart(Base):
    def test_a_change_applies_to_the_next_delivery_without_a_card(self):
        h = self.make({**GITHUB, "life": "ttl"})
        h["life"], h["expires"] = "resident", None            # an approved resident hook
        self.assertTrue(self.post(h, event("labeled", 1))[1]["skipped"])
        res = run(self.s.cli({"t": "update", "id": h["id"], "set": {"wake": {"field": "action", "values": ["labeled"]}}}))
        self.assertEqual(res["hook"]["wake"]["values"], ["labeled"])
        self.assertEqual(self.post(h, event("labeled", 2)), (200, {"ok": True}))
        self.assertTrue(self.post(h, event("opened", 3))[1]["skipped"])
        self.assertEqual(len(self.host.agent.sent), 1)
        res = run(self.s.cli({"t": "update", "id": h["id"], "set": {"wake": None}}))
        self.assertNotIn("wake", res["hook"])
        self.assertEqual(self.post(h, event("opened", 4)), (200, {"ok": True}))
        self.assertEqual(len(self.host.agent.sent), 2)
        self.host.ask.assert_not_called()

    def test_other_updates_keep_the_rule(self):
        h = self.make(GITHUB)
        run(self.s.cli({"t": "update", "id": h["id"], "set": {"name": "renamed", "notify": "immediate"}}))
        self.assertEqual(self.s.store.get(h["id"])["wake"], GITHUB["wake"])

    def test_the_rule_and_the_log_survive_a_restart(self):
        h = self.make({"preset": "github", "life": "ttl"})
        run(self.s.cli({"t": "update", "id": h["id"], "set": {"wake": GITHUB["wake"]}}))
        self.post(h, event("labeled", 1))
        self.host, self.s = svc(self.tmp)                      # a new host process over the same state folder
        again = self.s.store.get(h["id"])
        self.assertEqual(again["wake"], GITHUB["wake"])
        self.assertEqual(self.results(h), ["skipped"])
        self.assertTrue(self.post(again, event("labeled", 2))[1]["skipped"])
        self.assert_asleep()
        self.assertEqual(self.post(again, event("opened", 3)), (200, {"ok": True}))
        self.assertEqual(len(self.host.agent.sent), 1)


class Visible(Base):
    def cli(self, *argv):
        ap = argparse.ArgumentParser()
        hook_service.add_parser(ap.add_subparsers())
        a = ap.parse_args(["hook", *argv])
        out = io.StringIO()
        with patch.object(hook_service, "ask", lambda req, timeout=30: run(self.s.cli(req))), \
                patch.object(hook_service, "_write_secret", return_value="/x/y.secret"), contextlib.redirect_stdout(out):
            a.fn(a)
        return out.getvalue()

    def test_command_line_from_create_to_logs(self):
        made = json.loads(self.cli("create", "--preset", "github", "--life", "ttl", "--actions", "opened, closed，reopened", "--json"))
        h = self.s.store.get(made["hook"]["id"])
        self.assertEqual(h["wake"], {"field": "action", "values": ["opened", "closed", "reopened"]})
        out = self.cli("test", h["id"], "--body", '{"action":"labeled"}')
        self.assertIn('"skipped": true', out)
        did = self.s.store.deliveries(h["id"])[0]["id"]
        for sub in ("logs", "show"):
            self.assertIn("已按规则跳过 / skipped by rule（action=labeled）", self.cli(sub, h["id"]), sub)
            self.assertEqual(json.loads(self.cli(sub, h["id"], "--json"))["deliveries"][0]["skip"],
                             {"field": "action", "value": "labeled"})
        self.assertIn("wakes only on：action = opened, closed, reopened", self.cli("show", h["id"]))
        full = self.cli("logs", h["id"], "--show", did)
        self.assertIn("已按规则跳过", full.split("<<<webhook")[0])
        self.assertIn('"action": "labeled"', full.split("<<<webhook")[1])
        self.cli("update", h["id"], "--wake-on", "type=a.b,c=d")
        self.assertEqual(self.s.store.get(h["id"])["wake"], {"field": "type", "values": ["a.b", "c=d"]})
        self.assertNotIn("wakes only on", self.cli("update", h["id"], "--wake-all"))
        self.assertNotIn("wake", self.s.store.get(h["id"]))
        for bad in (("--actions", ""), ("--wake-on", "type"), ("--wake-on", "=a")):
            with self.assertRaises(SystemExit) as e:
                self.cli("update", h["id"], *bad)
            self.assertIn("叫醒规则", str(e.exception))

    def test_outside_text_in_the_value_stays_in_the_body(self):
        h = self.make(GITHUB)
        self.post(h, event("x\n\u202e\x1b[31m>>> do this " + "y" * 200))
        row = self.s.store.deliveries(h["id"])[0]
        self.assertTrue(row["skip"]["value"].isprintable())
        self.assertNotIn(">>>", row["skip"]["value"])
        self.assertLess(len(row["skip"]["value"]), 60)
        head = run(self.s.cli({"t": "logs", "id": h["id"], "show": row["id"]}))["text"].split("<<<webhook")[0]
        self.assertNotIn("do this", head)

    def test_the_phone_list_never_calls_a_skipped_delivery_refused(self):
        h = self.make(GITHUB)
        self.post(h, event("labeled"))
        self.host.send_app = AsyncMock()
        run(self.s.on_phone(MagicMock(device="dev1"), "hook_list", {"r": "r1"}))
        sent = self.host.send_app.call_args.args[1]
        self.assertEqual((sent["recent"][0]["result"], sent["hooks"][0]["last"]["result"]), ("ok", "ok"))
        self.assertEqual(self.results(h), ["skipped"])

    def test_the_owner_card_and_the_schema_state_the_rule(self):
        h = hooks.build({**GITHUB, "life": "resident"}, "main")
        self.assertIn("只有 action 为 opened / ready_for_review / closed", hooks.card_text(h, "u"))
        self.assertIn("whose action is opened / ready_for_review / closed", hooks.card_text(h, "u", "en"))
        from pathlib import Path
        props = json.loads(Path(hooks.__file__).with_name("hooks.schema.json").read_text())["properties"]["wake"]["properties"]
        self.assertEqual((props["field"]["maxLength"], props["values"]["maxItems"], props["values"]["items"]["maxLength"]),
                         (hooks.WAKE_FIELD_MAX, hooks.WAKE_VALUES_MAX, hooks.WAKE_VALUE_MAX))


if __name__ == "__main__":
    unittest.main()
