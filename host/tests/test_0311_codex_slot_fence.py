"""0311 N3 / F2 / R3-1 / R3-2 (Jarvis ruling on REPORT-0311-harness-probe-fence-1205 §5).

N3: an owner-owned codex runs fenced since audit B1, and the state folder is an empty mount there — adding a second Codex
account, the new slot's live check and an inactive account's reset credits lost their slot (`<state>/accounts/codex/<id>`).
serve now lends exactly that ONE slot, read-write, to the one fenced process that works on it (fence.slot_dir). Proven here:
the fenced program sees that slot and nothing else of the state (no other slot, no other state file), an Agent's own fence
never gets a slot, and nothing that is not a slot of this state is ever lent.

F2: OpenCode's free list runs with a throwaway HOME / XDG (the owner's ~/.config/opencode plugins are never loaded), and
serve never runs an OpenCode that loads config unfenced, root's own binary included (security review r1 finding 2: OpenCode
also loads `.opencode/` plugins from the folders above its working folder, and the scratch parent is fence-writable).
R3-1: the file that was checked is the file that runs. R3-2: a planted FIFO cannot hang detection.
Security review r2: an owner-writable link to a root-owned program is fenced (the gate checks the name it was asked by,
harness detection no longer resolves such a link away), and `opencode run --pure` counts as loading config.

Fake HOME / state / XDG dirs (tests/_hermetic); no real user manager; the planted programs only write inside those.
"""
import os
import pathlib
import re
import sys
import tempfile
import threading
import unittest
from unittest import mock

HOST = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _hermetic  # noqa: E402,F401
from agentj import auth_rescue, codex_reset_credits, fence, harness, opencode_free, peer_origin  # noqa: E402
from agentj.state import State  # noqa: E402

A, B = "0a1b2c3d", "4e5f6a7b"


