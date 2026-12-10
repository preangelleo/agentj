"""R-0084: native Claude exit evidence can arrive after an early terminal status."""
import _hermetic  # noqa: F401
import asyncio
from datetime import datetime, timezone
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from agentj import background_done, busy


class NativeCompletionReceipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.board = busy.Board(root)
        self.board.trusted = lambda: True
        agent = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False, native_busy=lambda: False,
                                cfg={"session_mode": "own"})
        agent.submit = agent.q.put_nowait
        h = SimpleNamespace(st=SimpleNamespace(root=root, log=Mock()), busy=self.board, agent=agent, lang="zh",
                            stopped=lambda: False, _open_question=lambda: False, hist_add=Mock(return_value={"id": 1}))
        self.notice = background_done.Notifier(h)

    def start(self, tid):
        self.board.stream_event({"type": "system", "subtype": "task_started", "task_id": tid, "task_type": "local_bash",
                                 "is_backgrounded": True, "description": tid})

    def update(self, tid, patch):
        self.board.stream_event({"type": "system", "subtype": "task_updated", "task_id": tid, "patch": patch})

    def end(self, tid, code):
        self.board.stream_event({"type": "system", "subtype": "task_notification", "task_id": tid,
                                 "status": "completed" if code == 0 else "failed", "exitCode": code})

    def test_late_notification_upgrades_exact_pending_receipt_once(self):
        self.start("primary")
        self.update("primary", {"status": "failed"})
        self.notice.collect()
        pending, = self.notice.pending.values()
        self.assertIsNone(pending["exit_code"])
        self.assertIsNone(self.notice.tick(now=time.time()))
        self.end("another", 87)
        self.end("primary", 7)
        send = self.notice.tick(now=time.time())
        self.assertIn("退出码 7", send.text)
        self.assertNotIn("退出码 87", send.text)
        self.assertTrue(self.notice.complete(send))
        self.end("primary", 7)
        self.assertIsNone(self.notice.tick(now=time.time() + 120))

    def test_shared_stop_then_authentic_transcript_notification(self):
        scope, sid, tid = "shared-claude", "fixture-session", "sharedtask"
        transcript = self.board.root / "fixture.jsonl"
        header = {"session_id": sid, "transcript_path": str(transcript)}
        self.board.hook_event({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                               "tool_input": {"description": "answer"}, "tool_response": {"backgroundTaskId": tid},
                               **header}, scope)
        self.board.hook_event({"hook_event_name": "Stop", "background_tasks": [
            {"id": tid, "type": "shell", "status": "failed"}], **header}, scope)
        self.notice.collect()  # the shared Stop ended the Board row before transcript flush
        content = ('<task-notification><task-id>sharedtask</task-id><status>failed</status>'
                   '<summary>Background command "answer" failed with exit code 19</summary></task-notification>')
        ev = {"type": "user", "sessionId": sid, "timestamp": datetime.now(timezone.utc).isoformat(),
              "message": {"role": "user", "content": content}}
        transcript.write_text(json.dumps(ev) + "\n")
        self.board.reconcile_claude(f"{scope}:{sid}", transcript)  # same text typed by a human is not evidence
        self.assertIsNone(self.notice.tick(now=time.time()))
        ev["turnOrigin"] = "task_notification"
        transcript.write_text(json.dumps(ev) + "\n")
        self.board.reconcile_claude(f"{scope}:{sid}", transcript)
        self.assertIn("退出码 19", self.notice.tick(now=time.time()).text)

    def test_native_patch_with_zero_reports_zero(self):
        self.start("normal")
        self.update("normal", {"status": "completed", "exitCode": 0})
        self.assertIn("退出码 0", self.notice.tick(now=time.time()).text)

    def test_no_numeric_evidence_remains_unknown_after_grace(self):
        self.start("older")
        self.update("older", {"status": "completed"})
        self.assertIsNone(self.notice.tick(now=time.time()))
        self.assertIn("退出码 未知", self.notice.tick(now=time.time() + 120).text)
