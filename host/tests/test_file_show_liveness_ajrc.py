"""st_AJrC (0.31.2 → 0.31.4): `agentj file show` printed `queued` and the Agent never heard the outcome.

The final FILE_SHOW_RESULT only went to the phone as raw JSON, and an issued ticket whose native call was never reported
stayed queued forever. Now: content refusals (over the size cap, wrong type) fail the command itself; every issued ticket
ends exactly once (attach / failure / not_confirmed watchdog); `agentj file status TICKET` reads that result; owner
notices carry one plain sentence and still parse as one JSON line after the phone's language pick.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agentj import file_show, media, owner_broker, provenance, shared_risk
from agentj.peer_service import PeerService
from agentj.text import one
from test_inline_media_stream import PNG
from test_l1 import _host, _state

CMD = 'agentj file show {} --json'


class Liveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'work'
        self.root.mkdir()
        (self.root / 'photo.png').write_bytes(PNG)
        (self.root / 'poster.png').write_bytes(PNG + b'\0' * 4096)
        (self.root / 'fake.png').write_bytes(b'not a picture at all')
        st = _state(temp.name)
        st.set_agent_config('codex', str(self.root), fence=False, record_root=False)
        self.host = _host(st, [])
        # A root recorded by an earlier module in the shared fake HOME must not become this host's project.
        self.host.agent_cfg = {**(self.host.agent_cfg or {}), 'dir': str(self.root)}
        self.host.lang = 'zh'
        self.addCleanup(self.host.stopping.set)
        self.page = self.host.hist_add({'k': 'you'}, '', 'open')
        self.host.cur_turn = self.page['id']
        self.host.peers = PeerService(self.host)
        send = NS(turn=self.page['id'], source=provenance.phone())
        proc = NS(pid=1000, returncode=None)
        self.host.agent = NS(kind='codex', cfg={'dir': str(self.root)}, tid='thread', turn_id='turn',
                             proc=proc, turn_proc=proc, host=self.host, cur_send=send)
        self.host.peers.xfer.begin_execution(send)
        self.broker = self.host.peers.xfer.broker
        self.guard = shared_risk.NativePathGuard(self.host.agent)
        self.notices = []
        self.host.agent_notice = self.notices.append
        self.n = 0

    async def queue(self, name):
        """One admitted native call for `name` → the socket receipt the CLI would print."""
        self.n += 1
        call, cmd = f'exec-{self.n}', CMD.format(name)
        event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': cmd},
                 'session_id': 'thread', 'turn_id': 'turn', 'tool_use_id': call, 'cwd': str(self.root),
                 '_agentj_path_authenticated': True}
        await self.guard.hook_event(event)
        self.broker.observe_shell_start(call, ('thread', 'turn'), (cmd, str(self.root)))
        receipt = await self.broker.file_receipt(file_show.request(name, cwd=str(self.root)))
        return call, cmd, receipt

    def complete(self, call, cmd, output, success=True):
        self.broker.complete(call, success, output, native=('thread', 'turn'), native_shell=(cmd, str(self.root)))

    def final(self):
        """The owner's notice, after the phone's one-language pick, is still one FILE_SHOW_RESULT JSON line."""
        text = one(self.host.lang, self.notices[-1])
        self.assertTrue(text.startswith('FILE_SHOW_RESULT: '), text)
        return json.loads(text.removeprefix('FILE_SHOW_RESULT: '))

    async def test_queued_points_to_status_and_success_is_readable(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.assertEqual(receipt['result'], 'queued')
        self.assertEqual(receipt['next'], f"agentj file status {receipt['ticket']} --json")
        self.complete(call, cmd, json.dumps(receipt))
        await self.broker.drain()
        self.assertEqual(self.final()['result'], 'attached_to_page')
        status = await self.broker.file_status({'t': 'file_status', 'ticket': receipt['ticket']})
        self.assertEqual(status['result'], 'attached_to_page')
        self.assertEqual(status['ticket'], receipt['ticket'])
        self.assertEqual(len(self.page['media']), 1)

    async def test_over_cap_picture_fails_the_command_itself_with_a_sentence(self):
        with mock.patch.dict(media.CAPS, {'image': len(PNG) + 1}):
            call, cmd, receipt = await self.queue('poster.png')
            self.assertEqual(receipt['result'], 'failure')
            self.assertEqual(receipt['why'], 'too_big')
            self.assertEqual(receipt['max_bytes'], len(PNG) + 1)
            self.assertIn('上限', receipt['hint']); self.assertIn('limit', receipt['hint'])
            self.assertNotIn('queued', json.dumps(receipt))
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            self.assertEqual(self.notices, [])                       # nothing was issued, nothing pending
            # The refused admission is consumed: a compressed retry is not "ambiguous".
            call2, cmd2, again = await self.queue('photo.png')
            self.assertEqual(again['result'], 'queued')
        self.assertFalse(self.page.get('media'))

    async def test_mismatched_type_fails_the_command_itself(self):
        _call, _cmd, receipt = await self.queue('fake.png')
        self.assertEqual((receipt['result'], receipt['why']), ('failure', 'type'))
        self.assertTrue(receipt['hint'])

    async def test_never_reported_call_ends_not_confirmed_for_owner_and_agent(self):
        with mock.patch.object(file_show, 'RESULT_SECS', 0.05):
            _call, _cmd, receipt = await self.queue('photo.png')
            self.assertEqual(receipt['result'], 'queued')
            status = await self.broker.file_status({'t': 'file_status', 'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['why']), ('failure', 'not_confirmed'))
        self.assertIn('没有附上', status['hint']); self.assertIn('nothing was attached', status['hint'])
        result = self.final()
        self.assertEqual((result['result'], result['why']), ('failure', 'not_confirmed'))
        self.assertIn('没有附上', result['hint']); self.assertNotIn('nothing was attached', result['hint'])
        self.assertFalse(self.page.get('media'))
        self.assertEqual(len(self.notices), 1)

    async def test_late_completion_after_watchdog_never_attaches_or_repeats(self):
        with mock.patch.object(file_show, 'RESULT_SECS', 0.05):
            call, cmd, receipt = await self.queue('photo.png')
            await asyncio.sleep(0.15)
        self.complete(call, cmd, json.dumps(receipt))
        await self.broker.drain()
        self.assertFalse(self.page.get('media'))
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.final()['why'], 'not_confirmed')

    async def test_completed_ticket_is_not_hit_by_the_watchdog(self):
        with mock.patch.object(file_show, 'RESULT_SECS', 0.05):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            await asyncio.sleep(0.15)
        # fix1: no phone fetched it in this fixture, so the download deadline follows — never the not_confirmed watchdog.
        whys = [json.loads(one('zh', n).removeprefix('FILE_SHOW_RESULT: ')).get('why') for n in self.notices]
        self.assertEqual(json.loads(self.notices[0].removeprefix('FILE_SHOW_RESULT: '))['result'], 'attached_to_page')
        self.assertEqual(whys, [None, 'not_downloaded'])

    async def test_failed_native_call_settles_with_one_owner_notice(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.complete(call, cmd, json.dumps(receipt), success=False)
        await self.broker.drain()
        status = await self.broker.file_status({'t': 'file_status', 'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['why']), ('failure', 'native_failed'))
        self.assertTrue(status['hint'])
        # fix1 (inspection): the owner hears the failure too, in one language, while the execution is live.
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.final()['why'], 'native_failed'); self.assertTrue(self.final()['hint'])
        self.assertFalse(self.page.get('media'))

    async def test_output_without_the_ticket_tells_the_owner(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.complete(call, cmd, 'queued: (output lost)')
        await self.broker.drain()
        self.assertEqual(self.final()['why'], 'native_failed')
        self.assertFalse(self.page.get('media'))

    async def test_attach_crash_still_ends_the_ticket(self):
        call, cmd, receipt = await self.queue('photo.png')
        with mock.patch.object(file_show, 'attach', side_effect=RuntimeError('synthetic')):
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
        self.assertEqual(self.final()['why'], 'failed')

    async def test_unknown_or_malformed_ticket(self):
        for ticket in ('0' * 32, 'x', None, 7):
            status = await self.broker.file_status({'t': 'file_status', 'ticket': ticket})
            self.assertEqual((status['result'], status['why']), ('failure', 'unknown_ticket'))
            self.assertTrue(status['hint'])

    async def test_status_waits_for_a_pending_result(self):
        call, cmd, receipt = await self.queue('photo.png')
        waiting = asyncio.create_task(self.broker.file_status({'t': 'file_status', 'ticket': receipt['ticket']}))
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done())
        self.complete(call, cmd, json.dumps(receipt))
        await self.broker.drain()
        self.assertEqual((await asyncio.wait_for(waiting, 2))['result'], 'attached_to_page')

    # 评审纠正 (security review F1): an execution that already ended never posts into a later page; status still reads it.
    async def test_watchdog_after_execution_ended_posts_no_notice(self):
        with mock.patch.object(file_show, 'RESULT_SECS', 0.05):
            _call, _cmd, receipt = await self.queue('photo.png')
            self.host.peers.xfer.end_execution()
            status = await self.broker.file_status({'t': 'file_status', 'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['why']), ('failure', 'not_confirmed'))
        self.assertTrue(status['hint'])
        self.assertEqual(self.notices, [])

    async def test_output_mismatch_after_execution_ended_posts_no_notice(self):
        call, cmd, receipt = await self.queue('photo.png')
        self.host.peers.xfer.end_execution()
        self.complete(call, cmd, 'queued: (output lost)')
        await self.broker.drain()
        status = await self.broker.file_status({'t': 'file_status', 'ticket': receipt['ticket']})
        self.assertEqual((status['result'], status['why']), ('failure', 'native_failed'))
        self.assertEqual(self.notices, [])
        self.assertFalse(self.page.get('media'))

    # 评审纠正 (security review F2): a WeChat send result keeps its own channel hint through `file status`.
    async def test_wechat_result_keeps_its_own_hint(self):
        done = asyncio.Event(); done.set()
        wechat_hint = file_show.SEND_FAILURE_HINTS['send_failed']
        self.broker.file_results['a' * 32] = {
            'wechat': True, 'done': done, 'until': 1e12,
            'result': {'result': 'failure', 'why': 'send_failed', 'client_downloaded': False, 'hint': wechat_hint}}
        self.broker.file_results['b' * 32] = {
            'wechat': True, 'done': done, 'until': 1e12,
            'result': {'result': 'failure', 'why': 'too_big', 'client_downloaded': False, 'hint': 'WeChat limit 25 MiB'}}
        self.assertEqual((await self.broker.file_status({'ticket': 'a' * 32}))['hint'], wechat_hint)
        self.assertEqual((await self.broker.file_status({'ticket': 'b' * 32}))['hint'], 'WeChat limit 25 MiB')

    def test_status_is_not_an_admitted_file_command(self):
        # Read-only: the broker never parses it as a file call, so it needs no native admission.
        self.assertIsNone(owner_broker.parse('Bash', {'command': 'agentj file status ' + '0' * 32 + ' --json'}, '/'))

    def test_every_failure_reason_has_both_languages(self):
        for why, (zh, en) in file_show.PAGE_FAILURES.items():
            self.assertRegex(zh, r'[一-鿿]', why); self.assertNotRegex(en, r'[一-鿿]', why)
            self.assertNotIn(' / ', zh + en, why)   # the notice's language pick splits on " / "
            hinted = file_show.human('en', {'result': 'failure', 'why': why, 'max_bytes': 10 * media.MIB, 'bytes': 11 * media.MIB})
            self.assertNotIn('{', hinted['hint'], why)


if __name__ == '__main__':
    unittest.main()
