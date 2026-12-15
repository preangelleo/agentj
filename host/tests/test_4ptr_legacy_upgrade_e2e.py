"""Ticket st_4PTr (co-aa0545, macOS arm64 uv): 0.31.3 → 0.31.14 still rolled back (service_restart_failed) after the
0.31.13 night self-heal (vr-ticket-g44). The 0.31.3 host never takes the night lane: once the daily check knows a newer
version, its P203 idle lane installs at the first idle moment (job when=idle) and spends the day's attempt, and the
bridge only accepted when=night between 03:00 and 07:00.

End to end, per old release: that release's own scheduler (`auto_update.due`) and updater (`auto_update.run`), from its
ship tag, in a fake HOME; its `service install --deferred` runs THIS tree's recovery worker on the macOS path. Stand-ins
(see _legacy_upgrade_e2e.py): launchctl, the signed-app wrapper, the installer, the release download, the live serve."""
import _hermetic  # noqa: F401
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

from agentj import __version__, auto_update, service_recovery

AJ = pathlib.Path(__file__).resolve().parents[2]
DRIVER = pathlib.Path(__file__).resolve().with_name("_legacy_upgrade_e2e.py")
OLD_0313, OLD_03055 = "ship/v0.31.3", "ship/v0.30.55"
# the customer's old serve: idle, generic busy false, maintenance gate busy because of restart-surviving board work
BOARD_ONLY = {"version": "0.31.3", "maint_ready": False, "generic": True, "tasks": 1, "impact": []}


def _git(*args):
    return subprocess.run(["git", "-C", str(AJ), *args], capture_output=True, timeout=60)


def _have(ref):
    return shutil.which("git") is not None and _git("rev-parse", "--verify", "-q", ref + "^{commit}").returncode == 0


def _tz_for(local_hour):
    """A POSIX TZ in which the wall clock reads `local_hour` now (the old scheduler and the worker read localtime)."""
    utc = time.gmtime().tm_hour
    off = (local_hour - utc + 12) % 24 - 12
    return f"AJT{-off:+d}"


