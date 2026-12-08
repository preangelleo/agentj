"""P553 (FEEDBACK #326): Claude Code's deferred-tool loader ToolSearch (and the MCP resource readers) were not in the policy
table, so every entry denied them as unknown — the shared hook even said 「需要主人确认」 with no card behind it.

- ToolSearch / ListMcpResourcesTool / ReadMcpResourceTool are ① reads: no card, no denial, in the shared session (owner turn
  and sub-agent), the scheduled-task hook (plain and `mode: research`) and the harness level.
- the loaded tool is still judged by its own row (ToolSearch only fetches a schema).
- the P553 inventory: every reviewed native name has a row; unknown names still deny.
- an unknown action's reason names the tool and says it is an Agent J defect (zh / en), never 「需要主人确认」, and leaves an
  approvals.log line (reason unknown_action) and a host.log line.
- registered tools keep their behaviour, except Jarvis's 10-27 calls: TodoWrite / update_plan / request_user_input (and
  OpenCode todowrite / question) are ① like TaskCreate; SendMessage stays ①; RemoteTrigger writes stay ③ by default and, at
  the `harness` level, are not one of the four kinds, so the harness decides.

ADR-uv-list (chairman 2026-11-08 11:14, integrated 230e3d150f) superseded the shape rows: main admission is
`uv_list.required()` (explicit Agent J commands + protected control files), every other tool — unknown names included —
follows the harness with no Agent J decision. The cases below assert that current contract; the loaders stay free.
"""
import _hermetic  # noqa: F401,I001
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from agentj import approval_offlist, approvals, confirm_tier, danger, policy_registry as p, shared_risk
from test_p512_policy import P553_UNKNOWN_BEFORE
from test_shared_hooks import ClaudeHooks

LOADERS = ("ToolSearch", "ListMcpResourcesTool", "ReadMcpResourceTool")
INPUTS = {"ToolSearch": {"query": "select:WebSearch,WebFetch", "max_results": 5},
          "ListMcpResourcesTool": {}, "ReadMcpResourceTool": {"server": "docs", "uri": "docs://readme"}}
OLD_ASK = "需要主人确认"


class FakeSt:
    """Just enough State for approvals.record + st.log."""
    def __init__(self, root):
        self.root, self.logs = Path(root), []
        self.approvals_path = self.root / "approvals.log"

    def config(self):
        return {"channel": "fixture-channel"}

    def append_private(self, path, line):
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def log(self, ev, **kw):
        self.logs.append((ev, kw))


