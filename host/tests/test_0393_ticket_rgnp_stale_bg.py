"""0393 (support ticket st_RGnP, 0.30.87 macOS, Claude Code): a background sub-agent dispatched in a heartbeat turn was
refused at its first step by the host's source check and ended 8 s later; the phone's 「后台」 list still showed it as
running more than an hour later, while `agentj busy list --json` (run by the Agent) said 0 tasks.

Root causes, reproduced against a real Claude Code 2.1.323 stream (shapes below are copied from it, values synthetic):
- Claude Code now writes "…including the agentId below…\\nagentId: <id>" into an async launch's tool_result. The old
  `agentId\\W{0,4}(…)` read the word "below" as the id and rekeyed the entry to `own:task:below` — a ghost no end event
  ever names, kept "running" until the 3 h TEMP_TTL. The real `own:task:<id>` (task_started) ended normally.
- Inside the Agent's fence serve's control socket is hidden, so the Agent's `agentj busy list` fell back to the
  command-line registrations only (complete=false) and printed a bare "0" — it never saw what the phone sees.
- The heartbeat's trashbin line told the main thread to dispatch a subagent; a subagent started from a heartbeat is typed
  host_read (read-only closed list) and `agentj trash …` is refused for it — the hint could never be carried out.

Fixed and pinned here:
- the structured tool_use_result.agentId wins; the text fallback needs a real "agentId:" pair; a launch whose task
  task_started already listed merges into it (one entry, one finished record);
- every native end (task_updated / task_notification, stream or transcript) also closes an entry still keyed by its
  tool_use id; Claude's own background_tasks_changed list reconciles background entries: one it stops listing for
  RECONCILE_AFTER seconds is removed silently (a foreground sub-agent is never judged by that list);
- `busy list` says when it could not reach serve (JSON partial=serve_unreachable);
- the trashbin heartbeat line asks the main thread to do it in that turn and says why a subagent cannot; no heartbeat
  line asks for a subagent (point 4 of the ticket).
Run (in host/tests): TMPDIR=~/.cache/… ../.venv/bin/python -m unittest test_0393_ticket_rgnp_stale_bg
"""
import _hermetic  # noqa: F401,I001
import contextlib
import inspect
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentj import busy  # noqa: E402

AID = "a25ccc68ce8761b45"
TU = "toolu_01SyntheticLaunch0393"
# Claude Code 2.1.323's async launch text (verbatim shape; the id is synthetic)
LAUNCH_TEXT = ("Async agent launched successfully. (This tool result is internal metadata — never quote or paste any "
               "part of it, including the agentId below, into a user-facing reply.)\nagentId: " + AID +
               " (internal ID - do not mention to user. Use SendMessage with to: '" + AID + "' to continue this agent.)")
LAUNCH_RESULT = {"isAsync": True, "status": "async_launched", "agentId": AID, "description": "复核回收站 114 项"}


def launch_use():
    return {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "id": TU, "name": "Agent", "input": {"description": "复核回收站 114 项", "prompt": "x",
                                                               "run_in_background": True, "subagent_type": "general-purpose"}}]}}


def launch_result(structured=True, text=LAUNCH_TEXT):
    ev = {"type": "user", "parent_tool_use_id": None,
          "message": {"content": [{"tool_use_id": TU, "type": "tool_result", "content": [{"type": "text", "text": text}]}]}}
    if structured:
        ev["tool_use_result"] = dict(LAUNCH_RESULT)
    return ev


def task_started(backgrounded=True):
    return {"type": "system", "subtype": "task_started", "task_id": AID, "tool_use_id": TU, "task_type": "local_agent",
            "description": "复核回收站 114 项", "subagent_type": "general-purpose", "is_backgrounded": backgrounded}


def live(*ids):
    return {"type": "system", "subtype": "background_tasks_changed",
            "tasks": [{"task_id": i, "task_type": "local_agent", "description": "x"} for i in ids]}


def child_denied():           # the sub-agent's first tool call, refused by a PreToolUse hook
    return {"type": "user", "parent_tool_use_id": TU, "agent_id": AID,
            "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_child", "is_error": True,
                                     "content": "PreToolUse:Bash hook error: refused by the host's source check"}]}}


def updated(status="completed"):
    return {"type": "system", "subtype": "task_updated", "task_id": AID, "patch": {"status": status}}


def notification(status="completed", task_id=AID):
    return {"type": "system", "subtype": "task_notification", "task_id": task_id, "tool_use_id": TU, "status": status}


