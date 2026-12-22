"""vr-cloud-model-switch-own-term-1222: the phone's model / effort switch when the shared Claude Code runs in Agent J's own
terminal, with or without Herdr on the computer. The terminal is a real pty; behind it stands the picker of
test_vr_claude56_1222 (what 2.1.337 and 2.1.354 answered). The real Claude Code is driven by live_own_terminal_1222.py."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import tty
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from agentj import claude_statusline, native_advisory, serve, shared, shared_menu, shared_pty, shared_modelswitch as ms, usage
from agentj.core import presets
from test_vr_claude56_1222 import O55, O56, S55, S56, Terminal

KEYS = {b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[C": "right", b"\x1b[D": "left"}


class OwnTerminal(Terminal):
    """The same Claude Code behind a pty: bytes in, whole frames out. `seen` is every byte it got, with the mode it was in."""

    def __init__(self, *a, version="2.1.354", **kw):
        super().__init__(*a, **kw)
        self.version, self.input, self.seen, self.sent = version, "", [], []
        self.status, self.dead, self.stuck, self.suggestion, self.after_esc, self.after_type = "idle", False, False, "", None, None
        self.lock = threading.RLock()
        self.master, self.slave = os.openpty(); tty.setraw(self.slave)
        self.thread = threading.Thread(target=self.read_keys, daemon=True); self.thread.start()

    def draw(self):
        with self.lock:
            if self.dead:
                return
            text = self.read(None, None)
            line = self.input or (f"\x1b[7m{self.suggestion[0]}\x1b[27m\x1b[2m{self.suggestion[1:]}\x1b[22m" if self.suggestion else "")
            if self.mode == "prompt":
                text = text[:text.rindex("❯\xa0") + 2] + line + "\n────\n"
            os.write(self.slave, ("\x1b[2J\x1b[H" + text.replace("\n", "\r\n")).encode())

    def read_keys(self):
        while True:
            try:
                data = os.read(self.slave, 4096)
            except OSError:
                return
            if data == b"\x00quit":
                return
            with self.lock:
                self.seen.append((self.mode, self.status, data))
                if self.mode == "prompt":
                    self.type(data.decode())
                else:
                    self.press(data)
                self.draw()

    def type(self, s):
        for c in s:
            if c == "\r":
                line, self.input = self.input, ""
                if line.startswith("/model"):
                    self.prompt(None, None, line)
                    if line != "/model" and self.after_type:
                        self.after_type()
                else:
                    self.sent.append(line)
            elif c == "\x7f":
                self.input = self.input[:-1]
            elif c != "\x1b":
                self.input += c

    def press(self, data):
        while data:
            key = KEYS.get(data[:3])
            data, key = (data[3:], key) if key else (data[1:], {b"\x1b": "esc", b"s": "s"}.get(data[:1]))
            if key and not (self.stuck and key in ("up", "down")):
                was = self.mode
                self.keys(None, None, key)
                if was == "picker" and self.mode == "prompt" and key == "esc" and self.after_esc:
                    self.after_esc()

    def die(self):
        with self.lock:
            self.dead, self.status = True, None
            os.close(self.slave)

    def close(self):
        if not self.dead:
            os.write(self.master, b"\x00quit"); self.thread.join(5); os.close(self.slave)
        os.close(self.master)


class Base(unittest.IsolatedAsyncioTestCase):
    HERDR = None                                # herdr_bin(): not installed

    async def asyncSetUp(self):
        import tempfile
        # ignore_cleanup_errors: a serve cut off in its start still has a thread that writes its last file
        t = tempfile.TemporaryDirectory(prefix="aj-own-", ignore_cleanup_errors=True); self.addCleanup(t.cleanup)
        self.root = Path(t.name); self.state = self.root / "st"; self.state.mkdir(mode=0o700)
        self.settings = self.root / "claude" / "settings.json"; self.settings.parent.mkdir()
        self.herdr = []
        self.patch(patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.settings.parent)}))
        self.patch(patch.object(ms, "herdr_bin", lambda: self.HERDR))
        self.patch(patch.object(ms, "locate", lambda s, b: self.herdr.append("locate") or (None, None)))
        # quick looks, as many as a loaded computer needs: a look that already sees the answer ends the wait
        for name, value in (("STEP_S", .02), ("LAND_TRIES", 500), ("OPEN_TRIES", 500), ("SETTLE_TRIES", 500)):
            self.patch(patch.object(ms, name, value, create=True))
        self.patch(patch.object(claude_statusline, "active", return_value=True))

    def patch(self, p):
        p.start(); self.addCleanup(p.stop)

    def default(self):
        return json.loads(self.settings.read_text())

    def agent(self, term=None, settings=None, own=True, lang="zh"):
        if settings is not None:
            self.settings.write_text(json.dumps(settings))
        host = Mock(); host.st.root = self.state; host.lang = lang; host.stopped.return_value = False
        host.stopping = asyncio.Event()
        host.st.write_private.side_effect = lambda p, b: Path(p).write_bytes(b)
        host.st.agent_session.return_value = None
        self.logs = []; host.st.log.side_effect = lambda *a, **k: self.logs.append((a[0], k))
        a = shared.SharedClaudeAgent(host, {"kind": "claude", "dir": str(self.root), "session_mode": "shared", "language": "zh",
                                            "_workflow_ceo": True})
        a.cfg.pop("_workflow_ceo"); a.cfg["shared_identity"] = False; host.agent = a
        a.loop, a.MODEL_WATCH = asyncio.get_running_loop(), 20
        a.session = {"sessionId": "s", "pid": 4242, "procStart": "1", "startedAt": 1, "version": term.version if term else "2.1.354"}
        a.state.status = "idle"
        self.patch(patch.object(native_advisory, "registry", lambda a: {**a.session, "status": term.status} if term and a.session else None))
        d = self.state / "claude-statusline"; d.mkdir(exist_ok=True)

        def receipt(model, effort):
            tmp = d / "s.tmp"
            tmp.write_text(json.dumps({"session_id": "s", "model_name": model, "effort": effort})); os.replace(tmp, d / "s.json")
        if term:
            term.receipt = receipt
            receipt(term.model, term.effort)
            if own:
                self.own(a, term)
        return a, host

    def own(self, a, term):
        a.native = NS(pid=4242, returncode=None)
        if term.after_type is None:
            term.after_type = lambda: None
        a._watch_terminal(term.master)
        self.addCleanup(lambda: a.loop.is_closed() or a.loop.remove_reader(term.master))
        term.draw()

    def term(self, *a, **kw):
        t = OwnTerminal(self.settings, *a, **kw)
        self.addCleanup(t.close); self.addCleanup(lambda: [x.join() for x in t.threads])
        return t

    async def until(self, ok, what, seconds=30):
        end = time.monotonic() + seconds
        while not ok():
            self.assertLess(time.monotonic(), end, "timed out: " + what)
            await asyncio.sleep(.02)

    async def drawn(self, a, want=""):
        await self.until(lambda: ms.input_text(a.menu_desk.surface.text()) == want, "the prompt")

    async def switch(self, a, model, effort=None):
        await self.drawn(a)
        return await a.model_set({"model": model, "effort": effort})


class OwnRoute(Base):
    """No Herdr on the computer: the switch goes through the terminal Agent J opened itself."""

    async def test_every_model_on_both_versions_and_the_owners_default_stays(self):
        for new in (False, True):
            t = self.term(new, running="Haiku 5.5", version="2.1.354" if new else "2.1.337")
            a, host = self.agent(t, {"model": "haiku", "theme": "dark"})
            for mid, full, name in (("opus-5.6", O56, "Opus 5.6"), ("sonnet-5.6", S56, "Sonnet 5.6"), ("opus-5.5", O55, "Opus 5.5")):
                with self.subTest(new=new, model=mid):
                    self.assertIsNone(await self.switch(a, mid))
                    self.assertEqual(ms.id_name(t.model) or t.model, name)
                    self.assertEqual(host.meter_update.call_args.kwargs["model_name"], name)
                    self.assertEqual("/model " + full in t.typed, (mid == "opus-5.5") == new, "typed only when the picker lacks it")
                    self.assertEqual(self.default(), {"model": "haiku", "theme": "dark"})
            await a.refresh_models()
            self.assertLessEqual({"opus-5.6", "sonnet-5.6", "opus-5.5", "sonnet-5.5"}, {m["id"] for m in a.models_cache})
            self.assertEqual(self.herdr, [])
            host.agent_notice.assert_not_called(); host.set_model.assert_not_called()

    async def test_typed_full_id_with_an_effort(self):
        t = self.term(False)
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        r = await a.command("model", O56 + " low")
        self.assertEqual((r.kind, t.model, t.effort), ("ok", O56, "low"), r.text)
        self.assertEqual(self.default(), {"model": "opus"})

    async def test_effort_alone_and_the_default_row(self):
        t = self.term(True, running="Sonnet 5.6")
        a, _ = self.agent(t, {"model": "haiku"})
        self.assertIsNone(await self.switch(a, None, "max"))
        self.assertEqual((t.model, t.effort, t.typed), ("Sonnet 5.6", "max", ["/model"]))
        self.assertIsNone(await a.apply_model(None, None, default=True))
        self.assertEqual((t.model, self.default()), ("Opus 5.6", {"model": "haiku"}))

    async def test_older_claude_code_gets_the_enter_apart_from_the_text(self):
        t = self.term(False, version="2.1.300")
        a, _ = self.agent(t, {"model": "opus"})
        self.assertIsNone(await self.switch(a, "opus-5.6"))
        got = [d for _, _, d in t.seen]
        self.assertIn(b"/model", got); self.assertIn(b"\r", got); self.assertNotIn(b"/model\r", got)

    async def test_the_owner_answers_first_and_the_default_comes_back_after_it(self):
        t = self.term(False, confirm=True)
        a, host = self.agent(t, {"model": "opus"})
        self.assertEqual(await self.switch(a, "opus-5.6"), "blocked")
        self.assertEqual((t.mode, self.default()), ("confirm", {"model": "opus"}), "the question is the owner's: no key is pressed")
        before = len(t.seen)
        self.assertEqual(await a.model_set({"model": "sonnet-5.6", "effort": None}), "blocked")
        self.assertEqual(len(t.seen), before)
        t.land(t.waiting)                                   # the owner says yes
        self.assertEqual(self.default(), {"model": O56})
        a.attach, a.session = AsyncMock(), None
        await self.observed(a, lambda: self.default() == {"model": "opus"})

    async def observed(self, a, ok):
        task = asyncio.create_task(a.observe())
        try:
            await self.until(ok, "the observer")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_a_grey_suggestion_is_no_draft_but_the_owners_words_are(self):
        t = self.term(True)
        t.suggestion = "run the tests"
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a, "run the tests")
        self.assertIsNone(await a.model_set({"model": "sonnet-5.6", "effort": None}))
        self.assertEqual(t.model, "Sonnet 5.6")
        t.suggestion, t.input = "", "half a sentence"; t.draw()
        await self.drawn(a, "half a sentence")
        before = len(t.seen)
        self.assertEqual(await a.model_set({"model": "opus-5.6", "effort": None}), "queued")
        self.assertEqual((len(t.seen), t.input), (before, "half a sentence"))

    async def test_cursor_standing_on_a_typed_letter_is_still_a_draft(self):
        for shown, want in (("\x1b[7mh\x1b[27mello", "hello"), ("hell\x1b[7mo\x1b[27m", "hello"), ("\x1b[7mr\x1b[27m\x1b[2mun it\x1b[22m", ""),
                            ("\x1b[7m \x1b[27m", ""), ("\x1b[38;5;2mhi\x1b[0m", "hi")):
            s = shared_menu.Screen(); s.feed(("❯\xa0" + shown).encode())
            self.assertEqual(ms.input_text(s.text(ghost=False)), want, shown)

    async def test_herdr_on_the_computer_does_not_take_over_our_own_terminal(self):
        # serve was started from a Herdr window: its pane id is inherited and names somebody else's window
        self.HERDR = "/usr/bin/herdr"
        self.patch(patch.dict(os.environ, {"HERDR_PANE_ID": "w1:p9"}))
        self.patch(patch.object(ms, "locate", lambda s, b: self.herdr.append("locate") or ("w1:p9", "idle")))
        for name in ("screen", "keys", "prompt"):
            self.patch(patch.object(ms, name, lambda *a, _n=name: self.herdr.append(_n)))
        t = self.term(True)
        a, _ = self.agent(t, {"model": "opus"})
        self.assertIsNone(await self.switch(a, "sonnet-5.6"))
        self.assertEqual((t.model, self.herdr), ("Sonnet 5.6", []))

    async def test_a_screen_with_only_bits_on_it_is_drawn_again(self):
        t = self.term(True)
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        a.menu_desk.surface = shared_menu.Screen()
        a.menu_desk.surface.feed("\x1b[2;3H▛   ▛".encode())      # taken over after a restart: only the logo moved since
        sizes = []
        a._repaint = lambda rows: (sizes.append(rows), t.draw())
        self.assertIsNone(await a.model_set({"model": "sonnet-5.6", "effort": None}))
        self.assertEqual((t.model, sizes), ("Sonnet 5.6", [39, 40]))


class Busy(Base):
    async def test_nothing_is_typed_into_a_running_turn_and_the_switch_follows_it(self):
        t = self.term(False)
        a, host = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        for hook, reg in (("working", "busy"), ("working", "idle"), ("idle", "busy")):      # either witness is enough
            a.state.status, t.status, a.main_seen_at = hook, reg, time.monotonic()
            self.assertEqual(await a.model_set({"model": "opus-5.6", "effort": None}), "queued", (hook, reg))
            self.assertEqual(t.seen, [])
        a.state.status = t.status = "idle"
        await a._apply_pending()
        self.assertEqual((t.model, self.default(), a.model_pending), (O56, {"model": "opus"}, None))
        self.assertEqual({s for _, s, _ in t.seen}, {"idle"})
        host.agent_notice.assert_not_called()

    async def test_a_turn_that_begins_between_the_steps_gets_no_text(self):
        t = self.term(False)
        t.after_esc = lambda: setattr(t, "status", "busy")          # the picker has just closed, and the owner's turn begins
        a, _ = self.agent(t, {"model": "opus"})
        a.main_seen_at = time.monotonic() + 60
        self.assertEqual(await self.switch(a, "opus-5.6"), "queued")
        self.assertEqual((t.typed, t.input, t.sent, self.default()), (["/model"], "", [], {"model": "opus"}))
        self.assertFalse(ms.DefaultGuard(a.host.st).path.exists(), "nothing was typed: no default to watch")

    async def test_the_queue_waits_between_two_looks(self):
        t = self.term(False); t.status = "busy"
        a, _ = self.agent(t, {"model": "opus"})
        a.main_seen_at = time.monotonic()
        self.assertEqual(await self.switch(a, "opus-5.6"), "queued")
        self.assertGreater(a.model_pending["next"], time.time())


class Cut(Base):
    """The terminal ends while the switch is under way."""

    async def cut(self, **kw):
        t = self.term(False, **kw)
        a, host = self.agent(t, {"model": "opus"})

        def end():
            t.die(); a.native.returncode = 0
        t.after_type = end
        why = await self.switch(a, "opus-5.6")
        return t, a, host, why

    async def test_saved_and_gone_puts_the_default_back_and_says_so(self):
        t, a, host, why = await self.cut()
        self.assertEqual((why, self.default()), ("own_gone", {"model": "opus"}))
        said = host.agent_notice.call_args.args[0]
        self.assertIn("断开", said); self.assertIn("再切一次", said); self.assertNotIn("不支持", said)

    async def test_a_save_that_lands_after_the_end_is_put_back_too(self):
        t, a, host, why = await self.cut(write_after=1.0)
        self.assertEqual(why, "own_gone")
        [x.join() for x in t.threads]
        self.assertEqual(self.default(), {"model": O56})
        a.attach, a.session = AsyncMock(), None
        await OwnRoute.observed(self, a, lambda: self.default() == {"model": "opus"})

    async def test_herdr_quits_in_the_middle(self):
        self.HERDR = "/usr/bin/herdr"
        t = Terminal(self.settings, False)
        alive = lambda: not t.typed[1:]                           # noqa: E731 — Herdr ends once the full id is typed
        self.patch(patch.object(ms, "locate", lambda s, b: ("w1:p1", "idle") if alive() else (None, None)))
        self.patch(patch.object(ms, "screen", lambda b, p: t.read(b, p) if alive() else None))
        self.patch(patch.object(ms, "prompt", t.prompt)); self.patch(patch.object(ms, "keys", t.keys))
        t.version, t.status = "2.1.354", "idle"
        a, host = self.agent(t, {"model": "opus"}, own=False)
        self.assertEqual(await a.model_set({"model": "opus-5.6", "effort": None}), "herdr_gone")
        self.assertEqual(self.default(), {"model": "opus"})
        self.assertIn("Herdr", host.agent_notice.call_args.args[0])


class Restart(Base):
    def left(self, a):
        """What a serve that was cut off leaves: the note, and the typed model saved as the default."""
        self.assertTrue(ms.DefaultGuard(a.host.st).hold(O56))
        self.settings.write_text(json.dumps({"model": O56}))

    async def test_the_next_serve_puts_the_default_back_before_it_attaches_anything(self):
        a, _ = self.agent(None, {"model": "opus"})
        self.left(a)
        a.session, found = None, []
        a.attach = AsyncMock(side_effect=lambda *x, **k: found.append(self.default()))
        await OwnRoute.observed(self, a, lambda: found)
        self.assertEqual(found[0], {"model": "opus"})

    async def test_serve_puts_it_back_before_any_agent_is_made(self):
        a, _ = self.agent(None, {"model": "opus"})
        self.left(a)

        class Made(Exception):
            pass
        found = []

        def make(host, cfg):
            found.append(self.default())
            raise Made
        from test_l1 import _host, _state
        with patch.object(serve.agents, "make", make):
            st = _state(self.root / "serve")
            st.write_private(st.root / "claude-model-default.json", (self.state / "claude-model-default.json").read_bytes())
            host = _host(st, [])
            host.agent_cfg = {"kind": "codex", "dir": str(self.root), "session_mode": "independent"}      # switched to another harness meanwhile
            with self.assertRaises(Made):
                await asyncio.wait_for(host.run(), 60)
        self.assertEqual(found, [{"model": "opus"}])

    async def test_a_stop_in_the_middle_leaves_no_open_picker_and_no_new_default(self):
        t = self.term(False); t.stuck = True                        # the arrow keys never land: the picker stays open
        a, _ = self.agent(t, {"model": "opus"})
        a._drop_native = AsyncMock()
        a.observer = a.task = None
        await self.drawn(a)
        task = asyncio.create_task(a.model_set({"model": "sonnet-5.5", "effort": None}))
        await self.until(lambda: ms.picker_open(a.menu_desk.surface.text()) or task.done(), "the picker")
        self.left(a)
        await a.stop()
        await self.until(lambda: t.mode == "prompt", "the picker to close", 10)
        await asyncio.wait_for(task, 30)
        self.assertEqual((t.seen[-1][2], self.default(), t.model), (b"\x1b", {"model": "opus"}, "Opus 5.5"))

    async def test_a_terminal_taken_over_again_hears_that_it_must_redraw(self):
        """The helper's pty is no controlling terminal: a new size alone tells Claude Code nothing (measured on 2.1.354)."""
        master, slave = os.openpty()
        child = subprocess.Popen([sys.executable, "-c", "import signal, os\nW = [signal.SIGWINCH]\n"
            "signal.signal(W[0], lambda *a: None); signal.pthread_sigmask(signal.SIG_BLOCK, W)\n"      # held until asked for: none is lost
            "print('up', flush=True)\nwhile True: signal.sigwait(W); print('rows', os.get_terminal_size(0).lines, flush=True)"], stdin=slave, stdout=slave, start_new_session=True)
        ours, theirs = socket.socketpair()
        self.addCleanup(lambda: (child.kill(), child.wait(), [os.close(x) for x in (master, slave)], ours.close(), theirs.close()))
        out = await asyncio.to_thread(os.read, master, 99)
        self.assertIn(b"up", out)
        a, _ = self.agent(None)
        a.master, a.native = master, shared_pty.Terminal(child.pid, ours)
        for rows in (39, 40):
            a._repaint(rows)
            os.set_blocking(master, False); got = b""
            end = time.monotonic() + 20
            while b"rows %d" % rows not in got and time.monotonic() < end:
                try:
                    got += os.read(master, 99)
                except BlockingIOError:
                    await asyncio.sleep(.02)
            self.assertIn(b"rows %d" % rows, got)
        theirs.close()                                              # the helper is gone: its pid may be anybody's now
        with patch.object(os, "kill") as kill:
            a._repaint(39)
        kill.assert_not_called()
        a.master = a.native = None


