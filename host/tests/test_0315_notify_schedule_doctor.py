"""R-0087: doctor recognizes visible literal scheduler callers without running them."""
import _hermetic  # noqa: F401
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

from agentj import doctor, fence, preferences, systasks


class NotifySchedulerDoctor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.prefs = {"notify": {"automations": [
            {"id": "approved", "allow": True}, {"id": "denied", "allow": False}
        ]}}

    def diagnose(self, platform, run):
        scan = systasks.scan_snapshot
        with (patch.object(preferences, "effective", return_value=self.prefs),
              patch.object(systasks, "scan_snapshot", side_effect=lambda inspect, **_: scan(
                  platform=platform, run=run, home=str(self.root), system_directory=self.root / "etc",
                  daemon_directory=self.root / "daemons", inspect=inspect))):
            return doctor.check_notify_schedules(object())

    def test_cron_and_systemd_names_only_at_real_command_positions(self):
        etc = self.root / "etc"
        etc.mkdir()
        (etc / "crontab").write_text("*/5 * * * * fixture /home/fixture/bin/agentj notify --from hourly\n")
        crontab = (
            "# @daily agentj notify --from comment\n"
            "@daily echo 'agentj notify --from text-value'\n"
            "@daily agentj notify --text '--from not-an-option' --from cron-unregistered\n"
            "@daily agentj notify --from approved\n"
            "@daily agentj notify --from denied\n"
            "@daily agentj notify --allow auto-register --from registration\n"
            "@daily agentj notify --from \"$NAME\"\n"
            "@daily agentj notify --from manual%agentj notify --from stdin\n"
        )
        execstart = [
            ["/usr/bin/echo", ["echo", "agentj notify --from false-positive"], False, 0, 0, 0, 0, 0, 0, 0],
            ["/usr/bin/agentj", ["agentj", "notify", "--title", "payload marker", "--from", "timer-unregistered"],
             False, 0, 0, 0, 0, 0, 0, 0],
        ]

        def run(argv):
            if argv == ["crontab", "-l"]:
                return crontab
            if "list-timers" in argv:
                return json.dumps([{"unit": "fixture.timer", "activates": "fixture.service"}]) if "--user" in argv else "[]"
            if "show" in argv:
                return ("Id=fixture.timer\nActiveState=active\n\nId=fixture.service\nActiveState=inactive\n"
                        "ExecStart={ path=/usr/bin/agentj ; argv[]=/usr/bin/agentj notify --from example ; }\n")
            if "GetUnit" in argv:
                return json.dumps({"type": "o", "data": ["/org/freedesktop/systemd1/unit/fixture_2eservice"]})
            if "get-property" in argv:
                return json.dumps({"type": "a(sasbttttuii)", "data": execstart})
            self.fail("unexpected command: " + str(argv[0]))

        row = self.diagnose("linux", run)
        self.assertEqual(row["id"], "notify-schedules")
        self.assertEqual(row["status"], doctor.WARN)
        text = json.dumps(row, ensure_ascii=False)
        for name in ("cron-unregistered", "timer-unregistered", "hourly", "manual"):
            self.assertIn(name, text)
        for content in ("registration", "approved", "denied", "not-an-option", "false-positive", "payload marker",
                        "text-value", "stdin", "$NAME", "/usr/bin", "comment"):
            self.assertNotIn(content, text)

    def test_launchd_typed_argv_and_no_warning_for_unloaded_or_registered(self):
        d = self.root / "Library" / "LaunchAgents"
        d.mkdir(parents=True)
        for key, command in (
            ("notify-loaded", {"Program": "/opt/bin/agentj", "ProgramArguments": [
                "display-name", "notify", "--from=launch-unregistered", "--text", "payload marker"]}),
            ("notify-unloaded", {"ProgramArguments": ["agentj", "notify", "--from", "unloaded"]}),
            ("notify-known", {"ProgramArguments": ["agentj", "notify", "--from", "approved"]}),
            ("notify-wrapper", {"ProgramArguments": ["/bin/sh", "-c", "agentj notify --from wrapped"]}),
        ):
            (d / (key + ".plist")).write_bytes(plistlib.dumps({"Label": key, "StartInterval": 300, **command}))

        def run(argv):
            if argv == ["launchctl", "list"]:
                return "PID\tStatus\tLabel\n-\t0\tnotify-loaded\n-\t0\tnotify-known\n-\t0\tnotify-wrapper"
            if argv == ["crontab", "-l"]:
                return ""
            self.fail("unexpected command: " + str(argv[0]))

        row = self.diagnose("darwin", run)
        text = json.dumps(row, ensure_ascii=False)
        self.assertIn("launch-unregistered", text)
        self.assertNotIn("unloaded", text)
        self.assertNotIn("approved", text)
        self.assertNotIn("payload marker", text)
        self.assertNotIn("wrapped", text)
        self.prefs["notify"]["automations"].append({"id": "launch-unregistered", "allow": False})
        self.assertIsNone(self.diagnose("darwin", run))

    def test_only_normal_cli_projects_the_private_schedule_diagnostic(self):
        finding = doctor._c("notify-schedules", doctor.WARN, "fixture-unregistered")
        with (patch.object(doctor, "run", return_value=[]), patch.object(doctor, "run_read_only", return_value=[]),
              patch.object(doctor, "check_notify_schedules", return_value=finding) as scan, redirect_stdout(io.StringIO()) as out):
            self.assertEqual(doctor.main(as_json=True, offline=True), 0)
            self.assertEqual(json.loads(out.getvalue())["checks"], [finding])
            scan.assert_called_once()
            scan.reset_mock()
            out.seek(0)
            out.truncate()
            self.assertEqual(doctor.main(as_json=True, read_only=True), 0)
            self.assertEqual(json.loads(out.getvalue())["checks"], [])
            scan.assert_not_called()

    def test_scheduler_process_must_resolve_to_existing_trusted_system_utility(self):
        from agentj import notify_schedule
        with (patch.object(fence, "exe", return_value="/usr/bin/crontab") as resolve,
              patch.object(systasks, "_run", return_value="fixture stdout") as read):
            self.assertEqual(notify_schedule.run(["crontab", "-l"]), "fixture stdout")
            resolve.assert_called_once_with("crontab")
            read.assert_called_once_with(["/usr/bin/crontab", "-l"])
        with (patch.object(fence, "exe", side_effect=fence.Untrusted("fixture")) as resolve,
              patch.object(systasks, "_run") as read):
            self.assertIsNone(notify_schedule.run(["crontab", "-l"]))
            self.assertIsNone(notify_schedule.run(["sh", "-c", "fixture"]))
            resolve.assert_called_once_with("crontab")
            read.assert_not_called()
