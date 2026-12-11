"""R-0099 (paid st_dQnduM): long background work the session started (nohup claude -p, codex exec, a script) and Claude
Code background sub-agents show on the phone's 在办 list as working, and leave when they end. Only the session's own work
(host-held facts: the harness process tree, the harness's inherited CLAUDE_PID, hook events), never commands that live
under 10 s, never unrelated processes. Display only: no completion receipt, no restart / heartbeat / budget effect.
Stand-in processes only (python sleeping under argv[0] `claude`); the macOS branch runs with an injected `ps` (no /proc)."""
import _hermetic  # noqa: F401
import contextlib
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agentj import busy, busy_probe as probe

try:
    from agentj import busy_auto
except ImportError:            # before R-0099: the tests must fail on behaviour, not on the import
    busy_auto = None

PY = sys.executable
SLEEP = "import time, sys; time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1][0].isdigit() else 60)"

SPAWN = r'''
import os, sys
argv0, secs, marker = sys.argv[1], sys.argv[2], sys.argv[3]
env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
if marker != "-":
    env["CLAUDE_PID"] = marker
r, w = os.pipe()
if os.fork() == 0:                      # like `nohup … &` from a tool shell that then exits: the job is orphaned
    os.close(r)
    os.write(w, str(os.getpid()).encode()); os.close(w)
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    os.execve(sys.executable, [argv0, "-c", ''' + repr(SLEEP) + r''', secs, "-p", "go"], env)
os.close(w)
print(os.read(r, 32).decode(), flush=True)
'''

# A harness stand-in that, like the fence's PID 1, adopts orphans: one nohup'd job (tool shell gone), one foreground tool
# command (its shell still waits), two MCP-style helpers (the harness's group; their own group).
HARNESS = r'''
import ctypes, os, subprocess, sys, time
ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)          # PR_SET_CHILD_SUBREAPER
d, py = sys.argv[1], sys.executable
subprocess.Popen(["bash", "-c", f"nohup {py} {d}/job.py >/dev/null 2>&1 &"], start_new_session=True).wait()
subprocess.Popen(["bash", "-c", f"{py} {d}/fg.py; true"], start_new_session=True)
subprocess.Popen([py, f"{d}/server.py"])
subprocess.Popen([py, f"{d}/mcp.py"], process_group=0)       # Codex-style: an MCP server leading its own group
print("ready", flush=True)
while True:
    with __import__("contextlib").suppress(ChildProcessError):
        os.waitpid(-1, os.WNOHANG)
    time.sleep(0.05)
'''


def later(sec):
    """Look at the board `sec` seconds from now (the 10-second rule) without waiting."""
    if busy_auto is None:
        return contextlib.nullcontext()
    real = time.time
    return mock.patch.object(busy_auto, "_now", lambda: real() + sec)


class Base(unittest.TestCase):
    def setUp(self):
        import pwd
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mine, self.popen = [], []
        self.addCleanup(self._reap)

    def _reap(self):                                  # registered first, so it runs last (cleanups are LIFO)
        for p in self.mine:                          # only the PIDs this test started
            with contextlib.suppress(OSError):
                os.kill(p, 9)
        for p in self.popen:
            p.wait()
            if p.stdout:
                p.stdout.close()

    def stub(self, secs=120):
        p = subprocess.Popen([PY, "-c", SLEEP, str(secs)])
        self.mine.append(p.pid)
        self.popen.append(p)
        return p

    def orphan(self, argv0="claude", secs=120, marker="-"):
        out = subprocess.run([PY, "-c", SPAWN, argv0, str(secs), str(marker)], capture_output=True, text=True, timeout=20)
        pid = int(out.stdout.strip())
        self.mine.append(pid)
        return pid

    def wait_gone(self, pid):
        deadline = time.time() + 10
        while time.time() < deadline and probe.Processes().identity(pid):
            time.sleep(0.05)

    def board(self, scope="shared-claude", pid=None, harness="claude"):
        b = busy.Board(self.root, verify_sources=True)
        b.set_context(scope, harness=harness, cwd=str(self.root), pid=pid)
        return b

    @staticmethod
    def tasks(b):
        b.refresh_outside(units=False)
        b.refresh_sources()
        return b.msg()["tasks"]


