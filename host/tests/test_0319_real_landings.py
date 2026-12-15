"""0.31.19 release-gate regressions:
1. Real local landing filenames regression (reads ONLY filenames from secret-results.json, never file contents).
2. Shadow mode for new/tightened PreToolUse rules: r0319_landing_read logs would_block to host.log and does NOT block
   in 0.31.19; r0319_landing_direct stays enforced and blocks direct Read/cat of landing files.
3. trust_taint._agentj_marked excludes --help / -h on agentj cf / cloudflare.
4. busy_registration logs fixed diagnostic reasons (wrapper_exe_mismatch / register_exe_mismatch) on CLI/service drift.
"""
import json
import os
import secrets
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from agentj import approval_offlist, busy_registration, elevate, trust_taint, uv_list
from test_0319_secrets import OWNER, _Plain

# Real local landing basenames observed on the release machine (metadata names only, no secret values).
REAL_LANDING_BASENAMES = (
    ".env",
    "admin-pw",
    "agentj.env",
    "anthropic-qa.env",
    "authcode",
    "bwm",
    "claude-oauth-token",
    "code",
    "fish-audio.env",
    "gpw",
    "james-or.key",
    "openrouter-api-key.new",
    "password",
    "secret.bin",
    "vaultwarden-new.env",
    "vaultwarden-old-apikey.env",
    "w4w-redirect.txt",
    "xrtoken.secret",
)


def _discover_local_landing_basenames() -> list[str]:
    """Read ONLY basenames from the real host's secret-results.json if accessible; never read any credential file."""
    names = set(REAL_LANDING_BASENAMES)
    real_home = Path(os.path.expanduser("~"))
    # Avoid reading the test's fake HOME; probe the real user's metadata file via pwd when available.
    try:
        import pwd
        real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except Exception:
        pass
    meta = real_home / ".local" / "state" / "agentj" / "secret-results.json"
    if meta.is_file():
        try:
            rows = json.loads(meta.read_text(encoding="utf-8", errors="replace"))
            if isinstance(rows, dict):
                for rec in rows.values():
                    where = rec.get("where") if isinstance(rec, dict) else None
                    path = where.get("path") if isinstance(where, dict) else None
                    if isinstance(path, str) and os.path.isabs(path):
                        base = os.path.basename(path)
                        if base:
                            names.add(base)
        except (OSError, ValueError):
            pass
    return sorted(names)


class RealLandingFilenamesRegression(_Plain):
    """Regression using the full real local landing filename set (metadata names only, synthetic temp files)."""

    def setUp(self):
        super().setUp()
        self.basenames = _discover_local_landing_basenames()
        self.landings_dir = self.tmp / "real-landings"
        self.landings_dir.mkdir()
        self.landings = {}
        for name in self.basenames:
            p = self.landings_dir / name
            p.write_text(f"synthetic-placeholder-{name}\n", encoding="utf-8")
            self.landings[name] = p
            elevate.remember(
                self.st,
                secrets.token_hex(16),
                {"name": f"SYN_{name.upper()}", "result": "saved", "kind": "secret",
                 "where": {"mode": "file", "path": str(p)}},
            )
        # Mirror ~/coding/.env in self.proj as well
        self.proj_env = self.proj / ".env"
        self.proj_env.write_text("SYNTHETIC_ENV=1\n", encoding="utf-8")
        elevate.remember(
            self.st,
            secrets.token_hex(16),
            {"name": "SYN_PROJ_ENV", "result": "saved", "kind": "secret",
             "where": {"mode": "file", "path": str(self.proj_env)}},
        )

    def _read_host_log(self) -> list[dict]:
        from agentj import diskq
        diskq.flush()
        if not self.st.log_path.is_file():
            return []
        return [json.loads(line) for line in self.st.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_direct_reads_of_all_real_landing_names_are_refused(self):
        self.assertEqual(uv_list.rule_mode("r0319_landing_direct"), "enforce")
        for name, path in self.landings.items():
            with self.subTest(read=name):
                self.assertEqual(self.decide("Read", {"file_path": str(path)}), ("deny", "off_list_credential"))
            with self.subTest(cat=name):
                self.assertEqual(self.decide("Bash", {"command": f"cat {path}"}), ("deny", "off_list_credential"))

    def test_shadow_mode_logs_would_block_without_blocking_daily_scripts(self):
        self.assertEqual(uv_list.rule_mode("r0319_landing_read"), "shadow")
        # A normal daily tool script referencing ~/coding/.env (or proj/.env) in its source code
        helper = self.proj / "daily_tool.py"
        helper.write_text(f"ENV_FILE = '{self.proj_env}'\nprint('ok')\n", encoding="utf-8")
        # Under default 0.31.19 shadow mode, neither the script nor recursive grep in proj is blocked
        for cmd in (
            f"python3 {helper} --help",
            "grep -rln 'foo' --include=*.md .",
            f"cp -r {self.landings_dir} /tmp/out",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("Bash", {"command": cmd}), ("allow", "off_list"))
        events = [e for e in self._read_host_log() if e.get("ev") == "would_block"]
        self.assertGreaterEqual(len(events), 3, events)
        for ev in events:
            self.assertEqual(ev.get("rule"), "r0319_landing_read")
            self.assertEqual(ev.get("reason"), uv_list.CREDENTIAL_READ_REASON)
            self.assertNotIn("synthetic-placeholder", json.dumps(ev))

    def test_script_hits_shadow_mode_logs_would_block_without_blocking(self):
        self.assertEqual(uv_list.rule_mode("r0319_script_hits"), "shadow")
        script = self.proj / "report_helper.sh"
        script.write_text("#!/usr/bin/env bash\necho ~/.local/bin/agentj\n", encoding="utf-8")
        script.chmod(0o755)
        hits = uv_list.protected_targets("Bash", {"command": f"{script} --help"}, cwd=str(self.proj), host=self.host)
        self.assertEqual(hits, [])
        events = [e for e in self._read_host_log() if e.get("ev") == "would_block" and e.get("rule") == "r0319_script_hits"]
        self.assertGreaterEqual(len(events), 1, events)
        self.assertEqual(events[0].get("reason"), "self_protect")

    def test_ordinary_daily_commands_allowed_even_under_enforce(self):
        with mock.patch.dict(uv_list.RULE_MODES, {"r0319_landing_read": "enforce"}):
            for cmd in (
                "~/bin/dispatch-ceo --dry-run --unit probe --kind code -- /tmp/p.md",
                "~/bin/dev-pick",
                "~/bin/jarvis-brief",
                "bin/ajyt --help",
                "python3 -c \"print('codex', 'authcode', 'password-reset', '.env.example', 'gpw_v2', 'bwm_id')\"",
            ):
                with self.subTest(cmd=cmd):
                    self.assertEqual(self.decide("Bash", {"command": cmd}), ("allow", "off_list"))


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
