"""0390 (support ticket st_XSyV, 0.30.87 macOS): the main harness (DeepSeek Harness) kept answering HTTP 401; every phone
request to switch went to that same failing model, so nothing switched; the eventual switch waited the full 3-minute
handoff for a harness that could not write one; there was no host-level way to keep a harness out of switching.

- switch_quick.parse: exact short 「切换到 GPT 6.2」 / "switch to Codex" / `/switch-harness codex` → a harness id; anything
  longer or vaguer stays with the main Agent (P155 unchanged).
- serve: while the main Agent is failing (last turn failed / down / auth), a paired owner phone's switch command is answered
  by the host at once (interim card) and launched as the gated switch job — no model, no Agent turn. Healthy Agent → the
  message goes to the Agent as before. A disabled target is refused by the host.
- job: the way-back probe already failed (e.g. "auth") → no handoff turn, no 180 s wait; handoff=skipped, the receipt says
  who answers now, what the new Agent got and why the old one is unavailable.
- agent_kimi.probe (Kimi / Qwen / DeepSeek Harness): a provider 401 at the prompt is "auth", not native_failed.
- agent.disabled_harnesses: refused by request / worker / host_job; listed but never probed by the scan; never a quota task
  hand-off or failover target. agent.fallback_skip: the read-only fallback diagnosis skips those layers.
- QA-J 0.30.90: the page sends `say`, not `msg` — PhoneDispatch drives a paired phone resumed through the real hello frame
  and sends `say` / `msg` through serve's dispatch (failing Agent → host card, no model; healthy → the Agent; not owner,
  unpaired, seat, attachment → never the host's). Hint: only installed, not turned-off harnesses.
Run (in host/tests): TMPDIR=~/.cache/… ../.venv/bin/python -m unittest test_p0390_switch_on_401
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
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import agent_kimi, diskq, fallback, preferences, quota, serve, slash, switch_harness as sw, switch_quick  # noqa: E402
from agentj.preference_values import ConfigError  # noqa: E402
from test_p155_switch_harness import UP, Clock, FakeServe, mk_state  # noqa: E402
from test_p305_kimi import FAKE  # noqa: E402


def set_pref(key, value):
    preferences.path().parent.mkdir(parents=True, exist_ok=True)
    preferences.path().write_text(preferences.edit(preferences.read()[0], key, value))


class PrefCase(unittest.TestCase):
    def setUp(self):
        preferences.path().unlink(missing_ok=True)
        self.addCleanup(preferences.path().unlink, missing_ok=True)


class Parse(unittest.TestCase):
    def test_exact_phrases_name_a_harness(self):
        for text, want in (("切换到 GPT 6.2", ("plain", "codex")), ("切换至 GPT 6.2", ("plain", "codex")),
                           ("切回 Claude Code", ("plain", "claude")), ("请帮我切换到Codex。", ("plain", "codex")),
                           ("switch to codex", ("plain", "codex")), ("Switch back to Claude Code!", ("plain", "claude")),
                           ("换成 gpt-6.2-sol", ("plain", "codex")), ("切换到千问", ("plain", "qwen")),
                           ("切到 DeepSeek Harness", ("plain", "dsh")),
                           ("/switch-harness codex", ("slash", "codex")), ("/switch-harness 切换到 GPT 6.2", ("slash", "codex")),
                           ("/switch-harness", ("slash", None)), ("/switch-harness 看看哪个能用", ("slash", None))):
            self.assertEqual(switch_quick.parse(text), want, text)

    def test_anything_else_stays_with_the_agent(self):
        for text in ("切换到 Codex 然后继续刚才的任务", "帮我看看 codex 怎么配置", "codex", "切到 OpenCode 火山方舟",
                     "为什么切换到 codex 失败了", "切换到 Codex\n再跑一次测试", "switch to codex and rerun the tests", ""):
            self.assertIsNone(switch_quick.parse(text), text)


class Prefs(PrefCase):
    def test_validation(self):
        for good in ([], ["dsh"], ["dsh", "kimi"]):
            preferences.validate({"agent": {"disabled_harnesses": good}})
        for bad in (["deepseek"], ["dsh", "dsh"], "dsh"):
            with self.assertRaises(ConfigError):
                preferences.validate({"agent": {"disabled_harnesses": bad}})
        preferences.validate({"agent": {"fallback_skip": ["deepseek", "local"]}})
        with self.assertRaises(ConfigError):
            preferences.validate({"agent": {"fallback_skip": ["dsh"]}})

    def test_phone_may_write_both(self):
        self.assertIn("agent.disabled_harnesses", serve.PREF_SET_KEYS)
        self.assertIn("agent.fallback_skip", serve.PREF_SET_KEYS)

    def test_disabled_reads_the_config_last_good_then_fails_open(self):
        self.assertEqual(sw.disabled(), frozenset())
        set_pref("agent.disabled_harnesses", ["dsh"])
        self.assertEqual(sw.disabled(), {"dsh"})
        self.assertEqual(sw.disabled({"agent": {"disabled_harnesses": ["kimi"]}}), {"kimi"})   # serve's validated copy wins
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d, \
                mock.patch.object(preferences, "State", lambda: SimpleNamespace(root=pathlib.Path(d))):
            preferences.path().write_text("{not json5")
            self.assertEqual(sw.disabled(), frozenset())      # nothing readable at all: never blocks an escape
            good = preferences.runtime(preferences.State())
            good.parent.mkdir(parents=True)
            good.write_text('{"agent": {"disabled_harnesses": ["dsh"]}}')
            self.assertEqual(sw.disabled(), {"dsh"})          # a half-written file never lifts the owner's list (F3)
            preferences.path().unlink()
            set_pref("agent.disabled_harnesses", ["dsh", "codex"])   # written straight into the file, serve never applied it
            self.assertEqual(sw.disabled(), {"dsh"})          # serve's last good copy wins over the raw file (R2-1)

    def test_neither_direction_needs_a_card(self):
        from agentj import ctl_auth
        on = lambda v: {"agent": {"disabled_harnesses": v}}          # noqa: E731
        sk = lambda v: {"agent": {"fallback_skip": v}}               # noqa: E731
        for old, new in ((on([]), on(["codex"])), (on(["dsh"]), on(["dsh", "codex"])), (on(["dsh"]), on([])),
                         (sk(["deepseek"]), sk([])), (sk([]), sk(["deepseek"]))):
            self.assertEqual(ctl_auth.security_changes(old, new), [])


def probe_by(ok, reason="auth"):
    def fn(only=None, model=None, timeout=60, **kw):
        return {"harnesses": [{"name": n, "installed": True, "version": "1.0", "callable": n in only and n in ok,
                               **({} if n in ok else {"probe_reason": reason})} for n in sw.harness.NAMES]}
    return fn


class FailingServe(FakeServe):
    """serve's status while the live dsh session keeps failing (its last turn failed)."""

    def __call__(self, req):
        r = super().__call__(req)
        if req["cmd"] == "status" and self.kind == "dsh":
            r = {**r, "agent_turn_failed": True}
        return r


