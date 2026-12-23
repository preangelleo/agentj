"""vr-0333-integ2-1223: what the merged tickets do together, and the small host fixes of that round."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_p366_hooks as p366
import test_vr_unlink_false_change_1223 as unlink
from agentj import handoff, hook_service, provenance, serve, unanswered
from agentj.history import History, set_enabled
from agentj.state import State
from test_l1 import _state

FULL = OSError(28, "No space left on device")


class AResidentSecretThatCannotBeSaved(unittest.TestCase):
    """#73 puts the owner's file back when the key store cannot take the new key; #76 changed the lines right above. Taking #76's
    side of that conflict whole left the new secret in the file and the old one in force: every sender would be refused."""
    setUp, rotate = unlink.HookSecret.setUp, unlink.HookSecret.rotate

    def test_the_key_store_and_the_secret_file_stay_the_same_pair(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home}):
            async def nothing():
                pass
            for dest in (None, "file:~/chosen/hook.secret", "env:~/chosen/app.env#HOOK_KEY"):
                with self.subTest(dest=dest):
                    path = pathlib.Path(home, "chosen/hook.secret" if dest and dest[0] == "f" else "chosen/app.env" if dest
                                        else f".local/share/agentj-hooks/{self.hid}.secret")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    real = self.s._rotate_card
                    with mock.patch.object(self.s, "_rotate_card", lambda h, key, grace, _d: real(h, key, grace, dest)):
                        self.assertTrue(self.rotate(nothing)["ok"])
                        store, file, there = self.s.store.keys(self.hid), path.read_bytes(), sorted(os.listdir(path.parent))
                        self.assertIn(store[0], file)
                        wrote = []

                        def full(*a, **k):
                            wrote.append(path.read_bytes())
                            raise FULL
                        with mock.patch.object(self.s.store, "set_key", full):
                            with self.assertRaises(OSError):
                                self.rotate(nothing)
                    self.assertNotEqual(wrote, [file], "the new secret had already reached the file")
                    self.assertEqual((self.s.store.keys(self.hid), path.read_bytes()), (store, file))
                    self.assertEqual(sorted(os.listdir(path.parent)), there, "nothing left beside it")


class TheHelloAfterASwitch(unittest.IsolatedAsyncioTestCase):
    """#60 moved the excerpt's redaction off the loop, for every hello; now only a hello that carries the excerpt makes one."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-i2-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        st = State(pathlib.Path(tmp.name) / "state")
        st.init(relay="ws://127.0.0.1:9")
        self.work = pathlib.Path(tmp.name) / "work"
        self.work.mkdir()
        self.host = serve.Host(st, events="quiet", read_stdin=False)
        self.sent = []
        self.host.agent = NS(kind="claude", cfg={"dir": str(self.work), "session_mode": "independent"},
                             submit=lambda s: self.sent.append(s.text))
        self.host.hist.add({"k": "phone", "text": "周三的会改到几点"}, "三点", "done")
        server = await asyncio.start_unix_server(self.host.on_ctl, str(st.sock_path))
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)

    async def hello(self, **req):
        """→ (answer, how often an excerpt was made, on the loop's own thread?)"""
        import threading
        here, real = [], handoff.switch_fallback

        def made(turns):
            here.append(threading.current_thread() is threading.main_thread())
            return real(turns)
        with mock.patch.object(handoff, "switch_fallback", made):
            r, w = await asyncio.open_unix_connection(str(self.host.st.sock_path))
            w.write(json.dumps({"cmd": "harness_hello", "from": "codex", "to": "claude", **req}).encode() + b"\n")
            await w.drain()
            ans = json.loads(await asyncio.wait_for(r.readline(), 20))
            w.close()
        return ans, here

    async def test_an_excerpt_is_made_only_for_the_hello_that_carries_it(self):
        ans, made = await self.hello(outcome="ok", handoff="none")
        self.assertEqual((ans["ok"], made), (True, [False]))
        self.assertIn("周三的会改到几点", self.sent[-1])
        ans, made = await self.hello(outcome="ok", handoff="ok")                  # said to be written, not there: the excerpt instead
        self.assertEqual((ans["ok"], made), (True, [False]))
        self.assertIn("周三的会改到几点", self.sent[-1])
        path = self.work / ".agentj/handover/switch.md"
        path.parent.mkdir(parents=True)
        path.write_text("# 交接\n下一步：订会议室\n")
        ans, made = await self.hello(outcome="ok", handoff="ok")
        self.assertEqual((ans["ok"], made), (True, []))
        self.assertIn("下一步：订会议室", self.sent[-1])
        self.assertNotIn("周三的会改到几点", self.sent[-1])
        for req in ({"outcome": "rolled_back", "why": "start"}, {"outcome": "nonsense"}):
            with self.subTest(req):
                self.assertEqual((await self.hello(**req))[1], [])
        self.host.agent = None
        self.assertEqual(await self.hello(outcome="ok", handoff="none"), ({"ok": False, "error": "no_agent"}, []))


