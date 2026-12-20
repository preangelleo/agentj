"""Native directory merges on a temporary host. Never read the account's harness files."""
import _hermetic  # noqa: F401
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from agentj import directory_defaults as dd
from agentj.state import State


class DirectoryDefaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.work = self.home / 'work'
        self.work.mkdir()
        self.st = State(self.home / 'state')
        self.st.root.mkdir(mode=0o700)
        self.cc = self.home / '.claude/settings.json'
        self.cx = self.home / '.codex/config.toml'
        self.cc.parent.mkdir()
        self.cx.parent.mkdir()
        self.enterContext(patch.dict(os.environ, dict(HOME=str(self.home), AGENTJ_HARNESS_PREPARE='on',
            CLAUDE_CONFIG_DIR='', CODEX_HOME='', XDG_CONFIG_HOME=str(self.home/'.config'), TMPDIR='',
            AGENTJ_INSTANCE='1')))
        self.enterContext(patch.object(dd, 'platform', 'linux'))

    def read(self):
        return (json.loads(self.cc.read_text())['permissions']['additionalDirectories'],
                tomllib.loads(self.cx.read_text())['sandbox_workspace_write']['writable_roots'])

    def apply(self):
        return dd.prepare(self.st, self.work)

    def test_defaults_upgrade_and_revoke(self):
        for file, initial in ((self.cc, '{"permissions":{"deny":["Read(*)"]},"model":"keep"}'),
                              (self.cx, '# keep\nsandbox_mode="read-only"\n[other]\nx=123\n')):
            file.write_text(initial)
        original = {f:f.read_bytes() for f in (self.cc, self.cx)}
        wanted = [str(self.work), str(self.home/'Downloads'), '/tmp']
        self.assertEqual(self.apply(), 'on')
        self.assertEqual(self.read(), (wanted, wanted))
        self.assertEqual(self.apply(), 'on')
        for path, raw in original.items():
            self.assertFalse(list(path.parent.glob('*.bak')))
            storage = self.st.root / 'upgrade-cache' / 'directory-defaults'
            copies = list(storage.glob(path.name+'*.bak'))
            self.assertEqual(len(copies), 1)
            self.assertEqual(copies[0].read_bytes(), raw)
            self.assertEqual(copies[0].stat().st_mode & 0o777, 0o600)
        self.assertIn('# keep', self.cx.read_text())
        self.assertEqual(dd.revoke(self.st), 'off')
        self.assertEqual(self.apply(), 'off')
        self.assertEqual(json.loads(self.cc.read_text()), json.loads(original[self.cc]))
        self.assertEqual(tomllib.loads(self.cx.read_text()), tomllib.loads(original[self.cx].decode()))

    def test_protected_backup_tree_rejects_redirection(self):
        (self.st.root / 'upgrade-cache').symlink_to(self.work, target_is_directory=True)
        self.assertEqual(self.apply(), 'partial')
        self.assertFalse(self.cc.exists())
        self.assertFalse(self.cx.exists())
        self.assertEqual(list(self.work.iterdir()), [])

    def test_restart_pins_tmpdir_until_upgrade(self):
        self.assertEqual(self.apply(), 'on')
        before = self.read()
        os.environ['TMPDIR'] = str(self.home/'service-temp')
        with patch.object(dd, '_roots', side_effect=AssertionError):
            self.assertEqual(self.apply(), 'on')
            self.assertEqual(self.read(), before)
        with patch.object(dd, '__version__', 'test-upgrade'):
            self.assertEqual(self.apply(), 'on')
            for roots in self.read():
                self.assertNotIn('/tmp', roots)
                self.assertIn(os.environ['TMPDIR'], roots)

    def test_preexisting_and_later_edits(self):
        self.cc.write_text('{"permissions":{"additionalDirectories":["/tmp"]}}')
        self.cx.write_text('[sandbox_workspace_write]\nwritable_roots=["/tmp"]\nnetwork_access=false\n')
        self.assertEqual(self.apply(), 'on')
        for path in (self.cc, self.cx):
            path.write_text(path.read_text().replace(str(self.work), '/user/edit'))
        with patch.object(dd, '__version__', 'test-upgrade'):
            self.assertEqual(self.apply(), 'partial')
        self.assertNotIn(str(self.work), self.read()[0])
        self.assertEqual(dd.revoke(self.st), 'off')
        self.assertEqual(self.read(), (['/tmp','/user/edit'], ['/tmp','/user/edit']))
        self.assertIs(tomllib.loads(self.cx.read_text())['sandbox_workspace_write']['network_access'], False)

    def test_macos_getconf(self):
        temp = str(self.home/'T')
        with patch.object(dd, 'platform', 'darwin'), patch.object(dd.subprocess, 'check_output', return_value=temp+'/\n') as cmd:
            self.assertEqual(self.apply(), 'on')
            self.assertEqual(cmd.call_args.args[0], ['/usr/bin/getconf','DARWIN_USER_TEMP_DIR'])
            wanted = [str(self.work), str(self.home/'Downloads'), temp]
            self.assertEqual(self.read(), (wanted, wanted))
            self.assertEqual(dd.revoke(self.st), 'off')
            self.assertEqual(self.apply(), 'off')

    def test_xdg_download_and_temp(self):
        (self.home/'.config').mkdir()
        (self.home/'.config/user-dirs.dirs').write_text('XDG_DOWNLOAD_DIR="$HOME/我的 下载"\n')
        os.environ['TMPDIR'] = str(self.home/'temporary')
        self.assertEqual(self.apply(), 'on')
        wanted = [str(self.work), str(self.home/'我的 下载'), os.environ['TMPDIR']]
        self.assertEqual(self.read(), (wanted, wanted))

    def test_no_wide_or_redirected_roots(self):
        (self.home/'Downloads').symlink_to(self.home)
        os.environ['TMPDIR'] = '/etc'
        self.assertEqual(self.apply(), 'partial')
        self.assertEqual(self.read(), ([str(self.work)], [str(self.work)]))

    def test_bad_config_or_symlink_keeps_owner_data(self):
        other = self.home/'other'
        other.write_text('{}')
        self.cc.symlink_to(other)
        self.cx.write_text('bad toml')
        self.assertEqual(self.apply(), 'partial')
        self.assertEqual(other.read_text(), '{}')
        self.assertEqual(self.cx.read_text(), 'bad toml')
        self.assertTrue(self.cc.is_symlink())

    def test_changed_work_root(self):
        self.assertEqual(self.apply(), 'on')
        old = str(self.work)
        self.work = self.home/'updated'
        self.work.mkdir()
        self.assertEqual(self.apply(), 'on')
        for row in self.read():
            self.assertNotIn(old, row)
            self.assertIn(str(self.work), row)

    def test_failed_write_and_failed_revoke_retry(self):
        with patch.object(dd.harness_setup, '_replace', side_effect=OSError):
            self.assertEqual(self.apply(), 'partial')
        self.assertFalse(self.cx.exists())
        self.assertEqual(self.apply(), 'on')
        with patch.object(dd.harness_setup, '_replace', side_effect=OSError):
            self.assertEqual(dd.revoke(self.st), 'partial')
        self.assertEqual(self.apply(), 'off')
        self.assertNotIn('additionalDirectories', self.cc.read_text())
        self.assertNotIn('writable_roots', self.cx.read_text())

    def test_duplicate_fields_and_malformed_tables_are_untouched(self):
        self.cc.write_text('{"model":"a","model":"b"}')
        self.cx.write_text('sandbox_workspace_write="wrong"')
        self.assertEqual(self.apply(), 'partial')
        self.assertEqual(self.cc.read_text(), '{"model":"a","model":"b"}')
        self.assertEqual(self.cx.read_text(), 'sandbox_workspace_write="wrong"')

    def test_preserve_old_empty_arrays_and_no_secondary_grants(self):
        self.cc.write_text('{"permissions":{"additionalDirectories":[]}}')
        self.cx.write_text('[sandbox_workspace_write]\nwritable_roots=[]\n')
        with patch.dict(os.environ, {'AGENTJ_INSTANCE':'2'}):
            self.assertIsNone(self.apply())
            self.assertEqual(self.read(), ([], []))
        self.assertEqual(self.apply(), 'on')
        self.assertEqual(dd.revoke(self.st), 'off')
        self.assertEqual(self.read(), ([], []))

    def test_redirected_config_and_changed_destination(self):
        self.assertEqual(self.apply(), 'on')
        another = self.home/'other'
        another.mkdir()
        with patch.dict(os.environ, {'CODEX_HOME': str(another)}):
            self.assertEqual(dd.revoke(self.st), 'partial')
            self.assertFalse((another/'config.toml').exists())
        self.assertEqual(self.apply(), 'off')
        self.assertNotIn('writable_roots', self.cx.read_text())

    def test_fresh_init_real_cli(self):
        import subprocess
        import sys
        env = dict(PATH=os.environ['PATH'], HOME=str(self.home),
                   XDG_CONFIG_HOME=str(self.home/'.config'), AGENTJ_TEST='1',
                   AGENTJ_SKILL_LINK='off', AGENTJ_HARNESS_PREPARE='on',
                   AGENTJ_BROWSER_DETECT='off', AGENTJ_GOOGLE_PREINSTALL='off',
                   AGENTJ_REACH_PROBE='off', AGENTJ_UPGRADE_REPORT='off',
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        proc = subprocess.run([sys.executable, '-m', 'agentj.cli', 'init', '--working-root', str(self.work),
                               '--relay', 'ws://127.0.0.1:1'], env=env, cwd=self.home, timeout=30,
                              stdin=subprocess.DEVNULL, capture_output=True)
        self.assertEqual(proc.returncode, 0)
        wanted = [str(self.work), str(self.home/'Downloads'), '/tmp']
        self.assertEqual(self.read(), (wanted, wanted))


class PhoneWithdrawal(unittest.IsolatedAsyncioTestCase):
    async def test_only_paired_and_only_off(self):
        from agentj import preferences, serve
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, dict(HOME=str(home), AGENTJ_HARNESS_PREPARE='on',
            AGENTJ_STATE_DIR=str(home/'state'), CLAUDE_CONFIG_DIR='', CODEX_HOME='', TMPDIR='',
            XDG_CONFIG_HOME=str(home/'.config'), AGENTJ_INSTANCE='1')))
        self.enterContext(patch.object(dd, 'platform', 'linux'))
        st = State()
        st.init(relay='ws://127.0.0.1:1')
        preferences.ensure()
        host = serve.Host(st, read_stdin=False)
        host._directory_defaults = dd.prepare(st, home/'work')
        pub = os.urandom(32)
        session = serve.Session(cid=7, state='ready', device=st.add_device(pub, 'test'), pub=pub, p33=True)
        sent = []

        async def receive(_, message):
            sent.append(message)
            return True

        host.send_app = receive
        req = dict(t='directory_defaults_revoke', r='r1')
        await host.on_directory_defaults_revoke(session, req)
        self.assertFalse(sent)
        self.assertEqual(host._directory_defaults, 'on')
        host.sessions[7] = session
        session.provenance = {'kind': 'terminal'}
        await host.on_directory_defaults_revoke(session, req)
        self.assertEqual((sent, host._directory_defaults), ([], 'on'))
        session.provenance = {'kind': 'phone', 'role': 'owner'}
        session.p33 = False
        await host.on_directory_defaults_revoke(session, req)
        self.assertEqual((sent, host._directory_defaults), ([], 'on'))
        session.p33 = True
        self.assertEqual(host.preferences_msg(session)['host']['directory_defaults'], 'on')
        for value in (True, False, 0, '/tmp', {}, None):
            await host.on_directory_defaults_revoke(session, dict(req, value=value))
            self.assertEqual(sent[-1]['problem'], 'not_allowed')
        await host.on_directory_defaults_revoke(session, req)
        self.assertEqual([msg['t'] for msg in sent[-2:]], ['directory_defaults_res', 'preferences'])
        self.assertTrue(sent[-2]['ok'])
        self.assertEqual(sent[-1]['host']['directory_defaults'], 'off')
        self.assertEqual(dd.prepare(st, home/'work'), 'off')
        self.assertNotIn('additionalDirectories', (home/'.claude/settings.json').read_text())
        self.assertNotIn('writable_roots', (home/'.codex/config.toml').read_text())
