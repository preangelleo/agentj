"""0311 isolation default off (chairman 11-30, 0.31.1): review corrections.

A. A new install is off; an upgraded host keeps what it had (no key and the old default on → on, written as an explicit
   true; explicit true; explicit false; the old `--unfenced` flag). A re-run changes nothing; a failed run leaves no half.
B. The audit 1205 B1 gate (fence.unfenced, harness._one) follows the isolation setting itself, not whether an Agent is
   configured: off → programs run as given, as in 0.31.0; on → owner-owned files and scripts are fenced, root's own
   binaries are not.
C. `agentj config set agent.isolation …` from an owner's terminal over the real control.sock: one receipt, one of the
   four states, the same as the process that is running; never the 11-30 M1 pair (`run agentj reload` next to a reload
   that had no new changes).

Fake HOME / state / XDG dirs; the user manager is a stub; no harness is started (the "Agent" is a sleeping python).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from _testtmp import TEST_TMP  # noqa: E402
from agentj import agent as agent_mod  # noqa: E402
from agentj import config_migrations, ctl_auth, fence, harness, isolation, peer_origin, preferences, serve  # noqa: E402
from agentj.state import State, _write_private  # noqa: E402

KEY = "agent.isolation"
AGENTJ = str(HERE.parent / "bin" / "agentj")
RECEIPTS = {isolation.receipt({"status": s}, lang) for s in ("applied", "next_message", "shared", "paused") for lang in ("zh", "en")}
# an owner's terminal: re-parented away from this (= serve's) process, no harness marker — as test_0372.OUTSIDE
OUTSIDE = r"""
import json, os, subprocess, sys
if os.fork():
    os._exit(0)
os.setsid()
if os.fork():
    os._exit(0)
