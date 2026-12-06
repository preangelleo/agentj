"""0311 (st_Rg9r follow-up, chairman 12-05): 「把工作文件夹改成默认并重启」 — the work-folder refusal fixed from the phone.

Customer case (洪碧聪, 0.31.0): the independent session refused to start the AI because its work folder was unusable; the
only fix was a terminal command at the Mac. Now:

- the refusal (main_identity.launch_block → root_home / root_system / root_missing / root_unreadable / root_protected /
  root_path) carries a typed card.fix on a LOCAL system page, rate-limited; Settings lists the row only while it applies;
- the tap is the signed `cmd_run` {"cmd": "work_root_default"} from a paired device + a real passkey assertion, always;
- in process: approvals.log first, the default folder created if missing (nothing in it touched), the new value checked with
  the same launch_block, ONLY agent.working_root written, the installed service restarted (a stand-in systemctl first on
  PATH — never the real user manager), the receipt delivered after the restart and re-checked;
- unsigned / forged / replayed / unpaired / no passkey / not offered → nothing changes, nothing restarts, logged;
- the start itself, every harness: refused before argv (QA r3); one-tap repair says it at once (no ladder); switching to the
  independent session is refused with the same words; doctor FAILs home / the whole disk.
Every test runs under a fake HOME and XDG_CONFIG_HOME (memory: subagent tests must fake HOME).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import cmdrun, controls, main_identity, passkey, preferences, service, wire  # noqa: E402
from agentj import work_root_fix as wrf  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from test_l1 import Phone, _host, _paired_app, _ready, _state  # noqa: E402

NAME = wrf.NAME
UNIT = "agentj-t0311wrf"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.home = root / "home"
        self.home.mkdir()
        bindir = root / "bin"
        bindir.mkdir()
        self.calls = root / "systemctl.calls"
        stub = bindir / "systemctl"           # never the real user manager (memory: systemd user manager not isolated)
        stub.write_text("#!/bin/sh\n"
                        f"echo \"$*\" >> '{self.calls}'\n"
                        "case \"$*\" in *is-active*) echo active;; *is-enabled*) echo enabled;; esac\nexit 0\n")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        env = {"HOME": str(self.home), "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
               "AGENTJ_SERVICE_NAME": UNIT, "XDG_CONFIG_HOME": str(root / "xdg")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        unit = pathlib.Path(service.unit_dir()) / f"{UNIT}.service"
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text("[Service]\nExecStart=/bin/true\n")
        g = mock.patch.object(cmdrun, "RESTART_GRACE", 0)
        g.start()
        self.addCleanup(g.stop)
        self.st = _state(str(root / "state"))
        self.default = self.home / "coding"
        self.assertTrue(str(wrf.target()).startswith(str(self.home)), "the fake HOME, never the developer's")
        self.sent = []

    # the refused states ------------------------------------------------------------------------------------------
    def agent_at(self, folder):
        """The Agent entry points at `folder` (agent.dir, no stored agent.working_root) — how 0.31.0 customers got there."""
        ok = pathlib.Path(tempfile.mkdtemp(dir=self.tmp.name))
        self.st.set_agent_config("claude", str(ok), record_root=False)
        cfg = self.st.config()
        cfg["agent"]["dir"] = str(folder)
        self.st.write_private(self.st.config_path, json.dumps(cfg, indent=1).encode())
        self.assertEqual(self.st.agent_config()["dir"], str(folder))

    def make_state(self, why):
        root = pathlib.Path(self.tmp.name)
        if why == "root_home":
            self.agent_at(self.home)
        elif why == "root_system":
            self.agent_at(pathlib.Path("/"))
        elif why == "root_missing":
            self.agent_at(root / "moved-away")
        elif why == "root_unreadable":
            locked = root / "locked"
            (locked / "work").mkdir(parents=True)
            locked.chmod(0)
            self.addCleanup(locked.chmod, 0o755)
            self.agent_at(locked / "work")
        elif why == "root_protected":
            self.agent_at(self.st.root)
        self.assertEqual(wrf.block(self.st), why)

    def host(self):
        self.h = _host(self.st, self.sent)
        self.h.agent_cfg = self.st.agent_config()
        self.notices = []
        self.h.agent_notice = lambda t, **k: self.notices.append((t, k.get("card")))
        return self.h

    # helpers (as test_0307_codex_full_access) ---------------------------------------------------------------------
    def restarts(self):
        return [x for x in (self.calls.read_text().splitlines() if self.calls.exists() else []) if x.startswith("--user restart")]

    def clog(self):
        p = self.st.controls_path
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def mine(self):
        d = controls.object_digest("cmd_run", {"cmd": NAME})
        p = self.st.approvals_path
        rows = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
        return [x for x in rows if x.get("tool") == "cmd_run" and x.get("object_sha256") == d]

    def pref_root(self):
        return preferences.get(preferences.effective(self.st), "agent.working_root", "")

    def signed(self, ph, *, n=None, key=None, cmd=NAME):
        n = n or os.urandom(16).hex()
        ts = int(time.time() * 1000)
        msg = controls.signed_message(ph.channel, ph.did, "cmd_run", n, ts, controls.object_digest("cmd_run", {"cmd": cmd}))
        return {"t": "cmd_run", "r": os.urandom(8).hex(), "cmd": cmd, "n": n, "ts": ts, "sig": wire.b64u((key or ph.sk).sign(msg))}

    def with_fa(self, ph, obj):
        ch = passkey.elevate_challenge(self.h.channel, ph.did, obj["n"], "cmd_run", obj["n"],
                                       controls.object_digest("cmd_run", {"cmd": obj["cmd"]}))
        return {**obj, "fa": ph.auth.assert_(ch, b"", nonce=b"")}

    def send(self, s, obj):
        s.p33 = True
        async def go():
            await _paired_app(self.h, s, obj)
            for _ in range(300):
                await asyncio.sleep(0.01)
                if not self.h.cmd_desk.busy and not [t for t in asyncio.all_tasks() if "_work_root" in repr(t.get_coro())]:
                    break
            await asyncio.sleep(0.05)
        asyncio.run(go())
        return [o for _, o in self.sent if o.get("t") == "ctl_res" and o.get("r") == obj["r"]]

    def assertNothing(self, before, why_in=None):
        self.assertEqual(wrf.block(self.st), before)
        self.assertEqual(self.pref_root(), "")
        self.assertEqual(self.restarts(), [])
        self.assertFalse((self.st.root / wrf.RECEIPT).exists())
        if why_in:
            self.assertIn(why_in, {x["result"] for x in self.clog()})


class Journey(Base):
    """The customer's journey for each refused state: refusal page with the button → tap → Face ID → folder changed →
    restart → 「工作文件夹已改成 <default>」 after the restart; the AI may start."""

    def journey(self, why, *, folder_exists=False):
        self.make_state(why)
        if folder_exists:
            self.default.mkdir()
            (self.default / "notes.txt").write_text("mine\n")
        h = self.host()
        ph = Phone(self.st, with_passkey=True)
        s = _ready(h, ph)
        self.assertIn(NAME, cmdrun.available_commands(self.st), "Settings lists the row")
        # 1. the refusal: one local page with the typed button
        from agentj.agent import Agent
        a = Agent(h, dict(self.st.agent_config()))
        a.kind = "claude"
        local = []
        h.local_notice = lambda t, card=None: local.append((t, card))
        self.assertTrue(a.start_refused())
        self.assertEqual(a.start_block, why)
        self.assertEqual([c for _, c in local if c], [{"fix": NAME}], local)
        # 2. the tap: first answer asks for Face ID; nothing changed yet
        obj = self.signed(ph)
        first = self.send(s, obj)
        self.assertEqual((first[-1]["ok"], first[-1]["why"]), (False, "passkey_required"))
        self.assertNothing(why)
        # 3. with Face ID: the folder, ONLY agent.working_root, restart requested, audited
        isolation_before = preferences.get(preferences.effective(self.st), "agent.isolation", True)
        res = self.send(s, self.with_fa(ph, obj))
        self.assertTrue(res[-1]["ok"], res)
        self.assertEqual(res[-1]["restart"], "requested")
        self.assertTrue(self.default.is_dir())
        if folder_exists:
            self.assertEqual((self.default / "notes.txt").read_text(), "mine\n", "nothing in it touched")
        self.assertEqual(self.pref_root(), wrf.DEFAULT)
        self.assertEqual(preferences.get(preferences.effective(self.st), "agent.isolation", True), isolation_before)
        self.assertIsNone(main_identity.launch_block(self.st.agent_config(), self.st), "the AI may start now")
        self.assertEqual(self.restarts(), [f"--user restart {UNIT}.service"])
        ok = [x for x in self.clog() if x.get("cmd") == NAME and x["result"] == "ok"]
        self.assertEqual((len(ok), ok[0]["device"], ok[0]["why"], ok[0]["restart"], ok[0]["sig"]),
                         (1, ph.did, why, "requested", obj["sig"]))
        a_rows = self.mine()
        self.assertEqual((len(a_rows), a_rows[0]["device"], a_rows[0]["decision"]), (1, ph.did, "allow"))
        from agentj import approvals
        self.assertEqual(approvals.check_record(self.st, a_rows[0]), "ok")
        self.assertEqual(oct((self.st.root / wrf.RECEIPT).stat().st_mode & 0o777), "0o600")
        self.assertFalse(wrf.deliver(h), "the same serve does not claim the receipt")
        # 4. after the restart: the receipt once, re-checked
        sent2 = []
        h2 = _host(self.st, sent2)
        said = []
        h2.agent_notice = lambda t, **k: said.append(t)
        with mock.patch.object(wrf.os, "getpid", return_value=-1):
            self.assertTrue(wrf.deliver(h2))
            self.assertFalse(wrf.deliver(h2), "once")
        self.assertEqual(said, [wrf.text("zh", "ok")])
        self.assertIn("工作文件夹已改成 " + wrf.DEFAULT, said[0])
        self.assertIn("receipt:ok", {x["result"] for x in self.clog()})
        # 5. the same signed object again: the folder is fine now → not offered; and even if offered again → replay
        res = self.send(s, self.with_fa(ph, obj))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "not_offered"))
        with mock.patch.object(wrf, "offered", return_value=True):
            res = self.send(s, self.with_fa(ph, obj))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "replay"))
        self.assertEqual(len(self.restarts()), 1)

    def test_home(self):
        self.journey("root_home")

    def test_home_with_an_existing_default_folder(self):
        self.journey("root_home", folder_exists=True)

    def test_whole_disk(self):
        self.journey("root_system")

    def test_missing(self):
        self.journey("root_missing")

    def test_unreadable(self):
        self.journey("root_unreadable")

    def test_inside_agentj_data(self):
        self.journey("root_protected")


class Refusals(Base):
    def setUp(self):
        super().setUp()
        self.make_state("root_home")
        self.host()
        self.ph = Phone(self.st, with_passkey=True)
        self.s = _ready(self.h, self.ph)

    def test_forged_signature(self):
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph, key=Ed25519PrivateKey.generate())))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "bad_signature"))
        self.assertNothing("root_home", "refused:bad_signature")
        self.assertFalse(self.mine())

    def test_unsigned(self):
        obj = self.signed(self.ph)
        obj.pop("sig")
        res = self.send(self.s, self.with_fa(self.ph, obj))
        self.assertFalse(res[-1]["ok"])
        self.assertNothing("root_home", "refused:shape")

    def test_bad_assertion(self):
        obj = self.signed(self.ph)
        fa = self.with_fa(self.ph, {**obj, "n": os.urandom(16).hex()})["fa"]
        res = self.send(self.s, {**obj, "fa": fa})
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "passkey_failed"))
        self.assertNothing("root_home", "refused:passkey_failed")

    def test_no_passkey_phone(self):
        ph = Phone(self.st, name="平板")
        s = _ready(self.h, ph, cid=13)
        res = self.send(s, self.signed(ph))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "no_passkey"))
        self.assertNothing("root_home", "refused:no_passkey")

    def test_unpaired_device(self):
        ph = Phone(self.st, name="旧手机", with_passkey=True)
        s = _ready(self.h, ph, cid=14)
        self.st.remove_device(ph.did)
        self.send(s, self.with_fa(ph, self.signed(ph)))
        self.assertNothing("root_home")

    def test_not_offered_when_the_folder_is_fine(self):
        good = pathlib.Path(self.tmp.name) / "proj"
        good.mkdir()
        self.agent_at(good)
        self.assertIsNone(wrf.block(self.st))
        self.assertNotIn(NAME, cmdrun.available_commands(self.st), "no row while healthy")
        self.assertNotIn(NAME, cmdrun.available_commands(), "an unknown state never lists it")
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "not_offered"))
        self.assertIn("refused:not_offered", {x["result"] for x in self.clog()})
        self.assertFalse(self.mine())
        self.assertFalse(self.default.exists(), "no folder created")
        self.assertEqual(self.restarts(), [])

    def test_default_unusable_writes_nothing(self):
        self.default.write_text("a file, not a folder\n")
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"], res[-1]["restart"]), (False, "default_unusable", "none"))
        self.assertNothing("root_home")
        self.assertEqual(len(self.mine()), 1, "the tap itself is still in approvals.log")
        self.assertTrue(any("没有改" in t for t, _ in self.notices), self.notices)

    def test_dangling_symlink_default_is_not_followed(self):
        target = pathlib.Path(self.tmp.name) / "elsewhere"
        self.default.symlink_to(target)
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "default_unusable"))
        self.assertFalse(target.exists(), "nothing created through the link")
        self.assertNothing("root_home")

    def test_live_symlink_default_is_refused(self):
        """Security r1 L1: `~/coding` linking to an existing folder elsewhere is never followed (as 0.30.7 r1 A-1)."""
        elsewhere = pathlib.Path(self.tmp.name) / "secrets"
        elsewhere.mkdir()
        (elsewhere / "key.txt").write_text("x\n")
        self.default.symlink_to(elsewhere)
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"], res[-1]["restart"]), (False, "default_unusable", "none"))
        self.assertNothing("root_home")
        self.assertEqual(sorted(p.name for p in elsewhere.iterdir()), ["key.txt"])
        self.assertTrue(self.default.is_symlink())

    def test_shared_session_is_not_offered_the_fix(self):
        """Security r2 N1: a shared session never runs the start check (doctor WARN, QA r1 D2), so the home folder there is
        no refusal: no Settings row, a direct call is refused before Face ID, nothing created / written / restarted."""
        real = self.st.agent_config
        with mock.patch.object(self.st, "agent_config", lambda: {**real(), "session_mode": "shared"}):
            self.assertIsNone(wrf.block(self.st))
            self.assertNotIn(NAME, cmdrun.available_commands(self.st))
            res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
            self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "not_offered"))
        self.assertNothing("root_home")
        self.assertFalse(self.default.exists())

    def test_link_swapped_in_after_the_check_is_refused(self):
        """Security r2 N2: `~/coding` replaced by a link between the link check and mkdir (mkdir(exist_ok) follows it)
        is caught by the lstat after mkdir: nothing written, no restart, the link target untouched."""
        elsewhere = pathlib.Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        real_mkdir, default = pathlib.Path.mkdir, self.default

        def racing_mkdir(path, *a, **k):
            if path == default:
                default.symlink_to(elsewhere)          # the race: the link lands, mkdir(exist_ok=True) then passes
                return None
            return real_mkdir(path, *a, **k)
        with mock.patch.object(pathlib.Path, "mkdir", racing_mkdir):
            res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"], res[-1]["restart"]), (False, "default_unusable", "none"))
        self.assertNothing("root_home")
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_the_tap_runs_the_start_checks_off_the_loop(self):
        """Security r2 N3: every launch_block of the tap (the cause, the default folder) runs in a worker thread."""
        import threading
        seen, real = [], main_identity.launch_block

        def spy(*a, **k):
            seen.append(threading.current_thread() is threading.main_thread())
            return real(*a, **k)
        with mock.patch.object(main_identity, "launch_block", spy):
            res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertTrue(res[-1]["ok"], res[-1])
        self.assertTrue(seen)
        self.assertNotIn(True, seen, "a start check ran on serve's loop")

    def test_default_without_access_is_refused(self):
        """QA r1 D6: a default folder that exists but this service cannot use (mode 000) is refused before any write."""
        self.default.mkdir()
        self.default.chmod(0)
        self.addCleanup(self.default.chmod, 0o755)
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "default_unusable"))
        self.assertNothing("root_home")

    def test_pre_record_failure_aborts(self):
        from agentj import approvals
        with mock.patch.object(approvals, "record", side_effect=OSError("disk full")):
            res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["why"]), (False, "audit_failed"))
        self.assertNothing("root_home", "refused:audit_failed")
        self.assertFalse(self.default.exists())
        log = self.st.log_path.read_text()
        self.assertIn("cmd_run_audit_failed", log)
        self.assertNotIn("disk full", log)

    def test_line_exists_before_the_folder(self):
        seen = []
        orig = pathlib.Path.mkdir
        def spy(p, *a, **k):
            if p == self.default:
                seen.append(len(self.mine()))
            return orig(p, *a, **k)
        with mock.patch.object(pathlib.Path, "mkdir", spy):
            res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertTrue(res[-1]["ok"], res)
        self.assertEqual(seen, [1])

    def test_no_live_service_means_an_honest_manual_receipt(self):
        (pathlib.Path(service.unit_dir()) / f"{UNIT}.service").unlink()
        res = self.send(self.s, self.with_fa(self.ph, self.signed(self.ph)))
        self.assertEqual((res[-1]["ok"], res[-1]["restart"]), (True, "manual"))
        self.assertEqual(self.pref_root(), wrf.DEFAULT)
        self.assertEqual(self.restarts(), [])
        self.assertTrue(any("agentj service restart" in t for t, _ in self.notices), self.notices)

    def test_the_agent_cannot_reach_it(self):
        """Only a phone control reaches cmd_run: the subprocess path never runs it; no CLI subcommand or skill names it."""
        self.assertEqual(cmdrun.run(NAME, runner=lambda *a, **k: self.fail("subprocess"))["code"], -2)
        src = pathlib.Path(wrf.__file__).read_text()
        self.assertNotIn("subprocess", src)
        callers = [p.name for p in pathlib.Path(wrf.__file__).parent.glob("*.py")
                   if "work_root_fix.apply" in p.read_text() or "wrf.apply" in p.read_text()]
        self.assertEqual(callers, ["cmdrun.py"])


class Notice(Base):
    def test_rate_limited_local_page_with_the_typed_button(self):
        self.make_state("root_missing")
        h = self.host()
        local = []
        h.local_notice = lambda t, card=None: local.append((t, card))
        wrf.offer_notice(h, "root_missing")
        wrf.offer_notice(h, "root_missing")
        self.assertEqual(len(local), 1, "one per episode, not one per message")
        self.assertEqual(local[0][1], {"fix": NAME})
        self.assertIn("Face ID", local[0][0])
        self.assertIn("读写这个文件夹里的全部文件", local[0][0], "security r1 L3")
        wrf.offer_notice(h, "root_home")
        self.assertEqual(len(local), 2, "a new cause is a new episode")

    def test_a_refusal_refreshes_the_settings_list(self):
        """QA r1 D1: the 60 s command cache is dropped by the refusal, so the next host info lists the row."""
        self.make_state("root_missing")
        h = self.host()
        h.local_notice = lambda t, card=None: None
        h._cmdrun_available = (time.monotonic(), ["doctor"])
        wrf.offer_notice(h, "root_missing")
        self.assertNotIn("_cmdrun_available", h.__dict__)

    def test_settings_list_never_runs_the_start_check_on_the_loop(self):
        """Security r1 L2: _terminal_commands (every host info) must not call launch_block (core hash + a stat that can
        hang on a stuck disk); the state-dependent row comes from the threaded detection."""
        self.make_state("root_missing")
        h = self.host()
        h.__dict__.pop("_cmdrun_available", None)
        with mock.patch.object(main_identity, "launch_block", side_effect=AssertionError("on the loop")):
            names = h._terminal_commands()
            h._cmdrun_available = (time.monotonic(), ["doctor", NAME])
            self.assertEqual(h._terminal_commands(), ["doctor", NAME])
        self.assertNotIn(NAME, names)

    def test_channel_turn_gets_the_local_notice_not_a_forwarded_reply(self):
        """A refused start in a Telegram / mail turn: the owner's page is not that turn, so the fix goes out as a local
        notice (notice_local) and the channel turn gets no 「换个 AI」 guess."""
        self.make_state("root_home")
        h = self.host()
        from agentj.agent import Agent
        a = Agent(h, dict(self.st.agent_config()))
        a.kind = "claude"
        a.own_turns = lambda: False
        locals_ = []
        h.local_notice = lambda t, card=None: locals_.append(card)
        a.local_fail = lambda t: locals_.append("fail:" + t[:6])
        h._fallback_used = False
        self.assertTrue(a.start_refused())
        self.assertIn({"fix": NAME}, locals_)
        self.assertFalse(h._fallback_used, "not the owner's turn: the turn's own fallback logic stays")


class StartPaths(Base):
    """QA r3: every harness asks start_refused() before it builds argv (the identity prompt raised IdentityError first)."""

    def test_each_spawn_checks_before_argv(self):
        import inspect
        from agentj import agent, agent_codex, agent_opencode
        for cls, meth, before in ((agent.ClaudeAgent, "_spawn", "self.argv("),
                                  (agent_codex.CodexAgent, "_spawn", "_prepare_control_paths"),
                                  (agent_opencode.OpenCodeAgent, "_spawn_native", "_prepare_control_paths")):
            with self.subTest(cls=cls.__name__):
                src = inspect.getsource(getattr(cls, meth))
                self.assertIn("self.start_refused()", src)
                self.assertLess(src.index("self.start_refused()"), src.index(before))

    def test_claude_spawn_refuses_without_building_argv(self):
        self.make_state("root_home")
        h = self.host()
        from agentj import agent
        a = agent.ClaudeAgent(h, dict(self.st.agent_config()))
        a.local_fail = lambda t: None
        h.local_notice = lambda t, card=None: None
        with mock.patch.object(agent.ClaudeAgent, "argv", side_effect=AssertionError("argv built")), \
                mock.patch.object(agent, "_bin", return_value="/bin/true"), \
                mock.patch.object(agent, "hooks_blocked", return_value=None):
            try:
                started = asyncio.run(a._spawn())
            except TypeError:
                started = asyncio.run(a._spawn(None))
        self.assertFalse(started)
        self.assertTrue(a.failed_start)
        self.assertEqual(a.start_block, "root_home")
        self.assertIn('"why": "root_home"', self.st.log_path.read_text().replace("'", '"'))


    def test_shared_codex_and_opencode_are_not_refused_for_their_folder(self):
        """QA r2 N-A: a shared Codex / OpenCode start reaches start_refused() through super()._spawn(); on main the shared
        classes never ran launch_block — the owner's own session is never refused (nor offered the fix) for its folder."""
        from agentj import shared
        for kind in ("codex", "opencode"):
            with self.subTest(kind=kind):
                ok = pathlib.Path(tempfile.mkdtemp(dir=self.tmp.name))
                self.st.set_agent_config(kind, str(ok), record_root=False)
                cfg = self.st.config()
                cfg["agent"]["dir"] = str(self.home)
                self.st.write_private(self.st.config_path, json.dumps(cfg, indent=1).encode())
                c = {**self.st.agent_config(), "session_mode": "shared"}
                self.assertEqual(main_identity.launch_block(c, self.st), "root_home")
                h = self.host()
                offers = []
                h.local_notice = lambda t, card=None: offers.append(card)
                a = shared.make_shared(h, dict(c))
                self.assertNotEqual(type(a).__module__, "agentj.agent", "a shared class")
                a.local_fail = lambda t: offers.append("fail")
                self.assertFalse(a.start_refused())
                self.assertIsNone(a.start_block)
                self.assertEqual(offers, [])
                self.assertNotIn('"agent_identity_fail"', self.st.log_path.read_text() if self.st.log_path.exists() else "")