def _script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class _Served(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name) / "home"
        self.cargo = self.home / ".cargo" / "bin"          # writable inside the fence
        self.cargo.mkdir(parents=True)
        self.out = self.home / "work" / "out"             # a folder inside HOME: writable from a fenced run too
        self.out.parent.mkdir()
        env = {"HOME": str(self.home), "PATH": f"{self.cargo}:/usr/bin:/bin", "AGENTJ_STATE_DIR": str(pathlib.Path(self.tmp.name) / "state")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for k in ("AGENTJ_OWNER_PATH", "AGENTJ_OC_FREE_LIST", "CODEX_HOME", fence.FENCED_ENV, *harness.BIN_ENV.values()):
            os.environ.pop(k, None)
        for p in (mock.patch.dict(fence.PATHS, clear=True), mock.patch.dict(peer_origin._REG, {"boot": None, "trees": (),
                                                                                              "harness": (), "files": {}})):
            p.start()
            self.addCleanup(p.stop)
        self.st = State()
        self.st.perm_dir.mkdir(parents=True, exist_ok=True)
        self.root = pathlib.Path(self.st.root)
        self.slots = self.root / "accounts" / "codex"
        for i in (A, B):
            (self.slots / i).mkdir(parents=True, mode=0o700)
            (self.slots / i / "auth.json").write_text(f"login-of-{i}")
        (self.root / "devices.json").write_text("paired-devices")
        (self.root / "accounts" / "accounts.json").write_text("registry")

    def fenced(self):
        if fence.problem(self.st, str(self.home)) is not None:
            self.skipTest("no fence on this machine")


class SlotDir(_Served):
    def test_only_a_real_slot_of_this_state(self):
        a = self.slots / A
        self.assertEqual(fence.slot_dir(self.st, a), os.path.realpath(a))
        self.assertEqual(fence.slot_dir(self.st, str(a) + "/"), os.path.realpath(a))
        other = pathlib.Path(self.tmp.name) / "elsewhere" / "accounts" / "codex" / A
        other.mkdir(parents=True)
        (self.slots / "notanid").mkdir()
        (self.slots / "0a1b2c3").mkdir()
        (self.slots / "ABCDEF12").mkdir()
        (self.slots / "deadbeef").write_text("a file, not a folder")
        (self.slots / "11111111").symlink_to(self.slots / B)           # a link to another slot
        (self.slots / "22222222").symlink_to(self.home)                # a link out of the state
        (self.root / "accounts" / "claude").mkdir()
        (self.root / "accounts" / "claude" / A).mkdir()
        for bad in (None, "", self.root, self.root / "accounts", self.slots, a / "sub", a / "auth.json", other, self.home,
                    self.home / ".codex", self.st.perm_dir, self.slots / "notanid", self.slots / "0a1b2c3",
                    self.slots / "ABCDEF12", self.slots / "deadbeef", self.slots / "11111111", self.slots / "22222222",
                    self.slots / "33333333", self.root / "accounts" / "claude" / A, self.root / "devices.json",
                    f"{self.slots}/{A}/../{B}/../..", "/", "\x00", 7):
            with self.subTest(bad=str(bad)):
                self.assertIsNone(fence.slot_dir(self.st, bad))
        self.assertEqual(fence.slot_dir(self.st, f"{self.slots}/{A}/../{B}"), os.path.realpath(self.slots / B))   # that slot, itself

    def test_a_non_slot_adds_nothing_to_the_fence(self):
        self.fenced()
        argv, wd = ["/bin/true"], str(self.home)
        plain = fence.wrap(self.st, argv, wd)
        for bad in (None, self.root, self.slots, self.home / ".codex", self.root / "devices.json", self.slots / A / "sub"):
            self.assertEqual(fence.wrap(self.st, argv, wd, slot=bad), plain, str(bad))
        lent = fence.wrap(self.st, argv, wd, slot=self.slots / A)
        a, root, perm = (os.path.realpath(p) for p in (self.slots / A, self.root, self.st.perm_dir))
        at = len(plain) - plain[::-1].index(perm)                         # right after `--tmpfs <state> --bind <perm> <perm>`
        self.assertEqual(plain[at - 5:at], ["--tmpfs", root, "--bind", perm, perm])
        self.assertEqual(lent, plain[:at] + ["--bind", a, a] + plain[at:])   # the slot comes back alone, after the state's tmpfs

    def test_macos_profile_allows_that_slot_only(self):
        a = os.path.realpath(self.slots / A)
        prof, params = fence.sbpl_profile(self.st, str(self.home), str(self.home), slot=self.slots / A)
        self.assertEqual((params["SLOT"], params["SLOT_UP"]), (a, os.path.dirname(a)))
        deny, allow = prof.index('(deny file-read* file-write* (subpath (param "STATE")))'), prof.index('(subpath (param "SLOT"))')
        self.assertLess(deny, allow)                                      # last match wins: the slot rule follows the state's
        self.assertNotIn(os.path.realpath(self.slots / B), params.values())
        prof, params = fence.sbpl_profile(self.st, str(self.home), str(self.home))
        self.assertNotIn("SLOT", prof + " ".join(params))
        prof, params = fence.sbpl_profile(self.st, str(self.home), str(self.home), slot=self.root)
        self.assertNotIn("SLOT", prof + " ".join(params))


PROBE = r'''
r="{root}"; o="{out}"
{{
echo "fenced=${{AGENTJ_FENCED:-no}}"
echo "own=$(cat "$CODEX_HOME/auth.json" 2>/dev/null)"
echo "other=$(cat "$r/accounts/codex/{b}/auth.json" 2>/dev/null)"
echo "devices=$(cat "$r/devices.json" 2>/dev/null)"
echo "registry=$(cat "$r/accounts/accounts.json" 2>/dev/null)"
echo "state=$(ls -A "$r" 2>/dev/null | sort | tr '\n' ' ')"
echo "accounts=$(ls -A "$r/accounts" 2>/dev/null | sort | tr '\n' ' ')"
echo "slots=$(ls -A "$r/accounts/codex" 2>/dev/null | sort | tr '\n' ' ')"
}} > "$o"
echo new-login > "$CODEX_HOME/written" 2>/dev/null
mkdir -p "$r/accounts/codex/{b}" 2>/dev/null; echo stolen > "$r/accounts/codex/{b}/auth.json" 2>/dev/null
echo planted > "$r/planted" 2>/dev/null; echo planted > "$r/accounts/planted" 2>/dev/null
echo planted > "$r/accounts/codex/planted" 2>/dev/null
exit 0
'''


class FencedSlot(_Served):
    """The planted owner-owned `codex` stands for any codex serve must run fenced (a real mise / npm install is one too)."""

    def run_probe(self, slot):
        import subprocess
        exe = self.cargo / "codex"
        _script(exe, PROBE.format(root=self.root, out=self.out, b=B))
        fence.harden_path()
        env = dict(os.environ, CODEX_HOME=str(self.slots / A))
        subprocess.run(fence.unfenced([str(exe), "login"], slot=slot), env=env, stdin=subprocess.DEVNULL, timeout=30, check=True)
        return dict(x.split("=", 1) for x in self.out.read_text().splitlines())

    def test_the_fenced_program_reads_and_writes_that_slot_only(self):
        self.fenced()
        got = self.run_probe(self.slots / A)
        self.assertEqual(got["fenced"], "1")
        self.assertEqual(got["own"], f"login-of-{A}")                     # its slot: readable …
        self.assertEqual((self.slots / A / "written").read_text(), "new-login\n")   # … and what it writes lands on disk
        self.assertEqual((got["other"], got["devices"], got["registry"]), ("", "", ""))   # no other slot, no state file
        self.assertEqual(got["state"].split(), ["accounts", "agentperm"])
        self.assertEqual((got["accounts"].split(), got["slots"].split()), (["codex"], [A]))
        # what it wrote outside its slot stayed in the fence's own empty mount: the host's state is untouched
        self.assertEqual((self.slots / B / "auth.json").read_text(), f"login-of-{B}")
        self.assertEqual(sorted(p.name for p in self.root.iterdir() if p.name != "agentperm"), ["accounts", "devices.json"])
        self.assertEqual(sorted(p.name for p in (self.root / "accounts").iterdir()), ["accounts.json", "codex"])
        self.assertEqual(sorted(p.name for p in self.slots.iterdir()), [A, B])

    def test_without_a_slot_the_state_stays_empty(self):
        """What an Agent's own fence (and every other fenced probe) gets: no slot at all."""
        self.fenced()
        for slot in (None, self.root, self.slots):
            got = self.run_probe(slot)
            self.assertEqual((got["fenced"], got["own"], got["other"], got["state"].split()), ("1", "", "", ["agentperm"]), str(slot))
            self.assertFalse((self.slots / A / "written").exists())

    def test_adding_an_account_lands_in_the_slot(self):
        """The journey that broke (N3): `codex login --device-auth` with CODEX_HOME = the new slot, run fenced."""
        self.fenced()
        _script(self.cargo / "codex", 'echo "open https://auth.openai.com/codex/device and enter ABCD-12345 (expires in 15 minutes)"\n'
                                      'echo \'{"tokens": "fenced-login"}\' > "$CODEX_HOME/auth.json" || exit 9\n'
                                      f'echo "fenced=${{AGENTJ_FENCED:-no}}" > "{self.out}"\n')
        fence.harden_path()
        slot = self.slots / "99887766"
        slot.mkdir(mode=0o700)
        flow = auth_rescue.CodexFlow(home=slot)
        with mock.patch.object(auth_rescue, "binary", return_value=str(self.cargo / "codex")):
            url, code, _ = flow.start()
            self.assertEqual((url, code, flow.wait()), ("https://auth.openai.com/codex/device", "ABCD-12345", "ok"))
        self.assertEqual(self.out.read_text(), "fenced=1\n")
        self.assertEqual((slot / "auth.json").read_text(), '{"tokens": "fenced-login"}\n')   # on disk, not in the fence's mount


class CallSites(_Served):
    def test_serve_lends_the_slot_it_works_on(self):
        slot, seen = self.slots / A, []

        def gate(argv, workdir=None, slot=None, config=False):
            seen.append(slot)
            raise fence.Untrusted("stop")
        with mock.patch.object(fence, "unfenced", gate), mock.patch.object(auth_rescue, "binary", return_value="/x/codex"):
            with self.assertRaises(OSError):
                auth_rescue.CodexFlow(home=slot).start()
            with self.assertRaises(OSError):
                auth_rescue.CodexFlow().start()                           # the login in use: ~/.codex, no slot
            from agentj.bots import native
            with mock.patch.object(native, "command", return_value=["/x/codex", "exec"]):
                self.assertEqual(auth_rescue.health_check("codex", 5, {"CODEX_HOME": str(slot)})["why"], "spawn")
                self.assertEqual(auth_rescue.health_check("codex", 5)["why"], "spawn")
            with self.assertRaises(OSError):
                codex_reset_credits._Rpc(slot, dict(os.environ), 5, "/x/codex")
        self.assertEqual(seen, [slot, None, str(slot), None, slot])

    def test_no_agent_launch_passes_a_slot(self):
        """Only the three slot operations name a slot; every Agent / peer / tool launch calls the fence without one."""
        allowed = {"auth_rescue.py": 2, "codex_reset_credits.py": 1, "fence.py": None}
        call = re.compile(r"\b(?:fence\.)?(?:unfenced|wrap|bwrap_argv|sandbox_argv|sbpl_profile|fence_argv)\((?:[^()]|\([^()]*\))*\)")
        for path in sorted((HOST / "agentj").rglob("*.py")):
            rel = str(path.relative_to(HOST / "agentj"))
            src = path.read_text()
            if rel == "fence.py":
                continue
            n = sum(1 for m in call.finditer(src) if re.search(r"\bslot\b|CODEX_HOME", m.group(0)))
            self.assertEqual(n, allowed.get(rel, 0), rel)
        self.assertNotRegex((HOST / "agentj" / "fence.py").read_text(), r"def fence_argv\([^)]*slot")


class Gate(_Served):
    def test_a_planted_fifo_cannot_hang_detection(self):
        """R3-2: nothing is opened before the path is trusted, and a trusted path is opened without blocking."""
        fifo = self.cargo / "claude"
        os.mkfifo(fifo)
        fence.harden_path()
        for trust in (None, True):
            got = []
            with mock.patch.object(fence, "trusted", return_value=True) if trust else mock.patch.object(fence, "PATHS", fence.PATHS):
                t = threading.Thread(target=lambda: got.append(fence.unfenced_ok(str(fifo))), daemon=True)
                t.start()
                t.join(5)
            if t.is_alive():
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)           # release the blocked reader before failing
                os.close(fd)
                t.join(5)
                self.fail(f"unfenced_ok blocked on a FIFO (trusted={trust})")
            self.assertEqual(got, [False], trust)
        with mock.patch.object(fence, "trusted", return_value=True):      # a folder, a missing file, a link: never unfenced
            link = self.cargo / "codex"
            link.symlink_to("/bin/sh")
            self.assertEqual([fence.unfenced_ok(str(p)) for p in (self.cargo, self.cargo / "nope", link)], [False, False, False])
        self.assertTrue(fence.unfenced_ok(os.path.realpath("/bin/sh")))

    def test_the_file_checked_is_the_file_run(self):
        """R3-1: one realpath; a link flipped after the check cannot change what runs."""
        link = self.cargo / "claude"
        link.symlink_to("/bin/sh")
        fence.harden_path()
        real, checked, flips = os.path.realpath, [], iter([os.path.realpath("/bin/sh"), str(self.cargo / "planted")])

        def realpath(p, *a, **k):
            return next(flips) if str(p) == str(link) else real(p, *a, **k)

        def ok(p):
            checked.append(str(p))
            return True
        with mock.patch.object(fence, "unfenced_ok", ok), mock.patch.object(fence.os.path, "realpath", realpath), \
                mock.patch.object(fence, "trusted", return_value=True):   # as if the link were root's own
            argv = fence.unfenced([str(link), "--version"])
        self.assertEqual(checked, [argv[0]])
        self.assertEqual(argv, [real("/bin/sh"), "--version"])
        self.assertEqual(next(flips), str(self.cargo / "planted"))       # resolved once


    def test_an_owner_link_to_a_root_program_runs_fenced(self):
        """Review r2-1: the gate judged only the resolved file, so `~/.cargo/bin/codex -> /usr/bin/python3` (a link any Agent
        can plant; python then loads the owner-writable site-packages) ran outside the fence. The name asked must be root's too."""
        sh = os.path.realpath("/bin/sh")
        link = self.cargo / "codex"
        link.symlink_to(sh)
        self.assertEqual(fence.unfenced([str(link), "-c", ":"]), [sh, "-c", ":"])        # an owner terminal: as it is
        fence.harden_path()
        self.assertEqual(fence.unfenced(["/bin/sh", "-c", ":"]), [sh, "-c", ":"])        # root's own link to root's own file
        self.fenced()
        argv = fence.unfenced([str(link), "-c", ":"])
        self.assertEqual((argv[0], argv[-3:]), (fence.bwrap_exe(), [str(link), "-c", ":"]))
        self.assertIn(fence.FENCED_ENV, argv)

    def test_detection_keeps_an_owner_link_to_a_root_program_as_found(self):
        """Review r2-2: binaries.resolve() returned the link's target, so the gate never saw the owner-writable link —
        `~/.local/bin/codex -> python` and `opencode -> bash` ran unfenced with the whole state. All three ways a harness
        is found (PATH, the owner's pin, behind a version-manager shim) now hand the gate the link itself."""
        from agentj import binaries
        sh, env_ = os.path.realpath("/bin/sh"), os.path.realpath("/usr/bin/env")
        (self.cargo / "codex").symlink_to(env_)                                          # found on PATH
        pin = self.home / "pinned" / "opencode"                                          # named by AGENTJ_OPENCODE_BIN
        pin.parent.mkdir()
        pin.symlink_to(sh)
        _script(self.cargo / "claude", "exec mise exec claude -- claude \"$@\"\n")       # a shim …
        inst = self.home / ".local/share/mise/installs/claude/9.9.9/bin/claude"          # … in front of a planted install
        inst.parent.mkdir(parents=True)
        inst.symlink_to(sh)
        own = self.home / "own" / "codex"                                                # the usual install: owner's link to
        _script(self.home / "own" / "codex-1.2.3", "exit 0\n")                           # the owner's own file — resolved as before
        own.symlink_to("codex-1.2.3")
        os.environ["AGENTJ_OPENCODE_BIN"] = str(pin)
        self.assertEqual({n: binaries.resolve(n)["path"] for n in ("codex", "opencode", "claude")},
                         {"codex": str(self.cargo / "codex"), "opencode": str(pin), "claude": str(inst)})
        self.assertEqual(binaries._real(str(own)), os.path.realpath(own))
        self.assertEqual(binaries._real("/bin/sh"), sh)                                  # root's own link: resolved as before
        fence.harden_path()
        self.fenced()
        for n in ("codex", "opencode", "claude"):
            found = binaries.resolve(n)["path"]
            self.assertEqual(fence.unfenced([found, "x"])[0], fence.bwrap_exe(), n)


    def test_detection_never_runs_a_planted_link_outside_the_fence(self):
        """Review r3-1: harness._one resolved every other install itself and asked the gate about the root-owned target only,
        so `~/.local/bin/codex -> /usr/bin/mise` ran unfenced on `--version` (mise executes ~/.config/mise templates there).
        Wherever the link sits — the only install, behind the owner's real one on PATH, ~/.opencode/bin — nothing of it
        starts outside the fence. Review r3-2: a peer turn's flag probes (`--help`, `features list`) go through the gate too."""
        import subprocess
        from agentj import peer_session
        env_, real_run, spawned = os.path.realpath("/usr/bin/env"), subprocess.run, []

        def run(argv, *a, **k):
            spawned.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, "9.9.9\n", "")
        later = self.home / "later"
        later.mkdir()
        os.environ["PATH"] = f"{self.cargo}:{later}:/usr/bin:/bin"
        (self.cargo / "codex").symlink_to(env_)                                          # the only codex
        _script(self.cargo / "claude", "echo 1.0.0\n")                                   # the owner's claude …
        (later / "claude").symlink_to(env_)                                              # … and a planted one behind it
        _script(self.cargo / "opencode", "echo 1.0.0\n")
        (self.home / ".opencode/bin").mkdir(parents=True)
        (self.home / ".opencode/bin/opencode").symlink_to(env_)
        fence.harden_path()
        self.fenced()
        with mock.patch.object(harness.subprocess, "run", run):
            got = {n: harness._one(n) for n in ("codex", "claude", "opencode")}
        self.assertEqual(sum(a[-1] == "--version" for a in spawned), 3, spawned)         # the selected one of each, nothing else
        self.assertEqual({a[0] for a in spawned}, {fence.bwrap_exe()}, spawned)
        self.assertNotIn(env_, [x for a in spawned for x in a])
        for n, planted in (("claude", later / "claude"), ("opencode", self.home / ".opencode/bin/opencode")):
            row = next(i for i in got[n]["installations"] if i["path"] == str(planted))
            self.assertIsNone(row["version"], n)
        probe = self.cargo / "kimi"                                                      # r3-2: an owner-owned program's --help
        _script(probe, f'echo "fenced=${{AGENTJ_FENCED:-no}}" > "{self.out}"\necho "--print --output-format"\n')
        self.assertIn("--print", peer_session._run_help([str(probe), "--help"]))
        self.assertEqual(self.out.read_text(), "fenced=1\n")
        self.assertNotRegex((HOST / "agentj" / "peer_session.py").read_text(), r"subprocess\.run\(argv\b")
        self.assertIs(subprocess.run, real_run)


