"""0313 systurn-ux (paid ticket st_WKlT, co-22aee8 on 0.31.2; Jarvis hit items 1, 2, 6 on a developer Linux box).

1. (0.33.0 zero-intercept: system-turn read lists are gone; every harness call reaches the harness unchanged.)
2. A sub-agent the owner's turn launched keeps that owner source while the main session runs a system turn, until it
   ends or times out (hosted Claude: late stream evidence; shared Claude: the compaction's SessionStart).
7. `agentj card todo add 标题` (title as a positional word) adds the item; an empty title names `--text`.

Real Host.ask / Board / Notifier (test_p450 harness), fake HOME, temp dirs only.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import claude_children, provenance  # noqa: E402
from agentj.compose import Send  # noqa: E402

from test_p0zhh_claude_children import Sources  # noqa: E402

AJ = pathlib.Path(__file__).resolve().parents[1] / "agentj"


class RuleConsistency(unittest.TestCase):
    """0.33.0 zero-intercept: the system-turn read list (closed_read / output_folder) is gone; only the /clear hygiene check stays."""

    def test_systurn_ux_clear_drops_the_touched_record(self):
        """security r1 F8: both /clear paths drop the record outright (the epoch may not move on an empty history)."""
        text = (AJ / "serve.py").read_text(encoding="utf-8")
        for mark in ('self.hist.reset("shared-clear")', 'if self.hist.reset("clear"):'):
            at = text.index(mark)
            self.assertIn('self.__dict__.pop("_touched_paths", None)', text[at - 200:at + 200], mark)


# ---------------------------------------------------------------- 2: hosted Claude sub-agents
class HostedChild(Sources):
    """A background sub-agent the owner's phone turn launched (Claude's Agent tool), asking while the main session runs
    a system turn."""

    def system_turn(self, kind):
        if kind == "compact":
            s = Send("compact", "t", 0, text="(handoff)", by="compact_resume")
            s.source, s.compact_resume = provenance.system(), True
            self.agent.cur_send = s
            self.roster.sent("sys", s)
            self.note("system", subtype="init", user_message_uuids=["sys"])
            self.note("user", uuid="sys", isReplay=True)
        else:     # Claude's own notification turn for another background job
            self.note("system", subtype="task_notification", status="completed", tool_use_id="bg", task_id="bgt",
                      run_id="bgr")
            self.roster.idle = True
            self.note("system", subtype="init")
            self.note("user", isReplay=True, origin={"kind": "task-notification", "producer": "session-task", "runId": "bgr"})

    async def child_asks(self, ident, tool, inp, delay):
        async def emit():
            await asyncio.sleep(delay)
            self.tool(ident, tool, inp, child=True)
        task = asyncio.create_task(emit())
        try:
            return await self.ask(ident, tool, inp)
        finally:
            await task

    async def test_systurn_ux_child_keeps_owner_source_through_system_turns(self):
        self.launch()
        for child in self.roster.children.values():
            child.launch.until = time.monotonic() - 1
        for n, kind in enumerate(("compact", "native")):
            self.system_turn(kind)
            for m, (tool, inp) in enumerate((("Bash", {"command": f"printf x > child-{n}.txt"}),
                                              ("Read", {"file_path": "/etc/hostname"}))):
                src, res = await self.child_asks(f"c{n}{m}", tool, inp, 0.0)
                self.assertEqual((src["type"], res["behavior"]), ("owner_remote", "allow"), (kind, tool, res.get("message")))

    async def test_systurn_ux_child_stream_lag_still_binds_to_its_launch(self):
        """The permission request can reach the host before Claude's stream line naming the call (a busy host during a
        system turn): the child's owner source still applies once the line arrives."""
        self.launch()
        self.system_turn("compact")
        src, res = await self.child_asks("late", "Read", {"file_path": "/etc/hostname"}, 0.6)
        self.assertEqual((src["type"], res["behavior"]), ("owner_remote", "allow"), res.get("message"))
        self.assertNotIn("Controller state changed", res.get("message", ""))

    async def test_systurn_ux_child_started_after_its_launch_expired_is_unknown(self):
        self.roster.sent("nonce", self.owner)
        self.note("user", uuid="nonce", isReplay=True)
        self.tool("agent-call", "Agent", {"run_in_background": True})
        launch = self.roster.offers["agent-call"][0]
        launch.until = time.monotonic() - 1
        self.note("system", subtype="task_started", task_type="local_agent",
                  tool_use_id="agent-call", task_id="native-child", run_id="native-run")
        self.note("result")
        self.system_turn("compact")
        src, res = await self.child_asks("old", "Bash", {"command": "printf x > late.txt"}, 0.0)
        # Sources.ask checks the off_list audit and input digest. There must be no owner grant or card.
        self.assertEqual((src["type"], src["trust"], res["behavior"]), ("unknown", "unknown", "allow"))
        self.assertFalse(any(obj.get("t") == "ask" for _, obj in self.sent if isinstance(obj, dict)))

    async def test_systurn_ux_unbound_request_is_still_unknown(self):
        """No stream line ever names the call: the wait ends and the request stays unknown (no owner borrowing)."""
        self.launch()
        self.system_turn("compact")
        src, res = await self.ask("never", "Bash", {"command": "printf x > ghost.txt"})
        # Sources.ask checks the off_list audit and input digest. There must be no owner grant or card.
        self.assertEqual((src["type"], src["trust"], res["behavior"]), ("unknown", "unknown", "allow"))
        self.assertFalse(any(obj.get("t") == "ask" for _, obj in self.sent if isinstance(obj, dict)))


