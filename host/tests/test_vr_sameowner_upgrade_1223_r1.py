"""vr-cloud-sameowner-upgrade-1223 r1 (owner decision 2026-12-24): a verified message from the owner's other device is the
owner speaking, so what the owner may do at this computer without one more step, that turn may do too.

The pairing, the forwarded task and its claim are the real ones (Fixture of test_vr_sameowner_upgrade_1223). Every probe runs
for the owner's own turn, for the verified turn and for the five sources that keep the old behaviour: a revoked link, a
broken signature, a plain friend, a WeChat visitor and a source nobody vouches for.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_p393_elevate_grant as p393
import test_vr_sameowner_upgrade_1223 as first
from test_f17 import PW, enroll, fake_sudo
from test_hotfix492_scheduler import task_dir
from test_l1 import Phone, _ready
from agentj import (application_ingress, approval_material, approval_review, automation_grant, card_turn, compactprep,
                    elevate, elevate_grant, owner_call, provenance, quota_resume, self_compact, skill_ops, tasks)
from agentj.agent import Agent, Cmd


class Parity(first.Fixture):
    """owner / verified Same owner turn / the five others, one probe."""

    def frame(self, kind=None):
        """The request frame serve opens for that turn's own process; its kernel proof is tested in test_owner_channel."""
        if kind is None:
            kind = "task_local" if self.source().get("kind") == "same_owner" else "native"
        return application_ingress._enter(self.host, None, {}, lambda: True, kind)

    def source(self):
        return provenance.normalize(getattr(self.agent.cur_send, "source", None))

    async def own_turn(self):
        page = self.host.hist_add({"k": "phone", "name": "你", "text": "做这件事"}, "", "open")
        send = NS(source=provenance.phone(), turn=page["id"], state="delivered", device=self.phone.device, sid="s", text="x",
                  created=time.monotonic(), by=None)
        self.run_turn(send)
        send.approval_origin = approval_review.remember(self.host, page, send.source)
        return send

    async def peer_turn(self):
        self.sends.clear()
        _, send = await self.task()
        page = self.host.hist.get(send.turn)
        send.approval_origin = approval_review.remember(self.host, page, send.source, withdraw=False, forwarded=send)
        self.assertIs(send.approval_origin["verified"], True)
        return send

    async def call(self, probe):
        out = probe()
        return await out if asyncio.iscoroutine(out) else out

    async def outsiders(self, probe, expected, **other):
        """The five sources that keep the old behaviour (`other`: by name, where theirs differs). The verified turn must be
        running."""
        send = self.agent.cur_send
        edit = self.svc.store._edit
        with edit("same-owner.json", {}) as rows:
            rows[self.b]["verified"] = "0" * 32
        with self.subTest("signature"):
            self.assertEqual(await self.call(probe), expected)
        with edit("same-owner.json", {}) as rows:
            rows[self.b]["verified"] = self.svc.same_owner.challenge(self.b)
        self.assertTrue(provenance.same_owner_turn(self.agent), "the control: the same turn, its signature intact")
        for name, src in (("friend", provenance.HostFriend({"kind": "friend_task", "role": "task"})),
                          ("wechat visitor", provenance.HostDelegated({"kind": "wechat_task", "role": "task"})),
                          ("unknown", {"kind": "same_owner", "role": "task"})):
            self.run_turn(NS(source=src, fid=self.b, turn=send.turn, state="delivered", device="x", sid="s", text="x",
                             created=time.monotonic(), approval_origin=None, by=None))
            with self.subTest(name):
                self.assertEqual(await self.call(probe), other.get(name, expected))
        self.run_turn(send)
        self.svc.same_owner.consent(self.b, False)
        with self.subTest("revoked"):
            self.assertFalse(self.svc.same_owner.active(self.b))
            self.assertEqual(await self.call(probe), expected)

    async def same(self, probe, yes, no):
        await self.own_turn()
        self.assertEqual(await self.call(probe), yes, "the owner's own turn")
        await self.peer_turn()
        self.assertEqual(await self.call(probe), yes, "the owner on the other device")
        await self.outsiders(probe, no)


