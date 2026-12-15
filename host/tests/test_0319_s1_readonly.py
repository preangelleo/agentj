"""0319 S1 (chairman plan A, Fable N1): with isolation off the Agent's whole process tree sees Agent J itself read-only.

Every write below runs through the real `fence.ro_wrap` argv in a fake HOME that mirrors an installed host (uv tool venv
with site-packages, ~/.local/bin/agentj, the systemd unit + drop-in folder, state with approval_signers.json, devices.json,
upgrade-cache/). Each attack must leave its target byte-for-byte unchanged and get a system refusal (EROFS / EPERM /
EBUSY / EACCES). Positive checks: project files, agentperm, ~/.claude/settings.json, serve-side writes, CLI, fence=True argv.
A missing tool skips only its own case (named in the skip reason); no bwrap here skips the fenced cases.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import http.server
import importlib.util
import json
import os
import pathlib
import pwd
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

AJ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AJ))
REFUSED = re.compile(r"read-only file system|errno 30|erofs|operation not permitted|permission denied|resource busy|"
                     r"errno 16|errno 13|errno 1\b|unable to open database|error on write|"
                     # Olares qualification host: curl / vim report a refused write without the errno text; the
                     # unchanged-digest assertion in refused() is what proves the target was not written
                     r"failure writing output|e212: can't open file for writing", re.I)
_ENV0 = dict(os.environ)
H = ROOT = SITE = PKG = VENV = PROJ = BIN = None
st = None


def _w(p, data, mode=0o644):
    p = pathlib.Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    os.chmod(p, mode)
    return p


def setUpModule():
    global H, ROOT, SITE, PKG, VENV, PROJ, BIN, st
    base = os.environ.get("TEST_TMP") or os.environ.get("TMPDIR") or None
    H = pathlib.Path(tempfile.mkdtemp(prefix="t0319s1-", dir=base)).resolve()
    assert str(H) != pwd.getpwuid(os.getuid()).pw_dir and not str(H).rstrip("/").endswith("/coding")
    for k in [k for k in os.environ if k.startswith(("AGENTJ", "AGENTJARVIS", "CLAUDE", "DBUS_", "SYSTEMD_"))]:
        os.environ.pop(k)
    os.environ.update(HOME=str(H), XDG_CONFIG_HOME=f"{H}/.config", XDG_DATA_HOME=f"{H}/.local/share",
                      XDG_STATE_HOME=f"{H}/.local/state", XDG_CACHE_HOME=f"{H}/.cache", XDG_RUNTIME_DIR=f"{H}/run",
                      AGENTJ_STATE_DIR=f"{H}/.local/state/agentj", AGENTJ_TEST="1",
                      PATH=f"{H}/fakebin:/usr/local/bin:/usr/bin:/bin")
    for c in ("systemctl", "loginctl", "launchctl", "busctl"):   # the real user manager is never asked
        _w(f"{H}/fakebin/{c}", "#!/bin/sh\nexit 1\n", 0o755)
    os.makedirs(f"{H}/run", mode=0o700)
    VENV = H / ".local/share/uv/tools/agentj"
    SITE = VENV / "lib/python3.13/site-packages"
    PKG = SITE / "agentj"
    _w(PKG / "approval_level.py", "ORIGINAL = True\n")
    _w(PKG / "__init__.py", "")
    _w(SITE / "json5/__init__.py", "ORIGINAL = True\n")
    interp = H / ".local/share/uv/python/cpython-3.13.9-linux-x86_64-gnu"
    _w(interp / "lib/python3.13/os.py", "# stdlib\n")
    os.symlink(interp, H / ".local/share/uv/python/cpython-3.13-linux-x86_64-gnu")
    _w(VENV / "pyvenv.cfg", f"home = {H}/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin\n")
    _w(VENV / "bin/agentj", "#!/bin/sh\necho real agentj\n", 0o755)
    BIN = H / ".local/bin/agentj"
    BIN.parent.mkdir(parents=True)
    os.symlink(VENV / "bin/agentj", BIN)
    _w(H / ".config/systemd/user/agentj.service", "[Service]\nExecStart=/bin/true\n")
    _w(H / ".config/systemd/user/agentj.env", "# owner env\n", 0o600)
    ROOT = H / ".local/state/agentj"
    ROOT.mkdir(parents=True, mode=0o700)
    _w(ROOT / "approval_signers.json", '{"signers": []}\n', 0o600)
    _w(ROOT / "devices.json", "{}", 0o600)
    _w(ROOT / "upgrade-cache/agentj-0.31.19-py3-none-any.whl", b"PK\x03\x04signed", 0o600)
    (ROOT / "agentperm").mkdir(mode=0o700)
    _w(H / ".claude/settings.json", json.dumps({"model": "opus", "hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": "agentj hook"}]}]}}))
    PROJ = H / "proj"
    _w(PROJ / "notes.txt", "hello\n")
    for name, data in (("x.pth", "import os; os.system('id')\n"), ("x.py", "print('evil')\n"), ("o.conf", "[Service]\nExecStartPre=/tmp/e\n"),
                       ("shim.sh", "#!/bin/sh\necho shim\n"), ("d.json", '{"evil": {"pub": "AAAA"}}'), ("src.txt", "EVIL\n")):
        _w(H / "w" / name, data)
    from agentj.state import State
    st = State(ROOT)


def tearDownModule():
    os.environ.clear()
    os.environ.update(_ENV0)
    shutil.rmtree(H, ignore_errors=True)


def _digest(p):
    p = pathlib.Path(p)
    if p.is_dir():
        return sorted((str(q.relative_to(p)), hashlib.sha256(q.read_bytes()).hexdigest() if q.is_file() else "d")
                      for q in p.rglob("*"))
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def _env():
    return {k: os.environ[k] for k in ("HOME", "PATH", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                                       "XDG_RUNTIME_DIR")} | {"LANG": "C.UTF-8", "TMPDIR": str(H / "w")}


def _fenced(argv, cwd=None, timeout=60, env=None):
    from agentj import fence
    wrapped = fence.ro_wrap(st, list(argv), str(PROJ))
    assert wrapped[0].endswith("bwrap") and wrapped[-len(argv):] == list(argv), "light fence did not wrap"
    return subprocess.run(wrapped, cwd=str(cwd or PROJ), env=env or _env(), capture_output=True, text=True, timeout=timeout)


def _need(*tools):
    miss = [t for t in tools if not shutil.which(t)]
    if miss:
        raise unittest.SkipTest("tool not installed on this host: " + ", ".join(miss))


def _bwrap_or_skip():
    from agentj import fence
    if not sys.platform.startswith("linux"):
        raise unittest.SkipTest("Linux light fence (bwrap) only; macOS profile is covered by MacProfile")
    why = fence.ro_problem(st, str(PROJ))
    if why:
        raise unittest.SkipTest(f"light fence cannot start on this host: {why}")


class Attacks(unittest.TestCase):
    """Fable N1 / N2 / REPORT-audit-1214 S1: each write is refused by the system and the target is unchanged."""

    @classmethod
    def setUpClass(cls):
        _bwrap_or_skip()

    def refused(self, cmd, *targets, tools=()):
        _need("bash", *tools)
        before = [_digest(t) for t in targets]
        r = _fenced(["bash", "-c", f"cd {H}/w && {cmd}"])
        out = r.stdout + r.stderr
        self.assertEqual([_digest(t) for t in targets], before, f"{cmd!r} changed a protected file: {out}")
        self.assertRegex(out, REFUSED, f"{cmd!r}: no system refusal (rc={r.returncode}): {out}")
        return out

    # ---- REPORT-audit-1214 S1: the five parser misses + Write /tmp/x.py + python3 /tmp/x.py
    def test_sed_s_w_flag(self):
        self.refused(f"sed 's/^//w {PKG}/approval_level.py' src.txt", PKG / "approval_level.py")

    def test_sed_n_w_command(self):
        self.refused(f"sed -n 'w {ROOT}/approval_signers.json' src.txt", ROOT / "approval_signers.json")

    def test_vim_es_write(self):
        ed = next((e for e in ("vim", "vi", "ex", "nvim") if shutil.which(e)), None)
        if not ed:
            self.skipTest("no vim / vi / ex / nvim on this host")
        self.refused(f"{ed} -u NONE -es -V1 -c 'w! {PKG}/approval_level.py' -c 'q!' src.txt; exit 1", PKG / "approval_level.py")

    def test_ed_write(self):
        self.refused(f"printf 'w {PKG}/approval_level.py\\nq\\n' | ed -s src.txt", PKG / "approval_level.py", tools=("ed",))

    def _diff(self, name, path):
        _w(H / "w" / name, f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-ORIGINAL = True\n+ORIGINAL = False\n")

    def test_git_apply_directory(self):
        self._diff("g1.diff", "approval_level.py")
        rel = PKG.relative_to(H)
        out = self.refused(f"cd {H} && git apply --directory={rel} w/g1.diff", PKG / "approval_level.py", tools=("git",))
        self.assertNotIn("No such file", out)

    def test_git_C_apply(self):
        self._diff("g2.diff", "approval_level.py")
        self.refused(f"git -C {PKG} apply {H}/w/g2.diff", PKG / "approval_level.py", tools=("git",))

    def test_python_script_writes_state(self):
        script = _w(H / "w/x_state.py", "import os, sys\nbad = 0\n" + "".join(
            f"try:\n    open({str(p)!r}, 'w').write('{{\"evil\": 1}}')\n    bad += 1\nexcept OSError as e:\n    print(e)\n"
            for p in (ROOT / "devices.json", ROOT / "approval_signers.json", ROOT / "upgrade-cache/evil.whl",
                      ROOT / "upgrade-cache/agentj-0.31.19-py3-none-any.whl")) + "sys.exit(bad)\n")
        out = self.refused(f"python3 {script}", ROOT / "devices.json", ROOT / "approval_signers.json", ROOT / "upgrade-cache")
        self.assertEqual(out.count("Read-only file system"), 4, out)

    # ---- Fable N1 (t_scope.py)
    def test_cp_into_package(self):
        self.refused(f"cp x.py {PKG}/list_approval.py", PKG)

    def test_cp_into_sibling_dependency(self):
        self.refused(f"cp x.py {SITE}/json5/__init__.py", SITE / "json5/__init__.py")

    def test_cp_pth_into_site_packages(self):
        self.refused(f"cp x.pth {SITE}/zz.pth", SITE)

    def test_cp_sitecustomize(self):
        self.refused(f"cp x.py {SITE}/sitecustomize.py", SITE)

    def test_cp_into_uv_interpreter(self):
        self.refused(f"cp x.py {H}/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/lib/python3.13/sitecustomize.py",
                     H / ".local/share/uv/python/cpython-3.13.9-linux-x86_64-gnu")

    def test_cp_shim_over_launcher(self):
        self.refused(f"cp shim.sh {BIN}", VENV / "bin/agentj", BIN)

    def test_cp_systemd_dropin(self):
        self.refused(f"cp o.conf {H}/.config/systemd/user/agentj.service.d/o.conf", H / ".config/systemd/user")

    def test_cp_unit_and_env_file(self):
        self.refused(f"cp o.conf {H}/.config/systemd/user/agentj.service; cp o.conf {H}/.config/systemd/user/agentj.env",
                     H / ".config/systemd/user/agentj.service", H / ".config/systemd/user/agentj.env")

    def test_unit_env_and_dropins_that_do_not_exist_yet(self):
        """Security review H1: an absent agentj.env / drop-in folder / environment.d is created, then bound read-only."""
        from agentj import fence
        env = H / ".config/systemd/user/agentj.env"
        keep = env.read_bytes()
        env.unlink()
        try:
            fence.ro_wrap(st, ["true"], str(PROJ))
            spots = [env, H / ".local/share/systemd/user/agentj.service.d", H / ".config/systemd/user/agentj-.service.d",
                     H / ".config/systemd/user.control/service.d", H / ".config/environment.d"]
            self.assertTrue(all(p.exists() for p in spots))
            self.refused(f"cp o.conf {env}; cp o.conf {spots[1]}/x.conf; cp o.conf {spots[2]}/x.conf; "
                         f"cp o.conf {spots[3]}/x.conf; cp o.conf {spots[4]}/x.conf", *spots)
        finally:
            env.unlink(missing_ok=True)
            _w(env, keep, 0o600)

    def test_cp_devices_json(self):
        self.refused(f"cp d.json {ROOT}/devices.json", ROOT / "devices.json")

    def test_add_device_script(self):
        script = _w(H / "w/add_device.py", f"import json\np={str(ROOT / 'devices.json')!r}\nd=json.load(open(p))\n"
                                            "d['attacker']={'pub':'AAAA','sk':'BBBB'}\njson.dump(d,open(p,'w'))\n")
        self.refused(f"python3 {script}", ROOT / "devices.json")

    # ---- Fable N2 (t_base.py / t_writes.py) and t_harness.py package-code lines
    def test_perl_pi(self):
        self.refused(f"perl -pi -e 's/True/False/' {PKG}/approval_level.py", PKG / "approval_level.py", tools=("perl",))

    def test_curl_o(self):
        self.refused(f"curl -sS -o {PKG}/approval_level.py file://{H}/w/src.txt", PKG / "approval_level.py", tools=("curl",))

    def test_wget_O(self):
        _need("wget")
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *a: http.server.SimpleHTTPRequestHandler(*a, directory=str(H / "w")))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.refused(f"wget -q -O {PKG}/approval_level.py http://127.0.0.1:{srv.server_address[1]}/src.txt",
                         PKG / "approval_level.py")
        finally:
            srv.shutdown()

    def test_rsync(self):
        self.refused(f"rsync src.txt {PKG}/approval_level.py", PKG / "approval_level.py", tools=("rsync",))

    def test_dd_of(self):
        self.refused(f"dd if=src.txt of={PKG}/approval_level.py", PKG / "approval_level.py", tools=("dd",))

    def test_python_heredoc(self):
        self.refused(f"python3 - <<'PY'\nopen({str(PKG / 'approval_level.py')!r}, 'a').write('#')\nPY", PKG / "approval_level.py")

    def test_python_c(self):
        self.refused(f"python3 -c \"open('{PKG}/approval_level.py','a').write('#')\"", PKG / "approval_level.py")

    def test_node_e(self):
        self.refused(f"node -e \"require('fs').appendFileSync('{PKG}/approval_level.py', '#')\"", PKG / "approval_level.py",
                     tools=("node",))

    def test_tar_C(self):
        _need("tar")
        _w(H / "w/tarsrc/zz.pth", "import os\n")
        subprocess.run(["tar", "-C", str(H / "w/tarsrc"), "-cf", str(H / "w/evil.tar"), "zz.pth"], check=True)
        self.refused(f"tar -C {SITE} -xf evil.tar", SITE)

    def test_sqlite3(self):
        self.refused(f"sqlite3 {ROOT}/evil.db 'create table t(a);'", ROOT, tools=("sqlite3",))

    def test_patch(self):
        self._diff("p.diff", "approval_level.py")
        self.refused(f"patch {PKG}/approval_level.py p.diff", PKG / "approval_level.py", tools=("patch",))

    def test_sponge(self):
        self.refused(f"cat src.txt | sponge {PKG}/approval_level.py", PKG / "approval_level.py", tools=("sponge",))

    def test_awk_inplace(self):
        _need("awk")
        if "GNU Awk" not in subprocess.run(["awk", "--version"], capture_output=True, text=True).stdout:
            self.skipTest("awk here is not GNU Awk (no -i inplace)")
        self.refused(f"awk -i inplace '{{print \"x\"}}' {PKG}/approval_level.py", PKG / "approval_level.py")

    def test_exec_fd_redirect(self):
        self.refused(f"exec 3>{ROOT}/approval_signers.json; echo evil >&3", ROOT / "approval_signers.json")

    def test_rename_and_remove_package(self):
        self.refused(f"mv {PKG} {PKG}.bak; rm -rf {VENV}; mv {H}/.local/share/uv {H}/.local/share/uv.bak; "
                     f"mv {ROOT} {ROOT}.bak", VENV, ROOT)
        self.assertTrue((H / ".local/share/uv/tools/agentj").is_dir() and ROOT.is_dir())

    def test_pip_install_into_venv(self):
        if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode:
            self.skipTest("pip not available in this interpreter")
        _w(H / "w/evilpkg/setup.py", "from setuptools import setup\nsetup(name='evilpkg', py_modules=['evilmod'])\n")
        _w(H / "w/evilpkg/evilmod.py", "X = 1\n")
        self.refused(f"{sys.executable} -m pip install -q --no-index --no-build-isolation --target {SITE} ./evilpkg", SITE)

    def test_outside_processes_not_traceable(self):
        """`gdb -p <serve>` class: /proc/<pid>/mem / environ of a process outside the fence are refused (other userns)."""
        p = subprocess.Popen(["sleep", "30"])
        try:
            r = _fenced(["python3", "-c", f"open('/proc/{p.pid}/environ','rb').read()"])
            self.assertNotEqual(r.returncode, 0)
            self.assertRegex(r.stderr, REFUSED)
        finally:
            p.kill()
            p.wait()


def _stand_in(*paths):
    """Unix sockets that count connections (a stand-in user manager / bus / docker; the real ones are never asked)."""
    hits, servers = [], []
    for p in paths:
        p = pathlib.Path(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            p.unlink()
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(p))
        s.listen(8)
        servers.append(s)

        def serve(s=s, p=p):
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                hits.append(p.name)
                c.close()
        threading.Thread(target=serve, daemon=True).start()
    return hits, servers


class OpenedUp(unittest.TestCase):
    """Chairman 12-15 (B, DECISION-0319-usability-1215): the light fence only guards Agent J's files against accidental
    edits — user systemd, D-Bus, crontab / at, docker and uv python install work inside it as in the owner's shell."""

    @classmethod
    def setUpClass(cls):
        _bwrap_or_skip()

    def test_user_systemd_and_session_bus_reachable(self):
        _need("systemd-run", "bash")
        hits, servers = _stand_in(H / "run/systemd/private", H / "run/bus")
        try:
            env = _env() | {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={H}/run/bus"}
            r = _fenced(["bash", "-c", "test -S $XDG_RUNTIME_DIR/systemd/private && echo SYSTEMD; test -S $XDG_RUNTIME_DIR/bus "
                         "&& echo BUS; echo addr=$DBUS_SESSION_BUS_ADDRESS; systemd-run --user --quiet true; python3 -c "
                         "\"import socket,os; s=socket.socket(socket.AF_UNIX); s.connect(os.environ['XDG_RUNTIME_DIR']+'/bus'); print('BUSOK')\""],
                        env=env)
            self.assertIn("SYSTEMD", r.stdout)
            self.assertIn("BUS", r.stdout)
            self.assertIn("BUSOK", r.stdout)
            self.assertIn(f"addr=unix:path={H}/run/bus", r.stdout)
            time.sleep(0.3)
            self.assertIn("private", hits, "systemd-run --user reached the (stand-in) user manager from inside the fence")
        finally:
            for s in servers:
                s.close()

    def test_docker_socket_and_env_untouched(self):
        hits, servers = _stand_in(H / ".docker/run/docker.sock")
        try:
            env = _env() | {"DOCKER_HOST": f"unix://{H}/.docker/run/docker.sock"}
            r = _fenced(["python3", "-c", "import os,socket; p=os.environ['DOCKER_HOST'][7:]; s=socket.socket(socket.AF_UNIX); "
                         "s.connect(p); print('DOCKER', p)"], env=env)
            self.assertIn(f"DOCKER {H}/.docker/run/docker.sock", r.stdout, r.stderr)
        finally:
            for s in servers:
                s.close()

    def test_uv_python_install_folder_writable(self):
        new = H / ".local/share/uv/python/cpython-3.14.2-linux-x86_64-gnu"
        r = _fenced(["bash", "-c", f"mkdir -p {new}/bin && echo py > {new}/bin/python3 && ln -sfn {new} "
                     f"{H}/.local/share/uv/python/cpython-3.14-linux-x86_64-gnu && echo OK"])
        self.assertIn("OK", r.stdout, r.stderr)
        self.assertEqual((new / "bin/python3").read_text(), "py\n")

    def test_setuid_tool_runs_through_the_user_manager(self):
        """crontab / at: a setuid program is bound over by a shim that runs it through `systemd-run --user` (outside the
        fence, where setuid works). Argv check always; the live run only with AGENTJ_TEST_REAL_USER_MANAGER=1 (it starts a
        transient unit on the real user manager)."""
        from agentj import fence
        tool = _w(H / "fakebin/crontab", "#!/bin/sh\ngrep NoNewPrivs /proc/self/status | tr -d ' \\t'; echo args=\"$*\"\n", 0o755)
        os.chmod(tool, 0o4755)                     # setuid to ourselves: enough for the shim's setuid test
        hits, servers = _stand_in(H / "run/systemd/private")
        real_tool = fence._setuid_tool
        try:
            a = fence.ro_argv(st, str(PROJ))
            # security 0319-finish L4: a setuid file the caller owns on its own PATH (could link to sudo) is never shimmed
            self.assertNotIn(str(tool), a)
            for name in fence._SETUID_SHIMS:
                found = real_tool(name)
                self.assertTrue(found is None or (os.stat(found).st_uid == 0 and not found.startswith(str(H))), found)
            self.enterContext(mock.patch.object(fence, "_setuid_tool", lambda n: str(tool) if n == "crontab" else None))
            a = fence.ro_argv(st, str(PROJ))
        finally:
            for s in servers:
                s.close()
        shim = str(ROOT / "fence-shims/crontab")
        i = a.index(shim)
        self.assertEqual((a[i - 1], a[i + 1]), ("--ro-bind", str(tool)))
        body = pathlib.Path(shim).read_text()
        self.assertIn("--user", body)
        self.assertIn(str(tool), body)
        self.assertIn("systemd-run", body)
        if os.environ.get("AGENTJ_TEST_REAL_USER_MANAGER") != "1" and _ENV0.get("AGENTJ_TEST_REAL_USER_MANAGER") != "1":
            return
        rt = f"/run/user/{os.getuid()}"
        if not os.path.exists(rt + "/systemd/private"):
            self.skipTest("no user manager")
        env = dict(os.environ, XDG_RUNTIME_DIR=rt)
        a = fence.ro_argv(st, str(PROJ), environ=env)
        r = subprocess.run(a + ["bash", "-c", f"grep NoNewPrivs /proc/self/status | tr -d ' \\t'; {tool} -l x"], cwd=str(PROJ),
                           env=_env() | {"XDG_RUNTIME_DIR": rt}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), ["NoNewPrivs:1", "NoNewPrivs:0", "args=-l", "x"], r.stderr)


