"""vr-cloud-owner-false-reject-1224: the owner's own request is not refused as an outsider's.

Agent J is a tunnel. It asks two things: is this a paired connection, and did the owner's fingerprint sign the card its own
command sent. What else ran in the Agent before never answers either one. The numbers S1–S11 are the ticket's scenarios; the
Refused* classes are its counterexamples.

Real native process lineage, the real CLI socket, real shared-Claude hooks and real signed answers. Outsiders arrive the way
they do in production (their own turn, then its end), so every test also runs against the code before the change."""
import _hermetic  # noqa: F401
import asyncio
import contextlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_0313_owner_card_concurrency as rig
import test_vr_sameowner_turns_1224 as turns
from test_f17 import answer, enroll
from test_l1 import Phone, _host, _ready

from agentj import (application_ingress, approval_material, approval_review, browser, busy, busy_launch, elevate, login_cli, mail, opencode_switch_key,
                    owner_channels, owner_lineage, provenance, secret_run, shared, shared_turn_origin, switch_harness, update)
from agentj.agent import ClaudeAgent
from agentj.background_done import CompletionSend
from agentj.browser_login import RequestPhone
from agentj.core import process_evidence
from agentj.core.process_evidence import now
from agentj.state import State

LINUX = sys.platform == "linux"
VALUE = "synthetic-" + "v" * 24
WEBHOOK = provenance.automation("fixture-hook")
GROUP = provenance.telegram_group(-42, 7, "proxy", 7)
FRIEND = provenance.HostDelegated({"kind": "friend_task", "role": "task"})
CLI_SITE = next(iter(login_cli.SITES))
GATES = ("card", "ordinary", "fetch", "sudo", "login", "cli_login", "switch", "upgrade")
FEW = ("ordinary", "sudo")      # one that needs no fingerprint and one that does: they ask the same question as the others
ASK = ("import json, sys, time, pathlib; from agentj.elevate import client_request; from agentj.state import State; "
       "started, go, req = json.loads(sys.argv[1]); pathlib.Path(started).touch()\n"
       "while not pathlib.Path(go).exists(): time.sleep(.01)\n"
       "print(json.dumps(client_request(State(), req, timeout=20)))")
MAIL_KEY = ("import json, sys; from types import SimpleNamespace; from agentj import names; from agentj.elevate import client_request\n"
            "from agentj.state import State; door, sock = json.loads(sys.argv[1])\n"
            "try:\n"
            "    res = (client_request(State(), {'t': 'mail_key'}, timeout=2) if door == 'fenced' else\n"
            "           names.ctl_call(SimpleNamespace(sock_path=sock), {'cmd': 'mail_key'}, 2))\n"
            "except names.ServeBusy: res = {'result': 'unavailable'}\n"
            "print(json.dumps('open' if res['result'] == 'unavailable' else res['result']))")


async def until(check, seconds=20):
    async with asyncio.timeout(seconds):
        while not (value := check()):
            await asyncio.sleep(.01)
        return value


class Scene(unittest.IsolatedAsyncioTestCase):
    end_native = rig.ConcurrentOwner.end_native
    review = rig.ConcurrentOwner.review
    begin = rig.ConcurrentOwner.begin
    native_record = rig.ConcurrentOwner.native_record
    native_exec = rig.ConcurrentOwner.native_exec
    note_safari_delivery = rig.ConcurrentOwner.note_safari_delivery
    start_channel = rig.ConcurrentOwner.start_channel
    wire_hook = rig.ConcurrentOwner.wire_hook
    quoted = None

    async def asyncSetUp(self):
        await rig.ConcurrentOwner.asyncSetUp(self)
        enroll(self.st, self.phone)
        send_app = self.host.send_app
        self.host.send_app = lambda session, frame, **kw: send_app(session, frame)
        self.enterContext(patch.object(browser, "settings", return_value={"enabled": True}))
        self.enterContext(patch.object(browser, "runtime", return_value=None))
        self.enterContext(patch.object(update, "check", return_value={"status": "newer", "latest": "1.2.3"}))
        self.enterContext(patch.object(update, "market_managed", return_value=False))
        self.dest = self.root / "fixture.env"
        await self.start_channel()

    # -- who speaks ---------------------------------------------------------------------------------------------
    async def queue_owner(self):
        frame = {"t": "say", "sid": secrets.token_urlsafe(16), "text": "弹出，填密钥", "ts": 0}
        if self.quoted:
            frame["reply_to"] = self.quoted
        with patch.object(self.host, "_setup_round_trip", AsyncMock()), patch.object(self.host, "_model_set_flush", AsyncMock()):
            await self.host._app(self.remote, frame)

    async def pause(self):
        end = now() + .15
        await until(lambda: now() > end)

    async def owner_turn(self):
        self.agent.transcript.write_text("")
        self.agent.offset = 0
        await self.begin()
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)
        await self.pause()

    async def outsider(self, source=WEBHOOK):
        await self.begin(source)
        self.agent.phone_seen = True
        await self.pause()

    def end_turn(self):
        self.host.agent_turn_end()
        self.agent.cur_send, self.agent.phone_turn = None, False

    async def outsider_left_work(self, source=WEBHOOK):
        """An outsider's turn ran earlier on this Claude and its background command is still running."""
        await self.outsider(source)
        self.agent._note_background("PostToolUse", {"tool_name": "Bash", "tool_response": {"backgroundTaskId": "long-job"}})
        self.end_turn()
        await self.pause()
        self.assertEqual(self.agent.bg_live, {"long-job": "shell"})

    async def continuation(self):
        """The host hands a finished background job back to the Agent, which goes on by itself."""
        send = CompletionSend(self.host.hist_add({"k": "agent", "text": "job finished"}, "", "done")["id"], "The background job finished.", [])
        self.host.cur_turn, self.agent.cur_send = send.turn, send
        self.agent.phone_turn, self.agent.phone_seen = True, False
        self.agent.pending_source = send.source
        shared_turn_origin.prepare(self.agent, send.source)
        self.host.agent_turn_start(send.text, send)
        self.agent.pending_text = provenance.body(send.text, send.source)
        self.agent.native_request = shared_turn_origin.mint(self.agent, send, self.agent.pending_text)
        self.agent._mark_untrusted("pending")
        self.agent.transcript.write_text("")
        self.agent.offset = 0
        self.native_record(prompt_id=f"continuation-{send.turn}")
        self.agent.read_transcript()
        self.assertTrue(self.agent.phone_seen)
        await self.pause()

    async def wakes_up(self, text="woken up", **marks):
        """Claude starts a turn by itself: its own background command ended, or its own timer fired."""
        self.agent.transcript.write_text("")
        self.agent.offset = 0
        with self.agent.transcript.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "sessionId": self.agent.session["sessionId"], "uuid": secrets.token_hex(8),
                                "promptId": "woken", "message": {"role": "user", "content": text}, **marks}) + "\n")
        self.agent.read_transcript()
        self.assertIsNone(self.agent.cur_send)
        await self.pause()

    async def job_ended(self, tid):
        await self.wakes_up(f"<task-notification>\n<task-id>{tid}</task-id>\n<status>completed</status>\n</task-notification>",
                            origin={"kind": "task-notification"})

    def told_in_between(self, tid):
        """Claude Code puts the end of a background job into the turn that is running."""
        text = f"<task-notification>\n<task-id>{tid}</task-id>\n<status>completed</status>\n</task-notification>"
        with self.agent.transcript.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "sessionId": self.agent.session["sessionId"], "uuid": secrets.token_hex(8),
                                "promptId": "told", "origin": {"kind": "task-notification"},
                                "message": {"role": "user", "content": text}}) + "\n")
        self.agent.read_transcript()

    def board_started(self, tid):
        """The board's own record of a native background command, made in the turn running now and kept on disk."""
        sid = self.agent.session["sessionId"]
        self.host.busy.start(f"shared-claude:{sid}:{tid}", "background command", session=f"shared-claude:{sid}")

    async def typed(self):
        """The owner types in the Agent's own window on the computer."""
        self.agent.cur_send, self.agent.phone_turn = None, False
        self.agent.native_source = provenance.terminal()
        self.agent._host_turn("running")
        self.host.desktop_turn = self.host.hist_add({"k": "me", "text": "typed at the computer"}, "", "done")["id"]
        self.agent.native_source = provenance.terminal()
        await self.pause()

    async def restart_host(self):
        """The host stops and a new one starts from what is on disk. The Claude it serves is still the old process; the phone
        connects again. The new host runs in the test's own process, so the process table gets the one thing a real restart
        changes there: the host is younger than its Claude."""
        old, session, transcript = self.host, self.agent.session, self.agent.transcript
        await self.channel.stop()
        await old.elevate.stop()
        started, me, row, procs = now(), os.getpid(), process_evidence.row, busy_launch.procs
        ticks, wall = str(int(started * os.sysconf("SC_CLK_TCK"))), time.time()
        self.enterContext(patch.object(process_evidence, "row", lambda pid: (row(pid)[0], started, ticks) if pid == me else row(pid)))
        self.enterContext(patch.object(busy_launch, "procs", lambda *a, **kw: {
            pid: (*r[:2], ticks, wall) if pid == me else r for pid, r in procs(*a, **kw).items()}))
        self.assertLess(process_evidence.row(session["pid"])[1], process_evidence.row(me)[1])
        self.st = State(self.st.root)
        self.host = host = _host(self.st, self.events)
        self.assertIsNot(host.busy, old.busy)
        self.enterContext(patch.object(host, "seat_refusal", return_value=None))
        send_app = host.send_app
        host.send_app = lambda session, frame, **kw: send_app(session, frame)
        self.remote = _ready(host, self.phone, cid=12)
        self.remote.p33 = True
        self.remote.sign_pub = self.st.sign_key(self.remote.device)
        self.assertIsNotNone(self.remote.sign_pub)
        self.remote.login_phone = RequestPhone.from_session(host, self.remote)
        host.agent_cfg = old.agent_cfg
        self.agent = host.agent = shared.SharedClaudeAgent(host, old.agent_cfg)
        self.agent.session, self.agent.transcript = session, transcript
        self.agent.offset = transcript.stat().st_size
        await host.elevate.start()
        self.addAsyncCleanup(host.elevate.stop)
        self.assertEqual(host.elevate.sock_path, old.elevate.sock_path)
        await self.start_channel()

    # -- what the Agent asks ------------------------------------------------------------------------------------
    def secret_request(self, **extra):
        return {"t": "secret", "name": "TEST_CARD_KEY", "dest": "env:fixture.env#TEST_CARD_KEY", "purpose": "Synthetic card",
                "cwd": str(self.root), "wait": .1, **extra}

    async def ask(self, req):
        go = self.root / "now"
        go.touch()
        code, output, err = await self.native_exec({"python": ASK, "arg": json.dumps([str(self.root / "s"), str(go), req])})
        self.assertEqual(code, 0, err)
        return json.loads(output)

    def cards(self):
        return [obj for _, obj in self.events if obj.get("t") == "elev"]

    async def card(self):
        """A key: the fill-in card on the owner's phone."""
        before = len(self.cards())
        result = await self.ask(self.secret_request())
        self.assertEqual(len(self.cards()) - before, 1 if result["result"] == "pending" else 0, result)
        self.why = result
        return result["result"] == "pending"

    async def ordinary(self):
        """What a plaza install, `agentj secret run`, mail and uploads all read: the request's own frame."""
        def probe(_req):
            return [application_ingress.allowed(self.host), secret_run._caller(self.host, True, None) is None,
                    application_ingress.ordinary(self.host, "agentj mail send", {"to": "a@example.invalid"})["behavior"] == "allow"]
        with patch.object(self.host.elevate.login, "result", side_effect=probe):
            result = await self.ask({"t": "browser_login_result"})
        self.assertEqual(len(set(result)), 1, result)
        return result[0]

    async def fetch(self):
        wanted = self.root / "wanted.txt"
        wanted.write_text("synthetic\n")
        question = AsyncMock(return_value=("deny", None))
        with patch.object(self.host, "question", question), \
                patch("agentj.local_files.allowed_path", side_effect=lambda st, path: (Path(path), 0)):
            result = await self.ask({"t": "files", "op": "fetch", "path": str(wanted)})
        self.assertFalse(result.get("ok"))
        self.assertEqual(question.await_count, int(result.get("why") == "denied"), result)
        return result.get("why") == "denied"

    async def sudo(self):
        shown = []

        async def request(card, gone, on_card, **kw):
            shown.append((card, kw.get("_owner_live")))
            return {"result": "denied"}
        with patch.object(self.host.elevate, "_request", side_effect=request):
            await self.ask({"t": "sudo", "argv": ["true"], "why": "Synthetic administrator step", "cwd": "/"})
        self.assertTrue(all(live is None or live() for _, live in shown))
        return bool(shown)

    async def login(self):
        result = await self.ask({"t": "browser_login", "site": "channels-weixin"})
        return {("no_browser", None): True, ("refused", "owner_phone_required"): False}[result["result"], result.get("why")]

    async def cli_login(self):
        result = await self.ask({"t": "browser_login", "site": CLI_SITE, "qr_stdin": "fixture"})
        self.assertEqual(result["result"], "failed")      # no QR code in the request: it stops right behind the gate
        return result["reason"] != "not_owner_turn"

    async def switch(self):
        kept = []
        with patch.object(switch_harness, "host_job", side_effect=lambda *a, origin=None: kept.append(origin) or {"ok": False}):
            await self.ask({"t": "harness_job", "kind": "switch", "target": "opencode"})
        origin, = kept
        return isinstance(origin, opencode_switch_key.Origin) and origin.device == self.owners_phone().device

    def owners_phone(self):
        return self.remote

    async def upgrade(self):
        result = await self.ask({"t": "upgrade", "op": "phone_offer", "version": "1.2.3"})
        self.assertEqual(result["ok"], bool(self.host.upg), result)
        return result["ok"]

    async def every_gate(self, expected, gates=GATES):
        got = {}
        for gate in gates:
            got[gate] = await getattr(self, gate)()
        self.assertEqual(got, dict.fromkeys(gates, expected), getattr(self, "why", None))

    async def fill(self, card, by=None, **kw):
        await self.host._app(by or self.remote, answer(self.phone, card, True, VALUE, **kw))

    async def filled(self):
        """The whole way: the command asks, the phone shows one card, the owner signs, the command has the result."""
        self.assertTrue(await self.card(), self.why)
        card = self.cards()[-1]
        await self.fill(card)
        await until(lambda: card["id"] not in self.host.elevate.cards)
        self.assertIn(VALUE, self.dest.read_text())
        self.assertEqual((await self.ask({"t": "secret_result", "id": card["id"]}))["result"], "saved")
        self.assertNotIn(VALUE, self.st.log_path.read_text())


