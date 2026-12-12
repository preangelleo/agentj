"""R-0109 R2: Default Agent (默认助手) session shell — layer 0 of the P401 fallback, owner turns only, fenced OpenCode on the
P401 free model in throwaway XDG dirs, authority ≤ the main session, labelled replies, no model / provider names."""
import _hermetic  # noqa: F401
import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import approval_level, default_agent as da, fallback, provenance

FREE = 'opencode/glm-5.3-flash-free'
REAL_FREE_MODEL = da.free_model
REAL_ADAPTER = da.adapter_class
REAL_ZERO = fallback.zero_retention_today
DS = 'opencode/deepseek-v4.1-flash-free'


class Host:
    def __init__(self, tmp, error=''):
        self.logged = []
        self.st = SimpleNamespace(root=Path(tmp), perm_dir=Path(tmp) / 'perm', log=lambda e, **k: self.logged.append((e, k)))
        self.preferences = {'approval': {'level': 'standard'}}
        self.lang = 'zh'
        self.cur_failed, self._fallback_used, self._fallback_error = True, False, error
        self.notices, self.texts, self.asks = [], [], []
        self.turn_lock = asyncio.Lock()
        self.meter_state = {}
        self.agent_cfg = {'kind': 'claude', 'dir': tmp, 'fence': False, 'docker': True, 'follow_harness': True,
                          'high_risk_warnings': False, 'model': 'claude-x'}

    def stopped(self):
        return False

    def agent_notice(self, text, **_):
        self.notices.append(text)

    def agent_text(self, text):
        self.texts.append(text)

    def turn_failed(self):
        self.cur_failed = True

    async def ask(self, tool, inp, gone=None, **kw):
        self.asks.append((tool, inp, kw, provenance.untrusted_turn(self.agent)))
        return {'behavior': 'deny', 'message': 'no'}


def owner_agent(host, text='帮我看看怎么了'):
    a = SimpleNamespace(kind='claude', cfg=host.agent_cfg, halting=False, host=host,
                        cur_send=SimpleNamespace(source=provenance.phone(), text=text))
    host.agent = a
    return a


class FakeOC:
    made = []

    def __init__(self, host, cfg, persist=True):
        self.host, self.cfg, self.persist = host, cfg, persist
        self.prompts, self.proc, self.tasks, self.cur_send = [], None, set(), None
        FakeOC.made.append(self)

    async def turn(self, text):
        self.prompts.append(text)
        self.host.agent_text('我先跑一下 agentj doctor。')

    async def _stop_control_paths(self):
        pass

    async def halt(self, clear_queue=True):
        self.halted = True


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(dir=os.environ.get('AGENTJ_TEST_TMP'))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        os.environ['AGENTJ_SCRATCH_DIR'] = self.tmp + '/scratch'
        self.addCleanup(os.environ.pop, 'AGENTJ_SCRATCH_DIR', None)
        FakeOC.made = []
        p = [patch.object(da, 'free_model', lambda host: FREE), patch.object(da, 'adapter_class', lambda: FakeOC),
             patch.object(da, 'TICK', 3600), patch.object(fallback, 'zero_retention_today', lambda: {FREE})]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    async def asyncTearDown(self):
        s = getattr(getattr(self, 'host', None), '_da', None)
        if s is not None:
            await s.end()


class TakeOver(Base):
    async def test_429_notice_within_five_seconds_and_no_p401(self):
        self.host = h = Host(self.tmp, 'API Error: 429 Too Many Requests')
        a = owner_agent(h)
        t0 = time.monotonic()
        with patch.object(fallback, 'diagnose') as diag:
            await fallback.after_failure(h, a)
        self.assertLess(time.monotonic() - t0, 5)
        diag.assert_not_called()
        self.assertIsNotNone(h._da)
        line = h.notices[0]
        self.assertIn('Claude', line)
        self.assertIn('默认助手先帮你处理', line)
        self.assertNotRegex(line, r'(?i)deepseek|openrouter|glm|qwen|kimi|opencode')

    async def test_five_hour_window_names_the_reset(self):
        at = time.localtime(time.time() + 7200)
        self.host = h = Host(self.tmp, "You've hit your session limit · resets " + time.strftime('%I%p', at).lstrip('0').lower())
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose'):
            await fallback.after_failure(h, a)
        self.assertIn('5 小时限额', h.notices[0])
        self.assertIn('恢复', h.notices[0])

    async def test_unclassified_failure_keeps_p401(self):
        self.host = h = Host(self.tmp, 'something odd happened')
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose', return_value='reply') as diag:
            await fallback.after_failure(h, a)
        diag.assert_called_once()
        self.assertIsNone(getattr(h, '_da', None))

    async def test_not_an_owner_turn_never_takes_over(self):
        self.host = h = Host(self.tmp, 'API Error: 429')
        a = owner_agent(h)
        a.cfg = dict(a.cfg, _workflow_ceo=True)
        await fallback.after_failure(h, a)
        self.assertIsNone(getattr(h, '_da', None))
        b = owner_agent(h)
        b.cur_send.source = {'kind': 'unknown', 'role': 'group'}
        h._fallback_used = False
        with patch.object(fallback, 'diagnose'):
            await fallback.after_failure(h, b)
        self.assertIsNone(getattr(h, '_da', None))


