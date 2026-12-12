"""R8 F2: the two owner-data-route preferences reuse the existing config card."""
import _hermetic  # noqa: F401
import asyncio
import copy
import unittest
from unittest.mock import patch

from agentj import ctl_auth, preferences as p, uv_list
from test_p318_approval_merge import ConfigCards


class RoutingKeys(unittest.TestCase):
    def test_only_the_two_default_assistant_keys_are_enumerated(self):
        old = p.defaults()
        for key, value in (('agent.default_agent', False), ('agent.default_agent_region', 'cn')):
            new = copy.deepcopy(old)
            p.put(new, key, value)
            self.assertEqual(uv_list.config_keys(ctl_auth.security_changes(old, new)), [key])
        self.assertEqual(uv_list.config_keys(['agent.default_agent_extra']), [])
        new = copy.deepcopy(old)
        p.put(new, 'agent.instructions', 'ordinary preference')
        self.assertEqual(ctl_auth.security_changes(old, new), [])


class RoutingCards(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = ConfigCards.asyncSetUp
    ctl = ConfigCards.ctl
    agent_set = ConfigCards.agent_set
    settle = ConfigCards.settle
    open_cards = ConfigCards.open_cards

    async def asyncTearDown(self):
        for _, future, gone in self.cards:
            if not future.done():
                future.set_result({'behavior': 'deny'})
        await asyncio.gather(*list(getattr(self.host, '_ctl_bg', ())), return_exceptions=True)
        self.server.close()
        await self.server.wait_closed()

    def seed(self, key, value):
        text = self.p.edit(self.p.read()[0], key, value)
        self.p.commit_files(self.st, text, self.p.validate(self.p.parse(text)))
        self.host.preferences = self.p.effective(self.st)

    async def test_agent_set_is_pending_until_owner_allows(self):
        for key, value in (('agent.default_agent', False), ('agent.default_agent_region', 'cn')):
            before = self.p.get(self.host.preferences, key)
            out = await self.agent_set(key, value)
            self.assertEqual(out.get('code'), 'owner_approval', out)
            self.assertEqual(self.p.get(self.p.validate(self.p.read()[1]), key), before)
            self.assertTrue(await self.settle(lambda: bool(self.open_cards())))
            changes, future, _ = self.open_cards()[0]
            self.assertEqual(changes, {key: value})
            future.set_result({'behavior': 'allow'})
            self.assertTrue(await self.settle(lambda: self.p.get(self.host.preferences, key) == value))
            self.assertEqual(self.p.get(self.p.read()[1], key), value)
            self.assertTrue(await self.settle(lambda: not self.host._cfg_cards))

    async def test_agent_unset_region_is_not_a_free_route_bypass(self):
        self.seed('agent.default_agent_region', 'cn')
        raw = self.p.edit(self.p.read()[0], 'agent.default_agent_region', None, remove=True)
        out = await self.ctl({'cmd': 'config_apply', 'raw': raw})
        self.assertEqual(out.get('code'), 'owner_approval', out)
        self.assertTrue(await self.settle(lambda: bool(self.open_cards())))
        changes, future, _ = self.open_cards()[0]
        self.assertEqual(changes, {'agent.default_agent_region': 'auto'})
        future.set_result({'behavior': 'deny'})
        self.assertTrue(await self.settle(lambda: not self.host._cfg_cards))
        self.assertEqual(self.p.get(self.host.preferences, 'agent.default_agent_region'), 'cn')

    async def test_agent_unset_switch_cannot_silently_enable_it(self):
        self.seed('agent.default_agent', False)
        raw = self.p.edit(self.p.read()[0], 'agent.default_agent', None, remove=True)
        out = await self.ctl({'cmd': 'config_apply', 'raw': raw})
        self.assertEqual(out.get('code'), 'owner_approval', out)
        self.assertFalse(self.p.get(self.host.preferences, 'agent.default_agent'))

    async def test_owner_terminal_claim_applies_without_card(self):
        reader, writer = await asyncio.open_unix_connection(str(self.st.sock_path))
        import json
        with patch.object(ctl_auth, 'refusal', return_value=None):
            writer.write(b'{"cmd":"claim"}\n')
            await writer.drain()
            claim = json.loads(await reader.readline())
            self.assertTrue(claim['ok'], claim)
            raw = self.p.edit(self.p.read()[0], 'agent.default_agent_region', 'global')
            writer.write((json.dumps({'cmd': 'config_apply', 'claim': claim['claim'], 'raw': raw}) + '\n').encode())
            await writer.drain()
            out = json.loads(await reader.readline())
        writer.close()
        await writer.wait_closed()
        self.assertTrue(out['ok'], out)
        self.assertEqual(self.p.get(self.host.preferences, 'agent.default_agent_region'), 'global')
        self.assertEqual(self.cards, [])

    async def test_phone_apply_uses_existing_owner_path_without_second_card(self):
        raw = self.p.edit(self.p.read()[0], 'agent.default_agent', False)
        result = await self.host.apply_preferences(raw)
        self.assertTrue(result['ok'], result)
        self.assertFalse(self.p.get(self.host.preferences, 'agent.default_agent'))
        self.assertEqual(self.cards, [])

    async def test_agent_reload_keeps_running_region_until_owner_approval(self):
        self.seed('agent.default_agent_region', 'cn')
        raw = self.p.edit(self.p.read()[0], 'agent.default_agent_region', 'auto')
        self.p.path().write_text(raw)
        with patch('agentj.service.reload_service_env', return_value=[]):
            result = await self.host.reload_config(trusted=False, by='agent')
        self.assertEqual(result['pending'], ['agent.default_agent_region'])
        self.assertEqual(self.p.get(self.host.preferences, 'agent.default_agent_region'), 'cn')
        self.assertTrue(await self.settle(lambda: bool(self.open_cards())))
        self.open_cards()[0][1].set_result({'behavior': 'deny'})
        self.assertTrue(await self.settle(lambda: not self.host._cfg_cards))
        self.assertEqual(self.p.get(self.host.preferences, 'agent.default_agent_region'), 'cn')

    async def test_offline_cli_does_not_write_the_two_routing_keys(self):
        before = self.p.path().read_bytes()
        for key, value in (('agent.default_agent', False), ('agent.default_agent_region', 'global')):
            raw = self.p.edit(self.p.read()[0], key, value)
            with patch('agentj.names.ctl_call', return_value=None):
                with self.assertRaises(self.p.ConfigError):
                    self.p.transact(self.st, raw)
            self.assertEqual(self.p.path().read_bytes(), before)
