"""vr-cloud-model-switch-own-term-1222, second round: a switch in an idle session is made at once, a message never runs on the
old model unnoticed, grey is not inverse, and the default belongs to the session's own settings file."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import live_own_terminal_1222 as live
from agentj import compose, native_advisory, serve, shared, shared_menu, shared_modelswitch as ms
from test_vr_own_term_1222 import O56, Base


class Sent(Exception):
    pass


class Switching(Base):
    async def phone(self, a, t, text="hi", role="owner"):
        """The agent's own turn up to the moment the message leaves; → the model that will answer it."""
        got = []

        async def deliver(fn):
            got.append((t.model, t.mode, a.phone_turn))
            raise Sent
        a.deliver, a.attach = deliver, AsyncMock(return_value=True)
        a.cur_send = compose.Send("phone", "", 1, text, source={"kind": "phone", "role": role})
        with contextlib.suppress(Sent):
            await asyncio.wait_for(a.turn(text), 60)
        a.phone_turn = False
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0][2])
        return got[0][:2]


class IdleIsNotQueued(Switching):
    async def test_a_tap_right_after_a_turn_is_made_at_once(self):
        t = self.term(False)
        a, host = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        a._settle_at = time.monotonic()                    # the turn has just ended
        self.assertFalse(native_advisory.settled(a))
        self.assertIsNone(await a.model_set({"model": "opus-5.6", "effort": None}))
        self.assertEqual((t.model, a.model_pending, self.default()), (O56, None, {"model": "opus"}))
        host.agent_notice.assert_not_called()

    async def test_a_registry_row_written_late_is_waited_for(self):
        t = self.term(True)
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        t.status = "busy"
        a.main_seen_at = time.monotonic() - 1
        a.loop.call_later(.6, setattr, t, "status", "idle")
        self.assertIsNone(await a.model_set({"model": "sonnet-5.6", "effort": None}))
        self.assertEqual(t.model, "Sonnet 5.6")
        self.assertEqual({s for _, s, _ in t.seen}, {"idle"})

    async def test_a_running_turn_is_still_queued_without_a_wait(self):
        t = self.term(True); t.status = "busy"
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        a.native_turn = True
        with patch.object(shared.asyncio, "sleep", AsyncMock(side_effect=AssertionError("waited"))):
            self.assertEqual(await a.model_set({"model": "sonnet-5.6", "effort": None}), "queued")
        self.assertEqual(t.seen, [])

    async def test_a_half_drawn_frame_is_looked_at_again_before_anything_is_redrawn(self):
        t = self.term(True)
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        whole, looks = a.menu_desk.surface.text, []

        def text(*x, **k):
            looks.append(1)
            return "Welcome" if len(looks) < 3 else whole(*x, **k)
        a._repaint = Mock()
        with patch.object(a.menu_desk.surface, "text", text):
            self.assertIsNone(await a.model_set({"model": "sonnet-5.6", "effort": None}))
        a._repaint.assert_not_called()


