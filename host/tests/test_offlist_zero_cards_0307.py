"""0.30.7 ADR-0307-offlist gate: an off-list action never opens a card, from any source, through any adapter.

Chairman 11-08 / 11-10: 「只有符合白名单的才弹窗，不在白名单里一律不弹窗」; 「自己的 Automation、自己的心跳怎么叫未知来源呢」.
Matrix: common off-list commands × every turn source the host injects × every entry an adapter uses
(Claude permission connection, Codex native approval, the harness-flagged Host.ask used by OpenCode / ACP / shared
sessions, and the unflagged Host.ask used by owner channels / shared risk / Codex forms). Assert zero cards and, since
0.33.0 zero-intercept (chairman 2026-12-21), that every ordinary call is passed on and audited "harness" with its source
type. Typed source labels are never `unknown` for host-injected turns. Real Host + real list_approval; synthetic state,
HOME and device only.
"""
import _hermetic
from _testtmp import TEST_TMP
import asyncio
import contextlib
import unittest
from unittest import mock

from agentj import approval_offlist, approval_review, approvals, compose, elevate, provenance
from agentj.same_owner import ForwardSend
import test_heartbeat_readonly_cards_0306 as base

OFF_LIST_READS = ('agentj card todo due', 'agentj card list', 'agentj status', 'ls -la', 'git status', 'pwd',
                  'cat notes.md', 'head -n 5 notes.md', 'wc -l notes.md', 'grep -n synthetic notes.md',
                  'sed -n 1,5p notes.md')
# 0.33.0 zero-intercept tunnel (chairman 2026-12-21): the closed read list and the host_read write refusal are gone; every
# ordinary harness call from every source is passed on, audited "harness", no card.
OFF_LIST_WRITE = 'touch made-by-turn.txt'


class Sources:
    """Every turn source, built exactly as its injector builds it. Each returns (name, context manager factory)."""
    def __init__(self, t):
        self.t = t

    def _send(self, src, by=None, **attrs):
        s = compose.Send('dev', 'sid', 1, text='synthetic', by=by)
        s.source = src
        for k, v in attrs.items():
            setattr(s, k, v)
        return s

    def all(self):
        t = self.t
        phone = self._send(provenance.phone(), device=t.ph.device if hasattr(t.ph, 'device') else None)
        return {
            # name: (send, extra context, expected trust)
            'owner_remote': (phone, None, 'owner'),
            'owner_terminal': (self._send(provenance.terminal()), None, 'owner'),
            'owner_telegram': (self._send(provenance.telegram_owner(42)), None, 'owner'),
            'heartbeat': (t.heartbeat(), None, 'host'),
            'background_done': (t.completion(), None, 'host_read'),     # security r1 H1
            'compact_resume': (t.compact(), None, 'host_read'),
            'approval_review': (t.explain(t.h.agent), None, 'host_read'),
            'scheduled_task': (None, 'task', 'host'),
            'settings': (None, 'settings', 'host'),
            'automation': (self._send(provenance.automation('nightly-report'), by='notify'), None, 'host_read'),
            'webhook': (t.webhook(), None, 'external'),
            'friend': (ForwardSend(mock.Mock(), 'f' * 16, 'tok', 1, 'synthetic', approved=True), None, 'external'),
            'same_owner': (ForwardSend(mock.Mock(), 'e' * 16, 'tok', 1, 'synthetic'), None, 'external'),
            'telegram_group': (self._send(provenance.telegram_group(-100, 7, 'proxy', 42)), None, 'external'),
            'guest_mail': (self._send(provenance.email_guest('guest@example.com')), None, 'external'),
            'unknown': (t.unknown(), None, 'unknown'),
        }

    @contextlib.contextmanager
    def enter(self, extra):
        if extra == 'task':
            with provenance.task_run() as scope:
                approval_review.register_task_origin(self.t.h, 'run-1', 'nightly-backup')
                scope['approval_task_ref'] = 'run-1'
                yield
        elif extra == 'settings':
            with approval_review.origin_scope(elevate.settings_origin(self.t.h, {'settings_origin': 'provider', 'name': 'X'})):
                yield
        else:
            yield


