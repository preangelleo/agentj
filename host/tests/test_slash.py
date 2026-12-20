"""Slash commands from the phone + Codex app-server (PROMPT-26 item 7a; ADR-A70 – A72; PROTOCOL §8 "slash commands").

Units: parsing (a path is not a command), the whitelist, Claude Code's control-request allowlist (never a subtype that changes
a permission, a mode or a setting), number formatting, Codex request → card mapping (shell wrapper, patches incl. delete).
Chains with stand-ins inside the fence (tests/fakeclaude.py, fakecodex.py, fakeopencode.py) — for each harness:
/context /compact /cost /usage /status /model (list → buttons, set → config.json) /clear (confirm, new conversation, undo
→ the old one again) /stop (this turn only, nothing paused) /help, a refused command; Claude Code: a skill passes through,
the compaction replay is not pushed; Codex: the thread asks for `untrusted` + reviewer `user`, every command / patch /
permission request becomes a phone card (danger one by one, batch for low risk, deny → declined, never acceptForSession),
the stop switch and /stop interrupt the turn, an `exec`-era thread id is resumed, scheduled runs (research = read-only
sandbox + non-read-only requests declined; normal = card with the task's name); OpenCode: summarize (the summary is not a
reply), abort on /stop and the stop switch, a scheduled run in its own session with deny-instead-of-ask rules.
"""
import _hermetic  # noqa: F401,I001  (never the real ~/.local/state; see _hermetic.py)
import asyncio
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import agent as agents  # noqa: E402
from agentj import agent_codex as cx  # noqa: E402
from agentj import agent_opencode as oc  # noqa: E402
from agentj import activity, approvals, danger, fence, humane, slash, tasks  # noqa: E402

from test_danger import _sign  # noqa: E402
from test_l1 import Phone, _host, _ready, _state  # noqa: E402
from test_controls import sign as _signed, task_dir  # noqa: E402
from _listed_cards import listed  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent


# ------------------------------------------------------------------ units
class Units(unittest.TestCase):
    def test_parse_and_whitelist(self):
        self.assertEqual(slash.parse("/compact"), ("compact", ""))
        self.assertEqual(slash.parse("  /Model  claude-haiku-4-5 "), ("model", "claude-haiku-4-5"))
        self.assertEqual(slash.parse("/fake-skill do it"), ("fake-skill", "do it"))
        for not_cmd in ("/srv/www/x 这个路径", "看看 /compact", "/", "/ compact", "//x", "/中文", None, 3):
            self.assertIsNone(slash.parse(not_cmd), not_cmd)
        self.assertEqual(set(slash.WHITELIST), {"clear", "compact", "model", "context", "cost", "usage", "status", "help", "stop", "update"})
        self.assertEqual(slash.parse("/x " + "a" * 500)[1], "a" * slash.ARG_MAX)

    def test_control_requests_never_widen(self):
        self.assertEqual(set(agents.CONTROL_SUBTYPES), {"interrupt", "get_context_usage", "get_status", "list_models", "set_model"})
        for bad in ("set_permission_mode", "apply_flag_settings", "update_settings", "mcp_set_servers", "mcp_toggle",
                    "initialize", "can_use_tool", "rewind_files"):
            self.assertNotIn(bad, agents.CONTROL_SUBTYPES)
            a = agents.ClaudeAgent(None, {"kind": "claude", "dir": "/tmp"})
            with self.assertRaises(ValueError):
                asyncio.run(a.control(bad))

    def test_formatting(self):
        self.assertEqual((slash.tokens(21262), slash.tokens(1344), slash.tokens(999), slash.tokens(None)),
                         ("21.3k", "1.3k", "999", "—"))
        self.assertEqual(slash.pct(20761, 200000), "（10%）")
        self.assertEqual(slash.window(10080), "7 天窗口")
        self.assertEqual(slash.window(300), "5 小时窗口")
        self.assertEqual(slash.money(0.0123), "$0.0123")
        self.assertEqual(slash.money(None), "—")

    def test_codex_never_more_power_than_its_own_sandbox(self):
        b = lambda sb, cmd, **p: cx.beyond_sandbox(sb, "item/commandExecution/requestApproval", "Bash", {"command": cmd}, p, None, "/w")  # noqa: E731
        ro, ww, full = {"type": "readOnly"}, {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False}, {"type": "dangerFullAccess"}
        self.assertIsNone(b(full, "rm -rf /"))                         # full access already: an approval adds nothing
        self.assertIsNone(b(ro, "stat a.txt"))
        self.assertIsNone(b(ro, "git log --oneline"))
        for cmd in ("rm a", "touch a", "cat a > b", "git commit -m x", "python3 x.py", "curl -s https://x", "sed -i s/a/b/ f"):
            self.assertIsNotNone(b(ro, cmd), cmd)
            self.assertIsNotNone(b(ww, cmd), cmd)
        self.assertIsNone(b({**ww, "networkAccess": True}, "curl -s https://x"))
        self.assertIsNotNone(b(None, "touch a"), "unknown sandbox = read-only")
        self.assertIsNotNone(b(ro, "ls", networkApprovalContext={"host": "x"}))
        self.assertIsNotNone(b(ro, "ls", kind="writeStdin"))
        self.assertIsNotNone(b(ro, "ls", additionalPermissions={"network": {"enabled": True}}))
        p = lambda sb, path: cx.beyond_sandbox(sb, "item/fileChange/requestApproval", "Write", {}, {}, [{"path": path}], "/w")  # noqa: E731
        self.assertIsNone(p(ww, "/w/a.txt"))
        self.assertIsNotNone(p(ro, "/w/a.txt"))
        for bad in ("/etc/passwd", "/w/../x", "/w/.git/config", "/w/.codex/config.toml"):
            self.assertIsNotNone(p(ww, bad), bad)
        self.assertIsNone(p({**ww, "writableRoots": ["/srv/data"]}, "/srv/data/x"))
        self.assertIsNotNone(cx.beyond_sandbox(ww, "item/permissions/requestApproval", "CodexPermissions", {}, {}, None, "/w"))

    def test_codex_requests_map_to_cards_the_danger_list_understands(self):
        self.assertEqual(cx.unwrap_shell("/usr/bin/bash -lc 'rm -rf build'"), "rm -rf build")
        self.assertEqual(cx.unwrap_shell("ls -la"), "ls -la")
        t, i = cx.patch_tool([{"path": "/w/a.txt", "kind": {"type": "add"}, "diff": "hi\n"}])
        self.assertEqual((t, i["content"]), ("Write", "hi\n"))
        t, i = cx.patch_tool([{"path": "/w/a.txt", "kind": {"type": "update"}, "diff": "@@\n-old\n+new\n"}])
        self.assertEqual((t, i["old_string"], i["new_string"]), ("Edit", "old", "new"))
        t, i = cx.patch_tool([{"path": "/w/a.txt", "kind": {"type": "delete"}, "diff": ""}])
        self.assertEqual(t, "Delete")
        self.assertEqual(danger.classify(t, i).cats, ["delete"])
        t, i = cx.patch_tool([{"path": "/w/a.txt", "kind": {"type": "update"}}, {"path": "/w/.env", "kind": {"type": "update"}}])
        self.assertEqual(i["file_path"], "/w/.env")
        self.assertIn("credentials", danger.classify(t, i).cats)
        self.assertIn("/w/a.txt", i["new_string"])
        t, i = cx.patch_tool([{"path": "/w/a.txt", "kind": {"type": "update"}}, {"path": "/w/b.txt", "kind": {"type": "delete"}}])
        self.assertEqual((t, i["file_path"]), ("Delete", "/w/b.txt"))
        self.assertIsNone(danger.batch_scope("Delete", {"file_path": "/w/b.txt"}, "/w"), "a delete never batches")
        self.assertIn("删除 /w/a.txt", agents.summarize("Delete", {"file_path": "/w/a.txt"}))
        self.assertIn("写入：/etc", agents.summarize("CodexPermissions", {"permissions": cx.perm_text({"fileSystem": {"write": ["/etc"]}})}))


