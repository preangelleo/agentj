"""Inspector regression from check-043.log and check-046.log (baseline ae7fac6d87)."""

import json
import time
import unittest

from agentj import event_inbox, hooks
from test_0313_inbox_digest_boundaries import Fixture
from test_p366_hooks import meta_for

class FullVolume(Fixture):
    async def test_900_successful_webhook_deliveries(self):
        count = 900
        accepted = 0
        start = time.time()
        for i in range(count):
            if i % 450 == 0:
                h = await self.hook(f'fixture-{i//450:02d}')
            self.svc.clock = lambda i=i: start + (i//60)*61
            ident = f'volume-{i:04d}'
            report = {'schema': 'automation-report.v1', 'source': 'automation-report', 'status': 'ok',
                      'event_id': ident, 'unit': f'unit-{i%65:02d}', 'summary': ident + ' ' + '长'*126,
                      'run_url': f'https://example.test/run/{i:04d}/' + 'x'*210}
            body = json.dumps(report, ensure_ascii=False).encode()
            headers, token = hooks.sign_test(h, self.svc.store.keys(h['id'])[0], body)
            headers.pop('X-Request-Id', None)
            code, response = await self.svc.handle(meta_for(h, headers, token), body)
            self.assertEqual((code, response), (200, {'ok': True}))
            accepted += 1
        ib = event_inbox.Inbox(self.host)  # a host restart must not lose the overflow
        self.assertEqual(len(self.host.agent.sent), 0)
        self.assertEqual(ib.run_digest('2026-12-08'), 'queued')
        text = self.host.pages[-1]['text']
        delivered = text.count('volume-')
        print(f'webhook accepted={accepted}, digest queued={len(self.host.agent.sent)}, rows displayed={delivered}, lost={accepted-delivered}', flush=True)
        self.assertEqual(delivered, accepted)
        self.assertEqual(len(self.host.agent.sent), 1)
        self.assertIn('781 条，另有 119 条', text)
        for i in range(count):
            self.assertIn(f'https://example.test/run/{i:04d}/', text)

if __name__ == '__main__':
    unittest.main(verbosity=2)
