"""vr-mac-herdr-lookup-1222r: on macOS, after Agent J's own service restarts and takes its running Claude over again, 「重启
Agent」 dropped the owner's launch limits (--disallowedTools …). They are read back from the launch; when they cannot be, nothing
is restarted and the phone says why. Also: a permission mode that could not be read is said, a --permission-mode without its
value is dropped.

macOS is stood in for on Linux: `sys.platform` and the kernel call, whose reply is rebuilt byte for byte from /proc. No real Mac."""
import _hermetic  # noqa: F401,I001
import contextlib
import json
import os
from pathlib import Path
import signal
import struct
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest import mock

import test_vr_restart_attach_1222 as ra
from agentj import claude_live, native_advisory, phone_restart, rescue_repair, shared, shared_pty, term_mac, turn_heal

SID = ra.SID
LIMITS = ['--disallowedTools', 'WebFetch', 'Bash(rm:*)']


def procargs(pid):
    """KERN_PROCARGS2 as XNU lays it out: argc, the program's path, padding, the arguments, the environment."""
    argv = Path(f'/proc/{pid}/cmdline').read_bytes()
    data = struct.pack('i', argv.count(b'\0')) + os.fsencode(os.readlink(f'/proc/{pid}/exe')) + b'\0' * 5 + argv \
        + b'AGENTJ_X=1\0--allowedTools\0Bash\0\0'
    return term_mac.parse_procargs(data)


@contextlib.contextmanager
def mac(args=procargs):
    with mock.patch.object(phone_restart, 'sys', NS(platform='darwin')), \
            mock.patch.object(shared_pty, 'sys', NS(platform='darwin', executable=sys.executable)), \
            mock.patch.object(term_mac, 'LIB', NS(args=args)):
        yield


