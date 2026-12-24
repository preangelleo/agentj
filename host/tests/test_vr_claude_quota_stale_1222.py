"""vr-cloud-claude-quota-stale-1222: the page said 「WEEKLY 2% · 读数可能过期」 for three days while the account was at 6-7 %.
Only background tasks ran on the account in use, and the `rate_limit_event` in their output was dropped; the open
conversation still ran on the account used before.

A Claude process this host starts books its events to the account it signed in with (`accounts.launched_as`, fixed at
launch); quota, --pick and the phone meter take the newest valid reading of the account in use, from either source; one
foreign reading is counted and written once.

Hermetic: temporary HOME / CLAUDE_CONFIG_DIR / state, synthetic events, stand-in processes; nothing real is read."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import errno
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from agentj import accounts, agent, claude_statusline as tap, diskq, fence, quota, shared, tasks  # noqa: E402
from test_l1 import _host, _state  # noqa: E402

DAY = 86400
JIA, YI = "17b266d2", "f8fbcc05"                         # 甲 = the account used before, 乙 = the account in use
SID = "e5d4b224-26ad-4f20-9804-c7a3495c8393"
TOKENS = {JIA: "synthetic-slot-value-jia", YI: "synthetic-slot-value-yi"}


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Env(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        p = patch.dict(os.environ, {"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.home / "cc"),
                                    "CODEX_HOME": str(self.home / "codex")})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        tap._REPLY_CACHE.clear()
        self.st = _state(self.home)
        self.root = pathlib.Path(self.st.root)
        self.now = time.time()
        self.r_yi, self.r_jia = int(self.now + 4 * DAY), int(self.now + 1.1 * DAY)
        self.h5 = int(self.now + 3 * 3600)
        self.registry()
        self.answered(self.now - 60)

    def registry(self, active=YI, method="token", known=True):
        items = [{"id": JIA, "name": "甲号", "method": "token", "added": 1,
                  "last_quota": {"pct": 60.0, "window": "week", "at": int(self.now - 2 * DAY), "reset_at": self.r_jia}},
                 {"id": YI, "name": "乙号", "method": method, "added": 2, "last_quota": None}]
        (self.root / "accounts.json").write_text(json.dumps({"v": 1, "harness": {
            "claude": {"active": active, "switched": self.now - 3 * DAY, "items": items}, "codex": {"active": None, "items": []}}}))
        slots = self.root / "accounts" / "claude"
        slots.mkdir(parents=True, exist_ok=True)
        for d in (slots.parent, slots):
            d.chmod(0o700)
        for i in items:
            if i["method"] == "token":
                (slots / f"{i['id']}.token").write_text(TOKENS[i["id"]])
                (slots / f"{i['id']}.token").chmod(0o600)
        # 乙's last reading: 2 %, almost three days old
        self.put_cache({} if not known else {f"claude:{YI}": {"harness": "claude", "source": "statusline", "status": "ok", "used_pct": 2.0,
                                                             "reset_at": self.r_yi, "source_at": self.now - 2.8 * DAY}})

    def put_cache(self, doc):
        (self.root / "quota-weekly-cache.json").write_text(json.dumps(doc))

    def cache(self):
        p = self.root / "quota-weekly-cache.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def answered(self, at):
        """Claude answered at `at`: the 2 % is older than that, so it reads as out of date."""
        t = self.home / "cc" / "projects" / "-work" / f"{SID}.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(json.dumps({"type": "assistant", "timestamp": iso(at), "message": {"model": "claude-synthetic"}}) + "\n")
        tap._REPLY_CACHE.clear()

    def info(self, week=0.07, h5=0.31, reset=None, **kw):
        wins = {"seven_day": {"utilization": week, "resetsAt": reset or self.r_yi}}
        if h5 is not None:
            wins["five_hour"] = {"utilization": h5, "resetsAt": self.h5}
        return {"status": "allowed", "unifiedWindows": wins, **kw}

    def statusline(self, pct, reset, sid=SID, h5=None):
        meta = self.home / "tap-meta.json"
        meta.write_text(json.dumps({"enabled": True, "state_root": str(self.root)}))
        limits = {"seven_day": {"used_percentage": pct, "resets_at": reset}}
        if h5 is not None:
            limits["five_hour"] = {"used_percentage": h5, "resets_at": self.h5}
        blob = {"session_id": sid, "model": {"id": "claude-synthetic", "display_name": "Synthetic"}, "rate_limits": limits}
        with patch.object(sys, "stdin", NS(buffer=io.BytesIO(json.dumps(blob).encode()))):
            self.assertEqual(tap.tap(str(meta)), 0)

    def cli(self, **kw):
        """What `agentj quota …` prints (the host's own op behind it, without the socket)."""
        def call(req):
            return quota.report(self.root, sources=None)
        out = io.StringIO()
        a = NS(**{"q_cmd": None, "pick": False, "json": True, "remind": False, "task": "", **kw})
        with patch.object(quota, "call", call), contextlib.redirect_stdout(out):
            quota.cmd_quota(a)
        return json.loads(out.getvalue()) if a.json else out.getvalue()

    def claude(self):
        return next(a for a in self.cli()["harnesses"] if a["harness"] == "claude")

    def page(self):
        """The phone's meter of the open shared conversation."""
        a = NS(host=NS(st=NS(root=self.root)), session={"sessionId": SID}, compacted_at=None, transcript=None)
        with patch.object(tap, "active", return_value=True):
            return shared.SharedClaudeAgent._read_native(a)

    def log(self, ev):
        p = self.root / "host.log"
        return [e for e in map(json.loads, p.read_text().splitlines()) if e.get("ev") == ev] if p.exists() else []


CHILD = """
import json, os, pathlib, sys, time
from agentj.permtool import Link
assert Link().claim()
sys.stdin.readline()
gate = pathlib.Path(sys.argv[2])
pathlib.Path(sys.argv[2] + '.up').write_text('')
for _ in range(1000):
    if gate.exists(): break
    time.sleep(.01)
print(json.dumps({'type': 'rate_limit_event', 'rate_limit_info': json.loads(sys.argv[1])}), flush=True)
print(json.dumps({'type': 'result', 'result': 'done'}), flush=True)
"""


class Task(Env):
    """A real `Scheduler._exec` child process that prints the event."""
    def run_task(self, info, during=None, keep_token=None):
        async def go():
            host = _host(self.st, [])
            host.agent_cfg = {**(host.agent_cfg or {}), "kind": "claude", "dir": str(self.home), "fence": False}
            self.st.perm_dir.mkdir(mode=0o700, exist_ok=True)
            server = await asyncio.start_unix_server(host.on_perm, path=str(self.st.perm_sock_path))
            gate = self.home / "gate"
            launch = fence.launch_environment
            env = (lambda e, *a, **k: {**launch(e, *a, **k), accounts.TOKEN_ENV: TOKENS[keep_token]}) if keep_token else launch
            sched = tasks.Scheduler(host)
            try:
                with patch.object(tasks, "prompt_for", return_value="test"), patch.object(fence, "launch_environment", env), \
                        patch.object(agent.ClaudeAgent, "argv", return_value=[sys.executable, "-c", CHILD, json.dumps(info), str(gate)]), \
                        patch.object(agent, "hooks_blocked", return_value=None):
                    run = asyncio.create_task(sched._exec("claude", {"dir": str(self.home)}, False))
                    while not run.done() and not pathlib.Path(str(gate) + ".up").exists():
                        await asyncio.sleep(.01)
                    if during:
                        during()
                    gate.write_text("")
                    out, _ = await asyncio.wait_for(run, 30)
                self.assertEqual(out, "done")
            finally:
                await sched._kill()
                server.close()
                await server.wait_closed()
                self.st.perm_sock_path.unlink(missing_ok=True)
            return host
        return asyncio.run(go())

    def test_1_task_event_updates_every_reader_of_the_account_in_use(self):
        a = self.claude()
        self.assertEqual((a["used_pct"], a["status"]), (2.0, "stale"), "the bug's starting point")
        self.run_task(self.info(0.07))
        a = self.claude()
        self.assertEqual((a["used_pct"], a["status"], a["h5"]["used_pct"]), (7.0, "ok", 31.0))
        self.assertFalse(a.get("stale"))
        self.assertNotIn("note", a)
        self.assertEqual(next(r for r in a["accounts"] if r["id"] == YI)["quota"]["pct"], 7.0)
        row = next(r for r in self.cli(pick=True)["accounts"] if r["harness"] == "claude" and r.get("account_id") == YI)
        self.assertEqual((row["used_pct"], row["fresh"]), (7.0, True))
        self.statusline(61, self.r_jia)                  # the open conversation still runs on 甲
        week = self.page()["week"]
        # 1224 §3: the page shows the account the conversation really runs on (甲) and names the one new tasks get (乙);
        # until 1224 it showed 乙's 7 % here.
        self.assertEqual((week["pct"], week["reset"], week["account"], week["tasks"]), (61, self.r_jia, "甲号", "乙号"))
        self.assertNotIn("stale", week)
        c = self.cache()[f"claude:{YI}"]
        self.assertEqual(c["source"], "rate_limit_event")
        self.assertLess(abs(c["source_at"] - time.time()), 30)

    def test_3_switch_while_the_task_runs_keeps_the_launch_account(self):
        self.registry(known=False)                       # no known reset can help: the launch account decides alone
        self.run_task(self.info(0.07), during=lambda: self.registry(active=JIA, known=False), keep_token=YI)
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 7.0)
        self.assertNotIn(f"claude:{JIA}", self.cache())

    def test_3_login_account_task_books_to_the_login(self):
        self.registry(method="login", known=False)       # tasks run on the stored /login, whatever account is in use
        self.run_task(self.info(0.07), during=lambda: self.registry(active=JIA, method="login", known=False))
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 7.0)
        self.assertNotIn(f"claude:{JIA}", self.cache())

    def test_undecidable_account_is_not_booked(self):
        self.registry(known=False)
        self.run_task(self.info(0.07))                   # no token, no registered /login, no known reset
        self.assertEqual(self.cache(), {})

    def test_live_main_meter_follows(self):
        host = self.run_task(self.info(0.07))
        host.agent = NS(kind="claude", cfg={}, session=None)
        host.meter_state.update(week={"pct": 2.0, "reset": self.r_yi, "at": self.now - DAY, "stale": True})
        asyncio.run(quota.refresh_meter(host))
        self.assertEqual(host.meter_state["week"]["pct"], 7.0)
        self.assertNotIn("stale", host.meter_state["week"])


