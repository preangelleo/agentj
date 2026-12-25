"""vr-cloud-context-meter-1224: the phone's water, the heartbeat notices and the pre-compaction handover use one number —
the percentage Claude Code itself reports.

Newer Claude Code (seen on 2.1.357) reports `used_percentage` against the auto-compaction window, not against
`context_window_size`: {"pct": 63, "used": 251941, "max": 1000000}. The old "must equal used / max" rule threw that
reading away, so the water sat at the bottom and the half / three-quarter notices never came.
Older Claude Code: {"pct": 6, "used": 62082, "max": 1000000}.

`python test_vr_cloud_context_meter_1224.py --feed <used_percentage> <window> [<current_usage tokens>]` runs one status-line
blob through the real tap and prints the host's own meter message (web/test/vr-cloud-context-meter-1224.mjs paints it).
"""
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
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from agentj import agent as agents, claude_inbound, claude_statusline as tap, compact_status, compactprep  # noqa: E402
from agentj import context_snapshot as snap, heartbeat as hb, preferences, serve, shared  # noqa: E402
from agentj.state import State  # noqa: E402

NEW = {"pct": 63, "used": 251941, "max": 1000000}
OLD = {"pct": 6, "used": 62082, "max": 1000000}
SID = "aaaaaaaa-1111-2222-3333-444444444444"


