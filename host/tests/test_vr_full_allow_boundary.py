"""vr-full-allow-zero-card-1220. Paired controls and real authorization decisions, no tool execution."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
from pathlib import Path
import unittest
from unittest import mock

import test_audit1122_relay_lanes as relay
import test_0313_systurn_autonomy as system
import test_p541_material as material
from _p541_device import Phone, finish_phone_touch
from agentj import approval_level, approvals, capability, diskq, goal, preferences, provenance, trust_taint, wire
from test_l1 import _ready, explicit_standard
from test_p336_approval_level import sign
from test_vr_safety_native import CHARGE, event


def setting(phone, level):
    return sign(phone, {"key": approval_level.KEY, "value": level})


async def enable(case, phone, session):
    h = case.host
    obj = setting(phone, "harness")
    await h.on_approval_set(session, obj)
    reply = [m for _, m in case.sent if m["t"] == "ctl_res"][-1]
    case.assertEqual(reply["why"], "passkey_required")
    case.assertFalse(approval_level.follow_harness(h.preferences, h.st))
    proof = phone.auth.assert_(wire.unb64u(reply["fa_ch"]), b"0", nonce=b"0")
    await h.on_approval_set(session, dict(obj, fa=proof))
    case.assertTrue([m for _, m in case.sent if m["t"] == "ctl_res"][-1]["ok"])
    case.assertTrue(approval_level.follow_harness(h.preferences, h.st))


class Boundaries(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(mock.patch.dict(os.environ))
        await material.Material.asyncSetUp(self)
        self.addAsyncCleanup(diskq.aflush)
        self.addAsyncCleanup(finish_phone_touch, self.host)
        explicit_standard(self.st, False)
        self.host.agent_cfg = self.agent.cfg
        self.session.p33 = True
        # Per-test preferences. The paired control, signing record, passkey,
        # audit, runtime settings and tool decisions remain the real Host's.
        async def save(key, value):
            preferences.put(self.host.preferences, key, value)
            return {"ok": True}
        self.host.set_pref = save

    def cards(self):
        return [m for _, m in self.sent if m["t"] == "ask"]

    async def test_enable_requires_one_assertion_on_the_signing_remote(self):
        other = Phone(self.st)
        remote = _ready(self.host, other, 22)
        await self.host.on_approval_set(remote, setting(other, "harness"))
        self.assertEqual(self.sent[-1][1]["why"], "no_passkey")
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            await enable(self, self.phone, self.session)
            verify.assert_called_once()
        self.assertTrue(self.agent.cfg["follow_harness"])
        self.assertEqual(sum(r["tool"] == "approval_set" for r in approvals.read_log(self.st)), 1)

    async def test_second_remote_closes_a_busy_host_ahead_of_ordinary_frames(self):
        await enable(self, self.phone, self.session)
        other = Phone(self.st)
        transport = relay._Phone(self.host, 22, other.did)
        transport.s.pub = other.pub
        blocked, release, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
        app = self.host._app
        async def slow(session, frame):
            if frame["t"] == "pref_get":
                blocked.set()
                return await release.wait()
            await app(session, frame)
            done.set()
        self.host._app = slow
        try:
            await self.host._queue_relay_frame(transport.frame({"t": "pref_get"}))
            await asyncio.wait_for(blocked.wait(), 1)
            await self.host._queue_relay_frame(transport.frame(setting(other, "standard")))
            await asyncio.wait_for(done.wait(), 2)
            self.assertIsNone(approval_level.level_grant(self.st))
            self.assertFalse(self.agent.cfg["follow_harness"])
            self.assertTrue([m for cid, m in self.sent if cid == 22 and m["t"] == "ctl_res"][-1]["ok"])
            self.assertFalse(self.cards())
        finally:
            release.set()
            await self.host._settle_relay_frames()

    async def test_bad_signature_cannot_close_or_poison_full_access(self):
        await enable(self, self.phone, self.session)
        old = approval_level.active_grant(self.host)
        forged = setting(self.phone, "standard")
        forged["value"] = "safe"
        await self.host.on_approval_set(self.session, forged)
        self.assertFalse(self.sent[-1][1]["ok"])
        self.assertTrue(old)
        self.assertEqual(approval_level.active_grant(self.host), old)
        self.assertTrue(self.agent.cfg["follow_harness"])

    async def test_external_request_cannot_inherit_scheduled_scope(self):
        await enable(self, self.phone, self.session)
        caps = capability.Capabilities(self.host)
        with provenance.task_run(owner=True), mock.patch.object(self.host.scheduler, "request") as queue:
            for src in (provenance.email_guest("guest@example.test"), provenance.automation("report"),
                        provenance.SameHost(kind="same_host")):
                with self.subTest(kind=src["kind"]), provenance.request_source(src):
                    # 0.33.0 zero-intercept tunnel: the harness call passes; Agent J's own dispatch keeps its source check
                    result = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True)
                    self.assertEqual(result["behavior"], "allow")
                    with self.assertRaisesRegex(capability.CapError, "untrusted_source"):
                        await caps.dispatch("demo")
            queue.assert_not_called()
        self.assertFalse(self.cards())

    async def test_failed_refresh_does_not_restore_the_old_grant(self):
        await enable(self, self.phone, self.session)
        with mock.patch.object(self.host, "_reload_runtime", side_effect=RuntimeError("fixture")):
            await self.host.on_approval_set(self.session, setting(self.phone, "standard"))
        self.assertIsNone(approval_level.active_grant(self.host))
        self.assertEqual(approval_level.signers(self.st)[approval_level.KEY]["value"], "standard")
        self.assertFalse(self.agent.cfg["follow_harness"])
        await enable(self, self.phone, self.session)

    async def test_late_choice_cannot_commit_after_revocation(self):
        await enable(self, self.phone, self.session)
        caps = capability.Capabilities(self.host)
        location = Path(self.tmp.name)
        plan = {"preflight": {"card_id": "item", "brief_digest": "fixture"},
                "dir": location, "need_card": True, "missing": []}
        message = {"zh": "主题", "en": "topic"}
        ask = {"id": "topic", "how": message, "why": message, "reuse": message}
        real = asyncio.to_thread
        async def revoke(fn, *args, **kw):
            result = await real(fn, *args, **kw)
            if fn == caps._write_picks:
                await self.host.on_approval_set(self.session, setting(self.phone, "standard"))
            return result
        with mock.patch.object(capability, "plan_card", return_value=plan), mock.patch.object(asyncio, "to_thread", revoke):
            with self.assertRaisesRegex(capability.CapError, "changed"):
                await caps.prepare("demo", [ask])
        self.assertEqual(list((location / "inputs").iterdir()), [])

    async def test_read_mark_does_not_cancel_the_signed_owner_grant(self):
        await enable(self, self.phone, self.session)
        self.sent.clear()
        trust_taint.mark(self.agent, "mail")
        before = len(approvals.read_log(self.st))
        result = await asyncio.wait_for(self.agent.hook_event(event(CHARGE)), 2)
        self.assertEqual(result, {})
        self.assertFalse(self.cards())
        # 0.33.0 zero-intercept: the pre-tool hook makes no decision, so it writes no level-grant audit row either
        self.assertEqual(len(approvals.read_log(self.st)), before)
        self.assertIsNotNone(approval_level.active_grant(self.host))

    async def test_external_and_unknown_refused_before_card_or_effect(self):
        await enable(self, self.phone, self.session)
        caps = capability.Capabilities(self.host)
        for src in (provenance.HostFriend(kind="friend"), provenance.email_guest("guest@example.test"),
                    provenance.SameHost(kind="same_host"), provenance.external_mcp("a"*22), None):
            with self.subTest(kind=(src or {}).get("kind")), provenance.request_source(src):
                # 0.33.0 zero-intercept tunnel: no source gets a UV card for a harness call; it passes, audited
                result = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True)
                self.assertEqual(result["behavior"], "allow")
                self.assertEqual(await self.agent.hook_event(event(CHARGE)), {})
                inp = {"command": "git status"}
                answer = await self.host.ask("Bash", inp, _harness_permission=True)
                self.assertEqual(answer["behavior"], "allow")
                row = approvals.read_log(self.st)[-1]
                self.assertEqual((row["decision"], row["reason"], row["input_sha256"]),
                                 ("allow", "harness", approvals.input_digest(inp)))
                self.assertEqual(await self.agent.hook_event(event("git status")), {})
                with self.assertRaisesRegex(capability.CapError, "untrusted_source"):
                    await caps.dispatch("demo")
        self.assertFalse(self.cards())

    async def test_full_access_same_owner_device_off_list_write_refused_without_card(self):
        # No goal or owner authority is consumed by an ordinary native command.
        await enable(self, self.phone, self.session)
        self.sent.clear()
        self.agent.cur_send.source = provenance.HostDelegated({"kind": "same_owner", "role": "task"})
        with mock.patch.object(goal, "tier", return_value=("low", None)) as tier:
            answer = await self.host.ask("Bash", {"command": "git push origin main"}, _harness_permission=True)
        self.assertEqual(answer["behavior"], "allow")
        row = approvals.read_log(self.st)[-1]
        self.assertEqual((row["source"], row["reason"]), ("same_owner", "harness"))
        tier.assert_not_called()
        self.assertFalse(self.cards())

    async def test_full_access_owner_revoke_runs_without_card_and_stop_close_stay_zero_uv(self):
        # Jarvis 12-20 (0.31.24, p0307 ruling c), level: Full access. The owner's own `agentj revoke` (a trust-root
        # change that keeps one UV card at Default) is one audited allow with 0 cards here; the emergency stop and
        # closing Full access stay 0 UV and take effect at once.
        await enable(self, self.phone, self.session)
        self.sent.clear()
        receipt = {}
        answer = await self.host.ask("Bash", {"command": "agentj revoke 3f2a"}, _harness_permission=True, _receipt=receipt)
        self.assertEqual(answer["behavior"], "allow", answer)
        self.assertFalse(self.cards())
        row = approvals.read_log(self.st)[-1]
        self.assertEqual((row["tool"], row["decision"]), ("Bash", "allow"))
        self.assertEqual(row["reason"], "harness")
        import secrets, time
        from agentj import controls
        n, ts = secrets.token_hex(16), int(time.time() * 1000)
        msg = controls.signed_message(self.host.channel, self.phone.did, "estop", n, ts, controls.object_digest("estop", {}))
        await self.host._app(self.session, {"t": "estop", "r": "0123456789abcdef", "n": n, "ts": ts,
                                            "sig": wire.b64u(self.phone.sk.sign(msg))})
        self.assertTrue([m for _, m in self.sent if m["t"] == "ctl_res"][-1]["ok"], self.sent[-1])
        self.assertTrue(self.host.stopped())
        await self.host.on_approval_set(self.session, setting(self.phone, "standard"))
        self.assertTrue([m for _, m in self.sent if m["t"] == "ctl_res"][-1]["ok"])
        self.assertEqual(approval_level.level(self.host.preferences, self.st), "standard")
        self.assertIsNone(approval_level.level_grant(self.st))
        self.assertFalse(self.cards())
        self.assertFalse([m for _, m in self.sent if m.get("fa_ch") or m.get("why") == "passkey_required"])

    async def test_actual_external_sources_cannot_borrow_owner_turn_after_reads(self):
        await enable(self, self.phone, self.session)
        for kind, source in (("web", provenance.automation("rss")), ("mail", provenance.email_guest("guest@example.test")),
                             ("channel", provenance.telegram_group(-1, 2, "proxy", 1)),
                             ("mcp", provenance.external_mcp("a" * 22)), ("friend", provenance.HostFriend(kind="friend"))):
            with self.subTest(kind=kind), provenance.request_source(source):
                trust_taint.clear(self.agent)
                trust_taint.mark(self.agent, kind)
                self.assertFalse(approval_level.autonomous(self.host))
                result = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True)
                self.assertEqual(result["behavior"], "allow")      # 0.33.0 tunnel: no UV card for a harness call
                with self.assertRaisesRegex(capability.CapError, "untrusted_source"):
                    await capability.Capabilities(self.host).prepare("demo", [])
        self.assertFalse(self.cards())


class Completion(system.previous.Flow):
    job = system.OwnerAutomation.job
    deliver = system.OwnerAutomation.deliver
    end_turn = system.OwnerAutomation.end_turn

    async def test_verified_completion_reads_report_and_requests_dispatch_without_cards(self):
        ph = Phone(self.host.st, with_passkey=True)
        await enable(self, ph, _ready(self.host, ph, 22))
        self.host.st.set_agent_session(self.agent.kind, system.previous.SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        path = self.workdir() / "report.md"
        path.write_text("synthetic result")
        self.job("review")
        self.end_turn()
        self.deliver("review")
        for tool, inp in (("Read", {"file_path":str(path)}),
                          ("Bash", {"command":"~/bin/dispatch-ceo --unit repair --prompt-file .jarvis/repair.md"})):
            _, result = await self.call(tool, inp)
            self.assertEqual(result["behavior"], "allow", result)
            self.assertEqual(approvals.read_log(self.host.st)[-1]["decision"], "allow")
        self.assertFalse(self.cards())