class Adapters(Env):
    def main(self, account, events, active=YI):
        """ClaudeAgent._read over a stand-in process that signed in as `account`."""
        async def go():
            host = _host(self.st, [])
            a = agent.ClaudeAgent(host, {"kind": "claude", "dir": str(self.home), "fence": False})
            host.agent = a
            lines = [json.dumps({"type": "rate_limit_event", "rate_limit_info": e}).encode() + b"\n" for e in events]
            class Proc(NS):
                __hash__ = object.__hash__
            proc = Proc(stdout=NS(readline=AsyncMock(side_effect=[*lines, b""])), wait=AsyncMock(return_value=0), returncode=0,
                        quota_account=account, stdin=None, pid=0)
            await a._read(proc, resumed=False)
            for _ in range(100):                          # the booking runs beside the reader
                others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
                if not others:
                    break
                await asyncio.sleep(.01)
            return host
        return asyncio.run(go())

    def test_main_conversation_books_and_meters(self):
        host = self.main(YI, [self.info(0.07)])
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 7.0)
        self.assertEqual(host.meter_state["week"]["pct"], 7.0)

    def test_old_process_after_a_switch_never_meters_its_number_as_the_new_account(self):
        host = self.main(JIA, [self.info(0.61, reset=self.r_jia)])
        self.assertEqual(self.cache()[f"claude:{JIA}"]["used_pct"], 61.0)
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 2.0)
        self.assertNotEqual((host.meter_state.get("week") or {}).get("pct"), 61.0)

    def test_one_shot_output_is_booked_at_its_start(self):
        ev = json.dumps({"type": "rate_limit_event", "rate_limit_info": self.info(0.07)})
        quota.book_output(self.root, YI, "noise\n" + ev + "\n{\"type\":\"result\"}\n", self.now - 5)
        c = self.cache()[f"claude:{YI}"]
        self.assertEqual((c["used_pct"], c["source_at"]), (7.0, self.now - 5))
        quota.book_output(self.root, None, "rate_limit_event", self.now)       # not JSON: nothing happens
        quota.book_output(self.root, YI, "", self.now)

    def test_every_one_shot_adapter_books(self):
        from agentj import peer_guard, peer_session, spoken
        from agentj.friends import FriendStore
        fid, store = "AJ-7KQ2-M9XA-4TPE-W3HC", FriendStore(self.st)
        store.add_friend(fid, "x", "pk", "mbox", {"name": "小明", "owner": "", "intro": ""})
        out = json.dumps({"type": "rate_limit_event", "rate_limit_info": self.info(0.08)}) + '\n{"type":"result","result":"ok"}\n'
        ps = peer_session.PeerSessions(NS(st=self.st, agent_cfg={"kind": "claude", "language": "zh"}), store)
        with patch.object(ps, "_exe", return_value="/bin/true"), patch("agentj.fence.problem", return_value=None), \
                patch.object(peer_session, "claude_flags", return_value=set(peer_session.CLAUDE_REQUIRED)), \
                patch.object(ps, "_execute", AsyncMock(return_value=(out, "", 0))):
            asyncio.run(ps.turn(store.get(fid), store.group("default"), peer_guard.wrap(fid, "小明", "你好")))
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 8.0)

        ev = {"type": "rate_limit_event", "rate_limit_info": self.info(0.09)}
        done = NS(returncode=0, stdout=(json.dumps(ev) + '\n{"type":"result","result":"ok"}\n').encode(), stderr=b"")
        with patch("agentj.binaries.resolve", return_value={"path": "/bin/true"}), patch("agentj.fence.problem", return_value=None), \
                patch.object(peer_session, "claude_flags", return_value=set(peer_session.CLAUDE_REQUIRED)), \
                patch("agentj.peer_session.fenced", side_effect=lambda st, argv, *a: argv), \
                patch.object(spoken.subprocess, "run", return_value=done):
            self.assertEqual(spoken._run_harness(self.st, "claude", "s", "t", None, None)["text"], "ok")
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 9.0)

    def test_signed_in_account_comes_from_the_childs_own_environment(self):
        for token, want in ((TOKENS[JIA], JIA), (TOKENS[YI], YI), ("someone-else", None), (None, None)):
            self.assertEqual(accounts.launched_as(self.root, {accounts.TOKEN_ENV: token} if token else {}), want)
        self.assertIsNone(accounts.launched_as(self.root, {accounts.TOKEN_ENV: TOKENS[YI], "ANTHROPIC_API_KEY": "synthetic"}))
        self.assertEqual(quota.signed_in(self.st, {accounts.TOKEN_ENV: TOKENS[YI]}), YI)
        self.assertIsNone(quota.signed_in(NS(), {}), "a failure here never stops the launch")
        self.registry(method="login")
        self.assertEqual(accounts.launched_as(self.root, {}), YI)
        (self.root / "accounts.json").unlink()
        self.assertEqual(accounts.launched_as(self.root, {}), accounts.UNMANAGED)


