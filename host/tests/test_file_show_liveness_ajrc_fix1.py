"""st_AJrC fix1 (independent inspection FAIL → 0.31.4): a file push that the phone never downloads must not stay a success.

Inspector cases (INSPECT-vr-file-show-ios-AJrC-1209, host_probe.py / wechat_probe.py), ported here:
- attached to the page but the phone never fetched it → owner and Agent still saw only `attached_to_page`;
- attach started and never finished → still `queued` after the 30-s watchdog, no owner notice;
- native call reported failure → the Agent got `failure/native_failed`, the owner got nothing;
- WeChat accepted the file, no download receipt exists → both only saw `sent_to_wechat`.
Every case now ends in a `failure` with a plain-language `hint` for the Agent (`agentj file status`) and, while the
original execution is still live, a one-language FILE_SHOW_RESULT / FILE_SEND_RESULT line for the owner.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from agentj import file_show
import test_file_show_liveness_ajrc as liveness   # modules, not classes: their own tests must not run twice here
import test_p0322_wechat_send as wechat_send

CMD = liveness.CMD


class Fix1(unittest.IsolatedAsyncioTestCase):
    _L = liveness.Liveness
    asyncSetUp, queue, complete, final = _L.asyncSetUp, _L.queue, _L.complete, _L.final

    # ---- inspector host_probe.py, real CLI over the host socket --------------------------------------------------------
    async def start_socket(self):
        self.sock = self.root.parent / 'inspect.sock'
        server = await asyncio.start_unix_server(self.host.elevate.on_client, path=str(self.sock))
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        self.host._post = lambda *a, **kw: None

    async def cli(self, *args):
        env = {**os.environ, 'AGENTJ_ELEVATE_SOCK': str(self.sock), 'AGENTJ_STATE_DIR': str(self.host.st.root),
               'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
        p = await asyncio.create_subprocess_exec(sys.executable, '-m', 'agentj.cli', 'file', *args, '--json',
                cwd=self.root, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(p.communicate(), 10)
        if not out:
            raise AssertionError(f'CLI exit {p.returncode}, stderr {err.decode()}')
        return p.returncode, json.loads(out)

    async def submit(self, name):
        call, cmd = 'inspection-' + name, CMD.format(name)
        event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': cmd},
                 'session_id': 'thread', 'turn_id': 'turn', 'tool_use_id': call, 'cwd': str(self.root),
                 '_agentj_path_authenticated': True}
        await self.guard.hook_event(event)
        self.broker.observe_shell_start(call, ('thread', 'turn'), (cmd, str(self.root)))
        code, receipt = await self.cli('show', name)
        self.assertEqual((code, receipt['result']), (0, 'queued'))
        return call, cmd, receipt

    def owner(self):
        return [json.loads(x.split(': ', 1)[1]) for x in self.notices]

    async def test_no_phone_download(self):
        await self.start_socket()
        with patch.object(file_show, 'RESULT_SECS', 0.25):
            call, cmd, receipt = await self.submit('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            await asyncio.sleep(0.7)
            code, result = await self.cli('status', receipt['ticket'])
        self.assertEqual((code, result['result'], result['why']), (1, 'failure', 'not_downloaded'))
        self.assertFalse(result['client_downloaded'])
        self.assertIn('没有取走', result['hint']); self.assertIn('did not fetch', result['hint'])
        failed = [x for x in self.owner() if x['result'] == 'failure']
        self.assertEqual(len(failed), 1)
        self.assertIn('没有取走', failed[0]['hint']); self.assertNotIn('did not fetch', failed[0]['hint'])
        self.assertEqual(len(self.page['media']), 1, 'the attachment stays on the page; only the receipt changes')

    async def test_attach_started_but_never_finishes(self):
        await self.start_socket()
        async def stuck(*args):
            await asyncio.Event().wait()
        with patch.object(file_show, 'RESULT_SECS', 0.3):
            call, cmd, receipt = await self.submit('photo.png')
            with patch.object(file_show, 'STATUS_WAIT', 0.15), patch.object(file_show, 'attach', side_effect=stuck):
                self.complete(call, cmd, json.dumps(receipt))
                jobs = list(self.broker.jobs)
                self.assertTrue(jobs)
                row = self.broker.file_results[receipt['ticket']]
                drainer = asyncio.create_task(self.broker.drain())   # the turn end is already waiting on the attach
                await asyncio.sleep(0.6)
                code, result = await self.cli('status', receipt['ticket'])
        self.assertEqual((code, result['result'], result['why']), (1, 'failure', 'attach_stuck'))
        self.assertTrue(result['hint'])
        self.assertTrue(row['done'].is_set())
        self.assertTrue(all(t.done() for t in jobs), 'the stuck attach is cancelled, it can never attach later')
        await asyncio.wait_for(drainer, 2)   # the cancelled attach does not cancel the turn that drains it
        self.assertEqual([x['why'] for x in self.owner()], ['attach_stuck'])
        self.assertTrue(self.owner()[0]['hint'])
        self.assertFalse(self.page.get('media'))

    async def test_native_failure_notice(self):
        await self.start_socket()
        call, cmd, receipt = await self.submit('photo.png')
        self.complete(call, cmd, json.dumps(receipt), success=False)
        await self.broker.drain()
        code, result = await self.cli('status', receipt['ticket'])
        self.assertEqual((code, result['result'], result['why']), (1, 'failure', 'native_failed'))
        self.assertTrue(result['hint'])
        self.assertEqual([x['why'] for x in self.owner()], ['native_failed'])
        self.assertTrue(self.owner()[0]['hint'])

    # ---- the phone's real download path: serve._media_window → broker.media_delivered ---------------------------------
    async def phone_downloads(self, mid):
        sent = []
        session = NS(cid='phone-1', state='ready', pub='pk', device='d1')
        self.host.sessions = {'phone-1': session}
        async def send_app(_s, msg):
            sent.append(msg)
            return True
        o = 0
        with patch.object(self.host, 'send_app', send_app), patch.object(self.host.st, 'is_allowed', return_value=True), \
                patch('agentj.serve.media_mod.FPS', 10 ** 6):
            while not (sent and sent[-1].get('last')):
                await self.host._media_window(session, mid, o)
                o = sent[-1]['o'] + len(__import__('base64').urlsafe_b64decode(sent[-1]['d'] + '=='))
        return sent

    async def test_phone_download_confirms_and_no_failure_follows(self):
        with patch.object(file_show, 'RESULT_SECS', 0.2):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            first = await self.broker.file_status({'ticket': receipt['ticket']})
            self.assertEqual((first['result'], first['client_downloaded'], first['download']), ('attached_to_page', False, 'waiting'))
            self.assertEqual(first['next'], f"agentj file status {receipt['ticket']} --json")
            waiting = asyncio.create_task(self.broker.file_status({'ticket': receipt['ticket']}))
            await asyncio.sleep(0.05)
            self.assertFalse(waiting.done(), 'a second status call waits for the phone')
            await self.phone_downloads(self.page['media'][-1]['mid'])
            second = await asyncio.wait_for(waiting, 2)
            await asyncio.sleep(0.4)
        self.assertEqual((second['result'], second['client_downloaded']), ('attached_to_page', True))
        self.assertNotIn('next', second); self.assertNotIn('download', second)
        self.assertEqual([x['result'] for x in self.owner()], ['attached_to_page'])
        third = await self.broker.file_status({'ticket': receipt['ticket']})
        self.assertTrue(third['client_downloaded'])

    async def test_late_download_after_timeout_updates_the_status(self):
        with patch.object(file_show, 'RESULT_SECS', 0.1):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            await asyncio.sleep(0.3)
        self.assertEqual((await self.broker.file_status({'ticket': receipt['ticket']}))['why'], 'not_downloaded')
        await self.phone_downloads(self.page['media'][-1]['mid'])
        status = await self.broker.file_status({'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['client_downloaded']), ('attached_to_page', True))
        self.assertEqual([x['result'] for x in self.owner()], ['attached_to_page', 'failure'])

    # 评审纠正 (fix1 security review L3): one media id keeps a bounded list of waiting tickets.
    async def test_waiting_tickets_per_media_id_are_bounded(self):
        for _ in range(20):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
        (mid, tickets), = self.broker.downloads.items()
        self.assertEqual(len(tickets), 16)
        self.assertEqual(tickets[-1], receipt['ticket'])

    async def test_already_delivered_file_counts_as_downloaded(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.complete(call, cmd, json.dumps(receipt))
        await self.broker.drain()
        await self.phone_downloads(self.page['media'][-1]['mid'])
        call, cmd, again = await self.queue('photo.png')      # same file, same page → same media id
        self.complete(call, cmd, json.dumps(again))
        await self.broker.drain()
        status = await self.broker.file_status({'ticket': again['ticket']})
        self.assertEqual((status['result'], status['client_downloaded']), ('attached_to_page', True))

    # st_AJrC fix2 (Jarvis ruling 12-09, overrides fix1's F1 pin for this one case): the turn ended before the phone fetched
    # the file — the attachment stays on its page, so the owner still hears it once, in one language.
    async def test_download_timeout_after_execution_ended_tells_owner_once(self):
        with patch.object(file_show, 'RESULT_SECS', 0.1):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            self.host.peers.xfer.end_execution()
            await asyncio.sleep(0.3)
        status = await self.broker.file_status({'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['why']), ('failure', 'not_downloaded'))
        self.assertEqual([(x['result'], x.get('why')) for x in self.owner()],
                         [('attached_to_page', None), ('failure', 'not_downloaded')])
        self.assertIn('还留在原对话里', self.owner()[-1]['hint']); self.assertNotIn('did not fetch', self.owner()[-1]['hint'])

    async def test_native_failure_after_execution_ended_posts_no_notice(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.host.peers.xfer.end_execution()
        self.complete(call, cmd, json.dumps(receipt), success=False)
        await self.broker.drain()
        self.assertEqual((await self.broker.file_status({'ticket': receipt['ticket']}))['why'], 'native_failed')
        self.assertEqual(self.notices, [])

    # 评审纠正 (fix1 security review L1): a failed completion for a different command under this call id stays silent.
    async def test_failed_completion_of_another_command_posts_no_notice(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.broker.complete(call, False, json.dumps(receipt), native=('thread', 'turn'),
                             native_shell=(CMD.format('other.png'), str(self.root)))
        await self.broker.drain()
        self.assertEqual((await self.broker.file_status({'ticket': receipt['ticket']}))['why'], 'native_failed')
        self.assertEqual(self.notices, [])

    # 评审纠正 (fix1 security review, F1 gap): a stuck attach of an execution that already ended posts nothing.
    async def test_attach_stuck_after_execution_ended_posts_no_notice(self):
        async def stuck(*args):
            await asyncio.Event().wait()
        with patch.object(file_show, 'RESULT_SECS', 0.1), patch.object(file_show, 'attach', side_effect=stuck):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            self.host.peers.xfer.end_execution()
            await asyncio.sleep(0.3)
            status = await self.broker.file_status({'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['why']), ('failure', 'attach_stuck'))
        self.assertEqual(self.notices, [])
        self.assertFalse(self.page.get('media'))

    def test_new_reasons_have_both_languages(self):
        for why in ('not_downloaded', 'attach_stuck'):
            zh, en = file_show.PAGE_FAILURES[why]
            self.assertRegex(zh, r'[一-鿿]'); self.assertNotRegex(en, r'[一-鿿]')
        for why in ('download_unconfirmed', 'send_timeout'):
            zh, en = file_show.SEND_FAILURE_HINTS[why].split(' / ')
            self.assertRegex(zh, r'[一-鿿]'); self.assertNotRegex(en, r'[一-鿿]')


class WeChatFix1(unittest.IsolatedAsyncioTestCase):
    _S = wechat_send.Send
    asyncSetUp, close_server, admit_file, deliver_file = _S.asyncSetUp, _S.close_server, _S.admit_file, _S.deliver_file

    # inspector wechat_probe.py
    async def test_wechat_platform_accepts_but_client_never_downloads(self):
        broker = self.host.peers.xfer.broker
        with patch.object(file_show, 'RESULT_SECS', .3):
            receipt = await self.deliver_file(self.image)
            ticket = next(iter(broker.file_results))
            await asyncio.sleep(.7)
            status = await broker.file_status({'ticket': ticket})
        self.assertEqual(receipt['result'], 'sent_to_wechat')
        self.assertEqual(len(self.received), 1)
        self.assertEqual((status['result'], status['why']), ('failure', 'download_unconfirmed'))
        self.assertTrue(status['platform_accepted']); self.assertFalse(status['client_downloaded'])
        self.assertTrue(status['hint'])
        owner = [json.loads(x.removeprefix('FILE_SEND_RESULT: ')) for x in self.notices]
        self.assertEqual([x['result'] for x in owner], ['sent_to_wechat', 'failure'])
        self.assertTrue(owner[-1]['hint'])
        # The WeChat reply bookkeeping still records the platform acceptance (the file did go out).
        self.assertEqual(len(self.received), 1, 'no automatic resend')

    # 评审纠正 (fix1 security review, F1 gap): an execution that already ended hears neither timeout.
    async def test_wechat_download_unconfirmed_after_execution_ended_posts_no_notice(self):
        broker = self.host.peers.xfer.broker
        with patch.object(file_show, 'RESULT_SECS', .2):
            receipt = await self.deliver_file(self.image)
            ticket = next(iter(broker.file_results))
            self.host.peers.xfer.end_execution()
            await asyncio.sleep(.5)
            status = await broker.file_status({'ticket': ticket})
        self.assertEqual((receipt['result'], status['why']), ('sent_to_wechat', 'download_unconfirmed'))
        self.assertEqual([json.loads(x.removeprefix('FILE_SEND_RESULT: '))['result'] for x in self.notices], ['sent_to_wechat'])

    async def test_wechat_send_stuck_after_execution_ended_posts_no_notice_and_never_sends(self):
        broker = self.host.peers.xfer.broker
        release = asyncio.Event()
        real = file_show.attach
        async def slow(*a):
            await release.wait()
            return await real(*a)
        with patch.object(file_show, 'RESULT_SECS', .1), patch.object(file_show, 'attach', side_effect=slow):
            _answer, _b, native, inp = await self.admit_file(self.image)
            receipt = await broker.file_receipt(file_show.request(str(self.image), cwd=str(self.work), delivery='wechat'))
            broker.complete('file-send-call', True, receipt, 'Bash', inp, str(self.work), native=native)
            self.host.peers.xfer.end_execution()
            await asyncio.sleep(.6)
            status = await broker.file_status({'ticket': receipt['ticket']})
            release.set()
            await asyncio.wait_for(broker.drain(), 8)
        self.assertEqual((status['why'], status['delivery_unknown']), ('send_timeout', True))
        self.assertEqual(self.notices, [])
        self.assertEqual(self.received, [], 'an ended execution never sends afterwards')

    async def test_wechat_send_stuck_ends_as_delivery_unknown_then_reads_the_late_result(self):
        broker = self.host.peers.xfer.broker
        release = asyncio.Event()
        real = file_show.attach
        async def slow(*a):
            await release.wait()
            return await real(*a)
        with patch.object(file_show, 'RESULT_SECS', .1), patch.object(file_show, 'attach', side_effect=slow):
            answer, _b, native, inp = await self.admit_file(self.image)
            receipt = await broker.file_receipt(file_show.request(str(self.image), cwd=str(self.work), delivery='wechat'))
            self.assertEqual(receipt['result'], 'queued')
            broker.complete('file-send-call', True, receipt, 'Bash', inp, str(self.work), native=native)
            await asyncio.sleep(.6)
            status = await broker.file_status({'ticket': receipt['ticket']})
            self.assertEqual((status['result'], status['why'], status['delivery_unknown']), ('failure', 'send_timeout', True))
            self.assertTrue(status['hint'])
            release.set()
            await asyncio.wait_for(broker.drain(), 8)
            late = await broker.file_status({'ticket': receipt['ticket']})
        self.assertEqual(late['result'], 'sent_to_wechat')
        owner = [json.loads(x.removeprefix('FILE_SEND_RESULT: ')) for x in self.notices]
        self.assertEqual([x.get('why') for x in owner], ['send_timeout'])


if __name__ == '__main__':
    unittest.main()
