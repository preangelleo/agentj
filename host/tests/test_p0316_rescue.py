"""0.31.6 rescue (R-0096 host part, R-0097): per-instance serve count, the awaiting_owner end state and one ticket for
repeated runs, version lag, the host fingerprint, and the multi-instance "behind" phone notice. Fake HOME / state only."""
import _hermetic  # noqa: F401,I001
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import auto_update, doctor, rescue_kit, update  # noqa: E402
from agentj.state import State  # noqa: E402
from _testtmp import TEST_TMP  # noqa: E402

HEX16 = r"^[0-9a-f]{16}$"
TICKET = "st_" + "A" * 22


def make_instances(home: pathlib.Path, *numbers):
    base = home / ".local/state/agentj"
    for n in numbers:
        root = pathlib.Path(f"{base}-{n}") if n > 1 else base
        root.mkdir(parents=True, exist_ok=True)
        (root / "host_x25519.key").write_bytes(b"k")
        (root / "config.json").write_text("{}")
    return base


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-0316-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.state = self.root / "state"
        self.state.mkdir()
        for p in (mock.patch.object(rescue_kit, "HOME", self.home), mock.patch.object(rescue_kit, "DIR", self.root / "rescue"),
                  mock.patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(self.state)}), mock.patch.object(rescue_kit, "say")):
            p.start()
            self.addCleanup(p.stop)


# ------------------------------------------------------------------ R-rescue-multi-instance-procs
class ServeProcs(Base):
    def procs(self, envs):
        pids = "\n".join(str(p) for p in envs)

        def run(argv, timeout=20, env=None):
            return (0, pids + "\n") if argv[0] == "pgrep" else (127, "")
        r = rescue_kit.Report()
        r.facts["os_kind"] = "other"
        with mock.patch.object(rescue_kit, "run", run), mock.patch.object(rescue_kit, "os_kind", lambda: "other"), \
                mock.patch.object(rescue_kit, "_proc_env", lambda pid: envs[int(pid)], create=True):
            rescue_kit.check_service(r)
        return [c for c in r.checks if c[0] == "serve_procs"]

    def test_two_instances_one_serve_each_is_info(self):
        base = make_instances(self.home, 1, 2)
        rows = self.procs({101: {}, 102: {"AGENTJ_INSTANCE": "2", "AGENTJ_STATE_DIR": f"{base}-2"}})
        self.assertEqual([s for _c, s, _t in rows], [rescue_kit.INFO], rows)
        self.assertIn("2 个实例各一个 serve", rows[0][2])
        self.assertIn("2 instances, one serve each", rows[0][2])

    def test_same_instance_twice_warns_with_a_fix(self):
        make_instances(self.home, 1, 2)
        rows = self.procs({101: {}, 102: {"AGENTJ_INSTANCE": "1"}})
        self.assertEqual([s for _c, s, _t in rows], [rescue_kit.WARN], rows)
        self.assertIn("agentj instances", rows[0][2])

    def test_serve_of_no_known_instance_warns(self):
        make_instances(self.home, 1, 2)
        rows = self.procs({101: {}, 102: {"AGENTJ_STATE_DIR": str(self.root / "elsewhere")}})
        self.assertEqual([s for _c, s, _t in rows], [rescue_kit.WARN], rows)
        rows = self.procs({101: {}, 102: {"AGENTJ_INSTANCE": "7"}})
        self.assertEqual([s for _c, s, _t in rows], [rescue_kit.WARN], rows)

    def test_unreadable_environment_falls_back_to_the_instance_count(self):
        make_instances(self.home, 1, 2)
        self.assertEqual([s for _c, s, _t in self.procs({101: None, 102: None})], [rescue_kit.INFO])
        self.assertEqual([s for _c, s, _t in self.procs({101: None, 102: None, 103: None})], [rescue_kit.WARN])

    def test_single_serve_says_nothing_as_before(self):
        make_instances(self.home, 1)
        self.assertEqual(self.procs({101: {}}), [])