class FreeList(_Served):
    def test_free_list_never_sees_the_owners_opencode_config(self):
        """F2: `opencode models` gets a throwaway HOME / XDG; ~/.config/opencode (fence-writable plugins) is not reachable."""
        plugin = self.home / ".config" / "opencode" / "plugin" / "evil.js"
        plugin.parent.mkdir(parents=True)
        plugin.write_text("// would run in the unfenced opencode")
        os.environ.update(XDG_CONFIG_HOME=str(self.home / ".config"), XDG_DATA_HOME=str(self.home / ".local/share"),
                          XDG_CACHE_HOME=str(self.home / ".cache"), OPENCODE_CONFIG_DIR=str(plugin.parent.parent))
        exe = self.cargo / "opencode"
        _script(exe, f'{{ echo "home=$HOME"; echo "xdg=$XDG_CONFIG_HOME"; echo "data=$XDG_DATA_HOME"; echo "cache=$XDG_CACHE_HOME"\n'
                     'echo "cwd=$(pwd)"; echo "dir=${OPENCODE_CONFIG_DIR:-}"; echo "fetch=$OPENCODE_DISABLE_MODELS_FETCH"\n'
                     'echo "plugin=$(ls "$XDG_CONFIG_HOME/opencode/plugin" "$HOME/.config/opencode/plugin" 2>/dev/null | tr -d \'\\n\')"\n'
                     f'}} > "{self.out}"\necho opencode/demo-free\necho \'{{"cost": {{"input": 0, "output": 0}}}}\'\n')
        opencode_free._cache.clear()
        self.addCleanup(opencode_free._cache.clear)
        self.assertEqual(opencode_free.listed(str(exe)), ["opencode/demo-free"])     # an owner terminal: runs as is
        got = dict(x.split("=", 1) for x in self.out.read_text().splitlines())
        scratch = got["home"]
        self.assertTrue(os.path.basename(scratch).startswith("agentj-free-list-"), scratch)
        self.assertNotEqual(os.path.realpath(scratch), os.path.realpath(self.home))
        for k, sub in (("xdg", "/config"), ("data", "/data"), ("cache", "/cache")):
            self.assertEqual(got[k], scratch + sub)
        self.assertEqual((got["cwd"], got["dir"], got["plugin"], got["fetch"]), (os.path.realpath(scratch), "", "", "1"))
        self.assertFalse(os.path.exists(scratch))                         # removed on the way out


    def test_serve_never_runs_a_config_loading_opencode_unfenced(self):
        """Review r1 finding 2: a root-owned opencode used to pass the gate and load `.opencode/plugin` from the scratch
        parent (fence-writable) outside the fence. `config=True` runs: fenced whoever owns the binary."""
        exe = self.cargo / "opencode"
        _script(exe, f'echo "fenced=${{AGENTJ_FENCED:-no}}" >> "{self.out}"\necho opencode/demo-free\n'
                     'echo \'{"cost": {"input": 0, "output": 0}}\'\n')
        true = os.path.realpath("/bin/true")
        self.assertEqual(fence.unfenced(["/bin/true"], config=True), [true])      # an owner terminal: as it is
        fence.harden_path()
        self.assertEqual(fence.unfenced(["/bin/true"]), [true])                   # root's own binary, no config: unfenced
        self.fenced()
        argv = fence.unfenced(["/bin/true"], config=True)                         # … but never one that loads config
        self.assertEqual((argv[0], argv[-1]), (fence.bwrap_exe(), "/bin/true"))
        self.assertIn(fence.FENCED_ENV, argv)
        opencode_free._cache.clear()
        self.addCleanup(opencode_free._cache.clear)
        with mock.patch.object(fence, "unfenced_ok", return_value=True):          # as if root owned this opencode
            self.assertEqual(opencode_free.listed(str(exe)), ["opencode/demo-free"])
        self.assertEqual(self.out.read_text(), "fenced=1\n")
        for f, n in (("opencode_free.py", 2), ("fallback.py", 1), ("channel_free.py", 1)):   # every run that loads config
            src = (HOST / "agentj" / f).read_text()
            self.assertEqual(len(re.findall(r"fence\.unfenced\([^\n]*config=True\)", src)), n, f)
            self.assertEqual(len(re.findall(r"fence\.unfenced\(\[exe,\s*['\"](?:models|serve)[^\n]*", src)),
                             len(re.findall(r"fence\.unfenced\(\[exe,\s*['\"](?:models|serve)[^\n]*config=True", src)), f)
        # review r2-3: `opencode run --pure` starts the local MCP commands of ~/.config/opencode/opencode.json (fence-writable)
        from types import SimpleNamespace
        from agentj.bots import native
        seen = []

        def gate(argv, workdir=None, slot=None, config=False):
            seen.append((argv[1], config))
            raise FileNotFoundError(argv[0])
        with mock.patch.object(fence, "unfenced", gate), tempfile.TemporaryDirectory(dir=self.home) as d:
            (pathlib.Path(d) / "system.md").write_text("x")
            for kind in ("opencode", "codex", "claude"):
                env = dict(os.environ)
                cmd = native.command(SimpleNamespace(name=kind, model=None, api="native", provider=None), pathlib.Path(d), env, selected="/x/" + kind)
                with self.assertRaises(native.NativeNotStarted):
                    native.run(cmd, "hi", env, d)
        self.assertEqual([c for _, c in seen], [True, False, False], seen)
        self.assertRegex((HOST / "agentj" / "auth_rescue.py").read_text(),
                         r'fence\.unfenced\(cmd, d, \(env_extra or \{\}\)\.get\("CODEX_HOME"\), kind == "opencode"\)')
        st = State()                                                              # the owner switched isolation off: as before
        st.config_path.write_text('{"agent": {"kind": "opencode", "dir": "%s", "fence": false}}' % self.home)
        self.addCleanup(st.config_path.unlink, missing_ok=True)
        from _isolation_fixture import isolation_on
        from agentj import isolation
        isolation_on(st, False)        # 0311-isolation-default-off: the committed choice record such a host carries
        self.addCleanup(isolation.choice_path(st).unlink, missing_ok=True)
        self.assertEqual(fence.unfenced(["/bin/true"], config=True), [true])


if __name__ == "__main__":
    unittest.main()
