"""vr-cloud-ledger-upgrade-1223: the packaged defaults keep what old updaters compare; an upgrade's record is true.

Updaters up to 0.30.22 check health inside the old process after installing: old SCHEMA in memory, new defaults.json5 on
disk, `schema/default drift` for the first difference. The packaged bytes therefore stay at the factory values of 0.30.21
and before (checked by the owner on the real 0.30.0, 0.30.10 and 0.30.13 wheels: heartbeat.daily_at '', agent.isolation
true); the current reader applies today's defaults on top.

Known exception: 0.30.22 alone shipped heartbeat.daily_at '08:00' (0.30.23 went back to ''). One byte cannot satisfy both
sides, so an upgrade from 0.30.22 reports exactly that key, and nothing here is changed for it; the new version corrects
the record on its first start (NewVersionCorrects).

OLD_FACTORY: the 0.31.23 user-tier defaults (where this mirror's history starts) with the two old values above, without the
three keys whose own notes date them later. Real wheels in $AGENTJ_OLD_WHEELS or ~/.cache/r3repro/wheels, any number of
versions, are run as well.
"""
import _hermetic  # noqa: F401
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import json5

from agentj import phone_update, preference_data, preferences, service, service_recovery, update, upgrade_diag
from test_0311_isolation_compat_defaults import CONFIG, _wheel_dir
import test_p0328_upgrade_health as health
import test_p277_upgrade_diag as diag

OLD_FACTORY = {
    'voice.wake_word': '', 'voice.wake_enabled': False, 'voice.wake_pronunciation': '', 'voice.wake_threshold': 0.25,
    'voice.asr.mode': 'local', 'voice.asr.engine': 'sensevoice', 'voice.asr.provider': 'openrouter',
    'voice.asr.model': 'qwen/qwen3-asr-1.7b', 'voice.asr.key_env': 'OPENROUTER_API_KEY', 'voice.asr.base_url': '',
    'voice.asr.hotwords': ['Agent J', 'Olares', 'Claude Code', 'Codex', 'OpenCode'], 'voice.asr.corrections': {},
    'voice.tts.mode': 'phone', 'voice.tts.voice': '', 'voice.tts.phone_voice': '', 'voice.tts.rate': 1.0,
    'voice.tts.provider': 'openai', 'voice.tts.model': 'gpt-realtime-2.1-mini', 'voice.tts.key_env': 'OPENAI_API_KEY',
    'voice.tts.command': [], 'voice.tts.command_timeout': 60, 'voice.tts.custom': {},
    'voice.tts.voice_hints': {'reply': 'warm', 'poem': 'warm', 'english': 'bright'}, 'voice.tts.app_id': '',
    'voice.tts.spoken': 'auto', 'voice.tts.spoken_model': 'mid', 'voice.tts.spoken_max_chars': 400,
    'voice.tts.shared_provider': 'auto', 'voice.tts.shared_compress': True, 'voice.tts.shared_model': '',
    'voice.tts.elevenlabs_voice': '', 'voice.tts.elevenlabs_voice_name': '', 'voice.tts.volcengine_voice': '',
    'voice.tts.volcengine_voice_name': '', 'voice.tts.text_prefix': {}, 'voice.tts.settings': {},
    'voice.speak_replies': False, 'voice.speak_notifications': False,
    'appearance.theme': 'system', 'appearance.language': 'zh', 'menu.items': [], 'keyboard.bindings': [],
    'channels.items': [{'id': 'phone', 'type': 'phone', 'disabled': False}],
    'approval.timeout': 120, 'approval.jev_threshold': 0.7, 'approval.goal_auto': True, 'approval.level': 'standard',
    'approval.goal_nocard': False, 'human.danger_extra': '', 'human.report_hostname': '', 'human.fence': '',
    'agent.working_root': '', 'agent.instructions': '', 'agent.private_instructions_file': '', 'agent.shared_identity': True,
    'agent.session_mode': 'independent', 'agent.shared_session_id': '', 'agent.shared_opencode_port': 0,
    'agent.high_risk_warnings': False, 'agent.approvals': 'standard', 'agent.isolation': True, 'agent.allow_docker': False,
    'agent.background_continuation': True, 'agent.default_agent': True, 'agent.main_thread_guard': True,
    'agent.main_thread_work_calls': 8, 'agent.main_thread_seconds': 180,
    'updates.mode': 'auto', 'updates.skill_categories': [], 'updates.auto_install': True, 'updates.report_failures': True,
    'telegram.groups': [], 'telegram.private_domains': [], 'telegram.forward': True, 'telegram.owner_commands': [],
    'proxy.https_env': '', 'proxy.http_env': '', 'proxy.no_proxy_env': '', 'proxy.https': '', 'proxy.http': '',
    'proxy.no_proxy': '', 'browser.enabled': True, 'browser.download_source': 'auto', 'browser.mirror': '',
    'browser.check_time': '08:00', 'background_done.enabled': True, 'owner.address': '',
    'heartbeat.enabled': True, 'heartbeat.interval_minutes': 60, 'heartbeat.daily_at': '', 'heartbeat.quiet_enabled': True,
    'heartbeat.memory_tidy_enabled': True, 'heartbeat.memory_tidy_start': '03:00', 'heartbeat.memory_tidy_end': '05:00',
    'heartbeat.memory_tidy_timezone': '', 'heartbeat.quiet_start': '23:00', 'heartbeat.quiet_end': '07:00',
    'heartbeat.context_max_tokens': 100000,
    'quota.reminders': True, 'quota.auto_switch': False, 'quota.auto_switch_main': False, 'quota.switch_at_weekly': 90,
    'quota.switch_at_5h': 80, 'quota.switch_scope': 'same-harness',
    'ui.card_hot_action': 'web-page-report', 'ui.composer_buttons': ['file', 'image', 'camera', 'mic', 'full'],
    'ui.forward_destination': '', 'ui.remote_servers': [],
    'imessage.enabled': False, 'imessage.interval_minutes': 5, 'imessage.delivery': 'instant_digest',
    'imessage.digest_at': '09:00,18:00', 'imessage.quiet_hours': '', 'imessage.strictness': 'standard',
    'imessage.codes': 'show', 'imessage.groups': True, 'imessage.llm': 'off', 'imessage.vip': [], 'imessage.mute': [],
    'imessage.instructions': '', 'api_keys.extra_env_files': [],
    'notify.enabled': True, 'notify.staging': True, 'notify.digest_timezone': 'Asia/Tokyo', 'notify.automations': [],
    'notify.card_reminders': [], 'jev.mode': '', 'jev.cheap': {}, 'skills.stale_days': 30, 'skills.suggest': True,
    'support.auto_report': True, 'support.auto_submit': False, 'inbox.voice_retention_hours': 24,
}

