"""usage-card-1206 (chairman 2026-12-06 13:27): the usage card said 本周额度 45 % with the main account's Monday reset while
Claude's own page said 88 %. Two Claude Code sessions ran on this computer; the idle one re-drew its status line at 13:25
with the numbers of its last reply (19 hours old) and the tap's file time made them look fresh. A reading is as old as its
session's last model reply; the most recently measured one wins; each number keeps its own reset; nothing is averaged;
a cached sample of an account that is no longer registered takes no part.

Hermetic: temporary HOME / CLAUDE_CONFIG_DIR / state, synthetic transcripts; nothing real is read or touched."""
import _hermetic  # noqa: F401,I001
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
from agentj import claude_statusline as tap, quota, shared  # noqa: E402

DAY = 86400
MAIN, BACKUP, GONE = "17b266d2", "f8fbcc05", "a1ea804d"
IDLE, LIVE = "e5d4b224-26ad-4f20-9804-c7a3495c8393", "033c360c-c307-4826-864e-ad2d1653595a"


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
        getattr(tap, "_REPLY_CACHE", {}).clear()
        self.now = time.time()
        self.monday = self.now + 0.6 * DAY             # the main account's reset
        self.friday = self.now + 5.2 * DAY             # the backup account's own reset

    def transcript(self, sid, replies, tail=()):
        t = self.home / "cc" / "projects" / "-work" / f"{sid}.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps({"type": "mode", "sessionId": sid})]
        for at in replies:
            lines.append(json.dumps({"type": "user", "timestamp": iso(at - 2)}))
            lines.append(json.dumps({"type": "assistant", "timestamp": iso(at), "message": {"model": "claude-opus-5-5"}}))
        lines += list(tail)
        t.write_text("\n".join(lines) + "\n")
        return t

    def statusline(self, sid, pct, reset, mtime):
        d = self.root / "claude-statusline"
        d.mkdir(exist_ok=True)
        f = d / f"{sid}.json"
        f.write_text(json.dumps({"session_id": sid, "model": "claude-opus-5-5", "week": {"pct": pct, "reset": int(reset)}, "h5": None,
                                 "account": MAIN}))      # 1224: the tap names the session's account; unnamed + no known reset = unknown
        os.utime(f, (mtime, mtime))
        return f

    def two_sessions(self):
        """12-06 13:25: the idle session (last reply 19 h ago, 45 %) re-drew its status line a minute ago; the session in
        use measured 88 % five minutes ago."""
        self.transcript(IDLE, [self.now - 19 * 3600])
        self.statusline(IDLE, 45, self.monday, self.now - 60)
        self.transcript(LIVE, [self.now - 3600, self.now - 300])
        self.statusline(LIVE, 88, self.monday, self.now - 290)

    def accounts(self, cache_extra=None):
        doc = {"v": 1, "harness": {"claude": {"active": MAIN, "switched": self.now - 2 * DAY, "items": [
            {"id": MAIN, "name": "主号", "method": "token", "added": 1, "last_quota": None},
            {"id": BACKUP, "name": "备用", "method": "token", "added": 2,
             "last_quota": {"pct": 2.0, "window": "week", "at": int(self.now - 1.5 * DAY), "reset_at": self.friday}}]},
            "codex": {"active": None, "items": []}}}
        (self.root / "accounts.json").write_text(json.dumps(doc))
        cache = {f"claude:{GONE}": {"harness": "claude", "source": "statusline", "status": "ok", "used_pct": 58.0,
                                    "reset_at": self.monday, "source_at": self.now - 2 * DAY},
                 f"claude:{BACKUP}": {"harness": "claude", "source": "statusline", "status": "ok", "used_pct": 2.0,
                                      "reset_at": self.friday, "source_at": self.now - 1.5 * DAY}}
        cache.update(cache_extra or {})
        (self.root / "quota-weekly-cache.json").write_text(json.dumps(cache))

    def claude(self):
        return next(a for a in quota.report(self.root, self.now, sources=None)["harnesses"] if a["harness"] == "claude")

    def card(self, sid):
        """The phone meter of the shared session `sid` (what usagedlg.js paints)."""
        agent = SimpleNamespace(host=SimpleNamespace(st=SimpleNamespace(root=self.root)), session={"sessionId": sid},
                                compacted_at=None, transcript=None)
        with patch.object(tap, "active", return_value=True):
            return shared.SharedClaudeAgent._read_native(agent)


