"""st_oxUoy (macOS, Codex, 0.31.13): four phone messages logged `msg_in` and then nothing — no `say_delivered`, no
`msg_steered` — for 18 minutes, until the owner pressed Stop. host.log could not say where each one waited.

What the code does (verified here with the real Host, the real CodexAgent and the stand-in app-server `fakecodex.py`):
- with a Codex that answers `turn/steer`, a plain owner message during a long turn goes INTO the turn at once
  (`say_delivered` + `msg_steered`) — a long turn alone does not hold messages;
- when the message cannot be steered (no `turn/steer`, a refusal, a voice note, a non-owner turn, something queued
  first, the turn lock held by a scheduled run …) it waits in the Agent's queue until the turn ends or Stop — and before
  this ticket host.log said nothing about that wait.
Now each waiting message gets payload-free stage lines: `msg_pending` (queued behind something), periodic
`msg_still_pending` (60 s, 5 min, then every 10 min, bounded) and `msg_wait_end` (how long it waited, how it left).
Fixed codes, ints and ids only: never message text, paths, commands or model output.

Every test runs with a throw-away HOME and XDG_* (a previous draft wrote through the real HOME)."""
import _hermetic  # noqa: F401,I001
from _testtmp import TEST_TMP  # noqa: E402,F401
import asyncio
import importlib
import json
import os
import pathlib
import pwd
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import compose, state as state_mod  # noqa: E402
from test_slash import _Chain  # noqa: E402

try:
    msg_stage = importlib.import_module("agentj.msg_stage")
except ImportError:            # the unmodified tree: the tests below must fail on their assertions, not skip
    msg_stage = None

REAL_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
EVENTS = ("msg_pending", "msg_still_pending", "msg_wait_end")
STAGES = {"waiting_turn_end", "waiting_task", "waiting_queue", "transcribing", "delivering", "agent_unresponsive"}
ALLOWED = {"ts", "ev", "device", "id", "stage", "behind", "turn_age_s", "idle_s", "asking", "children", "steer", "count",
           "agent", "waited_s", "outcome"}


def fake_home(case):
    """HOME and every XDG_* base under a throw-away folder (never the developer's real home)."""
    root = pathlib.Path(tempfile.mkdtemp(prefix="aj-fh-"))
    env = {"HOME": str(root / "home")}
    for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        env[k] = str(root / k.lower())
    for v in env.values():
        pathlib.Path(v).mkdir(parents=True, exist_ok=True)
    p = mock.patch.dict(os.environ, env)
    p.start()
    case.addCleanup(p.stop)
    case.addCleanup(lambda: __import__("shutil").rmtree(root, True))
    for v in env.values():
        case.assertFalse((os.path.realpath(v) + os.sep).startswith(REAL_HOME + os.sep), v)
    return root


def events(log_path, names=EVENTS):
    out = []
    if not pathlib.Path(log_path).exists():
        return out
    for line in pathlib.Path(log_path).read_text().splitlines():
        rec = json.loads(line)
        if rec.get("ev") in names:
            out.append(rec)
    return out


def payload_free(case, recs):
    for r in recs:
        case.assertLessEqual(set(r), ALLOWED, r)
        for k, v in r.items():
            if k in ("ev", "device", "stage", "steer", "outcome", "agent"):
                case.assertIsInstance(v, str, r)
                case.assertLessEqual(len(v), 40, r)
                case.assertNotIn("/", v, r)
                case.assertNotIn(" ", v, r)
            elif k in ("asking",):
                case.assertIsInstance(v, bool, r)
            elif v is not None:
                case.assertIs(type(v), int, r)
        if "stage" in r:
            case.assertIn(r["stage"], STAGES, r)


# ------------------------------------------------------------------ end to end: real Host + CodexAgent + fakecodex
class _Long(_Chain):
    KIND = "codex"
    MODE = None              # fakecodex steer mode: None = this app-server has no turn/steer (-32601)

    def setUp(self):
        fake_home(self)
        super().setUp()
        if self.MODE:
            pathlib.Path(str(self.log) + ".steer").write_text(self.MODE)

    def methods(self, name):
        return [x for x in self.logged() if x.get("method") == name]

    def flow(self, check):
        async def script(c):
            h, s = c["host"], c["s"]
            s.p33 = True
            n = [0]

            async def say(text):
                n[0] += 1
                sid = f"{n[0]:022d}"
                await h._app(s, {"t": "say", "sid": sid, "text": text, "ts": 0})

                def res():
                    return [o for _, o in c["sent"] if o.get("t") == "say_res" and o.get("sid") == sid]
                await c["wait"](res, 5000)
                self.assertTrue(res()[-1]["ok"], res())
                return res()[-1]["turn"]
            first = await say("SLEEP: 600")            # the long foreground job: the turn does not end by itself
            await c["wait"](lambda: h.agent.status == "working" and isinstance(h.agent.turn_id, str) and h.cur_turn == first)
            await check(c, h, first, say)
        self.run_chain(script)


