"""st_AJrC fix2 return 1 (independent inspection INSPECT-vr-ajrc-fix2r-1209 FAIL → 0.31.4).

Inspector cases (`/tmp/ajrc-inspection-boundaries.py`, check-036; Chromium replay, check-063), ported here:
- one page file shown twice (same media id), the first ticket timing out while the turn runs and the second after the turn
  ended normally: the owner heard it twice — expected once;
- a turn that ended `failed` still got the "normal turn end" line — expected none;
- the owner's line existed only as a FILE_SHOW_RESULT system row (filed under Background activity as raw JSON, the plain
  sentence buried in `hint`); the original conversation said nothing. Now the plain one-language sentence is appended to the
  original page itself (the page that still carries the attachment), once.

AJRC_HISTORY_OUT=<file>: `OriginalPage.test_line_lands_on_the_original_page` also writes the real host history there, which
web/test/ajrc_owner_line_webkit.mjs replays in WebKit.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import file_show, serve
import test_file_show_liveness_ajrc_fix1 as fix1   # the module, not its classes: their tests must not run twice here

DEADLINE = .3
ZH, EN = '没有取走刚才附在对话里的文件', 'did not fetch the file attached to the conversation'


class _Page:
    _F = fix1.Fix1
    asyncSetUp, queue, complete, phone_downloads = _F.asyncSetUp, _F.queue, _F.complete, _F.phone_downloads

    async def asyncTearDown(self):
        """The Host here is never stopped: its off-loop writers (background tasks, the receipts thread, host.log through
        diskq) can still be writing into the fixture folder when the body returns → ENOTEMPTY on <tmp>/s at cleanup (2 in 12
        on a developer Linux box). Settle them first, as test_p0378_compact_stall.settle_host / SettledTmp do."""
        from agentj import diskq
        for _ in range(8):
            tasks = [t for t in self.host.__dict__.get('_bg_tasks', ()) if not t.done()]
            if not tasks:
                break
            await asyncio.wait(tasks, timeout=30)
        if (receipts := getattr(self.host, 'receipts', None)) is not None:
            await asyncio.to_thread(receipts.flush)
        self.assertTrue(await asyncio.to_thread(diskq.flush, 30), 'diskq still had queued writes after 30 s')

    def real_history(self):
        self.host.agent_notice = serve.Host.agent_notice.__get__(self.host)
        self.host.agent.halting = False
        self.host.emit = lambda *a, **kw: None
        self.host.push_notify = lambda *a, **kw: None
        self.host._post = lambda *a, **kw: None

    async def attach(self):
        call, cmd, queued = await self.queue('photo.png')
        self.complete(call, cmd, json.dumps(queued))
        await self.broker.drain()
        result = await self.broker.file_status({'ticket': queued['ticket']})
        self.assertEqual(result['result'], 'attached_to_page')
        return queued['ticket'], result['mid'], self.broker.file_results[queued['ticket']]['download_watch']

    def rows(self):
        """System rows that report this file as not downloaded (what the inspector counted)."""
        out = []
        for t in self.host.hist.turns.values():
            text = t['reply']['text']
            if text.startswith('FILE_SHOW_RESULT: ') and json.loads(text.split(': ', 1)[1]).get('why') == 'not_downloaded':
                out.append(text)
        return out

    def page_lines(self):
        text = self.host.hist.get(self.page['id'])['reply']['text']
        return text.count(ZH) + text.count(EN)


class Boundary(_Page, unittest.IsolatedAsyncioTestCase):
    # ---- inspector boundaries (check-036) -------------------------------------------------------------------------------
    async def test_same_attachment_across_turn_end_notifies_once(self):
        self.real_history()
        with patch.object(file_show, 'RESULT_SECS', .25):
            _, first_mid, first_watch = await self.attach()
        with patch.object(file_show, 'RESULT_SECS', .7):
            _, second_mid, second_watch = await self.attach()
            self.assertEqual(first_mid, second_mid)
            await first_watch                                   # timed out while the turn still ran: told once
            self.assertFalse(second_watch.done())
            self.assertEqual(len(self.rows()), 1)
            self.host.agent_turn_end()
            await second_watch
        self.assertEqual(self.host.hist.get(self.page['id'])['end'], 'done')
        self.assertEqual((len(self.rows()), self.page_lines()), (1, 0), 'one file, one notice')

    async def test_failed_turn_does_not_get_normal_end_notice(self):
        self.real_history()
        with patch.object(file_show, 'RESULT_SECS', .18):
            _, _, watch = await self.attach()
            self.host.cur_failed = True
            self.host.agent_turn_end()
            self.assertEqual(self.host.hist.get(self.page['id'])['end'], 'failed')
            await watch
        self.assertEqual((len(self.rows()), self.page_lines()), (0, 0))

    async def test_stopped_turn_does_not_get_normal_end_notice(self):
        self.real_history()
        with patch.object(file_show, 'RESULT_SECS', .18):
            _, _, watch = await self.attach()
            self.host.agent.halting = True
            self.host.agent_turn_end()
            self.assertEqual(self.host.hist.get(self.page['id'])['end'], 'stopped')
            await watch
        self.assertEqual((len(self.rows()), self.page_lines()), (0, 0))

    # 评审纠正 (fix2r1 security review L1): a reply past PART_MAX continues on new parts and the turn's `end` lands on the
    # last part only; the check and the line must follow the whole page, not the part the file was attached on.
    async def test_failed_turn_whose_reply_overflowed_stays_silent(self):
        from agentj.history import PART_MAX
        self.real_history()
        with patch.object(file_show, 'RESULT_SECS', .3):
            _, _, watch = await self.attach()
            changed = self.host.hist_update(self.host.cur_turn, append='x' * (PART_MAX + 10))
            self.host.cur_turn = changed[-1]['id']                     # as Host.agent_text follows the parts
            self.assertGreater(len(changed), 1)
            self.host.cur_failed = True
            self.host.agent_turn_end()
            await watch
        parts = [self.host.hist.get(t['id']) for t in changed]
        self.assertEqual([t['end'] for t in parts][-1], 'failed')
        self.assertEqual((len(self.rows()), sum(t['reply']['text'].count(ZH) for t in parts)), (0, 0))

    async def test_overflowed_reply_gets_the_line_at_its_end(self):
        from agentj.history import PART_MAX
        self.real_history()
        with patch.object(file_show, 'RESULT_SECS', .3):
            _, _, watch = await self.attach()
            changed = self.host.hist_update(self.host.cur_turn, append='x' * (PART_MAX + 10))
            self.host.cur_turn = changed[-1]['id']
            self.host.agent_turn_end()
            await watch
        parts = [self.host.hist.get(t['id']) for t in changed]
        self.assertEqual([t['reply']['text'].count(ZH) for t in parts], [0] * (len(parts) - 1) + [1])


class OriginalPage(_Page, unittest.IsolatedAsyncioTestCase):
    # ---- inspector Chromium replay (check-063): the plain line belongs to the original conversation ----------------------
    async def test_line_lands_on_the_original_page(self):
        self.real_history()
        with patch.object(file_show, 'RESULT_SECS', .18):
            ticket, mid, watch = await self.attach()
            self.host.agent_turn_end()
            await watch
            if out := os.environ.get('AJRC_HISTORY_OUT'):      # before any assertion: the replay judges the page itself
                Path(out).write_text(json.dumps(list(self.host.hist.turns.values()), ensure_ascii=False))
            page = self.host.hist.get(self.page['id'])
            text = page['reply']['text']
            self.assertEqual(page['end'], 'done')
            self.assertEqual(self.page_lines(), 1)
            line = text.rsplit('\n\n', 1)[-1]
            self.assertTrue(line.startswith('手机 ') and line.endswith('就能重新加载。'), line)
            self.assertNotRegex(line, r'[A-Za-z]{4,}', 'one language')
            self.assertNotIn('FILE_SHOW_RESULT', text)
            self.assertNotIn('{', line)
            self.assertEqual([m['mid'] for m in page['media']], [mid], 'the attachment stays on that page')
            self.assertEqual(len(self.rows()), 1, 'the system row stays the one record')
            for _ in range(3):
                await self.broker.file_status({'ticket': ticket})
            await self.phone_downloads(mid)                     # fetched late: status flips, nothing more is said
            status = await self.broker.file_status({'ticket': ticket})
            await asyncio.sleep(.25)
        self.assertEqual((status['result'], status['client_downloaded']), ('attached_to_page', True))
        self.assertEqual((self.page_lines(), len(self.rows())), (1, 1))

    async def test_english_owner_line_on_the_original_page(self):
        self.real_history()
        self.host.lang = 'en'
        with patch.object(file_show, 'RESULT_SECS', .18):
            _, _, watch = await self.attach()
            self.host.agent_turn_end()
            await watch
        line = self.host.hist.get(self.page['id'])['reply']['text'].rsplit('\n\n', 1)[-1]
        self.assertTrue(line.startswith('The phone ' + EN), line)
        self.assertNotRegex(line, r'[一-鿿]')


if __name__ == '__main__':
    unittest.main()
