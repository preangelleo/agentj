"""R8 F2: the two Default Agent preferences are ordinary settings (1223): applied at once, no card."""
import _hermetic  # noqa: F401
import asyncio
import copy
import unittest
from unittest.mock import patch

from agentj import ctl_auth, preferences as p, uv_list
from test_p318_approval_merge import ConfigCards


class RoutingKeys(unittest.TestCase):
    def test_the_two_default_assistant_keys_are_not_enumerated(self):
        old = p.defaults()
        for key, value in (('agent.default_agent', False), ('agent.default_agent_region', 'cn'),
                           ('agent.instructions', 'ordinary preference')):
            new = copy.deepcopy(old)
            p.put(new, key, value)
            self.assertEqual(ctl_auth.security_changes(old, new), [])
            self.assertEqual(uv_list.config_keys([key]), [])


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

    async def test_agent_set_applies_at_once(self):
        for key, value in (('agent.default_agent', False), ('agent.default_agent_region', 'cn')):
            out = await self.agent_set(key, value)
            self.assertTrue(out['ok'], out)
            self.assertEqual(self.p.get(self.host.preferences, key), value)
            self.assertEqual(self.p.get(self.p.read()[1], key), value)
        self.assertEqual(self.cards, [])

    async def test_agent_unset_returns_to_the_default_at_once(self):
        for key, value, default in (('agent.default_agent_region', 'cn', 'auto'), ('agent.default_agent', False, True)):
            self.seed(key, value)
            raw = self.p.edit(self.p.read()[0], key, None, remove=True)
            out = await self.ctl({'cmd': 'config_apply', 'raw': raw})
            self.assertTrue(out['ok'], out)
            self.assertEqual(self.p.get(self.host.preferences, key), default)
        self.assertEqual(self.cards, [])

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

    async def test_agent_reload_applies_a_hand_edited_region(self):
        self.seed('agent.default_agent_region', 'cn')
        raw = self.p.edit(self.p.read()[0], 'agent.default_agent_region', 'auto')
        self.p.path().write_text(raw)
        with patch('agentj.service.reload_service_env', return_value=[]):
            result = await self.host.reload_config(trusted=False, by='agent')
        self.assertEqual(result['pending'], [])
        self.assertEqual(self.p.get(self.host.preferences, 'agent.default_agent_region'), 'auto')
        self.assertEqual(self.cards, [])

    async def test_offline_cli_writes_the_two_routing_keys(self):
        for key, value in (('agent.default_agent', False), ('agent.default_agent_region', 'global')):
            raw = self.p.edit(self.p.read()[0], key, value)
            with patch('agentj.names.ctl_call', return_value=None):
                self.p.transact(self.st, raw)
            self.assertEqual(self.p.get(self.p.read()[1], key), value)
