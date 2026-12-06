"""0.31.1 N4 (security review SECURITY-031 of the revoke-log flood fix): host.log keeps the revocation epoch.

Before, State.LOG_FIELDS dropped `epoch`, so the per-credential and summary lines on disk carried only `phase` /
`result` + `count`: host.log could not say which epoch a revocation belonged to, and the revocation journal is overwritten.
Now the integer epoch is written; a non-integer value is dropped, and the credential fingerprint (or actor / target) never
reaches the disk. Reads the real host.log, not the arguments handed to State.log.
"""
import _hermetic  # noqa: F401
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from agentj import credential_revoke as cr, cloud, diskq, wire, serve
from agentj.state import State


class RevokeLogEpochOnDisk(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='aj-0311-epoch-'); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'; self.home.mkdir()
        old = os.environ.get('HOME'); os.environ['HOME'] = str(self.home)
        self.addCleanup(lambda: os.environ.__setitem__('HOME', old) if old is not None else os.environ.pop('HOME', None))
        self.st = State(self.home / 's'); self.st.init()
        self.host = wire.b64u(b'h' * 16)
        cloud._write_cloud_file(self.st, {'api': 'https://agentj.app/api', 'host_id': self.host,
                                          'tenant': {'slug': 'p490qa', 'name': 'QA'}, 'linked_at': 1, 'last_seq': 0, 'via': 'code'})
        self.h = serve.Host(self.st, events='jsonl', read_stdin=False)
        self.h._drop_device = AsyncMock()

    def device(self, name):
        cred = wire.b64u(os.urandom(32)); pub = os.urandom(32)
        self.st.pair_device(pub, name, os.urandom(32)); self.st.set_passkey(pub, {'id': cred, 'sc': 0})
        return 'm.agentj.app:' + cr.fingerprint(cred)

    def disk(self, ev='credential_revoke'):
        diskq.flush()
        rows = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if x.strip()]
        return [r for r in rows if r.get('ev') == ev]

    async def test_applied_lines_carry_the_integer_epoch_and_no_fingerprint(self):
        fa = self.device('a'); fb = self.device('b'); self.device('kept')
        await self.h.credential_revocations.apply({'host': self.host, 'epoch': 7, 'fingerprints': [fa, fb], 'queries': []})
        rows = self.disk()
        per = [r for r in rows if r.get('phase') == 'applied']
        summary = [r for r in rows if r.get('result') == 'applied']
        self.assertEqual([r['epoch'] for r in per], [7, 7])
        self.assertEqual([(r['epoch'], r['count']) for r in summary], [(7, 2)])
        text = self.st.log_path.read_text()
        for fp in (fa, fb):
            self.assertNotIn(fp.rsplit(':', 1)[1], text)
            self.assertNotIn(fp.rsplit(':', 1)[1][:8], text)
        for r in rows:
            self.assertFalse({'fingerprint', 'actor', 'target'} & r.keys(), r)
            self.assertIs(type(r.get('epoch', 0)), int)

    async def test_failed_lines_carry_the_integer_epoch_and_no_fingerprint(self):
        fa = self.device('a')
        q = {'host': self.host, 'epoch': 9, 'fingerprints': [fa], 'queries': []}
        rv = self.h.credential_revocations
        rv.poll = lambda link, seq, post=None: (200, {'snapshot': 'signed'})
        rv.apply = AsyncMock(side_effect=OSError('disk full'))
        with patch.object(cr, 'snapshot', lambda *a, **k: q), self.assertRaises(OSError):
            await rv.sync()
        rows = self.disk()
        self.assertEqual([(r.get('phase'), r.get('epoch')) for r in rows], [('failed', 9)])
        self.assertFalse({'fingerprint', 'actor', 'target'} & rows[0].keys(), rows[0])
        text = self.st.log_path.read_text()
        self.assertNotIn(fa.rsplit(':', 1)[1], text)
        self.assertNotIn(fa.rsplit(':', 1)[1][:8], text)

    def test_only_an_integer_epoch_is_written(self):
        self.st.log('credential_revoke', epoch=3, result='applied', count=1)
        for bad in ('3', 3.0, True, None, [3], {'n': 3}, 'm.agentj.app:abcdef0123456789'):
            self.st.log('credential_revoke', epoch=bad, result='applied', count=1)
        rows = self.disk()
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0]['epoch'], 3)
        self.assertEqual([r.get('epoch', 'absent') for r in rows[1:]], ['absent'] * 7)
        self.assertNotIn('abcdef0123456789', self.st.log_path.read_text())


if __name__ == '__main__':
    unittest.main()
