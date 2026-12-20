"""P426 #57: OpenCode sub-agents back on, under the phone's rules (opencode_subagents.py, ADR-A168 "Sub-agents", G-A65).

Units: per-agent rules (a deny stays a deny, nothing looser than ours, explore's `* deny` keeps edits off), the v1 config
object answers like the list, the suffix check (trailing denies / scratch allow), plan → restart → verified, an owner's
interleaving keys or a wildcard name keep that agent denied, `task <n> allow` only for verified names, research keeps the
deny; adapter pieces with a stand-in client: a child's request (parentID) → the card names the sub-agent and the answer goes
to the child's own route (v2), a child's question / form, an unknown child adopted through its parent, a v2 child without
our rules is stopped, usage counted, the background "子 Agent 完成" line, status / doctor text.
Chains (stand-ins fakeopencode.py / fakeopencode2.py with sub-agents): high-risk mode opens general / explore; since
ADR-uv-list (230e3d150f) it adds none of our rules and a sub-agent's request in the owner's turn is answered off the card
list (ADR-0307-offlist, no card) — 0313-open g7; a primary agent as a sub-agent is refused by the rules; default mode
routes a v2 child's request (before: dropped, the child hung). The real 1.18.34 / 2.0.31 / 2.1.1 rule probes are in
reports/qa/p426/opencode/.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import random
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import agent_opencode as oc  # noqa: E402
from agentj import agent_opencode2 as oc2  # noqa: E402
from agentj import fence, opencode_subagents as osa, provenance  # noqa: E402
from test_l1 import Phone, _owner_host as _host, _ready, _state  # noqa: E402
import fakeopencode  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
R = oc._rule
GENERAL = fakeopencode.DEFAULT_RULES[:9] + [R("todowrite", "*", "deny")]
EXPLORE = fakeopencode.DEFAULT_RULES[:9] + [R("*", "*", "deny")] + [R(t, "*", "allow") for t in ("grep", "glob", "bash", "read")]
PROBES = [("bash", "rm -rf x"), ("bash", "ls -la"), ("bash", "cat a > b"), ("read", ".env"), ("read", "README.md"),
          ("read", ".env.example"), ("edit", "a.py"), ("task", "general"), ("question", "*"), ("todowrite", "*"),
          ("webfetch", "https://x"), ("external_directory", "/etc/x"), ("my_mcp_send", "*"), ("glob", "*"), ("plan_enter", "*")]


def from_config(obj):
    """OpenCode 1.18's Permission.fromConfig: a string = (key, "*", action); an object = its patterns in order."""
    return [r for k, v in obj.items() for r in ([R(k, "*", v)] if isinstance(v, str) else [R(k, p, a) for p, a in v.items()])]


