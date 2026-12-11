"""R-0105 (chairman 12-11 12:2x 「为什么又让我自己输入，而不是给我三个按钮」): the Agent's one-tap answers `[选项](reply:选项)`
outside the Web App.

- Telegram (the enrolled owner's private chat): the reply carries an inline keyboard, one button per choice. A button's
  callback_data is only a short random id the host made and kept (≤ 64 bytes), never the words. A tap from the owner's own
  private chat on the very message the host sent becomes exactly the message the owner would have typed there (same
  `_accept` call: device, name, source kind, provenance, text). Another chat / a group / a forged, overlong, reused or
  expired id / another message → nothing reaches the Agent; the owner's own stale tap is told it expired.
- The words of a button are an ordinary owner message: 「批准」 stays a message, a /command never becomes a button.
- WeChat / mail: a numbered list at the end; the owner's next bare number on that channel, while the latest list is
  unexpired, is those words (same entry, same source). Otherwise a number is just a number.
Never a real bot, mailbox or WeChat account.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import pathlib
import re
import sys
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import provenance  # noqa: E402

import test_p118_telegram as tgfix  # noqa: E402
from test_p562_owner_channels import _WeChat  # noqa: E402
from test_p170_mail import BOSS, _Base as _MailBase  # noqa: E402
from mailfake import mail as _letter  # noqa: E402

OWNER = tgfix.OWNER
THREE = '先做哪家？[先做 A 店](reply:先做 A 店) [先做 B 店](reply:先做 B 店) [都先不做](reply:都先不做)'
SAYS = ['先做 A 店', '先做 B 店', '都先不做']


def tap(data, mid, uid=OWNER, cid=OWNER, ctype='private', update_id=500, **extra):
    return {'update_id': update_id, 'callback_query': {
        'id': 'cq%d' % update_id, 'from': {'id': uid, 'is_bot': False}, 'data': data, 'chat_instance': 'x',
        'message': {'message_id': mid, 'date': int(time.time()), 'chat': {'id': cid, 'type': ctype}, 'text': '先做哪家？'},
        **extra}}


def typed(text, update_id=600):
    m = tgfix.msg(text)
    m['message']['date'] = int(time.time())
    return {'update_id': update_id, **m}


class _TG(tgfix._Base):
    async def send_reply(self, text=THREE, tid=1):
        self.assertTrue(self.t.queue_reply(self.cfg, tid, OWNER, OWNER, text))
        await self.t.drain(self.cfg)
        call = self.bot.sent('sendMessage')[-1]
        return call, (self.bot.calls.index(call) + 1)        # the fake answers message_id = its call count

    def keyboard(self, call):
        return (call['fields'].get('reply_markup') or {}).get('inline_keyboard') or []

    def session_of(self, call):
        s = call.args[0]
        return {k: getattr(s, k) for k in ('device', 'name', 'cid', 'source_kind', 'provenance')}, call.args[1], call.kwargs


class TelegramButtons(_TG):
    async def test_three_reply_links_become_three_inline_buttons_with_short_host_ids(self):
        call, _mid = await self.send_reply()
        rows = self.keyboard(call)
        self.assertEqual([b['text'] for row in rows for b in row], SAYS)
        for row in rows:
            for b in row:
                self.assertLessEqual(len(b['callback_data'].encode()), 64)
                self.assertRegex(b['callback_data'], r'^[A-Za-z0-9:_-]{8,40}$')
                for w in SAYS:
                    self.assertNotIn(w, b['callback_data'], 'the id carries no words')
        self.assertEqual(len({b['callback_data'] for row in rows for b in row}), 3)
        self.assertNotIn('reply:', call['fields']['text'])
        self.assertIn('先做哪家', call['fields']['text'])

    async def test_a_tap_is_exactly_the_owner_typing_those_words(self):
        call, mid = await self.send_reply()
        data = self.keyboard(call)[1][0]['callback_data']
        await self.t.handle_round([tap(data, mid)], self.cfg)
        self.host._accept.assert_awaited_once()
        tapped = self.session_of(self.host._accept.call_args)
        answers = self.bot.sent('answerCallbackQuery')
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]['fields']['callback_query_id'], 'cq500')
        self.assertIn('先做 B 店', answers[0]['fields'].get('text', ''))
        edits = self.bot.sent('editMessageReplyMarkup')
        self.assertEqual([(e['fields']['chat_id'], e['fields']['message_id']) for e in edits], [(OWNER, mid)])
        self.host._accept.reset_mock()
        await self.t.handle_round([typed('先做 B 店')], self.cfg)
        self.host._accept.assert_awaited_once()
        self.assertEqual(tapped, self.session_of(self.host._accept.call_args))
        self.assertEqual(tapped[0]['provenance'], provenance.telegram_owner(OWNER))
        self.assertEqual(tapped[0]['source_kind'], 'telegram')

    async def test_one_tap_per_group_then_it_expired(self):
        call, mid = await self.send_reply()
        rows = self.keyboard(call)
        await self.t.handle_round([tap(rows[0][0]['callback_data'], mid, update_id=501)], self.cfg)
        await self.t.handle_round([tap(rows[2][0]['callback_data'], mid, update_id=502)], self.cfg)
        self.assertEqual(self.host._accept.await_count, 1)
        last = self.bot.sent('answerCallbackQuery')[-1]['fields']
        self.assertEqual(last['callback_query_id'], 'cq502')
        self.assertIn('过期', last.get('text', ''))

    async def test_other_chats_groups_forged_and_stale_ids_are_ignored(self):
        call, mid = await self.send_reply()
        good = self.keyboard(call)[0][0]['callback_data']
        bad = [
            tap(good, mid, uid=777, cid=777, update_id=510),                         # a stranger's private chat
            tap(good, mid, cid=-100, ctype='supergroup', update_id=511),             # the owner inside a group
            tap(good, mid, uid=456, update_id=512),                                  # someone else in the owner's chat id
            tap(good, mid + 1, update_id=513),                                       # not the message the host sent
            tap(good[:-1] + ('A' if good[-1] != 'A' else 'B'), mid, update_id=514),  # a forged id
            tap('x' * 65, mid, update_id=515),                                       # over Telegram's 64 bytes
            tap(SAYS[0], mid, update_id=516),                                        # words instead of an id
            tap(good, mid, update_id=517, inline_message_id='abc'),                  # an inline message, not this chat
            tap(None, mid, update_id=518),
        ]
        for u in bad:
            await self.t.handle_round([u], self.cfg)
        self.host._accept.assert_not_awaited()
        told = {c['fields']['callback_query_id'] for c in self.bot.sent('answerCallbackQuery')}
        self.assertFalse(told & {'cq510', 'cq511', 'cq512'}, 'outsiders get nothing back')
        self.assertIn('cq514', told, 'the owner hears that the button expired')
        # the real button still works afterwards
        await self.t.handle_round([tap(good, mid, update_id=520)], self.cfg)
        self.host._accept.assert_awaited_once()

    async def test_an_expired_set_and_a_new_enrollment_are_refused(self):
        from agentj import reply_choices
        call, mid = await self.send_reply()
        rows = self.keyboard(call)
        with mock.patch.object(reply_choices, 'now', return_value=time.time() + reply_choices.TTL + 5):
            await self.t.handle_round([tap(rows[0][0]['callback_data'], mid, update_id=530)], self.cfg)
        self.host._accept.assert_not_awaited()
        other = dict(self.cfg, generation='re-enrolled')
        with mock.patch('agentj.telegram.configuration', return_value=other):
            await self.t.handle_round([tap(rows[1][0]['callback_data'], mid, update_id=531)], other)
        self.host._accept.assert_not_awaited()

    async def test_button_words_stay_an_ordinary_message_and_commands_never_become_buttons(self):
        call, mid = await self.send_reply('要不要继续？[批准](reply:批准) [/approve](reply:/approve) [停](reply:/stop)', tid=2)
        rows = self.keyboard(call)
        self.assertEqual([b['text'] for row in rows for b in row], ['批准'])
        await self.t.handle_round([tap(rows[0][0]['callback_data'], mid, update_id=540)], self.cfg)
        self.host._accept.assert_awaited_once()
        self.assertEqual(self.session_of(self.host._accept.call_args)[0]['provenance'], provenance.telegram_owner(OWNER))
        self.host.stop_turn.assert_not_awaited()

    async def test_groups_and_plain_replies_carry_no_keyboard(self):
        self.assertTrue(self.t.queue_reply(self.cfg, 3, -100, 456, THREE))
        await self.t.drain(self.cfg)
        self.assertNotIn('reply_markup', self.bot.sent('sendMessage')[-1]['fields'])
        call, _ = await self.send_reply('没有选项的普通回复。', tid=4)
        self.assertNotIn('reply_markup', call['fields'])

    async def test_the_poll_asks_for_button_taps(self):
        src = (HERE.parent / 'agentj' / 'telegram.py').read_text(encoding='utf-8')
        self.assertIn("'callback_query'", src)


class Choices(unittest.TestCase):
    def test_parse_like_the_phone(self):
        from agentj import reply_choices as rc
        text, says = rc.choices(THREE)
        self.assertEqual(says, SAYS)
        self.assertEqual(text, '先做哪家？', 'a trailing run of answers becomes the buttons')
        text, says = rc.choices('你可以[继续](reply:继续)，或者[先停](reply:先停)一下。')
        self.assertEqual(says, ['继续', '先停'])
        self.assertEqual(text, '你可以继续，或者先停一下。', 'answers inside a sentence keep their words')
        _t, says = rc.choices('> [引用](reply:引用)\n`[代码](reply:代码)`\n```\n[围栏](reply:围栏)\n```\n[好](reply:)')
        self.assertEqual(says, ['好'])
        for bad in ('[x](reply:/compact)', '[x](reply:／compact)', '[x](reply:a​b)', '[x](reply:a  b)',
                    '[x](reply:' + '长' * 201 + ')', '[x](reply:a‮b)', '[x](https://example.com)', '![x](reply:x)'):
            self.assertEqual(rc.choices(bad)[1], [], bad)
        many = ' '.join('[%d号](reply:%d号)' % (i, i) for i in range(12))
        self.assertEqual(len(rc.choices('选一个：' + many)[1]), rc.MAX)
        self.assertEqual(rc.choices('[好](reply:好) [好](reply:好)')[1], ['好'])

    def test_numbers_map_only_to_the_latest_unexpired_list(self):
        from agentj import reply_choices as rc
        host = type('H', (), {})()
        self.assertIsNone(rc.take(host, 'k', '2'))
        rc.offer(host, 'k', SAYS)
        self.assertIsNone(rc.take(host, 'k', '4'))
        self.assertIsNone(rc.take(host, 'k', '2 号吧'))
        self.assertEqual(rc.take(host, 'k', ' ２ '), '先做 B 店')
        self.assertIsNone(rc.take(host, 'k', '2'), 'used once')
        rc.offer(host, 'k', SAYS)
        rc.offer(host, 'k', [])
        self.assertIsNone(rc.take(host, 'k', '1'), 'a newer reply without a list ends it')
        rc.offer(host, 'k', SAYS)
        with mock.patch.object(rc, 'now', return_value=time.time() + rc.LIST_TTL + 5):
            self.assertIsNone(rc.take(host, 'k', '1'))
        rc.offer(host, 'k', SAYS)
        self.assertIsNone(rc.take(host, 'other', '1'))
        self.assertEqual(rc.take(host, 'k', '3'), '都先不做')


class WeChatNumbers(_WeChat):
    async def answer(self, send, words):
        self.host.agent.cur_send = send
        self.host.agent_turn_start(send.text, send)
        self.host.agent_text(words)
        self.host.agent_turn_end()
        await asyncio.gather(*list(self.c.card_tasks))

    async def test_a_numbered_list_and_a_bare_number_are_the_words(self):
        with mock.patch.object(self.host, 'push_notify'):
            await self.receive('这周先做哪家店？')
            first = self.host.agent.submit.call_args.args[0]
            await self.answer(first, THREE)
            said = self.said()[-1]
            self.assertNotIn('reply:', said)
            self.assertIn('1. 先做 A 店\n2. 先做 B 店\n3. 都先不做', said)
            await self.receive('2', mid=2)
            second = self.host.agent.submit.call_args.args[0]
            self.assertEqual(second.source, provenance.wechat_owner())
            self.assertIn('先做 B 店', second.text)
            self.assertEqual(self.host.hist.get(second.turn)['src']['text'], '先做 B 店')
            await self.answer(second, '好，先做 B 店。')
            await self.receive('2', mid=3)
            third = self.host.agent.submit.call_args.args[0]
            self.assertEqual(self.host.hist.get(third.turn)['src']['text'], '2', 'no list any more: a number is a number')


class MailNumbers(_MailBase):
    async def test_a_numbered_list_and_a_bare_number_are_the_words(self):
        self.imap.add(_letter(msgid='<q1@corp.example>', body='这周先做哪家店？'))
        await self.m.check()
        await self.finish(101, THREE)
        [(_f, _to, msg)] = self.sent()
        body = msg.get_body(('plain',)).get_content().replace('\r\n', '\n')
        self.assertNotIn('reply:', body)
        self.assertIn('1. 先做 A 店\n2. 先做 B 店\n3. 都先不做', body)
        self.imap.add(_letter(msgid='<q2@corp.example>', body='2'))
        await self.m.check()
        session, text, _ = self.delivered()[-1]
        self.assertEqual(session.provenance, provenance.email_owner(BOSS))
        self.assertIn('先做 B 店', text)
        self.assertIsNone(re.search(r'(?m)^2$', text))


if __name__ == '__main__':
    unittest.main()
