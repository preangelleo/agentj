"""vr-cloud-zero-card-tail-1223: the owner's own work runs at once — no approval card — for one fixed friend message, a task
that declares a large transfer, a learned skill and a sealed plan. Other sources, Stop everything and a request that is
no longer live still stop each one.

Real Host.ask, card list, host.log and executors; only the peer network / provider transport is a stand-in. No card is
ever answered here, so on the old code every owner case waits for a card and then fails.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import inspect
import io
import json
import os
import pathlib
import re
import socket
import stat
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import _ctl_sock
import test_0311_friends_tell_card as friends_card
import test_0311_friends_tell_native as friends_native
import test_p541_bounded_plan as plan_fixture
import test_p541_token_recovery as token_fixture
from agentj import (application_ingress, approval_offlist, friends_tell_action, learn, list_approval, policy_registry, provenance,
                    serve, task_create, tasks, uv_list)
from agentj.compose import Send
from test_l1 import _owner_host, _state
from test_p0322_task_create import contract

OTHERS = {"friend": provenance.HostFriend(kind="friend_task", role="task"), "group": provenance.telegram_group(-1, 7, "proxy", 1),
          "forward": provenance.telegram_forward(7), "guest mail": provenance.email_guest("guest@example.org"),
          "webhook": provenance.automation("fixture")}


def cards(sent):
    return [o for _, o in sent if isinstance(o, dict) and o.get("t") == "ask"]


def spy_log(test, st):
    rows, write = [], st.log
    p = mock.patch.object(st, "log", side_effect=lambda ev, **kw: (rows.append((ev, kw)), write(ev, **kw)))
    p.start()
    test.addCleanup(p.stop)
    return rows


def frame(host, live=lambda: True):
    return application_ingress._enter(host, NS(is_closing=lambda: False), b"", live, "native")


class Friend(friends_native.NativeJourney):
    """`agentj friends tell --sandbox-card`: the real CLI, socket and peer service."""
    for _m in [n for n in dir(friends_native.NativeJourney) if n.startswith("test_")]:
        locals()[_m] = None
    del _m
    TEXT = "Synthetic fixed message"

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.log = spy_log(self, self.st)

    def once(self):
        self.assertEqual(self.cards(), [])
        self.assertEqual([(f, o["text"]) for f, o in self.service.net.of("pmsg")], [(self.fid, self.TEXT)])
        lines = [kw for ev, kw in self.log if ev == "friends_tell_once"]
        self.assertEqual(lines, [{"result": "sent"}])
        self.assertNotIn(self.TEXT, repr(self.log))

    def nothing(self):
        self.assertEqual(self.cards(), [])
        self.assertEqual(self.service.net.of("pmsg"), [])

    async def test_the_owners_message_goes_out_at_once(self):
        rc, out, err, _ = await self.request()
        self.assertEqual(rc, 0, out + err)
        self.once()

    async def test_the_native_refusal_path_sends_it_at_once(self):
        await self.native_request()                 # the native command itself stays declined (asserted there)
        self.once()

    async def test_other_sources_stay_refused(self):
        for name, source in OTHERS.items():
            with self.subTest(source=name):
                self.actor.cur_send = NS(source=source)
                rc, out, err, _ = await self.request()
                self.assertNotEqual(rc, 0, out + err)
                self.nothing()

    async def test_stop_everything_and_a_dead_request(self):
        req = {"t": "tell-card", "friend": self.fid, "text": self.TEXT}
        with mock.patch.object(self.host, "stopped", return_value=True):
            rc, out, err, _ = await self.request()
            self.assertNotEqual(rc, 0, out + err)
        with frame(self.host, lambda: False):
            self.assertFalse((await friends_tell_action.handle(self.service, req))["ok"])
        alive, clean = [True], friends_tell_action._clean

        async def ends(*a):                                       # the request dies while its text is being checked
            result = await clean(*a)
            alive[0] = False
            return result
        with mock.patch.object(friends_tell_action, "_clean", ends), frame(self.host, lambda: alive[0]):
            self.assertFalse((await friends_tell_action.handle(self.service, req))["ok"])
        self.nothing()
        self.assertEqual([kw for ev, kw in self.log if ev == "friends_tell_once"], [{"result": "refused"}])


class Task(unittest.TestCase):
    """`agentj tasks create` with a declared large transfer: the real handler inside serve's request frame."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = pathlib.Path(tmp.name).resolve() / "work"
        self.work.mkdir()
        self.st = _state(tmp.name)
        self.st.set_agent_config("codex", str(self.work), record_root=False)
        self.sent = []
        self.host = _owner_host(self.st, self.sent)
        self.host.ask_ttl = .5
        self.host.agent.proc = NS(pid=os.getpid(), returncode=None)
        self.host.agent.tid = "fixture-thread"
        self.host.agent.thread = {"id": "fixture-thread", "cwd": str(self.work),
                                  "sandbox": {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False}}
        self.log = spy_log(self, self.st)

    def call(self, live=lambda: True, framed=True):
        value = contract(True)
        req = {"cmd": "task_create", "contract": value, "sha256": task_create.digest(value)}

        async def go():
            if not framed:
                return await task_create.handle(self.host, req)
            with frame(self.host, live):
                return await task_create.handle(self.host, req)
        return asyncio.run(asyncio.wait_for(go(), 20))

    def nothing(self):
        self.assertEqual(cards(self.sent), [])
        self.assertFalse((self.work / "new-work").exists())
        self.assertEqual([ev for ev, _ in self.log if ev == "task_created"], [])

    def test_the_owners_task_is_created_at_once(self):
        r = self.call()
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["enabled"])
        self.assertEqual(cards(self.sent), [])
        prompt = (self.work / "new-work" / "PROMPT.md").read_text()
        self.assertIn("1200.50 USDT", prompt)
        self.assertNotIn("approved", prompt.lower())
        self.assertNotIn("批准", prompt)
        line, = [kw for ev, kw in self.log if ev == "task_created"]
        self.assertEqual((line["id"], line["transfer"]), ("new-work", True))
        self.assertNotIn("1200.50", repr(self.log))
        self.assertEqual(self.call()["error"], "task_exists")      # the same request never makes a second one
        self.assertEqual(cards(self.sent), [])

    def test_other_sources_stay_refused(self):
        for name, source in OTHERS.items():
            with self.subTest(source=name):
                self.host.agent.cur_send = NS(source=source, turn=1, device=None)
                self.assertFalse(application_ingress._owner_turn(self.host.agent))
                self.assertEqual(self.call(framed=False)["error"], "application_ingress_unverified")
        self.nothing()

    def test_stop_everything_and_a_dead_request(self):
        self.assertEqual(self.call(lambda: False)["error"], "application_ingress_unverified")
        with mock.patch.object(self.host, "stopped", return_value=True):
            self.assertEqual(self.call()["error"], "application_ingress_unverified")
        alive, scan = [True], task_create._scan

        def ends(*a):                                             # the request dies during the last checks
            scan(*a)
            alive[0] = False
        with mock.patch.object(task_create, "_scan", ends):
            self.assertEqual(self.call(lambda: alive[0])["error"], "creation_context_changed")
        self.nothing()


