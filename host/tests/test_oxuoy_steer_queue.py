"""st_oxUoy follow-up (12-12 22:26): early phone messages went into the long Codex turn, then three waited 4m35s,
10m16s and 16m14s and were answered 2–3 s after delivery — i.e. they sat in the queue until the long turn ended.

Two causes in `codex_steer.eligible`, both reproduced here with the real Host, CodexAgent and fakecodex (steer mode 1):
1. ANY queued item made every later owner message `behind_queue` — including a host notice (a background job that
   finished, a heartbeat, a hook notice) that is never steered itself and only runs after the turn. One background job
   finishing during a long turn therefore blocked all owner steering until the turn ended.
2. An owner message queued for a moment (`no_turn` while the turn was briefly not steerable, a refusal) was never
   offered to the turn again, and every later owner message queued behind it.
Fixed: only waiting owner messages hold later ones back (their order is kept); host items never block; queued owner
messages are steered in arrival order as soon as the turn is steerable (on the next owner message or the 15 s tick),
with a bounded number of retries per message.

Every test runs with a throw-away HOME and XDG_*."""
import _hermetic  # noqa: F401,I001
from _testtmp import TEST_TMP  # noqa: E402,F401
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from test_oxuoy_msg_stage import _Long, events  # noqa: E402


class _Steer(_Long):
    MODE = "1"

    def steered_texts(self):
        return ["".join(x.get("text", "") for x in (m.get("params") or {}).get("input") or [])
                for m in self.methods("turn/steer")]

    async def host_notice(self, h):
        from agentj.background_done import CompletionSend
        page = h.hist_add({"k": "agent", "via": "background_done", "text": "job done"}, "", "open")
        n = CompletionSend(page["id"], "background job finished", ["run:0123456789ab"])
        h.agent.submit(n)
        return n


class HostNoticeDoesNotBlockSteer(_Steer):
    def test_owner_message_steers_past_a_queued_host_notice(self):
        async def check(c, h, first, say):
            notice = await self.host_notice(h)
            await c["wait"](lambda: h.agent.q.qsize() == 1)
            second = await say("qz8 补充一")
            log = self.st.log_path
            await c["wait"](lambda: events(log, ("msg_steered",)), 5000)
            self.assertEqual([(r["id"], r["into"]) for r in events(log, ("msg_steered",))], [(second, first)],
                             "a host notice waiting for the next turn must not hold the owner's message back")
            self.assertEqual(self.steered_texts(), ["qz8 补充一"])
            self.assertEqual(list(h.agent.q._queue), [notice], "the notice keeps its place for the next turn")
            await h.stop_turn("dev")
            await c["idle"]()
        self.flow(check)


class TransientQueueDrains(_Steer):
    def test_queued_owner_message_goes_in_first_when_the_next_one_arrives(self):
        async def check(c, h, first, say):
            log = self.st.log_path
            h.agent.quiet = True                     # a moment the turn cannot take input (e.g. compaction)
            a = await say("qz8 第一条")
            await c["wait"](lambda: h.agent.q.qsize() == 1)
            self.assertEqual(events(log, ("msg_steered",)), [])
            h.agent.quiet = False
            b = await say("qz8 第二条")
            await c["wait"](lambda: len(events(log, ("msg_steered",))) == 2, 5000)
            self.assertEqual([(r["id"], r["into"]) for r in events(log, ("msg_steered",))], [(a, first), (b, first)],
                             "arrival order kept: the queued one first, then the new one, both into the running turn")
            self.assertEqual(self.steered_texts(), ["qz8 第一条", "qz8 第二条"])
            self.assertTrue(h.agent.q.empty())
            self.assertEqual([r["id"] for r in events(log, ("say_delivered",))], [first, a, b])
            ends = {r["id"]: r["outcome"] for r in events(log, ("msg_wait_end",))}
            self.assertEqual(ends.get(a), "delivered")
            await h.stop_turn("dev")
            await c["idle"]()
            self.assertEqual(len(self.methods("turn/start")), 1, "nothing replayed as a new turn")
        self.flow(check)

    def test_watchdog_tick_steers_a_queued_owner_message(self):
        async def check(c, h, first, say):
            log = self.st.log_path
            h.agent.quiet = True
            a = await say("qz8 单独一条")
            await c["wait"](lambda: h.agent.q.qsize() == 1)
            h.agent.quiet = False
            await h.turn_heal.tick()
            await c["wait"](lambda: events(log, ("msg_steered",)), 5000)
            self.assertEqual([(r["id"], r["into"]) for r in events(log, ("msg_steered",))], [(a, first)])
            self.assertTrue(h.agent.q.empty())
            await h.stop_turn("dev")
            await c["idle"]()
        self.flow(check)

    def test_still_unsteerable_keeps_both_in_order(self):
        async def check(c, h, first, say):
            log = self.st.log_path
            h.agent.quiet = True
            a = await say("qz8 甲")
            b = await say("qz8 乙")
            await c["wait"](lambda: h.agent.q.qsize() == 2)
            await h.turn_heal.tick()
            self.assertEqual(events(log, ("msg_steered",)), [])
            self.assertEqual([getattr(x, "turn", None) for x in h.agent.q._queue], [a, b])
            h.agent.quiet = False
            await h.stop_turn("dev")
            await c["wait"](lambda: len(events(log, ("say_delivered",))) == 3, 30000)
            await c["idle"]()
            self.assertEqual([r["id"] for r in events(log, ("say_delivered",))], [first, a, b])
        self.flow(check)


