"""0.31.2 (co-22aee8, 12-06): the Claude sign-in code card during 紧急修复 read 「找不到是谁发起的」 (channel unknown, verified false).

Field: macOS / Claude Code host on 0.31.0. The owner fixed a lost connection on the phone's 紧急修复 page, whose section ③
is the AI login rescue (authrescue.js). The CLAUDE_AUTH_CODE card (auth_rescue._claude_round) arrived with no source: the
rescue flow runs in its own task, the card carried no host-held origin, so approval_review.snapshot fell back to the main
chat thread — idle during a repair — and bind() showed the unknown placeholder. The owner denied it.

Fix (classification / card surface only; elevate, provenance, signatures, pairing and the approval engine are unchanged):
  * a rescue that asks for a secret (Claude code / token, OpenCode key) without the paired remote that started it never
    opens a card and runs no login command; the phone row says how to start again, with no credential in it;
  * a rescue the owner started on a paired remote names that source: `settings_origin = 'auth'` (elevate.SETTINGS_PAGES,
    the page SettingsContext already shows on the same flow's confirm card), still `only` that device.
Synthetic state, device and code only; HOME / XDG_CONFIG_HOME / state live under a temporary directory.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from agentj import auth_rescue as ar
from test_l1 import _ready, _state
from _p541_device import Phone, _owner_host

UNKNOWN = '找不到是谁发起的'


class _FakeClaudeFlow:
    """Stands in for `claude setup-token` in a PTY: a link, then whatever code the card delivers. Never runs a binary."""
    started = []

    def __init__(self, route, cwd=None, ctx=None):
        self.route = route

    def start(self):
        ar._consume_login_start()
        _FakeClaudeFlow.started.append(self.route)
        return 'https://claude.ai/oauth/authorize?code=true&state=synthetic-0312'

    def submit(self, code):
        raise ar.RescueError('rejected')

    def close(self):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='aj-0312-srccard-')
        self.addCleanup(self.tmp.cleanup)
        d = pathlib.Path(self.tmp.name)
        (d / 'home').mkdir()
        env = mock.patch.dict(os.environ, {'HOME': str(d / 'home'), 'XDG_CONFIG_HOME': str(d / 'cfg'),
                                           'CLAUDE_CONFIG_DIR': str(d / 'home' / '.claude')})
        env.start()
        self.addCleanup(env.stop)
        for p in (mock.patch('shutil.which', lambda *_a, **_k: None),          # never a real systemctl / claude
                  mock.patch('agentj.harness_setup.enabled', return_value=False),
                  mock.patch.object(ar, 'ClaudeFlow', _FakeClaudeFlow)):
            p.start()
            self.addCleanup(p.stop)
        _FakeClaudeFlow.started = []
        self.st, self.sent = _state(self.tmp.name), []
        self.host = _owner_host(self.st, self.sent)
        self.host.push_notify = lambda *_: None
        self.ph = Phone(self.st, with_passkey=True)
        self.ph.policy_host = self.host
        self.s = _ready(self.host, self.ph)
        self.s.p33 = True
        self.r = self.host.auth_rescue
        # A repair: the main chat thread has no owner turn behind it (the Agent is signed out / idle).
        self.host.agent.cur_send = None
        self.host.desktop_turn = None

    def of(self, t):
        return [o for _, o in self.sent if isinstance(o, dict) and o.get('t') == t]

    def logged(self):
        p = pathlib.Path(self.st.root) / 'host.log'
        return p.read_text() if p.exists() else ''

    async def settle(self):
        self.host.elevate.cancel_all('stopped')
        for t in list(self.host.__dict__.get('_bg_tasks', ())):
            t.cancel()
        await asyncio.gather(*list(self.host.__dict__.get('_bg_tasks', ())), return_exceptions=True)
        await asyncio.sleep(0)


class NoSource(Base):
    def test_start_without_a_paired_remote_opens_no_card(self):
        async def go():
            for route in ar.ROUTES['claude']:
                with self.subTest(route=route):
                    try:     # before 0.31.2 the start waited on an unscoped confirm card nobody was bound to answer
                        res = await asyncio.wait_for(self.r.start('claude', route), 5)
                    except asyncio.TimeoutError:
                        res = 'waited on an unbound confirm card'
                    self.assertEqual(res, {'ok': False, 'why': 'no_card_source'})
            await asyncio.sleep(.05)
            self.assertEqual(self.host.asks, {})                  # not even the confirm card
            self.assertEqual(self.host.elevate.cards, {})
            self.assertEqual(self.of('elev'), [])
            self.assertEqual(_FakeClaudeFlow.started, [])         # no login command ran
            why = self.r.view()['flow']['why']
            self.assertIn('重新登录', why)
            self.assertNotIn('claude.ai', why)
            await self.settle()
        asyncio.run(go())
        self.assertIn('auth_rescue_refused', self.logged())
        self.assertIn('no_card_source', self.logged())

    def test_request_secret_without_remote_is_refused(self):
        """The card boundary itself: a flow that is not tied to a paired remote never reaches Elevator."""
        async def go():
            self.r.flow = {'kind': 'claude', 'route': 'setup_token', 'stage': 'url', '_remote': None}
            card = self.r._card('CLAUDE_AUTH_CODE', 'synthetic code', lambda v: {'result': 'failed'})
            with mock.patch.object(self.host.elevate, 'request', side_effect=AssertionError('card opened')):
                res = await self.r._request_secret(card)
            self.assertEqual(res, {'result': 'refused', 'why': 'no_card_source'})
            self.assertNotIn('only', card)
            await self.settle()
        asyncio.run(go())

    def test_fake_phone_stub_refuses_a_real_host(self):
        """Security review N4: the fake-host stub that skips the Settings binding is never usable on a real Host."""
        import _rescue_phone
        with self.assertRaises(AssertionError):
            _rescue_phone.pair(self, self.host)
        self.assertFalse(isinstance(getattr(self.host, '_paired_live', None), type(lambda: 0))
                         and self.host._paired_live.__name__ == '<lambda>')

    def test_running_owner_flow_is_left_alone(self):
        """A stray no-source start never ends the owner's own running flow."""
        async def go():
            self.r.flow = {'kind': 'claude', 'route': 'setup_token', 'stage': 'url', '_remote': self.s}
            self.assertEqual((await asyncio.wait_for(self.r.start('claude', 'paste'), 5))['why'], 'busy')
            self.r.flow['stage'] = 'url'
            self.assertEqual(self.r._no_card_source('claude'), {'ok': False, 'why': 'no_card_source'})
            self.assertEqual(self.r.flow['stage'], 'url')
            self.assertIs(self.r.flow['_remote'], self.s)
        asyncio.run(go())


