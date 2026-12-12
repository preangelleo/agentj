"""R-0109 R8 (0.31.13): the Default Agent's paid gateway client — seat-certificate-signed open, a heartbeat every
heartbeat_s while the session lives, renewal (the new token voids the old), close on every ending, the token only in host
memory and the stand-in's env; gateway unreachable / refused / no seat → the 0.31.12 free model → P401 (free chain, local
Qwen, report). The gateway URL is empty in this version (identical to the takeover branch). 「数据地区」 = the
`agent.default_agent_region` preference (auto / cn / global), no phone settings element. A local fake gateway only."""
import _hermetic  # noqa: F401
import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization

from agentj import default_agent as da, fallback, local_model, preferences, seaturl, switch_quick, wire
from agentj import default_agent_gateway as gw
from agentj.preference_data import SCHEMA
from test_0312_r2_default_agent import FREE, Base, FakeOC, Host, owner_agent

CERT = 'eyJ2IjoxfQ.' + 'A' * 86          # opaque to the host; the fake gateway only compares it
BANNED = re.compile(r'(?i)deepseek|openrouter|\bglm|qwen|kimi|\bv4|opencode|zhipu|moonshot|试用|\btrial|\bAPI\b|credits')
SKILL = Path(da.__file__).with_name('skills') / 'agentj-config' / 'SKILL.md'
SETTINGS_JS = Path(da.__file__).parents[2] / 'web' / 'public' / 'js' / 'settings.js'


def unb64(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


class Fake:
    """A local stand-in of the gateway's /v1/agent/{open,heartbeat,close} (main 91f7609012 final contract: heartbeat body
    v, t, channel, session_id, ts, tok = 16 hex of SHA-256(token); reply left_micro; envelopes ≤ 4096 bytes)."""
    CTX = {'open': 'agentj-default-agent-open-v1', 'heartbeat': 'agentj-default-agent-heartbeat-v1'}
    KEYS = {'open': {'v', 't', 'channel', 'seat_id', 'session_id', 'reason', 'region', 'ts'},
            'heartbeat': {'v', 't', 'channel', 'session_id', 'ts', 'tok'}}

    def __init__(self, hb=60):
        self.calls, self.refuse, self.valid, self.hb, self.last, self.issued = [], {}, None, hb, 0, []
        self.budget, self.left = 1000000, None          # left_micro answered by the heartbeat (None → = budget)
        self.errors = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('content-length') or 0))
                if len(raw) > 4096:
                    fake.errors.append('envelope over 4096 bytes')
                st, obj = fake.handle(self.path, self.headers.get('authorization') or '', json.loads(raw or b'{}'))
                out = json.dumps(obj).encode()
                self.send_response(st)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = 'http://127.0.0.1:%d' % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def inner(self, kind, e):
        pk = unb64(e['pk'])
        Ed25519PublicKey.from_public_bytes(pk).verify(unb64(e['sig']), (self.CTX[kind] + '\n' + e['body']).encode())
        i = json.loads(unb64(e['body']))
        assert set(i) == self.KEYS[kind] and i['v'] == 1 and i['t'] == 'agent_' + kind, i
        assert i['channel'] == wire.channel_id(pk) and abs(i['ts'] - time.time()) <= 300
        assert re.fullmatch(r'[A-Za-z0-9_-]{8,64}', i['session_id'])
        return i

    def handle(self, path, auth, e):
        kind = path.rsplit('/', 1)[-1]
        tok = auth[7:] if auth.startswith('Bearer ') else None
        self.calls.append((kind, tok, e))
        if kind in self.refuse:
            st, code = self.refuse[kind]
            return st, {'error': {'code': code, 'message': code}}
        try:
            if kind == 'open':
                i = self.inner('open', e)
                assert set(e) == {'pk', 'body', 'sig', 'cert'} and e['cert'] == CERT
                assert i['seat_id'] == seaturl.seat_id(i['channel']) and i['region'] in ('cn', 'intl')
                assert re.fullmatch(r'S[0-5]', i['reason'])
                self.valid = 'dat_%s_%s' % (i['channel'], base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('='))
                self.issued.append((self.valid, i))
                self.last = 0
                return 200, {'token': self.valid, 'expires_at': int(time.time()) + 86400, 'idle_timeout_s': 7200,
                             'budget_micro': self.budget, 'min_micro': 20000, 'period_left_pct': 90, 'heartbeat_s': self.hb}
            if kind == 'heartbeat':
                i = self.inner('heartbeat', e)
                assert set(e) == {'pk', 'body', 'sig'}
                if tok != self.valid or i['tok'] != hashlib.sha256(tok.encode()).hexdigest()[:16]:
                    return 401, {'error': {'code': 'token_invalid', 'message': 'token_invalid'}}
                if i['ts'] <= self.last:
                    return 409, {'error': {'code': 'replay', 'message': 'replay'}}
                self.last = i['ts']
                return 200, {'ok': True, 'expires_at': int(time.time()) + 86400, 'next_s': self.hb,
                             'left_micro': self.budget if self.left is None else self.left}
            if kind == 'close':
                closed = tok is not None and tok == self.valid
                if closed:
                    self.valid = None
                return 200, {'ok': True, 'closed': closed}
        except Exception as x:  # noqa: BLE001 — a contract violation is a test failure, read in tearDown
            self.errors.append(repr(x))
            return 400, {'error': {'code': 'bad_request', 'message': 'bad_request'}}
        return 404, {}

    def kinds(self):
        return [c[0] for c in self.calls]


