"""P559 追加 4 (support st_DlnB…, 0.25.14a1 macOS Codex shared session): Codex 0.162.1's PreToolUse hook names a namespaced
tool namespace + tool with no separator (webrun, image_genimagegen, collaborationspawn_agent …), so every one was denied as an
unknown action before any card. Probed: reports/qa/p559/codex-hook-names/ (real Codex + real hook + Channel, e2e-codex.json).

- the Codex adapter maps those exact names to the existing actions (web.search, image.generate, agent.dispatch, agent.session,
  file.read): no card, no denial, no unknown_action line.
- exact names only: a prefix / suffix / other spelling is still unknown → denied, the reason names the raw tool.
- only the Codex adapter: the same names from another harness's hook (an OpenCode plugin can name a tool anything) stay unknown.
- a sub-agent's own steps (parent session id) still check the fingerprint list. Plain sudo is off-list.
- Computer Use still needs Codex plugin binding for computer.control. Ordinary PreToolUse cannot grant native
  authority. The explicit unknown-name denial cases below are kept separate from the superseded card cases.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from agentj import approval_offlist, approvals, policy_registry as p, shared_risk, uv_list
from test_p553_toolsearch import FakeSt

QA = Path(__file__).resolve().parents[3] / "reports/qa/p559/codex-hook-names"   # absent from the public export
PROBED = [  # (tool_name, tool_input) as Codex 0.162.1 sent them to the hook — reports/qa/p559/codex-hook-names/
    ('collaborationlist_agents', {}),
    ('collaborationspawn_agent', {'message': 'say hi', 'task_name': 't1'}),
    ('collaborationsend_message', {'target': 't1', 'message': 'x'}),
    ('collaborationinterrupt_agent', {'target': 't1'}),
    ('clockcurr_time', {}),
    ('get_goal', {}),
    ('get_context_remaining', {}),
    ('update_goal', {'status': 'complete'}),
    ('create_goal', {'objective': 'probe'}),
    ('view_image', {'path': '/nonexistent.png'}),
    ('list_mcp_resources', {}),
    ('Bash', {'command': 'true'}),
    ('request_permissions', {'reason': 'probe', 'permissions': {'network': {'enabled': True}}}),
    ('collaborationwait_agent', {'timeout_ms': 20000}),
    ('spawn_agent', {'message': 'say hi'}),
]
# The customer's three names (their inputs as Codex sends them) + what the probe saw from Codex 0.162.1
CUSTOMER = {"webrun": {"search_query": [{"q": "Agent J"}]},
            "image_genimagegen": {"prompt": "change the background to blue", "referenced_image_ids": ["img_1"]},
            "collaborationspawn_agent": {"message": "say hi", "task_name": "t1"}}


class Fixture(unittest.IsolatedAsyncioTestCase):
    def guard(self, d, kind="codex"):
        self.st = FakeSt(d)
        self.host = types.SimpleNamespace(ask=mock.AsyncMock(return_value={"behavior": "deny", "message": "no"}),
                                          stopped=lambda: False, emit=lambda *a, **k: None, st=self.st, lang="en")
        return shared_risk.RiskGuard(types.SimpleNamespace(host=self.host, kind=kind, cfg={"shared_session_id": "s", "dir": d}))

    async def pre(self, guard, tool, inp):
        return await guard.hook_event({"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp})

    def denied(self):
        return [kw["tool"] for ev, kw in self.st.logs if ev == "policy_denied"]


class CodexNames(Fixture):
    async def test_customer_names_pass_without_card(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d)
            for tool, inp in CUSTOMER.items():
                with self.subTest(tool=tool):
                    self.assertEqual(await self.pre(g, tool, inp), {})
            self.host.ask.assert_not_awaited()
            self.assertEqual(self.denied(), [])
            self.assertFalse(self.st.approvals_path.exists())

    async def test_probed_hook_events_pass(self):
        """Replays what Codex 0.162.1 actually sent the hook (stand-in model run)."""
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d)
            seen = set()
            for tool, inp in PROBED:
                if tool in p.CODEX_HOOK_TOOLS:
                    seen.add(tool)
                    self.assertEqual(await self.pre(g, tool, inp), {}, tool)
            self.assertTrue({"collaborationspawn_agent", "collaborationlist_agents", "clockcurr_time", "get_goal"} <= seen)
            self.host.ask.assert_not_awaited()

    def test_table_maps_to_existing_actions(self):
        self.assertEqual(p.codex_hook_tool("webrun"), "web.search")
        self.assertEqual(p.codex_hook_tool("image_genimagegen"), "image.generate")
        self.assertEqual(p.codex_hook_tool("collaborationspawn_agent"), "agent.dispatch")
        for name, action in p.CODEX_HOOK_TOOLS.items():
            with self.subTest(name=name):
                self.assertIn(action, p.REGISTRY)
                self.assertEqual(p.main_requirement(action, {}), "allow")
                self.assertIsNone(p.tool_action(name))          # never a global name: only through the Codex adapter

    async def test_near_names_still_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d)
            for tool in ("web", "run", "web.run", "web__run", "webrunx", "xwebrun", "image_gen", "image_genimagegen2",
                         "collaboration", "collaborationspawn", "collaborationspawn_agent_v2", "collaborationdelete_agent"):
                with self.subTest(tool=tool):
                    self.assertEqual(p.codex_hook_tool(tool), tool)
                    out = (await self.pre(g, tool, {}))["hookSpecificOutput"]
                    self.assertEqual(out["permissionDecision"], "deny")
                    self.assertTrue(out["permissionDecisionReason"].startswith(p.unknown_text(tool, "en")))
            self.host.ask.assert_not_awaited()

    async def test_alias_check_preserves_native_dispatch_and_connector_names(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d)
            for tool in ('spawn_agent', 'mcp__collaboration__list_agents', 'mcp__web__run', 'tool_search'):
                self.assertNotEqual((await self.pre(g, tool, {})).get('hookSpecificOutput', {}).get('permissionDecision'), 'deny')
            self.assertEqual(self.denied(), [])
            self.host.ask.assert_not_awaited()

    async def test_other_harness_keeps_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d, kind="opencode")
            for tool, inp in CUSTOMER.items():
                with self.subTest(tool=tool):
                    self.assertIsNone(p.tool_action(tool))
                    self.assertEqual((await self.pre(g, tool, inp))["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertEqual(self.denied(), list(CUSTOMER))

    async def test_sub_agent_steps_still_checked(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d)
            self.assertEqual(await self.pre(g, "collaborationspawn_agent", CUSTOMER["collaborationspawn_agent"]), {})
            # DECISION-vr-safety-adjudicate-1219 §2 「只卡指纹清单，终端/全放行/后台自动化不弹卡」.
            # 230e3d150f ADR-uv-list: "Ordinary tool authority follows the underlying harness".
            inp = {"command": "sudo true"}
            self.assertIsNone(uv_list.fingerprint_command("Bash", inp, cwd=d))
            self.assertFalse(uv_list.native_verification_required("Bash", inp, cwd=d))
            self.assertEqual(await self.pre(g, "Bash", inp), {})
            self.host.ask.assert_not_awaited()
            self.assertEqual(g.grants, {})
            # A fingerprint hit after the same dispatch must still reach the host and honour a refusal.
            protected = {"command": "git push --force origin synthetic"}
            self.assertTrue(uv_list.fingerprint_command("Bash", protected, cwd=d))
            out = (await self.pre(g, "Bash", protected))["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "deny")
            self.host.ask.assert_awaited_once()
            self.assertEqual(self.host.ask.await_args.args, ("Bash", protected))
            self.assertTrue(self.host.ask.await_args.kwargs["_harness_permission"])
            self.assertFalse(self.host.ask.await_args.kwargs["batch"])

    async def test_computer_use_script_needs_binding(self):
        with tempfile.TemporaryDirectory() as d:
            g = self.guard(d)
            # DECISION-vr-safety-adjudicate-1219 §2 and f4bf7c82dc, ADR-0372 item 2:
            # "Owner turns stay card-free" and "a non-owner source's write is still refused".
            for tool, inp in (("mcp__cua_repl__js", {"code": "click()"}), ("mcp__cua_repl__js_reset", {})):
                with self.subTest(tool=tool):
                    self.assertEqual(p.main_requirement(tool, inp), "allow")
                    self.assertIsNone(uv_list.fingerprint_command(tool, inp, cwd=d))
                    self.assertEqual(await self.pre(g, tool, inp), {})  # never answer a native permission request
                    self.assertIsNone(p.bound_action(tool, None))
                    self.assertIsNone(p.tool_action(tool))
                    self.assertFalse(p.computer_use_grant_op(tool))
                    self.assertIn(p.channel_tool_decision(tool), ("deny", "handoff"))
                    self.assertEqual(approval_offlist.decide(self.host, tool, inp, d, {"trust": "external"}),
                                     ("deny", "off_list_write_external", "write"))
            self.assertEqual(self.denied(), [])
            self.host.ask.assert_not_awaited()
            self.assertEqual(g.grants, {})
            self.assertFalse(self.st.approvals_path.exists())

    async def test_codex_fingerprint_requires_fresh_paired_verification(self):
        # c6252b4a42 ADR-0308: exercise Host.ask and the signed device answer, not just the registry.
        from _p541_device import Phone, _owner_host, finish_phone_touch
        from test_l1 import _ready, _state
        from test_p513b_summary import outbound_card

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        st, sent = _state(d.name), []
        host = _owner_host(st, sent)
        self.addAsyncCleanup(finish_phone_touch, host)
        phone = Phone(st, with_passkey=True)
        session = _ready(host, phone)
        host.agent.kind = "codex"
        host.agent.cfg.update(shared_session_id="s", dir=d.name)
        host.agent.tid = "s"
        guard = shared_risk.RiskGuard(host.agent)
        inp = {"command": "git push --force origin synthetic"}
        ids = set()
        for valid in (False, True):
            sent.clear()
            task = asyncio.create_task(self.pre(guard, "Bash", inp))
            try:
                card = await outbound_card(self, host, sent, task)
                self.assertNotIn(card["id"], ids)
                ids.add(card["id"])
                self.assertTrue(card["passkey_required"])
                self.assertEqual(card["envelope"]["input_sha256"], approvals.input_digest(inp))
                answer = phone.answer(card, True)
                if not valid:
                    answer.pop("fa")
                await host._app(session, answer)
                result = await asyncio.wait_for(task, 2)
                if valid:
                    self.assertEqual(result, {})
                else:
                    self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
                self.assertNotIn(card["id"], host.asks)
                rows = [row["decision"] for row in approvals.read_log(st) if row["id"] == card["id"]]
                self.assertEqual(rows, ["allow" if valid else "deny"])
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    @unittest.skipUnless((QA / "e2e-codex.json").exists(), "QA evidence is not part of the public export")
    def test_real_codex_e2e_evidence(self):
        fixed = json.loads((QA / "e2e-codex.json").read_text())
        self.assertTrue(fixed["turn_completed"])
        self.assertEqual({t for t, dec, _ in fixed["hooks"] if dec == "pass"},
                         {"collaborationlist_agents", "collaborationspawn_agent", "collaborationwait_agent", "clockcurr_time",
                          "get_goal"})
        self.assertEqual(fixed["asks"], [["Bash", '{"command": "sudo true"}', True]])
        before = json.loads((QA / "e2e-opencode.json").read_text())
        self.assertIn("collaborationspawn_agent", [t for _, t, r in before["logs"] if r == "unknown_action"])


if __name__ == "__main__":
    unittest.main()