@unittest.skipUnless(_have(OLD_0313) and _have(OLD_03055), "ship tags not available (exported tree)")
class LegacyUpgrader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trees = tempfile.TemporaryDirectory(prefix="aj-4ptr-trees-")
        cls.old = {}
        for ref in (OLD_0313, OLD_03055):
            dest = pathlib.Path(cls.trees.name) / ref.rsplit("/", 1)[-1]
            data = _git("archive", "--format=tar", ref, "host/agentj").stdout     # pathspec relative to AJ
            with tarfile.open(fileobj=__import__("io").BytesIO(data)) as t:
                t.extractall(dest, filter="data")
            cls.old[ref] = dest / "host"

    @classmethod
    def tearDownClass(cls):
        cls.trees.cleanup()

    def upgrade(self, ref, serve, *, local_hour=0, night_slot=False, **extra):
        home = pathlib.Path(tempfile.mkdtemp(prefix="aj-4ptr-home-"))
        self.addCleanup(shutil.rmtree, home, True)
        scn = {"target": __version__, "home": str(home), "candidate_host": str(AJ / "host"), "lane": "scheduler",
               "worker_out": str(home / "worker.jsonl"), "night_slot": night_slot, "serve": serve, **extra}
        (home / "scn.json").write_text(json.dumps(scn))
        stubs = home / "stub-bin"      # security review N1: a path the stand-ins missed fails, never reaches a real manager
        stubs.mkdir()
        for tool in ("systemctl", "launchctl", "loginctl"):
            (stubs / tool).write_text("#!/bin/sh\nexit 97\n")
            (stubs / tool).chmod(0o755)
        env = {"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(home), "TZ": _tz_for(local_hour), "TMPDIR": str(home),
               "AGENTJ_STATE_DIR": str(home / "state"), "XDG_CONFIG_HOME": str(home / ".config"),
               "XDG_CACHE_HOME": str(home / ".cache"), "AGENTJ_SUPPORT_OUTBOX": str(home / "outbox"),
               "AGENTJ_TEST": "1", "AGENTJ_UPGRADE_REPORT": "off", "PYTHONPATH": str(self.old[ref])}
        r = subprocess.run([sys.executable, "-B", str(DRIVER), "old", str(home / "scn.json")], env=env, cwd=home,
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        out = json.loads(r.stdout.strip().splitlines()[-1])
        out["workers"] = [json.loads(x) for x in (home / "worker.jsonl").read_text().splitlines()] \
            if (home / "worker.jsonl").exists() else []
        log = home / "state" / "host.log"
        out["gate"] = [json.loads(x) for x in log.read_text().splitlines() if '"upgrade_gate"' in x] if log.exists() else []
        return out

    def assertUpgraded(self, out):
        self.assertEqual(out["result"]["result"], "ok", out)
        self.assertEqual(out["deferred"], [__version__], out)
        self.assertEqual(out["workers"][-1]["receipt"]["status"], "ok", out)
        self.assertNotIn("rollback_failure", out["last_upgrade"], out)

    def assertRefused(self, out):
        self.assertEqual(out["result"]["result"], "rolled_back", out)
        self.assertEqual(out["workers"][-1]["receipt"]["reason"], "maintenance_busy", out)
        self.assertEqual(out["workers"][-1]["bootstrapped"], [], out)
        self.assertFalse([g for g in out["gate"] if g.get("status") == "bridged"], out)

    def test_0313_idle_lane_upgrades(self):
        """The customer: a newer version known, phone quiet 2 h, 00:xx local → idle lane → bridged restart."""
        out = self.upgrade(OLD_0313, BOARD_ONLY, local_hour=0)
        self.assertEqual((out["lane"], out["when"]), ("idle", "idle"))
        self.assertUpgraded(out)
        self.assertIn({"status": "bridged", "reason": "board_only", "serve": "0.31.3", "count": 1, "held": "30"},
                      [{k: g.get(k) for k in ("status", "reason", "serve", "count", "held")} for g in out["gate"]])

    def test_0313_idle_lane_inside_night_hours_upgrades(self):
        """03:xx but before the day's random night second: the idle lane still owns the attempt."""
        out = self.upgrade(OLD_0313, BOARD_ONLY, local_hour=3)
        self.assertEqual(out["when"], "idle")
        self.assertUpgraded(out)

    def test_0313_night_lane_upgrades(self):
        out = self.upgrade(OLD_0313, BOARD_ONLY, local_hour=3, night_slot=True)
        self.assertEqual((out["lane"], out["when"]), ("check", "night"))
        self.assertUpgraded(out)

    def test_0313_idle_lane_daytime_refuses(self):
        """Jarvis F1 (b): the idle lane is bridged only in local 22:00–08:00."""
        out = self.upgrade(OLD_0313, BOARD_ONLY, local_hour=14)
        self.assertEqual(out["when"], "idle")
        self.assertRefused(out)

    def test_0313_idle_lane_owner_back_on_the_phone_refuses(self):
        """Phone activity after the dispatch (the old serve writes phone_at) ends the unattended proof."""
        out = self.upgrade(OLD_0313, BOARD_ONLY, local_hour=0, phone_touch_in_worker=True)
        self.assertEqual(out["when"], "idle")
        self.assertRefused(out)

    def test_0313_idle_lane_work_the_restart_would_interrupt_refuses(self):
        for impact in ([{"k": "bg", "n": 1}], [{"k": "turn", "n": 1}], [{"k": "card", "n": 1}]):
            with self.subTest(impact=impact):
                self.assertRefused(self.upgrade(OLD_0313, {**BOARD_ONLY, "impact": impact}, local_hour=0))

    def test_0313_idle_lane_unexplained_busy_refuses(self):
        self.assertRefused(self.upgrade(OLD_0313, {**BOARD_ONLY, "tasks": 0}, local_hour=0))
        self.assertRefused(self.upgrade(OLD_0313, {**BOARD_ONLY, "generic": False}, local_hour=0))

    def test_0313_refusal_reaches_old_last_upgrade_and_p277(self):
        out = self.upgrade(OLD_0313, {**BOARD_ONLY, "tasks": 0}, local_hour=0)
        self.assertRefused(out)
        line = "restart_refused code=maintenance_busy gate=not_bridged:board_empty where=wait"
        self.assertEqual(out["last_upgrade"].get("stderr_tail", "").strip(), line, out)
        self.assertIn(line, out["p277"])
        self.assertEqual(out["workers"][-1]["cli_rc"], 1)
        self.assertEqual(out["workers"][-1]["receipt"]["gate"], "not_bridged:board_empty")

    def test_03055_idle_lane_upgrades(self):
        """st_ajMn9b class: a 0.30.55 serve answers without `purpose`; its own gate never counted board work."""
        out = self.upgrade(OLD_03055, {**BOARD_ONLY, "version": "0.30.55", "purpose_aware": False}, local_hour=0)
        self.assertEqual(out["when"], "idle")
        self.assertUpgraded(out)


class IdleLaneUnit(unittest.TestCase):
    """service_recovery._night_bridge for the idle lane (Jarvis 2026-12-13, A' + F1 (b)): local 22:00–08:00 in a readable
    zone, the old serve's phone_at ≥ auto_update.IDLE s old, read at every sample and again on the releasing one."""

    def setUp(self):
        from test_g44_upgrade_restart_1212 import NightBridge
        self.nb = NightBridge("test_surviving_board_work_passes_after_the_hold")
        self.nb.setUp()
        self.addCleanup(self.nb.doCleanups)
        self.phone(time.time() - 7200)

    def phone(self, at):
        rec = auto_update.read(self.nb.st)
        rec.pop("phone_at", None)
        if at is not None:
            rec["phone_at"] = at
        auto_update.write(self.nb.st, rec)

    def wait(self, serve=None, *, hour=0, zone="JST", localtime=None):
        from types import SimpleNamespace
        from unittest.mock import patch
        from test_g44_upgrade_restart_1212 import Clock, OldServe
        import time as real
        auto_update.write(self.nb.st, {"phase": "installed", "when": "idle", "to": __version__, "from": "0.31.3"},
                          auto_update.JOB)
        clock = Clock()
        lt = localtime or (lambda now=None: real.struct_time((2026, 12, 13, hour, 10, 0, 6, 347, 0, zone, 32400)))
        fake = SimpleNamespace(monotonic=clock, sleep=clock.sleep, time=real.time, localtime=lt)
        service_recovery._BRIDGES.clear()
        with patch.object(service_recovery, "time", fake):
            return service_recovery.wait_ready(self.nb.st, limit=120, purpose="maintenance", ctl=serve or OldServe(),
                                               sleep=clock.sleep, manager_status=lambda: {"active": "active"})

    def test_quiet_phone_bridges_inside_the_window(self):
        for hour in (22, 23, 0, 3, 7):
            with self.subTest(hour=hour):
                self.assertEqual(self.wait(hour=hour), "idle")

    def test_daytime_refuses(self):
        for hour in (8, 12, 14, 21):
            with self.subTest(hour=hour):
                self.assertEqual(self.wait(hour=hour), "timeout")

    def test_unreadable_time_zone_refuses(self):
        for zone in (None, ""):
            with self.subTest(zone=zone):
                self.assertEqual(self.wait(zone=zone), "timeout")

        def broken(now=None):
            raise OSError("no zoneinfo")
        with self.assertRaises(OSError):         # fails closed: the worker records the failure, no restart
            self.wait(localtime=broken)

    def test_recent_or_unknown_phone_refuses(self):
        for at in (time.time() - 60, None, "x", float("nan"), True, float("inf"), float("-inf"), -5, 0, 10 ** 400,
                   time.time() + 7200, [1]):
            with self.subTest(at=at):
                self.phone(at)
                self.assertEqual(self.wait(), "timeout")

    def test_unreadable_record_refuses(self):
        path = self.nb.st.root / auto_update.RECORD
        for make in (lambda: path.write_text("[]"), lambda: path.write_text("{"), lambda: path.mkdir()):
            with self.subTest(make=make):
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink(missing_ok=True)
                make()
                self.assertEqual(self.wait(), "timeout")

    def test_phone_touch_during_the_hold_refuses(self):
        self._touch_on_impact(5)

    def test_phone_touch_on_the_releasing_sample_refuses(self):
        """Security review F2: phone_at is read again after the old serve's answers, before the gate opens."""
        self._touch_on_impact(16)       # the sample that completes the 30 s hold (2 s polls)

    def _touch_on_impact(self, nth):
        from test_g44_upgrade_restart_1212 import OldServe
        serve, n = OldServe(), {"i": 0}

        def call(st, req, timeout):
            answer = serve(st, req, timeout)
            if req.get("cmd") == "upgrade_impact":
                n["i"] += 1
                if n["i"] == nth:
                    self.phone(time.time())
            return answer
        self.assertEqual(self.wait(call), "timeout")


if __name__ == "__main__":
    unittest.main()
