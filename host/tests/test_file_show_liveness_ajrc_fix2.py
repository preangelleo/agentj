"""st_AJrC fix2 (independent inspection FAIL → 0.31.4, Jarvis ruling 2026-12-09).

Inspector case (INSPECT-vr-file-show-ios-AJrC-1209-fix1, probe.py `Page.test_turn_completes_before_download_deadline`),
ported here: the turn ended normally (`Host.agent_turn_end()`) before the phone fetched an attached file. The Agent could
read `failure/not_downloaded`, but the owner's history kept only `attached_to_page` — the late notice was skipped because
the execution had ended. Now the owner gets exactly one plain, one-language line (the file stays on its page, a tap loads
it again); a file the phone fetched in time is never reported.

Ruled out of scope (WeChat gives no download receipt, an "unconfirmed download" notice would always fire): WeChat after the
turn ended stays Agent-only; the reply forward only returns the same send-status fields as `file show`.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import unittest
from unittest.mock import patch

from agentj import file_show, serve
import test_file_show_liveness_ajrc_fix1 as fix1   # the module, not its classes: their tests must not run twice here

DEADLINE = .3


def owner_lines(host, prefix='FILE_SHOW_RESULT: '):
    """What the owner's page history really holds (the real Host.agent_notice writes it)."""
    texts = [t['reply']['text'] for t in host.hist.turns.values()]
    return [json.loads(t.removeprefix(prefix)) for t in texts if t.startswith(prefix)]


class PageAfterTurn(unittest.IsolatedAsyncioTestCase):
    _F = fix1.Fix1
    asyncSetUp, start_socket, cli, submit, complete, phone_downloads = (
        _F.asyncSetUp, _F.start_socket, _F.cli, _F.submit, _F.complete, _F.phone_downloads)

    async def attach_then_end_turn(self):
        await self.start_socket()
        self.host.agent_notice = serve.Host.agent_notice.__get__(self.host)
        self.host.agent.halting = False
        self.host.emit = lambda *a, **kw: None
        self.host.push_notify = lambda *a, **kw: None
        call, cmd, queued = await self.submit('photo.png')
        self.complete(call, cmd, json.dumps(queued))
        await self.broker.drain()
        self.host.agent_turn_end()
        return queued

    async def test_turn_ended_before_download_deadline_tells_owner_once(self):
        with patch.object(file_show, 'RESULT_SECS', DEADLINE), patch.object(file_show, 'STATUS_WAIT', .15):
            queued = await self.attach_then_end_turn()
            await asyncio.sleep(DEADLINE + .25)
            code, result = await self.cli('status', queued['ticket'])
            await asyncio.sleep(DEADLINE + .25)              # nothing else follows later
        self.assertEqual(self.host.hist.get(self.page['id'])['end'], 'done')
        self.assertEqual((code, result['result'], result['why']), (1, 'failure', 'not_downloaded'))
        self.assertIn('没有取走', result['hint']); self.assertIn('did not fetch', result['hint'])   # the Agent: both halves
        owner = owner_lines(self.host)
        self.assertEqual([(x['result'], x.get('why')) for x in owner],
                         [('attached_to_page', None), ('failure', 'not_downloaded')])
        hint = owner[-1]['hint']
        self.assertIn('没有取走', hint); self.assertIn('还留在原对话里', hint)
        self.assertNotRegex(hint, r'[A-Za-z]{4,}', 'one language for the owner')
        self.assertNotIn('Agent', hint, 'the owner line speaks to the owner, not to the Agent')
        self.assertEqual(len(self.page['media']), 1, 'the attachment stays on its page')

    async def test_turn_ended_then_phone_fetches_in_time_reports_nothing(self):
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            queued = await self.attach_then_end_turn()
            await self.phone_downloads(self.page['media'][-1]['mid'])
            await asyncio.sleep(DEADLINE + .25)
        status = await self.broker.file_status({'ticket': queued['ticket']})
        self.assertEqual((status['result'], status['client_downloaded']), ('attached_to_page', True))
        self.assertEqual([x['result'] for x in owner_lines(self.host)], ['attached_to_page'])

    async def test_english_owner_gets_english_only(self):
        self.host.lang = 'en'
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            await self.attach_then_end_turn()
            await asyncio.sleep(DEADLINE + .25)
        hint = owner_lines(self.host)[-1]['hint']
        self.assertIn('still on that page', hint)
        self.assertNotRegex(hint, r'[一-鿿]')



