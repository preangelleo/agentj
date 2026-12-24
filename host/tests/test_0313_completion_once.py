import _hermetic  # noqa: F401
"""ADR-0313-completion-once (st_WKlT co-22aee8, 0.31.3): one background job → one notice to the main Agent.

A Claude background Bash that runs `agentj busy run` used to reach the main Agent three times: the host's notice for
the native task (「退出码未知」), Claude's own <task-notification>, and the host's notice for the busy run receipt.
The harness's notice is the one we cannot stop, so the host sends none for that pair and busy run writes the facts
(real exit code, declared expected codes, report, who, checking guidance) into the task's own output. Also: real exit
codes (oversized receipts, Claude's summary) and `--ok-exit`. Real `agentj busy run` children, fake HOME, no systemd.
"""
import asyncio
import os
import pwd
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentj import background_done as done, busy
from agentj import busy_launch  # noqa: E402

HOST = Path(__file__).resolve().parents[1]
REAL_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
# The child never touches the user's service manager or waits on this machine's load (busctl scope / capacity queue).
BOOT = ("from agentj import busy, resource_policy\n"
        "busy.wait_capacity = lambda stop, path=None, interval=5: True\n"
        "resource_policy.work_argv = lambda argv: list(argv)\n"
        "from agentj.cli import main\nmain()\n")
TASK = "b0313xyzq"


class _Launch(busy_launch.Launch):
    """P450 launch evidence: every run here is owner-launched unless a test says otherwise."""
    owner_ok = True

    def ok(self, key):
        return self.owner_ok

    def fields(self, key):
        return {}