class Session(Base):
    async def started(self):
        self.host = h = Host(self.tmp, 'API Error: 429')
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose'):
            await fallback.after_failure(h, a)
        h._fallback_used = False
        return h, a

    async def test_next_owner_message_goes_to_default_agent_labelled(self):
        h, a = await self.started()
        a.cur_send = SimpleNamespace(source=provenance.phone(), text='为什么连不上？')
        with patch('agentj.compactprep.decorate', lambda *x: self.fail('main harness got the message')):
            self.assertIsNone(await da.route(a, a.cur_send))
        oc = FakeOC.made[0]
        self.assertTrue(oc.prompts[0].endswith('为什么连不上？'))
        self.assertIn('agentj doctor', oc.prompts[0])
        self.assertNotIn('429', oc.prompts[0].split('\n\n')[-1])       # the failed task is never replayed
        self.assertEqual(h.texts, ['默认助手：我先跑一下 agentj doctor。'])
        self.assertTrue(h._fallback_used)                               # P401 stays out of the stand-in's turns

    async def test_narrower_config_and_main_level_unchanged(self):
        h, a = await self.started()
        before = (dict(h.agent_cfg), approval_level.level(h.preferences, h.st))
        await da.route(a, SimpleNamespace(source=provenance.phone(), text='看看'))
        cfg = FakeOC.made[0].cfg
        self.assertEqual((cfg['fence'], cfg['docker'], cfg['follow_harness'], cfg['high_risk_warnings']), (True, False, False, True))
        self.assertEqual(cfg['model'], FREE)
        self.assertFalse(FakeOC.made[0].persist)
        self.assertTrue(cfg['dir'].startswith(self.tmp + '/scratch/'))
        self.assertEqual((dict(h.agent_cfg), approval_level.level(h.preferences, h.st)), before)

    async def test_non_owner_message_stays_with_main(self):
        h, a = await self.started()
        a.cur_send = SimpleNamespace(source={'kind': 'unknown', 'role': 'group'}, text='hi')
        with patch('agentj.compactprep.decorate', lambda ag, s: 'main:' + s.text):
            self.assertEqual(await da.route(a, a.cur_send), 'main:hi')
        self.assertEqual(FakeOC.made, [])

    async def test_unavailable_falls_back_and_stays_quiet(self):
        h, a = await self.started()
        def broken():
            raise OSError('no opencode')
        with patch.object(da, 'adapter_class', broken), patch('agentj.compactprep.decorate', lambda ag, s: s.text):
            self.assertEqual(await da.route(a, a.cur_send), '帮我看看怎么了')
        self.assertIsNone(h._da)
        self.assertFalse(h._fallback_used)
        h.cur_failed, h._fallback_error = True, 'API Error: 429'
        with patch.object(fallback, 'diagnose', return_value='p401') as diag:
            await fallback.after_failure(h, a)
        diag.assert_called_once()                                       # no immediate re-take-over loop

    async def test_adapter_notices_hide_model_and_set_nothing(self):
        h, a = await self.started()
        proxy, n = da._Host(h, h._da), len(h.notices)
        proxy.agent_notice('模型 opencode/deepseek-v4.1-flash-free 没有回复')
        proxy.agent_notice('second')
        self.assertEqual(len(h.notices), n + 1)
        self.assertNotRegex(h.notices[-1], r'(?i)deepseek|opencode')
        self.assertFalse(proxy.set_model('x'))
        self.assertFalse(proxy.owner_failure('x'))


