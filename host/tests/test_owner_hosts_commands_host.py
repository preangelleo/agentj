"""Commands against a real temporary Host; missing runtime dependencies are ERRORS."""
from test_owner_hosts_host import OwnerHostsHost
import io
import json
from contextlib import redirect_stdout
from agentj import cli, owner_hosts as oh
from unittest import IsolatedAsyncioTestCase, mock


class CommandsHost(IsolatedAsyncioTestCase):
    asyncSetUp = OwnerHostsHost.asyncSetUp
    target = OwnerHostsHost.target
    signed = OwnerHostsHost.signed
    send = OwnerHostsHost.send
    with_uv = OwnerHostsHost.with_uv
    bind = OwnerHostsHost.bind
    classify = OwnerHostsHost.classify

    def request(self, **kw):
        return oh.handle_commands(self.host, {'cmd': 'owner_hosts_commands', **kw})

    async def test_live_table_then_unbind(self):
        await self.bind()
        with mock.patch.object(oh, 'discover_config', side_effect=AssertionError('discovery')):
            out = self.request()
        self.assertTrue(out['ok'])
        self.assertIsNone(self.host.owner_hosts._receipt)
        for remote, cat in [('rm -rf /srv/code', 'delete'), ('cat .env', 'credentials')]:
            text = self.request(remote=remote)['rows'][0]['ssh']
            self.assertIn(cat, self.classify(text).cats)
        self.st.remove_device(self.phone.did)
        self.assertFalse(self.request()['ok'])

    async def test_key_replacement_and_expiry(self):
        await self.bind()
        with mock.patch.object(self.st, 'sign_key', return_value=b'x'*32):
            self.assertFalse(self.request()['ok'])
        with mock.patch.object(oh.time, 'time', return_value=oh.time.time()+7200):
            self.assertFalse(self.request()['ok'])

    async def test_cli_and_direct_signed_table_agree_after_unbind(self):
        await self.bind()

        def run_cli(expected, *, refused=False):
            out = io.StringIO()
            with mock.patch.object(cli, 'State', return_value=self.st), \
                    mock.patch.object(cli.names, 'ctl_call',
                                      side_effect=lambda state, req, timeout: oh.handle_commands(self.host, req)) as ipc, \
                    redirect_stdout(out):
                argv = ['commands', 'devbox', '--json', '--remote', 'pwd']
                if refused:
                    with self.assertRaises(SystemExit) as err:
                        cli.cmd_owner_hosts(argv)
                    self.assertEqual(err.exception.code, 1)
                else:
                    cli.cmd_owner_hosts(argv)
            ipc.assert_called_once_with(self.st, {'cmd': 'owner_hosts_commands', 'alias': 'devbox', 'remote': 'pwd'}, 10)
            self.assertEqual(json.loads(out.getvalue()), expected)

        live = self.request(alias='devbox', remote='pwd')
        self.assertTrue(live['ok'])
        self.assertEqual(live['rows'][0]['ssh_argv'][-2:], ['devbox', 'pwd'])
        run_cli(live)
        self.assertTrue(self.st.remove_device(self.phone.did))
        refused = self.request(alias='devbox', remote='pwd')
        self.assertEqual(refused, {'ok': False, 'error': 'no_verified_table', 'rows': []})
        run_cli(refused, refused=True)
