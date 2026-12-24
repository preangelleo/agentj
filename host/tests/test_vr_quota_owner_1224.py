"""vr-cloud-quota-owner-1224: a usage reading belongs to the account that produced it.

Three Claude accounts are registered: 主号 (the stored /login), 备用1 and 备用2 (tokens). The registry's account in use is
备用1, the main conversation often still runs on 主号. Each session is a real process here: a stand-in Claude Code with its
own environment and registry row that runs the real status-line command, so the account is read the way it is on a host.

Also: a task finds its company by the real folder name (shown redacted), and a To-do number that looks like a phone number
stays findable while phone numbers in the text stay hidden.

Hermetic: temporary HOME / CLAUDE_CONFIG_DIR / state, synthetic tokens and numbers; nothing real is read."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from agentj import accounts, busy, claude_statusline as tap, jcards, jcards_todo, privacy, quota, serve, shared, workflows  # noqa: E402

DAY = 86400
MAIN, B1, B2 = "17b266d2", "f8fbcc05", "004c3a56"
NAMES = {MAIN: "主号", B1: "备用1", B2: "备用2"}
TOKENS = {B1: "synthetic-token-one", B2: "synthetic-token-two"}
SID, SID2 = "e5d4b224-26ad-4f20-9804-c7a3495c8393", "aaaaaaaa-26ad-4f20-9804-c7a3495c8393"
UUID = "11111111-2222-3333-4444-555555555555"
PHONE = "13812345678"

SESSION = """
import json, os, pathlib, subprocess, sys, time
reg = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR']) / 'sessions'
reg.mkdir(parents=True, exist_ok=True)
(reg / f'{os.getpid()}.json').write_text(json.dumps({'pid': os.getpid(), 'sessionId': sys.argv[1], 'cwd': os.getcwd()}))
for line in sys.stdin:
    subprocess.run([sys.executable, '-P', '-m', 'agentj.claude_statusline', 'tap', sys.argv[2]], input=line.encode(), check=True)
    print('done', flush=True)
