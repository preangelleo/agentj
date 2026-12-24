"""vr-cloud-file-drop-cwd-1223: the Agent changed folder inside a turn and the reply's files silently never arrived.

Real Host, history, media scan and private download offers. Only the Agent process and the paired phone are stand-ins.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import unittest
from unittest.mock import patch

import test_578_direct_files as https
import test_attachment_delivery as attachments
from agentj import attachment_delivery as delivery, controls, diagnostic_log, media, state
from test_inline_media_stream import PNG

DROPPED = 'media_page_dropped'


class Case(unittest.IsolatedAsyncioTestCase):
    queue = attachments.Delivery.queue
    finish = attachments.Delivery.finish
    video = attachments.Delivery.video
    cards = attachments.Rescue.cards

    async def asyncSetUp(self):
        await attachments.Delivery.asyncSetUp(self)
        self.sub = self.root / 'project'
        self.sub.mkdir()
        self.other = self.root / 'other'
        self.other.mkdir()
        self.away = self.root.parent / 'away'            # a valid current folder outside the working root
        self.away.mkdir()
        (self.root / 'report.md').write_text('# report\n')
        (self.root / 'chart.png').write_bytes(PNG)
        self.cwd = self.root
        self.h.media.cwd = lambda: str(self.cwd)
        self.lines = []
        write = self.h.st.log

        def log(ev, **kw):
            # The real field allowlist: a field it removes would not reach host.log either.
            self.lines.append(diagnostic_log.record(ev, kw, state.State.LOG_FIELDS))
            write(ev, **kw)
        self.h.st.log = log

    @property
    def both(self):
        return f'做好了。\n[报告]({self.root}/report.md) [图]({self.root}/chart.png)'

    async def say(self, text='先看一下。'):
        """Part of the reply, while the turn is still running."""
        self.h.hist_update(self.page['id'], text=text, end='open')
        await self.h._attach_media(self.page['id'])

    def names(self, page=None):
        return [x['name'] for x in (page or self.page).get('media') or []]

    def reasons(self, ev=DROPPED):
        return [x.get('reason') for x in self.lines if x['ev'] == ev]

    def assert_private(self, *extra):
        """No file name and no folder in any line this module's events wrote."""
        shown = json.dumps([x for x in self.lines if x['ev'] in (DROPPED, 'private_file_dropped')], ensure_ascii=False)
        for word in ('report', 'chart', 'film', 'project', 'large', str(self.root), self.root.name + '/', *extra):
            self.assertNotIn(word, shown)


