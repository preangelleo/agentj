"""P0313 (12-07 main-down) — the main Agent stayed down for seven hours after a serve restart.

12-07 02:49:54 a preview install restarted agentj.service. serve's stop ended the Claude Code session it ran itself in the
background (`ordinary_start`); the new serve did not bring it back (no reboot, no upgrade → `_reboot_plan` None) and 45
automation reports fell back to Telegram until the owner pressed reconnect at 10:10.

- OwnMark: the session Agent J runs as its own child is marked (`claude.own_native`); an owner's own session never is; a
  session that ends while serve runs clears the mark.
- ServeRestart: the next serve resumes a marked pin (`resume_after_restart`) although it was written during this boot;
  unmarked, nothing changes (P418's "owner closed it" rule).
- Wake: a delivery for the main Agent resumes the served pin (`resume_for_delivery`), at most once per WAKE_GAP, never an
  unknown pin.
- AccountSwitch (secondary): the main chat's Claude account used up, `quota.auto_switch` on and another registered account
  whose last reading had room → `accounts.use` (the one-tap path) and a 「继续」 on the new account after SWITCH_DELAY; refused
  → the old reset schedule; once per SWITCH_GAP; a per-model cap or no reading never switches.
- StopRace: the cgroup SIGTERM / serve stopping never clears the mark; a clean exit while serving does.
- RestartJourney (addendum 1 acceptance): restart → nobody taps → resumed, never "down".
- ReadyWatch (addendum 1): still not attached 60 s / 300 s after start → the phone's Repair (`reconnect`) runs by itself.
- Security review (12-07, 有条件通过) fixes: H1 a delivery never revives an unmarked (owner-ended) pin; M1 e-stop
  survives a restart; M2 the main chat has its own `quota.auto_switch_main` (default off); L1 wake after the minute
  limit; L2 the switch is audited as `auto:quota`.
- HookWake: a checked local forward to the main Agent wakes it; still down → 503 main_agent_unavailable with nothing
  recorded (the sender keeps the report); up → delivered as before.
Local fixtures only (test_p418_shared's fake registry + sleeping children; a dict state store). No real claude / systemctl."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP  # noqa: E402
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from agentj import shared, hook_service, hooks  # noqa: E402
import test_p418_shared as p418  # noqa: E402
from test_p366_hooks import FakeHost, FakeOrders, meta_for  # noqa: E402

PIN, NEWID = p418.PIN, p418.NEWID


class Host(p418.Host):
    """p418's host with a real (dict) agent-session store: the mark must survive into the next serve."""
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.st.agent_session.side_effect = lambda k: store.get(k)
        self.st.set_agent_session.side_effect = lambda k, v: store.__setitem__(k, v) if v else store.pop(k, None)
        self.stop_on = False

    def stopped(self):
        return self.stop_on


