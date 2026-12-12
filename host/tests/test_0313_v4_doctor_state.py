"""0.31.13 V4 + N3 (QA 0.31.12 e2e flowA A3/A4): `agentj doctor` run by the Default Agent reports what this host's main
harness sees — the host's own rows (local relay and state) over the elevate `health` op the fenced upgrade already uses —
instead of the scratch-XDG / hidden-state view that fell back to the production relay; and the stand-in's OpenCode gets an
allowlisted environment (no CLAUDE_CONFIG_DIR, other sockets, test stand-ins…). Authority unchanged: fence on, keys gone."""
import _hermetic  # noqa: F401
import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from agentj import default_agent as da, doctor, update
from agentj.state import DEFAULT_RELAY
from test_0312_r2_default_agent import Base

HOST_ROWS = [{'id': 'relay', 'status': 'ok', 'summary': 'ws://127.0.0.1:8787 (TLS + WebSocket)', 'hint': ''},
             {'id': 'state', 'status': 'ok', 'summary': '~/.local/state/agentj', 'hint': ''},
             {'id': 'update', 'status': 'warn', 'summary': 'could not check (off)', 'hint': 'not an error'}]


def run_doctor(as_json=True, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = doctor.main(as_json=as_json, **kw)
    return rc, out.getvalue()


class Doctor(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def host(st, op, timeout=60, **kw):
            self.calls.append(op)
            return {'ok': True, 'version': update.__version__} if op == 'ping' else {'ok': True, 'checks': [dict(r) for r in HOST_ROWS]}
        for p in (patch.object(update, '_host', host), patch.object(doctor, '_fenced', lambda: True),
                  patch.dict(os.environ, {'AGENTJ_DEFAULT_AGENT': '1'})):
            p.start()
            self.addCleanup(p.stop)

    def test_default_agent_doctor_is_the_hosts(self):
        with patch.object(doctor, 'run', side_effect=AssertionError('fenced local doctor ran')):
            rc, out = run_doctor()
        self.assertEqual(rc, 0)
        rows = json.loads(out)['checks']
        self.assertEqual([r['id'] for r in rows], ['relay', 'state', 'update'])
        self.assertEqual(rows[0]['summary'], HOST_ROWS[0]['summary'])   # the host's relay, never the default one
        self.assertNotIn(DEFAULT_RELAY, out)
        self.assertEqual(self.calls, ['ping', 'health'])

    def test_text_output_too(self):
        with patch.object(doctor, 'run', side_effect=AssertionError('fenced local doctor ran')):
            rc, out = run_doctor(as_json=False)
        self.assertIn('127.0.0.1:8787', out)
        self.assertIn('没有阻塞问题', out)

    def test_host_silent_falls_back_to_the_fenced_rows(self):
        with patch.object(update, '_host', lambda *a, **k: None), \
                patch.object(doctor, 'run', return_value=[doctor._c('relay', doctor.OK, 'fenced')]) as local, \
                patch.object(doctor, 'check_notify_schedules', lambda st: None):
            rc, out = run_doctor()
        local.assert_called_once()
        self.assertEqual(json.loads(out)['checks'][0]['summary'], 'fenced')

    def test_bad_host_rows_are_not_printed(self):
        with patch.object(update, '_host', lambda *a, **k: {'ok': True, 'checks': [{'id': 'x', 'status': 'boom'}]}), \
                patch.object(doctor, 'run', return_value=[doctor._c('relay', doctor.OK, 'fenced')]), \
                patch.object(doctor, 'check_notify_schedules', lambda st: None):
            rc, out = run_doctor()
        self.assertEqual(json.loads(out)['checks'][0]['summary'], 'fenced')

    def test_other_runs_are_unchanged(self):
        """Only the Default Agent's fenced plain doctor asks the host; offline / read-only / outside the fence do not."""
        with patch.object(doctor, 'run', return_value=[]) as local, patch.object(doctor, 'check_notify_schedules', lambda st: None):
            run_doctor(offline=True)
            with patch.dict(os.environ, {'AGENTJ_DEFAULT_AGENT': ''}):
                run_doctor()
            with patch.object(doctor, '_fenced', lambda: False), patch.object(update, 'upgrade_due', lambda st: False):
                run_doctor()
        self.assertEqual(local.call_count, 3)
        self.assertEqual(self.calls, [])


class LaunchEnv(Base):
    ALLOWED = {'HOME', 'PATH', 'USER', 'LOGNAME', 'SHELL', 'TERM', 'TZ', 'TMPDIR', 'LANG', 'LANGUAGE', 'LC_ALL', 'LC_CTYPE',
               'XDG_RUNTIME_DIR', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS', 'HTTPS_PROXY', 'http_proxy',
               'NO_PROXY', 'no_proxy', 'ALL_PROXY', 'OPENCODE_SERVER_USERNAME', 'OPENCODE_SERVER_PASSWORD',
               'OPENCODE_CONFIG_CONTENT', 'OPENCODE_CONFIG_DIR', 'OPENCODE_DISABLE_AUTOUPDATE', 'OPENCODE_DISABLE_SHARE',
               'AGENTJ_ELEVATE_SOCK', 'AGENTJ_INSTANCE'}
    DROPPED = {'CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'MISE_DATA_DIR', 'REQUESTS_CA_BUNDLE', 'FAKE_CLAUDE_LOG', 'FAKE_CLAUDE_SCRIPT',
               'FAKE_OC_LOG', 'AGENTJ_RECALL_SOCK', 'AGENTJ_RECALL_INDEX', 'AGENTJ_FRIENDS_SOCK', 'AGENTJ_CAPABILITY_SOCK',
               'AGENTJ_PERM_SOCK', 'AGENTJ_PERM_TOKEN', 'AGENTJ_STATE_DIR', 'OPENCODE_CONFIG', 'XDG_CONFIG_HOME', 'DISPLAY',
               'DBUS_SESSION_BUS_ADDRESS', 'SSH_AUTH_SOCK', 'PYTHONPATH', 'NODE_OPTIONS', 'SOME_TOOL_SETTING', 'ANTHROPIC_BASE_URL',
               'DEEPSEEK_API_KEY', 'AGENTSRELAY_BASE_URL', 'GITHUB_TOKEN'}

    def test_allowlist_only(self):
        env = {k: '/x' for k in self.ALLOWED | self.DROPPED}
        env.update(HTTPS_PROXY='http://user:pw-canary@127.0.0.1:8', ALL_PROXY='socks5://u:p@127.0.0.1:9', http_proxy='http://h:7')
        out = da._OC()._launch_env(env)
        self.assertEqual(set(out), self.ALLOWED - {'HTTPS_PROXY', 'ALL_PROXY'})     # a proxy value with credentials is dropped
        self.assertEqual(out['http_proxy'], 'http://h:7')
        self.assertFalse(any('pw-canary' in v for v in out.values()))

    def test_marker_on_the_argv_and_fence_kept(self):
        s = da.Session(type('H', (), {'lang': 'zh'})(), None, {'signal': 'S1', 'reason': 'x'}, 'm')
        s.home = self.tmp
        cfg = s.cfg('m')
        self.assertEqual((cfg['fence'], cfg['docker']), (True, False))
        class Adapter:
            def argv(self, port):
                return ['opencode', 'serve']
        oc = type('X', (da._OC, Adapter), {})()
        oc.cfg, oc.da_home = cfg, self.tmp
        argv = oc.argv(1)
        self.assertIn('AGENTJ_DEFAULT_AGENT=1', argv)
        self.assertEqual(argv[-2:], ['opencode', 'serve'])


if __name__ == '__main__':
    unittest.main()