class PairedPhone(Base):
    async def wait(self, pred, what):
        for _ in range(600):
            v = pred()
            if v:
                return v
            await asyncio.sleep(.01)
        self.fail('no ' + what)

    def test_phone_started_rescue_card_is_bound_and_names_its_source(self):
        async def go():
            await self.host.on_auth(self.s, 'auth_start', {'t': 'auth_start', 'r': 'rq0312src01', 'kind': 'claude',
                                                           'route': 'setup_token'})
            a = await self.wait(lambda: next(iter(self.host.asks.values()), None), 'confirm card')
            self.assertEqual(a.tool, 'AuthRescue')
            self.assertTrue(a.require_passkey)
            await self.host._answer(self.s, self.ph.answer(self.host._ask_msg(a, self.s), True))
            shown = await self.wait(lambda: next(iter(self.of('elev')), None), 'secret card')
            self.assertEqual(_FakeClaudeFlow.started, ['setup_token'])
            c = self.host.elevate.cards[shown['id']]
            self.assertEqual((c['kind'], c['name']), ('secret', 'CLAUDE_AUTH_CODE'))
            self.assertEqual(c['only'], self.s.device)            # only the remote that started it
            src = shown['envelope']['source']
            self.assertEqual(src.get('channel'), 'phone')
            self.assertIs(src.get('verified'), True)
            self.assertIsNot(src.get('suspicious'), True)
            self.assertNotIn(UNKNOWN, src.get('text', ''))
            self.assertIn('AI 账户登录', src.get('text', ''))
            self.assertIn('你本人', src.get('text', ''))
            await self.settle()
        asyncio.run(go())

    def test_opencode_rescue_key_card_names_its_source(self):
        """Security review F1 (0.31.2 r1): the 紧急修复 OpenCode key card went through provider_runtime.request_key with
        `only` + the paired request but no page, and read 「找不到是谁发起的」 while the main chat was idle."""
        from agentj import bailian, provider_runtime
        from agentj.opencode_provider import NPM
        target = pathlib.Path(self.tmp.name) / 'provider.env'

        async def go():
            with mock.patch.object(provider_runtime, 'key_name', return_value='SYNTH_API_KEY'), \
                    mock.patch.object(provider_runtime, 'configured', return_value={'synth': {'npm': next(iter(NPM.values()))}}), \
                    mock.patch.object(provider_runtime, 'env_path', return_value=str(target)), \
                    mock.patch.object(bailian, 'verify_for',
                                      return_value=('https://example.com/v1/models', 'Authorization: Bearer {value}')):
                await self.host.on_auth(self.s, 'auth_start', {'t': 'auth_start', 'r': 'rq0312src02', 'kind': 'opencode',
                                                               'route': 'provider_key'})
                a = await self.wait(lambda: next(iter(self.host.asks.values()), None), 'confirm card')
                self.assertEqual(a.tool, 'AuthRescue')
                await self.host._answer(self.s, self.ph.answer(self.host._ask_msg(a, self.s), True))
                shown = await self.wait(lambda: next(iter(self.of('elev')), None), 'key card')
                c = self.host.elevate.cards[shown['id']]
                self.assertEqual((c['kind'], c['name']), ('secret', 'SYNTH_API_KEY'))
                self.assertEqual(c['only'], self.s.device)
                src = shown['envelope']['source']
                self.assertEqual(src.get('channel'), 'phone')
                self.assertIs(src.get('verified'), True)
                self.assertIsNot(src.get('suspicious'), True)
                self.assertNotIn(UNKNOWN, src.get('text', ''))
                self.assertIn('AI 账户登录 · 你本人', src.get('text', ''))
                await self.settle()
        asyncio.run(go())