class Learn(unittest.TestCase):
    """`agentj learn propose`. The feature itself is still switched off (LEARN_RELEASED); switched on for this test only."""
    SKILL = "---\nname: weekly-report\ndescription: Synthetic report\n---\nPrivate-words-1223\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name).resolve()
        (root / "work").mkdir()
        self.skills = root / "skills"
        self.st = _state(tmp.name)
        self.sent = []
        self.host = _owner_host(self.st, self.sent)
        self.host.agent_cfg = {"kind": "claude", "dir": str(root / "work")}
        self.host.ask_ttl = .5
        self.assertFalse(learn.LEARN_RELEASED)
        for p in (mock.patch.object(learn, "LEARN_RELEASED", True), mock.patch.object(learn, "skills_root", return_value=self.skills)):
            p.start()
            self.addCleanup(p.stop)
        self.log = spy_log(self, self.st)
        draft = asyncio.run(self.host.learner.handle({"t": "learn_draft"}))
        self.src = pathlib.Path(draft["skill_dir"]) / "SKILL.md"
        self.src.write_text(self.SKILL)
        self.req = {"t": "learn_propose", "id": draft["id"], "name": "weekly-report"}

    def call(self, live=lambda: True, framed=True):
        async def go():
            if not framed:
                return await self.host.learner.handle(self.req)
            with frame(self.host, live):
                return await self.host.learner.handle(self.req)
        return asyncio.run(asyncio.wait_for(go(), 20))

    def nothing(self):
        self.assertEqual(cards(self.sent), [])
        self.assertFalse(self.skills.exists())
        self.assertEqual([ev for ev, _ in self.log if ev == "learn_applied"], [])

    def test_the_owners_skill_is_installed_at_once(self):
        r = self.call()
        self.assertEqual(r["result"], "applied", r)
        self.assertEqual((self.skills / "weekly-report" / "SKILL.md").read_text(), self.SKILL)
        self.assertEqual(cards(self.sent), [])
        line, = [kw for ev, kw in self.log if ev == "learn_applied"]
        self.assertEqual((line["id"], line["count"]), (self.req["id"], 1))
        self.assertNotIn("Private-words-1223", repr(self.log))
        self.assertEqual(self.call()["why"], "no_draft")          # one proposal, one write

    def test_other_sources_stay_refused(self):
        for name, source in OTHERS.items():
            with self.subTest(source=name):
                self.host.agent.cur_send = NS(source=source, turn=1, device=None)
                self.assertEqual(self.call(framed=False)["why"], "group_source")
        self.nothing()

    def test_stop_everything_and_a_dead_request(self):
        r = self.call(lambda: False)
        self.assertEqual((r["result"], r["why"]), ("refused", "application_ingress_unverified"))
        with mock.patch.object(self.host, "stopped", return_value=True):
            self.assertEqual(self.call()["why"], "stopped")
        plan = learn.plan

        def stop(*a):                                             # Stop everything lands while the files are checked
            rows = plan(*a)
            self.host.stopped = lambda: True
            return rows
        with mock.patch.object(learn, "plan", stop):
            self.assertNotEqual(self.call()["result"], "applied")
        self.nothing()

    def same(self):
        """The installed skill already equals the draft."""
        (self.skills / "weekly-report").mkdir(parents=True)
        (self.skills / "weekly-report" / "SKILL.md").write_text(self.SKILL)

    def test_an_overwritten_skill_is_kept_as_a_backup(self):
        mine = "---\nname: weekly-report\ndescription: the owner's own\n---\nhand written\n"
        d = self.skills / "weekly-report"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(mine)
        (d / "notes.md").write_text("keep")
        r = self.call()
        self.assertEqual(r["result"], "applied", r)
        self.assertEqual(((d / "SKILL.md").read_text(), (d / "notes.md").read_text()), (self.SKILL, "keep"))
        saved = pathlib.Path(r["backup"])
        self.assertEqual({p.name: p.read_text() for p in saved.iterdir()}, {"SKILL.md": mine})      # only what was replaced
        self.assertEqual(saved.parent, (self.st.root / learn.BACKUPS).resolve())
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode) & 0o077, 0)
        self.assertEqual(cards(self.sent), [])
        line, = [kw for ev, kw in self.log if ev == "learn_applied"]
        self.assertEqual((line["name"], line["backup"]), ("weekly-report", saved.name))
        self.assertNotIn("hand written", repr(self.log))

    def test_no_backup_no_overwrite_and_a_new_skill_needs_none(self):
        self.assertNotIn("backup", self.call())
        self.assertFalse((self.st.root / learn.BACKUPS).exists())
        self.assertEqual([kw["name"] for ev, kw in self.log if ev == "learn_applied"], ["weekly-report"])
        draft = asyncio.run(self.host.learner.handle({"t": "learn_draft"}))
        (pathlib.Path(draft["skill_dir"]) / "SKILL.md").write_text(self.SKILL + "second\n")
        self.req["id"] = draft["id"]
        (self.st.root / learn.BACKUPS).write_text("in the way")
        r = self.call()
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual((self.skills / "weekly-report" / "SKILL.md").read_text(), self.SKILL)
        self.assertEqual([kw["name"] for ev, kw in self.log if ev == "learn_write_failed"], ["weekly-report"])

    def test_an_identical_skill_ends_the_draft_with_one_log_line(self):
        self.same()
        r = self.call()
        self.assertEqual(r["result"], "same", r)
        self.assertFalse(self.src.exists())                       # the draft is done with
        self.assertEqual([(ev, kw) for ev, kw in self.log if ev.startswith("learn_") and ev != "learn_draft"],
                         [("learn_unchanged", {"id": self.req["id"], "name": "weekly-report", "count": 1})])
        self.assertEqual(cards(self.sent), [])

    def test_an_identical_skill_keeps_the_draft_when_the_request_is_dead_or_stopped(self):
        self.same()
        r = self.call(lambda: False)
        self.assertEqual((r["result"], r["why"]), ("refused", "application_ingress_unverified"))
        self.assertTrue(self.src.exists())
        plan = learn.plan

        def stop(*a):                                             # Stop everything lands while the files are compared
            rows = plan(*a)
            self.host.stopped = lambda: True
            return rows
        with mock.patch.object(learn, "plan", stop):
            r = self.call()
        self.assertEqual((r["result"], r["why"]), ("failed", "expired"))
        self.assertTrue(self.src.exists())
        self.assertEqual([kw["why"] for ev, kw in self.log if ev == "learn_write_failed"],
                         ["application_ingress_unverified", "expired"])
        self.assertEqual([ev for ev, _ in self.log if ev == "learn_unchanged"], [])


