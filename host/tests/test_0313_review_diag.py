"""0.31.13 security review (评审纠正) item 3: the Default Agent's `agentj doctor` asks the host for `health` with the closed
`diag` flag — only when serve runs this very version — and the host then runs a read-only doctor: no upgrade repair or
hand-off, shared hooks / inbound / task auth inspected only. A friend's turn is refused."""
import _hermetic  # noqa: F401
import contextlib
import getpass
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import doctor, update, upgrade_friend

USER = getpass.getuser()
ROWS = [doctor._c('bound', doctor.OK, 'Agent J 账号 / Agent J account acme-canary-slug · 用设置码加入 / joined with a setup code'),
        doctor._c('friends', doctor.WARN, '开 / on · AJ-peer-canary · 需要已付费席位 / needs a paid seat', 'agentj login'),
        doctor._c('relay', doctor.OK, 'wss://u:pw-canary@relay.example.com/path-canary (TLS + WebSocket) · proxy / 代理 '
                                      'http://pu:pp-canary@proxy.example:8080'),
        doctor._c('update', doctor.FAIL, f'读不了 / unreadable (PermissionError: /home/{USER}/.local/state/x)',
                  f'ls -l /home/{USER}/.local/state'),
        doctor._c('dashboard', doctor.OK, 'https://dash.example.com:8443/path-canary?token=t-canary · ok')]


def diag_out():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        doctor.diag()
    return json.loads(out.getvalue())['checks']


class ReadOnly(unittest.TestCase):
    def test_diag_never_repairs_the_upgrade(self):
        with patch.object(update, 'upgrade_due', lambda st: True), patch.object(doctor, '_fenced', lambda: False), \
                patch.object(update, 'repair_upgrade', side_effect=AssertionError('repair ran')) as rep, \
                patch.object(doctor, 'run', lambda **kw: [dict(r) for r in ROWS]) as run:
            diag_out()
        rep.assert_not_called()

    def test_shared_hooks_inbound_task_auth_inspected_only(self):
        seen = {}

        def rec(name):
            return lambda st, **kw: seen.setdefault(name, kw) and None
        names = ('check_shared_inbound', 'check_shared_hooks', 'check_claude_task_auth')
        with contextlib.ExitStack() as s:
            for n in names:
                s.enter_context(patch.object(doctor, n, rec(n)))
            s.enter_context(patch.object(doctor.service, 'status', lambda *a, **k: {'installed': False, 'kind': 'none'}))
            s.enter_context(patch.object(doctor.service, '_systemctl', side_effect=AssertionError('systemctl')))
            doctor.run(offline=True, diag=True)
        self.assertEqual(seen, {n: {'read_only': True} for n in names})

    def test_client_asks_with_the_flag_and_only_its_own_version(self):
        calls = []

        def host(st, op, timeout=60, **kw):
            calls.append((op, kw))
            return {'ok': True, 'version': 'other'} if op == 'ping' else {'ok': True, 'checks': ROWS}
        with patch.object(update, '_host', host), patch.object(doctor, '_fenced', lambda: True), \
                patch.dict(os.environ, {'AGENTJ_DEFAULT_AGENT': '1'}):
            self.assertIsNone(doctor._host_rows())          # an older / newer serve would run its full doctor: not asked
            self.assertEqual(calls, [('ping', {})])
            with patch.object(update, '__version__', 'other'):
                doctor._host_rows()
        self.assertEqual(calls[-1], ('health', {'diag': True}))

    def test_host_runs_the_read_only_profile(self):
        argv = []

        def run(a, **kw):
            argv.append(a)
            return SimpleNamespace(stdout=json.dumps({'checks': []}), returncode=0)
        st = SimpleNamespace(root=Path(tempfile.gettempdir()), log=lambda *a, **k: None)
        with patch.object(update, 'market_managed', lambda *a: False):
            self.assertTrue(update.host_op(st, {'op': 'health', 'diag': True}, {}, run)['ok'])
        self.assertEqual(argv[0][-1], 'from agentj import doctor; doctor.diag()')     # not `agentj doctor --json`


class FriendTurn(unittest.TestCase):
    def test_refused_while_a_friend_turn_runs(self):
        h = SimpleNamespace(st=SimpleNamespace(log=lambda *a, **k: None))
        with patch.object(upgrade_friend, 'origin', lambda host, caller=None: {'kind': 'friend_task', 'fid': ''}):
            self.assertEqual(upgrade_friend.host_op_refusal(h, {'op': 'health', 'diag': True})['why'], 'friend_request')
        with patch.object(upgrade_friend, 'origin', lambda host, caller=None: None):
            self.assertIsNone(upgrade_friend.host_op_refusal(h, {'op': 'health', 'diag': True}))

    def test_plain_health_refused_in_a_friend_turn_too(self):     # re-review: cross-trust boundary, closed in 0.31.13
        h = SimpleNamespace(st=SimpleNamespace(log=lambda *a, **k: None))
        with patch.object(upgrade_friend, 'origin', lambda host, caller=None: {'kind': 'friend_task', 'fid': ''}):
            self.assertEqual(upgrade_friend.host_op_refusal(h, {'op': 'health'})['why'], 'friend_request')
            self.assertIsNone(upgrade_friend.host_op_refusal(h, {'op': 'ping'}))
        with patch.object(upgrade_friend, 'origin', lambda host, caller=None: None):     # the owner's turn
            self.assertIsNone(upgrade_friend.host_op_refusal(h, {'op': 'health'}))


if __name__ == '__main__':
    unittest.main()
