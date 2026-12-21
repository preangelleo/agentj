"""P513k static shell resolution; classify only, never run shell inputs.

0.33.0 zero-intercept: the Jev gray floor is removed; static_shell.resolve stays for the native-delete audit."""
import _hermetic
import unittest
from agentj import danger
from agentj.static_shell import resolve


class ShellMatrix(unittest.TestCase):
    def test_danger_survives_each_operator(self):
        for suffix in ('; pwd', ' && pwd', ' || pwd', ' | cat', ' & pwd',
                       ' > out', ' >> out', ' 2>&1', ' < input'):
            command = 'X=rm; $X old' + suffix
            with self.subTest(command=command):
                self.assertIn('delete.rm', danger.classify('Bash', {'command': command}).rules)

    def test_spans_quotes_and_continuations(self):
        for raw, expected in (
            ('OUT=.env; PY=python3 > $OUT', 'OUT=.env; PY=python3 > .env'),
            ('PY=python3; $PY > "$PY.log"', 'PY=python3; python3 > "python3.log"'),
            ('PY=python3; $P\\\nY -m pytest', 'PY=python3; python3 -m pytest'),
            ("PY=python3; echo '$PY; && |' \\$PY", "PY=python3; echo '$PY; && |' \\$PY"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(resolve(raw), expected)


class ClassifyCLI(unittest.TestCase):
    def test_module_is_read_only_and_ignores_ambient_interpreter(self):
        import json
        import os
        from pathlib import Path
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'must-not-exist'
            command = f'PY=python3; printf ok > {marker}; $PY -m pytest'
            def probe(cmd):
                result = subprocess.run(
                    [sys.executable, '-m', 'agentj.static_shell', '--classify', cmd],
                    cwd=Path(__file__).resolve().parents[1],
                    env={**os.environ, 'PY': 'python3'}, capture_output=True, text=True, check=True)
                return json.loads(result.stdout)
            result = probe(command)
            self.assertFalse(result['danger'])
            self.assertIn('python3 -m pytest', result['resolved'])
            self.assertFalse(marker.exists())
            self.assertEqual(probe('$PY -m pytest')['resolved'], '$PY -m pytest')  # ambient PY is not read
