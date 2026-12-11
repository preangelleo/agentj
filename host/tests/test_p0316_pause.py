"""R-0091 whole-Agent pause (CONTRACT-0316-pause): owner-only, persistent; arrivals wait, the owner's own turns run."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import agent as agents, compose, controls, ctl_auth, hold, hook_service, provenance, tasks  # noqa: E402
from agentj.state import State  # noqa: E402

from test_l1 import Phone, _owner_host, _ready, _state  # noqa: E402
from test_controls import sign, task_dir  # noqa: E402
import test_p71_peer_service as p71  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent


def send(device, text, src):
    s = compose.Send(device, os.urandom(8).hex(), 0, text=text, by=device)
    s.source = src
    return s


class Recorder(agents.Agent):
    kind = "claude"

    async def turn(self, text):
        self.turns.append(getattr(self.cur_send, "text", text))


def mock_host(st):
    h = mock.MagicMock()
    h.st, h.turn_lock, h.peers = st, None, None
    h.agent_turn_start = lambda text, send=None: None
    h.hold = {"on": True, "q": []}
    return h


async def until(pred, n=200):
    for _ in range(n):
        if pred():
            return
        await asyncio.sleep(0.01)


class AgentQueue(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.host = mock_host(self.st)
        self.agent = Recorder(self.host, {"_workflow_ceo": True, "dir": self.tmp.name})
        self.agent.turns = []
        self.host.agent = self.agent
        self.agent.start()
        self.addCleanup(self.agent.task.cancel)

    async def test_webhook_heartbeat_wait_owner_runs_then_resume_in_order_once(self):
        hs = types.SimpleNamespace(host=self.host, log=lambda *a, **k: None)
        self.assertEqual(hook_service.HookService._to_agent(hs, "WEBHOOK", "h" * 22), "queued")
        self.agent.submit(send("heartbeat", "BEAT", provenance.system()))
        self.agent.submit(send("dev", "OWNER", provenance.phone()))
        await until(lambda: self.agent.turns)
        await asyncio.sleep(0.05)
        self.assertEqual(self.agent.turns, ["OWNER"], "only the owner's own message ran while paused")
        self.assertEqual(hold.count(self.host), 2)
        self.host.hold = {"on": False, "q": []}
        hold.release(self.host, [])
        await until(lambda: len(self.agent.turns) == 3)
        await asyncio.sleep(0.05)
        self.assertEqual(self.agent.turns, ["OWNER", "WEBHOOK", "BEAT"])
        hold.release(self.host, [])
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.agent.turns), 3, "no duplicate on a second release")

    async def test_owner_continuations_and_other_agents_never_wait(self):
        self.agent.submit(send("harness-switch", "HELLO", provenance.system()))
        await until(lambda: self.agent.turns)
        self.assertEqual(self.agent.turns, ["HELLO"])
        other = Recorder(self.host, {"_workflow_ceo": True, "dir": self.tmp.name})
        self.assertFalse(hold.keep(other, send("hook", "X", provenance.system())), "only the host's main Agent waits")

    async def test_estop_halt_drops_held_items(self):
        self.agent.submit(send("hook", "W", provenance.system()))
        await until(lambda: hold.count(self.host) == 1)
        dropped = []
        self.host.queue_dropped = dropped.append
        await self.agent.halt(clear_queue=True)
        self.assertEqual([d.text for d in dropped], ["W"])
        self.assertEqual(hold.count(self.host), 0)


class Scheduler(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.work = pathlib.Path(self.tmp.name) / "work"
        self.work.mkdir()
        task_dir(self.work, "daily", "SAY: VERDICT: ok — 好")
        row = tasks.rows(self.st, str(self.work))[0]
        tasks.set_enabled(self.st, str(self.work), "daily", True, "phone:x", row["tsha"])
        hold.edit(self.st, lambda d: d.update(on=True))
        self.host = types.SimpleNamespace(st=self.st, agent_cfg={"kind": "claude", "dir": str(self.work)}, lang="zh",
                                          hold=hold.read(self.st), stopped=lambda: False, preferences=None)
        self.sch = tasks.Scheduler(self.host)
        self.host.scheduler = self.sch

    def test_due_task_waits_once_survives_restart_and_runs_once_after_resume(self):
        with mock.patch.object(tasks, "matches", return_value=True):
            for minute in ("m1", "m2", "m3"):
                with mock.patch.object(tasks, "minute_key", return_value=minute):
                    self.sch._due()
        self.assertEqual(self.sch.waiting, [], "nothing runs while paused")
        q = hold.read(self.st)["q"]
        self.assertEqual([(x["k"], x["id"]) for x in q], [("task", "daily")], "fired 3x → one entry")
        self.assertEqual(tasks.load(self.st)["ran"]["daily"], "m3", "each due minute recorded")
        self.assertTrue(hold.read(State(self.st.root))["on"], "a fresh read (serve restart) is still paused")
        ran = []

        async def fake_run(tid, trigger):
            ran.append(tid)
        with mock.patch.object(self.sch, "run", fake_run):
            self.sch.waiting.append(("daily", "manual"))
            asyncio.run(self.sch._step())
            self.assertEqual(ran, [], "the scheduler queue is not drained while paused")
            self.sch.waiting.clear()
            self.sch.queued.clear()
            self.host.hold = {"on": False, "q": []}
            hold.release(self.host, q)
            self.assertEqual(self.sch.waiting, [("daily", "schedule")])
            asyncio.run(self.sch._step())
        self.assertEqual(ran, ["daily"])


class Friends(p71.Base):
    async def test_friend_message_waits_then_runs_after_resume(self):
        k = self.friend()
        hold.edit(self.host.st, lambda d: d.update(on=True))
        self.host.hold = hold.read(self.host.st)
        m = p71.pmsg("在吗？")
        self.svc.on_app(k.id, m)
        await p71.settle()
        self.assertEqual(self.sess.calls, [], "no friend turn while paused")
        q = hold.read(self.host.st)["q"]
        self.assertEqual([(x["k"], x["fid"], x["m"]["mid"]) for x in q], [("friend", k.id, m["mid"])])
        self.assertEqual(self.store.hist_page(k.id)[0][0]["s"], "held")
        self.svc.on_app(k.id, dict(m))           # the relay's retry: receipt only, no second entry
        self.assertEqual(len(hold.read(self.host.st)["q"]), 1)
        self.host.hold = {"on": False, "q": []}
        self.host.peers = self.svc
        hold.release(self.host, q)
        await p71.settle_pending(self.svc)
        self.assertEqual(len(self.sess.calls), 1)
        self.assertEqual(self.net.of("pack")[-1][1]["s"], "replied")


class PhoneAndTerminal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(pathlib.Path(self.tmp.name) / "c"),
                                                "XDG_CONFIG_HOME": str(pathlib.Path(self.tmp.name) / "xdg")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.st = _state(self.tmp.name)
        self.sent = []

    def got(self, t, r=None):
        return [o for _, o in self.sent if o["t"] == t and (r is None or o.get("r") == r)]

    def test_signed_pause_logged_refusals_logged_restart_keeps_it_resume(self):
        ph, host = Phone(self.st), _owner_host(self.st, self.sent)
        s = _ready(host, ph)
        other = Phone(self.st, "别的")

        async def go():
            await host._app(s, {"t": "hold", "r": "h0", "on": True})
            await host._app(s, sign(ph, "hold", {"on": True}, {"t": "hold", "r": "h1", "on": True}, key=other.sk))
            await host._app(s, sign(ph, "hold", {"on": False}, {"t": "hold", "r": "h2", "on": True}))
            self.assertEqual([(o["ok"], o["why"]) for o in self.got("ctl_res")],
                             [(False, "shape"), (False, "bad_signature"), (False, "bad_signature")])
            self.assertFalse(hold.read(self.st)["on"])
            await host._app(s, sign(ph, "hold", {"on": True}, {"t": "hold", "r": "ok1", "on": True}))
            self.assertTrue(self.got("ctl_res", "ok1")[0]["ok"])
        asyncio.run(go())
        self.assertTrue(hold.read(self.st)["on"])
        self.assertTrue(host.hold["on"])
        cl = [json.loads(x) for x in self.st.controls_path.read_text().splitlines()]
        self.assertEqual([(c["action"], c["result"]) for c in cl], [("hold", "refused:shape"), ("hold", "refused:bad_signature"),
                                                                    ("hold", "refused:bad_signature"), ("hold", "ok")])
        log = self.st.log_path.read_text()
        self.assertEqual(log.count('"control_refused"'), 3)
        self.assertIn('"ev": "hold"', log)
        # serve restart: a new Host reads the switch; a ready phone is told
        self.sent.clear()
        host2 = _owner_host(self.st, self.sent)
        self.assertTrue(host2.hold["on"])
        msg = hold.msg(host2)
        self.assertEqual((msg["t"], msg["on"], msg["by"]), ("hold_state", True, "手机"))
        s2 = _ready(host2, ph, cid=12)
        asyncio.run(host2._app(s2, sign(ph, "hold", {"on": False}, {"t": "hold", "r": "off", "on": False})))
        self.assertTrue(self.got("ctl_res", "off")[0]["ok"])
        self.assertFalse(hold.read(self.st)["on"])
        self.assertEqual(self.got("hold_state")[-1]["on"], False)

    def test_terminal_is_owner_claim_only_and_cli_works_without_serve(self):
        self.assertIn("hold", ctl_auth.SENSITIVE)
        self.assertIn("hold", controls.ACTIONS)
        env = {**os.environ, "AGENTJ_STATE_DIR": str(self.st.root)}
        for k in [k for k in env if k in ctl_auth.AGENT_ENV]:
            env.pop(k)
        agentj = str(HERE.parent / "bin" / "agentj")

        def run(*a):
            r = subprocess.run([agentj, *a], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, (a, r.stdout, r.stderr))
            return r.stdout
        run("pause")
        self.assertTrue(hold.read(self.st)["on"])
        self.assertIn("已暂停", run("pause", "status"))
        run("resume")
        self.assertFalse(hold.read(self.st)["on"])
        run("pause", "on")
        run("pause", "off")
        self.assertFalse(hold.read(self.st)["on"])

    def test_broken_file_reads_paused_and_owner_resume_rewrites(self):
        hold.path(self.st).write_text("{not json")
        self.assertTrue(hold.read(self.st)["on"])
        host = _owner_host(self.st, self.sent)
        asyncio.run(hold.set_(host, False, "terminal", "终端"))
        self.assertFalse(hold.read(self.st)["on"])
        self.assertEqual(os.stat(hold.path(self.st)).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
