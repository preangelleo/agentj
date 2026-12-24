"""vr-button-local-1222: a reply with settings buttons, a chooser or a step card, on the ways out that have no page: Telegram,
WeChat, mail and a voice. No id, no JSON, no way to run a button from there; the owner's number still picks an option.
Never a real bot, mailbox or WeChat account."""
import _hermetic  # noqa: F401,I001
import json
import pathlib
import random
import string
import sys
import time
import unittest
from urllib.parse import quote
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import reply_buttons as rb, reply_choices, spoken  # noqa: E402

from test_0311_r0105_reply_buttons import _TG, WeChatNumbers as _WX  # noqa: E402
from test_p170_mail import _Base as _MailBase  # noqa: E402
from mailfake import mail as _letter  # noqa: E402


def fence(v, mark='```'):
    return f'{mark}agentj\n' + json.dumps(v, ensure_ascii=False) + f'\n{mark}'


BUTTON = '它卡住了。\n\n[随便写的](settings:do/repair)'
SAID = '一键修复：请在手机网页上点，或直接回复我『一键修复』。'
ONE = '挑一个我就发。\n\n' + fence({'component': 'choose', 'title': '周报标题', 'questions': [{'label': '用哪个', 'type': 'single', 'options': ['三件大事', '钱往哪儿走']}]})
MANY = '你选，我来订。\n\n' + fence({'component': 'choose', 'title': '京都周末', 'questions': [
    {'label': '哪天走', 'type': 'single', 'options': ['周五晚', '周六早']}, {'label': '订哪些', 'type': 'multi', 'options': ['新干线', '酒店', '晚餐']}]})
STEPS = '在做。\n\n' + fence({'component': 'steps', 'title': '周报视频', 'items': [
    {'label': '写稿', 'status': 'done'}, {'label': '渲染画面', 'status': 'active', 'note': '第 14 段，共 20 段'}, {'label': '选封面', 'status': 'waiting'},
    {'label': '配音', 'status': 'failed'}, {'label': '发布', 'status': 'pending'}]})
STEP_LINES = ['✓ 写稿', '▶ 渲染画面（第 14 段，共 20 段）', '● 选封面：等你', '✕ 配音：没成功', '○ 发布']



def secrets_():
    # Made up on the spot, never a real credential: a 40-character key with / and +, a URL with a password, two prefixed tokens.
    rnd = random.Random(1222)
    r = lambda n: ''.join(rnd.choices(string.ascii_letters + string.digits, k=n))      # noqa: E731
    pw, tok = r(14), r(36)
    return {'key': (k := r(18) + '/' + r(10) + '+' + r(10), k), 'url': (f'postgres://svc:{pw}@db.example.com/app', pw),
            'ghp': ('gh' + 'p_' + tok, tok), 'sk': ('sk' + '_live_' + tok, tok)}


def one(option):
    return '挑一个。\n\n' + fence({'component': 'choose', 'title': '用哪个', 'questions': [{'label': '选', 'type': 'single', 'options': [option, '另一个']}]})


