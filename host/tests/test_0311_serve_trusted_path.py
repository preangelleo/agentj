"""SECURITY-1205 (P0): serve never runs a program from a folder a fenced Agent can write.

serve's PATH used to start with ~/.cargo/bin and ~/.local/bin, both writable inside the fence, so a planted `sudo` got the
owner's administrator password at the next approved elevation and a planted `systemctl` / `ps` ran unfenced on a timer.
Now serve (and the rescue watchdog) replace their own PATH with root-owned system folders at start (fence.harden_path);
the owner's PATH comes back only in Agent environments. sudo / bwrap / systemctl / systemd-run / busctl / loginctl / ps
resolve through fence.exe: the file and every folder above it must be root-owned and not group/other-writable, an override
($AGENTJ_SUDO_BIN) must pass the same check, and a failed check refuses — it never falls back to PATH.

Nothing here reaches the real user manager: the only real programs run are `ps` (read-only) and none of the planted ones.
"""
import os
import pathlib
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401  (never the real ~/.local/state)
from agentj import (busy, codex_procs, elevate, fence, proxy, rescue_kit, service, service_path, service_uv,  # noqa: E402
                    shared_interrupt, systasks, term_shell, update)
from agentj import upgrade_uv  # noqa: E402
from agentj.upgrade_uv import target_platform  # noqa: E402

PLANTED = ("sudo", "bwrap", "systemctl", "systemd-run", "busctl", "loginctl", "ps")