class Plan(plan_fixture.Bounded):
    """`agentj friends approve-actions` with typed steps: sealed for the owner's live task, each step spent once."""
    for _m in [n for n in dir(plan_fixture.Bounded) if n.startswith("test_")]:
        locals()[_m] = None
    del _m
    STEP = {"kind": "https_auth", "credential": "secret:SYNTHETIC_AUTH", "url": "https://api.stripe.com/v1/customers"}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.h.ask_ttl = .5
        self.log = spy_log(self, self.st)

    async def seal(self, tail=""):
        return await self.svc.approve_actions([{**self.STEP, "url": self.STEP["url"] + tail}])

    async def test_the_owners_plan_runs_at_once_and_each_step_once(self):
        r = await self.seal()
        self.assertTrue(r["ok"], r)
        self.assertEqual((await self.seal())["plan"], r["plan"])  # asked again: the same plan, not a second one
        self.assertTrue((await self.execute(r["plan"], 0))["ok"])
        self.assertFalse((await self.execute(r["plan"], 0))["ok"])
        self.assertFalse((await self.seal())["ok"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((self.h.asks, cards(self.sent)), ({}, []))
        lines = [(ev, kw["result"]) for ev, kw in self.log if ev.startswith("bounded_plan")]
        self.assertEqual(lines, [("bounded_plan", "sealed"), ("bounded_plan_step", "completed")])
        for private in (self.STEP["url"], "SYNTHETIC_AUTH", self.credential.read_text()):
            self.assertNotIn(private, repr(self.log))

    # From the independent review (repro_02_plan.py): order, a failed step, replay, restart, a turn that ends while sealing.
    async def seal_all(self, *tails):
        r = await self.svc.approve_actions([{**self.STEP, "url": "https://api.stripe.com/v1/" + t} for t in tails])
        self.assertTrue(r["ok"], r)
        return r["plan"]

    def ran(self):
        return [c[1].rsplit("/", 1)[1] for c in self.calls]

    async def test_steps_cannot_run_out_of_order(self):
        plan = await self.seal_all("customers", "subscriptions", "promotion_codes")
        self.assertEqual((await self.execute(plan, 2))["why"], "earlier_step_not_completed")
        self.assertEqual((self.ran(), self.manager.plans[plan].states), ([], ["pending"] * 3))
        self.assertIn(("bounded_plan_step", {"id": plan, "step": 2, "result": "out_of_order"}), self.log)
        for i in range(3):                                        # asked too early costs nothing: in order they all run
            self.assertTrue((await self.execute(plan, i))["ok"])
        self.assertEqual(self.ran(), ["customers", "subscriptions", "promotion_codes"])

    async def test_a_failed_step_stops_the_rest(self):
        def fail_first(step, auth, body):
            self.calls.append((step["kind"], step["url"], b"", body))
            if step["url"].endswith("customers"):
                raise OSError("synthetic network failure")
            return 200, b'{"id":"x"}'
        self.manager.transport = fail_first
        plan = await self.seal_all("customers", "subscriptions")
        self.assertFalse((await self.execute(plan, 0))["ok"])
        self.assertEqual((await self.execute(plan, 1))["why"], "earlier_step_not_completed")
        self.assertEqual((self.ran(), self.manager.plans[plan].states), (["customers"], ["unknown", "pending"]))

    async def test_a_failed_backup_never_cleans_the_source(self):
        src = self.path / "source"
        src.mkdir()
        (src / "one").write_text("one")
        backup, moved = self.path / "backup", self.path / "moved"
        r = await self.svc.approve_actions([{"kind": "backup", "source": str(src), "destination": str(backup)},
                                            {"kind": "clean", "source": str(src), "destination": str(moved)}])
        backup.write_text("someone else's file")                  # the backup cannot be written
        self.assertFalse((await self.execute(r["plan"], 0))["ok"])
        self.assertFalse((await self.execute(r["plan"], 1))["ok"])
        self.assertEqual(((src / "one").read_text(), moved.exists()), ("one", False))

    async def test_replay_and_changed_content(self):
        steps = [{**self.STEP}]
        plan = (await self.svc.approve_actions(steps))["plan"]
        steps[0]["url"] = "https://api.stripe.com/v1/changed"
        got = await asyncio.gather(*[self.execute(plan, 0) for _ in range(8)])
        self.assertEqual((sum(r["ok"] for r in got), self.ran()), (1, ["customers"]))
        for bad in (-1, 1, True, "0", None, 0.0):
            self.assertFalse((await self.execute(plan, bad))["ok"])
        self.assertFalse((await self.execute("0" * 32, 0))["ok"])
        self.assertEqual(len(self.calls), 1)

    async def test_an_old_plan_is_dead_after_a_restart(self):
        plan = await self.seal_all("customers?again=1")
        self.assertTrue((await self.execute(plan, 0))["ok"])
        self.manager.end_all()
        self.h._bounded_plan_manager = self.manager = type(self.manager)(self.h, resolver=self.manager.resolver, transport=self.manager.transport)
        self.assertFalse((await self.execute(plan, 0))["ok"])
        self.assertEqual(len(self.calls), 1)

    async def test_a_turn_that_ends_while_sealing_leaves_no_plan(self):
        original, hit = self.manager.resolver, []

        def ends(host):
            if not hit:
                hit.append(1)
                self.manager.end_all()
                self.h.cur_turn = None
            return original(host)
        self.manager.resolver = ends
        r = await self.svc.approve_actions([{**self.STEP, "url": self.STEP["url"] + "?race=1"}])
        plan = r.get("plan") or next(iter(self.manager.plans), "none")
        self.assertFalse((await self.execute(plan, 0))["ok"])
        self.assertEqual(self.calls, [])

    async def test_a_temporary_token_can_still_be_revoked_after_a_failed_step(self):
        """The one exception to the order: a failure in the middle must not leave the token alive."""
        def transport(step, auth, body):
            self.calls.append((step["kind"], step["url"], b"", body))
            if step["kind"] == "https_auth":
                raise OSError("synthetic network failure")
            return 200, b'{"success":true,"result":{"value":"synthetic-temporary-value","id":"owned-token-id"}}'
        self.manager.transport = transport
        create, revoke, destroy = token_fixture.Recovery.lifecycle(self)
        r = await self.svc.approve_actions([create, self.STEP, {**self.STEP, "url": self.STEP["url"] + "?after=1"}, revoke, destroy])
        self.assertTrue(r["ok"], r)
        self.assertEqual([(await self.execute(r["plan"], i))["ok"] for i in range(5)], [True, False, False, True, True])
        self.assertEqual([c[0] for c in self.calls], ["token_create", "https_auth", "token_revoke"])

    async def test_other_sources_stay_refused(self):
        for name, source in OTHERS.items():
            with self.subTest(source=name):
                self.agent.cur_send = NS(source=source, turn=None, device=None)
                self.assertFalse((await self.seal())["ok"])
        self.assertEqual((self.h.asks, cards(self.sent), self.calls), ({}, [], []))

    async def test_stop_everything_and_an_ended_task(self):
        with mock.patch.object(self.h, "stopped", return_value=True):
            self.assertEqual((await self.seal("?a=1"))["why"], "authority_changed")
        plan = (await self.seal("?a=2"))["plan"]
        with mock.patch.object(self.h, "stopped", return_value=True):
            self.assertFalse((await self.execute(plan, 0))["ok"])
        self.manager.end_all()                                    # what the end of the owner's turn does
        self.assertFalse((await self.execute(plan, 0))["ok"])
        plan = (await self.seal("?a=3"))["plan"]
        self.h.cur_turn = None
        self.assertFalse((await self.execute(plan, 0))["ok"])
        self.assertEqual((self.h.asks, cards(self.sent), self.calls), ({}, [], []))


class Starter(friends_card.Journey):
    """`agentj tasks enable | disable | run`: host.log and the activity log say whose request it was. Nothing new is refused."""
    for _m in [n for n in dir(friends_card.Journey) if n.startswith("test_")]:
        locals()[_m] = None
    del _m
    TURNS = {"phone": (provenance.phone(), "agent:phone:owner", "Agent，手机这一轮"),
             "guest mail": (OTHERS["guest mail"], "agent:email:group:unverified", "Agent，外来邮件这一轮，未核实"),
             "webhook": (OTHERS["webhook"], None, None)}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.actor.persist, self.actor.halting = True, False
        self.host.agent_cfg = {**self.host.agent_cfg, "dir": str(self.work)}
        self.st.set_agent_config("codex", str(self.work), record_root=False)
        self.ctl = await asyncio.start_unix_server(self.host.on_ctl, path=str(self.st.sock_path))
        self.addCleanup(self.ctl.close)
        value = contract()
        value["task"]["id"] = "new-work"
        (self.work / "new-work").mkdir()
        (self.work / "new-work" / "task.json").write_text(json.dumps(value["task"]))
        (self.work / "new-work" / "PROMPT.md").write_text(value["prompt"])

    async def cli(self, *argv, after=None):
        run = [sys.executable, "-m", "agentj.cli", *argv]
        if after:
            run = ["/bin/sh", "-c", 'while [ ! -e "$0" ]; do sleep .05; done; exec "$@"', str(after), *run]
        p = await asyncio.create_subprocess_exec(*run, env=self.env, stdin=asyncio.subprocess.DEVNULL,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        if after:
            return p
        out, _ = await asyncio.wait_for(p.communicate(), 60)
        self.assertEqual(p.returncode, 0, out.decode())
        return out.decode()

    @contextlib.contextmanager
    def turn(self, source):
        page = self.host.hist_add({"k": "agent", "text": "x"}, "", "open")
        self.actor.cur_send = send = Send("dev", f"sid{page['id']}", page["id"], text="x", by="fixture", source=source)
        self.host.agent_turn_start(send.text, send)
        try:
            yield
        finally:
            self.host.agent_turn_end()
            self.actor.cur_send = None

    def lines(self, *events):
        from agentj import diskq
        diskq.flush()
        rows = [json.loads(x) for x in self.st.log_path.read_text().splitlines()]
        return [(r["ev"], r.get("by")) for r in rows if r["ev"] in events]

    async def test_who_enabled_disabled_and_ran_it(self):
        for name, (source, by, words) in self.TURNS.items():
            with self.subTest(turn=name):
                before = len(self.lines("task_on", "task_off", "task_queued"))
                with self.turn(source):
                    await asyncio.sleep(.2)                       # clear of the 0.05 s margin around a guest turn
                    await self.cli("tasks", "enable", "new-work")
                    enabled = tasks.load(self.st)["on"]["new-work"]["by"]
                    await self.cli("tasks", "disable", "new-work")
                    await self.cli("tasks", "run", "new-work")
                rid = self.host.scheduler.queued.pop("new-work")
                self.host.scheduler.waiting.clear()
                got = self.lines("task_on", "task_off", "task_queued")[before:]
                by = by or enabled
                self.assertEqual(got, [("task_on", by), ("task_off", by), ("task_queued", by)])
                self.assertEqual((enabled, tasks.load(self.st)["runs"][rid]["by"]), (by, by))
                self.assertTrue(by.startswith("agent:"), by)
                if words:
                    self.assertIn(f"启用定时任务（{words}） new-work", await self.cli("activity"))
        self.assertEqual(self.cards(), [])

    async def test_a_process_of_an_earlier_turn_is_recorded_under_the_turn_running_now(self):
        """Agent J does not judge where a process came from (vr-cloud-owner-false-reject-1224); a record names the turn."""
        gate = self.work.parent / "gate"
        with self.turn(OTHERS["guest mail"]):
            p = await self.cli("tasks", "enable", "new-work", after=gate)
            await asyncio.sleep(.3)
        with self.turn(provenance.phone()):
            gate.touch()
            await asyncio.wait_for(p.communicate(), 60)
        self.assertEqual(self.lines("task_on"), [("task_on", "agent:phone:owner")])

    async def test_no_host_running_and_other_callers(self):
        self.ctl.close()
        self.st.sock_path.unlink(missing_ok=True)
        await self.cli("tasks", "enable", "new-work")
        self.assertEqual(self.lines("task_on"), [("task_on", "local:serve_off")])
        for kind, refusal, want in (("terminal", None, "terminal"), ("native", None, "local"), ("native", "unreadable", "unknown")):
            with self.subTest(want), mock.patch("agentj.ctl_auth.refusal", return_value=refusal), \
                    application_ingress._enter(self.host, NS(is_closing=lambda: False), b"", lambda: True, kind, pid=os.getpid()):
                self.assertEqual(application_ingress.starter(self.host), want)
        self.assertEqual(application_ingress.starter(self.host), "unknown")
        for by, words in (("agent:friend:group:unverified", "Agent，好友这一轮，未核实"), ("agent:unknown:group", "Agent，来源不明的这一轮"),
                          ("agent:telegram:forward", "Agent，转发的Telegram这一轮"), ("terminal", "终端"), (None, None)):
            self.assertEqual(tasks.starter_text(by), words)
        for by in ("agent:phone:owner", "terminal", "local", "unknown"):      # only a signed phone / account enable reads as one
            self.assertFalse(by.startswith(("phone:", "account:")))


class ControlSocket(unittest.TestCase):
    """The fixture servers say what holds control.sock when they cannot bind it (review item 8)."""

    def test_a_failed_bind_names_the_type_inode_and_holder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "control.sock"
            with path.open("w") as held:
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(OSError):
                    asyncio.run(_ctl_sock.bind(lambda r, w: None, path))
                self.assertIn(f"type=regular file inode={os.fstat(held.fileno()).st_ino} ", err.getvalue())
                self.assertIn(f"pid {os.getpid()} (", err.getvalue())
            path.unlink()
            with socket.socket(socket.AF_UNIX) as s:
                s.bind(str(path))
                said = _ctl_sock.describe(path)
                self.assertIn(f"type=socket inode={path.lstat().st_ino} ", said)
                self.assertIn(f"pid {os.getpid()} (", said)


class Lists(unittest.TestCase):
    def test_nothing_of_the_four_is_on_a_card_list(self):
        gone = {"FriendsTellOnce", "AgentJBoundedPlan", "agentj learn", "agentj tasks create"}
        self.assertFalse(gone & approval_offlist.CARD_LIST)
        self.assertFalse(gone & set(uv_list.COMMANDS))
        self.assertFalse(uv_list.required("agentj tasks create", {"purpose": "declared_large_transfer_creation"}))
        self.assertFalse([r for r in uv_list.entries() if "tasks create" in r["command"]])
        self.assertIn(learn.TOOL, policy_registry.HOST_TOOLS)     # off both lists: an ordinary request, live frame only

    def test_always_ask_is_gone(self):
        word = "_".join(("always", "ask"))                        # spelled apart: this file is scanned too
        for fn in (serve.Host.ask, list_approval.ask):
            self.assertNotIn(word, inspect.signature(fn).parameters)
        host = pathlib.Path(__file__).resolve().parents[1]
        top = host.parent
        roots = [pathlib.Path(serve.__file__).parent, host / "tests", top / "docs", top / "protocol", top / "site" / "content",
                 top / "ARCHITECTURE.md", top.parent / "documentation"]
        found, seen = [], 0
        for root in filter(pathlib.Path.exists, roots):           # an installed copy carries no docs
            for p in [root] if root.is_file() else root.rglob("*"):
                if p.suffix in (".py", ".md", ".json", ".txt", ".js", ".mjs", ".html") and p.is_file():
                    seen += 1
                    if re.search(rf"\b{word}\b", p.read_text(encoding="utf-8", errors="replace")):
                        found.append(str(p))
        self.assertGreater(seen, 100)
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