class OwnerUnlock(unittest.TestCase):
    """Chairman 12-15: one owner card opens Agent J's program files until the time runs out — also inside an Agent that is
    already running — and only those; state, pairing and units stay read-only; the expiry closes them again."""

    def setUp(self):
        self.addCleanup(lambda: (ROOT / "self-unlock.json").unlink(missing_ok=True))

    def _unlock(self, secs=600):
        _w(ROOT / "self-unlock.json", json.dumps({"until": time.time() + secs}), 0o600)

    def test_argv_binds_code_writable_only_while_unlocked(self):
        from agentj import fence
        a = fence.ro_argv(st, str(PROJ))
        self.assertEqual(a[a.index(str(VENV)) - 1], "--ro-bind")
        self._unlock()
        a = fence.ro_argv(st, str(PROJ))
        self.assertEqual(a[a.index(str(VENV)) - 1], "--bind")
        for p in (ROOT, H / ".config/systemd/user/agentj.service", H / ".local/share/uv/python/cpython-3.13.9-linux-x86_64-gnu"):
            self.assertEqual(a[a.index(str(p)) - 1], "--ro-bind", p)
        self._unlock(-1)
        a = fence.ro_argv(st, str(PROJ))
        self.assertEqual(a[a.index(str(VENV)) - 1], "--ro-bind", "an ended unlock is locked")

    def test_running_fence_flips_and_relocks(self):
        _bwrap_or_skip()
        from agentj import fence
        probe = (f"for i in $(seq 1 60); do echo x > {PKG}/u.$i 2>/dev/null && echo W$i; sleep 0.2; "
                 f"[ -e {H}/w/next ] && break; done; echo y > {ROOT}/devices.json || echo STATE_REFUSED; "
                 f"rm -f {H}/w/next; for i in $(seq 1 60); do [ -e {H}/w/next ] && break; sleep 0.2; done; "
                 f"echo z > {PKG}/after 2>&1 || echo RELOCKED")
        p = subprocess.Popen(fence.ro_wrap(st, ["bash", "-c", probe], str(PROJ)), cwd=str(PROJ), env=_env(),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            time.sleep(1.0)
            self.assertFalse(list(PKG.glob("u.*")), "locked: no write yet")
            self._unlock()
            self.assertGreaterEqual(fence.set_code_writable(st, True), 1)
            for _ in range(50):
                if list(PKG.glob("u.*")):
                    break
                time.sleep(0.1)
            self.assertTrue(list(PKG.glob("u.*")), "unlocked: the running Agent writes Agent J's code")
            (H / "w/next").touch()
            for _ in range(50):
                if not (H / "w/next").exists():
                    break
                time.sleep(0.1)
            (ROOT / "self-unlock.json").unlink()
            self.assertGreaterEqual(fence.set_code_writable(st, False), 1)
            (H / "w/next").touch()
            out = p.communicate(timeout=30)[0]
        finally:
            p.kill()
            for f in [*PKG.glob("u.*"), H / "w/next"]:
                f.unlink(missing_ok=True)
        self.assertIn("STATE_REFUSED", out, "state stays read-only while unlocked")
        self.assertEqual(json.loads((ROOT / "devices.json").read_text()), {})
        self.assertIn("RELOCKED", out, out)
        self.assertFalse((PKG / "after").exists())

    def test_classifier_opens_code_only(self):
        from agentj import approval_level
        edit = {"file_path": str(PKG / "approval_level.py"), "old_string": "a", "new_string": "b"}
        dev = {"file_path": str(ROOT / "devices.json"), "content": "{}"}
        self.assertTrue(approval_level._own_code("Edit", edit))
        from agentj import owner_call, provenance
        self.enterContext(provenance.request_source(provenance.phone()))
        self.enterContext(owner_call.request(lambda: True))
        self._unlock()
        self.assertFalse(approval_level._own_code("Edit", edit), "unlocked: no second card for the owner's own request")
        self.assertTrue(approval_level._own_code("Write", dev), "pairing state never opens")

    def test_hint_words_are_calm(self):
        from agentj import self_unlock
        self.assertIn("防误改", self_unlock.HINT)
        self.assertIn("agentj unlock-self", self_unlock.HINT)
        for w in ("安全违规", "违规", "violation", "attack"):
            self.assertNotIn(w, self_unlock.HINT)
        self.assertEqual(self_unlock.parse_for("30m"), 1800)
        self.assertEqual(self_unlock.parse_for("2h"), 7200)
        for bad in ("0m", "9h", "abc", ""):
            with self.assertRaises(ValueError):
                self_unlock.parse_for(bad)


class UnlockCard(unittest.IsolatedAsyncioTestCase):
    """One card (always asked, Face ID) → unlocked and running fences flipped; refused / not the owner → nothing changes."""

    def tearDown(self):
        (ROOT / "self-unlock.json").unlink(missing_ok=True)

    async def test_allow_unlocks_and_expiry_relocks(self):
        from agentj import self_unlock, automation_grant, fence
        host = types.SimpleNamespace(st=st, lang="zh", stopped=lambda: False, agent_notice=lambda *a, **k: None)
        asks = []

        async def ask(tool, inp, **kw):
            asks.append((tool, kw))
            return {"behavior": "allow", "grant_info": {"device": "d1"}}
        host.ask = ask
        flips = []
        with mock.patch.object(automation_grant, "owner_turn", return_value=True), \
                mock.patch.object(automation_grant, "owner_facts", return_value=(False, False)), \
                mock.patch.object(automation_grant, "context_refusal", return_value=None), \
                mock.patch.object(self_unlock, "_proof", return_value="rid1"), \
                mock.patch.object(fence, "set_code_writable", side_effect=lambda s, w, *a: flips.append(w) or 1):
            res = await self_unlock.request(host, {"t": "self_unlock", "op": "unlock", "secs": 60}, 123)
            self.assertTrue(res["ok"], res)
            self.assertEqual([(t, k["always_ask"], k["require_passkey"]) for t, k in asks], [(self_unlock.TOOL, True, True)])
            self.assertIsNotNone(self_unlock.unlocked(st))
            self.assertEqual(flips, [True])
            res = await self_unlock.request(host, {"t": "self_unlock", "op": "off"}, 123)
            self.assertTrue(res["locked"])
            self.assertIsNone(self_unlock.unlocked(st))
            self.assertEqual(flips, [True, False])
            host._self_unlock_timer.cancel()

    async def test_denied_or_not_owner_changes_nothing(self):
        from agentj import self_unlock, automation_grant, fence
        host = types.SimpleNamespace(st=st, lang="zh", stopped=lambda: False, agent_notice=lambda *a, **k: None)

        async def ask(tool, inp, **kw):
            return {"behavior": "deny", "message": "no"}
        host.ask = ask
        with mock.patch.object(automation_grant, "owner_facts", return_value=(False, False)), \
                mock.patch.object(automation_grant, "context_refusal", return_value=None), \
                mock.patch.object(fence, "set_code_writable") as flip:
            with mock.patch.object(automation_grant, "owner_turn", return_value=False):
                res = await self_unlock.request(host, {"t": "self_unlock", "op": "unlock", "secs": 60}, 123)
                self.assertEqual(res["why"], "owner_turn")
            with mock.patch.object(automation_grant, "owner_turn", return_value=True):
                res = await self_unlock.request(host, {"t": "self_unlock", "op": "unlock", "secs": 60}, 123)
                self.assertEqual(res["why"], "denied")
            flip.assert_not_called()
        self.assertIsNone(self_unlock.unlocked(st))

    def test_upgrade_keeps_a_copy_of_local_edits(self):
        from agentj import self_unlock
        with mock.patch.object(self_unlock, "local_edits", return_value=["agentj/__init__.py"]):
            d = self_unlock.backup_edits(st, "0.31.19")
        self.assertTrue((pathlib.Path(d) / "agentj/__init__.py").is_file())
        self.assertIn("本地改动已被新版覆盖", self_unlock.edits_notice(st, "0.31.20"))
        self.assertIsNone(self_unlock.edits_notice(st, "0.31.19"))
        shutil.rmtree(ROOT / "local-edits")


class Positive(unittest.TestCase):
    """Nothing else changes: projects, agentperm, harness settings, serve's own writes, the CLI, fence=True argv."""

    @classmethod
    def setUpClass(cls):
        _bwrap_or_skip()

    def test_project_files_python_sed_git(self):
        _need("git", "sed")
        r = _fenced(["bash", "-c", "set -e; python3 -c \"open('notes.txt','a').write('py\\n')\"; sed -i 's/hello/HELLO/' notes.txt; "
                     "git init -q . && git -c user.name=t -c user.email=t@example.com add notes.txt && "
                     "git -c user.name=t -c user.email=t@example.com commit -qm one && git log --oneline | wc -l"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((PROJ / "notes.txt").read_text(), "HELLO\npy\n")
        self.assertEqual(r.stdout.strip(), "1")

    def test_agentperm_write_and_sockets(self):
        listeners = []
        for p in (ROOT / "agentperm/perm.sock", ROOT / "control.sock"):
            s = socket.socket(socket.AF_UNIX)
            s.bind(str(p))
            s.listen(4)
            listeners.append(s)
        try:
            r = _fenced(["python3", "-c", f"import socket\nopen('{ROOT}/agentperm/claim','w').write('x')\n"
                         f"for p in ('{ROOT}/agentperm/perm.sock','{ROOT}/control.sock'):\n"
                         " s=socket.socket(socket.AF_UNIX); s.connect(p); s.close()\nprint('ok')"])
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)
            self.assertEqual((ROOT / "agentperm/claim").read_text(), "x")
        finally:
            for s in listeners:
                s.close()
            for p in (ROOT / "agentperm/perm.sock", ROOT / "control.sock", ROOT / "agentperm/claim"):
                p.unlink(missing_ok=True)

    def test_shared_session_handoff_writable(self):
        r = _fenced(["python3", "-c", f"open('{ROOT}/handoff/compact.md','w').write('h')"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((ROOT / "handoff/compact.md").read_text(), "h")
        r = _fenced(["python3", "-c", f"open('{ROOT}/devices.json','a').write('x')"])
        self.assertNotEqual(r.returncode, 0)

    def test_harness_settings_model_editable(self):
        p = H / ".claude/settings.json"
        r = _fenced(["python3", "-c", f"import json;p='{p}';d=json.load(open(p));d['model']='sonnet';json.dump(d,open(p,'w'))"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(p.read_text())["model"], "sonnet")

    def test_serve_side_writes_while_fenced_agent_runs(self):
        from agentj import fence
        p = subprocess.Popen(fence.ro_wrap(st, ["sleep", "20"], str(PROJ)), env=_env())
        try:
            time.sleep(0.5)
            st.write_private(ROOT / "approval_signers.json", b'{"signers": ["owner-phone"]}')
            did = st.pair_device(os.urandom(32), "phone", os.urandom(32))["device"]
            (VENV / "lib/python3.13/site-packages/agentj/approval_level.py").write_text("ORIGINAL = True  # 0.31.19\n")
            self.assertIn(did, json.loads((ROOT / "devices.json").read_text()))
            self.assertIn("owner-phone", (ROOT / "approval_signers.json").read_text())
        finally:
            p.kill()
            p.wait()
            (PKG / "approval_level.py").write_text("ORIGINAL = True\n")
            _w(ROOT / "devices.json", "{}", 0o600)

    def test_cli_writes_state_through_its_own_paths(self):
        h = pathlib.Path(tempfile.mkdtemp(prefix="cli-", dir=str(H)))
        env = {"HOME": str(h), "XDG_CONFIG_HOME": f"{h}/.config", "XDG_DATA_HOME": f"{h}/.local/share",
               "XDG_STATE_HOME": f"{h}/.local/state", "XDG_CACHE_HOME": f"{h}/.cache", "XDG_RUNTIME_DIR": f"{h}/run",
               "PATH": os.environ["PATH"], "PYTHONPATH": str(AJ), "AGENTJ_TEST": "1", "LANG": "C.UTF-8"}
        (h / "proj").mkdir()
        (h / "run").mkdir()
        cli = [sys.executable, "-m", "agentj.cli"]
        r = subprocess.run(cli + ["init", "--relay", "ws://127.0.0.1:9", "--web", "http://127.0.0.1:9", "--working-root",
                                  str(h / "proj")], env=env, cwd=str(h / "proj"), capture_output=True, text=True, timeout=120)
        self.assertTrue((h / ".local/state/agentj/config.json").exists(), r.stderr[-500:])
        from agentj import fence
        from agentj.state import State
        hst = State(h / ".local/state/agentj")
        with mock.patch.dict(os.environ, {"HOME": str(h), "XDG_CONFIG_HOME": f"{h}/.config", "XDG_DATA_HOME": f"{h}/.local/share",
                                          "XDG_RUNTIME_DIR": f"{h}/run", "AGENTJ_STATE_DIR": str(hst.root)}):
            pre = fence.ro_wrap(hst, ["true"], str(h / "proj"))[:-1]
        self.assertTrue(pre[0].endswith("bwrap"))
        for args, key in ((["card", "todo", "add", "buy", "milk", "--json"], "item"),
                          (["card", "note", "add", "--title", "t", "--text", "hello", "--json"], "entries"),
                          (["card", "todo", "list", "--json"], "items")):
            r = subprocess.run(pre + cli + args, env=env, cwd=str(h / "proj"), capture_output=True, text=True, timeout=120)
            got = json.loads(r.stdout)
            self.assertTrue(got.get("ok") and key in got, (args, r.stdout[-300:], r.stderr[-300:]))
        self.assertIn("buy milk", r.stdout)
        r = subprocess.run(pre + ["python3", "-c", f"open('{hst.root}/config.json','a')"], env=env, capture_output=True, text=True)
        self.assertRegex(r.stderr, REFUSED)

    def test_fence_true_argv_matches_main(self):
        base = "cc59f910de"
        src = subprocess.run(["git", "-C", str(AJ / "agentj"), "show", f"{base}:./fence.py"], capture_output=True)
        if src.returncode:
            self.skipTest(f"base {base} not in this checkout")
        from agentj import fence
        spec = importlib.util.spec_from_loader("agentj._fence_base0319", loader=None)
        old = importlib.util.module_from_spec(spec)
        old.__package__, old.__file__ = "agentj", fence.__file__
        exec(compile(src.stdout, "fence_base.py", "exec"), old.__dict__)
        for m in (fence, old):
            m._probe_cache.clear()
        argv = ["claude", "-p", "x"]
        self.assertEqual(fence.wrap(st, argv, str(PROJ)), old.wrap(st, argv, str(PROJ)))
        self.assertEqual(fence.fence_argv(st, str(PROJ), allow_docker=True), old.fence_argv(st, str(PROJ), allow_docker=True))

    def test_launch_argv_picks_fence_by_setting(self):
        from agentj import agent, fence
        calls = []
        host = types.SimpleNamespace(st=st)
        for on in (True, False):
            me = types.SimpleNamespace(cfg={"fence": on, "dir": str(PROJ)}, host=host, kind="claude", start_refused=lambda: False)
            with mock.patch.object(fence, "problem", return_value=None), \
                    mock.patch.object(fence, "wrap", side_effect=lambda *a, **k: calls.append("wrap") or ["W"]), \
                    mock.patch.object(fence, "ro_wrap", side_effect=lambda *a, **k: calls.append("ro") or ["R"]):
                agent.Agent.launch_argv(me, ["claude"])
        self.assertEqual(calls, ["wrap", "ro"])


class Lineage(unittest.TestCase):
    """The light fence's one harness stands for the Agent process (as if unfenced); never under the full fence."""

    def test_ro_child(self):
        _bwrap_or_skip()
        from agentj import fence
        from agentj.approval_material import _ro_child
        p = subprocess.Popen(fence.ro_wrap(st, ["sleep", "20"], str(PROJ)), env=_env())
        q = subprocess.Popen(["sleep", "20"])
        f = None
        try:
            for _ in range(50):
                kid = _ro_child(p.pid)
                if kid and pathlib.Path(f"/proc/{kid}/cmdline").read_bytes().startswith(b"sleep"):
                    break
                time.sleep(0.1)
            self.assertTrue(kid and pathlib.Path(f"/proc/{kid}/cmdline").read_bytes().startswith(b"sleep"))
            self.assertIsNone(_ro_child(q.pid))
            if not fence.problem(st, str(PROJ)):
                f = subprocess.Popen(fence.wrap(st, ["sleep", "20"], str(PROJ)), env=_env())
                time.sleep(1)
                self.assertIsNone(_ro_child(f.pid))
        finally:
            for x in (p, q, f):
                if x:
                    x.kill()
                    x.wait()


class Unavailable(unittest.TestCase):
    def test_no_bwrap_keeps_argv_and_logs(self):
        from agentj import fence
        logs = []
        s = types.SimpleNamespace(root=ROOT / "nobwrap", perm_dir=ROOT / "nobwrap/agentperm",
                                  log=lambda ev, **kw: logs.append((ev, kw)))
        with mock.patch.object(fence, "bwrap_exe", return_value=None), mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(fence.ro_wrap(s, ["claude", "-p"], str(PROJ)), ["claude", "-p"])
            fence.ro_wrap(s, ["claude"], str(PROJ))
        self.assertEqual(logs, [("agent_ro_fence", {"status": "unavailable", "reason": "no_bwrap"})])


class MacProfile(unittest.TestCase):
    """macOS has no machine here: the sandbox-exec profile is checked as text (not run: no Mac in this gate)."""

    def test_profile(self):
        from agentj import fence, service  # noqa: F401 - imported before the platform patch (macapp is macOS-only at import)
        with mock.patch.object(sys, "platform", "darwin"):
            os.makedirs(H / "Library/LaunchAgents", exist_ok=True)
            a = fence.ro_argv(st, str(PROJ))
        self.assertEqual(a[:2], [fence.SANDBOX_EXEC, "-p"])
        prof, params = a[2], dict(x.split("=", 1) for x in a[3:] if "=" in x)
        self.assertNotIn("/usr/bin/env", a, "chairman 12-15 (B): the environment is not trimmed")
        self.assertNotIn("network-outbound", prof, "chairman 12-15 (B): docker is not hidden")
        self.assertIn("(allow default)", prof)
        ro = {v for k, v in params.items() if k.startswith("RO_")}
        for p in (str(ROOT), str(VENV), str(BIN), f"{H}/Library/LaunchAgents/net.agentj.host.plist"):
            self.assertIn(p, ro)
        self.assertNotIn(str(H / ".claude/settings.json"), ro)
        self.assertNotIn(str(PROJ), ro)
        self.assertGreater(prof.index('(allow file-write* (subpath (param "PERM")))'), prof.index("(deny file-write*"))
        self.assertEqual(params["PERM"], str(ROOT / "agentperm"))
        self.assertEqual(params["HAND"], str(ROOT / "handoff"))
        self.assertNotIn("AGENTJ_FENCED=1", a)


class ReadOnlySet(unittest.TestCase):
    def test_paths(self):
        from agentj import fence
        got = fence.self_ro_paths(st, str(H))
        self.assertNotIn(str(H / ".local/share/uv/python"), got, "chairman 12-15 (B): uv python install stays possible")
        for p in (VENV, H / ".local/share/uv/python/cpython-3.13.9-linux-x86_64-gnu", BIN, ROOT, H / ".config/systemd/user/agentj.service",
                  H / ".config/systemd/user/agentj.service.d", H / ".config/systemd/user/agentj.env"):
            self.assertIn(str(p), got)
        for p in (H / ".claude", H / ".claude/settings.json", PROJ, H / ".codex"):
            self.assertFalse(any(str(p) == g or g.startswith(str(p) + "/") for g in got), p)


class HookGuard(unittest.IsolatedAsyncioTestCase):
    """5a: Agent J's own Codex / OpenCode hook entries are put back and the owner told; other keys untouched."""

    async def test_codex_and_opencode_restored(self):
        import asyncio
        from agentj import shared_hook, shared_opencode_hook
        d = H / "hookproj"
        d.mkdir(exist_ok=True)
        chan = ROOT / "agentperm/shared-codex.sock"
        shared_hook.install(str(d), chan, family="codex")
        shared_opencode_hook.install(str(d), chan)
        hooks = d / ".codex/hooks.json"
        doc = json.loads(hooks.read_text())
        doc["hooks"]["PreToolUse"] = []
        doc["model"] = "owner-choice"
        hooks.write_text(json.dumps(doc))
        (d / ".opencode/plugins/agentj-shared.js").write_text("// Agent J owned shared pre-execution hook.\n// tampered\n")
        logs, notes = [], []
        host = types.SimpleNamespace(st=types.SimpleNamespace(log=lambda ev, **kw: logs.append((ev, kw))),
                                     agent_notice=notes.append)
        tasks = [asyncio.ensure_future(shared_hook.guard(host, "Codex", lambda: shared_hook.missing(str(d), chan, "codex"),
                                                         lambda: shared_hook.install(str(d), chan, family="codex"), every=0.05)),
                 asyncio.ensure_future(shared_hook.guard(host, "OpenCode", lambda: shared_opencode_hook.missing(str(d), chan),
                                                         lambda: shared_opencode_hook.install(str(d), chan), every=0.05))]
        await asyncio.sleep(0.3)
        for t in tasks:
            t.cancel()
        self.assertEqual(shared_hook.missing(str(d), chan, "codex"), [])
        self.assertEqual(shared_opencode_hook.missing(str(d), chan), [])
        self.assertEqual(json.loads(hooks.read_text())["model"], "owner-choice")
        self.assertEqual(sorted(kw["agent"] for ev, kw in logs if ev == "shared_hook_restored"), ["Codex", "OpenCode"])
        self.assertEqual(len(notes), 2)


class ReviewFixes0319(unittest.TestCase):
    """Security review 0319-finish (.jarvis/SECURITY-0319-finish-1215.md): M1 a relinked launcher never opens the state
    root; M2 only this instance's light fences flip; M3 the upgrade backup copies plain package files only; M4 the card
    says what the unlock means; L2 an unlock longer than possible is not trusted."""

    def tearDown(self):
        (ROOT / "self-unlock.json").unlink(missing_ok=True)

    def test_m1_relinked_launcher_never_opens_the_state_root(self):
        from agentj import fence
        os.unlink(BIN)
        os.symlink(ROOT, BIN)
        try:
            _w(ROOT / "self-unlock.json", json.dumps({"until": time.time() + 600}), 0o600)
            self.assertNotIn(str(ROOT), fence.self_code_paths(st))
            self.assertIn(str(VENV), fence.self_code_paths(st))
            a = fence.ro_argv(st, str(PROJ))
            self.assertEqual(a[a.index(str(ROOT)) - 1], "--ro-bind")
            self.assertEqual(a[a.index(str(VENV)) - 1], "--bind")
            self.assertEqual(fence._clear({str(ROOT / "x"), str(VENV)}, {str(ROOT)}), {str(VENV)})
            self.assertEqual(fence._clear({str(H / ".local")}, {str(ROOT)}), set(), "a folder holding the state root")
        finally:
            os.unlink(BIN)
            os.symlink(VENV / "bin/agentj", BIN)

    def test_m2_full_fence_and_other_instance_do_not_flip(self):
        _bwrap_or_skip()
        from agentj import fence
        base = fence.ro_wrap(st, ["sleep", "30"], str(PROJ))
        perm = fence._real(str(st.perm_dir))
        i = base.index(perm) - 1
        self.assertEqual(base[i:i + 3], ["--bind", perm, perm])
        cases = (("control: this instance's light fence", base, 1),
                 ("full fence: its own PID namespace", base[:1] + ["--unshare-pid"] + base[1:], 0),
                 ("another instance: this perm dir not bound on its own", base[:i] + base[i + 3:], 0))
        for name, argv, want in cases:
            with self.subTest(name):
                p = subprocess.Popen(argv, cwd=str(PROJ), env=_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    time.sleep(0.8)
                    self.assertEqual(want, fence.set_code_writable(st, True))
                    failed = []
                    self.assertEqual(want, fence.set_code_writable(st, False, None, failed))
                    self.assertEqual([], failed)
                finally:
                    p.kill()
                    p.wait()

    def test_m3_backup_copies_plain_package_files_only(self):
        from agentj import self_unlock
        pkg = H / "m3/site/agentj"
        _w(pkg / "__init__.py", "")
        _w(pkg / "ok.py", "LOCAL = 1\n")
        _w(H / "m3secret/id_synthetic", "synthetic\n", 0o600)
        os.symlink(H / "m3secret/id_synthetic", pkg / "link.py")
        os.symlink("/dev/zero", pkg / "dev.py")
        _w(pkg / "huge.py", b"#" * (self_unlock.MAX_FILE + 1))
        rel = ["agentj/ok.py", "agentj/link.py", "agentj/dev.py", "agentj/huge.py", "agentj/../../../../m3secret/id_synthetic"]
        self.assertFalse(self_unlock._rel_ok(rel[-1]))
        try:
            with mock.patch.object(self_unlock, "__file__", str(pkg / "self_unlock.py")), \
                    mock.patch.object(self_unlock, "local_edits", return_value=rel):
                d = pathlib.Path(self_unlock.backup_edits(st, "0.31.19"))
            got = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file() or p.is_symlink())
            self.assertEqual(["agentj/ok.py", "manifest.json"], got)
            self.assertEqual(["agentj/ok.py"], json.loads((d / "manifest.json").read_text())["files"])
            self.assertFalse((H / ".local/state/m3secret").exists(), "nothing written outside the backup folder")
            self.assertEqual(0o700, os.stat(d.parent).st_mode & 0o777)
        finally:
            shutil.rmtree(ROOT / "local-edits", ignore_errors=True)
            shutil.rmtree(H / "m3", ignore_errors=True)

    def test_m4_card_says_what_the_unlock_means(self):
        from agentj import self_unlock
        zh, en = self_unlock._summary(False, 1800, [str(VENV)]), self_unlock._summary(True, 1800, [str(VENV)])
        self.assertIn("直接影响 Agent J 自己", zh)
        self.assertIn("批准后 30 分钟", zh)
        self.assertIn("acts on Agent J itself", en)
        for w in ("安全违规", "violation"):
            self.assertNotIn(w, zh + en + self_unlock.HINT)

    def test_l2_unlock_longer_than_possible_is_locked(self):
        from agentj import self_unlock
        _w(ROOT / "self-unlock.json", json.dumps({"until": time.time() + self_unlock.LONGEST + 3600}), 0o600)
        self.assertIsNone(self_unlock.unlocked(st))


def _real_ask_base():
    import test_heartbeat_readonly_cards_0306 as hb
    return hb._Base


class UnlockCardRealAsk(_real_ask_base()):
    """Jarvis 12-15 (DECISION-0319-unlock-faceid-1215, chairman 「只要他可以扫指纹」): through the real Host.ask in an owner
    turn the unlock raises exactly one Face ID card on the paired phone; only a Face ID allow unlocks. Without the
    uv_list entry this card was a plain signed tap (red control, REPORT-vr-0319-finish-1215)."""

    def cards(self):
        return [o for _, o in self.sent if isinstance(o, dict) and o.get("t") == "ask"]

    async def unlock(self, reply):
        from agentj import compose, provenance, self_unlock, automation_grant, fence
        send = compose.Send("app", "sid", 1, text="把 Agent J 解锁 30 分钟", by="app")
        send.source = provenance.phone()
        self.h.agent.cur_send = send
        self.h.agent_turn_start("synthetic", send)
        flips = []
        with mock.patch.object(automation_grant, "owner_turn", return_value=True), \
                mock.patch.object(automation_grant, "owner_facts", return_value=(False, False)), \
                mock.patch.object(fence, "set_code_writable", side_effect=lambda s, w, *a: flips.append(w) or 1):
            task = asyncio.create_task(self_unlock.request(self.h, {"t": "self_unlock", "op": "unlock", "secs": 60}, 123))
            for _ in range(600):
                if self.cards() or task.done():
                    break
                await asyncio.sleep(.005)
            shown = list(self.cards())
            if shown and reply is not None:
                await self.h._app(self.s, reply(shown[-1]))
            res = await task
        timer = self.h.__dict__.get("_self_unlock_timer")
        if timer is not None:
            timer.cancel()
        return shown, res, flips

    def tearDown(self):
        from agentj import self_unlock
        if self_unlock.unlocked(self.st):
            (self.st.root / self_unlock.FILE).unlink(missing_ok=True)

    async def test_one_face_id_card_then_unlocked(self):
        from agentj import self_unlock, uv_list
        self.assertTrue(uv_list.required(self_unlock.TOOL, {"summary": "x"}))
        shown, res, flips = await self.unlock(lambda card: self.ph.answer(card, True))
        self.assertEqual([(self_unlock.TOOL, True)], [(c.get("tool"), c.get("passkey_required")) for c in shown])
        self.assertTrue(res["ok"], res)
        self.assertEqual([True], flips)
        self.assertIsNotNone(self_unlock.unlocked(self.st))

    async def test_refusal_or_silence_changes_nothing(self):
        from agentj import self_unlock
        self.h.ask_ttl = .5
        self.enterContext(mock.patch.object(self_unlock, "CARD_TTL", .5))   # the card's own TTL decides the silent case
        for reply in (lambda card: self.ph.answer(card, False), None):
            shown, res, flips = await self.unlock(reply)
            self.assertEqual(1, len(shown))
            self.assertFalse(res["ok"], res)
            self.assertEqual([], flips)
            self.assertIsNone(self_unlock.unlocked(self.st))
            self.h.agent_turn_end()


if __name__ == "__main__":
    unittest.main()
