"""vr-cloud-small-pack2-1223 #7: the completion notice says only what is still true.

a) 0.33.0 stopped judging commands, yet the notice still said the host would refuse writes, network and other
   commands, and listed the read-only ones.
b) 「退出码未知」 was written for a sub-agent, which never has an exit code, exactly as for a command whose code was lost.
"""
import _hermetic  # noqa: F401
import time

import test_p0305_codex_subagent as base
from agentj import background_done as done, busy
from test_p477_assistant_principle import BackgroundDone

SID = "11111111-2222-3333-4444-555555555555"


class Words(BackgroundDone):
    def test_notice_wording(self):
        zh, en = self.notice("zh"), self.notice("en")
        for gone in ("拦下", "只读核对可用", "sed -n", "agentj card"):
            self.assertNotIn(gone, zh)
        for gone in ("refuses", "Read-only checks", "sed -n", "agentj card"):
            self.assertNotIn(gone, en)
        for kept in ("核对归你，不推给主人", "先读实际报告与证据", "不凭退出码判断成功", "未知结果不自动重放"):
            self.assertIn(kept, zh)
        for kept in ("your job, not the owner's", "read the actual reports and evidence",
                     "infer success from an exit code", "never automatically replay unknown outcomes"):
            self.assertIn(kept, en)


class ExitCode(base.Base):
    def both(self):
        """The notice in Chinese, plus its one-line form in both languages."""
        zh = self.text()
        value = next(iter(self.n.pending.values()))
        return zh, done.status_line(value, True), done.status_line(value, False)

    def no_code(self):
        zh, line, en = self.both()
        for text in (zh, line):
            self.assertIn("已完成，此类任务没有退出码", text)
            self.assertNotIn("未知（", text)
        self.assertIn("completed; this kind of task has no exit code", en)

    def test_codex_child(self):
        base.spawn(self.b)
        self.b.codex_event("turn/completed", {"threadId": "c1", "turn": {"id": "ct1", "status": "completed"}}, base.SCOPE)
        self.no_code()

    def test_claude_sub_agent(self):
        self.b.stream_event({"type": "system", "subtype": "task_started", "task_id": "a1", "task_type": "local_agent",
                             "description": "写报告", "session_id": SID, "is_backgrounded": True}, "shared")
        self.b.stream_event({"type": "system", "subtype": "task_notification", "task_id": "a1", "status": "completed",
                             "session_id": SID}, "shared")
        self.no_code()

    def test_command_says_why(self):
        self.b.finish(busy.item("shared:task:b1", None, "temp", "跑测试", since=time.time() - 5), None, outcome="completed")
        zh, line, en = self.both()
        for text in (zh, line):
            self.assertIn("退出码 未知（完成事件没带退出码）", text)
        self.assertIn("exit code unknown (its completion event carried none)", en)

    def test_known_code_unchanged(self):
        self.b.finish(busy.item("run:x", None, "temp", "跑测试", since=100), 0, 110)
        self.assertIn("后台活『跑测试』已结束（用时 10 秒，退出码 0）。", self.text())
