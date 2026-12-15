"""0.31.19 S4 code:ctl-claim-0319 — Fable audit round 2, R2-A (non-conflicting part) and R2-G.

R2-A: control.sock's one-time claim (and every `has_tty` "owner at the computer" check) only proved "not in the Agent's
process tree, no harness marker". An Agent could leave the tree with `env -i setsid sh -c '…' &`, `systemd-run --user`,
`at now`, and add a terminal with `script -qfc`; the orphan claimed and `config_apply` changed security keys with no card.
`ctl_auth.detached(pid)` now refuses, on top of `refusal()`:
  - a caller still in serve's own systemd unit or an agentj-work scope after leaving serve's tree      → "agent"
  - a caller in a systemd-run (`run-*.service`), at or cron unit that serve itself is not in           → "detached"
  - an emptied environment (`env -i`: no HOME)                                                          → "detached"
  - a caller whose session leader was handed to the service manager (setsid, double fork, systemd-run;
    Linux PID 1 / `systemd --user`, macOS launchd PID 1)                                                → "detached"
Unknown facts never refuse (no new lock-out); serve's own session and a gone session leader are not judged.
The owner's real terminals — a terminal emulator's shell, tmux / zellij / herdr panes (herdr runs as a user service),
an ssh login, a foreground serve's own terminal — still claim (12-08 ruling: local terminal runs directly).
Not done here (waits for the chairman): "with a paired remote, security keys always become a phone card".

R2-G: a hook-token holder that descends from the served Claude process but is not hook-shaped (a process its Bash tool
started) could send `UserPromptSubmit` and become "the owner typing at the terminal" (taint cleared). `authentic` now
applies `_own_hook_process` to UserPromptSubmit from a descendant.
"""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP  # noqa: E402
import asyncio
import contextlib
import json
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agentj import ctl_auth, shared
from agentj.state import State

from test_p139 import CLIENT, alive

LINUX = sys.platform.startswith("linux")
U = "/user.slice/user-1000.slice/user@1000.service"
SERVE_CG = U + "/app.slice/agentj.service"
FULL = {"HOME", "PATH", "USER", "LOGNAME", "XDG_RUNTIME_DIR", "TERM"}
MGR = 50                                   # the per-user `systemd --user` manager (a subreaper)
SERVE = 60


def world(procs, platform="linux", serve=SERVE):
    """ctl_auth's process readers over a stand-in table: pid -> dict(ppid, sid, cg, env, comm). Missing = unknown."""
    procs = {MGR: dict(ppid=1, sid=MGR, cg=U + "/init.scope", env=None, comm="systemd"),
             serve: dict(ppid=MGR, sid=serve, cg=SERVE_CG, env=None, comm="agentj"), **procs}
    get = lambda pid, k: (procs.get(pid) or {}).get(k)   # noqa: E731

    def chain(pid):
        out = []
        while isinstance(pid, int) and pid > 1 and pid in procs and len(out) < 32:
            out.append(pid)
            pid = get(pid, "ppid")
        return out
    with contextlib.ExitStack() as stack:          # a reader missing (base code) must not leave the others patched
        if platform != "linux":
            stack.enter_context(patch.object(ctl_auth, "sys", types.SimpleNamespace(platform=platform)))
        for name, fn in (("_cgroup", lambda p: get(p, "cg") if platform == "linux" else None),
                         ("_environ", lambda p: get(p, "env")), ("_sid", lambda p: get(p, "sid")),
                         ("_ppid", lambda p: get(p, "ppid")), ("_comm", lambda p: get(p, "comm") or ""),
                         ("ancestors", chain)):
            stack.enter_context(patch.object(ctl_auth, name, fn))
        return stack.pop_all()


def judge(procs, pid=100, **kw):
    with world(procs, **kw):
        return ctl_auth.detached(pid, SERVE)


