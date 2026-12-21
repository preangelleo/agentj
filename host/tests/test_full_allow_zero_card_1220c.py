"""vr-full-allow-zero-card-1220c (2026-12-20 constitutional amendment, P44 L0).

0.33.0 zero-intercept: harness tool calls are no longer fingerprinted (charge / force push / DROP / git config / trust
root / credential reads), so the tests of those cells are deleted. Kept: the zero-card proof of Agent J's own commands,
its executors, and enabling / closing Full access.

Full access × owner / verified host / owner-created work × fingerprint list (credentials, money, irreversible
deletion, trust root) = 0 cards, 0 UV, one audited allow. External sources need fresh UV or a credential refusal; Default keeps
exactly one UV and no second card; enabling Full access takes one UV, closing it takes none.
Paired controls, signing records, audit and decisions are the real Host's; no tool is executed.
"""
import _hermetic  # noqa: F401,I001
import os
import unittest
from unittest import mock

import test_vr_full_allow_boundary as boundary
from agentj import approval_level, approvals
from test_vr_safety_native import CHARGE, FORCE

DROP = "sqlite3 shop.db 'DROP TABLE orders'"
GIT_CONFIG = "git config --list"


def trust_root(case):
    """The harness's own permission file: on the fingerprint list as a trust-root write (uv_list.HARNESS_FILES)."""
    return "Write", {"file_path": os.path.join(os.environ["HOME"], ".claude", "settings.json"), "content": "{}"}


class ZeroCard(unittest.IsolatedAsyncioTestCase):
    """The boundary module's real-Host fixture, without re-running its tests."""
    asyncSetUp = boundary.Boundaries.asyncSetUp
    cards = boundary.Boundaries.cards

    def audit(self, rid):
        return [r for r in approvals.read_log(self.st) if r["id"] == rid]

    def own_command(self):
        return self.host.ask("agentj fn run", {"purpose": "fixture"}, grant_info=True, batch=False, always_ask=True,
                             require_passkey=True)

    def fingerprint_steps(self):
        # Kept for test_full_allow_zero_card_1220d; since 0.33.0 these harness calls are not fingerprinted.
        return (("charge", "Bash", {"command": CHARGE}), ("delete", "Bash", {"command": FORCE}),
                ("delete_sql", "Bash", {"command": DROP}), ("credentials", "Bash", {"command": GIT_CONFIG}),
                ("trust_root",) + trust_root(self))

    async def test_full_access_executor_proof_binds_live_grant(self):
        await boundary.enable(self, self.phone, self.session)
        # 0.33.0 zero-intercept: a harness Bash call carries no proof any more; Agent J's own command does.
        answer = await self.own_command()
        proof = answer["grant_info"]
        self.assertIs(proof["uv"], False)
        self.assertTrue(approval_level.zero_card_proof(self.host, proof))
        await self.host.on_approval_set(self.session, boundary.setting(self.phone, "standard"))
        self.assertFalse(approval_level.zero_card_proof(self.host, proof))
        self.assertFalse(approval_level.zero_card_proof(self.host, dict(proof, full_access="forged")))

    async def test_zero_card_proof_needs_its_audited_allow(self):
        # Round-3 review: a proof whose rid is not a level_harness allow under this grant is not accepted.
        await boundary.enable(self, self.phone, self.session)
        proof = (await self.own_command())["grant_info"]
        self.assertTrue(approval_level.zero_card_proof(self.host, proof))
        self.assertFalse(approval_level.zero_card_proof(self.host, dict(proof, rid="0" * 32)))

    async def test_full_access_executors_accept_the_audited_zero_card_proof(self):
        # Round-2 self-review: `agentj relay --full` and `agentj secret run` verify the audit row they spawn from; a
        # Full access row is checked through its signed approval_set control ('auto'), and stops working once closed.
        from agentj import relay_full, secret_run
        await boundary.enable(self, self.phone, self.session)
        spec = {"channel": "claude", "cwd": "/w", "task": "t", "model": "m", "minutes": 5}
        relay_in = {"request_sha256": relay_full.request_sha(spec)}
        secret_in = {"core_sha256": "c" * 64}
        self.sent.clear()
        relay = await self.host.ask(relay_full.TOOL, relay_in, batch=False, grant_info=True, always_ask=True,
                                    require_passkey=True)
        secret = await self.host.ask(secret_run.TOOL, secret_in, batch=False, grant_info=True, always_ask=True,
                                     require_passkey=True)
        self.assertEqual(self.cards(), [])
        self.assertIsNone(relay_full._verified(self.host, relay, relay_in, spec))
        self.assertIsNone(secret_run._verified(self.host, secret, secret_in, "c" * 64))
        self.assertEqual(relay_full._verified(self.host, relay, relay_in, spec), "approval_used")
        forged = dict(relay, grant_info=dict(relay["grant_info"], full_access="forged"))
        self.assertEqual(relay_full._verified(self.host, forged, relay_in, spec), "fresh_owner_uv_required")
        again = await self.host.ask(relay_full.TOOL, relay_in, batch=False, grant_info=True, always_ask=True,
                                    require_passkey=True)
        await self.host.on_approval_set(self.session, boundary.setting(self.phone, "standard"))
        self.assertEqual(relay_full._verified(self.host, again, relay_in, spec), "fresh_owner_uv_required")

    async def test_full_access_uv_executors_take_the_zero_card_proof(self):
        # Round-2 self-review: every owner executor that demanded `uv is True` would refuse the card-free allow
        # (fresh_owner_uv_required) — Full access must run them, and a forged / closed grant must not.
        import re
        from pathlib import Path
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        # agentj tasks create first needs a live application request (its own gate); the level grants it no card.
        self.assertEqual(approval_level.zero_card(self.host, "agentj tasks create"), approval_level.active_grant(self.host))
        for tool in ("agentj fn add", "agentj fn run", "agentj local relink", "agentj local record"):
            with self.subTest(tool=tool):
                answer = await self.host.ask(tool, {"purpose": "fixture"}, grant_info=True, batch=False, always_ask=True,
                                             require_passkey=True)
                self.assertEqual(answer["behavior"], "allow", answer)
                self.assertTrue(approval_level.zero_card_proof(self.host, answer["grant_info"]))
        self.assertEqual(self.cards(), [])
        # Static floor: an executor that still checks a bare `uv is not True` must be a carded host tool.
        pkg = Path(approval_level.__file__).parent
        bare = re.compile(r"""get\(['"]uv['"]\) is not True""")
        found = sorted(f.name for f in pkg.glob("*.py")
                       for line in f.read_text().splitlines() if bare.search(line) and "zero_card_proof" not in line)
        self.assertEqual(found, ["friends_tell_action.py", "list_approval.py"])
        self.assertIsNone(approval_level.zero_card(self.host, "FriendsTellOnce"))

    async def test_enable_one_uv_close_zero_uv_immediate(self):
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            await boundary.enable(self, self.phone, self.session)
            self.assertEqual(verify.call_count, 1)
            await self.host.on_approval_set(self.session, boundary.setting(self.phone, "standard"))
            self.assertEqual(verify.call_count, 1)
        self.assertTrue([m for _, m in self.sent if m["t"] == "ctl_res"][-1]["ok"])
        self.assertIsNone(approval_level.active_grant(self.host))
        self.assertIsNone(approval_level.zero_card(self.host, "Bash"))
        self.assertEqual(self.cards(), [])


if __name__ == "__main__":
    unittest.main()
