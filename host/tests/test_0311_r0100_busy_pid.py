"""R-0100 (paid st_b1bz6): `agentj busy start --pid` items vanished from `busy list` and the phone's 在办 list.

macOS root cause: the start token was `ps -o lstart` in the caller's own locale / TZ. The Agent's Terminal shell (LANG=zh_CN,
its own TZ) and serve under launchd (no LANG) rendered the same second differently, so `busy start` failed (the -axo row did
not parse) or serve's kernel-source check never matched and the item stayed hidden. Linux: a zombie or a reused pid kept a
dead registration on the board. Also: running time and the report's last line as progress.
The macOS branch runs on Linux with an injected `ps` stand-in (no /proc)."""
import _hermetic  # noqa: F401
import contextlib
import io
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agentj import busy, busy_probe as probe

OFFSET = {"UTC": 0, "Asia/Shanghai": 8 * 3600, "Asia/Tokyo": 9 * 3600}


def lstart(epoch, env):
    t = time.gmtime(epoch + OFFSET[env.get("TZ") or "Asia/Tokyo"])        # launchd: no TZ → the Mac's zone
    lc = env.get("LC_ALL") or env.get("LC_TIME") or env.get("LANG") or "C"
    if lc.startswith("zh"):                                                # a non-C locale's %c (not 5 words)
        return "周" + "一二三四五六日"[t.tm_wday] + time.strftime(" %m/%d %H:%M:%S %Y", t)
    return time.strftime("%a %b %e %H:%M:%S %Y", t)


class FakePs:
    def __init__(self):
        self.rows = {}

    def __call__(self, argv, **kw):
        env = kw.get("env") or os.environ
        a = [str(x) for x in argv[1:]]
        out, rc = "", 0
        if a[:1] == ["-axo"]:
            out = "\n".join(f"{p:>6} {r['ppid']:>6} {lstart(r['start'], env)} {r['comm']}" for p, r in self.rows.items())
        elif a[:1] == ["-p"] and a[2:3] == ["-o"]:
            r = self.rows.get(int(a[1]))
            if r is None:
                rc = 1
            else:
                vals = {"lstart=": lstart(r["start"], env), "args=": r["comm"], "stat=": r["stat"],
                        "stat=,lstart=": r["stat"] + " " + lstart(r["start"], env)}
                out = vals.get(a[3], "")
        else:
            rc = 1
        return NS(returncode=rc, stdout=out + "\n", stderr="")


@contextlib.contextmanager
def environ(**kv):
    old = {k: os.environ.get(k) for k in ("LANG", "LC_ALL", "LC_TIME", "TZ")}
    for k in old:
        os.environ.pop(k, None)
    os.environ.update({k: v for k, v in kv.items() if v})
    try:
        yield
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def start_args(pid, report=None, key="job1"):
    return NS(busy_cmd="start", key=key, who="", kind="ceo", label="长任务", report=report, pid=pid,
              harness=None, model=None, workflow=None, role=None, parent=None)