class Fixture(p418.ClaudeFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        shared.OWNER_ENDED.clear()
        self.store = {"claude": PIN}

    async def wake(self, agent, why="hook"):
        with patch.object(shared.asyncio, "create_subprocess_exec", new=self.fake_exec), \
                patch.object(shared, "boot_time", new=lambda: self.boot):
            return await agent.wake(why)


class OwnMark(Fixture):
    async def test_our_own_start_is_marked_and_a_session_lost_while_serving_is_not(self):
        self.transcript(PIN, mtime=self.boot - 3600)        # a reboot resume → our own child
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        try:
            self.assertEqual(self.store.get("claude.own_native"), PIN)
            real, a.native = a.native, SimpleNamespace(pid=a.native.pid, returncode=0)
            try:
                a._lost()                                   # it ended by itself while serve ran (/exit …)
            finally:
                a.native = real
            self.assertNotIn("claude.own_native", self.store)
        finally:
            await self.drop(a)

    async def test_an_exit_while_serving_is_never_revived_until_the_owner_repairs(self):
        """Security re-review M-1: the pin is in REBOOT_TRIED (it was resumed this process), the owner /exit-s it (rc 0):
        neither a delivery nor the ready watch brings it back; the owner's own Repair still does."""
        self.transcript(PIN, mtime=self.boot - 3600)
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        self.assertIn(PIN, shared.REBOOT_TRIED)
        real = a.native
        a.native = SimpleNamespace(pid=real.pid, returncode=0)
        try:
            a._lost()
        finally:
            a.native = real
        await self.drop(a)
        self.assertFalse(await self.wake(a))
        self.assertEqual(a.host.events("shared_wake")[-1]["result"], "not_ours")
        with patch.object(shared.asyncio, "create_subprocess_exec", new=self.fake_exec), \
                patch.object(shared, "boot_time", new=lambda: self.boot):
            self.assertEqual(await a.ready_watch((0,)), "skipped")
            self.assertFalse(await a.attach())                     # the observer's own attach starts nothing either
            self.assertEqual(len(self.calls), 1)
            self.assertTrue((await a.reconnect())["ok"])          # the owner's Repair
        try:
            self.assertEqual(len(self.calls), 2)
            self.assertNotIn(PIN, shared.OWNER_ENDED)
        finally:
            await self.drop(a)

    async def test_an_unreaped_exit_while_serving_is_an_owner_exit(self):
        """Security re-review F1: the registry gone before the child is reaped (rc None) is not a stop."""
        self.transcript(PIN, mtime=self.boot - 3600)
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        real = a.native
        a.native = SimpleNamespace(pid=real.pid, returncode=None)
        try:
            a._lost()
        finally:
            a.native = real
            await self.drop(a)
        self.assertEqual(self.store.get("claude.own_native"), PIN)   # re-review N1: the disk mark waits for the next serve
        self.assertIn(PIN, shared.OWNER_ENDED)                        # but this serve never brings it back by itself
        self.assertFalse(await self.wake(a))
        self.assertEqual(len(self.calls), 1)

    async def test_the_watch_never_lifts_an_exit_it_just_saw(self):
        """Security re-review F2: the owner /exit-s a moment before the watch fires (the observer has not run _lost yet)."""
        self.transcript(PIN, mtime=self.boot - 3600)
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        real = a.native
        (self.cc / "sessions" / f"{real.pid}.json").unlink()      # it is gone; serve has not noticed
        a.native = SimpleNamespace(pid=real.pid, returncode=0)
        try:
            with patch.object(shared.asyncio, "create_subprocess_exec", new=self.fake_exec), \
                    patch.object(shared, "boot_time", new=lambda: self.boot):
                self.assertEqual(await a.ready_watch((0,)), "down")
        finally:
            a.native = real
            await self.drop(a)
        self.assertEqual(len(self.calls), 1)
        self.assertIn(PIN, shared.OWNER_ENDED)

    async def test_an_owner_session_is_never_marked(self):
        import subprocess
        self.transcript(PIN, mtime=self.boot + 60)
        p = subprocess.Popen(["sleep", "300"]); self.addCleanup(p.wait); self.addCleanup(p.kill)
        self.register(p.pid, PIN)                           # the owner's own terminal session
        self.store["claude.own_native"] = PIN               # a stale mark from an earlier serve
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.assertTrue(await self.attach(a))
        self.assertEqual(self.calls, [])
        self.assertNotIn("claude.own_native", self.store)


class ServeRestart(Fixture):
    async def test_a_serve_restart_brings_back_our_own_session(self):
        """The 12-07 case: the transcript was written during this boot (no reboot), the pin is ours → resumed."""
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        try:
            self.assertEqual(self.calls[0][0], ["/fake/bin/claude", "--resume", PIN])
            ev = a.host.events("shared_reboot_resume")
            self.assertEqual(ev, [{"agent": "claude", "how": "resume_after_restart", "result": "same", "session": PIN[:8]}])
            self.assertTrue(any("Agent J 服务重启过" in n for n in a.host.notices), a.host.notices)
            self.assertEqual(self.store.get("claude.own_native"), PIN)      # still ours for the next restart
        finally:
            await self.drop(a)

    async def test_emergency_stop_survives_the_restart(self):
        """Security review M1: e-stop on + our own pin + serve start → nothing is started."""
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        h = Host(self.store); h.stop_on = True
        a = shared.SharedClaudeAgent(h, dict(self.cfg))
        self.assertFalse(await self.attach(a))
        self.assertEqual(self.calls, [])

    async def test_without_the_mark_the_owner_closed_rule_still_holds(self):
        self.transcript(PIN, mtime=self.boot + 60)
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.assertFalse(await self.attach(a))
        self.assertEqual(self.calls, [])

    async def test_a_mark_for_another_session_does_not_count(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = NEWID
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.assertFalse(await self.attach(a))
        self.assertEqual(self.calls, [])


class Wake(Fixture):
    async def test_a_delivery_brings_back_our_own_session(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = None                             # the restart's own start died
        self.assertFalse(await self.attach(a))
        shared.REBOOT_TRIED.clear()
        self.answer_with = "SAME"
        self.assertTrue(await self.wake(a))
        try:
            self.assertEqual(self.calls[-1][0], ["/fake/bin/claude", "--resume", PIN])
            self.assertEqual(a.host.events("shared_reboot_resume")[-1]["how"], "resume_for_delivery")
            self.assertEqual(a.host.events("shared_wake"), [{"agent": "claude", "why": "hook", "result": "attached"}])
            self.assertTrue(await self.wake(a))             # already attached: no second start
            self.assertEqual(len(self.calls), 2)
        finally:
            await self.drop(a)

    async def test_a_session_the_owner_ended_is_never_revived_by_a_delivery(self):
        """Security review H1: unmarked (the owner's own terminal session, /exit-ed) → P418 holds; the sender gets 503."""
        self.transcript(PIN, mtime=self.boot + 60)
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.assertFalse(await self.attach(a))
        self.answer_with = "SAME"
        self.assertFalse(await self.wake(a))
        self.assertEqual(self.calls, [])
        self.assertEqual(a.host.events("shared_wake"), [{"agent": "claude", "why": "hook", "result": "not_ours"}])

    async def test_one_attempt_per_gap(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        a._wake_at = None
        self.answer_with = None                             # the started Claude Code dies at once
        shared.REBOOT_TRIED.clear()
        self.assertFalse(await self.wake(a))                # 1 start (dies)
        self.assertFalse(await self.wake(a))                # within WAKE_GAP: nothing
        self.assertEqual(len(self.calls), 1)
        a._wake_at -= shared.WAKE_GAP + 1
        self.assertFalse(await self.wake(a))
        self.assertEqual(len(self.calls), 2)

    async def test_an_unknown_pin_is_never_started(self):
        self.store.pop("claude")                            # Agent J never served it, no transcript
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.assertFalse(await self.wake(a))
        self.assertEqual(self.calls, [])

    async def test_emergency_stop_wakes_nothing(self):
        self.transcript(PIN, mtime=self.boot + 60)
        h = Host(self.store); h.stop_on = True
        a = shared.SharedClaudeAgent(h, dict(self.cfg))
        self.assertFalse(await self.wake(a))
        self.assertEqual(self.calls, [])


class StopRace(Fixture):
    """systemd signals the whole agentj.service cgroup: our child can die, and the observer see it gone, before serve's own
    stop runs. That must not clear the mark (the restart would then leave the main Agent down again)."""
    async def marked(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        self.addAsyncCleanup(self.drop, a)
        return a

    async def test_a_child_killed_by_the_stop_signal_keeps_the_mark(self):
        a = await self.marked()
        a.native.terminate(); await a.native.wait()
        a._lost()
        self.assertEqual(self.store.get("claude.own_native"), PIN)

    async def test_real_claude_code_sigterm_exit_143_keeps_the_mark(self):
        """QA 12-07: Claude Code 2.1.336 handles SIGTERM and exits 143 (128+15), not -15."""
        a = await self.marked()
        real = a.native
        a.native = SimpleNamespace(pid=real.pid, returncode=143)
        try:
            a._lost()
        finally:
            a.native = real
        self.assertEqual(self.store.get("claude.own_native"), PIN)

    async def test_serve_stopping_keeps_the_mark(self):
        a = await self.marked()
        a.host.stopping = asyncio.Event(); a.host.stopping.set()
        a._lost()
        self.assertEqual(self.store.get("claude.own_native"), PIN)

    async def test_a_clean_exit_while_serving_clears_the_mark(self):
        a = await self.marked()
        real = a.native
        a.native = SimpleNamespace(pid=real.pid, returncode=0)     # /exit: the child ended by itself, serve keeps running
        try:
            a._lost()
        finally:
            a.native = real
        self.assertNotIn("claude.own_native", self.store)


class RestartJourney(Fixture):
    """Acceptance (addendum 1): serve restarts → nobody taps anything → the main session is attached again, page not grey."""
    async def test_restart_with_no_one_touching_anything(self):
        self.transcript(PIN, mtime=self.boot + 60)
        h1 = Host(self.store)
        a1 = shared.SharedClaudeAgent(h1, dict(self.cfg))
        self.answer_with = "SAME"
        with patch.object(shared.asyncio, "create_subprocess_exec", new=self.fake_exec), \
                patch.object(shared, "boot_time", new=lambda: self.boot):
            self.assertTrue((await a1.reconnect())["ok"])            # 10:10 the owner's Repair: our own background child
        self.assertEqual(self.store.get("claude.own_native"), PIN)
        child = a1.native.pid
        a1.native.terminate(); await a1.native.wait()               # 10:34 systemctl restart agentj: the cgroup SIGTERM
        (self.cc / "sessions" / f"{child}.json").unlink()            # Claude Code removes its registry entry on exit
        a1._lost()                                                   # the old serve's observer sees it gone
        await a1._drop_native()
        shared.REBOOT_TRIED.clear()                                  # a new serve is a new process
        a2 = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))   # the new serve, same state directory
        self.assertTrue(await self.attach(a2))
        try:
            self.assertEqual(self.calls[-1][0], ["/fake/bin/claude", "--resume", PIN])
            self.assertEqual(a2.host.events("shared_reboot_resume")[-1]["how"], "resume_after_restart")
            self.assertNotEqual(a2.status, "down")
            self.assertNotIn("down", a2.host.statuses)
        finally:
            await self.drop(a2)


class ReadyWatch(Fixture):
    async def watch(self, agent, delays=(0,)):
        with patch.object(shared.asyncio, "create_subprocess_exec", new=self.fake_exec), \
                patch.object(shared, "boot_time", new=lambda: self.boot):
            return await agent.ready_watch(delays)

    async def test_the_repair_runs_by_itself_when_the_first_start_failed(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = None                                      # the restart's own start dies
        self.assertFalse(await self.attach(a))
        self.assertEqual(a.status, "down")                           # the grey popup
        self.answer_with = "SAME"
        self.assertEqual(await self.watch(a), "repaired")
        try:
            self.assertEqual(self.calls[-1][0], ["/fake/bin/claude", "--resume", PIN])
            self.assertEqual(a.host.events("shared_ready_watch"), [{"agent": "claude", "after": 0, "result": "repaired"}])
            self.assertNotEqual(a.status, "down")
        finally:
            await self.drop(a)

    async def test_twice_then_left_to_deliveries(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = None
        self.assertFalse(await self.attach(a))
        self.assertEqual(await self.watch(a, (0, 0)), "down")
        self.assertEqual([e["result"] for e in a.host.events("shared_ready_watch")], ["down", "down"])
        self.assertEqual(len(self.calls), 3)

    async def test_an_attached_session_is_left_alone(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.answer_with = "SAME"
        self.assertTrue(await self.attach(a))
        try:
            self.assertEqual(await self.watch(a), "ready")
            self.assertEqual(len(self.calls), 1)
        finally:
            await self.drop(a)

    async def test_an_unmarked_pin_keeps_the_owner_closed_rule(self):
        self.transcript(PIN, mtime=self.boot + 60)
        a = shared.SharedClaudeAgent(Host(self.store), dict(self.cfg))
        self.assertFalse(await self.attach(a))
        self.assertEqual(await self.watch(a), "skipped")
        self.assertEqual(self.calls, [])

    async def test_emergency_stop_repairs_nothing(self):
        self.transcript(PIN, mtime=self.boot + 60)
        self.store["claude.own_native"] = PIN
        h = Host(self.store)
        a = shared.SharedClaudeAgent(h, dict(self.cfg))
        self.answer_with = None
        self.assertFalse(await self.attach(a))
        h.stop_on = True
        self.assertEqual(await self.watch(a), "stopped")
        self.assertEqual(len(self.calls), 1)

    def test_serve_start_arms_the_watch_and_stop_cancels_it(self):
        import inspect
        self.assertIn("self._ready_watch = asyncio.create_task(self.ready_watch())", inspect.getsource(shared.SharedClaudeAgent.start))
        self.assertIn("self._ready_watch.cancel()", inspect.getsource(shared.SharedClaudeAgent.stop))
        self.assertEqual(shared.READY_WATCH[0], 60)


class WakeAgent:
    kind = "claude"

    def __init__(self, comes_up):
        self.sent, self.woken, self.up, self.comes_up = [], [], False, comes_up

    def submit(self, s):
        self.sent.append(s)

    def readiness(self):
        return {"ready": self.up}

    async def wake(self, why):
        self.woken.append(why)
        self.up = self.comes_up
        return self.up


class HookWake(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(dir=TEST_TMP)
        self.host = FakeHost(self.tmp)
        self.s = hook_service.HookService(self.host, orders=FakeOrders())
        self.s.ensure_net = lambda: None
        res = asyncio.run(self.s.cli({"t": "create", "hook": {"preset": "alert", "life": "ttl", "name": "report", "target": "main"}}))
        self.h = self.s.store.get(res["hook"]["id"])

    def forward(self, body='{"unit":"x"}'):
        key = self.s.store.keys(self.h["id"])[0]
        hd, tok = hooks.sign_test(self.h, key, body.encode())
        return asyncio.run(self.s.cli({"t": "forward", "id": self.h["id"], "body": body, "headers": hd, "token": tok}))

    def test_down_main_agent_is_503_and_nothing_is_recorded(self):
        self.host.agent = WakeAgent(comes_up=False)
        r = self.forward()
        self.assertEqual((r["ok"], r["status"], r["answer"]["error"]), (False, 503, "main_agent_unavailable"))
        self.assertEqual(self.host.agent.woken, ["hook"])
        self.assertEqual(self.host.agent.sent, [])
        self.assertEqual(self.s.store.deliveries(self.h["id"], 10), [])
        self.assertEqual(self.s.store.used_today(), 0)
        self.host.agent.comes_up = True                     # the same report later: not a "duplicate"
        r = self.forward()
        self.assertEqual((r["ok"], r["status"]), (True, 200))
        self.assertEqual(len(self.host.agent.sent), 1)

    def test_a_woken_main_agent_gets_the_report(self):
        self.host.agent = WakeAgent(comes_up=True)
        r = self.forward()
        self.assertEqual((r["ok"], r["status"]), (True, 200))
        self.assertEqual(len(self.host.agent.sent), 1)

    def test_a_bad_signature_never_wakes(self):
        self.host.agent = WakeAgent(comes_up=True)
        r = asyncio.run(self.s.cli({"t": "forward", "id": self.h["id"], "body": "{}", "headers": {}}))
        self.assertEqual(r["status"], 401)
        self.assertEqual(self.host.agent.woken, [])

    def test_a_public_delivery_is_accepted_and_wakes_in_the_background(self):
        self.host.agent = WakeAgent(comes_up=False)
        key = self.s.store.keys(self.h["id"])[0]
        body = b'{"a":1}'
        hd, tok = hooks.sign_test(self.h, key, body)

        async def go():
            r = await self.s.handle(meta_for(self.h, hd, tok), body)
            await asyncio.sleep(0)
            return r
        self.assertEqual(asyncio.run(go()), (200, {"ok": True}))
        self.assertEqual(self.host.agent.woken, ["hook"])

    def test_a_rate_limited_delivery_never_wakes(self):
        """Security review L1: the wake comes after the per-minute limit."""
        self.host.agent = WakeAgent(comes_up=True)
        self.s.minute[self.h["id"]] = __import__("collections").deque([self.s.clock()] * hooks.PER_MIN)
        r = self.forward()
        self.assertEqual(r["status"], 429)
        self.assertEqual(self.host.agent.woken, [])

    def test_status_advertises_the_wake(self):
        src = (Path(hook_service.__file__).with_name("serve.py")).read_text()
        self.assertIn('"main_wake": callable(getattr(self.agent, "wake", None))', src)
        self.assertTrue(callable(getattr(shared.SharedClaudeAgent, "wake", None)))


ACTIVE, OTHER = "aaaaaaa1", "bbbbbbb2"


def write_accounts(root, other_quota):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    items = [{"id": ACTIVE, "name": "主号", "method": "login", "added": 1},
             {"id": OTHER, "name": "备用号", "method": "token", "added": 2, **({"last_quota": other_quota} if other_quota else {})}]
    doc = {"v": 1, "harness": {"claude": {"active": ACTIVE, "items": items}, "codex": {"active": None, "items": []}}}
    path = root / "accounts.json"
    path.write_text(json.dumps(doc)); path.chmod(0o600)


class Alternate(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=TEST_TMP)) / "state"

    def test_room_or_a_reset_window_is_chosen_never_the_active_or_unknown(self):
        from agentj import quota_resume as qr
        now = 1_800_000_000
        write_accounts(self.root, {"pct": 5.0, "window": "week", "at": now - 600})
        self.assertEqual(qr.alternate_account(self.root, "claude", now)["id"], OTHER)
        write_accounts(self.root, {"pct": 99.0, "window": "week", "at": now - 600, "reset_at": now + 600})
        self.assertIsNone(qr.alternate_account(self.root, "claude", now))
        write_accounts(self.root, {"pct": 99.0, "window": "week", "at": now - 9000, "reset_at": now - 60})
        self.assertEqual(qr.alternate_account(self.root, "claude", now)["id"], OTHER)
        write_accounts(self.root, None)                       # never measured: unknown, not chosen
        self.assertIsNone(qr.alternate_account(self.root, "claude", now))
        self.assertIsNone(qr.alternate_account(self.root / "missing", "claude", now))


from test_p314_quota_resume import Base as P314Base  # noqa: E402


class AccountSwitch(P314Base):
    def test_switch_then_continue_on_the_new_account(self):
        from agentj import accounts, quota_resume as qr
        r = self.host.quota_resume
        use = patch.object(accounts, "use", new=AsyncMock(return_value={"ok": True}))
        use.start(); self.addCleanup(use.stop)

        async def go():
            self.assertTrue(r.account_switch("claude", {"id": OTHER, "name": "备用号"}, None, "session"))
            await r.switch_task
            self.assertFalse(r.account_switch("claude", {"id": OTHER, "name": "备用号"}, None, "session"))   # SWITCH_GAP
            for t in list(r.timers.values()):
                t.cancel()
        asyncio.run(go())
        accounts.use.assert_awaited_once_with(self.host, "claude", OTHER, device="auto:quota")
        rec = self.saved()["main"]
        self.assertTrue(rec["account"]); self.assertEqual(rec["to"], "claude")
        self.assertLessEqual(r.due_at(rec, "main") - time.time(), qr.SWITCH_DELAY + 1)
        self.assertIn("已自动切到你登记的另一个账号「备用号」", self.host.notes[-1])
        self.assertEqual(r.fire("main"), "fired")
        self.assertIn("〔已换号〕", self.host.agent.got[-1].text)

    def test_a_refused_switch_keeps_the_reset_schedule(self):
        from agentj import accounts
        r = self.host.quota_resume
        at = time.time() + 7200
        use = patch.object(accounts, "use", new=AsyncMock(return_value={"ok": False, "why": "conflict"}))
        use.start(); self.addCleanup(use.stop)

        async def go():
            r.account_switch("claude", {"id": OTHER, "name": "备用号"}, at, "session")
            await r.switch_task
            for t in list(r.timers.values()):
                t.cancel()
        asyncio.run(go())
        rec = self.saved()["main"]
        self.assertNotIn("account", rec)
        self.assertEqual(rec["at"], at)
        self.assertIn("预计", self.host.notes[-1])


class MainHitGate(unittest.TestCase):
    def setUp(self):
        from agentj import provenance
        self.root = Path(tempfile.mkdtemp(dir=TEST_TMP)) / "state"
        write_accounts(self.root, {"pct": 5.0, "window": "week", "at": 1})
        self.r = Mock()
        self.host = SimpleNamespace(st=SimpleNamespace(log=Mock(), root=self.root),
                                                        quota_resume=self.r, preferences={"quota": {"auto_switch_main": True}},
                                                        meter_state={})
        self.agent = SimpleNamespace(host=self.host, cfg={}, cur_send=None)
        for p in (patch.object(provenance, "is_owner", return_value=True),
                  patch.object(provenance, "turn_source", return_value={})):
            p.start(); self.addCleanup(p.stop)

    def hit(self, limit):
        from agentj import quota_resume as qr
        with patch.object(qr, "judge", return_value={"harness": "claude", "limit": limit, "at": time.time() + 3600}):
            qr.main_hit(self.agent, "claude", "You've hit your limit")

    def test_on_with_room_switches(self):
        self.hit("session")
        self.assertEqual(self.r.account_switch.call_args.args[0], "claude")
        self.assertEqual(self.r.account_switch.call_args.args[1]["id"], OTHER)
        self.r.hit.assert_not_called()

    def test_off_or_per_model_waits_for_the_reset(self):
        self.hit("opus")
        self.r.account_switch.assert_not_called()
        self.host.preferences = {"quota": {"auto_switch_main": False}}
        self.hit("session")
        self.r.account_switch.assert_not_called()
        self.assertEqual(self.r.hit.call_count, 2)

    def test_the_tasks_switch_alone_never_moves_the_main_conversation(self):
        """Security review M2: `quota.auto_switch` is tasks-only (its contract: "the main conversation never moves")."""
        self.host.preferences = {"quota": {"auto_switch": True}}
        self.hit("session")
        self.r.account_switch.assert_not_called()
        self.r.hit.assert_called_once()

    def test_the_main_switch_is_a_declared_default_off_phone_settable_key(self):
        from agentj import serve
        schema = json.loads((Path(serve.__file__).parent / "config/schema.json").read_text())["keys"]
        self.assertEqual((schema["quota.auto_switch_main"]["default"], schema["quota.auto_switch_main"]["tier"]), (False, "user"))
        self.assertIn("quota.auto_switch_main", serve.PREF_SET_KEYS)
        self.assertIn('"auto_switch_main": false', (Path(serve.__file__).parent / "config/defaults.json5").read_text())


if __name__ == "__main__":
    unittest.main()
