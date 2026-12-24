"""vr-cloud-flaky-tail-1223: five host test files were red now and then. Each case here runs the original test under the one
condition that broke it (a held-up process, a slow worker thread, an unlucky uptime), so the outcome no longer depends on
the machine: red before the fix, green after it."""
import _hermetic  # noqa: F401,I001

import asyncio
import json
import math
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_0311_cli_login as login
import test_0313_completion_once as once
import test_0321_pins as pins
import test_p0390_switch_on_401 as switch
import test_p541_ticket_iurh as iurh
from agentj import agent_codex, auto_update, busy, busy_native, receipts, serve, switch_harness

HELD = 10      # s: longer than any fixed sleep the old tests relied on; only an unfinished command waits it out
RANDOM_NAME = "K7qLm2Xv9RtB4wZn8PdY3sHc6JgF"


def power_above(seconds):
    return 2.0 ** math.ceil(math.log2(seconds))


class Flaky(unittest.TestCase):
    def passes(self, case):
        result = unittest.TestResult()
        case.run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual([text for _, text in result.failures + result.errors], [])
        self.assertEqual(result.skipped, [])

    def no_writer_at_cleanup(self, case, *writers):
        """Hold each background writer until the test body is over and its directory is being removed (or 2 s passed).
        None may still be running when the removal starts: that is where 「目录非空」 came from."""
        over, removing, lock, running, late = threading.Event(), threading.Event(), threading.Lock(), [], []
        body, cleanup = getattr(case, case._testMethodName), tempfile.TemporaryDirectory.cleanup
        self.addCleanup(over.set)
        started = []

        def held(name, real):
            def write(*a, **kw):
                if name == "_append" and '"recv"' in a[1]:     # the one receipt line the host itself waits for
                    return real(*a, **kw)
                with lock:
                    running.append(name)
                    started.append(name)
                try:
                    over.wait()
                    removing.wait(2)
                    return real(*a, **kw)
                finally:
                    with lock:
                        running.remove(name)
            return write

        async def test():
            try:
                await body()
            finally:
                over.set()

        def remove(directory):
            if directory is getattr(case, "tmp", None):
                with lock:
                    late.extend(running)
                removing.set()
            return cleanup(directory)
        setattr(case, case._testMethodName, test)
        self.enterContext(mock.patch.object(tempfile.TemporaryDirectory, "cleanup", remove))
        for owner, name in writers:
            self.enterContext(mock.patch.object(owner, name, held(name, getattr(owner, name))))
        result = unittest.TestResult()
        case.run(result)
        self.assertEqual(sorted(set(started)), sorted(name for _, name in writers))      # the writers really ran
        self.assertEqual(late, [])
        self.assertEqual([text for _, text in result.failures + result.errors], [])

    # ---- 1. test_0313_completion_once
    def test_0313_this_process_is_held_up_while_the_command_runs(self):
        case = once.Once("test_harness_never_notified_host_sends_exactly_one")
        scan = case.scan_while_running

        def held(p):
            try:
                p.wait(HELD)
            except subprocess.TimeoutExpired:
                pass
            scan(p)
        case.scan_while_running = held
        self.passes(case)

    def redacted_folder(self, home):
        """A working folder whose name reads like a key: every stored "cwd" becomes <redacted>, on any machine."""
        work = Path(home).resolve() / RANDOM_NAME / "work"
        work.mkdir(parents=True)
        self.assertIn("<redacted>", busy.item("run:x", None, "temp", cwd=str(work))["cwd"])
        self.assertNotIn(RANDOM_NAME, busy.item("run:x", None, "temp", cwd=str(work))["cwd"])
        return work

    def test_0313_report_in_a_folder_whose_name_is_redacted(self):
        """Product: the report was looked for under the redacted folder, so a job that wrote it was 「未交付」."""
        flaky = self

        class Case(once.Once):
            def setUp(self):
                super().setUp()
                self.work = flaky.redacted_folder(self.home)
        for name in ("test_ok_exit_declared_is_not_failure", "test_undeclared_one_is_still_failure"):
            with self.subTest(name):
                self.passes(Case(name))

    def test_0313_every_answer_about_that_report_and_nothing_stored_names_the_folder(self):
        """The receipt, the note in Claude's own task output and what the phone / the log get: right, and still redacted."""
        case = once.Once("test_ok_exit_declared_is_not_failure")
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.work = self.redacted_folder(case.home)
        p = case.launch("--report", "R.md", task=once.TASK,
                        script=f'while [ -d "{case.work}" ] && [ ! -e seen ]; do sleep .05; done; echo done > R.md')
        self.addCleanup(p.wait)
        self.addCleanup(lambda: case.work.is_dir() and (case.work / "seen").touch())
        case.scan_while_running(p)
        # While it runs, its own private record alone knows the real folder (`raw_cwd`, #95: a task finds its company by it).
        files = list(busy.items_dir(case.root).rglob("*.json"))
        self.assertEqual({f.stat().st_mode & 0o777 for f in files}, {0o600})
        live = [{k: v for k, v in it.items() if k != "raw_cwd"} for it in busy.read_items(case.root)]
        stored = [str({k: v for k, v in json.loads(f.read_text()).items() if k != "raw_cwd"}) for f in files]
        (case.work / "seen").touch()
        self.assertEqual(p.wait(timeout=60), 0)
        self.assertIn("报告已生成", case.out.read_text())
        receipts_ = list((busy.items_dir(case.root) / "finished").glob("*.json"))
        self.assertEqual(len(receipts_), 1)
        self.assertEqual(receipts_[0].stat().st_mode & 0o777, 0o600)
        row, = busy.finished_items(case.root)
        self.assertEqual((row["delivery"], row["delivery_reason"]), ("delivered", "report_present"))
        case.b.refresh_outside(units=False)
        notices = [send.text for send in case.sends()]
        self.assertTrue(live and stored and notices)
        everything = [str(live), str(row), str(case.b.msg()), str(case.log.call_args_list), case.out.read_text(), *stored, *notices,
                      *(f.read_text(errors="replace") for f in case.root.rglob("*") if f.is_file())]
        self.assertEqual([text for text in everything if RANDOM_NAME in text], [])

    def test_0313_host_owned_job_in_a_folder_whose_name_is_redacted(self):
        """Product: the same for a job the host itself runs (`busy run --detach -- codex exec …`), whose worker is another pid."""
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="aj-native-"))
        work, root = self.redacted_folder(tmp), Path(tmp) / "state"

        class Codex:
            err_tail = ""

            def __init__(self, *a, **kw):
                self.proc = None

            async def run_once(self, text):
                (work / "R.md").write_text("done\n")
                return "", 0
        host = SimpleNamespace(st=SimpleNamespace(root=root), stopped=lambda: False)
        it = busy.item("run:0123456789ab", "QA", "ceo", "x", report="R.md", cwd=str(work), harness="codex")
        it.update(started=time.time() - 1, status="queued")
        busy.write_item(root, it)
        with mock.patch.object(agent_codex, "CodexAgent", Codex), mock.patch.object(busy, "wait_capacity", return_value=True), \
                mock.patch.object(busy_native, "_runner_host", return_value=SimpleNamespace()):
            self.assertEqual(asyncio.run(busy_native.run(host, {"kind": "codex", "dir": str(work)}, "text", "read-only", it)), 0)
        row, = busy.finished_items(root)
        self.assertEqual((row["delivery"], row["delivery_reason"]), ("delivered", "report_present"))
        self.assertEqual([f for f in root.rglob("*") if f.is_file() and RANDOM_NAME in f.read_text()], [])

    # ---- 2. test_p541_ticket_iurh
    def test_iurh_auto_update_write_outlives_the_test_body(self):
        self.no_writer_at_cleanup(iurh.TicketApproval("test_signed_close_releases_waiter_without_review_turn"),
                                  (auto_update, "touch"))

    # ---- 3. test_0311_cli_login
    def test_0311_uptime_whose_sum_rounds_down(self):
        edge = power_above(time.monotonic() + 900)
        ulp = math.ulp(edge / 2)
        uptime = next(x for x in (edge - 300 + k * ulp for k in range(8)) if x + 599 + 1 - 600 < x)
        clock = mock.Mock(wraps=time)
        clock.monotonic = lambda: uptime
        with mock.patch.object(login, "time", clock):
            self.passes(login.CardTests("test_busy_and_rate_limit_skip_parsing_and_refusal_logs"))

    def test_0311_second_request_comes_a_second_late(self):
        case = login.CardTests("test_expiry_timer_and_replacement")
        ask, calls = case.ask, []

        async def late(*a, **kw):
            calls.append(1)
            if len(calls) == 2:
                await asyncio.to_thread(time.sleep, 1)
            return await ask(*a, **kw)
        case.ask = late
        self.passes(case)

    # ---- 4. test_p0390_switch_on_401
    def test_p0390_worker_threads_slower_than_forty_loop_turns(self):
        real = asyncio.to_thread

        async def slow(fn, *a, **kw):
            def run():
                time.sleep(1)
                return fn(*a, **kw)
            return await real(run)
        with mock.patch.object(asyncio, "to_thread", slow):
            self.passes(switch.PhoneDispatch("test_msg_still_the_hosts"))

    def test_p0390_background_writes_outlive_the_test_body(self):
        self.no_writer_at_cleanup(switch.PhoneReceipt("test_refused_launch_ends_the_card_at_once"),
                                  (auto_update, "touch"), (serve.Host, "_touch_seen"))

    def test_p0390_say_receipt_outlives_the_test_body(self):
        """`say` waits for its `recv` line only; the later states go to the receipts' own writer thread."""
        self.no_writer_at_cleanup(switch.PhoneReceipt("test_refused_launch_ends_the_card_at_once"),
                                  (receipts.Receipts, "_append"))

    def test_p0390_request_reads_its_wait_late(self):
        """`launched` is not yet `returned`: the request thread reads PROBE_WAIT only after host_job came back."""
        real, calls = switch_harness.host_job, []

        def slow(*a, **kw):
            result = real(*a, **kw)
            calls.append(1)
            if len(calls) == 1:
                time.sleep(1)
            return result
        with mock.patch.object(switch_harness, "host_job", slow), mock.patch.object(switch_harness, "PROBE_WAIT", 20):
            self.passes(switch.PhoneReceipt("test_timeout_ends_the_card"))

    def test_p0390_serve_stops_before_the_launched_job_id_returns(self):
        """Product: the job is bound and launched, host_job is still writing its log line on a busy disk, serve stops.
        The card must stay open for the job's receipt, never close with 「还在检查中」."""
        real, stopped = switch_harness.host_job, threading.Event()
        self.addCleanup(stopped.set)
        case = switch.PhoneReceipt("test_receipt_reaches_the_same_card_after_the_restart")
        stop = case.stop

        def slow(*a, **kw):
            result = real(*a, **kw)
            stopped.wait(60)
            return result

        async def stop_then_return(host):
            try:
                await stop(host)
            finally:
                stopped.set()
        case.stop = stop_then_return
        with mock.patch.object(switch_harness, "host_job", slow), mock.patch.object(switch_harness, "PROBE_WAIT", 20):
            self.passes(case)

    # ---- 5. test_0321_pins
    def test_pins_uptime_whose_thirty_seconds_round_up(self):
        """The clock is frozen 584 s after `queue()` starts it. Just below a power of two, a value ending in binary 11 gives
        (mono + 30) - mono > 30, and the receipt reads as issued in the future."""
        real, zero = time.monotonic, time.monotonic()
        edge = power_above(zero + 900)
        step = 4 * math.ulp(edge / 2)

        def monotonic():
            return math.floor((edge - 610 + real() - zero) / step) * step + step * 3 / 4
        frozen = monotonic() + 584
        self.assertGreater((frozen + 30) - frozen, 30)
        with mock.patch.object(time, "monotonic", monotonic):
            self.passes(pins.Pins("test_bad_json_after_notice"))


if __name__ == "__main__":
    unittest.main()
