"""Synthetic phone, admitted native tool and HTTPS transport. No real customer files or support sends."""
import _hermetic  # noqa: F401
import asyncio
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
import zipfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import test_578_direct_files as https
import test_file_show_liveness_ajrc as native
from agentj import attachment_delivery as delivery, media, private_cipher, provenance, support_outbox, wire


class PrivateLimit(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = https.DirectFiles.asyncSetUp
    make_file = https.DirectFiles.make_file
    http_request = https.DirectFiles.http_request
    req = https.DirectFiles.req
    call = https.DirectFiles.call
    ready = https.DirectFiles.ready

    async def test_99mb_verified_once_101mb_rejected_before_hash(self):
        self.assertEqual(private_cipher.MAX_BYTES, 100_000_000)
        ref = media.refs('[pdf](large.pdf)')[0]
        for n in (101_000_000, 100_000_001):
            with self.path.open('r+b') as f:
                f.truncate(n)
            with patch.object(media, '_hash_and_scan', side_effect=AssertionError):
                self.assertIsNone(self.downloads.offer(self.scanner, ref, turn=1, direct=True))
        for n in (100_000_000, 99_000_000):
            with self.path.open('r+b') as f:
                f.truncate(n)
            self.card = self.downloads.offer(self.scanner, ref, turn=1, direct=True)
            self.assertEqual(self.card['bytes'], n)
        result = await self.ready()
        aes = AESGCM(wire.unb64u(result['key']))
        prefix = wire.unb64u(result['nonce_prefix'])
        digest = hashlib.sha256()
        self.assertEqual(len(self.ciphertexts), math.ceil(n / private_cipher.CHUNK))
        for i, data in sorted(self.ciphertexts.items()):
            aad = private_cipher.aad(self.host.channel, self.card['id'], 'a'*32, i, n)
            digest.update(aes.decrypt(private_cipher.nonce(prefix, i), data, aad))
        self.assertEqual(digest.hexdigest(), self.card['sha256'])
        self.assertTrue((await self.call(self.req(complete=True)))['complete'])
        self.assertFalse((await self.call(self.req()))['ok'])
        await asyncio.gather(*self.downloads.direct.cleanups)


class Delivery(unittest.IsolatedAsyncioTestCase):
    queue = native.Liveness.queue
    complete = native.Liveness.complete

    async def asyncSetUp(self):
        await native.Liveness.asyncSetUp(self)
        self.page['src']['k'] = 'phone'
        self.h = self.host
        self.h.media.workdir = str(self.root)
        self.h._turn_send = self.h.agent.cur_send
        self.pending = []
        self.h.agent.submit = self.pending.append
        self.h._post = lambda *args, **kwargs: None
        self.h.lang = 'zh'

    def video(self, size=101_000_000, name='film.mp4'):
        with (self.root / name).open('wb') as f:
            f.write(b'\0\0\0\x18ftypisom')
            f.truncate(size)

    async def finish(self, text, send=None):
        send = send or self.h._turn_send
        self.h._turn_send = send
        self.h.hist_update(send.turn, text=text, end='done')
        await self.h._attach_media(send.turn)
        return self.h.hist.get(send.turn)

    async def test_native_agent_sees_limit_then_sends_smaller_copy(self):
        original = self.root/'film.mp4'
        if shutil.which('ffmpeg'):
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=15',
                            '-t', '1', '-pix_fmt', 'yuv420p', str(original)], check=True)
            # A valid sparse MP4 free-space box puts the fixture over the real byte limit.
            with original.open('ab') as f:
                f.write((101_000_000 - f.tell()).to_bytes(4, 'big') + b'free')
                f.truncate(101_000_000)
        else:
            self.video()
        _, _, error = await self.queue('film.mp4')
        self.assertEqual((error['why'], error['name'], error['scope'], error['bytes'], error['max_bytes']),
                         ('too_big', 'film.mp4', 'file', 101_000_000, 100_000_000))
        self.assertIn('lower_bitrate', error['options'])
        self.assertNotIn('private_download', error['options'])
        # Agent stand-in: consume the receipt in this very turn. Encode a small synthetic scene for the browser.
        name = 'film-mobile.mp4'
        if shutil.which('ffmpeg'):
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', str(self.root / error['name']),
                            '-vf', 'scale=320:180', '-b:v', '120k', '-pix_fmt', 'yuv420p', str(self.root/name)], check=True)
        else:
            self.video(2048, name)
        call, cmd, queued = await self.queue(name)
        self.assertEqual(queued['result'], 'queued')
        self.complete(call, cmd, json.dumps(queued))
        await self.broker.drain()
        self.assertEqual(self.page['media'][0]['name'], name)
        page = await self.finish('原视频超过 100 MB，已保留原片，另做了小一号的副本。\n[下载手机版](film-mobile.mp4)')
        self.assertFalse(self.pending)
        self.assertEqual((self.root/'film.mp4').stat().st_size, 101_000_000)
        self.assertEqual(page['media'][0]['name'], name)
        if os.environ.get('OLARES_RUN_OUT'):
            out = Path(os.environ['OLARES_RUN_OUT'])
            (out/'reply.json').write_text(json.dumps(page, ensure_ascii=False))
            (out/'reply.mp4').write_bytes((self.root/name).read_bytes())

    async def test_page_limit_is_not_a_file_limit(self):
        self.page['media'] = [{'mid': 'a', 'bytes': 94 * media.MIB, 'ref': 'first.mp4'}]
        for name, size in [('more.zip', 17_400_000), ('more.mp4', 47_060_000)]:
            self.video(size, name)
            if name.endswith('.zip'):
                with (self.root/name).open('r+b') as f:
                    f.write(b'PK\x03\x04')
            _, _, error = await self.queue(name)
            self.assertEqual((error['scope'], error['bytes'], error['used_bytes'], error['max_bytes']),
                             ('page', size, 94 * media.MIB, 100 * media.MIB))
            self.assertIn('94.00', error['hint'])
            self.assertIn('private_download', error['options'])

    async def test_final_markdown_retry_only_once_and_anonymous_support(self):
        self.video()
        page = await self.finish('[video](film.mp4)')
        self.assertNotIn('download', page['media_skip'][0])
        retry, = self.pending
        self.assertTrue(await retry.wait_ready())
        self.assertFalse(provenance.is_owner(retry.source))
        error, = json.loads(retry.text.split('FILE_SHOW_RESULT: ')[1])
        self.assertEqual((error['bytes'], error['max_bytes']), (101_000_000, 100_000_000))
        with patch('agentj.support_incident.enabled', return_value=True):
            await self.finish('[video](film.mp4)', retry)
            await self.h._attach_media(retry.turn)
        self.assertEqual(len(self.pending), 1)
        entry, = support_outbox.entries(self.h.st)
        self.assertEqual(entry['kind'], 'bug')
        self.assertIn('file_size', entry['body'])
        self.assertNotIn('film', str(entry))
        self.assertIsNone(entry['attach'])
        self.assertEqual(len(self.notices), 1)

    async def test_mixed_delivery_only_retries_unresolved_files(self):
        for name in ('film.mp4', 'sound.mp4', 'second.mp4'):
            self.video(name=name)
            _, _, error = await self.queue(name)
            self.assertEqual(error['why'], 'too_big')
        self.video(2048, 'film-mobile.mp4')
        self.video(70_000_000, 'other.mp4')
        await self.finish('[copy](film-mobile.mp4) [other](other.mp4)')
        retry, = self.pending
        errors = json.loads(retry.text.split('FILE_SHOW_RESULT: ')[1])
        self.assertEqual([x['name'] for x in errors], ['sound.mp4', 'second.mp4'])
        self.video(2048, 'second-part1.mp4')
        self.video(2048, 'sound-01.mp4')
        with patch('agentj.attachment_delivery.failed') as failed:
            page = await self.finish('[1](sound-01.mp4) [2](second-part1.mp4)', retry)
            self.assertEqual(len(page['media']), 2)
            failed.assert_not_called()
        self.assertEqual(len(self.pending), 1)

    async def test_opt_out_and_stale_session(self):
        self.video()
        await self.finish('[video](film.mp4)')
        retry, = self.pending
        self.assertTrue(await retry.wait_ready())
        self.h._pairing_epoch = 42
        self.assertFalse(retry.delivery_allowed())
        self.assertFalse(await retry.wait_ready())
        with patch('agentj.support_incident.enabled', return_value=False):
            delivery.report(self.h.st, False)
        self.assertFalse(support_outbox.entries(self.h.st))

    async def test_explicit_directories_and_2mb_html(self):
        for name in ('code', 'sound'):
            d = self.root/name
            d.mkdir()
            (d/'a.py').write_text('print(1)')
            (d/'secrets.json').touch()
            (d/'link.py').symlink_to(d/'a.py')
        (self.root/'demo.html').write_bytes(b'<!doctype html><p>hello</p>' + b' ' * 2_200_000)
        page = await self.finish('[代码视频工程](code/) [本地声音工程](sound) [试听](demo.html)')
        self.assertEqual([i['name'] for i in page['media']], ['code.zip', 'sound.zip', 'demo.html'])
        for item in page['media'][:2]:
            with zipfile.ZipFile(io.BytesIO(self.h.media.window(item['mid'], 0)[0][1])) as z:
                self.assertEqual(z.namelist(), ['a.py'])

    async def test_no_zip_if_pairing_revoked_during_pack(self):
        from agentj import reply_archive
        folder = self.root/'code'
        folder.mkdir()
        (folder/'a.py').write_text('print(1)')
        original = reply_archive.pack

        def revoke(*args):
            result = original(*args)
            self.h._turn_send.phone_binding = None
            return result

        with patch.object(reply_archive, 'pack', side_effect=revoke):
            page = await self.finish('[工程](code/)')
        self.assertFalse(page.get('media'))
        self.assertFalse(self.h.private_files.offers)

    async def test_private_fallback_for_small_html_and_folder(self):
        (self.root/'demo.html').write_bytes(b'<!doctype html>' + b' ' * (5 * media.MIB))
        folder = self.root/'code'
        folder.mkdir()
        (folder/'a.py').write_text('print(1)')
        with patch.dict(media.CAPS, file=60):
            page = await self.finish('[工程](code/) [试听](demo.html)')
        self.assertEqual([x['ref'] for x in page['media_skip']], ['code/', 'demo.html'])
        for skipped in page['media_skip']:
            card = skipped['download']
            self.assertEqual(card['transport'], 'https1')
            self.assertEqual(card['bytes'], skipped['bytes'])
        self.assertFalse(self.pending)

    async def test_no_directory_or_retry_for_external_source(self):
        (self.root/'folder').mkdir()
        (self.root/'folder'/'a.py').write_text('print(1)')
        self.video()
        self.h._turn_send.source = provenance.normalize(None)
        page = await self.finish('[zip](folder/) [video](film.mp4)')
        self.assertFalse(page.get('media'))
        self.assertFalse(self.pending)

    async def test_reschedule_during_private_offer_scans_latest_reply(self):
        import threading
        self.video(70_000_000)
        entered, resume = threading.Event(), threading.Event()
        fallback = self.h.private_files.fallback

        def wait(*args):
            entered.set()
            resume.wait(5)
            return fallback(*args)

        tid = self.page['id']
        with patch.object(self.h.private_files, 'fallback', side_effect=wait):
            self.h.hist_update(tid, text='[video](film.mp4)', end='done')
            self.h.media_later(tid)
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            self.h.hist_update(tid, text='[image](photo.png)')
            self.h.media_later(tid)
            resume.set()
            await asyncio.gather(*list(self.h.media_jobs))
        self.assertEqual(self.page['media'][0]['name'], 'photo.png')
        self.assertFalse(self.pending)