class DetachedLaunches(unittest.TestCase):
    """The five round-2 escape shapes (repro r2_ctl / r2_claim / r2_claim_tty) on stand-in /proc views."""
    CLAUDE_CG = U + "/app.slice/app-Hyprland-foot-1a2b.scope"      # the served Claude runs in the owner's terminal

    def test_env_i_setsid_orphan_is_refused(self):
        # `env -i setsid sh -c 'exec …' &`: its own session leader, handed to systemd --user, empty environment
        orphan = {100: dict(ppid=MGR, sid=100, cg=self.CLAUDE_CG, env=set(), comm="sh")}
        self.assertEqual(judge(orphan), "detached")
        orphan[100]["env"] = set(FULL)                 # environment refilled: the session leader still gives it away
        self.assertEqual(judge(orphan), "detached")

    def test_env_i_orphan_whose_leader_is_gone_is_refused_by_its_environment(self):
        # double fork after setsid: the leader has exited, so only the emptied environment is left as evidence
        self.assertEqual(judge({100: dict(ppid=MGR, sid=99, cg=self.CLAUDE_CG, env={"PATH"}, comm="python3")}), "detached")

    def test_systemd_run_user_is_refused(self):
        for cg in (U + "/app.slice/run-u123.service", U + "/app.slice/run-r0f3a9c1d2e4b5a6.service"):
            with self.subTest(cg):
                # full environment, and the unit's main process is not a session leader under the manager here
                self.assertEqual(judge({100: dict(ppid=90, sid=90, cg=cg, env=set(FULL), comm="agentj"),
                                        90: dict(ppid=MGR, sid=90, cg=cg, env=set(FULL), comm="sh")}, pid=100), "detached")
        # `systemd-run --user --unit=anything` (no run-* name): services start as session leaders under the manager
        self.assertEqual(judge({100: dict(ppid=MGR, sid=100, cg=U + "/app.slice/x.service", env=set(FULL))}), "detached")

    def test_at_and_cron_jobs_are_refused(self):
        for cg in ("/system.slice/atd.service", "/system.slice/cronie.service", "/system.slice/cron.service",
                   "/system.slice/crond.service"):
            with self.subTest(cg):
                self.assertEqual(judge({100: dict(ppid=80, sid=80, cg=cg, env=set(FULL), comm="sh"),
                                        80: dict(ppid=1, sid=80, cg=cg, env=None, comm="atd")}), "detached")

    def test_script_qfc_pty_is_not_the_owners_terminal(self):
        # `env -i PATH=/usr/bin setsid script -qfc '…' /dev/null &`: the caller leads a new pty session under `script`
        procs = {100: dict(ppid=101, sid=100, cg=self.CLAUDE_CG, env={"PATH", "SHELL", "TERM"}, comm="sh"),
                 101: dict(ppid=MGR, sid=101, cg=self.CLAUDE_CG, env={"PATH"}, comm="script")}
        with world(procs), patch.object(ctl_auth, "_has_tty", return_value=True):
            self.assertEqual(ctl_auth.detached(100, SERVE), "detached")
            self.assertFalse(ctl_auth.has_tty(100))     # a pty alone no longer reads as the owner at the computer

    def test_owned_agent_escapes_stay_in_serves_unit(self):
        # serve's own harness left the tree (setsid + double fork), environment refilled, under `script`: its cgroup tells
        procs = {100: dict(ppid=101, sid=100, cg=SERVE_CG, env=set(FULL), comm="sh"),
                 101: dict(ppid=MGR, sid=101, cg=SERVE_CG, env=set(FULL), comm="script")}
        self.assertEqual(judge(procs), "agent")
        self.assertEqual(judge({100: dict(ppid=MGR, sid=9, cg=U + "/app.slice/agentj-work-4141.scope", env=set(FULL))}),
                         "agent")

    def test_bad_pid_is_unverifiable(self):
        for pid in (None, 0, 1, -3, True, "100"):
            self.assertEqual(ctl_auth.detached(pid, SERVE), "unverifiable")