class Repair(Base):
    def test_one_tap_repair_says_the_cause_at_once_no_ladder(self):
        from types import SimpleNamespace as NS
        from agentj import reset
        self.make_state("root_home")
        h = self.host()
        h.agent = NS(kind="claude", cfg=self.st.agent_config(), start_block="root_home")
        self.assertEqual(reset.refused_now(h), "root_home")
        text = reset.main_identity_notice(h, "root_home", "zh")
        self.assertIn("「把工作文件夹改成默认并重启」", text)
        self.assertIn("主目录", text)
        h.agent.start_block = None
        self.assertIsNone(reset.refused_now(h), "only a start that was actually refused")

    def test_one_tap_repair_on_a_refused_start_has_its_own_headline(self):
        """QA r2 N-B: the known-refusal step ends with why=start_block (its own phone headline), not 「…你自己启动的程序里」."""
        from types import SimpleNamespace as NS
        from agentj import reset
        self.make_state("root_home")
        h = NS(agent=NS(kind="claude", cfg=self.st.agent_config(), start_block="root_home"), st=self.st, lang="zh",
               stopped=lambda: False)
        steps, done = [], []

        async def emit(n, state, text, why=None):
            steps.append((n, state, text))

        async def finish(res):
            done.append(res)

        async def go():
            with mock.patch("agentj.rescue_repair.stop_hard", new=mock.AsyncMock()) as stop:
                await reset.Desk(h)._p585("dev-1", {}, "repair", emit, finish, None, "zh")
            stop.assert_not_called()
        asyncio.run(go())
        self.assertEqual((steps[0][1], done[0]["why"]), ("skip", "start_block"))
        self.assertIn("把工作文件夹改成默认并重启", done[0]["text"])
        web = (pathlib.Path(wrf.__file__).parents[2] / "web" / "public" / "js" / "rescue.js").read_text()
        self.assertIn("'start_block'", web.split("const P585_WHY")[1].split("\n")[0])

    def test_repair_flow_short_circuits(self):
        from agentj import reset
        src = pathlib.Path(reset.__file__).read_text()
        i = src.index("known = await asyncio.to_thread(refused_now, h)")
        self.assertLess(i, src.index("res = await rescue_repair.stop_hard(h, device)", i), "before any ladder step")
        self.assertIn('h.st.log("rescue_repair", result="start_block", why=known)', src)