class Attribution(Env):
    def test_2_old_conversation_books_to_its_own_account_only(self):
        self.statusline(61, self.r_jia, h5=44)
        a = self.claude()
        self.assertEqual((a["used_pct"], a["status"]), (2.0, "stale"))
        self.assertNotIn("h5", a)
        c = self.cache()
        self.assertEqual((c[f"claude:{JIA}"]["used_pct"], c[f"claude:{YI}"]["used_pct"]), (61.0, 2.0))
        when = time.strftime("%m-%d %H:%M", time.localtime(self.now - 2.8 * DAY))
        for text in (a["note"], a["note_en"]):           # whose number, when, and what the conversation still uses
            for part in ("乙号", when, "甲号"):
                self.assertIn(part, text)
        self.assertIn(a["note"], self.cli(json=False))
        week = self.page()["week"]
        # 1224 §3: the conversation's own account and number, not the idle 乙's old 2 %
        self.assertEqual((week["pct"], week["account"], week["session"], week["tasks"]), (61, "甲号", "甲号", "乙号"))
        self.assertNotIn("stale", week)

    def test_2_event_of_another_account_by_its_reset(self):
        # 1224 §1: the reset decides only when the launch account is not known. A known one keeps its reading even with another
        # reset (an extra reset moves it): that was dropped, or given to another account, before.
        self.assertEqual(quota.book_event(self.root, None, self.info(0.61, reset=self.r_jia)), JIA)
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 2.0)
        self.assertIsNone(quota.book_event(self.root, None, self.info(0.5, reset=int(self.now + 2.5 * DAY))))
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 2.0)
        self.assertEqual(quota.book_event(self.root, YI, self.info(0.5, reset=int(self.now + 2.5 * DAY))), YI)
        self.assertEqual((self.cache()[f"claude:{YI}"]["used_pct"], self.cache()[f"claude:{JIA}"]["used_pct"]), (50.0, 61.0))

    def test_4_older_event_never_wins(self):
        quota.book_event(self.root, YI, self.info(0.07), self.now)
        before = (self.root / "quota-weekly-cache.json").stat().st_mtime_ns
        quota.book_event(self.root, YI, self.info(0.05), self.now - 600)
        self.assertEqual(self.cache()[f"claude:{YI}"]["used_pct"], 7.0)
        self.assertEqual((self.root / "quota-weekly-cache.json").stat().st_mtime_ns, before, "nothing written")
        self.answered(self.now)
        self.statusline(8, self.r_yi)                    # a status line measured after the event wins again
        self.answered(self.now + 1)
        self.assertEqual(self.claude()["used_pct"], 8.0)

    def test_4_invalid_windows_are_not_booked(self):
        self.put_cache({})
        good = self.info()["unifiedWindows"]["seven_day"]
        bad = [{**good, "resetsAt": self.now - 5}, {**good, "resetsAt": self.now + 8 * DAY}, {"utilization": .07}, {"resetsAt": self.r_yi},
               {**good, "utilization": 1.2}, {**good, "utilization": -.1}, {**good, "utilization": True}, {**good, "utilization": "7"},
               {**good, "utilization": float("nan")}, None, []]
        for w in bad:
            with self.subTest(w=w):
                self.assertIsNone(quota.book_event(self.root, YI, {"status": "allowed", "unifiedWindows": {"seven_day": w}}))
        for info in (None, [], {}, {"unifiedWindows": None}, {"unifiedWindows": []}):
            self.assertIsNone(quota.book_event(self.root, YI, info))
        self.assertIsNone(quota.book_event(self.root, YI, self.info(), self.now + 999))
        self.assertEqual(self.cache(), {})
        w = quota.event_windows({"unifiedWindows": {"seven_day": good, "five_hour": {"utilization": .3, "resetsAt": self.now - 1}}}, self.now)
        self.assertEqual(list(w), ["week"], "a good week survives a bad 5-hour window")

    def test_no_credential_reaches_a_file_or_the_log(self):
        quota.book_event(self.root, accounts.launched_as(self.root, {accounts.TOKEN_ENV: TOKENS[YI]}), self.info())
        for p in self.root.rglob("*"):
            if p.is_file() and p.suffix != ".token":
                self.assertFalse(any(t.encode() in p.read_bytes() for t in TOKENS.values()), p.name)


