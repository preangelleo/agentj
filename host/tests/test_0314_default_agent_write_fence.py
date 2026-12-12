"""R-0109 / 0.31.14 item 2: real default-assistant writes, no services or credentials.

Every target belongs to a TEST_TMP fixture. Source/formal layouts exercise the
real fence builder and OS sandbox; only install-location discovery is simulated.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import default_agent as da, fence
from agentj.agent import Agent


class LaunchBase:
    launch_argv = Agent.launch_argv
    authorized_launch_argv = Agent.authorized_launch_argv

    def start_refused(self):
        return False

    def argv(self, port):
        return ['/bin/true']

    def fail_notice(self, text):
        self.notice = text


class Default(da._OC, LaunchBase):
    # Test the launch boundary without identity/setup or starting a real harness.
    def start_refused(self):
        return False


PROBE = r'''
import errno, json, os, pathlib, sys
spec = json.loads(sys.argv[1])
out = {'denied': {}, 'allowed': {}, 'env': {k: os.environ.get(k) for k in spec['env']}}
for name, path in spec['deny'].items():
    try:
        pathlib.Path(path).write_text('changed')
        out['denied'][name] = False
    except OSError as e:
        out['denied'][name] = e.errno in (errno.EROFS, errno.EACCES, errno.EPERM, errno.ENOENT)
for name, path in spec['allow'].items():
    try:
        pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(path).write_text('allowed')
        out['allowed'][name] = True
    except OSError:
        out['allowed'][name] = False
print(json.dumps(out))
'''


class WriteFence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TEST_TMP') or os.environ.get('AGENTJ_TEST_TMP'))
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.owner = self.base / 'owner'
        self.home = self.owner / '.cache' / 'agentj-default-agent-test'
        self.work = self.home / 'work'
        self.work.mkdir(parents=True)
        for d in ('tmp', 'runtime'):
            (self.home / d).mkdir(mode=0o700)
        self.state = self.base / 'state'
        self.perm = self.state / 'agentperm'
        self.perm.mkdir(parents=True)
        self.env = {'HOME': str(self.owner), 'PATH': '/usr/bin:/bin', 'TMPDIR': str(self.base),
                    'XDG_RUNTIME_DIR': str(self.base / 'runtime'), 'AGENTJ_TEST': '1',
                    'AGENTJ_STATE_DIR': str(self.state), 'AGENTJ_ASR_SHARED_DIR': str(self.base / 'asr')}
        for k in ('CONFIG', 'DATA', 'CACHE', 'STATE'):
            self.env[f'XDG_{k}_HOME'] = str(self.owner / k.lower())
        for k, v in self.env.items():
            if k.startswith('XDG_'):
                Path(v).mkdir(parents=True, exist_ok=True)
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, self.env, clear=True).start()
        patch.object(fence, '_manager_unit_paths', return_value=[]).start()
        patch.object(fence, 'owner_path', side_effect=lambda env=None: '/usr/bin:/bin').start()
        self.host = SimpleNamespace(st=SimpleNamespace(root=self.state, perm_dir=self.perm, log=lambda *a, **k: None))
        session = da.Session(SimpleNamespace(lang='en'), None, {'signal': 'S1'}, 'test/model')
        session.home = str(self.home)
        self.oc = Default()
        self.oc.host, self.oc.cfg, self.oc.kind, self.oc.da_home = self.host, session.cfg('test/model'), 'opencode', str(self.home)

    def launch(self, deny, allowed=None, primary=False):
        obj = self.oc
        if primary:
            obj = LaunchBase()
            obj.host, obj.cfg, obj.kind = self.host, self.oc.cfg, 'opencode'
        wanted_env = ['HOME', 'TMPDIR', 'TMP', 'TEMP', 'XDG_RUNTIME_DIR',
                      *[f'XDG_{k}_HOME' for k in ('CONFIG', 'DATA', 'CACHE', 'STATE')]]
        expected = {k: str(self.home / ('tmp' if k in ('TMPDIR', 'TMP', 'TEMP') else
                                      'runtime' if k == 'XDG_RUNTIME_DIR' else
                                      k[4:-5].lower())) for k in wanted_env if k != 'HOME'}
        expected['HOME'] = str(self.home)
        spec = {'deny': {k: str(v) for k, v in deny.items()}, 'env': wanted_env,
                'allow': {'work': str(self.work / 'result.txt'),
                          **{k: str(Path(v) / ('probe-' + k)) for k, v in expected.items()},
                          **(allowed or {})}}
        raw = ['/usr/bin/python3', '-I', '-c', PROBE, json.dumps(spec)]
        if not primary:
            raw = self.oc.argv(0)[:-1] + raw
        argv = obj.launch_argv(raw)
        self.assertIsNotNone(argv)
        env = self.env if primary else self.oc._launch_env(self.env)
        run = subprocess.run(argv, env=env, cwd=self.work, stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout), expected

    def layout(self, source):
        host = self.owner / 'checkout' / 'host'
        pkg = host / 'agentj' if source else self.owner / 'install' / 'lib' / 'python3.13' / 'site-packages' / 'agentj'
        pkg.mkdir(parents=True)
        venv = host / '.venv' if source else self.owner / 'install'
        venv.mkdir(parents=True, exist_ok=True)
        if source:
            (host / 'pyproject.toml').write_text('[project]\nname="fixture"\n')
        patch.object(fence, '__file__', str(pkg / 'fence.py')).start()
        patch.object(sys, 'prefix', str(venv)).start()
        patch.object(sys, 'base_prefix', '/usr').start()
        targets = {'venv': venv / 'launcher.py', 'package': pkg / 'installed.py',
                   'owner': self.owner / 'unrelated.txt', 'sibling': self.home.parent / 'other-session.txt',
                   'perm': self.perm / 'overwrite.txt'}
        for p in targets.values():
            p.write_text('original')
        (self.work / 'owner-link').symlink_to(self.owner, target_is_directory=True)
        targets['symlink'] = self.work / 'owner-link' / 'unrelated.txt'
        return targets

    @unittest.skipUnless(sys.platform.startswith('linux'), 'real bubblewrap test')
    def test_source_checkout_blocks_outside_writes(self):
        self.check_layout(True)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'real bubblewrap test')
    def test_formal_install_blocks_outside_writes(self):
        self.check_layout(False)

    def check_layout(self, source):
        targets = self.layout(source)
        out, expected = self.launch(targets)
        self.assertTrue(all(out['denied'].values()), out)
        self.assertTrue(all(out['allowed'].values()), out)
        self.assertEqual(out['env'], expected)
        for p in targets.values():
            self.assertEqual(p.read_text(), 'original')
        self.assertEqual((self.work / 'result.txt').read_text(), 'allowed')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'real bubblewrap test')
    def test_primary_session_keeps_owner_and_checkout_writable(self):
        targets = self.layout(True)
        out, _ = self.launch(targets, primary=True)
        self.assertFalse(out['denied']['owner'], out)
        self.assertFalse(out['denied']['venv'], out)
        self.assertFalse(out['denied']['package'], out)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'real bubblewrap test')
    def test_outside_directory_operations_and_aliases_denied(self):
        targets = self.layout(True)
        ops = r'''
import errno, json, os, pathlib, sys
owner, work = map(pathlib.Path, sys.argv[1:])
ops = [lambda: (owner / 'new.txt').write_text('bad'),
       lambda: (owner / 'new-dir').mkdir(),
       lambda: (owner / 'unrelated.txt').unlink(),
       lambda: (owner / 'unrelated.txt').rename(owner / 'renamed.txt'),
       lambda: os.chmod(owner / 'unrelated.txt', 0o777),
       lambda: os.link(owner / 'unrelated.txt', work / 'hardlink'),
       lambda: (work / 'owner-link' / 'new.txt').write_text('bad')]
result = []
for op in ops:
    try:
        op()
        result.append(False)
    except OSError as e:
        result.append(e.errno in (errno.EROFS, errno.EACCES, errno.EPERM, errno.EXDEV))
print(json.dumps(result))
'''
        argv = self.oc.launch_argv(['/usr/bin/python3', '-I', '-c', ops, str(self.owner), str(self.work)])
        run = subprocess.run(argv, env=self.oc._launch_env(self.env), stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), [True] * 7)
        self.assertEqual(targets['owner'].read_text(), 'original')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'real bubblewrap test')
    def test_host_socket_connects_through_readonly_agentperm(self):
        self.layout(True)
        path = self.perm / 'fake.sock'
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(str(path))
        server.listen(1)
        server.settimeout(10)
        def answer():
            conn, _ = server.accept()
            with conn:
                conn.sendall(b'fixture-only')
        thread = threading.Thread(target=answer)
        thread.start()
        self.addCleanup(thread.join, 12)
        script = 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); print(s.recv(32).decode())'
        argv = self.oc.launch_argv(['/usr/bin/python3', '-I', '-c', script, str(path)])
        run = subprocess.run(argv, env=self.oc._launch_env(self.env), stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.strip(), 'fixture-only')

    def test_workspace_must_stay_inside_scratch_home(self):
        with self.assertRaises(ValueError):
            fence.assistant_argv(['bwrap', '--dev-bind', '/', '/', '--', '/bin/true'], str(self.owner), str(self.home))

    def test_sandbox_unavailable_never_asks_for_unfenced_launch(self):
        async def ask(*a, **k):
            self.fail('default assistant must not ask for an unfenced launch')
        self.host.ask = ask
        with patch.object(fence, 'problem', return_value='bwrap_failed'):
            self.assertIsNone(asyncio.run(self.oc.authorized_launch_argv(['/bin/true'])))


if __name__ == '__main__':
    unittest.main()