class Rules(unittest.TestCase):
    def test_task_allow_only_for_named_agents_and_never_in_research(self):
        # ADR-uv-list (chairman 2026-11-08 11:14, 230e3d150f: "Preserve native permission rules and bypass settings"):
        # an owner session keeps the human's native rules exactly, named sub-agents or not; Agent J's own rules (named
        # `task <n> allow` only, everything else denied) apply to the read-only research run, where no task runs at all.
        self.assertEqual(oc.session_rules(fakeopencode.DEFAULT_RULES, subagents=["general"]), fakeopencode.DEFAULT_RULES)
        r = oc.session_rules(fakeopencode.DEFAULT_RULES, True, ["general"])
        for other in ("general", "build", "plan", "explore", "x*"):
            self.assertEqual(oc.evaluate("task", other, r), "deny", other)
        self.assertEqual(oc.evaluate("task", "general", oc.session_rules(fakeopencode.DEFAULT_RULES, True, ["general"])), "deny")
        mine = oc.our_rules(["general"])                              # the named allow itself is still ours alone
        self.assertEqual(oc.evaluate("task", "general", mine), "allow")
        for other in ("build", "plan", "explore", "x*"):
            self.assertEqual(oc.evaluate("task", other, mine), "deny", other)
        self.assertEqual(oc.our_rules(), oc.our_rules(()))           # the default is unchanged (task * deny)

    def test_agent_rules_keep_denies_and_are_never_looser_than_ours(self):
        primary_denies = osa.denies(fakeopencode.DEFAULT_RULES + [R("bash", "cat secret*", "deny")])
        ours = oc.session_rules(fakeopencode.DEFAULT_RULES + [R("bash", "cat secret*", "deny")])
        g = osa.agent_rules_for(GENERAL, primary_denies)
        e = osa.agent_rules_for(EXPLORE, primary_denies)
        order = {"allow": 0, "ask": 1, "deny": 2}
        for perm, pat in PROBES + [("bash", "cat secret.txt")]:
            for inj, own in ((g, GENERAL), (e, EXPLORE)):
                got = oc.evaluate(perm, pat, own, inj)        # the child: its agent's rules, ours injected last
                self.assertGreaterEqual(order[got], order[oc.evaluate(perm, pat, ours)], (perm, pat, got))
                if oc.evaluate(perm, pat, own) == "deny":
                    self.assertEqual(got, "deny", ("the agent's own deny stays", perm, pat))
        ev = lambda rules, p, s: oc.evaluate(p, s, rules)  # noqa: E731
        self.assertEqual(ev(g, "bash", "rm -rf x"), "ask")
        self.assertEqual(ev(g, "bash", "ls -la"), "allow")
        self.assertEqual(ev(g, "read", ".env"), "ask")
        self.assertEqual(ev(g, "bash", "cat secret.txt"), "deny")        # the primary agent's deny reaches the child
        self.assertEqual(ev(g, "task", "general"), "deny")               # no nesting
        self.assertEqual(ev(e, "edit", "a.py"), "deny")                  # explore: `* deny` keeps edits off …
        self.assertEqual(ev(e, "bash", "rm -rf x"), "ask")               # … and its bash allow becomes ours (a card)
        self.assertEqual(ev(e, "bash", "ls"), "allow")
        self.assertEqual(ev(e, "grep", "*"), "allow")

    def test_v1_object_answers_like_the_list(self):
        rng = random.Random(426)
        for inj in (osa.agent_rules_for(GENERAL, []), osa.agent_rules_for(EXPLORE, osa.denies([R("bash", "git push *", "deny")]))):
            obj = osa.v1_object(inj)
            self.assertIsNotNone(obj)
            self.assertEqual(list(obj)[0], "*")
            for k in osa.ACTION_ONLY & set(obj):
                self.assertIsInstance(obj[k], str, k)                    # v1's schema: action only for these keys
            flat = from_config(obj)
            self.assertEqual(osa.expected(inj), [(r["permission"], r["pattern"], r["action"]) for r in flat])
            pats = ["rm -rf x", "ls", "ls -la", "git push origin", "a > b", ".env", "x.env.local", ".env.example", "*", "a.py"]
            perms = ["bash", "read", "edit", "task", "question", "todowrite", "grep", "external_directory", "zzz_mcp", "*"]
            for _ in range(400):
                p, s = rng.choice(perms), rng.choice(pats)
                self.assertEqual(oc.evaluate(p, s, flat), oc.evaluate(p, s, inj), (p, s))
        self.assertIsNone(osa.v1_object([R("*", "*", "ask"), R("mcp_*", "*", "deny")]))      # wildcard name: no exact object
        self.assertIsNone(osa.v1_object([R("*", "*", "ask"), R("webfetch", "https://x/*", "deny")]))   # action-only key

    def test_split_plan_restart_verified_conflict(self):
        prim = {"name": "build", "mode": "primary", "permission": fakeopencode.DEFAULT_RULES}
        live = lambda injected, extra=(), tail=(): [prim] + [  # noqa: E731  (1.18: natives, config, scratch allow)
            {"name": n, "mode": "subagent", "permission": r + from_config(osa.v1_object(injected[n]) if n in injected else {})
             + list(extra) + [fakeopencode.TOOL_OUT] + list(tail)} for n, r in (("general", GENERAL), ("explore", EXPLORE))]
        want, ok, why = osa.plan(live({}), "build", {})
        self.assertEqual((sorted(want), ok), (["explore", "general"], []))
        self.assertEqual(why, {"general": "pending", "explore": "pending"})
        want2, ok2, why2 = osa.plan(live(want), "build", want)
        self.assertEqual((want2, sorted(ok2), why2), (want, ["explore", "general"], {}))
        # a plugin's deny after the config's only tightens: in place, and the same own rules on every start (stable)
        plug = [R("browser", "*", "deny")]
        w1, _, _ = osa.plan(live({}, tail=plug), "build", {})
        w2, ok3, _ = osa.plan(live(w1, tail=plug), "build", w1)
        self.assertEqual((sorted(ok3), w2), (["explore", "general"], w1))
        # an allow after ours (an owner key that interleaved, a managed layer): not in place → that agent stays denied
        want4, ok4, why4 = osa.plan(live(want, [R("bash", "rm *", "allow")]), "build", want)
        self.assertEqual((ok4, why4), ([], {"general": "conflict", "explore": "conflict"}))
        self.assertEqual(want4, want, "no restart loop on a conflict")
        own, intact = osa.split(live(want)[1]["permission"], want["general"])
        self.assertTrue(intact)
        self.assertEqual(own, GENERAL + [fakeopencode.TOOL_OUT])
        # a primary agent never runs as a sub-agent; a name that could be a pattern is never written into a rule
        self.assertFalse(osa.capable({"name": "build", "mode": "primary", "permission": []}))
        self.assertFalse(osa.capable({"name": "re*", "mode": "subagent", "permission": []}))

    def test_content_keeps_the_owners_config(self):
        inj = {"general": osa.agent_rules_for(GENERAL, [])}
        c = json.loads(osa.content_with(oc.config_content('{"model":"a/b","agent":{"general":{"model":"x/y"}}}'), inj))
        self.assertEqual((c["model"], c["autoupdate"], c["agent"]["general"]["model"]), ("a/b", False, "x/y"))
        self.assertEqual(c["agent"]["general"]["permission"], osa.v1_object(inj["general"]))

    def test_texts(self):
        self.assertEqual(osa.state_text({"mode": "on", "names": ["general", "explore"]}), "OpenCode 子 Agent：已开启（general、explore）")
        self.assertIn("off", osa.state_text({"mode": "off", "why": "research"}, "en"))
        self.assertIn("OpenCode 自己的权限规则", osa.state_text({"mode": "native"}))
        self.assertEqual(osa.origin({"agent": "general", "title": "写报告"}, "zh"), "来自子 Agent：general · 写报告")
        self.assertIsNone(osa.origin(None, "zh"))


# ------------------------------------------------------------------ adapter pieces (stand-in client, no process)
class Evidence(unittest.TestCase):
    EV = HERE.parents[2] / "reports" / "qa" / "p426" / "opencode"     # the repository's evidence (not in the export)

    @unittest.skipUnless(EV.is_dir(), "evidence not in this tree")
    def test_evidence_names_no_home_directory(self):
        """Security review N7: the probe outputs say ~/…, never this machine's home directory."""
        import re
        files = sorted(self.EV.glob("*.json"))
        self.assertTrue(files)
        for f in files:
            self.assertIsNone(re.search(r"(?:/home|/Users|/root)/[^/\"]*", f.read_text()), f.name)
            self.assertTrue(json.loads(f.read_text())["bin"].startswith(("~/", "opencode")), f.name)
        for f in ("plan_probe.py", "live_subagent.py"):
            self.assertIn('"bin": tilde(BIN)', (self.EV / f).read_text(), f)


