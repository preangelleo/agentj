"""0.31.13 security review (评审纠正) of the take-over chain: the first take-over shows the one-time data notice and sends
nothing to the third-party model; a cancelled stand-in turn leaves the owner's turn failed; the fenced OpenCode env keeps
proxy origins only and no key-shaped name."""
import _hermetic  # noqa: F401
import asyncio
import unittest
from unittest.mock import patch

from agentj import default_agent as da
import test_0313_v3_takeover_visible as v3
from test_0312_r2_default_agent import Base, FakeOC


class FirstTakeOver(Base):
    failed_turn = v3.Visible.failed_turn

    async def test_first_take_over_sends_nothing_to_the_model(self):
        h, a = await self.failed_turn()
        self.assertIn(da.REGION_NOTE['zh'], h.page())
        self.assertFalse([p for o in FakeOC.made for p in o.prompts])   # the owner's message waits for the notice to be seen
        self.assertTrue(h.cur_failed)

    async def test_later_take_over_answers(self):
        h, a = await self.failed_turn(told=True)
        self.assertNotIn(da.REGION_NOTE['zh'], h.page())
        self.assertEqual([p[-10:] for o in FakeOC.made for p in o.prompts], [' J 现在状态怎么样'])

    async def test_cancelled_stand_in_turn_leaves_the_turn_failed(self):
        async def cancelled(self, send):
            raise asyncio.CancelledError
        with patch.object(da.Session, 'turn', cancelled), self.assertRaises(asyncio.CancelledError):
            await self.failed_turn(told=True)
        self.assertTrue(self.host.cur_failed)

    async def test_unanswered_stand_in_turn_leaves_the_turn_failed(self):
        async def no(self, send):
            return False
        with patch.object(da.Session, 'turn', no):
            h, a = await self.failed_turn(told=True)
        self.assertTrue(h.cur_failed)


class ProxyOrigin(unittest.TestCase):
    def test_proxy_values_keep_scheme_host_port_only(self):
        env = {'HTTPS_PROXY': 'http://u:p-canary@proxy.example:8080/w?token=t-canary',
               'http_proxy': 'http://u:p-canary/w@h.example',                        # '/' inside the userinfo
               'ALL_PROXY': 'socks5h://[::1]:1080/', 'all_proxy': 'u:p-canary@proxy.example:8080',   # no scheme
               'HTTP_PROXY': 'ftp://proxy.example:21', 'NO_PROXY': 'localhost,127.0.0.1'}
        out = da._OC()._launch_env(env)
        self.assertEqual(out, {'ALL_PROXY': 'socks5h://[::1]:1080', 'NO_PROXY': 'localhost,127.0.0.1'})   # credentials: dropped
        self.assertFalse([v for v in out.values() if 'canary' in v])


class CredentialsDropped(unittest.TestCase):
    def test_a_value_with_credentials_is_dropped(self):
        for v in ('http://u:123/w@h.example', 'http://u:p@proxy.example:8080', 'socks5://u@127.0.0.1:9', 'http://h.example/a@b'):
            self.assertIsNone(da.origin(v), v)                  # re-review N-c: a numeric password is no port
        env = {'HTTPS_PROXY': 'http://u:123/w@h.example', 'HTTP_PROXY': 'http://proxy.example:8080'}
        self.assertEqual(da._OC()._launch_env(env), {'HTTP_PROXY': 'http://proxy.example:8080'})


class KeyShapedNames(unittest.TestCase):
    def test_no_key_shaped_name_through_the_wildcards(self):
        names = ('LC_API_KEY', 'LC_TOKEN', 'LC_X', 'OPENCODE_DISABLE_X_TOKEN', 'OPENCODE_DISABLE_API_KEY',
                 'OPENCODE_DISABLE_SECRET_STORE', 'OPENCODE_DISABLE_PASSWORD', 'OPENCODE_DISABLE_AUTH', 'OPENCODE_DISABLE_CREDS')
        self.assertEqual(da._OC()._launch_env({k: 'v' for k in names}), {})
        kept = ('LC_ALL', 'LC_CTYPE', 'LC_MESSAGES', 'LC_TIME', 'OPENCODE_DISABLE_AUTOUPDATE', 'OPENCODE_DISABLE_SHARE')
        self.assertEqual(set(da._OC()._launch_env({k: 'v' for k in kept})), set(kept))


if __name__ == '__main__':
    unittest.main()
