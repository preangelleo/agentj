"""Regression cases from the independent 0.31.3 workflow inspection."""
import errno
import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from agentj import provenance, trash
from test_p0308_trashbin import Cli
from test_p0zhh_claude_children import Sources


class DeleteReasons(Cli):
    def expect_reason(self, filename, detail):
        status, out = self.run_cli("delete", str(filename))
        self.assertEqual(status, 1)
        self.assertTrue(filename.is_file())
        self.assertRegex(out, detail)

    def test_trash_destination_is_regular_file_has_reason(self):
        self.base.parent.mkdir(parents=True, exist_ok=True)
        self.base.write_text("blocks trash directory")
        self.expect_reason(self.file("input.txt"), r"(?i)not a directory|already exists|不是目录|已存在")

    def test_move_permission_denied_has_reason(self):
        with mock.patch.object(trash, "_rename", side_effect=PermissionError(errno.EACCES, "Permission denied")):
            self.expect_reason(self.file("input.txt"), r"(?i)permission denied|权限不足|没有权限")

    def test_entry_metadata_no_space_has_reason(self):
        with mock.patch.object(trash, "_save_meta", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.expect_reason(self.file("input.txt"), r"(?i)no space|空间不足")


    def test_partial_metadata_write_then_no_space_cleans_up_failed_entry(self):
        trash.ensure()
        source = self.file("input.txt")
        write = os.write

        def fill_disk(fd, data):
            if len(data) > 8 and os.fstat(fd).st_size == 0:
                return write(fd, data[:8])
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(trash.os, "write", side_effect=fill_disk):
            self.expect_reason(source, r"(?i)no space|空间不足")
        self.assertEqual(list((self.base / trash.ENTRIES).iterdir()), [])


class IdleChildPipeline(Sources):
    async def test_idle_owner_launched_child_pipeline_across_launch_expiry(self):
        self.launch()
        self.agent.cur_send = None
        self.agent.native_source = provenance.normalize(None)
        self.assertFalse(provenance.owner_speaking(self.agent))
        work = Path(self.host.agent_cfg["dir"])
        render = work / "render.py"
        render.write_text("from pathlib import Path\nPath('frame.ppm').write_bytes(b'P6\\n1 1\\n255\\n\\xff\\x00\\x00')\n")
        jobs = [("ls", ["ls", "-1"]), ("read", ["cat", "render.py"]),
                ("write", ["sh", "-c", "printf fixture > draft.txt"]),
                ("render", ["python3", "render.py"])]
        commands = {"ls":"ls -1", "read":"cat render.py", "write":"printf fixture > draft.txt",
                    "render":"python3 render.py"}
        async def pipeline(phase):
            seen = []
            for step, argv in jobs:
                ident = phase + "-" + step
                inp = {"command": commands[step]}
                self.tool(ident, "Bash", inp, child=True)
                _, result = await self.ask(ident, "Bash", inp)
                seen.append(result["behavior"])
                if result["behavior"] == "allow":
                    subprocess.run(argv, cwd=work, capture_output=True, text=True, check=True)
            return seen
        self.assertEqual(await pipeline("within-window"), ["allow"] * len(jobs))
        self.assertTrue((work / "frame.ppm").is_file())
        child = next(iter(self.roster.children.values()))
        self.assertIsNotNone(child.launch)
        child.launch.until = time.monotonic() - 1
        self.assertEqual(await pipeline("past-window"), ["allow"] * len(jobs),
                         "In-flight owner-authorized local work must keep running while the owner is silent")

    async def test_launch_expires_while_idle_ls_is_being_decided(self):
        from agentj import approval_offlist

        self.launch()
        self.agent.cur_send = None
        self.agent.native_source = provenance.normalize(None)
        self.assertFalse(provenance.owner_speaking(self.agent))
        child = next(iter(self.roster.children.values()))
        inp = {"command": "ls -1"}
        self.tool("idle-ls", "Bash", inp, child=True)
        actual = approval_offlist.decide

        def finish_after_expiry(*args, **kwargs):
            result = actual(*args, **kwargs)
            child.launch.until = time.monotonic() - 1
            return result

        with mock.patch.object(approval_offlist, "decide", side_effect=finish_after_expiry):
            src, result = await self.ask("idle-ls", "Bash", inp)
        self.assertEqual(result["behavior"], "allow", "Elapsed time alone stopped the in-flight read")


    async def test_evicted_child_cannot_finish_an_offlist_decision(self):
        from agentj import approval_offlist

        self.launch()
        self.agent.cur_send = None
        inp = {"command": "printf fixture > draft.txt"}
        self.tool("evicted-write", "Bash", inp, child=True)
        actual = approval_offlist.decide

        def finish_after_eviction(*args, **kwargs):
            result = actual(*args, **kwargs)
            self.roster.children.pop("agent-call")
            return result

        with mock.patch.object(approval_offlist, "decide", side_effect=finish_after_eviction):
            _, result = await self.ask("evicted-write", "Bash", inp)
        self.assertEqual(result["behavior"], "deny")

    async def test_completed_child_loses_its_owner_source_after_launch_expiry(self):
        self.launch()
        self.agent.cur_send = None
        child = next(iter(self.roster.children.values()))
        child.launch.until = time.monotonic() - 1
        self.complete()
        inp = {"command": "printf fixture > draft.txt"}
        self.tool("completed-write", "Bash", inp, child=True)
        src, result = await self.ask("completed-write", "Bash", inp)
        self.assertEqual((src["type"], result["behavior"]), ("unknown", "deny"))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(
        cls(name) for cls in (IdleChildPipeline, DeleteReasons)
        for name in cls.__dict__ if name.startswith("test_")
    )
