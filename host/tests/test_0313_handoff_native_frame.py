"""0313 handoff native frame: a WeChat / held-channel handoff turn never obtains a verified application-request frame.

ADR-0313-open-wechat-provenance left a GAP (Jarvis 12-07, OPEN): inside a live application-ingress frame,
`AgentJSameOwnerAction`, `agentj mail send` and `agentj google gmail send` are answered without a card for any turn,
the handed WeChat / held-channel turn included. owner_local and task_local are closed to that turn; the remaining
`native` kind rests on `approval_material._direct_scope`. This module drives the REAL chain, no hand-built frame:

  held record → owner's signed transfer card on the paired phone (real Noise wire, real signature check) or the owner's
  own claim → `WeChat.claim` / `ExternalChannels.claim` → `wechat.HandoffSend` → the harness's real queue loop
  (`Agent.run` → `Host.agent_turn_start`) → during that turn a real process the harness anchor starts (through a
  shell hop) connects to the real Agent socket (`Elevator.on_client`, kernel SO_PEERCRED) and asks `mail_send` /
  `google_api gmail_send`; heartbeat goes through the same frame to `AgentJSameOwnerAction`.

What it pins: the frame kind is None (`application_ingress.actor`), `_direct_scope` is None, the host asks are refused
`application_ingress_unverified`, nothing is sent and no card frame reaches the phone. The positive control runs the
same rig for an owner phone turn and gets the `native` frame (so the rig itself can reach it). Why it cannot be
reached (see REPORT-relay-native-frame-0313.md): the HandoffSend carries no host `approval_origin` (`_root` None →
no scope), its turn opens a non-owner span before the turn stamp (every process born in it is guest-born →
`unknown_agent`), a delegated turn records no busy-unit launch reference, and the terminal kind refuses Agent
descendants. Linux /proc branch (developer Linux hosts); synthetic state, HOME, device and addresses only.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from _testtmp import TEST_TMP
from agentj import application_ingress, approval_context, approval_material, approval_review, compose, provenance
from agentj.external_channels import ExternalChannels
from agentj.shared_codex import SharedCodexAgent
from agentj.shared import SharedClaudeAgent
from agentj.wechat import HandoffSend
import test_p501_wechat as p501

LINUX = sys.platform.startswith('linux') and hasattr(time, 'CLOCK_BOOTTIME')
GAP = 0.25          # > several /proc ticks (HZ=100): every before / after below is unambiguous

CLIENT = r'''
import socket, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(60); s.connect(sys.argv[1])
s.sendall(sys.argv[2].encode() + b"\n")
buf = b""
while True:
    try:
        chunk = s.recv(65536)
    except socket.timeout:
        break
    if not chunk:
        break
    buf += chunk
sys.stdout.write(buf.decode())
'''

# The harness stand-in: a long-lived anchor (the Host-owned Codex app-server / the shared Claude session process). On
# request it runs the Agent's command through a shell hop, as a Bash tool call does; the command is a real process that
# connects to the Agent socket.
ANCHOR = r'''
import json, subprocess, sys
client = sys.argv[1]
for line in sys.stdin:
    sock, _, req = line.rstrip("\n").partition(" ")
    p = subprocess.run(["sh", "-c", '"$0" -I -c "$1" "$2" "$3"; :', sys.executable, client, sock, req],
                       capture_output=True, text=True)
    print(json.dumps({"out": p.stdout, "err": p.stderr[-400:]}), flush=True)
'''

MAIL = {'t': 'mail_send', 'to': ['someone@example.com'], 'subject': 'synthetic', 'body': 'synthetic body'}
GMAIL = {'t': 'google_api', 'op': 'gmail_send', 'to': ['someone@example.com'], 'subject': 'synthetic', 'body': 'b'}
MAIL_CFG = {'address': 'me@example.com', 'smtp': {'host': 'smtp.example.com'}}


def _ticks(pid):
    return (Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()[19]


class _Anchor:
    def __init__(self, case):
        self.p = subprocess.Popen([sys.executable, '-I', '-c', ANCHOR, CLIENT], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        case.addCleanup(self.reap)

    @property
    def pid(self):
        return self.p.pid

    def call(self, sock, req):
        self.p.stdin.write(str(sock) + ' ' + json.dumps(req) + '\n')
        self.p.stdin.flush()
        row = json.loads(self.p.stdout.readline())
        lines = [json.loads(x) for x in row['out'].splitlines() if x.strip()]
        return lines[-1] if lines else {'client_error': row['err']}

    def reap(self):
        self.p.kill()
        self.p.wait()
        for f in (self.p.stdin, self.p.stdout):
            f.close()


@unittest.skipUnless(LINUX, 'Linux /proc branch')
class HandoffNativeFrame(unittest.IsolatedAsyncioTestCase):
    """Real Host, real paired phone + Noise wire (the P501 fixture), real WeChat / ExternalChannels claim, real queue
    loop, real Agent socket. Stand-ins: the harness process (a Python anchor), SMTP / Gmail transport, mail settings."""
    pending = p501.Channel.pending
    answer = p501.Channel.answer
    msg = p501.Channel.msg

    async def asyncSetUp(self):
        home = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, {'HOME': home.name})
        env.start()
        self.addCleanup(env.stop)
        if type(provenance.wechat_task('x')) is not provenance.HostDelegated:
            # fix/0313-open-rulings (ruling 9) makes wechat_task() the host-held HostDelegated token; before it lands
            # on this base the handed turn reads `unknown`. Pin the ruling-9 shape so the chain below always runs the
            # delegated turn the GAP is about (a no-op once ruling 9 is merged).
            ruling9 = mock.patch.object(provenance, 'wechat_task',
                                        lambda rid: provenance.HostDelegated(kind='wechat_task', role='task'))
            ruling9.start()
            self.addCleanup(ruling9.stop)
        await p501.Channel.asyncSetUp(self)
        del self.h.hist_add                              # the real history: real pages for the handed and owner turns
        await self.h.elevate.start()                     # the real Agent socket (perm_dir/elevate.sock, SO_PEERCRED)
        self.sock = self.h.elevate.sock_path
        self.anchor = _Anchor(self)
        self.seen, self.asked, self.smtp, self.gmail = [], [], [], []
        cs = self.h.elevate.contacts
        real_send = cs.agent_send

        async def spy_send(req, peer=None):
            self.seen.append(self.frame(peer))
            return await real_send(req, peer)
        cs.agent_send = spy_send
        cs.mail_state = lambda: (dict(MAIL_CFG), 'synthetic', None)
        cs.smtp_send = lambda cfg, pw, msg, to: (self.smtp.append(list(to)) or ([], 'synthetic-id'))
        real_ask = self.h.ask

        async def spy_ask(tool, inp, *args, **kw):
            res = await real_ask(tool, inp, *args, **kw)
            self.asked.append((tool, (res or {}).get('behavior'), (res or {}).get('reason')))
            return res
        self.h.ask = spy_ask
        time.sleep(GAP)

    async def asyncTearDown(self):
        server = getattr(self.h.elevate, 'server', None)
        if server is not None:
            server.close()
        await p501.Channel.asyncTearDown(self)

    def frame(self, peer):
        """What the host holds for this caller inside the live request: frame kind, the strict scope and its reason."""
        probe = []
        token = approval_material._SECRET_PROBE.set(probe)
        try:
            scope = approval_material._direct_scope(self.h, peer)
        finally:
            approval_material._SECRET_PROBE.reset(token)
        return {'actor': application_ingress.actor(self.h), 'scope': scope and scope.get('kind'),
                'why': probe[0] if probe else None, 'peer_is_anchor_descendant': peer != self.anchor.pid}

    # ---- harnesses ------------------------------------------------------------------------------------------------
    def codex(self):
        test = self

        class Probe(SharedCodexAgent):
            async def _identity_refresh(self):
                return None

            async def turn(inner, text):
                try:
                    await test.during_turn(inner)
                except BaseException as e:            # surface rig errors instead of the adapter's fail notice
                    if not test.turns.done():
                        test.turns.set_exception(e)
                    raise

        cfg = {**(self.h.agent_cfg or {}), 'kind': 'codex', 'session_mode': 'shared', 'fence': False}
        agent = Probe(self.h, cfg)
        agent.proc = self.anchor.p                       # the Host-owned app-server, pinned on the real busy board
        self.h.busy.context['shared-codex'] = {'pid': self.anchor.pid, 'proc_start': _ticks(self.anchor.pid)}
        self.h.agent = agent
        return agent

    async def run_queue(self, agent, submit):
        self.turns = asyncio.get_running_loop().create_future()
        loop = asyncio.create_task(agent.run())
        try:
            await submit()
            return await asyncio.wait_for(self.turns, 60)
        finally:
            loop.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await loop

    async def during_turn(self, agent):
        """Inside the running turn: the Agent runs `agentj mail send` and `agentj google gmail send` (real processes)."""
        send = agent.cur_send
        await asyncio.sleep(GAP)
        with mock.patch('agentj.google_api.ready', return_value=True), \
                mock.patch('agentj.google_api.run', side_effect=lambda *a, **k: self.gmail.append(1) or {'ok': True}):
            mail = await asyncio.to_thread(self.anchor.call, self.sock, MAIL)
            gmail = await asyncio.to_thread(self.anchor.call, self.sock, GMAIL)
        self.turns.set_result({'send': send, 'mail': mail, 'gmail': gmail, 'dispatch_turn': self.h._dispatch_turn(),
                               'stamp': self.h.__dict__.get('_turn_started', (None,))[0] is send,
                               'span_open': bool(spans := self.h.__dict__.get('_nonowner_spans')) and spans[-1][1] is None})

    def assert_refused(self, got, how):
        send = got['send']
        self.assertIs(type(send), HandoffSend, how)
        self.assertEqual(provenance.normalize(send.source), {'kind': 'wechat_task', 'role': 'task'}, how)
        self.assertTrue(provenance.delegated_turn(SimpleNamespace(cur_send=send)), how)
        self.assertFalse(provenance.owner_intent(send.source, send), how)
        self.assertTrue(got['stamp'], how + ': the real queue loop stamped this turn')
        # behaviour first: no application frame, the host asks refused, nothing sent, no card
        self.assertEqual(len(self.seen), 1, how)
        frame = self.seen[0]
        self.assertTrue(frame['peer_is_anchor_descendant'], how)
        self.assertEqual((frame['actor'], frame['scope']), (None, None), how + ': no application frame, no scope')
        # vr-card-precheck-0313: Gmail send is refused before it reaches Host.ask (no card a refusal follows)
        self.assertEqual([a for a in self.asked if a[0] in ('agentj mail send', 'agentj google gmail send')],
                         [('agentj mail send', 'deny', 'application_ingress_unverified')], how)
        self.assertEqual(got['mail'].get('why'), 'denied', how)
        self.assertEqual((got['gmail'].get('ok'), got['gmail'].get('why')), (False, 'application_ingress_unverified'), how)
        self.assertEqual((self.smtp, self.gmail), ([], []), how + ': nothing sent')
        self.assertFalse([o for _, o in self.sent if isinstance(o, dict) and o.get('t') == 'ask'
                          and o.get('id') != getattr(self, 'card_id', None)], how + ': no card besides the transfer card')
        self.assertEqual(self.h.asks, {}, how)
        # the two independent barriers (mutation runs in REPORT-relay-native-frame-0313: either alone keeps the refusal,
        # both removed → `native` frame and both sends allowed without a card)
        self.assertIsNone(getattr(send, 'approval_origin', None), how + ': a handoff carries no host approval origin')
        self.assertTrue(got['span_open'], how + ': the handed turn opened a non-owner span')
        # the `unit` scope: a delegated turn's `agentj busy run` records no launch reference (Host._peer_launch_note)
        self.assertFalse(got['dispatch_turn'], how + ': no busy-unit launch reference from this turn')

    # ---- the handoff chains ---------------------------------------------------------------------------------------
    async def test_wechat_signed_transfer_card_turn_gets_no_native_frame(self):
        """WeChat ClawBot held record → the owner signs the transfer card on the paired phone → the handed turn."""
        agent = self.codex()
        r = await self.pending()
        card = self.c.cards[r['id']]
        self.card_id = card.rid

        async def submit():
            await self.answer(card)                      # real Noise wire, real signature, real claim(approved=True)
        got = await self.run_queue(agent, submit)
        self.assertEqual(r['state'], 'claimed')
        self.assert_refused(got, 'wechat signed card')

    async def test_wechat_owner_claim_turn_gets_no_native_frame(self):
        """The owner's own WeChat says 「转交」 (owner_intent source): `claim(source=wechat_owner)` → the handed turn."""
        agent = self.codex()
        r = await self.pending()
        self.card_id = self.c.cards[r['id']].rid

        async def submit():
            self.assertTrue((await self.c.claim(r['id'], source=provenance.wechat_owner()))['ok'])
        self.assert_refused(await self.run_queue(agent, submit), 'wechat owner claim')

    async def held(self, via, admission):
        """Held channels (ExternalChannels: mail / Telegram) share HandoffSend; the owner's phone claims the record."""
        from agentj import mail as mail_mod, telegram
        tg = {'owner_id': 1, 'key_env': 'FIXTURE', 'generation': 'one'}
        mcfg = {'enabled': True, 'generation': 'g1', 'allow': [{'addr': 'me@example.com', 'role': 'owner'}]}
        ext = ExternalChannels(self.h, model=mock.AsyncMock())
        self.h.external_channels = ext
        self.addCleanup(ext.store.close)
        record = ext.store.put('held-' + via, [], 'synthetic held request')
        record.update(source=via, state='pending', admission=admission)
        ext.store.save()
        agent = self.codex()
        self.card_id = None

        async def submit():
            self.assertTrue((await ext.claim(record['id'], source=provenance.phone()))['ok'])
        # the channel's admission stays configured for the whole turn (HandoffSend.wait_ready re-checks it)
        with mock.patch.object(telegram, 'configuration', return_value=tg), \
                mock.patch.object(mail_mod, 'read_config', return_value=mcfg):
            got = await self.run_queue(agent, submit)
        ext.closed = True
        self.assertEqual(got['send'].by, {'mail': 'Email', 'telegram': 'Telegram'}[via])
        self.assert_refused(got, via)

    async def test_held_telegram_transfer_gets_no_native_frame(self):
        await self.held('telegram', {'owner_id': 1, 'key_env': 'FIXTURE', 'generation': 'one'})

    async def test_held_mail_transfer_gets_no_native_frame(self):
        await self.held('mail', {'generation': 'g1', 'addr': 'me@example.com'})

    async def test_shared_claude_session_handoff_turn_gets_no_native_frame(self):
        """Shared Claude session (anchor = the session pid, phone_turn as SharedClaudeAgent.turn sets it after the
        envelope attestation): the handed turn starts through the real Host.agent_turn_start."""
        cfg = {**(self.h.agent_cfg or {}), 'kind': 'claude', 'session_mode': 'shared', 'fence': False}
        native = SharedClaudeAgent(self.h, cfg)
        native.session = {'sessionId': 'h0313', 'pid': self.anchor.pid, 'procStart': _ticks(self.anchor.pid)}
        self.h.agent = native
        r = await self.pending()
        self.card_id = self.c.cards[r['id']].rid
        with mock.patch.object(native, 'submit', side_effect=native.q.put_nowait):
            self.assertTrue((await self.c.claim(r['id'], source=provenance.wechat_owner()))['ok'])
        send = native.q.get_nowait()
        native.cur_send = send
        native.phone_turn = native.phone_seen = True
        self.h.agent_turn_start(send.text, send)
        self.turns = asyncio.get_running_loop().create_future()
        await self.during_turn(native)
        got = await self.turns
        self.h.agent_turn_end()
        self.assert_refused(got, 'shared claude')

    # ---- positive control: the same rig reaches the native frame for the owner's own turn ---------------------------
    async def test_control_owner_phone_turn_reaches_the_native_frame(self):
        agent = self.codex()
        turn = self.h.hist_add({'k': 'phone', 'dev': self.s.device, 'name': '手机', 'text': 'synthetic owner request'},
                               '', 'open')
        send = compose.Send(self.s.device, secrets.token_urlsafe(8), turn['id'], text='synthetic owner request',
                            by='手机', source=provenance.phone())
        send.approval_origin = approval_context.remember(self.h, turn, provenance.phone())
        send.approval_origin = approval_review.remember(self.h, turn, provenance.phone())

        async def submit():
            agent.submit(send)
        from agentj import mail as mail_mod                 # the configured mailbox is unchanged after the allow
        with mock.patch.object(mail_mod, 'read_config', return_value=dict(MAIL_CFG)):
            got = await self.run_queue(agent, submit)
        self.assertFalse(got['span_open'])
        frame = self.seen[0]
        self.assertEqual((frame['actor'], frame['scope']), ('native', 'agent'), frame)
        self.assertEqual(got['mail'].get('ok'), True, got['mail'])
        self.assertEqual(self.smtp, [['someone@example.com']])
        self.assertIn(('agentj mail send', 'allow', None), self.asked)


if __name__ == '__main__':
    unittest.main()