class FolderMoves(Case):
    """Red before the fix: every file below stayed undelivered and nothing was logged."""

    async def turn(self, *folders):
        await self.say()
        for folder in folders:
            self.cwd = folder
            await self.say(f'在 {folder.name} 里继续。')
        page = await self.finish(self.both)
        self.assertEqual(self.names(page), ['report.md', 'chart.png'])
        self.assertFalse(page.get('media_skip'))
        self.assertEqual(self.reasons(), [])

    async def test_moved_once(self):
        await self.turn(self.sub)

    async def test_moved_away_and_back(self):
        """The reported turn: it began in the root, went to a project and returned. The page first appeared in the project."""
        self.cwd = self.sub
        await self.turn(self.root)

    async def test_moved_many_times(self):
        await self.turn(self.sub, self.other, self.away, self.sub, self.other)

    async def test_moved_after_the_reply_ended_and_before_the_scan(self):
        await self.say()
        self.h.hist_update(self.page['id'], text=self.both, end='done')
        self.h.media_later(self.page['id'])
        self.cwd = self.sub
        await asyncio.gather(*list(self.h.media_jobs))
        self.assertEqual(self.names(), ['report.md', 'chart.png'])

    async def test_files_of_the_last_folder_are_sent(self):
        (self.away / 'last.png').write_bytes(PNG + b'1')
        (self.sub / 'inner.png').write_bytes(PNG + b'2')
        await self.say()
        self.cwd = self.away
        page = await self.finish(f'[a]({self.away}/last.png) [b](last.png) [c](project/inner.png) [d](report.md)')
        self.assertEqual(self.names(page), ['last.png', 'inner.png', 'report.md'])

    async def test_file_already_shown_stays_after_the_agent_leaves_its_folder(self):
        (self.away / 'early.png').write_bytes(PNG + b'3')
        (self.sub / 'step.png').write_bytes(PNG + b'4')
        for folder, link in ((self.away, f'[a]({self.away}/early.png)'), (self.sub, '[b](step.png)')):
            with self.subTest(link=link):
                self.page = self.h.hist_add({'k': 'phone'}, '', 'open')
                self.h.cur_turn = self.h._turn_send.turn = self.page['id']
                self.cwd = folder
                await self.say(link)
                before = self.page['media']
                self.assertEqual(len(before), 1)
                self.cwd = self.root
                page = await self.finish(link + '\n' + self.both)
                self.assertEqual({x['name'] for x in page['media']}, {before[0]['name'], 'report.md', 'chart.png'})
                self.assertIn(before[0]['mid'], [x['mid'] for x in page['media']])
                self.assertFalse(page.get('media_skip'))

    async def test_reading_scope_is_unchanged(self):
        (self.away / 'far.png').write_bytes(PNG)
        (self.root / '.env').write_text('TOKEN=x\n')
        hidden = self.root / '.ssh'
        hidden.mkdir()
        (hidden / 'id_rsa').write_text('x')
        text = f'[a]({self.away}/far.png) [b](.env) [c](.ssh/id_rsa) [ok](report.md)'
        want = None
        for moves in ((), (self.sub, self.root), (self.away, self.root)):
            self.page = self.h.hist_add({'k': 'phone'}, '', 'open')
            self.h.cur_turn = self.h._turn_send.turn = self.page['id']
            self.cwd = self.root
            await self.say()
            for self.cwd in moves:
                await self.say('继续。')
            page = await self.finish(text)
            got = self.names(page), [x['why'] for x in page['media_skip']]
            want = want or got
            self.assertEqual(got, want)
        self.assertEqual(want[0], ['report.md'])
        self.assertEqual(want[1][0], 'outside')
        self.assertEqual(len(want[1]), 3)


class LargeFiles(Case):
    """Same test elsewhere: private download, the numbered pieces and the one follow-up turn."""

    async def test_private_download_card_for_a_root_file_while_in_a_subfolder(self):
        with (self.root / 'large.pdf').open('wb') as f:
            f.write(b'%PDF-1.7\n')
            f.truncate(9 * media.MIB)
        self.cwd = self.sub
        page = await self.finish(f'[a]({self.root}/large.pdf)')
        self.assertEqual(page['media'][0]['download']['bytes'], 9 * media.MIB)

    async def test_pieces_and_retry_survive_a_move(self):
        self.video(130_000_000)
        await self.say()
        self.cwd = self.sub
        page = await self.finish(f'[video]({self.root}/film.mp4)')
        self.assertFalse(self.cards(page))
        retry, = self.pending
        self.cwd = self.root                              # and once more before the follow-up starts
        self.assertTrue(await retry.wait_ready())
        page = await self.finish('处理不了。', retry)
        self.assertEqual(self.names(page) or [x['name'] for x in self.cards(page)], ['film.mp4.zip'])
        self.assertEqual(self.reasons(), [])

    async def test_background_page_is_rescued_after_a_move(self):
        self.video()
        self.h.agent.cur_send = self.h._turn_send = None
        page = self.h.hist_add({'k': 'agent'}, '', 'open')
        self.h.hist_update(page['id'], text='任务开始。')
        await self.h._attach_media(page['id'])
        self.cwd = self.sub
        self.h.hist_update(page['id'], text=f'[video]({self.root}/film.mp4)', end='done')
        await self.h._attach_media(page['id'])
        self.assertEqual(self.names(page), ['film.mp4.zip'])


