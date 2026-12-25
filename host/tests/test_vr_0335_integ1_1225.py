"""vr-0335-integ1-1225. A command that went to the background by itself after its time limit ends as what it was, not as 「结果不明」;
work started by a oneshot leaves no start job waiting in systemd; a job that waits for the one before it gives no reminder; and
serve's own stop keeps the conversation it just named, also when the disk stands still for 12 s."""
import _hermetic  # noqa: F401,I001
import asyncio
import hashlib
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
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock, patch

from agentj import background_done, busy, cli, completion_recovery, diskq, pending_cards, resource_policy, serve
from agentj.state import State
import test_vr_pending_cards_1224 as cards
from _testtmp import TEST_TMP
from test_l1 import _state

HERE = pathlib.Path(__file__).resolve().parent
A, B = ("aaaaaaaa-1111-4111-8111-%012d" % n for n in (1, 2))


# ---------------------------------------------------------------- a foreground command that ran past its time limit
SCOPE, SID, TID = "shared-claude", "fixture-session", "bhxftkj7k"


def words(tid=TID, status="completed", code=0):
    return (f"<task-notification>\n<task-id>{tid}</task-id>\n<status>{status}</status>\n"
            f'<summary>Background command "跑全套" {status} (exit code {code})</summary>\n</task-notification>')


def queued(op, text, at):
    return {"type": "queue-operation", "operation": op, "timestamp": at, "sessionId": SID, "content": text}


def attached(text, at, **kw):
    """What Claude Code 2.1 writes when a finished task reaches a turn that is still running."""
    return {"type": "attachment", "isSidechain": False, "timestamp": at, "sessionId": SID, "uuid": "u-1",
            "attachment": {"type": "queued_command", "prompt": text, "commandMode": "task-notification",
                           "origin": {"kind": "task-notification", "producer": "session-task"}, "timestamp": at, **kw}}


