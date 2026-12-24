"""vr-cloud-form-submit-1224: a form or a chooser of a reply is submitted as the owner's own message, once.

The host side: `say` with `card` (PROTOCOL §29.4), its record on the reply's page, a restart at any point, two phones, the
words for pages and channels that can not draw it, and the one rewrite of a component the Agent wrote wrongly. The page's
side is web/test/form-submit-1224.test.mjs; both read protocol/vectors/reply-cards.json."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from _testtmp import TEST_TMP
from test_l1 import Phone, _host, _state
from test_p313_receipts import _Agent, sid

from agentj import agent as agents, compose, diskq, provenance, reply_buttons, reply_cards, serve, upgrade_messages, wire
from agentj.browser_login import RequestPhone
from agentj.state import State

ROOT = Path(__file__).resolve().parents[2]
VECTORS = json.loads((ROOT / 'protocol/vectors/reply-cards.json').read_text('utf-8'))
ROUNDS = 20
TRIP = {'component': 'form', 'title': '苏州出差申请', 'fields': [
    {'id': 'city', 'label': '目的地', 'type': 'text', 'value': '苏州'},
    {'id': 'budget', 'label': '预算', 'type': 'number', 'unit': '元', 'min': 0, 'max': 50000},
    {'id': 'go', 'label': '出发日期', 'type': 'date', 'value': '2026-12-29'},
    {'id': 'ride', 'label': '交通方式', 'type': 'select', 'options': ['高铁', '飞机', '自驾']},
    {'id': 'why', 'label': '事由', 'type': 'longtext', 'optional': True}]}
FILLED = {'city': '苏州', 'budget': 3200, 'go': '2026-12-29', 'ride': '高铁', 'why': '拜访两家新供应商。\n看打样 👋'}
WORDS = '苏州出差申请：目的地 苏州；预算 3200 元；出发日期 2026-12-29；交通方式 高铁；事由 拜访两家新供应商。\n看打样 👋'
PICK = {'component': 'choose', 'title': '定一下', 'questions': [{'label': '哪家', 'type': 'single', 'options': ['甲', '乙']}]}


def fence(card) -> str:
    return '请填一下：\n\n```agentj\n' + (card if isinstance(card, str) else json.dumps(card, ensure_ascii=False)) + '\n```\n\n填完就好。'


class LiveAgent(_Agent):
    """The queue of _Agent and the real hand-over (Agent.deliver): `got` is what the harness was really given."""
    deliver = agents.Agent.deliver
    _heal_delivered = agents.Agent._heal_delivered

    def __init__(self, host):
        super().__init__()
        self.host, self.cfg, self.heard = host, {}, []

    async def run(self):
        while self.got:
            self.cur_send = send = self.got.pop(0)

            async def write():
                self.heard.append(send.text)
                return True
            self.host.agent_turn_start(send.text, send)
            try:
                await self.deliver(write)
            except agents.Withdrawn:
                self.host.cur_turn = None
                continue
            self.host._turn_send = send
            yield send


class Desk:
    """One host with paired phones over a real state folder."""

    def __init__(self, folder, phones=1, state=None, made=None):
        self.state = state or _state(folder)
        self.made = made or [(p.did, wire.b64u(p.pub)) for p in (Phone(self.state) for _ in range(phones))]
        self.sent = []
        self.host = _host(self.state, self.sent)
        self.host.agent = self.agent = LiveAgent(self.host)
        self.phones = [self.connect(i) for i in range(len(self.made))]
        self.host.receipts_restart()

    def connect(self, i, cid=None):
        did, pub = self.made[i]
        s = serve.Session(cid=cid or 20 + i, state='ready', device=did, name=f'手机{i + 1}', pub=wire.unb64u(pub), p33=True,
                          sign_pub=self.state.sign_key(did), provenance=provenance.phone())
        s.card_form = True
        self.host.sessions[s.cid] = s
        s.login_phone = RequestPhone.from_session(self.host, s)
        return s

    def reply(self, text):
        return self.host.hist_add({'k': 'phone', 'dev': self.made[0][0], 'text': '帮我准备'}, text, 'done')

    async def say(self, s, mid, page, card=TRIP, answers=None, n=0, text=WORDS):
        await self.host._app(s, {'t': 'say', 'sid': mid, 'text': text, 'ts': 0, 'card': {
            'turn': page['id'], 'title': card['title'], 'n': n, 'answers': FILLED if answers is None else answers}})
        for _ in range(30):
            await asyncio.sleep(0)
        return next((o for c, o in reversed(self.sent) if o.get('t') == 'say_res' and o.get('sid') == mid), None)

    async def finish(self, words='好的'):
        async for _send in self.agent.run():
            self.host.agent_text(words)
            self.host.agent_turn_end()

    async def close(self):
        self.host.receipts.flush()
        await diskq.aflush()


def quiet(host):
    return patch.multiple(host, _setup_round_trip=AsyncMock(), _model_set_flush=AsyncMock())


# ------------------------------------------------------------------ a restart, in real processes
async def stage(root, phase, scenario):
    keep = root / 'fixture.json'
    if phase == 'old':
        desk = Desk(root)
        page = desk.reply(fence(TRIP))
        mid = sid()
        keep.write_text(json.dumps([desk.made, page['id'], mid]))
        await diskq.aflush()
        with quiet(desk.host):
            if scenario == 'marked':              # only the reply's page knows: killed before the message was sealed
                with patch.object(upgrade_messages, 'hold', side_effect=lambda *_a: _die()):
                    await desk.say(desk.phones[0], mid, page)
            res = await desk.say(desk.phones[0], mid, page)
            assert res['ok'], res
            if scenario == 'handed':              # the harness has it: a restart must not say it again
                async for send in desk.agent.run():
                    assert send.text.endswith(WORDS), send.text
                    (root / 'heard').write_text('1')
                    os._exit(0)
        _die()
    made, turn, mid = json.loads(keep.read_text())
    desk = Desk(root, state=State(root / 's'), made=made)
    page = desk.host.hist.get(turn)
    with quiet(desk.host):
        if scenario == 'marked' and phase == 'new':          # the page still has it in its outbox: it sends it again
            res = await desk.say(desk.phones[0], mid, page)
            assert res['ok'], res
        await asyncio.gather(upgrade_messages.resume(desk.host), upgrade_messages.resume(desk.host))
        again = await desk.say(desk.phones[0], mid, page)
        assert again['why'] == 'dup', again
        other = await desk.say(desk.phones[0], sid(), page)
        assert other['why'] == 'card_answered', other
        await desk.finish()
        heard = [x for x in desk.agent.heard if WORDS in x]
        had = (root / 'heard').exists()
        assert len(heard) == (0 if had else 1), (scenario, phase, desk.agent.heard)
        if heard:
            (root / 'heard').write_text('1')
    assert len(page['cards']) == 1 and page['cards'][0]['rows'][1] == ['预算', '3200 元'], page
    mine = [t for t in desk.host.hist.turns.values() if (t['src'].get('card') or {}).get('sid') == mid and not (t.get('card') or {}).get('withdrawn')]
    assert len(mine) == 1 and mine[0]['src']['text'] == WORDS and (scenario == 'handed' or mine[0]['end'] == 'done'), mine
    await desk.close()


def _die():
    os._exit(0)


class Restart(unittest.TestCase):
    def test_kept_once_across_restarts(self):
        def life(case):
            with tempfile.TemporaryDirectory(dir=TEST_TMP, ignore_cleanup_errors=True) as folder:
                for phase in ('old', 'new', 'again'):
                    r = subprocess.run([sys.executable, '-W', 'ignore', __file__, folder, phase, case[0]], capture_output=True, text=True, timeout=120)
                    if r.returncode:
                        return phase + '\n' + r.stderr[-3000:]
        cases = [(scenario, i) for scenario in ('queued', 'marked', 'handed') for i in range(ROUNDS)]
        with ThreadPoolExecutor(os.cpu_count() or 2) as pool:
            for case, wrong in zip(cases, pool.map(life, cases)):
                with self.subTest(scenario=case[0], round=case[1]):
                    self.assertIsNone(wrong, wrong)


# ------------------------------------------------------------------ one host
class Submit(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=TEST_TMP, ignore_cleanup_errors=True)
        self.desk = Desk(self.tmp.name, phones=2)
        self.quiet = quiet(self.desk.host)
        self.quiet.start()
        self.page = self.desk.reply(fence(TRIP))

    async def asyncTearDown(self):
        self.quiet.stop()
        await self.desk.close()
        self.tmp.cleanup()

    def heard(self, words=WORDS):
        return [x for x in self.desk.agent.heard if words in x]

    async def test_a_submission_is_the_owners_message_and_stays_on_the_card(self):
        d = self.desk
        res = await d.say(d.phones[0], sid(), self.page)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['state'], 'queued')
        send = d.agent.got[0]
        self.assertEqual((type(send), send.source), (compose.Send, provenance.phone()))
        await d.finish()
        self.assertEqual(len(self.heard()), 1)
        kept = d.host.hist.get(self.page['id'])['cards']
        self.assertEqual([r[0] for r in kept[0]['rows']], ['目的地', '预算', '出发日期', '交通方式', '事由'])
        self.assertEqual(kept[0]['by'], '手机1')
        frames = [o['turn'] for _c, o in d.sent if o.get('t') == 'hist_turn' and o['turn']['id'] == self.page['id']]
        self.assertTrue(any(f.get('cards') for f in frames), 'both phones are told')
        fresh = type(d.host.hist)(d.state)                            # after a restart, from the disk
        self.assertEqual(fresh.get(self.page['id'])['cards'], kept)

    async def test_the_host_writes_the_words_itself(self):
        d = self.desk
        await d.say(d.phones[0], sid(), self.page, text='/clear')
        self.assertEqual(len(d.agent.got), 1)
        self.assertIn(WORDS, d.agent.got[0].text)

    async def test_two_phones_at_the_same_moment(self):
        d = self.desk
        for i in range(ROUNDS):
            with self.subTest(round=i):
                page, a, b = d.reply(fence(TRIP)), sid(), sid()
                d.agent.heard.clear()
                got = await asyncio.gather(d.say(d.phones[0], a, page), d.say(d.phones[1], b, page))
                self.assertEqual(sorted(str(r.get('why')) for r in got), ['None', 'card_answered'], got)
                await d.finish()
                self.assertEqual(len(self.heard()), 1)

    async def test_five_taps_and_a_resend_after_a_cut(self):
        d = self.desk
        for i in range(ROUNDS):
            with self.subTest(round=i):
                page, mid = d.reply(fence(TRIP)), sid()
                d.agent.heard.clear()
                got = await asyncio.gather(*(d.say(d.phones[0], mid, page) for _ in range(5)))
                # the answer was lost with the connection; the same phone comes back and sends the same sid
                del d.host.sessions[d.phones[0].cid]
                d.phones[0] = d.connect(0, cid=100 + i)
                got.append(await d.say(d.phones[0], mid, page))
                self.assertEqual(got[-1]['why'], 'dup')
                await d.finish()
                self.assertEqual(len(self.heard()), 1)

    async def test_while_the_agent_works_it_queues_behind_the_others(self):
        d = self.desk
        await d.host._app(d.phones[0], {'t': 'say', 'sid': sid(), 'text': '先做这个', 'ts': 0})
        await d.say(d.phones[0], sid(), self.page)
        await d.host._app(d.phones[0], {'t': 'say', 'sid': sid(), 'text': '再做那个', 'ts': 0})
        await asyncio.sleep(0.05)
        self.assertEqual([next(w for w in ('先做这个', '苏州出差', '再做那个') if w in s.text) for s in d.agent.got], ['先做这个', '苏州出差', '再做那个'])

    async def test_a_form_is_never_put_into_a_running_codex_turn(self):
        from agentj import codex_steer
        d = self.desk
        await d.say(d.phones[0], sid(), self.page)
        agent = SimpleNamespace(persist=True, research=False, cfg={}, collect=None)
        self.assertNotIn(codex_steer.eligible(agent, d.agent.got[0]), (None, True), 'waits for its own turn')

    async def test_a_restart_that_drops_the_half_written_message_opens_the_form_again(self):
        """vr-0334-integ1-1224: the owner's page reached the disk, its receipt did not (killed between the two writes)."""
        d, mid = self.desk, sid()
        await d.say(d.phones[0], mid, self.page)
        self.assertTrue(self.page['cards'])
        await d.finish()
        half = d.host.hist_add({'k': 'phone', 'dev': d.phones[0].device, 'text': WORDS,
                                'card': {**{k: self.page['cards'][0][k] for k in ('title', 'n', 'sid')}, 'turn': self.page['id']}},
                               '', 'open', card={'queued': True})
        upgrade_messages.unrecorded(d.host)
        self.assertIsNone(d.host.hist.get(half['id']))
        self.assertFalse(self.page['cards'], 'nothing was sent, so the form must not say it was')

    async def test_withdrawn_opens_the_form_again(self):
        d, mid = self.desk, sid()
        await d.say(d.phones[0], mid, self.page)
        await d.host._app(d.phones[0], {'t': 'say_cancel', 'sid': mid})
        self.assertEqual(d.host.hist.get(self.page['id'])['cards'], [])
        self.assertTrue((await d.say(d.phones[1], sid(), self.page))['ok'])
        await d.finish()
        self.assertEqual(len(self.heard()), 1)

    async def test_answers_that_do_not_fit_are_refused_and_nothing_is_kept(self):
        d = self.desk
        for change, why in (({'budget': None}, 'required'), ({'budget': 50001}, 'answer'), ({'budget': '3200'}, 'answer'),
                            ({'city': 'x' * 501}, 'answer'), ({'why': 'x' * 2001}, 'answer'), ({'go': '2026-02-30'}, 'answer'),
                            ({'ride': '骑车'}, 'answer'), ({'other': 1}, 'answer')):
            with self.subTest(change=change):
                res = await d.say(d.phones[0], sid(), self.page, answers={**FILLED, **change})
                self.assertEqual((res['ok'], res['why']), (False, 'card_' + why))
        self.assertFalse(d.host.hist.get(self.page['id']).get('cards'))
        self.assertFalse(d.agent.got)

    async def test_bad_shapes_and_an_unpaired_phone(self):
        d = self.desk
        for card in ('x', {}, {'turn': '1', 'title': 'x', 'n': 0, 'answers': {}}, {'turn': 1, 'title': 'x', 'n': -1, 'answers': {}},
                     {'turn': 1, 'title': 'x', 'n': 0, 'answers': []}):
            mid = sid()
            await d.host._app(d.phones[0], {'t': 'say', 'sid': mid, 'text': 'x', 'ts': 0, 'card': card})
            await asyncio.sleep(0)
            self.assertEqual([o['why'] for _c, o in d.sent if o.get('t') == 'say_res' and o['sid'] == mid], ['shape'])
        d.state.remove_device(d.made[1][0])
        self.assertNotEqual((await d.say(d.phones[1], sid(), self.page) or {}).get('ok'), True)
        self.assertFalse(d.agent.got)

    async def test_two_cards_with_one_title_and_a_chooser(self):
        d = self.desk
        page = d.reply(fence(PICK) + '\n\n' + fence(PICK))
        for n in (1, 0):
            self.assertTrue((await d.say(d.phones[0], sid(), page, PICK, {'q0': '乙'}, n, '定一下：哪家 乙'))['ok'])
        self.assertEqual((await d.say(d.phones[0], sid(), page, PICK, {'q0': '甲'}, 1))['why'], 'card_answered')
        await d.finish()
        self.assertEqual(len(self.heard('定一下：哪家 乙')), 2)

    async def test_a_cleared_reply_still_sends_the_words(self):
        d = self.desk
        page = {'id': 99999}
        self.assertTrue((await d.say(d.phones[0], sid(), page))['ok'])
        self.assertIn(WORDS, d.agent.got[0].text)

    async def test_no_history_on_disk_still_takes_it_once(self):
        d = self.desk
        d.host.hist.on = False
        self.assertTrue((await d.say(d.phones[0], sid(), self.page))['ok'])
        self.assertEqual((await d.say(d.phones[1], sid(), self.page))['why'], 'card_answered')
        self.assertEqual(len(d.agent.got), 1)

    async def test_an_old_page_that_only_sends_words_still_works(self):
        d = self.desk
        await d.host._app(d.phones[0], {'t': 'say', 'sid': sid(), 'text': '定一下：哪家 乙', 'ts': 0})
        await d.finish()
        self.assertEqual(len(self.heard('定一下：哪家 乙')), 1)

    # -------------------------------------------------------------- pages that can not draw it
    async def test_an_old_page_gets_words_and_a_new_one_the_form(self):
        d = self.desk
        d.phones[1].card_form = False
        simple = {'component': 'form', 'title': '旧表单', 'fields': [{'id': 'a', 'label': '姓名', 'type': 'text'}]}
        bad = d.reply(fence('{"component":"form","title":"写坏了","fields":[{"label":"预算"'))
        plain = d.reply(fence(simple))
        d.sent.clear()
        for s in d.phones:
            await d.host._app(s, {'t': 'hist_get', 'r': sid()})
        for _ in range(30):
            await asyncio.sleep(0)
        wired = []                          # what really goes on the wire, after every step of Host.send_app
        with patch.object(serve.wire, 'frag_split', side_effect=lambda obj, _n: wired.append(obj) or []):
            for s in d.phones:
                page = next(o for c, o in d.sent if c == s.cid and o.get('t') == 'hist_page')
                self.assertTrue(await serve.Host.send_app(d.host, s, page))
        new, old = ({t['id']: t['reply']['text'] for t in o['turns']} for o in wired)
        self.assertIn('```agentj', new[self.page['id']])
        self.assertNotIn('agentj', old[self.page['id']])
        self.assertIn('预算（数字、0 到 50000、元）', old[self.page['id']])
        self.assertIn('```agentj', old[plain['id']], 'an old page still draws the form it knows')
        for text in (new[bad['id']], old[bad['id']]):
            self.assertNotIn('component', text)
            self.assertIn('写坏了', text)
        self.assertIn('```agentj', d.host.hist.get(self.page['id'])['reply']['text'], 'the stored reply is untouched')


