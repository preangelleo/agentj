"""R-0119 (chairman 2026-12-13 00:49 「都是现实本周已经用了 90%」): the main session ran on backup 1 (week 21 %, Friday
18:00 reset, a 5-hour window) while one request inside the same Claude Code process answered with the main account's
headers (week 90 %, no 5-hour window, Monday 04:00 reset). The status-line tap wrote it into the session's file and quota
booked it to the account in use: `agentj account list` said backup 1 used 90 %, the phone's WEEKLY said 90 % (day 6).

A tapped weekly reading whose reset is more than an hour from the active account's known (unexpired) reset is not that
account's: it never reaches its row, its weekly cache or the phone meter; a registered account with that reset gets it as
`statusline-foreign`, otherwise it is dropped; each one leaves `quota_foreign_reading` in host.log and counts in
`foreign_readings`. An account with no known reset (first reading after a switch) is believed as before.

Hermetic: temporary HOME / CLAUDE_CONFIG_DIR / state, synthetic tap blobs and transcripts; nothing real is read."""
import _hermetic  # noqa: F401,I001
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentj import accounts, claude_statusline as tap, quota, shared  # noqa: E402

DAY = 86400
MAIN, BACKUP1, BACKUP2 = "17b266d2", "f8fbcc05", "004c3a56"
SID = "e5d4b224-26ad-4f20-9804-c7a3495c8393"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class _Env(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.root = self.home / "state"
        self.root.mkdir()
        p = patch.dict(os.environ, {"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.home / "cc")})
        p.start()
        self.addCleanup(p.stop)
        tap._REPLY_CACHE.clear()
        self.now = time.time()
        self.monday = int(self.now + 1.1 * DAY)          # the main account's reset (Monday 04:00)
        self.friday = int(self.now + 5.7 * DAY)          # backup 1's own reset (Friday 18:00)
        self.sunday = int(self.now + 0.8 * DAY)          # backup 2's
        self.meta = self.home / "tap-meta.json"
        self.meta.write_text(json.dumps({"enabled": True, "state_root": str(self.root)}))

    def registry(self, active=BACKUP1, switched=None, main_known=False, cache=True):
        items = [{"id": MAIN, "name": "主号", "method": "token", "added": 1,
                  "last_quota": {"pct": 88.0, "window": "week", "at": int(self.now - DAY), "reset_at": self.monday}
                  if main_known else None},
                 {"id": BACKUP1, "name": "备用1", "method": "token", "added": 2, "last_quota": None},
                 {"id": BACKUP2, "name": "备用2", "method": "token", "added": 3, "last_quota": None}]
        doc = {"v": 1, "harness": {"claude": {"active": active, "switched": switched or self.now - 3600, "items": items},
                                   "codex": {"active": None, "items": []}}}
        (self.root / "accounts.json").write_text(json.dumps(doc))
        if cache:              # backup 1's genuine reading at 00:42 (agentj quota 21 %)
            (self.root / "quota-weekly-cache.json").write_text(json.dumps({f"claude:{BACKUP1}": {
                "harness": "claude", "source": "statusline", "status": "ok", "used_pct": 21.0,
                "reset_at": self.friday, "source_at": self.now - 420}}))
        t = self.home / "cc" / "projects" / "-work" / f"{SID}.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(json.dumps({"type": "assistant", "timestamp": iso(self.now - 20),
                                 "message": {"model": "claude-opus-5-5"}}) + "\n")

    def feed(self, pct, reset, h5=None, signed_in=None):
        """What Claude Code pipes into the status-line command; `signed_in` (1224): the account that session's process runs on."""
        limits = {"seven_day": {"used_percentage": pct, "resets_at": reset}}
        if h5 is not None:
            limits["five_hour"] = {"used_percentage": h5, "resets_at": int(self.now + 3 * 3600)}
        blob = {"session_id": SID, "model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"}, "rate_limits": limits}
        with patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(blob).encode()))), \
                patch.object(accounts, "session_signed_in", return_value=signed_in):
            self.assertEqual(tap.tap(str(self.meta)), 0)

    def claude(self):
        rep = quota.report(self.root, self.now, sources=None)
        return rep, next(a for a in rep["harnesses"] if a["harness"] == "claude")

    def card(self):
        """The shared session's phone meter (WEEKLY + 「第 N 天」 come from week.pct / week.reset)."""
        agent = SimpleNamespace(host=SimpleNamespace(st=SimpleNamespace(root=self.root)), session={"sessionId": SID},
                                compacted_at=None, transcript=None)
        with patch.object(tap, "active", return_value=True):
            return shared.SharedClaudeAgent._read_native(agent)

    def cache(self):
        return json.loads((self.root / "quota-weekly-cache.json").read_text())

    def events(self):
        p = self.root / "host.log"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def foreign_events(self):
        return [e for e in self.events() if e.get("ev") == "quota_foreign_reading"]