class StillRefused(Case):
    """Each real loss of authority: nothing is sent, before the fix and after it."""

    async def refused(self, change, reason):
        await self.say()
        self.h.hist_update(self.page['id'], text=self.both, end='done')
        self.h.media_later(self.page['id'])
        change()
        await asyncio.gather(*list(self.h.media_jobs))
        self.assertFalse(self.page.get('media'))
        self.assertFalse(self.h.private_files.offers)
        self.logged(reason)

    def logged(self, reason):
        pass                                              # StillRefusedLog

    async def test_another_agent(self):
        from types import SimpleNamespace as NS
        await self.refused(lambda: setattr(self.h, 'agent', NS(**vars(self.h.agent))), 'agent_changed')

    async def test_another_session(self):
        await self.refused(lambda: self.h.st.set_agent_session('codex', 'another'), 'session_changed')

    async def test_history_cleared(self):
        await self.refused(lambda: self.h.hist.reset(), 'page_gone')

    async def test_paired_again(self):
        await self.refused(lambda: setattr(self.h, '_pairing_epoch', 42), 'pairing_changed')

    async def test_phone_unpaired(self):
        await self.refused(lambda: setattr(self.h._turn_send, 'phone_binding', None), 'sender_unpaired')

    async def test_stopped(self):
        await self.refused(lambda: controls.set_estop(self.h.st, True, 'terminal'), 'stop_pressed')

    async def test_stopped_and_resumed(self):
        def change():
            controls.set_estop(self.h.st, True, 'terminal')
            controls.set_estop(self.h.st, False, 'terminal')
        await self.refused(change, 'stop_pressed')

    async def test_working_root_changed_after_the_reply(self):
        await self.refused(lambda: setattr(self.h.media, 'workdir', str(self.away)), 'workdir_changed')

    async def test_working_root_changed_during_the_turn(self):
        await self.say()
        self.h.media.workdir = str(self.away)
        page = await self.finish(self.both)
        self.assertFalse(page.get('media'))
        self.logged('workdir_changed')


class StillRefusedLog(StillRefused):
    """The same cases again: one line names the condition, without a file name or a path."""

    def logged(self, reason):
        self.assertEqual(self.reasons(), [reason])
        self.assert_private()


class DropLog(Case):
    async def test_change_while_the_scan_runs(self):
        scan = media.Media.scan_keys

        def slow(scanner, *args, **kw):
            found = scan(scanner, *args, **kw)
            self.h._pairing_epoch = 42
            return found
        with patch.object(media.Media, 'scan_keys', slow):
            page = await self.finish(self.both)
        self.assertFalse(page.get('media'))
        self.assertEqual(self.reasons(), ['pairing_changed'])
        self.assert_private()

    async def test_large_file_given_up_during_the_rescue(self):
        from agentj import attachment_rescue
        self.video()
        self.h.agent.cur_send = self.h._turn_send = None
        deliver = attachment_rescue.deliver

        def late(*args, **kw):
            self.h._pairing_epoch = 42
            return deliver(*args, **kw)
        page = self.h.hist_add({'k': 'agent'}, '[video](film.mp4)', 'done')
        with patch.object(attachment_rescue, 'deliver', late):
            await self.h._attach_media(page['id'])
        self.assertFalse(self.names(page) + self.cards(page))
        self.assertEqual(self.reasons(), ['pairing_changed'])
        self.assert_private()

    async def test_large_file_given_up_before_the_rescue(self):
        self.video()
        self.h.agent.cur_send = self.h._turn_send = None
        page = self.h.hist_add({'k': 'agent'}, '[video](film.mp4)', 'done')
        self.h.media_later(page['id'])
        self.h._pairing_epoch = 42
        await asyncio.gather(*list(self.h.media_jobs))
        self.assertFalse(self.names(page) + self.cards(page))
        self.assertEqual(self.reasons(), ['pairing_changed'])

    async def test_cancelled_follow_up(self):
        self.video()
        await self.finish('[video](film.mp4)')
        retry, = self.pending
        self.h.st.set_agent_session('codex', 'another')
        self.assertFalse(await retry.wait_ready())
        self.assertEqual(self.reasons(), ['session_changed'])
        self.assert_private()

    async def test_host_without_a_working_root(self):
        self.h.media.workdir = None
        await self.finish(self.both)
        self.assertEqual(self.reasons(), ['no_workdir'])
        self.assert_private()

    async def test_reply_without_files_writes_no_line(self):
        self.h.hist_update(self.page['id'], text='没有附件。', end='done')
        self.h.media_later(self.page['id'])
        self.h._pairing_epoch = 42
        await asyncio.gather(*list(self.h.media_jobs))
        self.assertEqual(self.reasons(), [])