class Registry(unittest.TestCase):
    def test_loaders_are_first_tier_reads(self):
        for tool in LOADERS:
            with self.subTest(tool=tool):
                self.assertEqual(p.tool_action(tool), "file.read")
                self.assertEqual(p.main_requirement(tool, INPUTS[tool]), "allow")
                self.assertIsNone(confirm_tier.harness_keeps(tool, INPUTS[tool]))
                self.assertTrue(danger.readonly(tool, INPUTS[tool])[0])
                self.assertEqual(confirm_tier.agent_requirement(tool, INPUTS[tool]), confirm_tier.NONE)

    def test_inventory_has_a_row_for_every_reviewed_name(self):
        for tool in P553_UNKNOWN_BEFORE:
            with self.subTest(tool=tool):
                self.assertIsNotNone(p.tool_action(tool, canonical=False))
                self.assertNotEqual(p.main_requirement(tool, {}), "deny")
        self.assertEqual(p.decision("main", "agent.session"), "allow")
        self.assertEqual(p.decision("channel", "agent.session"), "deny")      # an owner channel keeps the old native denial
        self.assertEqual(p.decision("support", "agent.session"), "deny")

    def test_loading_a_schema_does_not_lower_the_loaded_tool(self):
        self.assertEqual(p.main_requirement("ToolSearch", {"query": "select:RemoteTrigger"}), "allow")
        # ADR-uv-list: the P553 / P573 shape rows (uv / hold) no longer elevate an ordinary call — the harness decides
        for tool, inp in (("RemoteTrigger", {"action": "create", "body": {}}), ("RemoteTrigger", {"action": "list"}),
                          ("DesignSync", {"method": "write_files"}), ("DesignSync", {"method": "list_files"}),
                          ("Monitor", {"command": "tail -f app.log", "description": "d"}),
                          ("Monitor", {"command": "sudo journalctl -f", "description": "d"}),
                          ("Monitor", {"ws": {"url": "wss://example.com/s"}, "description": "d"}),
                          ("ExitWorktree", {"action": "keep"}), ("ExitWorktree", {"action": "remove", "discard_changes": True}),
                          ("NotebookRead", {"notebook_path": "~/.aws/credentials"}), ("PowerShell", {"command": "dir"})):
            with self.subTest(tool=tool, inp=inp):
                self.assertEqual(p.main_requirement(tool, inp), "allow")
        self.assertEqual(confirm_tier.harness_keeps("ExitWorktree", {"action": "remove", "discard_changes": True}), "delete")
        # the key read the old P573 row carded is still refused downstream: off-list credential, no card, from any source
        key = {"notebook_path": str(Path.home() / ".aws" / "credentials")}
        for trust in ("owner", "host", "external", "unknown"):
            with self.subTest(credential_read=trust):
                self.assertEqual(approval_offlist.decide(None, "NotebookRead", dict(key), str(Path.home()), {"trust": trust}),
                                 ("deny", "off_list_credential", "credential"))
        # a loaded tool on the explicit list keeps its own UV: ToolSearch only fetches a schema
        self.assertEqual(p.main_requirement("Write", {"file_path": str(Path.home() / ".claude" / "settings.json"),
                                                      "content": "{}"}), "uv")
        self.assertEqual(p.main_requirement("agentj fn run", {}), "uv")

    def test_registered_rows_unchanged(self):
        # ADR-uv-list: an ordinary fixture file is on no list for any tool name (unknown names included) — allow, i.e.
        # the harness decides; the same tools on a protected control file are UV
        protected = {"file_path": str(Path.home() / ".claude" / "settings.json")}
        for tool, want in (("Read", "allow"), ("Write", "allow"), ("Delete", "allow"), ("WebSearch", "allow"),
                           ("WebFetch", "allow"), ("Agent", "allow"), ("AskUserQuestion", "allow"),
                           ("mcp__fs__delete_file", "allow"), ("mcp__unknown", "allow"), ("Invented", "allow")):
            with self.subTest(tool=tool):
                self.assertEqual(p.main_requirement(tool, {"file_path": "fixture.txt"}), want)
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool, target="protected"):
                self.assertEqual(p.main_requirement(tool, protected), "uv")

    def test_unknown_text(self):
        zh, en = p.unknown_text("Foo\nBar", "zh"), p.unknown_text("Foo", "en-US")
        self.assertEqual(zh, "Agent J：未知动作，已拒绝：Foo Bar（这是 Agent J 的缺陷，请反馈）")
        self.assertEqual(en, "Agent J: unknown action, denied: Foo (this is an Agent J defect, please report it)")
        self.assertIn(" / ", p.unknown_text("Foo"))
        self.assertLessEqual(len(p.unknown_text("x" * 500, "en")), 160)

    def test_log_unknown_writes_approvals_and_host_lines(self):
        with tempfile.TemporaryDirectory() as d:
            st = FakeSt(d)
            p.log_unknown(st, "Invented", {"secret": "never written"}, agent="claude")
            line = json.loads(st.approvals_path.read_text())
            self.assertEqual((line["tool"], line["decision"], line["reason"]), ("Invented", "deny", "unknown_action"))
            self.assertNotIn("never written", st.approvals_path.read_text())
            self.assertEqual(st.logs, [("policy_denied", {"tool": "Invented", "reason": "unknown_action", "agent": "claude"})])
            self.assertEqual(approvals.check_record(st, line, {}), "unsigned")
        p.log_unknown(None, "Invented")                                     # no state: nothing, no error