# ---------------------------------------------------------------- 2: shared Claude sub-agents
class SharedChild(unittest.TestCase):
    """The owner's terminal Claude session (hooks): a sub-agent launched in an owner turn asks after the main session
    compacted (SessionStart source=compact) — the recovery turn must not wipe its owner source."""

    def setUp(self):
        from test_p172 import SubAgentCard
        self.fx = SubAgentCard("test_card_names_the_sub_agent")
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def run_child(self, between):
        from agentj import shared  # noqa: F401
        seen = {}

        async def ask(tool, inp, gone=None, **kw):
            seen["source"] = provenance.turn_source(a)
            return {"behavior": "allow" if provenance.is_owner(seen["source"]) else "deny"}
        a = self.fx.agent(ask)

        def ev(name, **kw):
            return {"hook_event_name": name, "session_id": "owner", **kw}

        async def go():
            await a.hook_event(ev("UserPromptSubmit", prompt="出图"))
            await a.hook_event(ev("PreToolUse", tool_name="Agent", tool_input={"subagent_type": "general-purpose",
                                                                                "prompt": "render", "run_in_background": True}))
            await a.hook_event(ev("SubagentStart", agent_id="sub1", agent_type="general-purpose"))
            await a.hook_event(ev("Stop", last_assistant_message="派好了"))
            for e in between:
                await a.hook_event(ev(*e[:1], **e[1]))
            inp = {"command": "cp out/a.png /tmp/x.png"}
            await a.hook_event(ev("PreToolUse", tool_name="Bash", tool_input=inp, agent_id="sub1", agent_type="general-purpose"))
            return await a.hook_event(ev("PermissionRequest", tool_name="Bash", tool_input=inp, agent_id="sub1"))
        res = asyncio.run(go())
        return res, seen.get("source")

    def test_systurn_ux_shared_child_keeps_owner_after_compaction(self):
        res, source = self.run_child([("PreCompact", {"trigger": "auto"}), ("SessionStart", {"source": "compact"}),
                                      ("PostCompact", {"trigger": "auto"})])
        self.assertTrue(provenance.is_owner(source), source)
        self.assertEqual(res["hookSpecificOutput"]["decision"]["behavior"], "allow")

    def test_systurn_ux_shared_child_source_still_ends_at_clear_and_stop(self):
        for between in ([("SessionStart", {"source": "clear"})], [("SubagentStop", {"agent_id": "sub1"})]):
            with self.subTest(between=between[0][0]):
                res, source = self.run_child(between)
                self.assertFalse(provenance.is_owner(source), source)


# ---------------------------------------------------------------- 7: `agentj card todo add 标题`
class TodoPositional(unittest.TestCase):
    def setUp(self):
        import contextlib
        import io
        from agentj import jcards
        t = tempfile.TemporaryDirectory(prefix="0313ux-")
        self.addCleanup(t.cleanup)
        self.root = pathlib.Path(t.name) / "state"
        self.root.mkdir()
        jcards._save_switches(self.root, {"todo": False})

        def cli(*args):
            out = io.StringIO()
            with mock.patch("agentj.state.state_dir", return_value=self.root), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(out):
                try:
                    code = jcards.command(["todo", *args])
                except SystemExit as e:
                    code = e.code
            return code, out.getvalue()
        self.cli = cli

    def items(self):
        from agentj import jcards_todo
        return [i["text"] for i in jcards_todo.listing(self.root, "list", None)["items"]]

    def test_systurn_ux_todo_add_takes_a_positional_title(self):
        code, out = self.cli("add", "买牛奶")
        self.assertEqual(code, 0, out)
        code, out = self.cli("add", "核对", "外接盘", "产物")       # unquoted words: one title
        self.assertEqual(code, 0, out)
        self.assertEqual(self.items(), ["买牛奶", "核对 外接盘 产物"])

    def test_systurn_ux_todo_empty_title_names_the_text_flag(self):
        code, out = self.cli("add")
        self.assertEqual(code, 1)
        self.assertIn("--text", out)
        code, out = self.cli("add", "两个标题", "--text", "另一个")
        self.assertNotEqual(code, 0)
        self.assertIn("--text", out)
        self.assertEqual(self.items(), [])

    def test_systurn_ux_todo_positional_on_other_ops_points_to_entry(self):
        code, out = self.cli("add", "--text", "看牙")
        self.assertEqual(code, 0, out)
        code, out = self.cli("done", "看牙")
        self.assertNotEqual(code, 0)
        self.assertIn("--entry", out)


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for case in (RuleConsistency, HostedChild, SharedChild, TodoPositional):
        suite.addTests(case(n) for n in loader.getTestCaseNames(case) if n.startswith("test_systurn_ux_"))
    return suite


if __name__ == "__main__":
    unittest.main()