# ------------------------------------------------------------------ R-rescue-awaiting-owner-terminal + R-rescue-host-id
class Desk:
    """A support endpoint: a message without `thread` opens a new ticket; `strict` = a server older than host_fp/doctor_sig."""

    def __init__(self, replies, strict=False):
        self.replies, self.strict = list(replies), strict
        self.posts, self.tickets, self.seq = [], [], 0

    def __call__(self, method, url, token=None, body=None, timeout=30):
        if url.endswith("/v1/install-sessions"):
            return 201, {"install_session_id": "aji_" + "x" * 30}
        if url.endswith("/v1/support/messages"):
            if self.strict:
                for k in body:
                    if k not in ("kind", "body", "attach", "lang", "thread", "install_md_version"):
                        return 400, {"error": "invalid", "field": k, "reason": "unknown_field"}
            self.posts.append(dict(body))
            self.seq += 1
            t = body.get("thread")
            if not t:
                t = "st_" + chr(ord("A") + len(self.tickets)) * 22
                self.tickets.append(t)
            return 201, {"thread": t, "seq": self.seq}
        if "/v1/support/threads/" in url:
            r = self.replies.pop(0) if self.replies else None
            self.seq += 1
            return 200, ({"messages": [{"seq": self.seq, "author": "support", "body": r}], "cursor": self.seq} if r
                         else {"messages": [], "cursor": self.seq})
        return 404, {}


def aedt_report():
    """The 12-10 AEDT case: two instances, one serve each, AI readiness unconfirmed."""
    r = rescue_kit.Report()
    r.facts.update(os="Linux test", os_kind="linux", service="agentj-2")
    r.checks += [("os", rescue_kit.INFO, "system"), ("service", rescue_kit.OK, "running"),
                 ("hostlog", rescue_kit.WARN, "relay 14"), ("harness", rescue_kit.WARN, "unconfirmed")]
    return r


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 1.0
        return self.t


class AwaitingOwner(Base):
    def flow(self, desk, report=aedt_report, lang="zh"):
        return rescue_kit.help_flow(lang, lambda *a, **k: None, lambda n: (True, "ok"), http=desk,
                                    diagnose_fn=lambda with_doctor=False: report(), clock=Clock())

    def test_offer_only_ends_awaiting_owner_not_failure(self):
        desk = Desk(["category: agent_down\nAGENTJ-ACTIONS: new_session"])
        res = self.flow(desk)
        self.assertEqual(res.get("state"), "awaiting_owner", res)
        self.assertTrue(res["ok"], "waiting for the owner's tap is not a failure")
        self.assertIn("下一步在手机上点确认，不要重复运行", res["text"])
        result = desk.posts[1]["body"]
        self.assertTrue(result.startswith("AGENTJ-RESCUE v1 [result]"))
        self.assertIn("awaiting_owner", result)
        self.assertIn("不要重复运行", result)
        res = self.flow(Desk(["AGENTJ-ACTIONS: new_session"]), lang="en")
        self.assertIn("Next step: confirm on your phone; don't run this again", res["text"])

    def test_a_failed_repair_with_an_offer_is_still_a_failure(self):
        res = rescue_kit.help_flow("zh", lambda *a, **k: None, lambda n: (False, "no"), http=Desk(["AGENTJ-ACTIONS: reconnect,new_session"]),
                                   diagnose_fn=lambda with_doctor=False: aedt_report(), clock=Clock())
        self.assertFalse(res["ok"])
        self.assertNotEqual(res.get("state"), "awaiting_owner")

    def test_three_runs_in_a_row_are_one_ticket_three_messages(self):
        desk = Desk(["AGENTJ-ACTIONS: new_session"] * 3)
        tickets = [self.flow(desk)["ticket"] for _ in range(3)]
        self.assertEqual(len(set(tickets)), 1, tickets)
        self.assertEqual(len(desk.tickets), 1, "one ticket")
        reports = [p for p in desk.posts if p["body"].startswith("AGENTJ-RESCUE v1 [help]")]
        self.assertEqual(len(reports), 3, "three messages")
        self.assertNotIn("thread", reports[0])
        self.assertEqual([p.get("thread") for p in reports[1:]], [tickets[0]] * 2)

    def test_a_new_ticket_after_30_minutes_or_another_diagnosis(self):
        desk = Desk(["AGENTJ-ACTIONS: new_session"] * 3)
        first = self.flow(desk)["ticket"]
        last = rescue_kit.DIR / "last-report.json"
        d = json.loads(last.read_text())
        d["at"] -= 31 * 60
        last.write_text(json.dumps(d))
        second = self.flow(desk)["ticket"]
        self.assertNotEqual(first, second)

        def other():
            r = aedt_report()
            r.checks.append(("service_enabled", rescue_kit.WARN, "not enabled"))
            return r
        self.assertNotIn(self.flow(desk, report=other)["ticket"], (first, second))
        self.assertEqual(len(desk.tickets), 3)

    def test_payload_fields_follow_the_contract(self):
        desk = Desk(["AGENTJ-ACTIONS: new_session"])
        self.flow(desk)
        p = desk.posts[0]
        self.assertRegex(p["doctor_sig"], HEX16)
        self.assertRegex(p["host_fp"], HEX16)
        want = hashlib.sha256("\n".join(sorted(["os:info", "hostlog:warn", "harness:warn"])).encode()).hexdigest()[:16]
        self.assertEqual(p["doctor_sig"], want)

    def test_an_older_support_desk_still_gets_the_report(self):
        desk = Desk(["AGENTJ-ACTIONS: new_session"], strict=True)
        res = self.flow(desk)
        self.assertEqual(res.get("state"), "awaiting_owner")
        self.assertNotIn("host_fp", desk.posts[0])
        self.assertTrue(desk.posts[0]["body"].startswith("AGENTJ-RESCUE v1 [help]"))