class HeldBehindLongTurn(_Long):
    """The customer's shape: steering not available, four follow-ups, nothing delivered until Stop."""

    def test_four_messages_wait_then_stop_delivers_and_host_log_names_each_stage(self):
        words = ["qz7a 第一条补充", "qz7b /srv/qz7owner/x", "qz7c rm -rf ~/qz7d", "qz7e 第四条"]
        patches = [mock.patch.object(msg_stage, "MARKS", (0,)), mock.patch.object(msg_stage, "EVERY", 3600)] if msg_stage else []
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        async def check(c, h, first, say):
            pages = []
            for w in words:
                pages.append(await say(w))
            await c["wait"](lambda: h.agent.q.qsize() == 4)
            log = self.st.log_path
            self.assertEqual([r["id"] for r in events(log, ("say_delivered", "msg_steered"))], [first],
                             "only the long turn's own message was delivered while it runs")
            # 1. queued behind the running turn: one msg_pending per message, naming the running turn and why no steer
            await c["wait"](lambda: len(events(log, ("msg_pending",))) == 4, 5000)
            pend = events(log, ("msg_pending",))
            self.assertEqual([r["id"] for r in pend], pages)
            for r in pend:
                self.assertEqual((r["stage"], r["behind"]), ("waiting_turn_end", first), r)
                self.assertIsInstance(r["turn_age_s"], int)
                self.assertIs(r["asking"], False)
            self.assertEqual(pend[0]["steer"], "unsupported", "the probe found no turn/steer")
            self.assertEqual({r["steer"] for r in pend[1:]}, {"behind_queue"}, "later ones keep arrival order")
            # 2. the watchdog's existing tick reports each one still waiting, with the turn's app-server silence
            await h.turn_heal.tick()
            still = events(log, ("msg_still_pending",))
            self.assertEqual(sorted(r["id"] for r in still), sorted(pages))
            for r in still:
                self.assertEqual((r["stage"], r["behind"]), ("waiting_turn_end", first), r)
                self.assertIsInstance(r["waited_s"], int)
                self.assertIsInstance(r["idle_s"], int)
            # 3. Stop: the queued messages are delivered, each with how long it waited
            await h.stop_turn("dev")
            await c["wait"](lambda: len(events(log, ("say_delivered", "say_uncertain"))) >= 5, 30000)
            await c["idle"]()
            self.assertEqual(events(log, ("say_uncertain",)), [],
                             "Stop must not hand the first queued message to the app-server it is ending")
            self.assertEqual([r["id"] for r in events(log, ("say_delivered",))], [first] + pages)
            self.assertEqual(len(self.methods("turn/start")), 5, "each queued message started its own turn")
            ends = events(log, ("msg_wait_end",))
            self.assertEqual(sorted(r["id"] for r in ends), sorted(pages))
            self.assertEqual({r["outcome"] for r in ends}, {"delivered"})
            self.assertTrue(all(isinstance(r["waited_s"], int) for r in ends))
            payload_free(self, events(log))
            text = log.read_text()
            for needle in ("qz7", "第一条", "第四条", "/srv/qz7owner", "rm -rf", "SLEEP"):
                self.assertNotIn(needle, text, "host.log keeps no message text, path or command")
        self.flow(check)


class SteeredNotHeld(_Long):
    """Refutes "a long turn alone holds messages": with turn/steer the follow-up is delivered at once, no wait lines."""
    MODE = "1"

    def test_long_turn_with_steer_delivers_immediately(self):
        async def check(c, h, first, say):
            second = await say("补充")
            log = self.st.log_path
            await c["wait"](lambda: events(log, ("msg_steered",)), 5000)
            self.assertEqual([r["id"] for r in events(log, ("say_delivered",))], [first, second])
            self.assertEqual([(r["id"], r["into"]) for r in events(log, ("msg_steered",))], [(second, first)])
            self.assertFalse(events(log), "a steered message never waited: no stage lines")
            await h.stop_turn("dev")
            await c["idle"]()
        self.flow(check)


