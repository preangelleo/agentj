"""R-0086 item 2: the daily sign-in check warns once per login per expiry, from cookie metadata only (never values)."""
import _hermetic  # noqa: F401
import asyncio
import datetime as dt
import json
import pathlib
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from agentj import browser, browser_login as bl, browser_sites as bs
from agentj.state import State

DAY = 86400
NOON = dt.datetime(2026, 12, 10, 12, 0).timestamp()      # local noon: outside the quiet hours
VALUE = "VALUE-must-never-leave-the-cookie-store"


def chrome_time(unix: float) -> int:
    return int((unix + 11644473600) * 1_000_000)


class Expiry(IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = State(pathlib.Path(self.tmp.name) / "state")
        self.st.root.mkdir(mode=0o700)
        bs.add(self.st, "douyin-creator")
        for p in (patch.object(browser, "backend", return_value="system-cdp"),
                  patch.object(browser, "adopted", return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        self.notice = Mock()
        self.host = SimpleNamespace(st=self.st, lang="zh", telegram=None, agent_notice=self.notice)

    def cookies(self, rows, network=True):
        d = browser.profile_dir(self.st) / "Default" / ("Network" if network else "")
        d.mkdir(parents=True, exist_ok=True)
        (d / "Cookies").unlink(missing_ok=True)
        with sqlite3.connect(d / "Cookies") as db:
            db.execute("CREATE TABLE cookies (creation_utc INTEGER, host_key TEXT, name TEXT, value TEXT, "
                       "encrypted_value BLOB, path TEXT, expires_utc INTEGER, has_expires INTEGER, is_persistent INTEGER)")
            for host, name, exp in rows:
                db.execute("INSERT INTO cookies VALUES (0, ?, ?, ?, ?, '/', ?, ?, ?)",
                           (host, name, VALUE, VALUE.encode(), exp, int(exp > 0), int(exp > 0)))
        db.close()

    async def warn(self, now):
        await bl.warn_expiry(self.host, now=now)
        return [c.args[0] for c in self.notice.call_args_list]

    def leaked(self):
        files = [p for p in self.st.root.rglob("*") if p.is_file() and p.name != "Cookies"]
        return [str(p) for p in files if VALUE.encode() in p.read_bytes()]

    async def test_about_to_expire_notifies_once_per_expiry(self):
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + 2 * DAY)),
                      (".douyin.com", "sid_guard", chrome_time(NOON + 2 * DAY)),
                      (".douyin.com", "ttwid", chrome_time(NOON + 1 * DAY))])     # not a session cookie: ignored
        sent = await self.warn(NOON)
        self.assertEqual(len(sent), 1)
        self.assertIn("抖音", sent[0])
        self.assertIn("2 天", sent[0])
        self.assertNotIn(VALUE, sent[0])
        self.assertEqual(await self.warn(NOON + DAY), sent)          # second day, same expiry: no repeat
        self.assertEqual(self.leaked(), [])
        rec = json.loads((browser.bdir(self.st) / "expiry.json").read_text())
        self.assertEqual(list(rec), ["douyin-creator"])

    async def test_renewed_login_gets_a_new_notice_for_its_new_expiry(self):
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + 1 * DAY))])
        self.assertEqual(len(await self.warn(NOON)), 1)
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + 30 * DAY))])
        self.assertEqual(len(await self.warn(NOON + DAY)), 1)        # renewed, far away: silent
        self.assertEqual(len(await self.warn(NOON + 28 * DAY)), 2)

    async def test_corrupt_record_and_english(self):
        bs.add(self.st, "bilibili")
        self.host.lang = "en"
        (browser.bdir(self.st) / "expiry.json").write_text("[1]")
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + DAY)),
                      (".bilibili.com", "SESSDATA", chrome_time(NOON - DAY))])
        sent = await self.warn(NOON)
        self.assertEqual(len(sent), 1)
        self.assertIn("expires in 1 day (", sent[0])
        self.assertIn("expired (", sent[0])

    async def test_expired_login_notifies(self):
        self.cookies([("creator.douyin.com", "sessionid", chrome_time(NOON - DAY))], network=False)
        sent = await self.warn(NOON)
        self.assertEqual(len(sent), 1)
        self.assertIn("已过期", sent[0])
        self.assertEqual(len(await self.warn(NOON + DAY)), 1)

    async def test_unknown_or_far_expiry_is_silent(self):
        cases = {"no store": None,
                 "session cookie": [(".douyin.com", "sessionid", 0)],
                 "other site": [(".bilibili.com", "SESSDATA", chrome_time(NOON + DAY))],
                 "lookalike domain": [(".notdouyin.com", "sessionid", chrome_time(NOON + DAY))],
                 "far away": [(".douyin.com", "sessionid", chrome_time(NOON + 4 * DAY))]}
        for name, rows in cases.items():
            with self.subTest(name):
                if rows is not None:
                    self.cookies(rows)
                self.assertEqual(await self.warn(NOON), [])
        (browser.profile_dir(self.st) / "Default" / "Network" / "Cookies").write_bytes(b"not a database")
        self.assertEqual(await self.warn(NOON), [])

    async def test_warn_days_is_one_constant(self):
        self.assertEqual(bl.WARN_DAYS, 3)
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + 4 * DAY))])
        with patch.object(bl, "WARN_DAYS", 5):
            self.assertEqual(len(await self.warn(NOON)), 1)

    async def test_signed_out_site_is_left_to_the_sign_out_notice(self):
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON - DAY))])
        d = bs.load(self.st)
        d["sites"]["douyin-creator"]["status"] = "auth_required"
        bs._save(self.st, d)
        self.assertEqual(await self.warn(NOON), [])

    async def test_quiet_hours_postpone_without_recording(self):
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + 2 * DAY))])
        night = dt.datetime(2026, 12, 10, 23, 30).timestamp()
        self.assertEqual(await self.warn(night), [])
        self.assertEqual(len(await self.warn(NOON + DAY)), 1)

    async def test_borrowed_browsers_are_never_read(self):
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + DAY))])
        for name, p in (("ego", patch.object(browser, "backend", return_value="ego-lite")),
                        ("adopted", patch.object(browser, "adopted", return_value={"port": 9222}))):
            with self.subTest(name), p, patch.object(bs.sqlite3, "connect", side_effect=AssertionError("read")):
                self.assertEqual(await self.warn(NOON), [])

    async def test_telegram_gets_the_same_text(self):
        self.cookies([(".douyin.com", "sessionid", chrome_time(NOON + DAY))])
        self.host.telegram = Mock(enabled=Mock(return_value=True))
        with patch("agentj.telegram.configuration", return_value={"owner_id": 1}), \
                patch("agentj.telegram.api") as api:
            sent = await self.warn(NOON)
        self.assertEqual(api.call_args.args[2]["text"], sent[0])


class DailyLoopWiring(IsolatedAsyncioTestCase):
    async def test_daily_check_runs_the_expiry_warning(self):
        host = SimpleNamespace(st=Mock())
        with (patch.object(bl.asyncio, "sleep", AsyncMock(side_effect=[None, asyncio.CancelledError()])),
              patch.object(browser, "settings", return_value={"enabled": True}),
              patch.object(bs, "load", return_value={"sites": {"douyin-creator": {}}}),
              patch.object(bs, "daily_due", return_value=True),
              patch.object(bs, "connection", return_value=({"backend": "system-cdp"}, None)),
              patch.object(bs, "check", return_value={"ok": True, "changed": []}),
              patch.object(bs, "daily_done"),
              patch.object(bl, "warn_expiry", new_callable=AsyncMock) as warn):
            with self.assertRaises(asyncio.CancelledError):
                await bl.daily_loop(host, 0)
        warn.assert_awaited_once_with(host)


if __name__ == "__main__":
    unittest.main()
