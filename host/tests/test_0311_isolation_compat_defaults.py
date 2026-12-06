"""0.31.1 preflight (vr-0311-preflight2-1206): new-install isolation default off without breaking 0.30.21/0.30.22 updaters.

Those versions check health in the same process after installing a new package: their in-memory schema says
agent.isolation defaults to true, and their preference reader raises `schema/default drift` when the packaged
defaults.json5 disagrees (release.py `0.30.21/0.30.22 defaults compatibility`). The shipped bytes therefore keep the
0.31.0 factory value; readers since 0.31.1 apply the schema default (off), the same way 0.30.23 handled
heartbeat.daily_at. The running setting still comes from the host's committed isolation record (isolation.py).
"""
import _hermetic  # noqa: F401,I001
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentj import preference_data  # noqa: E402

import json5  # noqa: E402

from agentj import preferences  # noqa: E402

PKG = HERE.parent / 'agentj'
CONFIG = PKG / 'config'


def _wheel_dir():
    # Tests run under a fake HOME (_hermetic); the predecessor wheels are read-only inputs in the passwd home.
    named = os.environ.get('AGENTJ_OLD_WHEELS')
    if named:
        return pathlib.Path(named)
    try:
        import pwd
        home = pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError):
        home = os.path.expanduser('~')
    return pathlib.Path(home) / '.cache' / 'r3repro' / 'wheels'


OLD_WHEELS = [_wheel_dir() / ('agentj-%s-py3-none-any.whl' % v) for v in ('0.30.21', '0.30.22')]

# Runs the old package's own `_defaults(raw)` on the given bytes. heartbeat.daily_at is reset to the old schema default
# first: 0.30.22 already rejects the 0.30.23 legacy byte (release.py _COMPAT_CHECK exempts it); this test is about isolation.
_OLD_READER = r'''
import json, sys
import json5
from agentj import preference_data as pd
raw = sys.stdin.read()
doc = json5.loads(raw)
old = pd.SCHEMA.get('heartbeat.daily_at')
if old is not None and isinstance(doc.get('heartbeat'), dict):
    doc['heartbeat']['daily_at'] = old['default']
try:
    out = pd._defaults(json.dumps(doc))
    print(json.dumps({'ok': True, 'isolation': out.get('agent', {}).get('isolation')}))
except RuntimeError as e:
    print(json.dumps({'ok': False, 'error': str(e)}))
'''


class IsolationDefaultBytes(unittest.TestCase):
    def test_shipped_bytes_keep_the_old_factory_value(self):
        raw = json5.loads((CONFIG / 'defaults.json5').read_text())
        self.assertIs(raw['agent']['isolation'], True)

    def test_schema_default_is_off(self):
        schema = json.loads((CONFIG / 'schema.json').read_text())['keys']
        self.assertIs(schema['agent.isolation']['default'], False)

    def test_reader_applies_the_new_install_default(self):
        self.assertIs(preference_data.defaults()['agent']['isolation'], False)

    def test_reader_still_rejects_other_drift(self):
        raw = (CONFIG / 'defaults.json5').read_text().replace('"allow_docker": false', '"allow_docker": true', 1)
        self.assertNotEqual(raw, (CONFIG / 'defaults.json5').read_text())
        with self.assertRaisesRegex(RuntimeError, 'schema/default drift: agent.allow_docker'):
            preference_data._defaults(raw)

    def test_explicit_off_in_defaults_bytes_is_not_reinterpreted(self):
        # Only the exact legacy factory value is mapped; a false byte already equals the schema default.
        raw = (CONFIG / 'defaults.json5').read_text().replace('"isolation": true', '"isolation": false', 1)
        self.assertIs(preference_data._defaults(raw)['agent']['isolation'], False)


class OldReaders(unittest.TestCase):
    """The real 0.30.21 / 0.30.22 reader code: each wheel's own preference_data._defaults against these bytes."""

    def _run(self, wheel, raw):
        with tempfile.TemporaryDirectory() as d:
            pkg = pathlib.Path(d) / 'agentj'
            (pkg / 'config').mkdir(parents=True)
            (pkg / '__init__.py').write_text('')
            with zipfile.ZipFile(wheel) as z:
                for name in ('preference_data.py', 'preference_values.py', 'config/schema.json',
                             'config/defaults.json5'):
                    (pkg / name).write_bytes(z.read('agentj/' + name))
            site = os.path.dirname(os.path.dirname(json5.__file__))
            code = 'import sys; sys.path[:0] = %r\n' % [d, site] + _OLD_READER
            r = subprocess.run([sys.executable, '-I', '-c', code], input=raw, capture_output=True, text=True,
                               timeout=60, cwd=d)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)

    def _wheels(self):
        have = [w for w in OLD_WHEELS if w.is_file()]
        if not have:
            self.skipTest('predecessor wheels not on this machine (release.py check runs the same comparison)')
        return have

    def test_old_readers_accept_the_shipped_bytes(self):
        raw = (CONFIG / 'defaults.json5').read_text()
        for wheel in self._wheels():
            got = self._run(wheel, raw)
            self.assertTrue(got['ok'], f"{wheel.name}: {got.get('error')}")
            self.assertIs(got['isolation'], True, wheel.name)

    def test_old_readers_would_reject_the_new_default_byte(self):
        # The comparison is live: writing the new-install value into the bytes is exactly what broke release check.
        raw = (CONFIG / 'defaults.json5').read_text().replace('"isolation": true', '"isolation": false', 1)
        for wheel in self._wheels():
            got = self._run(wheel, raw)
            self.assertFalse(got['ok'], wheel.name)
            self.assertIn('agent.isolation', got['error'], wheel.name)


class OneReaderOfTheBytes(unittest.TestCase):
    """The legacy byte is only safe while preference_data is the sole parser of defaults.json5."""

    def test_no_other_module_parses_the_defaults_bytes(self):
        bad = []
        for path in sorted(PKG.rglob('*.py')):
            rel = path.relative_to(PKG).as_posix()
            if rel == 'preference_data.py':
                continue
            text = path.read_text(encoding='utf-8')
            if '_DEFAULTS_RAW' in text or re.search(r'\b_defaults\(\s*\w', text):
                bad.append(rel + ': calls the raw reader')
            for m in re.finditer(r"['\"]defaults\.json5['\"]", text):
                if rel != 'update.py':
                    bad.append(rel + ': opens defaults.json5')
        self.assertEqual(bad, [])
        fp = (PKG / 'update.py').read_text(encoding='utf-8')
        self.assertEqual(len(re.findall(r"['\"]defaults\.json5['\"]", fp)), 1)
        self.assertIn('def package_fingerprint', fp)


class OwnerLayer(unittest.TestCase):
    """The owner's choice still wins over the reinterpreted factory default."""

    def test_explicit_owner_on_stays_on(self):
        self.assertIs(preferences.validate({'agent': {'isolation': True}})['agent']['isolation'], True)

    def test_explicit_owner_off_stays_off(self):
        self.assertIs(preferences.validate({'agent': {'isolation': False}})['agent']['isolation'], False)

    def test_no_owner_value_is_the_new_install_default(self):
        self.assertIs(preferences.validate({})['agent']['isolation'], False)


if __name__ == '__main__':
    unittest.main()
