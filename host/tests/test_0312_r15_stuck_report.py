"""R-0109 R15: the Default Agent is "stuck" from host facts (3 failures of one step, or 30 min without progress); one
report card per episode on the owner's phone (existing question card), feedback drafted but sent only after the nod."""
import _hermetic  # noqa: F401
import asyncio
import unittest
from types import SimpleNamespace

from agentj import default_agent_stuck as ds

TOKEN = 'ghp_' + 'a1B2c3D4e5' * 4          # built at run time: no token-shaped literal in the file


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class Host:
    """host.question as serve has it: one card per call, the answer arrives when the owner taps."""
    def __init__(self, lang='zh'):
        self.lang, self.cards, self.futs, self.logged, self.notices = lang, [], [], [], []
        self.st = SimpleNamespace(log=lambda ev, **kw: self.logged.append((ev, kw)))

    async def question(self, qs, gone=None, task=None, **kw):
        self.cards.append((qs, kw))
        f = asyncio.get_running_loop().create_future()
        self.futs.append(f)
        return await f

    def agent_notice(self, text, **kw):
        self.notices.append(text)


def scenario(name, clock):
    tr = ds.Tracker(clock)
    if name == 'install':
        for _ in range(3):
            tr.feed('install', False, 'install_failed: npm ERR token ' + TOKEN)
    elif name == 'login':
        tr.feed('install', True)
        for _ in range(3):
            tr.feed('login', False, 'login_failed')
    elif name == 'probe':
        tr.feed('install', True)
        tr.feed('login', True)
        for _ in range(3):
            tr.feed('switch', False, 'native_timeout')
    else:
        tr.feed('install', True)
        clock.t += 29 * 60
        assert tr.stuck() is None
        clock.t += 60
    return tr


