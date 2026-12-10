"""vr-cc2341-compat-1210: Claude Code 2.1.341 `claude -p` stops before it continues a session begun on another account
or API key; `--allow-account-switch` lets it continue (2.1.339 refuses the flag as an unknown option, verified 12-10).

Agent J adds the flag only when IT switched between the owner's own registered Claude accounts since the session last
started (#427 `agentj account use`, quota failover): the session's record names registered account A, the active
registered account is B, and the installed Claude Code lists the flag. Never otherwise; a refused switch keeps the old
record; Claude Code's refusal text is a plain notice, not an expired login. Fakes only: a temporary state dir, fake
`claude --help` scripts; no network, no real account.
Rerun: python3 ../../.jarvis/p44-gates.py host-related with P44_HOST_ONLY=test_cc2341_account_switch.
"""
import _hermetic  # noqa: F401
import json
import os
import pathlib
import stat
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from agentj import agent, auth_rescue, claude_account_resume as car
from agentj.state import State

A, B, X = "aaaaaaa1", "bbbbbbb2", "ccccccc3"
SID = "3c7ed432-d9bd-4488-9d8b-53e13cf829f7"
OTHER = "11111111-2222-3333-4444-555555555555"
REFUSAL = ("Nothing was sent: this session can't continue on your current sign-in. To continue it here, sign in again with "
           "the account or API key it began with. To keep your current sign-in, start a new session.")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "state"
        self.root.mkdir(mode=0o700)
        self.st = State(self.root)
        self.bin = pathlib.Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        self.unfenced = mock.patch("agentj.fence.unfenced", lambda argv, *a, **k: list(argv))
        self.unfenced.start()

    def tearDown(self):
        self.unfenced.stop()
        self.tmp.cleanup()

    def accounts(self, active, ids=(A, B)):
        items = [{"id": i, "name": f"n{i[-1]}", "method": "token", "added": 1} for i in ids]
        (self.root / "accounts.json").write_text(json.dumps(
            {"v": 1, "harness": {"claude": {"active": active, "items": items, "switched": 2.0},
                                 "codex": {"active": None, "items": []}}}))

    def claude(self, help_text):
        p = self.bin / "claude"
        p.write_text("#!/bin/sh\ncat <<'EOF'\n" + help_text + "\nEOF\n")
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
        return str(p)

    def new_help(self):
        return self.claude("Options:\n  --allow-account-switch  When resuming, let your claude.ai account continue a session")


