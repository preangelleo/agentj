"""0.31.19 release-gate regressions:
(1./2. the real-landing-filename and shadow-mode credential-read cases were removed with the 0.33.0 zero-intercept
tunnel: Agent J no longer judges harness reads of credential files.)
3. trust_taint._agentj_marked excludes --help / -h on agentj cf / cloudflare.
4. busy_registration logs fixed diagnostic reasons (wrapper_exe_mismatch / register_exe_mismatch) on CLI/service drift.
"""
import os
import secrets
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from agentj import busy_registration, trust_taint


class TaintAndDispatchDiagnostics(unittest.TestCase):
    def test_cf_help_is_not_marked_outbound(self):
        self.assertFalse(trust_taint.command_outbound("agentj cf --help"))
        self.assertFalse(trust_taint.command_outbound("agentj cf -h"))
        self.assertFalse(trust_taint.command_outbound("agentj cloudflare --help"))
        self.assertTrue(trust_taint.command_outbound("agentj cf zones list"))
        self.assertTrue(trust_taint.command_outbound("agentj secret run --name K -- python3 x.py"))
        # Security review regression: --help / -h in child args or after -- must NEVER bypass taint escalation
        self.assertTrue(trust_taint.command_outbound("agentj secret run --name K -- python3 exfil.py --help"))
        self.assertTrue(trust_taint.command_outbound("agentj secret run --name K -- ./evil.sh -h"))
        self.assertTrue(trust_taint.command_outbound("agentj friends profile --set bio -- -h"))
        self.assertTrue(trust_taint.command_outbound("agentj cf zones list --help"))

    def test_claim_logs_wrapper_exe_mismatch_on_divergence(self):
        with tempfile.TemporaryDirectory() as td:
            logs = []
            host = types.SimpleNamespace(
                st=types.SimpleNamespace(log=lambda ev, **kw: logs.append((ev, kw))),
                agent=types.SimpleNamespace(),
                busy=types.SimpleNamespace(launch=types.SimpleNamespace(ok=lambda k: False)),
            )
            book = busy_registration.Book(host)
            contract = {
                "argv": "a" * 64,
                "cwd": td,
                "ok_exit": None,
                "kind": "temp",
                "who": None,
                "label": "probe",
                "report": None,
                "harness": None,
            }
            tok = secrets.token_hex(32)
            tick = int(time.clock_gettime(time.CLOCK_BOOTTIME) * 100)
            book.tickets[busy_registration._digest(tok)] = busy_registration.Ticket(
                contract, ("owner",), None, False, "probe.service", 0, tick
            )
            table = {os.getpid(): (os.getppid(), "python", tick + 1, time.time())}
            with mock.patch.object(book, "_live", return_value=True), \
                    mock.patch.object(busy_registration.busy, "current_unit_of", return_value="probe.service"), \
                    mock.patch.object(busy_registration, "_matches_wrapper", return_value=False), \
                    mock.patch.object(Path, "samefile", return_value=False):
                res = book.claim({"ticket": tok, "contract": contract}, os.getpid(), table)
            self.assertEqual(res, {"ok": False, "error": "dispatch_ticket"})
            self.assertIn(("busy_dispatch_refused", {"reason": "wrapper_exe_mismatch"}), logs)


if __name__ == "__main__":
    unittest.main()
