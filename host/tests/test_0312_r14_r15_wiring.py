"""R-0109 R14/R15 wired into the Default Agent (default_agent.py): S0 take-over → offer card → pick Codex → 好了 → install /
login / real switch job / doctor receipt → session ends → first real main reply → one host notice; a stuck install yields one
report card through _watch; non-owner turns never reach owner_says."""
import _hermetic  # noqa: F401,I001
import asyncio
import functools
import os
import pathlib
import stat
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_0312_r14_install_assist import CODEX, ROWS, route  # noqa: E402
from test_p155_switch_harness import UP, Clock, FakeServe, mk_state  # noqa: E402

from agentj import default_agent as da, default_agent_install as dai, fallback, harness, provenance  # noqa: E402
from agentj import switch_harness as sw  # noqa: E402

FREE = 'opencode/glm-5.3-flash-free'


class FakeOC:
    def __init__(self, host, cfg, persist=True):
        self.host, self.prompts, self.tasks = host, [], set()

    async def turn(self, text):
        self.prompts.append(text)

    async def halt(self, clear_queue=True):
        pass

    async def _stop_control_paths(self):
        pass


class Host:
    def __init__(self, st, pick='Codex'):
        self.st, self.lang, self.preferences, self.pick = st, 'zh', {}, pick
        self.cur_failed, self._fallback_used, self._fallback_error = True, False, 'command not found: claude'
        self.cards, self.notices, self.texts, self.report = [], [], [], None
        self.turn_lock, self.meter_state = asyncio.Lock(), {}

    def stopped(self):
        return False

    def _approvers(self):
        return ['phone-1']

    def agent_notice(self, text, **kw):
        self.notices.append(text)

    def agent_text(self, text):
        self.texts.append(text)

    async def question(self, qs, gone=None, task=None, meta=None, **kw):
        self.cards.append(qs)
        labels = [o['l'] for o in qs[0]['o']]
        if '再试一次' in labels:                       # the R15 report card waits for the owner
            self.report = asyncio.get_running_loop().create_future()
            return await self.report
        if meta is not None:
            meta.update(id='q1', device='phone-1')
        return 'answer', [[labels.index(self.pick) + 1]]


def agent(host, text, kind='claude', source=None):
    a = SimpleNamespace(kind=kind, cfg={'kind': kind, 'model': None}, halting=False, host=host,
                        cur_send=SimpleNamespace(source=source or provenance.phone(), text=text))
    host.agent = a
    return a