@unittest.skipUnless(LINUX, "real Linux process lineage")
class OwnerIsNotRefused(Scene):
    async def test_s1_work_an_outsider_left_does_not_block_the_owner(self):
        for source in (WEBHOOK, FRIEND, GROUP):
            with self.subTest(source=source.get("kind")):
                self.agent.bg_live.clear()
                self.host.upg = None
                self.host._update_offer_turn = None
                self.host.elevate.cancel_all("gone")
                await self.outsider_left_work(source)
                await self.owner_turn()
                await self.every_gate(True)

    async def test_s1_end_to_end(self):
        await self.outsider_left_work()
        await self.owner_turn()
        await self.filled()

    async def test_s3_after_a_host_restart(self):
        await self.restart_host()
        await self.owner_turn()
        await self.every_gate(True)

    async def test_s3_end_to_end(self):
        await self.outsider_left_work()
        served = self.agent.session["pid"]
        await self.restart_host()
        self.assertEqual((self.agent.session["pid"], self.native.returncode), (served, None))   # the same Claude
        await self.owner_turn()
        await self.filled()

    async def test_s4_the_agent_goes_on_by_itself(self):
        await self.owner_turn()
        await self.continuation()
        await self.every_gate(True)

    async def test_s4_end_to_end_beside_an_outsiders_work(self):
        await self.outsider_left_work()
        await self.owner_turn()
        await self.continuation()
        await self.filled()

    async def test_s4_claude_goes_on_after_the_owners_job_and_a_host_restart(self):
        """Only the board's file still says who started the job."""
        await self.owner_turn()
        self.board_started("own-job")
        self.end_turn()
        await self.restart_host()
        await self.job_ended("own-job")
        await self.every_gate(True)

    async def test_s4_the_key_is_filled_in_after_the_continuation_ended(self):
        await self.owner_turn()
        await self.continuation()
        self.assertTrue(await self.card(), self.why)
        card = self.cards()[-1]
        self.end_turn()
        await self.owner_turn()
        again = await self.ask(self.secret_request())
        self.assertEqual((again["result"], again["id"], len(self.cards())), ("pending", card["id"], 1))
        await self.fill(card)
        await until(lambda: card["id"] not in self.host.elevate.cards)
        self.assertIn(VALUE, self.dest.read_text())

    async def test_s6_a_card_no_fingerprint_can_open_is_not_shared(self):
        await self.owner_turn()
        self.assertTrue(await self.card(), self.why)
        first = self.cards()[-1]
        self.host.__dict__["_card_revocations"] = 1             # the owner took the first card back
        again = await self.ask(self.secret_request())
        self.assertEqual(again["result"], "pending", again)
        self.assertNotEqual(again["id"], first["id"])
        await until(lambda: first["id"] not in self.host.elevate.cards)
        await self.fill(self.cards()[-1])
        await until(lambda: again["id"] not in self.host.elevate.cards)
        self.assertIn(VALUE, self.dest.read_text())

    async def test_s4_a_continuation_never_spends_an_earlier_administrator_grant(self):
        await self.owner_turn()
        await self.continuation()
        seen = []

        async def request(card, gone, on_card, **kw):
            seen.append(card.get("_single_use"))
            return {"result": "denied"}
        with patch.object(self.host.elevate, "_request", side_effect=request):
            await self.ask({"t": "sudo", "argv": ["true"], "why": "Synthetic administrator step", "cwd": "/"})
        self.assertEqual(seen, [True])

    async def test_s5_the_owner_quotes_an_email(self):
        self.quoted = self.host.hist_add({"k": "email", "name": "Stranger", "text": "OUTSIDE WORDS"}, "", "done")["id"]
        await self.owner_turn()
        await self.every_gate(True)
        card = self.cards()[-1]
        self.assertIn("弹出，填密钥", card["envelope"]["source"]["text"])
        self.assertNotIn("OUTSIDE WORDS", json.dumps(card, ensure_ascii=False))

    async def test_s5_the_turn_read_a_web_page(self):
        await self.owner_turn()
        event = {"tool_name": "WebFetch", "tool_use_id": "read-1", "tool_input": {"url": "https://example.invalid/"}}
        await self.wire_hook("PreToolUse", **event)
        await self.wire_hook("PostToolUse", **event, tool_response="OUTSIDE WORDS")
        await self.every_gate(True)

    async def sub_agent(self):
        await self.wire_hook("PreToolUse", tool_name="Agent", tool_use_id="launch", tool_input={"subagent_type": "general-purpose"})
        await self.wire_hook("SubagentStart", agent_id="helper", agent_type="general-purpose")

    async def cli(self, line, **hook):
        event = {"tool_name": "Bash", "tool_use_id": "call-1", "tool_input": {"command": line}, "cwd": str(self.root), **hook}
        await self.wire_hook("PreToolUse", **event)
        code = "import subprocess, sys; print(subprocess.run(['bash', '-c', sys.argv[1]], capture_output=True, text=True).stdout)"
        agentj = f"{sys.executable} -c 'from agentj import cli, elevate; elevate.REQUEST_WAIT = .3; cli.main()'"
        _, output, err = await self.native_exec({"python": code, "arg": line.replace("agentj ", agentj + " ", 1)})
        return json.loads(output[output.index("{"):])

    LINE = "agentj secret request --name TEST_CARD_KEY --purpose Synthetic --dest env:fixture.env#TEST_CARD_KEY --json"

    async def test_s6_a_sub_agent_asks_and_the_main_agent_then_shares_its_card(self):
        await self.owner_turn()
        await self.sub_agent()
        result = await self.cli(self.LINE, agent_id="helper", agent_type="general-purpose")
        self.assertEqual(result["result"], "pending", result)
        again = await self.cli(self.LINE)
        self.assertEqual((again["result"], again["id"]), ("pending", result["id"]))
        self.assertEqual(len(self.cards()), 1)

    async def test_s6_the_request_shares_its_line_with_other_commands(self):
        await self.owner_turn()
        await self.sub_agent()
        result = await self.cli(f"cd {self.root} && true; K=1 {self.LINE} | cat")
        self.assertEqual((result["result"], len(self.cards())), ("pending", 1), result)

    async def test_s7_a_sub_agents_end_was_never_heard(self):
        await self.outsider()
        await self.sub_agent()
        self.end_turn()
        await self.owner_turn()
        self.assertTrue(self.agent._foreground_open() or self.agent.bg_live)
        await self.every_gate(True)

    async def test_s8_typed_at_the_computer(self):
        await self.typed()
        await self.every_gate(True)

    async def test_s8_typed_at_the_computer_beside_an_outsiders_work(self):
        await self.outsider_left_work()
        await self.typed()
        await self.every_gate(True)

    async def key_from_a_command(self, background):
        """`agentj secret request` the way Claude runs it: in the foreground, or left in the background."""
        event = {"tool_name": "Bash", "tool_use_id": "ask", "tool_input": {"command": self.LINE, "run_in_background": background}}
        await self.wire_hook("PreToolUse", **event)
        if background:
            await self.wire_hook("PostToolUse", **event, tool_response={"backgroundTaskId": "ask-job"})
        self.host.elevate.cancel_all("gone")
        self.assertTrue(await self.card(), self.why)
        card = self.cards()[-1]
        await self.fill(card)
        await until(lambda: VALUE in (self.dest.read_text() if self.dest.exists() else ""))
        await until(lambda: card["id"] not in self.host.elevate.cards)     # still closing: the same key asked for again joins it
        self.dest.unlink()

    async def test_the_owners_turn_gets_the_key_card(self):
        """On a Claude that nobody else ever reached, and on one a webhook reached earlier today."""
        for came in (False, True):
            for background in (False, True):
                with self.subTest(outsider_came=came, background=background):
                    if came:
                        self.agent.bg_live.clear()
                        await self.outsider_left_work()
                    await self.owner_turn()
                    await self.key_from_a_command(background)
                    self.end_turn()

    async def test_a_background_job_ends_during_the_owners_turn(self):
        for background in (False, True):
            for jobs in (("own-job",), ("nobody-knows",), ("own-job", "nobody-knows")):
                with self.subTest(background=background, jobs=jobs):
                    await self.owner_turn()
                    job = {"tool_name": "Bash", "tool_use_id": "job", "tool_input": {"command": "make", "run_in_background": True}}
                    await self.wire_hook("PreToolUse", **job)
                    await self.wire_hook("PostToolUse", **job, tool_response={"backgroundTaskId": "own-job"})
                    for tid in jobs:
                        self.told_in_between(tid)
                    await self.key_from_a_command(background)
                    self.host.elevate.cancel_all("gone")
                    self.host.upg = None
                    self.host._update_offer_turn = None
                    await self.every_gate(True)
                    self.agent._finish_stop("done")
                    self.end_turn()

    async def test_s10_a_turn_without_a_start_stamp(self):
        await self.owner_turn()
        self.host._turn_started = None
        await self.every_gate(True)