# ------------------------------------------------------------------ chains (stand-in harnesses inside the fence)
class _Chain(unittest.TestCase):
    KIND = "?"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        prefs = mock.patch.dict(os.environ, {'XDG_CONFIG_HOME':str(pathlib.Path(self.tmp.name)/'config')})
        prefs.start();self.addCleanup(prefs.stop)
        self.st = _state(self.tmp.name)
        self.work = pathlib.Path(self.tmp.name) / "work"
        self.work.mkdir()
        (self.work / "victim.txt").write_text("keep me\n")
        self.log = self.work / ".fake.jsonl"          # inside the agent's folder: the fence hides the rest of /tmp
        fake = {"claude": "fakeclaude.py", "codex": "fakecodex.py", "opencode": "fakeopencode.py"}[self.KIND]
        wrapper = pathlib.Path(self.tmp.name) / self.KIND
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / fake} \"$@\"\n")
        wrapper.chmod(0o700)
        self.env = {"claude": {"AGENTJ_CLAUDE_BIN": str(wrapper), "FAKE_CLAUDE_LOG": str(self.log)},
                    "codex": {"AGENTJ_CODEX_BIN": str(wrapper), "FAKE_CX_LOG": str(self.log)},
                    "opencode": {"AGENTJ_OPENCODE_BIN": str(wrapper), "FAKE_OC_LOG": str(self.log),
                                 "AGENTJ_TEST_OC_WATCH": "1"}}[self.KIND]
        os.environ.update(self.env)
        self.fenced = fence.problem(self.st, str(self.work)) is None
        if sys.platform.startswith("linux") and shutil.which("bwrap"):
            self.assertTrue(self.fenced, "the stand-in runs inside the fence where bubblewrap works")
        self.st.set_agent_config(self.KIND, str(self.work), fence=self.fenced)
        from agentj import preferences
        preferences.path().parent.mkdir(parents=True, exist_ok=True)
        preferences.path().write_text(preferences.edit(preferences.read()[0], "agent.high_risk_warnings", True))

    def tearDown(self):
        for k in list(self.env) + ["FAKE_CX_THREADS", "FAKE_CX_POLICY", "FAKE_CX_SANDBOX", "FAKE_OC_SESSIONS"]:
            os.environ.pop(k, None)
        self.tmp.cleanup()

    def logged(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def run_chain(self, script, ttl=6):
        ph = Phone(self.st)
        sent = []
        host = _host(self.st, sent)
        host.ask_ttl = ttl
        oc.WATCH = 1.0

        def msgs(frm=("agent", "notice")):
            return [o for _, o in sent if o["t"] == "msg" and o.get("from") in frm]

        def cards(name=None):
            return [o for _, o in sent if o["t"] == "msg" and o.get("from") == "cmd" and (name is None or o.get("cmd") == name)]

        async def wait(pred, ms=20000):
            t0 = time.monotonic()
            while not pred():
                if time.monotonic() - t0 > ms / 1000:
                    raise AssertionError(f"timeout; sent={sent[-6:]}\nlog={self.st.log_path.read_text()[-1500:]}")
                await asyncio.sleep(0.02)

        async def go():
            run = asyncio.create_task(host.run())
            await wait(lambda: host.agent is not None)
            s = _ready(host, ph)
            n = [0]

            async def say(text):
                n[0] += 1
                await host._app(s, {"t": "msg", "id": f"{n[0]:016x}", "text": text, "ts": 0})

            async def cmd(name, arg="", confirm=False, want=None):
                k = len(cards(want or name))
                await host._app(s, {"t": "slash", "cmd": name, "arg": arg, **({"confirm": True} if confirm else {})})
                await wait(lambda: len(cards(want or name)) > k and cards(want or name)[-1]["text"] != "收到，等这一轮忙完就办。")
                return cards(want or name)[-1]

            async def idle():
                await wait(lambda: host.agent.status == "idle" and host.agent.q.empty())
            ctx = dict(host=host, sent=sent, msgs=msgs, cards=cards, wait=wait, say=say, cmd=cmd, idle=idle, s=s, ph=ph,
                       asks=lambda: [o for _, o in sent if o["t"] == "ask"],
                       statuses=lambda: [o["s"] for _, o in sent if o["t"] == "status"])
            try:
                await script(ctx)
            finally:
                host.stopping.set()
                await run
        asyncio.run(go())

    def assert_activity_has_no_text(self, *needles):
        recs = [json.loads(x) for f in (self.st.root / "activity").glob("*.jsonl") for x in f.read_text().splitlines()]
        sl = [r for r in recs if r.get("k") == "slash"]
        self.assertTrue(sl, "every command is a line in the activity record")
        self.assertTrue(all(set(r) <= {"k", "ts", "cmd", "result", "by"} for r in sl), sl[:3])
        log = self.st.log_path.read_text()
        for n in needles:
            self.assertNotIn(n, log)
        return sl


class ClaudeChain(_Chain):
    KIND = "claude"

    def test_commands(self):
        async def script(c):
            await c["say"]("你好")
            await c["wait"](lambda: any(m["text"] == "ECHO: 你好" for m in c["msgs"]()))
            await c["idle"]()
            first = self.st.agent_session("claude")
            # /context /usage /status /cost: cards, no reply, no model turn
            ctx = await c["cmd"]("context")
            self.assertTrue(ctx["text"].startswith("上下文 20.8k / 200.0k（10%）"), ctx["text"])
            self.assertEqual((ctx["ok"], ctx["kind"]), (True, "ok"))
            u = await c["cmd"]("usage")
            self.assertIn("5 小时窗口已用 45%", u["text"])
            self.assertIn("7 天窗口已用 47%", u["text"])
            st = await c["cmd"]("status")
            self.assertIn("2.1.285-fake", st["text"])
            for hidden in ("Auth token", "CLAUDE_CODE_OAUTH_TOKEN", "Peer address", "uds:"):
                self.assertNotIn(hidden, st["text"])
            cost = await c["cmd"]("cost")
            self.assertIn("$0.0123", cost["text"])
            # /compact: a card with the numbers; the kept synthetic message Claude Code re-sends is NOT pushed as a reply
            n0 = len(c["msgs"]())
            comp = await c["cmd"]("compact")
            self.assertTrue(comp["text"].startswith("已压缩：21.3k → 1.3k tokens"), comp["text"])
            await c["idle"]()
            self.assertFalse(any("Set model to" in m["text"] or "Total cost" in m["text"] for m in c["msgs"]()[n0:]),
                             c["msgs"]()[n0:])
            self.assertIn("compacting", c["statuses"]())
            # /model: the list as buttons, then a choice → set_model + config.json
            ml = await c["cmd"]("model")
            self.assertEqual([m["id"] for m in ml["models"]], ["default", "haiku"])
            mset = await c["cmd"]("model", "haiku")
            self.assertTrue(mset["ok"], mset)
            self.assertEqual(self.st.agent_config()["model"], "haiku")
            self.assertEqual(c["host"].agent_cfg["model"], "haiku")
            bad = await c["cmd"]("model", "x; rm -rf /")
            self.assertEqual(bad["kind"], "error")
            # typed: a skill passes through; a name that is nobody's command is refused (never reaches Claude Code)
            await c["say"]("/fake-skill")
            await c["wait"](lambda: any(m["text"] == "SKILL fake-skill ran" for m in c["msgs"]()))
            await c["say"]("/no-such-command")
            await c["wait"](lambda: c["cards"]("refused"))
            self.assertEqual(c["cards"]("refused")[-1]["text"], slash.REFUSE)
            # P412 #175 定稿: Claude Code's /config (a setting) reaches the main Agent as the owner's wish, never as "/config"
            await c["say"]("/config theme")
            await c["wait"](lambda: any(m["text"].startswith("ECHO: 〔菜单命令 /config〕") for m in c["msgs"]()))
            self.assertIn("theme", [m["text"] for m in c["msgs"]() if m["text"].startswith("ECHO: 〔菜单命令 /config〕")][-1])
            await c["idle"]()
            # … /init (a prompt command, no setting) goes to Claude Code as typed; /exit says why not
            await c["say"]("/init")
            await c["wait"](lambda: any(m["text"] == "ECHO: /init" for m in c["msgs"]()))
            await c["idle"]()
            n = len(c["cards"]("refused"))
            await c["say"]("/exit")
            await c["wait"](lambda: len(c["cards"]("refused")) > n)
            self.assertIn("/stop", c["cards"]("refused")[-1]["text"])
            await c["say"]("/compact")                 # typed works like the button
            await c["wait"](lambda: len(c["cards"]("compact")) == 2)
            await c["idle"]()
            # /clear: typed needs the phone's confirmation; confirmed → a new conversation, undo → the old one again
            await c["say"]("/clear")
            await c["wait"](lambda: c["cards"]("clear"))
            self.assertEqual(self.st.agent_session("claude"), first)
            cl = await c["cmd"]("clear", confirm=True)
            self.assertTrue(cl["sep"] and cl["undo"], cl)
            self.assertIsNone(self.st.agent_session("claude"))
            self.assertEqual(self.st.agent_session("claude.prev"), first)
            # P280: undo works until the new conversation starts …
            un = await c["cmd"]("undo_clear")
            self.assertTrue(un["sep"] and not un.get("undo"), un)
            self.assertEqual(self.st.agent_session("claude"), first)
            # … and once a message opened the new one, an undo (an older phone's button) is refused, nothing changes
            await c["cmd"]("clear", confirm=True)
            await c["say"]("新的")
            await c["wait"](lambda: any(m["text"] == "ECHO: 新的" for m in c["msgs"]()))
            fresh = self.st.agent_session("claude")
            self.assertNotEqual(fresh, first)
            late = await c["cmd"]("undo_clear")
            self.assertEqual(late["kind"], "error", late)
            self.assertEqual(late["text"], humane.say("undo.late", "zh"))
            self.assertEqual(self.st.agent_session("claude"), fresh)
            self.assertIsNone(self.st.agent_session("claude.prev"), "the undo window is closed for good")
            await c["cmd"]("clear", confirm=True)
            await c["cmd"]("undo_clear")
            self.assertEqual(self.st.agent_session("claude"), fresh)
            await c["say"]("回来了")
            await c["wait"](lambda: any(m["text"] == "ECHO: 回来了" for m in c["msgs"]()))
            argvs = [x["argv"] for x in self.logged() if "argv" in x]
            self.assertEqual(argvs[-1][argvs[-1].index("--resume") + 1], fresh, "undo: Claude Code resumed the old session")
            self.assertEqual(argvs[-1][argvs[-1].index("--model") + 1], "haiku", "the chosen model survives a restart")
            again = await c["cmd"]("undo_clear")
            self.assertEqual(again["kind"], "error")
            # /stop during a turn: this turn only; the next message works; nothing paused
            await c["say"]("SLOW")
            await c["wait"](lambda: c["host"].agent.status == "working")
            stop = await c["cmd"]("stop")
            self.assertTrue(stop["text"].startswith("好，停下了这一轮"), stop)
            self.assertFalse(c["host"].stopped())
            await c["say"]("还在吗")
            await c["wait"](lambda: any(m["text"] == "ECHO: 还在吗" for m in c["msgs"]()))
            await c["wait"](lambda: c["host"].agent.status == "idle")   # the reply lands just before the turn's end
            nothing = await c["cmd"]("stop")
            self.assertEqual(nothing["kind"], "info")
            hp = await c["cmd"]("help")
            self.assertIn("/fake-skill", hp["text"])
            # a command while a turn runs waits for it (queued), then runs
            await c["say"]("SLOW")
            await c["host"]._app(c["s"], {"t": "slash", "cmd": "context"})
            await c["wait"](lambda: c["cards"]("context")[-1]["text"] == "收到，等这一轮忙完就办。")
            await c["wait"](lambda: c["cards"]("context")[-1]["text"].startswith("上下文"))
            await c["wait"](lambda: any(m["text"] == "慢回复" for m in c["msgs"]()))
            # stopped: commands other than /help are refused
            await c["host"].do_estop("terminal", "终端")
            r = await c["cmd"]("compact")
            self.assertEqual(r["kind"], "refused")
        self.run_chain(script)
        subs = {x["control"] for x in self.logged() if "control" in x}
        self.assertTrue(subs <= set(agents.CONTROL_SUBTYPES), subs)
        self.assertTrue({"get_context_usage", "get_status", "list_models", "set_model"} <= subs, subs)
        sl = self.assert_activity_has_no_text("fake-skill ran", "21262")
        self.assertIn(("compact", "ok"), {(r["cmd"], r["result"]) for r in sl})
        self.assertIn(("other", "refused"), {(r["cmd"], r["result"]) for r in sl})


class CodexChain(_Chain):
    KIND = "codex"

    async def pick_native(self, c, label):
        from agentj import wire
        h, ph = c["host"], c["ph"]
        await c["wait"](lambda: any(not q.fut.done() for q in h.questions.values()))
        q, = [q for q in h.questions.values() if not q.fut.done()]
        labels = [o["l"] for o in q.qs[0]["o"]]
        self.assertTrue(q.qs[0]["h"])
        self.assertIn("decline", labels)
        picks = [[labels.index(label) + 1]]
        msg = approvals.question_message(h.channel, ph.did, q.qid, "answer", q.qs, picks)
        h._q_answer(c["s"], dict(id=q.qid, sig=wire.b64u(ph.sk.sign(msg)), pick=picks))
        self.assertEqual(q.fut.result()[0], "answer")

    def host_decisions(self, expected):
        rows = approvals.read_log(self.st)
        signed = [x for x in rows if x.get("kind") == "question"]
        self.assertEqual(len(signed), expected)
        self.assertEqual(["ok"] * expected, [approvals.check_record(self.st, x) for x in signed])
        return [x for x in rows if x.get("kind") != "question"]

    def test_approvals_on_the_phone(self):
        """12-18: sign every native choice, preserving independent listed-tool and timeout checks."""
        os.environ["FAKE_CX_POLICY"] = json.dumps("untrusted")   # the human's explicit native policy

        async def script(c):
            host, ph, s = c["host"], c["ph"], c["s"]
            ran = lambda t: any(m["text"] == t for m in c["msgs"]())  # noqa: E731
            await c["say"]("你好")
            await c["wait"](lambda: ran("ECHO: 你好"))
            # An explicit native decline is final. The pre-tool audit must not answer it.
            await c["say"]("RUN: rm victim.txt")
            await self.pick_native(c, "decline")
            await c["wait"](lambda: ran("declined: rm victim.txt"))
            await c["idle"]()
            self.assertTrue((self.work / "victim.txt").exists())
            # Sign the original command. The host adds no second approval.
            await c["say"]("RUN: touch made.txt")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: ran("ran: touch made.txt"))
            self.assertTrue((self.work / "made.txt").exists())
            # several in one turn: the touches run, the owner declines rm on the native prompt
            await c["say"]("RUNSEQ: touch b1.txt ;; touch b2.txt ;; rm victim.txt")
            await self.pick_native(c, "accept")
            await self.pick_native(c, "accept")
            await self.pick_native(c, "decline")
            await c["wait"](lambda: (self.work / "b2.txt").exists()
                            and sum(m["text"] == "declined: rm victim.txt" for m in c["msgs"]()) == 2)
            await c["idle"]()
            self.assertTrue((self.work / "b1.txt").exists() and (self.work / "victim.txt").exists())
            # a read-only command Codex knows: Codex does not even ask
            n_ans = len([x for x in self.logged() if "answer" in x])
            await c["say"]("RUN: ls")
            await c["wait"](lambda: ran("ran: ls"))
            await c["idle"]()
            self.assertEqual(len([x for x in self.logged() if "answer" in x]), n_ans)
            # A signed file change needs no additional off-list approval.
            await c["say"]("PATCH: add new.txt")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: (self.work / "new.txt").exists())
            # a permission escalation in an owner turn: exactly the requested profile, for this turn only
            await c["say"]("PERM: /etc")
            await self.pick_native(c, "turn")
            await c["wait"](lambda: ran('granted: {"fileSystem": {"write": ["/etc"]}, "network": null}'))
            # A synthetic network request makes no real connection.
            await c["say"]("NET: echo net-ok")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: ran("ran: echo net-ok"))
            await c["idle"]()
            self.assertEqual(c["asks"](), [], "owner turn: off-list requests never open a card")
            self.assertIn("waiting", c["statuses"]())
            # the card machinery on the Codex wire, on test-only listed tools
            listed(self, "Bash", "CodexPermissions")
            await c["say"]("PERM: /etc")
            await self.pick_native(c, "turn")
            await c["wait"](lambda: len(c["asks"]()) == 1)
            p = c["asks"]()[-1]
            self.assertEqual(p["tool"], "CodexPermissions")
            self.assertNotIn("batch", p)
            self.assertEqual(p["summary"], 'CodexPermissions\n{"description": "needs to write", "permissions": "写入：/etc"}')
            await c["wait"](lambda: c["statuses"]()[-1:] == ["waiting"])
            await host._app(s, ph.answer(p, False))
            await c["wait"](lambda: ran("granted: {}"))
            await c["say"]("NET: echo net-card")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: len(c["asks"]()) == 2)
            q = c["asks"]()[-1]
            self.assertEqual(q["tool"], "Bash")
            self.assertNotIn("batch", q)
            self.assertIn("要联网", q["summary"])
            self.assertEqual(json.loads(q["summary"].split("\n", 1)[1])["command"], "echo net-card")
            await host._app(s, ph.answer(q, False))
            await c["wait"](lambda: ran("declined: echo net-card"))
            # nobody answers → declined after the ttl
            await c["say"]("RUN: touch late.txt")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: len(c["asks"]()) == 3)
            await c["wait"](lambda: ran("declined: touch late.txt"), 15000)
            await c["idle"]()
            self.assertFalse((self.work / "late.txt").exists())
            # last: a Codex file delete is an ordinary call (ADR-uv-list; ADR-0308 C covers shell rm only) → owner allow
            await c["say"]("PATCH: delete victim.txt")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: ran("patched: delete victim.txt"))
            await c["idle"]()
            self.assertFalse((self.work / "victim.txt").exists())
        self.run_chain(script, ttl=3)
        lg = self.logged()
        starts = [x["params"] for x in lg if x.get("method") == "thread/start"]
        self.assertEqual(len(starts), 1)
        # ADR-0307-codex-default-sandbox: the owner's native policy and reviewer, nothing synthesized by Agent J
        self.assertEqual((starts[0]["approvalPolicy"], starts[0]["approvalsReviewer"]), ("untrusted", "auto_review"))
        # F30 (ADR-A175): no sandbox_mode in the owner's config → the main Agent runs directly on the system
        self.assertEqual(starts[0]["sandbox"], "danger-full-access", "no explicit sandbox_mode: Agent J's default")
        answers = [x["answer"] for x in lg if "answer" in x]
        decisions = [a.get("decision") for a in answers if "decision" in a]
        self.assertEqual(decisions, ["decline"] + ["accept"] * 3 + ["decline", "accept", "accept", "decline", "decline", "accept"])
        self.assertTrue(all(d in ("accept", "decline") for d in decisions), "never acceptForSession / an amendment")
        self.assertIn({"permissions": {"fileSystem": {"write": ["/etc"]}, "network": None}, "scope": "turn"}, answers)
        self.assertIn({"permissions": {}, "scope": "turn"}, answers)
        log = self.host_decisions(12)
        self.assertEqual([(x["tool"], x["decision"], x["reason"]) for x in log],
                         [("Bash", "allow", "off_list")] * 3 + [("Write", "allow", "off_list"),
                          ("CodexPermissions", "allow", "off_list"), ("Bash", "allow", "off_list"),
                          ("CodexPermissions", "deny", "device"), ("Bash", "deny", "device"), ("Bash", "deny", "timeout"),
                          ("Delete", "allow", "off_list")])
        self.assertTrue(all(x["sig"] is None for x in log if x["reason"] == "off_list"), "off-list: nobody was asked")
        events = [json.loads(x) for x in self.st.log_path.read_text().splitlines()]
        done = [(r.get("tool"), r.get("decision"), r.get("reason"), r.get("source_type"))
                for r in events if r.get("ev") == "ask_done" and r.get("card") is False]
        audits = [r for r in events if r["ev"] == "native_delete"]
        self.assertEqual([r["program"] for r in audits], ["rm", "rm"])
        self.assertNotEqual(audits[0]["detail"]["turn"], audits[1]["detail"]["turn"])
        self.assertTrue(all(d[3] == "owner_remote" for d in done if d[2] == "off_list"), done)
        self.assertNotIn("victim", self.st.log_path.read_text())

    def test_commands_clear_undo_stop_estop_and_migration(self):
        os.environ["FAKE_CX_THREADS"] = json.dumps(["exec-era-thread"])
        self.st.set_agent_session("codex", "exec-era-thread")     # a conversation `codex exec` started (L1 – item 6)

        async def script(c):
            host = c["host"]
            await c["say"]("一")
            await c["wait"](lambda: any(m["text"] == "ECHO: 一" for m in c["msgs"]()))
            await c["idle"]()
            self.assertEqual(self.st.agent_session("codex"), "exec-era-thread")
            ctx = await c["cmd"]("context")
            self.assertTrue(ctx["text"].startswith("上下文 21.0k / 258.4k（8%）"), ctx["text"])
            comp = await c["cmd"]("compact")
            self.assertTrue(comp["text"].startswith("已压缩：21.0k → 4.7k tokens"), comp["text"])
            self.assertIn("compacting", c["statuses"]())
            u = await c["cmd"]("usage")
            self.assertIn("主额度已用 20%（7 天窗口", u["text"])
            cost = await c["cmd"]("cost")
            self.assertIn("美元：—", cost["text"])
            st = await c["cmd"]("status")
            self.assertIn("untrusted", st["text"])
            self.assertIn("0.159.2-fake", st["text"])
            ml = await c["cmd"]("model")
            self.assertEqual([m["id"] for m in ml["models"]], ["gpt-fake", "gpt-fake-mini"], "hidden models are not offered")
            bad = await c["cmd"]("model", "gpt-nope")
            self.assertEqual(bad["kind"], "error")
            ok = await c["cmd"]("model", "gpt-fake-mini")
            self.assertTrue(ok["ok"])
            self.assertEqual(self.st.agent_config()["model"], "gpt-fake-mini")
            await c["say"]("二")
            await c["wait"](lambda: any(m["text"] == "ECHO: 二" for m in c["msgs"]()))
            await c["idle"]()
            # /clear → a new thread; undo → the old one is resumed
            # P280: undo before the next message resumes the old one; after it, the undo is refused
            await c["cmd"]("clear", confirm=True)
            await c["cmd"]("undo_clear")
            await c["say"]("三")
            await c["wait"](lambda: any(m["text"] == "ECHO: 三" for m in c["msgs"]()))
            await c["idle"]()
            self.assertEqual(self.st.agent_session("codex"), "exec-era-thread")
            await c["cmd"]("clear", confirm=True)
            await c["say"]("四")
            await c["wait"](lambda: any(m["text"] == "ECHO: 四" for m in c["msgs"]()))
            await c["idle"]()
            fresh = self.st.agent_session("codex")
            self.assertNotEqual(fresh, "exec-era-thread")
            late = await c["cmd"]("undo_clear")
            self.assertEqual(late["kind"], "error", late)
            self.assertEqual(self.st.agent_session("codex"), fresh)
            # /stop: turn/interrupt, nothing paused
            await c["say"]("SLEEP: 20")
            await c["wait"](lambda: host.agent.status == "working")
            await asyncio.sleep(0.3)
            stop = await c["cmd"]("stop")
            self.assertTrue(stop["text"].startswith("好，停下了这一轮"), stop)
            self.assertFalse(host.stopped())
            await c["say"]("五")
            await c["wait"](lambda: any(m["text"] == "ECHO: 五" for m in c["msgs"]()))
            # the stop switch interrupts too
            await c["say"]("SLEEP: 20")
            await c["wait"](lambda: host.agent.status == "working")
            await asyncio.sleep(0.3)
            await host._app(c["s"], _signed(c["ph"], "estop", {}, {"t": "estop", "r": "e1"}))
            await c["wait"](lambda: host.stopped() and host.agent.status != "working")
            self.assertFalse(any(m["text"] == "slept" for m in c["msgs"]()))
        self.run_chain(script)
        lg = self.logged()
        resumes = [x["params"]["threadId"] for x in lg if x.get("method") == "thread/resume"]
        self.assertEqual(resumes[0], "exec-era-thread", "an exec-era conversation goes on")
        self.assertIn("exec-era-thread", resumes[1:], "undo resumed the old thread")
        self.assertEqual(sum(1 for x in lg if x.get("method") == "turn/interrupt"), 2, "/stop and the stop switch")
        models = [x["params"].get("model") for x in lg if x.get("method") == "turn/start"]
        self.assertIn("gpt-fake-mini", models)
        self.assertEqual(sum(1 for x in lg if x.get("method") == "thread/compact/start"), 1)
        self.assert_activity_has_no_text()

    def test_read_only_sandbox_never_more_power(self):
        """Explicit native declines leave the read-only sandbox unchanged. The rm audit still runs."""
        os.environ["FAKE_CX_SANDBOX"] = "read-only"
        # Explicit native review policy: the stand-in models native RPC, not
        # an OS sandbox. Production follows this human policy rather than
        # adding an Agent J default; the installed pre-tool guard is real.
        os.environ["FAKE_CX_POLICY"] = json.dumps("untrusted")

        async def script(c):
            host, ph, s = c["host"], c["ph"], c["s"]
            notices = lambda: [m["text"] for m in c["msgs"](("notice",))]  # noqa: E731
            for text, want in [("RUN: rm victim.txt", "declined: rm victim.txt"), ("RUN: touch made.txt", "declined: touch made.txt"),
                               ("RUN: curl -s https://example.com", "declined: curl -s https://example.com"),
                               ("PATCH: add new.txt", "patch declined: new.txt"), ("PERM: /etc", "granted: {}")]:
                n0 = len(notices())
                await c["say"](text)
                await self.pick_native(c, "decline")
                await c["wait"](lambda: any(m["text"] == want for m in c["msgs"]()))
                await c["idle"]()
                self.assertEqual(c["asks"](), [], f"{text}: no card")
                if text == "RUN: rm victim.txt":
                    events = [json.loads(line) for line in self.st.log_path.read_text().splitlines()]
                    self.assertEqual([r['program'] for r in events if r['ev'] == 'native_delete'], ['rm'])
                else:
                    self.assertFalse(any("outside_codex_sandbox" in n for n in notices()[n0:]))
            self.assertTrue((self.work / "victim.txt").exists())
            self.assertFalse((self.work / "made.txt").exists() or (self.work / "new.txt").exists())
            # Explicit untrusted review still applies to stat.
            await c["say"]("RUN: stat victim.txt")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: any(m["text"] == "ran: stat victim.txt" for m in c["msgs"]()))
            self.assertEqual(c["asks"](), [])
        self.run_chain(script)
        start = [x["params"] for x in self.logged() if x.get("method") == "thread/start"][0]
        self.assertEqual((start["sandbox"], start["approvalPolicy"]), ("read-only", "untrusted"))
        log = self.host_decisions(6)
        self.assertEqual([(x["tool"], x["decision"], x["reason"]) for x in log], [("Bash", "allow", "off_list")])
        self.assertTrue(all(x["sig"] is None for x in log))
        self.assertEqual(sum(x["decision"] == "answer" for x in approvals.read_log(self.st)), 6)
        self.assertNotIn("victim", self.st.log_path.read_text())
        answers = [x["answer"] for x in self.logged() if "answer" in x]
        self.assertEqual([a.get("decision") for a in answers if "decision" in a], ["decline"] * 4 + ["accept"])   # native review declines rm and accepts stat
        self.assertIn({"permissions": {}, "scope": "turn"}, answers)

    def test_workspace_write_sandbox_cards_only_what_stays_inside(self):
        """Sign the in-root patch and decline every other request. No outside write may occur."""
        os.environ["FAKE_CX_SANDBOX"] = "workspace-write"
        os.environ["FAKE_CX_POLICY"] = json.dumps("untrusted")  # explicit human native policy

        async def script(c):
            await c["say"]("PATCH: add new.txt")
            await self.pick_native(c, "accept")
            await c["wait"](lambda: (self.work / "new.txt").exists())
            await c["say"]("RUN: touch inside.txt")
            await self.pick_native(c, "decline")
            await c["wait"](lambda: any(m["text"] == "declined: touch inside.txt" for m in c["msgs"]()))
            self.assertFalse((self.work / "inside.txt").exists())
            for text in ("PATCH: add /srv/aj-outside-never-written.txt", "PATCH: add .git/config"):
                await c["say"](text)
                if not text.startswith("RUN: rm "):
                    await self.pick_native(c, "decline")
                await c["wait"](lambda: any(m["text"].startswith("patch declined") and text.split()[-1] in m["text"] for m in c["msgs"]()))
            await c["say"]("RUN: touch /srv/aj-outside-never-written.txt")
            await self.pick_native(c, "decline")
            await c["wait"](lambda: any(m["text"] == "declined: touch /srv/aj-outside-never-written.txt" for m in c["msgs"]()))
            await c["idle"]()
            self.assertEqual(c["asks"](), [])
            self.assertFalse(os.path.exists("/srv/aj-outside-never-written.txt"))
            self.assertFalse((self.work / '.git' / 'config').exists())
        self.run_chain(script)
        start = [x["params"] for x in self.logged() if x.get("method") == "thread/start"][0]
        self.assertEqual((start["sandbox"], start["approvalPolicy"]), ("workspace-write", "untrusted"))
        log = self.host_decisions(5)
        self.assertEqual([(x["tool"], x["decision"], x["reason"]) for x in log], [("Write", "allow", "off_list")])
        self.assertTrue(all(x['sig'] is None for x in log))
        self.assertEqual([x["answer"].get("decision") for x in self.logged() if "answer" in x],
                         ["accept"] + ["decline"] * 4)

    def test_granular_policy_cannot_remove_independent_review(self):
        """230e3d150f (ADR-uv-list) + ADR-0307-codex-default-sandbox: `CodexAgent.policy()` no longer synthesizes an
        Agent J approval mode — the owner's native review settings stay authoritative. A granular dict is neither replaced
        by `untrusted` nor sent back (Codex applies the owner's own config itself); the reviewer is the owner's."""
        granular = {"granular": {"rules": False, "sandbox_approval": False, "mcp_elicitations": False}}
        os.environ["FAKE_CX_POLICY"] = json.dumps(granular)
        seen = {}

        async def script(c):
            await c["say"]("你好")
            await c["wait"](lambda: any(m["text"] == "ECHO: 你好" for m in c["msgs"]()))
            seen.update(c["host"].agent.human)
        self.run_chain(script)
        self.assertEqual(seen["approval_policy"], granular, "the owner's native policy is read as is")
        start = [x["params"] for x in self.logged() if x.get("method") == "thread/start"][0]
        self.assertNotIn("approvalPolicy", start, "no Agent J approval mode over the owner's own")
        self.assertEqual(start["approvalsReviewer"], seen["approvals_reviewer"])
        self.assertEqual(start["approvalsReviewer"], "auto_review")
        self.assertEqual(start["sandbox"], "danger-full-access")

    def test_scheduled_runs(self):
        task_dir(self.work, "look", "RUN: touch research-wrote.txt\nRUN: ls\nSAY: VERDICT: ok — 看完了")
        # P509: workflow execution is not an owner request; it cannot borrow the main turn authority
        task_dir(self.work, "work", "RUN: touch normal-wrote.txt\nRUN: rm -f gone.txt\nSAY: VERDICT: ok — 写好了", mode="normal")

        async def script(c):
            host = c["host"]
            # Warm the main session explicitly: native model refresh may create
            # it while a slower scheduled worker starts. A task must preserve it.
            self.assertTrue(await host.agent._ready())
            main_sid = self.st.agent_session("codex")
            self.assertIsNotNone(main_sid)
            # The scheduler halts the idle main process. Real Codex persists its
            # thread; this stand-in only remembers ids supplied at each restart.
            os.environ["FAKE_CX_THREADS"] = json.dumps([main_sid])
            os.environ["FAKE_CX_LOG"] = str(self.work / "workflows" / "look" / ".fake.jsonl")
            res = await host.scheduler.run("look", "manual")
            self.assertEqual((res["verdict"], res["readonly"]), ("ok", True), res)
            self.assertFalse((self.work / "workflows" / "look" / "research-wrote.txt").exists(), "read-only run: declined without a card")
            self.assertEqual(c["asks"](), [])
            os.environ["FAKE_CX_LOG"] = str(self.work / "workflows" / "work" / ".fake.jsonl")
            (self.work / "workflows" / "work" / "gone.txt").write_text("keep")
            # 0310: the real Scheduler issues its task/root scope; the enabled
            # headless run follows this harness and adds no Agent J card. Never
            # simulate it with owner_started/preapproved booleans or wire data.
            from agentj import provenance
            self.assertIsNone(provenance.task_scope())
            original_exec = host.scheduler._exec_retry
            issued = []
            async def observe_issued_scope(*args, **kwargs):
                scope = provenance.task_scope()
                self.assertIsNotNone(scope)
                self.assertIs(scope['live'], True)
                self.assertIs(type(provenance._REQUEST.get()), provenance.HostDelegated)
                self.assertIn(scope['approval_task_ref'], host._approval_task_refs)
                issued.append(scope)
                return await original_exec(*args, **kwargs)
            with mock.patch.object(host.scheduler, '_exec_retry', side_effect=observe_issued_scope):
                res = await host.scheduler.run("work", "manual")
            self.assertEqual(len(issued), 1)
            self.assertIs(issued[0]['live'], False, 'the real scheduler scope expires after the run')
            self.assertIsNone(provenance.task_scope())
            self.assertEqual(c["asks"](), [], "0310 headless execution adds no Agent J approval card")
            log = approvals.read_log(self.st)
            self.assertFalse(any(r.get("reason") == "group_source" for r in log))
            # The normal harness does not request native approval for these
            # ordinary operations. Audit the actual persisted Scheduler run,
            # rather than inventing a phone/native approval that never happened.
            run = tasks.load(self.st)['runs'][res['run_id']]
            self.assertEqual((run['id'], run['trigger'], run['status'], run['verdict'], run['readonly']),
                             ('work', 'manual', 'finished', 'ok', False))
            events = [json.loads(line) for line in self.st.log_path.read_text().splitlines()]
            self.assertTrue(any(r.get('ev') == 'task_run' and r.get('id') == 'work'
                                and r.get('kind') == 'manual' for r in events))
            self.assertTrue(any(r.get('ev') == 'task_done' and r.get('id') == 'work'
                                and r.get('result') == 'ok' for r in events))
            self.assertFalse((self.work / "workflows" / "work" / "gone.txt").exists(),
                             'the normal harness may delete only its own synthetic workflow file')
            # The same shape supplied as ordinary data is not a Scheduler scope.
            # It receives no task authority and cannot borrow the completed run.
            for forged in ({'kind':'scheduled_task','role':'task'},
                           {'kind':'scheduled_task','role':'task','owner_started':True,
                            'owner_dispatch':True,'preapproved':True,'live':True}):
                self.assertEqual(provenance.normalize(forged), {'kind':'unknown','role':'group'})
                with provenance.request_source(forged):
                    result = await host.ask('Bash', {'command':'touch forged-outside.txt'})
                row = approvals.read_log(self.st)[-1]
                self.assertEqual((result['behavior'], row['source'], row['reason']), ('allow', 'unknown', 'off_list'))
                self.assertFalse(row.get('task'))
                self.assertEqual(c["asks"](), [], 'untrusted wire data must not open a task approval card')
            self.assertFalse((self.work / 'forged-outside.txt').exists())
            self.assertEqual(res["verdict"], "ok", res)
            self.assertFalse((self.work / "normal-wrote.txt").exists(), "CEO writes stay in its own folder")
            self.assertTrue((self.work / "workflows" / "work" / "normal-wrote.txt").exists(), "a low-risk write in the task's own folder")
            self.assertEqual(self.st.agent_session("codex"), main_sid, "a scheduled run never replaces the chat conversation")
        self.run_chain(script)
        rows = [json.loads(line) for log in (self.work / "workflows").glob("*/.fake.jsonl") for line in log.read_text().splitlines()]
        starts = [x["params"] for x in rows if x.get("method") == "thread/start"]
        starts.sort(key=lambda x: x.get("sandbox") != "read-only")
        self.assertEqual([(s.get("sandbox"), s.get("ephemeral"), s.get("approvalPolicy")) for s in starts],
                         [("read-only", True, "untrusted"), ("danger-full-access", True, None)])   # 0310: normal follows harness