class AutomationGrant(Parity):
    async def test_the_owners_turn_may_ask_for_a_grant(self):
        def probe():
            with self.frame():
                return (automation_grant.owner_turn(self.host, None, (False, False)),
                        automation_grant.owner_ingress(self.host, task=False),
                        automation_grant.owner_ingress(self.host, task=True))
        await self.same(probe, (True, True, False), (False, False, False))

    async def test_no_frame_or_a_terminal_frame_is_not_that_turns_own_process(self):
        await self.peer_turn()
        self.assertFalse(automation_grant.owner_ingress(self.host, task=False, allow_terminal=True))
        with self.frame("terminal"):
            self.assertFalse(automation_grant.owner_ingress(self.host, task=False))

    async def test_issue_still_needs_the_fingerprint(self):
        hook = {"id": "h1", "name": "备份通知", "state": "active"}
        self.host.hooks = NS(store=NS(find=lambda ref: hook))
        seen = []

        async def ask(tool, inp, **kw):
            seen.append((tool, kw.get("require_passkey"), kw.get("batch")))
            return {"behavior": "deny"}
        self.host.ask = ask

        async def probe():
            seen.clear()
            with self.frame(), mock.patch.object(automation_grant, "hook_digest", return_value="0" * 64), \
                 mock.patch.object(automation_grant, "owner_facts", return_value=(False, False)), \
                 mock.patch.object(automation_grant, "account_of",
                                   return_value={"address": "bot@example.com", "smtp": "smtp.example.com:465", "login": "0"}):
                res = await automation_grant.issue(self.host, {"kind": "hook", "ref": "h1", "to": ["ally@example.com"]}, None)
            return res["why"], list(seen)
        await self.own_turn()
        own = await probe()
        self.assertEqual(len(own[1]), 1, own)
        self.assertIs(own[1][0][1], True, "the card needs a fingerprint")
        await self.peer_turn()
        self.assertEqual(await probe(), own)
        await self.outsiders(probe, ("automation_grant_owner_turn", []))

    async def test_the_owners_turn_never_spends_a_hook_grant_itself(self):
        """A grant belongs to the hook's own turn; the owner's mail goes the ordinary way. Both devices alike."""
        await self.same(lambda: automation_grant.identity(self.host, os.getpid()), None, None)

    async def test_a_registered_notice_may_be_requested(self):
        from agentj import notify_pending

        async def probe():
            with self.frame(), mock.patch.object(automation_grant, "owner_facts", return_value=(False, False)), \
                 mock.patch.object(notify_pending, "offer", return_value="open"):
                return (await notify_pending.request(self.host, {"name": "backup"})).get("why")
        await self.same(probe, None, None)      # main (2026-12-24): any turn may ask; the owner's signed card decides


