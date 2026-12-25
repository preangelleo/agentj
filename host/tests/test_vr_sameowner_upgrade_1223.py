"""vr-cloud-sameowner-upgrade-1223: a verified Same owner device's request is the owner's own words.

Real two-sided pairing (both phones signed), the real task the host mints for it, the real control socket / elevate.sock
and the real `agentj update apply`. Nothing here starts a job, downloads a wheel or opens the network:
- fence on and off: the upgrade goes straight to the host's /update job; no card, no notice, no friend refusal;
- a revoked link, a broken signature, a plain friend, a WeChat visitor and an unknown source keep the R-0060 refusal;
- the message text decides nothing;
- after the restart the requesting device gets one receipt (old and new version, success or not); a redelivery, a repeated
  command or a reconnect neither upgrades again nor sends a second receipt;
- the other owner-only commands that used to refuse such a turn, or put one more card on the phone, now treat it the same way.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
import pathlib
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_p405_same_owner as p405
import test_p71_peer_service as p71
import test_r0060_friend_upgrade as r0060
from test_l1 import Phone, _owner_host, _ready, _state
from agentj import elevate, phone_update, provenance, serve, session_update, update, upgrade_friend

LATEST = r0060.LATEST
OLD = update.__version__


class Fixture(p71.Base):
    """This computer = a real serve.Host with a real PeerService; the other device is `self.remote`."""
    pump, choose, confirm = (getattr(p405.SameOwnerTests, k) for k in ("pump", "choose", "confirm"))
    run_cli, serve_ctl = r0060.Base.run_cli, r0060.Base.serve_ctl

    async def asyncSetUp(self):
        real = p71.FakeHost
        self.sent = []

        def host(root):
            return _owner_host(_state(root), self.sent)
        with mock.patch.object(p71, "FakeHost", host):
            await super().asyncSetUp()
        self.st = self.host.st
        self.host.peers = self.svc
        other = p71.tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.other = real(other.name)
        self.remote = p71.PeerService(self.other, sessions=p71.FakeSessions(), net_factory=p71.FakeNet, clock=self.clock)
        self.remote.HOUSEKEEP = 3600
        self.remote.index = p71.peer_guard.SecretIndex([p71.SECRET])
        self.remote.index_at = time.monotonic()
        await self.remote.start()
        self.addAsyncCleanup(self.remote.stop)
        self.odid, self.osk = p71.device(self.other.st)
        self.other_sends = []
        self.other.hist_add = lambda *a: {"id": 1}
        self.other.agent = NS(submit=self.other_sends.append, kind="codex", status="idle",
                              native_source={"kind": "terminal", "role": "owner"})
        self.a, self.b = self.svc.keys.id, self.remote.keys.id
        for svc, keys in ((self.svc, self.remote.keys), (self.remote, self.svc.keys)):
            svc.store.add_friend(keys.id, p71.wire.b64u(keys.x_pub), p71.wire.b64u(keys.ed_pub), keys.mbox)
        self.positions = [0, 0]
        self.sends = []
        self.agent = r0060.FakeAgent()
        self.agent.host, self.agent.submit = self.host, self.sends.append
        self.host.agent = self.agent
        self.host._agent_pids = lambda: {os.getpid()}
        self.notices = []
        self.host.agent_notice = lambda text, **kw: self.notices.append(text)
        self.asked = []

        async def ask(tool, inp, **kw):
            self.asked.append(tool)
            return {"behavior": "deny", "message": "test"}
        self.host.ask = ask
        env = mock.patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(self.st.root)})
        env.start()
        self.addCleanup(env.stop)
        update._rec_path(self.st).write_text(json.dumps({"latest": LATEST}))
        for target, kw in (("agentj.service_recovery.launch_job", {"side_effect": AssertionError("real job launched")}),
                           ("agentj.update.market_managed", {"return_value": False})):
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.jobs = []

        async def job(host, turn, by, target=None, job=None, *, session=False):
            self.jobs.append({"target": target, "job": job, "session": session})
        p = mock.patch.object(serve.Host, "phone_upgrade", new=job)
        p.start()
        self.addCleanup(p.stop)
        phone = Phone(self.st)
        self.phone = _ready(self.host, phone)
        self.phone.p33 = True
        await self.confirm()

    async def settle_until(self, job):
        for _ in range(200):
            await self.pump()
            if job.done():
                break
            await asyncio.sleep(0.005)
        return await job

    async def task(self, text="把这台电脑也升级一下", **kw):
        """The other device's message, delivered to the main Agent: its turn is now running."""
        msg = p71.pmsg(text, **kw)
        await self.svc.same_owner.forward(self.b, msg, auto=True)
        self.assertEqual(len(self.sends), 1, "the message goes to the main Agent")
        send = self.sends[-1]
        self.assertTrue(await self.settle_until(asyncio.create_task(send.wait_ready())))
        self.run_turn(send)
        return msg, send

    def run_turn(self, send):
        send.state = "delivered"
        self.agent.cur_send = self.host._turn_send = send
        self.host.cur_turn = getattr(send, "turn", None)

    async def cli(self, fenced=False, **over):
        """The Agent's `agentj update …` during that turn, over the socket it would really use."""
        if not fenced:
            srv = await self.serve_ctl()
            try:
                return await asyncio.to_thread(lambda: self.run_cli(**over))
            finally:
                await asyncio.sleep(0.05)
                srv.close()
                await srv.wait_closed()
        await self.host.elevate.start()
        try:
            with mock.patch("agentj.fence.inside", return_value=True), \
                 mock.patch.dict(os.environ, {elevate.ENV: str(self.st.perm_dir / elevate.SOCK_NAME)}):
                return await asyncio.to_thread(lambda: self.run_cli(agent="AGENTJ_FENCED", **over))
        finally:
            await asyncio.sleep(0.05)
            await self.host.elevate.stop()

    def cards(self):
        return [o for _, o in self.sent if o.get("t") in ("upg_card", "upg_target_card")]

    def entry(self, msg):
        return self.svc.same_owner.row(self.b).get("queue", {}).get(msg["mid"], {}).get("upgrade")

    def replies(self, msg):
        return [o for _, o in self.net.of("pmsg") if o.get("irt") == msg["mid"]]