class Client:
    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    async def request(self, method, path, body=None, timeout=30):
        self.calls.append((method, path, body))
        for (m, prefix), ans in self.answers.items():
            if m == method and path.startswith(prefix):
                return ans
        return 200, {"data": {}} if path.startswith("/api/") else {}


def agent(cls, cfg=None, answers=None):
    a = object.__new__(cls)
    asks, notices = [], []

    async def ask(tool, inp, gone=None, **kw):
        asks.append((tool, inp, kw))
        return {"behavior": "deny", "message": "no"}

    async def question(card, gone=None, task=None):
        asks.append(("Q", card, task))
        return "answer", [[1]]
    a.cfg = {"dir": "/w", "high_risk_warnings": True, **(cfg or {})}
    a.host = SimpleNamespace(st=SimpleNamespace(log=mock.Mock()), ask=ask, question=question, agent_notice=notices.append,
                             lang="zh", agent_text=notices.append)
    a.client, a.sid, a.root, a.research, a.persist = Client(answers), "ses_main", "/w", False, True
    a.pending, a.questions, a.q_sent, a.ours, a.tasks = {}, {}, {}, set(), set()
    a.turn_done, a.rules, a.proc = None, oc2.rules_to_v2(oc.session_rules([], subagents=["general"])) if cls.v2 else [], None
    a.cfg.setdefault("model", None)
    a.cur_send = SimpleNamespace(source=provenance.phone())
    a._note_turn()
    a.cur_send = None
    return a, asks, notices