class Transition(Base):
    def test_switch_to_independent_refused_with_the_fix(self):
        self.make_state("root_home")
        old = preferences.validate({"agent": {"session_mode": "shared"}})
        cand = preferences.validate({"agent": {"session_mode": "independent"}})
        with self.assertRaises(preferences.ConfigError) as cm:
            main_identity.require_transition(self.st, old, cand)
        self.assertEqual(cm.exception.key, "agent.session_mode")
        self.assertIn("没有切到独立会话，现在的会话照常可用", cm.exception.detail)
        self.assertNotIn("AI 没有启动", cm.exception.detail, "QA r1 D4: the shared AI is still running")
        self.assertIn("agentj service restart", cm.exception.detail)
        self.assertNotIn("把工作文件夹改成默认并重启", cm.exception.detail, "security r3 F1: no such row in a shared session")
        main_identity.require_transition(self.st, cand, cand)          # already independent: not this check's business
        main_identity.require_transition(self.st, old, old)            # staying shared: never checked

    def test_switch_refusal_in_english_names_only_the_terminal_fix(self):
        self.make_state("root_home")
        old = preferences.validate({"agent": {"session_mode": "shared"}, "appearance": {"language": "en"}})
        cand = preferences.validate({"agent": {"session_mode": "independent"}, "appearance": {"language": "en"}})
        with self.assertRaises(preferences.ConfigError) as cm:
            main_identity.require_transition(self.st, old, cand)
        self.assertTrue(cm.exception.detail.rstrip().endswith("`agentj service restart`"), cm.exception.detail[-80:])
        self.assertNotIn("On the phone", cm.exception.detail)
        self.assertNotIn("The AI was not started", cm.exception.detail)

    def test_the_phone_line_appears_only_where_the_row_is_offered(self):
        """Security r3 F1 / I3: every refusal that names 「把工作文件夹改成默认并重启」 has that row in the Settings list in the
        same state, and none that lacks it names it — a shared Claude never; a kernel that is independent whatever the
        preference says (kimi) does."""
        from types import SimpleNamespace as NS
        from agentj import reset
        self.make_state("root_home")
        old = preferences.validate({"agent": {"session_mode": "shared"}})
        cand = preferences.validate({"agent": {"session_mode": "independent"}})
        real = self.st.agent_config
        for kind, offered in (("claude", False), ("codex", False), ("kimi", True)):
            cfg = {**real(), "kind": kind, "session_mode": "shared"}
            with mock.patch.object(self.st, "agent_config", lambda: cfg):
                listed = NAME in cmdrun.available_commands(self.st)
                with self.assertRaises(preferences.ConfigError) as cm:
                    main_identity.require_transition(self.st, old, cand)
                notice = reset.main_identity_notice(NS(agent=NS(kind=kind, cfg=cfg)), "root_home", "zh")
            self.assertEqual(listed, offered, kind)
            self.assertEqual("把工作文件夹改成默认并重启" in cm.exception.detail, offered, kind)
            self.assertEqual("把工作文件夹改成默认并重启" in notice, offered, kind)
            self.assertEqual(wrf.is_shared(cfg), not offered, kind)

    def test_switch_with_a_good_root_in_the_same_edit_is_allowed(self):
        self.make_state("root_home")
        good = pathlib.Path(self.tmp.name) / "proj"
        good.mkdir()
        old = preferences.validate({"agent": {"session_mode": "shared"}})
        cand = preferences.validate({"agent": {"session_mode": "independent", "working_root": str(good)}})
        main_identity.require_transition(self.st, old, cand)

    def test_cli_pending_is_not_a_failure(self):
        src = (pathlib.Path(main_identity.__file__).parent / "cli.py").read_text()
        self.assertIn('if getattr(e, "pending", False):', src)
        self.assertIn("已把这项改动发到手机，主人批准后生效", src)
        psrc = (pathlib.Path(main_identity.__file__).parent / "preferences.py").read_text()
        self.assertIn("e.pending=result.get('code')=='owner_approval'", psrc)