class OwedWithoutLink(Case):
    """The page owes files the owner never got, but its own text names none."""

    async def retry(self):
        self.video()
        await self.finish('[video](film.mp4)')
        send, = self.pending
        self.assertTrue(await send.wait_ready())
        return send

    def assert_dropped(self, reason, page=None):
        self.assertFalse(self.names(page) + self.cards(page or self.page))
        self.assertEqual(self.reasons(), [reason])
        self.assert_private()

    def another_session(self):
        self.h.st.set_agent_session('codex', 'another')

    async def test_follow_up_session_changed_before_the_scan(self):
        send = await self.retry()
        self.h._turn_send = send
        self.h.hist_update(send.turn, text='处理不了。', end='done')
        self.h.media_later(send.turn)
        self.another_session()
        await asyncio.gather(*list(self.h.media_jobs))
        self.assert_dropped('session_changed', send.page)

    async def test_follow_up_session_changed_during_the_turn(self):
        send = await self.retry()
        self.another_session()
        self.assert_dropped('session_changed', await self.finish('处理不了。', send))

    async def test_follow_up_stopped_during_the_turn(self):
        send = await self.retry()
        controls.set_estop(self.h.st, True, 'phone')
        self.assert_dropped('stop_pressed', await self.finish('处理不了。', send))

    async def test_refused_attachment_and_paired_again(self):
        self.video()
        _, _, error = await self.queue('film.mp4')
        self.assertEqual(error['why'], 'too_big')
        self.h.hist_update(self.page['id'], text='视频太大。', end='done')
        self.h.media_later(self.page['id'])
        self.h._pairing_epoch = 42
        await asyncio.gather(*list(self.h.media_jobs))
        self.assert_dropped('pairing_changed')

    async def test_only_the_turn_was_stopped(self):
        """The stop button ends the page as stopped. The host itself keeps running."""
        send = await self.retry()
        self.h._turn_send = send
        self.h.hist_update(send.turn, text='处理', end='stopped')
        await self.h._attach_media(send.turn)
        self.assert_dropped('stop_pressed', send.page)

    async def test_follow_up_removed_from_the_queue(self):
        send = await self.retry()
        self.h.queue_dropped(send, why='dropped')
        self.assert_dropped('queue_removed', send.page)

    async def test_follow_up_stopped_in_the_queue(self):
        send = await self.retry()
        self.h.queue_dropped(send)
        self.assert_dropped('stop_pressed', send.page)

    async def test_follow_up_history_cleared_during_the_turn(self):
        send = await self.retry()
        self.h.hist.reset()
        self.h._turn_send = send
        await self.h._attach_media(send.turn)
        self.assertEqual(self.reasons(), ['page_gone'])

    async def test_follow_up_cancelled_at_the_handover(self):
        """agent.py cancels it when delivery_allowed() turns false after wait_ready(). The end of that turn says why."""
        from agentj import agent
        send = await self.retry()
        self.h.agent.halting = False
        self.h.agent.cur_send = send
        self.h.agent_turn_start(send.text, send)
        self.another_session()

        async def write():
            self.fail('handed over')
        with self.assertRaises(agent.Withdrawn):
            await agent.Agent.deliver(self.h.agent, write)
        self.assertEqual(send.state, 'cancelled')
        self.h.agent.cur_send = None
        self.h.agent_turn_end()
        await asyncio.gather(*list(self.h.media_jobs))
        self.assert_dropped('session_changed', send.page)

    async def test_settled_follow_up_writes_no_line_later(self):
        send = await self.retry()
        page = await self.finish('处理不了。', send)
        self.assertEqual(self.names(page), ['film.mp4.zip'])
        self.another_session()
        self.h.hist_update(send.turn, text='处理不了。')
        await self.h._attach_media(send.turn)
        self.assertEqual(self.reasons(), [])

    async def test_ordinary_replies_write_no_line(self):
        def paired():
            self.h._pairing_epoch = getattr(self.h, '_pairing_epoch', 0) + 1
        for end, change in (('done', paired), ('done', self.another_session), ('done', self.h.hist.reset),
                            ('stopped', lambda: None), ('failed', paired)):
            with self.subTest(end=end, change=change):
                page = self.h.hist_add({'k': 'phone'}, '', 'open')
                self.h.cur_turn = self.h._turn_send.turn = page['id']
                self.h.hist_update(page['id'], text='没有附件。', end=end)
                self.h.media_later(page['id'])
                change()
                await asyncio.gather(*list(self.h.media_jobs))
                self.assertEqual(self.reasons(), [])