class MessageBehindASwitch(Switching):
    async def test_a_message_waits_for_the_switch_that_is_under_way(self):
        t = self.term(False)
        a, host = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        tap = asyncio.create_task(a.model_set({"model": "opus-5.6", "effort": None}))
        await self.until(lambda: a.native_lock.locked(), "the switch to begin")
        self.assertEqual(await self.phone(a, t), (O56, "prompt"))
        self.assertIsNone(await tap)
        host.agent_notice.assert_not_called()

    async def test_a_message_lets_a_queued_switch_go_first_once_the_session_is_free(self):
        t = self.term(False); t.status = "busy"
        a, host = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        a.state.status = "working"
        self.assertEqual(await a.model_set({"model": "opus-5.6", "effort": None}), "queued")
        a.state.status = t.status = "idle"
        self.assertEqual(await self.phone(a, t), (O56, "prompt"))
        self.assertIsNone(a.model_pending)
        host.agent_notice.assert_not_called()

    async def test_behind_an_unsent_line_it_goes_on_and_the_owner_hears_which_model_answers(self):
        for lang, words in (("zh", ("Opus 5.5 回答", "Opus 5.6 还在排队", "没发出的字")), ("en", ("answered by Opus 5.5", "Opus 5.6 is waiting", "unsent text"))):
            with self.subTest(lang):
                t = self.term(True, running="Opus 5.5")
                a, host = self.agent(t, {"model": "haiku"}, lang=lang)
                await a.refresh_models(); a.cur_model = lambda: "opus-5.5"
                t.input = "half a line"; t.draw(); await self.drawn(a, "half a line")
                self.assertEqual(await a.model_set({"model": "opus-5.6", "effort": None}), "queued")
                began = time.monotonic()
                self.assertEqual(await self.phone(a, t), ("Opus 5.5", "prompt"))
                self.assertLess(time.monotonic() - began, a.MODEL_FIRST, "the words are still there: no use waiting on")
                host.agent_notice.assert_called_once()
                for w in words:
                    self.assertIn(w, host.agent_notice.call_args.args[0])
                self.assertEqual((a.model_pending["model"], t.input), ("opus-5.6", "half a line"))
                t.input = ""; t.draw(); await self.drawn(a)
                self.assertEqual(await self.phone(a, t), ("Opus 5.6", "prompt"))
                host.agent_notice.assert_called_once()

    async def test_sent_at_the_computer_while_a_switch_waits(self):
        a, host = self.agent(self.term(True), {"model": "opus"})
        a.model_pending = {"model": "opus-5.6", "effort": None, "at": time.time(), "alias": None, "next": time.time() + 60}
        for prompt, n in (("<task-notification>x</task-notification>", 0), ("do it", 1)):
            await a.hook_event({"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": prompt, "prompt_id": "p" + str(n)})
            said = [c.args[0] for c in host.agent_notice.call_args_list if "还在排队" in c.args[0]]
            self.assertEqual(len(said), n, prompt)

    async def test_a_second_pick_made_while_the_first_is_typed_is_not_lost(self):
        t = self.term(False)
        a, _ = self.agent(t, {"model": "opus"})
        await self.drawn(a)
        first = asyncio.create_task(a._model_apply("opus-5.6", None))
        await self.until(lambda: a.native_lock.locked(), "the first switch to begin")
        self.assertEqual(await a._model_apply("sonnet-5.6", None), "queued")
        self.assertIsNone(await first)
        self.assertEqual((t.model, a.model_pending["model"]), (O56, "sonnet-5.6"))
        await a._apply_pending()
        self.assertEqual((ms.id_name(t.model) or t.model, a.model_pending), ("Sonnet 5.6", None))

    async def test_a_switch_given_up_is_said(self):
        a, host = self.agent(self.term(True), {"model": "opus"})
        a.model_pending = {"model": "opus-5.6", "effort": None, "at": time.time() - a.MODEL_TTL - 1, "alias": None}
        await a._apply_pending()
        self.assertIsNone(a.model_pending)
        self.assertIn("已取消", host.agent_notice.call_args.args[0])


class GreyIsNotInverse(unittest.TestCase):
    def seen(self, shown):
        s = shared_menu.Screen(); s.feed(("❯\xa0" + shown).encode())
        return ms.input_text(s.text(ghost=False))

    def test_an_inverse_draft_is_a_draft(self):
        for shown in ("\x1b[7mhello\x1b[27m", "\x1b[7mhi there\x1b[27m", "\x1b[7mhe\x1b[27mllo", "h\x1b[7mello\x1b[27m", "\x1b[7m你好\x1b[27m"):
            self.assertEqual(self.seen(shown).replace(" ", ""), shown.replace("\x1b[7m", "").replace("\x1b[27m", "").replace(" ", ""))

    def test_a_grey_suggestion_is_none_whatever_its_length(self):
        for shown in ("\x1b[2my\x1b[22m", "\x1b[2myes\x1b[22m", "\x1b[7;2my\x1b[0m", "\x1b[7my\x1b[27m\x1b[2mes\x1b[22m", "\x1b[7;2my\x1b[27mes\x1b[22m"):
            self.assertEqual(self.seen(shown), "", shown)

    def test_grey_behind_typed_words_or_a_typed_letter_under_the_cursor_is_a_draft(self):
        self.assertTrue(self.seen("run\x1b[2m the tests\x1b[22m").startswith("run"))
        self.assertEqual(self.seen("\x1b[7my\x1b[27m"), "y")