class OwnerTerminals(unittest.TestCase):
    """Positive: the 12-08 ruling — what the owner types in a real terminal still claims directly."""

    def test_herdr_pane_under_a_user_service(self):
        # this host's own layout: the herdr server is a systemd user service, panes are bash session leaders under it
        cg = U + "/app.slice/herdr.service"
        self.assertIsNone(judge({100: dict(ppid=110, sid=110, cg=cg, env=set(FULL), comm="agentj"),
                                 110: dict(ppid=120, sid=110, cg=cg, env=set(FULL), comm="bash"),
                                 120: dict(ppid=MGR, sid=120, cg=cg, env=set(FULL), comm="herdr")}))

    def test_terminal_emulator_tmux_zellij(self):
        for host_comm, cg in (("foot", U + "/app.slice/app-Hyprland-xdg\\x2dterminal\\x2dexec-899090f3.scope"),
                              ("kitty", U + "/app.slice/app-kitty@3.service"),
                              ("gnome-terminal-", U + "/app.slice/app-gnome-org.gnome.Terminal-1.scope"),
                              ("tmux: server", U + "/app.slice/tmux-spawn-6f2c.scope"),
                              ("zellij", U + "/app.slice/app-Hyprland-foot-1a2b.scope")):
            with self.subTest(host_comm):
                self.assertIsNone(judge({100: dict(ppid=110, sid=110, cg=cg, env=set(FULL), comm="agentj"),
                                         110: dict(ppid=120, sid=110, cg=cg, env=set(FULL), comm="zsh"),
                                         120: dict(ppid=MGR, sid=120, cg=cg, env=set(FULL), comm=host_comm)}))

    def test_ssh_login(self):
        cg = "/user.slice/user-1000.slice/session-2338.scope"
        self.assertIsNone(judge({100: dict(ppid=110, sid=110, cg=cg, env=set(FULL) | {"SSH_CONNECTION"}),
                                 110: dict(ppid=120, sid=110, cg=cg, env=set(FULL) | {"SSH_CONNECTION"}, comm="bash"),
                                 120: dict(ppid=130, sid=130, cg=cg, env=None, comm="sshd-session"),   # not dumpable
                                 130: dict(ppid=1, sid=130, cg=cg, env=None, comm="sshd-session")}))
        # `ssh host agentj …` without -t: no terminal, the command leads its session under sshd — still not detached
        self.assertIsNone(judge({100: dict(ppid=120, sid=100, cg=cg, env=set(FULL)),
                                 120: dict(ppid=130, sid=130, cg=cg, env=None, comm="sshd-session"),
                                 130: dict(ppid=1, sid=130, cg=cg, env=None, comm="sshd-session")}))

    def test_foreground_serve_shares_the_terminal_and_unknowns_never_refuse(self):
        cg = U + "/app.slice/app-Hyprland-foot-1a2b.scope"
        procs = {SERVE: dict(ppid=110, sid=110, cg=cg, env=set(FULL), comm="agentj"),
                 100: dict(ppid=110, sid=110, cg=cg, env=set(FULL), comm="agentj"),
                 110: dict(ppid=MGR, sid=110, cg=cg, env=set(FULL), comm="bash")}    # leader under the manager, but
        self.assertIsNone(judge(procs))                                              # it is serve's own session
        self.assertIsNone(judge({100: dict(ppid=None, sid=None, cg=None, env=None)}))    # nothing readable
        self.assertIsNone(judge({100: dict(ppid=110, sid=110, cg=cg, env=set(FULL)),
                                 110: dict(ppid=None, sid=110, cg=cg, env=set(FULL))}))  # leader's parent unknown

    def test_serve_itself_is_not_judged(self):
        self.assertIsNone(judge({}, pid=SERVE))


class MacOS(unittest.TestCase):
    """No cgroups on macOS: the session leader's parent (launchd = PID 1) and the environment decide. Pure function here;
    the M1 run is not part of this ticket (REPORT not_run)."""

    def test_terminal_app_iterm_tmux_claim(self):
        for parent in ("Terminal", "iTermServer-3.5", "tmux"):
            with self.subTest(parent):
                self.assertIsNone(judge({100: dict(ppid=110, sid=110, env=set(FULL), comm="agentj"),
                                         110: dict(ppid=120, sid=110, env=set(FULL), comm="login"),
                                         120: dict(ppid=1, sid=120, env=set(FULL), comm=parent)}, platform="darwin"))

    def test_launchd_job_at_and_setsid_orphans_are_refused(self):
        # launchd agent / atrun / `setsid sh -c … &`: the session leader is a direct child of launchd
        self.assertEqual(judge({100: dict(ppid=1, sid=100, env=set(FULL), comm="sh")}, platform="darwin"), "detached")
        self.assertEqual(judge({100: dict(ppid=110, sid=110, env=set(FULL)),
                                110: dict(ppid=1, sid=110, env=set(FULL), comm="atrun")}, platform="darwin"), "detached")
        self.assertEqual(judge({100: dict(ppid=1, sid=99, env={"PATH"})}, platform="darwin"), "detached")
        # a name that only means "systemd" on Linux is no manager on macOS
        self.assertIsNone(judge({100: dict(ppid=110, sid=110, env=set(FULL)),
                                 110: dict(ppid=120, sid=110, env=set(FULL)),
                                 120: dict(ppid=1, sid=120, env=set(FULL), comm="systemd")}, platform="darwin"))


def _comm(pid):
    with contextlib.suppress(OSError):
        return Path(f"/proc/{pid}/comm").read_text().strip()
    return ""


def _settled(pid, t=5.0):
    """Judge a child only once it runs `sleep` (mid-exec /proc reads can fail and read as "unreadable")."""
    end = time.monotonic() + t
    while time.monotonic() < end:
        if _comm(pid) == "sleep" and ctl_auth._environ(pid) is not None:
            return pid
        time.sleep(.05)
    raise AssertionError("child never settled")