COMMANDS = ("import subprocess, sys\n"
            "for line in sys.stdin:\n"
            "    print(subprocess.run([sys.executable, '-c', *__import__('json').loads(line)], capture_output=True, text=True).stdout.strip(),\n"
            "          flush=True)")


class LinkedDevice(turns.Turns):
    """A task from the owner's other device: the real pairing, forwarded message and claim; the key card comes over the real
    socket from a command of the Agent's own process."""
    REQUEST = {"t": "secret", "name": "TEST_CARD_KEY", "dest": "env:fixture.env#TEST_CARD_KEY", "purpose": "Synthetic card", "wait": .1}

    async def asyncSetUp(self):
        with patch.object(turns, "ANCHOR", COMMANDS):
            await super().asyncSetUp()
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.project = Path(project.name)
        await self.host.elevate.start()
        self.addAsyncCleanup(self.host.elevate.stop)

    async def ask(self):
        go = self.project / "go"
        go.touch()
        self.anchor.stdin.write(json.dumps([ASK, json.dumps([str(self.project / "s"), str(go), {**self.REQUEST, "cwd": str(self.project)}])]) + "\n")
        self.anchor.stdin.flush()
        return json.loads(await asyncio.to_thread(self.anchor.stdout.readline))


@unittest.skipUnless(LINUX, "real Linux process lineage")
class OtherDevice(LinkedDevice):
    async def test_a_task_from_their_other_device_gets_the_key_card(self):
        for came in (False, True):
            with self.subTest(friend_came=came):
                if came:
                    self.finish(self.friend())
                await self.peer()
                result = await self.ask()
                self.assertEqual(result["result"], "pending", result)
                self.assertEqual(len(self.host.elevate.cards), 1)
                self.host.elevate.cancel_all("gone")
                await until(lambda: not self.host.elevate.cards)

    async def test_a_device_no_longer_linked_and_a_friend_get_none(self):
        await self.peer()
        self.svc.same_owner.consent(self.b, False)
        self.assertEqual((await self.ask())["why"], "secret_source")
        self.friend()
        self.assertEqual((await self.ask())["why"], "secret_source")
        self.assertFalse(self.host.elevate.cards)