class Direct(Fixture):
    async def check_direct(self, fenced):
        msg, _ = await self.task()
        code, block, calls = await self.cli(fenced)
        self.assertNotIn("friend_request", block)
        self.assertEqual((code, calls), (0, {}), block)
        self.assertIn("reason: handed_to_host", block)
        self.assertEqual([(j["target"], j["session"]) for j in self.jobs], [(LATEST, True)], "one /update job for this version")
        self.assertRegex(self.jobs[0]["job"], r"^[0-9a-f]{32}$")
        self.assertEqual((self.cards(), self.asked), ([], []), "no card")
        self.assertFalse([n for n in self.notices if "升级" in n], "no notice")
        self.assertIsNone(self.host.upg)
        bound = self.entry(msg)
        self.assertEqual((bound["decision"], bound["job"], bound["target"], bound["from"]),
                         ("started", self.jobs[0]["job"], LATEST, OLD))

    async def test_fence_off_upgrades_directly(self):
        await self.check_direct(False)

    async def test_fence_on_upgrades_directly(self):
        await self.check_direct(True)

    async def test_check_is_the_owners_check(self):
        await self.task()
        code, block, calls = await self.cli(mode="check")
        self.assertIn(LATEST, block)
        self.assertEqual((code, calls, self.cards(), self.notices), (None, {}, [], []))

    async def test_message_text_decides_nothing(self):
        """「升级到 X」 used to open a card by itself, before any Agent saw it."""
        await self.task(f"升级到 {LATEST}")
        self.assertEqual((self.cards(), self.jobs), ([], []))
        self.assertIsNone(self.host.upg)
        self.assertNotIn("target_upgrade", self.svc.guards.row(self.b, self.sends[0].data["mid"]))

    async def test_stop_everything_still_stops_it(self):
        msg, _ = await self.task()
        for fenced in (False, True):
            with self.subTest(fenced=fenced):
                stopped = mock.Mock(side_effect=lambda: True)
                real = upgrade_friend.origin

                def origin(*a, **kw):          # the switch flips after the source was checked
                    out = real(*a, **kw)
                    self.host.stopped = stopped
                    return out
                with mock.patch.object(upgrade_friend, "origin", origin):
                    try:
                        code, block, calls = await self.cli(fenced)
                    finally:
                        self.host.__dict__.pop("stopped", None)
                self.assertIn("reason: estop", block)
                self.assertEqual((code, calls, self.jobs), (update._exit_of("estop"), {}, []))
                self.assertIsNone(self.entry(msg))


