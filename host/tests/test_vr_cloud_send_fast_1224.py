"""vr-cloud-send-fast-1224: the phone's rocket ends once the computer has recorded the message, while the AI works and on a
busy disk alike; and nothing is told to be recorded that is not. Measured against a real serve in _say_rig.py."""
import _hermetic  # noqa: F401,I001
import asyncio
import concurrent.futures
import contextlib
import fcntl
import json
import os
import pathlib
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, patch

from agentj import background_done, cloud, credential_revoke as cr, diskq, friends, provenance, serve, unanswered, wire
from agentj.state import State
from _say_rig import Disk, Rig
from _testtmp import TEST_TMP
from test_l1 import Phone, _host, _state
from test_vr_cloud_host_loop_stall_1222 import Pulse
from test_vr0323_say_early_receipt import _Agent, sid

SLOW, STALL = 5.0, 0.2
WORDS = "这次安装遇到了什么问题？"


@contextlib.contextmanager
def busy_disk(*ops):
    """Production's disk queue, and each of these operations takes 5 s from now on (the first one; the others are quick)."""
    with patch.multiple(diskq, LOOP_WAIT=_hermetic.DISKQ_LOOP_WAIT, BUFFER_FOR=_hermetic.DISKQ_BUFFER_FOR), Disk(ops) as disk:
        disk.once = True
        real, hit = time.sleep, threading.Event()

        def sleep(seconds):
            if seconds == SLOW:
                if hit.is_set():
                    return
                hit.set()
            real(seconds)
        with patch("_say_rig.time.sleep", sleep):
            disk.slow = SLOW
            yield hit