class Job(PrefCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory(prefix="p0390-st-")
        self.addCleanup(self.tmp.cleanup)
        unit = pathlib.Path(self.tmp.name) / "units"
        for p in (mock.patch.object(sw, "receipt_path", side_effect=lambda name=sw.RECEIPT: unit / ("agentj." + name)),
                  mock.patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(pathlib.Path(self.tmp.name) / "state")})):
            p.start()
            self.addCleanup(p.stop)
        self.clock = Clock()

    def run_job(self, st, fake, target, probe):
        return sw.worker(st, target, None, probe=probe, ctl=fake, restart=fake.restart, status=UP,
                         ready=lambda st, limit: "idle", sleep=self.clock.sleep, clock=self.clock)

    def test_broken_old_harness_skips_the_handoff_wait_and_receipt_says_recovered(self):
        st = mk_state(self.tmp.name, "dsh")
        fake = FailingServe(st, "dsh")
        self.assertEqual(self.run_job(st, fake, "codex", probe_by({"codex"}, "auth")), 0)
        self.assertNotIn("harness_handoff", [c["cmd"] for c in fake.calls])      # dsh was never asked to write
        self.assertLess(self.clock.t, 60)                                       # no 180 s handoff wait
        rec = sw.read_receipt(st)
        self.assertEqual((rec["status"], rec["handoff"], rec["back"]), ("ok", "skipped", "auth"))
        self.assertTrue(any("不再等它写交接" in t for t in fake.sent), fake.sent)
        text = sw._say_receipt(rec, "zh")
        self.assertIn("已恢复：现在由 Codex 回答", text)
        self.assertIn("DeepSeek Harness 不可用，没有等交接", text)
        self.assertIn("DeepSeek Harness 目前仍不可用", text)
        self.assertNotIn("。。", text)
        self.assertIn("Recovered: Codex answers from now on.", sw._say_receipt(rec, "en"))
        self.assertEqual(sw._result_meta(rec)["handoff"], "skipped")
        hello = [c for c in fake.calls if c["cmd"] == "harness_hello"]
        self.assertEqual(hello[0]["handoff"], "none")                           # the new one gets the local excerpt path

    def test_probe_failure_alone_still_asks_the_live_session(self):
        st = mk_state(self.tmp.name, "dsh")
        fake = FakeServe(st, "dsh")                     # live session not seen failing: the probe may be a false negative
        self.run_job(st, fake, "codex", probe_by({"codex"}, "auth"))
        self.assertIn("harness_handoff", [c["cmd"] for c in fake.calls])

    def test_healthy_old_harness_still_writes_the_handoff(self):
        st = mk_state(self.tmp.name, "claude")
        fake = FakeServe(st, "claude")
        self.run_job(st, fake, "codex", probe_by({"claude", "codex"}))
        self.assertIn("harness_handoff", [c["cmd"] for c in fake.calls])
        self.assertNotIn("Recovered", sw._say_receipt({**sw.read_receipt(st), "handoff": "ok"}, "en"))

    def test_timeout_receipt_shows_recovery_state(self):
        rec = {"status": "ok", "from": "dsh", "target": "codex", "at": time.time(), "handoff": "timeout", "back": "native_failed"}
        text = sw._say_receipt(rec, "zh")
        self.assertIn("已恢复：现在由 Codex 回答。交接等待超时", text)

    def test_disabled_target_refused_everywhere(self):
        set_pref("agent.disabled_harnesses", ["dsh"])
        st = mk_state(self.tmp.name, "codex")
        self.assertEqual(sw.request(st, "dsh", launch=lambda *a: self.fail("launched"))["reason"], "disabled")
        fake = FakeServe(st, "codex")
        self.assertEqual(self.run_job(st, fake, "dsh", probe_by({"dsh", "codex"})), 1)
        self.assertEqual(sw.read_receipt(st)["reason"], "disabled")
        self.assertEqual(sw.host_job(st, {"kind": "switch", "target": "dsh"}, launch_job=lambda *a, **k: self.fail("job")),
                         {"ok": False, "error": "disabled"})
        self.assertIn("已在这台主机上停用", sw.reason_text("disabled", "dsh", "zh"))

    def test_scan_lists_disabled_without_probing(self):
        set_pref("agent.disabled_harnesses", ["dsh"])
        st = mk_state(self.tmp.name, "codex")
        seen = []
        inner = probe_by(set(sw.KINDS))
        sw.scan_worker(st, "a" * 16, probe=lambda only=None, **k: seen.append(only) or inner(only=only, **k), ctl=None)
        self.assertNotIn(("dsh",), seen)
        rows = {r["name"]: r for r in sw.read_receipt(st, sw.SCAN)["harnesses"]}
        self.assertEqual(rows["dsh"]["reason"], "disabled")
        out = sw._say_scan({"ok": True, "current": "codex", "harnesses": list(rows.values())}, "zh")
        self.assertIn("DeepSeek Harness: 已在本机停用", out)
        self.assertNotIn("agentj agent switch dsh", out)


