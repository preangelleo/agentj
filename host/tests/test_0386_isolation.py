"""Isolated local state and virtual passkeys for the authenticated isolation switch."""
import _hermetic  # noqa: F401
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from agentj import config_migrations, controls, isolation, passkey, preferences, serve, uv_list, wire
from agentj.state import State, _write_private
from test_controls import sign
from test_l1 import Phone, _ready


KEY = 'agent.isolation'
ACTION = 'isolation_set'


class Configuration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='aj-iso-')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.work = self.base / 'work'
        self.work.mkdir()
        env = mock.patch.dict(os.environ, {'HOME': tmp.name, 'XDG_CONFIG_HOME': str(self.base / 'config'),
                                          'AGENTJ_STATE_DIR': str(self.base / 's')})
        env.start()
        self.addCleanup(env.stop)
        self.st = State()
        self.st.init(relay='ws://127.0.0.1:1')
        self.st.set_agent_config('codex', str(self.work), record_root=False)

    def installed_before_change(self, fence=None):
        cfg = self.st.config()
        cfg.pop('isolation_default', None)
        if fence is not None:
            cfg['agent']['fence'] = fence
        _write_private(self.st.config_path, json.dumps(cfg).encode())

    def put_raw(self, value):
        preferences.ensure()
        raw = preferences.edit(preferences.read()[0], KEY, value)
        _write_private(preferences.path(), raw.encode())

    def migrate(self):
        with mock.patch('agentj.names.ctl_call', return_value=None):
            return config_migrations.run(self.st)

    def test_fresh_defaults_to_off_and_remains_off(self):
        self.assertIs(preferences.SCHEMA[KEY]['default'], False)
        self.assertIs(self.st.agent_config()['fence'], False)
        self.migrate()
        self.assertIs(self.st.agent_config()['fence'], False)

    def test_legacy_unset_is_preserved_and_pinned(self):
        self.installed_before_change()
        self.assertIs(self.st.agent_config()['fence'], True)
        self.migrate()
        self.assertIs(preferences.get(preferences.read()[1], KEY), True)
        self.assertIs(self.st.agent_config()['fence'], True)
        self.assertEqual(self.migrate()['applied'], [])

    def test_legacy_explicit_off_is_preserved(self):
        self.installed_before_change()
        self.put_raw(False)
        self.migrate()
        self.assertIs(self.st.agent_config()['fence'], False)

    def test_explicit_off_wins_old_on_flag(self):
        self.installed_before_change(fence=True)
        self.put_raw(False)
        self.migrate()
        self.assertIs(self.st.agent_config()['fence'], False)
        # 0311 acceptance S-1: 0.31.0 wrote `fence: true` for every configured Agent — the old default, not an owner's
        # choice, and 0.31.0 itself ran such a host unfenced. Not a conflict (explicit on + `--unfenced` still is, below).
        self.assertIs(isolation.choice(self.st)['conflict'], False)

    def test_failed_choice_write_rolls_back_and_preserves_legacy_state(self):
        self.installed_before_change()
        preferences.ensure()
        before = preferences.path().read_bytes()

        def fail_choice(path, data):
            if path == isolation.choice_path(self.st):
                raise OSError("test choice storage failure")
            _write_private(path, data)

        with mock.patch('agentj.preferences._write_private', side_effect=fail_choice), self.assertRaises(OSError):
            self.migrate()
        self.assertEqual(preferences.path().read_bytes(), before)
        self.assertIs(self.st.agent_config()['fence'], True)
        self.assertFalse((self.st.root / 'config-migrations' / (isolation.MIGRATION + '.json')).exists())
        self.migrate()
        self.assertIs(isolation.choice(self.st)['value'], True)

    def test_legacy_unfenced_flag_is_preserved(self):
        self.installed_before_change(fence=False)
        self.migrate()
        self.assertIs(preferences.get(preferences.read()[1], KEY), False)
        self.assertIs(self.st.agent_config()['fence'], False)

    def test_explicit_on_wins_conflict(self):
        self.installed_before_change(fence=False)
        self.put_raw(True)
        self.migrate()
        host = serve.Host(self.st, read_stdin=False)
        self.assertIs(self.st.agent_config()['fence'], True)
        self.assertIs(host.host_info()['isolation']['conflict'], True)

    def test_raw_edit_after_migration_does_not_widen_at_startup(self):
        self.installed_before_change()
        self.migrate()
        self.put_raw(False)
        host = serve.Host(self.st, read_stdin=False)
        self.assertIs(host.host_info()['isolation']['target'], True)
        self.assertIs(host.agent_cfg['fence'], True)

    def test_invalid_legacy_configuration_never_uses_new_default(self):
        self.installed_before_change()
        preferences.ensure()
        preferences.path().write_text('{ wrong')
        with self.assertRaises(preferences.ConfigError):
            self.migrate()
        host = serve.Host(self.st, read_stdin=False)
        self.assertIs(host.agent_cfg['fence'], True)