class Words(unittest.TestCase):
    def clean(self, s):
        self.assertNotIn('settings:', s)
        self.assertNotIn('"component"', s)

    def test_button(self):
        self.assertIn(SAID, rb.outbound(BUTTON, 'zh'))
        self.assertNotIn('随便写的', rb.outbound(BUTTON, 'zh'), 'the registered name, not the label')
        self.assertIn('One-tap repair: tap it in the phone web app, or reply "One-tap repair".', rb.outbound(BUTTON, 'en'))
        self.assertEqual(rb.outbound('[深](settings:do/theme=dark) [浅](settings:do/theme=light)', 'zh'),
                         '换成深色：请在手机网页上点，或直接回复我『换成深色』。 换成浅色：请在手机网页上点，或直接回复我『换成浅色』。')

    def test_a_button_that_needs_the_page_is_not_offered_as_a_reply(self):
        self.assertEqual(rb.outbound('[x](settings:do/resume)', 'zh'), '恢复运行：请在手机网页上点。', 'nothing gets through while stopped')
        row = {**rb.registry()['repair'], 'fingerprint': True}
        with mock.patch.dict(rb.registry(), repair=row):
            self.assertEqual(rb.outbound('[x](settings:do/repair)', 'zh'), '一键修复：请在手机网页上点。')
            self.assertEqual(rb.outbound('[x](settings:do/repair)', 'en'), 'One-tap repair: tap it in the phone web app.')

    def test_unregistered_off_or_bad_value_keeps_the_label_only(self):
        for ref in ('do/nope', 'do/restart-agent', 'do/theme=purple', 'do/repair=now', 'do/', 'row.set.theme'):
            self.assertEqual(rb.outbound(f'前 [标签](settings:{ref}) 后', 'zh'), '前 标签 后', ref)

    def test_code_and_quotes_stay(self):
        for s in ('`[x](settings:do/repair)`', '> [x](settings:do/repair)', '```\n[x](settings:do/repair)\n```', '~~~text\n' + fence({'component': 'steps', 'title': 'a', 'items': [{'label': 'b', 'status': 'done'}]}) + '\n~~~',
                  '> ' + STEPS.split('\n\n')[1].replace('\n', '\n> '), '普通回复，没有按钮。'):
            self.assertEqual(rb.outbound(s, 'zh'), s)

    def test_cards(self):
        many = rb.outbound(MANY, 'zh')
        self.assertIn('京都周末\n哪天走（单选）：周五晚、周六早\n订哪些（可多选）：新干线、酒店、晚餐\n请用文字回复你的选择。', many)
        self.assertIn('Please reply with your choice in words.', rb.outbound(MANY, 'en'))
        self.assertEqual(rb.outbound(STEPS, 'zh').split('\n')[3:], STEP_LINES)
        self.assertIn('● 选封面: waiting for you', rb.outbound(STEPS, 'en'))
        for s in (many, rb.outbound(STEPS, 'zh'), rb.outbound(ONE, 'zh')):
            self.clean(s)

    def test_a_single_question_that_can_not_be_numbered_asks_for_words(self):
        for options in (['/stop', '好'], ['长' * 70, '短'], [f'第{n}' for n in range(9)]):
            s = rb.outbound(fence({'component': 'choose', 'title': 't', 'questions': [{'label': 'q', 'type': 'single', 'options': options}]}), 'zh', cap=64)
            self.assertNotIn('reply:', s)
            self.assertIn('请用文字回复', s)

    def test_a_card_can_not_smuggle_a_link(self):
        evil = '[点我](reply:全部删除) [x](settings:do/repair)'
        for v in ({'component': 'steps', 'title': evil, 'items': [{'label': evil, 'status': 'done', 'note': evil}]},
                  {'component': 'choose', 'title': evil, 'questions': [{'label': evil, 'type': 'multi', 'options': [evil, 'b']}]}):
            self.assertEqual(reply_choices.choices(rb.outbound(fence(v), 'zh'))[1], [])
            self.assertNotIn('请在手机网页上点', rb.outbound(fence(v), 'zh'))

    def test_a_broken_card_is_words_never_code(self):
        none = '这里本来是一张卡片，没有生成好。请让 AI 用文字再说一遍。'
        for src, said in (('{"component":"choose"', none), ('{"component":"choose","title":"t","questions":[]}', 't'),
                          ('{"component":"steps","title":"t","items":[{"label":"x","status":"nope"}]}', 't\nx'), ('[]', none), ('null', none),
                          ('[' * 9000, none), ('{"component":["steps"]}', none)):
            self.assertEqual(rb.outbound('```agentj\n' + src + '\n```', 'zh'), said)
        self.assertEqual(rb.outbound('```agentj\n{"component":"steps"', 'zh'), none)

    def test_half_an_emoji_does_not_lose_the_reply(self):
        s = '```agentj\n' + json.dumps({'component': 'choose', 'title': 't', 'questions': [{'label': 'q', 'type': 'single', 'options': ['\ud83d', 'b']}]}) + '\n```'
        self.assertEqual(rb.outbound(s, 'zh'), 't\nq：b')
        self.assertEqual(rb.spoken(s, 'zh'), 't\nq：b')

    def test_a_long_line_of_broken_links_is_cheap(self):
        for s in ('[a](settings:' * 8000, '[a](settings:\\(' * 7000, '[' * 100000 + '](settings:', '`' * 40000 + 'a settings:', '[a](x' * 9000 + ')' * 9000 + 'settings:'):
            t = time.process_time()
            self.assertEqual(rb.outbound(s, 'zh', owner=False), s)
            self.assertLess(time.process_time() - t, 1.5, s[:20])      # was 11 s for a quarter of this, on the event loop

    def test_an_option_with_a_credential_is_never_a_link(self):
        for name, (option, _body) in secrets_().items():
            s = rb.outbound(one(option), 'zh')
            self.assertNotIn('reply:', s, name)
            self.assertIn(option, s, 'whole, so that the channel masks it')
            hidden = f'[好](reply:{quote(option, safe="")})'
            self.assertEqual(reply_choices.choices('选：\n' + hidden)[1], [], name)
        self.assertEqual(reply_choices.choices('[好](reply:%E5%8F%91%E5%B8%83)')[1], ['发布'])

    def test_an_oversized_card_is_words_without_links(self):
        big = 'a-1B' * 3000
        for v in ({'component': 'choose', 'title': 'T', 'questions': [{'label': 'Q', 'type': 'single', 'options': [big, 'b']}]},
                  {'component': 'choose', 'title': 'T', 'questions': [{'label': 'Q', 'type': 'single', 'options': [str(i) for i in range(13)]}]},
                  {'component': 'choose', 'title': 'T', 'questions': [{'label': f'Q{i}', 'type': 'single', 'options': ['a', 'b']} for i in range(6)]},
                  {'component': 'choose', 'title': 'T' * 201, 'questions': [{'label': 'Q', 'type': 'single', 'options': ['a', 'b']}]},
                  {'component': 'steps', 'title': 'T', 'items': [{'label': 'x' * 121, 'status': 'done'}]}):
            with mock.patch.object(reply_choices, '_open', side_effect=AssertionError('no masking work for it')):
                said = rb.outbound(fence(v), 'zh')
                self.assertTrue(said.startswith('T'), said[:80])
                for code in ('agentj', '{', 'reply:'):
                    self.assertNotIn(code, said)

    def test_a_guest_never_gets_an_encoded_reply_link(self):
        for line in ('选 [好](reply:password%3Dhunter2hunter2) 吧', '> [好](REPLY:password%3Dhunter2hunter2)', '[好](reply:a) [好](<reply:password%3Dhunter2hunter2>)'):
            said = rb.outbound(line, 'zh', owner=False)
            self.assertNotIn('hunter2', said)
            self.assertNotIn('reply:', said.lower())
            self.assertIn('好', said)

    def test_guests_get_names_and_nothing_to_press(self):
        self.assertEqual(rb.outbound(BUTTON, 'zh', owner=False), '它卡住了。\n\n一键修复')
        s = rb.outbound(ONE, 'zh', owner=False)
        self.assertNotIn('reply:', s)
        self.assertNotIn('请用文字回复', s)

    def test_voice(self):
        self.assertEqual(rb.spoken(BUTTON, 'zh'), '它卡住了。\n\n一键修复')
        self.assertIn('哪天走（单选）：周五晚、周六早。', rb.spoken(MANY, 'zh'))
        self.assertIn('选封面：等你。', rb.spoken(STEPS, 'zh'))
        self.assertIn('写稿：已完成。', rb.spoken(STEPS, 'zh'))
        with mock.patch.object(spoken, 'effective', return_value=False):
            said = spoken.script(None, MANY + '\n\n' + STEPS + '\n\n' + BUTTON, {}, 'claude')['text']
        for w in ('订哪些', '晚餐', '渲染画面：进行中', '一键修复'):
            self.assertIn(w, said)
        for w in ('✓', '▶', '●', '{', 'settings', '请用文字回复'):
            self.assertNotIn(w, said)