class StreamLaunch(unittest.TestCase):
    """The owned Claude session (stream-json), event order exactly as Claude Code 2.1.323 sent it."""

    def setUp(self):
        self.b = busy.Board(None)

    def feed(self, *evs):
        for ev in evs:
            self.b.stream_event(ev, "own")

    def test_customer_sequence_leaves_no_ghost(self):
        self.feed(launch_use(), live(AID), task_started())
        self.assertEqual(list(self.b.mem), [f"own:task:{AID}"])          # QA: never two robots for one launch
        self.feed(launch_result())
        self.assertEqual(list(self.b.mem), [f"own:task:{AID}"])          # one entry, not a second "own:task:below"
        self.assertNotIn("own:task:below", self.b.mem)
        self.feed(child_denied())
        self.feed(updated(), notification(), live())
        self.assertEqual(self.b.mem, {})
        self.assertEqual([(f["key"], f.get("outcome")) for f in self.b.finished], [(f"own:task:{AID}", "completed")])
        self.assertEqual([v for v in self.b.items()], [])

    def test_text_only_launch_reads_the_real_id(self):
        # no structured result (older stream / transcript replay): the text fallback must skip "agentId below"
        self.feed(launch_use(), launch_result(structured=False))
        self.assertEqual(list(self.b.mem), [f"own:task:{AID}"])
        self.feed(task_started())                                         # listed later: still one entry
        self.assertEqual(list(self.b.mem), [f"own:task:{AID}"])
        self.feed(notification())
        self.assertEqual(self.b.mem, {})

    def test_launch_id_parser(self):
        self.assertEqual(busy.launched_agent(None, LAUNCH_TEXT), (True, AID))
        self.assertEqual(busy.launched_agent(None, json.dumps([{"type": "text", "text": LAUNCH_TEXT}])), (True, AID))
        self.assertEqual(busy.launched_agent(None, json.dumps({"status": "async_launched", "agentId": "abc123"})),
                         (True, "abc123"))
        self.assertEqual(busy.launched_agent(None, "Async agent launched; see the agentId below"), (True, None))
        self.assertEqual(busy.launched_agent(None, "an ordinary result"), (False, None))
        self.assertEqual(busy.launched_agent(LAUNCH_RESULT, "whatever"), (True, AID))
        self.assertEqual(busy.launched_agent({"isAsync": True, "agentId": "bad id!"}, "plain"), (False, None))

    def test_unreadable_id_still_ends_by_tool_use_id(self):
        self.feed(launch_use(), launch_result(structured=False, text="Async agent launched successfully. agentId below"))
        self.assertEqual(list(self.b.mem), [f"own:tu:{TU}"])
        self.feed(notification())                                         # carries tool_use_id
        self.assertEqual(self.b.mem, {})
        self.assertEqual([f.get("end_reason") for f in self.b.finished], ["task_notification"])

    def test_every_end_status_clears(self):
        for status in ("completed", "failed", "killed", "stopped", "error"):
            with self.subTest(status=status):
                b = busy.Board(None)
                for ev in (launch_use(), task_started(), launch_result(), notification(status)):
                    b.stream_event(ev, "own")
                self.assertEqual(b.mem, {})


class LiveListReconcile(unittest.TestCase):
    """Claude's own live-task list (background_tasks_changed) is the reconciliation source."""

    def test_absent_background_entry_is_removed_after_grace_silently(self):
        b = busy.Board(None)
        now = 1_000_000.0
        b.start("own:task:below", None, label="ghost", session="own")     # a pre-fix ghost / any lost end
        b.mem["own:task:below"]["bg_task"] = True
        b.live_tasks("own", set(), now=now)
        self.assertEqual(b.mem["own:task:below"]["absent_at"], now)
        b.items(now=now + busy.RECONCILE_AFTER - 1)
        self.assertIn("own:task:below", b.mem)                            # not before the grace period
        b.items(now=now + busy.RECONCILE_AFTER)
        self.assertNotIn("own:task:below", b.mem)
        self.assertEqual(list(b.finished), [])                            # silent: Claude already told its main thread

    def test_listed_again_cancels_the_removal(self):
        b = busy.Board(None)
        b.start(f"own:task:{AID}", None, label="x", session="own")
        b.mem[f"own:task:{AID}"]["bg_task"] = True
        b.live_tasks("own", set(), now=100.0)
        b.live_tasks("own", {AID}, now=110.0)
        b.items(now=100.0 + busy.RECONCILE_AFTER + 5)
        self.assertIn(f"own:task:{AID}", b.mem)

    def test_foreground_subagent_is_never_judged_by_the_list(self):
        b = busy.Board(None)
        for ev in (launch_use(), task_started(backgrounded=False)):
            b.stream_event(ev, "own")
        b.stream_event(live(), "own")
        b.items(now=time.time() + busy.RECONCILE_AFTER + 60)
        self.assertEqual(set(b.mem), {f"own:tu:{TU}", f"own:task:{AID}"})
        self.assertFalse(any(v.get("absent_at") for v in b.mem.values()))

    def test_other_scope_untouched(self):
        b = busy.Board(None)
        b.start("shared-claude:s1:x1", None, label="x", session="shared-claude:s1")
        b.mem["shared-claude:s1:x1"]["bg_task"] = True
        b.live_tasks("own", set(), now=1.0)
        self.assertNotIn("absent_at", b.mem["shared-claude:s1:x1"])


