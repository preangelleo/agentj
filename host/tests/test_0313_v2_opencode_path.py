"""0.31.13 V2 (QA 0.31.12 e2e): the Default Agent's two OpenCode lookups agree inside serve's narrowed PATH, the service
environment pins OpenCode like the other harnesses, and an unavailable stand-in announces nothing (no 「先帮你处理」 followed
by 「不可用」)."""
import _hermetic  # noqa: F401
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import default_agent as da, fallback
from test_0312_r2_default_agent import Base, Host, owner_agent

HOST = Path(__file__).resolve().parents[1]
# The QA repro (reports/qa/0.31.12/e2e-default-agent/repro_free_chain_serve_path.py) as a child: serve's harden_path, then
# the adapter's lookup and P401's free_chain lookup must name the same executable.
REPRO = """
import os, sys
from agentj import fence, fallback
from agentj.binaries import resolve
fence.harden_path()
assert os.environ['PATH'] != os.environ['AGENTJ_OWNER_PATH'], 'serve PATH was not narrowed'
want = resolve('opencode')['path']
exe = fallback.free_chain(None, 'zh', None, prefs={})[0]
print('resolve', want, 'free_chain', exe)
sys.exit(0 if exe and exe == want else 1)
"""


class ServePath(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=os.environ.get('AGENTJ_TEST_TMP')))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        self.bin = self.tmp / 'ownerbin'
        self.bin.mkdir()
        self.exe = self.bin / 'opencode'
        self.exe.write_text('#!/bin/sh\necho 2.4.5\n')
        self.exe.chmod(0o755)
        (self.tmp / 'home').mkdir()

    def run_repro(self, **extra):
        env = {'HOME': str(self.tmp / 'home'), 'PATH': f'{self.bin}:/usr/bin:/bin', 'LANG': 'C.UTF-8',
               'PYTHONPATH': str(HOST), 'AGENTJ_STATE_DIR': str(self.tmp / 'state'), 'AGENTJ_TEST': '1',
               'XDG_CONFIG_HOME': str(self.tmp / 'config'), 'AGENTJ_OC_FREE_LIST': 'off', 'AGENTJ_UPDATE_URL': 'off', **extra}
        return subprocess.run([sys.executable, '-c', REPRO], env=env, capture_output=True, text=True, timeout=60, cwd=self.tmp)

    def test_unpinned_owner_path_opencode_is_found_by_both(self):
        r = self.run_repro()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(str(self.exe), r.stdout)

    def test_pinned_opencode_is_found_by_both(self):
        r = self.run_repro(AGENTJ_OPENCODE_BIN=str(self.exe), PATH='/usr/bin:/bin')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_one_lookup_function(self):
        from agentj import binaries
        with patch.object(binaries, 'resolve', lambda name, environ=None: {'path': '/x/' + name}):
            self.assertEqual(fallback.free_chain(None, 'zh', None, prefs={'agent': {'fallback_skip': ['deepseek', 'glm']}})[0],
                             '/x/opencode')

    def test_service_environment_pins_owner_path_opencode(self):
        """Install / upgrade (service install, also the upgrade's deferred re-install inside serve) write the OpenCode path
        the same way as every other harness (binaries.ENV → service_env)."""
        from agentj import fence, service
        env = {'HOME': str(self.tmp / 'home'), 'PATH': fence.sys_path()}
        with patch.dict(fence.PATHS, owner=f'{self.bin}:/usr/bin:/bin', serve=fence.sys_path()):
            out, _ = service.service_env(env)
        self.assertEqual(out.get('AGENTJ_OPENCODE_BIN'), str(self.exe))


class NoNoticeWhenUnavailable(Base):
    async def test_no_free_model_announces_nothing(self):
        self.host = h = Host(self.tmp, 'API Error: 429 Too Many Requests')
        a = owner_agent(h)
        with patch.object(da, 'free_model', lambda host: None), \
                patch.object(fallback, 'diagnose', return_value='p401 answer') as diag:
            await fallback.after_failure(h, a)
        diag.assert_called_once()                       # P401 runs as before
        self.assertIsNone(getattr(h, '_da', None))
        self.assertFalse([n for n in h.notices if '默认助手' in n], h.notices)
        self.assertEqual(h.texts, ['p401 answer'])

    async def test_runtime_that_cannot_start_announces_nothing(self):
        self.host = h = Host(self.tmp, 'API Error: 429 Too Many Requests')
        a = owner_agent(h)

        def broken():
            raise OSError('no opencode')
        with patch.object(da, 'adapter_class', broken), patch.object(fallback, 'diagnose', return_value=None):
            await fallback.after_failure(h, a)
        self.assertIsNone(getattr(h, '_da', None))
        self.assertFalse([n for n in h.notices if '默认助手' in n], h.notices)


if __name__ == '__main__':
    unittest.main()
