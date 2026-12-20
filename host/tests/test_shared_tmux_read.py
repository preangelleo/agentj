"""Read-only tmux fixtures. Never resolve or contact the developer's tmux server."""
import _hermetic  # noqa: F401
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from _testtmp import TEST_TMP
from agentj import fence, shared_tmux_read as reader
from agentj.core import process_evidence


class Match(unittest.TestCase):
    def test_only_one_live_foreground_pane(self):
        pane = "%2 91 /dev/pts/3 0 0 0 0"
        self.assertEqual(reader._pane(pane, 91, "/dev/pts/3"), "%2")
        for rows in (pane + "\n" + pane, pane.replace(" 91 ", " 19 "), pane.replace("/3", "/4"),
                     pane + "\n%4 91 /dev/pts/3 1 0 0 0", pane.replace("%2", "invalid"),
                     pane[:-1] + "1", pane[:-3] + "1 0", pane[:-5] + "1 0 0", pane[:-7] + "1 0 0 0"):
            self.assertIsNone(reader._pane(rows, 91, "/dev/pts/3"))

    def test_detached_and_background_are_not_current(self):
        with patch.object(reader, "_output") as out:
            for ps in ("22 32 pts/3 S", "22 22 ? R", "22 22 pts/3 T", "22 22 pts/3 Z", ""):
                out.return_value = ps
                self.assertIsNone(reader._tty(22))
            out.return_value = "22 22 pts/3 S"
            self.assertEqual(reader._tty(22), "/dev/pts/3")

    def test_no_untrusted_socket(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as root:
            named = Path(root) / "default"
            named.touch()
            with patch.object(reader, "_default_socket", return_value=named), patch.object(reader, "_output") as out:
                self.assertIsNone(reader.read({"pid": os.getpid(), "sessionId": "fixture",
                                               "procStart": process_evidence.row(os.getpid())[2]}))
                out.assert_not_called()


class PrivateServer(unittest.TestCase):
    def test_isolated_read_and_revalidate(self):
        try:
            tmux = fence.exe("tmux")
        except OSError:
            self.skipTest("no trusted system tmux")
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as root:
            sock = Path(root) / "default"
            env = {"HOME": root, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "TERM": "xterm"}
            def run(*args):
                return subprocess.run([tmux, "-S", str(sock), "-f", "/dev/null", *args], env=env,
                                      capture_output=True, text=True, check=True, timeout=5).stdout
            with patch.object(reader, "_default_socket", return_value=sock):
                run("new-session", "-d", "-x", "90", "-y", "5", "printf '❯ 1. Test fixture\\n'; exec sleep 30")
                try:
                    sock.chmod(0o660)  # default -L socket in a private 0700 directory
                    pid = int(run("list-panes", "-F", "#{pane_pid}").strip())
                    session = dict(pid=pid, procStart=process_evidence.row(pid)[2], sessionId="fixture")
                    deadline = time.monotonic() + 2
                    while True:
                        text, route = reader.read(session)
                        if text.strip() or time.monotonic() >= deadline:
                            break
                        time.sleep(.02)
                    self.assertEqual(route[:4], ("tmux", tmux, str(sock), "%0"))
                    self.assertEqual(text, "❯ 1. Test fixture" + "\n" * 5)
                    self.assertTrue(reader.revalidate(session, route, text, lambda: True))
                    self.assertFalse(reader.revalidate(session, route, text, lambda: False))
                    self.assertFalse(reader.revalidate(session, route, text + "change", lambda: True))
                    self.assertFalse(reader.revalidate(dict(session, sessionId="another"), route, text, lambda: True))
                    self.assertIsNone(reader.read(dict(session, procStart="stale")))
                    run("set-window-option", "synchronize-panes", "on")
                    self.assertIsNone(reader.read(session))
                finally:
                    run("kill-server")