class RefusedRetriesAreBounded(_Long):
    MODE = "refuse"

    def test_refused_message_is_retried_a_few_times_then_waits(self):
        async def check(c, h, first, say):
            log = self.st.log_path
            a = await say("qz8 被拒")
            await c["wait"](lambda: h.agent.q.qsize() == 1)
            for _ in range(8):
                await h.turn_heal.tick()
                await c["wait"](lambda: not getattr(h.agent, "steer_n", 0), 5000)
            from agentj import codex_steer
            self.assertLessEqual(len(self.methods("turn/steer")), 1 + codex_steer.RETRIES)
            self.assertEqual(events(log, ("msg_steered",)), [])
            self.assertEqual(h.agent.q.qsize(), 1, "still queued: delivered after the turn")
            await h.stop_turn("dev")
            await c["wait"](lambda: len(events(log, ("say_delivered",))) == 2, 30000)
            await c["idle"]()
            self.assertEqual([r["id"] for r in events(log, ("say_delivered",))], [first, a])
        self.flow(check)


class HeldStateOnPhone(_Long):
    """Jarvis 12-12 (e) 2: a message that could not be inserted tells the phone where it waits and why (codes only)."""

    def test_queued_bubbles_get_stage_and_reason(self):
        async def check(c, h, first, say):
            await say("qz8 一")
            await say("qz8 二")
            await c["wait"](lambda: h.agent.q.qsize() == 2)

            def held():
                return [(o["sid"][-1], o["stage"], o["why"]) for _, o in c["sent"]
                        if o.get("t") == "say_state" and o.get("s") == "held"]
            await c["wait"](lambda: len(held()) == 2, 5000)
            self.assertEqual(held(), [("2", "waiting_turn_end", "unsupported"), ("3", "waiting_turn_end", "behind_queue")])
            await h.turn_heal.tick()
            self.assertEqual(len(held()), 2, "said once; repeated only when the stage or reason changes")
            for _, o in c["sent"]:
                if o.get("s") == "held":
                    self.assertLessEqual(set(o), {"t", "sid", "s", "stage", "why"})
            await h.stop_turn("dev")
            await c["idle"]()
        self.flow(check)