def blob(pct, used=None, window=1000000, sid=SID):
    usage = None if used is None else {"input_tokens": 1, "output_tokens": 0, "cache_creation_input_tokens": 0,
                                       "cache_read_input_tokens": used - 1} if used else dict.fromkeys(
        ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"), 0)
    return {"session_id": sid, "model": {"id": "claude-opus-5-6", "display_name": "Opus 5.6"},
            "context_window": {"context_window_size": window, "used_percentage": pct, "current_usage": usage}}


class Agent:
    """A shared Claude Code session whose readings come from the real tap file."""
    native_source = {"kind": "terminal", "role": "owner"}
    kind = "claude"
    _read_native = shared.SharedClaudeAgent._read_native
    _fresh_native = shared.SharedClaudeAgent._fresh_native

    def __init__(self, host, work):
        self.host, self.cfg = host, {"session_mode": "shared", "dir": str(work), "kind": "claude"}
        self.session = {"sessionId": SID}
        self.status, self.halting, self.cur_send, self.cur_cmd = "idle", False, None, None
        self.compacted_at, self.transcript = None, None
        self.q, self.got = asyncio.Queue(), []

    def submit(self, x):
        self.got.append(x)

    def is_down(self):
        return False


class Chain:
    """status-line stdin → installed tap command → state file → shared agent → serve.Host → the phone's meter message."""

    def __init__(self, home):
        self.home = pathlib.Path(home)
        self.work = self.home / "work"
        self.work.mkdir()
        claude_inbound.path().parent.mkdir(parents=True, exist_ok=True)
        self.st = State(self.home / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        tap.set_enabled(True, self.st.root, None)
        self.command = json.loads(claude_inbound.path().read_text())["statusLine"]["command"]
        self.host = serve.Host(self.st, events="jsonl", read_stdin=False)
        self.host._post = lambda *a, **k: None
        self.agent = self.host.agent = Agent(self.host, self.work)

    def feed(self, b):
        env = {**os.environ, "PYTHONPATH": str(HERE.parent)}
        subprocess.run(self.command, shell=True, input=json.dumps(b).encode(), env=env, check=True, timeout=30)
        self.host.meter_update(**asyncio.run(self.agent._fresh_native()))
        return self.host._meter_msg()


def environment(home):
    return patch.dict(os.environ, {"HOME": str(home), "CLAUDE_CONFIG_DIR": str(pathlib.Path(home) / "cc"),
                                   "XDG_CONFIG_HOME": str(pathlib.Path(home) / "config")})


class Numbers(unittest.TestCase):
    def test_new_claude_reading_is_its_own_percentage(self):
        self.assertEqual(snap.percent(NEW), 63)
        view = snap.view(NEW)
        self.assertEqual(view["max"], 1000000, "the whole window is kept, only not used for the level")
        self.assertAlmostEqual(100 * view["used"] / view["window"], 63, places=2)

    def test_window_follows_the_reading_not_a_constant(self):
        for limit in (160000, 200000, 400000, 640000, 967000):
            for pct in (25, 63, 90):
                v = snap.view({"pct": pct, "used": limit * pct // 100, "max": 1000000})
                self.assertAlmostEqual(v["window"], limit, delta=limit * 0.001)

    def test_old_claude_reading(self):
        self.assertEqual(snap.percent(OLD), 6)
        self.assertEqual(snap.view(OLD)["window"], 1000000, "both agree: the reported window is the exact one")

    def test_edges_and_partial_readings(self):
        for ctx, want in (({"pct": 0, "used": 0, "max": 200000}, 0), ({"pct": 0}, 0), ({"pct": 100}, 100),
                          ({"pct": 100, "used": 400000, "max": 1000000}, 100), ({"pct": 80}, 80),
                          ({"used": 750, "max": 1000}, 75), ({"used": 0, "max": 1000}, 0), ({"used": 1000, "max": 1000}, 100),
                          ({"pct": 63, "used": 251941}, 63), ({"pct": None, "used": 750, "max": 1000}, 75)):
            self.assertEqual(snap.percent(ctx), want, ctx)
        self.assertEqual(snap.view({"pct": 63, "used": 251941})["window"], 399906)
        self.assertNotIn("window", snap.view({"pct": 80}))
        self.assertEqual(snap.view({"used": 750, "max": 1000}), {"used": 750, "max": 1000}, "Codex / OpenCode / ACP unchanged")

    def test_only_broken_readings_are_unknown(self):
        nan, inf = float("nan"), float("inf")
        for ctx in (None, {}, [], {"pct": "63"}, {"pct": True}, {"pct": -1}, {"pct": 101}, {"pct": nan}, {"pct": inf},
                    {"pct": 101, "used": 750, "max": 1000}, {"used": -1, "max": 1000}, {"used": 1001, "max": 1000},
                    {"used": 5, "max": 0}, {"used": nan, "max": 1000}, {"used": "5", "max": 1000}, {"used": 5}, {"max": 5}):
            self.assertIsNone(snap.percent(ctx), ctx)

    def test_numbers_that_cannot_agree_are_not_shown_beside_the_percentage(self):
        # The auto-compaction window cannot be larger than the whole one: keep the level, drop the contradicting pair.
        for ctx in ({"pct": 15, "used": 900000, "max": 1000000}, {"pct": 0, "used": 90000, "max": 1000000},
                    {"pct": 40, "used": float("nan"), "max": 1000000}):
            v = snap.view({**ctx, "session_id": SID})
            self.assertEqual((v["pct"], v["session_id"]), (ctx["pct"], SID))
            self.assertFalse({"used", "max", "window"} & set(v), v)

    def test_status_line_blob(self):
        self.assertEqual(tap.measured(blob(63, 251941))["ctx"], NEW)
        self.assertEqual(tap.measured(blob(6, 62082))["ctx"], OLD)
        self.assertEqual(tap.measured(blob(100))["ctx"]["pct"], 100)
        for bad in (101, 150, -1, "63", True):
            self.assertIsNone(tap.measured(blob(bad, 251941))["ctx"], bad)
        self.assertIsNone(tap.measured(blob(None))["ctx"], "after a compaction Claude Code reports null until the next reply")
        q = tap.measured({**blob(1), "rate_limits": {"five_hour": {"used_percentage": 101}}})["h5"]
        self.assertEqual(q["pct"], 100, "the quota windows are read as before")


class OwnClaude(unittest.TestCase):
    """Agent J's own Claude Code process: get_context_usage. Measured on 2.1.358 with a 100 000 auto-compaction window:
    totalTokens 16404, maxTokens 100000, percentage 16."""

    def reading(self, answer):
        got = {}
        a = SimpleNamespace(proc=SimpleNamespace(returncode=None), cur_model=lambda: "opus", meter=lambda **kw: got.update(kw),
                            control=AsyncMock(return_value=answer))
        asyncio.run(agents.ClaudeAgent.context_meter(a))
        return got["ctx"]

    def test_uses_the_reported_percentage(self):
        ctx = self.reading({"totalTokens": 251941, "maxTokens": 1000000, "percentage": 63})
        self.assertEqual(snap.percent(ctx), 63)
        ctx = self.reading({"totalTokens": 16404, "maxTokens": 100000, "percentage": 16})
        self.assertEqual((snap.percent(ctx), snap.view(ctx)["window"]), (16, 100000))

    def test_without_a_percentage_and_broken(self):
        self.assertEqual(snap.percent(self.reading({"totalTokens": 500, "maxTokens": 1000})), 50)
        self.assertIsNone(self.reading({"totalTokens": 500, "maxTokens": 1000, "percentage": 140}))
        self.assertIsNone(self.reading({"totalTokens": 500}))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = environment(tmp.name)
        p.start()
        self.addCleanup(p.stop)
        self.c = Chain(tmp.name)
        self.host, self.agent, self.h = self.c.host, self.c.agent, self.c.host.heartbeat
        self.host.background_done.pending = {"fixture": {"exit_code": 0}}      # a real reason to wake (P589)
        self.host.preferences = preferences.merge(self.host.preferences or {}, {"heartbeat": {"quiet_enabled": False, "daily_at": ""}})
        for p in (patch.object(hb, "_night", return_value=False), patch.object(hb, "day_of", return_value="2026-12-24"),
                  patch.object(type(self.c.st), "devices", return_value={"d1": {"name": "phone"}})):
            p.start()
            self.addCleanup(p.stop)

    def beat(self):
        r = asyncio.run(self.h.tick(self.h.next_due() + 1))
        self.assertTrue(r and r["ok"], r)
        self.agent.got[-1].state = "delivered"
        return self.agent.got[-1].text

    def test_phone_gets_63_and_a_matching_window(self):
        ctx = self.c.feed(blob(63, 251941))["ctx"]
        self.assertEqual((ctx["pct"], ctx["used"], ctx["window"], ctx["max"]), (63, 251941, 399906, 1000000))
        ctx = self.c.feed(blob(6, 62082))["ctx"]
        self.assertEqual((ctx["pct"], ctx["used"], ctx["window"]), (6, 62082, 1000000))

    def test_heartbeat_half_and_three_quarters_once_each(self):
        half, must = "上下文已用到一半", "上下文已用到四分之三"
        self.c.feed(blob(49, 196000))
        self.assertNotIn("上下文已用到", self.beat())
        self.c.feed(blob(63, 251941))
        text = self.beat()
        self.assertIn(half, text)
        self.assertIn(hb.SELF_COMPACT[0], text, "the beat asks for the handover and the compaction")
        self.assertNotIn("上下文已用到", self.beat())
        self.c.feed(blob(76, 304000))
        self.assertIn(must, self.beat())
        self.assertNotIn("上下文已用到", self.beat())

    def test_level_drops_after_a_compaction_and_no_old_number_stays(self):
        self.assertEqual(self.c.feed(blob(90, 360000))["ctx"]["pct"], 90)
        self.agent.compacted_at = time.time() + 0.001
        time.sleep(0.02)
        self.host.meter_update(**asyncio.run(self.agent._fresh_native()))
        self.assertIsNone(self.host._meter_msg()["ctx"], "the reading from before the compaction is gone")
        self.assertIsNone(self.c.feed(blob(None))["ctx"])
        self.assertEqual(self.c.feed(blob(8, 32000))["ctx"]["pct"], 8)
        self.assertIsNone(self.h.context_note(0, {}))

    def test_other_session_and_expired(self):
        self.c.feed(blob(63, 251941))
        self.agent.session = {"sessionId": "bbbbbbbb-1111-2222-3333-444444444444"}
        self.assertIsNone(self.host._meter_msg()["ctx"])
        self.agent.session = {"sessionId": SID}
        self.assertEqual(self.host._meter_msg()["ctx"]["pct"], 63)
        with patch.object(snap.time, "time", return_value=time.time() + snap.MAX_AGE + 5):
            self.assertIsNone(snap.current(self.host))
            self.assertIsNone(self.h.context_note(0, {}))

    def test_broken_reading_never_reaches_the_phone(self):
        self.c.feed(blob(63, 251941))
        self.assertIsNone(self.c.feed(blob(140, 251941))["ctx"])

    def test_handover_reminder_before_compaction(self):
        self.agent.cfg = {"session_mode": "independent", "dir": str(self.c.work), "language": "zh"}
        self.agent.persist, self.agent.cmd_compact = True, lambda arg: None
        self.c.st.set_agent_session("claude", SID)
        remind = compactprep.REMIND["zh"]
        meter = lambda **ctx: self.host.meter_update(ctx={**ctx, "session_id": SID})  # noqa: E731
        with patch.object(compactprep, "lang", return_value="zh"):
            meter(pct=49, used=196000, max=1000000)
            self.assertNotIn(remind, compactprep.decorate(self.agent, "hi"))
            meter(**NEW)
            self.assertIn(remind, compactprep.decorate(self.agent, "hi"))
            self.assertNotIn(remind, compactprep.decorate(self.agent, "hi"), "once per epoch")
            asyncio.run(compactprep.compacted(self.agent))
            self.assertNotIn(remind, compactprep.decorate(self.agent, "hi"), "the meter has not moved since the compaction")
            meter(pct=50)
            self.assertIn(remind, compactprep.decorate(self.agent, "hi"), "a percentage alone is enough, exactly at half")
        run = compact_status._ctx(self.host)
        self.assertEqual(run["pct"], 50)
        meter(**NEW)
        self.assertEqual({k: compact_status._ctx(self.host)[k] for k in ("used", "max", "pct")},
                         {"used": 251941, "max": 399906, "pct": 63})


def feed_main(argv):
    with tempfile.TemporaryDirectory() as home, environment(home):
        pct = json.loads(argv[0])
        msg = Chain(home).feed(blob(pct, int(argv[2]) if len(argv) > 2 else None, int(argv[1])))
        print("METER " + json.dumps(msg))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--feed"]:
        feed_main(sys.argv[2:])
    else:
        unittest.main()
