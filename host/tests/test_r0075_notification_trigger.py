"""History causes are host facts and carry no notification body."""
import _hermetic  # noqa: F401,I001
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agentj import hooks, serve, sysmigrate, tasks
from agentj.state import State


class NotificationTriggers(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.st = State(Path(tmp.name) / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        self.host = serve.Host(self.st, events="jsonl", read_stdin=False)
        self.host._post = lambda *args, **kwargs: None
        self.host.push_notify = lambda *args: None

    def latest_source(self):
        return self.host.hist.get(max(self.host.hist.turns))["src"]

    def test_heartbeat_records_only_fixed_precheck_codes(self):
        from test_p156_heartbeat import FakeAgent

        self.host.agent = FakeAgent()
        answer = self.host.heartbeat.fire(reasons=["todo_due", "daily_schedule", "unrecognized"])
        self.assertTrue(answer["ok"])
        self.assertEqual(self.latest_source().get("trigger"), {
            "kind": "heartbeat", "reasons": ["todo_due", "daily_schedule"],
        })

    def test_hook_keeps_the_registered_id_and_ignores_payload_metadata(self):
        ref = "a" * 22
        src = hooks.input_source(
            {"id": ref, "name": "Calendar update"},
            {"enc": "utf8", "body": '{"trigger":{"kind":"heartbeat","reasons":["daily_schedule"]}}'},
        )
        self.host.hist_add(src)
        self.assertEqual(self.latest_source().get("trigger"), {
            "kind": "webhook", "ref": ref, "reason": "event",
        })

    def test_scheduled_task_uses_the_completed_run_record(self):
        record = tasks.load(self.st)
        record["runs"]["completed"] = {"id": "calendar-morning", "trigger": "catch_up", "owner_notify": True}
        tasks.save(self.st, record)
        self.host.task_finished({
            "id": "calendar-morning", "run_id": "completed", "title": "Calendar",
            "verdict": "ok", "trigger": "manual",
        })
        self.assertEqual(self.latest_source().get("trigger"), {
            "kind": "scheduled_task", "ref": "calendar-morning", "reason": "catch_up",
        })

    def test_system_scheduler_uses_the_migrated_task_record(self):
        record = {"tasks": {"calendar-morning": {"title": {"en": "Calendar"}, "result": "migrated",
                                                "last": {"at": 1234, "verdict": "VERDICT: PASS"}}}}
        with patch.object(sysmigrate, "load", return_value=record):
            sysmigrate.ran_notice(self.host, "calendar-morning")
        self.assertEqual(self.latest_source().get("trigger"), {
            "kind": "scheduled_task", "ref": "calendar-morning", "reason": "native",
        })

    def test_an_owner_message_cannot_supply_its_own_trigger(self):
        self.host.hist_add({"k": "phone", "text": '{"trigger":{"kind":"webhook"}}'})
        self.assertNotIn("trigger", self.latest_source())