# 评审纠正 (fix2 security review F1/F2): only a turn that ended normally speaks, never during a stop or after the turn was
# replaced; one file shown several times gives one line.
class PageAfterTurnGuards(unittest.IsolatedAsyncioTestCase):
    _F = fix1.Fix1
    asyncSetUp, queue, complete, owner = _F.asyncSetUp, _F.queue, _F.complete, _F.owner

    async def attached(self, times=1):
        tickets = []
        for _ in range(times):
            call, cmd, receipt = await self.queue('photo.png')
            self.complete(call, cmd, json.dumps(receipt))
            await self.broker.drain()
            tickets.append(receipt['ticket'])
        return tickets

    async def settle(self, tickets):
        await asyncio.sleep(DEADLINE + .25)
        for ticket in tickets:
            self.assertEqual((await self.broker.file_status({'ticket': ticket}))['why'], 'not_downloaded')
        return [x['result'] for x in self.owner()]

    async def test_same_file_shown_twice_gives_one_line(self):
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            tickets = await self.attached(times=2)
            self.host.peers.xfer.end_execution()
            seen = await self.settle(tickets)
        self.assertEqual(seen, ['attached_to_page', 'attached_to_page', 'failure'])

    async def test_no_line_during_emergency_stop(self):
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            tickets = await self.attached()
            self.host.peers.xfer.end_execution()
            self.host.estop = {**(self.host.estop or {}), 'on': True}
            seen = await self.settle(tickets)
        self.assertEqual(seen, ['attached_to_page'])

    async def test_no_line_when_the_turn_was_replaced_not_ended(self):
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            tickets = await self.attached()
            self.host.peers.xfer.begin_execution(self.host.agent.cur_send)   # a new execution, no normal turn end
            seen = await self.settle(tickets)
        self.assertEqual(seen, ['attached_to_page'])

class WeChatOutOfScope(unittest.IsolatedAsyncioTestCase):
    _W = fix1.WeChatFix1
    asyncSetUp, close_server, admit_file, deliver_file = _W.asyncSetUp, _W.close_server, _W.admit_file, _W.deliver_file
    receive_owner = _W._S.receive_owner

    # Ruling: no owner notice for an unconfirmed WeChat download after the turn ended; the Agent still reads it.
    async def test_wechat_after_turn_end_stays_agent_only(self):
        broker = self.host.peers.xfer.broker
        await self.receive_owner()
        self.host.agent_notice = lambda msg: (self.notices.append(msg), serve.Host.agent_notice(self.host, msg))[1]
        self.host.emit = lambda *a, **kw: None
        self.host.push_notify = lambda *a, **kw: None
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            accepted = await self.deliver_file(self.image)
            ticket = next(iter(broker.file_results))
            self.host.agent_turn_end()
            await asyncio.sleep(DEADLINE + .25)
            status = await broker.file_status({'ticket': ticket})
        self.assertEqual(accepted['result'], 'sent_to_wechat')
        self.assertEqual((status['result'], status['why'], status['platform_accepted']), ('failure', 'download_unconfirmed', True))
        self.assertEqual([x['result'] for x in owner_lines(self.host, 'FILE_SEND_RESULT: ')], ['sent_to_wechat'])

    async def test_forward_reply_media_returns_send_status(self):
        from agentj import media
        broker = self.host.peers.xfer.broker
        ref = media.Ref(str(self.image), str(self.image), True)
        rec, why = self.host.media.check(ref, owner=True, root=str(self.work), mask=False)
        self.assertIsNone(why)
        self.host.media._persist(rec)
        item = self.host.media.register(rec, self.page['id'])
        self.host.hist_update(self.page['id'], end='done', text='这里是附件。', media=([item], []))
        with patch.object(file_show, 'RESULT_SECS', DEADLINE):
            sent = await self.wc.forward(self.page['id'], self.phone.did)
            await asyncio.sleep(DEADLINE + .25)
        self.assertEqual(sent, {'ok': True, 'files': 1, 'result': 'sent_to_wechat',
                                'platform_accepted': True, 'client_downloaded': False})
        self.assertEqual((self.notices, broker.file_results), ([], {}), 'no owner notice, no download ticket')


if __name__ == '__main__':
    unittest.main()