class PrivateDownload(unittest.IsolatedAsyncioTestCase):
    """The signed claim, after the card is on the phone."""
    make_file = https.DirectFiles.make_file
    http_request = https.DirectFiles.http_request
    req = https.DirectFiles.req
    call = https.DirectFiles.call
    ready = https.DirectFiles.ready
    challenge = https.DirectFiles.challenge

    async def asyncSetUp(self):
        await https.DirectFiles.asyncSetUp(self)
        self.lines = []
        self.st.log = lambda ev, **kw: self.lines.append(diagnostic_log.record(ev, kw, state.State.LOG_FIELDS))
        self.sub = self.work / 'project'
        self.sub.mkdir()

    def dropped(self):
        rows = [x for x in self.lines if x['ev'] == 'private_file_dropped']
        self.assertNotIn('large', json.dumps(rows))
        self.assertNotIn(str(self.work), json.dumps(rows))
        return [x['reason'] for x in rows]

    async def test_card_works_after_the_agent_moves(self):
        self.scanner.cwd = lambda: str(self.sub)
        await self.ready()
        self.scanner.cwd = lambda: str(self.work)
        self.assertTrue((await self.call(self.req(complete=True)))['complete'])
        await asyncio.gather(*self.downloads.direct.cleanups)
        self.assertEqual(self.dropped(), [])

    async def refused(self, change, reason):
        change()
        self.assertFalse((await self.call(self.req()))['ok'])
        self.assertEqual(self.dropped(), [reason])

    async def test_working_root_changed(self):
        await self.refused(lambda: setattr(self.scanner, 'workdir', str(self.root)), 'workdir_changed')

    async def test_session_changed(self):
        await self.refused(lambda: setattr(self.st, 'agent_session', lambda kind: 'another'), 'session_changed')

    async def test_paired_again(self):
        await self.refused(lambda: setattr(self.host, '_pairing_epoch', 7), 'pairing_changed')

    async def test_history_cleared(self):
        await self.refused(lambda: setattr(self.host.hist, 'epoch', 'next'), 'reply_changed')

    async def failed(self, change, reason):
        change()
        await self.call(self.req())
        await self.downloads.direct.claims[self.card['id']]['task']
        self.assertEqual((await self.call(self.req()))['why'], 'failed')
        self.assertEqual(self.dropped(), [reason])

    async def test_file_changed_before_the_https_upload(self):
        with self.path.open('ab') as f:
            f.write(b'more')
        await self.failed(lambda: None, 'file_changed')

    async def test_https_relay_unavailable(self):
        def refuse(*args):
            raise ValueError('relay_unavailable')
        self.http_request = refuse
        await self.failed(lambda: None, 'upload_failed')

    def change_file(self):
        with self.path.open('ab') as f:
            f.write(b'more')

    async def key_withheld(self, change, reason):
        """Host.send_app asks delivery_live() right before it encrypts a message with a key."""
        await self.call(self.req())
        await self.downloads.direct.claims[self.card['id']]['task']
        sent = []

        async def send(s, message):
            if 'key' in message:
                change()
                if not await self.downloads.direct.delivery_live(s, message):
                    return False
            sent.append(message)
            return True
        self.host.send_app = send
        self.results.append(None)
        await self.call(self.req())
        self.assertEqual(sent, [])
        self.assertEqual(self.dropped(), [reason])

    async def test_file_changed_before_the_key(self):
        await self.key_withheld(self.change_file, 'file_changed')

    async def test_host_identity_lost_before_the_key(self):
        await self.key_withheld(lambda: setattr(self.host, 'identity_ok', False), 'host_inactive')

    async def gone(self, name, value, **kw):
        setattr(self.host, name, value)
        request = {k: v for k, v in self.req(**kw).items() if not kw or k != 'claim'}
        self.assertEqual((await self.call(request))['why'], 'gone')
        self.assertEqual(self.dropped(), ['host_inactive'])

    async def test_host_identity_lost(self):
        await self.gone('identity_ok', False)

    async def test_seat_disabled(self):
        await self.gone('seat_refusal', lambda: 'disabled')

    async def test_seat_disabled_for_an_old_client(self):
        await self.gone('seat_refusal', lambda: 'disabled', offset=0)

    async def test_seat_disabled_during_the_https_upload(self):
        def disable(*args):
            self.host.seat_refusal = lambda: 'disabled'
        self.http_request = disable
        await self.call(self.req())
        await self.downloads.direct.claims[self.card['id']]['task']
        self.assertEqual(self.dropped(), ['host_inactive'])

    async def test_file_changed_while_the_phone_reads(self):
        await self.ready()
        self.change_file()
        direct = self.downloads.direct
        self.assertEqual(await asyncio.gather(*(direct.authorize(self.challenge(index=i)) for i in range(4))), [False] * 4)
        self.assertEqual(self.dropped(), ['file_changed'])

    async def test_stopped_while_the_phone_reads(self):
        await self.ready()
        self.host.stopped = lambda: True
        self.assertFalse(await self.downloads.direct.authorize(self.challenge()))
        self.assertEqual(self.dropped(), ['stop_pressed'])

    async def test_ordinary_refusals_write_no_line(self):
        direct = self.downloads.direct
        self.assertEqual((await self.call(self.req(transfer='short')))['why'], 'shape')
        await self.call(self.req())
        self.assertEqual((await self.call(self.req(complete=True)))['why'], 'not_ready')
        await self.ready()
        self.assertEqual((await self.call(self.req(transfer='b' * 32)))['why'], 'claimed')
        self.assertFalse(await direct.authorize(self.challenge(index=-1)))
        self.assertFalse(await direct.authorize(self.challenge(offer='0' * 32)))
        self.assertTrue(await direct.authorize(self.challenge()))
        self.assertTrue((await self.call(self.req(complete=True)))['complete'])
        await asyncio.gather(*direct.cleanups)
        self.assertFalse(await direct.authorize(self.challenge()))
        self.assertEqual(self.dropped(), [])

    async def test_file_changed_before_the_first_read(self):
        with self.path.open('ab') as f:
            f.write(b'more')
        request = {k: v for k, v in self.req(offset=0).items() if k != 'claim'}
        self.assertFalse((await self.call(request))['ok'])
        self.assertEqual(self.dropped(), ['file_changed'])


if __name__ == '__main__':
    unittest.main()
