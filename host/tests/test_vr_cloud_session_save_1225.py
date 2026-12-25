"""vr-cloud-session-save-1225: writing down which conversation the AI is in never holds serve's loop, and the file always has one
whole version: the last one, also after a kill, a stop or a full disk."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentj import activity, agent as agents, diskq, todo_provenance, usage
from agentj.state import State
from _say_rig import Disk, Rig
from _testtmp import TEST_TMP
from test_l1 import _state
from test_vr_cloud_host_loop_stall_1222 import Pulse

SLOW, STALL = 1.0, 0.2
ACCOUNT = "0123abcd_"
A, B, C = ("aaaaaaaa-1111-4111-8111-%012d" % n for n in (1, 2, 3))


def production():
    """Production's patience with the disk (the test suite's own is 10 s)."""
    return patch.multiple(diskq, LOOP_WAIT=_hermetic.DISKQ_LOOP_WAIT, BUFFER_FOR=_hermetic.DISKQ_BUFFER_FOR)


def an_agent(st):
    a = agents.Agent.__new__(agents.Agent)
    a.kind = "claude"
    a.host = SimpleNamespace(st=st, lang="zh", preferences={}, clear_resume=Mock())

    async def drop():
        pass
    a.drop_conversation = drop
    return a


@contextlib.contextmanager
def versions(path):
    """Every version of this file that reached the disk, in order."""
    seen, real = [], os.replace

    def replace(src, dst, **kw):
        if str(dst) == str(path):
            seen.append(json.loads(pathlib.Path(src).read_text()))
        return real(src, dst, **kw)
    with patch.object(os, "replace", replace):
        yield seen


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.st = _state(tmp.name)
        self.a = an_agent(self.st)

    async def asyncTearDown(self):
        await diskq.aflush()

    def on_disk(self):
        return json.loads(self.st.agent_path.read_text())

    def told(self, pulse):
        print(f"\n  {self._testMethodName}: 主循环最长停顿 {pulse.worst * 1000:.0f} ms", file=sys.stderr)
        self.assertLess(pulse.worst, STALL)


class LoopNeverWaits(Base):
    """Every fsync, rename, delete and lock takes 1 s."""

    async def slowly(self, action):
        with production(), Disk() as disk:
            async with Pulse() as pulse:
                disk.slow = SLOW
                out = action()
                if asyncio.iscoroutine(out):
                    await out
                await asyncio.sleep(0.05)
                self.assertTrue(await diskq.aflush())
                await asyncio.sleep(0.05)
        self.told(pulse)

    async def test_the_ai_names_a_new_conversation(self):
        await self.slowly(lambda: self.a.record_session(A))
        self.assertEqual(self.on_disk(), {"claude": A})

    async def test_clear_and_its_undo(self):
        self.st.set_agent_session("claude", A)
        await diskq.aflush()
        await self.slowly(lambda: self.a.cmd_clear(""))
        self.assertEqual(self.on_disk(), {"claude.prev": A})
        await self.slowly(lambda: self.a.cmd_undo_clear(""))
        self.assertEqual(self.on_disk(), {"claude": A})

    async def test_what_a_clean_turn_wrote(self):
        host = SimpleNamespace(st=self.st)
        todo_provenance._state(host)["clean"]["td"] = "0" * 64
        await self.slowly(lambda: todo_provenance._save(host, todo_provenance._state(host)))
        self.assertEqual(json.loads((self.st.root / todo_provenance.FILE).read_text())["clean"], {"td": "0" * 64})

    async def test_the_lines_of_a_turn_in_the_activity_log_and_the_usage(self):
        real = os.open

        def slow(path, flags, *a, **kw):
            if ("/activity/" in str(path) or "/usage/" in str(path)) and flags & os.O_WRONLY:
                time.sleep(SLOW)
            return real(path, flags, *a, **kw)
        with production(), patch.object(os, "open", slow):
            async with Pulse() as pulse:
                activity.record(self.st, "turn_start", text="一")
                usage.record(self.st, "turn", {"in": 1, "out": 2})
                activity.record(self.st, "turn_end", secs=1)
                await asyncio.sleep(0.05)
                self.assertTrue(await diskq.aflush())
                await asyncio.sleep(0.05)
        self.told(pulse)
        self.assertEqual([r["k"] for r in reversed(activity.page(self.st)[0])], ["turn_start", "turn_end"])
        self.assertEqual([r["k"] for r in usage.rows(self.st, 1)], ["turn"])

    async def test_in_a_real_serve_while_the_ai_works(self):
        """The whole computer side of a turn, the conversation renamed three times on the way; then serve stops."""
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as d, Disk() as disk:
            async with Rig(d, turn=3) as rig:
                await rig.tap(rig.phones[0], "先热一下")     # one turn first: modules used for the first time are compiled on the loop
                await rig.until(lambda: any("先热一下" in x for x in rig.heard()) and rig.h.agent.status != "working")
                await asyncio.sleep(0.5)
                await rig.work()
                disk.slow, rig.stall = SLOW, 0.0
                for sid in (A, B, C):
                    rig.h.agent.record_session(sid)
                    self.assertEqual(rig.st.agent_session("claude"), sid)
                    await asyncio.sleep(0.1)
                self.assertEqual(rig.h.agent.status, "working")
                await rig.until(lambda: rig.h.agent.status != "working", 30)
                await asyncio.sleep(0.1)
                stall = rig.stall
                rig.h.agent.record_session(B)           # still on its way to the disk when serve is told to stop
                await asyncio.sleep(0.05)
                disk.slow = 0.0
                rig.h.stopping.set()
                await asyncio.wait_for(asyncio.shield(rig.run), 25)
                stopped = json.loads(rig.st.agent_path.read_text())
        print(f"\n  {self._testMethodName}: 主循环最长停顿 {stall * 1000:.0f} ms", file=sys.stderr)
        self.assertLess(stall, STALL)
        self.assertEqual(stopped["claude"], B, "serve waited for it before it ended")


class InOrder(Base):
    async def test_the_last_of_several_wins(self):
        gate, real = threading.Event(), os.fsync
        self.addCleanup(gate.set)

        def fsync(fd):
            gate.wait(10)
            real(fd)
        with production(), versions(self.st.agent_path) as seen, patch.object(os, "fsync", fsync):
            for sid in (A, B, C):
                self.a.record_session(sid)
                self.assertEqual(self.st.agent_session("claude"), sid, "this process knows at once")
                self.assertEqual(State(self.st.root).agent_session("claude"), sid)
                await asyncio.sleep(0.05)
            gate.set()
            self.assertTrue(await diskq.aflush())
        self.assertEqual(self.on_disk(), {"claude": C})
        ids = [v["claude"] for v in seen]
        self.assertEqual(ids, sorted(ids), "never an older one after a newer one")

    async def test_many_changes_from_the_loop_and_from_threads(self):
        with production():
            for i in range(40):
                self.a.record_session(f"{A}-{i}")
                await asyncio.to_thread(self.st.set_agent_session, "codex", f"{B}-{i}")
            self.assertTrue(await diskq.aflush())
        self.assertEqual(self.on_disk(), {"claude": f"{A}-39", "codex": f"{B}-39"})

    async def test_clear_is_never_half_on_the_disk(self):
        self.st.set_agent_session("claude", A)
        await diskq.aflush()
        with versions(self.st.agent_path) as seen:
            self.assertTrue((await self.a.cmd_clear("")).undo)
            await diskq.aflush()
            self.assertEqual(seen, [{"claude.prev": A}])
            del seen[:]
            await self.a.cmd_undo_clear("")
            await diskq.aflush()
            self.assertEqual(seen, [{"claude": A}])

    async def test_the_account_goes_with_its_conversation(self):
        self.a._start_account = ACCOUNT[:-1]
        with versions(self.st.agent_path) as seen:
            self.a.record_session(A)
            await diskq.aflush()
        self.assertEqual(seen, [{"claude": A, "claude.account": ACCOUNT + A}])

    async def test_another_process_keeps_its_change(self):
        """`agentj` in the terminal changes another harness's id while serve's write is under way."""
        gate, real = threading.Event(), os.fsync
        self.addCleanup(gate.set)

        def fsync(fd):
            gate.wait(10)
            real(fd)
        with production(), patch.object(os, "fsync", fsync):
            self.a.record_session(A)
            await asyncio.sleep(0.05)
            code = f"from agentj.state import State; import pathlib; State(pathlib.Path({str(self.st.root)!r})).set_agent_session('codex', {B!r})"
            p = await asyncio.create_subprocess_exec(sys.executable, "-c", code)
            await asyncio.sleep(1.0)
            gate.set()
            self.assertEqual(await asyncio.wait_for(p.wait(), 20), 0)
            await diskq.aflush()
        self.assertEqual(self.on_disk(), {"claude": A, "codex": B})


class FullDisk(Base):
    @contextlib.contextmanager
    def full(self):
        real = os.fsync

        def fsync(fd):
            if "agent.json" in os.readlink(f"/proc/self/fd/{fd}"):
                raise OSError(28, "No space left on device")
            real(fd)
        with patch.object(os, "fsync", fsync):
            yield

    def lines(self):
        diskq.flush()
        return [r for r in map(json.loads, self.st.log_path.read_text().splitlines()) if r["ev"] == "agent_session_save"]

    async def refused(self):
        self.st.set_agent_session("claude", A)
        await diskq.aflush()
        with production(), self.full():
            self.a.record_session(B)
            await diskq.aflush()
        self.assertEqual(self.on_disk(), {"claude": A}, "the old one, whole")
        self.assertEqual(self.st.agent_session("claude"), B)
        self.assertFalse(list(self.st.root.glob("*.tmp")))
        rows = await asyncio.to_thread(self.lines)
        self.assertEqual([(r["result"], r.get("errno")) for r in rows], [("failed", 28)])

    async def test_it_is_logged_and_the_next_turn_writes_it(self):
        await self.refused()
        self.a.record_session(B)                        # the same conversation again
        await diskq.aflush()
        self.assertEqual(self.on_disk(), {"claude": B})
        rows = await asyncio.to_thread(self.lines)
        self.assertEqual([(r["result"], r.get("retried")) for r in rows], [("failed", None), ("ok", 1)])

    async def test_a_stop_tries_once_more(self):
        await self.refused()
        self.st.save_agent_sessions(wait=False)         # what serve's stop calls
        await diskq.aflush()
        self.assertEqual(self.on_disk(), {"claude": B})

    async def test_a_command_in_the_terminal_hears_about_it(self):
        with self.full():
            with self.assertRaises(OSError):
                await asyncio.to_thread(self.st.set_agent_session, "claude", A)


class Ended(unittest.TestCase):
    """The process ends; the next one reads the file."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.st = _state(tmp.name)
        self.st.set_agent_session("claude", A)
        self.st.set_agent_session("claude.account", ACCOUNT + A)

    def child(self, phase):
        return subprocess.Popen([sys.executable, __file__, str(self.st.root), phase], stdout=subprocess.PIPE, text=True)

    def test_a_normal_end_waits_for_the_disk(self):
        p = self.child("end")
        self.assertEqual(p.communicate(timeout=30)[0], "named\n")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(State(self.st.root).agent_session("claude"), B)

    def test_killed_before_the_rename_leaves_the_old_one(self):
        p = self.child("held")
        self.assertEqual(p.stdout.readline(), "named\n")
        p.kill()
        self.assertEqual(p.wait(20), -signal.SIGKILL)
        p.stdout.close()
        self.assertEqual(json.loads(self.st.agent_path.read_text()), {"claude": A, "claude.account": ACCOUNT + A})

    def test_killed_at_any_moment_leaves_one_whole_version(self):
        seen = set()
        for i in range(12):
            before = self.st.agent_path.read_text()
            p = self.child("many")
            p.stdout.readline()
            until = time.monotonic() + 20
            while i % 2 and self.st.agent_path.read_text() == before and time.monotonic() < until:
                time.sleep(0.001)                       # on a busy computer the first write can take longer than every delay below
            time.sleep(0.01 + i * 0.007)
            p.kill()
            p.wait(20)
            p.stdout.close()
            d = json.loads(self.st.agent_path.read_text())
            self.assertEqual(ACCOUNT + d["claude"], d["claude.account"], "both from the same change")
            seen.add(d["claude"])
        self.assertGreater(len(seen), 1, "some were killed after a write")


async def stage(root, phase):
    st = State(pathlib.Path(root))
    if phase == "many":
        print("go", flush=True)
        a = an_agent(st)
        a._start_account = ACCOUNT[:-1]
        for n in range(100000):
            a.record_session(f"n{os.getpid()}-{n}")
            await asyncio.sleep(0)
        return
    real = os.fsync

    def fsync(fd):
        time.sleep(SLOW if phase == "end" else 60)
        real(fd)
    with production():
        os.fsync = fsync
        an_agent(st).record_session(B)
        print("named", flush=True)
        if phase == "held":
            await asyncio.sleep(60)


if __name__ == "__main__":
    asyncio.run(stage(*sys.argv[1:]))
