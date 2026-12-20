"""Exercise the three paired read-aloud requests with an offline command."""
import _hermetic

import json
import os
import sys
import unittest
from unittest.mock import AsyncMock, patch

import test_shared_tts as fixtures
from agentj import preferences as p, serve, shared_tts, voice


class CardSpeech(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SharedTTSWire.asyncSetUp(self)
        self.events = self.host.st.root / 'speech.jsonl'
        stub = self.host.st.root / 'stub.py'
        stub.write_text("""
import json, os, sys, wave
with open(sys.argv[1], 'a') as out:
    meta = {k: v for k, v in os.environ.items() if k.startswith('AGENTJ_')}
    print(json.dumps([sys.stdin.buffer.read().decode(), meta]), file=out)
with wave.open(sys.argv[2], 'wb') as audio:
    audio.setparams((1, 2, 16000, 0, 'NONE', ''))
    audio.writeframes(b'0' * 100)
""")
        self.cfg = {'mode': 'host', 'provider': 'command', 'shared_provider': 'phone',
                    'command': [sys.executable, str(stub), str(self.events), '{output}']}
        self.host.preferences = p.validate({'voice': {'tts': self.cfg}})
        self.session.device = 'fixture'
        self.host.config_problem = None
        self.host.set_pref = AsyncMock()
        self.enterContext(patch.dict(os.environ, {
            'AGENTJ_TTS_VOICE_HINT': 'stale', 'AGENTJ_OTHER': 'ignored', 'AGENTJ_TEST': '1',
            'HOME': str(self.host.st.root.parent), 'XDG_CONFIG_HOME': str(self.host.st.root / 'config'),
            'AGENTJ_STATE_DIR': str(self.host.st.root),
        }, clear=True))
        self.enterContext(patch.object(shared_tts, '_credentials', return_value={'ELEVENLABS_API_KEY': 'fixture-value'}))
        self.enterContext(patch.object(shared_tts, '_imported', return_value={}))
        self.cloud = self.enterContext(patch.object(shared_tts, 'render', side_effect=AssertionError('cloud path')))
        self.outbound = self.enterContext(patch.object(voice, '_outbound_speech', side_effect=lambda text, _: text))

    async def synth(self, kind, trigger='manual', **source):
        self.host.send_app.reset_mock()
        await self.host.on_tts(self.session, dict(r='A' * 22, shared=True, command=True,
                                                card_kind=kind, trigger=trigger, **source))
        self.cloud.assert_not_called()
        return self.host.send_app.call_args.args[1]

    async def test_buttons_default_voices_and_auto_reply(self):
        view = shared_tts.view(self.host)
        self.assertTrue(view['command'])
        self.assertEqual(view['provider'], 'phone')
        self.assertEqual(view['voice_hints'], {'reply': 'warm', 'poem': 'warm', 'english': 'bright'})
        self.assertNotIn('stub.py', json.dumps(view))
        expected = []
        for kind, trigger, text, hint in [('reply', 'manual', 'A reply', 'warm'),
                                          ('poem', 'manual', '明月', 'warm'),
                                          ('english', 'manual', 'A reply', 'bright'),
                                          ('reply', 'auto', 'A reply', 'warm')]:
            data = {'id': 1} if kind == 'reply' else {'text': text}
            result = await self.synth(kind, trigger, **data)
            self.assertTrue(result['ok'], result)
            expected.append([text, {'AGENTJ_TTS_CARD_KIND': kind, 'AGENTJ_TTS_TRIGGER': trigger,
                                    'AGENTJ_TTS_VOICE_HINT': hint}])
        self.assertEqual([json.loads(line) for line in self.events.read_text().splitlines()], expected)

    async def test_partial_hints_and_paired_settings(self):
        hints = {'poem': 'alto', 'reply': ''}
        self.host.preferences = p.validate({'voice': {'tts': dict(self.cfg, voice_hints=hints)}})
        self.assertEqual(shared_tts.view(self.host)['voice_hints'], hints)
        for kind in ('poem', 'english'):
            self.assertTrue((await self.synth(kind, text='same'))['ok'])
        first, second = [json.loads(line)[1] for line in self.events.read_text().splitlines()]
        self.assertEqual(first['AGENTJ_TTS_VOICE_HINT'], 'alto')
        self.assertNotIn('AGENTJ_TTS_VOICE_HINT', second)
        key = 'voice.tts.voice_hints'
        for wrong in ({'reply': 'bad arg'}, {'other': 'a'}, {'reply': 'x' * 65}, {'reply': 1}):
            with self.assertRaises(p.ConfigError):
                p.validate({'voice': {'tts': {'voice_hints': wrong}}})
            await self.host.on_pref_set(self.session, dict(r='test', key=key, value=wrong))
        self.host.set_pref.assert_not_awaited()
        await self.host.on_pref_set(self.session, dict(r='test', key=key, value={'reply': 'soft'}))
        self.assertEqual(self.host.set_pref.await_args.args, (key, {'reply': 'soft'}))
        self.assertNotIn('voice.tts.command', serve.PREF_SET_KEYS)
        raw = p.edit(p.template(), key, hints)
        self.assertEqual(p.get(p.validate(p.parse(raw)), key), hints)
        raw = p.edit(raw, key, {})
        self.assertEqual(p.get(p.validate(p.parse(raw)), key), {})

    async def test_hint_metadata_and_argv_are_never_echoed_from_private_fields(self):
        tts = self.host.preferences['voice']['tts']
        tts['voice_hints'] = {'poem': 'fixture-value'}
        self.assertNotIn('voice_hints', shared_tts.public_legacy_prefs(tts, {}))
        self.assertEqual(shared_tts.view(self.host)['voice_hints'], {})
        self.assertEqual((await self.synth('poem', text='verse'))['why'], 'unsafe_text')
        self.assertFalse(self.events.exists())

    async def test_index_rejects_hint_before_display_or_save(self):
        hints = {'reply': 'syntheticPrivateValue'}
        self.host.preferences['voice']['tts']['voice_hints'] = hints
        for reason in ('unsafe_text', 'not_ready'):
            self.outbound.side_effect = voice.SpeechError(reason)
            self.assertEqual(shared_tts.view(self.host)['voice_hints'], {})
            await self.host.on_pref_set(self.session, dict(r='test', key='voice.tts.voice_hints',
                                                           value={'poem': 'syntheticPrivateValue'}))
            self.assertEqual(self.host.send_app.call_args.args[1]['problem'], 'bad_value')
            self.host.set_pref.assert_not_awaited()
        self.assertFalse(self.events.exists())

    async def test_failed_command_and_stale_request_never_route_to_cloud(self):
        tts = self.host.preferences['voice']['tts']
        tts.update(shared_provider='elevenlabs', command=[sys.executable, '-c', 'raise SystemExit(1)', '{output}'])
        self.assertEqual((await self.synth('english', text='word'))['why'], 'custom_tts')
        tts['mode'] = 'phone'
        self.assertEqual((await self.synth('reply', id=1))['why'], 'custom_tts')
        self.assertFalse(self.events.exists())

    async def test_untrusted_metadata_and_unsafe_contents_never_reach_command(self):
        for kind, trigger in [('reply', 'manual'), ('poem', 'manual\n'), ('unknown', 'auto'), ([], 'manual')]:
            self.assertFalse((await self.synth(kind, trigger, text='word'))['ok'])
        self.assertFalse((await self.synth('poem', id=1))['ok'])
        self.assertEqual((await self.synth('english', text='fixture-value'))['why'], 'unsafe_text')
        self.outbound.side_effect = voice.SpeechError('unsafe_text')
        self.assertEqual((await self.synth('poem', text='secret'))['why'], 'unsafe_text')
        self.assertFalse(self.events.exists())
