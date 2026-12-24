"""P557 / P562: an owner channel is answered where it was asked, with that channel's own attachments. Face ID steps go to a
Web App card whichever channel asked.

- a file the reply names → Telegram sendDocument / WeChat file item / mail attachment, path dropped from the words;
- Face ID: the avatar's step goes through host.ask with its origin and the stricter passkey requirement, the channel only
  hears where to confirm, the result comes back in the same turn.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from agentj import media, owner_avatar
from agentj.channel_avatar import Reply, attachments, public_reply

PDF = b'%PDF-1.4\n' + b'0' * 2000 + b'\n%%EOF\n'
PNG = b'\x89PNG\r\n\x1a\nfixture'


class FaceId(unittest.TestCase):
    def test_avatar_step_needs_the_web_app_card_with_passkey_and_the_result_returns(self):
        seen = {}

        async def ask(tool, tool_input, gone=None, **kw):
            seen.update(tool=tool, **kw)
            await asyncio.sleep(0.05)
            return {'behavior': 'allow'}
        told = []
        with patch.object(owner_avatar, 'CARD_NOTICE_AFTER', 0.01):
            out = asyncio.run(owner_avatar.ask_for(NS(ask=ask), '来自 Telegram 分身', lambda: told.append(1), 'Bash',
                                                   {'command': 'security delete-generic-password x'}, require_passkey=True,
                                                   batch=True))
        self.assertEqual(out, {'behavior': 'allow'})
        self.assertEqual((seen['avatar'], seen['require_passkey']), ('来自 Telegram 分身', True))
        self.assertNotIn('batch', seen)                          # an avatar never takes a batch grant
        self.assertEqual(told, [1])                               # the channel hears 「去网页确认」 once


class _Owner(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from _testtmp import TEST_TMP
        from agentj.state import State
        from agentj.external_channels import ExternalChannels
        from agentj.peer_guard import SecretIndex
        self.tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(self.tmp.cleanup)
        self.st = State(Path(self.tmp.name) / 'state'); self.st.init()
        self.work = Path(self.tmp.name) / 'work'; (self.work / 'out').mkdir(parents=True)
        (self.work / 'out/report.pdf').write_bytes(PDF)
        (self.work / 'out/cat.png').write_bytes(PNG)
        self.pages = []

        def hist_add(src, reply='', end='done', card=None):
            self.pages.append((src, reply))
            return {'id': len(self.pages)}
        self.host = NS(st=self.st, agent_cfg={'kind': 'claude', 'dir': str(self.work)}, preferences={}, lang='zh',
                       stopped=lambda: False, agent_notice=MagicMock(), _bg=MagicMock(), hist=NS(turns={}),
                       hist_add=hist_add, channel_media=MagicMock(), agent=NS(submit=MagicMock(), cur_send=None),
                       media=media.Media(self.st, str(self.work)))
        self.channel = ExternalChannels(self.host)
        self.channel.index = SecretIndex()
        self.channel.open_card = MagicMock()

    async def asyncTearDown(self):
        self.channel.closed = True
        await self.channel.sessions.stop_all()
        self.channel.store.close()


class MailOwner(_Owner):
    async def test_mail_reply_carries_its_file(self):
        reply = Reply('附上报告。', (), [('report.pdf', 'application/pdf', PDF)])
        from agentj import mail
        m = mail.Mail.__new__(mail.Mail)
        m.host, m.st, m.lang, m.password = self.host, self.st, lambda: 'zh', lambda cfg: 'pw'
        m.log = m.count = m.note = lambda *a, **k: None
        cfg = mail.blank_config()
        cfg.update(enabled=True, generation='g', allow=[{'addr': 'owner@example.com', 'role': 'owner'}], reply_per_hour=10)
        route = {'to': 'owner@example.com', 'role': 'owner', 'verified': True, 'explicit_owner': True, 'gen': 'g', 'subject': 's', 'state': 'awaiting'}   # P562: a verified owner route
        built = {}

        def build(cfg_, route_, body, name, lang, files):
            built.update(body=body, files=files)
            raise RuntimeError('stop')
        with patch.object(mail, 'read_config', return_value=cfg), \
                patch.object(mail, 'read_state', return_value={'routes': {'1': route}, 'hour': {}, 'sent': []}), \
                patch.object(mail, 'save_state'), patch.object(mail, 'build_reply', build), \
                patch('agentj.owner_route.divert', AsyncMock(return_value=(str(reply), {}))), self.assertRaises(RuntimeError):
            await m.reply(1, reply)
        self.assertEqual([f[0] for f in built['files']], ['report.pdf'])


class WeChatOwner(_Owner):
    async def test_main_answer_sends_the_file_item(self):
        """P562 (#337): the owner's WeChat message is answered by the main conversation; a file its answer names goes to WeChat
        as a file message, the path dropped from the words."""
        from agentj import wechat_protocol as protocol
        from agentj.wechat import WeChat
        from test_p501_wechat import ACCOUNT, Transport
        c = WeChat(self.host)
        c.index = self.channel.index; c.store.data['account'] = dict(ACCOUNT)
        c.open_card = MagicMock(); c.publish = lambda: None
        self.host._accept = AsyncMock(return_value=NS(turn=31))
        tr = Transport([{}, {}]); api = protocol.API(ACCOUNT, tr)
        c.api_factory = lambda *_a: api
        try:
            with patch.object(protocol.Media, 'upload', return_value={'type': 4, 'file_item': {'fixture': True}}) as upload:
                await c.receive(api, {'from_user_id': 'owner', 'message_type': 1, 'message_id': 9, 'context_token': 'fixture',
                                      'item_list': [{'type': 1, 'text_item': {'text': '做个 PDF 发我'}}]}, c.store.data['generation'])
                self.assertEqual(self.host._accept.call_args.args[0].source_kind, 'wechat')
                self.assertFalse(tr.calls)
                c.completed({'id': 31, 'src': {'k': 'wechat'}, 'reply': {'text': f'做好了，PDF 在 {self.work}/out/report.pdf'}, 'end': 'done'})
                await asyncio.gather(*list(c.card_tasks))
            self.assertEqual(upload.call_args.args[1], {'type': 4, 'file_item': {'file_name': 'report.pdf'}})
            self.assertEqual(upload.call_args.args[2], PDF)
            sent = [json.loads(call[0][3])['msg']['item_list'][0] for call in tr.calls]
            self.assertEqual([item['type'] for item in sent], [4, 1])
            self.assertEqual(sent[1]['text_item']['text'], '做好了')
            c.open_card.assert_not_called()
        finally:
            c.closed = True; c.store.close()


class TelegramDelivery(unittest.IsolatedAsyncioTestCase):
    async def test_owner_chat_is_the_main_conversation(self):
        import test_p118_telegram as fixture
        base = fixture._Base(); base.setUp()
        try:
            base.host.external_channels = NS(receive_owner=AsyncMock(return_value=Reply('报告在这里。', (),
                                                                                     [('report.pdf', 'application/pdf', PDF)])))
            self.assertTrue(await base.t.incoming(fixture.msg('发报告'), base.cfg))
            base.host.external_channels.receive_owner.assert_not_awaited()
            base.host._accept.assert_awaited_once()     # its answer (and the files it names) go back via Telegram.completed
        finally:
            base.doCleanups()


class Pieces(unittest.TestCase):
    def test_file_only_reply_gets_a_caption(self):
        self.assertEqual(public_reply('/work/out/report.pdf', (), 'zh', [('report.pdf', 'application/pdf', PDF)]), '文件在这里。')
        self.assertEqual(public_reply('/work/out/report.pdf', (), 'en', [('report.pdf', 'application/pdf', PDF)]), 'Here is the file.')

    def test_attachments_need_a_media_root(self):
        self.assertEqual(attachments(NS(), '/work/out/report.pdf'), ([], [], [], []))


if __name__ == '__main__':
    unittest.main()