class SecurityR4(unittest.IsolatedAsyncioTestCase):
    """security r4 (CONDITIONAL): S1 owner channels / recovery checkpoints keep order, S2 a refused drain never reorders,
    S3 no steer into a turn being interrupted, S4 e-stop mid-steer never respawns, N1 the tick survives a drain error."""

    def setUp(self):
        from test_oxuoy_msg_stage import fake_home
        fake_home(self)

    def agent(self, **kw):
        from test_p0269_steer import codex
        return codex(**kw)

    def send(self, text="补充", **kw):
        from test_p0269_steer import send
        return send(text, **kw)

    async def test_s1_owner_channel_and_recovery_checkpoint_hold_later_messages(self):
        from agentj import codex_steer, provenance
        a = self.agent()
        a.q.put_nowait(self.send("删掉 X", source=provenance.telegram_owner(1)))
        self.assertEqual(codex_steer.eligible(a, self.send("算了别删")), "behind_queue")
        b = self.agent()
        b.q.put_nowait(self.send("暂停时发的", recovery_checkpoint=True))
        self.assertEqual(codex_steer.eligible(b, self.send()), "behind_queue")
        c = self.agent()
        from agentj import agent as agents
        c.q.put_nowait(agents.Cmd("compact", ""))
        self.assertEqual(codex_steer.eligible(c, self.send()), "behind_queue", "N2: a queued command still holds")

    async def test_s2_refused_drain_keeps_queue_order(self):
        import asyncio
        from agentj import codex_steer
        from agentj.agent_codex import RPCError
        a = self.agent()
        host_item, x, y = self.send("审批事件", source=None), self.send("x"), self.send("y")
        host_item.sid = None
        a.q.put_nowait(host_item)
        a.q.put_nowait(x)
        a.q.put_nowait(y)
        a.call.side_effect = RPCError({"code": -32600, "message": "no active turn to steer"})
        await codex_steer.drain(a)
        await asyncio.gather(*a.tasks)
        self.assertEqual(list(a.q._queue), [host_item, x, y])
        self.assertEqual(x.state, "pending")

    async def test_s2_run_loop_never_runs_a_message_a_drain_steered(self):
        import asyncio
        from agentj import codex_steer
        a = self.agent()
        x = self.send("x")
        a.q.put_nowait(x)
        gate = asyncio.Event()

        async def slow(*_a, **_k):
            await gate.wait()
            return {"turnId": "turn-1"}
        a.call.side_effect = slow
        d = asyncio.ensure_future(codex_steer.drain(a))
        await asyncio.sleep(0)
        self.assertIn(x, list(a.q._queue), "the message keeps its place while the steer is in flight")
        took = await a.q.get()                       # the turn ended meanwhile: the run loop takes the head
        self.assertIs(took, x)
        skip = asyncio.ensure_future(a.skip_steered(took))
        await asyncio.sleep(0)
        self.assertFalse(skip.done(), "the run loop waits for the steer's answer")
        gate.set()
        await d
        self.assertTrue(await skip, "steered into the turn: never started again")
        self.assertEqual(x.state, "delivered")

    async def test_s3_no_steer_into_a_turn_being_interrupted(self):
        from types import SimpleNamespace as NS
        from agentj import codex_steer
        a = self.agent()
        target = NS(live=lambda ag: True, proc=a.proc, tid="th", turn_id="turn-1", done=a.turn_done)
        self.assertTrue(await a.interrupt_request(a.proc, expected_target=target))
        self.assertEqual(codex_steer.eligible(a, self.send()), "no_turn")
        a.q.put_nowait(self.send("排队的"))
        a.call.reset_mock()
        await codex_steer.drain(a)
        a.call.assert_not_awaited()

    async def test_s4_estop_mid_steer_drops_and_never_respawns(self):
        import asyncio
        from unittest.mock import AsyncMock
        from agentj import codex_steer
        from agentj.agent_codex import CodexAgent, RPCError
        a = self.agent()
        dropped = []
        stop = [False]
        a.host.stopped = lambda: stop[0]
        a.host.queue_dropped = lambda item, why="stopped": dropped.append((item, why))
        x = self.send("x")
        a.q.put_nowait(x)
        gate = asyncio.Event()

        async def refuse(*_a, **_k):
            await gate.wait()
            raise RPCError({"code": -32600, "message": "no active turn to steer"})
        a.call.side_effect = refuse
        d = asyncio.ensure_future(codex_steer.drain(a))
        await asyncio.sleep(0)
        stop[0] = True                              # 全部停止 while the steer waits
        gate.set()
        await d
        self.assertEqual(x.state, "cancelled")
        self.assertEqual(dropped, [(x, "stopped")])
        me = NSAgent(proc=None, host=a.host, cur_send=self.send("y"), _spawn=AsyncMock(return_value=True),
                     _thread=AsyncMock(return_value=True))
        self.assertFalse(await CodexAgent._ready(me))
        me._spawn.assert_not_awaited()

    async def test_n1_tick_survives_a_drain_error(self):
        from types import SimpleNamespace as NS
        from agentj import turn_heal
        boom = NS(steer_queued=lambda: 1 / 0)
        h = NS(agent=boom, stopped=lambda: False, st=NS(log=lambda *a, **k: None))
        th = object.__new__(turn_heal.TurnHeal)
        th.h, th.healing, th.state = h, False, {}
        th.measure = lambda: {}
        th._refresh_pages = lambda: None
        await th.tick()                              # must not raise