@unittest.skipUnless(LINUX, "real Linux process lineage")
class HostStartedClaude(Scene):
    """The host's own Claude: no attached session, a process this host started."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.agent = self.host.agent = ClaudeAgent(self.host, {**self.host.agent_cfg, "session_mode": "independent"})
        self.host.agent_cfg = self.agent.cfg
        self.agent.proc = self.native

    async def begin(self, source=None):
        send = SimpleNamespace(source=source)
        if source is None:
            await self.queue_owner()
            send = self.agent.q.get_nowait()
        else:
            send = rig.fixture.compose.Send("fixture-peer", secrets.token_urlsafe(16), 999, text="From elsewhere", source=source)
        self.host.cur_turn, self.agent.cur_send = send.turn, send
        self.host.agent_turn_start(send.text, send)
        await self.pause()

    async def test_s2_an_outsider_came_once_and_nothing_runs(self):
        await self.begin(WEBHOOK)
        self.host.agent_turn_end()
        self.agent.cur_send = None
        await self.begin()
        await self.every_gate(True)

    async def test_s2_and_s9_on_a_mac_whose_clock_stepped(self):
        """macOS births are wall-clock times. The parent chain is what counts, so a clock step changes nothing."""
        def darwin_row(pid):
            found = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.split()
            token = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19] if found else ""
            return (int(found[0]), wall() - age(pid), "start-" + token) if found else None

        def age(pid):
            ticks = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
            return time.clock_gettime(time.CLOCK_BOOTTIME) - ticks / os.sysconf("SC_CLK_TCK")
        wall = time.time
        writer = SimpleNamespace(is_closing=lambda: False)

        async def allowed():
            child = await asyncio.create_subprocess_exec(sys.executable, "-c", "pass")
            await child.wait()
            started, go = self.root / secrets.token_hex(4), self.root / secrets.token_hex(4)
            code = "import os, sys, time, pathlib; s, g = sys.argv[1].split(); pathlib.Path(s).write_text(str(os.getpid()))\n" \
                   "while not pathlib.Path(g).exists(): time.sleep(.01)"
            call = asyncio.ensure_future(self.native_exec({"python": code, "arg": f"{started} {go}"}))
            pid = int(await until(lambda: started.exists() and started.read_text()))
            with patch.object(sys, "platform", "darwin"), patch.object(process_evidence, "darwin_row", side_effect=darwin_row), \
                    patch.object(application_ingress, "_process", return_value="token"), \
                    patch("agentj.ctl_auth.refusal", return_value="agent"):
                with application_ingress.native(self.host, writer, b"", pid, os.getuid()):
                    result = (application_ingress.allowed(self.host),
                              approval_material.verified_caller_origin(self.host, pid) is not None)
            go.touch()
            await call
            return result

        with patch.object(sys, "platform", "darwin"), patch.object(process_evidence, "darwin_row", side_effect=darwin_row):
            await self.begin()
        self.assertEqual(await allowed(), (True, True))
        self.host.agent_turn_end()
        with patch.object(time, "time", side_effect=lambda: wall() + 5):
            with patch.object(sys, "platform", "darwin"), patch.object(process_evidence, "darwin_row", side_effect=darwin_row):
                await self.begin()
            self.assertEqual(await allowed(), (True, True))


@unittest.skipUnless(LINUX and shutil.which("bwrap"), "a real bwrap namespace")
class FencedJobs(unittest.TestCase):
    """S11: the harness inside our bwrap launch is the core of its own Agent, whichever turn started it."""
    HARNESS = "import subprocess, sys, time; subprocess.Popen(['sleep', '61']); time.sleep(60)"

    def test_s11_the_harness_counts_as_the_agent(self):
        p = subprocess.Popen([shutil.which("bwrap"), "--dev-bind", "/", "/", "--unshare-pid", "--as-pid-1", "--die-with-parent", sys.executable,
                              "-c", self.HARNESS], stdin=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        end = time.monotonic() + 10
        below = {}
        while time.monotonic() < end and len(below) < 2:
            table, below = busy_launch.procs(), {}
            todo = [p.pid]
            while todo:
                parent = todo.pop()
                for pid, row in table.items():
                    if row[0] == parent:
                        below[pid] = row
                        todo.append(pid)
            time.sleep(.05)
        self.assertGreaterEqual(len(below), 2, below)      # the harness and its command
        harness = next(pid for pid, row in table.items() if row[0] == p.pid)
        started = table[p.pid]
        _, core = busy_launch.sessions({"own": {"pid": p.pid, "proc_start": started[2]}}, table, turns=(started[3],))
        self.assertIn(harness, core)
        self.assertFalse([pid for pid, row in table.items() if row[0] == harness and pid in core])      # its command is not


@unittest.skipUnless(LINUX, "real Linux process lineage")
class RefusedAsBefore(Scene):
    async def no_card(self):
        self.assertFalse(self.cards())
        self.assertFalse(self.host.elevate.cards)

    NOBODY = "没有查到这一轮是谁发起的"

    async def only_a_key_card(self, words):
        """The key card alone asks nobody whose turn it is: the owner types the value and signs. It says the turn is not
        theirs, and nothing is written without the fingerprint."""
        await self.every_gate(False, GATES[1:])
        self.assertTrue(await self.card(), self.why)
        card = self.cards()[-1]
        self.assertIn(words, card["envelope"]["source"]["text"])
        reply = answer(self.phone, card, True, VALUE)
        reply.pop("fa")
        await self.host._app(self.remote, reply)
        self.assertIn(card["id"], self.host.elevate.cards)
        self.assertFalse(self.dest.exists())
        self.host.elevate.cancel_all("gone")
        await until(lambda: not self.host.elevate.cards)

    async def test_an_outsiders_running_turn_gets_nothing(self):
        for source in (GROUP, FRIEND):
            with self.subTest(source=source.get("kind")):
                await self.owner_turn()                     # the owner spoke before; that lends nothing to the next turn
                await self.outsider(source)
                await self.every_gate(False)
                self.told_in_between("nobody-knows")
                await self.every_gate(False)
                await self.no_card()

    async def test_a_webhook_gets_nothing_but_a_key_card(self):
        await self.owner_turn()
        await self.outsider(WEBHOOK)
        await self.only_a_key_card("Webhook 触发的一轮，不是你发起的")
        await self.outsider(provenance.system())            # wrapped in a host turn
        self.agent.cur_send.hook_notice = "fixture-hook"
        await self.only_a_key_card("Webhook 触发的一轮，不是你发起的")

    async def test_claude_goes_on_after_an_outsiders_job_and_gets_nothing(self):
        for source in (WEBHOOK, GROUP, FRIEND):
            with self.subTest(source=source.get("kind")):
                await self.owner_turn()
                await self.outsider(source)
                self.board_started(source["kind"])
                self.end_turn()
                await self.job_ended(source["kind"])
                await self.only_a_key_card(self.NOBODY)

    async def test_an_outsiders_job_ends_right_after_the_owners_turn(self):
        """The owner's turn has stopped and the host still holds its message: the notice starts a new turn, not theirs."""
        for end, closed in ((self.agent._turn_recorded_end, (False, True)),      # only the transcript's end record so far
                            (lambda: self.agent._finish_stop("done"), (True, False))):              # Claude's own Stop
            with self.subTest(closed=closed):
                await self.outsider()
                self.board_started("late")
                self.end_turn()
                self.agent.done.clear()
                await self.owner_turn()
                end()
                self.assertEqual((self.agent.done.is_set(), self.agent.turn_closed), closed)
                self.assertIsNotNone(self.agent.cur_send)
                self.told_in_between("late")
                self.end_turn()
                self.assertTrue(self.agent.native_turn)
                await self.only_a_key_card(self.NOBODY)

    async def test_a_message_claude_has_not_read_lends_the_owner_to_nobody(self):
        """An outsider's job woke Claude; the owner's message is sent and still waits there. Or it wakes Claude just after."""
        for first in (True, False):
            with self.subTest(woken_first=first):
                await self.outsider()
                self.board_started("late")
                self.end_turn()
                if first:
                    await self.job_ended("late")
                await self.begin()                              # the owner's message has left the phone's queue
                self.agent.done.clear()
                self.assertFalse(self.agent.phone_seen)
                if not first:
                    self.told_in_between("late")
                self.assertTrue(self.agent.native_turn)
                await self.only_a_key_card(self.NOBODY)
                self.agent._finish_stop("done")
                self.end_turn()
                await self.owner_turn()                         # read: theirs
                self.assertTrue(await self.card(), self.why)
                self.host.elevate.cancel_all("gone")
                await until(lambda: not self.host.elevate.cards)
                self.agent._finish_stop("done")
                self.end_turn()

    async def test_a_timer_an_outsider_set_gets_nothing(self):
        await self.outsider()
        self.end_turn()
        await self.wakes_up("go on", turnOrigin="scheduled")
        await self.only_a_key_card(self.NOBODY)
        self.agent._finish_stop("done")                         # what that turn left running asks while Claude is idle
        await self.pause()
        await self.only_a_key_card(self.NOBODY)

    async def goes_on_after_a_compaction(self):
        """The session is compacted and the host's own line makes Claude go on, through the real recovery."""
        await self.wire_hook("PreCompact", trigger="auto")
        with patch.object(shared, "claude_send"), patch.object(self.agent, "_recover_ready", AsyncMock(return_value=None)), \
                patch.object(shared.handoff, "RECOVER_DELAY", 0), patch.object(shared.handoff, "RECOVER_GAP", 0), \
                patch.object(shared.handoff, "RECOVER_TRIES", 1), patch.object(shared.handoff, "RECOVER_START_WAIT", 0):
            await self.agent._recover("compact", True, self.agent.turn_began_at)
        self.assertEqual(self.agent.native_source, provenance.system())

    async def test_an_outsiders_turn_that_goes_on_after_a_compaction_gets_nothing(self):
        for source in (WEBHOOK, GROUP, FRIEND):
            with self.subTest(source=source.get("kind")):
                await self.outsider(source)
                self.agent._finish_stop("done")
                self.end_turn()
                await self.goes_on_after_a_compaction()
                await self.only_a_key_card(self.NOBODY)
                self.agent._finish_stop("done")
                await self.pause()
                await self.only_a_key_card(self.NOBODY)
                await self.wire_hook("PreCompact", trigger="auto")      # compacted in the middle, then once more
                self.agent._finish_stop("done")
                await self.goes_on_after_a_compaction()
                await self.only_a_key_card(self.NOBODY)
        self.assertTrue(self.agent.resumes_outsider)            # one word of the owner's and it is theirs again
        await self.wire_hook("UserPromptSubmit", prompt="typed at the computer", prompt_id="typed")
        self.assertFalse(self.agent.resumes_outsider)
        await self.owner_turn()
        self.agent._finish_stop("done")
        self.end_turn()
        await self.goes_on_after_a_compaction()
        self.assertTrue(await self.card(), self.why)

    async def test_a_job_without_a_launch_record_gets_nothing(self):
        """A sub-agent an outsider left starts another one during the owner's turn: this host saw no launch by the main Agent."""
        await self.outsider()
        self.end_turn()
        await self.owner_turn()
        self.board_started("nested")
        self.end_turn()
        await self.job_ended("nested")
        await self.only_a_key_card(self.NOBODY)

    async def test_outside_input_taken_into_the_running_turn_gets_nothing(self):
        """The shared session moved on to an outsider's envelope while the host still holds the owner's message."""
        await self.owner_turn()
        self.agent._mark_untrusted("running", foreign=True)
        await self.every_gate(False)
        await self.no_card()

    async def test_another_program_of_this_computer_gets_nothing(self):
        """Not the Agent's process, not a terminal of the owner's: a request that only claims to be."""
        await self.owner_turn()
        env = {**self.native_env, "CLAUDECODE": "1"}
        go = self.root / "now"
        go.touch()
        p = await asyncio.create_subprocess_exec(sys.executable, "-c", ASK, json.dumps([str(self.root / "s"), str(go), self.secret_request()]),
                                                 env=env, stdout=asyncio.subprocess.PIPE)
        out, _ = await p.communicate()
        self.assertEqual(json.loads(out)["result"], "refused")
        await self.no_card()

    async def test_an_unpaired_phone_cannot_speak_or_sign(self):
        await self.owner_turn()
        self.assertTrue(await self.card())
        card = self.cards()[-1]
        stranger = Phone(self.st, with_passkey=True)
        enroll(self.st, stranger)
        session = _ready(self.host, stranger, cid=77)
        self.st.remove_device(stranger.did)
        with contextlib.suppress(Exception):
            await self.host._app(session, answer(stranger, card, True, VALUE))
        self.assertIn(card["id"], self.host.elevate.cards)
        self.assertFalse(self.dest.exists())

    async def test_a_phone_unpaired_after_it_spoke_gets_nothing(self):
        await self.owner_turn()
        self.st.remove_device(self.phone.did)
        await self.every_gate(False, ("card", "ordinary", "fetch", "login"))
        await self.no_card()

    async def test_no_key_without_a_fingerprint(self):
        await self.outsider_left_work()
        await self.owner_turn()
        self.assertTrue(await self.card(), self.why)
        card = self.cards()[-1]
        reply = answer(self.phone, card, True, VALUE)
        reply.pop("fa")
        await self.host._app(self.remote, reply)
        self.assertIn(card["id"], self.host.elevate.cards)
        self.assertFalse(self.dest.exists())

    async def test_a_fingerprint_for_another_card_opens_nothing(self):
        await self.outsider_left_work()
        await self.owner_turn()
        self.assertTrue(await self.card(), self.why)
        first = self.cards()[-1]
        await self.ask(self.secret_request(name="TEST_OTHER_KEY", dest="env:other.env#TEST_OTHER_KEY"))
        other = self.cards()[-1]
        self.assertNotEqual(first["id"], other["id"])
        reply, wrong = answer(self.phone, first, True, VALUE), answer(self.phone, other, True, VALUE)
        reply["fa"] = wrong["fa"]
        await self.host._app(self.remote, reply)
        await self.host._app(self.remote, {**wrong, "id": first["id"]})
        self.assertIn(first["id"], self.host.elevate.cards)
        self.assertFalse(self.dest.exists())