class Refused(Fixture):
    """Five sources that keep the R-0060 behaviour, fence on and off."""

    async def check_refused(self, reason="friend_request"):
        for fenced in (False, True):
            with self.subTest(fenced=fenced):
                code, block, calls = await self.cli(fenced)
                self.assertIn(f"reason: {reason}", block)
                self.assertEqual((code, calls, self.jobs), (10, {}, []))
        ans = await session_update.start(self.host, None, "fenced")
        self.assertIs(ans["ok"], False)
        self.assertEqual(self.jobs, [])

    async def test_revoked_relationship(self):
        await self.task()
        self.svc.same_owner.consent(self.b, False)
        self.assertFalse(self.svc.same_owner.active(self.b))
        await self.check_refused()

    async def test_signature_mismatch(self):
        msg, send = await self.task()
        with self.svc.store._edit("same-owner.json", {}) as rows:
            rows[self.b]["verified"] = "0" * 32         # not the phrase both phones signed
        await self.check_refused()
        with self.svc.store._edit("same-owner.json", {}) as rows:
            rows[self.b]["verified"] = self.svc.same_owner.challenge(self.b)
        self.assertTrue(provenance.verified_owner_turn(self.agent, same_owner_only=True))
        send.token = "f" * len(send.token)              # signed for another generation of the link
        await self.check_refused()

    async def test_plain_friend(self):
        self.run_turn(NS(source={"kind": "friend_task", "role": "task"}, fid=self.b, turn=None))
        await self.check_refused()
        self.assertEqual(len(self.cards()), 1, "the owner's card, as before")

    async def test_wechat_visitor(self):
        self.run_turn(NS(source=provenance.HostDelegated({"kind": "wechat_task", "role": "task"}), turn=None))
        await self.check_refused()

    async def test_official_assist(self):
        self.run_turn(NS(source=provenance.HostDelegated({"kind": "official_assist", "role": "task"}), turn=None))
        await self.check_refused()

    async def test_unknown_source(self):
        """A request that only says it is Same owner, and a real task that is not the turn now running."""
        self.run_turn(NS(source={"kind": "same_owner", "role": "task"}, fid=self.b, turn=None))
        await self.check_refused()
        self.agent.cur_send = None
        _, send = await self.task()
        self.host._turn_send = object()
        await self.check_refused()
        self.run_turn(send)
        self.assertIsNone(upgrade_friend.origin(self.host, caller="fenced"))

    async def test_request_owner_opens_no_card(self):
        await self.task()
        for fenced in (False, True):
            code, block, _ = await self.cli(fenced, mode="request-owner", version=LATEST)
            self.assertEqual((code, json.loads(block)["ok"]), (10, False))
        self.assertEqual(self.cards(), [])


