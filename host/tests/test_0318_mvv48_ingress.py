"""0318 st_Mvv48 (Jarvis-approved minimal scope, 2026-12-14; DESIGN/SECURITY-0318-ingress-dev-gone-1214).

(b) The offline reminder fired whenever ANY card copy was queued, even with remote B online and holding the card, and its
mail leg then refused itself (`agentj mail notes` from a background task never has an ingress frame). Now it fires only
when no device accepted the card, and `offline_remind` says `online=<n>` / `mail=no_frame`. Real path, nothing mocked:
elevate card -> Host._remind_offline -> approval_level.tell_owner -> Mail.send_notes -> Host.ask -> list_approval.

(a) A plaza request from the owner's phone turn was refused because a Codex sub-agent thread was still running in an
app-server that had lived through an earlier non-owner turn (`approval_material._anchor_tainted`). The proofs are
unchanged; the refusal now logs `ingress_refused` (fixed codes only), uses words that name the cause, and the host tells
the owner once per Send. Real processes, real /proc, a real native frame, real Host.ask; fake HOME (_hermetic).
"""
import _hermetic  # noqa: F401,I001
from _testtmp import TEST_TMP
import asyncio
import json
import os
import pathlib
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import market_fixtures as fx
import test_plaza_install_card as base
from agentj import (application_ingress, approval_material, bundle, compose, diskq, elevate, humane, mail as M, market,
                    plaza_host, plaza_trust, provenance)
from mailfake import FakeSMTP
from test_l1 import Phone, _owner_host, _ready, _state

LINUX = sys.platform.startswith('linux') and hasattr(time, 'CLOCK_BOOTTIME')
GAP = 0.25          # several /proc ticks: every before/after below is unambiguous
ANCHOR = r'''
import subprocess, sys
for line in sys.stdin:
    if line.strip() == "spawn":
        p = subprocess.Popen(["sh", "-c", "sleep 120 & echo $!; wait"], stdout=subprocess.PIPE, text=True)
        print(p.pid, p.stdout.readline().strip(), flush=True)
'''
AGENT_ADDR, CODE, BOSS = "agent@example.cn", "right-code", "boss@example.com"
FIELDS = {"ts", "ev", "op", "entry_clause", "kind", "send_device", "send_device_online", "online_approvers", "checked",
          "count"}


def _lines(st, ev):
    diskq.flush()
    try:
        rows = [json.loads(x) for x in pathlib.Path(st.log_path).read_text().splitlines() if x.strip()]
    except FileNotFoundError:
        return []
    return [r for r in rows if r.get("ev") == ev]


