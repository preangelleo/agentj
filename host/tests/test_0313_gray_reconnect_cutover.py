import _hermetic  # noqa: F401,I001

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from agentj import restart_gate, shared
from agentj.serve import Host
from agentj.state import State


class GrayReconnectCutover(unittest.TestCase):
    def test_only_the_same_idle_generation_gets_a_recovery_receipt(self):
        sid = '11111111-1111-4111-8111-111111111111'
        for mode in ('idle', 'typing', 'working', 'replaced', 'unattached', 'wrong_session'):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                proc = root / '17'
                (proc / 'fdinfo').mkdir(parents=True)
                (proc / 'fdinfo' / '9').write_text('tty-index:\t1\n')
                (proc / 'stat').write_text('17 (host) S' + ' 0' * 18 + ' 41\n')
                (root / 'agent.json').write_text(json.dumps({'claude': sid}))
                status = {'ok': True, 'agent_status': 'idle', 'asks': 0, 'task_running': None,
                          'version': '0.31.3.dev0+gray', 'claude_shared': True,
                          'harness_readiness': {'ready': mode != 'unattached', 'code': 'attached'}}

                def sample(request):
                    if request['cmd'] == 'upgrade_ready':
                        return {'ok': True, 'ready': status['agent_status'] == 'idle'}
                    return dict(status)

                pids = iter(['17', '18' if mode == 'replaced' else '17'])

                def manager(*args):
                    self.assertEqual(args[:2], ('show', 'agentj.service'))
                    if mode == 'working':
                        status['agent_status'] = 'working'
                    if mode == 'wrong_session':
                        (root / 'agent.json').write_text(json.dumps({'claude': '22222222'}))
                    return 'BoundBy=\nConsistsOf=\n'

                admission = iter([True, mode != 'typing'])
                with patch.object(restart_gate, 'PROC_ROOT', root):
                    accepted = restart_gate.prepare_gray_legacy_restart(
                        sample, manager, 'agentj.service', '17', state=root,
                        read_pid=lambda: next(pids), idle=lambda: next(admission))
                self.assertIs(accepted, mode == 'idle')
                self.assertEqual(restart_gate.cutover_session(root), sid if mode == 'idle' else None)

    def test_unreadable_fdinfo_requires_the_same_registered_child(self):
        sid = '11111111-1111-4111-8111-111111111111'
        for mode in ('missing', 'stale', 'active', 'changed'):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'agent.json').write_text(json.dumps({'claude': sid}))
                (root / '17/task/17').mkdir(parents=True)
                children = root / '17/task/17/children'
                children.write_text('42 ' if mode != 'missing' else '')
                (root / '42').mkdir()
                (root / '42/stat').write_text('42 (claude) S' + ' 0' * 18 + ' 43\n')
                (root / 'sessions').mkdir()
                (root / 'sessions/42.json').write_text(json.dumps(
                    {'pid': 42, 'sessionId': sid, 'procStart': '44' if mode == 'stale' else '43'}))
                (root / '17/stat').write_text('17 (host) S' + ' 0' * 18 + ' 41\n')
                status = {'ok': True, 'agent_status': 'idle', 'asks': 0, 'task_running': None,
                          'claude_shared': True, 'harness_readiness': {'ready': True, 'code': 'attached'}}

                def manager(*args):
                    if mode == 'changed':
                        children.write_text('')
                    return 'BoundBy=\nConsistsOf=\n'

                with patch.object(restart_gate, '_owns_pty', side_effect=PermissionError), \
                        patch.object(restart_gate, 'PROC_ROOT', root), \
                        patch.dict(restart_gate.os.environ, {'CLAUDE_CONFIG_DIR': str(root)}):
                    accepted = restart_gate.prepare_gray_legacy_restart(
                        lambda req: {'ok': True, 'ready': True} if req['cmd'] == 'upgrade_ready' else status,
                        manager, 'agentj.service', '17', state=root, read_pid=lambda: '17', idle=lambda: True)
                self.assertIs(accepted, mode == 'active')
                self.assertEqual(restart_gate.cutover_session(root), sid if accepted else None)

    def test_old_payload_is_distinguished_from_restart_capable_payload(self):
        source = Path(restart_gate.__file__).resolve().parents[1]
        self.assertTrue(restart_gate.reconnect_payload(source))
        with TemporaryDirectory() as directory:
            self.assertFalse(restart_gate.reconnect_payload(Path(directory)))

    def test_status_during_same_session_startup_is_safe_for_old_web(self):
        sid = '11111111-1111-4111-8111-111111111111'
        for saved in ('owned', 'cutover', 'unpinned_cutover', 'external', 'unknown'):
            with self.subTest(saved=saved), TemporaryDirectory() as directory:
                root = Path(directory)
                state = State(root)
                state.init(relay='ws://127.0.0.1:1', web='http://127.0.0.1:1')
                state.set_agent_session('claude', sid)
                if saved == 'owned':
                    state.set_agent_session('claude' + shared.OWN_NATIVE, sid)
                if saved in ('cutover', 'unpinned_cutover'):
                    restart_gate._record_cutover(root)
                host = Host(state, read_stdin=False)
                pin = {'unknown': '22222222', 'unpinned_cutover': ''}.get(saved, sid)
                agent = shared.SharedClaudeAgent(host, {'dir': str(root), 'shared_session_id': pin})
                host.agent = agent
                phase = host._status_msg()
                if saved == 'unknown':
                    self.assertEqual(phase['agent'], 'claude')
                    continue
                self.assertEqual((phase['s'], phase['agent'], phase['session_help']), ('down', None, False))
                if saved == 'unpinned_cutover':
                    with patch.object(agent, '_reboot_resume', new=AsyncMock(return_value=[])) as reopen:
                        self.assertFalse(asyncio.run(agent._attach_once()))
                    reopen.assert_awaited_once_with(sid, same_only=True)
                    self.assertEqual(agent.cfg['shared_session_id'], sid)
                if saved == 'external':
                    transcript = shared.claude_transcript(str(root), sid)
                    transcript.parent.mkdir(parents=True, exist_ok=True)
                    transcript.touch()
                    with patch.object(shared, 'boot_time', return_value=0):
                        self.assertIsNone(agent._reboot_plan(sid, sid))
                agent.session_help = 'session_changed'
                self.assertEqual(host._status_msg()['agent'], 'claude')
                agent.session_help = False
                with patch.object(shared.time, 'monotonic', return_value=agent._startup_reconnect_until):
                    self.assertEqual(host._status_msg()['agent'], 'claude')
                agent.session = {'sessionId': sid}
                phase = host._status_msg()
                self.assertEqual((phase['s'], phase['agent'], phase['session_help']), ('idle', 'claude', False))

    def test_known_startup_retries_promptly_and_never_wakes_a_fresh_external_session(self):
        sid = '11111111-1111-4111-8111-111111111111'
        for mode in ('managed', 'unknown', 'external'):
            with self.subTest(mode=mode), TemporaryDirectory() as directory:
                root = Path(directory)
                state = State(root)
                state.init(relay='ws://127.0.0.1:1', web='http://127.0.0.1:1')
                if mode != 'unknown':
                    state.set_agent_session('claude', sid)
                if mode == 'managed':
                    state.set_agent_session('claude' + shared.OWN_NATIVE, sid)
                host = Host(state, read_stdin=False)
                agent = shared.SharedClaudeAgent(host, {'dir': str(root), 'shared_session_id': sid})
                host.agent = agent
                with patch.object(agent, '_bring_back', new=AsyncMock(return_value=True)) as reopen, \
                        patch.object(shared.asyncio, 'sleep', new=AsyncMock()) as delay:
                    result = asyncio.run(agent.ready_watch())
                delay.assert_awaited_once_with(60 if mode == 'unknown' else 5)
                if mode == 'managed':
                    self.assertEqual(result, 'repaired')
                    reopen.assert_awaited_once_with('ready_watch')
                else:
                    self.assertEqual(result, 'skipped')
                    reopen.assert_not_called()
