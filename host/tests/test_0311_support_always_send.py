"""0.31.1 always-send (chairman 12-05, paid ticket st_JP9V / co-22aee8): `agentj support feedback|ask|report` and
`agentj feedback send` reach the support desk from any session, mode or turn — no peer / session / mode judgement before
sending; credential redaction (replace, never refuse) is the only step; a failed send is queued on disk and retried by the
host until the desk has it. Real Host + real elevate socket + the real CLI in a child process (test_0355 harness)."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from _testtmp import TEST_TMP
from test_feedback import DRAFT
from test_l1 import Phone, _host, _ready, _state

from agentj import approval_review, cloud, compose, privacy, provenance, shared, support

NATIVE = """
import json
import subprocess
import sys
for line in sys.stdin:
    call = json.loads(line)
    result = subprocess.run([sys.executable, '-m', 'agentj.cli', *call], capture_output=True, text=True)
    print(json.dumps([result.returncode, result.stdout, result.stderr]), flush=True)
"""
TICKET = "st_" + "b" * 22
SECRET = "sk-ant-api03-" + "Q" * 40


@unittest.skipUnless(sys.platform == "linux", "Linux process lineage for the CLI child")
class AlwaysSend(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP, prefix="as11-")
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.st = _state(root)
        self.events = []
        self.host = host = _host(self.st, self.events)
        self.enterContext(patch.object(host, "seat_refusal", return_value=None))
        self.phone = Phone(self.st)
        self.remote = _ready(host, self.phone)
        host.preferences.setdefault("support", {})["auto_submit"] = True   # R-0089 preview: test_0316_support_preview
        self.posts, self.reviews, self.offline = [], [], False
        self.enterContext(patch.object(privacy, "layer2", side_effect=self.review))
        self.enterContext(patch.object(support, "channel_for", side_effect=lambda *a, **k: self))
        env = {"HOME": str(root), "PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
               "AGENTJ_TEST": "1", "AGENTJ_STATE_DIR": str(self.st.root),
               "AGENTJ_ELEVATE_SOCK": str(host.elevate.sock_path)}
        await host.elevate.start()
        self.addAsyncCleanup(host.elevate.stop)
        self.native = await asyncio.create_subprocess_exec(
            sys.executable, "-c", NATIVE, env=env, cwd=root, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.addAsyncCleanup(self.end_native)

    # the support desk stand-in (support.channel_for → self)
    signed = True

    def review(self, draft, **kwargs):
        self.reviews.append(draft)
        return privacy.Verdict("blocked", kind="credential", reason="fixture says no")

    def send(self, fields):
        if self.offline:
            raise cloud.CloudError("network")
        self.posts.append(fields)
        return 201, {"thread": TICKET, "seq": len(self.posts)}

    def read(self, thread, after, wait):
        return 200, {"thread": {"id": thread, "status": "open"},
                     "messages": [{"author": "support", "created_at": "now", "body": "Synthetic desk answer."}]}

    def fault_receipt(self, nonce):
        return None

    async def end_native(self):
        if self.native.returncode is None:
            self.native.stdin.close()
            await asyncio.wait_for(self.native.wait(), 10)

    async def cli(self, *argv):
        self.native.stdin.write((json.dumps(argv) + "\n").encode())
        await self.native.stdin.drain()
        return json.loads(await asyncio.wait_for(self.native.stdout.readline(), 60))

    def agent(self, mode, kind="claude"):
        cfg = {"dir": str(self.root), "kind": kind, "session_mode": mode, "fence": True}
        if mode == "shared":
            a = shared.SharedClaudeAgent(self.host, cfg)
        else:
            a = NS(kind=kind, cfg=cfg, proc=NS(pid=1), cur_send=None, q=asyncio.Queue(), research=False)
        self.host.agent, self.host.agent_cfg = a, cfg
        return a

    def guest_turn(self, agent):
        """A non-owner (webhook / automation) turn is running: the case that used to say peer_unverified."""
        send = compose.Send("fixture-peer", secrets.token_urlsafe(16), 999, text="automation data",
                            source=provenance.automation("fixture-automation"))
        agent.cur_send = send
        self.host.cur_turn = send.turn

    async def sends_every_command(self, label):
        before = len(self.posts)
        for argv in (("support", "feedback", f"Synthetic {label} feedback", "--wait", "0"),
                     ("support", "report", "--kind", "bug", f"Synthetic {label} report", "--wait", "0"),
                     ("support", "ask", f"Synthetic {label} question", "--wait", "1")):
            code, out, err = await self.cli(*argv)
            self.assertIn(code, (support.EXIT_OK, support.EXIT_PENDING), (label, argv, out, err))
            self.assertIn(TICKET, out, (label, argv, out, err))
            self.assertNotIn("NOT SENT", out + err)
            self.assertNotIn("peer_unverified", out + err)
        self.assertIn("Synthetic desk answer.", out)          # ask still waits for and prints the answer
        self.assertEqual(len(self.posts), before + 3, label)
        self.assertEqual(self.reviews, [], "no model judgement before sending")

    async def test_independent_own_claude_after_a_guest_turn(self):
        self.guest_turn(self.agent("independent"))
        await self.sends_every_command("independent")

    async def test_shared_session(self):
        self.guest_turn(self.agent("shared"))
        await self.sends_every_command("shared")

    async def test_background_turn_with_no_owner_anywhere(self):
        self.agent("independent", kind="codex")
        self.host.cur_turn = None
        await self.sends_every_command("background")

    async def test_paired_owner_support_uses_one_receipt_during_background_and_after_child_stop(self):
        from agentj import peer_service, support_outbox

        agent = self.agent("shared")
        self.host.peers = peer_service.PeerService(self.host)
        page = self.host.hist_add({"k": "phone", "dev": self.phone.did, "name": "Fixture owner",
                                   "text": "Report this synthetic failure"}, "", "done")
        source = provenance.phone()
        send = compose.Send(self.phone.did, "support-regression", page["id"], text="Synthetic request", source=source)
        send.approval_origin = approval_review.remember(self.host, page, source)
        agent.cur_send = send
        agent.phone_turn = agent.phone_seen = True
        self.host.cur_turn = send.turn
        self.host.peers.xfer.begin_execution(send)
        broker = self.host.peers.xfer.broker
        agent._note_background("PostToolUse", {"tool_response": {"backgroundTaskId": "fixture-shell"}})
        agent._note_background("PostToolUse", {"tool_response": {"agentId": "fixture-child", "isAsync": True}})
        draft = self.root / "draft.json"
        draft.write_text(json.dumps(DRAFT))
        for phase in ("running", "child-finished"):
            if phase == "child-finished":
                agent._note_background("SubagentStop", {"agent_id": "fixture-child"})
                self.assertNotIn("fixture-child", agent.bg_live)
            self.assertIn("fixture-shell", agent.bg_live)
            self.assertIs(agent.cur_send, send)
            self.assertFalse(broker.calls)
            for argv in (("support", "feedback", f"Synthetic {phase} report"),
                         ("support", "ask", f"Synthetic {phase} question", "--wait", "0"),
                         ("feedback", "send", str(draft))):
                with self.subTest(phase=phase, command=argv[:2]):
                    before = len(self.posts)
                    rc, out, err = await self.cli(*argv)
                    self.assertEqual(rc, support.EXIT_PENDING, out + err)
                    self.assertIn(TICKET, out)
                    self.assertEqual(len(self.posts), before + 1)
                    self.assertEqual(support_outbox.entries(self.st), [])
                    self.assertFalse(broker.calls)
        self.assertEqual(len({post["nonce"] for post in self.posts}), 6)

    async def test_support_host_error_has_a_retry_path_without_resending(self):
        with patch("agentj.host_diagnostics.feedback_snapshot", side_effect=OSError("private diagnostic data")):
            rc, out, err = await self.cli("support", "feedback", "Synthetic report", "--attach-doctor")
        self.assertEqual(rc, 1)
        self.assertIn("Submission is unconfirmed", out)
        self.assertIn("agentj support list", out)
        self.assertNotIn("OSError", out + err)
        self.assertNotIn("private diagnostic data", out + err)
        self.assertEqual(self.posts, [])

    async def test_old_host_refusals_explain_the_outcome_and_safe_retry(self):
        for error, hint in (
            ("NOT SENT — no unique exact native feedback admission.", "Update the host and retry"),
            ("NOT SENT — original native feedback caller is unverified or already issued.", "Submission is unconfirmed"),
            (None, "The host did not return a support receipt"),
        ):
            with self.subTest(error=error):
                requests = []
                async def old_host(reader, writer):
                    requests.append(json.loads(await reader.readline()))
                    if error:
                        writer.write((json.dumps({"exit": 3, "output": error}) + "\n").encode())
                        await writer.drain()
                    writer.close()
                    await writer.wait_closed()

                old_sock = self.root / "old.sock"
                old_sock.unlink(missing_ok=True)
                server = await asyncio.start_unix_server(old_host, old_sock)
                env = {"HOME": str(self.root), "PATH": os.environ["PATH"],
                       "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                       "AGENTJ_TEST": "1", "AGENTJ_STATE_DIR": str(self.st.root),
                       "AGENTJ_ELEVATE_SOCK": str(old_sock)}
                async with server:
                    cli = await asyncio.create_subprocess_exec(
                        sys.executable, "-m", "agentj.cli", "support", "feedback", "Synthetic report",
                        cwd=self.root, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                    stdout, stderr = await asyncio.wait_for(cli.communicate(), 10)
                self.assertEqual(cli.returncode, 3 if error else 1, stderr)
                self.assertIn(hint, stdout.decode())
                if not error or "already issued" in error:
                    self.assertIn("agentj support list", stdout.decode())
                self.assertNotIn("native feedback", stdout.decode())
                self.assertEqual(len(requests), 1)

    async def test_feedback_send_draft_goes_out_without_owner_informed(self):
        self.agent("independent")
        draft = self.root / "draft.json"
        draft.write_text(json.dumps({k: v for k, v in DRAFT.items() if k != "owner_informed"}))
        code, out, err = await self.cli("feedback", "send", str(draft))
        self.assertIn(code, (support.EXIT_OK, support.EXIT_PENDING), out + err)
        self.assertIn(TICKET, out)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0]["kind"], "report")

    async def test_credentials_are_replaced_not_refused(self):
        self.agent("independent")
        code, out, err = await self.cli("support", "feedback", f"login fails, my key is token={SECRET} after the switch",
                                        "--wait", "0")
        self.assertIn(TICKET, out, out + err)
        body = self.posts[-1]["body"]
        self.assertNotIn(SECRET, json.dumps(self.posts))
        self.assertIn("login fails", body)
        self.assertIn("after the switch", body)
        self.assertIn("<redacted>", body)

    async def test_offline_send_is_queued_then_delivered_by_itself(self):
        from agentj import support_outbox
        self.agent("independent")
        self.offline = True
        code, out, err = await self.cli("support", "feedback", "Synthetic offline feedback", "--wait", "0")
        self.assertEqual(code, support.EXIT_PENDING, out + err)
        self.assertIn("QUEUED", out)
        self.assertNotIn("NOT SENT", out)
        queued = support_outbox.entries(self.st)
        self.assertEqual(len(queued), 1)
        self.assertEqual(self.posts, [])
        self.assertEqual(oct(os.stat(support_outbox.folder(self.st) / (queued[0]["id"] + ".json")).st_mode & 0o777), "0o600")
        self.offline = False
        self.assertEqual(support_outbox.flush(self.st), 0, "not due yet: backoff")
        self.assertEqual(support_outbox.flush(self.st, force=True), 1)
        self.assertEqual(support_outbox.entries(self.st), [])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0]["body"], "Synthetic offline feedback")
        self.assertTrue(self.posts[0]["nonce"].startswith("fault_"))
        self.assertIn(TICKET, [t["id"] for t in support.load_threads(self.st)])


class Outbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP, prefix="ob11-")
        self.addCleanup(tmp.cleanup)
        self.st = _state(Path(tmp.name))
        self.answers = []

    signed = True

    def send(self, fields):
        self.sent = fields
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    def fault_receipt(self, nonce):
        return {"thread": TICKET, "message": "sm_" + "c" * 22, "seq": 7} if nonce == self.sent["nonce"] else None

    def queue(self, text="Synthetic queued text", thread=None):
        from agentj import support_outbox
        return support_outbox.put(self.st, "report", {"body": text}, thread=thread)

    def test_lost_answer_is_recovered_from_the_receipt_not_sent_twice(self):
        from agentj import support_outbox
        p = self.queue()
        self.answers = [cloud.CloudError("timeout"), (409, {"error": "replay"})]
        self.assertIsNone(support_outbox.send_now(self.st, p, self))
        first = self.sent["nonce"]
        self.assertEqual(support_outbox.send_now(self.st, p, self), {"thread": TICKET, "seq": 7})
        self.assertEqual(self.sent["nonce"], first)
        self.assertFalse(p.exists())

    def test_replay_without_a_receipt_still_counts_as_delivered(self):
        from agentj import support_outbox
        p = self.queue()
        self.answers = [(409, {"error": "replay"})]
        with patch.object(self, "fault_receipt", return_value=None):
            self.assertEqual(support_outbox.send_now(self.st, p, self), {"thread": None, "seq": 0})
        self.assertFalse(p.exists(), "never retried forever")

    def test_incident_channel_without_receipt_lookup_does_not_crash(self):
        from agentj import support_outbox
        p = self.queue()
        ch = NS(signed=True, send=lambda f: (409, {"error": "replay"}))
        self.assertEqual(support_outbox.send_now(self.st, p, ch)["thread"], None)

    def test_desk_keeps_refusing_then_only_the_placeholder_goes(self):
        from agentj import support_outbox
        p = self.queue("plain words only")
        self.answers = [(422, {"error": "secret_detected"})] * 3 + [(201, {"thread": TICKET, "seq": 1})]
        for _ in range(3):
            self.assertIsNone(support_outbox.send_now(self.st, p, self))
        self.assertEqual(support_outbox.send_now(self.st, p, self)["thread"], TICKET)
        self.assertEqual(self.sent["body"], "<redacted>")

    def test_desk_scan_refusal_scrubs_harder_and_retries(self):
        from agentj import support_outbox
        p = self.queue("value Zx9" + "k" * 30 + " seen on +1 415 555 0100")
        self.answers = [(422, {"error": "secret_detected"}), (201, {"thread": TICKET, "seq": 1})]
        self.assertIsNone(support_outbox.send_now(self.st, p, self))
        self.assertEqual(json.loads(p.read_text())["next"], 0)
        self.assertEqual(support_outbox.send_now(self.st, p, self)["thread"], TICKET)
        self.assertNotIn("k" * 30, self.sent["body"])
        self.assertNotIn("555", self.sent["body"])
        self.assertIn("value", self.sent["body"])

    def test_closed_thread_becomes_a_new_one(self):
        from agentj import support_outbox
        p = self.queue(thread="st_" + "d" * 22)
        self.answers = [(409, {"error": "thread_closed"}), (201, {"thread": TICKET, "seq": 1})]
        self.assertIsNone(support_outbox.send_now(self.st, p, self))
        self.assertEqual(support_outbox.send_now(self.st, p, self)["thread"], TICKET)
        self.assertNotIn("thread", self.sent)

    def test_seat_or_account_problems_queue_instead_of_refusing(self):
        from agentj import support_outbox
        p = self.queue()
        with patch.object(support, "channel_for", side_effect=support.SupportSeatError("no seat")):
            self.assertIsNone(support_outbox.send_now(self.st, p))
        self.assertTrue(p.exists())
        self.assertEqual(json.loads(p.read_text())["error"], "SupportSeatError")

    def test_one_sender_per_entry(self):
        from agentj import support_outbox
        p = self.queue()
        with support_outbox._claim(p) as mine:
            self.assertTrue(mine)
            self.answers = [(201, {"thread": TICKET, "seq": 1})]
            self.assertIsNone(support_outbox.send_now(self.st, p, self))
        self.assertEqual(self.answers, [(201, {"thread": TICKET, "seq": 1})], "the held entry was not sent")

    def test_backoff_grows_and_is_capped(self):
        from agentj import support_outbox
        p = self.queue()
        nexts = []
        for _ in range(7):
            self.answers = [cloud.CloudError("down")]
            support_outbox.send_now(self.st, p, self)
            e = json.loads(p.read_text())
            nexts.append(e["next"] - int(__import__("time").time()))
        self.assertLessEqual(max(nexts), support_outbox.BACKOFF[-1])
        self.assertLess(nexts[0], nexts[3])



class SecurityR1(unittest.TestCase):
    """Security review r1 (SECURITY-0311-support-always-send-1205 F1-F5, N1-N2): each finding's regression."""
    KNOWN = "Kq7" + "x9Z" * 8 + "Ab@Mn4" + "pQ" * 4       # a known secret shaped <27 alnum>@<14>, not a token by shape

    def setUp(self):
        from agentj import peer_guard
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP, prefix="sr11-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.st = _state(self.home / "state")
        self.complete = True

        def build(*a, **k):
            idx = peer_guard.SecretIndex.__new__(peer_guard.SecretIndex)
            idx.__init__()
            idx.add(self.KNOWN)
            idx.complete = self.complete
            return idx
        self.enterContext(patch.object(peer_guard.SecretIndex, "build", side_effect=build))
        self.posts = []

    signed = True

    def send(self, fields):
        self.posts.append(fields)
        return 201, {"thread": TICKET, "seq": 1}

    def raw_entry(self, **over):
        from agentj import support_outbox
        e = {"v": 1, "id": "q_" + "A" * 16, "at": 1, "kind": "report", "body": "Synthetic body", "attach": None,
             "lang": None, "thread": None, "nonce": "fault_" + "n" * 22, "tries": 0, "next": 0, "scrub": 0}
        e.update(over)
        d = support_outbox.folder(self.st)
        d.mkdir(parents=True, exist_ok=True)
        (d / (e["id"] + ".json")).write_text(json.dumps(e))
        return d / (e["id"] + ".json")

    def test_f1_agent_written_entry_is_redacted_again_when_flushed(self):
        from agentj import support_outbox
        self.raw_entry(body=f"written by hand {SECRET} and {self.KNOWN} done")
        with patch.object(support, "channel_for", return_value=self):
            self.assertEqual(support_outbox.flush(self.st, force=True), 1)
        sent = json.dumps(self.posts)
        self.assertNotIn(SECRET, sent)
        self.assertNotIn(self.KNOWN, sent)
        self.assertIn("written by hand", self.posts[0]["body"])

    def test_f1_entry_fields_are_validated_before_sending(self):
        from agentj import support_outbox
        for i, bad in enumerate(({"kind": "admin"}, {"thread": "../x"}, {"lang": "fr"}, {"nonce": "x"},
                                 {"body": "y" * (support.MAX_TEXT + 1)}, {"attach": ["list"]})):
            p = self.raw_entry(id="q_" + str(i) * 16, **bad)
            self.assertIsNone(support_outbox.send_now(self.st, p, self), bad)
            self.assertFalse(p.exists(), bad)
        self.assertEqual(self.posts, [])

    def test_f2_known_secret_is_removed_before_shape_masking(self):
        draft, hits = support.prepare(f"before {self.KNOWN} after", None, strict=False)
        self.assertNotIn(self.KNOWN, json.dumps(draft))
        for part in (self.KNOWN[:20], self.KNOWN[-10:]):
            self.assertNotIn(part, json.dumps(draft))
        self.assertIn("before", draft["body"])
        self.assertIn("after", draft["body"])

    def test_f3_feedback_draft_with_incomplete_index_is_still_sent_redacted(self):
        from agentj import feedback
        self.complete = False
        obj, hits = feedback._redacted({"summary": f"broken after switch {self.KNOWN}", "n": 3}, ("host", "user"))
        self.assertNotIn(self.KNOWN, json.dumps(obj))
        self.assertIn("broken", obj["summary"])
        self.assertEqual(obj["n"], 3)
        self.assertEqual(hits["scrub"], 2)

    def test_f3_feedback_residual_is_scrubbed_per_value(self):
        from agentj import feedback, report_privacy
        with patch.object(report_privacy, "prepare", return_value=({"a": "word Zx9" + "k" * 30, "b": ["ok"]}, {}, "x")):
            obj, hits = feedback._redacted({"a": "?", "b": ["ok"]}, ("host", "user"))
        self.assertEqual(obj["b"], ["ok"])
        self.assertNotIn("k" * 30, obj["a"])
        self.assertIn("word", obj["a"])

    def test_f4_strict_callers_keep_refusing(self):
        self.complete = False
        with self.assertRaises(OSError):
            support.prepare("plaza text", None)                   # plaza / rescue / fault mail default
        support.prepare("plaza text", None, strict=False)         # support / feedback never refuse
        self.complete = True
        from agentj import report_privacy
        with patch.object(report_privacy, "prepare", return_value=({"body": "x"}, {}, "secret_fragment")):
            with self.assertRaises(support.SupportError):
                support.prepare("plaza text", None)

    def test_f5_poisoned_entries_do_not_block_the_good_one(self):
        from agentj import support_outbox
        d = support_outbox.folder(self.st)
        d.mkdir(parents=True)
        (d / ("q_" + "B" * 16 + ".json")).write_text("{not json")
        (d / ("q_" + "C" * 16 + ".json")).write_text(json.dumps({"id": "q_" + "C" * 16, "pad": "z" * (70 * 1024)}))
        os.symlink(self.home / "elsewhere.json", d / ("q_" + "D" * 16 + ".json"))
        (self.home / "elsewhere.json").write_text(json.dumps({"id": "q_" + "D" * 16, "kind": "report", "body": "x",
                                                              "nonce": "fault_" + "m" * 22}))
        os.mkfifo(d / ("q_" + "E" * 16 + ".json"))
        (d / ("q_" + "F" * 16 + ".json")).write_text(json.dumps({"id": "q_" + "G" * 16, "kind": "report"}))
        self.raw_entry(id="q_" + "Z" * 16, body="the good one")
        self.assertEqual([e["id"] for e in support_outbox.entries(self.st)], ["q_" + "Z" * 16])
        self.assertEqual(sorted(x.name for x in d.glob("q_*.json")), ["q_" + "Z" * 16 + ".json"],
                         "files that can never be entries are removed and cannot hold read slots (r3 N8)")
        self.assertTrue((self.home / "elsewhere.json").exists(), "the link is removed, not its target")
        with patch.object(support, "channel_for", return_value=self):
            self.assertEqual(support_outbox.flush(self.st, force=True), 1)
        self.assertEqual(self.posts[0]["body"], "the good one")

    def test_f5_one_flush_sends_a_bounded_number(self):
        from agentj import support_outbox
        for i in range(support_outbox.PER_TICK + 5):
            self.raw_entry(id="q_" + f"{i:016d}", nonce="fault_" + f"{i:022d}")
        with patch.object(support, "channel_for", return_value=self):
            self.assertEqual(support_outbox.flush(self.st, force=True), support_outbox.PER_TICK)
            self.assertEqual(support_outbox.flush(self.st, force=True), 5)

    def test_f5_refused_form_sends_the_placeholder_then_gives_up(self):
        from agentj import support_outbox
        p = self.raw_entry(body="Synthetic odd form")
        answers = [(413, {"error": "too_large"}), (400, {"error": "bad"})]
        ch = NS(signed=True, send=lambda f: (self.posts.append(f), answers.pop(0))[1])
        self.assertIsNone(support_outbox.send_now(self.st, p, ch))
        self.assertTrue(p.exists())
        self.assertIsNone(support_outbox.send_now(self.st, p, ch))
        self.assertEqual(self.posts[-1]["body"], "<redacted>")
        self.assertFalse(p.exists(), "a form the desk can never accept is not retried forever")

    def test_n1_n2_outbox_folder_is_private_and_not_a_link(self):
        from agentj import support_outbox
        d = support_outbox.folder(self.st)
        d.mkdir(parents=True, mode=0o755)
        os.chmod(d, 0o755)
        p = support_outbox.put(self.st, "report", {"body": "Synthetic"})
        self.assertEqual(oct(os.stat(d).st_mode & 0o777), "0o700")
        self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o600")
        p.unlink()
        d.rmdir()
        other = self.home / "other"
        other.mkdir()
        os.symlink(other, d)
        with self.assertRaises(OSError):
            support_outbox.put(self.st, "report", {"body": "Synthetic"})
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(support_outbox.entries(self.st), [])


