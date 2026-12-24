"""0.30.7 merge review S1 / S2 (Jarvis rulings 2026-11-11, pending the chairman for the charge list).

S1 ①: Agent J's "absent owner sandbox_mode = danger-full-access" default is for the owner's own turns only. The channel
avatar thread keeps Codex's native sandbox; a host_read / external / unknown turn on the main thread is narrowed per turn
(turn/start sandboxPolicy) and the next owner turn gets FULL back — only after our own narrowing. Explicit owner config
and research are untouched. Ordinary off-list requests follow the native policy.
S2 / #537②: unknown-source charges require the same verification as owner charges in standard mode.
0.33.0 zero-intercept tunnel (chairman 2026-12-21): a harness charge is no longer recognised (uv_list.charge_command is
gone) — no card, no refusal, from any source; the charge-list, off-list and charge-card tests are deleted and the hook
tests pin that a charge passes like any other command. The S1 sandbox rules stay.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import unittest
from unittest import mock
from unittest.mock import AsyncMock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import agent_codex, approval_offlist, codex_perm  # noqa: E402


AJ = pathlib.Path(__file__).resolve().parents[1]
OWNER = approval_offlist._make("owner_remote", "iPhone", "owner")
HOST = approval_offlist._make("host_heartbeat", None, "host")
COMPACT = approval_offlist._make("host_system", ("压缩恢复", "compaction recovery"), "host_read")
FRIEND = approval_offlist._make("friend", "f1", "external")
UNKNOWN = approval_offlist._make("unknown", None, "unknown")
AVATAR = approval_offlist._make("avatar", "mail", "host_read")


class Host:
    def __init__(self):
        self.agent = None


def main_codex(human=None):
    h = Host()
    a = agent_codex.CodexAgent(h, {"kind": "codex", "dir": "/tmp", "model": None})
    h.agent = a
    a.human = dict(human or {})
    return a


def avatar_codex(human=None):
    class Side(agent_codex.CodexAgent):          # a thread that is not the owner's main one
        owner_thread = False
    a = Side(Host(), {"kind": "codex", "dir": "/tmp", "model": None}, persist=False)
    a.human = dict(human or {})
    return a


class Policy(unittest.TestCase):
    def test_owner_thread_default_is_full_on_start_and_resume(self):
        a = main_codex()
        self.assertEqual(a.policy(), {"sandbox": codex_perm.FULL})   # S6: start and resume both name it
        self.assertEqual(a.perm_source, "agentj")

    def test_avatar_thread_keeps_native_sandbox(self):
        a = avatar_codex()
        self.assertFalse(a.owner_thread)
        self.assertNotIn("sandbox", a.policy())
        self.assertNotIn("approvalPolicy", a.policy())
        self.assertEqual(a.perm_source, "codex")
        self.assertEqual(avatar_codex({"sandbox_mode": "workspace-write"}).policy(), {"sandbox": "workspace-write"})

    def test_explicit_config_and_research_win(self):
        self.assertEqual(main_codex({"sandbox_mode": "read-only"}).policy()["sandbox"], "read-only")
        r = agent_codex.CodexAgent(None, {"kind": "codex", "dir": "/tmp"}, research=True)
        r.human = {}
        self.assertEqual(r.policy()["sandbox"], "read-only")


class TurnSandbox(unittest.TestCase):
    def step(self, a, src, reported=None):
        with mock.patch.object(approval_offlist, "source", return_value=src):
            out = a._turn_sandbox()
        if out is not None:
            a.thread["sandbox"] = out
        return out

    def test_non_owner_turn_is_narrowed_and_owner_gets_full_back(self):
        a = main_codex()
        a.policy()
        a.thread = {"sandbox": {"type": "dangerFullAccess"}}
        self.assertIsNone(self.step(a, OWNER))
        self.assertIsNone(self.step(a, HOST))                          # heartbeat = host trust: full access
        for src in (COMPACT, FRIEND, UNKNOWN):
            a.thread = {"sandbox": {"type": "dangerFullAccess"}}
            narrowed = self.step(a, src)
            self.assertEqual(narrowed, {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False}, src["type"])
            self.assertIsNone(self.step(a, FRIEND))                    # already narrowed: nothing more to send
            self.assertEqual(self.step(a, OWNER), {"type": "dangerFullAccess"})
            self.assertIsNone(self.step(a, OWNER))

    def test_unreported_sandbox_counts_as_what_was_asked(self):
        a = main_codex()
        a.policy()
        a.thread = {}
        self.assertIsNotNone(self.step(a, UNKNOWN))

    def test_a_restriction_codex_returned_is_never_widened(self):
        a = main_codex()
        a.policy()
        a.thread = {"sandbox": {"type": "workspaceWrite"}}           # project / Codex said so, not our narrowing
        self.assertIsNone(self.step(a, OWNER))
        self.assertIsNone(self.step(a, FRIEND))

    def test_explicit_config_desktop_research_untouched(self):
        a = main_codex({"sandbox_mode": "danger-full-access"})
        a.policy()
        a.thread = {"sandbox": {"type": "dangerFullAccess"}}
        self.assertIsNone(self.step(a, FRIEND))                         # the owner chose full access for everything
        a.perm_source = "desktop"
        self.assertIsNone(self.step(a, FRIEND))

    def test_not_the_main_thread_untouched(self):
        a = main_codex()
        a.policy()
        a.host.agent = object()
        a.thread = {"sandbox": {"type": "dangerFullAccess"}}
        self.assertIsNone(self.step(a, FRIEND))

    def test_avatar_thread_resumed_full_is_narrowed(self):
        a = avatar_codex()
        a.policy()
        a.thread = {"sandbox": {"type": "workspaceWrite"}}
        self.assertIsNone(a._turn_sandbox())                            # native already: left alone
        a.thread = {"sandbox": {"type": "dangerFullAccess"}}            # an old thread that kept full access
        self.assertEqual(a._turn_sandbox()["type"], "workspaceWrite")
        a.thread = {}
        self.assertIsNone(a._turn_sandbox())                            # nothing asked, nothing known: native

    def test_turn_start_carries_the_override_and_notice_names_the_source(self):
        a = main_codex()
        a.policy()
        a.tid, a.thread, a.persist = "t1", {"sandbox": {"type": "dangerFullAccess"}}, False
        sent = []

        async def start(_a, method, params):
            sent.append((method, dict(params)))
            return {"turn": {"id": "turn-1"}}

        async def go():
            a._ready = mock.AsyncMock(return_value=True)
            a.await_turn = mock.AsyncMock()
            a.deliver = lambda fn: fn()
            with mock.patch("agentj.quota_refresh.start", new=start), \
                    mock.patch.object(approval_offlist, "source", return_value=FRIEND):
                await a.turn("hello")
            with mock.patch("agentj.quota_refresh.start", new=start), \
                    mock.patch.object(approval_offlist, "source", return_value=OWNER):
                notice = a.policy_notice()
                await a.turn("hello again")
            return notice
        notice = asyncio.run(go())
        self.assertEqual(sent[0][1]["sandboxPolicy"]["type"], "workspaceWrite")
        self.assertIn("不是主人本人", notice)
        self.assertIn("not the owner", notice)
        self.assertEqual(sent[1][1]["sandboxPolicy"], {"type": "dangerFullAccess"})

    def test_mismatch_notice_has_english(self):                         # merge review S5
        a = main_codex()
        a.policy()
        a.thread = {"sandbox": {"type": "workspaceWrite"}}
        text = a.policy_notice()
        self.assertIn("agentj codex-sandbox status", text)
        self.assertIn("not the full access Agent J asked for", text)


class Hooks(unittest.TestCase):
    def test_native_path_guard_sends_a_charge_to_host_ask(self):
        from agentj import shared_risk
        a = mock.Mock(kind="opencode", cfg={"dir": "/tmp"}, sid="s1")
        a.host.ask = mock.AsyncMock(return_value={"behavior": "deny", "message": "no"})
        a.host.st.root = "/nonexistent-state"
        g = shared_risk.NativePathGuard(a)

        def ev(cmd):
            return {"hook_event_name": "PreToolUse", "tool_name": "bash", "tool_input": {"command": cmd},
                    "cwd": "/tmp", "session_id": "s1"}
        self.assertEqual(asyncio.run(g.hook_event(ev("ls -la"))), {})
        a.host.ask.assert_not_called()
        # 0.33.0 zero-intercept tunnel: a charge passes the guard like any other command; Host.ask is not consulted.
        self.assertEqual(asyncio.run(g.hook_event(ev("stripe charges create --amount 500"))), {})
        a.host.ask.assert_not_called()

    def test_claude_hook_asks_for_a_charge(self):
        from agentj import agent
        a = agent.ClaudeAgent(None, {"kind": "claude", "dir": "/tmp", "_workflow_ceo": True, "follow_harness": True})
        argv = a.argv(None)
        cmd = json.loads(argv[argv.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        env = {**os.environ, "PYTHONPATH": str(AJ)}
        # 0.33.0 zero-intercept tunnel: the installed hook no longer asks for a charge.
        for c, want in (("stripe charges create --amount 500", None), ("stripe prices create --unit-amount 5", None)):
            p = subprocess.run(["sh", "-c", cmd], input=json.dumps({"tool_name": "Bash", "tool_input": {"command": c},
                               "cwd": "/tmp"}), capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            got = json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] if p.stdout.strip() else None
            self.assertEqual(got, want, c)


# ------------------------------------------------------------------ Round 2 (security review r2)
from test_p51_codex_shared import Base as SharedBase, SID  # noqa: E402
from test_p73_f30_codex_perm import DEFAULT_CTX  # noqa: E402

WEBHOOK = approval_offlist._make("webhook", "h1", "external")
BG_DONE = approval_offlist._make("host_system", ("后台活结束", "background job done"), "host_read")
NARROW = {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False}


class SharedCodexTurns(SharedBase):
    """R1: a shared Codex session under the F30 default sends dangerFullAccess on every turn/start (self.original);
    a non-owner turn must carry the narrowed policy instead, and the next owner turn full access again."""
    async def session(self, human=None):
        self.rollout(SID, ctx={"cwd": str(self.proj), **DEFAULT_CTX})
        a = self.main_agent(SID)
        a.human = dict(human or {})
        await a._thread()
        starts = []

        async def call(method, params, timeout=60):
            if method == "turn/start":
                starts.append(dict(params))
                return {"turn": {"id": "turn-%d" % len(starts)}}
            return {}
        a.call = AsyncMock(side_effect=call)
        a._ready = AsyncMock(return_value=True)
        a.remind = AsyncMock()
        a.await_turn = AsyncMock()
        a.read_desktop = mock.Mock()
        a.phone_choice = lambda: {}

        async def deliver(fn):
            return await fn()
        a.deliver = deliver
        return a, starts

    async def turn(self, a, src):
        with mock.patch.object(approval_offlist, "source", return_value=src):
            await a.turn("x")

    async def test_webhook_and_background_done_narrowed_owner_full(self):
        a, starts = await self.session()
        self.assertEqual(a.perm_source, "agentj")
        await self.turn(a, OWNER)
        await self.turn(a, WEBHOOK)
        await self.turn(a, OWNER)
        await self.turn(a, BG_DONE)
        await self.turn(a, HOST)
        got = [s.get("sandboxPolicy") for s in starts]
        full = {"type": "dangerFullAccess"}
        self.assertEqual(got, [full, NARROW, full, NARROW, full])
        self.assertEqual(a.original["sandboxPolicy"], full, "the thread's own policy is untouched")

    async def test_narrowed_turn_sets_the_ceiling_and_names_the_source(self):
        a, _ = await self.session()
        await self.turn(a, WEBHOOK)
        self.assertEqual(a.thread["sandbox"], NARROW)
        self.assertIn("not the owner", a.policy_notice())
        await self.turn(a, OWNER)
        self.assertEqual(a.thread["sandbox"], {"type": "dangerFullAccess"})

    async def test_explicit_owner_config_untouched(self):
        a, starts = await self.session({"sandbox_mode": "danger-full-access"})
        self.assertEqual(a.perm_source, "config")
        await self.turn(a, WEBHOOK)
        self.assertEqual(starts[-1]["sandboxPolicy"], {"type": "dangerFullAccess"})


class RiskGuardCharge(unittest.TestCase):
    """R2: the shared pre-tool guard sends a listed charge to Host.ask with the native context (card decided there).
    0.33.0 zero-intercept tunnel: nothing is sent to Host.ask any more (the charge test is deleted)."""
    def guard(self, answer):
        from agentj import shared_risk
        a = mock.Mock(kind="codex", cfg={"dir": "/tmp"}, tid="t1")
        a.host.stopped.return_value = False
        a.host.st.root = "/nonexistent-state"
        a.host.ask = mock.AsyncMock(return_value=answer)
        return shared_risk.RiskGuard(a), a


    def test_ordinary_command_is_not_asked(self):
        g, a = self.guard({"behavior": "deny"})
        with mock.patch("agentj.policy_registry.main_requirement", return_value="allow"):
            self.assertTrue(asyncio.run(g._check("Bash", {"command": "ls -la"})))
        a.host.ask.assert_not_awaited()


class ReviewRound2(unittest.TestCase):
    """L2: review/start cannot carry a sandboxPolicy — a non-owner /review on a full-access thread is refused."""
    def agent(self):
        h = mock.Mock()
        a = agent_codex.CodexAgent(h, {"kind": "codex", "dir": "/tmp", "model": None})
        h.agent = a
        a.human = {}
        a.policy()
        a.tid, a.thread, a.persist = "t1", {"sandbox": {"type": "dangerFullAccess"}}, False
        a._ready = mock.AsyncMock(return_value=True)
        a.await_turn = mock.AsyncMock()
        a.fail_notice = mock.Mock()
        sent = []

        async def start(_a, method, params):
            sent.append(method)
            return {"turn": {"id": "turn-1"}}
        a.deliver = lambda fn: fn()
        return a, sent, start

    def test_non_owner_review_refused_owner_review_runs(self):
        a, sent, start = self.agent()

        async def go(src):
            with mock.patch("agentj.quota_refresh.start", new=start), \
                    mock.patch.object(approval_offlist, "source", return_value=src):
                await a.turn("/review")
        asyncio.run(go(FRIEND))
        self.assertEqual(sent, [])
        self.assertIn("not the owner", a.fail_notice.call_args.args[0])
        asyncio.run(go(OWNER))
        self.assertEqual(sent, ["review/start"])

if __name__ == "__main__":
    unittest.main()
