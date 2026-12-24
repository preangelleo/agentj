"""vr-cloud-speech-fallback-1224: `agentj config` from inside a harness sandbox that keeps the host's state read-only.

The child process below carries an audit hook that answers EPERM to every write in the state and config folders, the way
macOS Seatbelt does ("[Errno 1] Operation not permitted" on preferences.lock). A real Host answers on control.sock.
"""
import _hermetic  # noqa: F401
import asyncio
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentj import browser, config_migrations, isolation, preferences as p, session_choice, voice_engines
from agentj.state import State

HOST = str(Path(p.__file__).parents[1])
ROUTE = {"type": "http", "url": "http://127.0.0.1:9/speak"}
SANDBOX = r"""
import errno, json, os, sys
sys.path.insert(0, sys.argv[1])
walls, deny_socket, module, argv = json.loads(sys.argv[2]), sys.argv[3] == "1", sys.argv[4], json.loads(sys.argv[5])
import importlib
run = importlib.import_module("agentj." + module).command
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
def wall(event, args):
    if event == "socket.connect" and deny_socket:
        raise PermissionError(errno.EPERM, "Operation not permitted")
    if event == "open":
        if not isinstance(args[2], int) or not args[2] & WRITE:
            return
    elif event not in ("os.chmod", "os.rename", "os.remove"):
        return
    path = args[0]
    if isinstance(path, (str, bytes, os.PathLike)) and os.path.abspath(os.fsdecode(path)).startswith(tuple(walls)):
        raise PermissionError(errno.EPERM, "Operation not permitted", os.fsdecode(path))
sys.addaudithook(wall)
sys.exit(run(argv))
"""


