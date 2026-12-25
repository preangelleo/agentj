"""#0302 (0.30.2): macOS peer credentials + owner requests are not blocked outside the UV list.

macOS Python has no SO_PEERCRED, so every gate comparing the unix-socket peer uid with ours saw None and refused the
owner's own calls (unverified_plan_producer, application_ingress_unverified, privacy broker/source). These tests run on
Linux with the darwin branches mocked; the real API was checked read-only on a Mac (REPORT-0302).
"""
import _hermetic  # noqa: F401
import asyncio
import os
import socket
import struct
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agentj import application_ingress as AI, main_thread as M, privacy, privacy_host, shared_hook
from agentj.core import process_evidence as PE


def xucred(uid, version=0):
    return struct.pack('II', version, uid) + b'\0' * 68


class FakeDarwinSock:
    """LOCAL_PEERCRED = (0, 1), LOCAL_PEERPID = (0, 2); no SO_PEERCRED."""
    def __init__(self, uid, pid=4242, version=0, broken=False):
        self.uid, self.pid, self.version, self.broken = uid, pid, version, broken

    def getsockopt(self, level, opt, size):
        if self.broken:
            raise OSError('unsupported')
        if (level, opt) == (0, 1):
            return xucred(self.uid, self.version)
        if (level, opt) == (0, 2):
            return struct.pack('i', self.pid)
        raise OSError('unexpected option')