class Adapter(unittest.TestCase):
    def test_v2_child_request_is_labelled_and_answered_on_its_own_route(self):
        async def go():
            a, asks, notices = agent(oc2.OpenCodeV2Agent)
            with mock.patch("agentj.approval_jev.low_risk_pass", return_value=False):
                a.on_event({"type": "session.created", "data": {"sessionID": "ses_kid", "parentID": "ses_main", "agent": "general",
                                                                "title": "写报告", "permissions": a.rules}})
                a.on_event({"type": "permission.asked", "data": {"id": "per_1", "sessionID": "ses_kid", "action": "shell",
                                                                 "resources": ["rm -rf x"]}})
                await asyncio.sleep(0.05)
            self.assertEqual(asks[0][0], "Bash")
            self.assertEqual(asks[0][2], {"origin": "来自子 Agent：general · 写报告", "_harness_permission": True})
            self.assertIn(("POST", "/api/session/ses_kid/permission/per_1/reply", {"decision": "reject", "message": "no"}),
                          a.client.calls)
            # a request from a session that is not ours (no parent of ours): never a card
            a.on_event({"type": "permission.asked", "data": {"id": "per_2", "sessionID": "ses_other", "action": "shell",
                                                             "resources": ["rm x"]}})
            await asyncio.sleep(0.05)
            self.assertEqual(len(asks), 1)
            self.assertEqual(notices, [])
        asyncio.run(go())

    def test_v2_resync_retires_only_requests_missing_from_their_own_session(self):
        async def go():
            child = 'ses_kid'
            request = {'id': 'per_child', 'sessionID': child, 'action': 'shell', 'resources': ['touch marker']}
            a, _, _ = agent(oc2.OpenCodeV2Agent, answers={
                ('GET', '/api/session/ses_main/permission'): (200, {'data': []}),
                ('GET', '/api/session/ses_kid/permission'): (200, {'data': [request]}),
            })
            awaiting = asyncio.Event()
            decision = asyncio.get_running_loop().create_future()

            async def ask(tool, inp, gone, **kw):
                if kw.get('origin'):
                    awaiting.set()
                await asyncio.wait({decision, gone}, return_when=asyncio.FIRST_COMPLETED)
                return {'behavior': 'deny' if gone.done() else 'allow'}

            a.host.ask = ask
            with mock.patch('agentj.approval_jev.low_risk_pass', return_value=False):
                a.on_event({'type': 'session.created', 'data': {'sessionID': child, 'parentID': a.sid,
                                                               'agent': 'general', 'permissions': a.rules}})
                a.on_event({'type': 'permission.asked', 'data': {**request, 'id': 'per_main', 'sessionID': a.sid}})
                a.on_event({'type': 'permission.asked', 'data': request})
                await asyncio.wait_for(awaiting.wait(), 2)
                main_gone, child_gone = a.pending['per_main'], a.pending['per_child']
                await a._resync()
                decision.set_result(True)
                await asyncio.gather(*a.tasks)
            self.assertTrue(main_gone.done())
            self.assertFalse(child_gone.done())
            self.assertEqual([call for call in a.client.calls if call[0] == 'POST'], [
                ('POST', '/api/session/ses_kid/permission/per_child/reply', {'decision': 'once'})])

        asyncio.run(go())

    def test_parent_turn_end_preserves_child_until_its_process_retires(self):
        async def go():
            a, _, _ = agent(oc2.OpenCodeV2Agent)
            loop = asyncio.get_running_loop()
            parent, child, question = (loop.create_future() for _ in range(3))
            a.pending = {'per_parent': parent, 'per_child': child}
            a.perm_sid = {'per_parent': a.sid, 'per_child': 'ses_kid'}
            a.questions = {'frm_child': question}
            a.turn_done = asyncio.Event()
            a.proc, a.connected = object(), asyncio.Event()
            a.connected.set()
            a._turn_end()
            self.assertTrue(parent.done())
            self.assertFalse(child.done())
            self.assertFalse(question.done())
            self.assertTrue(a._retire(a.proc))
            self.assertTrue(child.done())
            self.assertTrue(question.done())

        asyncio.run(go())

    def test_v2_unknown_child_adopted_form_labelled_and_child_without_our_rules_stopped(self):
        async def go():
            a, asks, notices = agent(oc2.OpenCodeV2Agent, answers={
                ("GET", "/api/session/ses_late"): (200, {"data": {"id": "ses_late", "parentID": "ses_main", "agent": "explore"}})})
            # Ordinary native rules now remain untouched. Give this inheritance
            # negative control an actual native ask rule to protect.
            a.rules = oc2.rules_to_v2([{"permission":"bash","pattern":"*","action":"ask"}])
            self.assertTrue(a.rules)
            self.assertTrue(a._sub_mode())
            a.on_event({"type": "form.created", "data": {"form": {"id": "frm_1", "sessionID": "ses_late", "fields": [
                {"key": "c", "type": "string", "title": "Which?", "options": [{"value": "r", "label": "Red"}]}]}}})
            await asyncio.sleep(0.05)
            self.assertIn("ses_late", a.children)
            self.assertEqual(asks[0][0], "Q")
            self.assertTrue(asks[0][1][0]["q"].endswith("\n来自子 Agent：explore"))
            self.assertIn(("POST", "/api/session/ses_late/form/frm_1/reply", {"answer": {"c": "r"}}), a.client.calls)
            # an OpenCode that does not hand our rules down to a child: the child is stopped, sub-agents off from now on
            a.on_event({"type": "session.created", "data": {"sessionID": "ses_bare", "parentID": "ses_main", "agent": "general",
                                                            "permissions": None}})
            await asyncio.sleep(0.05)
            self.assertIn(("POST", "/api/session/ses_bare/interrupt", None), a.client.calls)
            self.assertTrue(a.sub_broken)
            self.assertIn("已停下这个子 Agent", notices[-1])
            a._sub_plan([{"name": "general", "mode": "subagent", "permission": []}], "build", [])
            self.assertEqual(a.sub_ok, [])
        asyncio.run(go())

    def test_v1_child_question_labelled_and_background_done_line(self):
        async def go():
            a, asks, notices = agent(oc.OpenCodeAgent, {"high_risk_warnings": False})
            a.on_event({"type": "session.created", "properties": {"info": {"id": "ses_k", "parentID": "ses_main",
                                                                           "title": "查资料 (@general subagent)"}}})
            self.assertEqual(a.children["ses_k"], {"agent": "general", "title": "查资料", "src": provenance.phone()})
            a.on_event({"type": "question.asked", "properties": {"id": "que_1", "sessionID": "ses_k", "questions": [
                {"question": "哪个？", "header": "", "options": [{"label": "A"}, {"label": "B"}]}]}})
            await asyncio.sleep(0.05)
            self.assertEqual(asks[0][1][0]["q"], "哪个？\n来自子 Agent：general · 查资料")
            self.assertIn(("POST", "/question/que_1/reply", {"answers": [["A"]]}), a.client.calls)
            # a sub-agent finishing while a turn of ours runs: nothing; while none runs (background): one quiet line
            a.turn_done = asyncio.Event()
            a.on_event({"type": "session.idle", "properties": {"sessionID": "ses_k"}})
            self.assertEqual(notices, [])
            a.turn_done.set()
            a.on_event({"type": "session.idle", "properties": {"sessionID": "ses_k"}})
            a.on_event({"type": "session.idle", "properties": {"sessionID": "ses_k"}})
            self.assertEqual(len(notices), 1)
            self.assertTrue(notices[0].startswith("子 Agent 完成：general · 查资料"))
        asyncio.run(go())

    def test_usage_counts_children_and_state(self):
        async def go():
            a, _, _ = agent(oc2.OpenCodeV2Agent, answers={("GET", "/api/session?parentID="): (200, {"data": [
                {"id": "k1", "cost": 0.02, "tokens": {"input": 400, "output": 9}},
                {"id": "k2", "cost": 0.03, "tokens": {"input": 100, "output": 1}}]})})
            line = await a._children_line(0.10)
            self.assertIn("子 Agent（2 个）：$0.0500", line)
            self.assertIn("输入 500", line)
            self.assertIn("合计（含子 Agent）：$0.1500", line)
            a.sub_ok = ["general"]
            self.assertEqual(a.subagent_state(), {"mode": "on", "names": ["general"]})
            a.cfg["high_risk_warnings"] = False
            self.assertEqual(a.subagent_state(), {"mode": "native"})
            a.research = True
            self.assertEqual(a.subagent_state()["why"], "research")
        asyncio.run(go())


FRIEND = provenance.HostDelegated({"kind": "friend_task", "role": "task"})
GROUP = {"kind": "telegram", "role": "group", "sender": 7, "chat": -100, "profile": "proxy", "owner_id": False}