class Egress(Base):
    """CEO 12-12: owner messages and tool output may only reach a terms-verified zero-retention free model."""
    async def case(self, approved, skip=()):
        self.host = h = Host(self.tmp, 'API Error: 429')
        h.preferences['agent'] = {'fallback_skip': list(skip)}
        a = owner_agent(h)
        with patch.object(da, 'free_model', REAL_FREE_MODEL), \
                patch.object(fallback, 'free_models', lambda exe: ['opencode/deepseek-v4.1-flash-free', FREE]), \
                patch.object(fallback, 'zero_retention_today', lambda: set(approved)), \
                patch.object(fallback, 'diagnose', return_value='p401') as diag:
            await fallback.after_failure(h, a)
            if getattr(h, '_da', None) is not None:
                await da.route(a, SimpleNamespace(source=provenance.phone(), text='看看'))
        return h, diag

    async def test_no_zero_retention_model_no_takeover(self):
        h, diag = await self.case(())
        self.assertIsNone(getattr(h, '_da', None))
        diag.assert_called_once()
        self.assertEqual(h.texts, ['p401'])
        self.assertEqual(FakeOC.made, [])
        self.assertFalse([n for n in h.notices if '默认助手' in n])   # 0.31.13 V2: unavailable → nothing announced

    async def test_zero_retention_model_is_the_one_used(self):
        h, diag = await self.case({FREE})
        diag.assert_not_called()
        self.assertEqual(FakeOC.made[0].cfg['model'], FREE)   # never an unverified model (DeepSeek is listed first)

    async def test_fallback_skip_still_applies(self):
        h, diag = await self.case({FREE}, skip=('glm',))
        self.assertIsNone(getattr(h, '_da', None))
        diag.assert_called_once()


    async def terms_case(self, page, skip=()):
        self.host = h = Host(self.tmp, 'API Error: 429')
        h.preferences['agent'] = {'fallback_skip': list(skip)}
        a = owner_agent(h)
        prev = fallback._terms_cache
        self.addCleanup(setattr, fallback, '_terms_cache', prev)
        fallback._terms_cache = None
        with patch.object(da, 'free_model', REAL_FREE_MODEL), patch.object(fallback, 'free_models', lambda exe: [DS, FREE]), \
                patch.object(fallback, 'zero_retention_today', REAL_ZERO), patch.object(fallback, 'fetch_terms', lambda: page), \
                patch.object(fallback, 'diagnose', return_value='p401') as diag:
            await fallback.after_failure(h, a)
            if getattr(h, '_da', None) is not None:
                await da.route(a, SimpleNamespace(source=provenance.phone(), text='看看'))
        return h, diag

    async def test_terms_page_with_only_the_deepseek_sentence(self):
        """CEO 12-12: the page now names DeepSeek V4.1 Flash Free (verbatim sentence) and no longer GLM-5.3-Flash Free."""
        page = ('DeepSeek V4.1 Flash Free is free on OpenCode for a limited time. Its provider follows a zero-retention policy '
                'and does not use your data for model training.')
        h, diag = await self.terms_case(page)
        diag.assert_not_called()
        self.assertEqual(FakeOC.made[0].cfg['model'], DS)
        with patch.object(fallback, 'free_models', lambda exe: [DS, FREE]), patch.object(fallback, 'zero_retention_today', REAL_ZERO):
            self.assertEqual(fallback.free_chain(h.st, 'zh', None, 'oc', h.preferences)[1], [DS])   # P401 tries it once
        FakeOC.made = []
        h, diag = await self.terms_case(page, skip=('deepseek',))                  # the owner's skip still wins
        self.assertIsNone(getattr(h, '_da', None))
        diag.assert_called_once()
        h, diag = await self.terms_case(page.replace('V4.1', 'V4.2'))                # no other version, no widening
        self.assertIsNone(getattr(h, '_da', None))


