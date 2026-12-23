"""vr-cloud-small-pack2-1223 #2: `agentj login` while the Agent is down waited up to 10 minutes (the binding code's life)
without a word about it.

It now says so first, with the next step — before it asks the server for a code. It does not refuse: binding needs no
running serve (a first install binds before the service exists; test_cloud_flow.test_login_to_bound_then_report).
"""
import _hermetic  # noqa: F401
import argparse
import contextlib
import io
import json
import pathlib
import socket
import tempfile
import threading
import unittest
from unittest import mock

from agentj import cli, cloud
from agentj.state import State


class Down(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.st = State(pathlib.Path(tmp.name) / "s")
        self.st.init(relay="ws://127.0.0.1:1")

    def serve(self, answer):
        """A control socket that answers one `status`."""
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(srv.close)
        srv.bind(str(self.st.sock_path))
        srv.listen(1)

        def one():
            c, _ = srv.accept()
            with c:
                self.assertEqual(json.loads(c.makefile().readline())["cmd"], "status")
                c.sendall(json.dumps(answer).encode() + b"\n")
        t = threading.Thread(target=one, daemon=True)
        t.start()
        self.addCleanup(t.join, 10)

    def login(self):
        """What the terminal shows at the moment the code is asked for; from there on the command waits for the owner."""
        out, seen = io.StringIO(), []

        def ask(*_a, **_k):
            seen.append(out.getvalue())
            return {"status": "expired"}
        a = argparse.Namespace(account=None, yes=False, seat=None, seat_file=None, install_code_file=None, paste=False,
                               name=None, api="http://127.0.0.1:1")
        with mock.patch.object(cli, "State", return_value=self.st), mock.patch.object(cloud, "login", side_effect=ask), \
                mock.patch("sys.stdin", io.StringIO()), contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.cmd_login(a)
        self.assertEqual(len(seen), 1, "the binding itself is never refused")
        return seen[0]

    def said(self, text):
        for part in ("Agent 现在没在运行", "agentj doctor --reconnect", "agentj service install", "The Agent is not running"):
            self.assertIn(part, text)

    def test_no_serve(self):
        self.said(self.login())

    def test_serve_runs_but_its_agent_is_down(self):
        self.serve({"ok": True, "agent_status": "down"})
        self.said(self.login())

    def test_a_healthy_host_says_nothing_new(self):
        self.serve({"ok": True, "agent_status": "idle"})
        self.assertEqual(self.login(), "")


if __name__ == "__main__":
    unittest.main()