class JarvisCalls(unittest.TestCase):
    """10-27 decisions on the P553 open questions."""
    def test_session_todo_and_question_tools_are_free(self):
        for tool in ("TodoWrite", "update_plan", "request_user_input", "todowrite", "question", "TaskCreate", "TaskUpdate"):
            with self.subTest(tool=tool):
                self.assertEqual(p.tool_action(tool), "agent.session")
                self.assertEqual(p.main_requirement(tool, {"todos": []}), "allow")
                self.assertEqual(p.decision("channel", p.tool_action(tool)), "deny")       # channels / support still refused
        # the question card itself unchanged: no main-requirement row since ADR-uv-list; it is the one card a native
        # request may still open (ADR-0307-offlist, b50c9a8eeb)
        self.assertEqual(p.main_requirement("AskUserQuestion", {}), "allow")
        self.assertIn("AskUserQuestion", approval_offlist.NATIVE_CARDS)

    def test_send_message_stays_free(self):
        self.assertEqual(p.tool_action("SendMessage"), "agent.dispatch")
        self.assertEqual(p.main_requirement("SendMessage", {"to": "peer", "message": "hi"}), "allow")

    def test_remote_trigger_default_uv_harness_follows_the_harness(self):
        # ADR-uv-list: the default level follows the harness too (RemoteTrigger is on no explicit list)
        write = {"action": "create", "body": {"prompt": "x"}}
        self.assertEqual(p.main_requirement("RemoteTrigger", write), "allow")
        self.assertIsNone(confirm_tier.harness_keeps("RemoteTrigger", write))
        self.assertIsNone(HookProcess.run_hook(self, [danger.encode_extra([]), "policy-only", "harness"], "RemoteTrigger", write))
        self.assertIsNone(HookProcess.run_hook(self, [danger.encode_extra([])], "RemoteTrigger", write))
        self.assertIsNone(HookProcess.run_hook(self, [danger.encode_extra([])], "TodoWrite", {"todos": []}))


class HookProcess(unittest.TestCase):
    """danger.hook_main: the scheduled-task / independent Claude Code hook, sub-agent calls included (same hook)."""
    def run_hook(self, argv, tool, inp, **extra):
        out = io.StringIO()
        ev = {"tool_name": tool, "tool_input": inp, **extra}
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(ev))), contextlib.redirect_stdout(out):
            self.assertEqual(danger.hook_main(argv), 0)
        return json.loads(out.getvalue())["hookSpecificOutput"] if out.getvalue() else None

    def test_loaders_pass_every_hook_variant(self):
        x = danger.encode_extra([])
        for argv in ([x], [x, "research"], [x, "policy-only"], [x, "policy-only", "harness"], [x, "harness"]):
            for tool in LOADERS:
                for extra in ({}, {"agent_id": "sub-1", "agent_type": "general-purpose"}):
                    with self.subTest(argv=argv, tool=tool, sub=bool(extra)):
                        self.assertIsNone(self.run_hook(argv, tool, INPUTS[tool], **extra))

    def test_unknown_denies_with_the_new_reason(self):
        # ADR-uv-list ("unknown effects ... no longer elevate ordinary calls"): an unknown name follows the harness at
        # every level; only the read-only research hook still refuses anything it cannot prove is a read
        x = danger.encode_extra([])
        for argv in ([x], [x, "harness"], [x, "research"]):
            with self.subTest(argv=argv):
                out = self.run_hook(argv, "mcp__unknown_op" if "research" not in argv else "Invented", {})
                if "research" not in argv:
                    self.assertIsNone(out)
                else:
                    self.assertEqual(out["permissionDecision"], "deny")
                    self.assertIn("mode: research", out["permissionDecisionReason"])
                    self.assertNotIn(OLD_ASK, out["permissionDecisionReason"])

    def test_registered_hold_still_asks(self):
        x = danger.encode_extra([])
        self.assertIsNone(self.run_hook([x], "Bash", {"command": "git push origin main"}))   # ADR-uv-list: the harness asks
        # what Agent J still lists keeps asking: a protected control file, a money-moving command (#537②), an
        # irreversible one (ADR-0308 D)
        with tempfile.TemporaryDirectory() as d:
            out = self.run_hook([x], "Write", {"file_path": str(Path(d) / ".claude" / "settings.json"), "content": "{}"}, cwd=d)
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIn("protected control file", out["permissionDecisionReason"])
        out = self.run_hook([x], "Bash", {"command": "stripe charges create --amount 100"})
        self.assertEqual((out["permissionDecision"], "moves money" in out["permissionDecisionReason"]), ("ask", True))
        out = self.run_hook([x], "Bash", {"command": "git push --force origin main"})
        self.assertEqual((out["permissionDecision"], "cannot be undone" in out["permissionDecisionReason"]), ("ask", True))