class HeldBehindTaskLock(_Long):
    """A scheduled / workflow run holds the Agent (turn_lock) while the chat Agent is idle: steering is impossible
    (`no_turn`) and Stop releases it through scheduler.stop_running — the stage says so."""

    def test_waiting_for_the_turn_lock_is_its_own_stage(self):
        async def check(c, h, first, say):
            await h.stop_turn("dev")
            await c["idle"]()
            await h.turn_lock.acquire()
            try:
                page = await say("排队消息")
                log = self.st.log_path
                await c["wait"](lambda: events(log, ("msg_pending",)), 5000)
                [r] = events(log, ("msg_pending",))
                self.assertEqual((r["id"], r["stage"], r["steer"]), (page, "waiting_task", "no_turn"), r)
                self.assertIsNone(r.get("behind"))
            finally:
                h.turn_lock.release()
            await c["wait"](lambda: events(log, ("msg_wait_end",)), 20000)
            await c["idle"]()
            payload_free(self, events(log))
        self.flow(check)


# ------------------------------------------------------------------ units: stages, bounds, endings
class _Log:
    def __init__(self):
        self.rows = []

    def log(self, ev, **kw):
        rec = {"ts": 0, **__import__("agentj.diagnostic_log", fromlist=["record"]).record(ev, kw, state_mod.State.LOG_FIELDS)}
        self.rows.append(rec)

    def of(self, name):
        return [r for r in self.rows if r["ev"] == name]


def host(status="working", **kw):
    lock = asyncio.Lock()
    agent = NS(kind="codex", status=status, q=asyncio.Queue(), event_at=time.monotonic() - 42,
               _asks_open=lambda: False, is_down=lambda: status == "down")
    h = NS(st=_Log(), agent=agent, cur_turn=7, turn_t0=time.monotonic() - 100, turn_lock=lock)
    for k, v in kw.items():
        setattr(h, k, v)
    return h


def send(page=9, **kw):
    s = compose.Send("dev1", "S" * 22, page, text="hello secret words")
    s.stage_watch = True
    for k, v in kw.items():
        setattr(s, k, v)
    return s