class LoopNeverWaits(unittest.IsolatedAsyncioTestCase):
    """5 s for one write, one lock, one unlink, at the places the ticket names."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.st = _state(tmp.name)
        link = {"api": "https://agentj.app/api", "host_id": wire.b64u(b"h" * 16), "tenant": {"slug": "sendfast", "name": "QA"},
                "linked_at": 1, "last_seq": 0, "via": "code"}
        cloud._write_cloud_file(self.st, link)
        self.q = {"host": link["host_id"], "seat": link["host_id"], "account": "sendfast", "channel": self.st.config()["channel"],
                  "epoch": 1, "fingerprints": [], "queries": []}
        self.h = serve.Host(self.st, events="jsonl", read_stdin=False)
        self.h._drop_device = AsyncMock()

    async def asyncTearDown(self):
        await diskq.aflush()

    def victim(self):
        cred, pub = wire.b64u(os.urandom(32)), os.urandom(32)
        self.st.pair_device(pub, "旧手机", os.urandom(32))
        self.st.set_passkey(pub, {"id": cred, "sc": 0})
        return pub, {**self.q, "fingerprints": ["m.agentj.app:" + cr.fingerprint(cred)]}

    async def stalled(self, ops, action):
        async with Pulse() as pulse:
            with busy_disk(*ops) as hit:
                out = action()
                if asyncio.iscoroutine(out):
                    await out
                await asyncio.sleep(0.05)
                self.assertTrue(await diskq.aflush())
                await asyncio.sleep(0.05)
        self.assertTrue(hit.is_set(), "the slow operation was on the way")
        print(f"\n  {self._testMethodName}: 主循环最长停顿 {pulse.worst * 1000:.0f} ms", file=sys.stderr)
        self.assertLessEqual(pulse.worst, STALL)

    async def test_write_revocations(self):
        pub, q = self.victim()
        await self.stalled(("replace",), lambda: self.h.credential_revocations.apply(q))
        self.assertFalse(State(self.st.root).is_allowed(pub))

    async def test_write_friends(self):
        store = friends.FriendStore(self.st)
        await self.stalled(("replace",), lambda: store.add_friend("f" * 22, "x", "pk", "m" * 22))
        self.assertIn("f" * 22, friends.FriendStore(self.st).friends())

    async def test_a_change_from_the_terminal_survives_two_writes_on_a_slow_disk(self):
        """vr-0334-integ1-1224: the first write is still going to the disk (it kept the other process's change) when the second one is made."""
        store, jobs = friends.FriendStore(self.st), []
        path = store._p("settings.json")
        store._ensure()
        path.write_text(json.dumps({"on": True, "owner": "x"}))

        def later(_lane, job, **_kw):
            jobs.append(job)
            done = concurrent.futures.Future()
            done.set_result(None)
            return done
        real = store._store

        def slow(p, data):
            if len(jobs) == 1:
                store.set_setting("owner", "b")
            real(p, data)
        with patch.object(friends.diskq, "later", later), patch.object(store, "_store", slow):
            store.set_setting("owner", "a")
            path.write_text(json.dumps({"on": False, "owner": "x"}))          # `agentj friends off`
            jobs[0]()
            jobs[1]()
        self.assertEqual(json.loads(path.read_text()), {"on": False, "owner": "b"})

    async def test_write_background_tasks(self):
        n = background_done.Notifier(self.h)
        await self.stalled(("replace",), n.save)

    async def test_write_unanswered(self):
        await self.stalled(("replace",), lambda: unanswered.note(self.h, type("S", (), {"turn": 1, "source": provenance.phone()}), "s"))

    async def test_lock_revocations(self):
        """Another process holds the allowlist's lock for 5 s."""
        pub, q = self.victim()
        fd = os.open(next(self.st.root.glob("devices*lock*")), os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        threading.Timer(SLOW, fcntl.flock, (fd, fcntl.LOCK_UN)).start()
        async with Pulse() as pulse:
            await self.h.credential_revocations.apply(q)
            await asyncio.sleep(0.05)                   # a loop that was held the whole time is counted now
        print(f"\n  {self._testMethodName}: 主循环最长停顿 {pulse.worst * 1000:.0f} ms", file=sys.stderr)
        self.assertLessEqual(pulse.worst, STALL)
        self.assertFalse(self.st.is_allowed(pub))

    async def test_unlink_unanswered(self):
        unanswered.note(self.h, type("S", (), {"turn": 1, "source": provenance.phone()}), "session-1")
        await diskq.aflush()
        self.assertTrue((self.st.root / unanswered.NAME).exists())
        await self.stalled(("unlink",), lambda: unanswered.clear(self.h))
        self.assertFalse((self.st.root / unanswered.NAME).exists())

    async def test_a_revocation_round_without_news_writes_nothing(self):
        pub, q = self.victim()
        r = self.h.credential_revocations
        r.poll = lambda *a: (200, {"snapshot": {}})
        with patch.object(cr, "snapshot", lambda *a, **kw: q):
            for _ in range(2):
                await r.sync(force=True)
            before = {p: p.stat().st_mtime_ns for p in self.st.root.glob("*.json")}
            for _ in range(5):
                await r.sync(force=True)
        await diskq.aflush()
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.st.root.glob("*.json")})
        self.assertFalse(self.st.is_allowed(pub))


