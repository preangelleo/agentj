"""Synthetic resource and queue clocks only. No live services or payloads."""
import _hermetic  # noqa: F401
import asyncio
import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agentj import busy, busy_dispatch, cli, names, peer_origin, provenance


class Queue(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(busy, "_root", return_value=self.root))
        self.enterContext(patch.object(busy.os, "cpu_count", return_value=8))
        self.enterContext(patch.object(busy.os, "getloadavg", return_value=(7, 0, 0), create=True))
        self.read_memory = busy._mem_available_mib
        self.memory = self.enterContext(patch.object(busy, "_mem_available_mib", return_value=4300))
        self.psi = self.enterContext(patch.object(busy, "_pressure_high", return_value=False))
        self.ctl = self.enterContext(patch.object(cli, "_ctl_quiet", return_value=None))

    def enqueue(self, i, **values):
        it = busy.item(f"run:{i:012x}", "QA", "ceo", "untrusted-label", since=time.time() - 2520)
        it.update(status="queued", started=time.time())
        it.update(values)
        return busy.write_item(self.root, it)

    def view(self, cmd, as_json=True):
        args = SimpleNamespace(busy_cmd=cmd, no_units=True, json=as_json, id="run:000000000000")
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(busy.cmd_busy(args), 0)
        return json.loads(stdout.getvalue()) if as_json else stdout.getvalue()

    def test_one_of_three_then_next_after_exit(self):
        paths = [self.enqueue(i) for i in range(3)]
        info = self.view("capacity")
        self.assertEqual((info["running"], info["can_start"]), (0, 1))
        self.assertEqual(self.view("list")["live_process_count"], 0)
        def attempt(p):
            stop = threading.Event()
            stop.wait = lambda interval: stop.set()
            return busy.wait_capacity(stop, p, interval=0)
        self.assertEqual([attempt(p) for p in paths], [True, False, False])
        self.enqueue(0, status="running", admitted_at=time.time() - 90)
        self.assertFalse(attempt(paths[1]))
        self.assertFalse(busy_dispatch.reserve_capacity(paths[1], 1, first_slot=True))
        paths[0].unlink()
        self.assertTrue(attempt(paths[1]))

    def test_expired_start_reservation_does_not_starve_the_queue(self):
        self.enqueue(0, admitted_at=time.time() - 61)
        self.assertTrue(busy_dispatch.reserve_capacity(self.enqueue(1), 1, first_slot=True))

    def test_elapsed_runtime_excludes_queue(self):
        import os
        self.enqueue(0, pid=os.getpid(), delivery_started=time.time() - 65, status="running")
        for cmd in ("list", "show"):
            self.assertIn("已运行 1 分钟", self.view(cmd, False))

    def test_floor_only_for_cpu_and_no_running_job(self):
        for load in (5.51, 6.99, 7, 70):
            self.assertEqual(busy.capacity(0, 8, load, 1724)["can_start"], 1)
            self.assertEqual(busy.capacity(1, 8, load, 4300)["can_start"], 0)
        for mem in (0, 1024, 1723):
            c = busy.capacity(0, 8, 7, mem)
            self.assertEqual((c["can_start"], c["limited_by"]), (0, "memory"))
        self.psi.return_value = True
        c = busy.capacity()
        self.assertEqual((c["can_start"], c["limited_by"]), (0, "memory_pressure"))

    def test_darwin_zero_free_pages_is_not_an_unknown_sample(self):
        output = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 0.\nPages inactive: 0."
        with patch.object(busy.sys, "platform", "darwin"), patch("builtins.open", side_effect=FileNotFoundError), \
                patch.object(busy.subprocess, "run", return_value=Mock(stdout=output)):
            self.assertEqual(self.read_memory(), 0)

    def test_low_memory_blocks_and_explains_list_and_show(self):
        path = self.enqueue(0)
        self.memory.return_value = 1723
        stop = threading.Event()
        self.assertFalse(busy.wait_capacity(stop, path, interval=0, on_wait=stop.set))
        self.assertNotIn("admitted_at", json.loads(path.read_text()))
        for cmd in ("list", "show"):
            data = self.view(cmd)
            row = data["tasks"][0] if cmd == "list" else data
            self.assertEqual((row["limited_by"], row["load1"], row["mem_available_mib"]), ("memory", 7, 1723))
            self.assertGreaterEqual(row["waited_seconds"], 2520)
            self.assertIn("10 分钟", row["warning"])
            line = self.view(cmd, False)
            for field in ("已排队 42 分钟", "limited_by=memory", "load1=7", "mem=1723 MiB", "10 分钟"):
                self.assertIn(field, line)

    def test_native_show_uses_serve_evidence_not_stale_file(self):
        self.enqueue(0, started=busy._BORN - 1)
        row = {"status": "queued", "id": "run:000000000000", "since": time.time() - 10,
               "who": "QA", "label": "x", "waiting_for": "relay"}
        self.ctl.return_value = {"ok": True, "busy": {"tasks": [row]}}
        d = self.view("show")
        self.assertEqual(d["limited_by"], "relay")
        self.assertNotIn("warning", d)

    def test_one_warning_while_still_checking_every_wait(self):
        stop = threading.Event()
        poll = Mock()
        self.memory.side_effect = [100, 100, 100, 4300]
        with patch.object(busy.time, "monotonic", side_effect=[0, 599, 600, 610]), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertTrue(busy.wait_capacity(stop, interval=0, on_wait=poll))
        self.assertEqual(err.getvalue().count("10 分钟"), 1)
        self.assertEqual(poll.call_count, 3)

    def test_host_coalesces_once_without_job_text_or_owner_authority(self):
        start = int(time.time())
        for i in range(3):
            self.enqueue(i, since=start)
        board = busy.Board(self.root, verify_sources=True)
        board.refresh_outside(units=False)
        board.refresh_sources()
        board.launch = SimpleNamespace(lock=threading.Lock(), jobs={})
        host = SimpleNamespace(busy=board, agent=Mock(), stopped=lambda: False, lang="zh",
                               hist_add=Mock(return_value={"id": 42}), dispatch_registrations=SimpleNamespace(runs={}))
        busy.notify_queue(host, start + 600)  # foreign file
        task = SimpleNamespace(done=lambda: False, cancelling=lambda: False)
        host._busy_native = {v["key"]: {"task": task, "queued_since": start} for v in board.outside}
        busy.notify_queue(host, start + 599)
        host.agent.submit.assert_not_called()
        busy.notify_queue(host, start + 600)
        busy.notify_queue(host, start + 700)
        host.agent.submit.assert_called_once()
        send = host.agent.submit.call_args.args[0]
        self.assertEqual(send.source["kind"], "system")
        self.assertFalse(provenance.owner_intent(send.source, send))
        self.assertIn("10 分钟", send.text)
        self.assertNotIn("untrusted-label", send.text)

    def test_same_key_after_completion_or_pid_reuse_cannot_wake_agent(self):
        key = "run:000000000000"
        item = {"key": key, "status": "queued", "since": 1}
        launch = SimpleNamespace(lock=threading.Lock(), jobs={key: {"pid": 45, "proc_start": "old", "started": 10}})
        board = SimpleNamespace(outside=[item], launch=launch, evidence={key: {}})
        row = {"task": SimpleNamespace(done=lambda: True), "queued_since": 10}
        host = SimpleNamespace(busy=board, agent=Mock(), stopped=lambda: False, lang="zh",
                               hist_add=Mock(return_value={"id": 42}), _busy_native={key: row})
        busy.notify_queue(host, 1000)
        row.update(task=SimpleNamespace(done=lambda: False, cancelling=lambda: False), queued_since=None)
        busy.notify_queue(host, 1000)
        item.update(pid=45)
        board.evidence[key] = {"source": {"pid": 45, "start": "new"}}
        busy.notify_queue(host, 1000)
        item["dispatch_bound"] = True
        run = SimpleNamespace(pid=45, start="old", waiting=True, admitted=False, item={"since": 10})
        host.dispatch_registrations = SimpleNamespace(runs={key: run})
        busy.notify_queue(host, 1000)
        run.start = "new"
        busy.notify_queue(host, 609)
        host.agent.submit.assert_not_called()
        busy.notify_queue(host, 610)
        host.agent.submit.assert_called_once()

    def test_direct_views_never_wait(self):
        with patch.object(busy, "wait_capacity", side_effect=AssertionError("unexpected wait")), \
                patch("agentj.doctor.main", return_value=0) as doctor:
            self.enqueue(0)
            for cmd in ("list", "show", "capacity"):
                self.view(cmd)
            with self.assertRaises(SystemExit) as exit_code:
                cli.cmd_doctor(SimpleNamespace(read_only=True, json=True))
            self.assertEqual(exit_code.exception.code, 0)
            doctor.assert_called_once_with(as_json=True, read_only=True)

    def test_wrapped_diagnostics_only_exact_commands(self):
        exe = str(Path(busy.sys.executable).parent / "agentj")
        with patch.object(busy.shutil, "which", side_effect=lambda s: exe if s == "agentj" else s), \
                patch.object(names, "ctl_call"), patch.object(peer_origin, "pin_name", return_value=None), \
                patch.object(busy, "current_unit", return_value=None), patch.object(busy, "wait_capacity", return_value=False) as wait, \
                patch.object(busy.subprocess, "Popen", return_value=Mock(pid=123456789)) as popen, \
                patch.object(busy_dispatch, "supervise", return_value=(0, "")):
            def run(command):
                return busy.cmd_busy(SimpleNamespace(busy_cmd="run", command=command.split(),
                                                      who="", kind="ceo", label="", report=None))
            for command in ("agentj busy list", "agentj busy capacity --json", "agentj doctor --read-only", "/usr/bin/uptime"):
                self.assertEqual(run(command), 0)
            self.assertIn(exe, popen.call_args_list[0].args[0])
            wait.assert_not_called()
            for command in ("agentj doctor --read-only --reconnect", "agentj busy stop x", "/tmp/agentj busy list",
                            "sh -c uptime", "codex exec agentj busy list", "/usr/bin/vm_stat 1"):
                self.assertEqual(run(command), 130)
            self.assertEqual(wait.call_count, 6)
            self.assertEqual(popen.call_count, 4)

    def test_native_heartbeat_retains_reservation(self):
        from agentj import agent_codex, busy_native
        path = self.enqueue(0)
        it = json.loads(path.read_text())
        host = SimpleNamespace(st=SimpleNamespace(root=self.root), stopped=lambda: False)
        class Runner:
            def __init__(self, *a, **kw):
                self.proc = None
            async def run_once(self, text):
                await asyncio.sleep(.03)
                seen.append(json.loads(path.read_text()))
                return "", 0
        seen = []
        with patch.object(agent_codex, "CodexAgent", Runner), patch.object(busy, "HEARTBEAT", .001), \
                patch.object(busy_native, "_runner_host", return_value=SimpleNamespace()):
            self.assertEqual(asyncio.run(busy_native.run(host, {"dir": str(self.root)}, "x", "read-only", it)), 0)
        self.assertEqual(seen[0]["status"], "running")
        self.assertIn("admitted_at", seen[0])
