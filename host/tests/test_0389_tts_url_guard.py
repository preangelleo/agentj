"""0.30.88 t310: the read-aloud check must not refuse a reply just because it shares a public opening with a secret.

Incident 2026-12-02: after the t309 not_ready fix, 13 of the newest 60 Agent replies still failed read-aloud as
unsafe_text. `voice._outbound_speech` used the display index's 8-character windows, so any reply containing
`https://` or a `/home/<user>/` path shared a window with a URL- or path-valued `.env` entry.
Chairman (via Jarvis): refuse only a complete indexed value or a high-entropy fragment of minimum length; a public
opening alone is never a hit; a credential-bearing webhook URL is still refused (complete value).
"""
import _hermetic
from _testtmp import TEST_TMP
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agentj import display_privacy, voice
from agentj.state import State

# Fixture values are built from pieces so no literal looks like a credential in the source.
OPAQUE = ''.join(('Zq8vN2pL', '5xR7tW1m', 'K4bY'))                 # 20 random-looking characters
HOOK = 'https://hooks.example.com/hooks/catch/' + '/'.join(('1234567', 'abcdefg')) + '/'
SLACKISH = 'https://hooks.example.com/services/' + '/'.join(('T0FIX', 'B0FIX', 'Hk3J9qPzW2mX7cV5nL8rT4yA'))
NAME = '_'.join
LOWER16 = ''.join(('qwhzkbtm', 'xrvplnsd'))                     # app-password shape: one character class
DIGITS20 = ''.join(('83920571', '46019283', '7465'))
SYMBOL20 = ''.join(('Rk9!vB2#', 'qL7$wZ4%', 'mN6&'))               # generated password with symbols
DB_PW = ''.join(('mvtqzrkp', 'xlwhnbsd'))                        # 16 lowercase, inside a database URL
DB_URL = 'postgres://app:' + DB_PW + '@db.example.com:5432/app'
REDIS_PW = ''.join(('Rq!7vB', '#2nL$w', 'Z4%mK6&p'))
REDIS = 'redis://:' + REDIS_PW + '@cache.example.com:6379/0'
SLASH_B64 = '/' + ''.join(('Kq9vZ2xLm4', 'Pt7wR1n/Bc', '8dF3hJ6kS0', 'aE5gY2uI9o', 'Q7r'))   # base64 key starting with `/`
DOTTED_PW = ','.join(('vqzr.mktw', 'pxlb.hnsd', 'gfjc.ywet'))       # looks like hosts, is a password
ENC_QUERY_PLAIN = ''.join(('zq/vkm+tw', 'plr/hxna'))
ENC_DB = 'postgresql://ro@db.example.com/app?sslpassword=' + ''.join(('zq%2Fvkm%2Btw', 'plr%2Fhxna'))
AT_PW = ''.join(('k7Q!', '@', 'Zr8vN2pL5xR7tW1m'))                  # `@` inside a generated password
AT_DOT_PW = ''.join(('q7Z', '@', 'mkv2Tq', '.', 'wB9xLr', '-', 'P3nH8z'))
SCHEME_TAIL_PW = ''.join(('vqzrk', '://', 'Hx7Lm2Qp9Wt4Zr8B'))      # 16 random after `://`
SHORT_OPEN_PW = ''.join(('k', 'Q7zLm2Wx9Rt4Vp8Bn', '://', 'abc'))    # unknown scheme, short remainder
TILDE_PW = '~/' + ''.join(('q7Zr', 'Lm2'))
LAMBDA_URL = 'https://' + ''.join(('abcdefgh2ij', 'klmn3opqrst', 'uvw4xyz56')) + '.lambda-url.us-east-1.on.aws/'
INBOUND = ','.join((''.join(('a8f3k2Lq9', 'Zx7Wv4Rt2')) + '@in.example.com', 'ops@example.org'))
SCHEMEY_PW = ''.join(('qwhzkbtm', '://', 'xrvplnsda'))
QUERY_URL = 'https://api.example.com/v1/report?access_key=' + ''.join(('pl', 'mxq', 'zrt'))
# security review r4 N2-N4: single-class random runs (>= 12 characters, >= 3 bits per character)
SUB_LOWER = ''.join(('mfjqzxwk', 'vbtgpcyd', 'hrsn'))             # 20 lowercase: a capability sub-domain
SUB_URL = 'https://' + SUB_LOWER + '.m.example.net/'
SUB_DIGITS = ''.join(('73029584', '61573920'))                    # 16 digits: a numeric endpoint id
SUB_DIGIT_URL = 'https://' + SUB_DIGITS + '.relay.example.org/v1'
LOCAL_LOWER = ''.join(('ykvnwqdj', 'tzrhmbxf', 'plcg'))           # 20 lowercase: an inbound-hash address
LOCAL_LOWER2 = ''.join(('gczlpxtq', 'wnhvdkrj', 'bmsy'))
FWD_LIST = ','.join((LOCAL_LOWER + '@in.example.com', LOCAL_LOWER2 + '@in.example.com'))
SEG_LOWER = ''.join(('xqhvrkzn', 'tjwbmyfd', 'lpgcsaeu'))         # 24 lowercase: a session key file name
SEG_PATH = '/var/lib/app/' + SEG_LOWER
SEG_DIGITS = ''.join(('95173864', '20481736'))                    # 16 digits as a folder name
SEG_DIGIT_PATH = '/home/someone/.cache/' + SEG_DIGITS + '/state.json'
MAC_HOME = os.path.join(os.sep, 'Users', 'someone')            # a macOS home folder