def _wait_pidfile(path, t=5.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        with contextlib.suppress(OSError, ValueError):
            return _settled(int(Path(path).read_text().strip()))
        time.sleep(.05)
    raise AssertionError("detached child never wrote its pid")


@unittest.skipUnless(LINUX, "real /proc")
class RealProcesses(unittest.TestCase):
    """The repro commands themselves, on this machine, judged as serve would (this test process = serve). Nothing is sent
    to any real socket and no unit is started (systemd-run / at stay stand-in only)."""

    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="aj0319c-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.pids = []

    def tearDown(self):
        for pid in self.pids:
            with contextlib.suppress(OSError):
                os.kill(pid, 9)
        for pid in self.pids:
            for _ in range(50):
                if not alive(pid):
                    break
                time.sleep(.05)
        self.assertEqual([p for p in self.pids if alive(p)], [], "no process left behind")

    def spawn(self, cmd):
        pidfile = self.d / f"pid{len(self.pids)}"
        subprocess.run(["sh", "-c", cmd.format(pidfile=pidfile)], check=True, timeout=10)
        pid = _wait_pidfile(pidfile)
        self.pids.append(pid)
        return pid

    def test_r2_claim_orphan(self):
        b = self.spawn("env -i setsid sh -c 'echo $$ > {pidfile}; exec sleep 20' >/dev/null 2>&1 &")
        self.assertIsNone(ctl_auth.refusal(b, os.getpid(), ()))        # the round-2 finding: refusal() alone lets it in
        self.assertEqual(ctl_auth.detached(b), "detached")

    def test_r2_claim_tty_script(self):
        if not shutil.which("script"):
            self.skipTest("util-linux script(1) not installed")
        b = self.spawn("env -i PATH=/usr/bin:/bin setsid script -qfc 'echo $$ > {pidfile}; exec sleep 20' /dev/null "
                       ">/dev/null 2>&1 &")
        for _ in range(100):
            with contextlib.suppress(OSError):
                if os.readlink(f"/proc/{b}/fd/0").startswith("/dev/pts/"):
                    break
            time.sleep(.05)
        self.assertIsNone(ctl_auth.refusal(b, os.getpid(), ()))
        self.assertTrue(getattr(ctl_auth, "_has_tty", ctl_auth.has_tty)(b))   # the round-2 finding: a pty on stdin
        self.assertEqual(ctl_auth.detached(b), "detached")
        self.assertFalse(ctl_auth.has_tty(b))

    def test_setsid_with_the_environment_kept(self):
        b = self.spawn("env -i HOME=\"$HOME\" PATH=\"$PATH\" setsid sh -c 'echo $$ > {pidfile}; exec sleep 20' "
                       ">/dev/null 2>&1 &")
        up = int(Path(f"/proc/{b}/stat").read_text().rsplit(")", 1)[1].split()[1])
        if not (up == 1 or _comm(up) == "systemd"):
            self.skipTest("this runner reaps orphans itself (no systemd --user / PID 1 reaper)")
        self.assertEqual(ctl_auth.detached(b), "detached")

    def test_owner_terminal_shell(self):
        # a terminal emulator (here: this process) starts a shell as session leader on a fresh pty; it reads as the owner
        m, s = pty.openpty()
        self.addCleanup(os.close, m)
        env = {k: v for k, v in os.environ.items() if k not in ctl_auth.AGENT_ENV}
        p = subprocess.Popen(["sleep", "20"], stdin=s, stdout=subprocess.DEVNULL, start_new_session=True, env=env)
        os.close(s)
        self.pids.append(p.pid)
        self.addCleanup(p.wait)
        _settled(p.pid)
        self.assertIsNone(ctl_auth.refusal(p.pid, -1, ()))             # serve is elsewhere; this process is the emulator
        self.assertIsNone(ctl_auth.detached(p.pid))
        self.assertTrue(ctl_auth.has_tty(p.pid))


@unittest.skipUnless(LINUX, "real /proc")
class ClaimOverSocket(unittest.IsolatedAsyncioTestCase):
    """The real Host.on_ctl: an `env -i setsid` client is refused the claim, and its security change becomes the owner's
    card; an owner terminal shell still claims."""

    async def asyncSetUp(self):
        t = tempfile.TemporaryDirectory(prefix="aj0319s-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.assertNotEqual(os.path.realpath(self.root), os.path.realpath(os.path.expanduser("~")))
        env = patch.dict(os.environ, {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / ".config"),
                                      "AGENTJ_STATE_DIR": str(self.root / "s")})
        env.start()
        self.addCleanup(env.stop)
        from agentj import preferences as p
        self.p = p
        self.st = State()
        self.st.init()
        p.ensure()
        self.st.devices_path.write_text(json.dumps({"d" * 16: {"name": "phone"}}))
        from agentj.serve import Host
        self.host = Host(self.st, read_stdin=False)
        self.server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))
        self.pids = []

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        for pid in self.pids:
            for _ in range(50):
                if not alive(pid):
                    break
                await asyncio.sleep(.1)
        self.assertEqual([p for p in self.pids if alive(p)], [], "no client left behind")

    async def run_client(self, reqs, argv0):
        res = self.root / "client.json"
        res.unlink(missing_ok=True)
        args = [sys.executable, "-c", CLIENT, str(Path(ctl_auth.__file__).parents[1]), str(self.st.root), json.dumps(reqs),
                str(res)]
        p = await asyncio.create_subprocess_exec(*argv0, *args, **({"env": {k: v for k, v in os.environ.items()
                                                                             if k not in ctl_auth.AGENT_ENV}}
                                                                    if not argv0 else {}))
        await p.wait()
        for _ in range(200):
            if res.exists():
                break
            await asyncio.sleep(.05)
        d = json.loads(res.read_text())
        self.pids.append(d["pid"])
        return d["out"]

    def refused(self):
        return [json.loads(x).get("reason") for x in self.st.log_path.read_text().splitlines() if '"ctl_refused"' in x]

    async def test_env_i_client_is_refused_and_security_keys_go_to_the_phone(self):
        out, = await self.run_client([{"cmd": "claim"}], ["env", "-i", "PATH=/usr/bin:/bin"])
        self.assertEqual((out.get("error"), out.get("why")), ("claim_refused", "detached"))
        self.host.ask = AsyncMock(return_value={"behavior": "deny"})
        raw = self.p.edit(self.p.read()[0], "agent.high_risk_warnings", True)
        out, = await self.run_client([{"cmd": "config_apply", "raw": raw}], ["env", "-i", "PATH=/usr/bin:/bin"])
        self.assertEqual(out.get("code"), "owner_approval", out)
        for _ in range(50):
            if self.host.ask.await_count:
                break
            await asyncio.sleep(.05)
        self.host.ask.assert_awaited_once()
        self.assertFalse(self.p.get(self.host.preferences, "agent.high_risk_warnings"))
        self.assertEqual(self.refused().count("detached"), 2)

    async def test_owner_terminal_client_still_claims(self):
        out, = await self.run_client([{"cmd": "claim"}], [])
        self.assertTrue(out.get("ok"), out)