@contextlib.contextmanager
def no_lock(code=1):
    """In-process form: this thread (the command) cannot open preferences.lock; the host's own thread still can."""
    real, me = os.open, threading.get_ident()

    def deny(path, *a, **k):
        if threading.get_ident() == me and os.fspath(path).endswith("preferences.lock"):
            raise OSError(code, os.strerror(code), str(path))
        return real(path, *a, **k)
    with patch("os.open", deny):
        yield


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        t = tempfile.TemporaryDirectory(prefix="vr1224-", dir="/tmp")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        env = patch.dict(os.environ, {"HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / ".config"),
                                      "AGENTJ_STATE_DIR": str(self.root / "s")})
        env.start()
        self.addCleanup(env.stop)
        self.st = State()
        self.st.init()
        p.ensure()
        self.host = self.server = None

    async def serve(self):
        from agentj.serve import Host
        self.host = Host(self.st, read_stdin=False)
        self.host.ask = AsyncMock(return_value={"behavior": "deny"})
        self.server = await asyncio.start_unix_server(self.host.on_ctl, str(self.st.sock_path))

    async def asyncTearDown(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()

    async def agent(self, *argv, module="preferences", deny_socket=False):
        walls = [str(self.st.root), str(p.path().parent)]
        env = {**os.environ, "CODEX_SANDBOX": "seatbelt"}
        c = await asyncio.create_subprocess_exec(sys.executable, "-c", SANDBOX, HOST, json.dumps(walls),
                                                 "1" if deny_socket else "0", module, json.dumps(argv), env=env,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(c.communicate(), 60)
        self.assertEqual(err.decode(), "")
        return c.returncode, json.loads(out)

    def stored(self, key):
        return p.get(p.read()[1], key)


class SandboxedConfig(Base):
    async def test_custom_speech_is_written_by_the_running_host(self):
        await self.serve()
        code, out = await self.agent("set", "voice.tts.custom", json.dumps(ROUTE), "--json-value")
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertEqual(out["new"], ROUTE)
        self.assertEqual(self.stored("voice.tts.custom"), ROUTE)
        self.assertEqual(p.get(self.host.preferences, "voice.tts.custom"), ROUTE)
        self.host.ask.assert_not_awaited()

    async def dry_run(self, value):
        return await self.agent("set", "voice.tts.custom", json.dumps(value), "--json-value", "--dry-run")

    async def test_dry_run_only_validates(self):
        """The owner's own turn hit PermissionError here too: a dry run takes no lock and needs no host."""
        before, files = p.path().read_bytes(), sorted(self.st.root.rglob("*"))
        for running in (False, True):
            if running:
                await self.serve()
            code, out = await self.dry_run(ROUTE)
            self.assertEqual((code, out["ok"], out["applied"], out["new"]), (0, True, False, ROUTE), out)
            code, out = await self.dry_run({**ROUTE, "timeout": 999})
            self.assertEqual((code, out["ok"], out["key"]), (1, False, "voice.tts.custom"), out)
            if not running:
                self.assertEqual(sorted(self.st.root.rglob("*")), files)
        self.assertEqual(p.path().read_bytes(), before)
        self.assertEqual(p.get(self.host.preferences, "voice.tts.custom"), {})
        self.host.ask.assert_not_awaited()

    async def test_dry_run_does_not_wait_for_a_writer(self):
        fd = os.open(self.st.root / "preferences.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        code, out = await asyncio.wait_for(self.dry_run(ROUTE), 20)
        self.assertEqual((code, out["ok"]), (0, True), out)

    async def test_invalid_config_is_still_refused(self):
        await self.serve()
        before = p.path().read_bytes()
        code, out = await self.agent("set", "voice.tts.custom", json.dumps({**ROUTE, "timeout": 999}), "--json-value")
        self.assertEqual((code, out["ok"], out["key"]), (1, False, "voice.tts.custom"), out)
        # The same bad text handed to the host directly: its own validation refuses it too.
        r, w = await asyncio.open_unix_connection(str(self.st.sock_path))
        raw = p.read()[0]
        w.write((json.dumps({"cmd": "config_apply", "raw": raw.rstrip()[:-1] + ",voice:{tts:{custom:{type:'x'}}}}",
                             "base": p.digest(raw)}) + "\n").encode())
        await w.drain()
        self.assertFalse(json.loads(await r.readline())["ok"])
        w.close()
        await w.wait_closed()
        self.assertEqual(p.path().read_bytes(), before)

    async def test_security_key_keeps_the_existing_phone_card(self):
        await self.serve()
        code, out = await self.agent("set", "agent.allow_docker", "true")
        self.assertEqual((code, out["ok"]), (3, False), out)
        await asyncio.sleep(.1)
        self.host.ask.assert_awaited_once()
        self.assertFalse(p.get(self.host.preferences, "agent.allow_docker"))

    async def test_host_not_running_says_what_to_do(self):
        before = p.path().read_bytes()
        code, out = await self.agent("set", "voice.tts.custom", json.dumps(ROUTE), "--json-value")
        self.assertEqual((code, out["ok"]), (3, False), out)
        for words in ("preferences.lock", "agentj service start", "没有写入", "Nothing was written"):
            self.assertIn(words, out["error"])
        self.assertEqual(p.path().read_bytes(), before)

    async def test_sandbox_that_also_blocks_the_channel_says_so(self):
        await self.serve()
        code, out = await self.agent("set", "appearance.theme", "dark", deny_socket=True)
        self.assertEqual((code, out["ok"]), (3, False), out)
        for words in ("preferences.lock", "control.sock", "沙箱"):
            self.assertIn(words, out["error"])
        self.assertNotIn("agentj service start", out["error"])

    async def test_voice_command_takes_the_same_way(self):
        await self.serve()
        code, out = await self.agent("set", "--rate", "1.2", "--json", module="voice_engines")
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertEqual(self.stored("voice.tts.rate"), 1.2)


class HostSide(Base):
    async def ctl(self, req):
        r, w = await asyncio.open_unix_connection(str(self.st.sock_path))
        w.write((json.dumps(req) + "\n").encode())
        await w.drain()
        out = json.loads(await asyncio.wait_for(r.readline(), 20))
        w.close()
        await w.wait_closed()
        return out

    async def test_a_change_made_meanwhile_is_never_overwritten(self):
        await self.serve()
        old = p.read()[0]
        stale = p.edit(old, "appearance.theme", "dark")
        self.assertTrue((await self.ctl({"cmd": "config_apply", "raw": p.edit(old, "voice.tts.rate", 1.3)}))["ok"])
        for base in (p.digest(old), "x", 7):
            out = await self.ctl({"cmd": "config_apply", "raw": stale, "base": base})
            self.assertEqual((out["ok"], out["code"]), (False, "conflict"), out)
        self.assertEqual(self.stored("voice.tts.rate"), 1.3)
        self.assertIsNone(self.stored("appearance.theme"))

    async def test_the_host_holds_the_lock_for_a_caller_that_cannot(self):
        await self.serve()
        raw = p.read()[0]
        fd = os.open(self.st.root / "preferences.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            job = asyncio.ensure_future(self.ctl({"cmd": "config_apply", "raw": p.edit(raw, "appearance.theme", "dark"),
                                                  "base": p.digest(raw)}))
            await asyncio.sleep(.4)
            self.assertFalse(job.done())
            self.assertIsNone(self.stored("appearance.theme"))
        finally:
            os.close(fd)
        self.assertTrue((await job)["ok"])
        self.assertEqual(self.stored("appearance.theme"), "dark")


class OtherLockUsers(Base):
    """Every other place that opened preferences.lock by itself: a clear ConfigError, or the host's own write."""

    async def run_blocking(self, fn, code=1):
        def go():
            with no_lock(code):
                return fn()
        return await asyncio.to_thread(go)

    async def test_browser_switch_goes_through_the_host(self):
        await self.serve()
        for code in (1, 13, 30):                       # EPERM (Seatbelt), EACCES, EROFS (a read-only bind)
            value = code == 13
            out = await self.run_blocking(lambda: browser._set_pref(self.st, "browser.enabled", value), code)
            self.assertTrue(out["ok"], out)
            self.assertEqual(p.get(self.host.preferences, "browser.enabled"), value)

    async def test_notify_switch_goes_through_the_host(self):
        from agentj import cli
        await self.serve()                     # this process is the host itself, so its claim stands for the owner's terminal
        await self.run_blocking(lambda: cli._notify_switch(self.st, "nightly", True))
        self.assertEqual([r["id"] for r in p.get(self.host.preferences, "notify.automations")], ["nightly"])

    async def test_account_language_goes_through_the_host(self):
        """vr-0334-integ1-1224: `agentj report` inside a harness sandbox takes over the account's language like any other setting."""
        await self.serve()
        for lang, at in (("en", 9_000_000_001), ("zh", 9_000_000_002)):
            out = await self.run_blocking(lambda: p.set_language(self.st, lang, at))
            self.assertTrue(out["ok"], out)
            self.assertEqual((p.get(self.host.preferences, "appearance.language"), p.language_state(self.st)), (lang, (lang, at)))

    async def test_a_refused_session_pin_leaves_the_old_one_named(self):
        from agentj import shared_pin
        await self.serve()
        with patch.object(shared_pin, "forget_owner") as forget:
            with self.assertRaises(p.ConfigError):
                await self.run_blocking(lambda: session_choice.set_pin(self.st, "x" * 36))
            forget.assert_not_called()

    async def test_agent_setup_commands_refuse_clearly(self):
        await self.serve()
        for fn in (lambda: session_choice.set_mode(self.st, "shared"), lambda: session_choice.set_pin(self.st, "x" * 36),
                   lambda: isolation.legacy_flag(self.st), lambda: config_migrations.run(self.st)):
            with self.assertRaises(p.ConfigError) as stop:
                await self.run_blocking(fn)
            self.assertIn("preferences.lock", stop.exception.detail)
        self.host.ask.assert_not_awaited()

    async def test_voice_dry_run_needs_no_host(self):
        out = await self.run_blocking(lambda: voice_engines.write(self.st, {"voice.tts.rate": 1.1}, [], dry_run=True))
        self.assertTrue(out["dry_run"])

    async def test_other_file_errors_name_the_step(self):
        def run(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = p.command(list(argv))
            return code, json.loads(out.getvalue())
        code, out = run("validate", "--file", str(self.root / "missing.json5"))
        self.assertEqual((code, out["error"]), (1, "FileNotFoundError"))
        self.assertIn("missing.json5", out["detail"])
        self.assertNotIn(str(self.root), out["detail"])
        with patch.object(p, "commit_files", side_effect=PermissionError(1, "no", str(self.st.root / "config-history"))):
            code, out = run("set", "appearance.theme", "dark")
        self.assertEqual((code, out["error"]), (1, "PermissionError"))
        self.assertIn("config-history", out["detail"])


class SpokenScriptOnFailure(Base):
    """tts_end hands over the spoken script that already exists; it never starts a rewrite or a second synthesis."""

    async def read(self, why, spoken=True, **card):
        from agentj import serve, shared_tts, voice
        host = serve.Host.__new__(serve.Host)
        host.st = self.st
        host.st.is_allowed = lambda pub: True
        s = SimpleNamespace(cid="c", state="ready", pub=b"p")
        host.sessions, host.agent_cfg = {"c": s}, {}
        host.preferences = p.validate({"voice": {"tts": {"custom": ROUTE}}})
        host.hist = SimpleNamespace(get=lambda i: {"end": "done", "reply": {"text": "The long reply."}})
        host.send_app = AsyncMock(return_value=True)
        script = {"text": "Short.", "spoken": spoken}
        with patch.object(shared_tts, "reply_script", return_value=script) as rewrite, \
             patch.object(shared_tts, "custom_audio", side_effect=voice.SpeechError(why)) as audio:
            await host.on_tts(s, {"r": "A" * 22, "shared": True, "command": True, **(card or {"id": 1})})
        audio.assert_called_once()
        return host.send_app.await_args.args[1], rewrite.call_count, self.st.log_path.read_text()

    async def test_reply_failure_carries_the_script(self):
        end, rewrites, log = await self.read("custom_tts")
        self.assertEqual((end["ok"], end["why"], end["text"], rewrites), (False, "custom_tts", "Short.", 1))
        for private in ("Short.", "The long reply.", "127.0.0.1:9"):
            self.assertNotIn(private, log)

    async def test_no_script_no_text(self):
        self.assertNotIn("text", (await self.read("custom_tts", spoken=False))[0])
        self.assertNotIn("text", (await self.read("unsafe_text"))[0])
        end, rewrites, _ = await self.read("custom_tts", text="春眠不觉晓", card_kind="poem")
        self.assertEqual(("text" in end, rewrites), (False, 0))


if __name__ == "__main__":
    unittest.main()
