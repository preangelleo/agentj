"""P562 (#337): a picture in the owner's WeChat reaches the main conversation as an attachment."""
import _hermetic
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

PNG = b'\x89PNG\r\n\x1a\nfixture'


class ChannelPath(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from test_p501b_channels import Runtime
        await Runtime.asyncSetUp(self)
        self.host._post=MagicMock();self.host._send_ready=MagicMock()

    async def asyncTearDown(self):
        from test_p501b_channels import Runtime
        await Runtime.asyncTearDown(self)

    async def test_wechat_picture_reaches_the_main_conversation(self):
        from agentj.wechat_protocol import Media
        from test_p501_wechat import ACCOUNT
        self.channel.store.data['account']=dict(ACCOUNT)
        self.channel.send=AsyncMock()
        msg={'from_user_id':'owner','message_type':1,'message_id':'wechat-image',
             'item_list':[{'type':1,'text_item':{'text':'Look'}},{'type':2,'image_item':{}}]}
        # P562 (#337): the owner's WeChat picture goes to the main conversation as an attachment (no avatar run)
        self.host._accept=AsyncMock(return_value=NS(turn=9))
        with patch.object(Media,'download',return_value=PNG):
            await self.channel.receive(NS(),msg,self.channel.store.data['generation'])
        self.channel.send.assert_not_called()
        blobs=self.host._accept.call_args.kwargs['blobs']
        self.assertEqual([b.kind for b in blobs],['image'])
        self.assertEqual(Path(blobs[0].path).read_bytes(),PNG)
