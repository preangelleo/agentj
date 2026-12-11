"""R-0109 R14: the Default Agent's install checklist (S0). Fake-host e2e: zero harnesses → the owner picks Codex on the
existing question card and says 好了 → stand-in installer + login → the REAL switch request/job (probe of the stand-in
codex, fake serve/restart) → doctor receipt ≤ 10 lines → after the first real reply one host notice, exactly once."""
import _hermetic  # noqa: F401,I001
import asyncio
import functools
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_p155_switch_harness import UP, Clock, FakeServe, mk_state  # noqa: E402

from agentj import ai_route, approvals, default_agent_install as dai, default_agent_stuck as ds, harness, switch_harness as sw  # noqa: E402

CODEX = r'''#!/usr/bin/env python3
import json, sys
if sys.argv[1:] == ["--version"]:
    print("codex-cli 0.160.0"); sys.exit(0)
sys.stdin.read()
for e in ({"type": "thread.started"}, {"type": "turn.started"},
          {"type": "item.completed", "item": {"type": "agent_message", "text": "Hello!"}},
          {"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 2}}):
    print(json.dumps(e))
'''
ROWS = [{'id': f'r{i}', 'status': 'ok', 'summary': f'row {i}'} for i in range(25)] + [
    {'id': 'svc', 'status': 'warn', 'summary': 'service not installed'},
    {'id': 'relay', 'status': 'fail', 'summary': 'relay unreachable'}]


def route(region=None, official=('claude', 'codex')):
    res = {'hint': {'region': region}, 'route': 'official' if official else 'kimi', 'available': list(official),
           'signals': {'anthropic': 'ok', 'openai': 'ok'}, 'link': {'link': 'https://www.kimi.com/', 'invite': False}}
    res['guide'] = ai_route.guide(res)
    return res


class Host:
    def __init__(self, st, pick=None):
        self.st, self.lang, self.preferences, self.pick = st, 'zh', {}, pick
        self.cards, self.notices, self.devs, self.decision = [], [], ['phone-1'], 'answer'

    def _approvers(self):
        return list(self.devs)

    async def question(self, qs, gone=None, task=None, meta=None, **kw):
        self.cards.append(qs)
        if self.decision != 'answer':
            return self.decision, None
        if meta is not None:
            meta.update(id='q1', device='phone-1')
        labels = [o['l'] for o in qs[0]['o']]
        return 'answer', [[labels.index(self.pick) + 1]]

    def agent_notice(self, text, **kw):
        self.notices.append((text, kw))


