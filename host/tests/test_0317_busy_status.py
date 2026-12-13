"""0.31.17 code:busy-list-dispatch-status-0317 (st_oxUoy follow-up; 0.31.15 M1 acceptance, ship/v0.31.14 too).

D1: a native dispatch waiting for capacity is written by busy_native.start() as status=queued with no pid. Board.items()
with verify_sources=True listed only keys with process evidence, so `agentj busy list` / the phone said task_count=0.
D2: once the job is admitted and its runner process lives, the heartbeat kept status=queued (it only set running in
the branch where runner.proc is None), so the list said 「排队中 · 已排队 N 分钟」 for the whole run.
Item shapes are the ones busy_native.start() / run() really write (no fake pid)."""
import _hermetic  # noqa: F401
import asyncio
import contextlib
import io
import json
import subprocess
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from agentj import agent_codex, busy, busy_native


def _queued(root, started=None):
    it = busy.item("run:0123456789ab", "QA", "ceo", "m1-dispatch", cwd=str(root), harness="codex")
    it.update(started=time.time() if started is None else started, status="queued")
    busy.write_item(root, it)
    return it


def _board(root):
    b = busy.Board(root, verify_sources=True)
    b.refresh_outside(units=False)
    b.refresh_sources()
    return b


class QueuedDispatchListed(unittest.TestCase):
    def test_queued_native_dispatch_is_listed_as_queued(self):
        with tempfile.TemporaryDirectory() as tmp:
            _queued(tmp)
            m = _board(tmp).msg()
            self.assertEqual([(t["id"], t.get("status")) for t in m["tasks"]], [("run:0123456789ab", "queued")])
            self.assertEqual(m["task_count"], 1)
            self.assertIsNotNone(_board(tmp).find("run:0123456789ab"))

    def test_cli_list_line_says_queued(self):
        with tempfile.TemporaryDirectory() as tmp:
            _queued(tmp)
            with patch("agentj.cli._ctl_quiet", return_value=None), patch.object(busy, "_root", return_value=tmp), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(busy.cmd_busy(types.SimpleNamespace(busy_cmd="list", no_units=True, json=False)), 0)
            self.assertIn("task_count=1", out.getvalue())
            line = [x for x in out.getvalue().splitlines() if "m1-dispatch" in x][0]
            self.assertIn("排队中 / queued", line)
            self.assertIn("已排队", line)

    def test_negative_queued_item_left_by_an_earlier_serve_stays_hidden(self):
        # No pid and written before this process started: its serve (the only runner of native dispatch) is gone.
        with tempfile.TemporaryDirectory() as tmp:
            _queued(tmp, started=time.time() - 3600)
            self.assertEqual(_board(tmp).msg()["tasks"], [])

    def test_negative_pidless_running_item_still_needs_process_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            it = _queued(tmp)
            it["status"] = "running"
            busy.write_item(tmp, it)
            self.assertEqual(_board(tmp).msg()["tasks"], [])


class StartedDispatchShowsRunning(unittest.TestCase):
    def test_admitted_job_with_live_runner_process_says_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = []
            path = busy.items_dir(tmp) / "run_0123456789ab.json"

            class FakeRunner:
                def __init__(self, host, cfg, persist=False):
                    self.proc = None

                async def run_once(self, text):
                    self.proc = subprocess.Popen(["sleep", "30"])     # the native app-server, spawned as run_once starts
                    try:
                        for _ in range(100):
                            await asyncio.sleep(0.05)
                            seen.append(json.loads(path.read_text()).get("status"))
                            if seen[-1] != "queued":
                                break
                    finally:
                        self.proc.kill()
                        await asyncio.to_thread(self.proc.wait)
                    return "done", 0

            host = types.SimpleNamespace(st=types.SimpleNamespace(root=tmp), stopped=lambda: False)
            it = _queued(tmp)
            with patch.object(agent_codex, "CodexAgent", FakeRunner), patch.object(busy, "wait_capacity", lambda *a, **k: True), \
                    patch.object(busy, "HEARTBEAT", 0.1), \
                    patch.object(busy_native, "_runner_host", lambda h, d=None: types.SimpleNamespace()):
                code = asyncio.run(busy_native.run(host, {"dir": tmp}, "x", "danger-full-access", it))
            self.assertEqual(code, 0)
            self.assertEqual(seen[-1], "running", seen)


if __name__ == "__main__":
    unittest.main()