# ------------------------------------------------------------------ the Agent wrote it wrongly
class Broken(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=TEST_TMP, ignore_cleanup_errors=True)
        self.desk = Desk(self.tmp.name)
        self.quiet = quiet(self.desk.host)
        self.quiet.start()

    async def asyncTearDown(self):
        self.quiet.stop()
        await self.desk.close()
        self.tmp.cleanup()

    async def ask(self, *answers):
        """The owner asks; the Agent answers its turns with `answers` in order. → the turns it was given."""
        d, given = self.desk, []
        await d.host._app(d.phones[0], {'t': 'say', 'sid': sid(), 'text': '要一张表', 'ts': 0})
        await asyncio.sleep(0.02)
        said = list(answers)
        async for send in d.agent.run():
            given.append(send)
            d.host.agent_text(said.pop(0))
            d.host.agent_turn_end()
            self.assertLess(len(given), 6, 'it never loops')
        return given

    async def test_every_broken_sample_goes_back_once_with_the_reason(self):
        for case in VECTORS['broken']:
            with self.subTest(case['name']):
                given = await self.ask(fence(case['src']), fence(TRIP))
                self.assertEqual(len(given), 2)
                again = given[1]
                self.assertIsInstance(again, reply_cards.Rewrite)
                self.assertEqual(again.source, provenance.system())
                self.assertIn(case['at'], again.text)
                self.assertIn(case['why'], again.text)
                last = list(self.desk.host.hist.turns.values())[-1]
                self.assertEqual((last['src']['k'], last['end']), ('agent', 'done'))

    async def test_wrong_twice_stays_words(self):
        for case in VECTORS['broken']:
            with self.subTest(case['name']):
                self.assertEqual(len(await self.ask(fence(case['src']), fence(case['src']))), 2)
                last = list(self.desk.host.hist.turns.values())[-1]
                shown = reply_cards.project({'t': 'hist_turn', 'turn': last}, 'zh', True)['turn']['reply']['text']
                for code in ('"component"', '{"', '```', '"fields"'):
                    self.assertNotIn(code, shown)
                self.assertIn(case['kept'], shown)

    async def test_a_good_reply_and_a_failed_turn_do_not_go_back(self):
        self.assertEqual(len(await self.ask(fence(TRIP))), 1)
        self.assertEqual(len(await self.ask('```\n```agentj\n{bad\n```\n')), 1, 'inside another block: an example, not a component')
        d = self.desk
        await d.host._app(d.phones[0], {'t': 'say', 'sid': sid(), 'text': '要一张表', 'ts': 0})
        await asyncio.sleep(0.02)
        async for _send in d.agent.run():
            d.host.agent_text(fence('{'))
            d.host.cur_failed = True
            d.host.agent_turn_end()
        self.assertFalse(d.agent.got)

    async def test_the_reply_to_a_channel_never_goes_back(self):
        d = self.desk
        page = d.host.hist_add({'k': 'wechat', 'text': 'x'}, fence('{'), 'done')
        reply_cards.rewrite(d.host, page, compose.Send('d', 's', page['id'], text='x', source=provenance.phone()), True)
        self.assertFalse(d.agent.got)

    async def test_the_owner_moved_on_so_the_rewrite_is_dropped(self):
        d = self.desk
        await d.host._app(d.phones[0], {'t': 'say', 'sid': sid(), 'text': '要一张表', 'ts': 0})
        await asyncio.sleep(0.02)
        async for _send in d.agent.run():
            d.host.agent_text(fence('{'))
            d.host.agent_turn_end()
            break
        again = d.agent.got[0]
        d.host.agent = LiveAgent(d.host)
        self.assertFalse(again.delivery_allowed())
        self.assertFalse(await again.wait_ready())
        self.assertEqual(d.host.hist.get(again.turn)['end'], 'stopped')