class Probe401(unittest.TestCase):
    def probe(self, message):
        # a provider error relayed as an ordinary JSON-RPC internal error (not ACP's auth_required -32000)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            with self.assertRaises(agent_kimi.ProbeError) as e:
                agent_kimi.probe(FAKE, {"HOME": d, "PATH": os.environ["PATH"], "FAKE_ACP_PROMPT_CODE": "-32603",
                                        "FAKE_ACP_PROMPT_ERR": message}, 20)
        return e.exception.args[0]

    def test_provider_401_is_auth_not_native_failed(self):
        self.assertEqual(self.probe("Error: 401 Unauthorized: Authentication Fails, Your api key is invalid"), "auth")
        # QA-J 0.30.90, `agentj agent --probe detect dsh`: DeepSeek's own 401 as dsh relays it (no "401" in the words)
        self.assertEqual(self.probe("Internal error: turn failed: Authentication Fails, Your api key: ****0000 is invalid "
                                    "(request_id: 00000000-0000-0000-0000-000000000000)"), "auth")
        self.assertEqual(self.probe("Internal error: turn failed: Insufficient Balance"), "quota_exhausted")
        self.assertEqual(self.probe("upstream exploded"), "native_failed")        # unknown stays unknown
        self.assertIn("登录或密钥验证", sw.REASON["zh"]["auth"])


class _Hist(list):
    epoch = 1                 # 0391: the quick switch binds its job to (epoch, device, card turn)


class FakeHost:
    """Only what serve.Host._quick_switch / main_failing touch."""

    def __init__(self, st, kind="dsh", failed=True):
        self.st, self.lang, self.preferences = st, "zh", None   # None → the config file (serve: its loaded copy)
        self.agent = SimpleNamespace(kind=kind, status="idle", err_kind=lambda: None)
        self.cur_turn, self.cur_failed = None, False
        self.turn_at = (time.time() - 5, time.time() - 1, failed)
        self.cards, self.hist, self.logs, self.bg = [], _Hist(), [], []
        self.sessions = {}

    main_failing = serve.Host.main_failing
    _quick_switch = serve.Host._quick_switch
    _paired_live = serve.Host._paired_live          # security review L1: the gate requires a live paired phone

    def seat_refusal(self):
        return None

    def hist_add(self, src, text, end):
        self.hist.append(src)
        return {"id": len(self.hist)}

    def cmd_card(self, name, res, by=None, turn=None, interim=False):
        self.cards.append((name, res.kind, res.text, interim))

    def activity(self, *a, **k):
        pass

    def _bg(self, coro, what="bg"):
        self.bg.append(coro)


