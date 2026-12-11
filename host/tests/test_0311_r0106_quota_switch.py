"""R-0106 (chairman 12-11 12:4x): 「到 95% 再切，切到备用 3，coding 就在这三个账号循环，不要用 codex 了」.

quota.switch_at_weekly / quota.switch_at_5h (default 90 / 80, 50–99; out of range → default, logged, doctor WARN) and
quota.switch_scope (same-harness = default: rotate the harness's own registered accounts in list order, skipping the used-up
ones; any = the old cross-harness hand-off). Offline fixtures only: a temporary state dir, accounts.use replaced.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import accounts, preferences, quota  # noqa: E402
from agentj.state import State  # noqa: E402

NOW = 1_792_000_000.0
A, B, C = "aaaaaaa1", "bbbbbbb2", "ccccccc3"
CODEX = "ddddddd4"


def src(harness="claude", used=50.0, h5=None):
    s = {"harness": harness, "status": "ok", "source": "fixture", "used_pct": used,
         "reset_at": NOW + 3 * 86400, "source_at": NOW - 60}
    if h5 is not None:
        s["h5"] = {"used_pct": h5, "reset_at": NOW + 3600, "source_at": NOW}
    return s


class Host:
    def __init__(self, st, prefs=None, answer="allow"):
        self.st, self.preferences, self.answer = st, prefs, answer
        self.lang, self.agent, self.meter_state = "zh", None, None
        self.asks, self.notices, self.logs = [], [], []
        st.log = lambda ev, **kw: self.logs.append((ev, kw))

    def stopped(self):
        return False

    def agent_notice(self, text, **k):
        self.notices.append(text)

    async def ask(self, tool, tool_input, gone=None, batch=True, **k):
        self.asks.append((tool, tool_input["summary"], batch))
        return {"behavior": self.answer}


class Base(unittest.TestCase):
    def setUp(self):
        real = os.path.realpath(os.path.expanduser("~"))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.assertFalse(os.path.realpath(self.tmp.name).startswith(real + os.sep + "coding"), "never under the real work root")
        root = pathlib.Path(self.tmp.name) / "state"
        root.mkdir(mode=0o700)
        self.st = State(root)
        self.used, self.probed = [], []

    def accounts(self, active=A, quotas=None, codex=True):
        quotas = quotas or {}
        items = [{"id": i, "name": n, "method": m, "added": k,
                  **({"last_quota": quotas[i]} if quotas.get(i) else {})}
                 for k, (i, n, m) in enumerate([(A, "主号", "login"), (B, "备用 2", "token"), (C, "备用 3", "token")])]
        cx = [{"id": CODEX, "name": "出图", "method": "device", "added": 9}] if codex else []
        doc = {"v": 1, "harness": {"claude": {"active": active, "items": items},
                                   "codex": {"active": CODEX if codex else None, "items": cx}}}
        p = self.st.root / "accounts.json"
        p.write_text(json.dumps(doc))
        p.chmod(0o600)

    def probe(self, name):
        self.probed.append(name)
        return True

    async def fake_use(self, host, h, ref, device=None, untrusted=False):
        self.used.append((h, ref, device))
        return {"ok": True, "from": None, "to": ref, "name": ""}

    def route(self, prefs, week=50.0, h5=None, codex_week=10.0, answer="allow"):
        host = Host(self.st, prefs, answer)
        rep = quota.report(self.st.root, NOW, sources=[src("claude", week, h5), src("codex", codex_week)])
        with patch.object(accounts, "use", self.fake_use):
            out = asyncio.run(quota.route(host, "claude", {}, "周报", rep=rep, probe=self.probe))
        return out, host


P95 = {"quota": {"auto_switch": True, "switch_at_weekly": 95, "switch_at_5h": 95}}


class SameHarness(Base):
    def test_95_goes_to_the_next_claude_account_never_codex(self):
        self.accounts(active=A)
        (kind, note), host = self.route(P95, week=95)
        self.assertEqual(kind, "claude", "never handed to Codex")
        self.assertEqual(self.used, [("claude", B, "auto:quota")])
        self.assertEqual(self.probed, [], "no other harness is even handshaken")
        self.assertIn("备用 2", note)
        self.assertTrue(any("备用 2" in n for n in host.notices), "one line in the background feed")
        ev = [kw for e, kw in host.logs if e == "quota_switch"]
        self.assertEqual(ev[-1]["result"], "auto")
        self.assertEqual(ev[-1]["scope"], "same-harness")
        self.assertNotIn("备用", json.dumps(host.logs, ensure_ascii=False), "host.log keeps a name hash, never the name")

    def test_rotation_follows_the_list_and_wraps(self):
        self.accounts(active=B)
        self.route(P95, week=96)
        self.accounts(active=C)
        self.route(P95, week=96)
        self.assertEqual([u[1] for u in self.used], [C, A], "备用 2 → 备用 3, 备用 3 → 主号")

    def test_94_does_not_switch(self):
        self.accounts(active=A)
        out, host = self.route(P95, week=94, h5=94)
        self.assertEqual(out, ("claude", None))
        self.assertEqual((self.used, host.asks, self.probed), ([], [], []))

    def test_5h_threshold_is_configurable_too(self):
        self.accounts(active=A)
        self.assertEqual(self.route(P95, week=10, h5=85)[0], ("claude", None), "80 % no longer moves anything")
        self.route(P95, week=10, h5=95)
        self.assertEqual(self.used, [("claude", B, "auto:quota")])

    def test_used_up_accounts_are_skipped(self):
        T = time.time()                      # next_account reads the wall clock
        self.accounts(active=A, quotas={B: {"pct": 97.0, "window": "week", "at": int(T) - 600, "reset_at": T + 600}})
        self.route(P95, week=96)
        self.assertEqual(self.used, [("claude", C, "auto:quota")])
        self.used.clear()
        self.accounts(active=A, quotas={B: {"pct": 97.0, "window": "week", "at": int(T) - 9000, "reset_at": T - 60}})
        self.route(P95, week=96)
        self.assertEqual(self.used, [("claude", B, "auto:quota")], "a window that has reset is room again")

    def test_all_used_up_keeps_the_existing_degradation(self):
        T = time.time()                      # next_account reads the wall clock
        full = {"pct": 99.0, "window": "week", "at": int(T) - 600, "reset_at": T + 86400}
        self.accounts(active=A, quotas={B: full, C: full})
        out, host = self.route(P95, week=96)
        self.assertEqual(out, ("claude", None), "same harness carries on, as before when nothing had room")
        self.assertEqual((self.used, self.probed), ([], []))
        self.assertEqual([kw["result"] for e, kw in host.logs if e == "quota_switch"], ["none"])
        with self.assertRaises(quota.QuotaBlocked):
            self.route(P95, week=50, h5=96)      # the existing ≥ 90 % 5-hour stop and its words
        self.assertEqual(self.used, [])

    def test_off_asks_the_owner_with_the_account_name(self):
        self.accounts(active=A)
        prefs = {"quota": {"switch_at_weekly": 95}}
        (kind, _), host = self.route(prefs, week=95, answer="deny")
        self.assertEqual((kind, self.used), ("claude", []))
        tool, text, batch = host.asks[0]
        self.assertEqual((tool, batch), (quota.SWITCH_TOOL, False))
        self.assertIn("备用 2", text)
        self.assertIn("周额度 95%", text)
        self.assertNotIn("Codex", text)
        self.route(prefs, week=95, answer="allow")
        self.assertEqual(self.used, [("claude", B, "auto:quota")])

    def test_failed_switch_keeps_the_harness(self):
        self.accounts(active=A)
        host = Host(self.st, P95)
        rep = quota.report(self.st.root, NOW, sources=[src("claude", 96), src("codex", 10)])

        async def bad(*a, **k):
            return {"ok": False, "why": "conflict"}
        with patch.object(accounts, "use", bad):
            self.assertEqual(asyncio.run(quota.route(host, "claude", {}, "t", rep=rep, probe=self.probe)), ("claude", None))
        self.assertEqual(host.notices, [])

    def test_task_limit_hit_does_not_rerun_on_another_harness(self):
        from agentj import tasks
        from agentj import quota_resume as qr
        host = Host(self.st, P95)
        host.quota_resume = qr.Resumer(host)
        sch = tasks.Scheduler(host)
        sch.limit = {"harness": "claude", "at": NOW + 3600, "limit": "weekly"}
        rep = quota.report(self.st.root, NOW, sources=[src("claude", 100), src("codex", 10)])
        seen = []
        with patch.object(quota, "report", return_value=rep), patch.object(quota, "handshake", lambda n: seen.append(n) or True), \
                patch.object(qr.Resumer, "hit", lambda self, *a, **k: seen.append(k.get("to"))):
            asyncio.run(sch._limit_hit({"id": "w", "task": {}}, "周报", "claude", "manual", None))
        self.assertEqual(seen, [None], "no Codex rerun under same-harness")


class AnyScope(Base):
    def test_any_keeps_the_old_cross_harness_hand_off(self):
        self.accounts(active=A)
        (kind, note), host = self.route({"quota": {"auto_switch": True, "switch_scope": "any"}}, h5=85)
        self.assertEqual((kind, self.used, self.probed), ("codex", [], ["codex"]))
        self.assertIn("改用 Codex", note)

    def test_any_honours_the_thresholds(self):
        prefs = {"quota": {"auto_switch": True, "switch_scope": "any", "switch_at_weekly": 95}}
        self.assertEqual(self.route(prefs, week=94)[0], ("claude", None))
        self.assertEqual(self.route(prefs, week=95)[0][0], "codex")


class Config(Base):
    def test_schema_defaults_and_validation(self):
        eff = preferences.validate({})
        self.assertEqual((preferences.get(eff, "quota.switch_at_weekly"), preferences.get(eff, "quota.switch_at_5h"),
                          preferences.get(eff, "quota.switch_scope")), (90, 80, "same-harness"))
        for k in ("quota.switch_at_weekly", "quota.switch_at_5h", "quota.switch_scope"):
            self.assertEqual(preferences.SCHEMA[k]["tier"], "user", k)
        preferences.validate({"quota": {"switch_scope": "any", "switch_at_weekly": 95, "switch_at_5h": 95}})
        with self.assertRaises(preferences.ConfigError):
            preferences.validate({"quota": {"switch_scope": "codex"}})
        # a hand-edited 120 must not take the whole file down: it falls back at read time
        preferences.validate({"quota": {"switch_at_weekly": 120}})

    def test_out_of_range_falls_back_to_the_default_and_says_so(self):
        for bad in (120, 49, 100, 0):
            th, keys = quota.switch_at({"quota": {"switch_at_weekly": bad, "switch_at_5h": 95}})
            self.assertEqual(th, {"week": 90, "h5": 95}, bad)
            self.assertEqual(keys, ["quota.switch_at_weekly"], bad)
        self.assertEqual(quota.switch_at({"quota": {"switch_at_weekly": 50, "switch_at_5h": 99}})[0], {"week": 50, "h5": 99})
        self.assertEqual(quota.switch_at({}), ({"h5": 80, "week": 90}, []))
        self.accounts(active=A)
        out, host = self.route({"quota": {"auto_switch": True, "switch_at_weekly": 120}}, week=91)
        self.assertEqual(self.used, [("claude", B, "auto:quota")], "120 → the default 90 applies")
        self.assertIn(("quota_switch_config", {"result": "fallback", "keys": "quota.switch_at_weekly"}), host.logs)

    def test_doctor_names_the_fallback(self):
        from agentj import doctor
        with patch.object(preferences, "effective", return_value=preferences.validate({"quota": {"switch_at_5h": 30}})):
            rows = doctor.check_preferences(self.st)
        row = next(r for r in rows if r["id"] == "quota-switch")
        self.assertEqual(row["status"], "warn")
        self.assertIn("quota.switch_at_5h", row["summary"])
        with patch.object(preferences, "effective", return_value=preferences.validate({})):
            self.assertFalse(any(r["id"] == "quota-switch" for r in doctor.check_preferences(self.st)))


class MainConversationOrder(Base):
    def test_main_switch_target_follows_the_list_order(self):
        from agentj import quota_resume as qr
        room = {"pct": 10.0, "window": "week", "at": int(NOW) - 600}
        self.accounts(active=B, quotas={A: room, C: room})
        self.assertEqual(qr.alternate_account(self.st.root, "claude", NOW)["id"], C, "备用 2 → 备用 3, not back to 主号")


if __name__ == "__main__":
    unittest.main()
