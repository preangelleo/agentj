"""vr-oc-fence-prepare-1225: a student's Mac, isolation on, OpenCode 2.6.7: 「OpenCode 还没准备好…AJ_START_OPENCODE_PREPARE…unknown」.

- the hook script the plugin runs reaches Agent J also where the fence hides the processes above it (macOS);
- the phone names the reason it did not start (one of six) with one line to paste, never "unknown";
- `agentj doctor` finds the same six and says the same words;
- a failed start changes no setting, and `agentj service restart` says what it waits for."""
import _hermetic  # noqa: F401,I001
import argparse
import contextlib
import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import cli, doctor, fence, isolation, main_opencode_hook as hook, opencode_start, preferences, service, service_recovery  # noqa: E402
from agentj import shared_hook, startup_help, update  # noqa: E402
from agentj import agent_opencode as oc  # noqa: E402
from agentj.state import _write_private  # noqa: E402
import test_p426_opencode_subagents as p426  # noqa: E402

# What the macOS fence does to the hook (`deny process-info*` outside the sandbox; no /proc): the walk up gets no answer.
MAC = """import builtins, runpy, sys
real = builtins.open
def closed(p, *a, **k):
    if str(p).startswith('/proc/'):
        raise FileNotFoundError(p)
    return real(p, *a, **k)
builtins.open = closed
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""


class HookScript(unittest.TestCase):
    def test_reaches_agent_j_when_the_processes_above_cannot_be_read(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as d, socket.socket(socket.AF_UNIX) as s:
            channel = shared_hook.channel_path(d, "opencode")
            s.bind(str(channel))
            s.listen()
            s.settimeout(20)
            p = subprocess.Popen([sys.executable, "-c", MAC, shared_hook.__file__, str(channel)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
            p.stdin.write(b'{"hook_event_name": "SharedGuardReady", "cwd": "/x"}')
            p.stdin.close()
            try:
                peer, _ = s.accept()
            except TimeoutError:
                self.fail("the hook gave up before it asked Agent J")
            with peer, peer.makefile("rb") as f:
                self.assertEqual(json.loads(f.readline())["hook_event_name"], "SharedGuardReady")
                peer.sendall(b"{}\n")
            self.assertEqual(p.wait(20), 0)


class Lab(p426.ChainBase):
    FAKE, LOGNAME = "fakeopencode2.py", ".oc2.jsonl"

    def other(self):
        """Another Agent J's plugin in the folder above ours."""
        return hook.install(self.work.parent, self.work.parent / "seat2/agentperm/shared-opencode.sock")

    def program(self, text):
        exe = self.work.parent / "broken"
        exe.write_text("#!/bin/sh\n" + text)
        exe.chmod(0o700)
        os.environ["AGENTJ_OPENCODE_BIN"] = str(exe)

    def isolated(self):
        """The phone's switch, as it is stored. False: no fence on this machine."""
        if fence.problem(self.st, str(self.work)):
            return False
        preferences.ensure()
        preferences.path().write_text(preferences.edit(preferences.path().read_text(), isolation.KEY, True))
        _write_private(isolation.choice_path(self.st), json.dumps(isolation.record(True)).encode())
        self.assertTrue(self.st.agent_config()["fence"])
        return True

    def blocked(self):
        """The fence starts programs, but not the hook: what a sandbox that closes the channel looks like from outside."""
        real = fence.wrap
        return mock.patch.object(fence, "wrap", lambda st, argv, *a, **k: ["/bin/false"] if str(shared_hook.__file__) in argv
                                 else real(st, argv, *a, **k))


