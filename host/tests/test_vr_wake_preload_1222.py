"""vr-cloud-host-test-env-1222: the wake-word lexicon is decoded off the event loop: before / while the first phone connects, and
for an owner whose wake word did not need it at the start (Chinese only, or an own pronunciation) and gets an English word later.

test_p292_slow_disk measured the symptom (the first pong took 0.8–1.1 s on a 4-core machine: `on_ready` → `preferences_msg` →
`wake.lexicon()` decoded 3.3 MB on the loop). Here the thread is checked, not the clock."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _testtmp import TEST_TMP  # noqa: E402
from agentj import preferences, serve, wake  # noqa: E402
from agentj.state import State  # noqa: E402
from fakerelay import FakeRelay  # noqa: E402
from test_p292_slow_disk import Phone  # noqa: E402


class WakePreload(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ajwake-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        wake.lexicon.cache_clear()
        self.addCleanup(wake.lexicon.cache_clear)
        self.threads, self.gate = [], threading.Event()
        self.addCleanup(self.gate.set)
        real = wake.dictionary_bytes

        def decode():
            self.threads.append(threading.current_thread())
            if threading.current_thread() is not threading.main_thread():
                self.gate.wait(20)
            return real()
        p = mock.patch.object(wake, "dictionary_bytes", decode)
        p.start()
        self.addCleanup(p.stop)

    def connect(self, open_gate_after):
        """Start a real serve on a fake relay, connect one phone; the decoding is held until the gate opens."""
        with FakeRelay() as relay:
            st = State(pathlib.Path(self.tmp.name) / "st")
            st.init(relay=relay.url, web="https://m.agentj.app")
            phone = Phone(relay.url, st)
            st.pair_device(phone.kp.pub, "phone")

            async def go():
                host = serve.Host(st, events="quiet", read_stdin=False)
                sent, ticks, orig = [], [], host.send_app

                async def send_app(s, obj):
                    if obj.get("t") == "preferences":
                        sent.append(obj)
                    return await orig(s, obj)
                host.send_app = send_app
                run = asyncio.create_task(host.run())
                try:
                    while not host.relay_up:
                        await asyncio.sleep(0.02)
                    if open_gate_after is None:
                        self.gate.set()
                    phone_done = asyncio.create_task(asyncio.to_thread(phone.resume_and_ping, 1, 0))
                    if open_gate_after is not None:
                        while not any(s.state == "ready" for s in host.sessions.values()):
                            await asyncio.sleep(0.02)
                        for _ in range(open_gate_after):          # the loop runs while the phone waits for the lexicon
                            await asyncio.sleep(0.02)
                            ticks.append(len(sent))
                        self.gate.set()
                    await asyncio.wait_for(phone_done, 30)
                    return sent, ticks
                finally:
                    self.gate.set()
                    host.stopping.set()
                    await asyncio.wait_for(run, 20)
            return asyncio.run(go())

    def test_never_decoded_on_the_loop(self):
        sent, _ = self.connect(None)
        self.assertEqual(len(self.threads), 1, "decoded once")
        self.assertIsNot(self.threads[0], threading.main_thread())
        self.assertTrue(sent and sent[0]["value"]["voice"]["wake_tokens"].endswith("@agentj"), "the phone got its wake tokens")

    def test_phone_back_during_the_decoding_waits_off_the_loop(self):
        sent, ticks = self.connect(15)
        self.assertEqual(len(ticks), 15)
        self.assertEqual(set(ticks), {0}, "no preferences before the lexicon is there")
        self.assertEqual([t is threading.main_thread() for t in self.threads], [False])
        self.assertTrue(sent and sent[0]["value"]["voice"]["wake_tokens"].endswith("@agentj"), "then they are complete")

    # ---- the start does not need the lexicon; the wake word is changed later
    def change(self, start, held):
        """A running serve with `start` settings; then the wake word becomes `嘿 Ada`. held: while the lexicon is still loading."""
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name + "/config"})
        env.start()
        self.addCleanup(env.stop)
        preferences.ensure()
        raw = preferences.read()[0]
        for key, value in {"voice.wake_enabled": True, **start}.items():
            raw = preferences.edit(raw, key, value)
        preferences.path().write_text(raw)
        with FakeRelay() as relay:
            st = State(pathlib.Path(self.tmp.name) / "st")
            st.init(relay=relay.url, web="https://m.agentj.app")

            async def go():
                host = serve.Host(st, events="quiet", read_stdin=False)
                self.assertEqual(self.threads, [], "this start does not spell English")
                run = asyncio.create_task(host.run())
                try:
                    while not host.relay_up:
                        await asyncio.sleep(0.02)
                    if not held:
                        self.gate.set()
                        for _ in range(500):                        # loaded, or (before the fix) never asked for
                            if wake.lexicon.cache_info().currsize:
                                break
                            await asyncio.sleep(0.01)
                    text = preferences.edit(raw, "voice.wake_word", "嘿 Ada")
                    text = preferences.edit(text, "voice.wake_pronunciation", "")
                    changing = asyncio.create_task(host.apply_preferences(text))
                    early = 0
                    while held and early < 15 and not changing.done():
                        await asyncio.sleep(0.02)                   # the loop runs while the change waits
                        early += 1
                    self.gate.set()
                    result = await asyncio.wait_for(changing, 20)
                    return result, early, host.preferences_msg()["value"]["voice"]["wake_tokens"]
                finally:
                    self.gate.set()
                    host.stopping.set()
                    await asyncio.wait_for(run, 20)
            result, early, tokens = asyncio.run(go())
        self.assertEqual([t is threading.main_thread() for t in self.threads], [False], "decoded once, off the loop")
        self.assertEqual(early, 15 if held else 0, "the change waited for the lexicon")
        self.assertTrue(result["ok"], result)
        self.assertEqual(tokens, "h ēi EY1 D AH0 @agentj")

    CHINESE = {"voice.wake_word": "嘿小杰"}
    OWN = {"voice.wake_word": "Hey Qzxypfl", "voice.wake_pronunciation": "HH EY1 K W IY1"}

    def test_chinese_start_then_english(self):
        self.change(self.CHINESE, held=False)

    def test_chinese_start_then_english_while_loading(self):
        self.change(self.CHINESE, held=True)

    def test_own_pronunciation_start_then_english(self):
        self.change(self.OWN, held=False)

    def test_own_pronunciation_start_then_english_while_loading(self):
        self.change(self.OWN, held=True)

    def test_preload_covers_chinese_too(self):
        # its own process: pypinyin (0.3 s on first use) stays loaded once any test has spelled Chinese
        code = ("import sys\nfrom agentj import serve, wake\nassert 'pypinyin' not in sys.modules\n"
                "serve.Host._warm_wake(serve.Host.__new__(serve.Host))\n"
                "print('pypinyin' in sys.modules, wake.lexicon.cache_info().currsize)\n")
        r = subprocess.run([sys.executable, "-c", code], cwd=pathlib.Path(__file__).resolve().parents[1],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.split(), ["True", "1"], r.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