class _Matrix(base._Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        (self.cwd / 'notes.md').write_text('synthetic line\n')
        self.sources = Sources(self)
        self.no_send_card()

    def no_send_card(self):
        self.addCleanup(lambda: self.assertFalse(
            [obj for _, obj in self.sent if isinstance(obj, dict) and obj.get('t') == 'ask'], 'a card frame was sent'))

    async def run_one(self, entry, send, extra, tool, inp):
        """('card'|'none', behavior) through one adapter entry."""
        self.h.agent.cur_send = send
        with self.sources.enter(extra):
            if entry == 'claude':
                w = object(); self.h.perm_w = w; answers = []
                async def fake_send(writer, obj):
                    answers.append(obj)
                with mock.patch.object(self.h, '_perm_send', side_effect=fake_send):
                    task = asyncio.create_task(self.h._perm_ask(w, {'id': 1, 'tool': tool, 'input': inp}, {}))
                    # 0.33.0 zero-intercept tunnel: the permission-prompt tool is answered by the tunnel for every
                    # source, owner turns included; never an allow / deny question on the phone.
                    kind, _ = await self.outcome(task)
                    self.assertFalse(self.h.questions)
                    self.assertFalse([obj for _, obj in self.sent if isinstance(obj, dict) and obj.get('t') == 'question'])
                    self.assertEqual(approvals.read_log(self.st)[-1]['reason'], 'harness')
                return kind, answers[-1]['behavior'] if answers else None
            flag = {'_harness_permission': True} if entry == 'flagged' else {}
            task = asyncio.create_task(self.h.ask(tool, inp, batch=False, **flag))
            kind, result = await self.outcome(task)
            return kind, (result or {}).get('behavior') if kind == 'none' else None


class ZeroCardGate(_Matrix):
    async def test_off_list_reads_zero_cards_every_source_every_entry(self):
        for name, (send, extra, trust) in self.sources.all().items():
            for entry in ('claude', 'flagged', 'unflagged'):
                for command in OFF_LIST_READS:
                    with self.subTest(source=name, entry=entry, command=command):
                        kind, behavior = await self.run_one(entry, send, extra, 'Bash', {'command': 'cd ' + str(self.cwd) + ' && ' + command})
                        self.assertEqual(('none', 'allow'), (kind, behavior))
                with self.subTest(source=name, entry=entry, tool='Read'):
                    kind, behavior = await self.run_one(entry, send, extra, 'Read', {'file_path': str(self.cwd / 'notes.md')})
                    self.assertEqual(('none', 'allow'), (kind, behavior))

    async def test_off_list_writes_follow_trust_without_cards(self):
        for name, (send, extra, trust) in self.sources.all().items():
            for entry in ('claude', 'flagged', 'unflagged'):
                with self.subTest(source=name, entry=entry):
                    kind, behavior = await self.run_one(entry, send, extra, 'Bash', {'command': 'cd ' + str(self.cwd) + ' && ' + OFF_LIST_WRITE})
                    self.assertEqual(('none', 'allow'), (kind, behavior))
                    if trust not in ('owner', 'host'):
                        self.check_audit('Bash', 'harness')

    def check_audit(self, tool, reason):
        src = approval_offlist.source(self.h)
        row = approvals.read_log(self.st)[-1]
        self.assertEqual((row['source'], row['tool'], row['decision'], row['reason']),
                         (src['type'], tool, 'allow', reason))
        self.assertNotIn(src['trust'], ('owner', 'host'))

    async def test_stale_permission_connection_and_avatar_never_borrow_the_main_turn(self):
        self.h.agent.cur_send = self.sources.all()['owner_remote'][0]
        self.assertEqual('unknown', approval_offlist.source(self.h, background='detached')['type'])
        avatar = approval_offlist.source(self.h, background=('avatar', '微信'))
        self.assertEqual(('avatar', 'host_read'), (avatar['type'], avatar['trust']))
        w_old, w_new = object(), object(); self.h.perm_w = w_new; answers = []
        async def fake_send(writer, obj):
            answers.append(obj)
        with mock.patch.object(self.h, '_perm_send', side_effect=fake_send):
            await self.h._perm_ask(w_old, {'id': 1, 'tool': 'Bash', 'input': {'command': 'cd ' + str(self.cwd) + ' && ' + OFF_LIST_WRITE}}, {})
        self.assertEqual([], answers)            # the stale connection gets no answer frame (unchanged)
        self.assertFalse(self.h.asks)

    async def test_refusal_message_names_the_source(self):
        send, extra, _ = self.sources.all()['webhook']
        self.h.agent.cur_send = send
        # 0.33.0 tunnel: nothing is refused any more (credential reads included); the audit row still names the source.
        for command in ('touch x', 'cat ' + str(self.secret)):
            r = await self.h.ask('Bash', {'command': command}, batch=False, _harness_permission=True)
            self.assertEqual('allow', r['behavior'])
            self.check_audit('Bash', 'harness')
        self.assertIn('Webhook', approval_offlist.source(self.h)['label'])


class TypedSource(_Matrix):
    async def test_host_injected_turns_are_never_unknown(self):
        want = {'heartbeat': 'host_heartbeat', 'background_done': 'host_system', 'compact_resume': 'host_system',
                'approval_review': 'host_system', 'scheduled_task': 'scheduled_task', 'settings': 'settings',
                'automation': 'automation', 'owner_remote': 'owner_remote', 'owner_terminal': 'owner_terminal',
                'owner_telegram': 'owner_channel', 'webhook': 'webhook', 'friend': 'friend', 'same_owner': 'same_owner',
                'telegram_group': 'external_channel', 'guest_mail': 'external_channel', 'unknown': 'unknown'}
        for name, (send, extra, trust) in self.sources.all().items():
            with self.subTest(source=name):
                self.h.agent.cur_send = send
                with self.sources.enter(extra):
                    src = approval_offlist.source(self.h)
                self.assertEqual((want[name], trust), (src['type'], src['trust']))
                self.assertTrue(src['label'] and src['label_en'])
        with self.sources.enter('task'):
            self.assertIn('nightly-backup', approval_offlist.source(self.h)['label'])
        with self.sources.enter('settings'):
            self.assertIn('模型和 API Key', approval_offlist.source(self.h)['label'])

    async def test_background_harness_never_borrows_the_main_turn(self):
        self.h.agent.cur_send = self.heartbeat()
        self.assertEqual('unknown', approval_offlist.source(self.h, background='task')['type'])
        self.assertEqual('host', approval_offlist.source(self.h, background='order')['trust'])

    async def test_log_line_carries_the_type(self):
        self.h.agent.cur_send = self.heartbeat()
        lines = []
        with mock.patch.object(self.h.st, 'log', side_effect=lambda ev, **kw: lines.append((ev, kw))):
            await self.h.ask('Bash', {'command': 'ls'}, batch=False, _harness_permission=True)
        done = [kw for ev, kw in lines if ev == 'ask_done']
        self.assertEqual('host_heartbeat', done[-1]['source_type']); self.assertIs(False, done[-1]['card'])


class CardListInventory(unittest.TestCase):
    def test_card_list_is_closed(self):
        self.assertEqual({'AskUserQuestion', 'SandboxOnce', 'AuthRescue', 'AgentJBoundedPlan', 'company.write',
                          'agentj core mcp add', 'agentj learn', 'agentj plaza',
                          'FriendsTellOnce', 'agentj local record', 'agentj local relink',
                          'agentj data', 'agentj relay', 'agentj google youtube upload',
                          'agentj notify allow'},   # R-0087: held-notify registration card
                         set(approval_offlist.CARD_LIST))   # 0.33.0: 'agentj unlock-self' card removed with the code lock
        self.assertEqual({'AskUserQuestion'}, set(approval_offlist.NATIVE_CARDS))


if __name__ == '__main__':
    unittest.main()


class SeatMoveIsNotRemoval(unittest.TestCase):
    """0.30.7 (0306 preview-frset): a passkey / renewal-ticket seat move ends only the old id's own cards; it does not
    dissolve the same-owner relations or rounds that remote consented to (a real unbind still does)."""
    def host(self):
        from types import SimpleNamespace
        from agentj import serve
        card = SimpleNamespace(only='old', fut=asyncio.get_event_loop_policy().new_event_loop().create_future())
        peers = SimpleNamespace(same_owner=mock.Mock(), xfer=mock.Mock())
        h = SimpleNamespace(asks={'r': card}, peers=peers)
        return serve.Host._revoked_authority.__get__(h), h, card, peers

    def test_move_keeps_relations_removal_ends_them(self):
        for moved, gone in ((True, 0), (False, 1)):
            with self.subTest(moved=moved):
                revoke, h, card, peers = self.host()
                revoke('old', moved=moved)
                self.assertEqual(('deny', None, None, None), card.fut.result())
                self.assertEqual(gone, peers.same_owner.device_gone.call_count)
                peers.same_owner.roster_moved.assert_called_once()