class Phone(Lab, unittest.TestCase):
    def said(self, cause, code, *more, lang=None):
        got = []

        async def script(c):
            if lang:
                c.host.lang = lang
            await c.say("你好")
            await c.wait(lambda: any("AJ_START_" in m for m in c.msgs()))
            got.append(next(m for m in c.msgs() if "AJ_START_" in m))
            self.assertEqual(c.host.agent.readiness(), {"ready": False, "code": cause, "model_recovery": None})
        preferences.ensure()
        before = preferences.path().read_bytes()
        with mock.patch.object(oc, "CONNECT_WAIT", 2):
            self.run_chain(script)
        self.assertEqual(preferences.path().read_bytes(), before, "a failed start never goes back to the shared session by itself")
        text = got[0]
        self.assertIn(f"AJ_START_OPENCODE_{code}", text)
        self.assertNotIn("unknown", text)
        self.assertIn(startup_help.WHY[cause][1 if lang else 0].split("{")[0], text)
        self.assertEqual(text.count("```sh\n"), 1)
        for word in more:
            self.assertIn(word, text)
        return text

    def silent(self):
        """OpenCode runs, the plugin never reports."""
        return mock.patch.object(hook, "install", lambda directory, channel: None)

    def test_plugin_of_another_folder(self):
        path = self.other()
        with self.silent():
            self.said("plugin", "PREPARE", "没有交给它", f"rm -rf {path.parent} && agentj service restart")
        self.assertIn('"agent_prepare_fail"', self.st.log_path.read_text())

    def test_the_fence_closes_the_way(self):
        if not self.isolated():
            self.skipTest("no fence here")
        with self.silent(), self.blocked():
            text = self.said("fence", "PREPARE", "agentj config set agent.isolation false")
        self.assertIn("手机", text, "the owner decides, on the phone")

    def test_it_was_only_slow(self):
        with self.silent():
            self.said("slow", "PREPARE", "agentj service restart")

    def test_english(self):
        with self.silent():
            self.said("slow", "PREPARE", "not delivered", lang="en")

    def test_the_interface_answers_something_else(self):
        with mock.patch.object(oc.Client, "request", mock.AsyncMock(return_value=(500, None))):
            self.said("api", "PREPARE", "opencode upgrade")

    def test_it_ends_at_once(self):
        self.program("echo made-up-secret >&2; exit 3\n")
        self.assertNotIn("made-up-secret", self.said("exited", "LISTEN", "opencode serve"))

    def test_the_service_finds_no_program(self):
        with mock.patch.object(oc, "_bin", return_value=None), mock.patch("agentj.olares_runtime.prepare", return_value=True):
            self.said("missing", "LAUNCH", "agentj service install")


class Doctor(Lab, unittest.TestCase):
    def row(self, live=None):
        with mock.patch.object(doctor, "_serve_status", return_value=live and {"harness_readiness": live}):
            return doctor.check_opencode(self.st)

    def same(self, cause, row, status="fail"):
        self.assertEqual((row["id"], row["status"]), ("opencode", status))
        zh, en, line, _, _ = startup_help.WHY[cause]
        for words in (zh, en):
            self.assertIn(words.split("{")[0], row["summary"])
        self.assertIn(line.split("{")[0], row["hint"])

    def test_it_starts(self):
        self.assertEqual(self.row()["status"], "ok")
        self.assertEqual(self.row({"ready": True, "code": "adapter_ready"})["status"], "ok")

    def test_a_dead_plugin_of_ours_goes_by_itself(self):
        old = hook.install(self.work.parent, self.st.perm_dir / "shared-opencode.sock")
        self.assertEqual(self.row()["status"], "ok")
        self.assertTrue(old.exists(), "doctor only looks")

    def test_each_reason(self):
        with mock.patch.object(opencode_start, "start_probe", return_value={"secs": 1, "reason": "start_timeout"}):
            self.same("slow", self.row())
        for last in ("api", "missing", "exited"):        # it starts from here; the service said no at the last message
            self.same(last, self.row({"ready": False, "code": last}), "warn")
        self.assertEqual(self.row({"ready": False, "code": "plugin"})["status"], "ok")
        path = self.other()
        self.same("plugin", self.row())
        self.assertEqual(update.upgrade_blockers([self.row()]), ([], ["opencode"]), "an upgrade is never rolled back for it")
        path.unlink()
        if self.isolated():
            self.assertEqual(self.row()["status"], "ok")
            with self.blocked():
                self.same("fence", self.row())
            with mock.patch.object(fence, "problem", return_value="no_bwrap"):
                self.assertIsNone(self.row(), "nothing starts in a fence that does not; the isolation row says so")
        with mock.patch.object(opencode_start, "_answers", mock.AsyncMock(return_value="start_failed")):
            self.same("api", self.row())
        self.program("exit 3\n")
        self.same("exited", self.row())
        with mock.patch.object(opencode_start, "_exe", return_value=None):
            self.same("missing", self.row())

    def test_only_for_an_opencode_agent_j_starts(self):
        for over in ({"kind": "claude"}, {"session_mode": "shared", "shared_opencode_port": 4096}):
            with mock.patch.object(type(self.st), "agent_config", return_value={**self.st.agent_config(), **over}):
                self.assertIsNone(doctor.check_opencode(self.st))


