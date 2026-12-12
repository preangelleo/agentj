"""0.31.13 install chain, security review fix (评审纠正): setup_native.worker('install') keeps an existing executable only when it
is the owner's (outside the prefix); a file found only in the prefix is installed over from the official source.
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

from test_0313_review_ro_prefix import _Tmp  # noqa: E402
from agentj import binaries, default_agent as da, fence, setup_native  # noqa: E402
from agentj.state import State  # noqa: E402


class WorkerInstallsOverPrefixFile(_Tmp):
    def run_worker(self, cli='claude'):
        calls, edits = [], []

        def fake_install(cli, source, prefix, scratch):
            calls.append((cli, source, str(prefix)))
        with mock.patch('agentj.setup_packages.install', fake_install), \
                mock.patch('agentj.setup_env.env_edit', lambda path, put, *a: edits.append(put)), \
                mock.patch.dict(os.environ, {'AGENTJ_SERVICE_NAME': 'agentj-revtest'}):
            rc = setup_native.worker(['install', str(self.tmp / 'state'), str(self.tmp / 'scratch'), cli, 'official'])
        return rc, calls, edits

    def plant(self, where, cli='claude'):
        where.mkdir(parents=True, exist_ok=True)
        (where / cli).write_text('#!/bin/sh\necho 9.9.9\n')
        (where / cli).chmod(0o755)

    def test_planted_prefix_file_is_installed_over(self):
        self.plant(self.home / binaries.SETUP / 'bin')
        rc, calls, edits = self.run_worker()
        self.assertEqual(rc, 0)
        self.assertEqual([c[:2] for c in calls], [('claude', 'official')])   # the official install ran
        self.assertEqual(edits, [{binaries.ENV['claude']: str(self.home / binaries.SETUP / 'bin' / 'claude')}])

    def test_owner_executable_on_path_is_kept(self):
        self.plant(self.tmp / 'bin')
        rc, calls, edits = self.run_worker()
        self.assertEqual((rc, calls, edits), (0, [], []))


if __name__ == '__main__':
    unittest.main()