class Doctor(Base):
    def test_home_and_whole_disk_fail(self):
        from agentj import doctor
        for root, code in ((self.home, "root_home"), (pathlib.Path("/"), "root_system")):
            for kind, mode, level, phone in (("claude", "independent", doctor.FAIL, True),
                                             ("claude", "shared", doctor.WARN, False),     # QA r1 D2 / r2 N-C
                                             ("kimi", "shared", doctor.FAIL, True)):       # security r3 I3: starts independent
                rows = []
                doctor._check_work_root(self.st, root.resolve(), {"kind": kind, "session_mode": mode}, {}, rows, False)
                self.assertEqual(len(rows), 1)
                text = json.dumps(rows, ensure_ascii=False)
                self.assertIn(code, text)
                self.assertIn('"' + level + '"', text, (mode, text))
                self.assertEqual("紧急修复" in text, phone, (kind, mode, text))
                self.assertNotIn(wrf.DEFAULT, text, "the hint names the phone button, not a path")


class Words(unittest.TestCase):
    def test_unreadable_names_macos_only_on_a_mac(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertNotIn("macOS", main_identity.block_notice("root_unreadable", "claude", "zh"))
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertIn("macOS", main_identity.block_notice("root_unreadable", "claude", "zh"))

    def test_terminal_fix_says_it_resets_isolation(self):
        for lang, needle in (("zh", "第二条会把隔离恢复成默认"), ("en", "the 2nd turns isolation back on")):
            self.assertIn(needle, main_identity.block_notice("root_home", "claude", lang))

    def test_notices_fit_the_page_on_every_platform(self):
        """The refusal ≤ 320 and the one-tap repair page (with the phone hint) ≤ 400 (rescue.js), on Linux and on a Mac."""
        from types import SimpleNamespace as NS
        from agentj import reset
        for plat in ("linux", "darwin"):
            with mock.patch.object(sys, "platform", plat):
                for code in main_identity._BLOCK_WHY:
                    for lang in ("zh", "en"):
                        self.assertLessEqual(len(main_identity.block_notice(code, "opencode", lang)), 320, (plat, code, lang))
                        if code.startswith("root_"):
                            h = NS(agent=NS(kind="opencode"))
                            text = reset.main_identity_notice(h, code, lang)
                            self.assertLessEqual(len(text), 400, (plat, code, lang, len(text)))
                            self.assertIn("default work folder" if lang == "en" else "把工作文件夹改成默认并重启", text)

    def test_every_refused_root_has_words(self):
        for code in ("root_home", "root_system", "root_missing", "root_unreadable", "root_protected", "root_path"):
            for lang in ("zh", "en"):
                self.assertTrue(main_identity.block_notice(code, "claude", lang))
        for k in wrf.TEXT["zh"]:
            self.assertEqual(set(wrf.TEXT["zh"]), set(wrf.TEXT["en"]))
            self.assertNotRegex(wrf.TEXT["zh"][k] + wrf.TEXT["en"][k], r"试用|(?i:trial)")


if __name__ == "__main__":
    unittest.main()