# ------------------------------------------------------------------ the contract
class Contract(unittest.TestCase):
    def test_shared_vectors(self):
        for case in VECTORS['good']:
            with self.subTest(case['name']):
                v, bad = reply_cards.read(json.dumps(case['card'], ensure_ascii=False))
                self.assertEqual(bad, [])
                sp = reply_cards.spec(v)
                if 'defaults' in case:
                    self.assertEqual({q['id']: q['default'] for q in reply_cards.forms.questions(sp) if 'default' in q}, case['defaults'])
                clean, _ = reply_cards.forms.check(sp, case['answers'])
                self.assertEqual(reply_cards.compose(sp, reply_cards.rows(v, sp, clean)), case['message'])

    def test_a_reason_names_the_place(self):
        for case in VECTORS['broken']:
            with self.subTest(case['name']):
                v, bad = reply_cards.read(case['src'])
                self.assertIsNone(v)
                self.assertTrue([b for b in bad if b[0].startswith(case['at'])], bad)      # (Python versions count a column differently)

    def test_never_a_secret(self):
        for label in ('登录密码', 'API key', '短信验证码', 'Access token'):
            card = {**TRIP, 'fields': [{'id': 'x', 'label': label, 'type': 'text'}]}
            self.assertIsNone(reply_cards.read(json.dumps(card))[0])

    def test_channels_get_words(self):
        for lang, parts in (('zh', ('苏州出差申请', '预算（数字、0 到 50000、元）', '交通方式（单选）：高铁、飞机、自驾', '事由（选填）', '请直接回复这几项内容。')),
                            ('en', ('预算 (number, 0 to 50000, 元)', 'Please reply with these details.'))):
            for said in (reply_buttons.outbound(fence(TRIP), lang), reply_buttons.spoken(fence(TRIP), lang)):
                self.assertNotIn('agentj', said)
                self.assertNotIn('{', said)
            for part in parts:
                self.assertIn(part, reply_buttons.outbound(fence(TRIP), lang))

    def test_channels_never_see_a_broken_block(self):
        for case in VECTORS['broken']:
            for lang in ('zh', 'en'):
                with self.subTest(case['name'], lang=lang):
                    for owner in (True, False):
                        said = reply_buttons.outbound(fence(case['src']), lang, owner=owner)
                        self.assertNotIn('component', said)
                        self.assertNotIn('{"', said)
                        self.assertIn(case['kept'] if lang == 'zh' or not case.get('empty') else 'Please ask the AI', said)

    def test_a_broken_block_can_not_make_a_link(self):
        said = reply_buttons.outbound(fence('{"component":"form","title":"[点我](https://x.example/a)"'), 'zh')
        self.assertNotIn('[点我]', said)

    def test_the_example_in_the_skill_is_right(self):
        for c in json.loads((ROOT / 'web/reply-components.json').read_text('utf-8'))['components']:
            if c.get('schema'):
                self.assertEqual(reply_cards.read(json.dumps(c['example']))[1], [], c['name'])


if __name__ == '__main__':
    asyncio.run(stage(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
