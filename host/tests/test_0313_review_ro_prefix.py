"""0.31.13 install chain, security review fix (评审纠正): the R14 install prefix ~/.local/share/agentj-setup/npm is read-only
inside every fence (fence.ro_trees) and is not a binaries.trees() pin tree.
Runs under a throw-away HOME, XDG_*_HOME and state; systemctl is stubbed in the serve case."""
import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import test_0313_v9_zero_harness as v9  # noqa: E402

from agentj import binaries, default_agent as da, fence, setup_native  # noqa: E402
from agentj.state import State  # noqa: E402


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='v1rev-', dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / 'home'
        self.home.mkdir()
        (self.tmp / 'bin').mkdir()
        env = {k: v for k, v in os.environ.items() if k.startswith('AGENTJ_') and not k.endswith('_BIN')}
        env.update(PATH=f"{self.tmp / 'bin'}:/usr/bin:/bin", HOME=str(self.home), LANG='C.UTF-8',
                   **{f'XDG_{k}_HOME': str(self.tmp / 'xdg' / k.lower()) for k in ('CONFIG', 'DATA', 'STATE', 'CACHE')})
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)


class SetupPrefixReadOnly(_Tmp):
    def test_prefix_is_a_read_only_tree_not_a_pin_tree(self):
        npm = self.home / binaries.SETUP
        self.assertNotIn(str(npm), fence.ro_trees(str(self.home)))       # absent → nothing
        (npm / 'bin').mkdir(parents=True)
        (npm / 'bin' / 'claude').write_text('#!/bin/sh\necho 2.1.341\n')
        (npm / 'bin' / 'claude').chmod(0o755)
        self.assertIn(os.path.realpath(npm), fence.ro_trees(str(self.home)))
        self.assertNotIn(os.path.realpath(npm), [t for _, t in binaries.trees()])   # pin_dir never walks it
        self.assertIsNone(binaries.pin_dir('claude'))

    @unittest.skipUnless(shutil.which('bwrap'), 'no bwrap')
    def test_fence_argv_ro_binds_the_prefix(self):
        npm = self.home / binaries.SETUP
        (npm / 'bin').mkdir(parents=True)
        (self.tmp / 'state').mkdir(mode=0o700)
        st = State(self.tmp / 'state')
        a = fence.bwrap_argv(st, str(self.home), home=str(self.home))
        p = os.path.realpath(npm)
        self.assertIn(['--ro-bind', p, p], [a[i:i + 3] for i in range(len(a))])
        last = max(i for i in range(len(a) - 2) if a[i + 1] == p and a[i] in ('--bind', '--ro-bind'))
        self.assertEqual(a[last], '--ro-bind')                            # nothing binds it writable afterwards


if __name__ == '__main__':
    unittest.main()