"""


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Env(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.root = self.home / "state"
        self.root.mkdir(mode=0o700)
        self.cc = self.home / "cc"
        self.cc.mkdir()
        p = patch.dict(os.environ, {"HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.cc), "CODEX_HOME": str(self.home / "codex")})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        self.meta = self.home / "tap-meta.json"
        self.meta.write_text(json.dumps({"enabled": True, "state_root": str(self.root)}))
        self.now = time.time()
        self.r_main, self.r_b1, self.r_b2 = (int(self.now + d * DAY) for d in (1.1, 5.2, 3.4))
        self.sessions = {}
        self.addCleanup(self.quit)
        self.login(UUID)
        self.registry()

    def login(self, uuid):
        (self.cc / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": uuid}}))

    def registry(self, active=B1, known=(MAIN, B1, B2), resets=None, **last):
        """`known` accounts have an older kept reading: 主号 40 %, 备用1 21 %, 备用2 12 %, read 50 minutes ago."""
        resets = {MAIN: self.r_main, B1: self.r_b1, B2: self.r_b2, **(resets or {})}
        items = [{"id": i, "name": NAMES[i], "method": "login" if i == MAIN else "token", "added": 1, "last_quota": last.get(NAMES[i])}
                 for i in (MAIN, B1, B2)]
        (self.root / "accounts.json").write_text(json.dumps({"v": 1, "harness": {
            "claude": {"active": active, "switched": self.now - 3600, "items": items}, "codex": {"active": None, "items": []}}}))
        slots = self.root / "accounts" / "claude"
        slots.mkdir(parents=True, exist_ok=True)
        for d in (slots.parent, slots):
            d.chmod(0o700)
        for i, t in TOKENS.items():
            (slots / f"{i}.token").write_text(t)
            (slots / f"{i}.token").chmod(0o600)
        old = {MAIN: 40.0, B1: 21.0, B2: 12.0}
        (self.root / "quota-weekly-cache.json").write_text(json.dumps({f"claude:{i}": {
            "harness": "claude", "source": "statusline", "status": "ok", "used_pct": old[i], "reset_at": resets[i],
            "source_at": self.now - 3000} for i in known}))
        getattr(accounts, "_BOUND", set()).clear()
        getattr(accounts, "bind_login", lambda root: None)(self.root)

    def activate(self, iid):
        d = json.loads((self.root / "accounts.json").read_text())
        d["harness"]["claude"].update(active=iid, switched=time.time())
        (self.root / "accounts.json").write_text(json.dumps(d))

    # ---- a Claude Code session: a process of its own
    def session(self, account, sid=SID, token=None):
        self.quit(sid)
        env = {k: v for k, v in os.environ.items() if k != accounts.TOKEN_ENV}
        env["PYTHONPATH"] = str(HERE.parent)
        if token or account in TOKENS:
            env[accounts.TOKEN_ENV] = token or TOKENS[account]
        self.sessions[sid] = subprocess.Popen([sys.executable, "-c", SESSION, sid, str(self.meta)], env=env, text=True,
                                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        return self.sessions[sid].pid

    def quit(self, sid=None):
        for s in [sid] if sid else list(self.sessions):
            p = self.sessions.pop(s, None)
            if p:
                p.stdin.close()
                p.wait(10)
                p.stdout.close()

    def answers(self, pct, reset, sid=SID, h5=None):
        """The session's model answers now; Claude Code redraws its status line with these numbers."""
        t = self.cc / "projects" / "-work" / f"{sid}.jsonl"
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(json.dumps({"type": "assistant", "timestamp": iso(time.time()), "message": {"model": "claude-synthetic"}}) + "\n")
        limits = {"seven_day": {"used_percentage": pct, "resets_at": reset}}
        if h5 is not None:
            limits["five_hour"] = {"used_percentage": h5, "resets_at": int(self.now + 3 * 3600)}
        p = self.sessions[sid]
        p.stdin.write(json.dumps({"session_id": sid, "model": {"id": "claude-synthetic"}, "rate_limits": limits}) + "\n")
        p.stdin.flush()
        self.assertEqual(p.stdout.readline().strip(), "done")

    def host(self, sid=SID):
        p = self.sessions.get(sid)
        return NS(st=NS(root=self.root), preferences={}, meter_state=None,
                  agent=NS(kind="claude", cfg={"session_mode": "shared"}, session={"sessionId": sid, **({"pid": p.pid} if p else {})}))

    # ---- what the owner sees
    def report(self, host=None):
        rep = asyncio.run(quota._handle(host or self.host(), {"op": "quota"}, self.root, {}))
        return rep, next(a for a in rep["harnesses"] if a["harness"] == "claude")

    def page(self, sid=SID):
        a = NS(host=NS(st=NS(root=self.root)), session=self.host(sid).agent.session, compacted_at=None, transcript=None)
        with patch.object(tap, "active", return_value=True):
            return shared.SharedClaudeAgent._read_native(a)

    def phone_rows(self, host=None):
        with patch("agentj.keys.scan", return_value={}):
            v = accounts.phone_view(host or self.host())["claude"]
        return v, {r["id"]: r["quota"] for r in v["items"]}

    def kept(self):
        c = json.loads((self.root / "quota-weekly-cache.json").read_text())
        return {i: (c.get(f"claude:{i}") or {}).get("used_pct") for i in (MAIN, B1, B2)}

    def log(self):
        p = self.root / "host.log"
        return [e for e in map(json.loads, p.read_text().splitlines()) if e.get("ev") == "quota_foreign_reading"] if p.exists() else []


