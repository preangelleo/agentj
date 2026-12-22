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
        # The host now sends an unchanged 101 MB file itself, so a failed recovery needs a file no route can carry.
        (self.root/'film.mp4').unlink()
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


class Rescue(unittest.IsolatedAsyncioTestCase):
    """vr-cloud-attachment-limit-1222: private download, ZIP and pieces are host routes, not only advice to the Agent."""
    asyncSetUp = Delivery.asyncSetUp
    queue = native.Liveness.queue
    finish = Delivery.finish

    def random(self, size, name='film.mp4'):
        block = os.urandom(1_000_000)          # wider than the deflate window: does not compress
        with (self.root/name).open('wb') as f:
            f.write(b'\0\0\0\x18ftypisom')
            while f.tell() < size:
                f.write(block[:size - f.tell()])
        return (self.root/name)

    def zeros(self, size, name):
        with (self.root/name).open('wb') as f:
            f.write(b'%PDF-1.7\n' if name.endswith('.pdf') else b'\0\0\0\x18ftypisom')
            f.truncate(size)
        return self.root/name

    async def retry(self, text, reply):
        """First reply, then the one follow-up in which the Agent does not help."""
        await self.finish(text)
        send, = self.pending
        self.assertTrue(await send.wait_ready())
        with patch('agentj.support_incident.enabled', return_value=True):
            return await self.finish(reply, send)

    def cards(self, page):
        return [x for x in page.get('media_skip', []) if x.get('download')]

    def read(self, card):
        from agentj import private_direct
        rec = self.h.private_files.offers[card['download']['id']]['rec']
        out = b''.join(private_direct.source(rec, i) for i in range(math.ceil(rec['bytes'] / private_cipher.CHUNK)))
        self.assertEqual(hashlib.sha256(out).hexdigest(), card['download']['sha256'])
        self.assertEqual(len(out), card['bytes'])
        return out

    def inline(self, item):
        data = b''
        while len(data) < item['bytes']:
            data += b''.join(x[1] for x in self.h.media.window(item['mid'], len(data)))
        return data

    def assert_no_failure(self):
        self.assertFalse(support_outbox.entries(self.h.st))
        self.assertNotIn('没能', ''.join(self.notices))

    # --- the customer's report: the Agent gives up on a file every route could still carry
    async def test_agent_gives_up_and_the_host_still_delivers_every_byte(self):
        original = self.random(101_000_000)
        page = await self.retry('[video](film.mp4)', '这个文件太大，处理不了。')
        self.assert_no_failure()
        cards = self.cards(page)
        self.assertEqual([(x['name'], x['bytes']) for x in cards],
                         [('film.mp4.001', 100_000_000), ('film.mp4.002', 1_000_000)])
        self.assertTrue(b''.join(map(self.read, cards)) == original.read_bytes())
        notice, = self.notices
        self.assertIn('2 段', notice)

    # --- route 1: private download
    async def test_private_download_succeeds_without_asking_the_agent(self):
        """`file show` refuses 30 MB inline. The Agent forgets the Markdown link it was told to use."""
        original = self.zeros(30_000_000, 'report.pdf')
        _, _, error = await self.queue('report.pdf')
        self.assertIn('private_download', error['options'])
        page = await self.finish('报告好了。')
        self.assertFalse(self.pending)
        card, = self.cards(page)
        self.assertEqual((card['name'], card['bytes']), ('report.pdf', 30_000_000))
        self.assertTrue(self.read(card) == original.read_bytes())

    async def test_private_download_works_outside_the_current_subfolder(self):
        """The Agent moved into a subfolder. The file is still inside the session's own folder."""
        (self.root/'sub').mkdir()
        self.h.media.cwd = lambda: str(self.root/'sub')
        self.zeros(30_000_000, 'report.pdf')
        page = await self.finish(f'[报告]({self.root}/report.pdf)')
        self.assertFalse(self.pending)
        self.assertEqual([x['name'] for x in self.cards(page)], ['report.pdf'])
        self.assertEqual(len(page['media_skip']), 1)

    async def test_private_download_refused_moves_on_to_zip(self):
        self.zeros(30_000_000, 'report.pdf')
        with patch('agentj.private_files.MAX_OFFERS', 0):          # every download slot is taken
            page = await self.retry('[report](report.pdf)', '发不了。')
        self.assert_no_failure()
        item, = page['media']
        self.assertEqual(item['name'], 'report.pdf.zip')
        with zipfile.ZipFile(io.BytesIO(self.inline(item))) as z:
            self.assertEqual(z.getinfo('report.pdf').file_size, 30_000_000)

    # --- route 2: ZIP
    async def test_zip_succeeds_for_a_compressible_file(self):
        original = self.zeros(101_000_000, 'scan.pdf')
        page = await self.retry('[scan](scan.pdf)', '处理不了。')
        self.assert_no_failure()
        item, = page['media']
        self.assertEqual((item['name'], item['mime']), ('scan.pdf.zip', 'application/zip'))
        with zipfile.ZipFile(io.BytesIO(self.inline(item))) as z:
            self.assertTrue(z.read('scan.pdf') == original.read_bytes())
        self.assertIn('ZIP', self.notices[0])
        self.assertFalse(self.cards(page))

    async def test_zip_over_the_inline_limit_becomes_a_private_download(self):
        path = self.random(40_000_000)
        with path.open('r+b') as f:
            f.truncate(101_000_000)
        page = await self.retry('[video](film.mp4)', '处理不了。')
        self.assert_no_failure()
        card, = self.cards(page)
        self.assertEqual(card['name'], 'film.mp4.zip')
        self.assertIn('点「私有下载」', self.notices[0])
        with zipfile.ZipFile(io.BytesIO(self.read(card))) as z:
            self.assertTrue(z.read('film.mp4') == path.read_bytes())

    async def test_zip_failure_moves_on_to_pieces(self):
        from agentj import reply_archive
        self.zeros(101_000_000, 'scan.pdf')
        with patch.object(reply_archive, '_snapshot', side_effect=OSError(28, 'No space left on device')):
            page = await self.retry('[scan](scan.pdf)', '处理不了。')
        self.assert_no_failure()
        self.assertEqual([x['name'] for x in self.cards(page)], ['scan.pdf.001', 'scan.pdf.002'])

    # --- route 3: pieces
    async def test_pieces_go_inline_when_no_download_slot_is_free(self):
        original = self.random(30_000_000)
        with patch.dict(media.CAPS, video=20_000_000), patch('agentj.private_files.MAX_OFFERS', 0):
            page = await self.retry('[video](film.mp4)', '处理不了。')
        self.assert_no_failure()
        self.assertEqual([x['name'] for x in page['media']], ['film.mp4.001', 'film.mp4.002'])
        self.assertTrue(b''.join(map(self.inline, page['media'])) == original.read_bytes())

    async def test_inline_pieces_clear_the_too_large_line(self):
        self.random(30_000_000)
        self.h.agent.cur_send = self.h._turn_send = None
        self.h.proactive_turn('task')
        with patch.dict(media.CAPS, video=20_000_000), patch('agentj.private_files.MAX_OFFERS', 0):
            self.h.desktop_text('[video](film.mp4)')
            page = await self.settled()
        self.assertEqual([x['name'] for x in page['media']], ['film.mp4.001', 'film.mp4.002'])
        self.assertFalse(page.get('media_skip'))

    async def test_piece_stops_when_the_source_changes(self):
        original = self.random(101_000_000)
        page = await self.retry('[video](film.mp4)', '处理不了。')
        card = self.cards(page)[1]
        with original.open('r+b') as f:
            f.write(b'changed')
        with self.assertRaises(media.Gone):
            self.read(card)

    async def test_folder_over_the_download_limit_is_packed_or_split(self):
        (self.root/'clips').mkdir()
        self.random(60_000_000, 'clips/a.mp4')
        self.random(60_000_000, 'clips/b.mp4')
        page = await self.retry('[clips](clips/)', '处理不了。')
        self.assert_no_failure()
        cards = self.cards(page)
        self.assertEqual([x['name'] for x in cards], ['clips.zip.001', 'clips.zip.002'])
        with zipfile.ZipFile(io.BytesIO(b''.join(map(self.read, cards)))) as z:
            self.assertEqual(z.namelist(), ['a.mp4', 'b.mp4'])
            self.assertIsNone(z.testzip())

    async def test_rescan_keeps_the_delivered_pieces(self):
        self.random(101_000_000)
        page = await self.retry('[video](film.mp4)', '[video](film.mp4)')
        before = self.cards(page)
        self.assertEqual(len(before), 2)
        await self.h._attach_media(page['id'])
        self.assertEqual(self.cards(page), before)
        self.assertEqual(len(self.notices), 1)

    async def test_failed_first_turn_is_delivered_by_the_host(self):
        self.random(101_000_000)
        send = self.h._turn_send
        self.h.hist_update(send.turn, text='[video](film.mp4)', end='failed')
        await self.h._attach_media(send.turn)
        self.assertFalse(self.pending)
        self.assertEqual(len(self.cards(self.page)), 2)

    async def test_oversized_copy_is_used_when_the_original_is_gone(self):
        self.random(101_000_000)
        await self.finish('[video](film.mp4)')
        send, = self.pending
        self.assertTrue(await send.wait_ready())
        (self.root/'film.mp4').rename(self.root/'film-small.mp4')
        page = await self.finish('[video](film-small.mp4)', send)
        self.assert_no_failure()
        self.assertEqual([x['name'] for x in self.cards(page)], ['film-small.mp4.001', 'film-small.mp4.002'])

    # --- acceptance round 2: identity is the path, not the name
    def folders(self, *sizes):
        for i, size in enumerate(sizes, 1):
            (self.root/f'cam{i}').mkdir()
            self.zeros(size, f'cam{i}/report.pdf')

    async def test_same_name_in_two_folders_from_file_show_both_arrive(self):
        self.folders(30_000_000, 35_000_000)
        for i in (1, 2):
            self.assertEqual((await self.queue(f'cam{i}/report.pdf'))[2]['why'], 'too_big')
        page = await self.finish('两份报告都好了。')
        self.assertFalse(self.pending)
        self.assertEqual([(x['name'], x['bytes']) for x in self.cards(page)],
                         [('cam1-report.pdf', 30_000_000), ('cam2-report.pdf', 35_000_000)])
        for i, card in enumerate(self.cards(page), 1):
            self.assertTrue(self.read(card) == (self.root/f'cam{i}/report.pdf').read_bytes())

    async def test_same_name_in_two_folders_both_fail_with_their_own_line(self):
        self.folders(130_000_000, 135_000_000)
        for i in (1, 2):
            await self.queue(f'cam{i}/report.pdf')
        await self.finish('好了。')
        send, = self.pending
        errors = json.loads(send.text.split('FILE_SHOW_RESULT: ')[1])
        self.assertEqual([(x['name'], x['path']) for x in errors],
                         [('report.pdf', 'cam1/report.pdf'), ('report.pdf', 'cam2/report.pdf')])
        self.assertTrue(await send.wait_ready())
        for i in (1, 2):
            (self.root/f'cam{i}/report.pdf').unlink()
        with patch('agentj.support_incident.enabled', return_value=True):
            await self.finish('处理不了。', send)
        notice, = self.notices
        self.assertIn('「cam1/report.pdf」（130.0 MB）没能', notice)
        self.assertIn('「cam2/report.pdf」（135.0 MB）没能', notice)
        body = support_outbox.entries(self.h.st)[0]['body']
        self.assertEqual(body.count('why=gone'), 2)
        self.assertNotIn('cam', body)
        self.assertNotIn('report', body)

    async def test_copy_of_one_same_named_file_does_not_settle_the_other(self):
        self.folders(130_000_000, 135_000_000)
        await self.finish('[1](cam1/report.pdf) [2](cam2/report.pdf)')
        send, = self.pending
        self.assertTrue(await send.wait_ready())
        self.zeros(2048, 'cam1/report-small.pdf')
        page = await self.finish('[小](cam1/report-small.pdf)', send)
        self.assertEqual([x['name'] for x in page['media']], ['report-small.pdf', 'report.pdf.zip'])
        with zipfile.ZipFile(io.BytesIO(self.inline(page['media'][1]))) as z:
            self.assertEqual(z.infolist()[0].file_size, 135_000_000)

    async def test_delivered_file_does_not_settle_its_namesake(self):
        self.folders(2048, 30_000_000)
        await self.queue('cam2/report.pdf')
        page = await self.finish('[小的](cam1/report.pdf)')
        self.assertEqual([x['name'] for x in page['media']], ['report.pdf'])
        self.assertEqual([(x['name'], x['bytes']) for x in self.cards(page)], [('cam2-report.pdf', 30_000_000)])

    def test_owner_of_a_copy(self):
        for path, originals, want in (
                ('/w/a/f-small.mp4', ['/w/a/f.mp4', '/w/b/f.mp4'], '/w/a/f.mp4'),
                ('/w/out/f-small.mp4', ['/w/a/f.mp4'], '/w/a/f.mp4'),
                ('/w/out/f-small.mp4', ['/w/a/f.mp4', '/w/b/f.mp4'], None),
                ('/w/b/f.mp4', ['/w/a/f.mp4'], None),
                ('/w/a/f-2-small.mp4', ['/w/a/f.mp4', '/w/a/f-2.mp4'], '/w/a/f-2.mp4'),
                ('/w/a/other.mp4', ['/w/a/f.mp4'], None)):
            with self.subTest(path=path, originals=originals):
                self.assertEqual(delivery.owner_of(path, originals), want)

    # --- every reply the owner can read on the phone, not only answers to a phone message
    async def settled(self):
        await asyncio.gather(*list(self.h.media_jobs))
        return self.h.hist.page()[0][-1]

    async def test_background_task_reply_is_covered(self):
        self.random(101_000_000)
        self.h.agent.cur_send = self.h._turn_send = None
        self.h.proactive_turn('task')
        self.h.desktop_text('任务做完了：[video](film.mp4)')
        page = await self.settled()
        self.assertEqual(page['src'].get('via'), 'task')
        self.assertEqual([x['name'] for x in self.cards(page)], ['film.mp4.001', 'film.mp4.002'])
        self.assertFalse(self.pending)               # no extra Agent turn nobody asked for
        self.assertEqual(len(self.notices), 1)

    async def test_background_task_failure_is_told_to_the_owner(self):
        self.random(130_000_000)
        self.h.agent.cur_send = self.h._turn_send = None
        self.h.proactive_turn('loop')
        with patch('agentj.private_files.MAX_OFFERS', 0):
            self.h.desktop_text('[video](film.mp4)')
            await self.settled()
        self.assertIn('「film.mp4」（130.0 MB）没能发到手机', self.notices[0])

    async def test_background_reply_during_an_owner_message_uses_its_own_page(self):
        self.random(101_000_000)
        self.h.desktop_text('[video](film.mp4)')     # the owner's message is still being answered
        page = await self.settled()
        self.assertEqual(len(self.cards(page)), 2)
        self.assertFalse(self.cards(self.page))

    async def test_desktop_session_reply_is_covered(self):
        self.random(101_000_000)
        self.h.agent.cur_send = self.h._turn_send = None
        self.h.desktop_input('发一下视频', source=provenance.terminal())
        self.h.desktop_text('[video](film.mp4)')
        self.h.desktop_end()
        page = await self.settled()
        self.assertEqual(page['src']['k'], 'host')
        self.assertEqual(len(self.cards(page)), 2)
        self.assertEqual(len(self.notices), 1)

    async def test_channel_and_host_started_turns_are_covered(self):
        self.random(101_000_000)
        for source in (provenance.system(), provenance.wechat_owner(), provenance.telegram_owner(7)):
            with self.subTest(source=source):
                page = self.h.hist_add({'k': 'agent', 'via': 'background_done', 'text': ''}, '', 'open')
                self.h._turn_send = native.NS(turn=page['id'], source=source)
                self.assertEqual(len(self.cards(await self.finish('[video](film.mp4)'))), 2)
        self.assertFalse(self.pending)

    async def test_file_show_from_every_verified_owner_channel_is_sent_without_a_link(self):
        self.random(101_000_000)
        hook = provenance.hook_owner('h'*22, 'mine', 'a'*64)
        for source in (provenance.telegram_owner(7), provenance.wechat_owner(), provenance.email_owner('me@example.com'), hook):
            with self.subTest(source=source), patch.object(provenance, 'HOOK_LIVE', lambda s: True):
                self.turn(source)
                receipt = (await self.queue('film.mp4'))[2]
                self.assertEqual(receipt['result'], 'failure')        # the command itself is refused, as before
                page = await self.finish('视频好了。')
                self.assertEqual([x['name'] for x in self.cards(page)], ['film.mp4.001', 'film.mp4.002'])
                self.assertIn('film.mp4', self.notices.pop())
        self.assertFalse(self.pending)

    async def test_file_show_from_anyone_else_is_never_sent(self):
        self.random(101_000_000)
        error = {'why': 'too_big', 'name': 'film.mp4'}
        others = [provenance.telegram_group(-5, 7, 'family', 7), provenance.telegram_forward(7), provenance.external_mcp('c'*22),
                  provenance.email_guest('you@example.com'), provenance.automation('ci'), provenance.wechat_task('r'),
                  provenance.HostFriend(kind='friend_task'), provenance.system(), {'kind': 'hook', 'role': 'owner'}, None]
        for source in others:
            with self.subTest(source=source):
                self.turn(source)
                self.assertFalse(delivery.remember(self.h, error, {'path': 'film.mp4', 'cwd': str(self.root)}))
                await self.queue('film.mp4')
                page = await self.finish('视频好了。')
                self.assertFalse(self.cards(page))
        # An owner channel that only woke the Agent with outside data is not the owner speaking.
        self.turn(provenance.telegram_owner(7)).hook_notice = 'x'
        self.assertFalse(delivery.remember(self.h, error, {'path': 'film.mp4', 'cwd': str(self.root)}))
        self.assertFalse(self.notices)

    def turn(self, source):
        page = self.h.hist_add({'k': 'agent', 'text': ''}, '', 'open')
        self.h.cur_turn = page['id']
        send = self.h._turn_send = self.h.agent.cur_send = native.NS(turn=page['id'], source=source)
        self.h.peers.xfer.begin_execution(send)
        return send

    # --- true reasons
    def lost(self, ref, archive):
        from agentj import attachment_rescue as routes
        page = routes.Page(self.h, self.h.media, self.page['id'], self.page['id'], [], [], lambda: True, archive=archive)
        with self.assertRaises(routes.Stuck) as stuck:
            routes.deliver(page, media.refs(f'[x]({ref})')[0])
        return str(stuck.exception)

    async def test_outside_folder_is_not_called_missing(self):
        (self.root/'folder').mkdir()
        (self.root/'folder'/'a.py').write_text('print(1)')
        self.assertEqual(self.lost('folder', False), 'folder')
        self.assertEqual(self.lost('no-folder', False), 'gone')
        zh, en = (delivery.lost_text(lang, {'name': 'folder', 'bytes': 8}, 'folder') for lang in ('zh', 'en'))
        self.assertIn('它是文件夹', zh)
        self.assertIn('已配对的手机', zh)
        self.assertNotIn('不在', zh)
        self.assertIn('it is a folder', en)
        self.assertNotIn('no longer', en)

    async def test_only_disk_errors_are_called_disk_errors(self):
        self.zeros(2048, 'a.pdf')
        for error, why in ((OSError(28, 'full'), 'storage'), (ValueError('shape'), 'error')):
            with patch.object(self.h.private_files, 'pieces', side_effect=error):
                self.assertEqual(self.lost('a.pdf', True), why)
        for lang, word in (('zh', '磁盘'), ('en', 'disk')):
            self.assertIn(word, delivery.lost_text(lang, {'name': 'a', 'bytes': 8}, 'storage'))
            self.assertNotIn(word, delivery.lost_text(lang, {'name': 'a', 'bytes': 8}, 'error'))

    def test_small_sizes_are_not_shown_as_zero(self):
        for n, shown in ((0, '0 B'), (999, '999 B'), (1_000, '1 KB'), (49_999, '50 KB'), (999_499, '999 KB'),
                         (999_500, '1.0 MB'), (130_000_000, '130.0 MB'), (5_000_000_000, '5.0 GB')):
            self.assertEqual(delivery.shown_size(n), shown)

    # --- wording
    def test_zip_download_says_where_to_tap(self):
        error = {'name': 'a.pdf'}
        for route in ('private', 'zip', 'split'):
            self.assertIn('点「私有下载」', delivery.sent_text('zh', error, route, 2))
            self.assertIn('Tap “Private download”', delivery.sent_text('en', error, route, 2))
        for route in ('zip_inline', 'split_inline'):      # these are ordinary cards without that button
            self.assertNotIn('私有下载', delivery.sent_text('zh', error, route, 2))
            self.assertNotIn('Private download', delivery.sent_text('en', error, route, 2))

    # --- nothing works
    async def test_every_route_refused_tells_the_owner_and_reports_without_names(self):
        self.random(130_000_000, '客户合同-secret-plan.mp4')
        with patch('agentj.private_files.MAX_OFFERS', 0):
            page = await self.retry('[video](客户合同-secret-plan.mp4)', '处理不了。')
        self.assertFalse(self.cards(page))
        self.assertFalse(page.get('media'))
        notice, = self.notices
        self.assertEqual(notice, '「客户合同-secret-plan.mp4」（130.0 MB）没能发到手机：等待领取的下载已经排满。'
                                 '先下载或撤销之前的文件，再让 Agent 重发。')
        entry, = support_outbox.entries(self.h.st)
        from agentj import support
        draft, _ = support.prepare(entry['body'], None, strict=False)       # the text that really leaves
        for body in (entry['body'], draft['body']):
            self.assertEqual(body, 'Agent J attachment delivery: file_size. Recovery failed.\n'
                                   'bytes=130000000 max_bytes=100000000 type=video/mp4 why=busy')
        for private in ('客户', 'secret-plan', '处理不了', str(self.root), self.root.name, 'ftypisom'):
            self.assertNotIn(private, json.dumps(entry, ensure_ascii=False))

    async def test_credentials_are_never_split_or_zipped_out(self):
        path = self.root/'dump.csv'
        with path.open('w') as f:
            f.write('name,value\npassword = "' + 'A7jD' * 8 + '"\n')
        with path.open('ab') as f:
            f.write(b'row,1\n' * 17_000_000)
        page = await self.retry('[dump](dump.csv)', '处理不了。')
        self.assertFalse(self.cards(page))
        self.assertFalse(page.get('media'))
        self.assertIn('密钥', self.notices[0])
        self.assertIn('type=text/csv why=secret', support_outbox.entries(self.h.st)[0]['body'])

    async def test_no_delivery_or_notice_after_the_pairing_changed(self):
        self.random(101_000_000)
        await self.finish('[video](film.mp4)')
        send, = self.pending
        self.assertTrue(await send.wait_ready())
        self.h._pairing_epoch = 42
        page = await self.finish('处理不了。', send)
        self.assertFalse(self.cards(page))
        self.assertFalse(self.notices)

    def test_every_reason_has_one_plain_sentence_in_both_languages(self):
        from agentj import attachment_rescue
        error = {'name': 'a.mp4', 'bytes': 5_000_000_000}
        self.assertLessEqual({*attachment_rescue.WHY.values(), 'gone', 'busy', 'storage', 'folder', 'error', 'unknown'}, set(delivery.LOST))
        for why in delivery.LOST:
            for lang, size in (('zh', '（5.0 GB）'), ('en', '(5.0 GB)')):
                text = delivery.lost_text(lang, error, why)
                self.assertIn('a.mp4', text)
                self.assertIn(size, text)
                self.assertIn('Agent', text)
                self.assertNotIn('\n', text)

    def test_report_type_is_ours_and_unknown_words_stay_out(self):
        for name, kind in (('x.MP4', 'video/mp4'), ('x.客户名', 'other'), ('无后缀', 'other')):
            self.assertEqual(delivery.file_type({'name': name}), kind)
        error = {'name': 'x.acme-merger', 'bytes': 4_294_967_296, 'max_bytes': 100_000_000, 'scope': 'file'}
        with patch('agentj.support_incident.enabled', return_value=True):
            delivery.report(self.h.st, False, [(error, media.Ref('/a/x.acme-merger', '/a/x.acme-merger', True), 'made up')])
        body = support_outbox.entries(self.h.st)[0]['body']
        from agentj import support
        self.assertEqual(support.prepare(body, None, strict=False)[0]['body'], body)
        self.assertTrue(body.endswith('bytes=4294967296 max_bytes=100000000 type=other why=unknown'), body)