class RanPastItsTimeLimit(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = pathlib.Path(tmp.name)
        self.board = busy.Board(root)
        self.board.trusted = lambda: True
        self.transcript = root / "session.jsonl"
        self.transcript.write_text("")
        agent = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False, native_busy=lambda: False,
                                cfg={"session_mode": "own"})
        agent.submit = agent.q.put_nowait
        h = SimpleNamespace(st=SimpleNamespace(root=root, log=Mock()), busy=self.board, agent=agent, lang="zh",
                            stopped=lambda: False, _open_question=lambda: False, hist_add=Mock(return_value={"id": 1}))
        self.notice = background_done.Notifier(h)

    def hook(self, name, **kw):
        self.board.hook_event({"hook_event_name": name, "session_id": SID, "transcript_path": str(self.transcript), **kw}, SCOPE)

    def ran_over(self):
        self.hook("PostToolUse", tool_name="Bash", tool_input={"command": "make all", "description": "跑全套"},
                  tool_response={"backgroundTaskId": TID, "timedOutAfterMs": 120000})

    def write(self, *records):
        with self.transcript.open("a") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)

    async def loop_once(self, n):
        """serve's own busy_loop, one pass that is not the every-tenth-second one."""
        h = serve.Host.__new__(serve.Host)
        h.busy, h.agent, h.st, h.background_done = self.board, None, self.notice.host.st, self.notice
        h._card_file, h.busy_changed, h.theme_refresh = None, Mock(), lambda: False
        passes, real = [], asyncio.sleep

        async def sleep(s, *a):
            if s != 2:
                return await real(s, *a)
            passes.append(s)
            if len(passes) > n:
                raise asyncio.CancelledError
        with (patch.object(self.board, "refresh_outside", Mock()), patch.object(self.board, "refresh_cards", Mock()),
              patch.object(self.board, "sample_load", Mock()), patch.object(self.board, "refresh_sources", Mock()),
              patch.object(self.notice, "tick", Mock()), patch("asyncio.sleep", sleep)):
            yield_ = asyncio.create_task(h.busy_loop())
            await asyncio.wait([yield_])

    def now(self):
        return datetime.now(timezone.utc).isoformat()

    async def test_the_stop_waits_for_its_own_end_event(self):
        self.ran_over()
        self.hook("Stop", background_tasks=[])                     # it ended: Claude no longer lists it
        self.notice.collect()
        self.assertIsNone(self.notice.tick(now=time.time() + 9), "9 s later the transcript had not been read yet: nothing to say")
        self.write(queued("enqueue", words(), self.now()), attached(words(), self.now()))
        self.board.reconcile_claude(None)
        send = self.notice.tick(now=time.time())
        self.assertIn("退出码 0", send.text)
        self.assertNotIn("结果不明", send.text)
        self.assertTrue(self.notice.complete(send))
        self.assertIsNone(self.notice.tick(now=time.time() + 120), "once")

    async def test_a_stop_that_misses_a_task_reads_the_transcript_in_the_next_pass(self):
        self.ran_over()
        with patch.object(self.board, "reconcile_claude", wraps=self.board.reconcile_claude) as read:
            await self.loop_once(1)
            self.assertEqual(read.call_count, 1, "pass 0 is the regular one")
            self.hook("Stop", background_tasks=[{"id": TID, "type": "shell", "status": "running"}])
            self.assertFalse(self.board.look)
            self.hook("Stop", background_tasks=[])
            self.assertTrue(self.board.look)
            read.reset_mock()
            with patch.object(self.board, "look", True):
                pass
            await self.loop_once(2)
            self.assertGreaterEqual(read.call_count, 1)
            self.assertFalse(self.board.look)

    async def test_the_queue_entry_may_be_far_behind(self):
        """400 KB lay between the entry and its removal (task b0zomro7z): only the tail of the transcript is read."""
        self.ran_over()
        self.write(queued("enqueue", words(), self.now()), {"type": "assistant", "text": "x" * 400_000},
                   queued("remove", words(), self.now()), attached(words(), self.now()))
        self.board.reconcile_claude(None)
        self.assertEqual(self.notice_text().count("退出码 0"), 1)

    def notice_text(self):
        self.notice.collect()
        send = self.notice.tick(now=time.time())
        return send.text if send else ""

    async def test_no_end_event_is_still_reported_as_unknown(self):
        self.ran_over()
        self.hook("Stop", background_tasks=[])
        self.notice.collect()
        self.board.reconcile_claude(None)
        self.assertIn("结果不明", self.notice.tick(now=time.time() + background_done.NATIVE_EXIT_WAIT + 1).text)

    async def test_the_same_words_from_anyone_else_are_no_evidence(self):
        at = self.now()
        good = attached(words(), at)
        self.assertEqual(completion_recovery.native_ids(good), [TID])
        for bad in (attached(words(), at, origin={"kind": "human"}), attached(words(), at, commandMode="prompt"),
                    attached(words(), at, type="file"), attached(words(), at, origin=None), {**good, "isSidechain": True},
                    {**good, "attachment": None}, attached("看这个：" + words(), at), attached(None, at),
                    attached(words(status="running"), at)):
            self.assertEqual(completion_recovery.native_ids(bad), [], bad)
        self.assertEqual(completion_recovery.native_ids(attached([{"type": "text", "text": words()}], at)), [TID])


