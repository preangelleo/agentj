"""st_oxUoy item 6 (class fix, 0.31.15): `cli.main` called `a.fn(a)` and dropped the result, so every subcommand that
`return`s a failure code exited 0 through the console script (`sys.exit(main())`), `python -m agentj.cli` (host/bin/agentj)
and `python -m jarvis_host.cli`. Contract: an int returned by a handler is the process exit status; None, bool and any
other value stay 0. Foreground `busy run` keeps the historic exit 0 for the job's own failure (test_p262).
"""
import _hermetic  # noqa: F401
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest

HOST_DIR = Path(__file__).resolve().parents[1]
REAL_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


class CliExitCode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='cliexit-')
        base = Path(self.tmp.name)
        self.home = base / 'home'
        self.work = base / 'work'
        for d in (self.home, self.work, base / 'state', base / 'cfg', base / 'data', base / 'cache', base / 'xstate', base / 'run'):
            d.mkdir()
        os.chmod(base / 'run', 0o700)
        self.assertFalse((os.path.realpath(self.home) + os.sep).startswith(REAL_HOME + os.sep))
        self.env = dict(os.environ, HOME=str(self.home), AGENTJ_STATE_DIR=str(base / 'state'), PYTHONPATH=str(HOST_DIR),
                        XDG_CONFIG_HOME=str(base / 'cfg'), XDG_DATA_HOME=str(base / 'data'), XDG_CACHE_HOME=str(base / 'cache'),
                        XDG_STATE_HOME=str(base / 'xstate'), XDG_RUNTIME_DIR=str(base / 'run'),
                        AGENTJ_BOTS_SOCK=str(base / 'no-host.sock'))

    def tearDown(self):
        self.tmp.cleanup()

    def run_py(self, *argv):
        return subprocess.run([sys.executable, *argv], cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60)

    def handler_returns(self, value: str):
        """The console-script entry (`sys.exit(main())`) with a registered subcommand whose handler returns `value`."""
        code = ('import sys\nfrom agentj import cli\n'
                f'cli.cmd_label = lambda a: {value}\n'
                'sys.exit(cli.main(["label"]))\n')
        return self.run_py('-c', code)

    def test_int_return_is_the_exit_status(self):
        for value, want in (('1', 1), ('7', 7), ('2', 2), ('0', 0)):
            with self.subTest(value=value):
                r = self.handler_returns(value)
                self.assertEqual(r.returncode, want, r.stderr)

    def test_none_bool_and_other_values_exit_zero(self):
        for value in ('None', 'True', 'False', '"failed"', '{"ok": False}', '[1]', '1.0'):
            with self.subTest(value=value):
                r = self.handler_returns(value)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_real_failing_command_exits_nonzero_on_every_entry(self):
        # `api list` / `bots list` answer {"ok": false, "why": "host_unavailable"} without a Host and return 1
        for entry in (['-m', 'agentj.cli'], ['-m', 'jarvis_host.cli'],
                      ['-c', 'import sys; from agentj.cli import main; sys.exit(main())']):
            for sub in ('api', 'bots'):
                with self.subTest(entry=entry[1], sub=sub):
                    r = self.run_py(*entry, sub, 'list')
                    self.assertEqual(r.returncode, 1, r.stderr)
                    self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]).get('why'), 'host_unavailable')

    def test_foreground_busy_run_job_failure_keeps_exit_zero(self):
        r = self.run_py('-m', 'agentj.cli', 'busy', 'run', '--label', 'job', '--', sys.executable, '-c', 'raise SystemExit(3)')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_busy_show_unknown_id_exits_nonzero(self):
        r = self.run_py('-m', 'agentj.cli', 'busy', 'show', 'nope')
        self.assertEqual(r.returncode, 1, r.stderr)


if __name__ == '__main__':
    unittest.main()