class Plan(Base):
    def test_registered_switch_since_the_session_started_gets_the_flag(self):
        self.accounts(B)
        car.record(self.st, "claude", SID, A)
        self.assertEqual(car.plan(self.st, "claude", SID, self.new_help()), (B, True))

    def test_no_flag_otherwise(self):
        exe = self.new_help()
        self.accounts(B)
        self.assertEqual(car.plan(self.st, "claude", SID, exe), (None, False))       # no record: never started by us
        car.record(self.st, "claude", SID, B)
        self.assertEqual(car.plan(self.st, "claude", SID, exe), (B, False))          # same account
        car.record(self.st, "claude", OTHER, A)
        self.assertEqual(car.plan(self.st, "claude", SID, exe), (None, False))       # record of another session
        self.assertEqual(car.plan(self.st, "claude", None, exe), (B, False))         # a fresh conversation
        car.record(self.st, "claude", SID, X)
        self.assertEqual(car.plan(self.st, "claude", SID, exe), (X, False))          # began on an unregistered account
        self.accounts(None)
        car.record(self.st, "claude", SID, A)
        self.assertEqual(car.plan(self.st, "claude", SID, exe), (A, False))          # no active registered account

    def test_old_claude_code_never_gets_the_flag_and_the_record_is_kept(self):
        self.accounts(B)
        car.record(self.st, "claude", SID, A)
        for exe in (self.claude("Options:\n  --resume <id>\n  --allow-account-switch-later"), None,
                    str(self.bin / "missing")):
            self.assertEqual(car.plan(self.st, "claude", SID, exe), (A, False))
        self.assertEqual(car.plan(self.st, "claude", SID, self.new_help()), (B, True))   # updated in place: seen at once

    def test_security_r1_f1_a_pinned_session_without_record_never_gets_the_flag(self):
        # shared takeover / undo pin a session that began on some login Agent J never saw (maybe unregistered)
        exe = self.new_help()
        self.accounts(A)
        car.record(self.st, "claude", OTHER, A)
        first = car.plan(self.st, "claude", SID, exe)
        self.assertEqual(first, (None, False))
        car.record(self.st, "claude", SID, first[0])           # what record_session does after init
        self.assertIsNone(self.st.agent_session("claude" + car.KEY))
        self.accounts(B)                                        # a later registered switch
        self.assertEqual(car.plan(self.st, "claude", SID, exe), (None, False))
        self.assertEqual(car.plan(self.st, "claude", None, exe), (B, False))   # a new conversation is recorded again

    def test_record_holds_ids_only(self):
        car.record(self.st, "claude", SID, A)
        self.assertEqual(self.st.agent_session("claude" + car.KEY), f"{A}_{SID}")
        car.record(self.st, "claude", SID, None)
        self.assertIsNone(self.st.agent_session("claude" + car.KEY))
        car.record(self.st, "claude", "bad sid;rm", A)
        self.assertIsNone(self.st.agent_session("claude" + car.KEY))
        self.assertEqual(self.st.agent_session("claude"), None)                      # the session pin itself untouched


class Launch(Base):
    def agent(self):
        host = SimpleNamespace(st=self.st, clear_resume=lambda *a: None)
        return agent.ClaudeAgent(host, {"kind": "claude", "dir": "/tmp", "_workflow_ceo": True})

    def test_argv_adds_the_flag_only_for_the_planned_session(self):
        a = self.agent()
        self.assertNotIn(car.FLAG, a.argv(SID))
        a._switch_sid = SID
        argv = a.argv(SID)
        self.assertEqual(argv[argv.index("--resume"):][:3], ["--resume", SID, car.FLAG])
        self.assertNotIn(car.FLAG, a.argv(OTHER))
        self.assertNotIn(car.FLAG, a.argv(None))

    def test_record_session_binds_the_start_account_to_the_session(self):
        a = self.agent()
        a.record_session(SID)                                     # not started through _spawn: nothing recorded
        self.assertIsNone(self.st.agent_session("claude" + car.KEY))
        a._start_account = A
        a.record_session(SID)
        self.assertEqual(self.st.agent_session("claude" + car.KEY), f"{A}_{SID}")
        self.assertEqual(self.st.agent_session("claude"), SID)


class Refusal(unittest.TestCase):
    def test_refusal_is_a_plain_notice_not_an_expired_login(self):
        self.assertTrue(car.refused(REFUSAL))
        self.assertTrue(car.refused("This session belongs to another account, so nothing was sent."))
        self.assertIsNone(auth_rescue.classify("claude", REFUSAL))
        self.assertEqual(auth_rescue.classify("claude", "OAuth token has expired. Please sign in again"), "login")
        self.assertFalse(car.refused("Invalid API key · Fix external API key"))
        # r1 F2: only Claude Code's own refusal words, only for Claude; the bare flag name hides no login alert
        self.assertFalse(car.refused("error: unknown option '--allow-account-switch'"))
        self.assertEqual(auth_rescue.classify("claude", "OAuth token has expired --allow-account-switch"), "login")
        self.assertEqual(auth_rescue.classify("kimi", REFUSAL), "login")
        self.assertIn("/clear", car.NOTICE["zh"])
        self.assertIn("/clear", car.NOTICE["en"])


if __name__ == "__main__":
    unittest.main()