class Writes(Env):
    def test_5_one_foreign_reading_read_1000_times(self):
        self.statusline(61, self.r_jia)
        writes, real = [], quota.save_state
        f = self.root / "claude-statusline" / f"{SID}.json"
        with patch.object(quota, "save_state", side_effect=lambda *a: (writes.append(1), real(*a))):
            for i in range(1000):
                os.utime(f, (self.now + i, self.now + i))        # an idle session redraws the same number
                self.answered(self.now - 60 + i / 100) if i % 100 == 0 else None
                quota.claude_source(self.root, self.now)
        self.assertEqual(len(writes), 1)
        self.assertEqual(quota.load_state(self.root)["foreign"]["n"], 1)
        self.assertEqual(len(self.log("quota_foreign_reading")), 1)

    def test_5_many_sessions_taking_turns(self):
        sids = [f"{i:08d}-26ad-4f20-9804-c7a3495c8393" for i in range(12)]       # more than the 8 the old list kept
        for s in sids:
            self.statusline(61, self.r_jia, sid=s)
        for _ in range(5):
            quota.claude_source(self.root, self.now)
        self.assertEqual(quota.load_state(self.root)["foreign"]["n"], 12)
        self.statusline(62, self.r_jia, sid=sids[0])                              # a new value counts again
        quota.claude_source(self.root, self.now)
        self.assertEqual(quota.load_state(self.root)["foreign"]["n"], 13)

    def test_6_failed_write_leaves_nothing(self):
        for name in ("write", "replace", "fsync"):
            for exc in (OSError(errno.ENOSPC, "full"), KeyboardInterrupt()):
                with self.subTest(name=name, exc=type(exc).__name__), patch.object(diskq.os, name, side_effect=exc):
                    with self.assertRaises(type(exc)):
                        quota.save_state(self.root, {"sent": {}})
                self.assertEqual(list(self.root.glob("quota.json*.tmp")), [])
        self.assertFalse((self.root / "quota.json").exists())
        quota.save_state(self.root, {"sent": {"a": "b"}})
        self.assertEqual(quota.load_state(self.root)["sent"], {"a": "b"})

    def test_6_old_leftovers_go_and_a_write_in_progress_stays(self):
        old = [self.root / n for n in ("quota.json.11.22.tmp", "quota-weekly-cache.json.11.23.tmp")]
        keep = [self.root / n for n in ("quota.json.33.44.tmp", "quota-weekly-cache.json.33.45.tmp")]
        other = self.root / "tasks.json.11.24.tmp"
        for p in [*old, *keep, other]:
            p.write_text("{")
        for p in [*old, other]:
            os.utime(p, (self.now - 1.1 * DAY,) * 2)
        quota.report(self.root)
        self.assertEqual([p.exists() for p in [*old, *keep, other]], [False, False, True, True, True])


if __name__ == "__main__":
    unittest.main()