class WhoseReading(Env):
    def test_1_main_conversation_on_main_while_backup1_is_the_account_in_use(self):
        self.session(MAIN)
        self.answers(61, self.r_main, h5=33)
        rep, a = self.report()
        self.assertEqual(self.kept(), {MAIN: 61.0, B1: 21.0, B2: 12.0})
        self.assertEqual((a["main_account"], a["new_tasks"]), ({"id": MAIN, "name": "主号"}, {"id": B1, "name": "备用1"}))
        self.assertEqual((a["main"]["used_pct"], a["main"]["status"], a["main"]["h5"]["used_pct"]), (61.0, "ok", 33.0))
        zh, en = quota.render(rep, "zh"), quota.render(rep, "en")
        self.assertIn("Claude Code · 主号: 已用 61%", zh.splitlines()[0])
        self.assertIn("主会话在用「主号」；新任务会用「备用1」", zh)
        self.assertIn("main conversation on 「主号」; new tasks use 「备用1」", en)
        self.assertRegex(zh, r"备用2: 上次读到 12%（\d\d-\d\d \d\d:\d\d）")
        week = self.page()["week"]
        self.assertEqual((week["pct"], week["account"], week["tasks"]), (61, "主号", "备用1"))
        v, rows = self.phone_rows()
        self.assertEqual((v["active"], v["main"]), (B1, MAIN))
        self.assertEqual((rows[MAIN]["pct"], rows[MAIN].get("old")), (61.0, None))
        self.assertEqual([(rows[i]["pct"], rows[i]["old"], bool(rows[i]["at"])) for i in (B1, B2)], [(21.0, True, True), (12.0, True, True)])

    def test_1_rows_of_the_other_accounts_follow_their_newest_reading(self):
        """The phone's account page showed 「上次读到」 of the last switch for ever: it never looked at the kept readings."""
        self.registry(**{"备用2": {"pct": 5.0, "window": "week", "at": int(self.now - 2 * DAY), "reset_at": self.r_b2}})
        self.session(B2, SID2)
        self.answers(34, self.r_b2, SID2)
        self.assertEqual(self.phone_rows()[1][B2]["pct"], 34.0)
        first = self.phone_rows()[1][B2]["at"]
        time.sleep(1.1)
        self.answers(34, self.r_b2, SID2)                # the same number, read again later: the time moves on
        self.assertGreater(self.phone_rows()[1][B2]["at"], first)

    def test_2_two_accounts_with_the_same_reset(self):
        self.registry(resets={MAIN: self.r_b1})
        self.session(MAIN)
        self.answers(61, self.r_b1)
        self.report()
        self.assertEqual(self.kept(), {MAIN: 61.0, B1: 21.0, B2: 12.0})
        self.session(None, SID2, token="somebody-elses-token")         # no sign-in to go by, and the reset fits two
        self.answers(77, self.r_b1, SID2)
        rep, _ = self.report()
        self.assertEqual(self.kept(), {MAIN: 61.0, B1: 21.0, B2: 12.0}, "never guessed")
        self.assertEqual(rep["unknown_reading"]["pct"], 77.0)

    def test_3_account_changed_half_way(self):
        self.registry(known=())                          # nothing known yet: only the sign-in can tell
        self.session(B1)
        self.answers(30, self.r_b1)
        self.activate(B2)                                # the owner switches; the open conversation stays on 备用1
        self.answers(31, self.r_b1)
        _, a = self.report()
        self.assertEqual(self.kept(), {MAIN: None, B1: 31.0, B2: None})
        self.assertEqual((a["main_account"]["name"], a["new_tasks"]["name"]), ("备用1", "备用2"))
        self.session(B2)                                 # restarted: now on 备用2, still drawing the old numbers once
        self.answers(31, self.r_b1)
        self.answers(8, self.r_b2)
        _, a = self.report()
        self.assertEqual((self.kept()[B1], self.kept()[B2]), (31.0, 8.0))
        self.assertNotIn("main_account", a)

    def test_3_reading_of_the_account_in_use_from_before_the_switch_counts(self):
        self.registry(active=MAIN, known=())
        self.session(B2)
        self.answers(44, self.r_b2)
        self.activate(B2)
        _, a = self.report()
        self.assertEqual((a["used_pct"], a["status"]), (44.0, "ok"))

    def test_4_background_task_on_backup2(self):
        exe = self.home / "bin" / "claude"
        exe.parent.mkdir()
        ev = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
            "seven_day": {"utilization": 0.19, "resetsAt": int(self.now + 6 * DAY)}}}}         # a reset nobody has yet
        exe.write_text(f"#!/bin/sh\necho '{json.dumps(ev)}'\n")
        exe.chmod(0o755)
        env = {**os.environ, "PYTHONPATH": str(HERE.parent), "AGENTJ_STATE_DIR": str(self.root), "XDG_CONFIG_HOME": str(self.home / "config"),
               accounts.TOKEN_ENV: TOKENS[B2]}
        boot = ("from agentj import busy, resource_policy\nbusy.wait_capacity = lambda stop, path=None, interval=5: True\n"
                "resource_policy.work_argv = lambda argv: list(argv)\nfrom agentj.cli import main\nmain()\n")
        r = subprocess.run([sys.executable, "-c", boot, "busy", "run", "--who", "x", "--label", "y", "--", str(exe), "-p", "hi"],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rate_limit_event", r.stdout)
        self.assertEqual(self.kept(), {MAIN: 40.0, B1: 21.0, B2: 19.0})
        self.assertEqual(self.phone_rows()[1][B2]["pct"], 19.0)
        line = json.dumps(ev).replace("0.19", "0.23").encode()
        line = line.replace(str(int(self.now + 6 * DAY)).encode(), str(int(self.now + 2.2 * DAY)).encode())
        # a command with a sign-in of its own does not run on this environment's account
        quota.line_booker(self.root, env, ["sh", "-c", "CLAUDE_CODE_OAUTH_TOKEN=x claude -p hi"])(line)
        self.assertEqual(self.kept()[B2], 19.0)

    def test_5_source_unknown(self):
        self.session(None, token="somebody-elses-token")
        self.answers(77, int(self.now + 2.2 * DAY))      # nobody's reset
        rep, a = self.report()
        self.assertEqual(self.kept(), {MAIN: 40.0, B1: 21.0, B2: 12.0})
        self.assertEqual(a["main_account"], {"id": None, "name": None})
        zh, en = quota.render(rep, "zh"), quota.render(rep, "en")
        self.assertIn("主会话不知道是哪个账号；新任务会用「备用1」", zh)
        self.assertRegex(zh, r"不知道是哪个账号：上次读到 77%（\d\d-\d\d \d\d:\d\d）")
        self.assertIn("main conversation: account unknown; new tasks use 「备用1」", en)
        self.assertEqual(self.phone_rows()[0]["main"], "")
        self.assertEqual((self.page()["week"]["session"], self.page()["week"]["tasks"]), ("", "备用1"))
        self.assertIsNone(quota.book_event(self.root, None, {"status": "allowed", "unifiedWindows": {
            "seven_day": {"utilization": 0.5, "resetsAt": int(self.now + 2.2 * DAY)}}}))
        self.assertEqual({e["result"] for e in self.log()}, {"dropped"})

    def test_5_another_login_is_not_the_registered_one(self):
        self.session(MAIN)
        self.login("99999999-2222-3333-4444-555555555555")             # /login of somebody else on this computer
        self.answers(77, int(self.now + 2.2 * DAY))
        self.report()
        self.assertEqual(self.kept()[MAIN], 40.0)

    def test_6_old_reading_past_its_reset(self):
        gone = {"pct": 93.0, "window": "week", "at": int(self.now - 5 * DAY), "reset_at": int(self.now - DAY)}
        self.registry(known=(B1,), **{"主号": gone, "备用2": gone})
        self.session(MAIN)
        rep, a = self.report()
        rows = {r["id"]: r["quota"] for r in a["accounts"]}
        self.assertTrue(rows[MAIN]["passed"] and rows[B2]["passed"] and rows[B2]["old"])
        self.assertRegex(quota.render(rep, "zh"), r"备用2: 上次读到 93%（\d\d-\d\d \d\d:\d\d），已重置，等新读数")
        self.assertNotIn("已用 93%", quota.render(rep, "zh"))
        self.assertIn("reset since; waiting for a new reading", quota.render(rep, "en"))
        self.assertTrue(self.phone_rows()[1][B2]["passed"])
        self.answers(93, int(self.now - DAY))
        week = self.page()["week"]
        self.assertTrue(week["passed"] and week["stale"])

    def test_7_after_a_host_restart(self):
        self.session(MAIN)
        self.answers(61, self.r_main)
        self.report()
        # a new host process: nothing left in memory
        code = ("import json,sys\nfrom types import SimpleNamespace as NS\nfrom agentj import quota\n"
                "h=NS(st=NS(root=sys.argv[1]),agent=NS(kind='claude',cfg={'session_mode':'shared'},session={'sessionId':sys.argv[2],'pid':int(sys.argv[3])}))\n"
                "print(json.dumps(quota.report(sys.argv[1],session=sys.argv[2],using=quota.in_use(h))))")
        out = subprocess.run([sys.executable, "-c", code, str(self.root), SID, str(self.sessions[SID].pid)], capture_output=True, text=True,
                             env={**os.environ, "PYTHONPATH": str(HERE.parent)}, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        a = next(x for x in json.loads(out.stdout)["harnesses"] if x["harness"] == "claude")
        self.assertEqual((a["main_account"]["name"], a["main"]["used_pct"]), ("主号", 61.0))
        self.assertEqual(self.kept(), {MAIN: 61.0, B1: 21.0, B2: 12.0})
        self.quit()                                      # the conversation is closed too: its last reading keeps its owner
        self.assertEqual(self.report(self.host())[1]["main_account"]["name"], "主号")

    def test_renewed_token_keeps_the_running_session(self):
        self.session(B1)
        accounts.on_rescue_token(self.root, bytearray(b"sk-ant-oat01-" + b"x" * 60))
        self.answers(35, int(self.now + 6 * DAY))
        self.report()
        self.assertEqual(self.kept()[B1], 35.0)

    def test_own_process_uses_its_launch_account(self):
        own = lambda acct, rc=None: NS(st=NS(root=self.root), agent=NS(kind="claude", cfg={}, proc=NS(quota_account=acct, returncode=rc)))
        self.assertEqual([quota.in_use(own(x)) for x in (MAIN, B1, None)], [MAIN, B1, ""])
        self.assertIsNone(quota.in_use(own(MAIN, 0)), "no process, nothing in use")


class LogAndSecrets(Env):
    def test_log_only_when_something_changed(self):
        sids = [f"{i:08d}-26ad-4f20-9804-c7a3495c8393" for i in range(6)]
        d = self.root / "claude-statusline"
        d.mkdir()
        def redraw(pct):
            for s in sids:
                (d / f"{s}.json").write_text(json.dumps({"session_id": s, "week": {"pct": pct, "reset": self.r_main}, "h5": None}))
                quota.claude_source(self.root)
        redraw(50)
        redraw(49)
        redraw(50)
        self.assertEqual([e["result"] for e in self.log()], ["booked"], "six sessions, one account, one result")
        redraw(51)
        self.assertEqual(len(self.log()), 2)

    def test_no_sign_in_reaches_a_page_a_log_or_the_status_line_file(self):
        self.session(MAIN)
        self.answers(61, self.r_main)
        accounts.on_rescue_token(self.root, bytearray(b"sk-ant-oat01-" + b"x" * 60))
        rep, _ = self.report()
        reg = json.loads((self.root / "accounts.json").read_text())["harness"]["claude"]["items"]
        prints = [i["fp"] for i in reg if i.get("fp")] + [x for i in reg for x in i.get("fps", [])]
        self.assertEqual(len(prints), 2)
        shown = json.dumps([rep, self.phone_rows()[0], self.page()]) + quota.render(rep)
        for p in self.root.rglob("*"):
            if p.is_file() and p.suffix != ".token" and p.name != "accounts.json":
                shown += p.read_text(errors="replace")
        for x in (*prints, *TOKENS.values(), "sk-ant-oat01-", UUID):
            self.assertNotIn(x, shown)
        self.assertFalse([x for x in (*TOKENS.values(), "sk-ant-oat01-", UUID) if x in json.dumps(reg)])


class Companies(unittest.TestCase):
    """§6: two companies whose folders differ only in what redaction hides."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(os.path.realpath(tmp.name))
        self.folders = [f"shop-{PHONE}", "shop-13987654321"]
        for f in self.folders:
            (self.dir / f / "out").mkdir(parents=True)
        self.pic = {"root": str(self.dir), "items": [{"folder": f, "wdb": True, "ceo": f"ceo{i}", "company": None, "agents": []}
                                                     for i, f in enumerate(self.folders)]}

    def test_busy_folder_and_company_by_the_real_folder(self):
        state = self.dir / "state"
        state.mkdir()
        busy.write_item(state, busy.item("cli:one", "writer", "temp", cwd=str(self.dir / self.folders[1] / "out")))
        busy.write_item(state, busy.item("cli:two", "helper", "temp", workflow=self.folders[0]))
        items = busy.read_items(state)
        self.assertEqual(workflows.busy_folders(items, str(self.dir), {}), {self.folders[1]})
        b = busy.Board(None)
        b.outside = items
        host = NS(busy=b, st=NS(agent_name=lambda: "J"), wf=NS(last=self.pic))
        msg = serve.Host.busy_msg(host)
        by = {t["who"]: t for t in msg["tasks"]}
        self.assertEqual((by["writer"]["parent"], by["helper"]["parent"]), ("ceo1", "ceo0"))
        self.assertNotEqual(by["writer"]["workflow"], by["helper"]["workflow"])
        for text in (json.dumps(msg), json.dumps(b.items())):
            self.assertNotIn(PHONE, text)
            self.assertNotIn("13987654321", text)

    def test_a_key_in_a_folder_name_is_never_kept(self):
        it = busy.item("cli:x", "w", "temp", cwd="/work/AKIA" + "Q3EGRKX7" + "PLM2VN4B")
        self.assertNotIn("Q3EGRKX7", json.dumps(it))


class TodoNumbers(unittest.TestCase):
    """§7: `t13812345678` is a number of the list, not somebody's phone."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        jcards._save_switches(self.root, {"todo": True})
        self.file = jcards.data_dir(self.root, "todo") / "todo.json"
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.id = "t" + PHONE
        self.file.write_text(json.dumps({"items": [
            {"id": self.id, "text": f"给 {PHONE} 回电话", "done": False},
            {"id": "t2", "text": "然后写纪要", "done": False, "start": {"after": self.id}}]}, ensure_ascii=False))

    def test_number_is_shown_whole_and_found_again(self):
        got = jcards_todo.change(self.root, "edit", entry=self.id, note="已约")
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["item"]["id"], self.id)
        rows, _ = jcards_todo.phone_items(self.file.read_bytes(), "zh", root=self.root)
        by = {r["id"]: r for r in rows}
        self.assertEqual(by["t2"]["start"]["id"], self.id)
        page = jcards.phone_get(self.root, "todo", "zh")
        self.assertIn(self.id, [i["id"] for i in page["items"]])
        self.assertEqual(busy.task_meta({"todo": self.id}), {"todo": self.id})

    def test_phone_number_in_the_text_stays_hidden(self):
        got = jcards_todo.change(self.root, "edit", entry=self.id, note="已约")
        self.assertNotIn(PHONE, got["item"]["text"])
        page = jcards.phone_get(self.root, "todo", "zh")
        self.assertFalse([i for i in page["items"] if PHONE in i["text"]])
        self.assertEqual(privacy.redact(f"电话 {PHONE}"), "电话 <phone>")

    def test_a_key_shaped_number_is_still_hidden(self):
        key = "AKIA" + "Q3EGRKX7" + "PLM2VN4B"
        self.assertNotIn("Q3EGRKX7", privacy.identifier(key))


if __name__ == "__main__":
    unittest.main()