class E2E(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='r14-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.tmp, True))
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        (self.tmp / 'home').mkdir()
        (self.tmp / 'codex-home').mkdir()
        env = {k: v for k, v in os.environ.items() if k.startswith(('AGENTJ_', 'XDG_')) or k in ('LANG', 'TMPDIR')}
        env.update(PATH=f'{self.bin}:/usr/bin:/bin', HOME=str(self.tmp / 'home'), CODEX_HOME=str(self.tmp / 'codex-home'))
        for p in (mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(sw, 'receipt_path', side_effect=lambda name=sw.RECEIPT: self.tmp / 'u' / name)):
            p.start()
            self.addCleanup(p.stop)
        self.st = mk_state(self.tmp, 'opencode')
        self.clock = Clock()
        self.serve = None

    def launch(self, st, argv):
        i = argv.index('switch')
        self.serve = FakeServe(st, st.agent_config()['kind'])
        sw.worker(st, argv[i + 1], None, job=argv[argv.index('--job') + 1], probe=harness.probe, ctl=self.serve,
                  restart=self.serve.restart, status=UP, ready=lambda st, limit: 'idle', sleep=self.clock.sleep,
                  clock=self.clock)

    def ops(self, **kw):
        installs, logins = [], []

        async def install(host, s, step, f):
            installs.append(step['harness'])
            p = self.bin / step['harness']
            p.write_text(CODEX)
            p.chmod(p.stat().st_mode | stat.S_IXUSR)

        async def login(host, s, step, f):
            logins.append(step['harness'])
            (self.tmp / 'codex-home' / 'auth.json').write_text('{}')

        async def doctor(host):
            return ROWS
        o = {'route': lambda host: route(), 'install': install, 'login': login, 'doctor': doctor,
             'switch': functools.partial(dai.switch, launch=self.launch, sleep=self.clock.sleep, clock=self.clock)}
        o.update(kw)
        return o, installs, logins

    def test_zero_to_codex_main(self):
        self.assertEqual(harness.detect()['usable'], [])               # zero harnesses
        host, tr = Host(self.st, pick='Codex'), ds.Tracker()
        ops, installs, logins = self.ops()
        s = dai.new()
        step = asyncio.run(dai.run(host, s, tr, ops))
        self.assertEqual(step, {'step': 'wait_owner', 'harness': 'codex'})
        (q,), = host.cards
        self.assertIn('Claude Code', q['h'])                           # the guide lines, region order
        self.assertEqual([o['l'] for o in q['o']], ['Claude Code', 'Codex', '先这样'])   # soon items: text only
        self.assertIsNone(dai.owner_says(s, '帮我看看日志'))
        self.assertEqual(asyncio.run(dai.run(host, s, tr, ops))['step'], 'wait_owner')
        self.assertEqual(installs, [])                                 # nothing before the owner says done
        self.assertEqual(dai.owner_says(s, '好了'), 'done')

        step = asyncio.run(dai.run(host, s, tr, ops))
        self.assertEqual(step['step'], 'wait_reply')
        self.assertEqual((installs, logins), (['codex'], ['codex']))
        self.assertEqual(self.st.agent_config()['kind'], 'codex')      # switched by the real job
        self.assertEqual(sw.read_receipt(self.st)['status'], 'ok')
        self.assertEqual(self.serve.restarts, 1)
        receipt = s['receipt']
        self.assertLessEqual(len(receipt.splitlines()), 10)
        self.assertIn('Codex', receipt)
        self.assertIn('relay unreachable', receipt)
        self.assertEqual([t for t, _ in host.notices], [receipt])     # the receipt reaches the owner once
        self.assertIsNone(tr.stuck())
        self.assertTrue(all(x.startswith('✓') for x in tr.tried), tr.tried)

        self.assertFalse(hasattr(host, '_da_note'))
        s['replied'] = True                                            # the main harness's first real reply
        self.assertEqual(asyncio.run(dai.run(host, s, tr, ops))['step'], 'idle')
        note = host._da_note
        self.assertIn('安装期已完成：装了 Codex、登录了 Codex', note)
        del host._da_note
        self.assertEqual(asyncio.run(dai.run(host, s, tr, ops))['step'], 'idle')
        self.assertFalse(hasattr(host, '_da_note'))                    # exactly once

    def test_later_sets_opencode_free_and_steps_down(self):
        self.st.set_agent_config('claude', str(self.tmp / 'work'), None, record_root=False)
        host, calls = Host(self.st, pick='先这样'), []

        async def switch(host, s, step, f):
            calls.append(step)
            self.st.set_agent_config('opencode', str(self.tmp / 'work'), 'opencode/free-x', record_root=False)
        ops, installs, _ = self.ops(switch=switch)
        s = dai.new()
        self.assertEqual(asyncio.run(dai.run(host, s, None, ops))['step'], 'idle')
        self.assertEqual(calls, [{'step': 'later', 'harness': 'opencode'}])
        self.assertIn('OpenCode', host._da_note)
        self.assertEqual(installs, [])

    def test_existing_subscription_is_connected_not_sold(self):
        f = {'subs': ['claude'], 'installed': ['claude'], 'logged_in': ['claude'], 'current': None, 'switched': None,
             'guide': route()['guide']}
        s = dai.new()
        self.assertEqual(dai.next_step(s, f), {'step': 'switch', 'harness': 'claude'})   # first install: no main yet
        f.update(current='codex', installed=['claude', 'codex'])     # F3: a main exists (signed out): no switch without a card
        self.assertEqual(dai.next_step(s, f), {'step': 'offer'})
        f.update(current='claude')
        self.assertEqual(dai.next_step(s, f), {'step': 'doctor', 'harness': 'claude'})
        f.update(subs=[], installed=[], logged_in=[], current='opencode')
        self.assertEqual(dai.next_step(s, f), {'step': 'offer'})
        s['pick'] = 'ark'
        s['done'] = True
        self.assertEqual(dai.next_step(s, f)['step'], 'manual')       # key-card plans: the plan's own command
        self.assertIn('--preset ark', dai.next_step(s, f)['cmd'])
        self.assertEqual(dai.owner_says(s, '先这样'), 'later')
        self.assertEqual(dai.next_step(s, f), {'step': 'step_down', 'harness': 'opencode'})

    def test_f1_unpaired_picker_no_install(self):
        host = Host(self.st, pick='Codex')
        ops, installs, _ = self.ops()
        s = dai.new()
        asyncio.run(dai.run(host, s, None, ops))
        self.assertEqual(s['pick_device'], 'phone-1')                  # the signing remote of the pick
        host.devs = []                                                 # unpaired since
        dai.owner_says(s, '好了')
        self.assertEqual(asyncio.run(dai.run(host, s, None, ops))['step'], 'install')
        self.assertEqual(installs, [])
        calls = []

        class NP:
            def __init__(self, h):
                pass

            async def install(self, *a):
                calls.append(a)
                return True
        host.devs = ['phone-1']
        with mock.patch('agentj.setup_native.NativePlatform', NP):
            self.assertIsNone(asyncio.run(dai.install(host, s, {'step': 'install', 'harness': 'codex'}, {})))
        self.assertEqual(calls, [('codex', 'official', 'phone-1')])  # the public owner-checked install

    def test_f2_card_says_it_installs(self):
        host = Host(self.st, pick='Codex')
        ops, _, _ = self.ops()
        asyncio.run(dai.run(host, dai.new(), None, ops))
        qs = host.cards[0]
        say = '选它后，你回「好了」，我会在这台 Agent J 主机上从官方源安装 Codex 命令行'
        self.assertIn(say, qs[0]['o'][1]['d'])
        bare = [{**qs[0], 'o': [{**o, 'd': o['d'].replace(say, '')} for o in qs[0]['o']]}]
        self.assertNotEqual(approvals.question_digest(qs), approvals.question_digest(bare))   # signed with the card

    def test_n_offer_again_after_no_device(self):
        host = Host(self.st, pick='Codex')
        host.decision = 'no_device'
        ops, _, _ = self.ops()
        s = dai.new()
        self.assertEqual(asyncio.run(dai.run(host, s, None, ops)), {'step': 'offer'})
        self.assertFalse(s['offered'])
        host.decision = 'answer'
        self.assertEqual(asyncio.run(dai.run(host, s, None, ops))['step'], 'wait_owner')
        self.assertEqual(len(host.cards), 2)
        for w in ('later', 'ready', 'Ready'):
            self.assertIsNone(dai.owner_says(dai.new(), w))

    def test_f5_later_needs_zero_retention(self):
        from agentj import fallback
        host, s = Host(self.st), dai.new()
        req = mock.Mock(return_value={'ok': True, 'complete': True, 'privacy': 'P-NOTE'})
        det = {'harnesses': [{'name': 'opencode', 'installed': True,
                              'free_models': ['opencode/mimo-v3-free', 'opencode/big-pickle']}]}
        step = {'step': 'later', 'harness': 'opencode'}
        with mock.patch.object(harness, 'detect', return_value=det), mock.patch.object(sw, 'request', req), \
                mock.patch.object(fallback, 'zero_retention_today', return_value=set()):
            self.assertEqual(asyncio.run(dai.switch(host, s, step, {})), 'manual')
            req.assert_not_called()
            det['harnesses'][0]['free_models'].append('opencode/deepseek-v4.1-flash-free')
            self.assertEqual(asyncio.run(dai.switch(host, s, step, {})), 'manual')   # F5': no daily terms check, no switch
            req.assert_not_called()
        with mock.patch.object(harness, 'detect', return_value=det), mock.patch.object(sw, 'request', req), \
                mock.patch.object(fallback, 'zero_retention_today', return_value={'opencode/deepseek-v4.1-flash-free'}):
            self.assertIsNone(asyncio.run(dai.switch(host, s, step, {})))
        self.assertEqual(req.call_args[0][1:3], ('opencode', 'opencode/deepseek-v4.1-flash-free'))
        self.assertEqual(host.notices, [('P-NOTE', {})])              # the privacy note reaches the owner

    def test_repeated_install_failure_one_report_card(self):
        host, tr = Host(self.st, pick='Codex'), ds.Tracker()

        async def install(host, s, step, f):
            return 'install_failed'
        ops, _, _ = self.ops(install=install)
        s = dai.new()
        asyncio.run(dai.run(host, s, tr, ops))
        dai.owner_says(s, '好了')
        for _ in range(3):
            self.assertEqual(asyncio.run(dai.run(host, s, tr, ops))['step'], 'install')
        self.assertEqual(tr.stuck(), 'repeated')
        host.pick, sent = '不用了', []
        self.assertEqual(asyncio.run(ds.report(host, tr, send=lambda h, d: sent.append(d))), 'close')
        self.assertIsNone(asyncio.run(ds.report(host, tr)))
        self.assertEqual((len(host.cards), sent), (2, []))             # offer card + one report card


if __name__ == '__main__':
    unittest.main()