class Once(unittest.TestCase):
    def setUp(self):
        base = os.environ.get("TEST_TMP") or None
        if base:
            os.makedirs(base, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="aj0313-", dir=base)
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        patch.dict(os.environ, {"HOME": str(self.home)}).start()
        self.addCleanup(patch.stopall)
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), REAL_HOME)
        self.root = self.home / "state"
        self.work = self.home / "work"
        self.work.mkdir()
        self.a = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False,
                                 native_busy=lambda: False, cfg={"session_mode": "own"})
        self.a.submit = self.a.q.put_nowait
        self.log = Mock()
        self.h = SimpleNamespace(st=SimpleNamespace(root=self.root, log=self.log), lang="zh", agent=self.a,
                                 preferences={}, busy=busy.Board(self.root), stopped=lambda: False,
                                 _open_question=lambda: False, hist_add=Mock(return_value={"id": 1}))
        self.n = done.Notifier(self.h)
        self.b = self.h.busy
        self.b.launch = _Launch(self.root)

    # ---- helpers
    def env(self):
        bindir = self.home / "bin"
        bindir.mkdir(exist_ok=True)
        stub = bindir / "systemctl"
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        env = dict(os.environ, HOME=str(self.home), AGENTJ_STATE_DIR=str(self.root), AGENTJ_TEST_HARNESS_TASK="1",
                   XDG_CONFIG_HOME=str(self.home / "config"), PYTHONPATH=str(HOST),
                   PATH=str(bindir) + os.pathsep + os.environ.get("PATH", ""))
        self.assertNotEqual(os.path.realpath(env["HOME"]), REAL_HOME)
        return env

    def launch(self, *args, script="echo changed; exit 1", task=None, env=None, watched=False):
        """`agentj busy run … -- sh -c script`; task → stdout / stderr are Claude's …/tasks/<task>.output.
        watched: the command runs until `scan_while_running` has seen it, however long this process is held up."""
        self.seen = self.home / "seen"
        if watched:                                     # also ends if this test died and its home is gone
            script = f'while [ -d "{self.home}" ] && [ ! -e "{self.seen}" ]; do sleep .05; done; ' + script
        p = self.popen(args, script, task, env)
        self.addCleanup(p.wait)
        self.addCleanup(self.seen.touch)
        return p

    def popen(self, args, script, task, env):
        argv = [sys.executable, "-c", BOOT, "busy", "run", "--label", "对比两份文件", *args, "--", "sh", "-c", script]
        if task is None:
            return subprocess.Popen(argv, env=self.env(), cwd=self.work, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        folder = self.home / "claude-tmp" / "proj" / "session" / "tasks"
        folder.mkdir(parents=True, exist_ok=True)
        self.out = folder / (task + ".output")
        with open(self.out, "wb") as f:
            return subprocess.Popen(argv, env=env or self.env(), cwd=self.work, stdout=f, stderr=subprocess.STDOUT)

    def scan_while_running(self, p):
        deadline = time.monotonic() + 20
        while not any(it["key"].startswith("run:") for it in busy.read_items(self.root)):
            self.assertIsNone(p.poll(), "busy run ended before it registered")
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.05)
        self.b.refresh_outside(units=False)
        self.assertTrue(any(it["key"].startswith("run:") for it in self.b.outside))
        self.seen.touch()

    def native_bash(self, task=TASK):
        self.b.stream_event({"type": "system", "subtype": "task_started", "task_id": task, "task_type": "local_bash",
                             "is_backgrounded": True, "tool_use_id": "tu-" + task, "description": "对比两份文件"}, "own")
        self.assertIn("own:task:" + task, self.b.mem)

    def harness_ends(self, task=TASK, status="failed", summary='Background command "对比两份文件" failed with exit code 1'):
        """Claude 2.1.336 order: task_updated, then task_notification (which carries the summary)."""
        self.b.stream_event({"type": "system", "subtype": "task_updated", "task_id": task, "patch": {"status": status}}, "own")
        self.b.stream_event({"type": "system", "subtype": "task_notification", "task_id": task, "tool_use_id": "tu-" + task,
                             "status": status, "summary": summary}, "own")

    def sends(self, now=10_000):
        out = []
        for i in range(4):
            send = self.n.tick(now=now + i * 61)
            if send is not None:
                out.append(send)
                send.state = "delivered"
                self.n.complete(send)
        return out

    # ---- 1. three sources, one notice
    def test_harness_task_busy_run_sends_no_host_notice(self):
        self.native_bash()
        p = self.launch("--report", "REPORT.md", task=TASK, watched=True)
        self.scan_while_running(p)
        self.assertEqual(p.wait(timeout=60), 1)        # the harness's own notice now names the real exit code
        self.harness_ends()                             # Claude delivers its <task-notification>: notice #1 (unstoppable)
        self.assertEqual(self.sends(), [])              # … so the host adds nothing for the native task …
        self.b.refresh_outside(units=False)             # … nor for the busy run receipt
        self.assertEqual(self.sends(), [])
        self.assertEqual(self.n.pending, {})
        self.assertTrue(any(c.args and c.args[0] == "background_done_merged" for c in self.log.call_args_list))
        text = self.out.read_text()                     # what the harness's notice points the main Agent at
        self.assertIn("changed", text)
        self.assertIn("退出码 1", text)
        self.assertIn("报告没有生成或为空", text)
        self.assertNotIn("REPORT.md", text)             # security L1: no job-chosen text in the host line
        self.assertNotIn("对比两份文件", text)
        self.assertIn("核对归你", text)
        self.assertIn("exit code 1", text)
        self.assertNotIn("退出码未知", text)

    def test_receipt_before_native_end_still_one(self):
        self.native_bash()
        p = self.launch(task=TASK)
        self.assertEqual(p.wait(timeout=60), 1)
        self.b.refresh_outside(units=False)             # receipt first: held while the harness task still runs
        self.assertEqual(self.sends(), [])
        self.harness_ends()
        self.assertEqual(self.sends(), [])
        self.assertEqual(self.n.pending, {})

    def test_harness_never_notified_host_sends_exactly_one(self):
        self.native_bash()
        p = self.launch(task=TASK, watched=True)
        self.scan_while_running(p)
        self.assertEqual(p.wait(timeout=60), 1)
        self.b.session_gone("own")                      # the Claude process died: no harness notice will come
        self.b.refresh_outside(units=False)
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertEqual(len(sends[0].background_done_ids), 1)
        self.assertIn("对比两份文件", sends[0].text)
        self.assertIn("退出码 1", sends[0].text)
        self.assertNotIn("退出码未知", sends[0].text)

    def test_foreign_run_never_folds_an_owner_notice(self):
        """security M1: a run the host cannot tie to an owner launch names the owner's Claude task (stdout redirected to
        its tasks/<id>.output); the owner's notice stays, and is never held for it."""
        self.native_bash()
        self.b.launch.owner_ok = False
        p = self.launch(task=TASK, watched=True)
        self.scan_while_running(p)
        native = dict(self.b.mem["own:task:" + TASK], native=True, harness_task=TASK, ended=time.time(), key="own:task:" + TASK)
        self.assertFalse(self.n.held(native))
        self.assertEqual(p.wait(timeout=60), 1)
        self.b.session_gone("own")
        self.b.refresh_outside(units=False)
        sends = self.sends()
        self.assertEqual(sum(len(x.background_done_ids) for x in sends), 2)
        self.assertFalse(any(c.args and c.args[0] == "background_done_merged" for c in self.log.call_args_list))

    def test_task_not_on_this_board_host_sends_one(self):
        """A terminal Claude session's background task: its harness notifies THAT session, not the served one."""
        p = self.launch(task="otherses1")
        self.assertEqual(p.wait(timeout=60), 1)
        self.b.refresh_outside(units=False)
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertIn("退出码 1", sends[0].text)

    def test_task_stopped_before_busy_run_ended_still_notifies_the_end(self):
        """Claude's notice told only that it stopped its task; the busy run that lived on ends later → the host's one."""
        self.native_bash()
        self.harness_ends(status="killed", summary='Background command "对比两份文件" was stopped')
        run = busy.item("run:0313aaaa0001", None, "temp", "对比两份文件", since=int(time.time()) - 5)
        run["harness_task"], run["foreign"] = TASK, False      # an owner-launched run (P450 evidence)
        self.b.finish(run, 0, time.time() + 30)
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertEqual(len(sends[0].background_done_ids), 1)
        self.assertIn("退出码 0", sends[0].text)

    def test_hermetic_children_are_not_linked(self):
        """Gate runs started from a Claude background task inherit its output file: tests opt in, nothing else changes."""
        env = self.env()
        env.pop("AGENTJ_TEST_HARNESS_TASK")
        p = self.launch(task=TASK, env=env)
        self.assertEqual(p.wait(timeout=60), 0)
        self.assertNotIn("核对归你", self.out.read_text())

    # ---- 2. real exit codes
    def test_large_receipt_keeps_real_exit_code(self):
        script = "i=0; while [ $i -lt 120 ]; do echo 第$i行：两份文件的这一行内容不一样，需要人工比对确认。; i=$((i+1)); done; exit 1"
        p = self.launch(script=script, watched=True)
        self.scan_while_running(p)
        p.communicate(timeout=60)
        self.b.refresh_outside(units=False)
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertIn("退出码 1", sends[0].text)
        self.assertNotIn("退出码未知", sends[0].text)

    def test_native_summary_exit_code(self):
        self.native_bash("bnative01")
        self.harness_ends("bnative01")                  # no busy run: unchanged one host notice (P426), real code now
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertIn("退出码 1", sends[0].text)
        self.assertNotIn("退出码未知", sends[0].text)
        self.assertNotIn("它报告失败", sends[0].text)

    def test_notification_exit_summary_shapes(self):
        for summary, code in (('Background command "x" failed with exit code 1', 1),
                              ('Background command "x" completed (exit code 1: No matches found)', 1),
                              ('Background command "x" completed (exit code 0)', 0),
                              ('Background command "x (exit code 0)" was stopped', None)):
            self.assertEqual(busy.notification_exit("<summary>" + summary + "</summary>"), code, summary)

    def test_missing_receipt_says_why(self):
        self.b.outside = [busy.item("run:0123456789ab", None, "temp", "被强制结束的活", since=100)]
        self.b.refresh_outside(units=False)
        text = self.sends()[0].text
        self.assertIn("退出码未知", text)
        self.assertIn("回执", text)

    # ---- 3. --ok-exit
    def test_ok_exit_declared_is_not_failure(self):
        p = self.launch("--ok-exit", "0,1", "--report", "R.md", script="sleep 1; echo x > R.md; exit 1")
        self.assertEqual(p.wait(timeout=60), 0)        # outside a harness task the CLI keeps its historic exit 0
        self.b.refresh_outside(units=False)
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertIn("退出码 1（派活时声明为预期）", sends[0].text)
        self.assertNotIn("它报告失败", sends[0].text)
        self.assertNotIn("未交付", sends[0].text)
        self.assertNotIn("card", self.h.hist_add.call_args.kwargs)

    def test_undeclared_one_is_still_failure(self):
        p = self.launch("--report", "R.md", script="sleep 1; echo x > R.md; exit 1")
        self.assertEqual(p.wait(timeout=60), 0)
        self.b.refresh_outside(units=False)
        sends = self.sends()
        self.assertEqual(len(sends), 1)
        self.assertIn("退出码 1", sends[0].text)
        self.assertNotIn("声明为预期", sends[0].text)
        self.assertEqual(self.h.hist_add.call_args.kwargs.get("card"), {"activity_failure": True})

    def test_ok_exit_inside_harness_task(self):
        self.native_bash()
        p = self.launch("--ok-exit", "0,1", task=TASK)
        self.assertEqual(p.wait(timeout=60), 0)        # declared → the harness reports completed, not failed
        text = self.out.read_text()
        self.assertIn("退出码 1（派活时声明为预期）", text)
        self.assertIn("exit code 1 (declared expected at dispatch)", text)
        self.harness_ends(status="completed", summary='Background command "对比两份文件" completed (exit code 0)')
        self.b.refresh_outside(units=False)
        self.assertEqual(self.sends(), [])

    def test_ok_exit_help_and_validation(self):
        r = subprocess.run([sys.executable, "-c", BOOT, "busy", "run", "--help"], env=self.env(), cwd=self.work,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--ok-exit", r.stdout)
        self.assertIn("预期", r.stdout)
        self.assertIn("expected", r.stdout)
        for bad in ("x", "256", "-1", "", "0,1,2,3,4"):      # security L2: at most four declared codes
            r = subprocess.run([sys.executable, "-c", BOOT, "busy", "run", "--ok-exit", bad, "--", "true"], env=self.env(),
                               cwd=self.work, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 2, bad)
        self.assertEqual(busy.read_items(self.root), [])

    def test_ok_exit_command_reads_like_the_plain_one(self):
        """danger.py's busy-run reader takes --ok-exit with exit codes only; anything else stays unreadable."""
        from agentj import danger
        plain = danger.classify("Bash", {"command": "agentj busy run --label x -- diff a b"})
        for ok in ("--ok-exit 0,1", "--ok-exit=0,1", "--ok-exit 1"):
            got = danger.classify("Bash", {"command": f"agentj busy run {ok} --label x -- diff a b"})
            self.assertEqual(got.rules, plain.rules, ok)
        for bad in ("--ok-exit '$(id)'", "--ok-exit=0,x", "--ok-exit -- diff"):
            got = danger.classify("Bash", {"command": f"agentj busy run {bad} --label x -- diff a b"})
            self.assertIn("opaque.too_deep", got.rules, bad)
        tail = danger.classify("Bash", {"command": "agentj busy run --ok-exit 0,1 -- rm -rf /"})
        self.assertEqual(tail.rules, danger.classify("Bash", {"command": "agentj busy run -- rm -rf /"}).rules)

    def test_detach_passes_ok_exit(self):
        """--detach re-runs busy run under a manager; the declaration travels with it (no manager is started here)."""
        import json
        from agentj import busy_dispatch
        key, seen = "run:0313abcdef01", []

        def popen(argv, **kw):
            seen.append(argv)
            ack = busy.items_dir(self.root) / (".ack-" + busy._safe(key))
            ack.parent.mkdir(parents=True, exist_ok=True)
            ack.write_text(json.dumps({"key": key}))
        a = SimpleNamespace(ok_exit=[0, 1], label="对比", who="", kind="ceo", report=None, watch=[], watch_git=False)
        here = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, here)
        with patch.object(busy_dispatch.sys, "platform", "plan9"), patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}), \
                patch.object(busy_dispatch.subprocess, "Popen", popen):
            self.assertEqual(busy_dispatch.detach(self.root, a, ["diff", "a", "b"], key), 0)
        argv = seen[0]
        self.assertEqual(argv[argv.index("--ok-exit") + 1], "0,1")
        self.assertLess(argv.index("--ok-exit"), argv.index("--"))


if __name__ == "__main__":
    unittest.main()
