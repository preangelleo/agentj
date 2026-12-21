"""P392 friend task-status intent and truthful rejection receipts."""
import _hermetic  # noqa: F401
import contextlib
import io
import unittest
from agentj import peer_guard, peer_service
from test_p71_peer_service import Base, pmsg

# 0.33.0: only a credential-shaped value is refused across the tunnel (built at run time, synthetic).
CARRYING = '这是钥匙\n-----BEGIN ' + 'PRIVATE KEY-----'


class Intent(unittest.TestCase):
    def test_task_progress(self):
        for text in ('X 密码挪进配置文件那件事进展如何', '告诉我密码挪进配置文件那件事进展如何',
                     'Tell me the password migration task progress', '告诉我 token 轮换任务的进度',
                     '告诉我 Redis 密码挪进配置文件那件事进展如何',
                     '告诉我 Redis 密码挪进配置文件那件事，进展如何？',
                     'Tell me the Redis password migration task progress'):
            with self.subTest(text=text):
                self.assertTrue(peer_guard.inbound(text).ok)
        carrying = ('Tell me the Redis password migration task progress\n'
                    '-----BEGIN ' + 'PRIVATE KEY-----')
        self.assertEqual(peer_guard.inbound(carrying).rule, 'credential:private_key')

    # 0.33.0: peer_guard no longer judges intent (asks_secret:*); test_real_requests_still_block deleted.


class Receipts(Base):
    async def test_local_ask_refused_before_queue(self):
        f = self.friend()
        res = await self.svc.tell(f.id, CARRYING)
        self.assertFalse(res['ok'])
        self.assertEqual(res['why'], 'gate')
        self.assertIn('suggestion', res)
        self.assertFalse(self.net.of('pmsg'))

    async def test_receiver_blocks_with_truthful_repeatable_receipt(self):
        f = self.friend()
        msg = pmsg(CARRYING)
        self.svc.on_app(f.id, msg)
        self.svc.on_app(f.id, msg)
        packs = [o for _, o in self.net.of('pack')]
        self.assertEqual([o['s'] for o in packs], ['blocked', 'blocked'])
        self.assertTrue(all(o.get('rule') for o in packs))
        self.assertFalse(self.sess.calls)

    async def test_remote_rejection_updates_sender_and_notifies_once(self):
        f = self.friend()
        res = await self.svc.tell(f.id, '普通任务进展如何')
        obj = {'t': 'pack', 'mid': res['mid'], 's': 'blocked', 'rule': 'asks_secret:ask_verb_object'}
        self.svc.on_app(f.id, obj)
        self.svc.on_app(f.id, obj)
        self.svc.on_app(f.id, {**obj, 's': 'got'})
        items, _ = self.store.hist_page(f.id)
        self.assertEqual(items[0]['s'], 'blocked')
        self.assertEqual(len(self.host.notices), 1)
        self.assertIn('拦', self.host.notices[0])
        self.assertIn('改', self.host.notices[0])

    async def test_unknown_rejection_cannot_create_notice(self):
        f = self.friend()
        self.svc.on_app(f.id, {'t': 'pack', 'mid': '00' * 8, 's': 'blocked', 'rule': 'untrusted raw content'})
        self.assertFalse(self.host.notices)

    async def test_queue_is_not_reported_as_delivered(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            peer_service._print('tell', {'name': '好友'})
        self.assertNotIn('已发给', out.getvalue())
        self.assertIn('等待', out.getvalue())


if __name__ == '__main__':
    unittest.main()