class SeatHost(Host):
    def __init__(self, tmp, error='', cert=CERT):
        super().__init__(tmp, error)
        sk = Ed25519PrivateKey.generate()
        self.st.signing_key = lambda: sk
        self.st.signing_pub = lambda: sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.seat = SimpleNamespace(cert=lambda now=None: cert)
        self.preferences = {'approval': {'level': 'standard'}, 'agent': {'default_agent': True}}


async def until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        await asyncio.sleep(0.02)
    return True


class GBase(Base):
    def setUp(self):
        super().setUp()
        self.fake = Fake()
        self.addCleanup(self.fake.stop)
        p = patch.object(gw, 'URL', self.fake.url)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        super().tearDown()
        self.assertEqual(self.fake.errors, [])

    def no_token_anywhere(self, h):
        toks = [t for t, _ in self.fake.issued]
        seen = repr((h.logged, h.notices, h.texts))
        for t in toks:
            self.assertNotIn(t, seen)
            self.assertNotIn(t[-43:], seen)


class Client(GBase):
    def gate(self, h, region='global', reason='S1'):
        return gw.Gate(h, reason, region)

    def test_open_signs_with_the_seat_and_beats_at_once(self):
        h = SeatHost(self.tmp)
        g = self.gate(h)
        self.assertTrue(g.open())
        self.assertEqual(self.fake.kinds(), ['open', 'heartbeat'])          # first heartbeat right after issue
        tok, i = self.fake.issued[0]
        self.assertEqual(g.token, tok)
        self.assertEqual(i['region'], 'intl')                               # 「境外」 on the wire
        self.assertEqual(i['reason'], 'S1')
        self.assertEqual(self.fake.calls[1][1], tok)                        # Bearer token on the heartbeat
        self.assertTrue(g.beat())
        self.assertFalse(g.due())
        self.no_token_anywhere(h)

    def test_region_cn(self):
        h = SeatHost(self.tmp)
        self.assertTrue(self.gate(h, 'cn').open())
        self.assertEqual(self.fake.issued[0][1]['region'], 'cn')

    def test_heartbeat_ts_strictly_increasing_same_session(self):
        h = SeatHost(self.tmp)
        g = self.gate(h)
        g.open()
        for _ in range(3):
            self.assertTrue(g.beat())
        beats = [json.loads(unb64(e['body'])) for k, _, e in self.fake.calls if k == 'heartbeat']
        ts = [b['ts'] for b in beats]
        self.assertEqual(ts, sorted(set(ts)))
        self.assertEqual({b['session_id'] for b in beats}, {self.fake.issued[0][1]['session_id']})

    def test_refused_unreachable_no_seat_no_url(self):
        h = SeatHost(self.tmp)
        self.fake.refuse['open'] = (403, 'seat_unknown')
        g = self.gate(h)
        self.assertFalse(g.open())
        self.assertIsNone(g.token)
        self.assertIn(('default_agent_gateway', {'step': 'open', 'status': 403, 'code': 'seat_unknown'}), h.logged)
        del self.fake.refuse['open']
        n = len(self.fake.calls)
        self.assertFalse(self.gate(SeatHost(self.tmp, cert=None)).open())    # no seat certificate: nothing sent
        with patch.object(gw, 'URL', ''):
            self.assertFalse(self.gate(h).open())                            # gateway not configured: nothing sent
        self.assertEqual(len(self.fake.calls), n)
        with patch.object(gw, 'URL', 'http://127.0.0.1:9'):
            self.assertFalse(self.gate(h).open())                            # unreachable
        with patch.object(gw, 'URL', 'http://example.com'):
            self.assertFalse(self.gate(h).open())                            # plain http off loopback is refused

    def test_renewal_rules_and_stale_refusal_keeps_the_new_token(self):
        h = SeatHost(self.tmp)
        g = self.gate(h)
        g.open()
        g.exp = time.time() + 500                                            # < 10 min left
        self.assertTrue(g.due())
        old = g.token
        self.assertTrue(g.open())
        self.assertNotEqual(g.token, old)
        self.assertFalse(g.due())
        new, g.token = g.token, old                                          # a heartbeat still carrying the voided token
        self.assertFalse(g.beat())
        g.token = new
        self.assertTrue(g.beat())
        self.fake.refuse['heartbeat'] = (401, 'token_no_heartbeat')
        self.assertFalse(g.beat())
        self.assertIsNone(g.token)                                           # refused → the next turn renews
        self.assertTrue(g.due())

    def test_left_micro_drives_renewal_without_a_loop(self):
        h = SeatHost(self.tmp)
        g = self.gate(h)
        g.open()
        self.assertEqual(g.left, 1000000)
        self.fake.left = 90_000                                              # < $0.10 of this token left
        g.beat()
        self.assertTrue(g.due())
        self.fake.budget, self.fake.left = 50_000, None                      # the seat's day has only $0.05 left
        self.assertTrue(g.open())
        self.assertEqual(g.left, 50_000)
        self.assertFalse(g.due())                                            # a small fresh token is not renewed again
        self.fake.left = 30_000
        g.beat()
        self.assertTrue(g.due())                                             # …until it was spent from

    def test_heartbeat_tok_binds_the_current_token(self):
        h = SeatHost(self.tmp)
        g = self.gate(h)
        g.open()
        b = json.loads(unb64(self.fake.calls[1][2]['body']))
        self.assertEqual(b['tok'], hashlib.sha256(g.token.encode()).hexdigest()[:16])
        self.assertNotIn(g.token, json.dumps(self.fake.calls[1][2]))         # only the 16-hex digest is signed

    def test_close_voids_and_forgets(self):
        h = SeatHost(self.tmp)
        g = self.gate(h)
        g.open()
        tok = g.token
        g.close()
        self.assertIsNone(g.token)
        self.assertEqual(self.fake.calls[-1][:2], ('close', tok))
        self.assertIsNone(self.fake.valid)