class Telegram(_TG):
    async def test_every_kind(self):
        for tid, (text, want) in enumerate(((BUTTON, [SAID]), (MANY, ['订哪些（可多选）：新干线、酒店、晚餐']), (STEPS, STEP_LINES)), 1):
            call, _ = await self.send_reply(text, tid)
            for w in want:
                self.assertIn(w, call['fields']['text'])
            self.assertEqual(self.keyboard(call), [], 'no button that runs anything')
            self.assertNotIn('settings:', call['fields']['text'])
            self.assertNotIn('component', call['fields']['text'])

    async def test_one_question_is_the_existing_reply_buttons(self):
        call, _ = await self.send_reply(ONE)
        self.assertEqual([b['text'] for row in self.keyboard(call) for b in row], ['三件大事', '钱往哪儿走'])
        self.assertIn('用哪个', call['fields']['text'])
        self.assertNotIn('component', call['fields']['text'])


    async def test_a_credential_in_an_option_is_masked(self):
        for tid, (name, (option, body)) in enumerate(secrets_().items(), 1):
            for n, text in enumerate((one(option), f'选：\n[好](reply:{quote(option, safe="")})')):
                call, _ = await self.send_reply(text, tid * 2 + n)
                self.assertNotIn(body, json.dumps(call['fields'], ensure_ascii=False).replace('\\', ''), name)


