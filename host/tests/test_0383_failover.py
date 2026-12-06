"""The automatic switch never treats an uncertain native dispatch as an unsent owner message."""
import _hermetic  # noqa: F401
import unittest

from agentj import failover


class FailoverRules(unittest.TestCase):
    def test_disabled_by_default_and_only_explicit_targets(self):
        self.assertIsNone(failover.rule({}))
        self.assertIsNone(failover.rule({"quota": True, "errors": True, "claude_to": "codex"}))
        self.assertIsNone(failover.rule({"quota": True, "claude_to": "claude"}))
        self.assertIsNone(failover.rule({"timeout_minutes": 0, "claude_to": "codex"}))
        self.assertIsNone(failover.rule({"quota": True, "claude_to": "gemini"}))
        self.assertEqual(failover.rule({"quota": True, "claude_to": "codex"}), {
            "quota": True, "claude_to": "codex",
        })

    def test_idle_threshold_uses_native_activity_and_requires_no_pending_tool(self):
        self.assertFalse(failover.silent_for({"idle_s": 599, "children": 0}, 10))
        self.assertFalse(failover.silent_for({"idle_s": 600, "children": 1}, 10))
        self.assertFalse(failover.silent_for({"idle_s": 600, "children": 0, "desktop": True}, 10))
        self.assertTrue(failover.silent_for({"idle_s": 600, "children": 0}, 10))


import asyncio
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import AsyncMock, Mock, patch

from agentj import accounts, agent, diskq, history, provenance, serve, switch_harness
from agentj.browser_login import RequestPhone
from agentj.peer_guard import SecretIndex
from _isolation_fixture import isolation_on
from test_l1 import Phone, _host, _state
from test_p313_receipts import sid


class _Main(agent.Agent):
    def __init__(self, host, cfg):
        self.kind = cfg["kind"]
        super().__init__(host, cfg)
        self.proc = None

    def passthrough(self, name):
        return False