class RocketTime(unittest.IsolatedAsyncioTestCase):
    """The 60 s turn / 50 messages figures are in the ticket's SCOPE; the same rig, shorter, guards them here."""

    async def burst(self, slow):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as d, Disk() as disk:
            async with Rig(d, turn=12) as rig:
                await rig.work()
                disk.slow, rig.stall = slow, 0.0
                taps = []
                for i in range(12):
                    taps.append(await rig.tap(rig.phones[0], f"第 {i + 1} 条：进展怎么样？"))
                    await asyncio.sleep(0.25)
                rows = await rig.answers(taps, 60)
                for x, _ in taps:                       # PROTOCOL §10.2: the page first, then the answer that names it
                    at = next(i for i, (_, o) in enumerate(rig.sent) if o.get("t") == "say_res" and o["sid"] == x)
                    turn = rig.sent[at][1]["turn"]
                    self.assertTrue(any(o.get("t") == "hist_turn" and o["turn"]["id"] == turn for _, o in rig.sent[:at]))
                pages = [o["turn"]["id"] for _, o in rig.sent if o.get("t") == "hist_turn"]
                first = list(dict.fromkeys(pages))
                self.assertEqual(first, sorted(first), "no gap: new pages arrive in order")
                stall, working = rig.stall, rig.h.agent.status == "working"
                disk.slow = 0.0
                await rig.until(lambda: any("第 12 条" in x for x in rig.heard()), 90)
                heard = "\n".join(rig.heard())
        self.assertTrue(working, "every answer came while the AI was still on its turn")
        self.assertTrue(all(o["ok"] and o["state"] == "queued" for _, o in rows))
        order = [heard.find(f"第 {i + 1} 条：") for i in range(12)]
        self.assertEqual(order, sorted(order), "in the order they were sent")
        self.assertEqual([heard.count(f"第 {i + 1} 条：") for i in range(12)], [1] * 12, "each exactly once")
        return [t for t, _ in rows], stall

    async def test_while_the_ai_works(self):
        times, _ = await self.burst(0.0)
        self.assertLess(max(times), 1.0)

    async def test_while_the_ai_works_on_a_busy_disk(self):
        times, stall = await self.burst(0.4)            # every fsync, rename, unlink and lock takes 0.4 s
        self.assertLess(statistics.median(times), 1.2)
        self.assertLess(max(times), 2.5)
        self.assertLessEqual(stall, STALL)


