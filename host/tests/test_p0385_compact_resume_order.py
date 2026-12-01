"""0.30.85 (Jarvis ruling 11-29, 0.30.84 r2 §3): after a compaction the host's recovery prompt ("read the handover at …")
must reach the main Agent BEFORE the owner's next message, never behind it.

M1 0.30.84 r2 journey (`REPORT-scope-0384-r2-1129.md`): queued compaction → owner message → the order the harness saw was
compaction → owner message → the host's recovery turn, so the owner's message ran without the handover. Cause: the owner's
message, sent while the compaction command ran, was already in the Agent queue when `compactprep.resume` appended the
recovery Send behind it.

Every journey here is the real serve + Agent queue + adapter with a stand-in harness process (fakeclaude / fakecodex /
fakeopencode under the fence). The assertion is on what the HARNESS received, in arrival order: the recovery prompt, then
the owner's message sent during the compaction, then the one sent right after it finished — each exactly once, the owner's
words intact and not merged with the host's prompt.

Harness-initiated compaction (Claude Code's compact_boundary inside a turn, Codex's contextCompaction): the recovery line
rides in front of the next owner message (compactprep.decorate). A queued owner message already got it (ClaudeAutoOrder:
a regression guard, green before the fix too, even with a slow context reading). A Codex owner message STEERED into the
turn that compacted by itself used to enter without it (the line then went to the message after): CodexAutoSteerOrder.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import compactprep  # noqa: E402
from test_p57_agent import _Prep  # noqa: E402

A, B = "主人压缩中发的消息 0385-A", "主人压缩刚完成就发的消息 0385-B"


class _Order(_Prep):
    ENV = {"FAKE_PREP_SLEEP": "2"}

    def setUp(self):
        super().setUp()
        if self.KIND == "claude":                  # fakeclaude logs every user message it receives (in the fenced work dir)
            script = self.work / ".fake-script.json"
            script.write_text(json.dumps({"__log_inputs__": True}))
            os.environ["FAKE_CLAUDE_SCRIPT"] = str(script)

    def tearDown(self):
        os.environ.pop("FAKE_CLAUDE_SCRIPT", None)
        super().tearDown()

    def inputs(self):
        """Every user-role text the stand-in harness received, in arrival order (raw, before it strips host notes)."""
        out = []
        for x in self.logged():
            if "input" in x and isinstance(x["input"], str):                                   # fakeclaude
                out.append(x["input"])
            elif x.get("method") == "turn/start":                                               # fakecodex
                out.append("\n".join(p.get("text", "") for p in (x.get("params") or {}).get("input") or []
                                     if p.get("type") == "text"))
            elif x.get("method") == "POST" and str(x.get("path", "")).endswith("/prompt_async"):  # fakeopencode
                out.append("\n".join(p.get("text", "") for p in (x.get("body") or {}).get("parts") or []
                                     if p.get("type") == "text"))
        # OpenCode: the adapter's per-turn identity reminder rides at the end of every prompt (not part of the message)
        out = [t.split("\n（Agent J 提醒，", 1)[0] for t in out]
        return [t for t in out if not t.startswith(compactprep.MARK) and t != "/compact"]

    def prep_running(self):
        return any(t.startswith(compactprep.MARK) for t in self._raw()) or \
            any(x.get("method") == "turn/start" and any(str(p.get("text", "")).startswith(compactprep.MARK)
                                                        for p in (x.get("params") or {}).get("input") or [])
                for x in self.logged()) or \
            any(x.get("method") == "POST" and str(x.get("path", "")).endswith("/prompt_async")
                and any(str(p.get("text", "")).startswith(compactprep.MARK) for p in (x.get("body") or {}).get("parts") or [])
                for x in self.logged())

    def _raw(self):
        return [x["input"] for x in self.logged() if isinstance(x.get("input"), str)]

    def flow_owner_message_during_and_after(self):
        async def script(c):
            await c["say"]("你好")
            await c["wait"](lambda: any(m["text"] == "ECHO: 你好" for m in c["msgs"]()))
            await c["idle"]()
            comp_task = asyncio.create_task(c["cmd"]("compact"))
            await c["wait"](self.prep_running)                     # the compaction command is running (its handover turn)
            self.assertIsNotNone(c["host"].agent.cur_cmd)
            await c["say"](A)                                      # the owner's message while the compaction runs
            comp = await comp_task
            self.assertTrue(comp["text"].startswith("已压缩"), comp["text"])
            await c["say"](B)                                      # … and one right after it finished
            await c["wait"](lambda: any(m["text"] == "ECHO: " + B for m in c["msgs"]()))
            await c["idle"]()
            [ho] = self.handovers()
            note = compactprep.NOTE["zh"].format(path=ho)
            got = self.inputs()
            self.assertIn("你好", got, got)
            i = got.index("你好")
            self.assertEqual(got[i + 1:], [note, A, B],
                             "the harness gets the recovery prompt first, then the owner's messages in order, each once")
            self.assertEqual(self.notes(), [note], "the recovery line reached the harness exactly once")
            echoes = [m["text"] for m in c["msgs"]() if m["text"] in ("ECHO: " + A, "ECHO: " + B)]
            self.assertEqual(echoes, ["ECHO: " + A, "ECHO: " + B], "neither owner message lost, duplicated or merged")
        self.run_chain(script)
        log = self.st.log_path.read_text()
        self.assertIn('"ev": "compact_resume", "agent": "%s", "result": "queued"' % self.KIND, log)
        for text in (A, B, ".agentj/handover"):
            self.assertNotIn(text, log, "metadata only in host.log")


class ClaudeOrder(_Order):
    KIND = "claude"

    def test_recovery_prompt_before_owner_messages(self):
        self.flow_owner_message_during_and_after()


class CodexOrder(_Order):
    KIND = "codex"

    def test_recovery_prompt_before_owner_messages(self):
        self.flow_owner_message_during_and_after()


class OpenCodeOrder(_Order):
    KIND = "opencode"

    def test_recovery_prompt_before_owner_messages(self):
        self.flow_owner_message_during_and_after()


# ------------------------------------------------------------------ harness-initiated compaction
def _handover(work):
    compactprep.ensure_dir(str(work))
    ho = work / ".agentj" / "handover" / "compact.md"
    ho.write_text("# Handover\n- synthetic goal\n- next: continue\n")    # the Agent wrote it before its harness compacted
    return ho


class ClaudeAutoOrder(_Order):
    """Claude Code compacts by itself inside a turn; the owner's next message is already queued behind that turn. The
    context reading after the boundary takes a moment (a busy Claude Code answers get_context_usage late)."""
    KIND = "claude"

    def setUp(self):
        super().setUp()
        (self.work / ".fake-script.json").write_text(json.dumps({"__log_inputs__": True, "__ctl_delay__": 1.5}))

    def test_auto_compaction_note_rides_in_front_of_the_queued_owner_message(self):
        async def script(c):
            await c["say"]("你好")
            await c["wait"](lambda: any(m["text"] == "ECHO: 你好" for m in c["msgs"]()))
            await c["idle"]()
            ho = _handover(self.work)
            await c["say"]("AUTOCOMPACT")
            await c["say"](A)                                      # waits behind the turn that compacts
            await c["wait"](lambda: any(m["text"] == "ECHO: " + A for m in c["msgs"]()))
            await c["idle"]()
            note = compactprep.NOTE["zh"].format(path=ho)
            got = self.inputs()
            i = got.index("AUTOCOMPACT")
            self.assertEqual(got[i + 1:], [note + "\n" + A], "the recovery line first, then the owner's words, once")
            self.assertEqual(self.notes(), [note])
            self.assertEqual([m["text"] for m in c["msgs"]() if m["text"] == "ECHO: " + A], ["ECHO: " + A])
        self.run_chain(script)


class CodexAutoSteerOrder(_Order):
    """Codex compacts by itself inside a long owner turn and keeps working; the owner's next message is steered into
    that running turn (0269-w2-steer). The recovery line must ride in front of it, not wait for a later message."""
    KIND = "codex"

    def setUp(self):
        super().setUp()
        pathlib.Path(str(self.log) + ".steer").write_text("1")

    def by(self, method):
        return ["".join(p.get("text", "") for p in (x.get("params") or {}).get("input") or [])
                for x in self.logged() if x.get("method") == method]

    def test_auto_compaction_note_rides_in_front_of_a_steered_owner_message(self):
        async def script(c):
            h, s = c["host"], c["s"]
            s.p33 = True
            n = [0]

            async def say(text):
                n[0] += 1
                sid = f"{n[0]:022d}"
                await h._app(s, {"t": "say", "sid": sid, "text": text, "ts": 0})

                def res():
                    return [o for _, o in c["sent"] if o.get("t") == "say_res" and o.get("sid") == sid]
                await c["wait"](res, 5000)
                self.assertTrue(res()[-1]["ok"], res())
                return res()[-1]["turn"]
            def done(text):                                        # p33 phones get pages (hist_turn), not msg frames
                return any(o.get("t") == "hist_turn" and o["turn"]["src"].get("text") == text and o["turn"].get("end") == "done"
                           for _, o in c["sent"])
            await say("你好")
            await c["wait"](lambda: done("你好"))
            await c["idle"]()
            ho = _handover(self.work)
            first = await say("AUTOCOMPACT SLEEP: 3")
            await c["wait"](lambda: '"ev": "codex_auto_compact"' in self.st.log_path.read_text()
                            and h.agent.status == "working" and h.cur_turn == first)
            await say(A)                                           # into the running (already compacted) turn
            await c["wait"](lambda: any(o.get("t") == "msg_steered" for _, o in c["sent"]))
            await c["wait"](lambda: done("AUTOCOMPACT SLEEP: 3"))
            await c["idle"]()
            await say(B)
            await c["wait"](lambda: done(B))
            await c["idle"]()
            note = compactprep.NOTE["zh"].format(path=ho)
            self.assertEqual(self.by("turn/steer"), [note + "\n" + A], "the recovery line in front of the steered message")
            starts = [t.split("\n（Agent J 提醒，", 1)[0] for t in self.by("turn/start")]
            self.assertEqual(starts[starts.index("AUTOCOMPACT SLEEP: 3") + 1:], [B], "the next message is not decorated again")
        self.run_chain(script)


if __name__ == "__main__":
    import unittest
    unittest.main()