class SignedSwitch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='aj-iso-')
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {'HOME': tmp.name, 'XDG_CONFIG_HOME': tmp.name + '/cfg',
                                          'AGENTJ_STATE_DIR': tmp.name + '/s'})
        env.start()
        self.addCleanup(env.stop)
        self.st = State()
        self.st.init(relay='ws://127.0.0.1:1')
        with mock.patch('agentj.names.ctl_call', return_value=None):
            config_migrations.run(self.st)
        self.host = serve.Host(self.st, read_stdin=False)
        self.host.configure_claude_inbound = mock.MagicMock()
        self.phone = Phone(self.st, with_passkey=True)
        self.session = _ready(self.host, self.phone)
        self.session.p33 = True
        self.sent = []

        async def send(_session, obj):
            self.sent.append(obj)
            return True

        self.host.send_app = send

    def target(self, value):
        return {'value': value, 'revision': self.host.host_info()['isolation']['revision']}

    def signed(self, value, **options):
        target = self.target(value)
        return sign(self.phone, ACTION, target, {'t': ACTION, 'r': 'isolation-1', 'target': target}, **options)

    async def transmit(self, obj):
        start = len(self.sent)
        await self.host._app(self.session, obj)
        return next((m for m in self.sent[start:] if m.get('r') == obj.get('r')), None)

    def assertion(self, obj, flags=0x05):
        phone = self.phone
        ch = passkey.elevate_challenge(self.host.channel, phone.did, obj['n'], ACTION, obj['n'],
                                       controls.object_digest(ACTION, obj['target']))
        return {**obj, 'fa': phone.auth.assert_(ch, b'0', nonce=b'0', flags=flags)}

    async def select(self, value):
        obj = self.signed(value)
        before = preferences.path().read_bytes()
        offer = await self.transmit(obj)
        self.assertEqual(offer['why'], 'passkey_required')
        self.assertEqual(preferences.path().read_bytes(), before)
        result = await self.transmit(self.assertion(obj))
        self.assertTrue(result['ok'], result)
        self.assertIs(result['isolation']['target'], value)
        self.assertIs(preferences.get(preferences.read()[1], KEY), value)
        return obj

    async def test_fresh_uv_required_in_both_directions(self):
        turn_on = await self.select(True)
        await self.select(False)
        self.assertEqual((await self.transmit(self.assertion(turn_on)))['why'], 'changed')
        self.assertIs(self.host.host_info()['isolation']['target'], False)

    async def test_dismiss_expired_and_no_uv_leave_the_setting_unchanged(self):
        old = preferences.path().read_bytes()
        dismissed = await self.transmit(self.signed(True))
        self.assertEqual(dismissed['why'], 'passkey_required')
        no_uv = await self.transmit(self.assertion(self.signed(True), flags=0x01))
        self.assertEqual(no_uv['why'], 'passkey_failed')
        expired = self.signed(True, ts=int(time.time() * 1000) - 300000)
        self.assertEqual((await self.transmit(self.assertion(expired)))['why'], 'stale')
        self.assertEqual(preferences.path().read_bytes(), old)

    async def test_old_settings_write_and_untrusted_apply_cannot_change_isolation(self):
        old = preferences.path().read_bytes()
        result = await self.transmit({'t': 'pref_set', 'r': 'denied', 'key': KEY, 'value': True})
        self.assertEqual(result['problem'], 'not_allowed')
        self.assertEqual(preferences.path().read_bytes(), old)
        raw = preferences.edit(preferences.read()[0], KEY, True)
        self.host.ask = mock.AsyncMock(return_value={'behavior': 'deny'})
        self.host._ctl_send = mock.AsyncMock()
        await self.host._ctl_config_from_agent(None, raw)
        self.assertEqual(self.host._ctl_send.await_args.args[1]['code'], 'owner_approval')
        for task in list(self.host._ctl_bg):
            await task
        self.host.ask.assert_awaited_once()
        self.assertEqual(preferences.path().read_bytes(), old)
        self.assertTrue(uv_list.required('agentj config', {'changes': {KEY: True}}))

    async def test_claimed_config_set_returns_a_single_activation_receipt(self):
        raw = preferences.edit(preferences.read()[0], KEY, True)
        result = await self.host.apply_preferences(raw, isolation_authorized=True)
        self.assertTrue(result['ok'], result)
        self.assertNotIn('reload', result.get('needs', []))
        self.assertEqual(result['isolation']['status'], 'next_message')
        self.assertIn('下一条消息起生效', result['verify']['detail'])

    async def test_unavailable_fence_rejects_the_choice_before_persistence(self):
        self.host.agent_cfg = {'kind': 'codex', 'dir': str(self.st.root.parent)}
        old = preferences.path().read_bytes()
        with mock.patch('agentj.fence.problem', return_value='no_bwrap'):
            result = await self.transmit(self.assertion(self.signed(True)))
        self.assertEqual(result['why'], 'fence_unavailable')
        self.assertEqual(preferences.path().read_bytes(), old)
        self.assertIs(isolation.choice(self.st)['value'], False)

    async def test_config_change_invalidates_existing_uv_offer(self):
        pending = self.signed(True)
        self.assertEqual((await self.transmit(pending))['why'], 'passkey_required')
        self.assertTrue((await self.host.set_pref('appearance.theme', 'dark'))['ok'])
        self.assertEqual((await self.transmit(self.assertion(pending)))['why'], 'changed')
        self.assertIs(isolation.choice(self.st)['value'], False)

    async def test_uv_list_still_protects_native_writes_when_isolation_off(self):
        self.assertIs(self.host.host_info()['isolation']['target'], False)
        env = uv_list.host_environment(self.host)
        control = {'file_path': str(isolation.choice_path(self.st))}
        self.assertTrue(uv_list.required('Edit', control, env=env))
        self.assertFalse(uv_list.required('Edit', {'file_path': str(self.st.root.parent / 'ordinary.txt')}, env=env))

    async def test_core_reopens_its_toolbox_and_mcp_for_the_next_choice(self):
        from agentj.core.adapter import CoreAgent
        cfg = {'kind': 'core', 'dir': str(self.st.root.parent), 'fence': False}
        agent = CoreAgent(self.host, cfg)
        self.host.agent_cfg = cfg
        self.host.agent = agent
        old_toolbox = agent.toolbox = mock.Mock()
        old_toolbox.proc.returncode = None
        old_hub = agent.hub = mock.Mock()
        agent.isolation_effective = False

        with mock.patch('agentj.fence.problem', return_value=None):
            await self.select(True)
        self.assertTrue(agent.isolation_pending)
        await agent._identity_refresh()
        old_toolbox.close.assert_called_once()
        old_hub.close.assert_called_once()
        self.assertIsNone(agent.toolbox)
        self.assertIsNone(agent.hub)
        self.assertIs(agent.cfg['fence'], True)

    async def test_readback_is_available_without_a_new_assertion(self):
        await self.select(True)
        result = await self.transmit({'t': 'pref_get', 'r': 'readback'})
        self.assertIs(result['host']['isolation']['target'], True)