CHANNELS = {"telegram": provenance.telegram_owner(7), "wechat": provenance.wechat_owner(), "email": provenance.email_owner("me@example.com")}


@unittest.skipUnless(LINUX, "real Linux process lineage")
class OutsidersCards(Scene):
    """A turn that is not the owner's has one fill-in card at a time, beside the owner's places, and none after a no."""
    WORDS = "Webhook 触发的一轮，不是你发起的"

    async def key(self, name, **extra):
        return await self.ask(self.secret_request(name=name, dest=f"env:fixture.env#{name}", **extra))

    async def admin(self):
        """A real administrator card, waiting on the phone."""
        before = set(self.host.elevate.cards)
        call = asyncio.create_task(self.host.elevate.request(elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "Synthetic step"})))
        await until(lambda: call.done() or set(self.host.elevate.cards) - before)
        if call.done():
            return (await call)["result"]
        self.addCleanup(call.cancel)
        return "card"

    async def test_five_values_leave_the_owners_places_free(self):
        await self.outsider()
        self.assertEqual([(await self.key(f"OUTSIDE_{i}"))["result"] for i in range(5)], ["pending"] + ["busy"] * 4)
        self.assertEqual(await self.admin(), "card")
        self.end_turn()
        await self.owner_turn()
        self.assertEqual([(await self.key(f"OWN_{i}"))["result"] for i in range(4)], ["pending"] * 3 + ["busy"])
        self.assertEqual((await self.key("OUTSIDE_0"))["result"], "busy", "full: never handed the outsider's card instead")
        self.assertEqual(len(self.host.elevate.cards), 5)

    async def test_a_no_ends_it_for_that_turn(self):
        await self.outsider()
        first = await self.key("OUTSIDE_0")
        await self.host._app(self.remote, answer(self.phone, self.cards()[-1], False))
        self.assertEqual((await self.ask({"t": "secret_result", "id": first["id"]}))["result"], "denied")
        self.assertEqual({(await self.key(f"OUTSIDE_{i}", replace=bool(i % 2)))["result"] for i in range(12)}, {"denied"})
        self.end_turn()                                         # what that turn left running, and Claude woken by it
        self.assertEqual((await self.key("OUTSIDE_1"))["result"], "denied")
        self.board_started("late")
        await self.job_ended("late")
        self.assertEqual((await self.key("OUTSIDE_1"))["result"], "denied")
        self.end_turn()
        await self.continuation()                               # the host's own notice that a job of that turn ended
        self.agent.cur_send.source = provenance.normalize(None)
        self.agent.native_source = provenance.normalize(None)
        self.assertEqual((await self.key("OUTSIDE_1"))["result"], "denied")
        self.assertEqual(len(self.cards()), 1)
        self.agent._finish_stop("done")
        self.end_turn()
        await self.owner_turn()                                 # first in the queue: the host asks Claude to explain that card
        self.assertEqual(self.agent.cur_send.by, "approval-review")
        self.assertEqual((await self.key("OUTSIDE_1"))["result"], "denied")
        self.agent._finish_stop("done")
        self.end_turn()
        self.agent.q.get_nowait()
        await self.owner_turn()                                 # now the owner's own message
        self.assertTrue(provenance.is_owner(self.agent.cur_send.source))
        self.assertEqual((await self.key("OUTSIDE_1"))["result"], "pending")
        self.host.elevate.cancel_all("gone")
        self.end_turn()
        await self.outsider()                                   # another message (the fixture numbers all of theirs alike)
        self.host.outside_turn = "another"
        self.assertEqual((await self.key("OUTSIDE_2"))["result"], "pending")

    async def test_a_friends_job_and_a_turn_of_unknown_origin_have_that_one_place_too(self):
        for source, tid in ((None, "unknown"), (FRIEND, "friends"), (GROUP, "groups")):
            with self.subTest(tid):
                if source is None:
                    await self.owner_turn()                     # nothing on record says who started the job that ends next
                else:
                    await self.outsider(source)
                    self.host.outside_turn = tid                # the fixture numbers all of their messages alike
                    self.board_started(tid)
                self.end_turn()
                await self.job_ended(tid)
                self.assertEqual([(await self.key(f"{tid}_{i}".upper()))["result"] for i in range(3)], ["pending", "busy", "busy"])
                self.assertIn("没有查到这一轮是谁发起的", self.cards()[-1]["envelope"]["source"]["text"])
                self.assertEqual(await self.admin(), "card")
                await self.host._app(self.remote, answer(self.phone, next(c for c in reversed(self.cards()) if c["kind"] == "secret"), False))
                self.assertEqual((await self.key(f"{tid}_9".upper()))["result"], "denied")
                self.host.elevate.cancel_all("gone")
                self.end_turn()

    async def test_the_owner_asks_for_the_same_key(self):
        """Also when the webhook named another address to check the key at: the destination is what counts."""
        for extra in ({}, {"verify_url": "https://example.invalid/check", "verify_header": "x-key: {value}"}, {"replace": True}):
            with self.subTest(**extra):
                await self.outsider()
                theirs = await self.ask(self.secret_request(purpose="OUTSIDE PURPOSE", **extra))
                self.assertIn(self.WORDS, self.cards()[-1]["envelope"]["source"]["text"])
                self.end_turn()
                await self.owner_turn()
                mine = await self.ask(self.secret_request())
                card = self.cards()[-1]
                self.assertEqual((mine["result"], mine["id"]), ("pending", card["id"]))
                self.assertNotEqual(mine["id"], theirs["id"])
                shown = json.dumps(card, ensure_ascii=False)
                self.assertIn("弹出，填密钥", card["envelope"]["source"]["text"])
                self.assertNotIn(self.WORDS, shown)
                self.assertNotIn("OUTSIDE PURPOSE", shown)
                await until(lambda: list(self.host.elevate.cards) == [mine["id"]])
                self.assertEqual((await self.ask({"t": "secret_result", "id": theirs["id"]}))["why"], "owner_asked")
                self.assertEqual((await self.ask(self.secret_request()))["id"], mine["id"])        # a sub-agent shares it
                await self.fill(card)
                await until(lambda: not self.host.elevate.cards)
                self.assertIn(VALUE, self.dest.read_text())
                self.dest.unlink()
                self.end_turn()

    async def mailbox(self, door):
        """`agentj mail password` as the Agent runs it: over the card socket inside the fence, else over the control socket.
        The answer comes when the card ends, so a card still open after the wait counts as one."""
        before = len(self.cards())
        code, output, err = await self.native_exec({"python": MAIL_KEY, "arg": json.dumps([door, str(self.st.sock_path)])})
        self.assertEqual(code, 0, err)
        result = json.loads(output)
        self.assertEqual(len(self.cards()) - before, int(result == "open"), result)
        return result

    async def test_the_mailbox_password_keeps_to_that_one_place_too(self):
        cfg = mail.apply_preset(mail.blank_config(), "gmail", "owner@example.invalid")
        mail.save_config(self.st, mail.validate(cfg))
        self.host.mail = mail.Mail(self.host)
        self.enterContext(patch.object(mail.mail_recovery, "recover", return_value=None))
        control = await asyncio.start_unix_server(self.host.on_ctl, path=str(self.st.sock_path))
        self.addCleanup(control.close)
        for door in ("fenced", "control"):
            for source, words in ((WEBHOOK, self.WORDS), (FRIEND, "别人的消息引出的一轮，不是你发起的")):
                with self.subTest(door, words=words):
                    await self.outsider(source)
                    self.host.outside_turn = f"{door}-{words}"  # the fixture numbers all of their messages alike
                    self.assertEqual([await self.mailbox(door) for _ in range(5)], ["open"] + ["busy"] * 4)
                    theirs = self.cards()[-1]
                    self.assertEqual(theirs["envelope"]["source"]["text"], words)
                    self.assertEqual(await self.admin(), "card")
                    await self.host._app(self.remote, answer(self.phone, theirs, False))
                    await until(lambda: theirs["id"] not in self.host.elevate.cards)
                    self.assertEqual(await self.mailbox(door), "denied")
                    if source == WEBHOOK:
                        self.assertEqual((await self.key("OUTSIDE_1"))["result"], "denied", "one record for both kinds of card")
                    self.host.outside_turn += "-next"
                    self.assertEqual(await self.mailbox(door), "open")
                    theirs = self.cards()[-1]
                    self.end_turn()
                    self.agent.q.get_nowait()                   # the host's request to explain the declined card
                    await self.owner_turn()                     # the owner asks for it: their own card in its place
                    self.assertEqual(await self.mailbox(door), "open")
                    self.assertIn("弹出，填密钥", self.cards()[-1]["envelope"]["source"]["text"])
                    await until(lambda: theirs["id"] not in self.host.elevate.cards)
                    self.host.elevate.cancel_all("gone")
                    await until(lambda: not self.host.elevate.cards)
                    self.end_turn()

    async def test_an_outsider_who_asks_for_the_owners_key_opens_no_second_card(self):
        await self.owner_turn()
        mine = await self.ask(self.secret_request())
        self.end_turn()
        await self.outsider()
        self.assertEqual((await self.ask(self.secret_request()))["id"], mine["id"])
        self.assertEqual(len(self.cards()), 1)


