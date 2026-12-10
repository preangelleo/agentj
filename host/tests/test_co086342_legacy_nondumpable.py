"""co-086342 (2026-12-10), second wall: with the recovery job launched, 0.30.55 → 0.31.5 still stopped at
`maintenance_busy`. The old serve answers idle but has no commit protocol, so restart_systemd takes the legacy path,
whose `_owns_pty` lists /proc/<serve>/fdinfo. serve makes itself non-dumpable (fence.no_dump), and the kernel then
refuses that directory even to the same uid (EACCES): «can't tell» became «busy», every time, for every Linux host
whose serve predates the commit protocol. These tests use the real kernel: a non-dumpable stand-in for the old serve."""
import _hermetic  # noqa: F401
import os
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agentj import restart_gate  # noqa: E402

# The stand-in: non-dumpable like serve; optionally keeps a PTY master for a child on the slave (a phone terminal or
# shared Claude), or a child on plain pipes (an Agent harness).
SERVE = textwrap.dedent("""
    import ctypes, os, pty, subprocess, sys, time
    ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)          # PR_SET_DUMPABLE 0, as fence.no_dump
    kid = None
    if sys.argv[1] == 'pty':
        master, slave = pty.openpty()
        kid = subprocess.Popen(['sleep', '60'], stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
    elif sys.argv[1] == 'pipe':
        kid = subprocess.Popen(['sleep', '60'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
    print('up', flush=True)
    time.sleep(60)
""")

IDLE = {'ok': True, 'agent_status': 'idle', 'asks': 0, 'task_running': None, 'version': '0.30.55'}


def legacy_call(req):     # 0.30.55: no `purpose` in its answer, idle
    return {'ok': True, 'ready': True} if req['cmd'] == 'upgrade_ready' else IDLE


def no_scopes(*args):
    return 'BoundBy=\nConsistsOf=\n'


@unittest.skipUnless(sys.platform.startswith('linux') and Path('/proc/self/fdinfo').is_dir(), 'Linux /proc only')
class NonDumpableLegacyServe(unittest.TestCase):
    def serve(self, mode):
        p = subprocess.Popen([sys.executable, '-I', '-c', SERVE, mode], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (subprocess.run(['pkill', '-P', str(p.pid)]), p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), 'up')
        if mode != 'none':      # the child must be exec'd and visible before the gate looks
            deadline = time.monotonic() + 5
            while not any((t / 'children').read_text().split() for t in Path(f'/proc/{p.pid}/task').iterdir()):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            time.sleep(0.1)
        return str(p.pid)

    def test_precondition_serve_fdinfo_is_closed_to_the_same_uid(self):
        pid = self.serve('none')
        with self.assertRaises(PermissionError):
            list(Path(f'/proc/{pid}/fdinfo').iterdir())

    def test_idle_old_serve_without_a_pty_is_restarted(self):
        for mode in ('none', 'pipe'):
            with self.subTest(child=mode):
                pid = self.serve(mode)
                self.assertTrue(restart_gate.prepare_legacy_restart(
                    legacy_call, no_scopes, 'agentj.service', pid, state=Path('/nonexistent'),
                    read_pid=lambda: pid, poll_call=lambda req, **kw: legacy_call(req)))

    def test_old_serve_holding_a_pty_still_waits(self):
        pid = self.serve('pty')
        self.assertFalse(restart_gate.prepare_legacy_restart(
            legacy_call, no_scopes, 'agentj.service', pid, state=Path('/nonexistent'),
            read_pid=lambda: pid, poll_call=lambda req, **kw: legacy_call(req)))


class ChildrenFileMissing(unittest.TestCase):
    """Security review M1: without CONFIG_PROC_CHILDREN (or on an emulated /proc) a live task has no `children` file;
    «no list» must never read as «no PTY child»."""

    def test_live_task_without_children_file_keeps_the_gate_closed(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / '4242' / 'task' / '4242').mkdir(parents=True)       # serve's task, but no children file
            with mock.patch.object(restart_gate, 'PROC_ROOT', root):
                self.assertTrue(restart_gate._child_on_pty('4242'))


class LauncherReasonIsPlainText(unittest.TestCase):
    """Security review L3: a launcher's stderr line is printed on the owner's terminal; no escape sequences."""

    def test_control_characters_are_replaced(self):
        from agentj import service_recovery
        r = subprocess.CompletedProcess([], 1, stderr=b'Failed \x1b[2J\x1b]0;x\x07to connect\n2nd line')
        said = service_recovery._said('busctl', r)
        self.assertEqual(said, 'busctl: Failed ?[2J?]0;x?to connect')


if __name__ == '__main__':
    unittest.main()