# ---------------------------------------------------------------- the scope of `agentj busy run` under a oneshot
class ScopeUnderAOneshot(unittest.TestCase):
    PARENT = "nightly.service"
    UNIT = f"agentj-work-{os.getpid()}.scope"

    def scope(self, state, *, starts=True, late=False):
        """→ (result, the calls). `starts`: the manager starts the scope at once; `late`: only while it is being cancelled."""
        calls, inside = [], []

        def run(argv, **kw):
            calls.append(argv)
            if "ActiveState" in argv:
                return subprocess.CompletedProcess(argv, 0, state + b"\n", b"")
            if "StartTransientUnit" in argv:
                if starts and (state != b"activating" or "After" not in argv):
                    inside.append(1)
                return subprocess.CompletedProcess(argv, 0, b'o "/org/freedesktop/systemd1/job/4711"\n', b"")
            if "CancelJob" in argv and late:
                inside.append(1)
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        real = pathlib.Path.read_text

        def read(path, *a, **kw):
            if str(path) != "/proc/self/cgroup":
                return real(path, *a, **kw)
            return f"0::/user.slice/user@1000.service/app.slice/{self.UNIT if inside else self.PARENT}\n"
        with (patch.object(resource_policy.os, "access", return_value=True), patch.object(resource_policy.subprocess, "run", run),
              patch.object(resource_policy.Path, "read_text", read), patch.dict(os.environ, {"AGENTJ_BUSY_KIND": "ceo"})):
            return resource_policy._work_scope(), calls

    def sent(self, calls, method):
        return [c for c in calls if method in c]

    def test_it_starts_while_the_oneshot_is_still_running(self):
        ok, calls = self.scope(b"activating")
        self.assertTrue(ok)
        start, = self.sent(calls, "StartTransientUnit")
        self.assertIn("BindsTo", start, "it still ends with its parent")
        self.assertNotIn("After", start)
        at = start.index("fail") + 1
        self.assertEqual(int(start[at]), sum(start[at + 1:].count(k) for k in ("Description", "PIDs", "CPUWeight", "IOWeight",
                                                                              "CollectMode", "BindsTo", "After")))
        self.assertFalse(self.sent(calls, "CancelJob"))

    def test_under_a_running_service_nothing_changes(self):
        ok, calls = self.scope(b"active")
        self.assertTrue(ok)
        start, = self.sent(calls, "StartTransientUnit")
        self.assertIn("After", start)
        self.assertEqual(start[start.index("fail") + 1], "7")

    def test_a_start_nobody_waits_for_is_taken_back(self):
        ok, calls = self.scope(b"active", starts=False)
        self.assertFalse(ok)
        cancel, = self.sent(calls, "CancelJob")
        self.assertEqual(cancel[-2:], ["u", "4711"])

    def test_a_start_that_won_the_race_counts(self):
        ok, calls = self.scope(b"active", starts=False, late=True)
        self.assertTrue(ok)


# ---------------------------------------------------------------- reminders about waiting work
class WaitsForTheJobBefore(unittest.TestCase):
    KEY = "run:000000000000"

    def host(self, **kw):
        item = {"key": self.KEY, "status": "queued", "since": 0, "pid": 45, **kw}
        launch = SimpleNamespace(lock=threading.Lock(), jobs={self.KEY: {"pid": 45, "proc_start": "s", "started": 0}})
        board = SimpleNamespace(outside=[item], launch=launch, evidence={self.KEY: {"source": {"pid": 45, "start": "s"}}})
        return item, SimpleNamespace(busy=board, agent=Mock(), stopped=lambda: False, lang="zh", hist_add=Mock(return_value={"id": 42}))

    def test_no_reminder_while_it_waits_as_asked(self):
        item, host = self.host(waiting_for="predecessor")
        for now in range(0, 7200, 60):
            busy.notify_queue(host, now)
        host.agent.submit.assert_not_called()
        del item["waiting_for"]                                    # the job before it is over; now the machine is full
        busy.notify_queue(host, 7200)
        busy.notify_queue(host, 7140 + busy.WARN_AFTER - 1)
        host.agent.submit.assert_not_called()
        busy.notify_queue(host, 7140 + busy.WARN_AFTER)
        busy.notify_queue(host, 9000)
        host.agent.submit.assert_called_once()

    def test_a_job_that_waits_for_the_machine_is_still_reported(self):
        _, host = self.host()
        busy.notify_queue(host, busy.WARN_AFTER)
        host.agent.submit.assert_called_once()

    def test_the_list_says_what_it_waits_for_and_nothing_else(self):
        old = time.time() - 3 * busy.WARN_AFTER
        tasks = [{"status": "queued", "since": old, "waiting_for": "predecessor"}, {"status": "queued", "since": old}]
        with patch.object(busy, "_capacity_at", return_value={"can_start": 1, "limited_by": None, "load1": 1, "mem_available_mib": 9}):
            busy._queue_details(tasks, None)
        self.assertEqual(["warning" in t for t in tasks], [False, True])
        self.assertIn("等待前序任务", busy._queue_text(tasks[0]))


