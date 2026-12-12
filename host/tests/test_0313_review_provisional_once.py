"""0.31.13 install chain, security review fix (评审纠正): default_agent.provisional() is one-shot (<state>/default-agent/provisional)
and never creates the working root; an owner who removed the Agent gets nothing at the next serve start.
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


class ProvisionalOneShot(_Tmp):
    def setUp(self):
        super().setUp()
        self.st = State(self.tmp / 's')
        self.st.init(relay='ws://127.0.0.1:1')
        self.root = self.home / 'coding'
        for p in (mock.patch('agentj.working_root.select', lambda st, *a, **k: self.root),
                  mock.patch.object(da, '_v2', lambda: True)):
            p.start()
            self.addCleanup(p.stop)
        self.host = SimpleNamespace(st=self.st, preferences=v9.ON, lang='zh')

    def test_missing_root_is_not_created(self):
        self.assertIsNone(da.provisional(self.host))
        self.assertFalse(self.root.exists())
        self.assertIsNone(self.st.agent_config())

    def test_once_then_never_again(self):
        self.root.mkdir()
        self.assertEqual(da.provisional(self.host)['kind'], 'claude')
        self.assertTrue((self.st.root / 'default-agent' / 'provisional').is_file())
        self.st.set_agent_config(None)                                    # the owner removed the Agent
        self.assertIsNone(da.provisional(self.host))
        self.assertIsNone(self.st.agent_config())


class ServeAfterOwnerRemoval(v9.Serve):
    def test_off_is_unchanged(self):        # covered in test_0313_v9_zero_harness
        pass

    def test_on_first_message_has_an_agent(self):
        pass

    @unittest.skipUnless(shutil.which('bwrap'), 'no bwrap')
    def test_second_start_after_removal_writes_nothing(self):
        self.run_serve(True)
        self.assertEqual(self.st.agent_config()['kind'], 'claude')
        self.st.set_agent_config(None)
        before = self.st.config_path.read_bytes()
        n = len(self.events('default_agent_provisional'))
        self.run_serve(True)
        self.assertIsNone(self.st.agent_config())
        self.assertEqual(len(self.events('default_agent_provisional')), n)
        self.assertEqual(json.loads(self.st.config_path.read_bytes()).get('agent'), json.loads(before).get('agent'))
        self.assertEqual([e.get('agent') for e in self.events('agent_on')], ['claude'])   # the first start only


if __name__ == '__main__':
    unittest.main()
