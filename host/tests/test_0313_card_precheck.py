"""vr-card-precheck-0313 (Jarvis dispatch 2026-12-07, follow-up of plaza-install-sig-0313): no card the Host would refuse
after the owner signs. The five places that asked first and checked an already-settled refusal afterwards check it before
asking and say why (`external_mcp.manage`, `goal.propose` plain path, `google_api.card`, `workflow_mail.retry_request`,
`hook_service._update` / `_rotate_card`).

Fake HOME (_hermetic); temporary files only; no network.
"""
import _hermetic  # noqa: F401,I001
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from agentj import application_ingress, goal, google_api, hook_service, provenance

WORDS_ZH = '这一轮不是主人发起'         # humane 'card.application_ingress_unverified'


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
    """Google uploads / sends: no frame → `Host.ask` is not reached, and serve says why (not 「主人没同意」)."""

    def setUp(self):
        self.st = NS(log=mock.Mock(), sign_key=lambda d: None)
        self.host = NS(agent=None, lang='zh', ask=mock.AsyncMock(return_value={'behavior': 'allow'}))

    async def test_serve_reports_the_reason(self):
        req = {'op': 'gmail_send', 'to': ['someone@example.com'], 'subject': 'Hi', 'body': 'Hello'}
        index = NS(hits=lambda *a, **k: [])
        with mock.patch.object(google_api, 'refusal', return_value=None), \
                mock.patch.object(google_api, 'ready', return_value=True), \
                mock.patch.object(google_api, 'shape', return_value=None), \
                mock.patch.object(google_api, '_secret', return_value=False), \
                mock.patch.object(google_api, 'run', side_effect=AssertionError('no Google call')), \
                mock.patch('agentj.peer_guard.SecretIndex.build', return_value=index):
            res = await google_api.serve(self.host, self.st, req)
        self.assertEqual((res['ok'], res['why']), (False, 'application_ingress_unverified'), res)
        self.assertIn(WORDS_ZH, res['detail'])
        self.host.ask.assert_not_awaited()
        self.st.log.assert_called_once_with('google_api', kind='gmail_send', result='denied',
                                            why='application_ingress_unverified', to=1)   # delta review L1: still logged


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
