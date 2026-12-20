"""12-18 inspection fixtures plus paired-device round trips against the real Host."""
import _hermetic  # noqa: F401
import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

from agentj import approvals, codex_forms, provenance, wire
from agentj.agent_codex import CodexAgent
from agentj.agent_opencode2 import OpenCodeV2Agent
from test_l1 import Phone, _owner_host, _ready, _state


def elicitation(**choices):
    return dict(mode='form', message='选择访问模式', serverName='example',
                requestedSchema=dict(type='object', properties=dict(
                    mode=dict(type='string', title='文档权限', **choices))))


def mixed():
    return dict(id='frm_1', sessionID='s', title='项目访问设置', fields=[
        dict(type='string', key='mode', title='选择访问模式',
             options=[dict(label='只读', value='r'), dict(label='允许编辑', value='w')]),
        dict(type='string', key='note', title='备注')])


class Forms(unittest.IsolatedAsyncioTestCase):
    def actor(self, cls):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.host = _owner_host(_state(root.name), [])
        self.phone = Phone(self.host.st)
        self.session = _ready(self.host, self.phone)
        a = self.host.agent = cls(self.host, dict(dir=root.name, kind=cls.kind))
        a.sid = 's'
        a.out_src = a.native_source = provenance.terminal()
        a.client = AsyncMock()
        a.local_only = Mock()
        a._answer = Mock()
        return a

    async def answer(self, coro, picks):
        task = asyncio.create_task(coro)
        self.addCleanup(task.cancel)
        for _ in range(50):
            await asyncio.sleep(0)
            if self.host.questions or task.done():
                break
        self.assertFalse(task.done(), 'form closed without asking')
        q, = self.host.questions.values()
        msg = self.host._question_msg(q)
        self.assertEqual(msg['text_max'], 2000)
        data = approvals.question_message(self.host.channel, self.phone.did, q.qid, 'answer', msg['qs'], picks)
        signed = dict(id=q.qid, sig=wire.b64u(self.phone.sk.sign(data)), pick=picks)
        self.host._q_answer(self.session, dict(signed, pick=[[1], *picks[1:]]))
        self.assertFalse(q.fut.done(), 'tampered answer accepted')
        self.host._q_answer(self.session, signed)
        await asyncio.wait_for(task, 2)
        return msg['qs']

    async def test_qa_codex_oneof_titles_and_enum_names(self):
        a = self.actor(CodexAgent)
        for choices in (dict(oneOf=[dict(const='r', title='只读'), dict(const='w', title='允许编辑')]),
                        dict(enum=['r', 'w'], enumNames=['只读', '允许编辑'])):
            with self.subTest(choices=choices):
                p = elicitation(**choices)
                card = codex_forms.card_for(p)
                self.assertEqual([o['l'] for o in card[0]['o']], ['只读', '允许编辑'])
                self.assertEqual(codex_forms.content_for(p, [[1]], card), {'mode': 'r'})
                await self.answer(codex_forms.answer(a, 7, p, card), [[2]])
                a._answer.assert_called_with(7, {'action': 'accept', 'content': {'mode': 'w'}})

    def test_codex_untitled_and_typed_values(self):
        p = elicitation(enum=['r', 'w'])
        self.assertEqual([o['l'] for o in codex_forms.card_for(p)[0]['o']], ['r', 'w'])
        p['requestedSchema']['properties']['mode'] = dict(type='integer', enum=[2, 1], enumNames=['一', '二'])
        card = codex_forms.card_for(p)
        self.assertEqual([o['l'] for o in card[0]['o']], ['一', '二'])
        self.assertEqual(codex_forms.content_for(p, [[1]], card), {'mode': 2})
        with self.assertRaises(codex_forms.Unsupported):
            codex_forms.card_for(elicitation(enum=['r', 'w'], enumNames=['只读']))

    async def test_qa_open_mixed_signed_reply(self):
        a = self.actor(OpenCodeV2Agent)
        note = '先看文档\n  保留空格 '
        card = await self.answer(a._form(mixed()), [[2], note])
        self.assertEqual(card[0]['h'], '项目访问设置')
        self.assertEqual([q['q'] for q in card], ['选择访问模式', '备注'])
        self.assertEqual([o['l'] for o in card[0]['o']], ['只读', '允许编辑'])
        a.client.request.assert_awaited_once_with('POST', '/api/session/s/form/frm_1/reply',
                                                 {'answer': {'mode': 'w', 'note': note}})

    async def test_open_unrepresentable_shows_visible_text_only(self):
        a = self.actor(OpenCodeV2Agent)
        form = mixed()
        form['fields'] += [dict(type='string', key='hidden', title='私有字段', hidden=True),
                           dict(type='unknown', key='x', title='其他', description='补充说明')]
        await a._form(form)
        text = a.local_only.call_args.args[0]
        for label in ('项目访问设置', '选择访问模式', '只读', '允许编辑', '备注', '其他', '补充说明'):
            self.assertIn(label, text)
        self.assertNotIn('私有字段', text)
        self.assertNotIn('frm_1', a.q_sent)
        a.client.request.assert_awaited_once_with('DELETE', '/api/session/s/form/frm_1')

    async def test_open_invalid_keys_and_sensitive_input_never_post(self):
        a = self.actor(OpenCodeV2Agent)
        self.host.question = AsyncMock(return_value=('answer', [[1], 'note']))
        for key in ('mode', '', None, 'password'):
            form = mixed()
            form['fields'][1]['key'] = key
            await a._form(form)
            self.host.question.assert_not_awaited()
            a.local_only.assert_called_once()
            a.client.request.assert_awaited_once_with('DELETE', '/api/session/s/form/frm_1')
            a.local_only.reset_mock()
            a.client.reset_mock()

    async def test_open_multiselect_and_text_keep_original_order_and_descriptions(self):
        a = self.actor(OpenCodeV2Agent)
        form = mixed()
        mode, note = form['fields']
        mode.update(type='multiselect', description='可选多项')
        mode['options'][0]['description'] = '按 token 数量计'
        form['fields'] = [note, mode]
        self.host.question = AsyncMock(return_value=('answer', ['说明', [1, 2]]))
        await a._form(form)
        card = self.host.question.await_args.args[0]
        self.assertTrue(card[1]['m'])
        self.assertEqual(card[1]['q'], '选择访问模式\n可选多项')
        self.assertEqual(card[1]['o'][0]['d'], '按 token 数量计')
        a.client.request.assert_awaited_once_with('POST', '/api/session/s/form/frm_1/reply',
                                                 {'answer': {'note': '说明', 'mode': ['r', 'w']}})

    async def test_open_text_placeholder_is_not_an_answer(self):
        a = self.actor(OpenCodeV2Agent)
        self.host.question = AsyncMock(return_value=('answer', [[2], [1]]))
        await a._form(mixed())
        a.client.request.assert_awaited_once_with('DELETE', '/api/session/s/form/frm_1')
        a.local_only.assert_called_once()
        self.assertNotIn('frm_1', a.q_sent)

    async def test_open_session_change_never_retargets(self):
        a = self.actor(OpenCodeV2Agent)
        async def switch(*args, **kw):
            a.sid = 'other'
            return 'answer', [[2], 'note']
        self.host.question = AsyncMock(side_effect=switch)
        await a._form(mixed())
        await a._form(mixed())
        self.host.question.assert_awaited_once()
        a.client.request.assert_not_awaited()

    async def test_open_cancel_timeout_research_and_withdrawal(self):
        a = self.actor(OpenCodeV2Agent)
        for outcome in ('cancel', 'timeout'):
            self.host.question = AsyncMock(return_value=(outcome, None))
            await a._form(mixed())
            self.host.question.assert_awaited_once()
            a.client.request.assert_awaited_once_with('DELETE', '/api/session/s/form/frm_1')
            a.client.reset_mock()

        async def withdrawn(card, gone, **kw):
            gone.set_result(True)
            return 'answer', [[1], 'late']
        self.host.question = AsyncMock(side_effect=withdrawn)
        await a._form(mixed())
        a.client.request.assert_not_awaited()
        self.host.question.reset_mock()
        a.research = True
        await a._form(mixed())
        self.host.question.assert_not_awaited()
        a.local_only.assert_not_called()
