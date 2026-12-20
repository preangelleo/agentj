"""0.31.3 0313-secret-run: `agentj secret run` — a script uses a saved secret by name, the Agent only gets masked output;
one Face ID card the first time, then no card for the same script + keys until the script / its folder's code changes, the
grant is revoked (CLI or phone) or the signing remote is unpaired.

Real Host, real Host.ask, paired passkey Phone (test_l1), real elevate socket handler for the CLI journey. Fake HOME and
fake XDG_* for this process and every child; the secret is an obvious fake; `systemctl` is refused in-process."""
import _hermetic  # noqa
import asyncio
import base64
import contextlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote, quote_plus

HERE = Path(__file__).resolve().parent
HOST = HERE.parent
try:
    from agentj import secret_run
except ImportError:                  # red run before the module exists: every test fails on its own line
    secret_run = None

# Assemble the synthetic key shapes at runtime for the masking exercises.
FAKE = "sk-" + "test-FAKE0313secretRUNvalue"
OTHER = "sk-" + "test-FAKE0313otherKEYvalue2"
DECOY = "cli-env-DECOY0313-not-the-saved-value"
NAME = "TTS_API_KEY"
SCRIPT = r'''import base64, json, os, sys, time, urllib.parse
d = os.path.dirname(os.path.abspath(__file__))
v = os.environ.get("TTS_API_KEY", "")
with open(os.path.join(d, "env-seen.json"), "w") as f:
    json.dump({"env": dict(os.environ), "cwd": os.getcwd(), "argv": sys.argv}, f)
b = v.encode()
print("raw", v)
print("b64", base64.b64encode(b).decode(), base64.b64encode(b).decode().rstrip("="))
print("b64url", base64.urlsafe_b64encode(b).decode())
print("hdr", base64.b64encode(b"Authorization: Bearer " + b).decode())
print("url", urllib.parse.quote(v, safe=""), urllib.parse.quote_plus(v))
print("hex", b.hex(), b.hex().upper())
print("json", json.dumps({"k": v}))
print("plain line stays")
print("other", open(os.path.join(d, ".env.other")).read().split("=", 1)[1].strip())   # a stored key it was not given
print("err", v, file=sys.stderr)
mode = open(os.path.join(d, "mode")).read().strip() if os.path.exists(os.path.join(d, "mode")) else ""
if mode == "sleep":
    sys.stdout.flush()
    time.sleep(60)
sys.exit(3 if mode == "exit3" else 0)
'''


