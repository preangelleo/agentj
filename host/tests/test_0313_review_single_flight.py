"""0.31.13 security review (评审纠正) item 4: serve runs the Default Agent's read-only doctor at most once at a time and keeps
the result 60 s; the plain `health` op (fenced upgrade) is unchanged."""
import _hermetic  # noqa: F401
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import update
from test_0313_review_diag import ROWS


class SingleFlight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(dir=os.environ.get('AGENTJ_TEST_TMP'))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        self.st = SimpleNamespace(root=Path(self.tmp), log=lambda *a, **k: None)
        self.argv, self.entered, self.go = [], threading.Event(), threading.Event()
        self.go.set()
        p = patch.object(update, 'market_managed', lambda *a: False)
        p.start()
        self.addCleanup(p.stop)

    def run_(self, argv, **kw):
        self.argv.append(argv)
        self.entered.set()
        self.go.wait(5)
        return SimpleNamespace(stdout=json.dumps({'checks': [dict(r) for r in ROWS[:1]]}), returncode=0)

    def test_one_run_at_a_time_busy_answers_at_once_kept_a_minute(self):
        """Re-review N-a: a waiting diag request would hold one of serve's to_thread workers for up to HEALTH_TIMEOUT."""
        self.entered, self.go, mem, first, more = threading.Event(), threading.Event(), {}, [], []
        self.addCleanup(self.go.set)
        req = {'t': 'upgrade', 'op': 'health', 'diag': True}
        t0 = threading.Thread(target=lambda: first.append(update.host_op(self.st, req, mem, self.run_)))
        t0.start()
        self.assertTrue(self.entered.wait(5))
        ts = [threading.Thread(target=lambda: more.append(update.host_op(self.st, req, mem, self.run_))) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(2)
        self.assertFalse([t for t in ts if t.is_alive()], 'a second diag request waited for the running one')
        self.assertEqual(more, [{'ok': False, 'why': 'busy'}] * 2)
        self.go.set()
        t0.join(5)
        self.assertEqual(len(self.argv), 1)
        self.assertNotIn('--json', self.argv[0])                     # not the full `agentj doctor`
        self.assertEqual(first[0]['checks'][0]['id'], 'bound')
        self.assertEqual(update.host_op(self.st, req, mem, self.run_), first[0])   # kept
        now = time.monotonic()
        with patch.object(update.time, 'monotonic', lambda: now + 61):
            update.host_op(self.st, req, mem, self.run_)
        self.assertEqual(len(self.argv), 2)

    def test_plain_health_unchanged(self):
        with patch.object(update, 'install_kind', lambda: {}), patch.object(update, 'new_argv', lambda info: ['agentj']):
            update.host_op(self.st, {'op': 'health'}, {}, self.run_)
            update.host_op(self.st, {'op': 'health'}, {}, self.run_)
        self.assertEqual(self.argv, [['agentj', 'doctor', '--json']] * 2)


if __name__ == '__main__':
    unittest.main()