class PeerUid(unittest.TestCase):
    def test_darwin_local_peercred_gives_kernel_uid(self):
        with mock.patch.object(PE.sys, 'platform', 'darwin'):
            self.assertEqual(PE.peer_uid(FakeDarwinSock(os.getuid())), os.getuid())
            self.assertEqual(PE.peer_uid(FakeDarwinSock(os.getuid() + 1)), os.getuid() + 1)

    def test_darwin_unknown_stays_none_never_ours(self):
        with mock.patch.object(PE.sys, 'platform', 'darwin'):
            self.assertIsNone(PE.peer_uid(FakeDarwinSock(os.getuid(), version=7)))   # unknown xucred layout
            self.assertIsNone(PE.peer_uid(FakeDarwinSock(os.getuid(), broken=True)))
            self.assertIsNone(PE.peer_uid(None))

    def test_linux_is_unchanged_so_peercred(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with a, b:
            self.assertEqual(PE.peer_uid(a), os.getuid())
            self.assertEqual(shared_hook.peer_pid(a), (os.getpid(), os.getuid()))

    def test_shared_hook_peer_pid_darwin_returns_uid_not_none(self):
        no_peercred = NS(**{k: getattr(socket, k) for k in ('SOL_SOCKET',)})   # macOS: no SO_PEERCRED attribute
        with mock.patch.object(shared_hook, 'socket', no_peercred), mock.patch.object(PE.sys, 'platform', 'darwin'):
            self.assertEqual(shared_hook.peer_pid(FakeDarwinSock(os.getuid(), pid=777)), (777, os.getuid()))
            self.assertEqual(shared_hook.peer_pid(FakeDarwinSock(os.getuid() + 1, pid=777)), (777, os.getuid() + 1))


def host_with(agent):
    st = object()
    return NS(agent=agent, agent_cfg={}, st=st, kp=NS(pub='k'), channel='c', hist=NS(epoch=1),
              stopped=lambda: False, stopping=asyncio.Event(), _agent_pids=lambda: set())


class Writer:
    def is_closing(self):
        return False


class AgentProcessIngress(unittest.IsolatedAsyncioTestCase):
    """The request frame: a same-uid live caller below the live session process, while the running turn is the owner's.
    When a process was born, and what turns ran before, is not asked (vr-cloud-owner-false-reject-1224)."""
    ANCHOR, MID, PEER = 500, 600, 700

    def rows(self):
        return {self.ANCHOR: (1, 10.0, 'S'), self.MID: (self.ANCHOR, 150.0, 'M'), self.PEER: (self.MID, 200.0, 'P'),
                os.getpid(): (1, 5.0, 'serve')}

    async def frame_allowed(self, uid=None, *, rows=None, source=None, send=None, foreign=False, sandboxed=False,
                            process='tok', platform='darwin'):
        uid = os.getuid() if uid is None else None if uid == 'unknown' else uid
        rows = rows or self.rows()
        source = AI.provenance.phone() if source is None else source
        host = host_with(NS(session={'pid': self.ANCHOR, 'procStart': 'S'}, cur_send=send, untrusted_foreign=foreign,
                            untrusted_state='running' if foreign else None, native_source=source))
        host.agent.host = host
        with mock.patch.object(AI, '_process', lambda pid: process), mock.patch.object(AI.sys, 'platform', platform), \
                mock.patch.object(PE, 'darwin_row', rows.get), mock.patch.object(PE, 'linux_row', rows.get), \
                mock.patch.object(AI, '_sandboxed', (lambda agent: True) if sandboxed else AI._sandboxed), \
                mock.patch('agentj.approval_material._unit', lambda host, peer: None), \
                mock.patch('agentj.approval_material._turn_origin', lambda host, agent: {'verified': True}), \
                mock.patch.object(AI.ctl_auth, 'refusal', lambda *a: 'agent'), \
                mock.patch.object(AI.ctl_auth, 'has_tty', lambda pid: False):
            with AI.native(host, Writer(), b'{}', self.PEER, uid):
                return AI.allowed(host), AI.actor(host)

    async def test_a_process_of_the_owners_turn_is_allowed(self):
        for platform in ('darwin', 'linux'):
            self.assertEqual(await self.frame_allowed(platform=platform), (True, 'native'))
        system = NS(source=AI.provenance.system(), hook_notice=None)
        self.assertEqual(await self.frame_allowed(source=AI.provenance.system(), send=system), (True, 'native'))

    async def test_f2_not_under_the_session_process_is_refused(self):
        rows = self.rows(); rows[self.PEER] = (os.getpid(), 200.0, 'P')     # a serve child (avatar / bot)
        self.assertFalse((await self.frame_allowed(rows=rows))[0])
        rows = self.rows(); rows[self.ANCHOR] = (1, 10.0, 'reused')          # stale / reused session pid
        self.assertFalse((await self.frame_allowed(rows=rows))[0])

    async def test_f3_webhook_foreign_and_guest_turns_are_refused(self):
        P = AI.provenance
        self.assertFalse((await self.frame_allowed(send=NS(source=P.system(), hook_notice='h1')))[0])
        self.assertFalse((await self.frame_allowed(foreign=True))[0])                       # r2 N2
        for source in (P.normalize(None), P.HostDelegated({'kind': 'friend_task', 'role': 'task'}),
                       P.HostDelegated({'kind': 'same_owner', 'role': 'task'}), P.telegram_group(-5, 1, 'x', 1),
                       P.email_guest('forged@example.com'), P.automation('hook'), P.telegram_forward(7),
                       P.HostDelegated({'kind': 'same_host', 'role': 'task'})):
            self.assertFalse((await self.frame_allowed(source=source, send=NS(source=source)))[0], source)
        self.assertFalse((await self.frame_allowed(sandboxed=True))[0])

    async def test_unknown_uid_still_refused(self):
        self.assertFalse((await self.frame_allowed(uid=os.getuid() + 1))[0])      # another user
        self.assertFalse((await self.frame_allowed(uid='unknown'))[0])            # LOCAL_PEERCRED unreadable: fail closed
        self.assertFalse((await self.frame_allowed(process=None))[0])

    async def test_ordinary_refusal_is_not_used_for_uv_list(self):
        host = host_with(NS(session={'pid': 1}))
        with mock.patch('agentj.uv_list.required', lambda *a, **k: True), \
                mock.patch('agentj.uv_list.host_environment', lambda h: {}):
            from agentj import policy_registry
            tool = next(t for t in policy_registry.HOST_TOOLS if t not in ('AskUserQuestion', 'SandboxOnce', 'AuthRescue'))
            self.assertEqual(AI.ordinary(host, tool, {})['reason'], 'not_ordinary_application')


class PrivacyBroker(unittest.TestCase):
    def test_no_proven_caller_gets_no_origin(self):
        host = host_with(NS())
        with mock.patch('agentj.approval_material.verified_caller_origin', lambda h, p: None):
            self.assertIsNone(privacy_host._origin(host, 4242))
        self.assertIsNone(privacy_host._origin(host, None))

    def test_strict_origin_wins_when_available(self):
        host = host_with(NS())
        with mock.patch('agentj.approval_material.verified_caller_origin', lambda h, p: {'verified': True, 'turn': 7}):
            self.assertEqual(privacy_host._origin(host, 4242), {'verified': True, 'turn': 7})

    def test_source_refusal_is_actionable(self):
        hint = privacy.source_hint(privacy.Verdict('unavailable', reason='privacy-check/peer_unverified'))
        self.assertIn('peer_unverified', hint)
        self.assertIn('agentj doctor', hint)


class MainThreadAdvisory(unittest.TestCase):
    def setUp(self):
        self.host = NS(preferences={}, lang='en', cur_turn=7, status_changed=mock.Mock(), busy=NS(items=lambda: []), emit=mock.Mock())
        self.adapter = NS(host=self.host, cfg={'main_thread_work_calls': 2}, kind='codex', status='working')
        self.guard = M.Guard(self.adapter, clock=lambda: 0.0)

    def test_never_denies_only_reminds(self):
        outs = [self.guard.check('Bash', {'command': 'agentj plaza install video-teardown'}) for _ in range(12)]
        for out in outs:
            self.assertNotIn('permissionDecision', (out or {}).get('hookSpecificOutput', {}))
        reminders = [o for o in outs if o]
        self.assertGreaterEqual(len(reminders), 2)
        self.assertFalse(self.guard.snapshot()['blocked'])
        self.host.emit.assert_called_with('main_thread_guard', result='remind', calls=mock.ANY)

    def test_friends_reply_is_not_work(self):
        for cmd in ('agentj friends tell M1 "done"', 'agentj friends tell --reply-to abc M1 ok', 'agentj friends list',
                    'agentj friends history M1', 'agentj friends reports', 'agentj friends asks'):
            self.assertFalse(M.work_call('Bash', {'command': cmd}), cmd)
        self.assertTrue(M.work_call('Bash', {'command': 'agentj friends tell M1 ok > out.txt'}))
        self.assertTrue(M.work_call('Bash', {'command': 'agentj friends tell M1 ok; npm run build'}))


class SameOwnerApproveActions(unittest.IsolatedAsyncioTestCase):
    async def test_same_owner_gets_run_directly_not_task_plan(self):
        from agentj import peer_service, provenance
        svc = peer_service.PeerService.__new__(peer_service.PeerService)
        svc.host = NS(cur_turn=3, task_label=None, agent=NS(), lang='zh')
        with mock.patch.object(provenance, 'turn_source', lambda a: {'kind': 'same_owner', 'role': 'peer'}):
            res = await svc.approve_actions([{'tool': 'Bash', 'input': {'command': 'cp a b'}}])
        self.assertEqual(res, {'ok': False, 'why': 'same_owner_run_directly'})
        self.assertIn('指纹', peer_service.WHY_ZH['same_owner_run_directly'])
        for why in ('unverified_plan_producer', 'task_plan'):
            self.assertIn(why, peer_service.WHY_ZH)


if __name__ == '__main__':
    unittest.main()


class SelfCompactAfterTurn(unittest.TestCase):
    """TB 2026-11-09 14:39: phone-menu /compact queued, then refused at run ('无法确认这轮来自主人本人')."""
    def test_owner_terminal_native_source_is_owner(self):
        from agentj import self_compact, provenance
        self.assertTrue(self_compact.owner_channel(provenance.terminal()))
        self.assertTrue(self_compact.owner_channel(provenance.phone()))
        for guest in ({'kind': 'friend_task', 'role': 'task'}, {'kind': 'telegram', 'role': 'group', 'sender': 1, 'chat': -1},
                      {'kind': 'email', 'role': 'group', 'sender': 'guest@example.test'}, None, {}):
            self.assertFalse(self_compact.owner_channel(guest), guest)

    def test_uncaptured_command_cannot_borrow_cleared_owner_source(self):
        from agentj import self_compact, provenance
        host = NS(agent=None, stopped=lambda: False, st=NS(log=lambda *a, **k: None), lang='zh')
        agent = NS(kind='claude', host=host, cur_send=None, pending_source=None, native_source=provenance.terminal())
        host.agent = agent
        cmd = NS(data={'self_compact': 'm', 'self_compact_source': provenance.phone()})
        with mock.patch.object(self_compact, 'marker', lambda a: 'm'), mock.patch.object(self_compact, 'fresh', lambda a: True):
            # R-0028: data fields alone cannot mint a queue authorization. The
            # real enqueue -> shared turn cleanup -> run positive lives in
            # test_p0337_compact_authorization, with an actual host-held Cmd.
            self.assertIsNotNone(self_compact.guard(agent, cmd))
            agent.native_source = {'kind': 'friend_task', 'role': 'task'}
            self.assertIsNotNone(self_compact.guard(agent, cmd))
