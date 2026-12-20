"""vr-0324-dev-1218: a withdrawn choice and opaque form data stay on the host."""
import _hermetic  # noqa: F401
import asyncio
import unittest

import test_harness_forms as forms
import test_shared_read_dialog as read
from agentj import card_turn


class Withdrawn(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = read.Paired.asyncSetUp
    card = read.Paired.card
    tap = read.Paired.tap

    async def test_withdraw_before_signed_key(self):
        await self.desk.poll()
        q = await self.card(self.desk.task)
        self.assertTrue(card_turn.owner_said(self.h, '撤回'))
        self.tap(q, 1)
        await self.desk.task
        self.send.assert_not_called()

    async def test_withdraw_before_signed_hook_allow(self):
        event = dict(session_id='fixture', hook_event_name='PermissionRequest', tool_name='Read',
                     tool_input={'file_path': read.PATH}, _agentj_gone=asyncio.get_running_loop().create_future())
        task = asyncio.create_task(self.a.hook_event(event))
        q = await self.card(task)
        self.assertTrue(card_turn.owner_said(self.h, '撤回'))
        self.tap(q, 4)
        self.assertEqual(await task, {})
        self.send.assert_not_called()


class Fallback(unittest.IsolatedAsyncioTestCase):
    actor = forms.Forms.actor

    def show(self, p):
        a = self.actor(forms.CodexAgent)
        a.tid = p['threadId'] = 'thread'
        a._dispatch_request(dict(id=8, method='mcpServer/elicitation/request', params=p))
        a._answer.assert_called_once_with(8, {'action': 'decline'})
        return '\n'.join(call.args[0] for call in a.local_only.call_args_list)

    def test_too_many_fields_keep_only_visible_text(self):
        p = forms.elicitation(oneOf=[dict(title='只读', const='internal-r'),
                                     dict(title='编辑', const='internal-w')], default='internal-default')
        p['requestedSchema']['properties'].update(
            role=dict(enum=['internal-role'], enumNames=['访客'], title='身份'),
            other=dict(hidden=True, title='internal-hidden'),
            another=dict(writeOnly=True, title='internal-private'),
            last=dict(format='password', title='internal-locked'),
            credential=dict(title='internal-sensitive'),
            value=dict(title='密码', enum=['internal-choice']))
        text = self.show(p)
        for visible in ('选择访问模式', '文档权限', '只读', '编辑', '身份', '访客'):
            self.assertIn(visible, text)
        self.assertNotIn('internal-', text)

    def test_oversized_form_never_emits_defaults_or_nested_objects(self):
        p = forms.elicitation(enum=['蓝色', '黄色'], default='internal-' + 'x' * 8200,
                              description={'title': 'internal-meta'})
        text = self.show(p)
        self.assertIn('蓝色', text)
        self.assertIn('黄色', text)
        self.assertNotIn('internal-', text)