class TranscriptReconcile(unittest.TestCase):
    """serve's 10 s transcript pass (reconcile_claude) — the same lines Claude Code 2.1.323 writes."""

    def test_launch_and_notification_from_the_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "session.jsonl"
            b = busy.Board(None)
            b.stream_event(launch_use(), "own")
            lines = [{"type": "user", "toolUseResult": dict(LAUNCH_RESULT),
                      "message": {"content": [{"tool_use_id": TU, "type": "tool_result",
                                               "content": [{"type": "text", "text": LAUNCH_TEXT}]}]}}]
            path.write_text("".join(json.dumps(x) + "\n" for x in lines))
            b.reconcile_claude("own", str(path))
            self.assertEqual(list(b.mem), [f"own:task:{AID}"])
            note = ("<task-notification>\n<task-id>" + AID + "</task-id>\n<tool-use-id>" + TU + "</tool-use-id>\n"
                    "<status>completed</status>\n<summary>Agent finished</summary>\n</task-notification>")
            lines.append({"type": "user", "origin": {"kind": "task-notification"}, "turnOrigin": "task_notification",
                          "timestamp": "2026-12-03T11:28:14Z", "message": {"role": "user", "content": note}})
            path.write_text("".join(json.dumps(x) + "\n" for x in lines))
            b.reconcile_claude("own", str(path))
            self.assertEqual(b.mem, {})

    def test_notification_closes_an_entry_still_keyed_by_tool_use(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "session.jsonl"
            b = busy.Board(None)
            b.stream_event(launch_use(), "own")
            b.stream_event(launch_result(structured=False, text="Async agent launched. agentId below"), "own")
            self.assertEqual(list(b.mem), [f"own:tu:{TU}"])
            note = ("<task-notification>\n<task-id>" + AID + "</task-id>\n<tool-use-id>" + TU + "</tool-use-id>\n"
                    "<status>completed</status>\n</task-notification>")
            path.write_text(json.dumps({"type": "user", "origin": {"kind": "task-notification"},
                                        "turnOrigin": "task_notification", "timestamp": "2026-12-03T11:28:14Z",
                                        "message": {"role": "user", "content": note}}) + "\n")
            b.reconcile_claude("own", str(path))
            self.assertEqual(b.mem, {})


class SharedHooks(unittest.TestCase):
    """Shared Claude sessions (hooks): the same denial sequence as captured from 2.1.323 still clears."""

    def test_denied_background_subagent_clears(self):
        b, sid = busy.Board(None), "s-0393"
        evs = [{"hook_event_name": "UserPromptSubmit", "session_id": sid},
               {"hook_event_name": "PreToolUse", "session_id": sid, "tool_name": "Agent", "tool_use_id": TU,
                "tool_input": {"description": "复核回收站 114 项", "subagent_type": "general-purpose", "run_in_background": True}},
               {"hook_event_name": "SubagentStart", "session_id": sid, "agent_id": AID, "agent_type": "general-purpose"},
               {"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": "Agent", "tool_response": dict(LAUNCH_RESULT),
                "tool_input": {"description": "复核回收站 114 项", "subagent_type": "general-purpose"}},
               {"hook_event_name": "PreToolUse", "session_id": sid, "agent_id": AID, "agent_type": "general-purpose",
                "tool_name": "Bash", "tool_input": {"command": "agentj trash review --json"}},
               {"hook_event_name": "Stop", "session_id": sid, "last_assistant_message": "launched",
                "background_tasks": [{"id": AID, "type": "subagent", "status": "running", "description": "x"}]}]
        for ev in evs:
            b.hook_event(ev, scope="shared-claude")
        self.assertEqual(list(b.mem), [f"shared-claude:{sid}:{AID}"])
        b.hook_event({"hook_event_name": "SubagentStop", "session_id": sid, "agent_id": AID, "agent_type": "general-purpose",
                      "background_tasks": [{"id": AID, "type": "subagent", "status": "running"}]}, scope="shared-claude")
        self.assertEqual(b.mem, {})

    def test_lost_subagent_stop_cleared_by_next_stop(self):
        b, sid = busy.Board(None), "s-0393b"
        b.hook_event({"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": "Agent",
                      "tool_response": dict(LAUNCH_RESULT), "tool_input": {"description": "x"}}, scope="shared-claude")
        self.assertEqual(len(b.mem), 1)
        b.hook_event({"hook_event_name": "Stop", "session_id": sid, "last_assistant_message": "finished",
                      "background_tasks": []}, scope="shared-claude")
        self.assertEqual(b.mem, {})


class BusyListOutsideServe(unittest.TestCase):
    """`agentj busy list` from inside the fence (no control socket) must say it is not the phone's list."""

    def run_list(self, as_json):
        args = types.SimpleNamespace(busy_cmd="list", json=as_json, no_units=True, root=None)
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, mock.patch("agentj.cli._ctl_quiet", return_value=None), \
                mock.patch.object(busy, "_root", return_value=pathlib.Path(d)), contextlib.redirect_stdout(out):
            busy.cmd_busy(args)
        return out.getvalue()

    def test_json_marks_partial(self):
        snap = json.loads(self.run_list(True))
        self.assertFalse(snap["complete"])
        self.assertEqual(snap["partial"], "serve_unreachable")
        self.assertEqual(snap["task_count"], 0)

    def test_text_says_so(self):
        text = self.run_list(False)
        self.assertIn("没连上 Agent J 服务", text)
        self.assertIn("not reachable", text)


class HeartbeatLines(unittest.TestCase):
    """Points 3/4: no heartbeat line asks for an action its own turn cannot run."""

    def test_trash_line_is_main_thread_work(self):
        from agentj import trash
        with mock.patch.object(trash, "pending_review", return_value=[{}] * 114):
            zh, en = trash.heartbeat_line("zh"), trash.heartbeat_line("en")
        self.assertIn("114", zh)
        self.assertIn("主线程亲自处理", zh)
        self.assertIn("不要派子 Agent", zh)
        self.assertIn("main-thread turn", en)
        self.assertIn("do not dispatch a subagent", en)
        self.assertNotIn("派一个子 Agent", zh)
        self.assertNotIn("Have a subagent", en)
        for line in (zh, en):                                       # unchanged contract (test_p0308_trashbin)
            for needle in ("agentj trash restore <id>", "agentj trash confirm <id>", "agentj trash review --json"):
                self.assertIn(needle, line)

    def test_no_heartbeat_line_dispatches_a_subagent(self):
        from agentj import auth_rescue, capability_pause, goal, heartbeat, quota, trash
        texts = [*heartbeat.TEMPLATE.values(), *heartbeat.CHECKLIST.values(), *heartbeat.SELF_COMPACT,
                 *heartbeat.NO_NOTES.values()]
        for fn in (trash.heartbeat_line, goal.heartbeat_line, auth_rescue.heartbeat_line, quota.heartbeat_lines,
                   capability_pause.reminder, heartbeat.Heartbeat.context_note):
            texts.append(inspect.getsource(fn))
        for text in texts:
            for asked in ("派一个子 Agent", "派子 Agent 去", "Have a subagent", "dispatch a subagent to"):
                self.assertNotIn(asked, text)


import test_heartbeat_readonly_cards_0306 as hb  # noqa: E402


class HeartbeatSourceCheck(hb._Base):
    """Why the trash line says 「主线程亲自处理」: the real source typing and off-list answer (approval_offlist is not
    patched; decide() is the off-list answer's decision) — the heartbeat's main thread is host-trust, a subagent it starts is host_read."""

    async def test_main_thread_runs_trash_review_subagent_is_refused(self):
        from agentj import approval_offlist, provenance
        send = self.heartbeat()
        self.h.agent.cur_send = send
        self.h.agent_turn_start("synthetic", send)
        for cmd in ("agentj trash review --json", "agentj trash confirm t0393synthetic"):
            with self.subTest(cmd=cmd, who="main thread"):
                src = approval_offlist.source(self.h)
                self.assertEqual(src["type"], "host_heartbeat")
                self.assertEqual(approval_offlist.decide(self.h, "Bash", {"command": cmd}, str(self.cwd), src)[0], "allow")
            with self.subTest(cmd=cmd, who="subagent of the heartbeat"):
                with provenance.shared_child_request(self.h.agent, provenance.system()):
                    src = approval_offlist.source(self.h)
                    self.assertEqual(src["trust"], "host_read")
                decision, reason, _ = approval_offlist.decide(self.h, "Bash", {"command": cmd}, str(self.cwd), src)
                self.assertEqual((decision, reason), ("deny", "off_list_write_host_read"))


if __name__ == "__main__":
    unittest.main()