class Review(Base):
    """Security review 12-12 FIX-1…6 and the notice NIT."""
    started = Session.started
    async def test_taint_reaches_the_main_agent_before_the_card(self):
        from agentj import trust_taint
        h, a = await self.started()
        await da.route(a, SimpleNamespace(source=provenance.phone(), text='看看'))
        trust_taint.mark(h._da.oc, 'web')
        self.assertIsNone(trust_taint.tainted(a))
        seen = []
        h.ask = lambda *x, **k: seen.append(trust_taint.tainted(a)) or asyncio.sleep(0, {'behavior': 'deny'})
        await da._Host(h, h._da).ask('Bash', {'command': 'ls'})
        self.assertEqual(seen[0]['kind'], 'web')                        # marked before the card path runs

    async def test_emergency_stop_ends_the_stand_in(self):
        from agentj.agent import Agent
        h, a = await self.started()
        await da.route(a, SimpleNamespace(source=provenance.phone(), text='看看'))
        s, oc = h._da, FakeOC.made[0]
        a.q, a.status, a.proc = asyncio.Queue(), 'idle', None
        await Agent.halt(a, clear_queue=True)
        await asyncio.sleep(0)
        self.assertIsNone(h._da)
        self.assertTrue(getattr(oc, 'halted', False))
        self.assertTrue(s.watch.cancelled())

    async def test_estop_after_a_harness_switch_ends_the_stand_in(self):
        from agentj.agent import Agent
        h, a = await self.started()
        b = SimpleNamespace(host=h, q=asyncio.Queue(), status='idle', proc=None)     # the newly switched-to main harness
        h.agent = b
        await Agent.halt(b, clear_queue=True)
        self.assertIsNone(h._da)

    async def test_opencode_v1_never_takes_over(self):
        """FIX-B: parent-config behaviour of OpenCode 1.x is not live-checked, so it fails closed to P401."""
        from agentj import agent_opencode, harness
        for version, takes in (('1.4.0', False), ('2.4.5', True)):
            self.host = h = Host(self.tmp, 'API Error: 429')
            with patch.object(da, 'adapter_class', REAL_ADAPTER), patch.object(agent_opencode, '_bin', lambda *x: '/bin/true'), \
                    patch.object(harness, 'selected_version', lambda *x: version), \
                    patch.object(fallback, 'diagnose', return_value='p401') as diag:
                await fallback.after_failure(h, owner_agent(h))
                adapter = REAL_ADAPTER()
            self.assertEqual(getattr(h, '_da', None) is not None, takes, version)
            self.assertEqual(diag.called, not takes, version)
            if not takes:
                self.assertFalse(any('默认助手' in n for n in h.notices))
            else:
                self.assertTrue(issubclass(adapter, __import__('agentj.agent_opencode2').agent_opencode2.OpenCodeV2Agent))
                await h._da.end()

    async def test_switching_off_ends_a_live_session(self):
        h, a = await self.started()
        h.preferences['agent'] = {'default_agent': False}
        with patch('agentj.compactprep.decorate', lambda ag, s: 'main:' + s.text):
            self.assertEqual(await da.route(a, a.cur_send), 'main:帮我看看怎么了')
        self.assertIsNone(h._da)
        self.assertEqual(FakeOC.made, [])

    async def test_terms_gone_mid_session_falls_back(self):
        h, a = await self.started()
        with patch.object(fallback, 'zero_retention_today', set), \
                patch('agentj.compactprep.decorate', lambda ag, s: 'main:' + s.text):
            self.assertEqual(await da.route(a, a.cur_send), 'main:帮我看看怎么了')
        self.assertIsNone(h._da)
        self.assertEqual(FakeOC.made, [])

    def test_unwritable_mark_shows_the_notice(self):
        self.assertFalse(da._told(SimpleNamespace(root=Path(self.tmp) / 'gone' / 'deeper')))

    async def test_swallowed_adapter_notice_is_logged(self):
        h, a = await self.started()
        da._Host(h, h._da).agent_notice('fence refused a self-update')
        self.assertIn(('default_agent_notice', {'text': 'fence refused a self-update'}), h.logged)


