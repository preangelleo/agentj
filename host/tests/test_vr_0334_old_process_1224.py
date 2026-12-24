"""vr-0334-integ1-1224: an upgrade replaces the files under a running older Agent J. The new files it then loads stand beside the
old modules it has in memory, which lack the names 0.33.4 added. `.jarvis/test_release_compat_upgrade_1223.py` finds such imports
against two published wheels; here the new files are really loaded beside modules without these names."""
import subprocess
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
GONE = {"shared_hook": ("NATIVE_PEER_PREFIX", "NATIVE_PEER_SUFFIX", "unwrap", "digest", "STOPPED"),
        "provenance": ("OWNER_KINDS",), "codex_steer": ("RETRIES",)}
CODE = """
import importlib, sys
from agentj import {mods}
want = shared_hook.NATIVE_PEER_PREFIX, shared_hook.NATIVE_PEER_SUFFIX, provenance.OWNER_KINDS, codex_steer.RETRIES
gone = {gone!r}
for name, attrs in gone.items():
    for a in attrs: delattr(sys.modules['agentj.' + name], a)
sys.modules.pop('agentj.' + {new!r}, None)
m = importlib.import_module('agentj.' + {new!r})
{check}
print('ok')
"""


class OldModulesInMemory(unittest.TestCase):
    def load(self, new, check):
        code = CODE.format(mods=", ".join(GONE), gone=GONE, new=new, check=check)
        r = subprocess.run([sys.executable, "-c", code], cwd=HOST, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr[-600:])

    def test_the_turn_origin_module(self):
        self.load("shared_turn_origin", "p, q = want[:2]\nassert (m.NATIVE_PEER_PREFIX, m.NATIVE_PEER_SUFFIX) == (p, q)\n"
                  "assert m.unwrap(p + 'x' + q) == 'x' and m.unwrap(p + 'x') == p + 'x'")

    def test_the_queue_module(self):
        self.load("queue_drop", "assert m.OWNER_KINDS == want[2]")


if __name__ == "__main__":
    unittest.main()