class SessionsOwnSettings(Base):
    """serve runs with one CLAUDE_CONFIG_DIR, the session with another."""

    def other(self, mode=0o700):
        d = self.root / "other"; d.mkdir(mode=mode, exist_ok=True); d.chmod(mode)
        (d / "settings.json").write_text(json.dumps({"model": "fable", "theme": "light"}))
        p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE, env={"CLAUDE_CONFIG_DIR": str(d), "PATH": os.environ["PATH"]})
        self.addCleanup(lambda: (p.stdin.close(), p.wait()))
        a, _ = self.agent(None, {"model": "opus"})
        a.session = {"sessionId": "s", "pid": p.pid, "cwd": str(self.root)}
        return a, d / "settings.json"

    async def test_the_sessions_file_is_watched_and_put_back(self):
        a, f = self.other()
        await self.until(lambda: ms.session_config(a.session) == str(f.parent), "the process")
        self.assertTrue(a.model_guard.hold(O56))
        f.write_text(json.dumps({"model": O56, "theme": "light"}))
        a.session = None                                        # gone, or another one attached: the note knows the file
        self.assertTrue(a.model_guard.restore())
        self.assertEqual(json.loads(f.read_text()), {"model": "fable", "theme": "light"})
        self.assertEqual(self.default(), {"model": "opus"})

    async def test_the_next_serve_puts_that_file_back(self):
        a, f = self.other()
        await self.until(lambda: ms.session_config(a.session) == str(f.parent), "the process")
        self.assertTrue(a.model_guard.hold(O56))
        f.write_text(json.dumps({"model": O56}))
        self.assertTrue(ms.DefaultGuard(a.host.st).restore())
        self.assertEqual(json.loads(f.read_text()), {"model": "fable"})
        self.assertEqual(self.default(), {"model": "opus"})

    async def test_a_directory_others_can_write_is_not_touched(self):
        a, f = self.other(0o777)
        await self.until(lambda: ms.session_config(a.session) == str(f.parent), "the process")
        self.assertFalse(a.model_guard.hold(O56), "no guard: the id is not typed")

    async def test_unknown_process_means_serves_own_file(self):
        a, _ = self.agent(None, {"model": "opus"})
        self.assertIsNone(ms.session_config(a.session)); self.assertIsNone(ms.session_config(None))
        self.assertTrue(a.model_guard.hold(O56))
        self.settings.write_text(json.dumps({"model": O56}))
        a.model_guard.restore()
        self.assertEqual(self.default(), {"model": "opus"})


class HostsSentence(unittest.TestCase):
    def test_model_res_carries_the_sentence_for_the_new_reasons_only(self):
        for lang in ("zh", "en"):
            for why in (*ms.WHY, "blocked", "queued", None):
                s = Mock(state="ready"); h = Mock(lang=lang, model_sets=1, sessions={"c": s})
                serve.Host.model_set_done(h, Mock(data={"cid": "c", "r": 7}), why)
                m = h._post.call_args.args[2]
                self.assertEqual((m["t"], m["r"], m["ok"], m.get("why")), ("model_res", 7, why in (None, "queued"), why))
                self.assertEqual(m.get("say"), ms.why_text(lang, why) if why in ms.WHY else None, why)


class LiveRig(unittest.TestCase):
    """The reported failure: two versions in one command, the second one judged by the first one's requests."""

    def seen(self, model, word, side=False):
        live.Api.seen.append({"model": model, "effort": None, "text": json.dumps([{"role": "user", "content": "say " + word}]), "side": side})

    def test_a_second_run_never_reads_the_first_runs_requests(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t, patch.dict(os.environ), patch.object(live.claude_statusline, "set_enabled"):
            Path(t, "a").mkdir(); Path(t, "b").mkdir()
            live.Api.seen.clear(); self.addCleanup(live.Api.seen.clear)
            self.addCleanup(live.Rig(Path(t, "a"), "claude", 1).control.close); self.seen("claude-opus-5-5", "word-list-0")
            self.addCleanup(live.Rig(Path(t, "b"), "claude", 1).control.close)
            self.assertIsNone(live.asked("word-list-0"))
            self.seen("claude-haiku-5-5", "word-list-0", side=True)       # a title is asked of another model
            self.seen("claude-opus-5-6", "word-list-0")
            self.assertEqual(live.asked("word-list-0"), "claude-opus-5-6")


if __name__ == "__main__":
    unittest.main()