class RealAdapter(Base):
    """Security review 12-12: the real adapter class, its real launch environment and the real session rules."""
    def adapter(self, base):
        self.host = h = Host(self.tmp)
        a = owner_agent(h)
        s = da.Session(h, a, {'signal': 'S1', 'reason': 'rate_limit_429', 'retry_at': None}, FREE)
        s.home = self.tmp
        os.makedirs(self.tmp + '/work', exist_ok=True)
        oc = type('X', (da._OC, base), {})(da._Host(h, s), s.cfg(FREE), persist=False)
        oc.da_home, s.oc = self.tmp, oc
        return h, a, s, oc

    async def test_launch_environment_carries_no_key(self):
        """BLOCK-1: plan keys, provider keys, configured key names and AGENTSRELAY_* never reach the stand-in's process."""
        from agentj import agent_opencode as m, harness, fence, provider_runtime
        from agentj.agent_opencode2 import OpenCodeV2Agent
        keys = {*fence.PLAN_KEY_ENV, *harness.OPENCODE_KEY_ENV, 'AGENTSRELAY_API_KEY', 'AGENTSRELAY_BASE_URL', 'OWNPROV_CRED'}
        conf = {'ownprov': {'options': {'apiKey': '{env:OWNPROV_CRED}'}}}
        for base, version in ((m.OpenCodeAgent, '1.4.0'), (OpenCodeV2Agent, '2.4.5')):
            h, a, s, oc = self.adapter(base)
            seen = {}

            async def spawn(*argv, env=None, **_):
                seen.update(env)
                raise OSError('stop here')

            async def same(argv):
                return argv

            async def nothing():
                pass
            proxy = {'HTTPS_PROXY': 'http://user:pw-canary@127.0.0.1:8', 'http_proxy': 'http://127.0.0.1:8'}
            with patch.dict(os.environ, {**{k: 'fake-value' for k in keys}, **proxy}), \
                    patch.object(provider_runtime, 'configured', lambda: conf), \
                    patch.object(m, '_bin', lambda *x: '/bin/true'), patch.object(harness, 'selected_version', lambda *x: version), \
                    patch('agentj.olares_runtime.prepare', lambda *x: True), patch.object(oc, 'start_refused', lambda: False), \
                    patch.object(oc, '_prepare_control_paths', nothing), patch.object(oc, 'authorized_launch_argv', same), \
                    patch.object(asyncio, 'create_subprocess_exec', spawn):
                self.assertFalse(await oc._spawn_native())
            self.assertIn('OPENCODE_SERVER_PASSWORD', seen, base)              # the real chain ran up to the exec
            self.assertEqual(sorted(keys & set(seen)), [], base)
            self.assertFalse(any('pw-canary' in v for v in seen.values()), base)    # NIT-3: no proxy userinfo
            self.assertNotIn('HTTPS_PROXY', seen, base)          # 0.31.13 re-review N-c: a value with credentials is dropped
            self.assertEqual(seen.get('http_proxy'), 'http://127.0.0.1:8', base)

    async def test_foreign_session_stops_the_server(self):
        """FIX-A (a): a session that is neither ours nor our child (e.g. made with the server password) is tampering."""
        from agentj.agent_opencode import OpenCodeAgent
        from agentj.agent_opencode2 import OpenCodeV2Agent
        for base, ev in ((OpenCodeAgent, lambda i, par: {'type': 'session.created', 'properties': {'info': {'id': i, 'parentID': par}}}),
                         (OpenCodeV2Agent, lambda i, par: {'type': 'session.created', 'data': {'sessionID': i, 'parentID': par}})):
            h, a, s, oc = self.adapter(base)
            killed = []

            async def kill(p):
                killed.append(p)
            oc.sid, oc.proc, oc._kill = 'ses_1', SimpleNamespace(returncode=0), kill
            oc.on_event(ev('ses_1', None))
            oc.on_event(ev('ses_kid', 'ses_1'))                                     # our own sub-agent: fine
            await asyncio.sleep(0)
            self.assertEqual(killed, [], base)
            oc.on_event(ev('ses_evil', None))
            await asyncio.sleep(0)
            self.assertEqual(len(killed), 1, base)
            self.assertIn(('agent_tamper', {'agent': 'opencode', 'reason': 'foreign_session'}), h.logged)

    async def test_planted_config_refuses_a_restart(self):
        """FIX-A (b): the config dir lives in the writable work dir — only Agent J's own plugin may be there at a (re)start."""
        from agentj.agent_opencode2 import OpenCodeV2Agent
        h, a, s, oc = self.adapter(OpenCodeV2Agent)
        own = Path(self.tmp, 'work/.opencode/plugins/agentj-dispatch')
        own.mkdir(parents=True)
        (own / 'index.js').write_text('// ours')
        self.assertFalse(oc.start_refused())
        for planted in ('work/.opencode/plugins/x.js', 'work/.opencode/opencode.json', 'work/.opencode/plugins/agentj-dispatch/b.js'):
            p = Path(self.tmp, planted)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('planted')
            self.assertTrue(oc.start_refused(), planted)
            p.unlink()
            self.assertFalse(oc.start_refused(), planted)
        xdg = Path(self.tmp, 'config/opencode/plugins/y.js')                       # XDG config: emptied before every start
        xdg.parent.mkdir(parents=True)
        xdg.write_text('planted')
        self.assertFalse(oc.start_refused())
        self.assertFalse(Path(self.tmp, 'config').exists())
        home_oc = Path(self.tmp, '.opencode/plugins/z.js')                         # FIX-C: OPENCODE_TEST_HOME/.opencode is config too
        home_oc.parent.mkdir(parents=True)
        home_oc.write_text('planted')
        self.assertFalse(oc.start_refused())
        self.assertFalse(Path(self.tmp, '.opencode').exists())
        Path(self.tmp, '.opencode').symlink_to(self.tmp + '/work')
        self.assertTrue(oc.start_refused())
        Path(self.tmp, '.opencode').unlink()
        Path(self.tmp, 'config').symlink_to(self.tmp + '/work')
        self.assertTrue(oc.start_refused())
        Path(self.tmp, 'config').unlink()
        (own / 'index.js').unlink()
        (own / 'index.js').symlink_to(self.tmp + '/elsewhere.js')
        self.assertTrue(oc.start_refused())
        self.assertIn(('agent_tamper', {'agent': 'opencode', 'reason': 'config_dir'}), h.logged)

    async def test_real_rules_ask_before_a_shell_command(self):
        """BLOCK-2: over OpenCode's own allow-all defaults, the stand-in's session rules make printenv an owner card."""
        from agentj.agent_opencode import OpenCodeAgent, evaluate
        from agentj.agent_opencode2 import OpenCodeV2Agent, rules_from_v2
        from fakeopencode import DEFAULT_RULES
        for base in (OpenCodeAgent, OpenCodeV2Agent):
            h, a, s, oc = self.adapter(base)
            oc.rules = list(DEFAULT_RULES)                              # what the native path would post: allow-all

            class Client:
                posted = None

                async def request(self, method, path, body=None, **_):
                    if method == 'POST':
                        Client.posted = body.get('permission', body.get('permissions'))
                    return 200, {'id': 'ses_1', 'permission': Client.posted, 'data': {'id': 'ses_1', 'permissions': Client.posted}}
            oc.client = Client()
            await oc._attach()
            rules = rules_from_v2(Client.posted) if oc.v2 else Client.posted
            self.assertEqual(evaluate('bash', 'printenv', DEFAULT_RULES, rules), 'ask', base)
            self.assertEqual(evaluate('bash', 'rm -rf ~/x', DEFAULT_RULES, rules), 'ask', base)
            self.assertNotEqual(evaluate('webfetch', 'https://example.com/x', DEFAULT_RULES, rules), 'allow', base)
            self.assertEqual(evaluate('task', 'general', DEFAULT_RULES, rules), 'deny', base)
            self.assertEqual(evaluate('read', 'notes.md', DEFAULT_RULES, rules), 'allow', base)
            oc.cur_send = a.cur_send                                    # the ask those rules produce → the owner's card path
            gone = asyncio.get_running_loop().create_future()
            await oc._decide('per_1', {'permission': 'bash', 'patterns': ['printenv'], 'metadata': {'command': 'printenv'},
                                       'sessionID': 'ses_1'}, gone)
            tool, inp, kw, untrusted = h.asks[-1]
            self.assertEqual((tool, inp['command']), ('Bash', 'printenv'))
            self.assertNotIn('background', kw)
            self.assertEqual(kw.get('origin'), '默认助手 / Default Agent')     # FIX-7: the card names who asked
            self.assertFalse(untrusted)
            self.assertFalse(oc._switch('2.4.5'))
            self.assertFalse(oc.own_turns())
            argv = oc.argv(4567)
            for k in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
                self.assertIn(f'XDG_{k}_HOME={self.tmp}/{k.lower()}', argv)
            # FIX-8 (live, OpenCode 2.4.5): config / plugins in the scratch cwd's parents (~/.opencode, ~/opencode.json) load
            # unless project config is off; our own control plugin then loads from the explicit config dir
            self.assertIn('OPENCODE_DISABLE_PROJECT_CONFIG=1', argv)
            self.assertIn(f'OPENCODE_CONFIG_DIR={self.tmp}/work/.opencode', argv)

    def test_never_a_switch_target(self):
        from agentj import harness, switch_harness
        self.assertNotIn('default', harness.SUPPORTED)
        self.assertTrue(all('default' not in k for k in switch_harness.KINDS))


if __name__ == '__main__':
    unittest.main()