KNOWN = {'0.30.22': ['heartbeat.daily_at']}      # version → what its old process is expected to report, nothing else

# What a ≤ 0.30.22 reader does: the file is read at every call and compared with the schema loaded at start.
OLD_READER = '''
import json
from pathlib import Path
import json5
DATA = Path(__file__).with_name('config')
SCHEMA = json.loads((DATA / 'schema.json').read_text())['keys']
def get(doc, key):
    for part in key.split('.'):
        doc = doc[part]
    return doc
def defaults():
    out = json5.loads((DATA / 'defaults.json5').read_text(), allow_duplicate_keys=False)
    for k, m in SCHEMA.items():
        if m['tier'] == 'user' and get(out, k) != m['default']:
            raise RuntimeError('schema/default drift: ' + k)
    return out
'''

# argv: package parent, new config folder, site-packages with json5. The old module is loaded and used, the "installer"
# replaces the package data, and the same process asks again — as its post-install health check does. A reported key is put
# back to the old default and the question repeated, so every difference is listed, not only the first.
UPGRADE = '''
import json, shutil, sys
sys.path[:0] = [sys.argv[1], sys.argv[3]]
from pathlib import Path
import json5
from agentj import preference_data as old
old.defaults()
config = Path(old.__file__).with_name('config')
for name in ('schema.json', 'defaults.json5'):
    shutil.copy(Path(sys.argv[2]) / name, config / name)
found = []
while True:
    try:
        old.defaults()
        break
    except RuntimeError as e:
        prefix, _, key = str(e).partition('schema/default drift: ')
        if prefix or not key or key in found:
            raise
        found.append(key)
        doc = json5.loads((config / 'defaults.json5').read_text())
        *parents, leaf = key.split('.')
        node = doc
        for part in parents:
            node = node.setdefault(part, {})
        node[leaf] = old.SCHEMA[key]['default']
        (config / 'defaults.json5').write_text(json.dumps(doc))
print(json.dumps(found))
'''
NEEDED = ('agentj/__init__.py', 'agentj/preference_data.py', 'agentj/config/schema.json', 'agentj/config/defaults.json5')


