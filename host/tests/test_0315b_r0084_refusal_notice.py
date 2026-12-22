"""R-0084 A: a secret request the host refused, bound by kernel evidence to one Claude background task, is named in
that task's completion notice (「被主机拒绝：原因码」) without inventing an exit code. Unbound refusals stay as before."""
import _hermetic  # noqa: F401
import asyncio
import importlib
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from agentj import background_done, busy
from agentj.core import process_evidence


def _bind(host, peer, code):
    try:
        return importlib.import_module("agentj.secret_queue").bind_refusal(host, peer, code)
    except ImportError:
        return None      # pre-R-0084 tree: nothing binds, the notice assertions fail


# Stands for the Claude Code process: its own TMPDIR is fixed when it starts (the product reads /proc/<pid>/environ), and the
# background callers are its children. One output path per stdin line → that caller's pid; end of stdin stops them all.
HARNESS = """import subprocess, sys
kids = []
for line in sys.stdin:
    with open(line.rstrip(chr(10)), "w") as out:
        kids.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdout=out, stderr=out))
    print(kids[-1].pid, flush=True)
for kid in kids:
    kid.kill()
    kid.wait()
"""


class RefusalNotice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # The harness gets a TMPDIR of this test alone: /tmp/claude-<uid> belongs to the real Claude sessions of this machine.
        own = tempfile.TemporaryDirectory(prefix="aj-r0084-claude-tmp-")
        self.addCleanup(own.cleanup)
        self.claude_tmp = Path(own.name)
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_TMPDIR"}
        self.harness = subprocess.Popen([sys.executable, "-c", HARNESS], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        text=True, env={**env, "TMPDIR": own.name})
        self.addCleanup(self.harness.stdout.close)
        self.addCleanup(self.harness.wait)
        self.addCleanup(self.harness.stdin.close)
        self.board = busy.Board(self.root)
        self.board.trusted = lambda: True
        agent = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False, native_busy=lambda: False,
                                cfg={"session_mode": "own"},
                                session={"pid": self.harness.pid,
                                         "procStart": process_evidence.row(self.harness.pid)[2],
                                         "sessionId": "fixture-session"})
        agent.submit = agent.q.put_nowait
        self.host = SimpleNamespace(st=SimpleNamespace(root=self.root, log=Mock()), busy=self.board, agent=agent,
                                    lang="zh", stopped=lambda: False, _open_question=lambda: False,
                                    hist_add=Mock(return_value={"id": 1}))
        self.notice = background_done.Notifier(self.host)

    def task_dir(self):
        # Claude Code's own layout for this harness: <TMPDIR>/claude-<uid>/<cwd slug>/<sessionId>/tasks (its TMPDIR is ours alone)
        d = (self.claude_tmp / f"claude-{os.getuid()}" / re.sub(r"[^A-Za-z0-9]", "-", os.getcwd())
             / "fixture-session" / "tasks")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def child(self, tid, where=None):
        real = self.task_dir() / f"{tid}.output"
        real.touch()
        if where is not None:              # a look-alike …/tasks/<id>.output under another prefix
            (self.root / where / "tasks").mkdir(parents=True, exist_ok=True)
            real = self.root / where / "tasks" / f"{tid}.output"
        self.harness.stdin.write(f"{real}\n")
        self.harness.stdin.flush()
        return int(self.harness.stdout.readline())

    def start(self, tid):
        self.board.stream_event({"type": "system", "subtype": "task_started", "task_id": tid, "task_type": "local_bash",
                                 "is_backgrounded": True, "description": "send key card"})

    def end(self, tid, code):
        self.board.stream_event({"type": "system", "subtype": "task_notification", "task_id": tid,
                                 "status": "failed", "exitCode": code})

    def test_bound_refusal_names_code_with_real_exit_code(self):
        self.start("refusedtask")
        self.assertEqual(_bind(self.host, self.child("refusedtask"), "background_nonowner_overlap"), "refusedtask")
        self.end("refusedtask", 125)
        lines = self.notice.tick(now=time.time()).text.splitlines()
        self.assertIn("退出码 125", lines[1])
        self.assertIn("被主机拒绝：background_nonowner_overlap", lines[2])
        self.assertNotIn("未知", lines[1] + lines[2])

    def test_bound_refusal_without_exit_evidence_invents_no_code(self):
        self.start("nocodetask")
        _bind(self.host, self.child("nocodetask"), "secret_source")
        self.board.stream_event({"type": "system", "subtype": "task_updated", "task_id": "nocodetask",
                                 "patch": {"status": "failed"}})
        self.assertIsNone(self.notice.tick(now=time.time()))
        text = self.notice.tick(now=time.time() + 120).text
        self.assertIn("结果不明", text)               # the unknown-result guidance stays
        self.assertIn("被主机拒绝：secret_source", text)
        self.assertNotRegex(text, r"退出码 ?[0-9]")

    def test_forged_prefix_is_not_bound(self):
        self.start("forgedtask")
        self.assertIsNone(_bind(self.host, self.child("forgedtask", where="elsewhere"), "background_nonowner_overlap"))
        self.end("forgedtask", 0)
        text = self.notice.tick(now=time.time()).text
        self.assertIn("退出码 0", text)
        self.assertNotIn("被主机拒绝", text)

    def test_unbound_cases_keep_the_existing_notice(self):
        self.start("plaintask")
        # fd names a task that is not on the board / caller outside the harness tree → nothing recorded
        self.assertIsNone(_bind(self.host, self.child("notonboard"), "background_nonowner_overlap"))
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.host.agent.session = {**self.host.agent.session, "pid": other.pid}
        self.assertIsNone(_bind(self.host, self.child("plaintask"), "background_nonowner_overlap"))
        self.host.agent.session = {**self.host.agent.session, "pid": self.harness.pid}
        self.end("plaintask", 3)
        text = self.notice.tick(now=time.time()).text
        self.assertIn("退出码 3", text)
        self.assertNotIn("被主机拒绝", text)


if __name__ == "__main__":
    unittest.main()
