"""R-0084 security review r2 corrections: harness generation pin and getenv-order TMPDIR for refusal binding,
a vanished Send after the queue proof, and the documented limit of what the binding proves."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

import test_0315b_r0084_refusal_notice as notice
import test_0315b_r0084_secret_queue as queue
from agentj import approval_material


class BindingPins(notice.RefusalNotice):
    def test_harness_generation_mismatch_records_nothing(self):
        self.start("pinnedtask")
        self.host.agent.session = {**self.host.agent.session, "procStart": "0"}   # same pid, another generation
        self.assertIsNone(notice._bind(self.host, self.child("pinnedtask"), "background_nonowner_overlap"))
        self.assertFalse(self.host.__dict__.get("_secret_refusals"))

    def test_task_file_reads_tmpdir_like_getenv(self):
        from agentj import secret_queue
        raw = b"A=1\0TMPDIR=/first\0NOEQ\0TMPDIR=/second\0OTHER_SECRET=not-kept\0"
        real = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda p: raw if str(p).endswith("/environ") else real(p)):
            got = secret_queue._task_file(self.host.agent, "sometask")
        self.assertEqual(str(got).split("/claude-")[0], "/first")
        raw = b"TMPDIR=/t\0CLAUDE_CODE_TMPDIR=/c\0"
        with patch.object(Path, "read_bytes", lambda p: raw if str(p).endswith("/environ") else real(p)):
            self.assertTrue(str(secret_queue._task_file(self.host.agent, "x")).startswith("/c/claude-"))

    def test_architecture_states_what_the_binding_proves(self):
        doc = Path(__file__).resolve().parents[2] / "ARCHITECTURE.md"
        if not doc.exists():
            self.skipTest("ARCHITECTURE.md is not part of this export")
        text = doc.read_text()
        section = text[text.index("## CURRENT / R-0084"):]
        self.assertIn("the caller's output was written into that task's output file", section)
        self.assertRegex(section, r"GAP: R-0084 refusal binding")


class VanishedSend(queue.SecretQueue):
    async def test_send_gone_after_proof_is_binding_unavailable(self):
        real = approval_material.queued_secret_chat

        def proof_then_idle(host, peer):
            proof = real(host, peer)
            self.host.agent.cur_send = None                # the turn ended between the proof and the binding
            return proof
        with patch.object(approval_material, "queued_secret_chat", side_effect=proof_then_idle):
            r, w = await asyncio.open_unix_connection(str(self.el.sock_path))
            try:
                w.write((json.dumps(self.req()) + "\n").encode())
                await w.drain()
                line = await asyncio.wait_for(r.readline(), 5)
            finally:
                w.close()
                await w.wait_closed()
        res = json.loads(line) if line else {}
        self.assertEqual((res.get("result"), res.get("queue"), res.get("queue_reason")),
                         ("refused", "not_queued", "binding_unavailable"))
        self.assertEqual(self.tickets(), [])


for name in [n for n in dir(notice.RefusalNotice) if n.startswith("test_")]:
    setattr(BindingPins, name, None)
for name in [n for n in dir(queue.SecretQueue) if n.startswith("test_")]:
    setattr(VanishedSend, name, None)


if __name__ == "__main__":
    unittest.main()