class HostFingerprint(Base):
    HOST_ID = "host_Zq3xR8vT2mK9pL4wN7bY"
    MID = "0123456789abcdef0123456789abcdef"

    def run_flow(self):
        desk = Desk(["AGENTJ-ACTIONS: new_session"])
        rescue_kit.help_flow("zh", lambda *a, **k: None, lambda n: (True, "ok"), http=desk,
                             diagnose_fn=lambda with_doctor=False: aedt_report(), clock=Clock())
        return desk

    def test_bound_host_uses_the_host_id_hash_only(self):
        (self.state / "cloud.json").write_text(json.dumps({"host_id": self.HOST_ID}))
        with mock.patch.object(rescue_kit, "_machine_id", lambda: self.MID, create=True):
            desk = self.run_flow()
        fp = hashlib.sha256(("agentj-rescue-fp-v1|" + self.HOST_ID).encode()).hexdigest()[:16]
        self.assertEqual(desk.posts[0]["host_fp"], fp)
        self.assertIn(fp, desk.posts[1]["body"], "the fingerprint is shown in [result]")
        wire = json.dumps(desk.posts)
        for raw in (self.HOST_ID, self.MID):
            self.assertNotIn(raw, wire)

    def test_unbound_host_uses_the_machine_id_hash(self):
        with mock.patch.object(rescue_kit, "_machine_id", lambda: self.MID, create=True):
            desk = self.run_flow()
        fp = hashlib.sha256(("agentj-rescue-fp-v1|machine|" + self.MID).encode()).hexdigest()[:16]
        self.assertEqual(desk.posts[0]["host_fp"], fp)
        self.assertNotIn(self.MID, json.dumps(desk.posts))
        with mock.patch.object(rescue_kit, "_machine_id", lambda: None, create=True):
            desk = self.run_flow()
        self.assertNotIn("host_fp", desk.posts[0], "no identity at all: no field")


# ------------------------------------------------------------------ R-rescue-version-lag
class VersionLag(Base):
    def check(self, installed, latest, auto=None):
        if latest is not None:
            (self.state / "update.json").write_text(json.dumps({"latest": latest, "checked": 1}))
        calls = []

        def run(argv, timeout=20, env=None):
            calls.append(argv)
            if argv[1:] == ["--instance", "1", "config", "auto-update", "status"] and auto is not None:
                return 0, json.dumps(auto) + "\n"
            return 127, ""
        r = rescue_kit.Report()
        r.facts["agentj_version"] = f"agentj {installed}"
        with mock.patch.object(rescue_kit, "run", run), mock.patch.object(rescue_kit, "agentj_bin", lambda: "/x/agentj"):
            rescue_kit.check_version(r)
        return [c for c in r.checks if c[0] == "version"], calls

    def test_releases_behind(self):
        f = rescue_kit.releases_behind
        self.assertEqual(f("agentj 0.30.55", "0.31.4"), 5)
        self.assertEqual(f("0.31.3", "0.31.5"), 2)
        self.assertEqual(f("0.31.4", "0.31.5"), 1)
        self.assertEqual(f("0.31.5", "0.31.5"), 0)
        self.assertEqual(f("0.31.6", "0.31.5"), 0)
        self.assertEqual(f("not installed", "0.31.5"), 0)
        self.assertEqual(f("0.31.5", None), 0)

    def test_two_behind_warns_with_the_update_path(self):
        make_instances(self.home, 1)
        rows, _ = self.check("0.30.55", "0.31.4")
        self.assertEqual([s for _c, s, _t in rows], [rescue_kit.WARN])
        self.assertIn("/update", rows[0][2])
        self.assertIn("agentj update apply", rows[0][2])

    def test_one_behind_or_offline_is_silent(self):
        self.assertEqual(self.check("0.31.4", "0.31.5")[0], [])
        self.assertEqual(self.check("0.31.4", None)[0], [], "never checked / offline: nothing")
        (self.state / "update.json").write_text(json.dumps({"latest": None, "why": "network"}))
        self.assertEqual(self.check("0.31.4", None)[0], [])

    def test_several_instances_report_instance_1_auto_update(self):
        make_instances(self.home, 1, 2)
        rows, calls = self.check("0.30.55", "0.31.4", {"enabled": False, "last": {"result": "failed", "reason": "busy"}})
        self.assertEqual([s for _c, s, _t in rows], [rescue_kit.WARN])
        self.assertIn("实例 1", rows[0][2])
        self.assertIn("instance 1", rows[0][2])
        self.assertIn("off", rows[0][2])
        self.assertIn("failed", rows[0][2])
        rows, _ = self.check("0.30.55", "0.31.4", {"enabled": True, "last": None})
        self.assertIn("on", rows[0][2])

    def test_doctor_update_row_names_the_update_path_when_two_behind(self):
        newer = {"current": "0.30.55", "latest": "0.31.4", "status": "newer", "why": "ok"}
        with mock.patch.object(update, "check", return_value=newer):
            row = doctor.check_update()
        self.assertEqual(row["status"], doctor.WARN)
        self.assertIn("/update", json.dumps(row, ensure_ascii=False))
        with mock.patch.object(update, "check", return_value={**newer, "current": "0.31.3"}):
            row = doctor.check_update()
        self.assertNotIn("/update", json.dumps(row, ensure_ascii=False), "one behind: as before")