class Live(ra.Live):
    async def service_restart(self):
        """Agent J's service goes down and comes back; its Claude keeps running in the helper and is taken over."""
        old = self.host.agent
        pid = old.native.pid
        self.host.stopping.set()
        await old.stop()
        self.host.stopping.clear()
        self.assertTrue(rescue_repair._alive(pid))
        a = self.agent()
        self.assertTrue(await a.attach(False), self.logs[-10:])
        self.assertEqual(a.native.pid, pid)
        self.assertTrue(native_advisory.owned(a))
        a.start()
        return a

    async def restarted_with(self):
        self.history('auto')
        await self.background(*LIMITS)
        await self.service_restart()
        self.assertTrue((await phone_restart.run(self.host))['ok'], self.logs[-15:])
        self.assertEqual(len(self.starts()), 2)
        return self.starts()[-1]['argv'][1:]

    async def test_mac_restart_after_a_service_restart_keeps_the_owners_limits(self):
        with mac():
            self.assertEqual(await self.restarted_with(), ['--permission-mode', 'auto', *LIMITS, '--resume', SID])

    async def test_linux_restart_after_a_service_restart_keeps_the_owners_limits(self):
        self.assertEqual(await self.restarted_with(), ['--permission-mode', 'auto', *LIMITS, '--resume', SID])

    async def test_mac_limits_that_cannot_be_read_restart_nothing_and_say_so(self):
        self.history('auto')
        with mac(lambda pid: None):
            a = await self.background(*LIMITS)
            a = await self.service_restart()
            done = await self.press()
        self.assertFalse(done['ok'])
        self.assertEqual((done['why'], done['text']), ('limits_unknown', phone_restart.LIMITS_UNKNOWN[0]))
        self.assertNotIn('next', done)
        self.assertEqual(len(self.starts()), 1)
        self.assertTrue(rescue_repair._alive(a.native.pid))
        self.assertIs(self.host.agent, a)
        self.assertTrue((await rescue_repair.probe(self.host, 20))['ok'], 'the conversation goes on')

    async def test_limits_are_known_even_when_the_process_ended_after_the_takeover(self):
        self.history('auto')
        with mac():
            await self.background(*LIMITS)
            a = await self.service_restart()
            os.kill(a.native.pid, signal.SIGKILL)
            self.assertTrue(await ra.until(lambda: a.session is None), 'noticed: nothing is attached any more')
            done = await self.press()
        self.assertTrue(done['ok'], (done, self.logs[-15:]))
        self.assertEqual(self.starts()[-1]['argv'][1:], ['--permission-mode', 'auto', *LIMITS, '--resume', SID])

    async def test_a_repair_never_reopens_a_conversation_whose_limits_are_unknown(self):
        self.history('auto')
        a = self.agent()
        a._launch_flags = (7, None, SID)
        with mock.patch.object(self.host, 'agent_notice', wraps=self.host.agent_notice) as said:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    await a.ordinary_start(resume=SID)
            self.assertEqual([c.args[0] for c in said.call_args_list], [phone_restart.LIMITS_UNKNOWN[0]], 'retries say it once')
            a._resume_requested = True               # the owner's own tap is always answered
            with self.assertRaises(ValueError):
                await a.ordinary_start(resume=SID)
        self.assertEqual(said.call_count, 2)
        self.assertEqual(self.starts(), [])
        await a.ordinary_start()                     # a new conversation has no limits to lose
        self.assertEqual(self.starts()[-1]['argv'][1:], [])

    async def test_our_old_copy_does_not_speak_for_a_terminal_followed_since(self):
        self.history('auto')
        a = await self.background('--permission-mode', 'auto')
        a._follow_at = float('inf')
        await a.stop()
        self.host.agent = a = self.agent()
        a._launch_flags = (7, ['--permission-mode', 'auto'], SID)
        pid = await self.terminal()
        self.assertTrue(await a.attach(False))
        self.assertEqual(a.session['pid'], pid)
        a.session = None                 # and then the owner closes it
        with mock.patch.object(shared, 'claude_sessions', return_value=[]), self.assertRaises(ValueError):
            phone_restart.profile(a, SID)

    def long_history(self):
        self.history('auto')
        with open(shared.claude_transcript(str(self.work), SID), 'a') as f:
            f.write(json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': 'x' * (phone_restart.MODE_SCAN + 10)}}) + '\n')

    def told(self, said):
        return [c.args[0] for c in said.call_args_list if c.args[0] == phone_restart.MODE_UNREAD[0]]

    async def test_a_mode_out_of_reach_is_said_once(self):
        self.long_history()
        await self.background('--permission-mode', 'auto', '--tools', 'Read')
        with mock.patch.object(self.host, 'agent_notice', wraps=self.host.agent_notice) as said:
            self.assertTrue((await phone_restart.run(self.host))['ok'])
        self.assertEqual(self.starts()[-1]['argv'][1:], ['--permission-mode', 'default', '--tools', 'Read', '--resume', SID], 'automatic approval is not brought back unseen')
        self.assertEqual(len(self.told(said)), 1)

    async def test_a_mode_out_of_reach_is_said_when_the_service_reopens_the_conversation(self):
        self.long_history()
        a = self.agent()
        with mock.patch.object(self.host, 'agent_notice', wraps=self.host.agent_notice) as said:
            await a.ordinary_start(resume=SID)
        self.assertEqual(len(self.told(said)), 1)

    async def test_a_mode_that_was_read_is_not_mentioned(self):
        self.history('auto')
        await self.background()
        with mock.patch.object(self.host, 'agent_notice', wraps=self.host.agent_notice) as said:
            self.assertTrue((await phone_restart.run(self.host))['ok'])
        self.assertEqual(self.told(said), [])


for _name in [n for n in dir(ra.Live) if n.startswith('test_')]:
    setattr(Live, _name, None)           # its own cases run in its own module


class Units(unittest.IsolatedAsyncioTestCase):
    def test_a_permission_mode_without_its_value_is_dropped(self):
        f = phone_restart.with_mode
        for flags, want in ((['--permission-mode'], []), (['--bare', '--permission-mode'], ['--bare']), (['--permission-mode='], []),
                            (['--permission-mode', '--tools', 'Read'], ['--tools', 'Read']), (['--permission-mode', '', '--bare'], ['--bare']),
                            (['--tools', '', '--permission-mode'], ['--tools', ''])):
            for mode in (None, 'default'):
                self.assertEqual(f(flags, mode), want, (flags, mode))
            self.assertEqual(f(flags, ''), ['--permission-mode', 'default', *want])
            self.assertEqual(f(flags, 'plan'), ['--permission-mode', 'plan', *want])
        self.assertEqual(f(['--permission-mode', 'plan', '--bare'], None), ['--permission-mode', 'plan', '--bare'])

    def dropped_only(self, flags, want):
        for mode, lead in ((None, []), ('default', []), ('', ['--permission-mode', 'default']), ('plan', ['--permission-mode', 'plan'])):
            self.assertEqual(phone_restart.with_mode(flags, mode), [*lead, *want], (flags, mode))

    def test_a_short_option_after_a_valueless_permission_mode_is_kept(self):
        self.dropped_only(['--permission-mode', '-p', '--disallowedTools', 'WebFetch'], ['-p', '--disallowedTools', 'WebFetch'])
        self.dropped_only(['--bare', '--permission-mode', '-p'], ['--bare', '-p'])

    def test_a_permission_mode_whose_equals_value_is_an_option_is_dropped(self):
        self.dropped_only(['--permission-mode=--disallowedTools', 'WebFetch'], ['WebFetch'])
        self.dropped_only(['--bare', '--permission-mode=-p', '--tools', 'Read'], ['--bare', '--tools', 'Read'])

    def test_which_conversations_have_an_unreadable_mode(self):
        a = NS(cfg={'dir': '/w'})
        with tempfile.TemporaryDirectory(dir='/tmp') as d:
            p = Path(d) / 't.jsonl'
            with mock.patch.object(shared, 'claude_transcript', return_value=p):
                self.assertIsNone(phone_restart.observed_mode(a, SID), 'no conversation yet')
                p.write_text('{"type":"summary"}\n')
                self.assertIsNone(phone_restart.observed_mode(a, SID), 'nothing was asked yet')
                p.write_text('{"type":"user"}\n')
                self.assertEqual(phone_restart.observed_mode(a, SID), '')
                p.write_text('{"type":"user","permissionMode":"plan"}\n')
                self.assertEqual(phone_restart.observed_mode(a, SID), 'plan')

    def test_a_program_that_rewrote_its_arguments_does_not_hide_its_limits(self):
        """Node's process.title overwrites the argument list; the helper that started it still has the original."""
        seen = {7: ['claude', '', '', ''], 6: ['/p/python', '-I', '/p/shared_pty.py', '/s/claude-pty.sock', '--', '/b/claude', *LIMITS, '--', '--x']}
        a = NS(kind='claude', cfg={'dir': '/w', 'session_mode': 'shared'}, session={'pid': 7}, native=NS(pid=7, helper=6, returncode=None))
        with mac(lambda pid: (seen[pid], [])):
            self.assertEqual(phone_restart.profile(a), LIMITS)
            for broken in (['/p/python', '--', '/b/claude'], ['/p/python', '/s/claude-pty.sock', '--'], ['/p/python'], ['/s/claude-pty.sock', '--', '\ufffd']):
                seen[6] = broken
                a.__dict__.pop('_launch_flags', None)
                with self.assertRaises(ValueError):
                    phone_restart.profile(a)

    def test_limits_belong_to_one_process(self):
        a = NS(kind='claude', cfg={'dir': '/w', 'session_mode': 'shared'}, session={'pid': 8}, native=NS(pid=8, helper=6, returncode=None),
               _launch_flags=(7, ['--dangerously-skip-permissions'], SID), _phone_restart_flags=['--dangerously-skip-permissions'])
        with mac(lambda pid: None), self.assertRaises(ValueError):
            phone_restart.profile(a)

    def test_with_nothing_running_only_what_is_known_counts(self):
        def f(sid=None, **kw):
            with mock.patch.object(shared, 'claude_sessions', return_value=[]):
                return phone_restart.profile(NS(kind='claude', cfg={'dir': '/w'}, session=None, native=None, **kw), sid)
        self.assertEqual(f(), [])
        self.assertEqual(f(_phone_restart_flags=LIMITS), LIMITS)
        self.assertEqual(f(_launch_flags=(7, ['--dangerously-skip-permissions'], SID)), [], 'another conversation')
        self.assertEqual(f(SID, _launch_flags=(7, LIMITS, SID)), LIMITS)
        for kw in ({'_phone_restart_flags': None}, {'sid': SID}, {'sid': SID, '_launch_flags': (7, LIMITS, ra.OTHER)},
                   {'sid': SID, '_launch_flags': (7, None, SID)}):
            with self.assertRaises(ValueError, msg=kw):
                f(**kw)

    def test_an_unread_mode_brings_back_no_wider_launch_mode(self):
        ask = ['--permission-mode', 'default']           # said outright: the owner's settings may name a wider one
        for flags, want in ((['--permission-mode', 'auto'], ask), (['--permission-mode=acceptEdits', '--bare'], [*ask, '--bare']), ([], ask),
                            (['--permission-mode', 'bypassPermissions'], ask), (['--permission-mode', 'plan'], ['--permission-mode', 'plan']),
                            (['--permission-mode=dontAsk'], ['--permission-mode=dontAsk']),
                            (['--dangerously-skip-permissions'], [*ask, '--allow-dangerously-skip-permissions'])):
            self.assertEqual(phone_restart.with_mode(flags, ''), want)

    async def test_restarts_no_page_waits_for_say_why_nothing_happened(self):
        host = NS(lang='zh', agent_notice=mock.Mock())
        with mock.patch.object(phone_restart, 'run', mock.AsyncMock(return_value={'ok': False, 'why': 'limits_unknown'})):
            self.assertEqual(await claude_live.reopen(host), 'limits_unknown')
            healer = NS(h=host)
            with mock.patch.object(native_advisory, 'owned', return_value=True):
                self.assertEqual(await turn_heal.TurnHeal._escalate(healer, NS(kind='claude'), 'takeover'), ('restart', 'failed'))
        self.assertEqual([c.args[0] for c in host.agent_notice.call_args_list], [phone_restart.LIMITS_UNKNOWN[0]] * 2)
        for lang in ('zh', 'en'):
            self.assertIn('{why}', claude_live.TEXT[lang]['bad'])
            self.assertIn('limits_unknown', claude_live.TEXT[lang])


if __name__ == '__main__':
    unittest.main()