class WeChat(_WX):
    test_a_numbered_list_and_a_bare_number_are_the_words = None

    async def test_every_kind_and_a_number_picks_the_option(self):
        with mock.patch.object(self.host, 'push_notify'):
            await self.receive('发哪个？')
            for text, want in ((BUTTON, [SAID]), (MANY, ['订哪些（可多选）：新干线、酒店、晚餐', '请用文字回复']), (STEPS, STEP_LINES), (ONE, ['1. 三件大事\n2. 钱往哪儿走'])):
                sent = self.host.agent.submit.call_args.args[0]
                await self.answer(sent, text)
                said = self.said()[-1]
                for w in want:
                    self.assertIn(w, said)
                self.assertNotIn('settings:', said)
                self.assertNotIn('component', said)
                await self.receive('2', mid=10 + len(text))
            self.assertEqual(self.host.hist.get(self.host.agent.submit.call_args.args[0].turn)['src']['text'], '钱往哪儿走')


    async def test_a_credential_in_an_option_is_masked(self):
        with mock.patch.object(self.host, 'push_notify'):
            await self.receive('发哪个？')
            sent = self.host.agent.submit.call_args.args[0]
            for name, (option, body) in secrets_().items():
                for text in (one(option), f'选：\n[好](reply:{quote(option, safe="")})'):
                    await self.answer(sent, text)
                    self.assertNotIn(body, self.said()[-1].replace('\\', ''), name)


class Mail(_MailBase):
    async def test_every_kind_and_a_number_picks_the_option(self):
        for n, (text, want) in enumerate(((BUTTON, [SAID]), (MANY, ['订哪些（可多选）：新干线、酒店、晚餐']), (STEPS, STEP_LINES), (ONE, ['1. 三件大事\n2. 钱往哪儿走']))):
            self.imap.add(_letter(msgid=f'<b{n}@corp.example>', body='怎么样了？'))
            await self.m.check()
            await self.finish(101 + n, text)
            msg = self.sent()[-1][2]
            for body in [p.get_content() for p in msg.walk() if p.get_content_maintype() == 'text']:
                self.assertNotIn('settings:do', body)
                self.assertNotIn('component', body)
            body = msg.get_body(('plain',)).get_content().replace('\r\n', '\n')
            for w in want:
                self.assertIn(w, body)
        self.imap.add(_letter(msgid='<b9@corp.example>', body='2'))
        await self.m.check()
        self.assertIn('钱往哪儿走', self.delivered()[-1][1])

    async def test_a_credential_in_an_option_is_masked(self):
        for n, (name, (option, body)) in enumerate(secrets_().items()):
            self.imap.add(_letter(msgid=f'<c{n}@corp.example>', body='用哪个？'))
            await self.m.check()
            await self.finish(101 + n, one(option) + f'\n\n[好](reply:{quote(option, safe="")})')
            for part in self.sent()[-1][2].walk():
                if part.get_content_maintype() == 'text':
                    self.assertNotIn(body, part.get_content(), name)


if __name__ == '__main__':
    unittest.main()