class QuickSwitch(PrefCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory(prefix="p0390-q-")
        self.addCleanup(self.tmp.cleanup)
        self.st = mk_state(self.tmp.name, "dsh")
        self.st.is_allowed = lambda pub: True
        self.s = serve.Session(cid=1, state="ready", mode="resume", device="dev1", pub=b"k", name="iPhone")
        self.s.provenance = serve.provenance.phone()

    def go(self, host, text):
        host.sessions.setdefault(self.s.cid, self.s)    # a live session of this serve (L1)
        return asyncio.run(host._quick_switch(self.s, text))

    def test_replaced_or_stale_session_is_not_the_hosts(self):
        # security review L1: a session object no longer registered with serve (replaced / stale) never switches
        host = FakeHost(self.st)
        host.sessions[self.s.cid] = serve.Session(cid=1, state="ready", mode="resume", device="dev1", pub=b"k", name="iPhone")
        self.assertIsNone(asyncio.run(host._quick_switch(self.s, "切换到 Codex")))

    def test_failing_agent_host_switches_within_seconds_without_the_model(self):
        host = FakeHost(self.st)
        seen = {}

        def request(st, kind, **kw):
            seen.update(kind=kind, via=kw.get("via"), prefs=kw.get("prefs"))
            return {"ok": True, "scheduled": True, "target": kind, "from": "dsh"}
        t0 = time.monotonic()
        with mock.patch.object(sw, "request", request):
            self.assertTrue(self.go(host, "切换到 GPT 6.2"))
            self.assertLess(time.monotonic() - t0, 5)
            self.assertEqual(host.cards[0][3], True)                       # the interim receipt, at once
            self.assertIn("由 Agent J 主机直接切换到 Codex", host.cards[0][2])
            asyncio.run(host.bg[0])
        self.assertEqual(seen["kind"], "codex")
        self.assertIsNotNone(seen["via"])                                 # serve launches its own job, no Agent socket
        self.assertEqual(host.cards[-1][:2], ("switch-harness", "ok"))
        self.assertIn("尚未完成切换", host.cards[-1][2])

    def test_card_closes_when_serve_stops_mid_wait(self):
        host = FakeHost(self.st)

        def request(st, kind, **kw):
            raise asyncio.CancelledError
        with mock.patch.object(sw, "request", request):
            self.go(host, "/switch-harness codex")
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(host.bg[0])
        self.assertEqual((host.cards[-1][1], host.cards[-1][3]), ("info", False))     # pending, not "launch failed"
        self.assertIn("还在检查中", host.cards[-1][2])

    def test_quick_switch_uses_serves_validated_prefs(self):
        host = FakeHost(self.st)
        host.preferences = {"agent": {"disabled_harnesses": ["codex"]}}
        with mock.patch.object(sw, "request", lambda *a, **k: self.fail("no job")):
            self.go(host, "切换到 Codex")
        self.assertEqual(host.cards[-1][1], "refused")
        seen = {}
        host = FakeHost(self.st)
        host.preferences = {"agent": {"disabled_harnesses": ["kimi"]}}
        with mock.patch.object(sw, "host_job", lambda st, req, **k: seen.update(k) or {"ok": False, "error": "busy"}):
            self.go(host, "切换到 Codex")
            asyncio.run(host.bg[0])
        self.assertEqual(seen["prefs"], host.preferences)

    def test_via_refusal_becomes_a_reason(self):
        host = FakeHost(self.st)
        with mock.patch.object(sw, "host_job", lambda st, req, **k: {"ok": False, "error": "busy"}):
            self.go(host, "/switch-harness codex")
            asyncio.run(host.bg[0])
        self.assertEqual(host.cards[-1][1], "error")

    def test_healthy_agent_keeps_p155(self):
        host = FakeHost(self.st, failed=False)
        self.assertFalse(self.go(host, "切换到 Codex"))
        self.assertFalse(self.go(host, "/switch-harness codex"))
        self.assertEqual(host.cards, [])

    def test_failure_signals(self):
        host = FakeHost(self.st, failed=False)
        self.assertFalse(host.main_failing())
        host.agent.status = "down"
        self.assertTrue(host.main_failing())
        host.agent.status = "idle"
        host.cur_turn, host.cur_failed = 7, True
        self.assertTrue(host.main_failing())
        host.cur_turn, host.cur_failed = None, False
        host.agent.err_kind = lambda: "auth"
        self.assertTrue(host.main_failing())

    def test_only_a_paired_owner_phone(self):
        host = FakeHost(self.st)
        self.st.is_allowed = lambda pub: False
        self.assertFalse(self.go(host, "切换到 Codex"))
        self.st.is_allowed = lambda pub: True
        self.s.provenance = None
        self.assertFalse(self.go(host, "切换到 Codex"))
        self.s.provenance = serve.provenance.phone()
        host.seat_refusal = lambda: "seat"
        self.assertFalse(self.go(host, "切换到 Codex"))

    def test_disabled_same_and_bare(self):
        set_pref("agent.disabled_harnesses", ["kimi"])
        host = FakeHost(self.st)
        with mock.patch.object(sw, "request", lambda *a, **k: self.fail("no job")), \
                mock.patch.object(switch_quick, "installed", lambda kinds: list(kinds)):
            self.assertTrue(self.go(host, "切换到 Kimi"))
            self.assertEqual(host.cards[-1][1], "refused")
            self.assertIn("已在这台主机上停用", host.cards[-1][2])
            self.assertTrue(self.go(host, "切到 DeepSeek Harness"))
            self.assertIn("现在用的就是", host.cards[-1][2])
            self.assertTrue(self.go(host, "/switch-harness"))
            text = host.cards[-1][2]
        self.assertIn("/switch-harness codex", text)
        self.assertNotIn("/switch-harness kimi", text)
        self.assertNotIn("/switch-harness dsh", text)
        self.assertEqual(host.bg, [])


class Fallback(PrefCase):
    def test_skip_layers(self):
        models = ["opencode/deepseek-v4.1-flash-free", "opencode/glm-5.3-flash-free"]
        asked = []
        with mock.patch.object(fallback, "free_models", lambda exe: models), \
                mock.patch.object(fallback, "zero_retention_today", lambda: {"opencode/glm-5.3-flash-free"}), \
                mock.patch.object(fallback, "cloud_reply", lambda exe, m, p: asked.append(m) or ""), \
                mock.patch.object(fallback.local_model, "enabled", lambda st: False):
            fallback.diagnose(None, "401", "zh", lambda t: None, exe="x")
            self.assertEqual(asked, models)
            asked.clear()
            set_pref("agent.fallback_skip", ["deepseek"])
            fallback.diagnose(None, "401", "zh", lambda t: None, exe="x")
            self.assertEqual(asked, ["opencode/glm-5.3-flash-free"])
            asked.clear()
            set_pref("agent.fallback_skip", ["deepseek", "glm"])
            with mock.patch.object(fallback, "free_models", lambda exe: self.fail("catalogue read")):
                self.assertIsNone(fallback.diagnose(None, "401", "zh", lambda t: None, exe="x"))
            self.assertEqual(asked, [])

    def test_failed_turn_gets_the_host_switch_hint(self):
        notices = []
        host = SimpleNamespace(cur_failed=True, _fallback_used=False, st=None, lang="zh", _fallback_error="401",
                               stopped=lambda: False, agent_notice=notices.append, agent_text=lambda t: None, preferences={})
        a = SimpleNamespace(cfg={}, halting=False, kind="dsh", cur_send=None)
        with mock.patch.object(fallback, "diagnose", lambda *a, **k: "这是兜底模型的回答"), \
                mock.patch.object(switch_quick, "installed", lambda kinds: list(kinds)), \
                mock.patch.object(fallback.provenance if hasattr(fallback, "provenance") else __import__("agentj.provenance").provenance,
                                  "untrusted_turn", lambda agent: False):
            asyncio.run(fallback.after_failure(host, a))
        self.assertTrue(any("切换由主机直接执行" in n and "遥控器" in n and "/switch-harness codex" in n for n in notices), notices)


class QuotaHandOff(PrefCase):
    def test_disabled_never_a_task_target(self):
        set_pref("agent.disabled_harnesses", ["dsh"])
        set_pref("quota.switch_scope", "any")   # R-0106: the cross-harness hand-off is now opt-in
        seen = {}

        async def pick(rep, kind, allowed, probe):
            seen["allowed"] = allowed
            return None
        rep = {"harnesses": [{"harness": "claude", "used_pct": 95, "status": "ok", "name": "Claude"}]}
        host = SimpleNamespace(stopped=lambda: False, preferences=None, lang="zh",
                               st=SimpleNamespace(root=None, log=lambda *a, **k: None))
        with mock.patch.object(quota, "pick_alt", pick):
            asyncio.run(quota.route(host, "claude", None, "t", rep=rep))
        self.assertNotIn("dsh", seen["allowed"])
        self.assertIn("codex", seen["allowed"])


# ------------------------------------------------------------------ QA-J 0.30.90: the page's own path, through serve's dispatch
class FailingAgent:
    def __init__(self, kind="dsh", failing=True):
        self.kind, self.status, self.sent, self.failing = kind, "idle", [], failing
        self.q = asyncio.Queue()

    def passthrough(self, name):
        return False

    def submit(self, send):
        self.sent.append(send)

    def err_kind(self):
        return "auth" if self.failing else None      # the live DeepSeek Harness session answering HTTP 401

    async def halt(self, clear_queue=False):
        return False


class _Phone(unittest.IsolatedAsyncioTestCase):
    """A paired phone resumed through the real hello frame (serve sets the owner provenance), then `say` (the page) and
    `msg` (older pages) through serve's dispatch — the QA-J miss: `say` never reached the quick switch."""

    async def asyncSetUp(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from agentj.state import State
        self.tmp = tempfile.TemporaryDirectory(prefix="p0390-say-", dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.tmp.cleanup)
        # Cleanups run last-first: every worker thread ends (a cancelled task leaves its thread writing under state/),
        # then the queued say receipts and log lines land, then the directory goes.
        self.addCleanup(diskq.flush)
        self.addCleanup(lambda: self.host.receipts.flush())
        self.addAsyncCleanup(asyncio.get_running_loop().shutdown_default_executor)
        root = pathlib.Path(self.tmp.name)
        stub = root / "bin"                               # no real systemd from a test, whatever runs
        stub.mkdir()
        for name in ("systemctl", "systemd-run", "busctl"):
            (stub / name).write_text("#!/bin/sh\necho \"$0 $*\" >> " + str(root / "systemd.calls") + "\nexit 1\n")
            (stub / name).chmod(0o755)
        env = mock.patch.dict(os.environ, {"HOME": str(root / "home"), "PATH": f"{stub}:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        self.calls = root / "systemd.calls"
        self.st = State(root / "state")
        self.st.init(relay="ws://127.0.0.1:9")
        self.host = serve.Host(self.st, events="quiet", read_stdin=False)
        self.sent, self.cards, self.jobs = [], [], []

        async def send_app(s, obj):
            self.sent.append(obj)
            return True
        self.host.send_app = send_app
        self.host._bulk = mock.AsyncMock()
        self.host.elevate.on_ready = mock.AsyncMock()
        real = self.host.cmd_card

        def cmd_card(name, res, by=None, turn=None, interim=False):
            self.cards.append((name, res.kind, interim))
            return real(name, res, by, turn, interim)
        self.host.cmd_card = cmd_card
        self.pub = os.urandom(32)
        self.did = self.st.add_device(self.pub, "手机", Ed25519PrivateKey.generate().public_key().public_bytes_raw())
        self.s = await self.resume(self.host)
        self.host.agent = FailingAgent()

    async def resume(self, host):
        s = serve.Session(cid=1, state="hello", mode="resume", device=self.did, pub=self.pub, name="手机")
        host.sessions[1] = s
        with mock.patch("agentj.service.platform", return_value="linux"):
            await host._app(s, {"t": "hello", "caps": [serve.wire.CAP_P33]})
        self.assertEqual((s.state, s.provenance), ("ready", serve.provenance.phone()))
        return s

    async def settle(self):
        """Everything the frame started has finished, worker threads included (a loop-turn count says nothing about those)."""
        while tasks := set(self.host.__dict__.get("_bg_tasks", ())):
            await asyncio.wait(tasks)

    async def say(self, text, **kw):
        sid = self.sid = serve.wire.b64u(os.urandom(16))
        await self.host._app(self.s, {"t": "say", "sid": sid, "text": text, "ts": 0, **kw})
        await self.settle()
        return [m for m in self.sent if m.get("t") == "say_res" and m.get("sid") == sid]



class PhoneDispatch(_Phone):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        req = mock.patch.object(sw, "request", lambda st, kind, **kw: self.jobs.append(kind) or
                                {"ok": True, "scheduled": True, "target": kind, "from": "dsh"})
        req.start()
        self.addCleanup(req.stop)

    def host_switched(self, kind):
        self.assertEqual(self.host.agent.sent, [])                      # the failing model never saw it
        self.assertEqual(self.jobs[-1], kind)
        self.assertEqual(self.cards[0][:3], ("switch-harness", "info", True))   # the interim card, before the job's answer
        self.assertEqual(self.cards[-1][:2], ("switch-harness", "ok"))

    async def test_say_on_a_failing_agent_is_the_hosts(self):
        for text in ("切换到 OpenCode", "/switch-harness opencode"):
            with self.subTest(text=text):
                self.cards.clear()
                res = await self.say(text)
                self.assertTrue(res and res[-1]["ok"], res)
                self.assertEqual(res[-1]["state"], "delivered")
                self.assertEqual(self.host.hist.get(res[-1]["turn"])["src"]["k"], "cmd")
                self.host_switched("opencode")
        self.assertFalse(self.calls.exists())

    async def test_say_replying_to_the_failed_turn_and_a_resend(self):
        failed = self.host.hist_add({"k": "phone", "dev": self.did, "text": "hi"}, "401", "done")["id"]
        sid = serve.wire.b64u(os.urandom(16))
        for _ in range(2):                                             # the page's offline queue sends it again
            await self.host._app(self.s, {"t": "say", "sid": sid, "text": "switch to Codex", "ts": 0, "reply_to": failed})
            await self.settle()
        res = [m for m in self.sent if m.get("t") == "say_res" and m.get("sid") == sid]
        self.assertEqual([r.get("why") for r in res], [None, "dup"])
        self.assertEqual(self.jobs, ["codex"])
        self.host_switched("codex")

    async def test_msg_still_the_hosts(self):
        await self.host._app(self.s, {"t": "msg", "text": "切换到 OpenCode"})
        await self.settle()
        self.host_switched("opencode")

    async def test_healthy_agent_keeps_p155(self):
        self.host.agent = FailingAgent(failing=False)
        res = await self.say("切换到 OpenCode")
        self.assertEqual(res[-1]["state"], "queued")
        await self.host._app(self.s, {"t": "msg", "text": "/switch-harness opencode"})
        await self.settle()
        self.assertEqual(len(self.host.agent.sent), 2)                 # both went to the main Agent
        self.assertIn("agentj-switch-harness", self.host.agent.sent[1].text)
        self.assertEqual((self.jobs, [c for c in self.cards if c[0] == "switch-harness"]), ([], []))

    async def test_not_owner_not_paired_seat_or_attachment(self):
        self.s.provenance = {"kind": "wechat_owner", "role": "owner"}  # not a paired phone's provenance
        await self.say("切换到 OpenCode")
        self.assertEqual(len(self.host.agent.sent), 1)
        self.s.provenance = serve.provenance.phone()
        with mock.patch.object(self.host, "seat_refusal", return_value="seat"):
            res = await self.say("切换到 OpenCode")
        self.assertEqual(res[-1]["why"], "seat")
        res = await self.say("切换到 OpenCode", att=["x" * 22])        # a file is for the Agent, never a switch
        self.assertFalse(res[-1]["ok"])
        self.st.remove_device(self.did)
        await self.say("切换到 OpenCode")
        await self.host._app(self.s, {"t": "msg", "text": "切换到 OpenCode"})
        self.assertEqual((self.jobs, self.cards), ([], []))
        self.assertEqual(len(self.host.agent.sent), 1)


class PhoneReceipt(_Phone):
    """0391 (QA-J 0.30.91, st_XSyV): the quick switch's card stopped at 「… 还在检查中」 — the final receipt reached only
    `agentj agent switch --result`. Now the job is bound to the card's turn (switch_report scope, channel `cmd`) and its
    receipt updates that SAME turn once — in this serve, or in the next one after the switch restarted serve. The real
    `switch_harness.request` / `host_job` run; only the systemd launch is a stand-in that writes the worker's receipts."""

    async def asyncSetUp(self):
        await super().asyncSetUp()                                    # the real request → via → host_job
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(pathlib.Path(self.tmp.name) / "config")})
        env.start()                                                   # the receipt beside the unit: this test's own
        self.addCleanup(env.stop)
        work = pathlib.Path(self.tmp.name) / "work"
        work.mkdir()
        self.work = str(work)
        self.st.set_agent_config("dsh", self.work, None, fence=True, docker=False, record_root=False)
        self.launched, self.next = [], None

        def launch_job(st, argv, **kw):
            job = argv[argv.index("--job") + 1]
            self.launched.append(job)
            if self.next:
                sw.write_receipt(st, {**self.next, "target": "opencode", "from": "dsh", "job": job})
        p = mock.patch("agentj.service_recovery.launch_job", launch_job)
        p.start()
        self.addCleanup(p.stop)
        real, self.returned = sw.request, []

        def request(*a, **kw):                                        # the real one; counted so no thread outlives a test
            try:
                return real(*a, **kw)
            finally:
                self.returned.append(1)
        p = mock.patch.object(sw, "request", request)
        p.start()
        self.addCleanup(p.stop)

    async def settle(self):                                           # the request itself outlives `say` here: its answer is enough
        await self.until(lambda: any(m.get("t") == "say_res" and m.get("sid") == self.sid for m in self.sent))

    async def until(self, cond, secs=15):
        for _ in range(int(secs / 0.05)):
            if cond():
                return
            await asyncio.sleep(0.05)
        self.fail("timed out")

    def frames(self, turn):
        return [m["turn"] for m in self.sent if m.get("t") == "hist_turn" and m["turn"]["id"] == turn]

    def final(self, turn):
        return [f for f in self.frames(turn) if f["end"] == "done"]

    async def stop(self, host):
        tasks = list(host.__dict__.get("_bg_tasks", ()))           # serve stopping: its tasks are cancelled
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def worker_done(self, **rec):
        job = self.launched[-1]
        sw.write_receipt(self.st, {"target": "opencode", "from": "dsh", "job": job, **rec})
        return job

    async def new_serve(self):
        """The switch restarted serve: a new Host on the same state and the phone reconnecting; serve's start runs
        `switch_report.watch(self)` (Host.run, beside `serve_start`)."""
        from agentj import switch_report
        await self.until(lambda: len(self.returned) == len(self.launched))   # the old serve's request thread let go
        host = serve.Host(self.st, events="quiet", read_stdin=False)
        self.sent.clear()

        async def send_app(s, obj):
            self.sent.append(obj)
            return True
        host.send_app, host._bulk = send_app, mock.AsyncMock()
        host.elevate.on_ready = mock.AsyncMock()
        await self.resume(host)
        host.agent = FailingAgent("opencode", failing=False)
        self.sent.clear()
        switch_report.watch(host)
        return host

    def result_text(self):
        return sw._say_receipt(sw._client_receipt(self.st), "zh")       # what `agentj agent switch --result` prints

    def same_as_result(self, text):
        """0396: the card is the `--result` text without its host-clock prefix (the phone's header shows the phone's time)."""
        result = self.result_text()
        self.assertRegex(result, r"^\d\d-\d\d \d\d:\d\d [✓✗] ")
        lines = list(filter(None, result[12:].splitlines()))
        self.assertTrue(text.startswith(lines[0]), text)
        for line in lines:
            self.assertIn(line, text)

    async def test_receipt_reaches_the_same_card_after_the_restart(self):
        """The QA-J path: serve stops (the switch) while the request still waits; the job finishes in the next serve."""
        res = await self.say("切换到 OpenCode")
        turn = res[-1]["turn"]
        await self.until(lambda: self.launched)
        self.assertEqual(self.host.hist.get(turn)["end"], "open")       # interim: 「正在先检查 OpenCode…」
        await self.stop(self.host)
        await self.worker_done(status="switching")                       # the old serve's request thread lets go
        self.assertEqual(self.host.hist.get(turn)["end"], "open")       # stopping never closes it with 「还在检查中」
        self.st.set_agent_config("opencode", self.work, None, fence=True, docker=False, record_root=False)
        await self.worker_done(status="ok", handoff="skipped", back="not_logged_in", version="1.18.34")
        host = await self.new_serve()
        await self.until(lambda: self.final(turn))
        last = self.final(turn)[-1]
        self.assertEqual(last["card"]["cmd"], "switch-harness")
        self.assertEqual(last["card"]["kind"], "ok")
        self.assertIn("已恢复：现在由 OpenCode 回答", last["reply"]["text"])
        self.assertIn("DeepSeek Harness 不可用，没有等交接", last["reply"]["text"])
        self.same_as_result(last["reply"]["text"])
        rows = [t for t in host.hist.turns.values() if t["id"] > turn]
        self.assertEqual(rows, [])                                       # no second card, no extra reply row
        from agentj import switch_report
        self.assertEqual(switch_report.deliver(host), {"ok": True, "duplicate": True})
        n = len(self.frames(turn))
        switch_report.watch(host)                                        # a third serve start: once per job
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.frames(turn)), n)
        await self.stop(host)

    async def test_scheduled_then_restart(self):
        """The request returns 「检查通过，尚未完成切换」 before serve restarts: interim update, then the final one."""
        self.next = {"status": "switching"}
        res = await self.say("/switch-harness opencode")
        turn = res[-1]["turn"]
        await self.until(lambda: "尚未完成切换" in self.host.hist.get(turn)["reply"]["text"])
        self.assertEqual(self.host.hist.get(turn)["end"], "open")
        await self.stop(self.host)
        self.st.set_agent_config("opencode", self.work, None, fence=True, docker=False, record_root=False)
        await self.worker_done(status="ok", handoff="skipped", back="not_logged_in")
        host = await self.new_serve()
        await self.until(lambda: self.final(turn))
        self.assertIn("已恢复：现在由 OpenCode 回答", self.final(turn)[-1]["reply"]["text"])
        await self.stop(host)

    async def test_failed_probe_closes_the_card_in_this_serve(self):
        self.next = {"status": "failed", "reason": "not_logged_in"}
        res = await self.say("切换到 OpenCode")
        turn = res[-1]["turn"]
        await self.until(lambda: self.host.hist.get(turn)["end"] == "done")
        page = self.host.hist.get(turn)
        self.assertEqual((page["card"]["cmd"], page["card"]["kind"]), ("switch-harness", "error"))
        self.assertIn("✗ DeepSeek Harness → OpenCode", page["reply"]["text"])
        self.same_as_result(page["reply"]["text"])
        self.assertEqual([t for t in self.host.hist.turns.values() if t["id"] > turn], [])
        await self.stop(self.host)

    async def test_refused_launch_ends_the_card_at_once(self):
        sw.write_receipt(self.st, {"status": "switching", "target": "codex", "from": "dsh", "job": "0" * 16})
        res = await self.say("切换到 OpenCode")
        turn = res[-1]["turn"]
        await self.until(lambda: self.host.hist.get(turn)["end"] == "done")
        page = self.host.hist.get(turn)
        self.assertEqual(page["card"]["kind"], "error")
        self.assertEqual(self.launched, [])
        self.assertIn("✗", page["reply"]["text"])

    async def test_timeout_ends_the_card(self):
        """No result within the job's window: in this serve, and when serve comes back after the window."""
        with mock.patch.object(sw, "PROBE_WAIT", 0):
            res = await self.say("切换到 OpenCode")
            turn = res[-1]["turn"]
            # the request gave up (PROBE_WAIT read, not merely launched) and the card now waits for the job's receipt
            await self.until(lambda: self.launched and self.host.__dict__.get("_switch_report_job") == self.launched[0])
        self.assertEqual(self.host.hist.get(turn)["end"], "open")
        with mock.patch.object(sw, "JOB_MAX_AGE", 1):
            await self.until(lambda: self.host.hist.get(turn)["end"] == "done", 10)
        page = self.host.hist.get(turn)
        self.assertEqual(page["card"]["kind"], "info")
        self.assertIn("没能在这里确认这次切换的最终结果", page["reply"]["text"])
        await self.stop(self.host)

        from agentj import switch_report
        await self.worker_done(status="failed", reason="call_failed")    # that job ends (too late for its card)
        res = await self.say("切换到 OpenCode")                          # again; serve goes away for longer than the window
        turn = res[-1]["turn"]
        await self.until(lambda: len(self.launched) == 2)
        await self.stop(self.host)
        scope = json.loads((self.st.root / switch_report.SCOPE).read_text())
        (self.st.root / switch_report.SCOPE).write_text(json.dumps({**scope, "at": scope["at"] - sw.JOB_MAX_AGE - 5}))
        await self.worker_done(status="switching")
        host = await self.new_serve()
        await self.until(lambda: self.final(turn))
        self.assertIn("没能在这里确认", self.final(turn)[-1]["reply"]["text"])
        self.assertTrue(json.loads((self.st.root / switch_report.SCOPE).read_text())["published"])
        await self.stop(host)


