"""0.30.88 t309: read-aloud must not fail closed just because `.env` backups repeat the same values.

Incident 2026-12-02 16:41–16:46: every phone read-aloud answered tts_failed ConfigError not_ready.
`voice._outbound_speech` builds the display secret index over the work folder's `.env*` files;
47 files (46 backups) gave 13,339 add calls but only 376 distinct values, and the index counted
repeats against MAX_VALUES (5000), so it was "incomplete" and the guard refused every text.
The cap now counts distinct values; real overflow still fails closed.
"""
import _hermetic
from _testtmp import TEST_TMP
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agentj import display_privacy, peer_guard, preferences as p, shared_tts, voice
from agentj.state import State

ENV_PREFIX = '_'.join(('DB', 'PASSWORD')) + '='


def pcm16(n=2400):
    return b'\x10\x00' * n


class BackupsRepeatValues(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.work = self.home / 'coding'
        self.work.mkdir()
        self.st = State(self.home / 'state')
        self.st.init(relay='ws://127.0.0.1:1')
        env = patch.dict(os.environ, {'HOME': str(self.home), 'CODEX_HOME': str(self.home / '.codex'),
                                      'XDG_CONFIG_HOME': str(self.st.root / 'config'),
                                      'AGENTJ_STATE_DIR': str(self.st.root), 'AGENTJ_TEST': '1',
                                      'AGENTJ_ENV_FILE': str(self.home / 'absent.env')}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def write_envs(self, files, per_file, distinct):
        for i in range(files):
            tag = i if distinct else 0
            body = ''.join(f'K{j}=v{tag:03d}_{j:03d}_opaquevalue\n' for j in range(per_file))
            name = '.env' if i == 0 else f'.env.bak-{i}'
            (self.work / name).write_text(ENV_PREFIX + 'ordinarypassword123\n' + body)

    def test_repeated_backup_values_keep_the_index_complete(self):
        self.write_envs(47, 300, distinct=False)        # 14,147 adds, 301 distinct values
        host = type('H', (), {'agent_cfg': {'dir': str(self.work)}})()
        idx = display_privacy.index(host)
        self.assertTrue(idx.complete)
        self.assertLess(idx.added, peer_guard.MAX_VALUES)
        text = '红笺小字。说尽平生意。'
        self.assertEqual(voice._outbound_speech(text, {'dir': str(self.work)}), text)

    def test_a_secret_from_a_backup_is_still_refused(self):
        self.write_envs(47, 300, distinct=False)
        with self.assertRaises(voice.SpeechError) as caught:
            voice._outbound_speech('read this: v000_123_opaquevalue', {'dir': str(self.work)})
        self.assertEqual(caught.exception.why, 'unsafe_text')

    def test_real_overflow_still_fails_closed(self):
        self.write_envs(20, 300, distinct=True)         # 6,000 distinct values > MAX_VALUES
        with self.assertRaises(voice.SpeechError) as caught:
            voice._outbound_speech('ordinary words', {'dir': str(self.work)})
        self.assertEqual(caught.exception.why, 'not_ready')

    def test_shared_render_reaches_the_provider_with_backups_present(self):
        # The serve path for a learning card: shared_tts.render → voice.synthesize → _outbound_speech (not stubbed).
        self.write_envs(47, 300, distinct=False)
        creds = {'ELEVENLABS_API_KEY': 'fixture-provider-key-0001'}
        with patch.object(shared_tts, '_credentials', lambda: dict(creds)), \
             patch.object(voice, '_request', return_value=pcm16()) as provider:
            audio, cached = shared_tts.render(self.st, 'The bus was late, so we walked instead.', p.validate({}),
                                              source={'dir': str(self.work)})
        self.assertTrue(audio.startswith(b'RIFF'))
        self.assertFalse(cached)
        self.assertEqual(provider.call_count, 1)


if __name__ == '__main__':
    unittest.main()
