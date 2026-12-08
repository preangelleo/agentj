"""vr-card-precheck-0313 (Jarvis dispatch 2026-12-07, follow-up of plaza-install-sig-0313 / ADR-0313-harness-pty).

1. Linux bwrap fence, real processes under a real `bwrap --unshare-pid --as-pid-1` (stand-in serve / daemon / shell; the
   daemon is a copy of sh at OpenCode's own PTY path). The Agent's tree is `outer bwrap (anchor) → opencode serve (PID 1
   of the fence's namespace) → opencode-pty daemon → shell → caller`.
   - A same-owner task frame takes the fence's PID 1 as the anchor (it is the Agent process; it is always older than the
     task, so no fenced task frame could pass before).
   - The PTY-daemon exemption is NOT extended to children of PID 1: PID 1 is the namespace's reaper, so a guest turn's
     orphan placed at the PTY path becomes PID 1's child too (independent security review F1, reproduced here). A
     guest-born fenced daemon therefore still makes the owner's commands guest-born — the named GAP of
     ADR-0313-card-precheck (fix: 「重启 Agent」; a forked-by-serve proof needs the real opencode 2.3 daemon).
2. No card the Host would refuse after the owner signs: the five places that asked first and checked an already-settled
   refusal afterwards now check it before asking and say why (`external_mcp.manage`, `goal.propose` plain path,
   `google_api.card`, `workflow_mail.retry_request`, `hook_service._update` / `_rotate_card`).

Fake HOME (_hermetic); temporary files only; no network; real processes only for the fence case (Linux + bwrap).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agentj import application_ingress, busy, goal, google_api, hook_service, provenance
from agentj.core import process_evidence

LINUX = sys.platform.startswith('linux')
BWRAP = shutil.which('bwrap')
WORDS_ZH = '认不出是主人会话'          # humane 'card.application_ingress_unverified'


def _children(pid):
    try:
        with open(f'/proc/{pid}/task/{pid}/children') as f:
            return [int(x) for x in f.read().split()]
    except OSError:
        return []


class _Tree:
    """[bwrap --unshare-pid --as-pid-1 →] [extra sh →] serve → pty daemon → shell → caller (sleep).

    orphan=True: serve never forks the daemon; a throwaway shell starts it in the background and exits, so (inside the
    fence) PID 1 adopts it — the guest-orphan shape of security review F1."""

    def __init__(self, root, pty, fenced=True, extra_hop=False, orphan=False):
        sh = os.path.realpath(shutil.which('sh'))
        self.dir = tempfile.mkdtemp(dir=root)
        serve, daemon = os.path.join(self.dir, 'serve.sh'), os.path.join(self.dir, 'daemon.sh')
        with open(serve, 'w') as f:                       # serve is born well before the daemon
            f.write('sleep 0.6\n' + ("sh -c '\"$1\" \"$2\" &' orphan \"$1\" \"$2\"\nsleep 600\n" if orphan
                                     else '"$1" "$2" &\nwait\n'))
        with open(daemon, 'w') as f:                      # the shell is born well after the daemon
            f.write("sleep 1.0\nsh -c 'sleep 60; :' &\nwait\n")
        if not os.path.exists(pty):
            os.makedirs(os.path.dirname(pty), exist_ok=True)
            shutil.copy2(sh, pty)
        self.pty = os.path.realpath(pty)
        argv = [sh, serve, pty, daemon]
        if extra_hop:                                     # one more ordinary process above serve
            argv = [sh, '-c', '"$@"; :', 'outer', *argv]
        if fenced:
            argv = [BWRAP, '--dev-bind', '/', '/', '--unshare-pid', '--as-pid-1', '--proc', '/proc',
                    '--die-with-parent', '--new-session', '--', *argv]
        self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, start_new_session=True)
        self.anchor = self.proc.pid
        top = 2 if extra_hop and fenced else 1            # serve's depth below the anchor
        deadline = time.time() + 10
        while time.time() < deadline:
            found = self._find(top)
            if found:
                break
            time.sleep(0.05)
        else:
            self.close()
            raise AssertionError('the stand-in tree did not come up')
        self.pid1 = self._descend(1)[0] if fenced else None
        self.serve, self.daemon, self.shell, self.cli = found
        self.row = {p: process_evidence.row(p) for p in (self.anchor, *found)}

    def _descend(self, depth):
        level = [self.anchor]
        for _ in range(depth):
            level = [c for p in level for c in _children(p)]
        return level

    def _find(self, top):
        for serve in self._descend(top):
            for daemon in _children(serve):
                if process_evidence.exe(daemon) != self.pty:
                    continue
                for shell in _children(daemon):
                    for cli in _children(shell):
                        return serve, daemon, shell, cli
        return None

    def close(self):
        with contextlib.suppress(OSError):
            os.killpg(self.proc.pid, 9)
        self.proc.wait()
        shutil.rmtree(self.dir, True)


def _pid1(pid, anchor):
    """What `_task_tree` accepts in the anchor's place: the anchor's direct child that is the fence's PID 1."""
    from agentj.approval_material import _fence_init
    parent = process_evidence.row(pid)
    return bool(parent) and parent[0] == anchor and _fence_init(anchor, pid)