class Hint(unittest.TestCase):
    def test_only_installed_and_enabled(self):
        have = {"claude", "opencode", "dsh"}
        pins = {"dsh": "/pinned/dsh"}                                  # a saved pin wins; a stale one falls back to PATH

        def look(k, e):
            if k in pins and e.get(f"AGENTJ_{k.upper()}_BIN"):
                return {"path": None}
            return {"path": "/x/" + k if k in have else None}
        with mock.patch("agentj.binaries._resolve", look), mock.patch.dict(os.environ, {"AGENTJ_DSH_BIN": "/gone/dsh"}), \
                mock.patch("agentj.binaries.resolve", lambda *a: self.fail("no version calls")), \
                mock.patch("agentj.olares_probe.required", return_value=False):
            kinds = switch_quick.installed(sw.KINDS)
        self.assertEqual(kinds, ["claude", "opencode", "dsh"])
        line = switch_quick.hint("dsh", frozenset({"claude"}), "zh", kinds)
        self.assertIn("切换到 OpenCode", line)
        for absent in ("Codex", "Kimi", "Qwen", "Claude"):
            self.assertNotIn(absent, line)
        self.assertNotIn("/switch-harness codex", switch_quick.choices("dsh", frozenset(), "en", kinds))
        self.assertIsNone(switch_quick.hint("dsh", frozenset({"claude", "opencode"}), "zh", kinds))
        with mock.patch("agentj.olares_probe.required", return_value=True):
            self.assertEqual(switch_quick.installed(sw.KINDS), list(sw.KINDS))   # unknown there: never hide a way out


if __name__ == "__main__":
    unittest.main()
