"""Linux execution boundary. The user bus is unreachable in these test launches."""
import _hermetic  # noqa: F401,I001

import asyncio
import hashlib
import os
import shlex
import socket
import struct
import sys
import unittest
from unittest import mock

import test_0313_dispatch_repair_order as fixture
from agentj import busy, busy_launch, continuation, queued_exec


TASK = b"fixture bytes for the original command"
REVIEW = b"immutable review fixture"


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux dispatch")
class Controlled(fixture.DispatchFixture):
    async def exercise(self, *, reject=False, revoke=False, packet=None, scoped=True, action=None):
        review, endpoint = socket.socketpair()
        self.addCleanup(review.close)
        self.addCleanup(endpoint.close)
        review.setblocking(False)
        fd = endpoint.fileno()
        # Use a new, isolated main harness with a private inherited review socket.
        self.end_turn()
        self.harness = await asyncio.create_subprocess_exec(
            "/bin/bash", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, pass_fds=(fd,),
            cwd=self.work, env=self.env, start_new_session=True)
        self.addAsyncCleanup(self.stop_process, self.harness)
        pid = self.harness.pid
        self.agent.proc.pid = pid
        self.host.busy.context["own"] = {"pid": pid, "proc_start": busy_launch.procs()[pid][2]}
        self.agent.cur_send = self.owner
        self.host.agent_turn_start(self.owner.text, self.owner)
        await asyncio.sleep(.05)
        args = ["--review-fd", str(fd), "--sealed-task", digest(TASK), "--sealed-review", digest(REVIEW)]
        cmd = ["/usr/bin/sha256sum"]
        self.harness.stdin.write((shlex.join(self.reg_argv("check", cmd, *args)) + "; echo $?\n").encode())
        await self.harness.stdin.drain()
        self.assertEqual(await asyncio.wait_for(self.harness.stdout.readline(), 15), b"0\n")
        self.end_turn()
        book = self.host.dispatch_registrations
        calls = []
        handle = book.handle

        def record(req, *rest, **kw):
            if req["cmd"] == "busy_dispatch_execute":
                if revoke:
                    continuation.invalidate(self.agent)
                if action == "cancel":
                    self.assertTrue(busy.remove_item(self.host.st.root, req["key"]))
                if action == "swap":
                    req["fds"][0], req["fds"][1] = req["fds"][1], req["fds"][0]
                if action == "bad_nonce":
                    req["nonce"] = "short"
                if action == "notice":
                    run = book.runs[req["key"]]
                    book.notified(self.agent)
                    self.assertFalse(run.ticket.grant.live())
                result = handle(req, *rest, **kw)
                calls.append(result["ok"])
                self.assertFalse(handle(req, *rest, **kw)["ok"])
                if action == "wrong_response":
                    return {"ok": True, "execution": "0" * 64}
                return result
            return handle(req, *rest, **kw)

        send = self.host._ctl_send

        async def respond(writer, response):
            if response.get("controlled") and action == "stop_rpc":
                from agentj import names, busy_native
                key, = book.runs
                request = {"cmd": "busy_native_stop", "key": key}
                self.assertFalse(busy_native.stop(self.host, request, os.getpid(), os.getuid() + 1)["ok"])
                self.assertIn(key, book.runs)
                self.assertTrue((await asyncio.to_thread(names.ctl_call, self.host.st, request, 3))["ok"])
                # Leave the board file intact. The queued release has already been cancelled.
            if "execution" in response and action == "cut":
                writer.write(b'{"ok": true, ')
                await writer.drain()
                writer.close()
                return
            await send(writer, response)

        self.enterContext(mock.patch.object(self.host, "_ctl_send", respond))
        loop = asyncio.get_running_loop()
        with mock.patch.object(book, "handle", record), mock.patch.object(queued_exec, "_scoped", return_value=scoped):
            process = await asyncio.create_subprocess_exec(
                str(self.console), "busy", "run", "--label", "check", "--dispatch-token-file", str(self.private / "check"),
                *args, "--", *cmd, pass_fds=(fd,), cwd=self.work, env=self.env, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, start_new_session=True)
            self.addAsyncCleanup(self.stop_process, process)
            endpoint.close()
            self.assertEqual(await asyncio.wait_for(loop.sock_recv(review, 32), 15), b"READY\n")
            data = packet if packet is not None else struct.pack("!II", len(TASK), len(REVIEW)) + TASK + REVIEW
            await loop.sock_sendall(review, b"1" + data)
            if action == "closed":
                review.close()
            else:
                review.shutdown(socket.SHUT_WR)
            stdout, stderr = await asyncio.wait_for(process.communicate(), 25)
        self.assertEqual(process.returncode, int(reject), (stdout, stderr))
        self.assertEqual(calls, [] if packet is not None or action == "closed"
                         else [not reject or action in ("wrong_response", "cut")])
        if reject:
            self.assertNotIn(digest(TASK).encode(), stdout)
            self.assertIn(b"not started", stderr)
        else:
            self.assertIn(digest(TASK).encode(), stdout)
            self.assertEqual(await asyncio.wait_for(loop.sock_recv(review, 32), 2), b"STARTED\n")

    async def test_controlled_child_one_consumption(self):
        await self.exercise()

    async def test_revoked_after_ready_before_exec(self):
        await self.exercise(revoke=True, reject=True)

    async def test_cgroup_unproven(self):
        await self.exercise(scoped=False, reject=True)

    async def test_review_changed(self):
        await self.exercise(packet=struct.pack("!II", len(TASK), len(REVIEW)) + TASK + REVIEW.upper(), reject=True)

    async def test_task_changed(self):
        await self.exercise(packet=struct.pack("!II", len(TASK), len(REVIEW)) + TASK.upper() + REVIEW, reject=True)

    async def test_review_truncated(self):
        await self.exercise(packet=b"\x00\x00", reject=True)

    async def test_separated_after_notification(self):
        await self.exercise(action="notice")

    async def test_cancelled_at_final_check(self):
        await self.exercise(reject=True, action="cancel")

    async def test_kernel_stop_after_ready_before_removing_file(self):
        await self.exercise(reject=True, action="stop_rpc")

    async def test_substituted_memfd_fails(self):
        await self.exercise(reject=True, action="swap")

    async def test_wrong_response_after_consumption_does_not_run(self):
        await self.exercise(reject=True, action="wrong_response")

    async def test_disconnect_after_consumption(self):
        await self.exercise(reject=True, action="cut")

    async def test_closed_review_socket(self):
        await self.exercise(reject=True, action="closed")

    async def test_malformed_request_nonce(self):
        await self.exercise(reject=True, action="bad_nonce")


class Shapes(unittest.TestCase):
    def test_only_closed_programs(self):
        for command in (["/usr/bin/sleep", "3720"], ["/usr/bin/sleep", "86400"],
                        ["/usr/bin/sha256sum"], ["/usr/bin/wc", "-c"]):
            self.assertTrue(queued_exec.supported(command))
        for command in (["/usr/bin/sleep", "86401"], ["/usr/bin/sleep", "--help"],
                        ["/usr/bin/sha256sum", "file"], ["/usr/bin/wc", "-c", "file"],
                        ["sh", "-c", "true"], ["/usr/bin/bash", "-c", "true"]):
            self.assertFalse(queued_exec.supported(command))