r = subprocess.run(json.loads(sys.argv[1]), capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=90)
tmp = sys.argv[2] + ".tmp"
open(tmp, "w").write(json.dumps({"rc": r.returncode, "out": r.stdout, "err": r.stderr}))
os.replace(tmp, sys.argv[2])
"""


def _literal(path, name):
    import ast
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    return None


def _migrate(st):
    with mock.patch("agentj.names.ctl_call", return_value=None):      # serve is stopped
        return config_migrations.run(st)


class _Home(unittest.TestCase):
    def setUp(self):
        self.fresh_home()

    def fresh_home(self):
        tmp = tempfile.TemporaryDirectory(prefix="i0311-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.base = pathlib.Path(tmp.name)
        self.work = self.base / "home" / "work"
        self.work.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.base / "home"), "XDG_CONFIG_HOME": str(self.base / "home/.config"),
                                          "AGENTJ_STATE_DIR": str(self.base / "s")})
        env.start()
        self.addCleanup(env.stop)
        self.st = State()

    def old_host(self, *, fence_flag=None, raw=None, agent=True):
        """A host from before this version: no `isolation_default` mark, maybe the old `--unfenced` flag / an explicit value."""
        self.st.init(relay="ws://127.0.0.1:1")
        if agent:
            self.st.set_agent_config("codex", str(self.work), record_root=False)
        cfg = self.st.config()
        cfg.pop("isolation_default", None)
        if fence_flag is not None:
            cfg["agent"]["fence"] = fence_flag
        _write_private(self.st.config_path, json.dumps(cfg).encode())
        preferences.ensure()
        if raw is not None:
            _write_private(preferences.path(), preferences.edit(preferences.read()[0], KEY, raw).encode())

    def files(self):
        return (preferences.path().read_bytes(), isolation.choice_path(self.st).read_bytes(),
                preferences.runtime(self.st).read_bytes())


class Defaults(_Home):
    def test_new_install_is_off_without_any_agent(self):
        """Nothing on disk at all → off; after `init` + the migration still off, nothing written into the owner's file."""
        self.assertIs(preferences.get(preferences.effective(self.st), KEY), False)
        self.st.init(relay="ws://127.0.0.1:1")
        preferences.ensure()
        before = preferences.path().read_bytes()
        _migrate(self.st)
        self.assertEqual(preferences.path().read_bytes(), before)          # the default is not pinned for a new host
        self.assertIsNone(preferences.get(preferences.read()[1], KEY))
        choice = isolation.choice(self.st)
        self.assertEqual((choice["value"], choice["fresh"]), (False, True))
        self.assertIsNone(self.st.agent_config())                            # no Agent chosen yet
        host = serve.Host(self.st, read_stdin=False)
        self.assertIs(host.host_info()["isolation"]["target"], False)
        self.st.set_agent_config("codex", str(self.work), record_root=False)
        self.assertIs(self.st.agent_config()["fence"], False)

    def test_a_state_object_without_a_usable_folder_reads_as_on(self):
        """Callers of preferences.effective() pass state stand-ins (host diagnostics, tests): no folder to read → on."""
        import types
        self.st.init(relay="ws://127.0.0.1:1")
        preferences.ensure()
        _migrate(self.st)
        self.assertIs(isolation.selected(self.st), False)                 # the real state: a new install, off
        name = lambda: None  # noqa: E731
        for label, st in (("no root", types.SimpleNamespace(agent_name=name)),
                          ("root is None", types.SimpleNamespace(root=None, agent_name=name)),
                          ("root is text", types.SimpleNamespace(root=str(self.st.root), agent_name=name)),
                          ("a mock", mock.MagicMock())):
            with self.subTest(label):
                self.assertIsNone(isolation.choice(st))
                self.assertIs(isolation.selected(st), True)
                self.assertIs(isolation.selected(st, preferences.read()[1]), True)
                self.assertIs(preferences.get(isolation.with_choice(st, preferences.defaults()), KEY), True)
                self.assertIs(preferences.get(preferences.effective(st), KEY), True)
        self.assertIs(preferences.get(preferences.effective(self.st), KEY), False)   # … and the real one is unchanged
        self.assertIs(preferences.get(preferences.effective(None), KEY), False)      # None = this process's own state

    def test_s1_only_opposite_owner_choices_are_a_conflict(self):
        """0.31.0 ran fenced when `agent.fence` was not false AND `agent.isolation` was not false, and its
        set_agent_config wrote `fence: true` for every configured Agent: that true is the old default, not a choice.
        Only an explicit on beside the old `--unfenced` flag had the owner saying both things."""
        cases = (("0.31.0 settings page off", False, True, False, False), ("explicit on + --unfenced", True, False, True, True),
                 ("off twice", False, False, False, False), ("explicit on", True, True, True, False),
                 ("no key", None, True, True, False), ("--unfenced, no key", None, False, False, False))
        for name, raw, flag, want, conflict in cases:
            with self.subTest(case=name):
                self.fresh_home()
                self.old_host(fence_flag=flag, raw=raw)
                entry = self.st.config()["agent"]
                self.assertEqual((entry["kind"], entry["fence"]), ("codex", flag))        # the shape 0.31.0 leaves behind
                _migrate(self.st)
                stored = isolation.choice(self.st)
                self.assertEqual((stored["value"], stored["conflict"]), (want, conflict))
                view = serve.Host(self.st, read_stdin=False).host_info()["isolation"]
                self.assertEqual((view["target"], view["conflict"]), (want, conflict))

    def test_upgrade_keeps_the_old_value_and_reruns_change_nothing(self):
        cases = (("no key, old default on", {}, True), ("explicit true", {"raw": True}, True),
                 ("explicit false", {"raw": False}, False), ("old --unfenced flag", {"fence_flag": False}, False))
        for name, kw, want in cases:
            with self.subTest(case=name):
                self.fresh_home()
                self.old_host(**kw)
                self.assertIs(self.st.agent_config()["fence"], want)         # read before the migration: already the old value
                self.assertEqual(_migrate(self.st)["applied"][-1], isolation.MIGRATION)
                self.assertIs(preferences.get(preferences.read()[1], KEY), want)   # now explicit in the owner's file
                self.assertIs(self.st.agent_config()["fence"], want)
                self.assertIs(isolation.choice(self.st)["fresh"], False)
                first = self.files()
                self.assertEqual(_migrate(self.st)["applied"], [])           # the marker: nothing to do
                self.assertEqual(self.files(), first)
                (self.st.root / "config-migrations" / (isolation.MIGRATION + ".json")).unlink()
                _migrate(self.st)                                            # a run that died before its marker, again
                self.assertEqual(self.files(), first)                        # same value, same record (generation kept)
                self.assertIs(serve.Host(self.st, read_stdin=False).agent_cfg["fence"], want)

    def test_failed_marker_write_leaves_no_half_and_stays_on(self):
        self.old_host()
        with mock.patch.object(config_migrations, "MIGRATIONS", config_migrations.MIGRATIONS[:-1]):
            _migrate(self.st)                                                # the earlier steps, as on any installed host
        good = preferences.runtime(self.st)
        before = (preferences.path().read_bytes(), good.read_bytes() if good.exists() else None)
        marker = self.st.root / "config-migrations" / (isolation.MIGRATION + ".json")

        def write(path, data):
            if path == marker:
                raise OSError("test marker storage failure")
            _write_private(path, data)

        with mock.patch.object(config_migrations, "_write_private", side_effect=write), self.assertRaises(OSError):
            _migrate(self.st)
        self.assertEqual((preferences.path().read_bytes(), good.read_bytes() if good.exists() else None), before)
        self.assertFalse(isolation.choice_path(self.st).exists())
        self.assertFalse(marker.exists())
        self.assertIs(self.st.agent_config()["fence"], True)                 # never the new default
        self.assertIs(serve.Host(self.st, read_stdin=False).agent_cfg["fence"], True)
        _migrate(self.st)                                                    # the next start completes it
        self.assertEqual((isolation.choice(self.st)["value"], preferences.get(preferences.read()[1], KEY)), (True, True))

    def test_lost_record_after_the_migration_reads_as_on(self):
        """The committed record gone or unreadable later (not a new install any more) → on, whatever the file says."""
        self.old_host(raw=False)
        _migrate(self.st)
        self.assertIs(isolation.selected(self.st), False)
        isolation.choice_path(self.st).unlink()
        self.assertIs(isolation.selected(self.st, preferences.read()[1]), True)
        self.assertIs(self.st.agent_config()["fence"], True)


