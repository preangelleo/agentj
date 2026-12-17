"""st_8GQGfE0fJhOfQBtkYUFvGQ (0.31.20, macOS, isolation on): the Agent's `agentj mail setup` cannot reach control.sock inside
the fence, the address is never saved, and `agentj mail password` then came back at once as a bare
{"result": "refused", "why": "incomplete"} with no words and no host.log line — read by the Agent as "the host did not
recognise the owner". Journey: real fenced CLI subprocess, control.sock denied, real Agent socket, synthetic config only."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import elevate, mail

CODE = '''
import os, socket, sys
from agentj import cli
from agentj.state import State
old = socket.socket.connect
def denied(self, path):
    if str(path).endswith('control.sock'):
        raise (PermissionError(1, 'denied') if os.environ['J_MAC'] == '1' else FileNotFoundError())
    return old(self, path)
socket.socket.connect = denied
State.exists = lambda *_: (_ for _ in ()).throw(PermissionError(1, 'hidden'))
cli.main(['mail'] + sys.argv[1:] + ['--json'])
'''


class FencedMailJourney(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from agentj.state import State
        from test_l1 import _host
        self.tmp = tempfile.TemporaryDirectory(prefix='j0323-')
        self.addCleanup(self.tmp.cleanup)
        st = State(Path(self.tmp.name) / 's'); st.init()
        self.lines = []
        st.log = lambda ev, **kw: self.lines.append((ev, kw))
        self.host = _host(st, [])
        self.host.push_notify = lambda *_: None
        self.host.mail = mail.Mail(self.host)       # blank config: nothing saved yet, as on the customer's host
        self.el = elevate.Elevator(self.host)
        self.host.elevate = self.el
        await self.el.start()
        self.addAsyncCleanup(self.el.stop)

    async def run_cli(self, *argv, mac=True):
        env = dict(os.environ, AGENTJ_FENCED='1', AGENTJ_STATE_DIR=str(Path(self.tmp.name) / 'hidden'),
                   AGENTJ_ELEVATE_SOCK=str(self.el.sock_path), J_MAC='1' if mac else '0',
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        with patch.object(mail.mail_recovery, 'recover', return_value=None):
            p = await asyncio.create_subprocess_exec(sys.executable, '-c', CODE, *argv, env=env,
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(p.communicate(), 20)
        return p.returncode, json.loads(out), err.decode()

    async def test_setup_then_password_tells_the_owner_where_to_do_it(self):
        for mac in (True, False):
            with self.subTest(mac=mac):
                rc, res, _ = await self.run_cli('setup', '--address', 'demo@example.com', mac=mac)
                self.assertEqual(rc, 1)
                self.assertFalse(res['ok'])
                self.assertIn('邮件通道', res['detail'])            # not 「Agent J 没在运行」 (the Linux fence used to say that)
                self.assertEqual(mail.read_config(self.host.st)['address'], '')
                rc, res, err = await self.run_cli('password', mac=mac)
                self.assertEqual(rc, 1)
                self.assertEqual((res['result'], res['why']), ('refused', 'incomplete'))
                self.assertIn('邮件通道', res['detail'])            # where the owner fills the address and the code
                self.assertIn('设置邮箱授权码', res['detail'])
                self.assertIn('邮件通道', err)
                self.assertFalse(self.el.cards)                     # still no card: nothing is widened
                self.assertIn(('mail_password', {'result': 'refused', 'why': 'incomplete'}),
                              [(ev, {k: kw.get(k) for k in ('result', 'why')}) for ev, kw in self.lines])
                self.lines.clear()

    async def test_saved_config_still_opens_the_card(self):
        """Positive control: with the address saved (from the phone) the same fenced command sends the card."""
        self.host.mail.set_config(mail.apply_preset(mail.blank_config(), 'gmail', 'demo@example.com'))
        self.host._approvers = lambda: ['dev']
        seen = asyncio.Event()

        async def deliver(msg, only, cid):
            seen.set()
            return {'complete': True, 'accepted': 1}
        with patch.object(self.el, '_deliver_card', deliver):
            task = asyncio.create_task(self.run_cli('password'))
            await asyncio.wait_for(seen.wait(), 20)
            self.assertEqual([c['name'] for c in self.el.cards.values()], ['AGENTJ_MAIL_PASSWORD'])
            self.el.cancel_all('denied')
            rc, res, _ = await task
        self.assertEqual(res['result'], 'denied')
        self.assertFalse(mail.has_secret(self.host.st, 'demo@example.com'))


if __name__ == '__main__':
    unittest.main()
