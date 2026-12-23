"""vr-cloud-host-loop-stall-1222: history and ledger work that grows with use must not hold serve's event loop, and a serve
that only paused must not be reported to the phone as not responding."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP  # noqa: E402

import asyncio
import contextlib
import datetime as dt
import json
import os
import pathlib
import socket
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentj import avatar_log, background_done, busy, channel_context, heartbeat, history, privacy, recall, shared_codex
from agentj import rescue_watchdog as rw
from test_l1 import _state
from test_p332_watchdog import Base as WatchdogBase, Phone, Relay4001, _run, _stop, _wait

STALL = 0.2


class Pulse:
    """The longest time the event loop did not run, measured from inside it."""
    def __init__(self):
        self.worst = 0.0

    async def _beat(self):
        while True:
            at = time.monotonic()
            await asyncio.sleep(0.002)
            self.worst = max(self.worst, time.monotonic() - at - 0.002)

    async def __aenter__(self):
        self.task = asyncio.create_task(self._beat())
        await asyncio.sleep(0.02)
        self.worst = 0.0
        return self

    async def __aexit__(self, *exc):
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task


def old_search(turns, limit):
    """recall.search as it was on main (eb310a7) for an empty query: every page redacted, then sorted, then cut."""
    def cut(s):
        s = " ".join(s.split())
        return s if len(s) <= 300 else s[:300] + "…"

    def who(src):
        k = src.get("k") if isinstance(src.get("k"), str) else "?"
        name = privacy.redact(src.get("name") if isinstance(src.get("name"), str) else "")
        return (k + (":" + name[:64] if name else ""))[:80]
    out, seen = [], set()
    for t, archived in turns:
        if t["id"] in seen:
            continue
        seen.add(t["id"])
        src, reply, ts = t["src"], t["reply"], t.get("ts") or 0
        out.append({"id": t["id"], "ts": int(ts), "time": dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M") if ts else "",
                    "who": who(src), "said": cut(privacy.redact(src.get("text") or "")),
                    "reply": cut(privacy.redact(reply.get("text") or "")), "archived": archived})
    out.sort(key=lambda h: (h["ts"], h["id"]), reverse=True)
    return out[:limit]


def old_index(srv):
    hits = old_search(srv.turns(), 50)
    row = {"v": 1, "root": str(srv.work), "epoch": srv.host.hist.epoch, "hits": hits}
    while len(json.dumps(row, ensure_ascii=False).encode()) > recall.INDEX_MAX and hits:
        hits.pop()
    return row


async def settled(srv):
    while (task := getattr(srv, "_task", None)) is not None and not task.done():
        await asyncio.wait({task})


class RecallBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "work").mkdir()
        self.st = _state(self.root)
        env = patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)

    def server(self):
        self.hist = history.History(self.st)
        self.srv = recall.Server(SimpleNamespace(st=self.st, hist=self.hist, agent_cfg={"dir": str(self.root / "work")}))
        self.srv.start_index()
        return self.srv

    def index(self):
        return json.loads(self.srv.index_path.read_text())


WORDS = "主机历史很长 每次收发都要更新索引 see /home/leo/project/x.py and https://example.com/a/b?c=1 build 20261222 ok。\n"


def long_text(n, seed):
    return (f"第 {seed} 条 " + WORDS * (n // len(WORDS) + 1))[:n]


class LongHistory(RecallBase):
    def test_twenty_changes_on_2000_pages_never_hold_the_loop(self):
        d = self.st.root / "history"
        (d / "archive").mkdir(parents=True)

        def page(i):
            return {"id": i, "ts": 1_760_000_000_000 + i * 1000, "src": {"k": "phone", "name": "iPhone", "text": long_text(400, i)},
                    "reply": {"text": long_text(3600, i)}, "end": "done"}
        files = [d / "archive" / f"{n}-20261222T00000{n}Z.jsonl" for n in range(3)] + [d / "current.jsonl"]
        total = 0
        for n, p in enumerate(files):
            pages = [page(i) for i in range(n * 500 + 1, n * 500 + 501)]
            total += sum(len(t["src"]["text"]) + len(t["reply"]["text"]) for t in pages)
            p.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in pages))
        self.assertGreaterEqual(total, 8_000_000)

        async def go():
            srv = self.server()
            await settled(srv)
            async with Pulse() as pulse:
                for i in range(20):
                    if i % 2:
                        self.hist.update(tid, append="又写了一段 " + long_text(500, i), end="done")
                    else:
                        tid = self.hist.add({"k": "phone", "text": f"新消息 {i}"}, "", "open")["id"]
                    await asyncio.sleep(0.005)
                    self.assertLessEqual(pulse.worst, STALL, f"change {i} held the loop {pulse.worst:.2f} s")
                await settled(srv)
            self.assertLessEqual(pulse.worst, STALL)
            self.assertEqual(self.index(), old_index(srv))
            await srv.stop()
        asyncio.run(go())

    def test_changes_that_come_together_are_exported_once(self):
        async def go():
            srv = self.server()
            await settled(srv)
            with patch.object(recall.os, "replace", wraps=os.replace) as published:
                for i in range(20):
                    self.hist.add({"k": "phone", "text": f"m{i}"}, "r", "done")
                await settled(srv)
            exports = [c for c in published.call_args_list if c.args[-1] == "index.json"]
            self.assertLessEqual(len(exports), 2)
            self.assertEqual(self.index(), old_index(srv))
            await srv.stop()
        asyncio.run(go())

    def test_archives_that_come_and_go_give_the_same_index_as_before(self):
        async def go():
            srv = self.server()
            for n in range(90):
                self.hist.add({"k": "phone", "text": f"m{n}"}, "r" * n, "done", ts=1_760_000_000_000 + (n * 37 % 90) * 1000)
                if n in (20, 45, 70):
                    self.hist.reset()
                if n == 72:
                    self.hist.undo_reset()
                if n % 9 == 0:
                    await settled(srv)
                    self.assertEqual(self.index(), old_index(srv), n)
            await settled(srv)
            self.assertEqual(self.index(), old_index(srv))
            await srv.stop()
        asyncio.run(go())


class Search(unittest.TestCase):
    PAGES = [({"id": i, "ts": 1_760_000_000_000 + (i * 7 % 40) * 1000, "src": {"k": "phone", "name": "iPad", "text": f"say {i}"},
               "reply": {"text": f"unique reply {i}"}}, i % 3 == 0) for i in range(40)]

    def test_only_the_pages_returned_are_redacted_and_only_once(self):
        getattr(recall, "_cache", {}).clear()
        with patch.object(privacy, "redact", wraps=privacy.redact) as redact:
            first = recall.search(self.PAGES, limit=5)
            self.assertLessEqual(redact.call_count, 15)
            before = redact.call_count
            self.assertEqual(recall.search(self.PAGES, limit=5), first)
            self.assertEqual(redact.call_count, before, "the same text again comes from the cache")
        self.assertEqual(first, old_search(self.PAGES, 5))

    def test_the_cache_is_bounded_and_keeps_no_plain_text(self):
        for i in range(recall.CACHE_MAX + 50):
            recall._redacted(f"password: hunter{i}hunter{i}")
        self.assertLessEqual(len(recall._cache), recall.CACHE_MAX)
        self.assertNotIn("hunter", repr(list(recall._cache.items())))

    def test_filters_are_unchanged(self):
        self.assertEqual([h["id"] for h in recall.search(self.PAGES, "UNIQUE 13")], [13])
        self.assertEqual(recall.search(self.PAGES, "nothing-like-it"), [])
        self.assertEqual(recall.search(self.PAGES, date="2001-01-01"), [])
        self.assertEqual(len(recall.search(self.PAGES, days=1, now=1_760_000_030)), 10)


class Secrets(RecallBase):
    KEYS = {
        "openai": "sk-" + "proj-" + "Ab3" * 14, "github": "ghp" + "_" + "a1B2" * 9, "aws": "AK" + "IA" + "Q7X2M4P9R1T6W3Z8",
        "google": "AI" + "za" + "Sy0" * 11 + "Zz", "anthropic": "sk-" + "ant-" + "x9Y8" * 8, "slack": "xox" + "b-" + "12345678-abcdef99",
        "jwt": "ey" + "J" + "hbGciOi1.ey" + "Jzdwif0x1.c2lnbmF0dXJl9", "telegram": "123456789" + ":" + "Aa1_" * 8 + "Bcd",
        "entropy": "q7Zp0Lk3Vb9Xs2Wd8Rf5Tg1Yh6Uj4MnQ",
    }

    def test_no_key_reaches_the_index_or_a_result_also_across_the_cut(self):
        async def go():
            srv = self.server()
            for key in self.KEYS.values():
                for lead in (0, 250, 270, 285, 292, 299):
                    text = ("字" * lead + " " + key + " 之后") if lead else key
                    self.hist.add({"k": "phone", "name": "p " + key, "text": text}, text, "done")
                await settled(srv)
                shown = self.srv.index_path.read_text() + json.dumps(
                    [recall.search(srv.turns(), limit=50), recall.search(srv.turns(), key[:12], limit=50)], ensure_ascii=False)
                self.assertIn("<red", shown)
                for at in range(0, len(key) - 7):
                    self.assertNotIn(key[at:at + 8], shown)
                self.assertEqual(self.index(), old_index(srv))
            await srv.stop()
        asyncio.run(go())


class Cleared(RecallBase):
    """A clear lands while a worker is still redacting the pages that are being cleared."""
    OLD = "很旧的一段话"

    def during_an_export(self, act, check):
        entered, release = threading.Event(), threading.Event()
        real = privacy.redact

        def slow(text, *a, **kw):
            if self.OLD in text and threading.current_thread() is not threading.main_thread():
                entered.set()
                release.wait(20)
            return real(text, *a, **kw)

        async def go():
            srv = self.server()
            self.hist.add({"k": "phone", "text": "第一条"}, "", "done")
            await settled(srv)
            with patch.object(privacy, "redact", slow):
                self.hist.add({"k": "phone", "text": self.OLD}, self.OLD + "!", "done")
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 5), "the export is made by a worker thread")
                    result = act(srv)
                    if asyncio.iscoroutine(result):
                        result = asyncio.create_task(result)
                        await asyncio.sleep(0.05)
                    self.assertFalse(srv.index_path.exists() and self.OLD in srv.index_path.read_text())
                    if srv.index_path.exists():
                        self.assertNotIn("第一条", srv.index_path.read_text(), "the export before the clear is gone at once")
                finally:
                    release.set()
                if result.__class__ is asyncio.Task:
                    await result
                await settled(srv)
            await asyncio.sleep(0.05)
            check(srv)
            await srv.stop()
        recall_cache = getattr(recall, "_cache", {})
        recall_cache.clear()
        asyncio.run(go())

    def test_purge(self):
        def check(srv):
            self.assertEqual(self.index(), {"v": 1, "root": str(srv.work), "epoch": self.hist.epoch, "hits": []})
        self.during_an_export(lambda srv: self.hist.purge() and None, check)

    def test_clear_keeps_only_the_archive_of_the_new_epoch(self):
        def check(srv):
            self.assertEqual(self.index(), old_index(srv))
            self.assertTrue(all(h["archived"] for h in self.index()["hits"]))
        self.during_an_export(lambda srv: self.hist.reset() and None, check)

    def test_history_off(self):
        def off(srv):
            srv.host.hist = history.History(self.st, on=False)
            srv.bind_history()
        self.during_an_export(off, lambda srv: self.assertFalse(srv.index_path.exists()))

    def test_shutdown(self):
        self.during_an_export(lambda srv: srv.stop(), lambda srv: self.assertFalse(srv.index_dir.exists()))

    def test_clears_at_random_moments_leave_the_index_of_the_end(self):
        async def go():
            srv = self.server()
            for n in range(60):
                self.hist.add({"k": "phone", "text": f"page {n} " + long_text(2000, n)}, "", "done")
                await asyncio.sleep(n % 5 * 0.003)
                if n % 7 == 6:
                    self.hist.purge()
            self.hist.purge()
            await settled(srv)
            self.assertEqual(self.index()["hits"], [])
            self.assertEqual(self.index()["epoch"], self.hist.epoch)
            await srv.stop()
        asyncio.run(go())


def ledger_host(root, enabled=True):
    st = SimpleNamespace(root=pathlib.Path(root), log=Mock())
    agent = SimpleNamespace(status="working", q=asyncio.Queue(), is_down=lambda: False)
    agent.submit = agent.q.put_nowait
    h = SimpleNamespace(st=st, lang="zh", agent=agent, busy=busy.Board(st.root), stopped=lambda: False,
                        preferences={"background_done": {"enabled": enabled}}, _open_question=lambda: False, hist_add=Mock(return_value={"id": 1}))
    h.background_done = background_done.Notifier(h)
    return h


class Ledger(unittest.TestCase):
    TAIL = "Traceback：第 42 行失败 at step build\n" * 60

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        (self.root / "busy").mkdir()
        self.path = self.root / "busy" / "completion.json"

    def row(self, i, **kw):
        return {"label": f"任务 {i}", "since": 100.0 + i, "ended": 200.0 + i, "exit_code": i % 3, "report": f"/tmp/REPORT-{i}.md",
                "foreign": True, "delivery": "unfinished", "delivery_reason": "exit_not_successful", "log_tail": self.TAIL[-2048:],
                "report_path": f"/tmp/REPORT-{i}.md", "task_id": f"run:{i:012x}", "generation": None, **kw}

    def write(self, rows):
        self.path.write_text(json.dumps({"pending": rows, "seen": list(rows)[-512:], "last_sent": 5, "starts": {}, "stalls": {},
                                         "harness": {}}, ensure_ascii=False))

    def reopened(self, h):
        h.background_done = background_done.Notifier(h)
        return h.background_done.pending

    def test_a_grown_file_shrinks_and_loses_nothing_untold(self):
        rows = {f"{i:064x}": self.row(i, **({"notice_attempted": True, "notice_readback": True} if i % 4 else {})) for i in range(2000)}
        untold = {k: v for k, v in rows.items() if "notice_readback" not in v}
        self.write(rows)
        before = self.path.stat().st_size
        self.assertGreater(before, 4_000_000)
        h = ledger_host(self.root)
        h.background_done.collect()
        self.assertLess(self.path.stat().st_size, before / 8)
        kept = self.reopened(h)
        self.assertEqual(list(kept), list(untold), "every result nobody was told about, in order; the told ones made room")
        for k, v in kept.items():
            self.assertEqual({**v, "log_tail": None}, {**untold[k], "log_tail": None})
            self.assertTrue(untold[k]["log_tail"].endswith(v["log_tail"]) and v["log_tail"])
        for k in list(kept)[-64:]:
            self.assertEqual(kept[k]["log_tail"], untold[k]["log_tail"], "the newest keep their whole log tail")
        self.assertEqual(h.background_done.last_sent, 5)

    def test_told_results_are_kept_up_to_the_cap_newest_last(self):
        rows = {f"{i:064x}": self.row(i, notice_readback=True) for i in range(2000)}
        self.write(rows)
        h = ledger_host(self.root)
        h.background_done.collect()
        self.assertEqual(list(self.reopened(h)), list(rows)[-background_done.PENDING_MAX:])
        small = self.path.stat().st_mtime_ns
        h.background_done.collect()
        self.assertEqual(self.path.stat().st_mtime_ns, small, "nothing changed: nothing is written")

    def test_a_told_result_in_the_recovery_book_is_left_to_the_step_that_settles_both(self):
        self.write({f"{i:064x}": self.row(i, notice_readback=True) for i in range(300)})
        h = ledger_host(self.root)
        first = next(iter(h.background_done.pending))
        h.background_done.recovery.rows[first] = {"state": "awaiting_owner_verification"}
        h.background_done._shrink()
        self.assertIn(first, h.background_done.pending)
        self.assertEqual(len(h.background_done.pending), background_done.PENDING_MAX)

    def test_2000_untold_results_are_all_kept_and_quick_to_use(self):
        self.write({f"{i:064x}": self.row(i) for i in range(2000)})
        before = self.path.stat().st_size
        h = ledger_host(self.root)

        async def go():
            async with Pulse() as pulse:
                await h.background_done.prepare()
                h.background_done.tick()
                h.busy.finish(busy.item("run:0123456789ab", "QA", "ceo", "one more", since=300), 1, 400)
                await h.background_done.prepare()
                h.background_done.tick()
            self.assertLessEqual(pulse.worst, STALL)
        asyncio.run(go())
        self.assertEqual(len(self.reopened(h)), 2001)
        self.assertLess(self.path.stat().st_size, before / 3)

    def test_many_jobs_ending_together_do_not_hold_the_loop(self):
        tail = "step 12 of /home/leo/build failed: see https://example.com/log/12 token=" + "A1b2" * 12 + "\n"
        for i in range(256):
            busy.write_finished(self.root, {**busy.item(f"run:{i:012x}", "QA", "ceo", f"job {i}", since=100, report=f"/tmp/r{i}.md"),
                                            "log_tail": tail * 20}, 1)
        h = ledger_host(self.root)
        with patch.object(privacy, "redact", wraps=privacy.redact) as redact:
            busy.finished_items(self.root)
            seen = redact.call_count
            again = busy.finished_items(self.root)
            self.assertEqual(redact.call_count, seen, "a receipt that waits is not redacted again on every scan")
        self.assertEqual(len(again), 256)

        async def go():
            await asyncio.to_thread(h.busy.refresh_outside, False)
            self.assertEqual(len(h.busy.finished), 256)
            async with Pulse() as pulse:
                await h.background_done.prepare()
            self.assertLessEqual(pulse.worst, STALL)
        asyncio.run(go())
        rows = self.reopened(h)
        self.assertEqual(len(rows), 256)
        self.assertNotIn("A1b2A1b2", self.path.read_text())
        self.assertEqual({v["task_id"] for v in rows.values()}, {f"run:{i:012x}" for i in range(256)})


    def test_notices_off_an_idle_poll_writes_nothing(self):
        self.write({f"{i:064x}": self.row(i) for i in range(600)})
        h = ledger_host(self.root, enabled=False)
        self.assertFalse(h.background_done.enabled())
        for _ in range(6):                 # the recovery book may take the old rows over in a few rounds: real changes
            h.background_done.tick()
        first = self.path.read_bytes()
        with patch.object(background_done, "_write_private", wraps=background_done._write_private) as write:
            for _ in range(5):
                h.background_done.tick()
        self.assertEqual(write.call_count, 0)
        self.assertEqual(self.path.read_bytes(), first)
        self.assertLess(len(first), 200_000)
        h.busy.finish({**busy.item("run:0123456789ab", "QA", "ceo", "one more", since=300), "foreign": True}, 1, 400)
        h.background_done.tick()
        self.assertNotEqual(self.path.read_bytes(), first, "a real change is still written")

    def test_a_failed_write_is_tried_again_by_the_next_poll(self):
        self.write({f"{i:064x}": self.row(i) for i in range(200)})
        h = ledger_host(self.root, enabled=False)
        h.background_done.recovery.capture_due = lambda: False
        with patch.object(background_done, "_write_private", side_effect=OSError(28, "no space")):
            with self.assertRaises(OSError):
                h.background_done.tick()
        h.background_done.tick()
        rows = json.loads(self.path.read_text())["pending"]
        self.assertEqual(len(rows), 200)
        self.assertTrue(all(v["notice_suppressed"] for v in rows.values()))

    def test_notices_off_results_are_bounded_and_lose_their_log_tail(self):
        rows = {f"{i:064x}": self.row(i, **({"notice_suppressed": True} if i < 500 else {})) for i in range(600)}
        self.write(rows)
        h = ledger_host(self.root, enabled=False)
        h.background_done.recovery.capture_due = lambda: False        # its book is full: nothing leaves that way
        h.background_done.tick()
        kept = self.reopened(h)
        self.assertEqual(list(kept), list(rows)[-background_done.PENDING_MAX:])
        self.assertTrue(all(v["notice_suppressed"] and "log_tail" not in v for v in kept.values()))

    def test_untold_results_stay_when_rows_with_notices_off_make_room(self):
        rows = {f"{i:064x}": self.row(i, **({"notice_suppressed": True} if i % 2 else {})) for i in range(800)}
        self.write(rows)
        h = ledger_host(self.root)
        h.background_done.collect()
        self.assertEqual(list(self.reopened(h)), [k for k, v in rows.items() if "notice_suppressed" not in v])

    def test_notices_on_again_do_not_send_what_ended_while_they_were_off(self):
        self.write({f"{i:064x}": self.row(i, foreign=None) for i in range(600)})
        h = ledger_host(self.root, enabled=False)
        for i in range(3):
            h.busy.finish(busy.item(f"run:{i:012x}", "QA", "ceo", f"while off {i}", since=300), 0, 400)
            h.background_done.tick()
        for restart in (False, True):
            if restart:
                self.reopened(h)
            h.preferences = {"background_done": {"enabled": True}}
            h.agent.status = "idle"
            self.assertTrue(h.background_done.ready())
            for n in range(20):
                self.assertIsNone(h.background_done.tick(now=10_000 + n * 61))
            self.assertTrue(h.agent.q.empty())
        h.busy.finish(busy.item("run:0123456789ab", "QA", "ceo", "after", since=500), 0, 600)
        send = h.background_done.tick(now=20_000)
        self.assertIsNotNone(send, "what ends from now on is told")
        self.assertEqual(len(send.background_done_ids), 1)


class ReportInARedactedFolder(unittest.TestCase):
    """The stored working folder is redacted; a random folder name in it can be gone, and the report was then never found."""
    def test_the_wrapper_finds_its_report(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as tmp:
            work = pathlib.Path(tmp) / "srv-tmpAb3x" / "aj0313-1fwzp266" / "K7qLm2Xv9RtB4wZn8PdY3sHc6JgF" / "work"
            work.mkdir(parents=True)
            back = os.getcwd()
            self.addCleanup(os.chdir, back)
            os.chdir(work)
            it = busy.item("run:0123456789ab", "QA", "temp", "x", pid=os.getpid(), report="R.md", cwd=os.getcwd())
            self.assertNotIn("K7qLm2Xv9RtB4wZn8PdY3sHc6JgF", it["cwd"], "the folder is still stored redacted")
            self.assertEqual(busy.delivery_status(it, 0)["delivery"], "unfinished")
            pathlib.Path("R.md").write_text("done\n")
            self.assertEqual(busy.delivery_status(it, 0)["delivery"], "delivered")
            self.assertEqual(busy.delivery_status({**it, "pid": 1}, 0)["delivery"], "unfinished", "nobody else may guess the folder")
            os.chdir(back)


class NativeRecords(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.path = pathlib.Path(tmp.name) / "rollout.jsonl"

    @staticmethod
    def ev(kind, **payload):
        return json.dumps({"type": kind, "payload": payload}).encode() + b"\n"

    def test_a_rollout_is_read_once_and_then_only_what_was_added(self):
        ev = self.ev
        self.path.write_bytes(ev("session_meta", id="s") + ev("turn_context", model="a") + ev("response_item", text="x") * 5000)
        self.assertEqual(shared_codex.scan(self.path), ({"id": "s"}, {"model": "a"}, False))
        steps = [(ev("event_msg", type="task_started"), ("a", True)), (ev("event_msg", type="task_complete")[:-9], ("a", True)),
                 (ev("event_msg", type="task_complete")[-9:], ("a", False)), (ev("turn_context", model="b")[:-1], ("b", False)),
                 (b"\n", ("b", False)), (b"not json\n", ("b", False)), (b"z" * (2 * 1024 * 1024 + 9), ("b", False)),
                 (b"zz\n" + ev("event_msg", type="task_started"), ("b", True))]
        for data, (model, active) in steps:
            with self.path.open("ab") as f:
                f.write(data)
            with patch.object(shared_codex.json, "loads", wraps=json.loads) as loads:
                self.assertEqual(shared_codex.scan(self.path), ({"id": "s"}, {"model": model}, active), data[:40])
            self.assertLess(loads.call_count, 5)
        self.path.write_bytes(ev("session_meta", id="other") + ev("event_msg", type="task_started"))
        self.assertEqual(shared_codex.scan(self.path), ({"id": "other"}, None, True), "a shorter file is read anew")
        self.path.write_bytes(ev("session_meta", id="third") + ev("response_item", text="y") * 50)
        self.assertEqual(shared_codex.scan(self.path), ({"id": "third"}, None, False), "a rewritten file is read anew")

    def test_the_old_avatar_log_is_redacted_in_a_worker(self):
        store = SimpleNamespace(data={"records": {str(i): {"id": str(i), "at": 1e12, "text": "in", "reply_summary": "out"} for i in range(3)}})
        hb = heartbeat.Heartbeat.__new__(heartbeat.Heartbeat)
        hb.host = SimpleNamespace(wechat=SimpleNamespace(store=store))
        where = []
        real = avatar_log.redact

        def redact(text):
            where.append(threading.current_thread() is threading.main_thread())
            return real(text)
        with patch.object(avatar_log, "redact", redact):
            res = asyncio.run(hb.handle({"op": "avatar_log", "since": None}))
        self.assertEqual(len(res["records"]), 3)
        self.assertEqual(set(where), {False})


class MainWindowExcerpts(unittest.TestCase):
    def test_long_replies_for_an_avatar_are_redacted_in_a_worker(self):
        turns = {i: {"id": i, "ts": 1000.0 * i, "src": {"k": "phone", "text": f"q{i}"}, "reply": {"text": f"a{i}"}} for i in range(40)}
        where, asked = [], []
        real = privacy.owner_text

        def owner_text(text):
            where.append(threading.current_thread() is threading.main_thread())
            return real(text)

        async def turn(friend, group, payload):
            asked.append(json.loads(payload))
            return SimpleNamespace(error="stop")
        channel = SimpleNamespace(h=SimpleNamespace(hist=SimpleNamespace(turns=turns)), clock=time.time,
                                  context_reviewer=SimpleNamespace(turn=turn))
        with patch.object(privacy, "owner_text", owner_text):
            self.assertIsNone(asyncio.run(channel_context.request(channel, "?")))
        self.assertEqual(asked[0]["main_window"], [{"question": f"q{i}", "answer": f"a{i}"} for i in range(10, 40)])
        self.assertEqual(set(where), {False})


class PausedHost(WatchdogBase):
    """The real watchdog, the real control socket and a phone on the relay; one second here is 1/20 s."""
    S = 1 / 20

    def serve(self, state):
        path = self.st.sock_path
        path.parent.mkdir(parents=True, exist_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(16)
        self.addCleanup(srv.close)

        def loop():
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    return
                state["asked"] += 1
                if state["mode"] == "dead":
                    state["held"].append(c)
                    continue
                time.sleep(state["pause"] * self.S)        # this pause began just as the question came
                with contextlib.suppress(OSError), c:
                    c.recv(4096)
                    c.sendall(b'{"ok": true}\n')
        threading.Thread(target=loop, daemon=True).start()

    def test_pauses_of_ten_seconds_say_nothing_and_a_dead_host_is_still_reported(self):
        state = {"mode": "pausing", "pause": 10, "asked": 0, "held": []}
        with Relay4001() as relay, patch.object(rw, "CTL_TIMEOUT", rw.CTL_TIMEOUT * self.S), patch.object(rw, "loaded", lambda: False):
            self.st.init(relay=relay.url, web="https://m.agentj.app")
            self.serve(state)
            channel = self.st.config()["channel"]
            wd = rw.Watchdog(self.st, poll=rw.POLL * self.S, stopped_fn=lambda: False, load_fn=lambda: False)
            loop, t = _run(wd)
            ph = Phone(self.st, relay.url)
            try:
                _wait(lambda: state["asked"] >= 7 or channel in relay.hosts, 20)
                self.assertNotIn(channel, relay.hosts, "a host that comes back each time is not reported as not responding")
                self.assertNotIn('"takeover"', (self.st.root / "rescue.log").read_text())
                state["mode"], died = "dead", time.monotonic()
                self.assertTrue(_wait(lambda: channel in relay.hosts, 15))
                took = (time.monotonic() - died) / self.S
                self.assertGreater(took, 30)
                self.assertLess(took, 90, "a host that is really gone is still reported in about a minute")
                ph.connect()
                ph.resume()
                self.assertEqual(ph.app()["mode"], "rescue")
                on = ph.app()
                self.assertEqual((on["t"], on["on"], on["why"]), ("rescue", True, "serve_stall"))
            finally:
                ph.close()
                _stop(wd, loop, t)
                for c in state["held"]:
                    c.close()


if __name__ == "__main__":
    unittest.main()