class Units(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fake_home(self)
        self.assertIsNotNone(msg_stage, "agentj.msg_stage exists")

    async def test_pending_behind_running_turn_names_turn_age_idle_card_and_steer(self):
        h, s = host(), send(steer_why="not_plain")
        h.agent._asks_open = lambda: True
        msg_stage.pending(h, s)
        [r] = h.st.of("msg_pending")
        self.assertEqual((r["id"], r["behind"], r["stage"], r["steer"], r["asking"]), (9, 7, "waiting_turn_end", "not_plain", True))
        self.assertGreaterEqual(r["turn_age_s"], 99)
        self.assertGreaterEqual(r["idle_s"], 41)
        payload_free(self, h.st.rows)

    async def test_idle_agent_logs_nothing_at_queue_time(self):
        h, s = host(status="idle"), send()
        msg_stage.pending(h, s)
        self.assertEqual(h.st.rows, [], "the ordinary path stays quiet")
        msg_stage.end(h, s, "delivered")
        self.assertEqual(h.st.rows, [], "no end line for a message that never waited visibly")

    async def test_unmarked_sends_are_ignored(self):
        h, s = host(), send()
        s.stage_watch = False
        msg_stage.pending(h, s)
        msg_stage.tick(h, {})
        self.assertEqual(h.st.rows, [])

    async def test_still_pending_marks_are_bounded(self):
        h, s = host(), send(steer_why="unsupported")
        msg_stage.pending(h, s)
        t0 = s.created
        seen = []
        for secs in (30, 61, 62, 299, 301, 899, 901, 1501, 2101, 2701, 3301, 3901, 4501, 9000, 20000):
            with mock.patch.object(msg_stage, "_now", return_value=t0 + secs):
                n = len(h.st.of("msg_still_pending"))
                msg_stage.tick(h, {"busy": True, "children": 1})
                if len(h.st.of("msg_still_pending")) > n:
                    seen.append(secs)
        self.assertEqual(seen[:4], [61, 301, 901, 1501], "60 s, 5 min, then every 10 min")
        self.assertEqual(len(seen), msg_stage.REPORTS, "bounded")
        r = h.st.of("msg_still_pending")[0]
        self.assertEqual((r["stage"], r["children"], r["waited_s"]), ("waiting_turn_end", 1, 61))

    async def test_stages(self):
        cases = [
            (host(), send(state="delivering"), {}, "delivering"),
            (host(), send(ready=asyncio.get_running_loop().create_future()), {}, "transcribing"),
            (host(status="down"), send(), {}, "agent_unresponsive"),
            (host(), send(), {"busy": True, "stuck": True}, "agent_unresponsive"),
            (host(), send(), {"busy": True}, "waiting_turn_end"),
            (host(status="idle"), send(), {}, "waiting_queue"),
            (host(agent=None), send(), {}, "agent_unresponsive"),
        ]
        locked = host(status="idle")
        await locked.turn_lock.acquire()
        cases.append((locked, send(), {}, "waiting_task"))
        for h, s, st, want in cases:
            self.assertEqual(msg_stage.snapshot(h, s, st)["stage"], want, (h, st))

    async def test_endings_log_wait_once_and_forget(self):
        for outcome in ("delivered", "cancelled", "uncertain"):
            h, s = host(), send()
            msg_stage.pending(h, s)
            msg_stage.end(h, s, outcome)
            msg_stage.end(h, s, outcome)
            [r] = h.st.of("msg_wait_end")
            self.assertEqual((r["id"], r["outcome"]), (9, outcome))
            self.assertIsInstance(r["waited_s"], int)
            msg_stage.tick(h, {})
            self.assertEqual(len(h.st.rows), 2)

    async def test_withdrawn_or_failed_message_ends_on_next_tick(self):
        h, s = host(), send()
        msg_stage.pending(h, s)
        s.state = "cancelled"
        msg_stage.tick(h, {})
        [r] = h.st.of("msg_wait_end")
        self.assertEqual(r["outcome"], "cancelled")

    async def test_unknown_steer_word_is_not_copied(self):
        h, s = host(), send(steer_why="/srv/qz7x said hello")
        msg_stage.pending(h, s)
        self.assertEqual(h.st.of("msg_pending")[0]["steer"], "other")

    async def test_registry_is_bounded(self):
        h = host()
        for i in range(msg_stage.TRACK + 20):
            msg_stage.pending(h, send(page=i))
        self.assertLessEqual(len(h._msg_wait), msg_stage.TRACK)

    async def test_log_fields_keep_the_stage_fields(self):
        self.assertLessEqual({"stage", "behind", "turn_age_s", "idle_s", "asking", "children", "steer", "waited_s"},
                             state_mod.State.LOG_FIELDS)


class Hooks(unittest.IsolatedAsyncioTestCase):
    """The serve / adapter hooks: queue_pending registers, say_delivered / queue_dropped end, the codex adapter
    records why it did not steer, and a steer that fell back before writing never logs result=ok."""

    def setUp(self):
        fake_home(self)

    async def test_codex_submit_records_why_not_steered(self):
        from test_p0269_steer import codex, send as csend
        a = codex(status="idle")
        a.host.queue_pending = mock.Mock()
        s = csend()
        a.submit(s)
        self.assertEqual(getattr(s, "steer_why", None), "no_turn")

    async def test_fallback_before_write_is_not_logged_ok(self):
        from test_p0269_steer import codex, send as csend
        from agentj import codex_steer
        a = codex()
        a.host.st = _Log()
        s = csend()
        s.delivery_allowed = lambda: False
        self.assertIs(await codex_steer.steer(a, s), False)
        [r] = a.host.st.of("codex_steer")
        self.assertNotEqual(r["result"], "ok")
        self.assertEqual(getattr(s, "steer_why", None), r["result"])

    async def test_serve_hooks_call_msg_stage(self):
        import inspect
        from agentj import serve, turn_heal
        src = inspect.getsource(serve.Host.queue_pending)
        self.assertIn("msg_stage.pending", src)
        for fn, word in ((serve.Host.say_delivered, "delivered"), (serve.Host.say_uncertain, "uncertain"),
                         (serve.Host.queue_dropped, "cancelled")):
            self.assertIn("msg_stage.end", inspect.getsource(fn))
            self.assertIn(f'"{word}"', inspect.getsource(fn))
        self.assertIn("msg_stage.tick", inspect.getsource(turn_heal.TurnHeal.tick))


if __name__ == "__main__":
    unittest.main()