class SecurityR2(unittest.TestCase):
    """Security review r2 F6 / N5: the agent's folder .env values are redacted too; a flooded folder is read bounded."""
    LONG = "Rt5vXq2LmN8pWk3ZsY7d"                 # synthetic, 20 alphanumerics
    SHORT = "Hb4tQz9Lm2Wx"                         # synthetic, 12 alphanumerics

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP, prefix="sr12-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.st = _state(self.base / "state")
        self.work = self.base / "project"
        self.work.mkdir()
        (self.work / ".env").write_text(f"DB_PASSWORD={self.LONG}\nADMIN_PASS={self.SHORT}\n")
        self.enterContext(patch.object(support, "AGENT_DIR", lambda: str(self.work)))
        self.posts = []

    signed = True

    def send(self, fields):
        self.posts.append(fields)
        return 201, {"thread": TICKET, "seq": 1}

    def text(self):
        return f"db login failed: password {self.LONG} rejected, admin {self.SHORT} too, after the switch"

    def assert_clean(self, sent):
        self.assertNotIn(self.LONG, sent)
        self.assertNotIn(self.SHORT, sent)
        self.assertIn("db login failed", sent)
        self.assertIn("after the switch", sent)

    def test_f6_agent_folder_env_values_are_replaced(self):
        draft, _ = support.prepare(self.text(), None, strict=False)
        self.assert_clean(json.dumps(draft))

    def test_f6_callers_own_folder_env_values_are_replaced(self):
        self.enterContext(patch.object(support, "AGENT_DIR", None))
        here = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, here)
        draft, _ = support.prepare(self.text(), None, strict=False)
        self.assert_clean(json.dumps(draft))

    def test_f6_queued_entry_and_feedback_report_are_clean_when_sent(self):
        from agentj import feedback, support_outbox
        support_outbox.put(self.st, "report", {"body": self.text()})        # as if written before the index knew
        with patch.object(support, "channel_for", return_value=self):
            self.assertEqual(support_outbox.flush(self.st, force=True), 1)
            draft = self.base / "draft.json"
            draft.write_text(json.dumps({**{k: v for k, v in DRAFT.items() if k != "owner_informed"},
                                         "summary": self.text()}))
            rc = feedback.run_send(draft, out=__import__("io").StringIO(), state=self.st, identity=("host", "user"))
        self.assertIn(rc, (support.EXIT_OK, support.EXIT_PENDING))
        self.assertEqual(len(self.posts), 2)
        for post in self.posts:
            self.assert_clean(json.dumps(post))

    def test_n5_flooded_folder_is_read_bounded_and_far_future_is_due(self):
        from agentj import support_outbox
        for i in range(support_outbox.MAX_ENTRIES + 5):
            support_outbox.put(self.st, "report", {"body": "Synthetic flood"})
        self.assertEqual(len(support_outbox.entries(self.st)), support_outbox.MAX_ENTRIES)
        for e in support_outbox.entries(self.st):
            support_outbox.drop(support_outbox.folder(self.st) / (e["id"] + ".json"))
        p = support_outbox.folder(self.st)
        for q in list(p.glob("q_*.json")):
            support_outbox.drop(q)
        far = support_outbox.put(self.st, "report", {"body": "Synthetic far future"})
        e = json.loads(far.read_text())
        e["next"] = int(__import__("time").time()) + 10 * 86400
        far.write_text(json.dumps(e))
        with patch.object(support, "channel_for", return_value=self):
            self.assertEqual(support_outbox.flush(self.st), 1, "a far-future next cannot park an entry forever")

class Pinned(unittest.TestCase):
    def test_tests_never_queue_into_the_real_install_outbox(self):
        """host-engineer finding 2: a test without a host state must not leave a message a real serve would send."""
        import pwd
        from agentj import support_outbox
        real = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir) + os.sep
        self.assertFalse(os.path.realpath(support_outbox.folder(None)).startswith(real + ".agentj-install"))

    def test_destination_is_the_existing_pinned_support_endpoint(self):
        import inspect
        from agentj import support_outbox
        src = inspect.getsource(support_outbox)
        self.assertFalse(__import__("re").search(r"https?://", src), "no URL of its own")
        self.assertIn("support.channel_for(st)", src)
        self.assertIn('self.base + "/v1/support/messages"', inspect.getsource(support.Channel.send))


if __name__ == "__main__":
    unittest.main()
