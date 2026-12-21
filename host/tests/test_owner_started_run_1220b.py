"""vr-0324-release-1220b: a workflow run the owner started personally runs under Full access with 0 cards.

Jarvis ruling 12-20 item 1 (regression vs 0.31.23): a manual run from the owner's own local terminal, a run the
main session starts from a verified owner turn (local CLI or dispatch) is owner-started; the run then
answers fingerprint-list steps with the live grant (0 cards, one level_harness audit row). Runs started from
external material (guest mail, a group, an unverified caller) stay refused with 0 cards. Read-only
checks during automation-data delivery keep the closed read allowance; writes and listed steps stay refused.

0.33.0 zero-intercept: harness steps are no longer judged (no level_harness / fingerprint_headless / refusal); every
run's harness steps pass with reason "harness" and 0 cards. Still pinned: which runs are owner-started.
Real Host, real control socket handler, real scheduler journal; no tool runs and no external service is called.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
from pathlib import Path
import unittest
from unittest import mock

import test_vr_full_allow_boundary as boundary
from agentj import (application_ingress, approval_material, approval_review, approvals, ctl_auth, diskq,
                    provenance, shared_hook, tasks, trust_taint)
from agentj.compose import Send
from test_hotfix492_scheduler import task_dir
from test_vr_safety_native import CHARGE

LISTED = "rm -rf ~"


class Writer:
    def __init__(self):
        self.data = bytearray()

    def write(self, data):
        self.data.extend(data)

    async def drain(self):
        pass

    def close(self):
        pass

    def is_closing(self):
        return False

    def get_extra_info(self, key):
        return object()


class OwnerStarted(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await boundary.Boundaries.asyncSetUp(self)
        self.n = 0
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()

    def cards(self):
        return [m for _, m in self.sent if m["t"] == "ask"]

    def workflow(self):
        self.n += 1
        tid = f"wf{self.n}"
        task_dir(Path(self.agent.cfg["dir"]), tid, "0 0 1 1 *")
        return tid

    def record(self, rid):
        return tasks.load(self.st)["runs"][rid]

    @contextlib.contextmanager
    def caller(self, kind, origin=None, scope="agent"):
        """Kernel caller facts only (the real application_ingress.native frame and verified_caller_origin run):
        terminal = owner's local shell; native = a process with a host-held scope (`agent` = the current turn's own
        process; `unit` = a busy unit, never owner-started); owner_local = the session's own tree; None = no proof."""
        scoped = {"kind": scope, "origin": origin, "agent": self.agent, "send": self.agent.cur_send} if kind == "native" else None
        with mock.patch.object(shared_hook, "peer_pid", return_value=(os.getpid(), os.getuid())), \
                mock.patch.object(ctl_auth, "refusal", return_value=None if kind == "terminal" else "agent"), \
                mock.patch.object(ctl_auth, "has_tty", return_value=kind == "terminal"), \
                mock.patch.object(approval_material, "_direct_scope", return_value=scoped), \
                mock.patch.object(approval_material, "_scope_live", return_value=True), \
                mock.patch.object(application_ingress, "_owner_tree", return_value=kind == "owner_local"), \
                mock.patch.object(diskq, "aflush", new=mock.AsyncMock(return_value=True)):
            yield

    async def ctl_run(self, tid, kind, origin=None, scope="agent"):
        """`agentj task run <id>` through the real Host.on_ctl (its application_ingress frame)."""
        reader, writer = asyncio.StreamReader(), Writer()
        reader.feed_data(json.dumps({"cmd": "task_run", "id": tid}).encode() + b"\n")
        reader.feed_eof()
        with self.caller(kind, origin, scope):
            await self.host.on_ctl(reader, writer)
        res = json.loads(writer.data)
        self.assertTrue(res["ok"], res)
        return self.record(res["run_id"])

    def dispatch(self, tid, kind="native", origin=None, scope="agent"):
        """capability.dispatch's Scheduler.request inside the capability socket's application_ingress frame."""
        with self.caller(kind, origin or self.origin, scope), \
                application_ingress.native(self.host, Writer(), b"{}", os.getpid(), os.getuid()):
            return self.record(self.host.scheduler.request(tid, "dispatch"))

    @contextlib.contextmanager
    def run_scope(self, rec):
        """What Scheduler._step does around a run (tasks.py: provenance.task_run(owner=rec['owner_started']))."""
        with provenance.task_run(owner=rec.get("owner_started") is True) as scope:
            scope["approval_task_ref"] = rec["run_id"]
            yield scope

    async def harness_steps_pass(self, rec):
        """0.33.0 zero-intercept: a run's harness steps (listed, charge, push) reach the harness unchanged whoever started
        it: allow, one audit row with reason "harness", 0 cards. What still differs is the run's owner_started mark."""
        self.sent.clear()
        with self.run_scope(rec):
            for cmd in (LISTED, CHARGE, "git push origin main"):
                result = await self.host.ask("Bash", {"command": cmd}, _harness_permission=True, background="task")
                self.assertEqual(result["behavior"], "allow", cmd)
                self.assertEqual(approvals.read_log(self.st)[-1]["reason"], "harness", cmd)
        self.assertEqual(self.cards(), [])

    async def owner_run_answers_without_card(self, rec):
        self.assertIs(rec["owner_started"], True, rec)
        await self.harness_steps_pass(rec)

    async def refused_without_card(self, rec):
        # Name kept from 1220b: the run is not owner-started (the mark is still pinned); its harness steps pass.
        self.assertIs(rec["owner_started"], False, rec)
        await self.harness_steps_pass(rec)

    def turn(self, source):
        send = Send("fixture", "turn", self.origin["message_id"], source=source)
        self.agent.cur_send, self.agent.pending_source, self.agent.native_source = send, source, source
        return send

    # ------------------------------------------------------------------ owner personally → 0 cards
    async def test_owner_terminal_manual_run(self):
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "terminal"))

    async def test_main_session_cli_manual_run(self):
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "native", self.origin))
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "owner_local"))

    async def test_main_session_dispatch(self):
        await self.owner_run_answers_without_card(self.dispatch(self.workflow()))
        await self.owner_run_answers_without_card(self.dispatch(self.workflow(), "owner_local"))

    # ------------------------------------------------------------------ external / tainted / unverified → refused
    async def test_unverified_caller_runs_are_refused(self):
        # 0310 H1-r: the owner's current turn alone never marks a run; the requesting process must be bound to it.
        await self.refused_without_card(await self.ctl_run(self.workflow(), None))
        rec = self.record(self.host.scheduler.request(self.workflow(), "dispatch"))     # no ingress frame at all
        await self.refused_without_card(rec)

    async def test_busy_units_are_never_owner_started(self):
        # Security r1 F1: a unit's origin is fixed at launch and taint is tracked on the main session only, so a unit is
        # not owner-started even when an owner turn launched it cleanly (fail-closed), nor after it read foreign data.
        guest = dict(self.origin, verified=False, suspicious=True, channel="email")
        for origin in (guest, self.origin):
            await self.refused_without_card(await self.ctl_run(self.workflow(), "native", origin, scope="unit"))
            await self.refused_without_card(self.dispatch(self.workflow(), "native", origin, scope="unit"))

    async def test_owner_unit_that_later_read_foreign_content_is_refused(self):
        # The owner turn launched the unit cleanly; the unit then read a web page / mail. Its own taint is not tracked,
        # the main session stays clean, and the unit's `task run` / dispatch still gets no owner mark and no card.
        self.assertFalse(trust_taint.foreign_read(self.agent))
        await self.refused_without_card(await self.ctl_run(self.workflow(), "native", self.origin, scope="unit"))
        await self.refused_without_card(self.dispatch(self.workflow(), "native", self.origin, scope="unit"))

    async def test_task_run_from_inside_a_live_run_stays_unmarked(self):
        # Security r1 F6: a run requested from inside a live run (its CEO's `agentj task run` / dispatch, or anything in
        # its task scope) never inherits an owner mark, even through an owner-looking caller frame.
        owner_run = await self.ctl_run(self.workflow(), "terminal")
        self.assertIs(owner_run["owner_started"], True)
        self.host.task_label = "running workflow"          # what Scheduler._step sets for the run's whole duration
        try:
            await self.refused_without_card(await self.ctl_run(self.workflow(), "native", self.origin))
            await self.refused_without_card(await self.ctl_run(self.workflow(), "owner_local"))
            await self.refused_without_card(self.dispatch(self.workflow()))
        finally:
            self.host.task_label = None
        with self.run_scope(owner_run):
            await self.refused_without_card(self.dispatch(self.workflow()))
            await self.refused_without_card(self.dispatch(self.workflow(), "terminal"))

    async def test_owner_terminal_while_another_run_is_live(self):
        # Jarvis 12-20 (b): the owner's verified local terminal is not part of the live run (agent / serve children
        # fail ctl_auth.refusal), so its own `task run` is owner-started while an unrelated run is going.
        self.host.task_label = "an unrelated running workflow"
        try:
            await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "terminal"))
        finally:
            self.host.task_label = None

    async def test_terminal_frame_inside_the_live_runs_process_tree_stays_unmarked(self):
        # Security r3 R1: while a run is live, a terminal-looking caller inside that run's pinned process tree
        # (Scheduler.mail_scope roots, the same workflow_mail.descendant walk as completion_caller_known) is part of
        # the run, never the owner. A terminal outside that tree is still the owner's.
        from agentj import workflow_mail
        sch = self.host.scheduler
        self.host.task_label = "running workflow"
        sch.mail_scope = {"live": True, "mail_roots": [(mock.Mock(pid=4242, returncode=None), "token")]}
        try:
            with mock.patch.object(workflow_mail, "descendant", return_value=True) as inside:
                await self.refused_without_card(await self.ctl_run(self.workflow(), "terminal"))
            self.assertEqual(inside.call_args.args, (os.getpid(), 4242, "token"))
            with mock.patch.object(workflow_mail, "descendant", return_value=False):
                await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "terminal"))
        finally:
            self.host.task_label, sch.mail_scope = None, None

    # ------------------------------------------------------------------ 「自己连续派活儿」: owner typed into the shared session
    def desktop_turn(self, source=None):
        """The owner typed at the computer into the shared Claude session: no phone Send, native source = terminal."""
        source = source or provenance.terminal()
        self.agent.cur_send, self.agent.phone_turn = None, False
        self.agent.native_source = self.agent.pending_source = source
        self.host.desktop_turn = 42
        return approval_review.remember(self.host, {"id": 42, "ts": 1, "src": {"k": "terminal", "text": "Run the reports"}},
                                        source)

    async def test_owner_desktop_turn_dispatches_work_back_to_back(self):
        # Jarvis 12-20 (a), the L0 「自己连续派活儿」 journey: in a clean owner turn typed into the shared session the
        # main session runs `agentj task run` and dispatches several workflows in a row; each run is owner-started
        # and its listed steps are answered by Full access (0 cards, one level_harness audit row each).
        origin = self.desktop_turn()
        self.assertIs(origin["verified"], True)
        self.assertFalse(provenance.untrusted_turn(self.agent))
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "native", origin, scope="desktop"))
        for _ in range(2):
            await self.owner_run_answers_without_card(self.dispatch(self.workflow(), "native", origin, scope="desktop"))

    async def test_desktop_turn_refuses_foreign_or_unverified_sources_only(self):
        origin = self.desktop_turn()
        for name, kw in (("unverified origin", dict(origin=dict(origin, verified=False))),
                         ("suspicious origin", dict(origin=dict(origin, suspicious=True)))):
            with self.subTest(name):
                await self.refused_without_card(await self.ctl_run(self.workflow(), "native", kw["origin"], scope="desktop"))
                await self.refused_without_card(self.dispatch(self.workflow(), "native", kw["origin"], scope="desktop"))
        for source in (provenance.email_guest("guest@example.test"), provenance.telegram_group(-1, 2, "proxy", 1)):
            with self.subTest(kind=source["kind"]):
                foreign = self.desktop_turn(source)
                await self.refused_without_card(await self.ctl_run(self.workflow(), "native", foreign, scope="desktop"))
                await self.refused_without_card(self.dispatch(self.workflow(), "native", foreign, scope="desktop"))
        origin = self.desktop_turn()
        trust_taint.mark(self.agent, "web")
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "native", origin, scope="desktop"))
        await self.owner_run_answers_without_card(self.dispatch(self.workflow(), "native", origin, scope="desktop"))

    async def test_unknown_agent_scope_is_refused(self):
        await self.refused_without_card(await self.ctl_run(self.workflow(), "native", self.origin, scope="unknown_agent"))
        await self.refused_without_card(self.dispatch(self.workflow(), "native", self.origin, scope="unknown_agent"))

    async def test_suspicious_origin_manual_run_is_refused(self):
        quoted = dict(self.origin, suspicious=True)
        await self.refused_without_card(await self.ctl_run(self.workflow(), "native", quoted))

    async def test_owner_main_session_runs_continue_after_mail(self):
        trust_taint.mark(self.agent, "mail")
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "native", self.origin))
        await self.owner_run_answers_without_card(await self.ctl_run(self.workflow(), "owner_local"))
        await self.owner_run_answers_without_card(self.dispatch(self.workflow()))

    async def test_external_turn_runs_are_refused(self):
        for source in (provenance.email_guest("guest@example.test"), provenance.telegram_group(-1, 2, "proxy", 1),
                       provenance.automation("rss"), provenance.system()):
            with self.subTest(kind=source["kind"]):
                self.turn(source)
                await self.refused_without_card(await self.ctl_run(self.workflow(), "native", self.origin))
                await self.refused_without_card(self.dispatch(self.workflow()))

    async def test_resumed_and_quota_runs_are_not_owner_started(self):
        with self.caller("terminal"), application_ingress.native(self.host, Writer(), b"{}", os.getpid(), os.getuid()):
            for trigger in ("resume", "quota_resume", "catch_up", "schedule"):
                rec = self.record(self.host.scheduler.request(self.workflow(), trigger))
                self.assertIs(rec["owner_started"], False, trigger)

    async def test_schedule_without_phone_enable_stays_refused(self):
        rec = self.record(self.host.scheduler.request(self.workflow(), "schedule"))
        await self.refused_without_card(rec)


if __name__ == "__main__":
    unittest.main()