class TheMessageLeftInAnotherSession(unittest.TestCase):
    """Turn numbers start again after a restart with history off (and jump back when it is turned on again): the notice quoted
    whatever message had the number by then."""

    def test_only_the_message_itself_is_quoted(self):
        for now_on, words in ((False, "另一件事"), (True, "很久以前的话")):
            with self.subTest(history_on_after=now_on), tempfile.TemporaryDirectory() as d:
                st = _state(d)
                old = History(st, on=True)
                old.add({"k": "phone", "text": "很久以前的话"}, "", "done", ts=1000)
                set_enabled(st, False)
                said = []
                host = NS(st=st, hist=History(st), lang="zh", agent_notice=said.append)
                turn = host.hist.add({"k": "phone", "text": "明天的会改到几点？"}, "")["id"]
                self.assertEqual(turn, 1)
                unanswered.note(host, NS(turn=turn, source=provenance.phone()), "aaaaaaaa-1")
                set_enabled(st, now_on)
                host.hist = History(st)                                            # the restart
                if not now_on:
                    host.hist.add({"k": "phone", "text": "另一件事"}, "", ts=2000)
                self.assertIn(words, host.hist.get(turn)["src"]["text"])
                self.assertTrue(unanswered.moved(host, "bbbbbbbb-2"))
                self.assertEqual(len(said), 1)
                self.assertNotIn("「", said[0])
                self.assertIn("发的消息送到了另一个会话（aaaaaaaa）", said[0])

    def test_the_same_message_still_is(self):
        with tempfile.TemporaryDirectory() as d:
            st, said = _state(d), []
            host = NS(st=st, hist=History(st, on=True), lang="zh", agent_notice=said.append)
            turn = host.hist.add({"k": "phone", "text": "明天的会改到几点？"}, "")["id"]
            unanswered.note(host, NS(turn=turn, source=provenance.phone()), "aaaaaaaa-1")
            host.hist = History(st, on=True)
            self.assertTrue(unanswered.moved(host, "bbbbbbbb-2"))
            self.assertIn("「明天的会改到几点？」", said[0])


class ADeviceListThatIsNoObject(unittest.TestCase):
    def test_it_is_unreadable_not_a_crash_of_another_kind(self):
        from agentj import unlink_subject
        with tempfile.TemporaryDirectory() as d:
            st = _state(d)
            for raw in (b"[]", b"null", b'"x"', b"7"):
                with self.subTest(raw):
                    st.write_private(st.devices_path, raw)
                    for _ in range(2):                                           # the second look must not find it in the cache
                        with self.assertRaises(ValueError):
                            st.devices()
                    self.assertIsNone(unlink_subject.of(st, None)["remotes"])
            with mock.patch.object(type(st), "devices", side_effect=AttributeError):
                self.assertIsNone(unlink_subject.of(st, None)["remotes"])


if __name__ == "__main__":
    unittest.main()