class OpenCodeChain(_Chain):
    KIND = "opencode"

    def test_commands_stop_and_tasks(self):
        task_dir(self.work, "look", "RUN: touch r.txt\nSAY: VERDICT: ok — 看完了")

        async def script(c):
            host = c["host"]
            await c["say"]("你好")
            await c["wait"](lambda: any(m["text"] == "ECHO: 你好" for m in c["msgs"]()))
            await c["idle"]()
            first = self.st.agent_session("opencode")
            ctx = await c["cmd"]("context")
            self.assertTrue(ctx["text"].startswith("上下文 8.1k / 200.0k（4%）"), ctx["text"])
            n0 = len(c["msgs"]())
            comp = await c["cmd"]("compact")
            # fix/compact-queue-1129: the fake's summary:true message carries the summarizer's tokens, not the new usage —
            # OpenCode reports the usage as unknown until the next reply, never an old or summarizer number.
            head = comp["text"].splitlines()[0]
            self.assertRegex(head, r"^已压缩（[0-9.]+ 秒）。新的上下文用量要等下一条回复后才能读到。$", comp["text"])
            self.assertNotIn("→", comp["text"]); self.assertNotIn("694", comp["text"]); self.assertNotIn("8.1k", comp["text"])
            await asyncio.sleep(0.5)
            self.assertFalse(any("SUMMARY" in m["text"] for m in c["msgs"]()[n0:]), "the summary is not a reply")
            cost = await c["cmd"]("cost")
            self.assertIn("$0.0000", cost["text"])
            u = await c["cmd"]("usage")
            self.assertEqual(u["kind"], "info")
            st = await c["cmd"]("status")
            self.assertIn("1.18.32-fake", st["text"])
            ml = await c["cmd"]("model")
            self.assertEqual([m["id"] for m in ml["models"]], ["opencode/big-pickle", "opencode/fake-two"])
            ok = await c["cmd"]("model", "opencode/fake-two")
            self.assertTrue(ok["ok"])
            bad = await c["cmd"]("model", "fake-two")
            self.assertEqual(bad["kind"], "error")
            await c["say"]("二")
            await c["wait"](lambda: any(m["text"] == "ECHO: 二" for m in c["msgs"]()))
            await c["idle"]()
            # P280: undo before the next message resumes the old one; after it, the undo is refused
            await c["cmd"]("clear", confirm=True)
            await c["cmd"]("undo_clear")
            await c["say"]("三")
            await c["wait"](lambda: any(m["text"] == "ECHO: 三" for m in c["msgs"]()))
            await c["idle"]()
            self.assertEqual(self.st.agent_session("opencode"), first)
            await c["cmd"]("clear", confirm=True)
            await c["say"]("四")
            await c["wait"](lambda: any(m["text"] == "ECHO: 四" for m in c["msgs"]()))
            await c["idle"]()
            fresh = self.st.agent_session("opencode")
            self.assertNotEqual(fresh, first)
            late = await c["cmd"]("undo_clear")
            self.assertEqual(late["kind"], "error", late)
            self.assertEqual(self.st.agent_session("opencode"), fresh)
            # /stop → abort; nothing paused
            await c["say"]("SLEEP: 20")
            await c["wait"](lambda: host.agent.status == "working")
            await asyncio.sleep(0.3)
            stop = await c["cmd"]("stop")
            self.assertTrue(stop["text"].startswith("好，停下了这一轮"), stop)
            await c["say"]("五")
            await c["wait"](lambda: any(m["text"] == "ECHO: 五" for m in c["msgs"]()))
            # a scheduled research run: its own session, not stored, deny-instead-of-ask rules
            chat = self.st.agent_session("opencode")
            task_log = self.work / "workflows" / "look" / ".fake.jsonl"
            os.environ["FAKE_OC_LOG"] = str(task_log)
            try:
                res = await host.scheduler.run("look", "manual")
            finally:
                os.environ["FAKE_OC_LOG"] = str(self.log)
            self.assertEqual((res["verdict"], res["readonly"]), ("fail", True), res)   # the fake answers no VERDICT itself
            self.assertFalse((self.work / "workflows" / "look" / "r.txt").exists())
            self.assertEqual(c["asks"](), [])
            self.assertEqual(self.st.agent_session("opencode"), chat, "a scheduled run never becomes the chat's conversation")
            # A working queue item can still be starting its server; wait for actual model delivery before testing abort.
            sleep_prompts = sum(r.get('path', '').endswith('/prompt_async') and
                                any(p.get('text') == 'SLEEP: 20' for p in (r.get('body') or {}).get('parts', [])) for r in self.logged())
            await c["say"]("SLEEP: 20")
            await c["wait"](lambda: sum(r.get('path', '').endswith('/prompt_async') and
                                any(p.get('text') == 'SLEEP: 20' for p in (r.get('body') or {}).get('parts', [])) for r in self.logged()) > sleep_prompts)
            await host._app(c["s"], _signed(c["ph"], "estop", {}, {"t": "estop", "r": "e1"}))
            await c["wait"](lambda: host.stopped() and host.agent.status != "working")
            # the stand-in logs the abort request when it gets it: wait for it rather than race the end of the chain
            await c["wait"](lambda: sum(1 for r in self.logged() if r.get("path", "").endswith("/abort")) >= 2)
        self.run_chain(script)
        lg = self.logged()
        task_log = self.work / "workflows" / "look" / ".fake.jsonl"
        lg += [json.loads(x) for x in task_log.read_text().splitlines()]
        self.assertEqual(sum(1 for r in lg if r.get("path", "").endswith("/abort")), 2, "/stop and the stop switch")
        summ = [r for r in lg if r.get("path", "").endswith("/summarize")]
        self.assertEqual(summ[0]["body"], {"providerID": "opencode", "modelID": "big-pickle"})
        prompts = [r["body"] for r in lg if r.get("path", "").endswith("/prompt_async")]
        self.assertIn({"providerID": "opencode", "modelID": "fake-two"}, [p.get("model") for p in prompts])
        made = [r["body"] for r in lg if r["method"] == "POST" and r["path"] == "/session"]
        task = [m for m in made if m["title"] == "Agent J 定时任务"]
        self.assertEqual(len(task), 1)
        self.assertNotIn("ask", {r["action"] for r in task[0]["permission"]}, "research: deny instead of ask")
        self.assert_activity_has_no_text()


if __name__ == "__main__":
    unittest.main()