def nested(flat):
    out = {}
    for key, value in flat.items():
        preference_data.put(out, key, value)
    return out


def drift(case, wheel):
    """→ the keys the wheel's own code reports once the new files replaced its own. Not a real wheel: SkipTest."""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='aj-old-process-'))
    case.addCleanup(shutil.rmtree, tmp, True)
    try:
        with zipfile.ZipFile(wheel) as z:
            missing = [n for n in NEEDED if n not in z.namelist()]
            if missing:
                raise unittest.SkipTest(f'{wheel.name}: not a real wheel, no {missing[0]}')
            z.extractall(tmp, [n for n in z.namelist() if n.startswith('agentj/')])
    except zipfile.BadZipFile:
        raise unittest.SkipTest(f'{wheel.name}: not a real wheel, not a zip file ({wheel.stat().st_size} bytes)') from None
    site = os.path.dirname(os.path.dirname(json5.__file__))
    r = subprocess.run([sys.executable, '-I', '-c', UPGRADE, str(tmp), str(CONFIG), site], capture_output=True, text=True, timeout=60)
    case.assertEqual(r.returncode, 0, r.stderr)
    return json.loads(r.stdout)


def version_of(wheel):
    return wheel.name.split('-')[1]


class OldProcessReadsNewPackage(unittest.TestCase):
    def folder(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix='aj-old-wheels-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        return tmp

    def stand_in(self, folder, version, **values):
        factory = {**OLD_FACTORY, **values}
        schema = {'keys': {k: {'tier': 'user', 'default': v} for k, v in factory.items()}}
        wheel = folder / f'agentj-{version}-py3-none-any.whl'
        with zipfile.ZipFile(wheel, 'w') as z:
            for name, data in zip(NEEDED, ('', OLD_READER, json.dumps(schema), json.dumps(nested(factory)))):
                z.writestr(name, data)
        return wheel

    def test_stand_ins(self):
        folder = self.folder()
        self.assertEqual(drift(self, self.stand_in(folder, '0.30.21')), [])
        self.assertEqual(drift(self, self.stand_in(folder, '0.30.22', **{'heartbeat.daily_at': '08:00'})), KNOWN['0.30.22'])
        self.assertEqual(drift(self, self.stand_in(folder, '0.0.1', **{'heartbeat.daily_at': '08:00', 'agent.isolation': False})),
                         ['agent.isolation', 'heartbeat.daily_at'], 'every difference is listed')

    def test_a_file_that_is_not_a_wheel_is_skipped_with_the_reason(self):
        folder = self.folder()
        small = folder / 'agentj-0.30.5-py3-none-any.whl'
        small.write_bytes(b'placeholder')
        with self.assertRaisesRegex(unittest.SkipTest, r'0\.30\.5.*not a zip file \(11 bytes\)'):
            drift(self, small)
        with zipfile.ZipFile(small, 'w') as z:
            z.writestr('agentj/__init__.py', '')
        with self.assertRaisesRegex(unittest.SkipTest, 'no agentj/preference_data.py'):
            drift(self, small)

    def test_real_wheels(self):
        wheels = sorted(_wheel_dir().glob('agentj-*.whl'))
        if not wheels:
            self.skipTest('no old wheels on this machine (set AGENTJ_OLD_WHEELS)')
        for wheel in wheels:
            with self.subTest(wheel=wheel.name):
                self.assertEqual(drift(self, wheel), KNOWN.get(version_of(wheel), []))


class FactoryBytesGuard(unittest.TestCase):
    def test_defaults_file_keeps_every_value_old_processes_compare(self):
        """Changing a default? Leave its value in defaults.json5, change schema.json and map the old byte in
        preference_data (`_defaults`, `defaults`) — as for agent.isolation. A key that did not exist in 0.30.21 may leave
        OLD_FACTORY instead. 0.30.22's own '08:00' for heartbeat.daily_at is the known exception: do not follow it."""
        raw = json5.loads((CONFIG / 'defaults.json5').read_text())
        missing = object()
        self.assertEqual({k: preference_data.get(raw, k, missing) for k in OLD_FACTORY}, OLD_FACTORY)
        for key, old in OLD_FACTORY.items():        # True == 1 for a dict compare, not for the owner
            self.assertIs(type(preference_data.get(raw, key)), type(old), key)

    def test_what_the_new_version_reads(self):
        self.assertEqual(preferences.validate({})['heartbeat']['daily_at'], '08:00')
        self.assertIs(preferences.validate({})['agent']['isolation'], False)
        for value in ('07:30', '08:00', ''):        # the owner's own value, '' = off, always wins
            self.assertEqual(preferences.validate({'heartbeat': {'daily_at': value}})['heartbeat']['daily_at'], value)


class LastUpgradeIsTrue(diag._Env):
    """The phone job records its result right after the install (`svc_on=False`), before the restart it hands off."""

    def phone(self, **kw):
        with mock.patch('agentj.doctor.run', return_value=[]), \
                mock.patch.object(upgrade_diag, 'after_failure'), mock.patch.object(service_recovery, 'cleanup_job'):
            phone_update.run(self.st, apply_fn=lambda st, **_: self.apply(diag.Runner(), svc_on=False), **kw)

    def last(self):
        rec = upgrade_diag.read(self.st)
        return rec['result'], rec['reason'], rec.get('step')

    def worker(self, install):
        with mock.patch.object(phone_update, '_restart', return_value=None):
            self.phone()
        self.assertEqual(self.last()[0], 'ok')
        return diag.recover(self.st, install)

    def test_restart_hand_off_failed(self):
        with mock.patch.object(phone_update, '_restart', return_value={'reason': 'service_restart_failed'}):
            self.phone()
        self.assertEqual(self.last(), ('failed', 'service_restart_failed', 'service'))

    def test_job_crashed_after_the_install(self):
        def crash():
            raise RuntimeError('schema/default drift: heartbeat.daily_at')
        self.phone(restart_fn=crash)
        self.assertEqual(self.last(), ('failed', 'phone_update_crashed', 'service'))

    def test_restart_worker_failed(self):
        self.assertEqual(self.worker(mock.Mock(side_effect=service.ServiceError('recovery_inactive'))), 1)
        self.assertEqual(self.last(), ('failed', 'recovery_inactive', 'service'))

    def test_worker_of_another_version_failed(self):
        with mock.patch.object(phone_update, '_restart', return_value=None):
            self.phone()
        with mock.patch.object(service_recovery, 'cleanup_job'):        # running code is still the old version
            self.assertEqual(service_recovery.run(self.st, diag.NEW), 1)
        self.assertEqual(self.last(), ('failed', 'recovery_version_mismatch', 'service'))

    def test_success_stays_success(self):
        self.assertEqual(self.worker(lambda st: None), 0)
        self.assertEqual(self.last(), ('ok', 'upgraded', None))

    def test_a_later_ordinary_restart_failure_is_not_an_upgrade_failure(self):
        self.assertEqual(self.worker(lambda st: None), 0)
        with mock.patch('agentj.__version__', diag.NEW):
            self.assertEqual(phone_update.take(self.st)['reason'], 'upgraded')      # the new serve confirmed it
        diag.recover(self.st, mock.Mock(side_effect=service.ServiceError('recovery_inactive')))
        self.assertEqual(self.last()[0], 'ok')

    def test_nothing_installed_writes_no_upgrade(self):
        phone_update.run(self.st, apply_fn=lambda st, **_: {'result': 'ok', 'reason': 'already_current', 'to': diag.NEW}, restart_fn=None)
        self.assertIsNone(upgrade_diag.read(self.st))


class NewVersionCorrects(unittest.IsolatedAsyncioTestCase):
    """The old process crashed on the new files after installing them; the new version now runs: that is the success."""
    asyncSetUp = health.ServeHook.asyncSetUp
    run_notice = health.ServeHook.run_notice

    async def start(self, active='active', **over):
        st = self.host.st
        rec = {'from': '0.30.22', 'to': update.__version__, 'result': 'failed', 'reason': 'phone_update_crashed',
               'error': 'RuntimeError', **over}
        st.write_private(st.root / phone_update.RESULT, json.dumps(rec).encode())
        upgrade_diag.remember(st, {**rec, 'step': 'service'})
        cards, rows = [], [{'id': 'service', 'status': 'ok'}]
        with mock.patch.object(self.host, 'cmd_card', side_effect=lambda name, card: cards.append(card)), \
                mock.patch('agentj.doctor.run', return_value=rows):
            await self.run_notice(active)
        return upgrade_diag.read(st), cards

    async def test_record_and_card_say_upgraded(self):
        last, cards = await self.start()
        self.assertEqual((last['result'], last['reason'], last['from']), ('ok', 'upgraded', '0.30.22'))
        self.assertNotIn('step', last)
        self.assertEqual([c.kind for c in cards], ['ok'])
        self.assertIn('升级成功，主机本次自检通过', cards[0].text)       # the ordinary receipt, no new words
        self.assertIn('0.30.22', cards[0].text)

    async def test_failed_restart_that_happened_after_all(self):
        last, cards = await self.start(reason='service_restart_failed', installed=update.__version__)
        self.assertEqual((last['result'], [c.kind for c in cards]), ('ok', ['ok']))

    async def test_another_version_stays_failed(self):
        last, cards = await self.start(to='99.0.0')
        self.assertEqual((last['result'], last['reason'], [c.kind for c in cards]), ('failed', 'phone_update_crashed', ['error']))

    async def test_an_unhealthy_service_keeps_the_record(self):
        last, _ = await self.start('failed')
        self.assertEqual(last['result'], 'failed')

    async def test_other_failures_are_not_touched(self):
        for over in ({'reason': 'uv_failed'}, {'reason': 'apply_crashed'}, {'from': update.__version__}):
            with self.subTest(over):
                _, cards = await self.start(**over)
                self.assertEqual([c.kind for c in cards], ['error'])

    # What the real 0.30.22 leaves behind (read from its wheel by the owner): the exception's bare name, no version at all.
    BARE = {'result': 'failed', 'reason': 'RuntimeError'}

    async def start_bare(self, rec=BARE, gap=20, **last):
        """`gap`: seconds from last-upgrade.json's attempt to the phone result."""
        st, at = self.host.st, 1793800000
        self.assertTrue(upgrade_diag.write(st, {'v': 1, 'from': '0.30.22', 'to': update.__version__, 'result': 'ok',
                                                'reason': 'upgraded', 'at': at, **last}))
        before = upgrade_diag.read(st)
        path = st.root / phone_update.RESULT
        st.write_private(path, json.dumps(rec).encode())
        os.utime(path, (at + gap, at + gap))
        cards, rows = [], [{'id': 'service', 'status': 'ok'}]
        with mock.patch.object(self.host, 'cmd_card', side_effect=lambda name, card: cards.append(card)), \
                mock.patch('agentj.doctor.run', return_value=rows):
            await self.run_notice('active')
        self.assertEqual(upgrade_diag.read(st), before)
        self.assertEqual(len(cards), 1)
        return cards[0]

    async def test_bare_0_30_22_result(self):
        for gap in (0, 20, phone_update.CRASH_GAP):
            with self.subTest(gap=gap):
                card = await self.start_bare(gap=gap)
                self.assertEqual(card.kind, 'ok', card.text)
                self.assertIn('升级成功，主机本次自检通过', card.text)
                self.assertIn('0.30.22', card.text)

    async def assert_still_failed(self, **kw):
        card = await self.start_bare(**kw)
        self.assertEqual(card.kind, 'error')
        self.assertIn('升级未完成', card.text)
        self.assertNotIn('升级成功', card.text)

    async def test_bare_result_of_a_real_failure(self):
        await self.assert_still_failed(result='failed', reason='uv_failed', step='install')

    async def test_bare_result_of_another_attempt(self):
        for gap in (-1, phone_update.CRASH_GAP + 1, 86400):
            with self.subTest(gap=gap):
                await self.assert_still_failed(gap=gap)

    async def test_bare_result_about_another_version(self):
        await self.assert_still_failed(to='99.0.0')
        await self.assert_still_failed(**{'from': update.__version__})

    async def test_only_exactly_that_shape(self):
        for rec in ({**self.BARE, 'reason': 'uv_failed'}, {**self.BARE, 'reason': 'RuntimeError: x'}, {**self.BARE, 'error': 'OSError'}, {**self.BARE, 'step': 'install'}):
            with self.subTest(rec):
                await self.assert_still_failed(rec=rec)

    async def test_bare_result_without_an_upgrade_record(self):
        st = self.host.st
        st.write_private(st.root / phone_update.RESULT, json.dumps(self.BARE).encode())
        self.assertEqual(phone_update.take(st), self.BARE)

    async def test_failed_checks_other_than_the_service_stay_failed(self):
        last, _ = await self.start(failed_checks=['version'])
        self.assertEqual(last['result'], 'failed')


if __name__ == '__main__':
    unittest.main()