def _script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class Gate(_Home):
    """B1 (fence.unfenced / unfenced_ok) on a process that is serve: PATHS set by harden_path, as in test_0311_harness_probe_fence."""

    def setUp(self):
        super().setUp()
        self.home = self.base / "home"
        self.mark = self.home / "ran"
        self.cargo = self.home / ".cargo" / "bin"                           # owner-owned, writable inside the fence
        self.cargo.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"PATH": f"{self.cargo}:/usr/bin:/bin"})
        env.start()
        self.addCleanup(env.stop)
        for k in ("AGENTJ_OWNER_PATH", fence.FENCED_ENV, *harness.BIN_ENV.values()):
            os.environ.pop(k, None)
        for p in (mock.patch.dict(fence.PATHS, clear=True),
                  mock.patch.dict(peer_origin._REG, {"boot": None, "trees": (), "harness": (), "files": {}})):
            p.start()
            self.addCleanup(p.stop)
        self.planted = str(self.cargo / "claude")
        _script(self.cargo / "claude", f'echo "claude fenced=${{AGENTJ_FENCED:-no}} $*" >> "{self.mark}"\necho 9.9.9\n')

    def new_host(self, agent=False):
        self.st.init(relay="ws://127.0.0.1:1")
        preferences.ensure()
        _migrate(self.st)
        self.st.perm_dir.mkdir(parents=True, exist_ok=True)                 # a real fence binds it
        if agent:
            self.st.set_agent_config("claude", str(self.work), record_root=False)

    def choose(self, value):
        raw = preferences.edit(preferences.read()[0], KEY, value)
        preferences.commit_files(self.st, raw, preferences.validate(preferences.parse(raw)),
                                 isolation_record=isolation.record(value))

    def gate(self, argv):
        """→ (argv the gate returned, how often it built a fence)."""
        with mock.patch.object(fence, "wrap", return_value=["<fence>", *argv]) as wrap:
            return fence.unfenced(list(argv)), wrap.call_count

    def test_off_without_an_agent_runs_as_given(self):
        """A new install that has not chosen an Agent yet (agent_config() is None) is off — there may be no bwrap at all."""
        self.new_host()
        fence.harden_path()
        self.assertIsNone(State().agent_config())
        self.assertEqual(self.gate([self.planted, "--version"]), ([os.path.realpath(self.planted), "--version"], 0))
        self.assertEqual(harness.version_of(self.planted), "9.9.9")
        self.assertIn("claude fenced=no --version", self.mark.read_text())

    def test_off_with_an_agent_runs_as_given(self):
        self.new_host(agent=True)
        fence.harden_path()
        self.assertIs(State().agent_config()["fence"], False)
        self.assertEqual(self.gate([self.planted, "x"]), ([os.path.realpath(self.planted), "x"], 0))

    def test_on_fences_owner_files_and_scripts_not_roots_binaries(self):
        self.new_host()
        self.choose(True)
        fence.harden_path()
        script = self.home / "lib" / "cli.js"
        _script(script, "")
        for agent in (False, True):
            with self.subTest(agent=agent):
                if agent:
                    self.st.set_agent_config("claude", str(self.work), record_root=False)
                self.assertEqual(State().agent_config() is not None, agent)
                self.assertEqual(self.gate([self.planted, "x"]), (["<fence>", self.planted, "x"], 1))
                sh = os.path.realpath("/bin/sh")
                self.assertEqual(self.gate(["/bin/sh", "-c", ":"]), ([sh, "-c", ":"], 0))      # root's own binary
                with mock.patch.object(fence, "trusted", lambda p: True):                      # as if root owned it
                    self.assertEqual(self.gate([str(script)]), (["<fence>", str(script)], 1))  # a script takes PATH's interpreter

    def test_upgraded_host_without_an_agent_stays_fenced(self):
        self.old_host(agent=False)
        _migrate(self.st)
        fence.harden_path()
        self.assertIsNone(State().agent_config())
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)

    def test_a_change_is_read_at_the_next_probe(self):
        self.new_host(agent=True)
        fence.harden_path()
        self.assertEqual(self.gate([self.planted, "x"])[1], 0)
        self.choose(True)
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)
        self.choose(False)
        self.assertEqual(self.gate([self.planted, "x"])[1], 0)

    def test_no_host_identity_is_not_an_exemption(self):
        """A process that looks like serve over a state folder without a host in it (nothing to read the choice from)."""
        self.st.perm_dir.mkdir(parents=True, exist_ok=True)
        fence.harden_path()
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)

    def test_other_installs_are_asked_only_when_off(self):
        """harness._one: off → every install on PATH answers `--version` as in 0.31.0; on → only what passes the gate."""
        other = self.home / "other" / "bin"
        _script(self.cargo / "codex", f'echo "codex fenced=${{AGENTJ_FENCED:-no}}" >> "{self.mark}"\necho 2.0\n')
        _script(other / "codex", f'echo "other fenced=${{AGENTJ_FENCED:-no}}" >> "{self.mark}"\necho 1.0\n')
        os.environ["PATH"] = f"{self.cargo}:{other}:/usr/bin:/bin"
        self.new_host()
        fence.harden_path()
        rec = harness._one("codex")
        self.assertEqual((rec["version"], [i["version"] for i in rec["installations"] if not i["selected"]]), ("2.0", ["1.0"]))
        self.choose(True)
        self.mark.unlink()
        rec = harness._one("codex")
        self.assertEqual([i["version"] for i in rec["installations"] if not i["selected"]], [None])
        self.assertEqual([x for x in (self.mark.read_text().splitlines() if self.mark.exists() else []) if "fenced=no" in x], [])

    # ---- security review r1 (2026-12-05)
    def restart(self):
        """serve starts again: the migration step (cli.cmd_serve), then the Host."""
        _migrate(self.st)
        return serve.Host(self.st, read_stdin=False)

    def older_version_writes(self, value):
        """0.31.0 after a rollback: its settings write knows the owner's file only, not the choice record."""
        _write_private(preferences.path(), preferences.edit(preferences.read()[0], KEY, value).encode())

    def test_f1_on_written_by_an_older_version_survives_the_next_upgrade(self):
        for name, before in (("new install, record off", lambda: self.new_host()),
                             ("upgraded on, then the owner's signed off", lambda: (self.old_host(), _migrate(self.st), self.choose(False)))):
            with self.subTest(name):
                self.fresh_home()
                before()
                self.assertIs(isolation.choice(self.st)["value"], False)
                self.older_version_writes(True)
                view = self.restart().host_info()["isolation"]
                self.assertEqual((view["target"], view["conflict"]), (True, True))       # on, and the settings row says why
                stored = isolation.choice(self.st)
                self.assertEqual((stored["value"], stored["conflict"]), (True, True))
                self.st.set_agent_config("codex", str(self.work), record_root=False)
                self.assertIs(self.st.agent_config()["fence"], True)
                self.assertEqual(preferences.get(preferences.read()[1], KEY), True)

    def test_f1_only_ever_tightens(self):
        self.new_host()
        self.choose(True)
        kept = isolation.choice_path(self.st).read_bytes()
        self.older_version_writes(False)                         # a file that says off never switches a recorded on
        self.assertIs(self.restart().host_info()["isolation"]["target"], True)
        self.assertEqual(isolation.choice_path(self.st).read_bytes(), kept)
        self.choose(False)
        kept = isolation.choice_path(self.st).read_bytes()
        self.assertIs(self.restart().host_info()["isolation"]["target"], False)     # off and off: nothing to reconcile
        self.assertEqual(isolation.choice_path(self.st).read_bytes(), kept)

    def test_n2_an_invalid_value_elsewhere_in_the_file_still_reconciles(self):
        self.new_host()
        self.assertIs(isolation.choice(self.st)["value"], False)
        self.older_version_writes(True)
        raw = preferences.edit(preferences.read()[0], "approval.timeout", 30).replace("30", '"soon"')
        _write_private(preferences.path(), raw.encode())
        with self.assertRaises(preferences.ConfigError):
            preferences.parse(raw)                                # the owner's file no longer validates
        host = self.restart()
        self.assertIsNotNone(host.config_problem)
        self.assertIs(host.host_info()["isolation"]["target"], True)
        self.assertEqual((isolation.choice(self.st)["value"], isolation.choice(self.st)["conflict"]), (True, True))
        self.assertIs(fence.isolation_off(), False)

    def test_n2_a_record_that_cannot_be_rewritten_still_starts_isolated(self):
        self.new_host()
        self.older_version_writes(True)
        kept = isolation.choice_path(self.st).read_bytes()
        real = isolation.choice_path

        def refuse(path, data, *a, **k):
            if pathlib.Path(path) == real(self.st):
                raise PermissionError(13, "read-only", str(path))
            return _write_private(path, data, *a, **k)
        with mock.patch("agentj.state._write_private", refuse):
            host = self.restart()
        self.assertEqual(isolation.choice_path(self.st).read_bytes(), kept)      # the record still says off
        self.assertIs(host.host_info()["isolation"]["target"], True)             # this start is isolated all the same
        self.assertIs(fence.isolation_off(), False)
        self.st.perm_dir.mkdir(parents=True, exist_ok=True)
        fence.harden_path()
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)

    def test_f2_without_a_committed_record_the_gate_is_closed(self):
        self.old_host(fence_flag=False, raw=True)                 # old `--unfenced` flag beside an explicit on, not migrated yet
        self.st.perm_dir.mkdir(parents=True, exist_ok=True)
        fence.harden_path()
        self.assertIs(serve.Host(self.st, read_stdin=False).host_info()["isolation"]["target"], True)
        self.assertIs(fence.isolation_off(), False)
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)
        self.fresh_home()                                         # a new identity whose migration has not run (init failed half-way)
        self.st.init(relay="ws://127.0.0.1:1")
        self.st.perm_dir.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(isolation.choice(self.st))
        self.assertIs(fence.isolation_off(), False)
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)

    def test_f4_a_new_olares_install_stays_on(self):
        from agentj import olares_supervisor
        with mock.patch.object(olares_supervisor, "enabled", return_value=True):
            self.new_host()
        self.assertFalse(getattr(self.st, "_initial_isolation_default", False))      # init does not announce the off default there
        stored = isolation.choice(self.st)
        self.assertEqual((stored["value"], stored["fresh"]), (True, False))
        self.st.set_agent_config("opencode", str(self.work), record_root=False)
        self.assertIs(self.st.agent_config()["fence"], True)
        fence.harden_path()
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)

    def test_f7_a_serving_host_does_not_take_a_record_written_behind_it(self):
        self.new_host()
        self.choose(True)
        fence.harden_path()
        host = serve.Host(self.st, read_stdin=False)
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)
        _write_private(isolation.choice_path(self.st), json.dumps(isolation.record(False)).encode())   # same user, outside the fence
        self.assertIs(host.host_info()["isolation"]["target"], True)
        self.assertIs(fence.isolation_off(), False)
        self.assertEqual(self.gate([self.planted, "x"])[1], 1)
        preferences.put(host.preferences, KEY, False)             # what a committed change leaves in the Host
        self.assertEqual(self.gate([self.planted, "x"])[1], 0)

    def test_f5_applied_names_the_main_agent(self):
        zh, en = (isolation.receipt({"status": "applied"}, lang) for lang in ("zh", "en"))
        self.assertIn("主 Agent", zh)
        self.assertIn("后台任务", zh)
        self.assertIn("main Agent", en)
        self.assertIn("ackground tasks", en)


