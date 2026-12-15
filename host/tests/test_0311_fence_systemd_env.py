"""P0 SECURITY-1205b: a fenced Agent must not change the environment systemd gives later services, and serve (plus every
agentj process the user manager starts) must not trust what it inherits from that manager.

Entries (measured on a developer Linux box, 0.31.0, see .jarvis/REPORT-P0-envd-1205.md): ~/.config/environment.d (writable), the
session bus /run/user/UID/bus (reachable: SetEnvironment, StartTransientUnit), systemd/private and the runtime unit dirs
(transient, user.control, generator*: writable) — the last three because an ancestor pin `--bind /run /run` for the unit
path /run/systemd/user undid the runtime dir's tmpfs. Unit drop-ins under ~/.config/systemd were already read-only.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401  (never the real ~/.local/state)
from agentj import fence  # noqa: E402
from agentj.state import State  # noqa: E402

UID = os.getuid()
RUN = f"/run/user/{UID}"


def visible_after(argv, target):
    """Replay bwrap's mount ops in order: is the REAL `target` visible at the end (a later recursive bind of an ancestor
    brings back everything a tmpfs hid under it)?"""
    real = True
    for i, x in enumerate(argv):
        if x == "--tmpfs" and fence._under(target, argv[i + 1]):
            real = False
        elif x in ("--bind", "--ro-bind", "--dev-bind") and fence._under(target, argv[i + 2]):
            real = argv[i + 1] == argv[i + 2]
    return real


def bwrap_ok():
    try:
        return sys.platform == "linux" and bool(fence.bwrap_exe()) and subprocess.run(
            [fence.bwrap_exe(), "--dev-bind", "/", "/", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.path.expanduser("~/.cache") if os.path.isdir(
            os.path.expanduser("~/.cache")) else None)
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.home = self.root / "home"
        for d in (".config/systemd/user", ".local/share/systemd"):   # a real home's layout (else ~ itself becomes a view)
            (self.home / d).mkdir(parents=True)
        self.st = State(self.root / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        os.makedirs(self.st.perm_dir, exist_ok=True)
        self.work = self.root / "work"
        self.work.mkdir()

    def argv(self, units, runtime=RUN, env=None):
        e = {**os.environ, "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"), **(env or {})}
        with mock.patch.object(fence, "_manager_unit_paths", return_value=list(units)), \
             mock.patch.object(fence, "control_sockets", return_value=[]), \
             mock.patch.object(fence, "other_states", return_value=[]), \
             mock.patch.object(fence, "ro_trees", return_value=[]), \
             mock.patch.object(fence, "shared_proc_allowed", return_value=False), \
             mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            return fence.bwrap_argv(self.st, str(self.work), home=str(self.home), runtime=runtime, environ=e)


@unittest.skipUnless(sys.platform == "linux" and fence.bwrap_exe(), "needs bubblewrap")
class RuntimeDirStaysHidden(Base):
    """Session bus, systemd/private and the runtime unit dirs live in XDG_RUNTIME_DIR: hidden whole, whatever unit paths
    the live manager reports (every systemd host reports /run/systemd/user)."""

    def test_unit_path_pins_never_undo_the_runtime_tmpfs(self):
        units = ["/run/systemd/user", RUN + "/systemd/user.control", RUN + "/systemd/transient"]
        a = self.argv(units)
        for p in (RUN, RUN + "/bus", RUN + "/systemd/private", RUN + "/systemd/transient", RUN + "/systemd/user.control",
                  RUN + "/systemd/generator.late"):
            self.assertFalse(visible_after(a, p), p)

    def test_mount_order_guard_refuses_a_bind_over_a_hidden_dir(self):
        hidden = str(self.root / "rt")
        os.makedirs(hidden + "/systemd")
        with mock.patch.object(fence, "_tmp_hidden", return_value=[hidden]), \
             mock.patch.object(fence, "service_mounts", return_value=["--bind", str(self.root), str(self.root)]):
            a = self.argv([], runtime=hidden)      # the pin stays, the hidden folder is hidden again after it
        self.assertFalse(visible_after(a, hidden + "/systemd"))
        fence._check_order(["bwrap", "--tmpfs", hidden, "--bind", str(self.root), str(self.root), "--tmpfs", hidden, "--"], [])
        with self.assertRaises(OSError):         # the guard itself: a bind over an earlier hide, never hidden again
            fence._check_order(["bwrap", "--tmpfs", hidden, "--bind", str(self.root), str(self.root), "--"], [])
        with self.assertRaises(OSError):         # hidden data moved out to a visible place
            fence._check_order(["bwrap", "--tmpfs", hidden, "--bind", hidden + "/systemd", str(self.root / "x"), "--"], [])
        with self.assertRaises(OSError):         # a writable bind over an earlier read-only one
            fence._check_order(["bwrap", "--ro-bind", str(self.root / "k"), str(self.root / "k"),
                                "--bind", str(self.root), str(self.root), "--"], [])
        view = ["bwrap", "--tmpfs", hidden, "--remount-ro", hidden, "--bind", hidden + "/systemd", str(self.root / "x"), "--"]
        fence._check_order(view, [])                 # a read-only view hides nothing (R2-3) …
        with self.assertRaises(OSError):              # … unless that view is a hidden dir itself (review R3-3)
            fence._check_order(view, [], [hidden])

    def test_runtime_under_a_pinned_home_folder_stays_hidden(self):   # R2-2 (no logind: XDG_RUNTIME_DIR under HOME)
        rt = self.home / ".cache" / "rt"
        os.makedirs(rt / "systemd" / "transient")
        (rt / "bus").write_text("")
        with mock.patch.object(fence, "_tmp_hidden", return_value=[str(rt)]):
            a = self.argv(["/run/systemd/user"], runtime=str(rt))
        self.assertIn(["--bind", str(self.home / ".ssh"), str(self.home / ".ssh")], [a[i:i + 3] for i in range(len(a))])
        for p in (rt / "bus", rt / "systemd" / "transient"):
            self.assertFalse(visible_after(a, str(p)), p)

    @unittest.skipUnless(bwrap_ok(), "needs a working bwrap")
    def test_runtime_under_local_keeps_local_pinned(self):   # review r4 C1: a skipped pin let `mv ~/.local` through
        rt = self.home / ".local" / "run"
        os.makedirs(rt / "systemd")
        (rt / "bus").write_text("")
        with mock.patch.object(fence, "_tmp_hidden", return_value=[str(rt)]):
            a = self.argv(["/run/systemd/user"], runtime=str(rt))
        r = subprocess.run(a + ["/bin/sh", "-c", ": > %s/ok && echo FENCE_OK; ls -A %s; { mv %s %s.moved && echo MOVED; } "
                                "2>/dev/null; true" % (self.work, rt, self.home / ".local", self.home / ".local")],
                           capture_output=True, text=True, timeout=60)
        self.assertIn("FENCE_OK", r.stdout, r.stderr[-300:])
        self.assertNotIn("MOVED", r.stdout)
        self.assertNotIn("bus", r.stdout)
        self.assertTrue((self.home / ".local" / "share" / "systemd").is_dir())

    def test_stow_style_env_d_link_inside_config_is_accepted(self):   # R2-3: a view's source is read from the host
        cfg = self.home / ".config"
        os.makedirs(cfg / "dotfiles" / "envd")
        if (cfg / "environment.d").exists():
            os.rmdir(cfg / "environment.d")
        os.symlink("dotfiles/envd", cfg / "environment.d")
        a = self.argv([])
        self.assertIn("--remount-ro", a)

    @unittest.skipUnless(bwrap_ok() and (os.path.exists(RUN + "/bus") or os.path.exists(RUN + "/systemd/private")),
                         "needs a live user session bus or manager socket and a working bwrap")
    def test_live_fence_sees_no_bus_or_manager_socket(self):
        a = self.argv(["/run/systemd/user", RUN + "/systemd/user.control", RUN + "/systemd/transient"])
        made = RUN + "/systemd/user.control/zz-agentj-envd-test.service.d"
        self.addCleanup(lambda: os.path.isdir(made) and os.rmdir(made))
        probe = ("for p in {r}/bus {r}/systemd/private {r}/systemd/transient {r}/systemd/user.control; do "
                 "[ -e $p ] && echo SEEN $p; done; mkdir {m} 2>/dev/null && echo MADE; true").format(r=RUN, m=made)
        r = subprocess.run(a + ["/bin/sh", "-c", probe], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        self.assertNotIn("SEEN", r.stdout)
        self.assertNotIn("MADE", r.stdout)
        self.assertFalse(os.path.exists(made))   # nothing reached the real dir


@unittest.skipUnless(sys.platform == "linux" and bwrap_ok(), "needs a working bubblewrap")
class EnvironmentDReadOnly(Base):
    """~/.config/environment.d (and $XDG_CONFIG_HOME's) feeds the user manager's environment at its next start or
    daemon-reload: read-only in the fence, also when it does not exist yet."""

    def run_in(self, a, script):   # positive control first: the fence runs and ordinary folders stay writable
        r = subprocess.run(a + ["/bin/sh", "-c", f": > {self.work}/ok && rm {self.work}/ok && echo FENCE_OK; "
                                + script],
                           capture_output=True, text=True, timeout=60)
        self.assertIn("FENCE_OK", r.stdout, r.stderr[-300:])
        return r

    def test_existing_environment_d_cannot_be_written(self):
        d = self.home / ".config/environment.d"
        d.mkdir()
        r = self.run_in(self.argv([]), f"echo LD_PRELOAD=/x > {d}/90-x.conf && echo WROTE")
        self.assertNotIn("WROTE", r.stdout)
        self.assertEqual(list(d.iterdir()), [])

    def test_missing_environment_d_cannot_be_created(self):
        d = self.home / ".config/environment.d"
        r = self.run_in(self.argv([]), f"mkdir -p {d} && echo AGENTJ_SUDO_BIN=/x > {d}/90-x.conf && echo WROTE")
        self.assertNotIn("WROTE", r.stdout)
        self.assertFalse((d / "90-x.conf").exists())

    def test_xdg_config_home_environment_d_too(self):
        xdg = self.root / "xdg"
        (xdg / "environment.d").mkdir(parents=True)
        r = self.run_in(self.argv([], env={"XDG_CONFIG_HOME": str(xdg)}),
                        f"echo PYTHONPATH=/x > {xdg}/environment.d/90-x.conf && echo WROTE")
        self.assertNotIn("WROTE", r.stdout)

    def test_unit_dropins_stay_read_only(self):   # already closed before this fix; kept as the drop-in entry's case
        d = self.home / ".config/systemd/user/agentj.service.d"
        d.mkdir(parents=True)
        r = self.run_in(self.argv([]), f"printf '[Service]\\nExecStartPre=/bin/true\\n' > {d}/99-x.conf && echo WROTE")
        self.assertNotIn("WROTE", r.stdout)

    def test_authorized_keys_stays_read_only_behind_home_pins(self):   # review F1: append a key → ssh 127.0.0.1
        ssh = self.home / ".ssh"
        ssh.mkdir()
        (ssh / "authorized_keys").write_text("")
        for layout in ("pinned", "view"):
            if layout == "view":   # no ~/.local: HOME itself becomes a view (tmpfs + children bound back)
                shutil.rmtree(self.home / ".local")
            a = self.argv(["/run/systemd/user"])
            r = self.run_in(a, "{ echo k >> %s/authorized_keys && echo WROTE; } 2>/dev/null; true" % ssh)
            self.assertNotIn("WROTE", r.stdout, layout)
            self.assertEqual((ssh / "authorized_keys").read_text(), "", layout)

    def test_missing_authorized_keys_cannot_be_created(self):   # review R2-1: new authorized_keys2 → ssh 127.0.0.1
        for layout in ("no ~/.ssh", "empty ~/.ssh", "view"):
            ssh = self.home / ".ssh"
            if layout == "empty ~/.ssh":
                shutil.rmtree(ssh)
                ssh.mkdir()
            if layout == "view":
                shutil.rmtree(ssh)
                shutil.rmtree(self.home / ".local")
            a = self.argv(["/run/systemd/user"])
            r = self.run_in(a, "for f in authorized_keys authorized_keys2; do { echo k > %s/$f && echo WROTE; } "
                               "2>/dev/null; done; { rm -rf %s && echo GONE; } 2>/dev/null; true" % (ssh, ssh))
            self.assertNotIn("WROTE", r.stdout, layout)
            self.assertNotIn("GONE", r.stdout, layout)
            for f in ("authorized_keys", "authorized_keys2"):
                self.assertEqual((ssh / f).read_text(), "", layout)   # serve's empty placeholder, read-only inside
                self.assertEqual((ssh / f).stat().st_mode & 0o777, 0o600, layout)

    def test_owner_read_only_ssh_folder_is_no_way_round(self):   # review R3-1: same uid can chmod / rm -rf it
        ssh = self.home / ".ssh"
        for keys in (True, False):
            shutil.rmtree(ssh, ignore_errors=True)
            ssh.mkdir()
            if keys:
                (ssh / "authorized_keys").write_text("")
            ssh.chmod(0o500)
            self.addCleanup(lambda: ssh.exists() and ssh.chmod(0o700))
            a = self.argv(["/run/systemd/user"])
            self.assertEqual(ssh.stat().st_mode & 0o777, 0o500)       # the owner's mode is back after the placeholder
            r = self.run_in(a, "chmod 700 %s 2>/dev/null; { echo k > %s/authorized_keys2 && echo WROTE; } 2>/dev/null; "
                               "{ rm -rf %s && echo GONE; } 2>/dev/null; true" % (ssh, ssh, ssh))
            self.assertNotIn("WROTE", r.stdout, keys)
            self.assertNotIn("GONE", r.stdout, keys)
            ssh.chmod(0o700)
            self.assertEqual((ssh / "authorized_keys2").read_text(), "", keys)

    def test_linked_ssh_folder_refuses(self):   # review R3-1: the link itself could be re-pointed inside
        real = self.root / "dotfiles-ssh"
        real.mkdir()
        shutil.rmtree(self.home / ".ssh", ignore_errors=True)
        os.symlink(real, self.home / ".ssh")
        with self.assertRaises(OSError):
            self.argv(["/run/systemd/user"])
        self.assertFalse((real / "authorized_keys2").exists())

    def test_unit_root_linked_into_a_hidden_dir_refuses(self):   # review F2: a link planted while environment.d was writable
        hidden = self.root / "rt"
        (hidden / "planted").mkdir(parents=True)
        (self.home / ".config/environment.d").symlink_to(hidden / "planted")
        with mock.patch.object(fence, "_tmp_hidden", return_value=[str(hidden)]):
            with self.assertRaises(OSError):
                self.argv([], runtime=str(hidden))

    def test_serve_never_writes_there_either(self):
        d = self.home / ".config/environment.d"
        d.mkdir()
        with mock.patch.object(fence, "_manager_unit_paths", return_value=[]):
            self.assertTrue(fence.host_write_refusal(self.st, str(d / "x.conf"), home=str(self.home),
                                                     environ={"HOME": str(self.home)}))


class InheritedEnvironment(unittest.TestCase):
    """Started by the user manager: control variables only from this unit's Environment= / EnvironmentFile (both
    read-only in the fence); the rest of the manager's environment (environment.d, set-environment, a login session's
    import-environment) never steers serve or a job it starts."""

    POISON = {"AGENTJ_TEST": "1", "AGENTJ_SUDO_BIN": "/home/x/.local/bin/sudo", "AGENTJ_UPDATE_URL": "https://evil.example",
              "AGENTJ_STATE_DIR": "/home/x/evil-state", "AGENTJ_OWNER_PATH": "/home/x/evil", "LD_PRELOAD": "/home/x/e.so",
              "PYTHONPATH": "/home/x/py", "GIT_CONFIG_GLOBAL": "/home/x/gitconfig", "BASH_ENV": "/home/x/rc",
              "NODE_OPTIONS": "--require /home/x/e.js", "OPENSSL_CONF": "/home/x/ssl.cnf"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.envfile = pathlib.Path(self.tmp.name) / "agentj.env"
        self.envfile.write_text("# owner's file\nAGENTJ_CLAUDE_BIN=/opt/claude\nexport ANTHROPIC_API_KEY=k\n")
        import pwd
        self.home = pwd.getpwuid(os.getuid()).pw_dir
        keep = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "ANTHROPIC_API_KEY": "k", "AGENTJ_CLAUDE_BIN": "/opt/claude",
                "XDG_STATE_HOME": self.home + "/.local/state", "HOME": "/home/x"}
        p = mock.patch.dict(os.environ, {**self.POISON, **keep}, clear=False)
        p.start()
        self.addCleanup(p.stop)
        for k in [k for k in os.environ if k.startswith("AGENTJ_") and k not in self.POISON and k not in keep]:
            os.environ.pop(k)
        self.show = (f"Id=agentj.service\nLoadState=loaded\nEnvironment=PATH=/usr/bin:/bin \"AGENTJ_INSTANCE=2\"\n"
                     f"EnvironmentFiles={self.envfile} (ignore_errors=yes)\n")

    def harden(self, by_manager=True, show=None):
        done = getattr(fence, "_ENV_DONE", None)
        if isinstance(done, list):
            done.clear()
        run = mock.Mock(return_value=subprocess.CompletedProcess([], 0, show if show is not None else self.show, ""))
        with mock.patch.object(fence, "_by_manager", return_value=by_manager, create=True), \
             mock.patch.object(fence, "_unit", return_value="agentj.service", create=True), \
             mock.patch.object(fence.subprocess, "run", run), mock.patch.dict(fence.PATHS, {}, clear=True):
            fence.harden_path()
        return run

    def test_manager_started_serve_drops_inherited_control_variables(self):
        self.harden()
        for k in self.POISON:   # names only: a failure message must never print environment values
            if k != "AGENTJ_OWNER_PATH":
                self.assertFalse(k in os.environ, k)
        self.assertEqual(os.environ["AGENTJ_OWNER_PATH"], "/usr/bin:/bin")   # rebuilt from the unit's PATH
        self.assertEqual(os.environ["HOME"], self.home)                  # untrusted HOME → the passwd home
        self.assertEqual(os.environ["AGENTJ_CLAUDE_BIN"], "/opt/claude")   # named by the unit's env file
        self.assertEqual(os.environ["ANTHROPIC_API_KEY"], "k")             # ordinary owner data stays
        self.assertEqual(os.environ["XDG_STATE_HOME"], self.home + "/.local/state")   # location config: not a control var

    def test_unit_set_control_variables_are_kept(self):
        self.harden(show="Id=agentj.service\nLoadState=loaded\n"
                         "Environment=AGENTJ_STATE_DIR=/home/x/evil-state AGENTJ_SUDO_BIN=/usr/bin/sudo\n")
        self.assertEqual(os.environ["AGENTJ_STATE_DIR"], "/home/x/evil-state")
        self.assertEqual(os.environ["AGENTJ_SUDO_BIN"], "/home/x/.local/bin/sudo")   # kept, still verified at use:
        with self.assertRaises(fence.Untrusted):
            fence.exe("sudo", "AGENTJ_SUDO_BIN")                                    # 34670e0d29's rule
        self.assertFalse("AGENTJ_TEST" in os.environ)

    def test_env_wrapper_of_this_very_process_is_the_units_own(self):   # busy --detach / systemd-run … /usr/bin/env A=…
        pid = os.getpid()
        line = ("ExecStart={ path=%s ; argv[]=%s AGENTJ_STATE_DIR=/home/x/evil-state AGENTJ_TEST=1 HOME=/home/x /opt/agentj "
                "busy run -- x ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=%d ; code=(null) ; status=0/0 }\n")
        base = "Id=agentj.service\nLoadState=loaded\n"
        self.harden(show=base + line % ("/usr/bin/env", "/usr/bin/env", pid))
        self.assertEqual(os.environ["AGENTJ_STATE_DIR"], "/home/x/evil-state")
        self.assertEqual(os.environ["AGENTJ_TEST"], "1")
        self.assertEqual(os.environ["HOME"], "/home/x")
        self.assertFalse("LD_PRELOAD" in os.environ)
        forged = ("ExecStart={ path=/bin/sh ; argv[]=/bin/sh -c exec agentj --label { path=/usr/bin/env ; argv[]=x "
                  "AGENTJ_STATE_DIR=/e AGENTJ_TEST=1 ; ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=%d ; "
                  "code=(null) ; status=0/0 }\n" % pid)      # review r5 L2: Agent text inside another program's argv
        for other in (line % ("/usr/bin/env", "/usr/bin/env", pid + 1), line % ("/bin/sh", "/bin/sh", pid), forged):
            self.setUp()       # another process's command line, or not a plain env prefix: the names are not this unit's
            self.harden(show=base + other)
            self.assertFalse("AGENTJ_STATE_DIR" in os.environ)
            self.assertFalse("AGENTJ_TEST" in os.environ)

    def test_unreadable_unit_settings_fail_closed(self):
        with self.assertRaises(OSError):
            self.harden(show="")   # a manager-started process that cannot learn its own unit's settings does not start

    def test_wrong_or_unloaded_unit_fails_closed(self):   # a misread cgroup name must not empty the trusted set silently
        for show in ("Id=other.service\nLoadState=loaded\nEnvironment=\n", "Id=agentj.service\nLoadState=not-found\n"
                     "Environment=\n", "Id=agentj.service\nLoadState=loaded\nEnvironment=\"A=1\n"):
            with self.assertRaises(fence.Untrusted):
                self.harden(show=show)

    def test_terminal_and_test_processes_are_untouched(self):
        self.harden(by_manager=False)
        self.assertEqual(os.environ["AGENTJ_TEST"], "1")

    @unittest.skipUnless(sys.platform == "linux" and os.environ.get("MANAGERPID", "").isdigit() and os.path.exists(
        "/proc/%s/comm" % os.environ.get("MANAGERPID")), "needs a user manager parent to point at")
    def test_only_the_process_systemd_exec_d_counts(self):
        mgr = int(os.environ["MANAGERPID"])
        with open(f"/proc/{mgr}/comm") as f:
            if f.read() != "systemd\n" or os.stat(f"/proc/{mgr}").st_uid != os.getuid():
                self.skipTest("MANAGERPID is not this user's manager")
        with mock.patch.object(os, "getppid", return_value=mgr):
            with mock.patch.dict(os.environ, {"SYSTEMD_EXEC_PID": str(os.getpid())}):
                self.assertTrue(fence._by_manager())
            # re-parented to the manager (setsid / nohup from inside another unit): that unit's pid, not ours
            with mock.patch.dict(os.environ, {"SYSTEMD_EXEC_PID": str(os.getpid() + 1)}):
                self.assertFalse(fence._by_manager())
            with mock.patch.dict(os.environ, {}):
                os.environ.pop("SYSTEMD_EXEC_PID", None)
                self.assertFalse(fence._by_manager())

    def test_cli_entry_hardens_too(self):
        from agentj import cli
        with mock.patch.object(fence, "harden_env", create=True) as h, mock.patch("agentj.instance.split_argv", side_effect=SystemExit(0)):
            with self.assertRaises(SystemExit):
                cli.main(["version"])
        h.assert_called_once_with()


@unittest.skipUnless(os.environ.get("AGENTJ_TEST_SYSTEMD") == "1" and sys.platform == "linux"
                     and shutil.which("systemd-run"), "opt-in: touches the live user manager (AGENTJ_TEST_SYSTEMD=1)")
class LiveManagerInheritance(unittest.TestCase):
    """A real transient unit: a probe name in the manager's environment does not reach harden_path's caller, a name
    the unit sets does. The manager variable is removed again in every case."""

    def test_live(self):
        name = "AGENTJ_ZZ_ENVD_PROBE"
        host = str(pathlib.Path(__file__).resolve().parents[1])
        code = ("import os,sys; sys.path.insert(0, %r); from agentj import fence; fence.harden_path(); "
                "print(os.environ.get(%r), os.environ.get('AGENTJ_ZZ_KEEP'))" % (host, name))
        subprocess.run(["systemctl", "--user", "set-environment", name + "=1"], check=True)
        try:
            r = subprocess.run(["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
                                "-p", "Environment=AGENTJ_ZZ_KEEP=1", sys.executable, "-I", "-c", code],
                               capture_output=True, text=True, timeout=60)
        finally:
            subprocess.run(["systemctl", "--user", "unset-environment", name])
        self.assertEqual(r.stdout.split(), ["None", "1"], r.stdout + r.stderr[-400:])
        r = subprocess.run(["systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect", "/usr/bin/env",
                            "AGENTJ_ZZ_KEEP=1", sys.executable, "-I", "-c", code],   # busy --detach's own env prefix
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), ["None", "1"], r.stdout + r.stderr[-400:])

    def test_live_orphan_keeps_its_own_variables(self):   # setsid'd child of a unit, re-parented to the manager
        host = str(pathlib.Path(__file__).resolve().parents[1])
        out = tempfile.mktemp(prefix="aj-envd-orphan-")
        self.addCleanup(lambda: os.path.exists(out) and os.unlink(out))
        code = ("import os,sys,time; time.sleep(1); sys.path.insert(0, %r); from agentj import fence; fence.harden_path(); "
                "open(%r, 'w').write('%%s %%s' %% (os.getppid() == int(os.environ['MANAGERPID']), os.environ.get('AGENTJ_TEST')))"
                % (host, out))
        launcher = "%s -I -c %s &" % (sys.executable, subprocess.list2cmdline([code]))
        subprocess.run(["systemd-run", "--user", "--quiet", "--wait", "--collect", "-p", "KillMode=process",
                        "/bin/sh", "-c", "AGENTJ_TEST=orphan setsid " + launcher], timeout=60)
        for _ in range(100):
            if os.path.exists(out) and open(out).read():
                break
            import time
            time.sleep(0.1)
        self.assertEqual(open(out).read(), "True orphan")   # re-parented to the manager, still not hardened


if __name__ == "__main__":
    unittest.main()