class Receipt(Fixture):
    async def started(self):
        msg, send = await self.task()
        code, block, _ = await self.cli()
        self.assertEqual(code, 0, block)
        await send.completed()                          # the turn ends: the host owes the receipt, not the Agent
        self.assertEqual(self.replies(msg), [])
        self.assertEqual((await self.svc.tell(self.b, "好了", reply_to=msg["mid"]))["why"], "upgrade_receipt_pending")
        return msg

    @contextlib.contextmanager
    def restarted(self, version=LATEST):
        """The new service: another process generation and the version it reads from itself."""
        self.host.__dict__.pop("_upgrade_generation", None)
        self.svc.guards.recover_replies()
        with mock.patch.object(update, "__version__", version):
            yield

    async def retry(self, n=3):
        for _ in range(n):
            self.clock.t += 6
            await self.svc.same_owner.retry()

    async def test_success_once_after_the_restart(self):
        msg = await self.started()
        job = self.jobs[0]["job"]
        await self.retry()
        self.assertEqual(self.replies(msg), [], "nothing before the result is known")
        phone_update.record_outcome(self.st, job, LATEST, "restarted")
        await self.retry()
        self.assertEqual(self.replies(msg), [], "the old service is not the proof")
        with self.restarted():
            await self.retry()
        got = self.replies(msg)
        self.assertEqual([(r["text"], r["end"]) for r in got], [(f"升级成功：{OLD} → {LATEST}", True)])
        with self.restarted():
            await self.retry()
        self.assertEqual(len(self.replies(msg)), 1, "a second restart sends nothing more")
        self.assertEqual(len(self.jobs), 1)

    async def test_english_receipt(self):
        msg = await self.started()
        self.host.lang = "en"
        phone_update.record_outcome(self.st, self.jobs[0]["job"], LATEST, "restarted")
        with self.restarted():
            await self.retry()
        self.assertEqual([r["text"] for r in self.replies(msg)], [f"Upgrade succeeded: {OLD} → {LATEST}"])

    async def test_failure_and_unknown_results_are_not_called_success(self):
        msg = await self.started()
        phone_update.record_outcome(self.st, self.jobs[0]["job"], LATEST, "failed")
        await self.retry()
        self.assertEqual([r["text"] for r in self.replies(msg)], [f"升级没完成：{OLD} → {LATEST}。请在那台设备上查看"])

    async def test_no_result_in_time_says_so_once(self):
        msg = await self.started()
        self.clock.t += upgrade_friend.RESULT_SECONDS + 1
        with self.restarted(OLD):
            await self.retry()
        self.assertEqual([r["text"] for r in self.replies(msg)], [f"没收到升级结果：{OLD} → {LATEST}。请在那台设备上查看"])

    async def test_reconnect_and_redelivery_never_upgrade_twice(self):
        msg = await self.started()
        code, block, calls = await self.cli()           # the Agent runs the command again
        self.assertEqual((code, calls), (10, {}))
        self.assertIn("reason: upgrade_in_progress", block)
        phone_update.release(self.st)                   # even with the install lease gone, this request already had its upgrade
        code, block, _ = await self.cli()
        self.assertIn("reason: upgrade_in_progress", block)
        for _ in range(3):                              # the link dropped: the other device sends the same message again
            self.svc._on_pmsg(self.b, dict(msg))
            await p71.settle_pending(self.svc)
        await self.retry()
        self.assertEqual((len(self.sends), len(self.jobs)), (1, 1))
        phone_update.record_outcome(self.st, self.jobs[0]["job"], LATEST, "restarted")
        with self.restarted():
            await self.retry()
            self.svc._on_pmsg(self.b, dict(msg))
            await p71.settle_pending(self.svc)
            await self.retry()
        self.assertEqual((len(self.sends), len(self.jobs), len(self.replies(msg))), (1, 1, 1))

    async def test_crash_while_sending_keeps_the_receipt(self):
        msg = await self.started()
        phone_update.record_outcome(self.st, self.jobs[0]["job"], LATEST, "restarted")

        class Killed(BaseException):
            pass
        with self.restarted():
            with mock.patch.object(self.net, "send_upgrade_receipt", side_effect=Killed()), self.assertRaises(Killed):
                await self.retry(1)
            self.assertEqual(self.replies(msg), [])
            self.svc.guards.recover_replies()
            await self.retry()
        self.assertEqual([r["text"] for r in self.replies(msg)], [f"升级成功：{OLD} → {LATEST}"])

    async def test_revoked_link_gets_no_receipt(self):
        msg = await self.started()
        self.svc.same_owner.consent(self.b, False)
        phone_update.record_outcome(self.st, self.jobs[0]["job"], LATEST, "restarted")
        with self.restarted():
            await self.retry()
        self.assertEqual(self.replies(msg), [])

    async def test_session_message_says_the_other_device_was_told(self):
        await self.started()
        rec = {"result": "ok", "reason": "upgraded", "from": OLD, "to": LATEST}
        self.assertTrue(await session_update.report(self.host, rec))
        self.assertIn("主机会把结果发回请求升级的那台设备", self.sends[-1].text)

    async def test_waiting_device_keeps_the_request_open(self):
        """The sender learns from the host's own state frame, not from its words, that this request waits for an upgrade."""
        msg = await self.started()
        frames = [o for _, o in self.net.of("relay_state") if o["mid"] == msg["mid"] and o["state"] == "claimed"]
        self.assertEqual([o.get("target_upgrade") for o in frames], [None, True])


