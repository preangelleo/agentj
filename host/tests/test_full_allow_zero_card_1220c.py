"""vr-full-allow-zero-card-1220c (2026-12-20 constitutional amendment, P44 L0).

Full access × owner / verified host / owner-created work × fingerprint list (credentials, money, irreversible
deletion, trust root) = 0 cards, 0 UV, one audited allow. External sources need fresh UV or a credential refusal; Default keeps
exactly one UV and no second card; enabling Full access takes one UV, closing it takes none.
Paired controls, signing records, audit and decisions are the real Host's; no tool is executed.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import unittest
from unittest import mock

import test_vr_full_allow_boundary as boundary
from agentj import approval_level, approvals, provenance, trust_taint
from test_p513b_summary import outbound_card
from test_vr_safety_native import CHARGE, FORCE, event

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

    def fingerprint_steps(self):
        return (("charge", "Bash", {"command": CHARGE}), ("delete", "Bash", {"command": FORCE}),
                ("delete_sql", "Bash", {"command": DROP}), ("credentials", "Bash", {"command": GIT_CONFIG}),
                ("trust_root",) + trust_root(self))

    async def test_full_access_owner_fingerprint_steps_zero_cards_zero_uv_audited(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            for name, tool, inp in self.fingerprint_steps():
                with self.subTest(step=name):
                    receipt = {}
                    answer = await self.host.ask(tool, inp, _harness_permission=True, _receipt=receipt)
                    self.assertEqual(answer["behavior"], "allow", answer)
                    self.assertEqual(receipt.get("reason"), "level_harness")
                    self.assertIs(receipt.get("approval_card_shown"), False)
                    rows = self.audit(receipt["id"])
                    self.assertEqual([(r["decision"], r["reason"]) for r in rows], [("allow", "level_harness")])
                    # Audit points back at the signed approval_set control and verifies like any signed-level row.
                    self.assertEqual(rows[0]["grant"], approval_level.active_grant(self.host))
                    index = {r["id"]: r for r in approvals.read_log(self.st)}
                    self.assertEqual(approvals.check_record(self.st, rows[0], index), "auto")
            verify.assert_not_called()
        self.assertEqual(self.cards(), [])

    async def test_full_access_owner_hook_charge_runs_without_card(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        out = await asyncio.wait_for(self.agent.hook_event(event(CHARGE)), 5)
        self.assertNotEqual((out.get("hookSpecificOutput") or {}).get("permissionDecision"), "deny", out)
        self.assertEqual(self.cards(), [])
        self.assertEqual(approvals.read_log(self.st)[-1]["reason"], "level_harness")

    async def test_full_access_executor_proof_binds_live_grant(self):
        await boundary.enable(self, self.phone, self.session)
        answer = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True, grant_info=True)
        proof = answer["grant_info"]
        self.assertIs(proof["uv"], False)
        self.assertTrue(approval_level.zero_card_proof(self.host, proof))
        await self.host.on_approval_set(self.session, boundary.setting(self.phone, "standard"))
        self.assertFalse(approval_level.zero_card_proof(self.host, proof))
        self.assertFalse(approval_level.zero_card_proof(self.host, dict(proof, full_access="forged")))

    async def test_zero_card_proof_needs_its_audited_allow(self):
        # Round-3 review: a proof whose rid is not a level_harness allow under this grant is not accepted.
        await boundary.enable(self, self.phone, self.session)
        proof = (await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True, grant_info=True))["grant_info"]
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

    async def test_full_access_external_sources_refused_zero_cards(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        sources = (provenance.HostFriend(kind="friend"), provenance.email_guest("guest@example.test"),
                   provenance.SameHost(kind="same_host"), provenance.external_mcp("a" * 22), None)
        for src in sources:
            for name, tool, inp in self.fingerprint_steps():
                with self.subTest(kind=(src or {}).get("kind"), step=name), provenance.request_source(src):
                    call = self.host.ask(tool, inp, _harness_permission=True)
                    if name == "credentials":
                        answer = await call
                        self.assertEqual((answer["behavior"], answer["reason"]), ("deny", "git_config_read_source"))
                        self.assertEqual(approvals.read_log(self.st)[-1]["decision"], "deny")
                    else:
                        answer = await boundary.require_external_uv(self, call)
                        self.assertEqual(answer["behavior"], "allow")
        for kind in ("web", "mail", "channel", "mcp", "friend"):
            with self.subTest(taint=kind):
                trust_taint.clear(self.agent)
                trust_taint.mark(self.agent, kind)
                self.assertEqual(approval_level.zero_card(self.host, "Bash"), approval_level.active_grant(self.host))
                answer = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True)
                self.assertEqual(answer["behavior"], "allow")
                self.assertEqual(approvals.read_log(self.st)[-1]["reason"], "level_harness")
        self.assertEqual(self.cards(), [])

    async def test_full_access_owner_scheduled_task_zero_cards_unowned_refused(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        with provenance.task_run(owner=True):
            receipt = {}
            answer = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True, _receipt=receipt)
            self.assertEqual(answer["behavior"], "allow", answer)
            # Owner-created scheduled work already took the headless fingerprint allow; either way 0 cards + audit.
            self.assertIn(receipt["reason"], ("level_harness", "fingerprint_headless"))
            self.assertEqual(receipt["source"], "scheduled_task")
            self.assertEqual(self.audit(receipt["id"])[0]["decision"], "allow")
        with provenance.task_run(owner=False):
            answer = await self.host.ask("Bash", {"command": CHARGE}, _harness_permission=True)
            self.assertEqual(answer["behavior"], "deny")
            self.assertNotEqual(answer.get("reason"), "level_harness")
        self.assertEqual(self.cards(), [])

    async def test_full_access_keeps_hard_refusals(self):
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        answer = await self.host.ask("Bash", {"command": "cat ~/.ssh/id_ed25519"}, _harness_permission=True)
        self.assertEqual(answer["behavior"], "deny")
        self.assertEqual(self.cards(), [])

    async def test_default_one_uv_no_second_card(self):
        self.assertEqual(approval_level.level(self.host.preferences, self.st), "standard")
        with mock.patch.object(self.phone.auth, "assert_", wraps=self.phone.auth.assert_) as verify:
            task = asyncio.create_task(self.agent.hook_event(event(CHARGE)))
            self.addCleanup(task.cancel)
            card = await outbound_card(self, self.host, self.sent, task)
            self.assertTrue(card["passkey_required"])
            await self.host._app(self.session, self.phone.answer(card, True))
            self.assertEqual(await asyncio.wait_for(task, 2), {})
            self.assertEqual(verify.call_count, 1)
        self.assertEqual(len(self.cards()), 1)
        self.assertEqual([r["decision"] for r in self.audit(card["id"])], ["allow"])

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