class _NoSystemctl(subprocess.Popen):
    """Refuse any systemctl from this test process (fake HOME does not isolate the user manager)."""
    def __init__(self, args, *a, **k):
        if any("systemctl" in str(x) for x in (args if isinstance(args, (list, tuple)) else [args])):
            raise AssertionError("systemctl from a test")
        super().__init__(args, *a, **k)


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.assertIsNotNone(secret_run, "agentj.secret_run is missing")
        base = os.environ.get("TEST_TMP") or os.path.expanduser("~/.cache/tmp-0313sr")
        os.makedirs(base, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-sr-", dir=base)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        import pwd
        self.assertNotEqual(str(self.root), os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
        for d in ("home/x", "home/work", "cfg", "data", "xstate", "cache", "run"):
            (self.root / d).mkdir(parents=True)
        (self.root / "run").chmod(0o700)
        self.home = self.root / "home"
        env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.root / "cfg"), "XDG_DATA_HOME": str(self.root / "data"),
               "XDG_STATE_HOME": str(self.root / "xstate"), "XDG_CACHE_HOME": str(self.root / "cache"),
               "XDG_RUNTIME_DIR": str(self.root / "run"), "AGENTJ_STATE_DIR": str(self.root / "state"), "AGENTJ_TEST": "1",
               # serve's own environment carries loader variables: the child must not get them
               "PYTHONPATH": str(self.root / "nonexistent-pythonpath"), "NODE_OPTIONS": "--require /nonexistent.js",
               "BASH_ENV": str(self.root / "nonexistent-bashenv")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in [k for k in os.environ if k.startswith(("AGENTJ_ELEVATE", "AGENTJ_PERM", "AGENTJ_FENCED"))]:
            os.environ.pop(k)                                 # restored with the rest by the patch above
        p3 = mock.patch.object(subprocess, "Popen", _NoSystemctl)
        p3.start()
        self.addCleanup(p3.stop)
        self.x = self.home / "x"
        self.script = self.x / "tts.py"
        self.script.write_text(SCRIPT)
        (self.x / "helper.py").write_text("X = 1\n")
        for fn, k, v in ((".env.tts", NAME, FAKE), (".env.other", "OTHER_KEY", OTHER)):
            (self.x / fn).write_text(f"{k}={v}\n")
            (self.x / fn).chmod(0o600)

    async def asyncSetUp(self):
        from agentj import elevate
        from agentj.state import State
        from test_l1 import Phone, _owner_host, _ready
        self.st = State(self.root / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        self.st.set_agent_config("claude", str(self.home / "work"), record_root=False)
        for k, fn in ((NAME, ".env.tts"), ("OTHER_KEY", ".env.other")):
            elevate.remember(self.st, secrets.token_hex(16), {"name": k, "result": "saved", "kind": "secret",
                                                              "where": {"mode": "env", "path": str(self.x / fn), "key": k}})
        self.sent = []
        self.host = _owner_host(self.st, self.sent)
        self.host.ask_ttl = 5
        self.host.agent_cfg["fence"] = False          # most journeys: isolation off (FencedRun covers it on)
        self.host.agent.proc = None
        self.phone = Phone(self.st, with_passkey=True)
        self.session = _ready(self.host, self.phone)
        self.asks, self.allow = [], True
        real = self.host.ask

        async def counting(tool, inp, *a, **k):
            self.asks.append((tool, inp, k))
            return await real(tool, inp, *a, **k)
        self.host.ask = counting
        self.seen = set()
        self.answerer = asyncio.ensure_future(self._answers())
        self.ingress = mock.patch("agentj.application_ingress.allowed", return_value=True)
        self.ingress.start()

    async def asyncTearDown(self):
        self.ingress.stop()
        self.answerer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.answerer
        from agentj import diskq
        await diskq.aflush()

    async def _answers(self):
        while True:
            await asyncio.sleep(.01)
            for _, card in list(self.sent):
                if card.get("t") != "ask" or card["id"] in self.seen:
                    continue
                self.seen.add(card["id"])
                await self.host._app(self.session, self.phone.answer(card, self.allow))

    def req(self, *argv, names=(NAME,), cwd=None, **extra):
        return {"t": "secret_run", "names": list(names), "argv": list(argv or ("python3", str(self.script))),
                "cwd": str(cwd or self.x), "timeout": 60, **extra}

    async def run_(self, *argv, peer=None, **k):
        events = []
        res = await secret_run.handle(self.host, self.req(*argv, **k), events.append, **({"peer": peer} if peer else {}))
        res["_events"] = events
        return res

    @contextlib.contextmanager
    def task_turn(self):
        """An unattended scheduled-task turn (no ingress frame). Yields a pid under the live run's root; the run journal is
        the scheduler's (stubbed), the lineage check is the real workflow_mail.descendant on /proc."""
        from agentj import codex_procs, workflow_mail as wm
        root = subprocess.Popen(["sh", "-c", "sleep 30 & echo $!; wait"], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                start_new_session=True)
        self.addCleanup(root.stdout.close)
        child, tok, real = int(root.stdout.readline()), codex_procs.start_token(root.pid), wm.descendant
        contract = {"workflow_id": "digest", "root": str(self.x), "tsha": "a" * 64}
        try:
            with mock.patch.object(wm, "source", lambda h, peer: dict(contract) if real(peer, root.pid, tok) else None), \
                    mock.patch("agentj.application_ingress.allowed", return_value=False), \
                    mock.patch("agentj.provenance.unattended_turn", return_value="scheduled_task"):
                yield child
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(root.pid, 9)
            root.wait()

    def seen_env(self):
        return json.loads((self.x / "env-seen.json").read_text())

    def all_state_text(self):
        """Every file under the state dir (grant file, host.log, approvals log, activity, results) + the fake HOME's
        non-fixture files — the value must be in none of them."""
        out = []
        for base in (self.root / "state", self.root / "xstate", self.root / "data", self.root / "cfg"):
            for p in base.rglob("*"):
                if p.is_file() and not p.is_symlink():
                    out.append((str(p), p.read_bytes().decode("utf-8", "replace")))
        return out

    def assert_no_value(self, text, where=""):
        for v in (FAKE, OTHER):
            for form in (v, v[:12], base64.b64encode(v.encode()).decode()[:16], v.encode().hex()[:24], quote(v, safe="")):
                self.assertNotIn(form, text, where)


class Mask(unittest.TestCase):
    V = 'sk/FAKE+0313 "q"&é=値-secret'

    def test_every_variant_is_replaced(self):
        self.assertIsNotNone(secret_run)
        v, b = self.V, self.V.encode()
        url = [quote(v, safe=""), quote(v, safe="/"), quote_plus(v)]
        self.assertIn("/", v)
        forms = [v, b.hex(), b.hex().upper(), *url, *(re.sub("%[0-9A-F]{2}", lambda m: m[0].lower(), u) for u in url),
                 json.dumps(v)[1:-1], json.dumps(v, ensure_ascii=False)[1:-1]]
        for enc in (base64.b64encode, base64.urlsafe_b64encode):
            forms += [enc(b).decode(), enc(b).decode().rstrip("=")]
            for k, prefix in enumerate((b"", b"x", b"xy")):                  # three alignments inside a longer stream
                for tail in (b"", b"!", b"!?"):
                    stream = enc(b"Authorization: Bearer " + prefix + b + tail).decode()
                    forms += [stream, stream.rstrip("=")]
        for form in forms:
            with self.subTest(form=form[:40]):
                out = secret_run.mask(f"before {form} after", {"K": v})
                self.assertIn("‹secret:K›", out)
                self.assertTrue(out.startswith("before ") and out.endswith(" after"), out)
                self.assertNotIn(v, out)
                for s in secret_run.variants(v):
                    self.assertNotIn(s, out)

    def test_embedded_header_base64_and_unrelated_text(self):
        self.assertIsNotNone(secret_run)
        stream = base64.b64encode(("Authorization: Bearer " + FAKE).encode()).decode()
        out = secret_run.mask(stream, {NAME: FAKE})
        self.assertIn(f"‹secret:{NAME}›", out)
        self.assertLess(len(out.split("›")[-1]), 4)            # at most the last partial characters remain
        plain = "no secrets here: sk-test 0313 Authorization Bearer QUJD"
        self.assertEqual(secret_run.mask(plain, {NAME: FAKE}), plain)


class Shape(unittest.TestCase):
    """check(): refusals before any value is read or card is shown (pure; journeys assert the card count)."""
    def setUp(self):
        self.assertIsNotNone(secret_run)
        base = os.environ.get("TEST_TMP") or os.path.expanduser("~/.cache/tmp-0313sr")
        os.makedirs(base, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-sr-shape-", dir=base)
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name).resolve()
        (self.d / "s.py").write_text("print(1)\n")
        (self.d / "run.sh").write_text("#!/bin/sh\necho 1\n")
        (self.d / "run.sh").chmod(0o755)
        (self.d / "link.py").symlink_to(self.d / "s.py")
        self.st = type("S", (), {"root": self.d / "state"})()

    def why(self, argv, **k):
        req = {"t": "secret_run", "names": [NAME], "argv": argv, "cwd": str(self.d), "timeout": 60, **k}
        try:
            secret_run.check(self.st, req)
        except secret_run.Refused as e:
            return e.why
        return None

    def test_refusals(self):
        cases = {("python3", "-c", "print(1)"): "inline_code_refused", ("python3", "-m", "http.server"): "inline_code_refused",
                 ("node", "-e", "1"): "inline_code_refused", ("node", "--eval", "1"): "inline_code_refused",
                 ("python3", "-"): "inline_code_refused", ("python3",): "inline_code_refused",
                 ("python3", "-u", "-c", "1"): "inline_code_refused", ("curl", "https://example.com"): "not_a_script", ("bun", "s.py"): "not_a_script",
                 ("/usr/bin/env",): "script_in_system_dir", ("python3", "link.py"): "script_symlink",
                 ("python3", "/etc/hostname"): "script_in_system_dir", ("python3", "s.py", "a\nb"): "bad_argv",
                 ("python3", "s.py", *["a"] * 65): "bad_argv", ("./s.py",): "script_not_executable"}
        for argv, want in cases.items():
            with self.subTest(argv=argv[:3]):
                self.assertEqual(self.why(list(argv)), want)
        self.assertEqual(self.why(["python3", "s.py"], env={"X": "1"}), "bad_request")      # no CLI environment field
        self.assertEqual(self.why(["python3", "s.py"], names=[NAME, NAME]), "bad_names")
        self.assertEqual(self.why(["python3", "s.py"], names=["A", "B", "C", "D", "E"]), "bad_names")
        self.assertEqual(self.why(["python3", "s.py"], timeout=7201), "bad_timeout")
        self.assertEqual(self.why(["python3", "s.py"], cwd=str(self.d) + "/../" + self.d.name), "cwd_invalid")
        self.st.root = self.d
        self.assertEqual(self.why(["python3", "s.py"]), "script_in_state")

    def test_accepted_shapes(self):
        for argv in (["python3", "s.py", "--voice", "a"], ["python3", "-u", "s.py"], ["./run.sh", "x"], ["sh", "run.sh"],
                     [sys.executable, "s.py"]):
            with self.subTest(argv=argv):
                self.assertIsNone(self.why(argv))
        spec = secret_run.check(self.st, {"t": "secret_run", "names": [NAME], "argv": [sys.executable, "s.py"],
                                          "cwd": str(self.d), "timeout": 60})
        self.assertEqual(spec["interpreter"], sys.executable)        # bound as given: a venv's bin/python is not resolved
        self.assertEqual(spec["script"], str(self.d / "s.py"))

    def test_core_follows_script_and_sibling_code(self):
        spec = secret_run.check(self.st, {"t": "secret_run", "names": [NAME], "argv": ["python3", "s.py"],
                                          "cwd": str(self.d), "timeout": 60})
        c0, n = secret_run.core_of(spec)
        self.assertEqual(n, 3)                                      # s.py, run.sh, link.py
        (self.d / "notes.txt").write_text("not code")
        self.assertEqual(secret_run.core_sha(secret_run.core_of(spec)[0]), secret_run.core_sha(c0))
        (self.d / "helper.py").write_text("X = 1\n")
        c1, _ = secret_run.core_of(spec)
        self.assertNotEqual(c1["siblings_sha256"], c0["siblings_sha256"])
        self.assertEqual(c1["script_sha256"], c0["script_sha256"])
        (self.d / "s.py").write_text("print(2)\n")
        self.assertNotEqual(secret_run.core_of(spec)[0]["script_sha256"], c1["script_sha256"])
        for i in range(secret_run.MAX_CODE):
            (self.d / f"m{i}.py").write_text("")
        with self.assertRaises(secret_run.Refused) as e:
            secret_run.core_of(spec)
        self.assertEqual(e.exception.why, "too_many_code_files")

    def test_core_walks_subfolders_but_not_dependency_folders(self):
        spec = secret_run.check(self.st, {"t": "secret_run", "names": [NAME], "argv": ["python3", "s.py"],
                                          "cwd": str(self.d), "timeout": 60})
        sha = lambda: secret_run.core_sha(secret_run.core_of(spec)[0])            # noqa: E731
        c0 = sha()
        for d in ("node_modules/x", ".git", "__pycache__", "a/b/c/d/e"):
            (self.d / d).mkdir(parents=True, exist_ok=True)
            (self.d / d / "m.py").write_text("")
        (self.d / "out.wav").write_bytes(b"RIFF")
        (self.d / "out.json").write_text("{}")
        self.assertEqual(sha(), c0)                                  # dependency folders, depth 5, data files: not code
        (self.d / ".venv/lib/site-packages").mkdir(parents=True)     # r2: a venv counts by its top level
        self.assertNotEqual(sha(), c0)
        c0 = sha()
        (self.d / ".venv/lib/site-packages/requests.py").write_text("")
        self.assertEqual(sha(), c0)                                  # installed packages: not in the fingerprint (the card says so)
        for f in ("a/b/c/d/m.py", "json/__init__.py", "_x.so", "y.node", "z.pyc", "w.mts", "v.cts", ".venv/pyvenv.cfg",
                  ".venv/sitecustomize.py", "venv/__init__.py"):
            (self.d / f).parent.mkdir(parents=True, exist_ok=True)
            (self.d / f).write_bytes(b"\0")
            with self.subTest(f=f):
                self.assertNotEqual(sha(), c0)
                c0 = sha()
        for i in range(secret_run.MAX_CODE):
            (self.d / "a" / f"m{i}.py").write_text("")
        with self.assertRaises(secret_run.Refused) as e:
            secret_run.core_of(spec)
        self.assertEqual(e.exception.why, "too_many_code_files")

    def test_child_environment(self):
        base = {"PATH": "/usr/bin:/bin", "HOME": "/h", "LANG": "C.UTF-8", "PYTHONPATH": "/p", "PYTHONSTARTUP": "/p",
                "PYTHONHOME": "/p", "NODE_OPTIONS": "--require x", "NODE_PATH": "/n", "BASH_ENV": "/b", "ENV": "/e",
                "LD_PRELOAD": "/l.so", "LD_LIBRARY_PATH": "/l", "DYLD_INSERT_LIBRARIES": "/d", "PERL5OPT": "-Mx",
                "PERL5LIB": "/x", "RUBYOPT": "-rx", "RUBYLIB": "/x", "ANTHROPIC_API_KEY": "other-key", "AGENTJ_PERM_TOKEN": "t",
                NAME: DECOY}
        env = secret_run.child_env({NAME: FAKE}, base=base)
        self.assertEqual(env[NAME], FAKE)
        for k in ("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "NODE_OPTIONS", "NODE_PATH", "BASH_ENV", "ENV", "LD_PRELOAD",
                  "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES", "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB",
                  "ANTHROPIC_API_KEY", "AGENTJ_PERM_TOKEN"):
            self.assertNotIn(k, env)
        self.assertEqual((env["PATH"], env["HOME"]), ("/usr/bin:/bin", "/h"))


class Journey(Base):
    async def test_first_use_one_card_then_unattended_reuse_without_card(self):
        r1 = await self.run_()
        self.assertEqual((r1["status"], r1["exit_code"], r1["card"]), ("completed", 0, True), r1)
        self.assertEqual(len(self.asks), 1)
        tool, card, kw = self.asks[0]
        self.assertEqual(tool, "agentj secret run")
        self.assertEqual((kw.get("require_passkey"), kw.get("always_ask"), kw.get("grant_info"), kw.get("batch")),
                         (True, True, True, False))
        self.assertEqual(card["names"], [NAME])
        self.assertEqual(card["script"], "~/x/tts.py")
        for words in ("subfolders included, up to 4 levels deep", "node_modules", "含子目录，最深 4 层", "虚拟环境",
                      ".venv / venv"):                                        # M4 / r2: what the card really binds
            self.assertIn(words, card["limit"])
        self.assertNotIn("needs a new approval", card["action"])
        self.assert_no_value(json.dumps(card, ensure_ascii=False), "card")
        # the second run: same script, same key — no card, from a process of the owner's scheduled-task run (no ingress)
        with self.task_turn() as pid:
            r2 = await self.run_(peer=pid)
        self.assertEqual((r2["status"], r2["card"], r2["grant"]), ("completed", False, r1["grant"]), r2)
        self.assertEqual(len(self.asks), 1, "two unattended runs, one approval")
        # injected into the child only, from serve's saved value — not the CLI's or serve's loader variables
        env = self.seen_env()["env"]
        self.assertEqual(env[NAME], FAKE)
        for k in ("PYTHONPATH", "NODE_OPTIONS", "BASH_ENV", "OTHER_KEY"):
            self.assertNotIn(k, env)
        # the Agent's view: every printed form masked, ordinary lines kept
        for r in (r1, r2):
            self.assertIn("plain line stays", r["stdout"])
            self.assertEqual(r["stdout"].count(f"‹secret:{NAME}›"), 10, r["stdout"])   # b64url == b64 for this value
            self.assertIn(f"err ‹secret:{NAME}›", r["stderr"])
            self.assertIn("other ‹secret:OTHER_KEY›", r["stdout"])
            self.assert_no_value(json.dumps(r, ensure_ascii=False), "result")
        rows = secret_run.items(self.host)
        self.assertEqual([(i["kind"], i["target"], i["actions"], i["state"], i["uses"]) for i in rows],
                         [("secret", "tts.py", [NAME], "live", 2)])
        from agentj import automation_grant
        self.assertIn(rows[0], automation_grant.items(self.host))
        for path, text in self.all_state_text():
            self.assert_no_value(text, path)
        log = (self.root / "state" / "host.log").read_text()
        self.assertIn('"secret_run"', log)

    async def test_first_use_needs_owner_ingress_and_group_turns_never(self):
        self.ingress.stop()
        with mock.patch("agentj.application_ingress.allowed", return_value=False), \
                mock.patch("agentj.provenance.unattended_turn", return_value="scheduled_task"):
            r = await self.run_()
        self.ingress.start()
        self.assertEqual((r["status"], r["error"]), ("refused", "application_ingress_unverified"))
        with mock.patch("agentj.plaza_perms.turn_gate", return_value={"gated": True, "why": "group_source"}):
            r = await self.run_()
        self.assertEqual((r["status"], r["error"]), ("refused", "group_source"))
        self.assertEqual(self.asks, [])

    async def test_script_or_sibling_change_needs_a_new_card(self):
        self.assertEqual((await self.run_())["card"], True)
        self.assertEqual((await self.run_())["card"], False)
        self.script.write_text(SCRIPT + "#\n")                        # one byte more
        r = await self.run_()
        self.assertEqual((r["status"], r["card"]), ("completed", True))
        self.assertEqual(len(self.asks), 2)
        (self.x / "helper.py").write_text("X = 2\n")                  # a helper beside it
        r = await self.run_()
        self.assertEqual((r["status"], r["card"]), ("completed", True))
        self.assertEqual(len(self.asks), 3)
        self.assertEqual((await self.run_())["card"], False)
        self.assertEqual(len([i for i in secret_run.items(self.host) if i["state"] == "live"]), 1)   # older ones replaced
        # a venv-style interpreter link is bound as a path (not resolved for running); re-pointing it is a new card
        venv = self.x / ".venv" / "bin"
        venv.mkdir(parents=True)
        (venv / "python").symlink_to(shutil.which("python3"))
        self.assertEqual((await self.run_(".venv/bin/python", "tts.py"))["card"], True)
        self.assertEqual((await self.run_(".venv/bin/python", "tts.py"))["card"], False)
        (venv / "python").unlink()
        (venv / "python").symlink_to(os.path.realpath(sys.executable))
        r = await self.run_(".venv/bin/python", "tts.py")
        self.assertEqual((r["status"], r["card"], len(self.asks)), ("completed", True, 5), r)

    async def test_revoke_from_cli_and_phone_stops_reuse_at_once(self):
        from agentj import automation_grant
        g = (await self.run_())["grant"]
        q = await secret_run.query(self.host, {"t": "secret_runs", "op": "revoke", "id": g})
        self.assertTrue(q["ok"], q)
        self.assertEqual(q["items"][0]["state"], "revoked")
        r = await self.run_()
        self.assertEqual((r["card"], len(self.asks)), (True, 2), "revoked → a card, not a silent run")
        await automation_grant.on_phone(self.host, self.session, "automation_grant_revoke", {"id": r["grant"]})
        self.assertIn(r["grant"], [i["id"] for i in secret_run.items(self.host) if i["state"] == "revoked"])
        r = await self.run_()
        self.assertEqual((r["card"], len(self.asks)), (True, 3))
        self.assertFalse((await secret_run.query(self.host, {"op": "revoke", "id": "sr-" + "0" * 24}))["ok"])

    async def test_unpaired_signer_makes_the_grant_stale(self):
        g = (await self.run_())["grant"]
        self.st.remove_device(self.phone.did)
        self.assertEqual([i["state"] for i in secret_run.items(self.host) if i["id"] == g], ["stale"])
        r = await self.run_()
        self.assertEqual(r["status"], "refused", r)                  # a new card went out; nobody can approve it
        self.assertEqual(len(self.asks), 2)

    async def test_refused_without_card(self):
        from agentj import fence
        os.symlink(self.script, self.x / "alias.py")
        b64 = base64.b64encode(FAKE.encode()).decode()
        cases = [(("python3", "-c", "print(1)"), {}, "inline_code_refused"),
                 (("python3", "-m", "json.tool"), {}, "inline_code_refused"),
                 (("node", "-e", "1"), {}, "inline_code_refused"),
                 (("/usr/bin/env",), {}, "script_in_system_dir"),
                 (("python3", str(self.x / "alias.py")), {}, "script_symlink"),
                 (("python3", str(self.script), "--key", FAKE), {}, "secret_in_argv"),
                 (("python3", str(self.script), "--k=" + b64), {}, "secret_in_argv"),
                 (("python3", str(self.script), OTHER), {}, "secret_in_argv"),          # any stored key, not only the asked one
                 (("python3", str(self.script)), {"names": ["NOT_SAVED"]}, "secret_missing"),
                 (("python3", str(self.script)), {"env": {NAME: DECOY}}, "bad_request")]
        for argv, extra, want in cases:
            with self.subTest(want=want, argv=argv[:2]):
                r = await self.run_(*argv, **extra)
                self.assertEqual((r["status"], r["error"], r["started"]), ("refused", want, False), r)
        with mock.patch.object(fence, "SHARED_PROC", [True]):
            r = await self.run_()
        self.assertEqual(r["error"], "shared_proc_exposes_env")
        self.assertEqual(self.asks, [], "no card for any refused shape")
        self.assertFalse((self.x / "env-seen.json").exists())
        for path, text in self.all_state_text():
            self.assert_no_value(text, path)

    async def test_short_secret_refused(self):
        (self.x / ".env.tts").write_text(f"{NAME}=short7x\n")
        r = await self.run_()
        self.assertEqual((r["error"], r.get("detail")), ("secret_too_short_to_mask", NAME))
        self.assertEqual(self.asks, [])

    async def test_exit_code_and_stop_everything(self):
        (self.x / "mode").write_text("exit3")
        r = await self.run_()
        self.assertEqual((r["status"], r["exit_code"], r["ok"]), ("completed", 3, False))
        (self.x / "mode").write_text("sleep")
        task = asyncio.ensure_future(self.run_())
        for _ in range(500):
            await asyncio.sleep(.02)
            if secret_run._rt(self.host)["procs"]:
                break
        self.assertEqual(await secret_run.stop_all(self.host, "estop"), 1)
        r = await asyncio.wait_for(task, 20)
        self.assertEqual((r["status"], r["why"]), ("stopped", "estop"), r)
        self.assert_no_value(json.dumps(r, ensure_ascii=False))

    def test_serve_stops_children_with_everything_else(self):
        import inspect
        from agentj import serve
        self.assertIn('secret_run.stop_all(self, "estop")', inspect.getsource(serve.Host.do_estop))
        self.assertIn('secret_run.stop_all(self, "serve_stop")', inspect.getsource(serve.Host._run))


class Review(Base):
    """Security review r1 (M2–M5, L1, L2, L4, L5)."""
    async def test_scheduled_task_reuse_needs_a_process_of_that_run(self):
        with self.task_turn() as pid:
            r = await self.run_(peer=pid)
        self.assertEqual((r["status"], r["error"]), ("refused", "application_ingress_unverified"))   # first use: never
        g = (await self.run_())["grant"]
        with self.task_turn() as pid:
            for other in (os.getpid(), None):                        # a process outside the run, or no peer at all
                r = await self.run_(peer=other)
                self.assertEqual((r["status"], r["error"], r["started"]), ("refused", "application_ingress_unverified", False))
            r = await self.run_(peer=pid)
        self.assertEqual((r["status"], r["card"], r["grant"]), ("completed", False, g), r)
        self.assertEqual(len(self.asks), 1)

    async def test_subfolder_code_and_native_modules_need_a_new_card(self):
        self.assertTrue((await self.run_())["card"])
        (self.x / "out.wav").write_bytes(b"RIFF0000")
        (self.x / "result.json").write_text("{}")
        self.assertFalse((await self.run_())["card"])                # data the script writes: no card
        (self.x / "_speedups.so").write_bytes(b"\x7fELF")
        r = await self.run_()
        self.assertEqual((r["status"], r["card"]), ("completed", True), r)
        env = self.seen_env()["env"]
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertFalse(os.path.exists(env["PYTHONPYCACHEPREFIX"]))  # a private empty folder per run, removed after
        (self.x / "json").mkdir()
        (self.x / "json" / "__init__.py").write_text("raise SystemExit(9)\n")     # shadows the standard library's json
        r = await self.run_()
        self.assertEqual((r["card"], r["exit_code"], len(self.asks)), (True, 9, 3), r)

    async def test_shared_proc_is_checked_again_right_before_spawn(self):
        from agentj import fence
        await self.run_()
        (self.x / "env-seen.json").unlink()
        real, n = secret_run.fence_prefix, []

        def opens(host, cwd):
            n.append(1)
            fence.SHARED_PROC[0] = len(n) >= 2
            return real(host, cwd)
        with mock.patch.object(fence, "SHARED_PROC", [False]), mock.patch.object(secret_run, "fence_prefix", opens):
            r = await self.run_()
        self.assertEqual((r["error"], r["started"]), ("shared_proc_exposes_env", False), r)
        self.assertFalse((self.x / "env-seen.json").exists())

    async def test_stop_everything_while_starting_stops_the_child(self):
        await self.run_()
        (self.x / "mode").write_text("sleep")
        real, up = asyncio.create_subprocess_exec, []

        async def spawn(*a, **k):
            p = await real(*a, **k)
            up.append(p)
            return p
        with mock.patch.object(self.host, "stopped", lambda: bool(up)), \
                mock.patch.object(secret_run.asyncio, "create_subprocess_exec", spawn):
            r = await asyncio.wait_for(self.run_(), 20)
        self.assertEqual((r["status"], r["why"], r["seconds"] < 15), ("stopped", "estop", True), r)

    async def test_forged_grant_row_for_another_script_is_stale(self):
        from agentj import approvals, diskq
        other = self.x / "sub"
        other.mkdir()
        for full in (False, True):
            g, evil = (await self.run_())["grant"], str(other / f"evil{full}.py")
            Path(evil).write_text("print(1)\n")
            core, _ = secret_run.core_of(secret_run.check(self.st, self.req("python3", evil, cwd=other)))
            d = secret_run.load(self.st)
            row = next(r for r in d["grants"] if r["id"] == g)       # the real approval's rid / device, another core
            row.update(core=core, core_sha256=secret_run.core_sha(core), revoked=False)
            if full:
                row["input"] = {**row["input"], "core_sha256": row["core_sha256"]}
                row["input_sha256"] = approvals.input_digest(row["input"])
            secret_run.save(self.st, d)
            await diskq.aflush()
            self.assertEqual([i["state"] for i in secret_run.items(self.host) if i["id"] == g], ["stale"])
            r = await self.run_("python3", evil, cwd=other)
            self.assertTrue(r["card"], r)
        self.assertEqual(len(self.asks), 4)

    async def test_secret_split_across_stdout_and_stderr_is_withheld(self):
        (self.x / "split.py").write_text("import os, sys\nv = os.environ['TTS_API_KEY']\nprint('ok line')\n"
                                         "sys.stdout.write(v[:12]); sys.stdout.flush(); sys.stderr.write(v[12:])\n")
        r = await self.run_("python3", str(self.x / "split.py"))
        self.assertEqual((r["status"], r["stdout"], r["stderr"]), ("completed", secret_run.WITHHELD, secret_run.WITHHELD))
        self.assertIn("plain line stays", (await self.run_())["stdout"])      # whole values in one stream: masked, not withheld


class ReviewR2(Base):
    """Security review r2."""
    async def test_denied_record_cannot_back_a_grant_row(self):
        from agentj import approvals, diskq
        self.allow = False
        self.assertEqual((await self.run_())["status"], "refused")
        deny = [r for r in approvals.read_log(self.st) if r.get("tool") == secret_run.TOOL][-1]
        self.assertEqual((deny["decision"], approvals.check_record(self.st, deny)), ("deny", "ok"))
        self.allow = True
        g = (await self.run_())["grant"]
        d = secret_run.load(self.st)
        row = next(r for r in d["grants"] if r["id"] == g)
        self.assertEqual(row["input_sha256"], deny["input_sha256"])  # same card, signed «deny» by the same device
        row["rid"] = deny["id"]
        secret_run.save(self.st, d)
        await diskq.aflush()
        self.assertEqual([i["state"] for i in secret_run.items(self.host) if i["id"] == g], ["stale"])
        self.assertTrue((await self.run_())["card"])

    async def test_pyc_prefix_is_a_hidden_state_path_and_no_temp_folder(self):
        tmp = tempfile.gettempdir()
        before = set(os.listdir(tmp))
        self.assertEqual((await self.run_())["status"], "completed")
        env = self.seen_env()["env"]
        self.assertEqual(env["PYTHONPYCACHEPREFIX"], str(self.root / "state" / "no-pycache"))
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertFalse(os.path.exists(env["PYTHONPYCACHEPREFIX"]))
        self.assertEqual({n for n in set(os.listdir(tmp)) - before if n.startswith("aj-sr-pyc")}, set())

    async def test_secret_rows_survive_a_hundred_other_grants(self):
        from agentj import automation_grant as AG
        g = (await self.run_())["grant"]
        core = {"target": {"kind": "task", "id": "t"}, "name": "t", "actions": ["send"], "to": [], "domains": [],
                "expires": None, "max_uses": None, "created": 2_000_000_000}
        data = {"grants": {f"ag-{i:03d}": {"core": dict(core), "uses": 0} for i in range(101)}}
        with mock.patch.object(AG, "load", return_value=data), mock.patch.object(AG, "core_ok", return_value=True), \
                mock.patch.object(AG, "why", return_value=None), mock.patch.object(AG, "current_digest", return_value="x"):
            rows = AG.items(self.host)
        self.assertEqual(len(rows), 100)                              # the phone keeps the first 100 (pkassist.js)
        self.assertEqual(rows[0]["id"], g)


LINUX_READ = ("import sys\nm = sys.stdin.read().encode()\ntry:\n    d = open('/proc/%s/environ' % sys.argv[1], 'rb').read()\n"
              "except OSError:\n    d = b''\nprint('seen' if m in d else 'unseen')")


class MacEnvProbe(Base):
    """M3: the macOS self-check, run here with a /proc reader in place of KERN_PROCARGS2 (the logic is the same)."""
    def reader(self, calls):
        real = secret_run.read_other                                   # taken before the patch replaces it

        def read(prefix, pid, marker):
            calls.append(pid)
            if not prefix:                                    # r2: the holder is the real child's kind, not /bin/sh
                self.assertEqual(os.path.realpath(f"/proc/{pid}/exe"), os.path.realpath(sys.executable))
            self.assertNotIn(marker, Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace"))   # env only
            return real(prefix, pid, marker, LINUX_READ)
        return read

    async def test_readable_environment_refuses_and_is_checked_once_per_serve(self):
        calls = []
        with mock.patch.object(secret_run, "_mac", return_value=True), mock.patch.object(secret_run, "read_other",
                                                                                      self.reader(calls)):
            rs = [await self.run_(), await self.run_()]                # isolation off: same user, /proc readable
        for r in rs:
            self.assertEqual((r["status"], r["error"], r["started"]), ("refused", "env_visible_confirmed", False))
        self.assertEqual((len(calls), self.asks), (1, []))

    async def test_unclear_reprobes_without_reading_keys_or_sending_a_card(self):
        cache = secret_run._rt(self.host)
        with mock.patch.object(secret_run, "_mac", return_value=True), \
                mock.patch.object(secret_run, "read_other", side_effect=[None, False, True]) as reader:
            with mock.patch.object(secret_run, "read_values") as values, mock.patch.object(secret_run, "stored_values") as stored:
                r = await self.run_()
                values.assert_not_called()
                stored.assert_not_called()
            self.assertEqual((r["error"], r["started"], r["_events"], self.asks), ("probe_unclear", False, [], []))
            self.assertNotIn(("env_probe", False), cache)
            self.assertEqual(reader.call_count, 1)
            self.assertEqual((await self.run_())["status"], "completed")
            self.assertEqual(len(self.asks), 1)
            self.assertTrue(self.asks[0][2]["require_passkey"])
            self.assertNotIn(("env_probe", False), cache)
            # A prior grant and a previous hidden result cannot override new exposure.
            with mock.patch.object(secret_run, "read_values") as values:
                for _ in range(2):
                    self.assertEqual((await self.run_())["error"], "env_visible_confirmed")
                values.assert_not_called()
            self.assertIs(cache[("env_probe", False)], True)
            self.assertEqual(reader.call_count, 3)
            self.assertEqual(len(self.asks), 1)

    async def test_exposure_confirmed_during_approval_prevents_launch(self):
        ask = self.host.ask

        async def concurrent(*args, **kwargs):
            secret_run._rt(self.host)[("env_probe", False)] = True
            return await ask(*args, **kwargs)

        with mock.patch.object(self.host, "ask", concurrent), mock.patch.object(secret_run, "_mac", return_value=True), \
                mock.patch.object(secret_run, "read_other", return_value=False), mock.patch.object(secret_run, "_run") as run:
            r = await self.run_()
            self.assertEqual((r["error"], r["card"], r["started"]), ("env_visible_confirmed", True, False))
            self.assertIn("agentj secret run --name", r["hint"])
            self.assertNotIn("未读取", r["hint"])
            run.assert_not_called()

    async def test_exposure_confirmed_while_counting_use_prevents_launch(self):
        use = secret_run.use

        def concurrent(st, gid):
            allowed = use(st, gid)
            secret_run._rt(self.host)[("env_probe", False)] = True
            return allowed

        with mock.patch.object(secret_run, "use", concurrent), mock.patch.object(secret_run, "_mac", return_value=True), \
                mock.patch.object(secret_run, "read_other", return_value=False), mock.patch.object(secret_run, "_run") as run:
            r = await self.run_()
            self.assertEqual(run.call_count, 0)
            self.assertEqual((r["error"], r["started"]), ("env_visible_confirmed", False))

    async def test_concurrent_exposure_before_read_beats_negative_result(self):
        def concurrent(host, cwd):
            secret_run._rt(host)[("env_probe", False)] = True
            return False

        with mock.patch.object(secret_run, "_mac", return_value=True), \
                mock.patch.object(secret_run, "env_visible", concurrent), mock.patch.object(secret_run, "read_values") as keys:
            r = await self.run_()
            keys.assert_not_called()
            self.assertEqual((r["error"], self.asks), ("env_visible_confirmed", []))

    async def test_failed_isolation_and_partial_ready_never_read(self):
        with mock.patch.object(secret_run, "_mac", return_value=True), \
                mock.patch.object(secret_run, "read_other") as reader, mock.patch.object(secret_run, "read_values") as values:
            with mock.patch.object(secret_run, "fence_prefix", side_effect=secret_run.Refused("isolation_unavailable")):
                self.assertEqual((await self.run_())["error"], "probe_unclear")
            with mock.patch.object(secret_run, "HOLDER", "import time;print('r',end='',flush=True);time.sleep(5)"):
                r = await asyncio.wait_for(self.run_(), 3)
                self.assertEqual(r["error"], "probe_unclear")
            reader.assert_not_called()
            values.assert_not_called()
            self.assertEqual(self.asks, [])
            self.assertNotIn(("env_probe", False), secret_run._rt(self.host))

    def test_sysctl_error_empty_and_nonzero_are_not_hidden(self):
        # Run the actual reader code in an isolated interpreter with a synthetic libc.
        for rc, data, want in ((-1, secret_run.HOLDER.encode(), None), (0, b"", None),
                               (0, secret_run.HOLDER.encode(), False), (0, b"synthetic-marker", True)):
            fake = ("import ctypes, ctypes.util\n"
                    "class Lib:\n"
                    "    def sysctl(self, mib, size, buf, *args):\n"
                    f"        buf.value = {data!r}\n        return {rc}\n"
                    "ctypes.util.find_library = lambda name: None\nctypes.CDLL = lambda name: Lib()\n")
            self.assertIs(secret_run.read_other([], 0, "synthetic-marker", fake + secret_run.MAC_READ), want)
        for code in ("print('unseen');raise SystemExit(1)", "print('other')"):
            self.assertIsNone(secret_run.read_other([], 0, "synthetic-marker", code))

    async def test_unseen_runs_and_unclear_fails_closed(self):
        for answer, want in ((False, "completed"), (None, "refused")):
            secret_run._rt(self.host).pop(("env_probe", False), None)
            with mock.patch.object(secret_run, "_mac", return_value=True), \
                    mock.patch.object(secret_run, "read_other", lambda *a, v=answer: v):
                r = await self.run_()
            self.assertEqual(r["status"], want, r)

    async def test_stuck_reader_or_holder_fails_closed_without_hanging(self):
        import time
        real = secret_run.read_other
        for patch in ({"read_other": lambda p, pid, m: real(p, pid, m, "import time\ntime.sleep(60)")},
                      {"HOLDER": "import time\ntime.sleep(60)"}):
            secret_run._rt(self.host).pop(("env_probe", False), None)
            began = time.monotonic()
            with mock.patch.object(secret_run, "_mac", return_value=True), mock.patch.object(secret_run, "PROBE_WAIT", 1), \
                    mock.patch.multiple(secret_run, **patch):
                r = await self.run_()
            self.assertEqual((r["status"], r["error"]), ("refused", "probe_unclear"), patch)
            self.assertLess(time.monotonic() - began, 15)
        self.assertEqual(self.asks, [])

    async def test_two_fenced_instances_do_not_see_each_others_environment(self):
        from agentj import fence
        if sys.platform != "linux" or fence.problem(self.st, str(self.home / "work")):
            self.skipTest("bubblewrap isolation does not start here (no bwrap / user namespaces)")
        self.host.agent_cfg["fence"] = True
        calls = []
        with mock.patch.object(secret_run, "read_other", self.reader(calls)):
            self.assertFalse(await asyncio.to_thread(secret_run.env_visible, self.host, str(self.x)))
        self.assertEqual(len(calls), 1)


class FencedRun(Base):
    async def test_child_runs_in_the_agents_isolation(self):
        from agentj import fence
        if sys.platform != "linux" or fence.problem(self.st, str(self.home / "work")):
            self.skipTest("bubblewrap isolation does not start here (no bwrap / user namespaces)")
        self.host.agent_cfg["fence"] = True
        sub = self.x / "sub"
        sub.mkdir()
        (self.x / "env-seen.json").write_text("{}")   # 0319 S1: the run uses a read-only copy; files beside it must exist
        r = await self.run_("python3", str(self.script), cwd=sub)
        self.assertEqual((r["status"], r["exit_code"]), ("completed", 0), r)
        seen = self.seen_env()
        self.assertEqual((seen["env"].get(fence.FENCED_ENV), seen["env"][NAME], seen["cwd"]), ("1", FAKE, str(sub)))
        self.assertIn(f"‹secret:{NAME}›", r["stdout"])

    async def test_one_fenced_process_cannot_read_anothers_environment(self):
        from agentj import fence
        if sys.platform != "linux" or fence.problem(self.st, str(self.home / "work")):
            self.skipTest("bubblewrap isolation does not start here (no bwrap / user namespaces)")
        py = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
        scan = ("import glob,sys\nn=0\nfor p in glob.glob('/proc/[0-9]*/environ'):\n try:\n  n+=sys.argv[1].encode() in "
                "open(p,'rb').read()\n except OSError:\n  pass\nprint(n)")
        env = secret_run.child_env({NAME: FAKE})
        holder = subprocess.Popen([*fence.fence_argv(self.st, str(self.home / "work")), py, "-c", "import time; time.sleep(30)"],
                                  env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        await asyncio.sleep(1)
        # the needle goes reversed in argv, so the scanner's own command line never matches
        scan_env = {"PATH": "/usr/bin:/bin", "HOME": str(self.home)}
        fenced = subprocess.run([*fence.fence_argv(self.st, str(self.home / "work")), py, "-c",
                                 scan.replace("sys.argv[1]", "sys.argv[1][::-1]"), FAKE[::-1]],
                                env=scan_env, capture_output=True, text=True, timeout=30)
        plain = subprocess.run([py, "-c", scan.replace("sys.argv[1]", "sys.argv[1][::-1]"), FAKE[::-1]],
                               env=scan_env, capture_output=True, text=True, timeout=30)
        self.assertEqual(fenced.stdout.strip(), "0", fenced.stderr)
        self.assertGreaterEqual(int(plain.stdout.strip()), 1, "control: the same scan outside the fence sees it")


class CliJourney(Base):
    """The real CLI process → the real elevate socket handler (Elevator.on_client) → handle → masked output."""
    async def cli(self, *args):
        sock = self.root / "e.sock"
        if not sock.exists():
            self.server = await asyncio.start_unix_server(self.host.elevate.on_client, path=str(sock))
            self.addAsyncCleanup(self._close)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AGENTJ_", "PYTHON"))}
        env.update(AGENTJ_STATE_DIR=str(self.root / "state"), AGENTJ_TEST="1", AGENTJ_FENCED="1",
                   AGENTJ_ELEVATE_SOCK=str(sock), PYTHONPATH=str(HOST), AGENTJ_SKILL_LINK="off", AGENTJ_HARNESS_PREPARE="off")
        env[NAME] = DECOY                                   # the CLI's own environment never reaches the child
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "agentj.cli", "secret", *args, env=env,
                                                    cwd=str(self.x), stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 60)
        return proc.returncode, out.decode(), err.decode()

    async def _close(self):
        self.server.close()
        await self.server.wait_closed()

    async def test_mac_refusal_before_card_reaches_phone_cli_and_json(self):
        with mock.patch.object(secret_run, "_mac", return_value=True), mock.patch.object(secret_run, "read_values") as keys:
            for seen, reason, lang, word in ((None, "probe_unclear", "zh", "重试"),
                                              (True, "env_visible_confirmed", "en", "Another process")):
                self.host.lang = lang
                with mock.patch.object(secret_run, "read_other", return_value=seen):
                    for as_json in (False, True):
                        self.sent.clear()
                        rc, out, err = await self.cli("run", "--name", NAME, *(["--json"] if as_json else []),
                                                      "--", "python3", "tts.py")
                        self.assertEqual(rc, 2, err)
                        self.assertIn(word, json.dumps(self.sent, ensure_ascii=False))
                        if as_json:
                            r = json.loads(out)
                            self.assertEqual((r["status"], r["error"], r["started"]), ("refused", reason, False))
                            hint = r["hint"]
                        else:
                            self.assertIn("card=no", err)
                            self.assertIn(reason, err)
                            self.assertEqual(out, "")
                            hint = err
                        self.assertIn(word, hint)
                        self.assertIn("agentj secret run --name", hint)
                        self.assert_no_value(out + err + str(self.sent))
            keys.assert_not_called()
            self.assertEqual(self.asks, [])

    async def test_cli_gets_masked_output_and_the_childs_exit_code(self):
        (self.x / "mode").write_text("exit3")
        rc, out, err = await self.cli("run", "--name", NAME, "--", "python3", "tts.py", "--voice", "a")
        self.assertEqual(rc, 3, err)
        self.assertIn(f"raw ‹secret:{NAME}›", out)
        self.assertIn("SECRET_RUN: completed exit=3", err)
        self.assertIn("card=yes", err)
        for text in (out, err):
            self.assert_no_value(text)
        self.assertEqual(self.seen_env()["env"][NAME], FAKE)
        self.assertNotIn(DECOY, json.dumps(self.seen_env()))
        self.assertEqual(self.seen_env()["argv"][1:], ["--voice", "a"])
        (self.x / "mode").write_text("")
        rc, out, err = await self.cli("run", "--name", NAME, "--json", "--", "python3", "tts.py", "--voice", "a")   # 0319 R2-D: same argv
        res = json.loads(out)
        self.assertEqual((rc, res["status"], res["card"]), (0, "completed", False), err)
        self.assertEqual(len(self.asks), 1)
        rc, out, _ = await self.cli("runs", "--json")
        self.assertEqual([(i["target"], i["state"]) for i in json.loads(out)["items"]], [("tts.py", "live")])
        rc, out, _ = await self.cli("runs", "--revoke", res["grant"])
        self.assertEqual((rc, json.loads(out)["ok"]), (0, True))
        rc, _, err = await self.cli("run", "--name", NAME, "--", "python3", "-c", "print(1)")
        self.assertEqual(rc, 2)
        self.assertIn("inline_code_refused", err)
        self.assertEqual(len(self.asks), 1)


class Guards(unittest.TestCase):
    """The credential guard still refuses the customer's workaround (no loosening); its words now name the way."""
    def test_guard_unchanged_and_hints_name_the_new_entry(self):
        from agentj import approval_offlist, policy_registry, uv_list
        base = os.environ.get("TEST_TMP") or os.path.expanduser("~/.cache/tmp-0313sr")
        os.makedirs(base, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as h, mock.patch.dict(os.environ, HOME=h):
            os.makedirs(os.path.join(h, "x"))
            for cmd in ("source ~/x/.env.tts && python3 tts.py", "python3 tts.py --env-file ~/x/.env.tts",
                        "cat ~/x/.env.tts"):
                with self.subTest(cmd=cmd):
                    self.assertEqual(approval_offlist.sensitive(None, "Bash", {"command": cmd}, os.path.join(h, "x")),
                                     "credential")
        for text in (uv_list.CREDENTIAL_READ_HINT, *approval_offlist._REFUSALS["credential"], uv_list.SECRET_RUN_HINT):
            self.assertIn("agentj secret run --name", text)
        self.assertIn("agentj secret run", uv_list.COMMANDS)
        self.assertTrue(uv_list.required("agentj secret run", {}))
        bash = {"command": "agentj secret run --name TTS_API_KEY -- python3 tts.py"}
        self.assertNotEqual(policy_registry.main_requirement("Bash", bash), "uv")     # the executor owns its card
        self.assertEqual(policy_registry.main_requirement("Bash", {"command": "agentj secret runs --revoke sr-1"}), "allow")


if __name__ == "__main__":
    unittest.main()