class SameAsOwner(Fixture):
    """The other owner-only commands: a verified Same owner turn = the owner at this computer."""

    def full(self):
        return mock.patch("agentj.approval_level.level", return_value="harness")

    async def both(self, probe):
        """probe() for the owner's own turn and for the other device's."""
        self.run_turn(NS(source=provenance.phone(), turn=None, state="delivered"))
        own = probe()
        own = await own if asyncio.iscoroutine(own) else own
        await self.task()
        peer = probe()
        return own, await peer if asyncio.iscoroutine(peer) else peer

    async def unverified(self, probe):
        self.svc.same_owner.consent(self.b, False)
        out = probe()
        return await out if asyncio.iscoroutine(out) else out

    async def test_owner_speaking(self):
        def probe():
            return provenance.owner_speaking(self.agent)
        self.assertEqual(await self.both(probe), (True, True))
        self.assertFalse(await self.unverified(probe))
        for kind in ("friend_task", "wechat_task", "official_assist"):
            self.run_turn(NS(source=provenance.HostDelegated({"kind": kind, "role": "task"}), turn=None, state="delivered"))
            self.assertFalse(probe(), kind)

    async def test_support_and_feedback(self):
        def probe():
            return [elevate.external_support(self.host, op) for op in ("support", "feedback_send")]
        self.assertEqual(await self.both(probe), ([False, False], [False, False]))
        self.assertEqual(await self.unverified(probe), [True, True])

    async def test_full_access(self):
        from agentj import approval_level

        def probe():
            with self.full(), mock.patch.object(approval_level, "external_request", return_value=False):
                return approval_level.autonomous(self.host)
        self.assertEqual(await self.both(probe), (True, True))
        self.assertFalse(await self.unverified(probe))

    async def test_workflow_card(self):
        def probe():
            with self.full():
                return self.host.capabilities._autonomous("wf")
        self.assertEqual(await self.both(probe), (True, True))
        self.assertFalse(await self.unverified(probe))

    async def test_goal(self):
        from agentj import approval_level

        def probe():
            with self.full(), mock.patch.object(approval_level, "_live", return_value={"rid": "r", "device": "d", "sk_sha": "s"}):
                return (self.host.goals._preauth({}) or {}).get("how")
        self.assertEqual(await self.both(probe), ("level_harness", "level_harness"))
        self.assertIsNone(await self.unverified(probe))

    async def test_heartbeat_and_imessage_settings_without_an_extra_card(self):
        async def heartbeat():
            await self.host.heartbeat.handle({"op": "set", "interval": "bad"})
            return len(self.asked)

        async def imessage():
            await self.host.imessage.handle({"op": "backfill", "hours": "x"})
            return len(self.asked)
        self.assertEqual(await self.both(heartbeat), (0, 0))
        self.assertEqual(await imessage(), 0)
        self.assertEqual(await self.unverified(heartbeat), 1, "an unproven one still asks")

    async def test_terminal_card(self):
        from agentj import approval_level, term_cli

        async def probe():
            with self.full(), mock.patch.object(approval_level, "level_grant", return_value="g"), \
                 mock.patch("agentj.approvals.record"), mock.patch.object(self.host, "_approvers", return_value=[]):
                return await term_cli.host_card(self.host, "x", {"a": 1}, face=False)
        self.assertEqual(await self.both(probe), ("allow", "allow"))
        self.assertEqual(await self.unverified(probe), "no_device")

    async def test_owner_command_line_settings(self):
        """voice choice, harness defaults and page watch: the same frame check, the task's own frame kind."""
        from agentj import application_ingress, tts_voice_cli, web_watch

        def probe():
            kind = "task_local" if self.agent.cur_send.source.get("kind") == "same_owner" else "native"
            with mock.patch.object(application_ingress, "actor", return_value=kind):
                return tts_voice_cli.owner(self.host), web_watch.owner(self.host)
        self.assertEqual(await self.both(probe), ((True, True), (True, True)))
        self.assertEqual(await self.unverified(probe), (False, False))

    async def test_harness_default_writes_without_a_card(self):
        from agentj import application_ingress, harness_defaults

        async def probe():
            kind = "task_local" if self.agent.cur_send.source.get("kind") == "same_owner" else "native"

            async def run(_host, fn):
                return await asyncio.to_thread(fn)
            with mock.patch.object(application_ingress, "actor", return_value=kind), \
                 mock.patch.object(application_ingress, "run", run), \
                 mock.patch.object(harness_defaults, "_dispatched_unit", return_value=False), \
                 mock.patch.object(harness_defaults, "set_default", return_value={"ok": True}) as wrote:
                await harness_defaults.handle(self.host, {"harness": "codex", "model": "m"}, None)
                return wrote.call_count, len(self.asked)
        self.assertEqual(await self.both(probe), ((1, 0), (1, 0)))

    async def test_pause_point(self):
        from agentj import capability_pause, self_compact

        def probe():
            with mock.patch.object(self_compact, "roots", return_value={os.getpid()}):
                return capability_pause.handle(self.host, {"t": "capability_pause"}, os.getpid()).get("why")
        self.agent.cfg = {}
        self.assertEqual(await self.both(probe), ("workdir", "workdir"), "past the source check")
        self.assertEqual(await self.unverified(probe), "source")

    async def test_wechat_requests_waiting_for_the_owner(self):
        from agentj import wechat
        box = NS(h=self.host, clock=time.time, store=NS(data={"records": {}}), closed=False, handoff_lock=asyncio.Lock())
        box.claim = lambda *a, **kw: wechat.WeChat.claim(box, *a, **kw)

        async def probe():
            return [(await wechat.WeChat.agent_request(box, req)).get("why") for req in ({"op": "pending"}, {"op": "claim", "id": "x"})]
        self.assertEqual(await self.both(probe), ([None, "not_pending"], [None, "not_pending"]))
        self.assertEqual(await self.unverified(probe), ["owner_phone_required"] * 2)

    async def test_workflow_mail_repair(self):
        from agentj import workflow_mail
        box = NS(host=self.host)

        def probe():
            with mock.patch("agentj.codex_procs.start_token", return_value="t"):
                return workflow_mail.Service.retry_caller(box, "wf", False, os.getpid())
        self.assertEqual(await self.both(probe), ({"owner": True}, {"owner": True}))
        self.assertIsNone(await self.unverified(probe))

    async def test_mac_folder_read(self):
        from agentj import local_files
        box = NS(host=self.host, st=self.st, lock=asyncio.Lock())

        async def probe():
            with mock.patch("agentj.mac_folders.io", side_effect=local_files.Refused("reached")):
                return (await local_files.Files.fetch(box, {"path": "/x"})).get("why")
        self.assertEqual(await self.both(probe), ("reached", "reached"))
        self.assertEqual(await self.unverified(probe), "owner_turn_required")


class OldRule(unittest.TestCase):
    def test_no_text_says_a_same_owner_device_may_not_upgrade(self):
        root = pathlib.Path(update.__file__).resolve().parents[3]
        stale = ("含同主人的其他设备", "a Same owner device too", "same-owner devices included", "a Same owner device included",
                 "同主人设备也一样")
        files = [p for d in ("host/agentj", "site/content/docs") for p in (root / "agentjarvis" / d).rglob("*")
                 if p.suffix in (".py", ".md") and p.is_file()] + [root / "agentjarvis/ARCHITECTURE.md", root / "agentjarvis/install.md"]
        for p in files:
            if p.is_file():
                text = p.read_text(encoding="utf-8", errors="replace")
                for s in stale:
                    self.assertNotIn(s, text, p)


if __name__ == "__main__":
    unittest.main()