class Compact(Parity):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.work = pathlib.Path(self.host.st.root) / "compact-work"
        self.work.mkdir()
        self.agent = Agent(self.host, {"dir": str(self.work), "session_mode": "independent"})
        self.agent.kind, self.agent.proc = "claude", NS(pid=os.getpid(), returncode=None)
        self.agent.submit = self.sends.append
        self.host.agent = self.agent
        self.host.turn_t0 = 123.0
        self.st.set_agent_session("claude", "synthetic-session")
        compactprep.ensure_dir(str(self.work))
        self.handoff = self.work / ".agentj/handover/compact.md"
        self.handoff.write_text("# Handoff\nSynthetic task and next step.\n")
        p = mock.patch.object(self.host, "cmd_turn", return_value=123)
        p.start()
        self.addCleanup(p.stop)

    async def queue(self):
        """`agentj compact` in the running turn → (why or None, the queued command or None)."""
        before = len(self.sends)
        res = await self_compact.enqueue(self.host, {"t": "self_compact"}, os.getpid())
        cmds = [x for x in self.sends[before:] if isinstance(x, Cmd)]
        return res.get("why"), cmds[0] if cmds else None

    def record(self):
        return self_compact.record_path(self.st)

    def turn_over(self, send):
        """What Agent.run does before the queued command runs: the message is finished and no longer the current one."""
        self.agent.cur_send = self.host._turn_send = None
        send.state = "delivered"

    async def queued(self):
        send = await self.peer_turn()
        why, cmd = await self.queue()
        self.assertIsNone(why)
        self.assertIsNotNone(cmd)
        self.turn_over(send)
        self.assertFalse(provenance.same_owner_turn(self.agent), "the source can no longer be proven the usual way")
        return cmd

    async def test_queued_in_the_turn_and_runs_after_it(self):
        cmd = await self.queued()
        self.assertTrue(self.record().is_file())
        self.assertEqual(self.record().stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.sends[0].token, self.record().read_text(), "the link's token is not written down")
        self.assertIsNone(self_compact.guard(self.agent, cmd))
        self.assertFalse(self.record().exists(), "used once")
        self.assertEqual(self_compact.guard(self.agent, cmd).kind, "refused")

    async def test_shared_session_keeps_the_source_of_the_turn_that_ended(self):
        self.agent.pending_source = self.agent.native_source = None
        send = await self.peer_turn()
        self.agent.pending_source = self.agent.native_source = send.source
        why, cmd = await self.queue()
        self.assertIsNone(why)
        self.turn_over(send)
        self.assertIsNone(self_compact.guard(self.agent, cmd))

    async def test_revoked_before_it_runs(self):
        cmd = await self.queued()
        self.svc.same_owner.consent(self.b, False)
        self.assertEqual(self_compact.guard(self.agent, cmd).kind, "refused")
        self.assertFalse(self.record().exists())

    async def test_a_new_pairing_does_not_revive_it(self):
        cmd = await self.queued()
        with self.svc.store._edit("same-owner.json", {}) as rows:
            rows[self.b]["token"] = "e" * len(rows[self.b]["token"])
        self.assertEqual(self_compact.guard(self.agent, cmd).kind, "refused")

    async def test_the_written_proof_must_be_the_one_it_wrote(self):
        for change in ("gone", "edited"):
            with self.subTest(change):
                self.sends.clear()
                cmd = await self.queued()
                if change == "gone":
                    self.record().unlink()
                else:
                    row = json.loads(self.record().read_text())
                    self.record().write_text(json.dumps({**row, "mid": "0" * 16}))
                self.assertEqual(self_compact.guard(self.agent, cmd).kind, "refused")
                self.assertFalse(self.record().exists())

    async def test_the_other_checks_stay(self):
        for change in ("handoff", "session", "stopped", "next_turn"):
            with self.subTest(change):
                self.sends.clear()
                self.st.set_agent_session("claude", "synthetic-session")
                self.host.turn_t0 = 123.0
                self.handoff.write_text(f"# Handoff\n{change}\n")
                cmd = await self.queued()
                stop = contextlib.nullcontext()
                if change == "handoff":
                    self.handoff.write_text("# Handoff\nsomething else\n")
                elif change == "session":
                    self.st.set_agent_session("claude", "new")
                elif change == "next_turn":
                    self.host.turn_t0 = 456.0
                else:
                    stop = mock.patch.object(self.host, "stopped", return_value=True)
                with stop:
                    self.assertEqual(self_compact.guard(self.agent, cmd).kind, "refused")

    async def test_another_message_in_between_cannot_borrow_it(self):
        cmd = await self.queued()
        self.agent.cur_send = NS(source={"kind": "friend_task", "role": "task"})
        self.assertEqual(self_compact.guard(self.agent, cmd).kind, "refused")

    async def test_the_five_others_are_still_refused(self):
        async def probe():
            return (await self.queue())[0]
        await self.peer_turn()
        await self.outsiders(probe, "source")
        self.assertFalse(self.record().exists())


