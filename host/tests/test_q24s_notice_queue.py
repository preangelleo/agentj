"""Shared Claude host notices must reach the native harness as separate turns."""
import _hermetic  # noqa: F401
import asyncio
import contextlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from _testtmp import TEST_TMP
from agentj import claude_inbound, provenance, shared
from agentj.background_done import CompletionSend
from agentj.compose import Send
from agentj.serve import Host
from agentj.state import State


class SharedNoticeQueue(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, notice_source, *, notice_first=False):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as tmp:
            st = State(Path(tmp) / "state")
            st.init(relay="ws://127.0.0.1:1")
            host = Host(st, events="quiet", read_stdin=False)
            agent = shared.SharedClaudeAgent(host, {"kind": "claude", "dir": tmp, "session_mode": "shared"})
            host.agent = agent
            agent.session = {"sessionId": "fixture", "messagingSocketPath": "/unused"}
            agent.state.status = "working"
            first_write = asyncio.Event()
            second_write = asyncio.Event()
            wait_started = asyncio.Event()
            merge_tested = asyncio.Event()
            writes = []
            loop = asyncio.get_running_loop()

            owner = Send("fixture", "owner", host.hist_add({"k": "phone", "text": "render"}, "", "open")["id"],
                         text="render", source=provenance.phone())
            notice = CompletionSend(host.hist_add({"k": "agent", "via": "background_done", "text": "done"},
                                                  "", "open")["id"], "background complete", ["fixture"])
            notice.source = notice_source
            # A system notice need not be a completion.
            if notice_source == provenance.automation("fixture"):
                del notice.background_done_ids
            first, second = (notice, owner) if notice_first else (owner, notice)

            def record_write(text, source):
                writes.append((source, agent.cur_send))
                if len(writes) == 1:
                    first_write.set()
                else:
                    agent.input_seen.set()
                    agent.done.set()
                    second_write.set()

            def fake_harness(session, text, source):
                loop.call_soon_threadsafe(record_write, text, source)

            queued = agent._wait_busy_input

            async def observe_busy_input(config):
                wait_started.set()
                return await queued(config)

            merge = agent._merge_queued

            async def observe_merge():
                await merge()
                merge_tested.set()

            with patch.object(shared, "claude_send", fake_harness), \
                    patch.object(shared, "CLAUDE_INPUT_WAIT", .04), \
                    patch.object(claude_inbound, "hold_reason", return_value=None), \
                    patch.object(agent, "_identity_refresh", AsyncMock()), \
                    patch.object(agent, "_wait_busy_input", observe_busy_input), \
                    patch.object(agent, "_merge_queued", observe_merge), \
                    patch.object(host.background_done, "complete", return_value=0):
                task = asyncio.create_task(agent.run())
                try:
                    agent.submit(first)
                    await asyncio.wait_for(first_write.wait(), 3)
                    agent.submit(second)
                    await asyncio.wait_for(wait_started.wait(), 3)
                    await asyncio.wait_for(merge_tested.wait(), 3)
                    self.assertIs(agent.cur_send, first, "a queued notice or owner request replaced the active Send")
                    self.assertIs(host._turn_started[0], first)
                    self.assertEqual(len(writes), 1)
                    self.assertEqual(agent.q.qsize(), 1)
                    agent.state.status = "idle"
                    agent.input_seen.set()
                    agent.done.set()
                    await asyncio.wait_for(second_write.wait(), 3)
                    self.assertEqual(writes, [(provenance.normalize(first.source), first),
                                              (provenance.normalize(second.source), second)])
                    self.assertFalse(provenance.is_owner(notice.source))
                finally:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

    async def test_completion_waits_behind_owner(self):
        await self.exercise(provenance.system())

    async def test_unverified_completion_waits_behind_owner(self):
        await self.exercise(provenance.normalize(None))

    async def test_automation_notice_waits_behind_owner(self):
        await self.exercise(provenance.automation("fixture"))

    async def test_owner_waits_behind_completion_already_sent(self):
        await self.exercise(provenance.system(), notice_first=True)