# acceptance round 1, B-1: the Olares image's own check, answered yes, in front of the real CLI entry
OLARES = "import sys\nfrom agentj import olares_supervisor\nolares_supervisor.enabled = lambda: True\n" \
         "sys.argv = ['agentj', *sys.argv[1:]]\nfrom agentj.cli import main\nmain()\n"


class RealInit(unittest.TestCase):
    """The real `agentj init --working-root` the product itself runs for a first install, a new seat
    (instance.create → `agentj --instance N init --working-root <seat>`) and the Olares image (entry.sh)."""

    def run_init(self, name, argv):
        t = tempfile.TemporaryDirectory(prefix="i0311-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        d = pathlib.Path(t.name)
        home = d / "home"
        (d / "run").mkdir(mode=0o700)
        (d / "bin").mkdir()
        stub = d / "bin/systemctl"                          # the user manager is not isolated by a fake HOME
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in ctl_auth.AGENT_ENV
               and k not in ("AGENTJ_STATE_DIR", "AGENTJARVIS_STATE_DIR", "AGENTJ_INSTANCE", "AGENTJ_SERVICE_NAME", "AGENTJ_SEATS_ROOT")}
        env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_STATE_HOME=str(home / ".local/state"),
                   XDG_DATA_HOME=str(home / ".local/share"), XDG_CACHE_HOME=str(home / ".cache"), XDG_RUNTIME_DIR=str(d / "run"),
                   PATH=str(d / "bin") + os.pathsep + os.environ.get("PATH", ""), PYTHONPATH=str(HERE.parent))
        work = home / ("agentj-seats/2" if name == "seat 2" else "coding")
        cmd = [sys.executable, "-c", OLARES] if name == "olares" else [AGENTJ]
        r = subprocess.run([*cmd, *argv, "init", "--working-root", str(work)], env=env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
        suffix = "-2" if name == "seat 2" else ""
        return r, State(home / (".local/state/agentj" + suffix)), home / (".config/agentj" + suffix) / "config.json5", work

    def test_first_install_new_seat_and_olares_all_finish_init(self):
        for name, argv, want, hint in (("first install", [], False, 1), ("seat 2", ["--instance", "2"], True, 0),
                                       ("olares", [], True, 0)):
            with self.subTest(name):
                r, st, prefs, work = self.run_init(name, argv)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                doc = preferences.decode(prefs.read_text())
                self.assertEqual(preferences.get(doc, "agent.working_root"), str(work))        # the root is recorded
                self.assertTrue((st.root / "config-migrations" / (isolation.MIGRATION + ".json")).exists())   # the migration ran
                stored = isolation.choice(st)
                self.assertEqual((stored["value"], stored["fresh"], stored["conflict"]), (want, not want, False))
                self.assertEqual(preferences.get(doc, KEY), True if want else None)            # off is the unpinned default
                self.assertEqual(r.stdout.count(isolation.INIT_HINT), hint)
                self.assertEqual(st.config().get("isolation_default"), None if want else False)

    def test_the_first_root_receipt_does_not_cover_an_isolation_change(self):
        """The same offline write with the other isolation value in it is still a security change without a host."""
        from agentj import olares_supervisor
        for name, olares, other in (("first install: off, asks on", False, True), ("olares: on, asks off", True, False)):
            with self.subTest(name):
                t = tempfile.TemporaryDirectory(prefix="i0311-", dir=TEST_TMP)
                self.addCleanup(t.cleanup)
                d = pathlib.Path(t.name)
                with mock.patch.dict(os.environ, {"HOME": str(d / "home"), "XDG_CONFIG_HOME": str(d / "home/.config"),
                                                  "AGENTJ_STATE_DIR": str(d / "s")}), \
                        mock.patch("agentj.names.ctl_call", return_value=None):
                    work = d / "home/work"
                    work.mkdir(parents=True)
                    st = State()
                    with mock.patch.object(olares_supervisor, "enabled", return_value=olares):
                        st.init(relay="ws://127.0.0.1:1", _setup_root=work)
                    preferences.ensure()
                    self.assertIs(isolation.selected(st, preferences.read()[1]), not other)
                    raw = preferences.edit(preferences.edit(preferences.read()[0], "agent.working_root", str(work)), KEY, other)
                    with self.assertRaises(preferences.ConfigError) as e:
                        preferences.transact(st, raw, _working_root_record=True)
                    self.assertIn("security settings require a running host", str(e.exception))
                    doc = preferences.read()[1]
                    self.assertEqual((preferences.get(doc, "agent.working_root", ""), preferences.get(doc, KEY)), ("", None))


class _Proc(agent_mod.Agent):
    """An owned harness stand-in: the real launch policy (Agent.launch_argv) in front of a sleeping process."""
    kind = "claude"
    proc = None

    async def spawn(self):
        argv = self.launch_argv([sys.executable, "-c", "import time; time.sleep(600)"])
        self.proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL)
        return self.proc


