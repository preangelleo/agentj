"""Recovery and signed-plan regressions complementary to the native st_RTAJ journey."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentj import approval_review, approvals, goal, goal_steps, wire


class LocalState:
    def __init__(self, root):
        self.root = root
        self.approvals_path = root / "approvals.log"
        self.key = Ed25519PrivateKey.generate().public_key().public_bytes_raw()

    def sign_key(self, device):
        return self.key if device == "remote" else None

    def devices(self):
        return {"remote": {"pair_revision": self.pair_revision}}

    pair_revision = "initial"

    def write_private(self, path, content):
        path.write_bytes(content)

    def log(self, *args, **fields):
        pass


class StepRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.work = base / "work"
        (self.work / "reports").mkdir(parents=True)
        self.st = LocalState(base)
        self.queue = []
        self.agent = SimpleNamespace(cfg={"dir": str(self.work)}, submit=self.queue.append, cur_send=None, halting=False)
        self.host = SimpleNamespace(st=self.st, agent=self.agent, lang="en", stopped=lambda: False,
                                    stopping=asyncio.Event(), cur_failed=False, hist_add=lambda *a: {"id": 1},
                                    agent_notice=lambda *a: None)
        self.goals = goal.Goals(self.host)
        self.goals.end = self.finish
        self.runner = self.goals.steps
        plan = goal.validate({"goal": "Check actual outputs", "steps": [
            {"title": f"Operation {n}", "acceptance": f"Check {n}", "output": f"reports/check-{n}.txt",
             "contains": f"Verified {n}", "idempotent": n != 3} for n in (1, 2, 3)
        ]})
        self.d = dict(plan, v=1, id="1234567890abcdef", digest=goal.digest(plan), state="active")
        goal_steps.open_state(self.d, goal_steps.root_identity(self.work))
        self.sign_plan()
        self.save()

    def sign_plan(self):
        private = Ed25519PrivateKey.generate()
        self.st.key = private.public_key().public_bytes_raw()
        rid, tool, channel = "abcd" * 8, goal.TOOL, "fixture"
        summary = goal.card_text(self.d, "en")
        inp = {"goal": self.d["id"], "digest": self.d["digest"], "summary": summary}
        input_hash = approvals.input_digest(inp)
        envelope = {"input_sha256": input_hash, "details": summary}
        shown = approval_review.digest(envelope)
        message = approvals.signed_message(channel, "remote", rid, "allow", shown)
        message = message.replace((approvals.CONTEXT + "\n").encode(), (approval_review.CONTEXT + "\n").encode(), 1)
        row = {"id": rid, "tool": tool, "channel": channel, "device": "remote", "reason": "device", "decision": "allow",
               "approval_v": 2, "input_sha256": input_hash, "shown_sha256": shown, "sk": wire.b64u(self.st.key),
               "sig": wire.b64u(private.sign(message))}
        self.st.approvals_path.write_text(json.dumps(row) + "\n")
        self.d["grant"] = {"rid": rid, "device": "remote", "sk_sha": goal.sk_sha(self.st.key)}
        self.d["opening"] = {"lang": "en", "envelope": envelope}

    def save(self):
        goal.save(self.st, self.d)

    def state(self):
        return goal.load(self.st)

    def finish(self, how, summary, by):
        goal.save(self.st, dict(self.state(), state="ended", ended=how))

    def start(self, index):
        send = self.queue.pop(0)
        self.agent.cur_send = send
        self.assertEqual(send.goal_step[1], index)
        self.assertTrue(send.delivery_allowed())
        self.assertFalse(send.delivery_allowed())
        send.state = "delivered"
        return send

    async def leave(self, index, *, passes=True, denied=False):
        send = self.start(index)
        if denied:
            self.runner.mark_approval(self.agent, send)
            self.runner.mark_approval(self.agent, send, denied=True)
        self.write(index + 1, f"Verified {index+1}" if passes else "Check failed")
        await send.completed()
        self.agent.cur_send = None

    def write(self, index, content):
        (self.work / f"reports/check-{index}.txt").write_text(content)

    def restart(self):
        self.runner = self.goals.steps = goal_steps.Runner(self.goals)
        self.runner.recover(self.agent)

    async def test_changed_predecessor_recovers_all_dependants(self):
        self.runner.recover(self.agent)
        await self.leave(0)
        await self.leave(1, passes=False)
        self.assertEqual(self.queue, [])
        self.write(1, "Verified 1, but this isn't the approved fingerprint")
        self.restart()
        await self.leave(0)
        await self.leave(1)
        self.assertEqual(self.queue[0].goal_step[1], 2)

    async def test_denied_write_cannot_pass_using_matching_file(self):
        self.runner.recover(self.agent)
        await self.leave(0)
        await self.leave(1)
        await self.leave(2, denied=True)
        self.assertEqual(self.state()["state"], "active")
        self.assertEqual(self.state()["checkpoint"]["steps"][2]["state"], "uncertain")
        self.restart()
        self.assertEqual(self.queue, [])

    async def test_unknown_write_does_not_replay_even_with_a_matching_file(self):
        self.runner.recover(self.agent)
        await self.leave(0)
        await self.leave(1)
        send = self.start(2)
        self.runner.mark_approval(self.agent, send)
        self.write(3, "Verified 3")
        self.agent.cur_send = None
        self.restart()
        self.assertEqual(self.queue, [])
        self.assertEqual(self.state()["checkpoint"]["steps"][2]["state"], "uncertain")

        async def confirm(*args):
            return {"behavior": "allow", "grant_info": {"device": "remote", "sign_pub": self.st.key}}

        self.goals.plan_card = confirm
        self.assertTrue(await self.runner.retry(self.agent, verify=True))
        self.assertEqual(self.state()["ended"], "achieved")
        self.assertEqual(self.queue, [])

    def test_restart_checks_signed_opening_and_rejects_unsigned_mutation(self):
        self.d["steps"][0]["contains"] = "Another acceptance standard"
        self.d["digest"] = goal.digest(self.d)
        self.save()
        self.restart()
        self.assertEqual(self.queue, [])
        self.d.pop("grant")
        self.assertFalse(goal.is_live(self.st, self.d))

    def test_dropped_send_does_not_wedge_retry(self):
        self.runner.recover(self.agent)
        send = self.queue.pop()
        self.runner.dropped(send)
        self.assertFalse(send.delivery_allowed())
        self.runner.recover(self.agent)
        self.start(0)

    async def test_duplicate_compact_callbacks_do_not_repeat_a_new_failure(self):
        self.runner.recover(self.agent)
        await self.leave(0)
        await self.leave(1, passes=False)
        self.runner.recover(self.agent)
        self.runner.recover(self.agent)
        await self.leave(1, passes=False)
        self.assertEqual(self.queue, [])

    async def handoff(self, i=1):
        self.runner.recover(self.agent)
        for j in range(i):
            await self.leave(j)
        source = self.start(i)
        self.host.failover = SimpleNamespace(can_handoff_step=lambda send: send is source)
        self.host.cur_failed = True
        await source.completed()
        self.host.cur_failed = False
        self.agent.cur_send = None
        return source

    async def test_quota_handoff_claims_the_exact_failed_attempt_once(self):
        source = await self.handoff()
        self.assertEqual(self.state()["checkpoint"]["steps"][1]["state"], "failed")
        self.restart()
        self.assertEqual(self.queue, [])
        self.assertTrue(self.runner.switch_resume(self.agent, source.goal_failover, lambda: True))
        self.assertFalse(self.runner.switch_resume(self.agent, source.goal_failover, lambda: True))
        retry = self.start(1)
        self.assertTrue(retry.recovery_checkpoint)
        self.restart()  # the retry could have reached its replacement harness
        self.assertEqual(self.queue, [])
        self.assertFalse(self.runner.switch_resume(self.agent, source.goal_failover, lambda: True))

    async def test_later_backup_step_rechecks_changed_secret_index_at_delivery(self):
        from agentj.agent import Agent, Withdrawn
        from agentj.peer_guard import SecretIndex

        source = await self.handoff()
        self.assertTrue(self.runner.switch_resume(self.agent, source.goal_failover, lambda: True))
        with patch.object(SecretIndex, "build", return_value=SecretIndex()):
            self.assertTrue(await self.queue[0].delivery_prepare())
            await self.leave(1)
            later = self.queue[0]
            self.assertEqual(later.goal_step[1], 2)
            native = AsyncMock()
            self.agent.cur_send = later
            with patch.object(SecretIndex, "hits", return_value=["match"]), self.assertRaises(Withdrawn):
                await Agent.deliver(self.agent, native)
            native.assert_not_called()
        self.assertEqual(self.state()["checkpoint"]["steps"][2]["attempts"], 0)

    async def test_quota_handoff_checks_original_pair_prefix_and_live_guard(self):
        source = await self.handoff()
        self.st.pair_revision = "re-enrolled"
        self.assertFalse(self.runner.switch_resume(self.agent, source.goal_failover, lambda: True))
        self.st.pair_revision = "initial"
        self.assertFalse(self.runner.switch_resume(self.agent, source.goal_failover, lambda: False))
        self.write(1, "Verified 1 but replaced")
        self.assertFalse(self.runner.switch_resume(self.agent, source.goal_failover, lambda: True))
        self.restart()
        self.assertEqual(self.queue, [])

    async def test_non_idempotent_step_cannot_gain_an_automatic_handoff(self):
        source = await self.handoff(i=2)
        self.assertFalse(hasattr(source, "goal_failover"))
        self.assertEqual(self.state()["checkpoint"]["steps"][2]["state"], "uncertain")

    async def test_step_with_prior_action_card_cannot_gain_an_automatic_handoff(self):
        self.runner.recover(self.agent)
        await self.leave(0)
        source = self.start(1)
        self.runner.mark_approval(self.agent, source)
        self.host.failover = SimpleNamespace(can_handoff_step=lambda send: True)
        self.host.cur_failed = True
        await source.completed()
        self.assertFalse(hasattr(source, "goal_failover"))
        self.assertEqual(self.state()["checkpoint"]["steps"][1]["state"], "uncertain")

    def test_concurrent_card_from_another_source_has_no_step_binding(self):
        from agentj import application_ingress
        with patch.object(application_ingress, "actor") as actor:
            self.assertIsNone(goal_steps.request_step(self.host))
            actor.assert_not_called()
        self.runner.recover(self.agent)
        send = self.start(0)
        self.assertIs(goal_steps.request_step(self.host), send)
        with patch.object(application_ingress, "actor", return_value="terminal"):
            self.assertIsNone(goal_steps.request_step(self.host))
        self.assertIsNone(goal_steps.request_step(self.host, settings=object()))
        self.assertIsNone(goal_steps.request_step(self.host, background="order"))
        self.assertIsNone(goal_steps.request_step(self.host, child=object()))
        self.agent.untrusted = lambda: True
        self.assertFalse(self.runner.authorizes(self.agent, send))

    def test_evidence_rejects_unpinned_links(self):
        self.write(1, "Verified 1")
        path = self.work / "reports/check-1.txt"
        copy = self.work / "copied"
        copy.hardlink_to(path)
        self.assertIsNone(goal_steps.evidence(str(self.work), self.d["steps"][0], 0))
        path.unlink()
        path.symlink_to(copy)
        self.assertIsNone(goal_steps.evidence(str(self.work), self.d["steps"][0], 0))