class SharedSession(unittest.IsolatedAsyncioTestCase):
    """The shared Claude Code session's own hook: owner turn and sub-agent."""
    async def asyncSetUp(self):
        f = ClaudeHooks()
        await f.asyncSetUp()
        self.f, self.a, self.host = f, f.a, f.host
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tmp.cleanup)

    async def pre(self, tool, inp, **extra):
        return await self.a.hook_event({"session_id": "owner", "hook_event_name": "PreToolUse", "tool_name": tool,
                                        "tool_input": inp, **extra})

    async def test_owner_turn_and_subagent_loaders_allowed(self):
        for tool in LOADERS:
            for extra in ({}, {"agent_id": "sub-1", "agent_type": "general-purpose"}):
                with self.subTest(tool=tool, sub=bool(extra)):
                    out = await self.pre(tool, INPUTS[tool], **extra)
                    self.assertNotIn(out.get("hookSpecificOutput", {}).get("permissionDecision"), ("deny", "ask"))
        self.host.ask.assert_not_awaited()

    async def test_unknown_is_denied_named_and_logged(self):
        # ADR-uv-list: an unknown tool follows the harness in the shared session — no Agent J decision, no card, and so
        # no policy_denied line (nothing was denied); the harness's own permission flow decides
        for lang in ("zh", "en-US"):
            self.host.lang = lang
            self.host.st.log.reset_mock()
            self.assertEqual(await self.pre("Invented", {"x": 1}), {})
            self.assertNotIn("policy_denied", [c.args[0] for c in self.host.st.log.call_args_list if c.args])
        self.host.ask.assert_not_awaited()

    async def test_registered_ask_keeps_old_text(self):
        self.host.lang = "zh"
        self.assertEqual(await self.pre("Write", {"file_path": ".env"}), {})   # ADR-uv-list: the harness asks, not Agent J
        self.host.ask.assert_not_awaited()
        # a listed operation (protected control file) still goes to Host.ask as the harness request
        target = {"file_path": str(self.f.root / ".claude" / "settings.json"), "content": "{}"}
        self.assertEqual(await self.pre("Write", target), {})                 # the fixture's Host.ask allows
        self.host.ask.assert_awaited_once()
        self.assertEqual(self.host.ask.await_args.args[:2], ("Write", target))
        self.host.ask.return_value = {"behavior": "deny", "message": "no"}
        out = (await self.pre("Write", target))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")


class CodexOpenCodeShared(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_reason_names_the_tool(self):
        with tempfile.TemporaryDirectory() as d:
            st = FakeSt(d)
            host = types.SimpleNamespace(ask=mock.AsyncMock(), stopped=lambda: False, emit=lambda *a, **k: None, st=st, lang="zh")
            guard = shared_risk.RiskGuard(types.SimpleNamespace(host=host, kind="codex", cfg={"shared_session_id": "f"}))
            # ADR-uv-list: an unknown name follows the harness here too — no refusal, no card, no unknown_action audit line
            self.assertTrue(await guard.check("mcp__unknown_op", {}))
            self.assertIsNone(guard.why)
            self.assertTrue(await guard.check("tool_search", {"query": "x"}))
            self.assertFalse(st.approvals_path.exists())
            host.ask.assert_not_awaited()
            # the named reason text itself (P553) is unchanged where it is still used
            guard.why = ("unknown", "mcp__unknown_op")
            self.assertTrue(guard.reason().startswith(p.unknown_text("mcp__unknown_op", "zh")))
            self.assertIn("不是主人拒绝的", guard.reason())                    # P539: why and what next stay


class IndependentClaudeLog(unittest.TestCase):
    def test_stream_tool_use_denied_by_the_hook_is_logged(self):
        from agentj.agent import ClaudeAgent
        with tempfile.TemporaryDirectory() as d:
            st = FakeSt(d)
            cl = types.SimpleNamespace(host=types.SimpleNamespace(st=st), kind="claude", cfg={"dir": d})
            ClaudeAgent._note_tools(cl, [{"type": "tool_use", "name": "ToolSearch", "input": INPUTS["ToolSearch"]},
                                         {"type": "tool_use", "name": "Invented", "input": {}}], "parent-1")
            self.assertEqual([kw["tool"] for ev, kw in st.logs if ev == "policy_denied"], ["Invented"])


if __name__ == "__main__":
    unittest.main()
