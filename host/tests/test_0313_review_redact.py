"""0.31.13 security review (评审纠正) item 2: the host rows the Default Agent's doctor gets carry nothing that identifies the
owner — no account slug, peer id, relay userinfo / path, proxy credentials or home path — before they reach the third-party
model."""
import _hermetic  # noqa: F401
import json
import unittest
from unittest.mock import patch

from agentj import doctor
from test_0313_review_diag import ROWS, USER, diag_out


class Redacted(unittest.TestCase):
    def test_rows_carry_nothing_identifying(self):
        with patch.object(doctor, 'run', lambda **kw: [dict(r) for r in ROWS]):
            rows = diag_out()
        text = json.dumps(rows, ensure_ascii=False)
        for x in ('canary', USER, '/home/'):
            self.assertNotIn(x, text)
        by = {r['id']: r for r in rows}
        self.assertEqual(by['bound']['summary'], '已绑定 / bound')
        self.assertEqual(by['friends']['summary'], '已开 / on')
        self.assertEqual((by['friends']['status'], by['friends']['hint']), (doctor.WARN, 'agentj login'))
        self.assertEqual(by['relay']['summary'], '<url> (TLS + WebSocket) · proxy / 代理 <url>')   # credentials → whole URL gone
        self.assertEqual(by['dashboard']['summary'], 'https://dash.example.com:8443 · ok')
        self.assertEqual(by['update']['status'], doctor.FAIL)

    def test_upper_case_scheme_is_a_url_too(self):          # re-review N-b
        row = doctor._c('relay', doctor.OK, 'WSS://u:p@relay.example.com/secret-canary · Https://h.example:8443/x-canary')
        with patch.object(doctor, 'run', lambda **kw: [row]):
            self.assertEqual(diag_out()[0]['summary'], '<url> · https://h.example:8443')


if __name__ == '__main__':
    unittest.main()