class Source(unittest.TestCase):
    """Security review S3: a sub-agent started in a non-owner turn keeps that turn's source after the turn ends (cur_send
    None is not the owner), and so does the main session OpenCode wakes by itself when it finishes."""

    def spy(self, cls):
        a, asks, notices = agent(cls)
        seen = []

        async def ask(tool, inp, gone=None, **kw):       # what Host.ask would judge by, at the moment it is asked
            seen.append((tool, inp.get("command"), provenance.untrusted_turn(a), provenance.delegated_turn(a)))
            return {"behavior": "deny", "message": "no"}
        a.host.ask = ask
        return a, asks, seen

    def turn(self, a, src):
        a.cur_send = SimpleNamespace(source=src)
        a._note_turn()
        a.turn_done = asyncio.Event()

    def end(self, a):
        a.cur_send = None
        a.turn_done.set()

    def created(self, a, cid, parent="ses_main"):
        if a.v2:
            a.on_event({"type": "session.created", "data": {"sessionID": cid, "parentID": parent, "agent": "general",
                                                            "title": "t", "permissions": a.rules}})
        else:
            a.on_event({"type": "session.created", "properties": {"info": {"id": cid, "parentID": parent,
                                                                           "title": "t (@general subagent)"}}})

    def perm(self, a, rid, sid, cmd):
        if a.v2:
            a.on_event({"type": "permission.asked", "data": {"id": rid, "sessionID": sid, "action": "shell",
                                                             "resources": [cmd]}})
        else:
            a.on_event({"type": "permission.asked", "properties": {"id": rid, "sessionID": sid, "permission": "bash",
                                                                   "patterns": [cmd], "metadata": {"command": cmd}}})

    def done(self, a, cid):
        a.on_event({"type": "session.execution.succeeded", "data": {"sessionID": cid}} if a.v2
                   else {"type": "session.idle", "properties": {"sessionID": cid}})

    def check_friend_child_after_turn(self, cls):
        async def go():
            from copy import deepcopy
            a, asks, seen = self.spy(cls)
            questions = []
            original_question = a.host.question
            async def question(card, gone=None, task=None):
                source = provenance.turn_source(a)
                facts = (provenance.untrusted_turn(a), provenance.delegated_turn(a))
                result = await original_question(card, gone, task)
                questions.append((source, facts, result))
                return result  # Picks only: no approval behavior, UV proof or grant.
            a.host.question = question
            authority_keys = ('permissions','risk_grants','task_grants','capabilities',
                              '_owner_approval_origin','_native_approval_origin')
            def authority():
                return deepcopy([(who, key, getattr(obj,key,None)) for who,obj in (('agent',a),('host',a.host))
                                 for key in authority_keys])
            with mock.patch.object(a, "_sub_mode", return_value=False):
                self.turn(a, FRIEND)
                self.created(a, "ses_f")
                self.created(a, "ses_ff", parent="ses_f")              # nested: its parent's source
                self.end(a)                                            # the friend's turn is over: cur_send None
                self.turn(a, provenance.phone())                                     # the owner's next turn does not launder it
                self.perm(a, "per_1", "ses_f", "rm -rf x")
                self.perm(a, "per_2", "ses_ff", "ls")                  # low risk: still a card (no P198 pass)
                await asyncio.sleep(0.05)
                self.assertEqual(sorted(seen), [("Bash", "ls", True, True), ("Bash", "rm -rf x", True, True)])
                self.end(a)
                self.perm(a, "per_3", "ses_f", "rm -rf y")             # and with no turn of ours at all
                await asyncio.sleep(0.05)
                self.assertEqual(seen[-1], ("Bash", "rm -rf y", True, True))
                self.assertFalse(provenance.untrusted_turn(a))        # outside the request: nothing leaks
                # Native non-authorizing questions route normally; group provenance never becomes an owner grant.
                self.turn(a, GROUP)
                self.created(a, "ses_g")
                self.end(a)
                self.perm(a, "per_4", "ses_g", "rm z")
                await asyncio.sleep(0.05)
                self.assertEqual(seen[-1], ("Bash", "rm z", True, False))
                n, approvals_before, authority_before = len(questions), len(seen), authority()
                if a.v2:
                    a.on_event({"type": "form.created", "data": {"form": {"id": "frm_g", "sessionID": "ses_g", "fields": [
                        {"key": "c", "type": "string", "title": "Which?", "options": [{"value": "r", "label": "Red"}]}]}}})
                else:
                    a.on_event({"type": "question.asked", "properties": {"id": "que_g", "sessionID": "ses_g", "questions": [
                        {"question": "哪个？", "header": "", "options": [{"label": "A"}]}]}})
                await asyncio.sleep(0.05)
                self.assertEqual(len(questions), n + 1)
                source, facts, result = questions[-1]
                self.assertEqual(source, provenance.normalize(GROUP))
                self.assertEqual(facts, (True, False), 'group input remains untrusted and not delegated')
                self.assertEqual(result, ('answer', [[1]]), 'question returns picks, never approval material')
                self.assertEqual(len(seen), approvals_before, 'a question never invokes the tool approval spy')
                self.assertEqual(authority(), authority_before, 'picks create no UV, grant or capability')
                if a.v2:
                    self.assertIn(('POST','/api/session/ses_g/form/frm_g/reply',{'answer':{'c':'r'}}),a.client.calls)
                    self.assertIn(('POST','/api/session/ses_g/permission/per_4/reply',
                                   {'decision':'reject','message':'no'}),a.client.calls)
                else:
                    self.assertIn(('POST','/question/que_g/reply',{'answers':[['A']]}),a.client.calls)
                    self.assertIn(('POST','/permission/per_4/reply',{'reply':'reject','message':'no'}),a.client.calls)
            # a child started in the owner's turn stays the owner's (P198 / goal unchanged)
            a2, _, seen2 = self.spy(cls)
            with mock.patch.object(a2, "_sub_mode", return_value=False):
                self.turn(a2, provenance.phone())
                self.created(a2, "ses_o")
                self.end(a2)
                with mock.patch("agentj.approval_jev.low_risk_pass", return_value=False):
                    self.perm(a2, "per_9", "ses_o", "rm -rf x")
                    await asyncio.sleep(0.05)
            self.assertEqual(seen2, [("Bash", "rm -rf x", False, False)], "explicit owner child keeps its source")
        asyncio.run(go())

    def test_v1_friend_child_keeps_its_source_after_the_turn(self):
        self.check_friend_child_after_turn(oc.OpenCodeAgent)

    def test_v2_friend_child_keeps_its_source_after_the_turn(self):
        self.check_friend_child_after_turn(oc2.OpenCodeV2Agent)

    def test_p198_low_risk_pass_refused_for_a_non_owner_request(self):
        from agentj.approval_jev import low_risk_pass
        host = SimpleNamespace(agent=SimpleNamespace(cur_send=SimpleNamespace(source=provenance.phone())), goals=None, st=SimpleNamespace(log=mock.Mock()),
                               _classify=lambda t, i: SimpleNamespace(danger=False, cats=[]))
        cfg = {"high_risk_warnings": True}
        # 230e3d150f (0.30.0 UV list): "A native request for confirmation must reach the ordinary phone card. Advisory
        # effect judgments no longer answer it automatically." — low_risk_pass never passes, not even the owner's own.
        self.assertFalse(low_risk_pass(host, cfg, "Read", {"file_path": "fixture.txt"}))
        for src in (FRIEND, GROUP, {"kind": "same_owner", "role": "task"}):
            with provenance.request_source(src):
                self.assertFalse(low_risk_pass(host, cfg, "Read", {"file_path": "fixture.txt"}), src)
        with provenance.request_source(None):                 # missing source is never owner
            self.assertFalse(low_risk_pass(host, cfg, "Read", {"file_path": "fixture.txt"}))

    def check_wake_not_goal_approved(self, cls):
        """The main session OpenCode wakes after a friend's background sub-agent finished: a real Host.ask under a live
        goal whose tier says "low" — never goal-approved. ADR-0307-offlist (b50c9a8eeb, 0.30.7: off-list = zero cards
        from any source, typed turn sources): a friend's / group's / unknown wake is refused without a card; the owner's
        own wake runs (off-list, no card)."""
        from agentj import approval_jev, approvals, goal
        # each wake host owns its first-init preferences (agent.working_root is a security setting, 230e3d150f)
        config = tempfile.TemporaryDirectory()
        self.addCleanup(config.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": config.name})
        env.start(); self.addCleanup(env.stop)
        # Isolate provenance/goal inheritance on an automatic table row.
        from agentj import policy_registry
        original_requirement = policy_registry.main_requirement
        # Legacy goal/grant mechanics only; real composed floors are tested in P512.
        floor = mock.patch.object(policy_registry, 'main_requirement', side_effect=lambda tool, inp=None, **kw: 'allow' if tool == 'Bash' else original_requirement(tool, inp, **kw))
        floor.start(); self.addCleanup(floor.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        st = _state(tmp.name)
        (pathlib.Path(tmp.name) / "w").mkdir()
        st.set_agent_config("opencode", str(pathlib.Path(tmp.name) / "w"))
        sent = []
        host = _host(st, sent)
        host.ask_ttl = 1
        ph = Phone(st)
        session = _ready(host, ph)
        gd = {"grant": {"rid": "g1"}, "grants": [], "preauth": False}

        def run(src):
            a, _, _ = agent(cls)
            a.host, a.kind, a.status = host, cls.kind, "working"
            host.agent = a

            async def go():
                with mock.patch.object(a, "_sub_mode", return_value=False):
                    self.turn(a, src)
                    self.created(a, "ses_bg")
                    self.end(a)                                       # the turn ends; the sub-agent runs on (background)
                    self.done(a, "ses_bg")                            # … finishes; OpenCode wakes the main session itself
                    self.perm(a, "per_w", "ses_main", "rm -rf build")
                    for _ in range(300):
                        await asyncio.sleep(0.01)
                        if host.questions and not next(iter(host.questions.values())).fut.done():
                            self.assertEqual(src, provenance.phone())
                            sign_once(self, host, session, ph)
                        if "per_w" in a.ours:
                            break
            asyncio.run(go())
            return [r for r in approvals.read_log(st) if r.get("tool") == "Bash"][-1]

        with mock.patch.object(approval_jev, "available", return_value=False), \
                mock.patch.object(host.goals, "current", return_value=gd), mock.patch.object(host.goals, "count"), \
                mock.patch.object(goal, "tier", return_value=("low", None)):
            rec = run(FRIEND)
            self.assertEqual((rec["decision"], rec["reason"], rec["source"]), ("allow", "off_list", "friend"), rec)
            self.assertFalse([o for _, o in sent if o["t"] == "ask" and o["tool"] == "Bash"], "no card reached the phone")
            rec = run(GROUP)
            self.assertEqual((rec["decision"], rec["reason"], rec["source"]), ("allow", "off_list", "external_channel"), rec)
            rec = run(None)
            self.assertEqual((rec["decision"], rec["reason"], rec["source"]), ("allow", "off_list", "unknown"), rec)
            rec = run(provenance.phone())
            self.assertEqual((rec.get("decision"), rec.get("reason")), ("allow", "off_list"), "explicit owner wake still passes")
            self.assertFalse([o for _, o in sent if o["t"] == "ask"], "no card in any wake")

    def test_v1_wake_turn_not_goal_approved(self):
        self.check_wake_not_goal_approved(oc.OpenCodeAgent)

    def test_v2_wake_turn_not_goal_approved(self):
        self.check_wake_not_goal_approved(oc2.OpenCodeV2Agent)


# ------------------------------------------------------------------ chains (stand-in serve inside the fence)
def sign_once(test, host, session, phone):
    from agentj import approvals, wire
    q, = host.questions.values()
    test.assertEqual([o['l'] for o in q.qs[0]['o']], ['once', 'always', 'reject'])
    test.assertIn(q.qs[0]['q'], ('bash', 'shell'))
    msg = approvals.question_message(host.channel, phone.did, q.qid, 'answer', q.qs, [[1]])
    host._q_answer(session, dict(id=q.qid, sig=wire.b64u(phone.sk.sign(msg)), pick=[[1]]))
    test.assertEqual(q.fut.result()[0], 'answer')


class ChainBase:
    FAKE, LOGNAME = "", ""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.st = _state(self.tmp.name)
        self.work = root / "work"
        self.work.mkdir()
        self.log = self.work / self.LOGNAME
        wrapper = root / "opencode"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / self.FAKE} \"$@\"\n")
        wrapper.chmod(0o700)
        self.env = {"AGENTJ_OPENCODE_BIN": str(wrapper), "FAKE_OC_LOG": str(self.log), "AGENTJ_TEST_OC_WATCH": "1",
                    "FAKE_OC_SUBAGENTS": "1", "FAKE_OC2_SUBAGENTS": "1", "FAKE_OC2_CONNECTED": "opencode",
                    "XDG_DATA_HOME": str(root / "data"), "XDG_CONFIG_HOME": str(root / "cfg")}
        self.saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.st.set_agent_config("opencode", str(self.work), model="opencode/big-pickle",
                                 fence=fence.problem(self.st, str(self.work)) is None)
        oc._SUB_CACHE.clear()

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def high_risk(self, on=True):
        from agentj import preferences
        preferences.path().parent.mkdir(parents=True, exist_ok=True)
        preferences.path().write_text(preferences.edit(preferences.read()[0], "agent.high_risk_warnings", on))

    def run_chain(self, script, ttl=6):
        # Child-route/native matcher mechanics; composed UV floors live in P512.
        from agentj import policy_registry
        original_requirement = policy_registry.main_requirement
        # Legacy goal/grant mechanics only; real composed floors are tested in P512.
        floor = mock.patch.object(policy_registry, 'main_requirement', side_effect=lambda tool, inp=None, **kw: 'allow' if tool == 'Bash' else original_requirement(tool, inp, **kw))
        floor.start(); self.addCleanup(floor.stop)
        ph = Phone(self.st)
        sent = []
        from test_l1 import _host as startup_host
        host = startup_host(self.st, sent)
        host.ask_ttl = ttl
        oc.WATCH = 1.0

        def msgs():
            return [o["text"] for _, o in sent if o["t"] == "msg" and o.get("from") in ("agent", "notice")]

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
            c = SimpleNamespace(host=host, sent=sent, msgs=msgs, wait=wait, say=say, s=s, ph=ph,
                                asks=lambda: [o for _, o in sent if o["t"] == "ask"],
                                idle=lambda: wait(lambda: host.agent.status == "idle"))
            try:
                await script(c)
            finally:
                host.stopping.set()
                await run
        asyncio.run(go())


