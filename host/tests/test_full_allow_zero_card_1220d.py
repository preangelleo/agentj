"""vr-full-allow-zero-card-1220d (P44 L0): the four 1220c inspection FAILs, in the inspector's own shapes.

1/2. Full access × verified host turn (heartbeat) / owner-created scheduled task × credential read (`git config --list`)
     = 0 cards, 0 UV, one audited level_harness allow. External / unknown / unowned sources and the Default level
     keep the git_config_read_source refusal.
3/4. Default level × credential read / trust-root write: PreToolUse and PermissionRequest for the same tool_use_id
     share one UV card; a different tool_use_id is a new request and gets its own card.
Real Host fixture (test_vr_full_allow_boundary); no tool is executed.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import os
import tempfile
import unittest
from unittest import mock

import test_full_allow_zero_card_1220c as zc
import test_vr_full_allow_boundary as boundary
from agentj import approval_level, approval_offlist, approvals, host_turns, provenance, trust_taint
from agentj.heartbeat import HeartbeatSend
from test_p513b_summary import outbound_card
from test_vr_safety_native import event

GIT_CONFIG = zc.GIT_CONFIG


class ZeroCard1220d(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = boundary.Boundaries.asyncSetUp
    cards = boundary.Boundaries.cards
    fingerprint_steps = zc.ZeroCard.fingerprint_steps

    def from_source(self, kind):
        if kind == "host_heartbeat":
            self.agent.cur_send = HeartbeatSend(1, "fixture heartbeat", "key", "digest")
            self.assertEqual(host_turns.kind(self.host), "heartbeat")
            return contextlib.nullcontext()
        return provenance.task_run(owner=True)

    async def ask_counted(self, verify, tool, inp):
        before, cards, uv, receipt = len(approvals.read_log(self.st)), len(self.cards()), verify.call_count, {}
        answer = await asyncio.wait_for(self.host.ask(tool, inp, _harness_permission=True, _receipt=receipt), 7)
        rows = [(r["decision"], r["reason"]) for r in approvals.read_log(self.st)[before:] if r["id"] == receipt.get("id")]
        return answer, (len(self.cards()) - cards, verify.call_count - uv), rows

    # 1, 2 -----------------------------------------------------------------------------------------------------
    async def test_full_access_system_and_owner_scheduled_fingerprint_steps_zero_card_audited(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            for kind in ("scheduled_task", "host_heartbeat"):
                with self.from_source(kind):
                    self.assertEqual(approval_offlist.source(self.host)["type"], kind)
                    for action, tool, inp in self.fingerprint_steps():
                        with self.subTest(origin=kind, action=action):
                            answer, counts, rows = await self.ask_counted(verify, tool, inp)
                            self.assertEqual((answer["behavior"], counts, [d for d, _ in rows]), ("allow", (0, 0), ["allow"]))
                            if action == "credentials":
                                self.assertEqual(rows, [("allow", "level_harness")])
        self.assertEqual(self.cards(), [])

    async def test_full_access_credential_read_external_and_unowned_still_refused(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        sources = (provenance.HostFriend(kind="friend"), provenance.email_guest("guest@example.test"),
                   provenance.SameHost(kind="same_host"), provenance.external_mcp("a" * 22), None)
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            for src in sources:
                with self.subTest(kind=(src or {}).get("kind")), provenance.request_source(src):
                    answer, counts, rows = await self.ask_counted(verify, "Bash", {"command": GIT_CONFIG})
                    self.assertEqual((answer["behavior"], counts), ("deny", (0, 0)))
                    self.assertNotEqual(answer.get("reason"), "level_harness")
            with self.subTest(kind="unowned scheduled task"), provenance.task_run(owner=False):
                answer, counts, _ = await self.ask_counted(verify, "Bash", {"command": GIT_CONFIG})
                self.assertEqual((answer["behavior"], counts), ("deny", (0, 0)))
            for kind in ("web", "mail", "friend"):
                with self.subTest(taint=kind), self.from_source("host_heartbeat"):
                    trust_taint.clear(self.agent)
                    trust_taint.mark(self.agent, kind)
                    answer, counts, rows = await self.ask_counted(verify, "Bash", {"command": GIT_CONFIG})
                    self.assertEqual((answer["behavior"], counts), ("allow", (0, 0)))
                    self.assertEqual(rows, [("allow", "level_harness")])
                    answer, counts, _ = await self.ask_counted(verify, "Bash", {"command": "cat ~/coding/.env"})
                    self.assertEqual((answer["behavior"], counts), ("deny", (0, 0)))
            trust_taint.clear(self.agent)
        self.assertEqual(self.cards(), [])

    async def test_default_level_system_credential_read_keeps_source_refusal(self):
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            for kind in ("scheduled_task", "host_heartbeat"):
                with self.subTest(origin=kind), self.from_source(kind):
                    answer, counts, rows = await self.ask_counted(verify, "Bash", {"command": GIT_CONFIG})
                    self.assertEqual((answer["behavior"], answer.get("reason"), counts),
                                     ("deny", "git_config_read_source", (0, 0)))
        self.assertEqual(self.cards(), [])

    # 3, 4 -----------------------------------------------------------------------------------------------------
    async def native_pair(self, action, *, follow_call=None):
        tool, inp = next((t, i) for a, t, i in self.fingerprint_steps() if a == action)
        e = dict(event("fixture"), tool_name=tool, tool_input=inp, tool_use_id="call-1220d-" + action)
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            pre = asyncio.create_task(self.agent.hook_event(e))
            self.addCleanup(pre.cancel)
            card = await outbound_card(self, self.host, self.sent, pre)
            self.assertTrue(card["passkey_required"])
            await self.host._app(self.session, self.phone.answer(card, True))
            self.assertEqual(await asyncio.wait_for(pre, 3), {})
            follow_event = dict(e, hook_event_name="PermissionRequest")
            if follow_call is not None:
                follow_event["tool_use_id"] = follow_call
            follow = asyncio.create_task(self.agent.hook_event(follow_event))
            self.addCleanup(follow.cancel)
            for _ in range(150):
                if follow.done() or len(self.cards()) > 1:
                    break
                await asyncio.sleep(.01)
            return follow, card, verify.call_count

    async def assert_one_uv(self, action):
        self.assertEqual(approval_level.level(self.host.preferences, self.st), "standard")
        follow, card, uv = await self.native_pair(action)
        self.assertTrue(follow.done(), "PermissionRequest for the verified call must not wait on a second card")
        behavior = (await follow)["hookSpecificOutput"]["decision"]["behavior"]
        self.assertEqual((behavior, len(self.cards()), uv), ("allow", 1, 1))
        self.assertEqual([r["decision"] for r in approvals.read_log(self.st) if r["id"] == card["id"]], ["allow"])

    async def test_default_credential_read_native_pair_one_uv(self):
        await self.assert_one_uv("credentials")

    async def test_default_trust_root_write_native_pair_one_uv(self):
        await self.assert_one_uv("trust_root")

    async def test_default_project_trust_root_from_outside_cwd_keeps_uv_card(self):
        # Security review F1: the native binding must not move the protected-inventory cwd off the project directory.
        outside = tempfile.mkdtemp(dir=os.environ["HOME"])
        target = os.path.join(self.agent.cfg["dir"], ".claude", "settings.json")
        e = dict(event("fixture"), tool_name="Write", tool_input={"file_path": target, "content": "{}"},
                 tool_use_id="call-1220d-outside", cwd=outside)
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            pre = asyncio.create_task(self.agent.hook_event(e))
            self.addCleanup(pre.cancel)
            card = await outbound_card(self, self.host, self.sent, pre)
            self.assertTrue(card["passkey_required"])
            await self.host._app(self.session, self.phone.answer(card, True))
            self.assertEqual(await asyncio.wait_for(pre, 3), {})
            self.assertEqual(verify.call_count, 1)
        self.assertNotIn("off_list", [r["reason"] for r in approvals.read_log(self.st)])

    async def test_default_other_call_id_is_not_shared(self):
        for action in ("credentials", "trust_root"):
            with self.subTest(action=action):
                self.sent.clear()
                follow, card, _ = await self.native_pair(action, follow_call="call-1220d-other-" + action)
                self.assertFalse(follow.done())
                second = self.cards()[-1]
                self.assertNotEqual(second["id"], card["id"])
                self.assertTrue(second["passkey_required"])
                follow.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await follow


if __name__ == "__main__":
    unittest.main()