@unittest.skipUnless(p393.REAL, "needs a root-owned gzip and two root-owned .gz files")
class AdminCommand(Parity):
    """The ten-minute window: offered, opened by the same fingerprint, and used, exactly as in the owner's own turn."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ph = enroll(self.st, Phone(self.st))
        self.session = _ready(self.host, self.ph, cid=77)
        self.host.elevate.sudo = str(fake_sudo(pathlib.Path(self.st.root), PW))
        self.host.elevate.grants.path = p393.SYS_PATH
        self.seen = set()

    req = p393.Rig.req

    async def card(self, task):
        return await p393.Rig.card(self, task)

    async def ask_admin(self, argv, *, ok=True):
        """One admin command → (its card or None, the result)."""
        task = asyncio.create_task(self.host.elevate.request(self.req(argv)))
        card = await self.card(task)
        if card is not None:
            h = (card.get("grant") or {}).get("h")
            await self.host._app(self.session, p393.answer(self.ph, card, ok, PW if ok else None, grant=h if ok else None))
        return card, await asyncio.wait_for(task, 10)

    async def test_window(self):
        for turn in (self.own_turn, self.peer_turn):
            with self.subTest(turn=turn.__name__):
                await turn()
                card, res = await self.ask_admin(p393.A)
                self.assertTrue(card["grant"], "the card offers the ten minutes")
                self.assertEqual(res["result"], "done")
                self.assertEqual(len(self.host.elevate.grants.grants), 1)
                card, res = await self.ask_admin(p393.B)
                self.assertIsNone(card)
                self.assertIs(res["auto"], True)
                card, res = await self.ask_admin(["gzip", "-t", p393.GZ[0]], ok=False)
                self.assertIsNotNone(card, "another command still asks")
                self.host.elevate.grants.clear("test")

    async def test_the_five_others_never_use_it(self):
        await self.peer_turn()
        await self.ask_admin(p393.A)
        self.assertEqual(len(self.host.elevate.grants.grants), 1)

        async def probe():
            card, res = await self.ask_admin(p393.B, ok=False)
            return card is not None, bool((card or {}).get("grant")), bool(res.get("auto"))
        await self.outsiders(probe, (True, False, False))

    async def test_a_task_that_came_with_its_own_signed_grant_keeps_that_rule(self):
        send = await self.peer_turn()
        send.source = provenance.HostDelegated({**send.source, "fid": self.b, "otg": ["d" * 32], "otg_required": True})
        self.assertIsNone(elevate_grant._owner_binding(self.host))

    async def test_binding(self):
        await self.same(lambda: elevate_grant._owner_binding(self.host) is not None, True, False)


CLIENT = """
import json, socket, sys, time
time.sleep(.2)
s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); s.sendall(sys.argv[2].encode() + b"\\n")
f = s.makefile("rb")
print(f.readline().decode(), flush=True); f.read()
"""


class RealCaller(Parity):
    """A real child of the Agent's process asks over the real elevate.sock; the kernel names the caller."""

    async def agent_process(self):
        self.agent.proc = p = await asyncio.create_subprocess_exec(
            "/bin/sh", "-c", 'read _; "$1" -c "$2" "$3" "$4"; read _', "sh", sys.executable, CLIENT,
            str(self.st.perm_dir / elevate.SOCK_NAME), self.line, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        async def end():
            if p.returncode is None:
                p.kill()
            await p.wait()
        self.addAsyncCleanup(end)
        self.agent.session = None

    async def run_child(self):
        self.agent.proc.stdin.write(b"\n")
        await self.agent.proc.stdin.drain()

    async def sudo_from_child(self, revoke):
        got = []

        async def request(card, *a, **kw):
            got.append((card.get("_single_use"), (approval_review.ORIGIN.get() or {}).get("verified")))
            return {"result": "denied"}
        self.line = json.dumps({"t": "sudo", "argv": ["/usr/bin/id"], "why": "查看这台电脑当前是哪个用户在运行服务", "cwd": "/", "timeout": 30})
        with mock.patch.object(self.host.elevate, "_request", request):
            await self.host.elevate.start()
            try:
                await self.agent_process()
                await self.peer_turn()
                if revoke:
                    self.svc.same_owner.consent(self.b, False)
                await self.run_child()
                reply = await asyncio.wait_for(self.agent.proc.stdout.readline(), 20)
            finally:
                await self.host.elevate.stop()
        return got, reply

    async def test_admin_command_has_the_owners_origin_not_a_single_use_card(self):
        got, reply = await self.sudo_from_child(False)
        self.assertEqual(got, [(None, True)], reply)

    async def test_admin_command_after_the_link_is_removed(self):
        got, reply = await self.sudo_from_child(True)
        self.assertNotIn((None, True), got, reply)

    async def test_caller_proof(self):
        self.agent.proc = p = await asyncio.create_subprocess_exec("/bin/sh", "-c", "read _; sleep 60 & echo $!; wait",
                                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addAsyncCleanup(p.wait)
        self.addCleanup(p.kill)
        self.agent.session = None
        send = await self.peer_turn()
        await self.run_child()
        kid = int(await asyncio.wait_for(p.stdout.readline(), 10))
        self.addCleanup(os.kill, kid, 9)
        got = approval_material.verified_caller_origin(self.host, kid)
        self.assertEqual((got or {}).get("task_record"), send.approval_origin["task_record"])
        self.assertIsNone(approval_material.verified_caller_origin(self.host, os.getpid()), "not the Agent's child")
        self.svc.same_owner.consent(self.b, False)
        self.assertIsNone(approval_material.verified_caller_origin(self.host, kid))


class Others(Parity):
    async def test_skill_suggestions_count_it(self):
        await self.same(lambda: skill_ops.owner_turn(self.agent), True, False)

    async def test_open_a_terminal_for_the_owner(self):
        from agentj import term_bang
        mixin = next(v for v in vars(term_bang).values() if isinstance(v, type) and "ctl_go" in vars(v))
        await self.same(lambda: mixin.untrusted(NS(h=NS(agent=self.agent)), None), False, True)

    async def test_terminal_output_sent_to_the_agent(self):
        accepted = []

        async def accept(*a, **kw):
            accepted.append(a[1])
            return NS(turn=7)

        async def probe():
            accepted.clear()
            with mock.patch.object(self.host, "_accept", accept), mock.patch.object(self.host, "seat_refusal", return_value=None):
                await self.host.bang_turn(self.phone, os.urandom(8).hex(), "ls", "a", False, 0, "done", "n")
            return accepted
        await self.same(probe, ["!ls"], [])

    async def test_mail_to_the_owner_needs_no_card(self):
        from agentj import contacts as C
        from agentj import contacts_serve
        box = next(v for v in vars(contacts_serve).values() if isinstance(v, type) and "agent_send" in vars(v))
        desk = box.__new__(box)
        desk.host, desk.st = self.host, self.st
        cfg = {"address": "bot@example.com", "allow": []}
        with mock.patch.object(C, "owner_emails", return_value=["me@example.com"]), \
             mock.patch.object(box, "mail_state", return_value=(cfg, "pw", None)), \
             mock.patch.object(box, "resolve", return_value=("me@example.com", None)), \
             mock.patch.object(box, "agent_name", return_value="J"), \
             mock.patch.object(box, "lang", return_value="zh"), \
             mock.patch.object(box, "build", return_value=b"m"), \
             mock.patch.object(box, "known", return_value=[]), \
             mock.patch.object(box, "allow_add", return_value=[]), \
             mock.patch("agentj.mail.send_target", return_value={}), \
             mock.patch("agentj.mail.read_config", return_value=cfg), \
             mock.patch.object(box, "smtp_send", return_value=([], "id")), \
             mock.patch("agentj.owner_route.all_owner", return_value=True):
            async def probe():
                self.asked.clear()
                res = await desk.agent_send({"to": ["me@example.com"], "subject": "s", "body": "你好"}, None)
                return res.get("no_card"), list(self.asked)
            await self.own_turn()
            self.assertEqual(await probe(), (True, []))
            await self.peer_turn()
            self.assertEqual(await probe(), (True, []))
            # Before this change too: a friend is refused without a card, and an unlabelled source is not a delegated one.
            await self.outsiders(probe, (None, ["agentj mail send"]), friend=(None, []), unknown=(True, []))

    async def test_ssh_key_between_the_two_devices(self):
        from agentj import owner_channel
        await self.peer_turn()

        def probe():
            with self.frame("task_local"):
                f = application_ingress.current(self.host)
                return [owner_channel.caller(self.host, f, k) for k in ("file", "ssh")]
        self.assertEqual(probe(), [True, True])
        await self.outsiders(probe, [False, False])

    async def test_local_record_and_relink_reach_their_own_checks(self):
        from agentj import local_record, local_relink

        async def probe():
            with self.frame():
                a = await local_record.handle(self.host, {"cmd": "local_record", "contract": {}, "sha256": "x"})
                b = await local_relink.handle(self.host, {"cmd": "local_relink", "id": "x"})
            return a["error"] == "owner_application_required", b["error"] == "owner_application_required"
        await self.same(probe, (False, False), (True, True))

    async def test_a_card_outlives_a_later_system_turn(self):
        self.agent.session, self.agent.phone_turn, self.agent.phone_seen = {"pid": 1}, True, True
        await self.same(lambda: card_turn._delivered(self.host), True, False)

    async def test_a_workflow_run_it_starts_is_the_owners(self):
        self.host.agent_cfg = {**(self.host.agent_cfg or {}), "dir": str(self.st.root)}
        self.agent.cfg = {"dir": str(self.st.root)}
        self.agent.phone_turn = False
        n = iter(range(99))

        def probe():
            tid = f"wf{next(n)}"
            task_dir(pathlib.Path(self.st.root), tid, "0 0 1 1 *")
            origin = getattr(self.agent.cur_send, "approval_origin", None)
            with self.frame(), mock.patch.object(approval_material, "scope", return_value={"kind": "agent"}), \
                 mock.patch.object(approval_material, "verified_caller_origin", return_value=origin):
                rid = self.host.scheduler.request(tid, "dispatch")
            row = tasks.load(self.st)["runs"][rid]
            return row["completion_known"], row["owner_started"]
        await self.same(probe, (True, True), (False, False))

    async def test_show_a_file_on_this_page(self):
        from agentj import file_show

        def probe():
            return file_show.source_refusal(self.host, {}, self.agent.cur_send.source, self.agent.cur_send, None)
        await self.same(probe, None, "owner_source_required")

    async def test_a_file_too_big_for_the_page_is_still_owed(self):
        from agentj import attachment_delivery

        def probe():
            self.agent.cur_send.attachment_errors = {}
            return attachment_delivery.remember(self.host, {"why": "too_big"}, {"path": "/x/a", "cwd": "/x"})
        await self.same(probe, True, False)

    async def test_a_refused_show_of_a_big_file_is_owed_too(self):
        from agentj import file_show, owner_broker
        broker = owner_broker.Broker.__new__(owner_broker.Broker)
        broker.xfer = NS(svc=NS(host=self.host))

        async def probe():
            send = self.agent.cur_send
            send.attachment_errors = {}
            row = {"execution": NS(live=True, send=send), "source": send.source, "project_root": "/x"}
            with mock.patch.object(file_show, "page_preflight", return_value={"why": "too_big"}):
                return await broker._owed(row, {"path": "/x/a", "cwd": "/x"})
        await self.same(probe, True, False)

    async def test_a_failed_turn_gets_the_stand_in_answer(self):
        from agentj import default_agent, default_agent_signals, fallback
        self.agent.cfg = {}
        said = []

        async def probe():
            said.clear()
            self.host.cur_failed, self.host._fallback_used, self.host._fallback_error = True, False, "boom"
            with mock.patch.object(default_agent, "take_over", return_value=False), \
                 mock.patch.object(fallback, "diagnose", return_value="answer"), \
                 mock.patch.object(self.host, "agent_text", said.append), \
                 mock.patch("agentj.switch_quick.installed", return_value=[]):
                await fallback.after_failure(self.host, self.agent)
            return default_agent_signals.owner_turn(self.agent), list(said)
        await self.same(probe, (True, ["answer"]), (False, []))

    async def test_out_of_quota_continues_by_itself(self):
        self.agent.cfg = {}

        def probe():
            self.host.quota_resume = mock.Mock()
            v = {"at": time.time() + 60, "limit": "5h"}
            with mock.patch.object(quota_resume, "judge", return_value=v), \
                 mock.patch.object(quota_resume, "host_meters", return_value=None), \
                 mock.patch("agentj.quota.auto_switch_main_on", return_value=False):
                quota_resume.main_hit(self.agent, "claude", "limit")
            return self.host.quota_resume.hit.call_count
        await self.same(probe, 1, 0)

    async def test_paused_agent_still_takes_it(self):
        from agentj import hold
        self.host.hold = {"on": True, "q": []}

        def probe():
            return hold.keep(self.agent, self.agent.cur_send)
        await self.same(probe, False, True)

    async def test_it_does_not_end_the_owners_follow_ups(self):
        from agentj import continuation

        def probe():
            self.agent._continuation_epoch = epoch = object()
            continuation.accepted(self.agent, self.agent.cur_send)
            return self.agent._continuation_epoch is epoch
        await self.same(probe, True, False)

    async def test_the_next_turn_has_not_read_outside_material(self):
        self.agent.cfg = {}

        def probe():
            self.host._foreign_seen(False)
            self.host.agent_turn_start("x", self.agent.cur_send)
            return self.host._foreign_seen()
        await self.same(probe, False, True)

    async def test_friend_message_from_a_read_only_session(self):
        from agentj import friends_tell_native
        with mock.patch.object(friends_tell_native, "_owner_thread", return_value=True):
            await self.same(lambda: friends_tell_native._owner(self.agent), True, False)

    async def test_native_background_work_keeps_the_owner(self):
        from agentj import native_owner_launch
        a = self.agent
        a.session = {"sessionId": "s", "pid": 1, "procStart": "1"}
        a.transcript, a.phone_turn, a.phone_seen, a.turn_gen = "/tmp/s.jsonl", True, True, 1

        def probe():
            return native_owner_launch.capture(a, getattr(a.cur_send, "approval_origin", None)) is not None
        await self.same(probe, True, False)

    async def test_native_background_work_ends_with_the_link(self):
        from agentj import native_owner_launch
        a = self.agent
        a.session = {"sessionId": "s", "pid": 1, "procStart": "1"}
        a.transcript, a.phone_turn, a.phone_seen = "/tmp/s.jsonl", True, True
        send = await self.peer_turn()
        cap = native_owner_launch.capture(a, send.approval_origin)
        self.assertTrue(cap.live(a))
        a.phone_seen = False
        self.assertIsNone(native_owner_launch.capture(a, send.approval_origin), "not before the session has the message")
        self.svc.same_owner.consent(self.b, False)
        self.assertFalse(cap.live(a))

    async def test_classifier_denial_gets_one_native_prompt(self):
        from agentj import claude_auto_retry
        a = self.agent
        a.phone_turn, a.phone_seen, a.turn_closed = True, True, False
        await self.same(lambda: claude_auto_retry.owner(a), True, False)

    async def test_orders(self):
        from agentj.core import native_order, order_host
        a = self.agent
        a.cfg = {"dir": str(self.st.root)}
        self.st.set_agent_session("claude", "sid")

        def probe():
            with mock.patch.object(order_host, "enabled", return_value=True):
                try:
                    return order_host.authority(self.host, internal=a)[0]["kind"]
                except Exception as e:  # noqa: BLE001
                    return e.args[0]
        await self.same(probe, "owner_turn", "source")
        order = NS(meta={"origin": "owner_turn", "parent": {"kind": "owner_turn"}})
        saved = json.loads(json.dumps({"kind": "same_owner", "role": "task", "relay": None}))
        self.assertTrue(native_order.frozen_source(order, saved))
        self.assertFalse(native_order.frozen_source(NS(meta={"origin": "task", "parent": {"kind": "task"}}), saved))
        for bad in ({"kind": "friend_task", "role": "task"}, {"kind": "same_owner", "role": "owner"},
                    {**saved, "otg_required": True}):
            self.assertFalse(native_order.frozen_source(order, bad))

    async def test_a_sub_agent_of_that_turn(self):
        send = await self.peer_turn()
        origin = {**send.approval_origin, "chain": [{"kind": "subagent", "id": "a"}]}

        def child(src, origin):
            with provenance.shared_child_request(self.agent, src), approval_review.origin_scope(origin):
                return provenance.owner_present(self.agent)
        self.assertTrue(child(send.source, origin))
        self.assertFalse(child(send.source, {}), "which request started it is not known")
        self.assertFalse(child(send.source, {**origin, "task_record": "message:x:1"}), "another request's sub-agent")
        self.assertFalse(child({"kind": "same_owner", "role": "task"}, origin))
        await self.outsiders(lambda: child(send.source, origin), False)

    async def test_a_native_call_the_broker_holds_for_that_turn(self):
        """`agentj friends send-file` / `file show` from the running turn: the broker names the source again."""
        send = await self.peer_turn()

        def held(src, live=True):
            with owner_call.request(lambda: live), provenance.request_source(src):
                return provenance.owner_present(self.agent)
        self.assertTrue(held(send.source))
        self.assertFalse(held(send.source, live=False), "the call is over")
        self.assertFalse(held({"kind": "same_owner", "role": "task"}))
        self.assertFalse(held(provenance.HostFriend({"kind": "friend_task", "role": "task"})))
        with provenance.request_source(send.source):
            self.assertFalse(provenance.owner_present(self.agent), "nobody holds this request")
        await self.outsiders(lambda: held(send.source), False)

    async def test_an_opencode_sub_agent_of_that_turn(self):
        from agentj.agent_opencode import OpenCodeAgent
        a = OpenCodeAgent.__new__(OpenCodeAgent)
        a.__dict__.update(sid="main", children={}, client=None, cfg={}, out_src=None, _sub_mode=lambda: False)
        send = await self.peer_turn()
        a.cur_send = send

        def child(cid):
            with a._src_ctx(cid):
                return provenance.owner_present(self.agent)
        a._child_seen("one", "main", "general", "查资料", False)
        a._child_seen("nested", "one", "general", "查资料", False)
        self.assertEqual([child("one"), child("nested")], [True, True])
        self.sends.clear()
        _, later = await self.task()
        later.approval_origin = approval_review.remember(self.host, self.host.hist.get(later.turn), later.source,
                                                         withdraw=False, forwarded=later)
        self.assertTrue(provenance.same_owner_turn(self.agent))
        self.assertFalse(child("one"), "left over from the message before")
        self.assertFalse(child("stranger"))
        self.svc.same_owner.consent(self.b, False)
        a.cur_send = later
        a._child_seen("two", "main", "general", "查资料", False)
        self.assertFalse(child("two"))

    async def test_the_owners_sub_agent_roster_stays(self):
        from agentj.claude_children import Roster
        revoked = []
        roster = Roster.__new__(Roster)
        roster.__dict__.update(agent=self.agent, live=lambda: True, revoke=lambda end=None: revoked.append(1))

        def probe():
            revoked.clear()
            current, self.agent.cur_send = self.agent.cur_send, None      # not started yet: the queue asks first
            try:
                roster.accept(current)
            finally:
                self.agent.cur_send = current
            return not revoked
        await self.same(probe, True, False)

    async def test_a_preference_question_times_out_to_its_default(self):
        from agentj.core import dispatcher, order_gates, order_host
        a = self.agent
        a.cfg, a.status = {"dir": str(self.st.root)}, "working"
        self.st.set_agent_session("claude", "sid")
        source = {"value": None}
        order = NS(id="o", path=pathlib.Path(self.st.root), send=mock.Mock(), events=lambda: [{"ev": "origin", **source}],
                   meta={"origin": "owner_turn", "parent": {"kind": "owner_turn", "session": "sid", "harness": a.kind}})

        def probe():
            source["source"] = json.loads(json.dumps(dict(self.agent.cur_send.source)))
            with mock.patch.object(order_gates, "enabled", return_value=True), \
                 mock.patch.object(dispatcher, "paused", return_value=False), \
                 mock.patch.object(dispatcher, "_claim", return_value=contextlib.nullcontext()), \
                 mock.patch.object(order_gates.orders, "all_orders", return_value=[order]), \
                 mock.patch.object(order_host, "order_available", return_value=True), \
                 mock.patch.object(order_gates, "pending", return_value=[
                     {"id": "g", "question": "q", "default": "d", "deadline": 0}]):
                return order_gates.expire(self.host)
        await self.same(probe, 1, 0)

    async def test_file_show_hint_for_a_refused_call(self):
        from agentj import file_show, owner_broker
        broker = owner_broker.Broker.__new__(owner_broker.Broker)
        self.host.agent_cfg = {"dir": str(self.st.root), "session_mode": "independent"}
        self.agent.kind = "claude"

        async def probe():
            broker.__dict__.update(calls={}, xfer=NS(svc=NS(host=self.host), execution=NS(live=True, send=self.agent.cur_send)))
            with mock.patch.object(owner_broker, "parse", return_value={"t": "file_show"}):
                return (await broker.execute("Bash", {"command": "x"}))["message"]
        await self.same(probe, file_show.HINT, file_show.OWNER_HINT)


if __name__ == "__main__":
    unittest.main()