class FailoverJourneys(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self.finish_temp)
        self.work = Path(self.tmp.name) / "work"
        self.work.mkdir()
        self.st = isolation_on(_state(self.tmp.name))      # 0311: failover serves a fenced main conversation
        self.st.set_agent_config("claude", str(self.work), record_root=False)
        history.set_enabled(self.st, True)
        self.phone = Phone(self.st)
        self.cfg = {"quota": True, "errors": 2, "timeout_minutes": 2, "claude_to": "codex"}
        self.st.write_private(self.st.root / failover.RULE, json.dumps(self.cfg).encode())
        self.mirror = patch.object(switch_harness, "receipt_path", lambda name=switch_harness.RECEIPT: self.work / name)
        self.mirror.start()
        self.addCleanup(self.mirror.stop)
        self.scan = patch.object(SecretIndex, "build", return_value=SecretIndex())
        self.scan.start()
        self.addCleanup(self.scan.stop)

    async def finish_temp(self):
        await diskq.aflush()
        self.tmp.cleanup()

    def host(self):
        host = _host(self.st, [])
        host.lang = "en"
        host.agent = _Main(host, dict(host.agent_cfg))
        return host

    def pair(self, host):
        session = serve.Session(cid=1, state="ready", device=self.phone.did, pub=self.phone.pub, p33=True,
                                sign_pub=self.st.sign_key(self.phone.did), provenance=provenance.phone())
        host.sessions[1] = session
        session.login_phone = RequestPhone.from_session(host, session)
        return session

    async def started_phone(self, host, words="Please finish the draft in this folder."):
        session = self.pair(host)
        with patch.object(host, "_setup_round_trip", AsyncMock()), patch.object(host, "_model_set_flush", AsyncMock()):
            send = await host._accept(session, words, sid())
        self.assertIs(host.agent.q.get_nowait(), send)
        host.agent.cur_send = send
        host.agent_turn_start(send.text, send)
        self.assertIs(host.failover.current["send"], send)
        return send

    async def failed_phone(self, host, accepted, quota=True):
        send = await self.started_phone(host)
        send.state = "delivered" if accepted else "pending"
        if quota:
            host.failover.quota(host.agent, {"at": time.time() + 300})
        host.cur_failed = True
        host.agent_turn_end()
        host.agent.cur_send = None
        host.agent.status = "idle"
        return send

    async def launch(self, old, **opts):
        worker_args = []
        def launch_job(st, argv, **kw):
            worker_args.append(argv)
        own_host_job = switch_harness.host_job
        with patch.object(switch_harness, "host_job", lambda st, req, **new: own_host_job(st, req, launch_job, **new)):
            await old.failover.tick(**opts)
        return worker_args

    async def install_switch(self, old, accepted):
        send = await self.failed_phone(old, accepted)
        commands = await self.launch(old)
        self.assertEqual(len(commands), 1)
        plan = failover.load(self.st)
        self.assertEqual(plan["task"]["next"], "verify" if accepted else "resume")
        self.assertTrue(plan["task"]["owner"].startswith("Please finish"))
        self.assertTrue(await diskq.aflush())
        self.st.set_agent_config("codex", str(self.work), record_root=False)
        switch_harness.write_receipt(self.st, {"job": plan["job"], "status": "ok", "from": "claude", "target": "codex"})
        return send, plan, self.host()

    async def test_reaches_normal_native_delivery_once_without_online_phone(self):
        old = self.host()
        original, plan, new = await self.install_switch(old, accepted=False)
        await new.failover.tick()
        restored = new.agent.q.get_nowait()
        self.assertEqual((restored.turn, restored.source, restored.sid), (original.turn, provenance.phone(), original.sid))
        self.assertIn("Skip the introduction", restored.text)
        self.assertTrue(failover.allowed_request(new))
        new.agent.cur_send = restored
        native = AsyncMock()
        await new.agent.deliver(native)
        with self.assertRaises(agent.Withdrawn):
            await new.agent.deliver(native)
        native.assert_awaited_once()
        self.assertEqual(failover.load(self.st)["phase"], "claimed")
        self.assertTrue(await diskq.aflush())

        relaunch = self.host()
        await relaunch.failover.tick()
        self.assertTrue(relaunch.agent.q.empty())
        self.assertEqual(relaunch.hist.get(original.turn)["end"], "failed")
        self.assertEqual(len([r for r in relaunch.hist.turns.values() if r["src"].get("failover_job") == plan["job"]]), 1)

    async def test_completed_or_uncertain_native_step_never_replayed(self):
        old = self.host()
        original, plan, new = await self.install_switch(old, accepted=True)
        await new.failover.tick()
        self.assertTrue(new.agent.q.empty())
        self.assertEqual(new.hist.get(original.turn)["end"], "failed")
        note, = [r for r in new.hist.turns.values() if r["src"].get("failover_job") == plan["job"]]
        self.assertIn("uncertain", note["reply"]["text"])
        self.assertEqual(note["src"]["quote"]["id"], original.turn)
        self.assertTrue(note["src"]["quote"]["text"].startswith("Please finish"))

    async def test_opening_plan_retains_planning_identity_and_only_one_native_delivery(self):
        host = self.host()
        send = await self.started_phone(host, "/goal fixture planning request")
        self.assertTrue(send.goal_plan_request)
        send.failover_rejected = True
        send.state = "delivered"
        host.failover.quota(host.agent, {"at": time.time() + 300})
        host.cur_failed = True
        host.agent_turn_end()
        host.agent.cur_send = None
        host.agent.status = "idle"
        self.assertEqual(len(await self.launch(host)), 1)
        plan = failover.load(self.st)
        self.assertTrue(plan["task"]["goal_plan_request"])
        self.st.set_agent_config("codex", str(self.work), record_root=False)
        switch_harness.write_receipt(self.st, {"job": plan["job"], "status": "ok", "from": "claude", "target": "codex"})
        new = self.host()
        await new.failover.tick()
        restored = new.agent.q.get_nowait()
        self.assertEqual((restored.turn, restored.source, restored.sid), (send.turn, provenance.phone(), send.sid))
        self.assertTrue(restored.goal_plan_request and restored.recovery_checkpoint)
        self.assertIn("This turn is for planning", restored.text)
        self.assertNotIn("/goal fixture", restored.text)
        new.agent.cur_send = restored
        native = AsyncMock()
        await new.agent.deliver(native)
        with self.assertRaises(agent.Withdrawn):
            await new.agent.deliver(native)
        native.assert_awaited_once()

    async def test_goal_retry_claim_survives_restart_before_native_delivery(self):
        old = self.host()
        _, plan, new = await self.install_switch(old, accepted=False)
        plan.update(task=None, step=["fixture", 1, 1, "digest", "opening", "pair"])
        failover.save(self.st, plan)
        queue = Mock(return_value=True)
        new.goals.steps.switch_resume = queue
        new.goals.steps.switch_prompts = Mock(return_value=("Safe fixture plan",))
        persist = failover.save

        def interrupt_after_claim(st, row):
            if row["phase"] == "done":
                raise OSError("Fixture crash after enqueue")
            persist(st, row)

        with patch.object(failover, "save", side_effect=interrupt_after_claim):
            await new.failover.tick()
        self.assertEqual(failover.load(self.st)["phase"], "claimed")
        queue.assert_called_once()
        relaunched = self.host()
        relaunched.goals.steps.switch_resume = Mock()
        await relaunched.failover.tick()
        relaunched.goals.steps.switch_resume.assert_not_called()
        self.assertEqual(failover.load(self.st)["phase"], "done")

    async def test_goal_failover_holds_plan_if_only_a_later_step_matches_local_secret(self):
        old = self.host()
        _, plan, new = await self.install_switch(old, accepted=False)
        plan.update(task=None, step=["fixture", 1, 1, "digest", "opening", "pair"])
        failover.save(self.st, plan)
        new.goals.steps.switch_prompts = Mock(return_value=("Safe second step", "An otherwise valid third step"))
        new.goals.steps.switch_resume = Mock()
        with patch.object(SecretIndex, "hits", side_effect=lambda text: ["match"] if "third" in text else []):
            await new.failover.tick()
        new.goals.steps.switch_resume.assert_not_called()
        self.assertEqual(failover.load(self.st)["phase"], "done")
        self.assertNotIn("otherwise valid", (self.st.root / failover.JOURNAL).read_text())

    async def test_card_already_asked_cannot_repeat_opening_on_the_backup(self):
        host = self.host()
        send = await self.started_phone(host, "拆开执行：fixture planning request")
        self.assertTrue(send.goal_plan_request)
        send.goal_plan_asked = True
        self.assertFalse(failover._task(host, send, True)["unsent"])
        ordinary = await self.started_phone(host, "Quote the words /goal fixture as plain text.")
        self.assertFalse(failover._task(host, ordinary, True)["goal_plan_request"])

    async def test_ordinary_stop_revokes_claim_and_blocks_dispatch(self):
        old = self.host()
        _, _, new = await self.install_switch(old, accepted=False)
        await new.failover.tick()
        restored = new.agent.q.get_nowait()
        new.agent.cur_send = restored
        new.failover.cancel()
        self.assertFalse(failover.allowed_request(new))
        with self.assertRaises(agent.Withdrawn):
            await new.agent.deliver(AsyncMock())

    async def test_cancelled_queue_closes_the_claim(self):
        old = self.host()
        original, _, new = await self.install_switch(old, accepted=False)
        await new.failover.tick()
        restored = new.agent.q.get_nowait()
        restored.state = "cancelled"
        await new.failover.tick()
        self.assertIsNone(new.failover.delivery)
        self.assertEqual(failover.load(self.st)["phase"], "done")
        self.assertEqual(new.hist.get(original.turn)["end"], "failed")

    async def test_failed_durable_claim_never_dispatches(self):
        old = self.host()
        original, _, new = await self.install_switch(old, accepted=False)
        with patch.object(failover, "save", side_effect=OSError("fixture disk failure")):
            await new.failover.tick()
        self.assertTrue(new.agent.q.empty())
        self.assertEqual(new.hist.get(original.turn)["end"], "failed")

    async def test_failed_stop_marker_still_stops_and_revokes_live_turn(self):
        old = self.host()
        _, _, new = await self.install_switch(old, accepted=False)
        await new.failover.tick()
        new.agent.cur_send = new.agent.q.get_nowait()
        with patch.object(self.st, "write_private", side_effect=OSError("fixture disk failure")), \
                patch.object(new.agent, "halt", AsyncMock(return_value=True)) as halt:
            await new.stop_turn(self.phone.did)
            halt.assert_awaited_once_with(clear_queue=False)
        self.assertFalse(failover.allowed_request(new))

    async def test_errors_require_consecutive_failed_owner_turns(self):
        old = self.host()
        await self.failed_phone(old, accepted=False, quota=False)
        self.assertEqual(await self.launch(old), [])
        await self.failed_phone(old, accepted=False, quota=False)
        self.assertEqual(len(await self.launch(old)), 1)
        self.assertEqual(failover.load(self.st)["reason"], "errors")

    async def test_timeout_uses_current_stalled_turn_and_unknown_effects_park(self):
        old = self.host()
        send = await self.started_phone(old)
        send.state = "delivered"
        old.agent.status = "working"
        old.agent.event_at = time.monotonic() - 122

        async def halt(clear_queue):
            self.assertFalse(clear_queue)
            old.agent.halting = True
            old.agent_turn_end()
            old.agent.status = "idle"

        facts = {"idle_s": 122, "children": 0}
        blocking = asyncio.get_running_loop().create_future()
        old.questions["test"] = type("Question", (), {"fut": blocking})()
        with patch.object(old.agent, "halt", AsyncMock(side_effect=halt)) as interrupt:
            self.assertEqual(await self.launch(old, facts=facts), [])
            interrupt.assert_not_awaited()
            old.questions.clear()
            self.assertEqual(len(await self.launch(old, facts=facts)), 1)
            interrupt.assert_awaited_once_with(clear_queue=False)
        self.assertEqual(failover.load(self.st)["reason"], "timeout")
        self.assertEqual(failover.load(self.st)["task"]["next"], "verify")

    async def test_timeout_does_not_halt_when_owner_replaces_rule(self):
        old = self.host()
        await self.started_phone(old)
        old.agent.status = "working"
        self.st.write_private(self.st.root / failover.RULE, json.dumps({"errors": 2, "claude_to": "codex"}).encode())
        with patch.object(old.agent, "halt", AsyncMock()) as halt:
            self.assertFalse(await old.failover.tick({"idle_s": 1000, "children": 0}))
            halt.assert_not_awaited()

    async def _approval(self, command, stop_before_answer=False):
        self.phone = Phone(self.st, with_passkey=True)
        old = self.host()
        original, _, new = await self.install_switch(old, accepted=False)
        remote = self.pair(new)
        self.phone.policy_host = new
        await new.failover.tick()
        send = new.agent.q.get_nowait()
        new.agent.cur_send = send
        new.agent_turn_start(send.text, send)
        self.assertEqual(send.turn, original.turn)
        self.assertIs(send.phone_binding, remote.login_phone)
        safe_file = self.work / "draft"
        safe_file.write_text("synthetic draft")
        read = await new.ask("Read", {"file_path": str(safe_file)}, _harness_permission=True)
        self.assertEqual(read["behavior"], "allow")
        request = asyncio.create_task(new.ask("Bash", {"command": command}, _harness_permission=True))
        try:
            for _ in range(100):
                if new.asks:
                    break
                await asyncio.sleep(.002)
            self.assertTrue(new.asks, request.result() if request.done() else None)
            card = next(iter(new.asks.values()))
            self.assertTrue(card.require_passkey)
            self.assertFalse(request.done())
            frame = self.phone.answer(new._ask_msg(card, remote), True)
            if stop_before_answer:
                new.failover.cancel()
            await new._answer(remote, self.phone.answer(new._ask_msg(card, remote), False) if not stop_before_answer else frame)
            self.assertEqual((await asyncio.wait_for(request, 2))["behavior"], "deny")
        finally:
            if not request.done():
                request.cancel()

    async def test_protected_publication_still_requires_phone_approval(self):
        await self._approval("git push --force origin main")

    async def test_payment_still_requires_phone_approval(self):
        await self._approval("stripe charges create --amount 1")

    async def test_irreversible_delete_still_requires_phone_approval(self):
        await self._approval("rm -rf /home")

    async def test_late_signed_uv_after_stop_cannot_allow(self):
        await self._approval("git push --force origin main", stop_before_answer=True)

    async def test_exact_tool_free_probe_and_worker_replay(self):
        old = self.host()
        await self.failed_phone(old, accepted=False)
        await self.launch(old)
        plan = failover.load(self.st)
        st = self.st
        calls = []
        def ctl(req):
            calls.append(req["cmd"])
            return {"ok": True, "agent": switch_harness.current_kind(st), "agent_status": "idle"}
        def gate(kind, model, probe):
            calls.append("probe:" + kind)
            return {"ok": True}
        restart = Mock()
        with patch.object(switch_harness, "gate", side_effect=gate):
            opts = {"ctl": ctl, "restart": restart, "probe": Mock(),
                    "ready": lambda _st, limit: "idle", "status": lambda: {"installed": True, "active": "active"}}
            run = lambda: switch_harness.worker(st, "codex", job=plan["job"], auto_job=True, **opts)
            self.assertEqual(await asyncio.to_thread(run), 0)
            original = switch_harness.read_receipt(st)
            self.assertEqual(await asyncio.to_thread(run), 1)
            self.assertEqual(switch_harness.read_receipt(st), original)
        self.assertEqual(calls, ["probe:codex", "status"])
        restart.assert_called_once()

    async def test_backup_account_selected_before_another_harness(self):
        self.cfg["claude_backup"] = "12345678"
        self.st.write_private(self.st.root / failover.RULE, json.dumps(self.cfg).encode())
        old = self.host()
        with patch.object(failover, "auth_stamp", return_value=["87654321", None]), \
                patch.object(failover, "active_account", return_value="87654321"):
            await self.failed_phone(old, accepted=False)
            await self.launch(old)
        plan = failover.load(self.st)
        self.assertEqual((plan["target"], plan["account"], plan["other"]), ("claude", "12345678", "codex"))

    async def test_known_local_secret_blocks_cross_provider_prompt_and_is_not_in_handoff(self):
        from secrets import token_hex
        synthetic = token_hex(9)
        self.scan.stop()
        with patch.object(SecretIndex, "build", return_value=SecretIndex([synthetic], fragment_size=8)):
            small = failover._safe_task({"unsent": True}, f"Draft text {synthetic}", "progress", str(self.work))
        self.assertFalse(small["unsent"])
        self.assertNotIn(synthetic, str(small))
