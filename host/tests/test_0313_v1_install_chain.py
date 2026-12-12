"""0.31.13 V1 + N1 (R-0109 install chain): the CLI R14 installs from the official source lands in
~/.local/share/agentj-setup/npm/bin; the ONE executable lookup (binaries.resolve → harness.detect, switch_quick.installed,
the adapters, setup_native.login) sees it, so the next run after the install is the login step; an owner turn the
checklist consumes without showing anything still gets one true line (never an empty reply); the install worker keeps the
service env-file location (XDG_CONFIG_HOME, AGENTJ_SERVICE_NAME)."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import shutil
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_0312_r14_install_assist import route  # noqa: E402
from test_0312_r14_r15_wiring import FakeOC, Host, agent  # noqa: E402
from test_p155_switch_harness import mk_state  # noqa: E402

from agentj import binaries, default_agent as da, default_agent_install as dai, harness, service, switch_quick  # noqa: E402
from agentj import setup_native  # noqa: E402

CLAUDE = '#!/bin/sh\necho "2.1.341 (Claude Code)"\n'


class Chain(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='v1-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / 'bin').mkdir()
        self.home = self.tmp / 'home'
        self.home.mkdir()
        env = {k: v for k, v in os.environ.items() if k.startswith('AGENTJ_') or k in ('LANG', 'TMPDIR')}
        env.update(PATH=f"{self.tmp / 'bin'}:/usr/bin:/bin", HOME=str(self.home),
                   **{f'XDG_{k}_HOME': str(self.tmp / 'xdg' / k.lower()) for k in ('CONFIG', 'DATA', 'STATE', 'CACHE')})
        for k in [k for k in env if k.endswith('_BIN')]:
            env.pop(k)
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.st = mk_state(self.tmp, 'claude')

    def put(self):
        """What setup_native.worker leaves behind: the npm prefix of the official install, nothing on PATH."""
        b = self.home / '.local/share/agentj-setup/npm/bin'
        b.mkdir(parents=True, exist_ok=True)
        (b / 'claude').write_text(CLAUDE)
        (b / 'claude').chmod(0o755)
        return str(b / 'claude')

    def test_one_lookup_sees_the_install_prefix(self):
        self.assertIsNone(binaries.resolve('claude')['path'])
        p = self.put()
        self.assertEqual(binaries.resolve('claude')['path'], p)
        rec = next(h for h in harness.detect()['harnesses'] if h['name'] == 'claude')
        self.assertTrue(rec['installed'])
        self.assertEqual(rec['executable'], p)
        self.assertEqual(switch_quick.installed(['claude', 'codex']), ['claude'])
        q = self.tmp / 'bin' / 'claude'                              # PATH still wins over the setup prefix
        q.write_text(CLAUDE)
        q.chmod(q.stat().st_mode | stat.S_IXUSR)
        self.assertEqual(binaries.resolve('claude')['path'], str(q))

    def test_after_install_the_next_step_is_login(self):
        host, installs, logins = Host(self.st, pick='Claude Code'), [], []

        async def install(host, s, step, f):
            installs.append(step['harness'])
            self.put()

        async def login(host, s, step, f):
            logins.append(step['harness'])
            host.agent_notice('login card')
            return 'pending'
        ops = {'route': lambda host: route(), 'install': install, 'login': login}
        s = dai.new()
        self.assertEqual(asyncio.run(dai.run(host, s, None, ops))['step'], 'wait_owner')
        dai.owner_says(s, '好了')
        step = asyncio.run(dai.run(host, s, None, ops))              # real facts(): harness.detect()
        self.assertEqual(step, {'step': 'login', 'harness': 'claude'})
        self.assertEqual((installs, logins), (['claude'], ['claude']))
        self.assertEqual(s['installed'], ['Claude Code'])


class FencedProbe(unittest.TestCase):
    @unittest.skipUnless(shutil.which('bwrap'), 'no bwrap')
    def test_fence_argv_makes_the_missing_permission_folder(self):
        from agentj import fence
        from agentj.state import State
        tmp = pathlib.Path(tempfile.mkdtemp(prefix='v1f-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / 'state').mkdir(mode=0o700)
        (tmp / 'home').mkdir()
        st = State(tmp / 'state')
        self.assertFalse(st.perm_dir.exists())                     # serve makes it only with a configured Agent
        with mock.patch.dict(os.environ, {'HOME': str(tmp / 'home')}):
            a = fence.bwrap_argv(st, str(tmp / 'home'), home=str(tmp / 'home'))
        self.assertTrue(st.perm_dir.is_dir())
        self.assertEqual(stat.S_IMODE(st.perm_dir.stat().st_mode), 0o700)
        self.assertIn(['--bind', str(st.perm_dir), str(st.perm_dir)], [a[i:i + 3] for i in range(len(a))])


class NoEmptyReply(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='v1e-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = mk_state(self.tmp, 'claude')
        for p in (mock.patch.object(da, 'adapter_class', lambda: FakeOC),
                  mock.patch.dict(os.environ, {'AGENTJ_SCRATCH_DIR': str(self.tmp / 'scratch')}),
                  mock.patch('agentj.fallback.zero_retention_today', lambda: {'m'})):
            p.start()
            self.addCleanup(p.stop)

    async def session(self, step):
        host = Host(self.st)
        host.turn_shown = False
        a = agent(host, '好了')
        s = da.Session(host, a, {'signal': 'S0', 'reason': 'no_harness', 'retry_at': None}, 'm')
        s.inst = {**dai.new(), 'pick': 'claude', 'done': True}
        host._da = s

        async def install():                                         # the checklist ran, nothing reached the owner
            s.step = step
        s.install = install
        return host, a

    async def test_consumed_turn_says_something_true(self):
        for step, word in (('install', '安装 Claude Code'), ('login', '登录 Claude Code'), ('offer', '安装助手')):
            host, a = await self.session(step)
            self.assertIsNone(await da.route(a, a.cur_send))
            self.assertEqual(len(host.notices), 1, step)
            self.assertIn(word, host.notices[0])
            self.assertTrue(host.notices[0].strip())

    async def test_shown_turn_adds_nothing(self):
        host, a = await self.session('login')
        host.turn_shown = True
        self.assertIsNone(await da.route(a, a.cur_send))
        self.assertEqual(host.notices, [])

    async def test_stand_in_silence_gets_the_fail_line(self):
        host, a = await self.session('login')
        host._da.inst = None
        a.cur_send.text = '帮我看看日志'
        self.assertIsNone(await da.route(a, a.cur_send))
        self.assertEqual(host.notices, [da.TEXT['zh']['fail']])


class WorkerEnv(unittest.IsolatedAsyncioTestCase):
    async def test_worker_keeps_the_service_env_file(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix='n1-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, tmp, True)
        seen = {}

        async def owned(argv, *, env, cwd, timeout, **kw):
            seen.update(env)
            return 0
        env = {'HOME': str(tmp / 'home'), 'PATH': '/usr/bin:/bin', 'XDG_CONFIG_HOME': str(tmp / 'cfg'),
               'AGENTJ_SERVICE_NAME': 'agentj-n1test', 'AGENTJ_TEST': '1'}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(setup_native, 'owned_process', owned):
            host = SimpleNamespace(st=SimpleNamespace(root=tmp))
            self.assertTrue(await setup_native.NativePlatform(host)._worker('install', 'claude', 'official'))
            want = service.env_file(service.name())
            with mock.patch.dict(os.environ, seen, clear=True):      # what the worker process computes
                self.assertEqual(service.env_file(service.name()), want)
        self.assertTrue(want.startswith(str(tmp / 'cfg')))


if __name__ == '__main__':
    unittest.main()