class Base(unittest.TestCase):
    def setUp(self):
        import pwd
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.proc = subprocess.Popen(["sleep", "300"])
        self.addCleanup(self._reap)
        patcher = mock.patch.object(busy, "_root", return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _reap(self):
        with contextlib.suppress(OSError):
            self.proc.kill()
        self.proc.wait()

    def register(self, report=None, key="job1"):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            rc = busy.cmd_busy(start_args(self.proc.pid, report, key))
        return rc, out.getvalue().strip()

    def board(self):
        b = busy.Board(self.root, verify_sources=True)
        b.refresh_outside(units=False)
        b.refresh_sources()
        return b

    def ids(self):
        return [t["id"] for t in self.board().msg()["tasks"]]


class MacPidRegistration(Base):
    def setUp(self):
        super().setUp()
        self.ps = FakePs()
        self.ps.rows[self.proc.pid] = {"ppid": 1, "start": int(time.time()) - 5, "comm": "sleep", "stat": "S"}
        noproc = self.root / "no-proc"
        real = Path
        for p in (mock.patch.object(probe.subprocess, "run", side_effect=self.ps),
                  mock.patch.object(probe, "Path", side_effect=lambda x, *r: real(noproc) if str(x) == "/proc" else real(x, *r)),
                  mock.patch.object(probe.Processes.__init__, "__defaults__", (noproc,)),
                  mock.patch.object(busy, "pidns", return_value="")):
            p.start()
            self.addCleanup(p.stop)

    def test_terminal_locale_registration_stays_visible_under_launchd(self):
        with environ(LANG="zh_CN.UTF-8", TZ="Asia/Shanghai"):        # the Agent's Terminal shell
            rc, key = self.register()
        self.assertEqual((rc, key), (0, "cli:job1"))
        with environ():                                               # serve under launchd: no LANG, no TZ
            for _ in range(3):
                self.assertEqual(self.ids(), ["cli:job1"])

    def test_c_locale_other_tz_registration_stays_visible(self):
        with environ(LANG="en_US.UTF-8", TZ="UTC"):
            self.assertEqual(self.register()[0], 0)
        with environ():
            self.assertEqual(self.ids(), ["cli:job1"])

    def test_exit_removes_the_item(self):
        with environ(LANG="zh_CN.UTF-8"):
            self.assertEqual(self.register()[0], 0)
        with environ():
            self.assertEqual(self.ids(), ["cli:job1"])
            self._reap()
            del self.ps.rows[self.proc.pid]
            b = self.board()
            self.assertEqual(b.msg()["tasks"], [])
            self.assertFalse(b.has_running_work())
        self.assertEqual(list((self.root / "agentperm" / "busy").glob("*.json")), [])

    def test_zombie_is_removed(self):
        with environ(LANG="zh_CN.UTF-8"):
            self.assertEqual(self.register()[0], 0)
        with environ():
            self.ps.rows[self.proc.pid]["stat"] = "Z"
            self.assertFalse(self.board().has_running_work())


class LinuxPidRegistration(Base):
    def test_visible_until_exit(self):
        self.assertEqual(self.register()[0], 0)
        for _ in range(3):
            self.assertEqual(self.ids(), ["cli:job1"])
        self.proc.kill()
        self.proc.wait()
        b = self.board()
        self.assertEqual(b.msg()["tasks"], [])
        self.assertFalse(b.has_running_work())

    def test_zombie_registration_is_cleared(self):
        self.assertEqual(self.register()[0], 0)
        self.proc.kill()
        deadline = time.time() + 5
        while time.time() < deadline and probe.Processes().identity(self.proc.pid):
            time.sleep(0.05)                                          # killed, not reaped: a zombie
        b = self.board()
        self.assertFalse(b.has_running_work())
        self.assertEqual(list((self.root / "agentperm" / "busy").glob("*.json")), [])

    def test_reused_pid_registration_is_cleared(self):
        it = busy.item("cli:old", None, "ceo", "old job", pid=self.proc.pid, ns=busy.pidns())
        it["proc_start"] = "1"                                        # the pid now belongs to another process
        busy.write_item(self.root, it)
        self.assertFalse(self.board().has_running_work())


class Progress(Base):
    def test_running_time_and_report_last_line(self):
        rep = self.root / "REPORT.md"
        rep.write_text("# 报告\n\n步骤 1 完成\n", encoding="utf-8")
        self.assertEqual(self.register(str(rep))[0], 0)
        b = self.board()
        t = b.msg()["tasks"][0]
        self.assertEqual(t["progress"], "步骤 1 完成")
        self.assertLessEqual(t["since"], time.time())
        with rep.open("a", encoding="utf-8") as f:
            f.write("- 步骤 2：已处理 30/100，日志在 /home/alice/run.log\n")
        t = self.board().msg()["tasks"][0]
        self.assertTrue(t["progress"].startswith("步骤 2：已处理 30/100"))
        self.assertNotIn("/home/alice", t["progress"])
        with rep.open("a", encoding="utf-8") as f:
            f.write("x" * 5000 + "\x1b[31m\n")
        t = self.board().msg()["tasks"][0]
        self.assertLessEqual(len(t["progress"]), busy.PROGRESS_MAX)
        self.assertNotIn("\x1b", t["progress"])

    def test_symlink_report_is_not_read(self):
        real = self.root / "secret.md"
        real.write_text("不该显示\n", encoding="utf-8")
        link = self.root / "REPORT.md"
        link.symlink_to(real)
        self.assertEqual(self.register(str(link))[0], 0)
        self.assertNotIn("progress", self.board().msg()["tasks"][0])

    def test_cli_list_shows_running_time_and_progress(self):
        rep = self.root / "REPORT.md"
        rep.write_text("进行到第三步\n", encoding="utf-8")
        self.assertEqual(self.register(str(rep))[0], 0)
        with mock.patch("agentj.cli._ctl_quiet", return_value=None), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(busy.cmd_busy(NS(busy_cmd="list", no_units=True, json=False)), 0)
        line = [x for x in out.getvalue().splitlines() if "长任务" in x][0]
        self.assertIn("进行到第三步", line)
        self.assertRegex(line, r"已运行 .*running ")


if __name__ == "__main__":
    unittest.main()