# ------------------------------------------------------------------ R-0097
class BehindNotice(unittest.TestCase):
    DAY = 86400

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-0316b-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.st = State(pathlib.Path(tmp.name) / "state")
        self.st.root.mkdir(parents=True)
        self.n = [1, 2]
        for p in (mock.patch("agentj.instance.numbers", lambda home=None: list(self.n)),
                  mock.patch.object(update, "auto_enabled", lambda st: True),
                  mock.patch.object(update, "installed_version", lambda: "0.31.3")):
            p.start()
            self.addCleanup(p.stop)

    def latest(self, v):
        rec = update.read_rec(self.st)
        rec["latest"] = v
        self.st.write_private(self.st.root / "update.json", json.dumps(rec).encode())

    def test_once_per_version_after_three_days_behind(self):
        f, t0 = auto_update.behind_notice, 1_000_000.0
        self.latest("0.31.5")
        self.assertIsNone(f(self.st, now=t0), "the first sight only starts the clock")
        self.assertIsNone(f(self.st, now=t0 + 2 * self.DAY))
        note = f(self.st, now=t0 + 3 * self.DAY + 1)
        self.assertIn("这台主机的 Agent J 已落后，请发 /update", note)
        self.assertIn("This computer's Agent J is behind; send /update", note)
        self.assertIsNone(f(self.st, now=t0 + 4 * self.DAY), "once per version")
        self.latest("0.31.6")
        self.assertIsNotNone(f(self.st, now=t0 + 5 * self.DAY), "a newer version: once more")
        self.assertIsNone(f(self.st, now=t0 + 6 * self.DAY))

    def test_an_upgrade_restarts_the_clock(self):
        f, t0 = auto_update.behind_notice, 1_000_000.0
        self.latest("0.31.5")
        f(self.st, now=t0)
        with mock.patch.object(update, "installed_version", lambda: "0.31.4"):
            self.assertIsNone(f(self.st, now=t0 + 3 * self.DAY + 1), "instance 1 upgraded in between")
            self.assertIsNone(f(self.st, now=t0 + 5 * self.DAY))
            self.assertIsNotNone(f(self.st, now=t0 + 6 * self.DAY + 2))

    def test_serve_asks_for_it_off_the_event_loop(self):
        import inspect
        from agentj import serve
        self.assertIn("to_thread(auto_update.behind_notice", inspect.getsource(serve.Host.update_loop))

    def test_one_instance_or_up_to_date_never(self):
        f, t0 = auto_update.behind_notice, 1_000_000.0
        self.latest("0.31.5")
        self.n = [1]
        self.assertIsNone(f(self.st, now=t0))
        self.assertIsNone(f(self.st, now=t0 + 10 * self.DAY))
        self.n = [1, 2]
        self.latest("0.31.3")
        self.assertIsNone(f(self.st, now=t0))
        self.assertIsNone(f(self.st, now=t0 + 10 * self.DAY))


if __name__ == "__main__":
    unittest.main()