# ---------------------------------------------------------------- serve's stop
class TheSameButtonAgain(cards.Base):
    """The list of what waits only remembers (#110): the owner's own second tap on a button is one more message, as in 0.33.4."""
    def test_the_same_remote_is_heard_every_time_and_another_one_is_not(self):
        async def go():
            host, s, t, sent = self.boot()
            a, tag = self.ask(host, cards.RUN), {"g": "r0"}
            async def tap(dev, text="执行"):
                return await self.say(host, dev, sent, cards.sid(), text=text, reply_to=a, pend={"id": a, **tag})
            self.assertTrue((await tap(s))["ok"])
            self.assertTrue((await tap(s))["ok"], "the command failed, he runs it again")
            self.assertEqual((await tap(t))["why"], "settled")
            host, s, t, sent = self.boot()                             # the same after a restart
            self.assertTrue((await tap(s))["ok"])
            self.assertEqual((await tap(t))["why"], "settled")
            self.assertEqual((len(host.agent.got), self.ids(host)), (1, []))
        asyncio.run(go())

    def test_two_quick_taps_while_the_first_is_on_its_way_in(self):
        async def go():
            host, s, _, sent = self.boot()
            a = self.ask(host)
            res = await asyncio.gather(*(self.say(host, s, sent, cards.sid(), reply_to=a, pend={"id": a, "g": "0"}) for _ in range(2)))
            self.assertEqual([r["ok"] for r in res], [True, True])
            self.assertEqual(len(host.agent.got), 2)
        asyncio.run(go())

    def test_one_of_two_taps_fails_and_the_other_one_still_stands(self):
        async def go():
            host, s, t, sent = self.boot()
            a, first, second = self.ask(host), cards.sid(), cards.sid()
            tag, p = {"id": a, "g": "0"}, host.pend
            self.assertEqual([p.begin(s.device, x, tag)[0] for x in (first, second)], [None, None])
            p.finish(tag, f"{a}:0", True, 77, s.device, second)
            p.finish(tag, f"{a}:0", False, None, s.device, first)
            self.assertEqual((self.ids(host), p.begin(t.device, cards.sid(), tag)[0]), ([], "settled"))
            b = self.ask(host)                                         # the other way round: nothing stands, so it waits again
            first, second = cards.sid(), cards.sid()
            tag, key = {"id": b, "g": "0"}, f"{b}:0"
            for x in (first, second):
                p.begin(s.device, x, tag)
            p.finish(tag, key, True, 78, s.device, first)
            p._lost(turn=78)
            self.assertEqual(self.ids(host), [], "the second is still on its way in")
            p.finish(tag, key, False, None, s.device, second)
            self.assertEqual(self.ids(host), [b])
            self.assertTrue((await self.say(host, t, sent, cards.sid(), reply_to=b, pend=tag))["ok"])
        asyncio.run(go())

    def test_one_of_two_answers_is_taken_back_and_the_other_one_still_stands(self):
        async def go():
            for order in (0, 1), (1, 0):
                for how in ("withdrawn", "never handed over"):
                    with self.subTest(how, order=order):
                        host, s, t, sent = self.boot()
                        a = self.ask(host)
                        tag = {"id": a, "g": "0"}
                        x = [cards.sid(), cards.sid()]
                        turns = [(await self.say(host, s, sent, i, reply_to=a, pend=tag))["turn"] for i in x]
                        for n, i in enumerate(order):
                            if how == "withdrawn":
                                host.hist_update(turns[i], end="stopped", card={"withdrawn": True})
                            else:
                                host.pend.unheard(s.device, x[i], turns[i])
                            self.assertEqual(self.ids(host), [a] if n else [])
                            if not n:
                                self.assertEqual((await self.say(host, t, sent, cards.sid(), reply_to=a, pend=tag))["why"], "settled")
                                self.assertEqual(self.ids(cards._host(self.st, [])), [], "and after a restart")
                        self.assertTrue((await self.say(host, t, sent, cards.sid(), reply_to=a, pend=tag))["ok"])
        asyncio.run(go())

    def test_neither_answer_arrives_and_the_page_waits_also_after_a_restart(self):
        async def go():
            for name, ends in (("one after the other", ("lost", "lost")), ("quickly", ("both",)), ("lost, then withdrawn", ("lost", "withdrawn"))):
                with self.subTest(name):
                    host, s, t, sent = self.boot()
                    a = self.ask(host)
                    tag = {"id": a, "g": "0"}

                    async def tap():
                        x = cards.sid()
                        return x, (await self.say(host, s, sent, x, reply_to=a, pend=tag))["turn"]

                    def lose(x, turn):
                        host.pend.unheard(s.device, x, turn)
                        host.hist_update(turn, end="failed", card={})
                    if ends == ("both",):
                        for got in [await tap(), await tap()]:
                            lose(*got)
                    else:
                        for end in ends:
                            x, turn = await tap()
                            lose(x, turn) if end == "lost" else host.hist_update(turn, end="stopped", card={"withdrawn": True})
                    self.assertEqual(self.ids(host), [a])
                    for _ in range(2):
                        host, s, t, sent = self.boot()
                        self.assertEqual(self.ids(host), [a], "nobody heard an answer")
                    self.assertTrue((await self.say(host, t, sent, cards.sid(), reply_to=a, pend=tag))["ok"])
                    self.assertEqual(self.ids(host), [])
        asyncio.run(go())

    def test_two_typed_answers_that_never_arrive(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            turns = [(await self.say(host, s, sent, cards.sid(), text=words, reply_to=a))["turn"] for words in ("发布", "快一点")]
            self.assertEqual(self.ids(host), [])
            for turn in turns:
                host.pend.unheard(s.device, None, turn)
                host.hist_update(turn, end="failed", card={})
            self.assertEqual(self.ids(host), [a])
            self.assertEqual(self.ids(self.boot()[0]), [a], "and after a restart")
        asyncio.run(go())

    def test_a_list_written_by_a_preview_is_read(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            turn = (await self.say(host, s, sent, cards.sid(), reply_to=a, pend={"id": a, "g": "0"}))["turn"]
            host.pend.unheard(s.device, None, turn)
            host.hist_update(turn, end="failed", card={})
            v = json.loads(host.pend.path.read_text())
            v["items"][str(a)]["not"] = turn                           # one number, and claims without `sids`
            v["claims"] = {f"{a}:0": {"dev": s.device, "sid": "x", "ok": True}}
            host.pend.path.write_text(json.dumps(v))
            host, s, t, sent = self.boot()
            self.assertEqual(self.ids(host), [a])
            self.assertTrue((await self.say(host, s, sent, cards.sid(), reply_to=a))["ok"], "typed under it")
            self.assertEqual(self.ids(host), [])
        asyncio.run(go())

    def test_a_restart_in_the_middle_of_the_second_tap(self):
        async def go():
            for name in ("no page yet", "its page is written"):
                with self.subTest(name):
                    host, s, t, sent = self.boot()
                    a = self.ask(host)
                    tag, x = {"id": a, "g": "0"}, cards.sid()
                    first = (await self.say(host, s, sent, cards.sid(), reply_to=a, pend=tag))["turn"]
                    if name == "no page yet":
                        host.pend.begin(s.device, x, tag)
                        host.hist_update(first, end="stopped", card={"withdrawn": True})
                        self.assertNotIn(a, self.ids(host), "the second is still on its way in")
                        host, s, t, sent = self.boot()
                        self.assertEqual(self.ids(host), [a], "it never came")
                    else:
                        with mock.patch.object(host.pend, "finish"):
                            await self.say(host, s, sent, x, reply_to=a, pend=tag)
                        host, s, t, sent = self.boot()
                        host.hist_update(first, end="stopped", card={"withdrawn": True})
                        self.assertNotIn(a, self.ids(host), "the second one stands")
                        self.assertEqual(host.pend.begin(t.device, cards.sid(), tag)[0], "settled")
        asyncio.run(go())

    def test_a_second_question_that_fails_does_not_bring_the_page_back(self):
        async def go():
            host, s, _, sent = self.boot()
            a = self.ask(host, "发布吗？\n[发布](reply:发布)\n\n通知吗？\n[通知](reply:通知)")
            self.assertTrue((await self.say(host, s, sent, cards.sid(), reply_to=a, pend={"id": a, "g": "0"}))["ok"])
            x, tag = cards.sid(), {"id": a, "g": "1"}
            host.pend.begin(s.device, x, tag)
            host.pend.finish(tag, f"{a}:1", False, None, s.device, x)
            self.assertEqual(self.ids(host), [])
        asyncio.run(go())

    def test_words_typed_on_the_same_remote_are_not_another_remote(self):
        async def go():
            host, s, t, sent = self.boot()
            a = self.ask(host)
            self.assertTrue((await self.say(host, s, sent, cards.sid(), reply_to=a))["ok"])
            self.assertEqual(self.ids(host), [])
            self.assertTrue((await self.say(host, s, sent, cards.sid(), reply_to=a, pend={"id": a, "g": "0"}))["ok"])
            self.assertEqual((await self.say(host, t, sent, cards.sid(), reply_to=a, pend={"id": a, "g": "0"}))["why"], "settled")
        asyncio.run(go())


class OneVeryLongLine(unittest.TestCase):
    def test_the_time_grows_with_the_length_only(self):
        n = 40_000
        for name, line in (("no question", "字" * n), ("half a picture", "![" * (n // 2)), ("half a link", "[a](" * (n // 4)),
                           ("open brackets", "[" * n), ("angle", "[a](<" * (n // 5)), ("ticks", "``a`" * (n // 4)), ("spaces", "a " * (n // 2)), ("buttons", "[好](reply:好)" * (n // 12)),
                           ("many lines", ("[a](" * 500 + "\n") * 100), ("200,000", "[" * 200_000)):
            with self.subTest(name):
                t0 = time.process_time()
                pending_cards.scan(line + "\n[好](reply:好)")
                self.assertLess(time.process_time() - t0, 2)

    def test_titles_stay_as_they_are(self):
        for text, title in (("先看这个。要发布吗？好的！\n[好](reply:好)", "要发布吗？"), ("第一？第二？\n[好](reply:好)", "第二？"), ("都好！?\n[好](reply:好)", "都好！?"),
                            ("[看 (这份)](https://a.example/b_(c))要发布吗？![图](x)\n[好](reply:好)", "看 (这份)要发布吗？"), ("没有问句\n[好](reply:好)", "没有问句"), ("字" * 5000 + "。真的要发布吗？\n[好](reply:好)", "真的要发布吗？")):
            self.assertEqual(pending_cards.scan(text)["title"], title)


class ServeStops(unittest.TestCase):
    """`agentj serve` itself in a process of its own, ended the way systemd ends it; the disk stands still from the moment the AI
    named a new conversation."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.st = _state(str(self.dir / "s"))
        self.st.set_agent_session("claude", A)

    def stop(self, stall, what="agent.json"):
        home = self.dir / "home"
        (home / ".config").mkdir(parents=True)
        env = {**os.environ, "HOME": str(home), "AGENTJ_STATE_DIR": str(self.st.root), "PYTHONPATH": str(HERE.parent),
               **{f"XDG_{k}_HOME": str(home / v) for k, v in (("CONFIG", ".config"), ("STATE", ".local/state"),
                                                              ("DATA", ".local/share"), ("CACHE", ".cache"))}}
        with (self.dir / "err").open("w") as err:
            p = subprocess.Popen([sys.executable, __file__, str(stall), what], env=env, cwd=home, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=err, text=True)
        try:
            for line in p.stdout:
                if line == "named\n":
                    break
            else:
                self.fail((self.dir / "err").read_text()[-3000:])
            t0 = time.monotonic()
            p.send_signal(signal.SIGTERM)
            p.wait(30)
            took = time.monotonic() - t0
        finally:
            p.kill()
            p.wait(5)
            p.stdout.close()
        print(f"\n  {self._testMethodName}: 停了 {took:.1f} 秒", file=sys.stderr)
        self.assertEqual(p.returncode, 0, (self.dir / "err").read_text()[-3000:])
        self.assertLess(took, 20, "systemd and launchd kill it after 20 s")
        return took

    def saves(self):
        return [r for r in map(json.loads, self.st.log_path.read_text().splitlines()) if r["ev"] == "agent_session_save"]

    def on_disk(self):
        return json.loads(self.st.agent_path.read_text())

    def test_12_s_of_a_disk_that_stands_still_lose_nothing(self):
        self.stop(12)
        self.assertEqual(self.on_disk(), {"claude": B})
        self.assertEqual(self.saves(), [])

    def test_a_disk_that_never_answers_ends_it_in_time_and_says_so(self):
        self.stop(60)
        self.assertEqual(self.on_disk(), {"claude": A}, "the old one, whole")
        self.assertEqual([r["result"] for r in self.saves()], ["timeout"])

    def test_anything_else_still_gets_5_s(self):
        took = self.stop(60, "other.json")
        self.assertEqual(self.on_disk(), {"claude": B})
        self.assertLess(took, serve.STOP_FLUSH + diskq.LOOP_END_FLUSH + 3)

    def test_the_limits_are_in_order(self):
        self.assertLess(serve.STOP_FLUSH, serve.STOP_SESSION)
        self.assertLess(serve.STOP_SESSION, cli.SERVE_EXIT_GRACE)


def child(stall, what):
    real, on, up = os.fsync, [], asyncio.Event()

    def fsync(fd):
        if on and what in os.readlink(f"/proc/self/fd/{fd}"):
            time.sleep(stall)
        real(fd)
    os.fsync = fsync
    diskq.LOOP_WAIT, diskq.BUFFER_FOR = _hermetic.DISKQ_LOOP_WAIT, _hermetic.DISKQ_BUFFER_FOR
    run = serve.Host.run

    async def named(host):
        while host.post_q is None or not host.st.sock_path.exists():
            await asyncio.sleep(0.05)
        await up.wait()                                                # started: all that is left is to be stopped
        on.append(1)
        host.st.set_agent_session("claude", B)
        if what != "agent.json":
            diskq.save(host.st.root / what, b"{}")
        await asyncio.sleep(0.1)
        print("named", flush=True)

    async def both(host):
        main, wait = asyncio.current_task(), host.stopping.wait

        async def waiting():
            if asyncio.current_task() is main:
                up.set()
            return await wait()
        host.stopping.wait = waiting
        task = asyncio.create_task(named(host))
        await run(host)
        await task
    serve.Host.run = both
    cli.main(["serve", "--events", "quiet", "--no-stdin"])


if __name__ == "__main__":
    child(float(sys.argv[1]), sys.argv[2])