class _Planted(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.home = root / "home"
        self.agent_bin = self.home / ".local" / "bin"        # what a fenced Agent can write
        self.agent_bin.mkdir(parents=True)
        self.mark = root / "planted-ran"
        for name in PLANTED:
            p = self.agent_bin / name
            p.write_text(f"#!/bin/sh\necho {name} >> '{self.mark}'\nexit 0\n")
            p.chmod(0o755)
        self.owner_path = str(self.agent_bin) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
        env = mock.patch.dict(os.environ, {"PATH": self.owner_path, "HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AGENTJ_OWNER_PATH", None)
        os.environ.pop("AGENTJ_SUDO_BIN", None)
        paths = mock.patch.dict(fence.PATHS, clear=True)      # every test starts as a process that has not hardened yet
        paths.start()
        self.addCleanup(paths.stop)

    def not_planted(self, path):
        self.assertTrue(path and os.path.isabs(path), path)
        self.assertFalse(os.path.realpath(path).startswith(os.path.realpath(self.agent_bin)), path)

    def assert_planted_never_ran(self):
        self.assertFalse(self.mark.exists(), self.mark.read_text() if self.mark.exists() else "")


class ServePath(_Planted):
    def test_serve_path_is_system_only_and_agents_keep_the_owner_path(self):
        fence.harden_path()
        self.assertNotIn(str(self.agent_bin), os.environ["PATH"].split(os.pathsep))
        for d in os.environ["PATH"].split(os.pathsep):
            self.assertTrue(fence.trusted(d), d)
        self.assertEqual(os.environ["AGENTJ_OWNER_PATH"], self.owner_path)
        # the owner's PATH only where an Agent starts
        self.assertEqual(fence.launch_environment()["PATH"], self.owner_path)
        self.assertEqual(proxy.environment()["PATH"], self.owner_path)
        self.assertEqual(fence.owner_path(), self.owner_path)
        fence.harden_path()                                  # idempotent: a second call never takes the system PATH as the owner's
        self.assertEqual(fence.owner_path(), self.owner_path)

    def test_planted_programs_first_on_path_are_never_used(self):
        fence.harden_path()
        for name in PLANTED:
            found = fence.syswhich(name)
            if found is None:                                # not installed on this machine: refused, never the planted one
                with self.assertRaises(fence.Untrusted):
                    fence.sysexe(name)
                continue
            self.not_planted(found)
            self.assertTrue(fence.trusted(found), found)
            self.assertEqual(fence.sysargv([name, "-x"]), [found, "-x"])
            w = shutil.which(name)                           # a bare name in serve now resolves in the system folders too
            self.assertTrue(w is None or not w.startswith(str(self.agent_bin)), w)
        sudo = elevate.sudo_bin()
        if sudo:
            self.not_planted(sudo)
        if term_shell.checked_sudo():
            self.not_planted(term_shell.checked_sudo())
        if fence.bwrap_exe():
            self.not_planted(fence.bwrap_exe())
        # real serve code paths that run ps outside the fence (read-only)
        if shutil.which("ps"):
            self.assertIsInstance(busy.ps_parents(), dict)
            codex_procs.start_token(os.getpid())
        self.assert_planted_never_ran()

    def test_sudo_override_must_pass_the_same_check(self):
        with mock.patch.dict(os.environ, {"AGENTJ_SUDO_BIN": str(self.agent_bin / "sudo")}):
            self.assertIsNone(elevate.sudo_bin())
            res = elevate.run_sudo(["true"], bytearray(b"pw"), "/", 5)
            self.assertEqual(res["result"], "no_sudo")      # refused; the password never reaches the planted sudo
        if os.path.exists("/usr/bin/sudo") and fence.trusted("/usr/bin/sudo"):
            with mock.patch.dict(os.environ, {"AGENTJ_SUDO_BIN": "/usr/bin/sudo"}):
                self.assertEqual(elevate.sudo_bin(), "/usr/bin/sudo")
        self.assert_planted_never_ran()

    def test_untrusted_system_folder_refuses_without_path_fallback(self):
        fence.harden_path()
        with mock.patch.object(fence, "SYS_DIRS", (str(self.agent_bin),)):   # only an Agent-writable folder is "system"
            for name in PLANTED:
                with self.assertRaises(fence.Untrusted):
                    fence.exe(name)
                self.assertIsNone(fence.syswhich(name))
            self.assertIsNone(fence.bwrap_exe())
            self.assertIsNone(elevate.sudo_bin())
            with self.assertRaises(service.ServiceError):
                service._systemctl("is-active", "x.service")
            self.assertIsNone(busy.unit_since("agentj-x.service"))
            self.assertIsNone(busy.ps_parents())
            self.assertIsNone(systasks._run(["systemctl", "--user", "list-timers"]))
        self.assert_planted_never_ran()

    def test_jobs_serve_launches_get_the_system_path_and_no_login_shell(self):
        # security r1 #1 #2: service_recovery.launch_job → service.service_env; a job must not inherit user folders first,
        # and serve must never run the owner's login shell (it executes ~/.bash_profile, which the fence can write)
        fence.harden_path()
        with mock.patch.object(service_path, "login_path", side_effect=AssertionError("login shell run from serve")) as lp:
            env, _ = service.service_env()
        lp.assert_not_called()
        self.assertEqual(env["PATH"], fence.sys_path())
        self.assertEqual(env["AGENTJ_OWNER_PATH"], self.owner_path)
        job = mock.patch.dict(os.environ, {"PATH": env["PATH"], "AGENTJ_OWNER_PATH": env["AGENTJ_OWNER_PATH"]})
        with job, mock.patch.dict(fence.PATHS, clear=True):     # the job: a new process, not hardened by itself
            self.assertTrue(fence.serving())
            self.assertEqual(fence.owner_path(), self.owner_path)
            for name in PLANTED:
                found = fence.syswhich(name)
                self.assertTrue(found is None or not found.startswith(str(self.agent_bin)), found)

    def test_upgrade_never_takes_a_user_folder_uv_in_serve(self):
        # security r1 #5: a planted ~/.local/bin/uv would install the host itself; serve and its jobs refuse it and the
        # upgrade falls back to its pinned, hash-checked uv (installer_missing → upgrade_uv.runtime)
        (self.agent_bin / "uv").write_text(f"#!/bin/sh\necho uv >> '{self.mark}'\n")
        (self.agent_bin / "uv").chmod(0o755)
        fence.harden_path()
        with mock.patch.object(update, "discover_installer", return_value=None):
            with self.assertRaises(FileNotFoundError):
                update.installer_binary("uv")
        self.assert_planted_never_ran()

    def test_no_login_shell_anywhere_in_serve(self):
        # security r2 #1: doctor.check_service → service.path_missing_harnesses → service_path.build → login_path ran
        # `bash -l` (the Agent-writable ~/.bash_profile) after every upgrade; serve and its jobs never start it now
        import pwd
        owner = pwd.getpwuid(os.getuid())
        me = pwd.struct_passwd((owner.pw_name, "x", owner.pw_uid, owner.pw_gid, "", str(self.home), "/bin/bash"))
        env = dict(os.environ, HOME=str(self.home))
        fence.harden_path()
        with mock.patch.object(service_path.pwd, "getpwuid", return_value=me), \
                mock.patch.object(service_path.subprocess, "run", side_effect=AssertionError("login shell from serve")) as run:
            self.assertEqual(service_path.login_path(env), "")    # HOME is the owner's own: only serving() stops it
            service_path.build(env)
        run.assert_not_called()

    def test_serve_runs_only_a_pinned_uv_copy_inside_the_hidden_state_folder(self):
        # security r2 #2 + r3 #1: no user-folder uv runs from serve. The owner's uv is adopted only as our own copy whose
        # sha256 is the pinned binary's, and only inside <state>/install-artifacts/upgrade-runtime — the state folder the
        # fence hides — never in ~/.local/share/agentj/upgrade-bin, which a fenced Agent can rewrite after the check.
        import hashlib
        import types
        state = self.home / ".local" / "state" / "agentj"
        state.mkdir(parents=True, mode=0o700)
        os.environ["AGENTJ_STATE_DIR"] = str(state)
        fake = self.agent_bin / "uv"
        fake.write_text(f"#!/bin/sh\necho uv >> '{self.mark}'\n")
        fake.chmod(0o755)
        digest = hashlib.sha256(fake.read_bytes()).hexdigest()
        bootstrap = service_uv.store(self.home)                   # the terminal bootstrap's store: Agent-writable
        bootstrap.mkdir(parents=True, mode=0o700)
        shutil.copy2(fake, bootstrap / "uv")
        fence.harden_path()
        with self.assertRaises(FileNotFoundError):                # not the pinned uv: refused, never executed
            update.installer_binary("uv")
        with mock.patch.dict(upgrade_uv.PINS, {target_platform(): ("archive", digest)}):
            found = update.discover_installer("uv")
            self.assertFalse(found and os.path.realpath(found).startswith(os.path.realpath(self.home)), found)
            got = update.installer_binary("uv")
            again = update.installer_binary("uv")
        hidden = os.path.realpath(state / "install-artifacts" / "upgrade-runtime")
        self.assertEqual(os.path.dirname(os.path.realpath(got)), hidden, got)
        self.assertEqual(got, again)
        self.assertIn(os.path.realpath(state), fence.protected_paths(types.SimpleNamespace(root=state)))
        self.assertEqual(pathlib.Path(got).read_bytes(), fake.read_bytes())
        self.assertEqual(stat.S_IMODE(os.stat(got).st_mode), 0o500)
        self.assertFalse(any(p.name.startswith("service-") for p in bootstrap.iterdir()))   # nothing new in the writable store
        self.assert_planted_never_ran()

    def test_herdr_override_and_rescue_kit_follow_the_same_rule(self):
        (self.agent_bin / "herdr").write_text("#!/bin/sh\nexit 0\n")
        (self.agent_bin / "herdr").chmod(0o755)
        planted = str(self.agent_bin / "herdr")
        with mock.patch.dict(os.environ, {shared_interrupt.HERDR_ENV: planted}):
            self.assertEqual(shared_interrupt.herdr_bin(), planted)      # the owner's own CLI keeps the owner's choice
            fence.harden_path()
            self.assertIsNone(shared_interrupt.herdr_bin())     # security r1 #4: in serve an override must pass fence.trusted
        with mock.patch.object(fence, "SYS_DIRS", (str(self.agent_bin),)):
            self.assertEqual(rescue_kit.run(["systemctl", "--user", "is-system-running"])[0], 126)   # r1 #6: refused
            self.assertFalse(rescue_kit.has("loginctl"))
        self.assert_planted_never_ran()

    def test_rescue_sh_runs_the_kit_without_the_package(self):
        # rescue.sh inlines rescue_kit.py with no agentj package around it: run()/has() must not need agentj.fence
        import subprocess
        kit = pathlib.Path(rescue_kit.__file__)
        code = ("import runpy, sys; m = runpy.run_path(sys.argv[1], run_name='rescue');"
                "print(m['has']('sh'), m['run'](['sh', '-c', 'exit 3'])[0])")
        out = subprocess.run([sys.executable, "-I", "-c", code, str(kit)], capture_output=True, text=True, timeout=60,
                             cwd=self.home)
        self.assertEqual((out.returncode, out.stdout.split()), (0, ["True", "3"]), out.stderr[-2000:])

    def test_outside_serve_bare_names_are_unchanged(self):
        # the agentj CLI the owner runs keeps its own PATH (tests' stand-ins rely on it); only serve hardens
        self.assertEqual(fence.sysexe("systemctl"), "systemctl")
        self.assertEqual(fence.sysargv(["ps", "-A"]), ["ps", "-A"])


class SymlinkedFolder(_Planted):
    def test_link_to_a_system_folder_from_a_writable_place_is_refused(self):
        # security r1 #3: <agent-writable>/lnk -> /usr/bin made <tmp>/lnk/sudo look trusted; the link could be swapped
        # between the check and the exec, handing the administrator password to a planted sudo
        real = "/usr/bin/sudo"
        if not (os.path.exists(real) and fence.trusted(real)):
            self.skipTest("needs a trusted /usr/bin/sudo")
        lnk = self.home / "lnk"
        os.symlink("/usr/bin", lnk)
        self.assertFalse(fence.trusted(str(lnk / "sudo")))
        with mock.patch.dict(os.environ, {"AGENTJ_SUDO_BIN": str(lnk / "sudo")}):
            self.assertIsNone(elevate.sudo_bin())
        with mock.patch.dict(os.environ, {"AGENTJ_SUDO_BIN": real}):
            self.assertEqual(elevate.sudo_bin(), os.path.realpath(real))   # exe() hands back the resolved, checked file


class StickyFolderLink(unittest.TestCase):
    def test_user_link_in_a_sticky_root_folder_is_refused(self):
        # security r2 #3: /tmp, /dev/shm, /var/spool/mail are root-owned and sticky; a link there is the user's own and can
        # be re-pointed between checks — an override through it is refused, a trusted override comes back resolved
        real = next((p for p in ("/usr/bin/sudo", "/usr/bin/env") if os.path.exists(p) and fence.trusted(p)), None)
        sticky = next((d for d in ("/tmp", "/dev/shm") if os.path.isdir(d) and os.stat(d).st_uid == 0
                       and os.stat(d).st_mode & stat.S_ISVTX), None)
        if not real or not sticky or os.getuid() == 0:
            self.skipTest("needs a trusted system program and a root sticky folder, as a normal user")
        link = os.path.join(sticky, f"aj-0311-{os.getpid()}-{id(self)}")
        os.symlink(real, link)
        self.addCleanup(os.unlink, link)
        self.assertFalse(fence.trusted(link))
        with self.assertRaises(fence.Untrusted):
            fence.exe("sudo", "AJ_0311_TEST_BIN") if not os.environ.update(AJ_0311_TEST_BIN=link) else None
        os.environ.pop("AJ_0311_TEST_BIN", None)
        with mock.patch.dict(os.environ, {shared_interrupt.HERDR_ENV: link}), \
                mock.patch.dict(fence.PATHS, {"owner": "/usr/bin", "serve": "/usr/bin"}):     # as in serve
            self.assertIsNone(shared_interrupt.herdr_bin())
        with mock.patch.dict(os.environ, {shared_interrupt.HERDR_ENV: real}), \
                mock.patch.dict(fence.PATHS, {"owner": "/usr/bin", "serve": "/usr/bin"}):
            self.assertEqual(shared_interrupt.herdr_bin(), os.path.realpath(real))


class TrustedChain(unittest.TestCase):
    """fence.trusted: the resolved file and EVERY folder above it, plus the folder holding a link."""

    def fake_stat(self, table):
        real = os.stat

        def st(path, *a, **k):
            if path in table:
                uid, mode = table[path]
                return mock.Mock(st_uid=uid, st_mode=mode)
            return real(path, *a, **k)
        return mock.patch.object(fence.os, "stat", side_effect=st)

    def table(self, **over):
        t = {"/": (0, stat.S_IFDIR | 0o755), "/ajx": (0, stat.S_IFDIR | 0o755), "/ajx/a": (0, stat.S_IFDIR | 0o755),
             "/ajx/a/bin": (0, stat.S_IFDIR | 0o755), "/ajx/a/bin/prog": (0, stat.S_IFREG | 0o755)}
        t.update(over)
        return t

    def test_root_chain_is_trusted(self):
        with self.fake_stat(self.table()):
            self.assertTrue(fence.trusted("/ajx/a/bin/prog"))

    def test_writable_upper_folder_is_refused(self):
        for path, value in (("/ajx", (0, stat.S_IFDIR | 0o777)), ("/ajx/a", (0, stat.S_IFDIR | 0o775)),
                            ("/ajx/a", (1000, stat.S_IFDIR | 0o755)), ("/ajx/a/bin", (0, stat.S_IFDIR | 0o757)),
                            ("/ajx/a/bin/prog", (0, stat.S_IFREG | 0o775)), ("/ajx/a/bin/prog", (1000, stat.S_IFREG | 0o755)),
                            ("/", (0, stat.S_IFDIR | 0o777))):
            with self.subTest(path=path, value=value), self.fake_stat(self.table(**{path: value})):
                self.assertFalse(fence.trusted("/ajx/a/bin/prog"))

    def test_sticky_root_folder_counts_but_a_sticky_file_does_not(self):
        with self.fake_stat(self.table(**{"/ajx": (0, stat.S_IFDIR | 0o1777)})):
            self.assertTrue(fence.trusted("/ajx/a/bin/prog"))
        with self.fake_stat(self.table(**{"/ajx/a/bin/prog": (0, stat.S_IFREG | 0o1777)})):
            self.assertFalse(fence.trusted("/ajx/a/bin/prog"))

    def test_link_in_a_writable_folder_to_a_system_program_is_refused(self):
        target = next((p for p in ("/usr/bin/sudo", "/usr/bin/env", "/bin/sh") if os.path.exists(p) and fence.trusted(p)), None)
        if not target:
            self.skipTest("no trusted system program on this machine")
        with tempfile.TemporaryDirectory() as d:
            link = os.path.join(d, "sudo")
            os.symlink(target, link)
            self.assertFalse(fence.trusted(link))            # the link itself sits in a folder this user can rewrite
            with mock.patch.dict(os.environ, {"AGENTJ_SUDO_BIN": link}):
                self.assertIsNone(elevate.sudo_bin())


if __name__ == "__main__":
    unittest.main()
