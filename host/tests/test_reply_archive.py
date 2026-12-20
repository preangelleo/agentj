"""Directory reply attachments use only a bounded, screened, private ZIP snapshot."""
import _hermetic  # noqa: F401
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from _testtmp import TEST_TMP
from agentj import media, private_direct, reply_archive


class ReplyArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.work = self.base / 'workspace'
        self.project = self.work / '视频工程'
        (self.project / 'src').mkdir(parents=True)
        self.src = self.project / 'src' / 'main.tsx'
        self.src.write_text('export const frames = 42')
        self.st = SimpleNamespace(root=self.base / 'state',
                                  write_private=lambda path, data: path.write_bytes(data))
        self.st.root.mkdir(mode=0o700)
        self.scanner = media.Media(self.st, str(self.work))
        self.ref = media.refs('[项目](视频工程/)')[0]

    def test_safe_snapshot_survives_restart_and_supports_private_chunks(self):
        (self.project / 'audio.wav').write_bytes(b'RIFF' + bytes(4) + b'WAVE' + bytes(16))
        rec, why = reply_archive.pack(self.scanner, self.ref)
        self.assertIsNone(why)
        self.assertTrue(rec['archive'])
        self.assertEqual((rec['name'], rec['mime'], rec['ref']), ('视频工程.zip', 'application/zip', '视频工程/'))
        self.assertEqual(reply_archive.pack(self.scanner, self.ref)[0], rec)
        self.assertEqual((self.scanner.store / rec['blob']).stat().st_mode & 0o777, 0o600)
        item = self.scanner.register(rec, 7)
        self.src.write_text('new')
        restarted = media.Media(self.st, str(self.work))
        data = restarted.window(item['mid'], 0)[0][1]
        self.assertEqual(private_direct.source(rec, 0), data)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(set(z.namelist()), {'src/main.tsx', 'audio.wav'})
            self.assertEqual(z.read('src/main.tsx'), b'export const frames = 42')
        (self.scanner.store / rec['blob']).unlink()
        with self.assertRaises(media.Gone):
            restarted.window(item['mid'], 0)

    def test_excludes_sensitive_paths_before_open_and_secret_content_before_zip(self):
        # Pure names only. No environment files or key material in this fixture.
        for name in ('.env', '.env.local', 'sample.env', 'credentials', 'Secrets', 'access_token.json',
                     'client_secret_1.json', 'api-keys.txt', 'cert.pem', 'id_rsa', 'passwords.csv',
                     '.git', '.ssh', 'id_ed25519.pub', 'tls.key.txt', '私钥.txt',
                     'name\\escape.txt', 'C:alias.txt', 'note\u202efile.txt'):
            with self.subTest(name=name):
                self.assertFalse(reply_archive.allowed(name))
        for name in ('project.zip', 'data.db'):
            self.assertIsNone(reply_archive._kind(name))
        (self.project / 'credentials').mkdir()
        (self.project / 'credentials' / 'hidden.txt').touch()
        (self.project / 'configs.json').write_text('{"password": "' + 'A7jD' * 8 + '"}')
        (self.project / 'embedded.mp3').write_bytes(b'ID3' + bytes(16) + b'password=' + b'A7jD' * 8)
        (self.project / 'not-text.py').write_bytes(b'a\x00b')
        (self.project / 'movie.mp4').write_text('bad magic')
        (self.project / 'sym').symlink_to(self.project / 'src')
        (self.project / 'alias.txt').symlink_to(self.src)
        target = self.base / 'unrelated.txt'
        target.write_text('unrelated')
        (self.project / 'hard.txt').hardlink_to(target)
        os.mkfifo(self.project / 'pipe.txt')
        with patch('os.open', wraps=os.open) as opened:
            rec, why = reply_archive.pack(self.scanner, self.ref)
        self.assertIsNone(why)
        self.assertFalse({'credentials', 'hidden.txt', 'sym', 'alias.txt', 'hard.txt', 'pipe.txt'}
                         & {c.args[0] for c in opened.call_args_list})
        with zipfile.ZipFile(io.BytesIO(media.read_blob(rec))) as z:
            self.assertEqual(z.namelist(), ['src/main.tsx'])

    def test_only_explicit_descendants_and_no_aliases_or_state(self):
        self.assertEqual(reply_archive.pack(self.scanner, media.Ref('x', '视频工程', False)), (None, None))
        (self.work / 'link').symlink_to(self.project)
        outside = self.base / 'outside'
        outside.mkdir()
        (outside / 'note.txt').write_text('other')
        self.scanner.current = lambda: str(outside)
        for path in (str(self.work), str(outside), '../outside', str(self.work / 'link'),
                     str(self.work / 'link' / 'src'), str(self.project / '..' / '视频工程')):
            with self.subTest(path=path):
                rec, why = reply_archive.pack(self.scanner, media.Ref(path, path, True))
                self.assertIsNone(rec)
                self.assertTrue(why)
        self.scanner.current = lambda: str(self.project)
        rec, why = reply_archive.pack(self.scanner, media.Ref('src', 'src', True))
        self.assertEqual((why, rec['name']), (None, 'src.zip'))
        self.st.root = self.project / 'state'
        self.st.root.mkdir()
        self.assertIsNone(reply_archive.pack(self.scanner, media.Ref('dir', str(self.project), True))[0])

    def test_no_write_through_symlinked_store(self):
        other = self.base / 'other'
        other.mkdir()
        self.scanner.store.symlink_to(other)
        self.assertEqual(reply_archive.pack(self.scanner, self.ref), (None, 'gone'))
        self.assertEqual(list(other.iterdir()), [])

    def test_overflow_does_not_publish_partial_archive(self):
        for cap in (10, 50):
            with self.subTest(cap=cap):
                rec, why = reply_archive.pack(self.scanner, self.ref, limit=cap)
                self.assertEqual(why, 'too_big')
                self.assertGreater(rec['bytes'], cap)
                self.assertEqual(rec['max_bytes'], cap)
                self.assertFalse(list(self.scanner.store.glob('*')))
        with patch.object(reply_archive, 'MAX_ENTRIES', 1):
            self.assertEqual(reply_archive.pack(self.scanner, self.ref)[1], 'too_many')

    def test_empty_filtered_or_changed_archives_are_not_offered(self):
        self.src.unlink()
        self.assertEqual(reply_archive.pack(self.scanner, self.ref), (None, 'type'))
        self.src.write_text('first')
        pread = os.pread

        def racing(fd, size, offset):
            data = pread(fd, size, offset)
            if os.fstat(fd).st_ino == self.src.stat().st_ino:
                self.src.write_text('replaced contents')
            return data

        with patch('os.pread', side_effect=racing):
            self.assertEqual(reply_archive.pack(self.scanner, self.ref), (None, 'gone'))
        self.assertFalse(list(self.scanner.store.glob('*')))