class Receipts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t = tempfile.TemporaryDirectory(prefix="i0311-", dir=TEST_TMP)
        self.addCleanup(t.cleanup)
        d = self.d = pathlib.Path(t.name)
        self.work = d / "work"
        self.work.mkdir()
        fake = {"HOME": str(d / "home"), "XDG_CONFIG_HOME": str(d / "home/.config"),
                "XDG_STATE_HOME": str(d / "home/.local/state"), "XDG_DATA_HOME": str(d / "home/.local/share"),
                "XDG_CACHE_HOME": str(d / "home/.cache"), "XDG_RUNTIME_DIR": str(d / "run"), "AGENTJ_STATE_DIR": str(d / "s")}
        (d / "run").mkdir(mode=0o700)
        (d / "bin").mkdir()
        stub = d / "bin/systemctl"                          # the user manager is not isolated by a fake HOME
        stub.write_text("#!/bin/sh\nexit 1\n")
        stub.chmod(0o755)
        fake["PATH"] = str(d / "bin") + os.pathsep + os.environ.get("PATH", "")
        env = mock.patch.dict(os.environ, fake)
        env.start()
        self.addCleanup(env.stop)
        for k in ctl_auth.AGENT_ENV:                        # this test may itself run below an Agent harness
            os.environ.pop(k, None)
        self.env = dict(os.environ)
        r = subprocess.run([AGENTJ, "init", "--relay", "ws://127.0.0.1:1", "--working-root", str(self.work)],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.init_out = r.stdout
        self.st = State(d / "s")
        self.host = serve.Host(self.st, read_stdin=False)
        self.host.configure_claude_inbound = mock.MagicMock()
        self.server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))
        self.procs = []
        for p in (mock.patch.object(fence, "problem", return_value=None),             # the fence "starts" here …
                  mock.patch.object(fence, "wrap", side_effect=lambda st, argv, *a, **k: list(argv))):   # … as a no-op prefix
            p.start()
            self.addCleanup(p.stop)

    async def asyncTearDown(self):
        for p in self.procs:
            if p.returncode is None:
                p.kill()
                await p.wait()
        self.server.close()
        await self.server.wait_closed()
        for t in list(getattr(self.host, "_ctl_bg", ())):
            t.cancel()

    async def config(self, *args):
        """`agentj config …` typed at an owner's terminal → (rc, the JSON receipt)."""
        res = self.d / f"owner-{len(list(self.d.glob('owner-*')))}.json"
        p = await asyncio.create_subprocess_exec(sys.executable, "-c", OUTSIDE, json.dumps([AGENTJ, "config", *args]), str(res),
                                                 env=self.env)
        await p.wait()
        for _ in range(1800):
            if res.exists():
                break
            await asyncio.sleep(.05)
        got = json.loads(res.read_text())
        return got["rc"], json.loads(got["out"].strip().splitlines()[-1])

    async def attach(self, **cfg):
        self.st.set_agent_config("claude", str(self.work), record_root=False)
        self.host.agent_cfg = {**self.st.agent_config(prefs=self.host.preferences), **cfg}
        a = self.host.agent = _Proc(self.host, self.host.agent_cfg)
        self.procs.append(await a.spawn())
        return a

    async def next_message(self, a):
        """What Agent.run does before the next turn: the pending restart ends the old process, the turn starts the new one."""
        old = a.proc
        await a._identity_refresh()
        self.assertIsNotNone(old.returncode)
        self.procs.append(await a.spawn())

    def check(self, got, *, old, new, status, effective):
        rc, r = got
        self.assertEqual((rc, r.get("ok"), r.get("key"), r.get("old"), r.get("new")), (0, True, KEY, old, new), r)
        self.assertEqual(r["needs"], [], r)
        self.assertNotIn("reload", r)
        self.assertNotIn("reloaded", r)
        text = json.dumps(r, ensure_ascii=False)
        for stale in ("run agentj reload", "没有新的改动", "no new changes"):
            self.assertNotIn(stale, text)
        view = r["isolation"]
        self.assertEqual((view["target"], view["status"], view["effective"]), (new, status, effective), r)
        self.assertIs(r["applied"], status == "applied")
        self.assertEqual(r["verify"]["detail"], isolation.receipt(view, self.host.lang))
        self.assertIn(r["verify"]["detail"], RECEIPTS)
        self.assertEqual(self.host.host_info()["isolation"]["status"], status)       # the phone's row reads the same

    async def test_s2_the_same_value_again_reports_the_running_state(self):
        """Setting the value it already has changes nothing — the receipt is still the state of the running process,
        never "activated" while the switch waits; and the owner's own `agentj reload` says that it still waits."""
        a = await self.attach()                                       # a new install: off, the process runs unfenced
        self.check(await self.config("set", KEY, "true"), old=False, new=True, status="next_message", effective=False)
        self.check(await self.config("set", KEY, "true"), old=True, new=True, status="next_message", effective=False)
        self.assertIsNone(a.proc.returncode)
        waits = isolation.receipt({"status": "next_message"}, self.host.lang)
        text = (await self.host.reload_config(trusted=True, by="terminal"))["text"]
        self.assertIn("没有新的改动" if self.host.lang != "en" else "no new changes", text)
        self.assertIn(waits, text)                                    # one line after the other, not instead of it
        await self.next_message(a)
        self.check(await self.config("set", KEY, "true"), old=True, new=True, status="applied", effective=True)
        self.assertNotIn(waits, (await self.host.reload_config(trusted=True, by="terminal"))["text"])
        self.check(await self.config("set", KEY, "false"), old=True, new=False, status="next_message", effective=True)
        self.check(await self.config("set", KEY, "false"), old=False, new=False, status="next_message", effective=True)

    async def test_new_install_says_the_default_once(self):
        self.assertEqual(self.init_out.count(isolation.INIT_HINT), 1)
        self.assertEqual((await self.config("get", KEY))[1]["value"], False)
        installer = HERE.parents[1] / "support/installation/installer.py"      # repeats this line after its own summary
        if installer.is_file():                                                # (absent from the public host export)
            self.assertEqual(_literal(installer, "INSTALL_ISOLATION_GUIDANCE"), isolation.INIT_HINT)

    async def test_owned_process_reports_next_message_then_applied(self):
        a = await self.attach()
        self.assertEqual((a.isolation_effective, self.host.host_info()["isolation"]["status"]), (False, "applied"))
        self.check(await self.config("set", KEY, "true"), old=False, new=True, status="next_message", effective=False)
        self.assertIs(a.isolation_effective, False)          # the running process is still the unfenced one
        await self.next_message(a)
        view = self.host.host_info()["isolation"]
        self.assertEqual((view["status"], view["effective"], a.isolation_effective), ("applied", True, True))
        self.check(await self.config("set", KEY, "false"), old=True, new=False, status="next_message", effective=True)
        await self.next_message(a)
        view = self.host.host_info()["isolation"]
        self.assertEqual((view["status"], view["effective"], a.isolation_effective), ("applied", False, False))
        rc, r = await self.config("set", KEY, "false")       # no change: no reload; the receipt is the running state (S-2)
        self.assertEqual((rc, r["ok"], r["old"], r["new"], r["needs"]), (0, True, False, False, []), r)
        self.assertNotIn("reloaded", r)

    async def test_no_process_reports_next_message(self):
        self.check(await self.config("set", KEY, "true"), old=False, new=True, status="next_message", effective=None)
        self.check(await self.config("set", KEY, "false"), old=True, new=False, status="next_message", effective=None)

    async def test_external_session_reports_its_scope(self):
        a = await self.attach(session_mode="shared")
        self.assertFalse(a.owns_harness())
        self.check(await self.config("set", KEY, "true"), old=False, new=True, status="shared", effective=None)
        self.assertFalse(a.restart_pending)                  # the owner's own program is not restarted from here

    async def test_fence_that_cannot_start_is_refused_or_paused(self):
        a = await self.attach()
        before = preferences.path().read_bytes()
        with mock.patch.object(fence, "problem", return_value="no_bwrap"):
            rc, r = await self.config("set", KEY, "true")
        self.assertEqual((rc, r["ok"], r["key"]), (3, False, KEY), r)                 # nothing written, the old process goes on
        self.assertEqual(preferences.path().read_bytes(), before)
        self.assertEqual(self.host.host_info()["isolation"]["status"], "applied")
        self.check(await self.config("set", KEY, "true"), old=False, new=True, status="next_message", effective=False)
        await a._identity_refresh()
        a.fail_notice = mock.MagicMock()
        with mock.patch.object(fence, "problem", return_value="bwrap_failed"):        # the fence broke after the owner chose it
            self.assertIsNone(await a.authorized_launch_argv(["true"]))
        view = self.host.host_info()["isolation"]
        self.assertEqual((view["status"], view["effective"]), ("paused", None))
        self.assertIn("已暂停", isolation.receipt(view, "zh"))
        self.check(await self.config("set", KEY, "false"), old=True, new=False, status="next_message", effective=None)

    async def test_pending_restart_waits_for_a_native_turn_and_says_next_message_meanwhile(self):
        """Claude background children: the turn they opened themselves ends before the old process does."""
        import types
        a = await self.attach()
        self.check(await self.config("set", KEY, "true"), old=False, new=True, status="next_message", effective=False)
        old, done = a.proc, asyncio.Event()

        async def settled():                              # claude_children.Roster.settled: a native turn is still open
            await done.wait()
            return False
        a.claude_children = types.SimpleNamespace(process=old, settled=settled)
        a.native_hold = types.MethodType(agent_mod.ClaudeAgent.native_hold, a)     # the real hold, as ClaudeAgent has it
        refresh = asyncio.create_task(a._identity_refresh())                       # what every queue path runs before its work
        await asyncio.sleep(.5)
        self.assertIsNone(old.returncode, "the old process was ended under a running native turn")
        view = self.host.host_info()["isolation"]
        self.assertEqual((view["status"], view["effective"]), ("next_message", False))    # waiting is not "applied"
        self.assertIn("下一条消息", isolation.receipt(view, "zh"))
        done.set()
        await asyncio.wait_for(refresh, 20)
        self.assertIsNotNone(old.returncode)
        self.procs.append(await a.spawn())
        self.assertEqual(self.host.host_info()["isolation"]["status"], "applied")

    async def test_f6_one_launch_without_the_fence_is_its_own_state(self):
        """An upgraded host kept isolation on (not strict); the fence cannot start and the owner confirms this one launch."""
        from _isolation_fixture import isolation_on
        isolation_on(self.st)
        self.host.preferences = isolation.with_choice(self.st, self.host.preferences)
        self.st.set_agent_config("claude", str(self.work), record_root=False)
        self.host.agent_cfg = self.st.agent_config(prefs=self.host.preferences)
        a = self.host.agent = _Proc(self.host, self.host.agent_cfg)
        self.host.ask = mock.AsyncMock(return_value={"behavior": "allow"})
        with mock.patch.object(fence, "problem", return_value="no_bwrap"):
            argv = await a.authorized_launch_argv([sys.executable, "-c", "import time; time.sleep(600)"])
        self.assertEqual(argv[0], sys.executable)                                    # as given: no fence
        a.proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL)
        self.procs.append(a.proc)
        view = self.host.host_info()["isolation"]
        self.assertEqual((view["target"], view["status"], view["effective"]), (True, "override", False))
        for lang, words in (("zh", ("隔离未生效", "本次", "不隔离运行")), ("en", ("not in effect", "not isolated"))):
            for word in words:
                self.assertIn(word, isolation.receipt(view, lang))
        self.assertNotEqual(isolation.receipt(view, "zh"), isolation.receipt({"status": "next_message"}, "zh"))
        self.assertEqual(a.launch_argv(["true"]), ["true"])                           # the fence works again (fixture: a no-op prefix)
        self.assertNotEqual(self.host.host_info()["isolation"]["status"], "override")

    async def test_an_agent_object_without_an_ownership_answer_reads_the_configuration(self):
        """host_info() and agent_turn_end() build this view for whatever Agent object the host holds."""
        import types
        self.st.set_agent_config("claude", str(self.work), record_root=False)
        self.host.agent_cfg = {**self.st.agent_config(prefs=self.host.preferences), "session_mode": "independent"}
        self.host.agent = types.SimpleNamespace(cfg=self.host.agent_cfg)
        self.assertEqual(isolation.state(self.host)["status"], "next_message")       # ours by configuration, no process yet
        self.host.agent_cfg["session_mode"] = "shared"
        self.assertEqual(isolation.state(self.host)["status"], "shared")


if __name__ == "__main__":
    unittest.main()
