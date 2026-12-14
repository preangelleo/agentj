"""0.31.18 security review (SECURITY-0318-handoff-owner-side-1214, Jarvis-approved remove-only fix): `handoff.owner_side`
gave the card-free own-handoff shortcut (`approval_offlist.answer` → allow / own_handoff) to turns that are not Agent J's
own words.

H1  own mode: a webhook notice (`hook_service._to_agent`: source=system + hook_notice) or an inbox batch notice
    (`event_inbox._mixed`: hook_notice=BATCH_HOOK) could write handoff/compact.md / clear.md with no card — outside data
    then becomes the next session's "own notes" after /clear or a compaction.
H2  shared mode: a loop wake-up / untrusted task-notification sets only native_source=system (shared.py proactive_origin
    branch), untrusted_state stays None → owner_side True.
H3  shared mode: an unnamed prompt while `running` clears untrusted_state (shared.py UserPromptSubmit branch) → a system
    Send (heartbeat, hook notice) still in flight gets owner_side True.
H4  shared mode: untrusted() forgets the mark after DESKTOP_IDLE_WAIT → owner_side True.
Fix (only refuses): a current Send that is not `provenance.unattended_send` → False; any agent with an `untrusted()`
(shared Claude) → False for every system turn until a host-held proof exists (0.31.19 design).

The matrix test pins every (mode × turn × action) cell the review asked to keep: owner turns and the host's own
hello / handoff / compaction-recovery / heartbeat turns behave exactly as before in both modes. `python -m
test_0318_owner_side_holes` prints the same matrix as JSON (used to compare the tree before and after the fix).
Temp dirs only; real State / Host / SharedClaudeAgent; no harness, no network, no systemctl."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import handoff, provenance, shared, shared_turn_origin
from agentj import switch_harness as sw
from agentj.compose import Send
from agentj.heartbeat import HeartbeatSend

SID = "shared-desk-0318os"
ADDR = "/tmp/agentj-0318os.sock"
ACTIONS = ("read compact.md", "write compact.md", "read switch.md", "write switch.md")


def _compact_resume():
    s = Send("compact", "sid-0318-cr", 1, text="resume", by="compact_resume")
    s.source = provenance.system()
    s.compact_resume = True
    return s


def _hook(name="hook"):
    s = Send(name, "sid-0318-hk", 1, text="posted", by=name)
    s.source = provenance.system()
    s.hook_notice = "A" * 22 if name == "hook" else "batch"
    return s


def _owner():
    return Send("dev", "sid-0318-ow", 1, text="hi", by="phone", source=provenance.phone())


TURNS = {
    "owner phone": _owner,
    "hello (switch)": lambda: sw.HelloSend("hello"),
    "handoff write (switch)": lambda: sw.HandoffSend("write the handoff"),
    "compact_resume": _compact_resume,
    "heartbeat": lambda: HeartbeatSend(7, "beat", "k", "sha8sha8"),
    "webhook hook_notice": _hook,
    "inbox batch notice": lambda: _hook("auto"),
}
NATIVE = ("recover/prep (native, no Send)",)


class Rig:
    """A real State + Host on a temp root; own mode = a plain agent object (no untrusted()), shared = SharedClaudeAgent."""

    def __init__(self, root: Path):
        from agentj.state import State
        from agentj.serve import Host
        from agentj import working_root
        self.root = root
        self.state = root / "state"
        self.env = patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(self.state), "XDG_CONFIG_HOME": str(root / "config")})
        self.env.start()
        self.work = root / "work"
        self.work.mkdir()
        self.st = State(self.state)
        self.st.init(relay="ws://127.0.0.1:1", _setup_root=self.work)
        working_root.record(self.st, self.work)
        handoff.ensure()
        for name in (handoff.COMPACT, handoff.SWITCH):
            handoff.path(name).write_text("# Handoff\n1. next: run the tests\n")
        self.st.set_agent_config("claude", str(self.work))
        self.h = Host(self.st, events="jsonl", read_stdin=False)

    def close(self):
        self.env.stop()

    def agent(self, mode):
        if mode == "own":
            cfg = {"dir": str(self.work), "session_mode": "independent"}
            a = SimpleNamespace(kind="claude", cfg=cfg, cur_send=None)
        else:
            cfg = {"dir": str(self.work), "session_mode": "shared"}
            a = shared.SharedClaudeAgent(self.h, cfg)
            a.session = {"sessionId": SID, "pid": os.getpid(), "messagingSocketPath": ADDR}
        self.h.agent, self.h.agent_cfg = a, cfg
        return a

    async def aact(self, action):
        verb, name = action.split()
        p = str(handoff.path(name))
        tool, inp = ("Read", {"file_path": p}) if verb == "read" else ("Write", {"file_path": p, "content": "# H\n"})
        receipt = {}
        with patch("agentj.approvals.record"):
            r = await self.h.ask(tool, inp, _receipt=receipt)
        if r.get("behavior") == "allow":
            return "allow/" + str(receipt.get("reason"))
        return "deny/" + str(r.get("reason") or receipt.get("reason"))

    def act(self, action):
        return asyncio.run(self.aact(action))


def deliver(a, send, untrusted_state):
    """What SharedClaudeAgent.turn() leaves on the agent for a Send (shared.py turn: pending source + _mark_untrusted for a
    non-owner Send); `untrusted_state` overrides the mark afterwards (None = the H2–H4 states)."""
    a.cur_send = send
    if hasattr(a, "_mark_untrusted"):
        src = provenance.normalize(getattr(send, "source", None))
        a.pending_source = a.native_source = src
        if not provenance.is_owner(src):
            a._mark_untrusted("pending")
        if untrusted_state != "turn()":
            a.untrusted_state = untrusted_state


def native_host_turn(a, untrusted_state):
    """_recover / _handoff_prep: `_host_turn()` then claude_send — no Send (shared.py)."""
    a.cur_send = None
    a._host_turn()
    if untrusted_state != "turn()":
        a.untrusted_state = untrusted_state


def matrix():
    """{(mode, turn, state): {"owner_side": bool, action: decision}} for the current tree."""
    out = {}
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
        rig = Rig(Path(d))
        try:
            plan = [("own", t, "-") for t in TURNS]
            plan += [("shared", t, "turn()") for t in TURNS] + [("shared", t, "turn()") for t in NATIVE]
            plan += [("shared", t, None) for t in TURNS if t != "owner phone"] + [("shared", t, None) for t in NATIVE]
            for mode, turn, ust in plan:
                a = rig.agent(mode)
                if turn in NATIVE:
                    native_host_turn(a, ust)
                else:
                    deliver(a, TURNS[turn](), ust)
                row = {"owner_side": handoff.owner_side(a)}
                for action in ACTIONS:
                    row[action] = rig.act(action)
                out[(mode, turn, "untrusted_state=" + str(ust))] = row
        finally:
            rig.close()
    return out


# The fixed tree's matrix. Every cell outside the H1–H4 rows is identical to main 48e4a0ddb1 (compared item by item in
# the 0.31.18 report): owner turns and the host's own system turns lose nothing.
OWN = {a: "allow/own_handoff" for a in ACTIONS}
# A shared session's own system turns were already outside the shortcut on main (turn() / _host_turn() mark them
# untrusted); the ordinary decision refuses Agent J's state folder there. Unchanged here; the 0.31.19 design owns it.
SHARED_SYSTEM = {a: "deny/off_list_private_state" for a in ACTIONS}
POSITIVE = ("owner phone", "hello (switch)", "handoff write (switch)", "compact_resume", "heartbeat")


class RealOwnClasses(unittest.TestCase):
    """Security re-review nit 2: the own-mode positive control on the real agent classes (class attributes kept), not a stand-in."""

    def test_real_own_agents_keep_host_turns_and_refuse_hooks(self):
        from agentj.agent import ClaudeAgent
        from agentj.agent_codex import CodexAgent
        from agentj.agent_opencode import OpenCodeAgent
        from agentj.agent_opencode2 import OpenCodeV2Agent
        for cls in (ClaudeAgent, CodexAgent, OpenCodeAgent, OpenCodeV2Agent):
            for name, send, want in (("hello", sw.HelloSend("hello"), True),
                                     ("heartbeat", HeartbeatSend(7, "beat", "k", "sha8sha8"), True),
                                     ("owner phone", _owner(), True),
                                     ("webhook", _hook(), False), ("no send", None, False)):
                a = object.__new__(cls)
                a.cfg, a.cur_send = {"session_mode": "independent"}, send
                self.assertIs(handoff.owner_side(a), want, (cls.__name__, name))


class Matrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = matrix()

    def cell(self, mode, turn, ust):
        return self.m[(mode, turn, "untrusted_state=" + str(ust))]

    def test_positive_controls_own_mode_unchanged(self):
        for turn in POSITIVE:
            row = self.cell("own", turn, "-")
            self.assertTrue(row["owner_side"], turn)
            self.assertEqual({a: row[a] for a in ACTIONS}, OWN, turn)

    def test_positive_controls_shared_mode_unchanged(self):
        owner = self.cell("shared", "owner phone", "turn()")
        self.assertTrue(owner["owner_side"])
        self.assertEqual({a: owner[a] for a in ACTIONS}, OWN)
        for turn in (*POSITIVE[1:], "webhook hook_notice", "inbox batch notice", *NATIVE):
            row = self.cell("shared", turn, "turn()")
            self.assertFalse(row["owner_side"], turn)
            self.assertEqual({a: row[a] for a in ACTIONS}, SHARED_SYSTEM, turn)

    def test_h1_own_mode_webhook_and_batch_notice_get_no_shortcut(self):
        for turn in ("webhook hook_notice", "inbox batch notice"):
            row = self.cell("own", turn, "-")
            self.assertFalse(row["owner_side"], turn)
            for action in ACTIONS:
                self.assertTrue(row[action].startswith("deny/"), (turn, action, row[action]))

    def test_h2_h4_shared_system_turns_without_a_mark_get_no_shortcut(self):
        for turn in (*TURNS, *NATIVE):
            if turn == "owner phone":
                continue
            row = self.cell("shared", turn, None)
            self.assertFalse(row["owner_side"], turn)
            for action in ACTIONS:
                self.assertTrue(row[action].startswith("deny/"), (turn, action, row[action]))


class SharedHoles(unittest.IsolatedAsyncioTestCase):
    """Real SharedClaudeAgent, real UserPromptSubmit hook and untrusted() expiry."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.tmp.cleanup)
        self.rig = Rig(Path(self.tmp.name))
        self.addCleanup(self.rig.close)
        self.a = self.rig.agent("shared")
        p = patch.object(shared.shared_hook, "ancestors", return_value=[os.getpid()])
        p.start()
        self.addCleanup(p.stop)

    async def prompt(self, text):
        await self.a.hook_event({"hook_event_name": "UserPromptSubmit", "session_id": SID, "prompt": text})

    def test_h2_loop_wakeup_or_untrusted_task_notification(self):
        # shared.py proactive_origin, untrusted branch: native_source=system, foreign + peer_low, untrusted_state untouched.
        a = self.a
        a.cur_send = None
        a.native_source = provenance.system()
        a.untrusted_foreign = a.peer_low = True
        a.native_turn = True
        self.assertIsNone(a.untrusted_state)
        self.assertEqual(provenance.turn_source(a)["kind"], "system")
        self.assertFalse(handoff.owner_side(a))

    async def test_h3_unnamed_prompt_clears_the_mark_during_a_system_send(self):
        a = self.a
        hb = HeartbeatSend(7, "beat", "k", "sha8sha8")
        deliver(a, hb, "turn()")
        a._pending_envelope = provenance.envelope(ADDR, "beat", hb.source)
        a.native_request = shared_turn_origin.mint(a, hb, provenance.body("beat", hb.source))
        await self.prompt(provenance.envelope(ADDR, "beat", hb.source))
        self.assertEqual(a.untrusted_state, "running")
        await self.prompt("an unnamed prompt typed elsewhere")
        self.assertIsNone(a.untrusted_state)      # shared.py: running + unnamed prompt → cleared
        self.assertIs(a.cur_send, hb)
        self.assertFalse(handoff.owner_side(a))
        self.assertTrue((await self.rig.aact("write compact.md")).startswith("deny/"))

    def test_h3_cleared_mark_during_a_webhook_notice(self):
        a = self.a
        deliver(a, _hook(), None)
        self.assertFalse(handoff.owner_side(a))

    def test_h4_untrusted_expiry(self):
        a = self.a
        deliver(a, sw.HelloSend("hello"), "turn()")
        self.assertFalse(handoff.owner_side(a))
        a.untrusted_at = time.monotonic() - shared.DESKTOP_IDLE_WAIT - 1
        self.assertFalse(a.untrusted())          # the 30-minute expiry forgot the mark
        self.assertFalse(handoff.owner_side(a))
        a.cur_send = None
        a.untrusted_state, a.native_source = "pending", provenance.system()
        a.untrusted_at = time.monotonic() - shared.DESKTOP_IDLE_WAIT - 1
        self.assertFalse(handoff.owner_side(a))

    async def test_owner_turn_in_shared_mode_keeps_the_shortcut(self):
        a = self.a
        deliver(a, _owner(), "turn()")
        self.assertTrue(handoff.owner_side(a))
        self.assertEqual(await self.rig.aact("write compact.md"), "allow/own_handoff")


if __name__ == "__main__":
    if sys.argv[1:] == ["--matrix"]:
        print(json.dumps({" | ".join(k): v for k, v in matrix().items()}, ensure_ascii=False, indent=1))
    else:
        unittest.main()
