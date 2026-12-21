"""Host-held native schedules and old shared completion receipts. No external requests."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from agentj import approval_level, approvals, background_done, provenance, shared, trust_taint
import test_p551_confirm_levels as fixtures
import test_0380_background_done as completion


# 0.33.0 security r2 MEDIUM-3 (shared_dialog.hook_answer): a turn the tunnel is not carrying in an attached desktop session
# (here the desktop's own schedule firing) gets no answer from Agent J — the hook output is empty and the desktop
# terminal's own prompt decides. The schedule label stays on the audit row.
TERMINAL = None


class Scheduled(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = fixtures.Base()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        h = self.h = self.f.host
        a = self.a = h.agent = shared.SharedClaudeAgent(h, dict(h.agent_cfg))
        self.sid = str(uuid.uuid4())
        a.session = {"sessionId": self.sid, "cwd": a.cfg["dir"], "pid": os.getpid(), "procStart": "fixture"}
        a.transcript = Path(self.f.tmp.name) / "transcript.jsonl"
        a.transcript.touch()
        a.hook_token = uuid.uuid4().hex
        a.submit = lambda send: setattr(a, "cur_send", send)
        a.phone_turn = a.phone_seen = True
        await h._app(self.f.s, {"t": "msg", "text": "Check Drive and Gmail every hour"})
        self.prompt = "Check Drive and Gmail"
        self.task = "205c5723"

    def authenticated(self, event):
        event = {"_agentj_peer": 123, "_agentj_chain": [123, os.getpid()],
                 "_agentj_token": self.a.hook_token, **event}
        self.assertTrue(self.a.authentic(event))
        for key in ("_agentj_peer", "_agentj_token", "_agentj_chain"):
            event.pop(key)
        return event

    def create(self, *, tool="CronCreate", altered=False, failed=False, main=True):
        a = self.a
        event = {"session_id": self.sid, "tool_use_id": "call", "tool_name": tool,
                 "tool_input": {"prompt": self.prompt, "recurring": True},
                 "_agentj_chain": [123, os.getpid()] if main else [123, 234, 345, os.getpid()]}
        a._note_background("PreToolUse", self.authenticated({**event, "hook_event_name": "PreToolUse"}))
        if altered:
            event["tool_input"] = {"prompt": "another job"}
        name = "PostToolUseFailure" if failed else "PostToolUse"
        a._note_background(name, self.authenticated({**event, "hook_event_name": name, "tool_response": {"id": self.task}}))
        with patch.object(a, "read_transcript"):
            a._finish_stop("Scheduled")
        a.cur_send = None
        a.phone_turn = a.phone_seen = False

    def fire(self, **updates):
        a = self.a
        item = {"type": "user", "uuid": str(uuid.uuid4()), "sessionId": self.sid, "turnOrigin": "scheduled",
                "scheduledTaskId": self.task, "isMeta": True, "promptId": "tick",
                "message": {"role": "user", "content": self.prompt}, **updates}
        with a.transcript.open("a") as f:
            f.write(json.dumps(item) + "\n")
        with patch.object(shared, "claude_sessions", return_value=[a.session]):
            a.read_transcript()

    async def ask(self, tool="mcp__claude_ai_Google_Drive__list_files", inp=None, **extra):
        event = self.authenticated({"hook_event_name": "PermissionRequest", "session_id": self.sid,
             "prompt_id": "tick", "_agentj_chain": [123, os.getpid()], "tool_name": tool, "tool_input": inp or {}, **extra})
        decision = await self.a.hook_event(event)
        self.assertFalse(self.f.cards())
        if decision == {}:
            return TERMINAL
        return decision["hookSpecificOutput"]["decision"]["behavior"]

    async def check_reads(self):
        # 0.33.0 zero-intercept tunnel: the host-held schedule still labels the turn `system`, but the label is the audit
        # trail only — every scheduled call (reads, sends, other connectors, other prompts) is left to the harness's own
        # terminal prompt (not a tunnel turn), never a card.
        self.assertEqual(provenance.unattended_turn(self.a), "system")
        self.assertEqual(await self.ask(), TERMINAL)
        self.assertEqual(await self.ask("mcp__claude_ai_Gmail__search_threads", {"query": "is:unread"}), TERMINAL)
        self.assertEqual(await self.ask("mcp__claude_ai_Gmail__send_email"), TERMINAL)
        self.assertEqual(await self.ask("mcp__other__list_files"), TERMINAL)
        self.assertEqual(await self.ask(inp={"command": "write"}), TERMINAL)
        self.assertEqual(await self.ask(prompt_id="different"), TERMINAL)
        self.assertEqual(await self.ask(agent_id="child"), TERMINAL)
        row = approvals.read_log(self.h.st)[-1]
        self.assertEqual((row["source"], row["reason"]), ("unknown", "harness"))
        self.assertEqual(await self.ask(_agentj_chain=[123, 456, 789, os.getpid()]), TERMINAL)
        trust_taint.mark(self.a, "mcp")
        self.assertEqual(await self.ask(), TERMINAL)
        self.assertEqual(await self.ask("mcp__claude_ai_Gmail__send_email"), TERMINAL)

    async def test_owner_cron(self):
        self.create()
        self.fire()
        await self.check_reads()

    async def test_owner_cron_safe(self):
        self.h.preferences = {**self.h.preferences, "approval": {"level": "safe"}}
        self.create()
        self.fire(origin={"kind": "scheduled"}, message={"role": "user", "content": [{"type": "text", "text": self.prompt}]})
        await self.check_reads()

    async def test_late_revocation(self):
        self.create()
        self.fire()
        async def expire(agent, event, answer, receipt, withdraw):
            self.assertEqual(answer["behavior"], "allow")
            self.h._pairing_epoch = object()
            return answer
        with patch("agentj.shared_dialog.hook_answer", expire):
            self.assertEqual(await self.ask(), "deny")

    async def test_owner_loop_full(self):
        await asyncio.to_thread(self.f.harness)
        self.assertEqual(approval_level.level(self.h.preferences, self.h.st), "harness")
        self.create(tool="ScheduleWakeup")
        self.fire()
        await self.check_reads()

    async def test_delete(self):
        self.create()
        self.a._note_background("PreToolUse", self.authenticated({"hook_event_name": "PreToolUse",
           "tool_name": "CronDelete", "tool_use_id": "remove", "session_id": self.sid, "tool_input": {"id": self.task}}))
        self.fire()
        self.assertNotEqual(provenance.unattended_turn(self.a), "system")   # not armed: no scheduled label
        self.assertEqual(await self.ask(), TERMINAL)                       # 0.33.0: the label is audit only

    async def test_one_shot_cannot_repeat(self):
        self.create(tool="ScheduleWakeup")
        self.fire()
        self.assertEqual(await self.ask(), TERMINAL)
        with patch.object(self.a, "read_transcript"):
            self.a._finish_stop("Read once")
        self.fire(promptId="replay")
        self.assertNotEqual(provenance.unattended_turn(self.a), "system")   # a one-shot does not label the replay
        self.assertEqual(await self.ask(prompt_id="replay"), TERMINAL)      # 0.33.0: the label is audit only

    async def test_bad_evidence(self):
        self.create()
        for change in ({"scheduledTaskId": "unknown"}, {"message": {"content": "altered"}},
                       {"sessionId": "other"}, {"synthetic": True}, {"origin": {"kind": "peer"}}):
            with self.subTest(change=change):
                self.fire(**change)
                self.assertNotEqual(provenance.unattended_turn(self.a), "system")
                self.assertEqual(await self.ask(), TERMINAL)       # 0.33.0: label only
                row = approvals.read_log(self.h.st)[-1]
                self.assertEqual(row["reason"], "harness")
                if "origin" in change:
                    self.assertEqual(row["source"], "unknown")

    async def test_changed_input(self):
        self.create(altered=True)
        self.fire()
        self.assertNotEqual(provenance.unattended_turn(self.a), "system")   # not armed: no scheduled label
        self.assertEqual(await self.ask(), TERMINAL)                       # 0.33.0: the label is audit only

    async def test_no_main_process(self):
        self.create(main=False)
        self.fire()
        self.assertNotEqual(provenance.unattended_turn(self.a), "system")   # not armed: no scheduled label
        self.assertEqual(await self.ask(), TERMINAL)                       # 0.33.0: the label is audit only

    async def test_failure(self):
        self.create(failed=True)
        self.fire()
        self.assertNotEqual(provenance.unattended_turn(self.a), "system")   # not armed: no scheduled label
        self.assertEqual(await self.ask(), TERMINAL)                       # 0.33.0: the label is audit only

    async def test_external_cannot_arm(self):
        self.a.cur_send.source = provenance.automation("fixture")
        self.create()
        self.fire()
        self.assertNotEqual(provenance.unattended_turn(self.a), "system")   # not armed: no scheduled label
        self.assertEqual(await self.ask(), TERMINAL)                       # 0.33.0: the label is audit only


class Settled(unittest.TestCase):
    def setUp(self):
        f = self.f = completion.Completion()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.key = "shared-claude:session:oldtask"
        self.job = dict(key=self.key, native=True, harness="claude", since=int(time.time())-100,
                        generation="a"*32, foreign=True, label="stopped task")

    def test_reconciled_native_completion_suppresses_old_unknown_over_restart(self):
        h = self.f.h
        h.busy.finish(self.job, outcome="completed", end_reason="stop_hook", ended=time.time()-80)
        n = h.background_done
        n.collect()
        rid, = n.pending
        n.recovery.capture(rid, n.pending[rid], snapshot=False)
        n.recovery.native_done([self.key])
        n = self.f.restart()
        self.assertEqual(n.recovery.rows[rid]["state"], "reconciled")
        self.assertIsNone(n.tick())
        self.assertFalse(self.f.restart().pending)
        h.busy.finish({**self.job, "generation": "b"*32, "since": int(time.time())}, exit_code=7)
        self.assertIsNotNone(n.tick(now=time.time()+61), "a new launch is independent")