class Told(unittest.IsolatedAsyncioTestCase):
    """What the phone is told, when a record is slow, impossible, or its phone is gone."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.multiple(diskq, LOOP_WAIT=_hermetic.DISKQ_LOOP_WAIT, BUFFER_FOR=_hermetic.DISKQ_BUFFER_FOR))
        self.st, self.sent = _state(tmp.name), []
        self.ph = Phone(self.st)
        self.h = _host(self.st, self.sent)
        self.h.agent = _Agent(self.sent)
        self.h._model_set_flush = AsyncMock()
        self.s = serve.Session(cid=11, state="ready", device=self.ph.did, name="手机", pub=self.ph.pub, p33=True,
                               provenance=provenance.phone())
        self.h.sessions[11] = self.s

    async def asyncTearDown(self):
        await diskq.aflush()

    def answers(self, x):
        return [o for _, o in self.sent if o.get("t") == "say_res" and o["sid"] == x]

    async def settle(self, seconds=0.3):
        await asyncio.sleep(seconds)

    async def say(self, x, text=WORDS):
        await self.h._app(self.s, {"t": "say", "sid": x, "text": text, "ts": 0})
        await self.settle()

    async def test_no_answer_before_the_record_is_on_the_disk(self):
        x, gate, real = sid(), threading.Event(), os.fsync
        self.addCleanup(gate.set)

        def fsync(fd):
            gate.wait(10)
            real(fd)
        with patch.object(os, "fsync", fsync):
            task = asyncio.create_task(self.say(x))
            await asyncio.sleep(0.5)
            self.assertEqual(self.answers(x), [])
            self.assertEqual(self.h.agent.got, [])
            gate.set()
            await task
        self.assertTrue(self.answers(x)[0]["ok"])

    async def test_a_failed_write_is_no_success_and_the_same_message_can_be_sent_again(self):
        for name in ("history", "receipt"):
            with self.subTest(name):
                x, real = sid(), os.fsync
                want = "current.jsonl" if name == "history" else "say_receipts.jsonl"

                def fsync(fd, want=want):
                    if os.path.basename(os.readlink(f"/proc/self/fd/{fd}")) == want:
                        raise OSError(28, "No space left on device")
                    real(fd)
                got = len(self.h.agent.got)
                with patch.object(os, "fsync", fsync):
                    await self.say(x, WORDS + name)
                self.assertEqual([(o["ok"], o.get("why")) for o in self.answers(x)], [(False, "other")])
                self.assertEqual(len(self.h.agent.got), got)
                self.assertFalse([t for t in self.h.hist.turns.values() if t["src"].get("text") == WORDS + name])
                await self.say(x, WORDS + name)
                self.assertTrue(self.answers(x)[-1]["ok"], self.answers(x))
                await self.say(x, WORDS + name)
                self.assertEqual(self.answers(x)[-1]["why"], "dup")
                self.assertEqual(len(self.h.agent.got), got + 1)

    async def test_the_same_sid_while_its_record_is_being_written(self):
        x, gate, real = sid(), threading.Event(), os.fsync
        self.addCleanup(gate.set)

        def fsync(fd):
            gate.wait(10)
            real(fd)
        with patch.object(os, "fsync", fsync):
            tasks = [asyncio.create_task(self.say(x)) for _ in range(2)]
            await asyncio.sleep(0.2)
            gate.set()
            await asyncio.gather(*tasks)
        self.assertEqual(sorted((o["ok"], o.get("why")) for o in self.answers(x)), [(False, "dup"), (True, None)])
        self.assertEqual(len(self.h.agent.got), 1)

    async def test_a_removed_phone_is_refused_at_once(self):
        """While the disk still writes the removal, and for a message whose record was under way."""
        x, y, gate, real = sid(), sid(), threading.Event(), os.fsync
        self.addCleanup(gate.set)

        def fsync(fd):
            gate.wait(10)
            real(fd)
        with patch.object(os, "fsync", fsync):
            first = asyncio.create_task(self.say(x))
            await asyncio.sleep(0.1)
            gone = asyncio.create_task(self.h.revoke(self.ph.did))
            await asyncio.sleep(0.1)
            self.assertFalse(self.st.is_allowed(self.ph.pub), "refused from the moment it is asked for")
            await self.say(y)
            gate.set()
            await asyncio.gather(first, gone)
        await self.settle()
        self.assertEqual(self.h.agent.got, [])
        self.assertFalse([o for o in self.answers(y) if o["ok"]])
        self.assertFalse(State(self.st.root).is_allowed(self.ph.pub))

    async def test_the_steps_are_logged_without_the_words(self):
        x = sid()
        await self.say(x)
        self.assertTrue(set(self.answers(x)[0]["ms"]) >= {"wait", "recorded"})
        await self.h._app(self.s, {"t": "say_time", "sid": x, "sent": 3, "recv": 40, "res": 3900})
        self.st.log("end")
        diskq.flush()
        text = self.st.log_path.read_text()
        rows = {r["ev"]: r for r in map(json.loads, text.splitlines()) if r["ev"] in ("say_ack", "say_phone")}
        self.assertTrue({"wait_ms", "recorded_ms", "answered_ms"} <= set(rows["say_ack"]), rows)
        self.assertEqual((rows["say_phone"]["phone_sent_ms"], rows["say_phone"]["phone_res_ms"]), (3, 3900))
        self.assertNotIn(WORDS, text)


class Killed(unittest.TestCase):
    """SIGKILL the moment the phone has its receipt; the next serve goes on with the message, once."""

    def test_after_the_receipt(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as d:
            for phase, code in (("take", -signal.SIGKILL), ("resume", 0), ("again", 0)):
                r = subprocess.run([sys.executable, __file__, d, phase], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, code, f"{phase}: {r.stdout[-500:]}{r.stderr[-1500:]}")
                self.assertIn(phase + " ok", r.stdout)

    def test_after_a_message_was_taken_back(self):
        """「取消」 answered, then SIGKILL: the next serve does not bring the message back."""
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as d:
            for phase, code in (("cancel", -signal.SIGKILL), ("cancelled", 0)):
                r = subprocess.run([sys.executable, __file__, d, phase], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, code, f"{phase}: {r.stdout[-500:]}{r.stderr[-1500:]}")

    def test_while_handing_over(self):
        """Killed after the intent line, before anyone knows whether the AI saw it: never run twice, and the page says so."""
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as d:
            for phase, code in (("hand", -signal.SIGKILL), ("unsure", 0)):
                r = subprocess.run([sys.executable, __file__, d, phase], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, code, f"{phase}: {r.stdout[-500:]}{r.stderr[-1500:]}")


async def stage(root, phase):
    from agentj import say_path, upgrade_messages
    from agentj.browser_login import RequestPhone
    fixture = root / "fixture.json"
    if phase in ("take", "hand", "cancel"):
        st = _state(root)
        phone = Phone(st)
        fixture.write_text(json.dumps([phone.did, wire.b64u(phone.pub), sid()]))
    st = State(root / "s")
    device, pub, x = json.loads(fixture.read_text())
    events = []
    h = _host(st, events)
    h.agent = _Agent(events)
    s = serve.Session(cid=8, state="ready", device=device, pub=wire.unb64u(pub), p33=True, sign_pub=st.sign_key(device),
                      provenance=provenance.phone())
    h.sessions[8] = s
    s.login_phone = RequestPhone.from_session(h, s)
    upgrade_messages.unrecorded(h)
    h.receipts_restart()
    answers = lambda: [o for _, o in events if o.get("t") == "say_res"]  # noqa: E731

    async def say():
        await h._app(s, {"t": "say", "sid": x, "text": WORDS, "ts": 0})
        while not answers():
            await asyncio.sleep(0.005)
        return answers()[-1]

    with patch.object(h, "_setup_round_trip", AsyncMock()), patch.object(h, "_model_set_flush", AsyncMock()):
        if phase == "take":
            real = h.send_app

            async def send_app(session, obj):
                await real(session, obj)
                if obj.get("t") == "say_res":
                    assert obj["ok"], obj
                    print("take ok", flush=True)
                    os.kill(os.getpid(), signal.SIGKILL)
            h.send_app = send_app
            with patch.object(say_path, "prepare", AsyncMock()):
                await say()
                await asyncio.sleep(5)
        elif phase == "cancel":
            with patch.object(say_path, "prepare", AsyncMock()):
                assert (await say())["ok"]
                await h._app(s, {"t": "say_cancel", "sid": x})
                while not [o for _, o in events if o.get("t") == "say_cancel_res"]:
                    await asyncio.sleep(0.005)
                assert [o["r"] for _, o in events if o.get("t") == "say_cancel_res"] == ["cancelled"], events
            os.kill(os.getpid(), signal.SIGKILL)
        elif phase == "hand":
            assert (await say())["ok"]
            while not h.agent.got:
                await asyncio.sleep(0.005)
            await say_path.handing(h, h.agent.got[0])
            os.kill(os.getpid(), signal.SIGKILL)
        elif phase == "resume":
            page = next(t for t in h.hist.turns.values() if t["src"].get("text") == WORDS)
            await asyncio.gather(upgrade_messages.resume(h), upgrade_messages.resume(h))
            assert len(h.agent.got) == 1, h.agent.got
            send = h.agent.got[0]
            assert WORDS in send.text and send.turn == page["id"] and send.source == provenance.phone()
            await say_path.handing(h, send)
            h.cur_turn = send.turn
            h.say_delivered(send)
            h.agent_text("好了")
            h.agent_turn_end()
            assert (await say())["why"] == "dup"
            assert len(h.agent.got) == 1
        else:
            await upgrade_messages.resume(h)
            assert not h.agent.got
            assert (await say())["why"] == "dup"
            pages = [t for t in h.hist.turns.values() if t["src"].get("text") == WORDS]
            assert phase == "cancelled" or len(pages) == 1 and pages[0]["end"] != "open", pages
            assert not [p for p in pages if p["end"] == "open"], pages
            assert phase != "again" or pages[0]["reply"]["text"] == "好了"
            assert phase != "unsure" or pages[0]["reply"]["text"], "the page says that it may not have arrived"
    print(phase, "ok", flush=True)
    h.receipts.flush()
    await diskq.aflush()


if __name__ == "__main__":
    asyncio.run(stage(pathlib.Path(sys.argv[1]), sys.argv[2]))