class CannotSwitch(Base):
    """No terminal to press keys in: one human sentence with the next step, never a bare "unsupported"."""

    async def refused(self, want, **kw):
        t = NS(version="2.1.354", status="idle", model="Opus 5.5", effort="medium")
        for lang in ("zh", "en"):
            a, host = self.agent(t, {"model": "opus"}, own=False, lang=lang)
            for k, v in kw.items():
                setattr(host.st.agent_session, k, v)
            self.assertEqual(await a.model_set({"model": "sonnet-5.5", "effort": None}), want)
            self.assertEqual(await a.model_set({"model": "sonnet-5.5", "effort": None}), want)
            host.agent_notice.assert_called_once()                  # the reason is said once, not per tap
            said = host.agent_notice.call_args.args[0]
            r = await a.command("model", "sonnet-5.5")
            self.assertEqual((r.kind, r.text), ("error", said))
            for bad in ("不支持", "unsupported", want):
                self.assertNotIn(bad, said)
            self.assertRegex(said, "^没切成：.*(切换|再切)" if lang == "zh" else "^Not switched: .*(switch|/model)")
            a.model_pending = {"model": "sonnet-5.5", "effort": None, "at": time.time(), "alias": None}
            await a._apply_pending()                                # a queued one that cannot be done says the same
            self.assertEqual(host.agent_notice.call_args.args[0], said)
        self.assertEqual(self.default(), {"model": "opus"})
        return said

    async def test_no_herdr_and_the_owners_own_window(self):
        await self.refused("no_herdr")

    async def test_herdr_is_there_but_the_conversation_is_not_in_it(self):
        self.HERDR = "/usr/bin/herdr"
        await self.refused("no_pane")

    async def test_our_terminal_cannot_be_reached(self):
        for self.HERDR in (None, "/usr/bin/herdr"):
            await self.refused("detached", return_value="s")

    async def test_a_terminal_not_taken_over_yet_is_taken_over_first(self):
        t = self.term(True)
        a, _ = self.agent(t, {"model": "opus"}, own=False)

        async def adopt(session):
            self.own(a, t)
            await self.drawn(a)
        a._adopt_terminal = adopt
        self.assertIsNone(await a.model_set({"model": "sonnet-5.6", "effort": None}))
        self.assertEqual(t.model, "Sonnet 5.6")

    async def test_not_connected_and_no_reading(self):
        a, host = self.agent(None, {"model": "opus"})
        a.session, a.attach = None, AsyncMock(return_value=False)
        self.assertEqual(await a.model_set({"model": "sonnet-5.5", "effort": None}), "no_session")
        a, host = self.agent(None, {"model": "opus"})
        self.assertEqual(await a.model_set({"model": None, "effort": "low"}), "no_reading")
        self.assertIn("请先选一个模型", host.agent_notice.call_args.args[0])


class Tables(unittest.TestCase):
    def test_prices_are_the_official_ones(self):
        """https://platform.claude.com/docs/en/about-claude/pricing, 2026-12-22: per million tokens."""
        for mid, want in ((O56, (4.0, 20.0, 0.2, 5.0)), (O55, (4.0, 20.0, 0.2, 5.0)), (S56, (2.0, 10.0, 0.1, 2.5)), (S55, (2.0, 10.0, 0.1, 2.5))):
            self.assertEqual(tuple(usage.PRICES[mid][k] for k in ("in", "out", "cr", "cw")), want, mid)

    def test_presets_offer_5_6_beside_5_5_and_the_defaults_stay(self):
        p = presets.providers()["anthropic"]
        for mid in (O56, S56):
            self.assertEqual(p["models"][mid], {"tier": "large", "context": 1000000, "edit_mode": "str_replace", "max_output": 128000})
        self.assertLessEqual({O55, S55}, set(p["models"]))
        self.assertEqual(p["roles"], {"main": O55, "ceo": O55, "sub": S55, "tiny": "claude-haiku-5-5"})
        self.assertEqual(p["fallback"], [S55])


if __name__ == "__main__":
    unittest.main()
