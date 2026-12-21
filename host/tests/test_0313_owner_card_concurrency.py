"""Paired web owner calls while a real busy-run renderer and shared Claude children overlap."""
import asyncio
import json
import secrets
import shlex
import sys
import unittest
from unittest.mock import AsyncMock, patch

import test_0355_feedback_owner as fixture
from test_f17 import enroll

from agentj import provenance, shared_hook, shared_turn_origin


@unittest.skipUnless(sys.platform == "linux", "real Linux process lineage")
class ConcurrentOwner(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixture.SharedFeedback.asyncSetUp
    end_native = fixture.SharedFeedback.end_native
    review = fixture.SharedFeedback.review
    begin = fixture.SharedFeedback.begin
    native_record = fixture.SharedFeedback.native_record
    native_exec = fixture.SharedFeedback.native_exec
    command = fixture.SharedFeedback.command
    note_safari_delivery = fixture.SharedFeedback.note_safari_delivery
    secret_source_events = fixture.SharedFeedback.secret_source_events

    async def queue_owner(self):
        with patch.object(self.host, "_setup_round_trip", AsyncMock()), patch.object(self.host, "_model_set_flush", AsyncMock()):
            await self.host._app(self.remote, {"t": "say", "sid": secrets.token_urlsafe(16),
                                              "text": "弹出，填密钥", "ts": 0})

    async def start_renderer(self):
        ready = self.root / "render-ready"
        release = self.root / "render-exit"
        script = """
import json
import os
import pathlib
import sys
import time
from agentj.elevate import client_request
from agentj.state import State

ready, release, trigger, outcome = [pathlib.Path(p) for p in sys.argv[1:]]
ready.touch()
while not release.exists():
    if trigger.exists() and not outcome.exists():
        result = client_request(State(), {
            "t": "secret", "name": "TEST_RENDER_INPUT", "dest": "env:fixture.env#TEST_RENDER_INPUT",
            "purpose": "Render fixture only", "cwd": os.getcwd(), "wait": .2,
        }, timeout=3)
        outcome.write_text(json.dumps(result))
    time.sleep(.02)
"""
        self.render_trigger = self.root / "render-request"
        self.render_outcome = self.root / "render-outcome"
        render = await asyncio.create_subprocess_exec(
            sys.executable, "-c",
            "from agentj import busy,cli; busy.capacity = lambda **kw: {'can_start': 1}; cli.main()",
            "busy", "run", "--label", "Render fixture", "--",
            sys.executable, "-c", script, str(ready), str(release),
            str(self.render_trigger), str(self.render_outcome),
            env=self.native_env, cwd=self.root, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )

        async def stop():
            release.touch()
            try:
                await asyncio.wait_for(render.wait(), 5)
            except TimeoutError:
                render.terminate()
                await render.wait()
        self.addAsyncCleanup(stop)
        async with asyncio.timeout(8):
            while not ready.exists() and render.returncode is None:
                await asyncio.sleep(.02)
        self.assertIsNone(render.returncode)
        async with asyncio.timeout(4):
            while True:
                self.host.busy.refresh_outside(units=False)
                if any(item.get("label") == "Render fixture" and item.get("status") == "running"
                       for item in self.host.busy.outside):
                    break
                await asyncio.sleep(.02)

    def secret_argv(self):
        return ["secret", "request", "--name", "TEST_RENDER_INPUT", "--purpose", "Fill the rendering configuration",
                "--dest", "env:fixture.env#TEST_RENDER_INPUT", "--json"]

    async def secret_request(self):
        code, output, _ = await self.native_exec({
            "python": "import json, sys; from agentj import cli, elevate; elevate.REQUEST_WAIT = .35; "
                      "sys.argv[1:] = json.loads(sys.argv[1]); cli.main()",
            "arg": json.dumps(self.secret_argv()),
        })
        result = json.loads(output)
        if result["result"] == "native_pending":
            self.assertEqual(code, 0)
        return result

    async def start_channel(self):
        self.channel = shared_hook.Channel(self.agent, self.st.root / "fixture-hook.sock")
        await self.channel.start()
        self.addAsyncCleanup(self.channel.stop)
        self.agent.issue_hook_token()
        self.token_path = shared_hook.token_path(self.st.root, self.native.pid)

    async def wire_hook(self, name, **kw):
        code, output, _ = await self.native_exec({
            "python": "import json, socket, sys; from pathlib import Path; "
                      "path, token, obj = json.loads(sys.argv[1]); "
                      "obj['agentj_token'] = Path(token).read_text(); "
                      "s = socket.socket(socket.AF_UNIX); s.connect(path); "
                      "s.sendall((json.dumps(obj)+'\\n').encode()); "
                      "print(s.makefile().readline(), end='')",
            "arg": json.dumps([str(self.channel.path), str(self.token_path),
                               {"hook_event_name": name, "session_id": self.agent.session["sessionId"], **kw}]),
        })
        self.assertEqual(code, 0)
        return json.loads(output)

    async def held_stop(self):
        await self.start_renderer()
        await self.start_channel()
        # Fresh attachment to an already-running shared harness.
        from agentj.core.process_evidence import now
        self.host._nonowner_floor = now()
        self.agent.bg_known = None
        await self.wire_hook("SubagentStart", agent_id="review", agent_type="general-purpose")
        await self.wire_hook("Stop", background_tasks=[], last_assistant_message="Previous round")
        self.assertIsNotNone(self.agent.state._deferred_stop)

    async def child_finished(self):
        await self.held_stop()
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent._foreground_open(), 0)

    async def test_owner_secret_while_busy_run_and_child_just_ended(self):
        enroll(self.st, self.phone)
        await self.child_finished()
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)
        result = await self.secret_request()
        self.assertEqual(result["result"], "pending", (result, await self.secret_source_events()))
        self.assertTrue(any(frame.get("t") == "elev" and frame.get("id") == result["id"]
                            for _, frame in self.events))

    async def active_owner(self):
        enroll(self.st, self.phone)
        await self.start_renderer()
        await self.start_channel()
        from agentj.core.process_evidence import now
        self.host._nonowner_floor = now()
        self.agent.bg_known = None
        await self.wire_hook("SubagentStart", agent_id="render-review", agent_type="general-purpose")
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)
        self.assertEqual(self.agent._foreground_open(), 1)
        return {"tool_use_id": "fixture-main-tool", "tool_name": "Bash", "prompt_id": self.agent.turn_prompt_id,
                "cwd": str(self.root), "tool_input": {"command": shlex.join(["agentj", *self.secret_argv()])}}

    async def test_owner_secret_while_same_process_child_is_running(self):
        event = await self.active_owner()
        await self.wire_hook("PreToolUse", **event)
        result = await self.secret_request()
        self.assertEqual(result["result"], "native_pending", (result, await self.secret_source_events()))
        self.assertFalse(self.host.elevate.cards, "The shell receipt cannot open a card")
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(result)})
        self.assertEqual(sum(frame.get("t") == "elev" for _, frame in self.events), 1,
                         "The PostToolUse hook must not return before card delivery")
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(result)})
        await self.wire_hook("PreToolUse", **event)
        self.assertEqual((await self.secret_request())["result"], "refused")
        self.assertEqual(sum(frame.get("t") == "elev" for _, frame in self.events), 1)

    async def test_active_child_secret_is_refused_even_with_a_fresh_shell(self):
        event = await self.active_owner()
        # Set a prior known clean observation. Birth/ancestry alone cannot
        # distinguish this child shell from the foreground in this generation.
        self.host._nonowner_floor -= 3
        self.agent.bg_known = self.agent._generation()
        await self.wire_hook("PreToolUse", **event, agent_id="render-review", agent_type="general-purpose")
        result = await self.secret_request()
        self.assertEqual((result["result"], result.get("why")), ("refused", "secret_source"))
        self.assertFalse(self.host.elevate.cards)

    async def test_overlap_receipt_requirement_is_specific_to_web_turn(self):
        from agentj import shared_secret_request

        await self.active_owner()
        self.assertTrue(shared_secret_request.concurrent(self.agent))
        for source in (provenance.terminal(), provenance.wechat_owner(), provenance.system()):
            await self.begin(source=source)
            self.assertFalse(shared_secret_request.concurrent(self.agent))

    async def test_native_receipt_cannot_be_completed_by_a_child_or_later_turn(self):
        event = await self.active_owner()
        await self.wire_hook("PreToolUse", **event)
        receipt = await self.secret_request()
        self.assertEqual(receipt["result"], "native_pending")
        await self.wire_hook("PostToolUse", **event, agent_id="render-review", agent_type="general-purpose",
                             tool_response={"stdout": json.dumps(receipt)})
        self.assertFalse(self.host.elevate.cards)
        await self.begin()
        self.native_record(prompt_id="next-prompt")
        self.agent.read_transcript()
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(receipt)})
        self.assertFalse(self.host.elevate.cards)

    async def test_system_notice_cannot_use_inherited_owner_display(self):
        enroll(self.st, self.phone)
        await self.start_renderer()
        await self.begin()
        self.note_safari_delivery()
        await self.begin(source=provenance.system())
        shared_turn_origin.prepare(self.agent, provenance.system())
        self.assertTrue(self.agent.cur_send.approval_origin["verified"])
        self.native_record(prompt_id="system-notice")
        self.agent.read_transcript()
        result = await self.secret_request()
        self.assertEqual((result["result"], result.get("why")), ("refused", "secret_source"))
        self.assertFalse(self.host.elevate.cards)

    async def test_running_renderer_cannot_request_secret_during_owner_turn(self):
        enroll(self.st, self.phone)
        await self.child_finished()
        await self.begin()
        self.note_safari_delivery()
        await self.check_renderer_secret_refused()

    async def check_renderer_secret_refused(self):
        self.render_trigger.touch()
        async with asyncio.timeout(4):
            while not self.render_outcome.exists():
                await asyncio.sleep(.01)
        result = json.loads(self.render_outcome.read_text())
        self.assertEqual((result["result"], result.get("why")), ("refused", "secret_source"))
        self.assertFalse(self.host.elevate.cards)

    async def test_intervening_tool_does_not_make_held_stop_an_empty_snapshot(self):
        enroll(self.st, self.phone)
        await self.held_stop()
        await self.wire_hook("PreToolUse", agent_id="review", agent_type="general-purpose",
                             tool_name="Bash", tool_use_id="intervening-call", tool_input={"command": "true"})
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertIsNone(self.agent.bg_known)
        await self.begin()
        self.note_safari_delivery()
        result = await self.secret_request()
        self.assertEqual((result["result"], result.get("why")), ("refused", "secret_source"))

    def child_read(self):
        path = self.root / "synthetic.txt"
        path.write_text("inspection fixture\n")
        event = dict(self.child_bash(), tool_name="Read", tool_input={"file_path": str(path)})
        return event, path

    async def read_response(self, path):
        code, content, stderr = await self.native_exec({
            "python": "import sys; from pathlib import Path; print(Path(sys.argv[1]).read_text(), end='')",
            "arg": str(path),
        })
        self.assertEqual(code, 0, stderr)
        self.assertEqual(content, "inspection fixture\n")
        return {"type": "text", "file": {"filePath": str(path), "content": content,
                        "numLines": 1, "startLine": 1, "totalLines": 1}}

    async def finish_child_after_read(self):
        await self.held_stop()
        event, path = self.child_read()
        await self.wire_hook("PreToolUse", **event)
        await self.wire_hook("PostToolUse", **event, tool_response=await self.read_response(path))
        self.assertIsNone(self.agent.bg_known)
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent._foreground_open(), 0)
        self.assertFalse(self.agent.bg_live or self.agent.bg_parent or self.agent.bg_nested)
        self.host.busy.refresh_outside(units=False)
        self.assertTrue(any(row.get("label") == "Render fixture" and row.get("status") == "running"
                            for row in self.host.busy.outside))

    async def test_child_finishes_after_read_only_tool(self):
        enroll(self.st, self.phone)
        await self.held_stop()
        child_tool = self.child_bash()
        await self.wire_hook("PreToolUse", **child_tool)
        await self.wire_hook("PostToolUse", **child_tool, tool_response={"stdout": "", "exitCode": 0})
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent._foreground_open(), 0)
        self.assertFalse(self.agent.bg_live)
        self.assertFalse(self.agent.bg_nested)
        await self.owner_secret_after_child()

    async def test_child_finishes_after_native_read(self):
        enroll(self.st, self.phone)
        await self.finish_child_after_read()
        await self.owner_secret_after_child()

    async def begin_after_read(self):
        enroll(self.st, self.phone)
        await self.finish_child_after_read()
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)
        return {"tool_use_id": "fixture-main-tool", "tool_name": "Bash", "cwd": str(self.root),
                "prompt_id": self.agent.turn_prompt_id}

    async def test_child_secret_refused_after_read_before_child_stop(self):
        owner_tool = await self.active_owner()
        path = self.root / "synthetic.txt"
        path.write_text("inspection fixture\n")
        child = {"agent_id": "render-review", "agent_type": "general-purpose"}
        read = {**child, "tool_name": "Read", "tool_use_id": "fixture-active-read", "cwd": str(self.root),
                "tool_input": {"file_path": str(path)}}
        await self.wire_hook("PreToolUse", **read)
        await self.wire_hook("PostToolUse", **read, tool_response=await self.read_response(path))
        self.assertEqual(self.agent._foreground_open(), 1)
        await self.wire_hook("PreToolUse", **owner_tool, **child)
        result = await self.secret_request()
        self.assertEqual((result["result"], result.get("why")), ("refused", "secret_source"))
        self.assertFalse(self.host.elevate.cards)

    async def test_renderer_secret_refused_after_child_read_and_stop(self):
        await self.begin_after_read()
        self.assertEqual(self.agent.bg_known, self.agent._generation())
        await self.check_renderer_secret_refused()

    async def test_incomplete_or_mismatched_read_does_not_settle_inventory(self):
        # Start a fresh held snapshot for each unknown completion.
        await self.held_stop()
        for failure in ("changed_input", "different_tool", "failed", "malformed", "missing", "background"):
            with self.subTest(failure=failure):
                if failure != "changed_input":
                    await self.wire_hook("SubagentStart", agent_id="review", agent_type="general-purpose")
                    await self.wire_hook("Stop", background_tasks=[], last_assistant_message="Previous round")
                self.assertIsNotNone(self.agent.__dict__.get("_pending_bg_inventory"))
                event, path = self.child_read()
                await self.wire_hook("PreToolUse", **event)
                response = await self.read_response(path)
                if failure == "changed_input":
                    event["tool_input"] = {"file_path": str(path), "offset": 2}
                elif failure == "different_tool":
                    event.update(tool_name="Bash", tool_input={"command": "true"})
                elif failure == "malformed":
                    response = {"file": {}}
                elif failure == "background":
                    response["backgroundTaskId"] = "unresolved-task"
                if failure != "missing":
                    hook = "PostToolUseFailure" if failure == "failed" else "PostToolUse"
                    await self.wire_hook(hook, **event, tool_response=response)
                await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
                self.assertEqual(self.agent._foreground_open(), 0)
                self.assertIsNone(self.agent.bg_known)
                if failure == "background":
                    self.assertEqual(self.agent.bg_parent, {"unresolved-task": "review"})

    async def owner_secret_after_child(self):
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)
        counts = []
        for index in range(4):
            event = {"tool_use_id": f"fixture-owner-{index}", "tool_name": "Bash", "cwd": str(self.root),
                     "prompt_id": self.agent.turn_prompt_id, "tool_input": {"command": shlex.join(["agentj", *self.secret_argv()])}}
            await self.wire_hook("PreToolUse", **event)
            result = await self.secret_request()
            counts.append((result["result"], result.get("why")))
            await self.wire_hook("PostToolUse", **event, tool_response={"stdout": json.dumps(result)})
            if any(frame.get("t") == "elev" for _, frame in self.events):
                break
        sent = sum(frame.get("t") == "elev" for _, frame in self.events)
        reasons = [(r.get("code"), r.get("outcome")) for r in await self.secret_source_events()]
        print(f"owner request outcomes={counts}; fixture cards={sent}; source codes={reasons}", flush=True)
        self.assertEqual(sent, 1, "the paired web owner's new request needs a card after the child has ended")

    def child_bash(self):
        return {"agent_id": "review", "agent_type": "general-purpose", "tool_use_id": "fixture-read-only",
                "tool_name": "Bash", "cwd": str(self.root), "tool_input": {"command": "true"}}

    async def test_child_background_bash_keeps_inventory_unknown(self):
        enroll(self.st, self.phone)
        await self.held_stop()
        event = self.child_bash()
        await self.wire_hook("PreToolUse", **event)
        # Even a Bash call advertised as synchronous can be backgrounded by Claude.
        await self.wire_hook("PostToolUse", **event, tool_response={"backgroundTaskId": "fixture-child-shell"})
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent._foreground_open(), 0)
        self.assertEqual(self.agent.bg_parent, {"fixture-child-shell": "review"})
        self.assertIsNone(self.agent.bg_known)
        await self.begin()
        self.note_safari_delivery()
        result = await self.secret_request()
        self.assertEqual((result["result"], result.get("why")), ("refused", "secret_source"))
        self.assertFalse(self.host.elevate.cards)

    async def test_other_call_cannot_settle_child_bash(self):
        await self.held_stop()
        event = self.child_bash()
        await self.wire_hook("PreToolUse", **event)
        await self.wire_hook("PostToolUse", **{**event, "tool_use_id": "fixture-other-call"},
                             tool_response={"stdout": "", "exitCode": 0})
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent._foreground_open(), 0)
        self.assertIsNone(self.agent.bg_known)

    async def test_failed_child_bash_cannot_settle_inventory(self):
        await self.held_stop()
        event = self.child_bash()
        await self.wire_hook("PreToolUse", **event)
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": "", "exit_code": 1})
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent._foreground_open(), 0)
        self.assertIsNone(self.agent.bg_known)

    async def test_owner_process_and_application_ingress_after_completed_child_bash(self):
        enroll(self.st, self.phone)
        await self.held_stop()
        event = self.child_bash()
        await self.wire_hook("PreToolUse", **event)
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": "", "exitCode": 0})
        self.assertIsNone(self.agent.bg_known, "Child tool completion is insufficient while the child is active")
        await self.wire_hook("SubagentStop", agent_id="review", agent_type="general-purpose")
        self.assertEqual(self.agent.bg_known, self.agent._generation())
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)

        await self.privacy_and_tts()

    async def request(self, body, *, ctl=False, card=False):
        driver = ("from agentj.names import ctl_call as call" if ctl else
                  "from agentj.elevate import client_request as call")
        options = ", on_card=lambda _: None" if card else ""
        code, stdout, stderr = await self.native_exec({
            "python": "import json,sys; from agentj.state import State; " + driver + "; "
                      f"print(json.dumps(call(State(), json.loads(sys.argv[1]), timeout=8{options})))",
            "arg": json.dumps(body),
        })
        self.assertEqual(code, 0, stderr)
        return json.loads(stdout)

    async def test_owner_process_and_application_ingress_after_native_read(self):
        await self.begin_after_read()
        await self.privacy_and_tts()

    async def privacy_and_tts(self):
        from agentj import tts_import

        # Privacy and TTS enter the real socket with distinct owner-proof paths.
        # Stub the model and TTS imports only. No provider call or settings write is needed.
        draft = {"body": "Synthetic privacy check"}
        result = await self.request({"t": "privacy_check", "gate": "plaza", "draft": draft})
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(self.model_drafts, [draft])
        with patch.object(tts_import, "run"):
            result = await self.request({"t": "tts_voice", "action": "list"})
        self.assertTrue(result["ok"], result)
        self.assertFalse(self.host.elevate.cards)

    async def test_file_show_retains_native_main_admission_while_child_runs(self):
        await self.file_show(self.active_owner)

    async def test_file_show_after_native_read(self):
        await self.file_show(self.begin_after_read)

    async def file_show(self, start_owner):
        from agentj.peer_service import PeerService
        from test_inline_media_stream import PNG

        self.host.peers = PeerService(self.host)
        event = await start_owner()
        image = self.root / "result.png"
        image.write_bytes(PNG)
        args = ["file", "show", str(image), "--json"]
        inp = {"command": shlex.join(["agentj", *args])}
        event.update(tool_input=inp, tool_use_id="fixture-main-file")
        code, out, _ = await self.command(*args)
        self.assertNotEqual(code, 0)
        self.assertNotEqual(json.loads(out).get("result"), "queued")
        self.register_file_call(event)
        decision = await self.wire_hook("PermissionRequest", **event)
        self.assertEqual(decision["hookSpecificOutput"]["decision"]["behavior"], "allow")
        send_code, send_out, _ = await self.command("file", "send", str(image), "--to", "wechat", "--json")
        self.assertEqual(send_code, 1)
        self.assertEqual(json.loads(send_out)["why"], "native_admission_request_mismatch")
        code, out, _ = await self.command(*args)
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["result"], "queued")
        await self.wire_hook("PostToolUse", **event, agent_type="general-purpose", agent_id="render-review",
                             tool_response={"stdout": out})
        self.assertFalse(self.host.hist.get(self.host.cur_turn).get("media"))
        await self.wire_hook("PostToolUse", **event, tool_response={"stdout": out})
        await self.host.peers.xfer.broker.drain()
        self.assertEqual(len(self.host.hist.get(self.host.cur_turn).get("media") or []), 1)

    def register_file_call(self, event):
        record = {"type": "assistant", "uuid": "fixture-native-file-record", "cwd": str(self.root),
                  "message": {"role": "assistant", "id": "fixture-native-file-msg",
                              "content": [{"type": "tool_use", "id": event["tool_use_id"],
                                           "name": "Bash", "input": event["tool_input"]}]}}
        with self.agent.transcript.open("a") as out:
            out.write(json.dumps(record) + "\n")

    async def test_file_send_requires_its_own_main_tool_during_overlap(self):
        await self.file_send(self.active_owner)

    async def test_file_send_after_native_read(self):
        await self.file_send(self.begin_after_read)

    async def file_send(self, start_owner):
        from agentj import approval_jev, wechat_forward
        from agentj.peer_service import PeerService

        self.host.peers = PeerService(self.host)
        event = await start_owner()
        image = self.root / "delivery.txt"
        image.write_text("Synthetic render result")
        args = ["file", "send", str(image), "--to", "wechat", "--json"]
        event.update(tool_input={"command": shlex.join(["agentj", *args])}, tool_use_id="fixture-wechat-send")
        self.register_file_call(event)
        async def deliver(_host, _file, _binding, *, valid):
            self.assertTrue(valid())
            return {"result": "sent_to_wechat", "platform_accepted": True}

        send = AsyncMock(side_effect=deliver)
        with (patch.object(wechat_forward, "file_binding", return_value={"inbound": False}),
              patch.object(wechat_forward, "file_binding_live", return_value=True),
              patch.object(wechat_forward, "send_file", send),
              patch.object(self.host, "ask", wraps=self.host.ask) as policy,
              patch.object(approval_jev, "available", return_value=False, create=True)):
            permission = asyncio.create_task(self.wire_hook("PermissionRequest", **event))
            async with asyncio.timeout(5):
                while not permission.done():
                    cards = [obj for _, obj in self.events if obj.get("t") == "ask"]
                    if cards:
                        send.assert_not_called()
                        await self.host._app(self.remote, self.phone.answer(cards[-1], True))
                        break
                    await asyncio.sleep(.01)
            decision = await permission
            self.assertEqual(decision["hookSpecificOutput"]["decision"]["behavior"], "allow", decision)
            policy.assert_awaited_once()
            code, out, _ = await self.command(*args)
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["result"], "queued")
            await self.wire_hook("PostToolUse", **event, agent_type="general-purpose", agent_id="render-review",
                                 tool_response={"stdout": out})
            send.assert_not_called()
            await self.wire_hook("PostToolUse", **event, tool_response={"stdout": out})
            await self.host.peers.xfer.broker.drain()
            send.assert_awaited_once()

    async def test_plaza_after_child_finishes_requires_paired_signature(self):
        enroll(self.st, self.phone)
        await self.child_finished()
        await self.begin()
        self.note_safari_delivery()
        await self.plaza_install()

    async def test_plaza_install_and_uninstall_after_native_read(self):
        from agentj import approval_jev, approvals, market

        await self.begin_after_read()
        target = await self.plaza_install()
        with patch.object(approval_jev, "available", return_value=False, create=True):
            req = {"t": "plaza_uninstall", "name": "demo-flow", "harness": "claude_code"}
            result = await self.with_phone_answer(self.request(req, card=True), before_answer=lambda _: self.assertTrue(target.is_dir()))
        self.assertTrue(result["ok"], result)
        self.assertFalse(target.exists())
        self.assertEqual(market.read_installed(self.st), [])
        self.assertEqual(approvals.check_record(self.st, approvals.read_log(self.st)[-1]), "ok")

    async def plaza_install(self):
        from agentj import approval_jev, approvals, bundle, cloud, fence, market, plaza, plaza_host, plaza_perms
        from market_fixtures import API, PkgServer, make_workflow

        cloud.write_cloud(self.st, {"api": API, "host_id": "h_1",
                                   "tenant": {"slug": "demo", "name": "Demo"}, "linked_at": 1, "last_seq": 0})
        packages = PkgServer()
        sample = make_workflow(self.root / "src", requires={"harness": ["claude_code"]},
                               install={"post_install": [], "verify": None}, roles=[], automations=[],
                               permissions={"tools": ["WebFetch"]},
                               files={"params.schema.json": '{"type":"object","properties":{}}',
                                      "README.md": "# Synthetic", "scaffold/CLAUDE.md": "Synthetic"})
        packages.add(bundle.build(sample)[0])
        handle = plaza_host.handle
        target = self.root / "installed" / "demo-flow"
        permission_home = self.root / "permission-home"
        (permission_home / ".claude").mkdir(parents=True)
        (permission_home / ".claude" / "settings.json").write_text('{"permissions":{"allow":[]}}')

        async def offline(host, req, emit):
            return await handle(host, req, emit, post=packages, get=packages.get)

        with (patch.object(plaza_host, "handle", offline), patch.object(plaza, "seat_gate"),
              patch.object(approval_jev, "available", return_value=False, create=True),
              patch.object(plaza_perms, "_home", return_value=permission_home),
              patch.object(fence, "host_write_refusal", side_effect=lambda st, path: None if path == str(target) else "protected")):
            req = {"t": "plaza_install", "name": "demo-flow", "harness": "claude_code",
                   "workspace": str(target.parent)}
            result = await self.with_phone_answer(self.request(req, card=True), before_answer=lambda _: self.assertFalse(target.exists()))
        self.assertTrue(result["ok"], result)
        self.assertTrue(target.is_dir())
        self.assertEqual(sum(obj.get("t") == "ask" for _, obj in self.events), 1)
        self.assertEqual(market.read_installed(self.st)[0]["perm_grant"]["device"], self.phone.did)
        self.assertEqual(approvals.check_record(self.st, approvals.read_log(self.st)[-1]), "ok")
        return target

    async def with_phone_answer(self, request, *, before_answer=None):
        first_event = len(self.events)
        call = asyncio.create_task(request)
        try:
            async with asyncio.timeout(7):
                while not call.done():
                    cards = [obj for _, obj in self.events[first_event:] if obj.get("t") == "ask"]
                    if cards:
                        self.assertEqual(len(cards), 1)
                        if before_answer is not None:
                            before_answer(cards[0])
                        await self.host._app(self.remote, self.phone.answer(cards[0], True))
                        break
                    await asyncio.sleep(.01)
                return await call
        finally:
            if not call.done():
                call.cancel()
                await asyncio.gather(call, return_exceptions=True)

    async def test_plaza_permissions_after_native_read(self):
        from agentj import approval_jev, approvals

        await self.begin_after_read()
        req = {"t": "plaza_perm", "name": "demo-flow", "version": "1.0.0", "sha256": "a" * 64,
               "items": [{"kind": "tool", "name": "WebFetch"}]}
        with patch.object(approval_jev, "available", return_value=False, create=True):
            result = await self.with_phone_answer(self.request(req, card=True))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["device"], self.phone.did)
        self.assertEqual(approvals.check_record(self.st, approvals.read_log(self.st)[-1]), "ok")

    async def test_workflow_mail_retry_after_native_read(self):
        from agentj import workflow_mail

        await self.begin_after_read()
        service = self.host.elevate.workflow_mail = workflow_mail.Service(self.host.elevate.contacts)
        delivery = "fixture-delivery"
        data = service.load()
        data["grants"]["demo-flow"] = {"core": {"id": "fixture-grant", "binding": {"primary": "owner@example.invalid"}}}
        data["deliveries"][delivery] = {"status": "unknown", "grant": "fixture-grant", "manifest_sha256": "a" * 64}
        service.save(data)

        def assert_waiting(card):
            self.assertFalse(service.load()["deliveries"][delivery].get("retry_allowed"))
            self.assertTrue(card["passkey_required"])

        req = {"t": "workflow_mail", "op": "retry", "workflow_id": "demo-flow", "delivery": delivery}
        result = await self.with_phone_answer(self.request(req, card=True), before_answer=assert_waiting)
        self.assertTrue(result["retry_once"], result)
        self.assertTrue(service.load()["deliveries"][delivery]["retry_allowed"])

    async def test_gmail_send_after_native_read(self):
        await self.gmail_send_after_native_read(confirm=False)

    async def test_gmail_card_after_native_read_waits_for_paired_confirmation(self):
        from agentj import approval_offlist, google_api

        # Exercise the existing signed-card branch without changing the product approval list.
        with patch.object(approval_offlist, "CARD_LIST", approval_offlist.CARD_LIST | {google_api.TOOLS["gmail_send"]}):
            await self.gmail_send_after_native_read(confirm=True)

    async def gmail_send_after_native_read(self, *, confirm):
        from agentj import approval_jev, approvals, google_api, google_connect
        from agentj.peer_guard import SecretIndex

        await self.begin_after_read()
        req = {"t": "google_api", "op": "gmail_send", "to": ["recipient@example.invalid"],
               "subject": "Fixture subject", "body": "Fixture message"}
        first_event = len(self.events)

        def before_answer(card):
            send.assert_not_called()
            self.assertEqual(card["tool"], google_api.TOOLS["gmail_send"])

        with (patch.object(google_api, "ready", return_value=True),
              patch.object(SecretIndex, "build", return_value=SecretIndex(fragment_size=8)),
              patch.object(approval_jev, "available", return_value=False, create=True),
              patch.object(google_connect, "gog_run", return_value=(0, {"id": "fixture-delivery"})) as send):
            request = self.request(req)
            result = await self.with_phone_answer(request, before_answer=before_answer) if confirm else await request
            self.assertEqual(result, {"ok": True, "id": "fixture-delivery"})
            send.assert_called_once_with(
                self.st, "gmail-send", ["gmail", "send", "--to=recipient@example.invalid",
                                       "--subject=Fixture subject", "--body-file=-"],
                timeout=120, data=b"Fixture message",
            )
        self.assertEqual(sum(obj.get("t") == "ask" for _, obj in self.events[first_event:]), int(confirm))
        if confirm:
            record = approvals.read_log(self.st)[-1]
            self.assertEqual(record["decision"], "allow")
            self.assertEqual(approvals.check_record(self.st, record), "ok")

    async def test_capability_pause_and_resume_after_native_read(self):
        from agentj import capability_pause

        async def request(action):
            code, stdout, stderr = await self.native_exec({
                "python": "import json, sys; from agentj.capability import client; "
                          "print(json.dumps(client({'t': sys.argv[1]}, timeout=5)))",
                "arg": action,
            })
            self.assertEqual(code, 0, stderr)
            return json.loads(stdout)

        await self.begin_after_read()
        handover = self.root / ".agentj" / "handover"
        pending = handover / "pause.md"
        consumed = handover / "pause-used.md"
        capabilities = self.host.capabilities
        server = await asyncio.start_unix_server(capabilities.on_client, path=capabilities.path)
        async with server:
            self.assertEqual(await request("capability_pause"),
                             {"result": "paused", "path": ".agentj/handover/pause.md"})
            checkpoint = pending.read_bytes()
            self.assertTrue(capability_pause.paused(self.host))

            await self.begin(source=provenance.system())
            for action in ("capability_pause", "capability_resume"):
                with self.subTest(action=action):
                    result = await request(action)
                    self.assertEqual((result["result"], result["why"]), ("refused", "source"))
            self.assertEqual(pending.read_bytes(), checkpoint)
            self.assertFalse(consumed.exists())

            await self.begin()
            self.assertEqual(await request("capability_resume"),
                             {"result": "resumed", "path": ".agentj/handover/pause-used.md"})
        self.assertFalse(capability_pause.paused(self.host))
        self.assertFalse(pending.exists())
        self.assertEqual(consumed.read_bytes(), checkpoint)
        self.host.busy.refresh_outside(units=False)
        self.assertTrue(any(row.get("label") == "Render fixture" and row.get("status") == "running"
                            for row in self.host.busy.outside))

    async def test_task_create_after_native_read_keeps_codex_write_ceiling(self):
        from agentj import task_create
        from test_p0322_task_create import contract

        await self.begin_after_read()
        server = await asyncio.start_unix_server(self.host.on_ctl, path=self.st.sock_path)
        async with server:
            value = contract()
            req = {"cmd": "task_create", "contract": value, "sha256": task_create.digest(value)}
            result = await self.request(req, ctl=True)
        # Reaching the Codex-only ceiling proves the real Claude request had a live frame.
        self.assertEqual(result, {"ok": False, "error": "native_write_unverified"})
        self.assertFalse((self.root / "new-work").exists())
        self.assertFalse(self.host.asks)

    async def test_plaza_active_unknown_lineage_keeps_refusing(self):
        await self.active_owner()
        code, stdout, _ = await self.native_exec({
            "python": "import json,sys; from agentj.elevate import client_request; from agentj.state import State; "
                      "print(json.dumps(client_request(State(), json.loads(sys.argv[1]), timeout=5)))",
            "arg": json.dumps({"t": "plaza_install", "name": "demo-flow"}),
        })
        self.assertEqual(code, 0)
        result = json.loads(stdout)
        self.assertFalse(result["ok"])
        self.assertEqual(result["why"], "ingress_background_running")   # 0318 st_Mvv48: the taint clause's own words
        self.assertFalse(self.host.asks)


class PlatformLineage(unittest.TestCase):
    def test_darwin_birth_and_generation_are_both_required_for_provisional_receipt(self):
        from agentj import shared_secret_request
        from agentj.core import process_evidence

        rows = {100: (1, 100.0, "native-start"),
                101: (100, 120.1, "shell-start"),
                102: (101, 120.2, "caller-start")}
        with patch.object(sys, "platform", "darwin"), patch.object(process_evidence, "row", side_effect=rows.get):
            proof = shared_secret_request._fresh_descendant
            self.assertTrue(proof(102, 100, "native-start", 120.0))
            self.assertFalse(proof(102, 100, "native-start", 120.15))
            self.assertFalse(proof(102, 100, "replaced-start", 120.0))
