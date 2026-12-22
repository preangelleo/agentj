"""One-way external admission, native card boundary, durable non-replay."""
import _hermetic  # noqa
import asyncio
import json
import pathlib
import secrets
import tempfile
import types
import unittest
from unittest import mock
from agentj import application_ingress, hooks, hook_service, external_mcp, provenance


class MCP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sent, self.pickup, self.asks = [], [], []
        self.host = types.SimpleNamespace(st=types.SimpleNamespace(root=pathlib.Path(self.tmp.name), log=lambda *a, **k: None),
            stopped=lambda: False, hist_add=lambda *a: {'id': 1}, peer_broadcast=lambda *a: None,
            agent=types.SimpleNamespace(submit=self.sent.append), ask=self.ask,
            elevate=types.SimpleNamespace(out=types.SimpleNamespace(send=self.offer)))
        self.session = types.SimpleNamespace(cid=1, device='paired-test', pub=b'fixture-public', state='ready')
        self.host.kp = types.SimpleNamespace(pub=b'fixture-host-public')
        self.host.channel = 'mcp-fixture'
        self.host.hist = types.SimpleNamespace(epoch=1)
        self.host.stopping = asyncio.Event()
        self.host.st.sign_key = lambda device: b'fixture-pairing-key' if device == self.session.device else None
        self.host._paired_live = lambda session: session is self.session and session.state == 'ready'
        self.service = hook_service.HookService(self.host)
        self.service.ensure_net = lambda: None
        self.mcp = self.service.mcp
        result = await self.manage('mcp-create', {'name': 'assistant', 'origins': ['https://client.example']})
        self.assertTrue(result['ok'])
        self.cid = next(iter(self.mcp.doc['connectors']))
        self.token = self.pickup[-1]['value']
        self.meta = {'h': self.cid, 'm': 'POST', 'hd': {'authorization': 'Bearer ' + self.token,
            'origin': 'https://client.example', 'mcp-protocol-version': external_mcp.REVISION}}

    async def manage(self, op, args):
        frame = {'t': 'hook_set', 'op': op, **args}
        with (provenance.paired_request(lambda: self.host._paired_live(self.session)),
              application_ingress.paired(self.host, self.session, frame)):
            return await self.mcp.manage(op, args)

    async def ask(self, tool, obj, **kw):
        self.asks.append((tool, obj, kw))
        return {'behavior': 'allow'}  # The live frame, not a synthetic grant, is the evidence

    async def offer(self, req):
        self.pickup.append(req)
        return {'result': 'sent'}

    async def rpc(self, method, params=None, **changes):
        meta = {**self.meta, **changes}
        body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}).encode()
        return await self.service.handle(meta, body)

    def args(self, text='hello', key='job-1'):
        return {'name': 'agentj_request', 'arguments': {'text': text, 'idempotency_key': key}}

    async def test_auth_list_initialize_no_notice_and_hash_only(self):
        for method, params in [('initialize', {'protocolVersion': external_mcp.REVISION}), ('tools/list', {}), ('ping', {})]:
            status, obj = await self.rpc(method, params)
            self.assertEqual((status, obj), (200, {'mcp': 1, 'status': 'authenticated'}))
        self.assertEqual(self.sent, [])
        self.assertNotIn(self.token, self.mcp.path.read_text())
        self.assertNotIn(self.token, str(self.mcp.views()))
        ids = json.loads(self.service.ids_text()); self.assertIn(self.cid, ids['mcp']); self.assertIn(self.cid, ids['h'])
        self.assertEqual(self.mcp.path.stat().st_mode & 0o777, 0o600)

    async def test_accepted_external_source_and_restart_dedupe(self):
        status, obj = await self.rpc('tools/call', self.args())
        self.assertEqual((status, obj['status']), (200, 'accepted'))
        self.assertEqual(len(self.sent), 1)
        source = self.sent[0].source
        self.assertEqual(provenance.normalize(source), {'kind': 'external_mcp', 'role': 'group', 'connector': self.cid})
        self.assertFalse(provenance.is_owner(source)); self.assertIsNone(provenance.owner_channel(source))
        self.service.mcp = external_mcp.Service(self.service)
        _, dup = await self.rpc('tools/call', self.args())
        self.assertEqual(dup, {'mcp': 1, 'status': 'duplicate', 'delivery': obj['delivery']})
        self.assertEqual((await self.rpc('tools/call', self.args('changed')))[0], 409)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn('hello', self.mcp.path.read_text())

    async def test_bad_auth_origin_revision_method_shape(self):
        for hd in ({}, {'authorization': 'Bearer wrong'}, {**self.meta['hd'], 'origin': 'https://evil.example'},
                   {**self.meta['hd'], 'mcp-protocol-version': 'invalid'}):
            self.assertGreaterEqual((await self.rpc('tools/list', hd=hd))[0], 400)
        self.assertEqual((await self.rpc('tools/list', m='GET'))[0], 405)
        for body in (b'[]', b'{}', b'{"jsonrpc":"2.0","id":true,"method":"ping"}',
                     json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': self.args() | {'source': 'owner'}}).encode()):
            self.assertEqual((await self.service.handle(self.meta, body))[0], 400)
        self.assertEqual(self.sent, [])

    async def test_rotate_revoke_and_generic_hook_cannot_change(self):
        self.assertEqual((await self.service.cli({'t': 'rotate', 'id': self.cid})), {'ok': False, 'why': 'phone_only'})
        self.assertTrue((await self.manage('mcp-rotate', {'id': self.cid}))['ok'])
        self.assertEqual((await self.rpc('tools/list'))[0], 401)
        self.meta['hd']['authorization'] = 'Bearer ' + self.pickup[-1]['value']
        self.assertEqual((await self.rpc('tools/list'))[0], 200)
        self.assertTrue((await self.manage('mcp-revoke', {'id': self.cid}))['ok'])
        self.assertEqual((await self.rpc('tools/list'))[0], 410)
        self.assertNotIn(self.cid, self.mcp.ids())
        self.assertEqual([a[1]['mcp'] for a in self.asks], ['mcp-create', 'mcp-rotate', 'mcp-revoke'])
        self.assertTrue(all(a[2]['batch'] is False for a in self.asks))

    async def test_no_signed_device_or_pickup_means_inactive(self):
        async def disconnected(*args, **kw):
            self.session.state = 'gone'
            return {'behavior': 'allow'}

        with mock.patch.object(self.host, 'ask', side_effect=disconnected):
            self.assertEqual((await self.manage('mcp-create', {'name': 'denied'}))['why'], 'denied')
        self.assertEqual(len(self.pickup), 1)
        self.session.state = 'ready'
        with mock.patch.object(self.host.elevate.out, 'send', new=mock.AsyncMock(return_value={'result': 'no_device'})):
            self.assertEqual((await self.manage('mcp-rotate', {'id': self.cid}))['why'], 'pickup_failed')
        self.assertEqual((await self.rpc('tools/list'))[0], 410)

    async def test_concurrent_dedupe_uncertain_submit_no_replay(self):
        results = await asyncio.gather(*[self.rpc('tools/call', self.args()) for _ in range(8)])
        self.assertEqual(sum(obj['status'] == 'accepted' for _, obj in results), 1)
        self.assertEqual(len(self.sent), 1)
        with mock.patch.object(self.host.agent, 'submit', side_effect=RuntimeError('private result must not leak')):
            status, obj = await self.rpc('tools/call', self.args(key='uncertain'))
        self.assertEqual(status, 503); self.assertNotIn('private', str(obj))
        self.assertEqual((await self.rpc('tools/call', self.args(key='uncertain')))[0], 503)
        self.assertEqual(len(self.sent), 1)

    async def test_real_grant_info_contract_never_accepts_legacy_alias(self):
        # A legacy grant-shaped response cannot rescue a revoked device frame.
        self.assertEqual(self.asks[0][0], 'AgentJHook')
        self.assertIn('mcp-create', self.asks[0][1]['card'])
        self.assertIn('request-only', self.asks[0][1]['card'])
        async def legacy(*args, **kw):
            self.session.state = 'gone'
            return {'behavior': 'allow', 'grant': {'device': 'not-the-real-contract'}}

        with mock.patch.object(self.host, 'ask', side_effect=legacy):
            result = await self.manage('mcp-create', {'name': 'wrong-contract'})
        self.assertEqual(result, {'ok': False, 'why': 'denied'})
        self.assertEqual(len(self.pickup), 1)

    async def test_unframed_create_has_no_card_pickup_or_persistence(self):
        before = dict(self.mcp.doc['connectors'])
        before_hooks = dict(self.service.store.doc['hooks'])
        with mock.patch.object(self.host, 'ask', new=mock.AsyncMock(
                return_value={'behavior': 'allow', 'grant_info': {'device': 'synthetic'}})) as ask:
            self.assertEqual(await self.mcp.manage('mcp-create', {'name': 'unframed'}),
                             {'ok': False, 'why': 'application_ingress_unverified'})
            ask.assert_not_awaited()
        self.assertEqual(self.mcp.doc['connectors'], before)
        self.assertEqual(self.service.store.doc['hooks'], before_hooks)
        self.assertEqual(len(self.pickup), 1)

    async def test_pickup_exception_revokes_persisted_connector(self):
        with mock.patch.object(self.host.elevate.out, 'send', new=mock.AsyncMock(side_effect=OSError('synthetic'))):
            with self.assertRaises(OSError):
                await self.manage('mcp-rotate', {'id': self.cid})
        reopened = external_mcp.Service(self.service)
        self.assertEqual(reopened.get(self.cid)['state'], 'revoked')
        self.assertNotIn('hash', reopened.get(self.cid))
        self.assertNotIn(self.cid, reopened.ids())
        self.assertEqual((await self.rpc('tools/list'))[0], 410)

    async def test_pickup_cancel_revokes_persisted_connector(self):
        with mock.patch.object(self.host.elevate.out, 'send', new=mock.AsyncMock(side_effect=asyncio.CancelledError())):
            with self.assertRaises(asyncio.CancelledError):
                await self.manage('mcp-rotate', {'id': self.cid})
        reopened = external_mcp.Service(self.service)
        self.assertEqual(reopened.get(self.cid)['state'], 'revoked')
        self.assertNotIn('hash', reopened.get(self.cid))
        self.assertEqual((await self.rpc('tools/list'))[0], 410)

    async def test_waiting_admission_rechecks_stop_pause_and_hook_state(self):
        for state in ('stop', 'pause', 'revoked'):
            with self.subTest(state=state):
                h = self.service.store.get(self.cid)
                h['state'], h['enabled'] = 'active', True
                self.host.stopped = lambda: False
                await self.mcp.lock.acquire()
                task = asyncio.create_task(self.rpc('tools/call', self.args(key='race-' + state)))
                try:
                    await asyncio.sleep(.01)
                    self.assertFalse(task.done())
                    if state == 'stop':
                        self.host.stopped = lambda: True
                    elif state == 'pause':
                        h['enabled'] = False
                    else:
                        h['state'] = 'revoked'
                finally:
                    self.mcp.lock.release()
                self.assertEqual((await task)[0], 423)
                self.assertEqual(self.sent, [])
                self.assertEqual(self.mcp.doc['receipts'], {})

    async def test_stop_quota_and_spoofed_mcp_header_do_not_deliver(self):
        self.host.stopped = lambda: True
        self.assertEqual((await self.rpc('tools/call', self.args()))[0], 423)
        self.host.stopped = lambda: False
        with mock.patch.object(self.service.store, 'take_day', return_value=False):
            self.assertEqual((await self.rpc('tools/call', self.args()))[0], 429)
        self.assertEqual(self.sent, [])
        self.assertEqual((await self.rpc('tools/list', h=hooks.new_id()))[0], 404)


class RealSignedMCP(unittest.IsolatedAsyncioTestCase):
    async def test_signed_host_ask_to_real_once_pickup(self):
        from agentj import passkey, secret_out, serve
        from test_l1 import _state, Phone, _ready
        from _p541_device import _owner_host

        with tempfile.TemporaryDirectory() as td:
            sent = []
            st = _state(td)
            host = _owner_host(st, sent)
            phone = Phone(st, with_passkey=True)
            session = _ready(host, phone)
            service = hook_service.HookService(host)
            service.ensure_net = lambda: None
            box = host.elevate.out
            request = {'t': 'hook_set', 'op': 'mcp-create', 'name': 'synthetic',
                       'origins': ['https://client.example']}

            async def control(s, obj):
                result = await service.mcp.manage(obj['op'], obj)
                self.assertTrue(result['ok'], result)
                self.assertFalse(host.asks, 'paired ordinary request is not a second approval card')
                cid = next(iter(service.mcp.doc['connectors']))
                linked = service.store.get(cid)
                self.assertEqual(linked['approved']['actor'], 'paired')
                self.assertNotIn('device', linked['approved'])
                self.assertEqual(len(box.cards), 1)
                card = next(iter(box.cards.values()))
                shown = box.card_msg(card, s)
                self.assertEqual(shown['name'], 'External assistant token')
                self.assertEqual(shown['purpose'], obj['name'])
                self.assertNotIn('value', shown)
                self.assertNotIn('data', shown)
                response = {'t': 'secret_out_take', 'id': card['id'], 'n': card['nonce']}
                await box.on_phone(s, response)
                self.assertFalse(any(o.get('t') == 'secret_out_val' for _, o in sent))

                def signed(digest):
                    challenge = passkey.elevate_challenge(host.channel, s.device, card['id'], secret_out.KIND,
                                                          card['nonce'], digest)
                    return {**response, 'fa': phone.auth.assert_(challenge, b'0', nonce=b'0')}

                await box.on_phone(s, signed('0' * len(card['digest'])))
                self.assertFalse(any(o.get('t') == 'secret_out_val' for _, o in sent),
                                 'changed card digest must not reveal the token')
                good = signed(card['digest'])
                await box.on_phone(s, good)
                values = [o for _, o in sent if o.get('t') == 'secret_out_val']
                self.assertEqual(len(values), 1)
                token = values[0]['value']
                self.assertNotIn(token, service.mcp.path.read_text())
                meta = {'h': cid, 'm': 'POST', 'hd': {'authorization': 'Bearer ' + token,
                                                      'mcp-protocol-version': external_mcp.REVISION}}
                body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}).encode()
                self.assertEqual((await service.handle(meta, body))[0], 200)
                await box.on_phone(s, good)
                self.assertEqual(sum(o.get('t') == 'secret_out_val' for _, o in sent), 1)
                self.assertFalse(box.cards)

            try:
                with (provenance.paired_request(lambda: host._paired_live(session)),
                      mock.patch.object(host, '_app_frame', side_effect=control)):
                    await serve.Host._app(host, session, request)
            finally:
                box.end_all('stopped')