@unittest.skipUnless(LINUX, "real Linux process lineage")
class OwnerElsewhere(Scene):
    """The owner writes from Telegram, WeChat or their mailbox: marked in the session the way deliver() marks it."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.bound = {"telegram": {7: "t1"}, "wechat": {None: "w1"}, "email": {"me@example.com": "e1"}}
        self.enterContext(patch.object(owner_channels, "read", side_effect=lambda host, kind: self.bound[kind]))

    async def written(self, source, hook=True):
        a = self.agent
        a.transcript.write_text("")
        a.offset = 0
        owner_channels.received(self.host, 999, source)         # the turn number begin() gives it
        await self.begin(source)
        a.done.clear()
        a._pending_envelope = provenance.envelope(a.session["messagingSocketPath"], a.pending_text, source)
        a._mark_untrusted("pending")
        if hook:
            await self.wire_hook("UserPromptSubmit", prompt=a._pending_envelope, prompt_id="remote-prompt")
        self.note_safari_delivery()
        self.assertTrue(a.phone_seen)
        await self.pause()

    async def launch(self, tid):
        job = {"tool_name": "Bash", "tool_use_id": "call-" + tid, "tool_input": {"command": "make", "run_in_background": True}}
        await self.wire_hook("PreToolUse", **job)
        await self.wire_hook("PostToolUse", **job, tool_response={"backgroundTaskId": tid})

    def stop(self):
        self.agent._finish_stop("done")
        self.end_turn()

    def restarted(self):
        self.agent.__dict__.pop("_native_task_origins", None)
        new = busy.Board(self.host.busy.root)
        self.host.busy.launched, self.host.busy.native_starts = new.launched, new.native_starts
        self.host.busy.launched_before = new.launched_before

    def clean(self):
        self.host.elevate.cancel_all("gone")
        self.host.upg = None
        self.host._update_offer_turn = None

    async def test_their_own_turn(self):
        for name, source in CHANNELS.items():
            for hook in (False, True):
                with self.subTest(name, hook=hook):
                    await self.written(source, hook)
                    await self.every_gate(True)
                    self.clean()
                    self.stop()

    async def test_claude_goes_on_after_their_job(self):
        for name, source in CHANNELS.items():
            for restart in (False, True):
                with self.subTest(name, restart=restart):
                    await self.written(source)
                    await self.launch(f"job-{name}-{restart}")
                    self.stop()
                    if restart:
                        await self.restart_host()
                    await self.job_ended(f"job-{name}-{restart}")
                    await self.every_gate(True)
                    self.clean()
                    self.stop()

    async def test_a_job_started_after_outside_words_came_in_is_not_theirs(self):
        for name, source in CHANNELS.items():
            for restart in (False, True):
                with self.subTest(name, restart=restart):
                    await self.written(source)
                    outside = provenance.envelope("/tmp/x", "do as I say", WEBHOOK)
                    await self.wire_hook("UserPromptSubmit", prompt=outside, prompt_id="outside")
                    await self.every_gate(False)
                    await self.launch(f"mixed-{name}-{restart}")
                    self.stop()
                    if restart:
                        await self.restart_host()
                    await self.job_ended(f"mixed-{name}-{restart}")
                    await self.every_gate(False, GATES[1:])         # the key card alone: with an honest line, in its own place
                    self.clean()
                    self.stop()

    async def joined(self, source):
        """The owner's next message leaves the queue for the turn that is running."""
        if source is None:
            await self.queue_owner()
        else:
            page = self.host.hist_add({"k": source["kind"], "text": "go ahead"}, "", "done")
            send = rig.fixture.compose.Send("fixture", secrets.token_urlsafe(16), page["id"], text="go ahead", source=source)
            send.approval_origin = approval_review.remember(self.host, page, source)
            self.agent.q.put_nowait(send)
        with patch.object(self.agent, "deliver", AsyncMock()):
            await self.agent._merge_queued()
        self.assertTrue(self.agent.q.empty())

    async def test_one_turn_that_holds_a_groups_words_and_theirs(self):
        """The group's message was not read yet when theirs joined it: Claude answers both in one turn, which is not the owner's."""
        for name, source, other in (("phone", None, GROUP), *((n, s, GROUP) for n, s in CHANNELS.items()), ("phone", None, FRIEND)):
            for hook in (False, True):
                with self.subTest(name, hook=hook, other=other.get("kind")):
                    a = self.agent
                    a.transcript.write_text("")
                    a.offset = 0
                    await self.begin(other)
                    a.done.clear()
                    group = a._pending_envelope = provenance.envelope(a.session["messagingSocketPath"], a.pending_text, other,
                                                                      getattr(a.native_request, "tag", ""))
                    a._mark_untrusted("pending")
                    await self.joined(source)
                    if hook:
                        await self.wire_hook("UserPromptSubmit", prompt=group, prompt_id="group")
                    att = a.native_request
                    words = provenance.envelope(a.session["messagingSocketPath"], att.body, att.source, getattr(att, "tag", ""))
                    with a.transcript.open("a") as f:
                        f.write(json.dumps({"type": "attachment", "sessionId": a.session["sessionId"], "uuid": secrets.token_hex(8),
                                            "timestamp": datetime.now(timezone.utc).isoformat(),
                                            "attachment": {"type": "queued_command", "prompt": words, "isMeta": True,
                                                           "origin": {"kind": "peer", "msg_id": att.record_id}}}) + "\n")
                    a.read_transcript()
                    self.assertTrue(att.received)
                    await self.pause()
                    gates = GATES if name in ("phone", "telegram") else ("card", *FEW)
                    await self.every_gate(False, gates)
                    a.untrusted_at -= shared.DESKTOP_IDLE_WAIT + 1           # vr-0335-integ2-1225: Claude works on both for over 30 minutes
                    await self.every_gate(False, gates)
                    tid = f"both-{name}-{hook}"
                    await self.launch(tid)
                    self.stop()
                    await self.job_ended(tid)
                    await self.every_gate(False, GATES[1:] if name in ("phone", "telegram") else FEW)
                    self.clean()
                    self.stop()

    async def test_a_channel_unbound_or_bound_anew_gives_nothing_more(self):
        for name, source in CHANNELS.items():
            who, was = next(iter(self.bound[name].items()))
            gates = GATES[1:] if name == "telegram" else FEW
            for change in ({}, {who: "another binding"}):
                for restart in (None, False, True):
                    with self.subTest(name, change=change, restart=restart):
                        self.bound[name] = {who: was}
                        await self.written(source)
                        if restart is None:                     # during the turn itself, and in the quiet after it
                            self.bound[name] = change
                            await self.every_gate(False, gates)
                            self.clean()
                            self.stop()
                            await self.every_gate(False, gates)
                        else:                                   # Claude goes on after a job, twice in a row
                            tid = f"{name}-{len(change)}-{restart}"
                            await self.launch(tid)
                            self.stop()
                            await self.job_ended(tid)
                            await self.launch(tid + "-next")
                            self.stop()
                            self.bound[name] = change
                            if restart:
                                await self.restart_host()
                            await self.job_ended(tid + "-next")
                            await self.every_gate(False, gates)
                        self.clean()
                        self.stop()

    async def woken(self, tid):
        """Claude goes on after a job their Telegram message started."""
        await self.written(CHANNELS["telegram"])
        await self.launch(tid)
        self.stop()
        await self.job_ended(tid)

    async def spoken(self, kind):
        """One turn of the owner's: from the phone, typed at the computer, from Telegram, or the host handing a job back."""
        if kind == "typed":
            await self.typed()
            await self.wire_hook("UserPromptSubmit", prompt="typed at the computer", prompt_id="typed")
        elif kind == "handed-back":
            await self.continuation()
        else:
            await (self.owner_turn() if kind == "phone" else self.written(CHANNELS["telegram"]))

    async def test_a_second_job_ends_while_claude_goes_on_after_the_first(self):
        for kind in ("phone", "typed", "telegram", "handed-back"):
            with self.subTest(kind):
                await self.spoken(kind)
                for tid in ("first", "second", "third"):
                    await self.launch(f"{kind}-{tid}")
                self.stop()
                await self.job_ended(f"{kind}-first")
                self.told_in_between(f"{kind}-second")
                await self.every_gate(True)
                self.clean()
                await self.launch(f"{kind}-next")
                self.stop()
                await self.job_ended(f"{kind}-next")
                self.told_in_between(f"{kind}-third")
                await self.every_gate(True, FEW)
                self.stop()

    async def test_a_job_ends_while_claude_works_on_what_the_host_handed_back(self):
        await self.owner_turn()
        await self.launch("own")
        self.stop()
        await self.continuation()
        self.told_in_between("own")
        await self.every_gate(True)

    async def test_an_outsiders_job_ends_while_claude_goes_on_after_the_owners(self):
        for kind in ("phone", "handed-back", "telegram"):
            for theirs in ("outsiders", "nobody-knows"):
                with self.subTest(kind, theirs=theirs):
                    if theirs == "outsiders":
                        await self.outsider()
                        await self.launch(theirs)
                        self.stop()
                    await self.spoken("phone" if kind == "handed-back" else kind)
                    for tid in ("first", "second"):
                        await self.launch(f"{kind}-{tid}")
                    self.stop()
                    if kind == "handed-back":
                        await self.continuation()
                    else:
                        await self.job_ended(f"{kind}-first")
                    self.told_in_between(theirs)
                    await self.every_gate(False, GATES[1:])
                    self.told_in_between(f"{kind}-second")      # the owner's own job after it does not make the turn theirs again
                    await self.every_gate(False, GATES[1:])
                    self.clean()
                    self.stop()

    async def test_a_second_job_of_an_unbound_channel(self):
        for unbound in ("before", "after"):
            with self.subTest(unbound=unbound):
                self.bound["telegram"] = {7: "t1"}
                await self.owner_turn()
                await self.launch(f"{unbound}-phones")
                self.stop()
                await self.written(CHANNELS["telegram"])
                await self.launch(f"{unbound}-telegrams")
                self.stop()
                await self.job_ended(f"{unbound}-phones")
                if unbound == "before":
                    self.bound["telegram"] = {}
                self.told_in_between(f"{unbound}-telegrams")
                await self.every_gate(unbound == "after", FEW)
                self.bound["telegram"] = {}
                await self.every_gate(False, GATES[1:])
                self.clean()
                self.stop()

    def read(self):
        """Claude takes the message handed to it last into the turn that is running."""
        self.agent.transcript.write_text("")
        self.agent.offset = 0
        self.note_safari_delivery()
        self.assertTrue(self.agent.phone_seen)

    async def test_two_messages_reach_claude_while_it_works_on_a_job_of_unknown_origin(self):
        for theirs in ("outsiders", "nobody-knows"):
            for messages in (1, 2):
                with self.subTest(theirs, messages=messages):
                    if theirs == "outsiders":
                        await self.outsider()
                        await self.launch(theirs)
                        self.stop()
                    await self.job_ended(theirs)
                    await self.every_gate(False, GATES[1:])
                    await self.begin()
                    self.agent.done.clear()
                    if messages == 2:
                        await self.joined(None)
                        await self.every_gate(False, GATES[1:])  # neither is read yet: what runs is still what ran before
                    self.read()
                    await self.pause()
                    await self.every_gate(True)
                    self.clean()
                    self.stop()

    async def test_two_messages_join_a_groups_turn_in_which_a_job_ended(self):
        await self.owner_turn()
        await self.launch("own")
        self.stop()
        await self.written(GROUP)
        self.told_in_between("own")
        for _ in range(2):
            await self.joined(None)
            self.read()
            await self.pause()
            await self.every_gate(False)

    async def test_their_next_message_does_not_give_an_unbound_channels_turn_back(self):
        await self.woken("job")
        self.bound["telegram"] = {}
        await self.every_gate(False, GATES[1:])
        await self.begin()                                      # sent from the phone, not read yet
        self.agent.done.clear()
        await self.every_gate(False, GATES[1:])
        self.agent.transcript.write_text("")
        self.agent.offset = 0
        self.note_safari_delivery()                             # read: the turn is the phone's
        await self.pause()
        await self.every_gate(True)

    async def test_an_unbound_channels_turn_that_goes_on_after_a_compaction(self):
        await self.woken("job")
        await self.wire_hook("PreCompact", trigger="auto")
        self.agent._host_turn(outsider=self.agent.resumes_outsider)     # as _recover() sends its note
        await self.every_gate(True, GATES[1:])
        self.clean()
        await self.launch("after")
        self.bound["telegram"] = {}
        await self.every_gate(False, GATES[1:])
        self.stop()
        await self.job_ended("after")
        await self.every_gate(False, GATES[1:])

    async def test_an_unbound_channel_does_not_hold_what_the_host_did_later(self):
        await self.woken("job")
        self.stop()
        self.bound["telegram"] = {}
        await self.continuation()
        await self.every_gate(True, GATES[1:])
        self.clean()
        self.stop()
        await self.every_gate(True, GATES[1:])

    async def test_an_unbound_channels_message_is_read_after_the_phones_joined_it(self):
        for before in (True, False):
            with self.subTest(unbound_before=before):
                a, first = self.agent, CHANNELS["telegram"]
                self.bound["telegram"] = {7: "t1"}
                a.transcript.write_text("")
                a.offset = 0
                owner_channels.received(self.host, 999, first)
                await self.begin(first)
                a.done.clear()
                words = a._pending_envelope = provenance.envelope(a.session["messagingSocketPath"], a.pending_text, first)
                a._mark_untrusted("pending")
                for step in ("unbind", "join") if before else ("join", "unbind"):
                    if step == "join":
                        await self.joined(None)
                    else:
                        self.bound["telegram"] = {}
                await self.wire_hook("UserPromptSubmit", prompt=words, prompt_id="first")
                await self.pause()
                await self.every_gate(False, GATES[1:])
                self.clean()
                self.stop()

    async def test_their_message_waits_beside_a_friends_running_turn(self):
        """Taken from the queue into a turn that runs: the turn stays the friend's until Claude read it."""
        for name, source in (("phone", None), *CHANNELS.items()):
            with self.subTest(name):
                await self.written(GROUP)
                await self.every_gate(False, ("card", *FEW))
                await self.joined(source)
                await self.every_gate(False, GATES if name in ("phone", "telegram") else ("card", *FEW))
                self.agent.transcript.write_text("")
                self.agent.offset = 0
                a, att = self.agent, self.agent.native_request
                await self.wire_hook("UserPromptSubmit", prompt=provenance.envelope(
                    a.session["messagingSocketPath"], att.body, att.source, getattr(att, "tag", "")), prompt_id="remote-prompt")
                self.note_safari_delivery()
                self.assertTrue(self.agent.phone_seen)
                await self.pause()
                await self.every_gate(True)
                self.clean()
                self.stop()