class ReadAloudGuard(unittest.TestCase):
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
        user_home = '/home/' + 'someone/'      # only a public opening: the owner's home folder
        lines = [
            (NAME(('SERVICE', 'AUTH', 'URL')), 'https://accounts.example.com/o/oauth2/v2/auth'),   # secret-named URL
            (NAME(('LOGIN', 'TOKEN', 'URL')), 'https://'),                                       # public opening only
            (NAME(('BUILD', 'KEY')), os.path.join(MAC_HOME, 'coding', 'credentials', 'build_ed25519')),   # path under a KEY name
            (NAME(('DEPLOY', 'KEY', 'DIR')), user_home),                                         # home folder only
            (NAME(('RELAY', 'API', 'KEY')), OPAQUE),
            (NAME(('ZAPIER', 'WEBHOOK', 'URL')), HOOK),        # no SECRET_NAME word, low entropy: full value only
            (NAME(('ALERTS', 'HOOK')), SLACKISH),
            (NAME(('SMTP', 'PASSWORD')), LOWER16),
            (NAME(('PAY', 'TOKEN')), DIGITS20),
            (NAME(('DB', 'PASSWORD')), SYMBOL20),
            (NAME(('REPORT', 'URL')), QUERY_URL),
            (NAME(('DATABASE', 'URL')), DB_URL),          # not SECRET_NAME; indexed because it carries user:password
            (NAME(('REDIS', 'URL')), REDIS),
            (NAME(('REPORTING', 'DB')), ENC_DB),       # a password-named query value, percent-encoded
            (NAME(('SESSION', 'SECRET')), SLASH_B64),
            (NAME(('LEGACY', 'PASSWORD')), DOTTED_PW),
            (NAME(('APP', 'PASSWORD')), SCHEMEY_PW),
            (NAME(('AT', 'PASSWORD')), AT_PW),
            (NAME(('ATDOT', 'PASSWORD')), AT_DOT_PW),
            (NAME(('TAIL', 'PASSWORD')), SCHEME_TAIL_PW),
            (NAME(('OPEN', 'PASSWORD')), SHORT_OPEN_PW),
            (NAME(('TILDE', 'PASSWORD')), TILDE_PW),
            (NAME(('LAMBDA', 'TOKEN', 'URL')), LAMBDA_URL),
            (NAME(('INBOUND', 'TOKEN', 'LIST')), INBOUND),
            (NAME(('ALLOWED', 'AUTH', 'HOSTS')), 'app.example.com,ops@example.org,relaygateway.example.net'),
            (NAME(('ENDPOINT', 'TOKEN', 'URL')), SUB_URL),
            (NAME(('PUSH', 'TOKEN', 'URL')), SUB_DIGIT_URL),
            (NAME(('FORWARD', 'TOKEN', 'LIST')), FWD_LIST),
            (NAME(('SESSION', 'KEY', 'FILE')), SEG_PATH),
            (NAME(('CACHE', 'KEY', 'DIR')), SEG_DIGIT_PATH),
            # public look-alikes: ordinary host / address / path values, a low-entropy run, dictionary-ish words
            (NAME(('DOCS', 'AUTH', 'URL')), 'https://docs.example.com/guide/start'),
            (NAME(('SUPPORT', 'AUTH', 'LIST')), 'support@example.com,notifications@example.com'),
            (NAME(('TOOLS', 'KEY', 'PATH')), '/home/someone/coding/vibe-remote/agentjarvis/relay/run.sh'),
            (NAME(('FILLER', 'KEY', 'PATH')), '/home/someone/coding/' + 'a' * 15 + '/relaygateway/x.txt'),
        ]
        body = ''.join(f'{k}={v}\n' for k, v in lines)
        (self.work / '.env').write_text(body)
        (self.work / '.env.bak-20261101').write_text(body)     # backups repeat the same values (t309)

    def speak(self, text):
        return voice._outbound_speech(text, {'dir': str(self.work)})

    def refused(self, text):
        with self.assertRaises(voice.SpeechError) as caught:
            self.speak(text)
        self.assertEqual(caught.exception.why, 'unsafe_text')

    def test_reply_with_an_ordinary_url_is_read(self):
        for text in ('文档在 https://agentj.app/docs/install/zh.md ，照着装就行。',
                     'See https://accounts.example.com/o/oauth2 for the sign-in page.',
                     'Webhook docs: https://hooks.example.com/docs and http://localhost:8787/status',
                     '中继走 relaygateway.example.net ，有事找 ops@example.org 。'):
            with self.subTest(text=text):
                self.assertEqual(self.speak(text), text)

    def test_reply_with_a_home_path_is_read(self):
        for text in ('报告在 /home/someone/coding/vibe-remote/.jarvis/REPORT-0389.md ，已经写好。',
                     '脚本在 ~/coding/credentials/README.md 旁边，路径 ' + MAC_HOME + '/coding/notes 也行。'):
            with self.subTest(text=text):
                self.assertEqual(self.speak(text), text)

    def test_complete_secret_value_is_refused(self):
        self.refused(f'这是新的 relay 密钥：{OPAQUE}，记得保存。')
        self.refused(f'spaced out: {OPAQUE[:10]} {OPAQUE[10:]}')            # whitespace-squeezed spelling

    def test_high_entropy_fragment_is_refused_but_short_windows_are_not(self):
        self.refused(f'前半段是 {OPAQUE[:12]} 后面省略')
        text = f'只露了 {OPAQUE[:8]} 八个字符'
        self.assertEqual(self.speak(text), text)

    def test_complete_webhook_url_is_refused(self):
        self.refused(f'Zapier 的地址是 {HOOK} ，粘到设置里。')
        self.refused(f'告警走 {SLACKISH}')
        self.refused('token part only: ' + SLACKISH.rsplit('/', 1)[1])   # its high-entropy tail is a fragment

    def test_single_class_and_symbol_secrets_keep_fragment_protection(self):
        # security review r1 F1/F2: a 12-character fragment of any character class is refused.
        self.refused(f'密码开头是 {LOWER16[:12]}')
        self.refused(f'token starts {DIGITS20[:16]}')
        self.refused(f'password minus the last character: {SYMBOL20[:-1]}')
        self.refused(f'the middle: {SYMBOL20[3:17]}')

    def test_webhook_url_spelled_differently_is_refused(self):
        # security review r1 F3: without the scheme, without the trailing slash, or only the path after the host.
        self.refused('地址：' + HOOK.rstrip('/'))
        self.refused('地址：' + HOOK.split('://', 1)[1])
        self.refused('path: ' + HOOK.split('example.com', 1)[1])
        self.refused('report: ' + QUERY_URL.split('://', 1)[1])

    def test_passwords_inside_urls_and_path_or_list_shaped_secrets(self):
        # security review r2 R1-R4: the scheme and host are public; everything else is plain material.
        self.refused('数据库密码 ' + DB_PW)
        self.refused('前 12 位 ' + DB_PW[:12])
        self.refused('连接 app:' + DB_PW + '@db.example.com')
        self.refused('redis ' + REDIS_PW)
        self.refused('middle ' + REDIS_PW[3:17])
        self.refused('across the slash ' + SLASH_B64[12:28])
        self.refused('dotted ' + DOTTED_PW[3:16])
        self.refused('scheme-like ' + SCHEMEY_PW[:12])
        self.refused('decoded query ' + ENC_QUERY_PLAIN[:12])
        text = '数据库在 db.example.com:5432 ，缓存在 cache.example.com 。'
        self.assertEqual(self.speak(text), text)

    def test_runs_after_at_or_scheme_marks_inside_a_password_are_not_hosts(self):
        # security review r3 F1/F2: only a real dotted host with a public TLD is public inside a plain value,
        # and the complete value is always indexed.
        self.refused('tail ' + AT_PW[5:])
        self.refused('after at ' + AT_DOT_PW[4:])
        self.refused('after scheme mark ' + SCHEME_TAIL_PW[8:])
        self.refused('head ' + SHORT_OPEN_PW[:18])
        self.refused('complete ' + SHORT_OPEN_PW)
        self.refused('complete ' + TILDE_PW)

    def test_random_host_labels_and_address_local_parts_are_not_public(self):
        # security review r3 F3/F4
        self.refused('function id ' + LAMBDA_URL.split('://')[1].split('.')[0])
        self.refused('inbound ' + INBOUND.split('@')[0])
        text = '邮件转发走 in.example.com ，回执给 ops@example.org 。'
        self.assertEqual(self.speak(text), text)

    def test_single_class_random_runs_in_labels_local_parts_and_path_segments_are_refused(self):
        # security review r4 N2-N4: one character class, >= 12 characters, >= 3 bits per character -> 12-char
        # fragments are refused, not only the complete value.
        self.refused('endpoint ' + SUB_LOWER[3:15])
        self.refused('endpoint ' + SUB_DIGITS[2:14])
        self.refused('inbound ' + LOCAL_LOWER[5:17])
        self.refused('second ' + LOCAL_LOWER2[:12])
        self.refused('session file ' + SEG_LOWER[10:22])
        self.refused('cache folder ' + SEG_DIGITS[4:16])
        self.refused('complete ' + SEG_PATH)

    def test_public_hosts_addresses_paths_and_words_still_read(self):
        # negative controls for r4 N2-N4: low-entropy or short runs and public names are not fragments
        for text in ('文档在 docs.example.com ，入口 https://docs.example.com/guide 。',
                     '有问题写信给 support@example.com 或 notifications@example.com 。',
                     '脚本在 /home/someone/coding/vibe-remote/agentjarvis/relay/agentj/voice.py ，报告在 /home/someone/coding/vibe-remote/.jarvis/x.md 。',
                     '占位目录 ' + 'a' * 15 + ' 和 relaygateway 都不是密钥。',
                     'See the documentation and the configuration of internationalization.',
                     '邮件转发走 in.example.com ，缓存在 /var/lib/app/ 下面。'):
            with self.subTest(text=text):
                self.assertEqual(self.speak(text), text)

    def test_index_build_is_linear_on_a_long_single_class_path_segment(self):
        # r4 N4 sends single-class segments to the entropy count: it must stay linear on many distinct characters
        import time
        segment = 'a' + ''.join(chr(c) for lo, hi in ((0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0xAC00, 0xD7A3),
                                                      (0x20000, 0x2A6DF)) for c in range(lo, hi))   # 81k distinct
        (self.work / '.env').write_text((self.work / '.env').read_text() + 'BIG_KEY_PATH=/home/someone/' + segment + '\n')
        t0 = time.monotonic()
        self.assertEqual(self.speak('ordinary words'), 'ordinary words')
        self.assertLess(time.monotonic() - t0, 20)

    def test_index_build_is_linear_on_long_query_values(self):
        # security review r2 R5: a long query without `=` must not backtrack for minutes.
        import time
        (self.work / '.env').write_text((self.work / '.env').read_text() + 'BIG_URL=https://x.example.com/?' + 'key' * 300000 + '\n')
        t0 = time.monotonic()
        self.assertEqual(self.speak('ordinary words'), 'ordinary words')
        self.assertLess(time.monotonic() - t0, 20)

    def test_webhook_url_from_the_process_environment_is_refused(self):
        url = 'https://hooks.example.net/trigger/' + ''.join(('99887766', '/zyxwvu'))
        with patch.dict(os.environ, {NAME(('ALERT', 'WEBHOOK', 'URL')): url}):
            self.refused('告警 ' + url)
            text = 'ordinary https://hooks.example.net/docs page'
            self.assertEqual(self.speak(text), text)

    def test_unreadable_or_changed_sources_fail_closed(self):
        not_a_file = self.work / '.env.local'
        not_a_file.mkdir()
        with self.assertRaises(voice.SpeechError) as caught:
            self.speak('ordinary words')
        self.assertEqual(caught.exception.why, 'not_ready')
        not_a_file.rmdir()
        real = display_privacy._file
        def changed_after_build(idx, path):
            if path.endswith('/.env'):
                Path(path).write_text(Path(path).read_text() + 'LATE_SECRET=' + OPAQUE[::-1] + '\n')
            return real(idx, path)
        with patch.object(display_privacy, '_file', changed_after_build), self.assertRaises(voice.SpeechError) as caught:
            self.speak('ordinary words')
        self.assertEqual(caught.exception.why, 'not_ready')

    def test_public_opening_only_values_never_hit(self):
        idx = display_privacy.index(type('H', (), {'agent_cfg': {'dir': str(self.work)}})())
        self.assertFalse(idx.speech_hits('https://'))
        self.assertFalse(idx.speech_hits('/home/someone/coding/'))
        self.assertFalse(idx.speech_hits('/home/someone/'))
        self.assertTrue(idx.speech_hits(HOOK))


if __name__ == '__main__':
    unittest.main()