class SharedSessionLinux(Base):
    """Terminal Claude Code: no reaper above the tool shell, so a nohup'd job leaves the harness's tree."""

    def setUp(self):
        super().setUp()
        self.h = self.stub()
        time.sleep(0.05)

    def test_background_claude_p_appears_and_leaves(self):
        job = self.orphan(marker=self.h.pid)
        b = self.board(pid=self.h.pid)
        with later(15):
            got = self.tasks(b)
        self.assertEqual([t["label"] for t in got], ["claude -p"], got)
        self.assertEqual(got[0]["source"]["pid"], job)
        self.assertEqual(got[0]["source"]["kind"], "pid")     # kernel-verified (the stand-in's exe is python: no harness)
        self.assertNotIn("status", got[0])           # not "running": the main-thread work budget never counts it
        os.kill(job, 9)
        self.wait_gone(job)
        with later(15):
            self.assertEqual(self.tasks(b), [])
        self.assertEqual(b.drain_finished(), [])      # gone from the list; never a completion notice

    def test_short_command_never_shows(self):
        job = self.orphan(secs=1.5, marker=self.h.pid)
        b = self.board(pid=self.h.pid)
        self.assertEqual(self.tasks(b), [])           # younger than 10 s
        with later(15):
            self.assertTrue(self.tasks(b))            # the age is the only reason it was hidden
        self.wait_gone(job)
        self.assertEqual(self.tasks(b), [])

    def test_unrelated_processes_do_not_show(self):
        self.orphan()                                  # no marker
        self.orphan(marker=self.h.pid + 100000)        # another session's harness
        other = self.stub()
        self.orphan(marker=other.pid)
        b = self.board(pid=self.h.pid)
        with later(15):
            self.assertEqual(self.tasks(b), [])

    def test_no_context_or_other_harness_shows_nothing(self):
        self.orphan(marker=self.h.pid)
        with later(15):
            self.assertEqual(self.tasks(busy.Board(self.root, verify_sources=True)), [])
            self.assertEqual(self.tasks(self.board(scope="shared-codex", pid=self.h.pid, harness="codex")), [])

    def test_display_only(self):
        job = self.orphan(marker=self.h.pid)
        b = self.board(pid=self.h.pid)
        with later(15):
            self.assertEqual(len(self.tasks(b)), 1)
            self.assertFalse(b.has_running_work())    # planned restarts / updates: unchanged
            self.assertEqual(b.restart_split(), (0, 0))
            self.assertTrue(all(t.get("auto") for t in b.items()))
        self.assertEqual(b.mem, {})
        self.assertEqual(b.outside, [])
        self.assertEqual(job in self.mine, True)

    def test_registered_pid_is_not_listed_twice(self):
        job = self.orphan(marker=self.h.pid)
        it = busy.item("cli:job1", None, "ceo", "长任务", pid=job, ns=busy.pidns())
        busy.write_item(self.root, it)
        b = self.board(pid=self.h.pid)
        with later(15):
            got = self.tasks(b)
        self.assertEqual([t["id"] for t in got], ["cli:job1"])


class AdoptedInsideHarnessTree(Base):
    """Agent J's own session: the fence's PID 1 adopts the orphan, so it stays inside the harness's tree."""

    def setUp(self):
        super().setUp()
        d = self.root / "jobs"
        d.mkdir()
        for name in ("job", "fg", "server", "mcp"):
            (d / f"{name}.py").write_text("import time\ntime.sleep(120)\n")
        (self.root / "harness.py").write_text(HARNESS)
        self.h = subprocess.Popen([PY, str(self.root / "harness.py"), str(d)], stdout=subprocess.PIPE, text=True)
        self.mine.append(self.h.pid)
        self.popen.append(self.h)
        self.assertEqual(self.h.stdout.readline().strip(), "ready")
        deadline = time.time() + 10
        while time.time() < deadline:
            kids = [p for p in probe.Processes().descendants(self.h.pid) if p != self.h.pid]
            if len(kids) >= 5:
                break
            time.sleep(0.05)
        self.kids = kids
        self.mine[:0] = kids

    def test_only_the_adopted_job_shows(self):
        b = self.board(scope="own", pid=self.h.pid)
        with later(15):
            got = self.tasks(b)
        self.assertEqual([t["label"] for t in got], [f"{Path(PY).name} job.py"], got)
        job = got[0]["source"]["pid"]
        self.assertEqual(probe.Processes().rows[job]["ppid"], self.h.pid)
        os.kill(job, 9)
        self.wait_gone(job)
        with later(15):
            self.assertEqual(self.tasks(b), [])


class BackgroundSubAgent(Base):
    """Claude Code `Agent` with run_in_background: the hook events put it on the list; its end takes it off."""

    def test_async_agent_shows_and_leaves(self):
        h = self.stub()
        b = self.board(pid=h.pid)
        ti = {"subagent_type": "general-purpose", "description": "跑回归", "run_in_background": True}
        b.hook_event({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Agent", "tool_use_id": "tu1",
                      "tool_input": ti}, scope="shared-claude")
        b.hook_event({"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Agent", "tool_use_id": "tu1",
                      "tool_input": ti, "tool_response": {"agentId": "a1", "isAsync": True, "status": "async_launched"}},
                     scope="shared-claude")
        self.assertEqual([t["label"] for t in self.tasks(b)], ["跑回归"])
        b.hook_event({"hook_event_name": "Stop", "session_id": "s1",
                      "background_tasks": [{"id": "a1", "type": "subagent", "status": "completed"}]}, scope="shared-claude")
        self.assertEqual(self.tasks(b), [])


