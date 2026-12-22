"""Linux fence view: private state hidden, instance's agentperm still mounted."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentj import busy, busy_launch, busy_native, elevate
from agentj.state import State


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux peer credentials')
class FencedBusy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, AGENTJ_INSTANCE='4'))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / '.local/state/agentj-4'
        self.perm = self.root / 'agentperm'
        self.perm.mkdir(parents=True)
        self.sock = self.perm / elevate.SOCK_NAME
        # Separate Host filesystem view. Only the socket is shared with the CLI.
        state = self.home / 'private'
        state.mkdir()
        board = busy.Board(state)
        board.launch = busy_launch.Launch(state)
        board.set_context('main', 'codex', str(self.home), os.getpid())
        agent = SimpleNamespace(kind='codex', cfg={'dir': str(self.home), 'fence': True},
                                proc=SimpleNamespace(pid=os.getpid(), returncode=None),
                                thread={'sandbox': {'type': 'readOnly'}})
        self.host = SimpleNamespace(agent=agent, channel='test', kp=SimpleNamespace(pub=b'fixture'),
                                    st=State(state), stopped=lambda: False,
                                    hist=SimpleNamespace(epoch=1), estop=False,
                                    _agent_pids=lambda: [os.getpid()], busy=board, busy_msg=board.msg)
        self.server = await asyncio.start_unix_server(elevate.Elevator(self.host).on_client, path=str(self.sock))
        self.addAsyncCleanup(self.server.wait_closed)
        self.addCleanup(self.server.close)
        self.env = dict(HOME=str(self.home), PATH=os.defpath, AGENTJ_TEST='1', AGENTJ_INSTANCE='4',
                        AGENTJ_ELEVATE_SOCK=str(self.sock), AGENTJ_FENCED='1',
                        PYTHONPATH=str(Path(__file__).resolve().parents[1]))

    async def cli(self, *args, prefix=()):
        child = await asyncio.create_subprocess_exec(
            *prefix, sys.executable, '-c', 'from agentj.cli import main; raise SystemExit(main())',
            'busy', *args, env=self.env, cwd=self.home,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(child.communicate(), 30)
        return child.pid, child.returncode, out.decode(), err.decode()

    async def test_detach_queues_on_host_with_real_peer_and_session_ceiling(self):
        with patch.object(busy_native, 'run', new_callable=AsyncMock) as runner:
            pid, code, out, err = await self.cli('run', '--detach', '--', 'codex', 'exec', 'work')
            self.assertEqual(code, 0, err)
            receipt = json.loads(out)
            self.assertEqual((receipt['state'], receipt['sandbox'], receipt['fence']), ('queued', 'read-only', True))
            self.assertEqual(self.host._busy_native[receipt['key']]['binding'][0], pid)
            runner.assert_awaited_once()
            self.assertFalse((self.root / 'busy').exists())

    async def test_list_sees_host_board(self):
        self.host.busy.mem['main:job'] = busy.item('main:job', 'worker', 'ceo', 'fixture')
        _, code, out, err = await self.cli('list', '--json')
        self.assertEqual(code, 0, err)
        snap = json.loads(out)
        self.assertTrue(snap['complete'], snap)
        self.assertEqual([t['label'] for t in snap['tasks']], ['fixture'])

    async def test_list_refuses_a_process_outside_the_main_session(self):
        self.host.busy.mem['main:job'] = busy.item('main:job', 'worker', 'ceo', 'private label')
        request = dict(t='busy_list', selected_instance=4)
        inside = await busy_native.fenced_request(self.host, request, os.getpid(), os.getuid())
        self.assertTrue(inside['ok'], inside)
        outside = await busy_native.fenced_request(self.host, request, os.getppid(), os.getuid())
        self.assertEqual((outside['ok'], outside['category']), (False, 'caller_unverified'))
        self.assertNotIn('private label', json.dumps(outside))

    async def test_wrong_instance_never_queues(self):
        self.env['AGENTJ_INSTANCE'] = '2'
        with patch.object(busy_native, 'start') as start:
            _, code, _, err = await self.cli('run', '--detach', '--', 'codex', 'exec', 'work')
            self.assertEqual(code, 3, err)
            self.assertIn('instance_mismatch', err)
            start.assert_not_called()
        self.assertFalse(json.loads((await self.cli('list', '--json'))[2])['complete'])

    async def test_only_busy_shapes_and_current_instance(self):
        base = dict(t='busy_native', selected_instance=4)
        with patch.object(busy_native, 'start') as start:
            for changes in (dict(cmd='claim'), dict(pid=4), dict(t='busy_list', cmd='status'),
                            dict(t='busy_native_stop'), dict(selected_instance=2), dict(selected_instance=True)):
                result = await busy_native.fenced_request(self.host, base | changes, os.getpid(), os.getuid())
                self.assertFalse(result['ok'])
            for pid, uid in ((None, os.getuid()), (os.getpid(), os.getuid()+1)):
                result = await busy_native.fenced_request(self.host, base, pid, uid)
                self.assertFalse(result['ok'])
            start.assert_not_called()

    async def test_stop_everything_refuses_without_fallback(self):
        self.host.stopped = lambda: True
        _, code, out, err = await self.cli('run', '--detach', '--', 'codex', 'exec', 'work')
        self.assertEqual((code, out), (3, ''), err)
        self.assertIn('category=stopped', err)
        self.assertFalse(hasattr(self.host, '_busy_native'))

    async def test_no_listener_explains_partial_and_not_accepted(self):
        self.server.close()
        _, code, out, err = await self.cli('run', '--detach', '--', 'codex', 'exec', 'work')
        self.assertEqual((code, out), (3, ''), err)
        self.assertIn('agentj service status', err)
        snap = json.loads((await self.cli('list', '--json'))[2])
        self.assertEqual((snap['complete'], snap['partial']), (False, 'serve_unreachable'))
        self.assertIn('agentj service status', snap['detail'])

    async def test_lost_reply_no_replay_or_ctl_fallback(self):
        requests = []

        async def lose_reply(reader, writer):
            requests.append(json.loads(await reader.readline()))
            writer.close()

        self.server.close()
        async with await asyncio.start_unix_server(lose_reply, path=str(self.sock)), \
                await asyncio.start_unix_server(lose_reply, path=str(self.root / 'control.sock')):
            _, code, _, err = await self.cli('run', '--detach', '--', 'codex', 'exec', 'work')
        self.assertEqual(code, 4, err)
        self.assertIn('never replay', err)
        self.assertEqual([r.get('t') for r in requests], ['busy_native'])
        self.assertIn(requests[0]['key'], err)

    async def test_bwrap_readonly_agentperm_and_hidden_state(self):
        bwrap = shutil.which('bwrap')
        if not bwrap or subprocess.run([bwrap, '--ro-bind', '/', '/', '--', 'true'],
                                       capture_output=True, timeout=5).returncode:
            self.skipTest('bwrap unavailable')
        # Mount evidence alone must work when the harness drops the fence marker.
        self.env.pop('AGENTJ_FENCED')
        prefix = [bwrap, '--ro-bind', '/', '/', '--bind', self.home, self.home,
                  '--tmpfs', self.root, '--ro-bind', self.perm, self.perm, '--']
        with patch.object(busy_native, 'run', new_callable=AsyncMock) as runner:
            _, code, out, err = await self.cli('run', '--detach', '--', 'codex', 'exec', 'work', prefix=prefix)
            self.assertEqual(code, 0, err)
            receipt = json.loads(out)
            runner.assert_awaited_once()
            self.host.busy.refresh_outside(units=False)
            _, code, out, err = await self.cli('list', '--json', prefix=prefix)
            self.assertEqual(code, 0, err)
            snap = json.loads(out)
            self.assertTrue(snap['complete'])
            self.assertIn((receipt['key'], 'queued'), [(t['id'], t.get('status')) for t in snap['tasks']])

    async def test_old_host_rejection_and_invalid_receipt(self):
        from agentj import busy_dispatch, names
        with patch.dict(os.environ, self.env), patch.object(busy_dispatch, 'write_probe'):
            for reply, error in (({'result': 'refused', 'why': 'shape'}, busy_dispatch.NotAccepted),
                                 ({'ok': True, 'state': 'queued', 'key': 'wrong'}, busy_dispatch.OutcomeUnknown)):
                with patch.object(names, 'ctl_call', return_value=reply) as ipc:
                    with self.assertRaises(error):
                        busy_dispatch.detach(self.root, SimpleNamespace(), ['codex', 'exec', 'work'], 'run:0123456789ab')
                    ipc.assert_called_once()
                    self.assertEqual(ipc.call_args.args[0].sock_path, self.sock)