class V1Chain(ChainBase, unittest.TestCase):
    FAKE, LOGNAME = "fakeopencode.py", ".oc.jsonl"

    def test_high_risk_opens_verified_subagents_cards_name_them(self):
        # 0313-open g7 (Jarvis: update when consistent with ADR-uv-list): since 230e3d150f (ADR-uv-list, "ordinary tool
        # authority follows the harness") session_rules keeps OpenCode's own rules — high-risk mode injects no Agent J
        # ask / task rules — and the child's native request in the owner's turn is answered off the card list, no card
        # (ADR-0307-offlist, chairman ADR-0372 item 2: owner turns stay card-free). The vehicle is no longer `rm`: in
        # production the guard plugin denies a native rm (ADR-0308-fingerprint-scope C), which this stand-in never runs.
        self.high_risk()

        async def script(c):
            await c.say("TASK: general :: RUN: echo kid")
            await c.wait(lambda: c.host.questions)
            sign_once(self, c.host, c.s, c.ph)
            await c.wait(lambda: "TASK DONE: ran: echo kid" in c.msgs())
            self.assertEqual(c.asks(), [])
            await c.idle()
            await c.say("TASK: plan :: RUN: ls")              # a primary agent as a sub-agent: refused by the rules
            await c.wait(lambda: "task denied: plan" in c.msgs())
            await c.idle()
            st = c.host.agent.subagent_state()
            self.assertEqual((st["mode"], sorted(st["names"])), ("on", ["explore", "general"]))
            self.assertIn("子 Agent（1 个）", (await c.host.agent.cmd_cost("")).text)
            self.assertEqual(c.asks(), [])
        self.run_chain(script)
        starts = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if '"agent_start"' in x]
        self.assertEqual(len(starts), 2, "one restart: the first start learns the agents, the second carries their rules")
        done = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if '"ask_done"' in x]
        self.assertEqual([{k: d.get(k) for k in ("tool", "decision", "reason", "card", "trust", "source_type")} for d in done],
                         [{"tool": "Bash", "decision": "allow", "reason": "off_list", "card": False, "trust": "owner",
                           "source_type": "owner_remote"}])
        made = [json.loads(x) for x in self.log.read_text().splitlines()]
        sess = [r for r in made if r.get("method") in ("POST", "PATCH") and r.get("path", "").startswith("/session")
                and isinstance((r.get("body") or {}).get("permission"), list)][-1]["body"]["permission"]
        self.assertEqual(sess, fakeopencode.DEFAULT_RULES)      # OpenCode's own rules, nothing of ours added

    def test_subagent_rules_restart_comes_back(self):
        # 0313 regression: the P426 sub-agent restart re-entered _spawn while _spawn's per-cwd plugin-load lock
        # (230e3d150f) was held — asyncio.Lock is not re-entrant, so high-risk mode never answered its first message.
        self.high_risk()

        async def script(c):
            await c.say("你好")
            await c.wait(lambda: "ECHO: 你好" in c.msgs())
            await c.idle()
            self.assertEqual(c.host.agent.subagent_state()["mode"], "on")
        self.run_chain(script)
        log = self.st.log_path.read_text()
        self.assertEqual(log.count('"agent_start"'), 2, "first start learns the agents, the second carries their rules")
        self.assertIn('"reason": "subagent_rules"', log)

    def test_restart_waits_for_the_new_process_plugin(self):
        # 0313 security review (BLOCK): the P426 restart starts a new serve process; it must announce its own guard plugin.
        # `ready` from the first process never carries over, so a second process whose plugin never loads fails to start
        # instead of running with protected paths and charges outside Host.ask.
        self.high_risk()
        (self.work / ".fake-guard-once").touch()
        once = self.work / ".fake-guard-once.done"
        seen = []

        async def script(c):
            await c.say("你好")
            await c.wait(lambda: '"agent_prepare_fail"' in self.st.log_path.read_text())
            await asyncio.sleep(0.5)
            seen.extend(c.msgs())
        with mock.patch.object(oc, "CONNECT_WAIT", 2):
            self.run_chain(script)
        log = self.st.log_path.read_text()
        self.assertTrue(once.exists(), "the first process announced its plugin")
        self.assertIn('"reason": "subagent_rules"', log)
        self.assertGreaterEqual(log.count('"agent_start"'), 2)
        fails = [json.loads(x) for x in log.splitlines() if '"agent_prepare_fail"' in x]
        self.assertEqual([(f["agent"], f["reason"]) for f in fails][:1], [("opencode", "TimeoutError")])
        self.assertFalse(any("ECHO: 你好" in m for m in seen), seen)

    def test_default_mode_injects_nothing(self):
        async def script(c):
            await c.say("你好")
            await c.wait(lambda: "ECHO: 你好" in c.msgs())
            self.assertEqual(c.host.agent.subagent_state(), {"mode": "native"})
        self.run_chain(script)
        starts = [x for x in self.st.log_path.read_text().splitlines() if '"agent_start"' in x]
        self.assertEqual(len(starts), 1)