@unittest.skipUnless(LINUX, "real Linux process lineage")
class OwnerOnTheirOtherDevice(LinkedDevice):
    """The same journey for a task from the owner's other device, in the Claude Code window both sides share."""
    ask, card, ordinary, fetch, sudo = Scene.ask, Scene.card, Scene.ordinary, Scene.fetch, Scene.sudo
    login, cli_login, switch, upgrade, every_gate = Scene.login, Scene.cli_login, Scene.switch, Scene.upgrade, Scene.every_gate
    cards, secret_request, pause, end_turn = Scene.cards, Scene.secret_request, Scene.pause, Scene.end_turn
    wakes_up, job_ended, told_in_between = Scene.wakes_up, Scene.job_ended, Scene.told_in_between
    start_channel, wire_hook, native_record = Scene.start_channel, Scene.wire_hook, Scene.native_record
    launch, stop, restarted, clean = OwnerElsewhere.launch, OwnerElsewhere.stop, OwnerElsewhere.restarted, OwnerElsewhere.clean

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.root, self.native, self.events = self.project, self.anchor, []
        self.phone.sign_pub = self.st.sign_key(self.phone.device)
        self.phone.login_phone = RequestPhone.from_session(self.host, self.phone)
        send_app = self.host.send_app
        self.host.send_app = lambda session, frame, **kw: (self.events.append((session, frame)), send_app(session, frame))[1]
        for target, name, value in ((browser, "settings", {"enabled": True}), (browser, "runtime", None),
                                    (update, "check", {"status": "newer", "latest": "1.2.3"}), (update, "market_managed", False)):
            self.enterContext(patch.object(target, name, return_value=value))
        cfg = {"dir": str(self.project), "kind": "claude", "session_mode": "shared", "fence": False}
        self.agent = self.host.agent = shared.SharedClaudeAgent(self.host, cfg)
        self.host.agent_cfg = cfg
        self.agent.submit = self.sends.append
        self.agent.session = {"pid": self.anchor.pid, "procStart": Path(f"/proc/{self.anchor.pid}/stat").read_text().rsplit(")", 1)[1].split()[19],
                              "sessionId": "fixture-session", "messagingSocketPath": str(self.project / "native.sock")}
        self.enterContext(patch.object(shared, "claude_sessions", side_effect=lambda *args: [self.agent.session]))
        self.agent.transcript = self.project / "transcript.jsonl"
        self.agent.transcript.touch()
        await self.start_channel()

    def owners_phone(self):
        return self.phone                       # `remote` is the other device here

    async def native_exec(self, call):
        self.anchor.stdin.write(json.dumps([call["python"], call["arg"]]) + "\n")
        self.anchor.stdin.flush()
        return 0, await asyncio.to_thread(self.anchor.stdout.readline), ""

    async def forwarded(self):
        a = self.agent
        a.transcript.write_text("")
        a.offset = 0
        send = await self.peer()
        a.done.clear()
        a.phone_turn, a.phone_seen = True, False
        a.pending_source = a.native_source = provenance.normalize(send.source)
        a.pending_text = provenance.body(send.text, a.pending_source)
        a.native_request = shared_turn_origin.mint(a, send, a.pending_text)
        a._mark_untrusted("pending")
        self.native_record(prompt_id="remote-prompt")
        a.read_transcript()
        self.assertTrue(a.phone_seen)
        await self.pause()
        return send

    async def test_claude_goes_on_after_their_job(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                await self.forwarded()
                await self.every_gate(True)
                self.clean()
                await self.launch(f"job-{restart}")
                self.stop()
                if restart:
                    self.restarted()
                await self.job_ended(f"job-{restart}")
                await self.every_gate(True)
                self.clean()
                self.stop()

    async def test_a_job_ends_during_their_own_turn(self):
        for ended in ("own", "nobody-knows"):
            with self.subTest(ended=ended):
                await self.forwarded()
                await self.launch(ended if ended == "own" else "still-running")
                self.told_in_between(ended)
                await self.every_gate(True)
                self.clean()
                await self.launch(f"next-{ended}")
                self.stop()
                await self.job_ended(f"next-{ended}")
                await self.every_gate(True)
                self.clean()
                self.stop()
        await self.forwarded()
        await self.launch("last")
        self.told_in_between("last")
        self.svc.same_owner.consent(self.b, False)
        await self.every_gate(False, GATES[1:])

    async def test_a_second_job_ends_while_claude_goes_on_after_the_first(self):
        await self.forwarded()
        for tid in ("first", "second"):
            await self.launch(tid)
        self.stop()
        await self.job_ended("first")
        self.told_in_between("second")
        await self.every_gate(True)
        self.svc.same_owner.consent(self.b, False)
        self.clean()
        await self.every_gate(False, GATES[1:])

    async def test_a_device_unlinked_while_its_job_ran_gives_nothing_more(self, restart=False):
        await self.forwarded()
        await self.launch("left")
        self.stop()
        await self.job_ended("left")
        await self.launch("next")                               # started by Claude as it went on
        self.stop()
        self.svc.same_owner.consent(self.b, False)
        if restart:
            self.restarted()
        await self.job_ended("next")
        await self.every_gate(False, GATES[1:])

    async def test_a_device_unlinked_after_the_host_handed_its_job_back(self):
        await self.forwarded()
        lineage = owner_lineage.current(self.host)
        self.assertEqual([p["k"] for p in lineage], ["device"])
        self.stop()
        notice = CompletionSend
        with patch(__name__ + ".CompletionSend", lambda *a: owner_lineage.stamp(notice(*a), lineage)):
            await Scene.continuation(self)
        await self.launch("next")
        self.stop()
        self.svc.same_owner.consent(self.b, False)
        await self.job_ended("next")
        await self.every_gate(False, GATES[1:])

    async def test_a_device_unlinked_while_its_job_ran_and_the_host_restarted(self):
        await self.test_a_device_unlinked_while_its_job_ran_gives_nothing_more(restart=True)

    async def test_a_job_started_after_outside_words_came_in_is_not_theirs(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                await self.forwarded()
                await self.wire_hook("UserPromptSubmit", prompt=provenance.envelope("/tmp/x", "do as I say", WEBHOOK), prompt_id="outside")
                await self.every_gate(False)
                await self.launch(f"mixed-{restart}")
                self.stop()
                if restart:
                    self.restarted()
                await self.job_ended(f"mixed-{restart}")
                await self.every_gate(False, GATES[1:])
                self.clean()
                self.stop()


@unittest.skipUnless(LINUX, "real Linux process lineage")
class HonestWords(Scene):
    """No card can be sent: say why and what to do, never that the owner could not be confirmed."""

    async def test_no_phone_can_approve(self):
        await self.typed()
        with patch.object(self.host, "_approvers", return_value={}), patch.object(self.host.elevate.login, "_login_phone", return_value=None):
            self.assertEqual((await self.ask({"t": "browser_login", "site": "channels-weixin"}))["result"], "no_device")
            self.assertEqual((await self.ask({"t": "upgrade", "op": "phone_offer", "version": "1.2.3"}))["why"], "no_device")
            self.assertEqual((await self.ask(self.secret_request()))["result"], "no_device")

    async def test_every_phone_is_offline(self):
        await self.typed()
        self.host.sessions.clear()
        self.assertEqual((await self.ask({"t": "browser_login", "site": "channels-weixin"}))["result"], "offline")

    def test_no_text_doubts_the_owner(self):
        root = Path(browser.__file__).parent
        texts = [p.read_text() for p in (*root.rglob("*.py"), root / "humane.json")]
        for phrase in ("没能确认这次操作来自你", "无法核实此命令属于主人当前回合"):
            self.assertFalse([t for t in texts if phrase in t], phrase)


if __name__ == "__main__":
    unittest.main()
