"""0313-open ruling 11 (test_script_tools, 7 reds on Olares only): bot script isolation refused every Debian/Ubuntu host.

Olares runs Ubuntu 24.04: its /usr/bin/python3 is statically linked, yet sysconfig reports LIBDIR
/usr/lib/x86_64-linux-gnu and LDLIBRARY libpython3.12.so — a file that is not installed (only the unused
libpython3.12.so.1.0). The runtime probe treated the missing / multiarch library as "no isolation" and raised
script_isolation_unavailable before bwrap ran (measured on the Olares preflight 1796627430385129669 log and a
read-only probe of that host). The sandbox itself (same bwrap argv, no libpython bind) runs there.
These tests replay that probe answer on this machine's real interpreter and the real bwrap; a libpython the
interpreter names outside the system library directories still refuses. Fake HOME / TMPDIR, no network."""
import _hermetic  # noqa: F401
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agentj.bots import script_tools
from agentj.bots.store import BotError

CODE = "import json,os; print(json.dumps({'ok': os.getuid() == 65534}))"


def manifest():
    return dict(kind='script', name='script_sample', description='Synthetic test', code=CODE,
                sha256=hashlib.sha256(CODE.encode()).hexdigest(),
                parameters={'type': 'object', 'properties': {}, 'additionalProperties': False}, response_fields=['ok'])


@unittest.skipUnless(sys.platform == 'linux' and Path('/usr/bin/bwrap').is_file() and Path('/usr/bin/python3').is_file(),
                     'Linux host with /usr/bin/bwrap and /usr/bin/python3')
class ProbeLayouts(unittest.TestCase):
    def run_with_probe(self, libdir, libname):
        real = subprocess.run

        def probe(argv, **kw):
            r = real(argv, **kw)                      # this machine's real interpreter version …
            version = json.loads(r.stdout)[0]
            return subprocess.CompletedProcess(argv, 0, json.dumps([version, libdir, libname]).encode(), b'')
        with patch.object(script_tools.subprocess, 'run', side_effect=probe):   # … with another distribution's layout
            return script_tools.execute(script_tools.definition(manifest(), []), {})

    def test_static_ubuntu_interpreter_reporting_an_uninstalled_libpython_runs_isolated(self):
        # Olares (Ubuntu 24.04): ["3.12", "/usr/lib/x86_64-linux-gnu", "libpython3.12.so"], file absent
        self.assertEqual(self.run_with_probe('/usr/lib/x86_64-linux-gnu', 'libpython3.99.so'), {'ok': True})

    def test_missing_library_in_the_system_directory_runs_isolated(self):
        self.assertEqual(self.run_with_probe('/usr/lib', 'libpython3.99.so'), {'ok': True})

    def test_existing_libpython_outside_system_directories_still_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'libpython3.99.so').write_bytes(b'synthetic')
            with self.assertRaisesRegex(BotError, '^script_isolation_unavailable$'):
                self.run_with_probe(d, 'libpython3.99.so')

    def test_existing_libpython_reached_through_dotdot_still_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'libpython3.99.so').write_bytes(b'synthetic')
            with self.assertRaisesRegex(BotError, '^script_isolation_unavailable$'):
                self.run_with_probe('/usr/lib/../..' + d, 'libpython3.99.so')

    def test_other_library_names_are_never_bound(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'libevil.so').write_bytes(b'synthetic')
            for libdir, libname in ((d, 'libevil.so'), ('/usr/lib', '../libpython3.99.so')):
                with self.subTest(libname=libname):
                    with patch.object(script_tools.subprocess, 'Popen', wraps=subprocess.Popen) as popen:
                        self.assertEqual(self.run_with_probe(libdir, libname), {'ok': True})
                    argv = popen.call_args.args[0]
                    self.assertFalse([a for a in argv if 'libevil' in a or 'libpython' in a], argv)


if __name__ == '__main__':
    unittest.main()