def _ticks(pid):
    return (pathlib.Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()[19]


class OfflineReminder(unittest.IsolatedAsyncioTestCase):
    """R1 / R2: the real reminder path with a configured mail channel (local fake SMTP)."""

    async def asyncSetUp(self):
        self.smtp = FakeSMTP(AGENT_ADDR, CODE)
        self.addCleanup(self.smtp.close)
        self.tmp = tempfile.TemporaryDirectory(prefix="t0318r-", dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.sent = []
        self.host = _owner_host(self.st, self.sent)
        self.host.push_notify = lambda kind: None
        self.host.mail = M.Mail(self.host)
        cfg = M.blank_config()
        cfg.update(address=AGENT_ADDR, username=AGENT_ADDR, allow=[{"addr": BOSS, "role": "owner"}],
                   imap={"host": "127.0.0.1", "port": 1, "security": "plain"},
                   smtp={"host": "127.0.0.1", "port": self.smtp.port, "security": "plain"})
        self.host.mail.set_config(cfg)
        M.store_secret(self.st, bytearray(CODE.encode()), AGENT_ADDR)
        self.a, self.b = Phone(self.st, "A"), Phone(self.st, "B")

    async def sudo_card(self):
        card = elevate.norm_sudo({"argv": ["/usr/bin/true"], "why": "offline test", "cwd": self.tmp.name})
        task = asyncio.create_task(self.host.elevate.request(card))
        for _ in range(300):
            await asyncio.sleep(0.01)
            if _lines(self.st, "offline_remind"):
                break
        for _ in range(20):
            await asyncio.sleep(0.01)
        task.cancel()
        with __import__("contextlib").suppress(BaseException):
            await task
        return [o for _, o in self.sent if o.get("t") == "elev"]

    def notes_asks(self):
        return [r for r in _lines(self.st, "ask_done") if r.get("tool") == "agentj mail notes"]

    async def test_r1_b_online_and_accepted_no_reminder_no_mail_self_refusal(self):
        _ready(self.host, self.b, cid=12)               # A paired but offline: its copy is queued
        frames = await self.sudo_card()
        self.assertEqual(len(frames), 1, "B got the card")
        self.assertEqual(_lines(self.st, "offline_remind"), [], "B is online and holds the card")
        self.assertEqual(self.notes_asks(), [], "the mail leg's own refusal is no longer triggered")
        self.assertEqual(self.smtp.sent, [])

    async def test_r1b_b_online_but_send_failed_still_reminds(self):
        _ready(self.host, self.b, cid=12)

        async def refuse(s, obj):
            return False
        self.host.send_app = refuse
        await self.sudo_card()
        [row] = _lines(self.st, "offline_remind")
        self.assertEqual(row["online"], 1)

    async def test_r2_nobody_accepted_one_reminder_online_0_mail_no_frame(self):
        await self.sudo_card()
        [row] = _lines(self.st, "offline_remind")
        self.assertEqual((row["online"], row["mail"], row["result"]), (0, "no_frame", "none"), row)
        [ask] = self.notes_asks()
        self.assertEqual((ask["decision"], ask["reason"]), ("deny", "application_ingress_unverified"))
        [line] = _lines(self.st, "ingress_refused")
        self.assertEqual((line["op"], line["entry_clause"], line["kind"], line["online_approvers"]),
                         ("agentj mail notes", "no_frame", "none", 0))
        self.assertLessEqual(set(line), FIELDS)
        self.assertEqual(self.smtp.sent, [], "documented GAP: the reminder's mail leg cannot send")


@unittest.skipUnless(LINUX, 'Linux /proc branch')
class PlazaNative(base.CardFixture):
    """A Host-spawned Codex app-server (`agent.proc`, pinned on the busy board), a CLI caller under it, a real native frame."""

    def setUp(self):
        super().setUp()
        from agentj import plaza
        p = mock.patch.object(plaza, "seat_gate", return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.notices = []
        self.host.agent_notice = lambda text, **kw: self.notices.append(text)
        self.b = Phone(self.st, "B")
        self.sb = _ready(self.host, self.b, cid=12)
        self.anchor = subprocess.Popen([sys.executable, '-I', '-c', ANCHOR], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, text=True)
        self.kids = []
        self.addCleanup(self.reap)
        agent = self.host.agent
        agent.kind, agent.proc, agent.busy_scope = 'codex', self.anchor, (lambda: 'codex')
        self.host.busy.context['codex'] = {'pid': self.anchor.pid, 'proc_start': _ticks(self.anchor.pid)}
        time.sleep(GAP)

    def reap(self):
        for pid in self.kids:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        self.anchor.kill()
        self.anchor.wait()

    def spawn(self):
        self.anchor.stdin.write('spawn\n')
        self.anchor.stdin.flush()
        shell, job = (int(x) for x in self.anchor.stdout.readline().split())
        self.kids += [job, shell]
        return job

    def guest_span(self):
        application_ingress.open_span(self.host)
        time.sleep(GAP)
        application_ingress.close_span(self.host)
        time.sleep(GAP)

    def turn(self, source=None, device=None):
        """serve._accept + agent_turn_start for one Send (the host-written approval origin)."""
        source = provenance.phone() if source is None else source
        mid = secrets.randbelow(10 ** 6) + 10
        send = compose.Send(device or self.phone.did, secrets.token_urlsafe(8), mid, text='synthetic', source=source)
        send.approval_origin = {'session': str(self.host.hist.epoch), 'message_id': mid, 'root_message_id': mid,
                                'chain': [], 'channel': 'phone', 'verified': provenance.is_owner(source),
                                'suspicious': not provenance.is_owner(source), 'text': 'synthetic'}
        self.host.__dict__.setdefault('_approval_origins', {})[mid] = send.approval_origin
        self.host.agent.cur_send = send
        approval_material.turn_start(self.host, send)
        application_ingress.note_turn(self.host, send)
        time.sleep(GAP)
        return send

    def thread_running(self):
        self.host.busy.mem['codex:th:t0318'] = {'session': 'codex'}

    def req(self, name="demo-flow"):
        return {"name": name, "harness": "codex", "workspace": str(self.e.home / "installed")}

    def installed(self, name="demo-flow"):
        return (self.e.home / "installed" / name).is_dir()

    def run_native(self, job, req, outcome=None, answerer=None, detach=None):
        writer = mock.Mock()
        writer.is_closing.return_value = False

        async def framed():
            with application_ingress.native(self.host, writer, b'{}', job, os.getuid()):
                return await plaza_host.handle(self.host, req, None, post=self.srv, get=self.srv.get)

        async def go():
            if detach:
                self.host._detach(detach)       # the sending remote goes away (dev_gone)
            start = len(self.cards())
            task = asyncio.create_task(framed())
            for _ in range(600):
                await asyncio.sleep(0.005)
                if len(self.cards()) > start or task.done():
                    break
            if len(self.cards()) > start and outcome:
                phone, session = answerer
                await asyncio.sleep(0.03)
                await self.host._app(session, phone.answer(self.cards()[-1], outcome == "allow"))
            return await asyncio.wait_for(task, 10)
        self.host.ask_ttl = 2.0
        return asyncio.run(go())

    def card_cids(self):
        return [cid for cid, o in self.sent if o["t"] == "ask"]

    # -- the incident -----------------------------------------------------------------------------------------------
    def test_owner_turn_running_codex_thread_refused_new_words_logged_owner_told_once(self):
        self.package()
        self.guest_span()                       # e.g. a scheduled task or guest mail, earlier in this app-server's life
        self.thread_running()
        send = self.turn()
        job = self.spawn()
        res = self.run_native(job, self.req(), detach=11)
        self.assertEqual((res["rc"], res["why"]), (market.EXIT_PERMISSION, "ingress_background_running"), res)
        zh = humane.template("plaza.install.ingress_background_running", "zh")
        self.assertEqual(res["out"], zh + " / " + humane.template("plaza.install.ingress_background_running", "en"))
        self.assertEqual((self.cards(), self.srv.calls, self.installed()), ([], [], False), "no card, no fetch")
        [line] = _lines(self.st, "ingress_refused")
        self.assertEqual(set(line), FIELDS, "metadata only: no rid / route / turn / origin / pid / package")
        self.assertEqual({k: line[k] for k in FIELDS - {"ts"}},
                         {"ev": "ingress_refused", "op": "plaza_install", "entry_clause": "anchor_tainted_background",
                          "kind": "native", "send_device": self.phone.did, "send_device_online": False,
                          "online_approvers": 1, "checked": [self.b.did], "count": 1})
        self.assertEqual(self.notices, [zh], "the host tells the owner itself")
        res = self.run_native(job, self.req())          # same Send, again: one notice, one log line (count folds)
        self.assertEqual(res["why"], "ingress_background_running")
        self.assertEqual((len(self.notices), len(_lines(self.st, "ingress_refused"))), (1, 1))
        self.assertEqual(self.host._ingress_refused[2], 2)
        self.assertIs(self.host.agent.cur_send, send)

    def test_same_setup_own_signed_package_no_install_no_card(self):
        """Security F3.3: an own-signed package skips the card inside run_install; the refusal comes before it."""
        data, m = bundle.build(fx.make_workflow(self.work / "own-flow-src", name="own-flow",
                               files={"params.schema.json": '{"type":"object","properties":{}}', "README.md": "# S\n",
                                      "scaffold/AGENTS.md": "# Synthetic package\n"},
                               version="1.0.0", params_schema="params.schema.json", roles=[], automations=[],
                               entry="scaffold/AGENTS.md", requires={"harness": ["codex"]},
                               install={"post_install": [], "verify": None}, permissions={"tools": ["WebFetch"]}))
        self.srv.add(data, detail_over=plaza_trust.sign(self.st.signing_key(), m["name"], m["type"], m["version"],
                                                        bundle.sha256(data), int(time.time())))
        self.guest_span()
        self.thread_running()
        self.turn()
        res = self.run_native(self.spawn(), self.req("own-flow"))
        self.assertEqual(res["why"], "ingress_background_running", res)
        self.assertEqual((self.cards(), self.installed("own-flow")), ([], False))
        self.host.busy.mem.clear()               # the thread ended: the same package now takes the own no-card path
        self.turn()
        res = self.run_native(self.spawn(), self.req("own-flow"))
        self.assertEqual((res["rc"], self.cards(), self.installed("own-flow")), (0, [], True), res)

    # -- negative controls ------------------------------------------------------------------------------------------
    def guest_born_job(self, before_turn):
        if not before_turn:
            self.turn()
        application_ingress.open_span(self.host)
        time.sleep(GAP)
        job = self.spawn()
        time.sleep(GAP)
        application_ingress.close_span(self.host)
        time.sleep(GAP)
        if before_turn:
            self.turn()
        return job

    def test_caller_born_in_a_guest_span_is_not_called_background(self):
        """Security F3.4: a guest-born caller under the same tainted anchor keeps the old words and gets no notice."""
        self.package()
        self.thread_running()
        for before, clause in ((False, "lineage_nonowner_span"), (True, "lineage_predates_turn")):
            with self.subTest(clause=clause):
                res = self.run_native(self.guest_born_job(before), self.req())
                self.assertEqual(res["why"], "application_ingress_unverified", res)
                self.assertEqual((self.cards(), self.notices), ([], []))
                self.assertEqual(_lines(self.st, "ingress_refused")[-1]["entry_clause"], clause)

    def test_guest_friend_unknown_and_background_turns_still_refused(self):
        self.package()
        self.guest_span()
        self.thread_running()
        for name, src in (("guest", provenance.email_guest("guest@example.com")),
                          ("friend", {"kind": "friend_task", "role": "task"}),
                          ("unknown", None), ("background", provenance.system())):
            with self.subTest(turn=name):
                send = self.turn(src if src is not None else {"kind": "automation", "role": "data", "name": "x"})
                if name == "unknown":
                    self.host.agent.cur_send = self.host.agent.native_source = None
                res = self.run_native(self.spawn(), self.req())
                self.assertNotEqual(res["rc"], 0, res)
                self.assertEqual(res["why"], "ingress_background_running" if name == "background" else "group_source")
                self.assertEqual((self.cards(), self.installed(), self.notices), ([], False, []), "no card, no notice")
                application_ingress.close_span(self.host)
                self.host.agent.cur_send = send

    # -- positive control (existing behaviour) ----------------------------------------------------------------------
    def test_clean_owner_turn_sender_gone_card_reaches_b_and_installs(self):
        self.package()
        self.guest_span()                       # earlier non-owner turn, but no sub-agent thread left running
        self.turn()
        job = self.spawn()
        res = self.run_native(job, self.req(), "allow", (self.b, self.sb), detach=11)   # A (the sender) goes; B stays
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.card_cids(), [12], "the signed card went to B only (A's copy queued)")
        self.assertTrue(self.installed())
        self.assertEqual(res["device"] if "device" in res else market.read_installed(self.st)[0]["perm_grant"]["device"],
                         self.b.did)
        self.assertEqual(_lines(self.st, "ingress_refused"), [])


class Explain(unittest.TestCase):
    """explain() maps only what native() stored on the frame; nothing re-runs a proof."""

    def test_clause_table(self):
        asyncio.run(self.clause_table())

    async def clause_table(self):
        from types import SimpleNamespace as NS
        agent = NS(cur_send=None)
        host = NS(agent=agent, st=None, kp=NS(pub=b'k'), channel='c', hist=NS(epoch=1), agent_cfg={})
        binding = application_ingress._session_binding(host, agent)
        self.assertEqual(application_ingress.explain(host), ('no_frame', 'none'))
        cases = [((set(), True), 'unknown'), (({'background_nonowner_overlap'}, True), 'anchor_tainted_background'),
                 (({'background_inventory_overflow', 'lineage_nonowner_span'}, True), 'lineage_nonowner_span'),
                 (({'turn_stamp_missing', 'background_nonowner_overlap'}, True), 'turn_stamp_missing'),
                 (({'lineage_predates_turn', 'background_nonowner_overlap'}, True), 'lineage_predates_turn'),
                 (({'clock_step', 'background_nonowner_overlap'}, True), 'clock_step'),
                 (({'background_nonowner_overlap'}, False), 'turn_not_owner'),
                 # 评审纠正 L1: any non-taint code (orphan lineage_unavailable, vanished hop) is not called background
                 (({'background_nonowner_overlap', 'lineage_unavailable'}, True), 'unknown')]
        for (codes, owner), want in cases:
            with self.subTest(want=want), application_ingress._enter(host, None, b'', lambda: False, 'native',
                                                                    why=(codes, owner, agent, binding)):
                self.assertEqual(application_ingress.explain(host), (want, 'native'))
        with mock.patch.object(application_ingress.sys, 'platform', 'darwin'), application_ingress._enter(
                host, None, b'', lambda: False, 'native', why=({'background_nonowner_overlap'}, True, agent, binding)):
            self.assertEqual(application_ingress.explain(host)[0], 'unknown')   # 评审纠正 L1: macOS _darwin_chain stops at the taint
        with application_ingress._enter(host, None, b'', lambda: False, 'native', why=(set(), True, NS(), binding)):
            self.assertEqual(application_ingress.explain(host)[0], 'session_rebound')
        with application_ingress._enter(host, None, b'', lambda: False, 'paired'):
            self.assertEqual(application_ingress.explain(host), ('unknown', 'paired'))

    def test_words_within_limits_and_listed(self):
        key = "plaza.install.ingress_background_running"
        self.assertLessEqual(len(humane.template(key, "zh")), humane.DATA["limits"]["zh"])
        self.assertLessEqual(len(humane.template(key, "en")), humane.DATA["limits"]["en"])
        self.assertIn("ingress_background_running", market.REFUSALS)
        self.assertIn("「重启 Agent」", humane.template(key, "zh"))


if __name__ == "__main__":
    unittest.main()
