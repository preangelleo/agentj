"""Replay the independent inspection's legacy replies through the three real CLIs."""

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest


class LegacyReceipt(unittest.IsolatedAsyncioTestCase):
    async def test_cli_explains_legacy_host_replies(self):
        legacy = "NOT SENT — no unique exact native feedback admission"
        uncertain = "NOT SENT — original native feedback caller is unverified or already issued"
        update = "Update the host and retry from the main chat"
        check = "agentj support list"
        responses = (
            ("period", {"exit": 3, "output": legacy + "."}, update),
            ("as quoted", {"exit": 3, "output": legacy}, update),
            ("structured", {"exit": 3, "reason": "admission_missing", "output": legacy}, update),
            ("already pending", {"exit": 3, "reason": "already_pending", "output": "fixture internal pending wording"}, check),
            ("already pending with legacy wording", {"exit": 3, "reason": "already_pending", "output": legacy}, check),
            ("missing receipt", None, check),
            ("legacy uncertain", {"exit": 3, "output": uncertain + "."}, check),
            ("legacy uncertain without period", {"exit": 3, "output": uncertain}, check),
        )
        repo_host = Path(importlib.util.find_spec("agentj").origin).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="aj-wording-") as tmp:
            root = Path(tmp)
            draft = root / "draft.json"
            draft.write_text("{}")
            sock = root / "support.sock"
            env = {"HOME": tmp, "PATH": os.defpath, "TMPDIR": tmp, "XDG_CONFIG_HOME": str(root / "config"),
                   "AGENTJ_STATE_DIR": str(root / "state"), "AGENTJ_TEST": "1", "AGENTJ_ELEVATE_SOCK": str(sock),
                   "PYTHONPATH": str(repo_host)}
            commands = (
                (("support", "feedback", "Synthetic fixture report"), "support"),
                (("support", "ask", "Synthetic fixture question", "--wait", "0"), "support"),
                (("feedback", "send", str(draft)), "feedback_send"),
            )
            for label, reply, hint in responses:
                for argv, expected_op in commands:
                    with self.subTest(reply=label, command=argv[:2]):
                        seen = []

                        async def respond(reader, writer):
                            request = json.loads(await reader.readline())
                            seen.append((request.get("t"), request.get("op")))
                            if reply is not None:
                                writer.write((json.dumps(reply) + "\n").encode())
                                await writer.drain()
                            writer.close()
                            await writer.wait_closed()

                        sock.unlink(missing_ok=True)
                        async with await asyncio.start_unix_server(respond, sock):
                            cli = await asyncio.create_subprocess_exec(
                                sys.executable, "-B", "-m", "agentj.cli", *argv, cwd=root, env=env,
                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                            )
                            stdout, stderr = await asyncio.wait_for(cli.communicate(), 12)
                        output = stdout.decode()
                        self.assertEqual(cli.returncode, 3 if reply else 1, stderr)
                        self.assertEqual(stderr, b"")
                        self.assertEqual(seen, [("host_diagnostics", expected_op)])
                        self.assertIn(hint, output)
                        if hint == check:
                            self.assertIn("Submission is unconfirmed", output)
                            self.assertNotIn(update, output)
                        self.assertNotIn("native feedback", output)
                        self.assertNotIn("fixture internal pending wording", output)