class V2Chain(ChainBase, unittest.TestCase):
    FAKE, LOGNAME = "fakeopencode2.py", ".oc2.jsonl"

    def reqs(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_high_risk_child_inherits_card_names_it_and_background_wakes(self):
        # 0313-open g7: ADR-uv-list (230e3d150f) — high-risk mode adds no Agent J ask / subagent rules to the v2 session;
        # the child runs under OpenCode's own (inherited) rules: an allowed command runs with no request and no card, the
        # primary agent's native deny still reaches the child, the background child still wakes the main session.
        self.high_risk()
        (self.work / "victim.txt").write_text("keep me")

        async def script(c):
            await c.say("TASK: general :: RUN: truncate -s 0 victim.txt")   # (the stand-in's build agent denies rm itself)
            await c.wait(lambda: "TASK DONE: OUT: " in c.msgs())
            self.main = c.host.agent.sid
            self.assertEqual((self.work / "victim.txt").read_text(), "")
            await c.idle()
            await c.say("TASK: general :: RUN: rm victim.txt")     # the primary agent's deny reaches the child (inherited)
            await c.wait(lambda: "TASK DONE: DENIED" in c.msgs())
            self.assertTrue((self.work / "victim.txt").exists())
            await c.idle()
            await c.say("TASKBG: explore :: RUN: echo bg-ok")      # low risk: answered without a card (P198), on its route
            await c.wait(lambda: any(m.startswith("子 Agent 完成：explore") for m in c.msgs()))
            await c.wait(lambda: "BG DONE: OUT: bg-ok" in c.msgs())
            self.assertEqual(c.host.agent.subagent_state(), {"mode": "on", "names": ["general", "explore"]})
            self.assertEqual(c.asks(), [])
        self.run_chain(script)
        replies = [r["p"] for r in self.reqs() if r["p"].endswith("/reply") and "/permission/" in r["p"]]
        self.assertEqual(replies, [], "no permission request reached Agent J")
        created = [r for r in self.reqs() if r["p"] == "/api/session" and r["m"] == "POST"][-1]["b"]["permissions"]
        self.assertEqual(created, [{"action": "*", "resource": "*", "effect": "allow"},
                                   {"action": "read", "resource": "*.env", "effect": "ask"},
                                   {"action": "shell", "resource": "rm *", "effect": "deny"}])   # OpenCode's own, verbatim
        starts = [x for x in self.st.log_path.read_text().splitlines() if '"agent_start"' in x]
        self.assertEqual(len(starts), 1, "v2: nothing injected, no restart")

    def test_default_mode_routes_a_child_request(self):
        # ADR-0307-offlist (frozen line, 0.30.7): the child's native request in the owner's turn is off the card list →
        # answered at once (allowed, audited, no card) — still on the CHILD's own permission route, never the main one.
        async def script(c):
            await c.say("TASK: general :: RUN: echo kid")     # default mode: no rules of ours; the fake child still asks
            await c.wait(lambda: c.host.questions)
            sign_once(self, c.host, c.s, c.ph)
            await c.wait(lambda: "TASK DONE: OUT: kid" in c.msgs(), 8000)
            self.main = c.host.agent.sid
            self.assertEqual(c.asks(), [])
        os.environ.update(FAKE_OC2_NO_INHERIT="1", FAKE_OC2_GENERAL_RULES='[{"action":"*","resource":"*","effect":"ask"}]')
        try:
            self.run_chain(script)
        finally:
            os.environ.pop("FAKE_OC2_NO_INHERIT", None)
            os.environ.pop("FAKE_OC2_GENERAL_RULES", None)
        replies = [r["p"] for r in self.reqs() if r["p"].endswith("/reply") and "/permission/" in r["p"]]
        self.assertEqual(len(replies), 1, "the child really asked and was answered")
        self.assertFalse([p for p in replies if p.startswith(f"/api/session/{self.main}/")], "answered on the child's route")
        done = [json.loads(x) for x in self.st.log_path.read_text().splitlines() if '"ask_done"' in x]
        self.assertTrue(any(d.get("reason") == "off_list" and d.get("decision") == "allow" and d.get("card") is False
                            and d.get("trust") == "owner" for d in done), done)


if __name__ == "__main__":
    unittest.main()