class MeasuredTime(_Env):
    def test_reading_is_as_old_as_the_last_reply(self):
        self.two_sessions()
        self.assertAlmostEqual(tap.last_reply(IDLE), self.now - 19 * 3600, delta=1)
        with patch.object(tap, "active", return_value=True):
            w = tap.read(self.root, IDLE)["week"]
        self.assertEqual(w["pct"], 45)
        self.assertAlmostEqual(w["at"], self.now - 19 * 3600, delta=1, msg="not the re-draw's file time")

    def test_synthetic_and_cut_lines_are_skipped(self):
        big = json.dumps({"type": "user", "timestamp": iso(self.now), "text": "x" * (tap.REPLY_CHUNK * 2)})
        synthetic = json.dumps({"type": "assistant", "timestamp": iso(self.now - 5), "message": {"model": "<synthetic>"}})
        self.transcript(LIVE, [self.now - 700], tail=[synthetic, big])
        self.assertAlmostEqual(tap.last_reply(LIVE), self.now - 700, delta=1)

    def test_no_reply_found_keeps_the_file_time(self):
        self.transcript(LIVE, [])
        self.assertIsNone(tap.last_reply(LIVE))
        self.assertEqual(tap.measured_at(LIVE, 123.0), 123.0)
        self.assertEqual(tap.measured_at("no-such-session", 123.0), 123.0)


class FreshestReadingWins(_Env):
    def test_quota_takes_the_most_recently_measured_session(self):
        self.two_sessions()
        s = quota.claude_source(self.root, self.now)
        self.assertEqual((s["status"], s["used_pct"], s["reset_at"]), ("ok", 88.0, int(self.monday)))
        self.assertAlmostEqual(s["source_at"], self.now - 300, delta=1)

    def test_card_equals_agentj_quota_for_the_account_in_use(self):
        self.two_sessions()
        self.accounts()
        a = self.claude()
        week = self.card(IDLE)["week"]                  # the shared session is the idle one, as on 12-06
        self.assertEqual((week["pct"], week["reset"]), (a["used_pct"], a["reset_at"]))
        self.assertEqual((week["pct"], week["reset"]), (88.0, int(self.monday)))
        self.assertNotIn(week["pct"], (45, 45.0, (88 + 2) / 2), "never the idle session's old number, never a mean")
        self.assertAlmostEqual(week["at"], a["source_at"], delta=1)

    def test_each_account_keeps_its_own_use_and_reset(self):
        self.two_sessions()
        self.accounts()
        rows = {r["id"]: r for r in self.claude()["accounts"]}
        self.assertEqual((rows[MAIN]["active"], rows[MAIN]["quota"]["pct"], rows[MAIN]["quota"]["reset_at"]),
                         (True, 88.0, int(self.monday)))
        self.assertEqual((rows[BACKUP]["active"], rows[BACKUP]["quota"]["pct"], rows[BACKUP]["quota"]["reset_at"]),
                         (False, 2.0, self.friday))

    def test_card_own_reading_stands_when_it_is_the_newest(self):
        self.two_sessions()
        self.accounts()
        week = self.card(LIVE)["week"]
        self.assertEqual((week["pct"], week["reset"]), (88, int(self.monday)))
        self.assertNotIn("stale", week)


class StaleCacheTakesNoPart(_Env):
    def test_unregistered_account_sample_is_dropped(self):
        self.two_sessions()
        self.accounts()
        a = self.claude()
        self.assertEqual(a["used_pct"], 88.0)
        cache = json.loads((self.root / "quota-weekly-cache.json").read_text())
        self.assertNotIn(f"claude:{GONE}", cache, "a removed account's 58 % belongs to nobody")
        self.assertEqual(cache[f"claude:{MAIN}"]["used_pct"], 88.0)
        self.assertEqual(cache[f"claude:{BACKUP}"]["reset_at"], self.friday)

    def test_stale_cache_never_reaches_the_card(self):
        self.accounts()
        self.transcript(LIVE, [self.now - 300])
        self.statusline(LIVE, 88, self.monday, self.now - 290)
        week = self.card(LIVE)["week"]
        self.assertEqual((week["pct"], week["reset"]), (88, int(self.monday)))


if __name__ == "__main__":
    unittest.main()