class AttachmentsDoNotBlock(unittest.IsolatedAsyncioTestCase):
    """Jarvis 12-12 23:0x (customer: a message with a picture waited 16m14s while plain texts in another long turn went in
    at once): a picture is plain rendered text and steers; a voice note is held only while it is being transcribed, then
    goes in, in order, and the plain texts behind it follow."""

    def setUp(self):
        from test_oxuoy_msg_stage import fake_home
        fake_home(self)

    async def test_picture_message_steers(self):
        from test_p0269_steer import codex, send
        from agentj import codex_steer
        a = codex()
        s = send("看这张图\n\n〔附件〕/tmp/x/photo.jpg (image/jpeg)", blobs=["b1"])
        self.assertIsNone(codex_steer.eligible(a, s))

    async def test_voice_note_holds_only_while_transcribing(self):
        import asyncio
        from test_p0269_steer import codex, send
        from agentj import codex_steer
        a = codex()
        prep, ready = object(), asyncio.get_running_loop().create_future()
        voice, text = send("〔语音〕", prep=prep, ready=ready), send("纯文字")
        a.q.put_nowait(voice)
        self.assertEqual(codex_steer.eligible(a, voice), "not_plain")
        self.assertEqual(codex_steer.eligible(a, text), "behind_queue", "order kept while it is transcribed")
        a.q.put_nowait(text)
        ready.set_result(True)
        voice.text = "〔语音转写〕先做 A"
        await codex_steer.drain(a)
        self.assertEqual([c.args[1]["input"][0]["text"] for c in a.call.await_args_list], ["〔语音转写〕先做 A", "纯文字"])
        self.assertTrue(a.q.empty())
        self.assertEqual((voice.state, text.state), ("delivered", "delivered"))


class SecurityR5(unittest.IsolatedAsyncioTestCase):
    """security r5: e-stop / a clearing halt while a drain steer is in flight must not answer cancelled for a message that
    may already be in the turn (P33-X08); no steer during the host's tail cut."""

    def setUp(self):
        from test_oxuoy_msg_stage import fake_home
        fake_home(self)

    def _host(self, a):
        from agentj import serve
        posted, released = [], []
        h = a.host
        h.uploads = NS(release=released.append)
        h.hist_update = lambda *a_, **k: None
        h._post = lambda *a_: posted.append(a_[2])
        h._send_device = object()
        h.st = NS(log=lambda *a_, **k: None, root="/nonexistent")
        h.queue_dropped = lambda item, why="stopped": serve.Host.queue_dropped(h, item, why)
        return posted, released

    async def _flight(self, answer):
        import asyncio
        from unittest.mock import patch
        from test_p0269_steer import codex, send
        from agentj import codex_steer, serve
        a = codex()
        posted, released = self._host(a)
        x = send("x", blobs=["b1"])
        a.q.put_nowait(x)
        gate = asyncio.Event()

        async def slow(*_a, **_k):
            await gate.wait()
            return answer()
        a.call.side_effect = slow
        d = asyncio.ensure_future(codex_steer.drain(a))
        await asyncio.sleep(0)
        with patch.object(serve, "_rcpt", lambda *a_: None):
            while not a.q.empty():                       # what halt(clear_queue=True) does
                a.host.queue_dropped(a.q.get_nowait())
            self.assertEqual(posted, [], "nothing answered while the steer may land")
            gate.set()
            await d
        return x, posted, released

    async def test_clear_during_steer_that_lands_never_says_cancelled(self):
        x, posted, released = await self._flight(lambda: {"turnId": "turn-1"})
        self.assertEqual(x.state, "delivered")
        self.assertEqual((posted, released), ([], []))

    async def test_clear_during_refused_steer_drops_it_once(self):
        from agentj.agent_codex import RPCError

        def refuse():
            raise RPCError({"code": -32600, "message": "no active turn to steer"})
        x, posted, released = await self._flight(refuse)
        self.assertEqual(x.state, "cancelled")
        self.assertEqual([m["s"] for m in posted if m.get("t") == "say_state"], ["cancelled"])
        self.assertEqual(released, [["b1"]])

    async def test_no_steer_during_tail_cut(self):
        from test_p0269_steer import codex, send
        from agentj import codex_steer
        a = codex()
        a.tail_cut = a.turn_id
        self.assertEqual(codex_steer.eligible(a, send()), "no_turn")


NS = __import__("types").SimpleNamespace


def NSAgent(**kw):
    from types import SimpleNamespace as NS
    return NS(**kw)


if __name__ == "__main__":
    unittest.main()