class HookShape(unittest.TestCase):
    """R2-G: UserPromptSubmit from a token holder below the served Claude that is not Claude's own hook process."""
    CLAUDE = 4000

    def agent(self):
        a = object.__new__(shared.SharedClaudeAgent)
        a.session = {"sessionId": "owner", "pid": self.CLAUDE}
        a.hook_token = "tok"
        a.host = types.SimpleNamespace(st=Mock(), emit=Mock())
        return a

    def ev(self, chain, name="UserPromptSubmit", **kw):
        return {"hook_event_name": name, "session_id": "owner", "_agentj_token": "tok", "_agentj_peer": chain[0],
                "_agentj_chain": chain, "prompt": "x", **kw}

    def test_bash_tool_descendant_cannot_send_user_prompt_submit(self):
        a = self.agent()
        exe = {4002: "/usr/bin/python3", 4003: "/usr/bin/bash", 4001: "/usr/bin/sh"}
        with patch("agentj.core.process_evidence.exe", lambda pid: exe.get(pid)):
            # Bash tool → python3 helper → forger: a descendant of Claude, not hook-shaped
            self.assertFalse(a.authentic(self.ev([4010, 4002, 4003, self.CLAUDE])))
            self.assertFalse(a.authentic(self.ev([4010, 4002, self.CLAUDE])))
            reasons = [c.kwargs.get("reason") for c in a.host.st.log.call_args_list if c.args[0] == "shared_hook_refused"]
            self.assertEqual(reasons, ["process", "process"])
            # Claude's own hook (directly, or through /bin/sh) and the served process itself still pass
            self.assertTrue(a.authentic(self.ev([4010, self.CLAUDE])))
            self.assertTrue(a.authentic(self.ev([4010, 4001, self.CLAUDE])))
            self.assertTrue(a.authentic(self.ev([self.CLAUDE])))
            # subagent prompts and other events keep the previous rule (ancestry only)
            self.assertTrue(a.authentic(self.ev([4010, 4002, 4003, self.CLAUDE], agent_id="sub")))
            self.assertTrue(a.authentic(self.ev([4010, 4002, 4003, self.CLAUDE], name="PreToolUse")))


if __name__ == "__main__":
    unittest.main()
