"""The host can explain who signed what for one card without exposing its content."""
import _hermetic
import asyncio
import contextlib
import io
import json
import unittest
from unittest import mock

from agentj import approval_review as review, approvals, approval_trace, cli, diskq, elevate, wire
from _p541_device import Phone
from test_l1 import _ready
import test_p541_approval_review as review_tests
import test_p541_special as special_tests


class ApprovalTrace(unittest.IsolatedAsyncioTestCase):
    setUp = review_tests.Review.setUp
    asyncSetUp = review_tests.Review.asyncSetUp
    open = review_tests.Review.open
    stop = review_tests.Review.stop
    intent = review_tests.Review.intent

    async def trace(self, ask):
        await diskq.aflush()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), mock.patch.object(cli, "State", return_value=self.st):
            cli.main(["approvals", "--card", ask.rid, "--json"])
        result = json.loads(stdout.getvalue())
        self.assertEqual(result["id"], ask.rid)
        self.assertNotIn("synthetic/old", stdout.getvalue())
        self.assertNotIn("清理上个月文件", stdout.getvalue())
        for row in result["events"]:
            self.assertLessEqual(set(row), {"at", "action", "device", "version", "receipt", "revision", "final"})
            self.assertLessEqual(len(row.get("device", "")), 8)
        return result["events"]

    async def test_question_replay_reopen_and_two_devices_have_distinct_outcomes(self):
        task, ask = await self.open()
        other = Phone(self.st, with_passkey=True)
        second = _ready(self.h, other, 12)
        question = self.intent(ask, "question")
        await review.on_phone(self.h, second, question)
        await review.on_phone(self.h, self.s, question)
        self.assertTrue((await task)["review_pending"])
        await review.on_phone(self.h, self.s, question)
        stale = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        stale_revision = ask.review_revision
        await review.on_phone(self.h, self.s, self.intent(ask, "reopen"))
        await self.h._answer(self.s, stale)
        self.assertFalse(ask.fut.done())
        allow = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        deny = other.answer(self.h._ask_msg(ask, second), False)
        await self.h._answer(second, deny)
        await asyncio.sleep(0)
        await self.h._answer(self.s, allow)
        events = await self.trace(ask)
        self.assertEqual([(r["action"], r["device"], r["receipt"]) for r in events if "receipt" in r], [
            ("question", self.ph.did[:8], "accepted"),
            ("question", self.ph.did[:8], "replayed"),
            ("reopen", self.ph.did[:8], "accepted"),
            ("allow", self.ph.did[:8], "refused"),
            ("deny", other.did[:8], "accepted"),
            ("allow", self.ph.did[:8], "closed"),
        ])
        self.assertEqual([r["final"] for r in events if "final" in r], ["questioned", "deny"])
        received = [r for r in events if "receipt" in r]
        self.assertTrue(all(r["version"] == 2 for r in received))
        self.assertEqual([r.get("revision") for r in received],
                         [question["revision"], question["revision"], stale_revision, None,
                          ask.review_revision, ask.review_revision])
        self.assertEqual(approvals.check_record(self.st, approvals.read_log(self.st)[-1]), "ok")

    async def test_timeout_then_late_signed_answer_and_renewal_have_no_false_deny(self):
        self.h.ask_ttl = .15
        task, ask = await self.open()
        answer = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        self.assertEqual((await task)["behavior"], "deny")
        await self.h._answer(self.s, {**answer, "sig": "bad"})
        await self.h._answer(self.s, answer)
        await review.on_phone(self.h, self.s, self.intent(ask, "renew"))
        events = await self.trace(ask)
        self.assertEqual([r["final"] for r in events if "final" in r], ["timeout"])
        self.assertEqual([(r["action"], r["receipt"]) for r in events if "receipt" in r],
                         [("allow", "expired"), ("renew", "accepted")])


    async def test_signed_legacy_answer_authorization_survives_diagnostic_write_failure(self):
        task, ask = await self.open()
        signature = self.ph.sk.sign(approvals.signed_message(self.h.channel, self.ph.did, ask.rid,
                                                            "deny", ask.legacy_digest))
        answer = {"t": "answer", "id": ask.rid, "ok": False, "sig": wire.b64u(signature)}
        actual_log = self.st.log

        def log(event, **fields):
            if event == "approval_trace":
                raise OSError("diagnostic unavailable")
            return actual_log(event, **fields)

        with mock.patch.object(self.st, "log", side_effect=log):
            await self.h._answer(self.s, answer)
            self.assertEqual((await task)["reason"], "device")
        # The original signed record can recover the accepted legacy action.
        rows = await self.trace(ask)
        self.assertEqual([(r["action"], r["version"]) for r in rows if "receipt" in r], [("deny", 1)])

    async def test_batch_observation_uses_exact_signed_scope_on_closed_card(self):
        task, ask = await self.open()
        ask.scope_text = "synthetic signed scope"
        original = self.h._ask_msg(ask, self.s)
        await self.h._answer(self.s, self.ph.answer(original, False))
        await task
        for scope in ("other scope", ask.scope_text):
            signature = self.ph.sk.sign(review.decision_message(self.h.channel, self.ph.did, ask.rid, "allow_batch",
                                                                 ask.envelope_digest, scope))
            await self.h._answer(self.s, {"t": "answer", "id": ask.rid, "ok": True, "batch": True,
                "sig": wire.b64u(signature), "approval_v": 2, "envelope_sha256": ask.envelope_digest})
        self.assertEqual([(r["action"], r["receipt"]) for r in await self.trace(ask) if "receipt" in r],
                         [("deny", "accepted"), ("allow_batch", "closed")])

    def test_lookup_matches_exact_id_and_ignores_unsafe_log_files(self):
        canary = self.st.root / "private-canary.txt"
        self.st.log("approval_trace", id="target", action="deny", device=self.ph.did, version=2, result="accepted")
        self.st.log_path.rename(canary)
        self.st.log_path.symlink_to(canary)
        self.assertEqual(approval_trace.lookup(self.st, "target"), [])
        self.st.log_path.unlink()
        self.st.log("approval_trace", id="prefix-target", action="deny", device=self.ph.did,
                    version=2, result="accepted")
        self.assertEqual(approval_trace.lookup(self.st, "target"), [])


    async def test_sealed_admin_signature_version_and_final_result(self):
        calls = []

        async def execute(card, session, obj, signed, nonce, ephemeral_key):
            calls.append(card["id"])
            card["busy"] = False
            self.h.elevate._finish(card, {"result": "done", "code": 0, "stdout": "private result"})

        self.h.elevate._execute = execute
        spec = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "核对管理员操作"})
        task = asyncio.create_task(self.h.elevate.request(spec))
        self.addAsyncCleanup(self.h.elevate.stop)
        for _ in range(100):
            if self.h.elevate.cards or task.done():
                break
            await asyncio.sleep(.005)
        card = next(iter(self.h.elevate.cards.values()))
        frame = self.h.elevate.card_msg(card, self.s)
        question = special_tests.intent(self.ph, frame, "question")
        await review.on_phone(self.h, self.s, question)
        self.assertEqual((await task)["result"], "questioned")
        frame = self.h.elevate.card_msg(card, self.s)
        await review.on_phone(self.h, self.s, special_tests.intent(self.ph, frame, "reopen"))
        frame = self.h.elevate.card_msg(card, self.s)
        answer = special_tests.answer(self.ph, frame, True, "synthetic-password")
        await self.h.elevate.on_phone(self.s, answer)
        await self.h.elevate.on_phone(self.s, answer)
        await asyncio.gather(*self.h.elevate.bg)
        repeated = await self.h.elevate.request(spec)
        self.assertEqual(repeated["result"], "done")
        self.assertEqual(calls, [card["id"]])
        await diskq.aflush()
        rows = approval_trace.lookup(self.st, card["id"])
        self.assertEqual([(row["action"], row["version"], row.get("revision")) for row in rows if "receipt" in row],
                         [("question", 2, question["revision"]), ("reopen", 2, question["revision"] + 1),
                          ("allow", 1, None)])
        self.assertEqual([row["final"] for row in rows if "final" in row], ["done"])


    async def test_signed_observation_does_not_wait_for_diagnostic_disk(self):
        with mock.patch.object(diskq._lcv, "wait_for", wraps=diskq._lcv.wait_for) as wait:
            approval_trace.receipt(self.st, "synthetic-card", self.ph.did, "deny", 2, "accepted")
            wait.assert_not_called()
        await diskq.aflush()
        self.assertEqual(approval_trace.lookup(self.st, "synthetic-card")[0]["receipt"], "accepted")

    async def test_legacy_acceptances_survive_later_nonaccepted_receipts(self):
        task, ask = await self.open()
        question = self.intent(ask, "question")
        with mock.patch.object(approval_trace, "receipt"):
            # Keep the historical host review line and signed approvals.log row, with no new accept receipts.
            await review.on_phone(self.h, self.s, question)
            self.assertTrue((await task)["review_pending"])
        await review.on_phone(self.h, self.s, question)
        await review.on_phone(self.h, self.s, self.intent(ask, "reopen"))
        answer = self.ph.answer(self.h._ask_msg(ask, self.s), True)
        with mock.patch.object(approval_trace, "receipt"):
            await self.h._answer(self.s, answer)
            self.assertEqual((await ask.fut)[0], "allow")
            await asyncio.sleep(0)
        await self.h._answer(self.s, answer)
        await review.on_phone(self.h, self.s, self.intent(ask, "question"))
        self.assertEqual(approvals.check_record(self.st, approvals.read_log(self.st)[-1]), "ok")
        rows = await self.trace(ask)
        self.assertCountEqual([(r["action"], r["receipt"]) for r in rows if "receipt" in r],
                              [("question", "accepted"), ("question", "replayed"), ("reopen", "accepted"),
                               ("allow", "accepted"), ("allow", "closed"), ("question", "expired")])
        self.assertEqual([r["final"] for r in rows if "final" in r], ["questioned", "allow"])
