"""0.31.13 V9 (R-0109): a new host with zero harnesses and `agent.default_agent` on. Before, no Agent was configured, so the
phone's first message was refused with `no_agent` and `agentj agent claude` refused too (not signed in). Now serve connects
a provisional main entry (Claude Code, not installed) at start, so the first phone message fails as S5 (binary missing) →
S0 → the Default Agent's install checklist (the S0 → offer path is test_0312_r14_r15_wiring). Off → exactly 0.31.12: no
entry, no Agent. Every case runs under a throw-away HOME / XDG dirs / state; systemctl is never called."""
import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
HOST = HERE.parent
sys.path.insert(0, str(HOST))
sys.path.insert(0, str(HERE))
from agentj import default_agent as da  # noqa: E402
from agentj.state import State  # noqa: E402

OPENCODE = '#!/bin/sh\n[ "$1" = "--version" ] && echo 2.4.5 && exit 0\nexit 3\n'
ON = {'agent': {'default_agent': True}}


class Provisional(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='v9-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / 'bin').mkdir()
        (self.tmp / 'home').mkdir()
        env = {k: v for k, v in os.environ.items() if k.startswith('AGENTJ_') and not k.endswith('_BIN')}
        env.update(PATH=f"{self.tmp / 'bin'}:/usr/bin:/bin", HOME=str(self.tmp / 'home'), LANG='C.UTF-8',
                   **{f'XDG_{k}_HOME': str(self.tmp / 'xdg' / k.lower()) for k in ('CONFIG', 'DATA', 'STATE', 'CACHE')})
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.st = State(self.tmp / 's')
        self.st.init(relay='ws://127.0.0.1:1')
        self.root = self.tmp / 'home' / 'coding'
        self.root.mkdir()                                                  # provisional() never creates it
        p = mock.patch('agentj.working_root.select', lambda st, *a, **k: self.root)
        p.start()
        self.addCleanup(p.stop)

    def host(self, prefs):
        return SimpleNamespace(st=self.st, preferences=prefs, lang='zh')

    def test_on_zero_harness_connects_claude(self):
        with mock.patch.object(da, '_v2', lambda: True):
            cfg = da.provisional(self.host(ON))
        self.assertEqual(cfg['kind'], 'claude')
        self.assertEqual(self.st.agent_config()['kind'], 'claude')
        self.assertTrue((self.st.root / 'default-agent' / 'provisional').is_file())

    def test_off_or_not_needed_changes_nothing(self):
        with mock.patch.object(da, '_v2', lambda: True):
            self.assertIsNone(da.provisional(self.host({'agent': {'default_agent': False}})))
        with mock.patch.object(da, '_v2', lambda: False):                 # no runtime for the Default Agent
            self.assertIsNone(da.provisional(self.host(ON)))
        p = self.tmp / 'bin' / 'codex'                                     # a harness is installed: the owner chooses
        p.write_text('#!/bin/sh\necho codex-cli 0.160.0\n')
        p.chmod(0o755)
        with mock.patch.object(da, '_v2', lambda: True):
            self.assertIsNone(da.provisional(self.host(ON)))
        self.assertIsNone(self.st.agent_config())
        self.st.set_agent_config('opencode', str(self.tmp), None, record_root=False)
        p.unlink()
        with mock.patch.object(da, '_v2', lambda: True):                  # an existing choice is never replaced
            self.assertIsNone(da.provisional(self.host(ON)))
        self.assertEqual(self.st.agent_config()['kind'], 'opencode')


class Serve(unittest.TestCase):
    """The real `agentj serve` on a zero-harness host: on → a Claude Code main Agent (not installed) is running."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix='v9s-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.home = self.dir / 'home'
        (self.home / '.config').mkdir(parents=True)
        (self.home / 'coding').mkdir()
        b = self.dir / 'bin'
        b.mkdir()
        (b / 'opencode').write_text(OPENCODE)
        (b / 'opencode').chmod(0o755)
        (b / 'systemctl').write_text('#!/bin/sh\nexit 1\n')               # never the real user manager
        (b / 'systemctl').chmod(0o755)
        self.st = State(self.dir / 's')
        self.st.init(relay='ws://127.0.0.1:1')
        self.env = {k: v for k, v in os.environ.items() if k in ('LANG', 'USER', 'AGENTJ_TEST', 'AGENTJ_SKILL_LINK',
                                                                  'AGENTJ_HARNESS_PREPARE', 'AGENTJ_GOOGLE_PREINSTALL',
                                                                  'AGENTJ_BROWSER_DETECT', 'AGENTJ_UPGRADE_REPORT',
                                                                  'AGENTJ_SUPPORT_OUTBOX', 'AGENTJ_ASR_SHARED_DIR')}
        self.env.update(HOME=str(self.home), PATH=f'{b}:/usr/bin:/bin', XDG_CONFIG_HOME=str(self.home / '.config'),
                        XDG_STATE_HOME=str(self.home / '.local/state'), XDG_DATA_HOME=str(self.home / '.local/share'),
                        XDG_CACHE_HOME=str(self.home / '.cache'), AGENTJ_STATE_DIR=str(self.st.root),
                        TMPDIR=os.environ.get('TMPDIR', '/tmp'), AGENTJ_SERVICE_NAME='agentj-v9test')

    def run_serve(self, on):
        cfg = self.home / '.config' / 'agentj'
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / 'config.json5').write_text(json.dumps({'agent': {'default_agent': on, 'working_root': str(self.home / 'coding')}}))
        p = subprocess.Popen([sys.executable, '-m', 'agentj.cli', 'serve', '--events', 'quiet', '--no-stdin'], cwd=HOST,
                             env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             text=True)
        try:
            deadline = time.time() + 60
            while time.time() < deadline and p.poll() is None and not self.events('serve_start'):
                time.sleep(0.2)
            time.sleep(1.0)
            self.assertIsNone(p.poll(), p.stderr.read()[-2000:] if p.poll() is not None else '')
        finally:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(5)
            p.stderr.close()

    def events(self, ev):
        try:
            return [d for d in map(json.loads, self.st.log_path.read_text().splitlines()) if d.get('ev') == ev]
        except FileNotFoundError:
            return []

    @unittest.skipUnless(shutil.which('bwrap'), 'no bwrap')
    def test_on_first_message_has_an_agent(self):
        self.run_serve(True)
        self.assertEqual([e.get('agent') for e in self.events('agent_on')], ['claude'], self.st.log_path.read_text()[-3000:])
        self.assertEqual(self.st.agent_config()['kind'], 'claude')
        self.assertTrue(self.events('default_agent_provisional'))
        self.assertEqual(stat.S_IMODE(os.stat(self.st.config_path).st_mode), 0o600)

    def test_off_is_unchanged(self):
        self.run_serve(False)
        self.assertEqual(self.events('agent_on'), [])
        self.assertIsNone(self.st.agent_config())


if __name__ == '__main__':
    unittest.main()