class Stuck(unittest.TestCase):
    def test_rules(self):
        c = Clock()
        tr = ds.Tracker(c)
        tr.feed('install', False, 'network')
        tr.feed('install', False, 'network')
        tr.feed('login', False, 'login_failed')        # another step: the count starts again
        tr.feed('login', False, 'login_failed')
        self.assertIsNone(tr.stuck())
        tr.feed('login', True)                          # progress clears the count
        tr.feed('login', False, 'login_failed')
        tr.feed('login', False, 'login_failed')
        self.assertIsNone(tr.stuck())
        tr.feed('login', False, 'login_failed')
        self.assertEqual(tr.stuck(), 'repeated')
        tr.wait()                                       # waiting on the owner never counts as idle
        c.t += 3 * 3600
        tr.wait()
        tr.reset()
        self.assertIsNone(tr.stuck())
        c.t += 1800
        self.assertEqual(tr.stuck(), 'idle')

    def test_four_scenarios_one_card_each(self):
        for name in ('install', 'login', 'probe', 'idle'):
            with self.subTest(name):
                c, host, sent = Clock(), Host(), []
                tr = scenario(name, c)
                self.assertEqual(tr.stuck(), 'idle' if name == 'idle' else 'repeated')

                async def go():
                    t = asyncio.ensure_future(ds.report(host, tr, {'signal': 'S0', 'reason': 'no_harness',
                                                                   'retry_at': None}, send=lambda h, d: sent.append(d)))
                    await asyncio.sleep(0)
                    again = await ds.report(host, tr, send=lambda h, d: sent.append(d))   # still stuck: no 2nd card
                    tr.feed('doctor', False, 'x')
                    self.assertIsNone(await ds.report(host, tr))
                    host.futs[0].set_result(('answer', [[4]]))
                    return again, await t
                again, got = asyncio.run(go())
                self.assertIsNone(again)
                self.assertEqual(got, 'close')
                self.assertEqual(len(host.cards), 1)
                self.assertEqual(sent, [])
                (q,), kw = host.cards[0]
                self.assertTrue(kw.get('keep'))
                body = q['h']
                self.assertNotIn(TOKEN, body)
                tried = [x for x in body.split('\n\n')[0].splitlines() if x.startswith(('✓', '✗'))]
                self.assertTrue(1 <= len(tried) <= 5, body)
                self.assertIn('S0', body)
                self.assertEqual(len(q['o']), 4)
                self.assertIn('Agent J', q['o'][2]['l'] + q['o'][2]['d'])

    def test_feedback_waits_for_the_nod(self):
        c, host, sent = Clock(), Host('en'), []
        tr = scenario('install', c)

        async def go():
            t = asyncio.ensure_future(ds.report(host, tr, send=lambda h, d: sent.append(d)))
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertEqual(len(host.cards), 1)
            self.assertEqual(sent, [])                   # the card is up, nothing sent
            host.futs[0].set_result(('answer', [[3]]))
            return await t
        self.assertEqual(asyncio.run(go()), 'send')
        self.assertEqual(len(sent), 1)
        self.assertNotIn(TOKEN, sent[0])
        self.assertIn('install', sent[0])
        self.assertIn(sent[0], host.cards[0][0][0]['h'])  # what is sent is what the owner saw

        for answer in (('cancel', None), ('answer', ['change it']), ('timeout', None), ('answer', [[1]])):
            with self.subTest(answer):
                c, host, sent = Clock(), Host(), []
                tr = scenario('probe', c)

                async def go2():
                    t = asyncio.ensure_future(ds.report(host, tr, send=lambda h, d: sent.append(d)))
                    await asyncio.sleep(0)
                    host.futs[0].set_result(answer)
                    return await t
                got = asyncio.run(go2())
                self.assertEqual(sent, [])
                if answer == ('answer', [[1]]):
                    self.assertEqual(got, 'retry')
                    self.assertIsNone(tr.stuck())        # retry starts a new episode

    def test_f4_sent_body_is_the_card_body(self):
        c, host, sent = Clock(), Host(), []
        tr = scenario('install', c)

        async def go():
            t = asyncio.ensure_future(ds.report(host, tr, send=lambda h, d: sent.append(d)))
            await asyncio.sleep(0)
            shown = host.cards[0][0][0]['h']
            tr.feed('login', False, 'late line while the card is open')   # the tracker moves on meanwhile
            host.futs[0].set_result(('answer', [[3]]))
            await t
            return shown
        shown = asyncio.run(go())
        self.assertEqual(len(sent), 1)
        self.assertTrue(shown.endswith('\n' + sent[0]))
        self.assertNotIn('late line', sent[0])

    def test_n4_send_failure_tells_the_owner(self):
        from agentj import support
        c, host = Clock(), Host()
        tr = scenario('probe', c)

        def boom(h, d):
            raise support.SupportError('x')

        async def go():
            t = asyncio.ensure_future(ds.report(host, tr, send=boom))
            await asyncio.sleep(0)
            host.futs[0].set_result(('answer', [[3]]))
            return await t
        self.assertEqual(asyncio.run(go()), 'send')
        self.assertEqual(len(host.notices), 1)
        self.assertIn('未送达', host.notices[0])

    def test_n1_no_unseen_doctor_attachment(self):
        from unittest import mock
        from agentj import support
        with mock.patch.object(support, 'run_send', return_value=0) as rs:
            ds._send(Host(), 'body')
        self.assertEqual(rs.call_args[0], ('report', 'body'))
        self.assertFalse(rs.call_args[1].get('attach_doctor'))

    def test_owner_offline_draft_only(self):
        c, host = Clock(), Host()
        tr = scenario('login', c)

        async def no_device(qs, gone=None, task=None, **kw):
            host.cards.append(qs)
            return 'no_device', None
        host.question = no_device
        sent = []
        self.assertIsNone(asyncio.run(ds.report(host, tr, send=lambda h, d: sent.append(d))))
        self.assertEqual((len(host.cards), sent), (1, []))


if __name__ == '__main__':
    unittest.main()
