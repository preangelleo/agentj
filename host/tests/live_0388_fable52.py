"""Opt-in Fable 5.2 regression on the first-party Messages API (Linux).

From host/tests: python -m unittest -v live_0388_fable52
Requires ANTHROPIC_API_KEY or a key in the file selected by AJ_LIVE_KEY_FILE.
No discovery by ordinary test gates. The transcript uses private tmpfs and is removed
on exit. The receipt contains only statuses, block counts and token counts.
"""
import _hermetic  # noqa: F401
import asyncio
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from agentj.core import llm, presets
from agentj.core.loop import Loop
from agentj.core.pipeline import Gate
from agentj.core.session import Session
from live_0373_preserved_thinking import key_from

MODEL = "claude-fable-5-2"
ENDPOINT = "https://api.anthropic.com/v1/messages"
MAX_REQUESTS = 8
MAX_OUTPUT = 1200
SYSTEM = "Answer the synthetic arithmetic exercises with just the final result. Do not invoke tools."
TOOLS = [{"type": "function", "function": {"name": "fixture", "description": "Return a test fixture only on request.",
                                           "parameters": {"type": "object", "properties": {}}}}]
FIRST = "Find the least positive integer with remainders 3, 5 and 7 modulo 17, 19 and 23 respectively."
SECOND = "Solve the same problem with remainders 11, 13 and 17 respectively."
EDITED = "Solve the same problem with remainders 7, 13 and 11 respectively."
FOLLOW = "Solve the same problem with remainders 16, 11 and 13 respectively."
APPEND = "Find the smallest positive integer congruent to that result modulo 7429."
THINKING_FIELDS = {"thinking": "signature", "redacted_thinking": "data"}


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).digest()


def thinking(blocks):
    return [block for block in blocks if block.get("type") in THINKING_FIELDS]


class LiveFable52(unittest.TestCase):
    def setUp(self):
        self.preset = replace(presets.resolve(f"anthropic/{MODEL}", environ={}), fallback=())
        key = os.environ.get(self.preset.key_env) or key_from(os.environ.get("AJ_LIVE_KEY_FILE", ""), self.preset.key_env)
        if not key:
            self.skipTest("ANTHROPIC_API_KEY unavailable: no authenticated request made")
        self.env = {self.preset.key_env: key}
        try:
            ram = subprocess.run(["findmnt", "-n", "-o", "FSTYPE", "--mountpoint", "/dev/shm"],
                                 capture_output=True, check=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            self.skipTest("cannot verify a private tmpfs transcript location")
        if ram.stdout.strip() != "tmpfs":
            self.skipTest("/dev/shm is not tmpfs")
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aj-fable52-", dir="/dev/shm")))
        self.receipts = []
        self.tokens = [0, 0]
        self.addCleanup(self.receipt)

    def receipt(self):
        summary = [{"turn": row["turn"], "http": row["http"], "exact_model": row["exact_model"],
                    "replayed": len(row["replayed"])} for row in self.receipts]
        print(json.dumps({"model": MODEL, "requests": summary, "input_tokens": self.tokens[0],
                          "output_tokens": self.tokens[1]}), flush=True)

    def transport(self, url, headers, body, timeout):
        self.assertTrue(url == ENDPOINT, "the test key is only sent to Anthropic's first-party Messages endpoint")
        self.assertLess(len(self.receipts), MAX_REQUESTS, "request cap reached")
        data = json.loads(body)
        self.assertTrue(data["model"] == MODEL and data.get("stream") and data["max_tokens"] == MAX_OUTPUT)
        replayed = thinking(block for msg in data["messages"] if msg["role"] == "assistant" for block in msg["content"])
        row = {"turn": self.label, "http": None, "exact_model": False,
               "replayed": tuple(map(fingerprint, replayed)),
               "system": fingerprint(data.get("system")), "tools": fingerprint(data.get("tools")),
               "user2_edited": any(block.get("text") == EDITED for msg in data["messages"] if msg["role"] == "user"
                                   for block in msg["content"])}
        self.receipts.append(row)
        status, raw = llm._stream_transport(url, headers, body, timeout)
        row["http"] = status
        if status != 200:
            return status, raw

        def observed_lines():
            message_start = False
            for line in raw:
                if line.startswith(b"event:"):
                    message_start = line[6:].strip() == b"message_start"
                elif message_start and line.startswith(b"data:"):
                    row["exact_model"] = json.loads(line[5:])["message"].get("model") == MODEL
                yield line

        return status, observed_lines()

    def call(self, *args, **kwargs):
        return llm.chat(*args, **kwargs, transport=self.transport, timeout=45, max_tokens=MAX_OUTPUT,
                        sleep=lambda _: None)

    def run_turn(self, label, session, prompt, expected, *, system=SYSTEM, specs=TOOLS):
        self.label = label
        start = len(self.receipts)
        loop = Loop(preset=self.preset, system=system, specs=specs, session=session, gate=Gate(self.root),
                    environ=self.env, call=self.call, max_steps=1, auto_compact=False)
        try:
            result = asyncio.run(loop.run(prompt))
        except llm.LLMError as exc:
            self.fail(f"{label}: {exc.kind} (HTTP {exc.status})")
        self.tokens[0] += result["usage"]["input"]
        self.tokens[1] += result["usage"]["output"]
        self.assertEqual([row["http"] for row in self.receipts[start:]], [200], f"{label}: first request must succeed")
        row = self.receipts[start]
        self.assertTrue(row["exact_model"], f"{label}: API did not identify itself as {MODEL}")
        self.assertTrue(row["replayed"] == expected, f"{label}: wrong replay set or thinking block changed")
        self.assertTrue(result["reason"] == "done" and bool(result["text"].strip()), f"{label}: no completed text reply")
        return row

    def last_thinking(self, session):
        blocks = thinking(session.load()[-1].get("_anthropic_blocks") or [])
        signed = blocks and all(b.get(THINKING_FIELDS[b["type"]]) for b in blocks)
        self.assertTrue(signed, f"{self.label}: provider produced no complete signed or redacted thinking to test")
        return tuple(map(fingerprint, blocks))

    def test_append_and_three_rewrites_use_only_current_thinking(self):
        session = Session(self.root / "fable52.jsonl")
        self.run_turn("baseline", session, FIRST, ())
        first = self.last_thinking(session)
        base = self.run_turn("append-only", session, SECOND, first)
        self.last_thinking(session)
        unchanged = session.path.read_text(encoding="utf-8")
        cases = (("system", {"system": SYSTEM + " Write in base 10."}, ()),
                 ("tools", {"specs": []}, ()),
                 ("earlier-message", {}, first))
        for label, options, retained in cases:
            with self.subTest(edit=label):
                # Fork each edit from the same two turns, so the previous edit cannot conceal stale blocks.
                self.assertEqual(unchanged.count(SECOND), 1, "fixture's earlier user turn must be unambiguous")
                content = unchanged.replace(SECOND, EDITED, 1) if label == "earlier-message" else unchanged
                session.path.write_text(content, encoding="utf-8")
                row = self.run_turn(label, session, FOLLOW, retained, **options)
                self.assertEqual(row["system"] != base["system"], label == "system")
                self.assertEqual(row["tools"] != base["tools"], label == "tools")
                self.assertEqual(row["user2_edited"], label == "earlier-message")
                recent = self.last_thinking(session)
                self.run_turn(label + "-append", session, APPEND, retained + recent, **options)


if __name__ == "__main__":
    unittest.main()
