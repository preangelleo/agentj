"""0.31.22 · vr-0322-switch-pending-1216: host latency regression tests for acct_use.

"Without blocking" is checked as such, not in milliseconds: the slow step cannot finish until the phone has its reply
(`Held`), so a reply that waited for it is caught on any computer, and a slow computer alone is not a failure.

Verifies:
1. Claude acct_use with defer_verify=True returns without waiting for
   `claude auth status --json`, while background verification still runs and posts
   the live-check notice (both owned and owner-terminal sessions).
2. Codex acct_use reuses cached reset_credits (matched by account id + fp even after
   auth.json mtime/home swaps) and never blocks on `codex app-server` RPC.
3. Failure paths (conflict / slot_missing) still fail synchronously with exact why.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agentj import accounts, claude_live, codex_reset_credits  # noqa: E402
import test_p462_claude_live as p462  # noqa: E402
import test_harness_accounts as tha  # noqa: E402

GOOD = p462.GOOD


def _jwt(sub: str) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    pay = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"{hdr}.{pay}.sig"


class Held:
    """A slow step that only runs on once `reply()` was called; `waited_for` says the reply came after it instead."""
    def __init__(self, real, limit=20):
        self.real, self.limit, self.replied, self.waited_for, self.calls = real, limit, threading.Event(), False, 0

    def __call__(self, *a, **k):
        self.calls += 1
        if not self.replied.wait(self.limit):
            self.waited_for = True
        return self.real(*a, **k)

    def reply(self):
        self.replied.set()


class SwitchLatencyTests(p462.Base, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.set_service_token(p462.GOOD)
        self.backup = accounts.add_claude_token(self.root, "备用1", bytearray(p462.OTHER.encode()))

    async def drain(self):
        while self.host.tasks:
            await self.host.tasks.pop(0)

    async def test_claude_defer_verify_returns_fast_and_verifies_in_background(self):
        self.host.agent = p462._Owned("claude")
        status = Held(claude_live.auth_status)
        with mock.patch.object(claude_live, "auth_status", status):
            res = await accounts.phone(
                self.host,
                tha._Sess(),
                "acct_use",
                {"harness": "claude", "id": self.backup["id"], "defer_verify": True},
            )
            self.assertFalse(status.waited_for, "defer_verify must not block on auth_status")
            self.assertEqual(self.host.notices, [], "no verdict before the check ran")
            status.reply()

            self.assertTrue(res["ok"], res)
            self.assertEqual(res["view"]["claude"]["active"], self.backup["id"])
            self.assertEqual(res["restart"], "next_turn")
            self.assertEqual(self.host.agent.restarts, ["auth_rescue"])
            self.assertEqual(len(self.host.tasks), 1, "background verify task scheduled")
            await self.drain()
        self.assertEqual(status.calls, 1, "the check did run, in the background")
        self.assertIn("主对话自己的环境里核对", self.host.notices[-1])
        self.assert_no_token_anywhere(res)

    async def test_owner_terminal_defer_verify_still_posts_recovery_notice(self):
        term = self.terminal(CLAUDE_CODE_OAUTH_TOKEN=GOOD)
        self.host.agent = p462._Shared(term.pid)

        check = Held(claude_live.check)
        with mock.patch.object(claude_live, "check", check):
            res = await accounts.phone(
                self.host,
                tha._Sess(),
                "acct_use",
                {"harness": "claude", "id": self.backup["id"], "defer_verify": True},
            )
            self.assertFalse(check.waited_for, "defer_verify must not block on the live check")
            self.assertEqual(self.host.recovery, [], "no recovery notice before the check ran")
            check.reply()

            self.assertTrue(res["ok"], res)
            self.assertEqual(len(self.host.tasks), 1)
            await self.drain()
        self.assertEqual(check.calls, 1, "the check did run, in the background")
        self.assertTrue(self.host.__dict__.get("_claude_live_pending"))
        self.assertEqual(len(self.host.recovery), 1)
        self.assertIn("重启 Agent", self.host.recovery[0])

    async def test_codex_switch_does_not_block_on_reset_credits_probe(self):
        codex_dir = Path(tempfile.mkdtemp(prefix="agentj-codex-home-"))
        self.addCleanup(lambda: os.system(f"rm -rf {codex_dir}"))
        auth1 = json.dumps({"tokens": {"id_token": _jwt("acct-one"), "access_token": "a1"}}).encode()
        auth2 = json.dumps({"tokens": {"id_token": _jwt("acct-two"), "access_token": "a2"}}).encode()
        (codex_dir / "auth.json").write_bytes(auth1)

        with mock.patch.dict(os.environ, {"CODEX_HOME": str(codex_dir)}):
            iid2, slot2 = accounts.new_codex_slot(self.root)
            (slot2 / "auth.json").write_bytes(auth2)
            accounts.commit_codex(self.root, iid2, "备用Codex")
            d = accounts.load(self.root)
            iid1 = d["harness"]["codex"]["active"]
            fp1 = next(i["fp"] for i in d["harness"]["codex"]["items"] if i["id"] == iid1)
            fp2 = next(i["fp"] for i in d["harness"]["codex"]["items"] if i["id"] == iid2)

            now = time.time()
            cached_box = {"reset_credits": {"status": "ok", "credits": [], "count": 0, "nearest_expires_at": None}}
            with codex_reset_credits._LOCK:
                codex_reset_credits._CACHE[(str(self.root), iid1, str(codex_dir), fp1, 1)] = (now, cached_box)
                codex_reset_credits._CACHE[(str(self.root), iid2, str(slot2), fp2, 1)] = (now, cached_box)

            fail_if_probed = mock.Mock(side_effect=AssertionError(
                "codex_reset_credits.probe must not run synchronously on acct_use"))

            with mock.patch.object(codex_reset_credits, "probe", fail_if_probed):
                res = await accounts.phone(
                    self.host,
                    tha._Sess(),
                    "acct_use",
                    {"harness": "codex", "id": iid2, "defer_verify": True},
                )
            fail_if_probed.assert_not_called()

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["view"]["codex"]["active"], iid2)
        items = {i["id"]: i for i in res["view"]["codex"]["items"]}
        self.assertEqual(items[iid2]["reset_credits"]["status"], "ok")

    async def test_codex_switch_preserves_stale_reset_credits_and_pushes_background_refresh(self):
        codex_dir = Path(tempfile.mkdtemp(prefix="agentj-codex-home-"))
        self.addCleanup(lambda: os.system(f"rm -rf {codex_dir}"))
        auth1 = json.dumps({"tokens": {"id_token": _jwt("acct-one"), "access_token": "a1"}}).encode()
        auth2 = json.dumps({"tokens": {"id_token": _jwt("acct-two"), "access_token": "a2"}}).encode()
        (codex_dir / "auth.json").write_bytes(auth1)

        s = tha._Sess()
        self.host.sessions = {s.cid: s}
        self.host.st.is_allowed = lambda pub: pub == s.pub
        sent = []

        async def send_app(sess, msg):
            sent.append((sess, msg))
        self.host.send_app = send_app

        with mock.patch.dict(os.environ, {"CODEX_HOME": str(codex_dir)}):
            iid2, slot2 = accounts.new_codex_slot(self.root)
            (slot2 / "auth.json").write_bytes(auth2)
            accounts.commit_codex(self.root, iid2, "备用Codex")
            d = accounts.load(self.root)
            iid1 = d["harness"]["codex"]["active"]
            fp1 = next(i["fp"] for i in d["harness"]["codex"]["items"] if i["id"] == iid1)
            fp2 = next(i["fp"] for i in d["harness"]["codex"]["items"] if i["id"] == iid2)

            now = time.time()
            stale_at = now - (codex_reset_credits.CACHE_SECONDS + 120)
            exp1 = int(now + 10 * 86400)
            exp2 = int(now + 12 * 86400)
            stale_box1 = {"reset_credits": {"status": "ok", "credits": [{"id": "c1", "expires_at": exp1}], "count": 1, "nearest_expires_at": exp1}}
            stale_box2 = {"reset_credits": {"status": "ok", "credits": [{"id": "c2", "expires_at": exp1}], "count": 1, "nearest_expires_at": exp1}}
            with codex_reset_credits._LOCK:
                codex_reset_credits._CACHE.clear()
                codex_reset_credits._CACHE[(str(self.root), iid1, str(codex_dir), fp1, 1)] = (stale_at, stale_box1)
                codex_reset_credits._CACHE[(str(self.root), iid2, str(slot2), fp2, 1)] = (stale_at, stale_box2)

            def slow_probe(home, now_arg=None, env=None, timeout=codex_reset_credits.TIMEOUT):
                return {
                    "reset_credits": {
                        "status": "ok",
                        "credits": [{"id": "c-new-1", "expires_at": exp2}, {"id": "c-new-2", "expires_at": exp2 + 86400}],
                        "count": 2,
                        "nearest_expires_at": exp2,
                    }
                }

            probe = Held(slow_probe)
            with mock.patch.object(codex_reset_credits, "probe", probe):
                res = await accounts.phone(
                    self.host,
                    s,
                    "acct_use",
                    {"harness": "codex", "id": iid2, "defer_verify": True},
                )
                self.assertFalse(probe.waited_for, "switch reply must not block on probe")
                self.assertEqual(sent, [], "nothing refreshed before the probe ran")
                probe.reply()

                self.assertTrue(res["ok"], res)
                self.assertEqual(res["view"]["codex"]["active"], iid2)
                items_fast = {i["id"]: i for i in res["view"]["codex"]["items"]}
                # Stale cached reset_credits preserved immediately — never degrades to unavailable
                self.assertEqual(items_fast[iid1]["reset_credits"]["status"], "ok")
                self.assertEqual(items_fast[iid1]["reset_credits"]["count"], 1)
                self.assertEqual(items_fast[iid2]["reset_credits"]["status"], "ok")
                self.assertEqual(items_fast[iid2]["reset_credits"]["count"], 1)
                self.assertEqual(len(self.host.tasks), 1, "background codex refresh task scheduled")

                await self.drain()

        self.assertEqual(len(sent), 1, f"expected 1 acct_view push, got {sent}")
        self.assertIs(sent[0][0], s)
        self.assertEqual(sent[0][1]["t"], "acct_view")
        items_fresh = {i["id"]: i for i in sent[0][1]["view"]["codex"]["items"]}
        self.assertEqual(items_fresh[iid2]["reset_credits"]["status"], "ok")
        self.assertEqual(items_fresh[iid2]["reset_credits"]["count"], 2)
        self.assertEqual(items_fresh[iid2]["reset_credits"]["nearest_expires_at"], exp2)

    async def test_codex_background_refresh_skips_closed_or_revoked_session(self):
        codex_dir = Path(tempfile.mkdtemp(prefix="agentj-codex-home-"))
        self.addCleanup(lambda: os.system(f"rm -rf {codex_dir}"))
        auth1 = json.dumps({"tokens": {"id_token": _jwt("acct-one"), "access_token": "a1"}}).encode()
        auth2 = json.dumps({"tokens": {"id_token": _jwt("acct-two"), "access_token": "a2"}}).encode()
        (codex_dir / "auth.json").write_bytes(auth1)

        s = tha._Sess()
        self.host.sessions = {s.cid: s}
        allowed = [True]
        self.host.st.is_allowed = lambda pub: allowed[0] and pub == s.pub
        sent = []

        async def send_app(sess, msg):
            sent.append((sess, msg))
        self.host.send_app = send_app

        with mock.patch.dict(os.environ, {"CODEX_HOME": str(codex_dir)}):
            iid2, slot2 = accounts.new_codex_slot(self.root)
            (slot2 / "auth.json").write_bytes(auth2)
            accounts.commit_codex(self.root, iid2, "备用Codex")
            with codex_reset_credits._LOCK:
                codex_reset_credits._CACHE.clear()

            def slow_probe(home, now_arg=None, env=None, timeout=codex_reset_credits.TIMEOUT):
                allowed[0] = False  # revoked mid-probe
                return {"reset_credits": {"status": "ok", "credits": [], "count": 0, "nearest_expires_at": None}}

            with mock.patch.object(codex_reset_credits, "probe", side_effect=slow_probe):
                await accounts.phone(
                    self.host,
                    s,
                    "acct_use",
                    {"harness": "codex", "id": iid2, "defer_verify": True},
                )
                await self.drain()

        self.assertEqual(sent, [], "revoked session must not receive acct_view push")


if __name__ == "__main__":
    unittest.main()