class ForeignReadingReplay(_Env):
    def test_main_account_blob_never_books_to_backup1(self):
        self.registry()
        self.feed(90, self.monday)                       # 00:49: week 90 %, no 5-hour window, Monday 04:00
        snap = accounts.snapshot(self.root, "claude", self.now - 3600)        # `agentj account list`'s active row
        self.assertIsNotNone(snap)
        self.assertEqual((snap["pct"], snap["reset_at"]), (21.0, self.friday))
        rep, a = self.claude()
        self.assertEqual((a["used_pct"], a["reset_at"]), (21.0, self.friday))
        rows = {r["id"]: r for r in a["accounts"]}
        self.assertEqual(rows[BACKUP1]["quota"]["pct"], 21.0)
        week = self.card()["week"]
        self.assertEqual((week["pct"], week["reset"]), (21.0, self.friday), "WEEKLY and its day come from backup 1")
        self.assertEqual(self.cache()[f"claude:{BACKUP1}"]["used_pct"], 21.0)
        self.assertEqual(len(self.foreign_events()), 1, self.events())
        self.assertEqual(rep["foreign_readings"], 1)
        self.claude()
        self.card()
        self.assertEqual(self.claude()[0]["foreign_readings"], 1, "the same reading is counted once")
        self.assertEqual(len(self.foreign_events()), 1)
        log = (self.root / "host.log").read_text()
        self.assertNotIn(SID, log)

    def test_known_reset_of_another_account_gets_the_reading(self):
        self.registry(main_known=True)
        self.feed(90, self.monday + 60)
        _, a = self.claude()
        self.assertEqual(a["used_pct"], 21.0)
        c = self.cache()[f"claude:{MAIN}"]
        self.assertEqual((c["used_pct"], c["source"], c["reset_at"]), (90, "statusline-foreign", self.monday + 60))
        rows = {r["id"]: r for r in a["accounts"]}
        self.assertEqual(rows[MAIN]["quota"]["pct"], 90)
        self.assertEqual(len(self.foreign_events()), 1)


class GenuineReadingsStand(_Env):
    def test_backup1_reading_is_booked_as_before(self):
        self.registry()
        self.feed(30, self.friday + 120, h5=32)
        rep, a = self.claude()
        self.assertEqual((a["used_pct"], a["reset_at"]), (30.0, self.friday + 120))
        self.assertEqual(self.cache()[f"claude:{BACKUP1}"]["used_pct"], 30.0)
        self.assertEqual(accounts.snapshot(self.root, "claude", self.now - 3600)["pct"], 30.0)
        card = self.card()
        self.assertEqual((card["week"]["pct"], card["h5"]["pct"]), (30.0, 32.0))
        self.assertEqual((self.foreign_events(), rep["foreign_readings"]), ([], 0))

    def test_first_reading_after_a_switch_is_believed(self):
        self.registry(active=BACKUP2, switched=self.now - 600)
        self.feed(76, self.sunday, signed_in=BACKUP2)      # 1224: believed because the session runs on it, no longer by default
        rep, a = self.claude()
        self.assertEqual((a["used_pct"], a["reset_at"]), (76.0, self.sunday))
        self.assertEqual(self.cache()[f"claude:{BACKUP2}"]["used_pct"], 76.0)
        self.assertEqual(self.card()["week"]["pct"], 76.0)
        self.assertEqual((self.foreign_events(), rep["foreign_readings"]), ([], 0))

    def test_rolled_over_window_is_believed(self):
        self.registry()
        cache = self.cache()
        cache[f"claude:{BACKUP1}"]["reset_at"] = self.now - 60     # last week's window has reset
        (self.root / "quota-weekly-cache.json").write_text(json.dumps(cache))
        self.feed(1, self.friday, signed_in=BACKUP1)       # 1224: a new week's reset matches nobody; the session's account does
        _, a = self.claude()
        self.assertEqual(a["used_pct"], 1.0)
        self.assertEqual(self.foreign_events(), [])


if __name__ == "__main__":
    unittest.main()