def _cache(root):
    cache = os.path.join(root, 'cache')
    return cache, os.path.join(cache, 'opencode', 'bin', 'opencode-pty', '0.5.2-synthetic', 'opencode-pty')


class _Fenced(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix='aj0313cp-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cache, self.pty = _cache(self.root)
        for p in (mock.patch.dict(os.environ, {'XDG_CACHE_HOME': self.cache}),
                  mock.patch.object(application_ingress, '_owner_turn', side_effect=lambda agent: agent.owner)):
            p.start()
            self.addCleanup(p.stop)

    def tree(self, **kw):
        t = _Tree(self.root, self.pty, **kw)
        self.addCleanup(t.close)
        return t

    def rig(self, t, span_on=None):
        born = t.row[span_on][1] if span_on else t.row[t.anchor][1] - 3   # None: a guest span well before the tree
        host = NS(busy=busy.Board(None), hist=NS(epoch=3), _nonowner_spans=[[born - 0.2, born + 0.2]],
                  _nonowner_floor=t.row[t.anchor][1] - 5)
        agent = NS(kind='opencode', cfg={}, session=None, owner=True, cur_send=None,
                   proc=NS(pid=t.anchor, returncode=None), busy_scope=lambda: 'opencode-main')
        return host, agent

    def task_tree(self, t, host, agent, born):
        send = object()
        agent.cur_send = send
        with mock.patch.object(application_ingress, '_live_same_owner_task', return_value=True), \
                mock.patch.object(application_ingress, '_sandboxed', return_value=False):
            host._application_task_birth = (agent, send, application_ingress._session_binding(host, agent), born)
            return application_ingress._task_tree(host, t.cli, agent)


@unittest.skipUnless(LINUX and BWRAP, 'Linux bwrap fence (real processes)')
class FencedTree(_Fenced):
    """The serve's own daemon under the fence."""

    def test_the_tree_is_the_fence_shape(self):
        t = self.tree()
        self.assertEqual(os.path.realpath(f'/proc/{t.anchor}/exe'), os.path.realpath(BWRAP))
        self.assertEqual(t.serve, t.pid1)
        with open(f'/proc/{t.serve}/status') as f:
            self.assertTrue(any(line.startswith('NSpid:') and line.split()[-1] == '1' for line in f), 'serve is PID 1')
        self.assertEqual(t.row[t.daemon][0], t.serve, 'the daemon is a grandchild of the anchor')
        self.assertEqual(process_evidence.exe(t.daemon), t.pty)
        self.assertTrue(_pid1(t.serve, t.anchor))
        self.assertFalse(_pid1(t.daemon, t.anchor))

    def test_task_frame_under_the_fence_takes_pid1_as_the_anchor(self):
        t = self.tree()
        host, agent = self.rig(t)                          # no guest span near the tree
        self.assertTrue(self.task_tree(t, host, agent, t.row[t.daemon][1] - 0.1))
        self.assertFalse(self.task_tree(t, host, agent, t.row[t.daemon][1] + 0.5), 'a daemon older than the task: refused')

    def test_owner_command_under_a_guest_born_fenced_daemon_stays_refused(self):
        t = self.tree()                                    # the named GAP: no PID-1-child exemption (review F1)
        host, agent = self.rig(t, t.daemon)
        self.assertTrue(application_ingress._guest_born(host, t.row[t.daemon][1]))
        self.assertFalse(application_ingress._harness_pty_hop(agent, t.cli, t.daemon, t.row[t.daemon], t.anchor))
        self.assertFalse(application_ingress._owner_tree(host, t.cli, agent))

    def test_owner_born_fenced_tree_is_the_owner(self):
        t = self.tree()
        host, agent = self.rig(t)
        self.assertTrue(application_ingress._owner_tree(host, t.cli, agent))
        host._nonowner_spans = [[t.row[t.serve][1] - 0.01, t.row[t.serve][1] + 0.01]]
        self.assertFalse(application_ingress._owner_tree(host, t.cli, agent), 'PID 1 keeps its own birth check')


@unittest.skipUnless(LINUX and BWRAP, 'Linux bwrap fence (real processes)')
class FencedLookalikes(_Fenced):
    """Security review F1 and the other shapes the fence must not admit."""

    def test_guest_orphan_adopted_by_pid1_is_refused(self):
        t = self.tree(orphan=True)
        self.assertEqual(t.row[t.daemon][0], t.pid1, 'adopted by the fence PID 1')
        host, agent = self.rig(t, t.daemon)               # the orphan was made inside a guest span
        self.assertFalse(application_ingress._harness_pty_hop(agent, t.cli, t.daemon, t.row[t.daemon], t.anchor))
        self.assertFalse(application_ingress._owner_tree(host, t.cli, agent))
        self.assertFalse(self.task_tree(t, host, agent, t.row[t.daemon][1] + 0.5))

    def test_an_ordinary_extra_hop_is_not_the_fence(self):
        t = self.tree(fenced=False, extra_hop=True)        # anchor (sh) → sh serve → daemon
        self.assertFalse(_pid1(t.serve, t.anchor))
        host, agent = self.rig(t)
        self.assertFalse(self.task_tree(t, host, agent, t.row[t.daemon][1] - 0.1), 'serve older than the task')

    def test_an_extra_hop_inside_the_fence_is_not_pid1(self):
        t = self.tree(extra_hop=True)                      # bwrap → PID 1 (sh) → sh serve → daemon
        self.assertFalse(_pid1(t.serve, t.anchor))
        host, agent = self.rig(t)
        self.assertFalse(self.task_tree(t, host, agent, t.row[t.daemon][1] - 0.1))


class _NoCard:
    """A Host whose ask() records that a card was requested (it must not be)."""

    def asked(self, host):
        return getattr(host.ask, 'await_count', 0)


class ExternalMcpPrecheck(unittest.IsolatedAsyncioTestCase, _NoCard):
    """`external_mcp.manage`: no live request frame → no card, nothing persisted, the reason said."""

    async def asyncSetUp(self):
        from test_p366_hooks import svc
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.host, self.service = svc(self.tmp)
        self.host.ask.return_value = {'behavior': 'allow', 'grant_info': {'device': 'd'}}

    async def test_unframed_create_rotate_revoke_ask_nothing(self):
        mcp = self.service.mcp
        res = await mcp.manage('mcp-create', {'name': 'assistant', 'origins': ['https://client.example']})
        self.assertEqual(res, {'ok': False, 'why': 'application_ingress_unverified'})
        self.assertEqual(self.asked(self.host), 0, 'no card for a request that cannot count')
        self.assertEqual(mcp.doc['connectors'], {}, 'nothing persisted before the refusal')
        self.assertEqual(self.service.store.all(), [])

    async def test_rotating_an_ended_connector_asks_nothing(self):       # security review C2-b
        mcp = self.service.mcp
        mcp.doc['connectors']['c0313'] = {'id': 'c0313', 'name': 'old', 'origins': [], 'state': 'revoked', 'created': 1}
        with mock.patch.object(application_ingress, 'allowed', return_value=True):        # a counting request
            res = await mcp.manage('mcp-rotate', {'id': 'c0313'})
        self.assertEqual(res, {'ok': False, 'why': 'gone'})
        self.assertEqual(self.asked(self.host), 0)


class ExternalMcpPhone(unittest.IsolatedAsyncioTestCase):
    """The phone's 「连接外部助理」 request through the real paired frame: it counts (it used to run detached from the
    frame, so `application_ingress.allowed` could never be true and every request ended `denied`)."""

    async def asyncSetUp(self):
        import test_uv_list as uv_fixture
        await uv_fixture.ListApproval.asyncSetUp(self)
        self.h.hooks = hook_service.HookService(self.h)
        self.h.hooks.ensure_net = lambda: None
        self.s.p33 = True                                 # Settings messages come from a remote that announced p33

    async def test_phone_create_counts_in_its_own_frame(self):
        obj = {'t': 'hook_set', 'op': 'mcp-create', 'name': 'fixture-mcp', 'origins': ['https://example.test'], 'r': 'r0313'}
        with provenance.paired_request(lambda: self.h._paired_live(self.s)), \
                mock.patch.object(self.h.hooks, 'log', wraps=self.h.hooks.log) as log:
            await self.h._app(self.s, obj)
        for _ in range(100):
            res = [o for _, o in self.sent if o.get('t') == 'hook_list_res' and o.get('r') == 'r0313']
            if res:
                break
            await asyncio.sleep(0.01)
        self.assertTrue(res, 'the phone got an answer')
        self.assertIs(res[-1]['ok'], True, res[-1])
        connector = next(iter(self.h.hooks.mcp.doc['connectors'].values()))
        self.assertEqual(connector['state'], 'active')
        self.assertEqual(self.h.hooks.store.get(connector['id'])['approved']['actor'], 'paired')
        self.assertFalse(self.h.asks, 'no second card: the paired tap is the request')
        logged = [c.kwargs for c in log.call_args_list if c.args[:1] == ('mcp_connector',)]
        self.assertEqual([k.get('device') for k in logged], [self.s.device], 'the phone that asked is logged (C2-a)')


class GoalPrecheck(unittest.IsolatedAsyncioTestCase):
    """`goal.propose` plain path: an unadmitted caller gets the reason, not a card it would refuse after the signature."""

    async def asyncSetUp(self):
        from test_l1 import _host, _state
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.st = _state(self.tmp.name)
        self.host = _host(self.st, [])
        self.host.agent = NS(kind='claude', status='idle', cur_send=NS(source={'kind': 'phone', 'role': 'owner'}))
        self.host.ask = mock.AsyncMock(return_value={'behavior': 'allow', 'grant_info': {'device': 'd'}})

    async def test_unframed_plain_goal_asks_nothing(self):
        prop = {'goal': '把候选做完', 'acceptance': ['测试通过'], 'deadline': '2h', 'grants': []}
        res = await self.host.goals.propose(prop, wait=True)
        self.assertEqual((res['result'], res['reason']), ('declined', 'application_ingress_unverified'))
        self.assertIn(WORDS_ZH, res['detail'])
        self.host.ask.assert_not_awaited()
        self.assertIsNone(self.host.goals.waiting)
        self.assertIsNone(goal.load(self.st))


class GooglePrecheck(unittest.IsolatedAsyncioTestCase):
    """`google_api.card` (Gmail send / Drive upload): no frame → no card, and serve says why (not 「主人没同意」)."""

    def setUp(self):
        self.st = NS(log=mock.Mock(), sign_key=lambda d: None)
        self.host = NS(agent=None, lang='zh', ask=mock.AsyncMock(return_value={'behavior': 'allow'}))

    async def test_card_asks_nothing_without_a_frame(self):
        res = await google_api.card(self.host, self.st, google_api.TOOLS['gmail_send'], 'Send', True)
        self.assertEqual((res['ok'], res['why']), (False, 'application_ingress_unverified'))
        self.assertIn(WORDS_ZH, res['detail'])
        self.host.ask.assert_not_awaited()
        self.st.log.assert_called_once_with('google_api_card', tool=google_api.TOOLS['gmail_send'], result='deny',
                                            reason='application_ingress_unverified')   # delta review L1: still logged

    async def test_serve_reports_the_reason(self):
        req = {'op': 'gmail_send', 'to': ['someone@example.com'], 'subject': 'Hi', 'body': 'Hello'}
        index = NS(hits=lambda *a, **k: [])
        with mock.patch.object(google_api, 'refusal', return_value=None), \
                mock.patch.object(google_api, 'ready', return_value=True), \
                mock.patch.object(google_api, 'shape', return_value=None), \
                mock.patch.object(google_api, '_secret', return_value=False), \
                mock.patch('agentj.peer_guard.SecretIndex.build', return_value=index):
            res = await google_api.serve(self.host, self.st, req)
        self.assertEqual(res['why'], 'application_ingress_unverified', res)
        self.assertIn(WORDS_ZH, res['detail'])
        self.host.ask.assert_not_awaited()


import test_workflow_owner_mail as _owner_mail  # noqa: E402 — the retry fixture (not collected under its own name here)


class WorkflowRetryPrecheck(_owner_mail.Delivery):
    """`workflow_mail.retry_request`: the Face ID card is not asked for a retry that could never be applied."""

    async def test_unframed_retry_asks_nothing_and_says_why(self):
        from agentj import application_ingress as entry
        await self.grant()
        with mock.patch.object(self.svc, 'smtp_send', side_effect=TimeoutError('synthetic')):
            result = await self.service.send(self.req, os.getpid())
        key = result['delivery']
        self.host.agent = NS(cur_send=NS(source={'kind': 'phone', 'role': 'owner'}))
        self.ask.reset_mock()
        req = {'op': 'retry', 'workflow_id': 'story', 'delivery': key}
        res = await self.service.control(req, os.getpid())
        self.assertEqual(res['why'], 'application_ingress_unverified', res)
        self.assertIn(WORDS_ZH, res['detail'])
        self.ask.assert_not_awaited()
        self.assertFalse(self.service.load()['deliveries'][key].get('retry_allowed'))
        self.ask.side_effect = None                       # in the owner's frame the Face ID card is still asked
        self.ask.return_value = {'behavior': 'allow'}
        with entry._enter(self.host, NS(is_closing=lambda: False), b'', lambda: True, 'native'):
            self.assertTrue((await self.service.control(req, os.getpid()))['retry_once'])
        self.ask.assert_awaited_once()


for _name in dir(_owner_mail.Delivery):           # only this module's own test runs here
    if _name.startswith('test_'):
        setattr(WorkflowRetryPrecheck, _name, None)


class HookPrecheck(unittest.TestCase):
    """`hook_service._update` (a resident hook widened) and `_rotate_card` (a resident hook's new secret)."""

    def setUp(self):
        from test_p366_hooks import svc, verified, run
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.run, self.verified = run, verified
        self.host, self.s = svc(self.tmp)
        self.host.ask.return_value = {'behavior': 'allow', 'grant': {'device': 'd'}}
        with verified():
            r = run(self.s.cli({'t': 'create', 'hook': {'preset': 'alert'}}))
        self.assertTrue(r['ok'], r)
        self.hid = r['hook']['id']
        self.assertEqual(self.s.store.get(self.hid)['life'], 'resident')
        self.host.ask.reset_mock()

    def test_unframed_widening_asks_nothing(self):
        res = self.run(self.s.cli({'t': 'update', 'id': self.hid, 'set': {'target': 'wait'}}))
        self.assertEqual(res['why'], 'application_ingress_unverified')
        self.host.ask.assert_not_called()
        self.assertNotIn(self.hid, self.s.widening)
        self.assertNotEqual(self.s.store.get(self.hid)['target'], 'wait')
        with self.verified():                                  # in the owner's frame the card is still asked
            self.run(self.s.cli({'t': 'update', 'id': self.hid, 'set': {'target': 'wait'}}))
        self.host.ask.assert_called_once()

    def test_cli_words_for_the_new_reasons(self):
        for why in ('application_ingress_unverified', 'key_unreadable'):
            self.assertNotEqual(hook_service._why({'why': why}), why, why)
        self.assertIn(WORDS_ZH, hook_service._why({'why': 'application_ingress_unverified'}))

    def rotate(self):
        return self.run(self.s.cli({'t': 'rotate', 'id': self.hid, 'grace': 0}))

    def test_rotate_with_an_unreadable_key_asks_nothing(self):
        old = self.s.store.keys(self.hid)
        self.s.store._key_path(self.hid).unlink()
        res = self.rotate()
        self.assertEqual(res['why'], 'key_unreadable')
        self.host.ask.assert_not_called()
        self.assertNotIn(self.hid, self.s.widening)
        self.assertTrue(old)

    def test_rotate_while_stopped_asks_nothing(self):
        self.host.stopped = lambda: True
        self.assertEqual(self.rotate()['why'], 'stopped')
        self.host.ask.assert_not_called()

    def test_rotate_of_an_ended_hook_asks_nothing(self):
        h = self.s.store.get(self.hid)
        res = self.run(self.s._rotate_card({**h, 'state': 'ended'}, None, 0, None))
        self.assertEqual(res['why'], 'gone')
        self.host.ask.assert_not_called()

    def test_rotate_still_asks_when_nothing_is_settled(self):
        self.host.ask.return_value = {'behavior': 'deny'}
        self.assertEqual(self.rotate()['why'], 'not_approved')
        self.host.ask.assert_called_once()


if __name__ == '__main__':
    unittest.main()