class HeartbeatUnchanged(unittest.TestCase):
    """The heartbeat's idle judgment ignores display-only rows (a real background job still holds it)."""

    def setUp(self):
        import test_p156_heartbeat as cases
        cases.Decide.setUp(self)
        self.due = lambda: cases.Decide.due(self)

    def tick(self, rows):
        import asyncio
        self.host.busy = NS(refresh_sources=lambda: None, items=lambda: rows)
        return asyncio.run(self.h.tick(self.due())) or {}

    def test_auto_rows_do_not_hold_the_heartbeat(self):
        r = self.tick([{"kind": "temp", "label": "claude -p", "auto": True}])
        self.assertNotIn(r.get("why"), ("background_busy", "busy"), r)

    def test_a_real_job_still_holds_it(self):
        r = self.tick([{"kind": "temp", "label": "claude -p", "auto": True}, {"kind": "temp", "label": "real job"}])
        self.assertEqual(r.get("why"), "background_busy")


def lstart(epoch):
    return time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(epoch))


class FakePs:
    """macOS `ps` (LC_ALL=C TZ=UTC as busy_probe._ps sets it): rows {pid: ppid, pgid, start, comm, args, env}."""

    def __init__(self):
        self.rows = {}

    def __call__(self, argv, **kw):
        a = [str(x) for x in argv[1:]]
        out, rc = "", 0
        if a == ["-axo", "pid=,ppid=,lstart=,comm="]:
            out = "\n".join(f"{p:>6} {r['ppid']:>6} {lstart(r['start'])} {r['comm']}" for p, r in self.rows.items())
        elif a == ["-axo", "pid=,pgid="]:
            out = "\n".join(f"{p:>6} {r['pgid']:>6}" for p, r in self.rows.items())
        elif len(a) == 4 and a[0] in ("-p", "-wwEp") and a[2] == "-o" and int(a[1]) in self.rows:
            r = self.rows[int(a[1])]
            out = {"lstart=": lstart(r["start"]), "args=": r["args"], "stat=": "S",
                   "command=": r["args"] + (" " + r["env"] if a[0] == "-wwEp" and r.get("env") else "")}.get(a[3], "")
        else:
            rc = 1
        return NS(returncode=rc, stdout=out + "\n", stderr="")


class MacOS(Base):
    def setUp(self):
        super().setUp()
        self.ps = FakePs()
        now = int(time.time())
        self.ps.rows = {
            700: {"ppid": 1, "pgid": 700, "start": now - 600, "comm": "/opt/tools/claude", "args": "claude"},
            # nohup claude -p from the session's tool shell: orphaned to launchd, CLAUDE_PID inherited
            801: {"ppid": 1, "pgid": 790, "start": now - 120, "comm": "/opt/tools/claude",
                  "args": "claude -p run the report", "env": "HOME=/var/empty CLAUDE_PID=700"},
            # unrelated: another terminal's claude -p
            802: {"ppid": 1, "pgid": 802, "start": now - 120, "comm": "/opt/tools/claude",
                  "args": "claude -p other", "env": "HOME=/var/empty CLAUDE_PID=650"},
            # short: 3 s old
            803: {"ppid": 1, "pgid": 795, "start": now - 3, "comm": "/usr/bin/python3",
                  "args": "/usr/bin/python3 quick.py", "env": "CLAUDE_PID=700"},
            # the session's foreground tool shell and its command (still in the tree)
            810: {"ppid": 700, "pgid": 810, "start": now - 60, "comm": "/bin/zsh", "args": "/bin/zsh -c make"},
            811: {"ppid": 810, "pgid": 810, "start": now - 60, "comm": "/usr/bin/python3",
                  "args": "/usr/bin/python3 build.py", "env": "CLAUDE_PID=700"},
        }
        noproc = self.root / "no-proc"
        real = Path
        for p in (mock.patch.object(probe.subprocess, "run", side_effect=self.ps),
                  mock.patch.object(probe, "Path", side_effect=lambda x, *r: real(noproc) if str(x) == "/proc" else real(x, *r)),
                  mock.patch.object(probe.Processes.__init__, "__defaults__", (noproc,)),
                  mock.patch.object(busy, "pidns", return_value="")):
            p.start()
            self.addCleanup(p.stop)

    def test_background_claude_p_appears_and_leaves(self):
        b = self.board(pid=700)
        got = self.tasks(b)
        self.assertEqual([(t["label"], t["source"]["pid"]) for t in got], [("claude -p", 801)], got)
        del self.ps.rows[801]
        self.assertEqual(self.tasks(b), [])
        self.assertEqual(b.drain_finished(), [])

    def test_short_and_unrelated_do_not_show(self):
        del self.ps.rows[801]
        self.assertEqual(self.tasks(self.board(pid=700)), [])


if __name__ == "__main__":
    unittest.main()
