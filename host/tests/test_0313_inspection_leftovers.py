"""Host boundary regressions from the 0.31.3 independent inspection."""
import _hermetic  # noqa: F401
import asyncio
import io
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentj import agent_opencode, agent_opencode2, background_done, busy, cli, history, owner_broker, update
from test_l1 import _host, _state
import test_shared_file_show as file_fixture

SECRET = "agentj secret ask --peer fixture-peer --name fixture-item --why fixture-purpose --json"
FILE = "agentj file show a.png --json"
SUDO = "agentj sudo --why 'fixture-purpose' -- /usr/bin/true"


class OpenCodeAdmission(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = file_fixture.NativeFlows.asyncSetUp

    def adapter(self, cls):
        a = object.__new__(cls)
        a.host = self.host
        a.status = "working"
        a.cfg = self.host.agent_cfg = {**self.cfg, "kind": "opencode", "session_mode": "independent"}
        a.root, a.sid = str(self.work), "ses_fixture"
        a.pending, a.perm_sid, a.ours = {}, {}, set()
        a.cur_send, a.turn_done, a.turn_t0 = self.send, asyncio.Event(), 1000
        a.proc, a.client, a.research = SimpleNamespace(returncode=None), object(), False
        a._reply_permission = AsyncMock()
        self.host.agent = a
        self.host.ask = AsyncMock(return_value={"behavior": "allow"})
        self.tasks = []
        a._bg = lambda coro: self.tasks.append(asyncio.create_task(coro))
        self.broker = self.host.peers.xfer.broker
        self.shell_results = AsyncMock(return_value={"result": "sent"})
        return a

    def receipt(self, command):
        req = owner_broker.parse("Bash", {"command": command}, str(self.work))
        self.assertIsNotNone(req)
        return self.broker.receipt(req)

    async def decision(self, a, req):
        a.perm_sid["perm"] = a.sid
        from test_l1 import _ready
        from agentj import approvals, wire
        session = _ready(self.host, self.phone)
        task = asyncio.create_task(a._decide("perm", req, asyncio.get_running_loop().create_future()))
        for _ in range(400):
            if task.done() or self.host.questions:
                break
            await asyncio.sleep(.005)
        if self.host.questions:
            q, = self.host.questions.values()
            self.assertEqual(["once", "always", "reject"], [o["l"] for o in q.qs[0]["o"]])
            self.assertFalse(task.done())
            msg = approvals.question_message(self.host.channel, self.phone.did, q.qid, "answer", q.qs, [[1]])
            self.host._q_answer(session, dict(id=q.qid, sig=wire.b64u(self.phone.sk.sign(msg)), pick=[[1]]))
            self.assertEqual("answer", q.fut.result()[0])
        await asyncio.wait_for(task, 3)
        self.assertEqual(a._reply_permission.await_args.args[1], "once")

    def event(self, a, kind, *, message="message", session=None, **fields):
        a._owner_tool_event({"type": "session.tool." + kind, "created": 1001},
                            {"sessionID": session if session is not None else a.sid,
                             "assistantMessageID": message, "id": "call", **fields})

    async def start_v2(self, a, command):
        self.event(a, "input.started", name="shell")
        self.event(a, "called", input={"command": command}, executed=False)
        await asyncio.gather(*self.tasks)

    def request_v2(self, a, command, *, message="message"):
        return agent_opencode2.to_v1_request({
            "action": "shell", "sessionID": a.sid, "resources": [command],
            "source": {"type": "tool", "messageID": message, "id": "call"},
        })

    def part_v1(self, a, command, status, **fields):
        a._owner_tool_part({"tool": "bash", "messageID": "message", "callID": "call"},
                           {"status": status, "time": {"start": 1001}, "input": {"command": command}, **fields})

    async def test_v1_secret_ask_finishes_after_native_success(self):
        a = self.adapter(agent_opencode.OpenCodeAgent)
        await self.decision(a, {"permission": "bash", "metadata": {"command": SECRET},
                                "tool": {"callID": "call", "messageID": "message"}})
        receipt = self.receipt(SECRET)
        self.assertEqual(receipt["result"], "pending", receipt)
        with patch.object(self.host.peers.xfer, "cli", self.shell_results):
            self.part_v1(a, SECRET, "completed", output=json.dumps(receipt), metadata={"exit": 0})
            await self.broker.drain()
        self.shell_results.assert_awaited_once()
        self.assertEqual(self.notices, ['SECRET_TASK_RESULT: {"result": "sent"}'])

    async def test_v2_secret_ask_finishes_after_native_success(self):
        a = self.adapter(agent_opencode2.OpenCodeV2Agent)
        await self.start_v2(a, SECRET)
        self.assertEqual(self.receipt(SECRET)["result"], "refused", "OpenCode has yet to approve")
        await self.decision(a, self.request_v2(a, SECRET))
        receipt = self.receipt(SECRET)
        self.assertEqual(receipt["result"], "pending", receipt)
        with patch.object(self.host.peers.xfer, "cli", self.shell_results):
            self.event(a, "success", message="other-message", executed=False, metadata={"exit": 0},
                       content=[{"type": "text", "text": json.dumps(receipt)}])
            self.event(a, "success", executed=False, metadata={"exit": 0},
                       content=[{"type": "text", "text": json.dumps(receipt)}])
            await self.broker.drain()
        self.shell_results.assert_awaited_once()
        self.assertEqual(self.notices, ['SECRET_TASK_RESULT: {"result": "sent"}'])

    async def test_v2_secret_requires_same_tool_and_exact_command(self):
        a = self.adapter(agent_opencode2.OpenCodeV2Agent)
        await self.start_v2(a, SECRET)
        await self.decision(a, self.request_v2(a, SECRET, message="other-message"))
        self.assertEqual(self.receipt(SECRET)["result"], "refused")
        await self.decision(a, self.request_v2(a, SECRET + " --dest other"))
        self.assertEqual(self.receipt(SECRET)["result"], "refused")

    async def test_v2_secret_requires_successful_shell_exit(self):
        a = self.adapter(agent_opencode2.OpenCodeV2Agent)
        await self.start_v2(a, SECRET)
        await self.decision(a, self.request_v2(a, SECRET))
        receipt = self.receipt(SECRET)
        self.assertEqual(receipt["result"], "pending", receipt)
        with patch.object(self.host.peers.xfer, "cli", self.shell_results):
            self.event(a, "success", executed=False, metadata={"exit": 1},
                       content=[{"type": "text", "text": json.dumps(receipt)}])
            await self.broker.drain()
        self.shell_results.assert_not_awaited()

    async def test_file_show_attaches_after_native_completion(self):
        for cls in (agent_opencode.OpenCodeAgent, agent_opencode2.OpenCodeV2Agent):
            with self.subTest(harness=cls.__name__):
                a = self.adapter(cls)
                self.host.hist_update(self.page["id"], media=([], None))
                before = len(self.notices)
                if a.v2:
                    await self.start_v2(a, FILE)
                    req = self.request_v2(a, FILE)
                else:
                    self.part_v1(a, FILE, "running")
                    await asyncio.gather(*self.tasks)
                    req = {"permission": "bash", "metadata": {"command": FILE},
                           "tool": {"callID": "call", "messageID": "message"}}
                await self.decision(a, req)
                receipt = self.receipt(FILE)
                self.assertEqual(receipt["result"], "queued", receipt)
                if a.v2:
                    # A failure with the same message and call IDs in another session
                    # must leave this session's queued file available for completion.
                    self.event(a, "failed", session="ses_other", executed=False, metadata={"exit": 1})
                    await self.broker.drain()
                    self.assertEqual(len(self.notices), before)
                    self.assertFalse(self.page.get("media"))
                    self.event(a, "success", executed=False, metadata={"exit": 0},
                               content=[{"type": "text", "text": json.dumps(receipt)}])
                else:
                    self.part_v1(a, FILE, "completed", output=json.dumps(receipt), metadata={"exit": 0})
                await self.broker.drain()
                self.assertEqual(len(self.notices), before + 1, "file stayed queued after native success")
                self.assertEqual(json.loads(self.notices[-1].split(": ", 1)[1])["result"], "attached_to_page")
                self.assertTrue(self.page["media"])

    async def test_sudo_still_reaches_existing_native_policy(self):
        for cls in (agent_opencode.OpenCodeAgent, agent_opencode2.OpenCodeV2Agent):
            with self.subTest(harness=cls.__name__):
                a = self.adapter(cls)
                if a.v2:
                    await self.start_v2(a, SUDO)
                    req = self.request_v2(a, SUDO)
                else:
                    req = {"permission": "bash", "metadata": {"command": SUDO},
                           "tool": {"callID": "call", "messageID": "message"}}
                # 0.33.0: approval_jev.low_risk_pass (the Jev low-risk pass) is gone; nothing to switch off.
                await self.decision(a, req)
                self.host.ask.assert_awaited_once()
                self.assertEqual(self.host.ask.await_args.args[:2], ("Bash", {"command": SUDO}))
                self.assertFalse(self.broker.calls)


class Completion(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = _state(tmp.name)
        self.host = _host(self.st, [])
        self.host._post = lambda *a, **kw: None
        self.host.media_later = lambda *_: None
        self.host.hist = history.History(self.st, on=True)
        self.host.agent = SimpleNamespace(status="idle", q=asyncio.Queue(), is_down=lambda: False)
        self.host.agent.submit = self.host.agent.q.put_nowait
        self.host.background_done = background_done.Notifier(self.host)

    def start(self, key, now):
        job = busy.item(key, "QA", "ceo", "Local fixture", since=now - 15)
        self.host.busy.finish({**job, "foreign": False}, 0, now - 5)
        return self.host.background_done.tick(now=now)

    def lost_readback(self, send, text):
        self.assertIs(self.host.agent.q.get_nowait(), send)
        send.state = "uncertain"
        send.await_background_readback = True
        if text:
            self.host.cur_turn = send.turn
            self.host._reply_send = send
            self.host.agent_text(text)
            self.host.hist_update(send.turn, end="done")
        self.host.cur_turn = self.host._reply_send = None

    def test_lost_readback_keeps_one_visible_completion_across_restart(self):
        first = self.start("run:0123456789ab", 1000)
        self.lost_readback(first, "已核对后台产物。")
        self.host.hist = history.History(self.st, on=True)
        self.host.background_done = background_done.Notifier(self.host)
        retry = self.host.background_done.tick(now=1061)
        if retry is not None:
            self.lost_readback(retry, "后台活已结束。")
        self.assertEqual(list(self.host.hist.turns), [first.turn])
        self.assertFalse(self.host.background_done.pending)
        self.assertIsNotNone(self.start("run:0123456789ac", 1122), "a different completion is delivered")

    def test_missing_reply_keeps_recovery_retry(self):
        first = self.start("run:0123456789ab", 1000)
        self.lost_readback(first, None)
        retry = self.host.background_done.tick(now=1061)
        self.assertEqual(retry.background_done_ids, first.background_done_ids)
        self.assertTrue(retry.background_status_only)

    def test_history_receipt_repairs_failed_completion_write(self):
        first = self.start("run:0123456789ab", 1000)
        with patch.object(self.host.background_done, "save", side_effect=OSError("fixture disk error")):
            self.lost_readback(first, "已核对后台产物。")
        self.assertTrue(self.host.background_done.pending)
        self.host.hist = history.History(self.st, on=True)
        self.host.background_done = background_done.Notifier(self.host)
        self.assertIsNone(self.host.background_done.tick(now=1061))
        self.assertFalse(self.host.background_done.pending)
        self.assertEqual(list(self.host.hist.turns), [first.turn])

    def test_wait_note_is_not_a_reply(self):
        first = self.start("run:0123456789ab", 1000)
        self.host.cur_turn = first.turn
        self.host.turn_wait_note("Waiting for the adapter")
        self.assertEqual(self.host.hist.get(first.turn)["reply"]["text"], "Waiting for the adapter")
        self.lost_readback(first, None)
        self.host.hist = history.History(self.st, on=True)
        self.host.background_done = background_done.Notifier(self.host)
        retry = self.host.background_done.tick(now=1061)
        self.assertEqual(retry.background_done_ids, first.background_done_ids)


class FencedUpgrade(unittest.TestCase):
    def run_cli(self, offer):
        with TemporaryDirectory() as tmp:
            st = _state(tmp)
            out = io.StringIO()
            with patch.object(cli, "State", return_value=st), patch("agentj.fence.inside", return_value=True), \
                 patch.object(update, "market_managed", return_value=False), patch.object(update, "writable", return_value=False), \
                 patch.object(update, "check", return_value={"status": "newer", "latest": "99.0.1", "current": "0.31.2"}), \
                 patch.object(update, "_host", return_value=offer) as rpc, patch.object(cli, "_upgrade_guard"), \
                 patch.object(cli, "_upgrade_failed"), patch("sys.stdout", out), self.assertRaises(SystemExit) as result:
                cli.cmd_update(SimpleNamespace(mode="apply", yes=True, version=None, authorization=None, from_email=None))
            rpc.assert_called_once_with(st, "phone_offer", 10, version="99.0.1")
        return result.exception.code, out.getvalue()

    def test_fenced_owner_without_offer_gets_paired_chat_action(self):
        code, output = self.run_cli({"ok": False, "why": "owner_phone_required"})
        self.assertEqual(code, 2)
        self.assertIn("reason: fenced_read_only", output)
        self.assertIn("next: send /update in the chat on your paired Agent J remote. Tap Upgrade now if prompted", output)

    def test_fenced_owner_with_offer_gets_card_action(self):
        code, output = self.run_cli({"ok": True, "card": "new"})
        self.assertEqual(code, 10)
        self.assertIn("reason: upgrade_card_ready", output)
        self.assertIn("next: tap Upgrade now on the upgrade card in your paired Agent J remote", output)