class Left(unittest.TestCase):
    def test_the_line_can_only_remove_our_plugin_folder(self):
        for at in ("", "/home/x/coding", "/home/x/a b"):
            line = startup_help.why("plugin", at)[2].partition(" && ")[0]
            self.assertTrue(line.startswith("rm -rf ") and line.endswith("/agentj-dispatch"), line)

    def test_the_global_plugin_folder_counts_too(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as d, mock.patch.dict(os.environ, XDG_CONFIG_HOME=d + "/cfg"):
            root = pathlib.Path(d).resolve()
            (root / "work").mkdir()
            made = hook.install(root / "old", root / "perm/shared-opencode.sock")
            to = root / "cfg/opencode/plugins/agentj-dispatch/index.js"
            to.parent.mkdir(parents=True)
            made.rename(to)
            channel = root / "perm/control-1/shared-opencode.sock"
            self.assertEqual(hook.left(root / "work", channel), [], "dead and ours: the next start removes it")
            self.assertEqual(hook.left(root / "work", root / "other/shared-opencode.sock"), [to])
            hook.install(root / "work", channel)
            self.assertFalse(to.exists())


class Restart(unittest.TestCase):
    """`agentj service restart` stood still for minutes without a word: it waits for running work."""
    def run_it(self, restart):
        """→ what the terminal shows before the restart, and how the command ends."""
        err, before = io.StringIO(), []
        with mock.patch.object(service, "restart", lambda st: before.append(err.getvalue()) or restart()), \
                mock.patch.object(cli.names, "serve_answers", return_value=False), mock.patch.object(service, "platform", return_value="macos"), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            try:
                cli.cmd_service(argparse.Namespace(mode="restart"))
            except SystemExit as e:
                return before[0], str(e.code)
        return before[0], ""

    def test_it_says_what_it_waits_for_and_how_long(self):
        words, end = self.run_it(lambda: {"name": "x"})
        self.assertEqual(end, "")
        for x in ("正在等旧程序退出", f"{service_recovery.READY_LIMIT // 60} 分钟", "/stop"):
            self.assertIn(x, words)

    def test_the_end_of_the_wait_names_the_next_step(self):
        for error, step in ((service.ServiceError("maintenance_busy"), "空闲后重试"),
                            (subprocess.TimeoutExpired(["launchctl"], 30), "agentj doctor")):
            self.assertIn(step, self.run_it(mock.Mock(side_effect=error))[1])


class Fence(unittest.TestCase):
    def test_the_real_hook_through_the_real_fence(self):
        with tempfile.TemporaryDirectory() as d:
            st = p426._state(d)
            work = pathlib.Path(d) / "work"
            work.mkdir()
            on = fence.problem(st, str(work)) is None
            st.perm_dir.mkdir(exist_ok=True)
            self.assertTrue(opencode_start.hook_passes(st, {"dir": str(work), "fence": on}))
            self.assertEqual([p.name for p in st.perm_dir.glob("control-*")], [], "nothing kept")
            with mock.patch.object(fence, "wrap", side_effect=OSError("a symbolic link")):
                self.assertTrue(opencode_start.hook_passes(st, {"dir": str(work), "fence": True}), "not tried is not blocked")


if __name__ == "__main__":
    unittest.main()