class SetupRealElevator(Base):
    """Security review F2 / N2: the first-run setup cards (setup_native: ai.key, ai.login) on a real Host and Elevator,
    inside the paired request install_assist opens for the owner's signed setup op, with the main chat idle."""
    async def wait(self, pred, what):
        return await PairedPhone.wait(self, pred, what)

    def check(self, shown, name):
        c = self.host.elevate.cards[shown['id']]
        self.assertEqual((c['kind'], c['name'], c['only']), ('secret', name, self.s.device))
        src = shown['envelope']['source']
        self.assertEqual(src.get('channel'), 'phone')
        self.assertIs(src.get('verified'), True)
        self.assertIsNot(src.get('suspicious'), True)
        self.assertNotIn(UNKNOWN, src.get('text', ''))
        self.assertIn('AI 账户登录 · 你本人', src.get('text', ''))

    def paired(self):
        from agentj import provenance
        return provenance.paired_request(lambda: bool(self.host._paired_live(self.s)))

    def test_first_run_api_key_card_names_its_source(self):
        from agentj import elevate, setup_native
        dest = pathlib.Path(self.tmp.name) / 'unit' / 'agentj.env'
        dest.parent.mkdir()

        def card(st, provider):
            return elevate.norm_secret({'name': 'OPENAI_API_KEY', 'purpose': 'Owner API key for openai / 主人的 API 密钥',
                                        'dest': f'env:{dest}#OPENAI_API_KEY'}, st.root)

        async def go():
            platform = setup_native.NativePlatform(self.host)
            with mock.patch.object(setup_native, 'secret_card', card):
                async def run():
                    with self.paired():
                        return await platform.owner_secret_card('openai', self.s.device)
                task = asyncio.ensure_future(run())
                shown = await self.wait(lambda: next(iter(self.of('elev')), None), 'key card')
                self.check(shown, 'OPENAI_API_KEY')
                await self.settle()
                await asyncio.gather(task, return_exceptions=True)
        asyncio.run(go())

    def test_first_run_claude_code_card_names_its_source(self):
        from agentj import setup_native

        class Process:
            def __init__(self, *args): self.rc = None
            def read(self): return 'https://claude.ai/oauth?synthetic=0312'
            def done(self): return self.rc
            def write(self, value): self.rc = 0
            def close(self): self.rc = self.rc if self.rc is not None else 1

        async def go():
            platform = setup_native.NativePlatform(self.host)
            with mock.patch('agentj.setup_login.LoginProcess', return_value=Process()), \
                    mock.patch('agentj.binaries.resolve', return_value={'path': '/fixed/claude'}):
                async def run():
                    with self.paired():
                        return await setup_native.login(platform, 'claude', self.s.device)
                task = asyncio.ensure_future(run())
                shown = await self.wait(lambda: next(iter(self.of('elev')), None), 'code card')
                self.check(shown, 'CLAUDE_AUTH_CODE')
                task.cancel()
                await self.settle()
                await asyncio.gather(task, return_exceptions=True)
        asyncio.run(go())


class SetupLogin(unittest.IsolatedAsyncioTestCase):
    """The first-run 「AI 登录」 step (setup_native.login, P224) asks for the same CLAUDE_AUTH_CODE: same bound, named card."""
    async def asyncSetUp(self):
        import test_install_assist_host as boundary
        import test_install_native as native
        boundary.Boundary.setUp(self)
        self.addCleanup(boundary.Boundary.tearDown, self)
        self.request = boundary.Boundary.request.__get__(self)
        native.Native.native(self)

    async def test_setup_login_card_is_bound_and_names_its_source(self):
        class Process:
            def __init__(self, *args): self.rc = None
            def read(self): return 'https://claude.ai/oauth?synthetic=0312'
            def done(self): return self.rc
            def write(self, value): self.rc = 0
            def close(self): pass
        seen = []

        async def card(c):
            seen.append({k: v for k, v in c.items() if k != 'sink'})
            return c['sink'](bytearray(b'synthetic-code'))
        self.h.elevate.request.side_effect = card
        with mock.patch('agentj.setup_login.LoginProcess', return_value=Process()), \
                mock.patch('agentj.binaries.resolve', return_value={'path': '/fixed/claude'}), \
                mock.patch('agentj.harness.claude_login', return_value=('ok', None)):
            result = await self.runner.run(self.s, self.request('ai.login', {'cli': 'claude'}))
        self.assertTrue(result['ok'], result)
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0]['name'], seen[0]['only'], seen[0].get('settings_origin')),
                         ('CLAUDE_AUTH_CODE', 'owner', 'auth'))


if __name__ == '__main__':
    unittest.main()