class PaidTakeOver(GBase):
    async def take(self, h, a=None):
        a = a or owner_agent(h)
        with patch.object(fallback, 'diagnose') as diag:
            await fallback.after_failure(h, a)
        return a, diag

    async def test_paid_route_first_then_heartbeats_and_notice_once(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        self.fake.hb = 1
        with patch.object(da, 'free_model', side_effect=AssertionError('free model asked first')):
            a, diag = await self.take(h)
        diag.assert_not_called()
        d = h._da
        self.assertEqual(d.model, gw.MODEL)
        self.assertIsNotNone(d.gw.token)
        self.assertIn('默认助手先帮你处理', h.notices[0])
        self.assertEqual(len(h.notices), 2)
        self.assertEqual(h.notices[1], da.PAID_NOTE['zh'].format(region=da.REGION_NAME['zh'][da.region(h.preferences, 'zh')]))
        self.assertTrue((Path(self.tmp) / 'default-agent-notice-gateway-v1').exists())
        self.assertTrue(await until(lambda: self.fake.kinds().count('heartbeat') >= 3, 6))
        await d.turn(a.cur_send)                                             # not in the free terms list: still answers
        self.assertEqual(len(FakeOC.made), 1)
        self.assertIs(FakeOC.made[0].gw, d.gw)
        await d.end()
        self.assertTrue(await until(lambda: 'close' in self.fake.kinds()))
        self.assertIsNone(self.fake.valid)
        n = self.fake.kinds().count('heartbeat')
        await asyncio.sleep(1.5)
        self.assertEqual(self.fake.kinds().count('heartbeat'), n)            # the loop ends with the session
        self.no_token_anywhere(h)
        h2 = SeatHost(self.tmp, 'API Error: 429')                            # restarted serve: the notice is not repeated
        self.host = h2
        await self.take(h2)
        self.assertEqual(len(h2.notices), 1)
        self.assertEqual(h2._da.model, gw.MODEL)

    async def test_region_preference_goes_into_the_token(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        h.preferences['agent']['default_agent_region'] = 'cn'
        await self.take(h)
        self.assertEqual(self.fake.issued[0][1]['region'], 'cn')
        self.assertIn('境内', h.notices[1])

    async def test_gateway_refused_falls_back_to_the_free_model(self):
        for refuse in ((403, 'seat_unknown'), (402, 'budget_exhausted'), (503, 'busy')):
            self.host = h = SeatHost(self.tmp, 'API Error: 429')
            self.fake.refuse['open'] = refuse
            await self.take(h)
            self.assertEqual(h._da.model, FREE)
            self.assertIsNone(h._da.gw)
            await h._da.end()

    async def test_empty_url_is_the_takeover_branch(self):
        with patch.object(gw, 'URL', ''):
            self.host = h = SeatHost(self.tmp, 'API Error: 429')
            await self.take(h)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(h._da.model, FREE)
        self.assertIsNone(h._da.gw)
        self.assertIn('不留存、不训练', h.notices[1])

    async def test_no_free_model_then_local_qwen_then_report(self):
        self.fake.refuse['open'] = (503, 'unavailable')
        none = ('/nonexistent', [], set(), set())
        for local in (True, False):
            self.host = h = SeatHost(self.tmp, 'API Error: 429')
            with patch.object(da, 'free_model', lambda host: None), patch.object(fallback, 'free_chain', lambda *a, **k: none), \
                    patch.object(local_model, 'enabled', lambda st: local), \
                    patch.object(local_model, 'diagnose', lambda *a, **k: '本地模型的诊断'), \
                    patch.object(switch_quick, 'installed', lambda kinds: []):
                await fallback.after_failure(h, owner_agent(h))
            self.assertIsNone(getattr(h, '_da', None))
            if local:
                self.assertTrue(h.texts and h.texts[0].startswith('这是兜底模型的回答（' + local_model.MODEL))
            else:
                self.assertEqual(h.texts, [])

    async def test_renew_restarts_the_stand_in_and_loss_falls_back(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        a, _ = await self.take(h)
        d = h._da
        await d.turn(a.cur_send)
        old = d.gw.token
        d.gw.exp = time.time() + 100
        await d.turn(a.cur_send)
        self.assertNotEqual(d.gw.token, old)
        self.assertEqual(len(FakeOC.made), 2)                                # the old server held the voided token
        self.assertTrue(FakeOC.made[0].halted)
        self.fake.refuse['open'] = (402, 'budget_exhausted')
        d.gw.token = None
        self.assertTrue(await d.turn(a.cur_send))                            # review F3: the notice is that whole turn
        self.assertIsNone(d.gw)
        self.assertEqual(d.model, FREE)
        self.assertEqual(len(FakeOC.made), 2)
        self.assertIn('不留存、不训练', h.notices[-1])                         # the free route's own notice, once
        await d.turn(a.cur_send)                                             # the next message goes to the free model
        self.assertEqual(len(FakeOC.made), 3)
        self.assertIsNone(FakeOC.made[2].gw)

    async def test_due_renews_and_loss_without_free_model_ends(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        a, _ = await self.take(h)
        d = h._da
        await d.turn(a.cur_send)
        old = d.gw.token
        self.fake.left = 50_000                                              # review F8: renewal by left_micro, not a notice
        await asyncio.to_thread(d.gw.beat)
        self.assertTrue(await d.turn(a.cur_send))
        self.assertNotEqual(d.gw.token, old)
        self.fake.refuse['open'] = (503, 'unavailable')
        d.gw.exp = time.time() + 100
        with patch.object(da, 'free_model', lambda host: None):
            self.assertFalse(await d.turn(a.cur_send))                       # the message takes the main path (→ P401)
        self.assertIsNone(getattr(h, '_da', None))
        self.assertTrue(await until(lambda: 'close' in self.fake.kinds()))

    async def test_every_ending_closes(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        a, _ = await self.take(h)
        h.preferences['agent']['default_agent'] = False                     # switched off
        await da.route(a, a.cur_send)
        self.assertIsNone(getattr(h, '_da', None))
        self.assertTrue(await until(lambda: 'close' in self.fake.kinds()))
        h.preferences['agent']['default_agent'] = True
        h.cur_failed, h._fallback_used = True, False
        await self.take(h)
        with patch.object(da, 'probe', lambda kind, model: {'ok': True}):  # switch-back
            self.assertTrue(await h._da.back())
        self.assertTrue(await until(lambda: self.fake.kinds().count('close') == 2))
        self.assertIsNone(self.fake.valid)


class StandInEnv(GBase):
    def oc(self, h, with_gate):
        s = da.Session(h, None, {'signal': 'S1', 'reason': 'x'}, gw.MODEL)
        s.home = self.tmp
        class Adapter:
            def argv(self, port):
                return ['opencode', 'serve']
        oc = type('X', (da._OC, Adapter), {})()
        oc.cfg, oc.da_home = s.cfg(gw.MODEL), self.tmp
        oc.gw = None
        if with_gate:
            oc.gw = gw.Gate(h, 'S1', 'global')
            oc.gw.open()
        return oc

    def test_key_only_from_host_memory_never_on_argv(self):
        h = SeatHost(self.tmp)
        env = {'HOME': '/h', 'PATH': '/bin', gw.ENV: 'owner-canary'}
        self.assertNotIn(gw.ENV, self.oc(h, False)._launch_env(env))         # an inherited value never passes
        oc = self.oc(h, True)
        out = oc._launch_env(env)
        self.assertEqual(out[gw.ENV], oc.gw.token)
        argv = oc.argv(1)
        self.assertFalse(any(oc.gw.token in x or oc.gw.token[-43:] in x for x in argv))
        conf = json.loads(next(x for x in argv if x.startswith('OPENCODE_CONFIG_CONTENT='))[24:])
        p = conf['provider']['agentj']
        self.assertEqual(p['options'], {'baseURL': self.fake.url + '/v1', 'apiKey': '{env:%s}' % gw.ENV})
        self.assertEqual(conf['small_model'], gw.MODEL)
        self.assertEqual('agentj/' + next(iter(p['models'])), gw.MODEL)
        self.assertNotIn('provider', json.loads(next(x for x in self.oc(h, False).argv(1)
                                                     if x.startswith('OPENCODE_CONFIG_CONTENT='))[24:]))


class RegionPreference(unittest.TestCase):
    def test_schema_defaults_validate(self):
        m = SCHEMA[da.REGION]
        self.assertEqual((m['type'], m['default'], m['enum']), ('string', 'auto', ['auto', 'cn', 'global']))
        self.assertEqual(preferences.defaults()['agent']['default_agent_region'], 'auto')
        for v in ('auto', 'cn', 'global'):
            preferences.validate({'agent': {'default_agent_region': v}})
        with self.assertRaises(Exception):
            preferences.validate({'agent': {'default_agent_region': 'mars'}})
        self.assertEqual(da.region({'agent': {'default_agent_region': 'auto'}}, 'en', {'zone': 'Asia/Shanghai', 'region': 'CN'}),
                         'cn')

    def test_no_phone_settings_element_and_skill_names_it(self):
        self.assertNotIn('default_agent_region', SETTINGS_JS.read_text())
        text = SKILL.read_text()
        start = text.index('## 默认助手 / Default Agent')
        section = text[start:text.find('\n## ', start + 1)]
        self.assertIn('agent.default_agent_region', section)
        self.assertIn('数据地区', section)

    def test_wording_gate(self):
        text = SKILL.read_text()
        start = text.index('## 默认助手 / Default Agent')
        out = [text[start:text.find('\n## ', start + 1)], SCHEMA[da.REGION]['description'], *SCHEMA[da.REGION]['aliases']]
        out += [da.PAID_NOTE[k].format(region=r) for k in ('zh', 'en') for r in da.REGION_NAME[k].values()]
        for t in out:
            self.assertNotRegex(t, BANNED)
        self.assertNotEqual(da.PAID_ID, da.NOTICE_ID)


if __name__ == '__main__':
    unittest.main()