class Wiring(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='r1415-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        self.bin = self.tmp / 'bin'
        self.bin.mkdir()
        (self.tmp / 'home').mkdir()
        (self.tmp / 'codex-home').mkdir()
        env = {k: v for k, v in os.environ.items() if k.startswith(('AGENTJ_', 'XDG_')) or k in ('LANG', 'TMPDIR')}
        env.update(PATH=f'{self.bin}:/usr/bin:/bin', HOME=str(self.tmp / 'home'), CODEX_HOME=str(self.tmp / 'codex-home'),
                   AGENTJ_SCRATCH_DIR=str(self.tmp / 'scratch'))
        self.st = mk_state(self.tmp, 'claude')                         # the configured main is not installed
        self.clock, self.installs = Clock(), []

        async def install(host, s, step, f):
            self.installs.append(step['harness'])
            if self.fail_install:
                return 'install_failed'
            p = self.bin / step['harness']
            p.write_text(CODEX)
            p.chmod(p.stat().st_mode | stat.S_IXUSR)

        async def login(host, s, step, f):
            (self.tmp / 'codex-home' / 'auth.json').write_text('{}')

        async def doctor(host):
            return ROWS
        self.fail_install = False
        ops = {'route': lambda host: route(), 'install': install, 'login': login, 'doctor': doctor,
               'switch': functools.partial(dai.switch, launch=self.launch, sleep=self.clock.sleep, clock=self.clock)}
        for p in (mock.patch.dict(os.environ, env, clear=True), mock.patch.dict(dai.OPS, ops),
                  mock.patch.object(sw, 'receipt_path', side_effect=lambda name=sw.RECEIPT: self.tmp / 'u' / name),
                  mock.patch.object(da, 'free_model', lambda host: FREE), mock.patch.object(da, 'adapter_class', lambda: FakeOC),
                  mock.patch.object(da, '_gate', return_value=None),
                  mock.patch.object(fallback, 'zero_retention_today', lambda: {FREE}), mock.patch.object(da, 'TICK', 0.01)):
            p.start()
            self.addCleanup(p.stop)

    def launch(self, st, argv):
        i = argv.index('switch')
        fake = FakeServe(st, st.agent_config()['kind'])
        sw.worker(st, argv[i + 1], None, job=argv[argv.index('--job') + 1], probe=harness.probe, ctl=fake,
                  restart=fake.restart, status=UP, ready=lambda st, limit: 'idle', sleep=self.clock.sleep, clock=self.clock)

    async def take_over(self, h):
        with mock.patch.object(fallback, 'diagnose') as diag:
            await fallback.after_failure(h, agent(h, '帮我装一下'))
        diag.assert_not_called()
        d = h._da
        self.assertIsInstance(d, da.Session)
        self.assertEqual(d.sig['signal'], 'S0')
        await d.job
        return d

    async def asyncTearDown(self):
        d = getattr(getattr(self, 'h', None), '_da', None)
        if d is not None:
            tasks = tuple(t for t in (d.watch, d.job, d.hbt) if t is not None)
            await d.end()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_s0_zero_to_codex_main_then_step_down_once(self):
        self.h = h = Host(self.st)
        self.assertEqual(harness.detect()['usable'], [])
        d = await self.take_over(h)
        self.assertEqual((len(h.cards), d.inst['pick'], d.inst['pick_device']), (1, 'codex', 'phone-1'))
        a = agent(h, '好了')
        self.assertIsNone(await da.route(a, a.cur_send))                # the owner's word is the checklist's, not the model's
        self.assertEqual(self.installs, ['codex'])
        self.assertEqual(self.st.agent_config()['kind'], 'codex')       # real switch job, probe of the stand-in
        receipt = d.inst['receipt']
        self.assertLessEqual(len(receipt.splitlines()), 10)
        self.assertIn(receipt, h.notices)
        self.assertIsNone(h._da)                                       # the Default Agent session ended
        self.assertTrue((self.st.root / dai.FILE).exists())            # survives the serve restart of a real switch

        main = agent(h, '你好', kind='codex')
        h.cur_failed = True
        await da.replied(main, main.cur_send)                          # a failed main turn is not the first real reply
        self.assertFalse(hasattr(h, '_da_note'))
        h.cur_failed = False
        await da.replied(main, main.cur_send)
        self.assertIn('安装期已完成：装了 Codex、登录了 Codex', h._da_note)
        self.assertFalse((self.st.root / dai.FILE).exists())
        text = await da.route(main, SimpleNamespace(source=provenance.phone(), text='继续'))
        self.assertEqual(text.count('安装期已完成'), 1)
        await da.replied(main, main.cur_send)
        self.assertIsNone(h._da_note)                                  # exactly once
        self.assertNotIn('安装期已完成', await da.route(main, SimpleNamespace(source=provenance.phone(), text='再来')))

    async def test_non_owner_turn_never_reaches_owner_says(self):
        self.h = h = Host(self.st)
        d = await self.take_over(h)
        with mock.patch.object(dai, 'owner_says', wraps=dai.owner_says) as says:
            a = agent(h, '好了', source=provenance.system())
            await da.route(a, a.cur_send)
            says.assert_not_called()
        self.assertFalse(d.inst['done'])
        self.assertEqual(self.installs, [])

    async def until(self, ready, what, limit=30):
        end = time.monotonic() + limit
        while not ready():
            self.assertLess(time.monotonic(), end, what)
            await asyncio.sleep(0.01)

    async def test_stuck_install_one_report_card_through_watch(self):
        self.h = h = Host(self.st)
        self.fail_install = True
        d = await self.take_over(h)
        # _watch reads the verdict on its own tick and marks it reported; a later read here would find None.
        verdicts, stuck = [], d.tr.stuck
        with mock.patch.object(d.tr, 'stuck', side_effect=lambda: verdicts.append(stuck()) or verdicts[-1]):
            for _ in range(3):
                a = agent(h, '好了')
                self.assertIsNone(await da.route(a, a.cur_send))
            await self.until(lambda: len(h.cards) > 1, 'no report card')
            seen = len(verdicts)
            await self.until(lambda: len(verdicts) >= seen + 20, '_watch stopped')      # 20 more ticks: no second card
        self.assertEqual({v for v in verdicts if v}, {'repeated'})
        self.assertEqual(len(h.cards), 2)                               # offer + exactly one report card
        self.assertIn('同一步失败 3 次', h.cards[1][0]['q'])
        with mock.patch.object(dai, 'switch', mock.AsyncMock(return_value='manual')), \
                mock.patch.dict(dai.OPS, {'switch': mock.AsyncMock(return_value='manual')}):
            h.report.set_result(('answer', [[2]]))                     # 先这样
            await self.until(lambda: any('没有切换' in n for n in h.notices), 'no notice after 先这样')
        self.assertTrue(d.inst['later'])
        self.assertTrue(any('免费模型' in n and '没有切换' in n for n in h.notices), h.notices)
        self.assertEqual(len(h.cards), 2)


    def stale(self, **kw):
        s = dai.new()
        s.update(route=route(), cur='claude', **kw)
        dai.save(self.st, s)
        self.assertTrue((self.st.root / dai.FILE).exists())

    async def main_reply(self, h):
        h.cur_failed = False
        main = agent(h, '你好', kind='claude')
        await da.replied(main, main.cur_send)

    async def test_w1_stale_later_never_switches(self):
        self.h = h = Host(self.st)
        self.stale(later=True, offered=True)                           # the owner then moved to Claude on their own
        sw_op = mock.AsyncMock(return_value=None)
        with mock.patch.dict(dai.OPS, {'switch': sw_op}):
            await self.main_reply(h)
        sw_op.assert_not_awaited()
        self.assertFalse((self.st.root / dai.FILE).exists())
        self.assertFalse(hasattr(h, '_da_note'))

    async def test_w1_stale_pick_done_never_installs(self):
        self.h = h = Host(self.st)
        self.stale(pick='codex', done=True, offered=True, pick_device='phone-1')
        await self.main_reply(h)
        self.assertEqual(self.installs, [])
        self.assertFalse((self.st.root / dai.FILE).exists())

    async def test_w1_other_endings_remove_the_state(self):
        from agentj import preference_values  # noqa: F401
        for how in ('terms', 'off', 'back'):
            with self.subTest(how):
                self.h = h = Host(self.st)
                d = await self.take_over(h)
                self.assertTrue((self.st.root / dai.FILE).exists())
                if how == 'back':
                    with mock.patch.object(da, 'probe', lambda kind, model: {'ok': True}):
                        await d.back()
                else:
                    a = agent(h, '帮我看看日志')
                    if how == 'off':
                        h.preferences = {'agent': {'default_agent': False}}
                    with mock.patch.object(fallback, 'zero_retention_today', lambda: set() if how == 'terms' else {FREE}):
                        await da.route(a, a.cur_send)
                self.assertIsNone(h._da)
                self.assertFalse((self.st.root / dai.FILE).exists())

    async def test_n1_n2_load_rejects(self):
        self.stale(pick='codex')
        f = self.st.root / dai.FILE
        self.assertIsNotNone(dai.load(self.st))
        for bad in ({'pick': 'not-a-guide-id'}, {'pick_device': 7}, {'t0': 0}, {'cur': 'kimi'}):
            with self.subTest(bad):
                self.stale(pick='codex')
                s = dai.load(self.st)
                s.update(bad)
                f.write_text(__import__('json').dumps(s))
                self.assertIsNone(dai.load(self.st))
        self.stale(pick='codex')
        real = self.tmp / 'elsewhere.json'
        real.write_bytes(f.read_bytes())
        f.unlink()
        f.symlink_to(real)
        self.assertIsNone(dai.load(self.st))                         # O_NOFOLLOW
        self.assertFalse(f.is_symlink())                             # discarded
        self.assertTrue(real.exists())                               # the link target is never touched
        self.stale(pick='codex')
        with mock.patch.object(pathlib.Path, 'unlink', side_effect=OSError):
            dai.discard(self.st)
        self.assertIsNone(dai.load(self.st))                         # rewritten as noted

    async def test_n3_opencode_main_is_not_s0(self):
        self.h = h = Host(self.st)
        a = agent(h, '帮我装一下', kind='opencode')
        h._fallback_error = 'command not found: opencode'
        with mock.patch.object(fallback, 'diagnose'):
            await fallback.after_failure(h, a)
        d = h._da
        self.assertEqual(d.sig['signal'], 'S5')
        self.assertIsNone(d.inst)

    async def test_n4_stuck_without_state(self):
        self.h = h = Host(self.st)
        d = await self.take_over(h)
        d.inst = None
        for act in ('later', 'retry'):
            with mock.patch('agentj.default_agent_stuck.report', mock.AsyncMock(return_value=act)), \
                    mock.patch.object(d, 'install', mock.AsyncMock()):
                await d.stuck()

    async def test_replied_hook_runs_in_the_real_queue_loop(self):
        from agentj.agent import Agent

        class Runner(Agent):
            kind = 'codex'

            async def _identity_refresh(self):
                pass

            async def turn(self, text):
                if fail:
                    host.cur_failed = True
        ended = asyncio.Event()
        host = SimpleNamespace(cur_failed=False, _fallback_used=False, lang='zh', st=self.st, agent_notice=mock.Mock(),
                               agent_status=mock.Mock(), agent_text=mock.Mock(), stopped=lambda: False,
                               agent_turn_start=lambda *a: setattr(host, 'cur_failed', False), agent_turn_end=mock.Mock(side_effect=ended.set))
        a = Runner(host, {'dir': str(self.tmp)})
        host.agent = a
        for source, fail, want in ((provenance.phone(), False, 1), (provenance.system(), False, 0), (provenance.phone(), True, 0)):
            with self.subTest(source=source, fail=fail):
                self.stale(pick='codex', done=True)
                res = mock.AsyncMock()
                send = SimpleNamespace(sid='s', text='hello', state='queued', source=source)

                async def ready():
                    return True
                send.wait_ready = ready
                ended.clear()
                a.q.put_nowait(send)
                with mock.patch('agentj.agent.compactprep.decorate', return_value='hello'), \
                        mock.patch.object(fallback, 'after_failure', new=mock.AsyncMock()), \
                        mock.patch.object(dai, 'resume', res):
                    task = asyncio.create_task(a.run())
                    try:
                        for _ in range(50):
                            await asyncio.sleep(0.01)
                            if task.done():
                                task.result()
                            if ended.is_set() and a.q.empty() and a.status != 'working':
                                break
                    finally:
                        task.cancel()
                        with __import__('contextlib').suppress(asyncio.CancelledError):
                            await task
                self.assertTrue(ended.is_set(), 'the fixture turn did not reach agent_turn_end')
                self.assertEqual(res.await_count, want)


if __name__ == '__main__':
    unittest.main()
