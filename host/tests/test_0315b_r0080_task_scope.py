"""R-0080 / R-0083 (paid tickets st_iceLin, st_L59cK, co-22aee8): a host completion turn reads and continues its own
owner-launched job — the job the host recorded at launch (owner chain, pid, unit).

0.33.0 zero-intercept tunnel (chairman 2026-12-21): the continuation scope gate (continuation.restricted / task reads /
held steps) is gone; a harness call in a completion turn is passed on like any other. What stays pinned here: the job's
own reads run without a card, and "stop everything" (estop) still refuses.

Two tiers on the real Host.ask: `HostRead` (no follow-up grant: the notice is a host_read system turn) uses the real
busy-run launch path (judge + accept_verified on a live process); `Grant` (a live follow-up grant, test_0313 fixture)
seeds the same launch record the busy-run registration leaves. Fake HOME / TMPDIR only; systemctl / journalctl / ps are
never executed (only the permission decision is under test).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import busy, busy_launch, continuation, provenance  # noqa: E402
from agentj.compose import Send  # noqa: E402

import test_p450_launch_source as p450  # noqa: E402
import test_0313_systurn_autonomy as autonomy  # noqa: E402

LINUX, STEP = p450.LINUX, p450.STEP

UNIT = "r0080-render.service"


def _start(pid):
    with open("/proc/%d/stat" % pid) as f:
        return f.read().rsplit(")", 1)[1].split()[19]


def _cgroup(pid, root=None):
    return "/user.slice/user-1000.slice/user@1000.service/app.slice/" + _cgroup.unit


_cgroup.unit = UNIT


@unittest.skipUnless(LINUX, "kernel launch evidence is read from /proc")
class HostRead(p450.LaunchSource):
    kind = "claude"

    def setUp(self):
        super().setUp()
        for p in (mock.patch("agentj.continuation.enabled", return_value=False),
                  mock.patch.object(busy_launch, "_cgroup", _cgroup)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, _cgroup, "unit", UNIT)

    pinned = None      # fix1: change the host's pinned record (pid reuse) before the notice is built

    def turn(self, send, launch=None):
        """The owner's turn; `agentj busy run` registers its live pid the way serve._busy_launch_request does."""
        async def go():
            self.host.agent.cur_send = send
            self.host.agent_turn_start(send.text, send)
            await asyncio.sleep(STEP)
            pid = self.spawn()
            key = "run:" + format(pid, "x")
            busy.write_item(self.st.root, busy.item(key, "审阅助理", "ceo", self.label, pid=pid, ns=busy.pidns(),
                                                   report=str(self.report)))
            L = self.host.busy.launch
            table, sids = L.scan(self.host.busy.context)
            found = next(it for it in busy.read_items(self.st.root) if it["key"] == key)
            L.judge(found, self.host.busy.context, table, sids)
            if L.ok(key):
                L.accept_verified(found, table, chain=L.current_chain())
                if self.pinned:
                    L.jobs[key].update(self.pinned())
            self.host.busy.refresh_outside(units=False)
            await asyncio.sleep(STEP)
            self.host.agent.cur_send = None
            self.host.agent_turn_end()
            await asyncio.sleep(0.01)
            return key, pid
        return asyncio.run(go())

    label = "后台渲染"

    def done(self, launcher=None):
        self.away()
        key, pid = self.turn((launcher or self.owner)())
        self.finish(key, pid)
        send = self.completion()
        self.start(send)
        return send, pid

    def start(self, send):
        async def go():
            self.host.agent_turn_start(send.text, send)
        asyncio.run(go())

    def decide(self, cmd):
        return self.ask(cmd, batch=False, _harness_permission=True)["behavior"]

    def reads(self, pid):
        return (f"ps -p {pid}", f"systemctl --user is-active {UNIT}")

    def test_same_task_process_and_unit_reads(self):
        send, pid = self.done()
        self.assertEqual(send.source, provenance.system())
        self.assertIn(f"`ps -p {pid}`", send.text)
        for cmd in self.reads(pid):
            self.assertEqual(self.decide(cmd), "allow", cmd)
        self.assertEqual(self.cards(), [])

    def test_stop_everything_revokes_the_reads(self):
        _, pid = self.done()
        self.assertEqual(self.decide(self.reads(pid)[0]), "allow")
        self.host.estop = {"on": True}
        self.assertEqual(self.decide(self.reads(pid)[0]), "deny")



class Grant(autonomy.OwnerAutomation):
    """A live follow-up grant (the owner's turn launched the job; its notice opens the continuation)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.proc = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.kill)
        self.other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(self.other.wait)
        self.addCleanup(self.other.kill)

    def job(self, key, label=""):
        L = self.host.busy.launch
        L.jobs[key] = {"who": "reviewer", "label": label, "report": "", "chain": L.current_chain(),
                       "pid": self.proc.pid, "proc_start": _start(self.proc.pid), "unit": UNIT}
        self.host.busy.start(key, "reviewer", session="own", label=label)
        return key

    async def granted(self, label=""):
        from test_0311_continuation import SESSION
        self.host.st.set_agent_session(self.agent.kind, SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        key = self.job("run:0123456789ab", label)
        self.end_turn()
        send = self.deliver(key)
        self.assertIsNotNone(continuation.current(self.host))
        return send

    async def test_same_task_reads_and_continues(self):
        send = await self.granted()
        self.assertIn(f"`systemctl --user is-active {UNIT}`", send.text)
        for cmd in (f"ps -p {self.proc.pid}", f"systemctl --user is-active {UNIT}", "python3 -m unittest test_acceptance",
                    "printf ok > render-notes.txt"):
            await self.check(cmd)
        self.assertFalse(self.cards())



def only_own_tests(cls, *bases):
    """Run only the tests this module defines (the fixtures' own tests run in their modules)."""
    for base in bases:
        for name in dir(base):
            if name.startswith("test") and name not in cls.__dict__:
                setattr(cls, name, None)


only_own_tests(HostRead, p450.LaunchSource)
only_own_tests(Grant, autonomy.OwnerAutomation)

if __name__ == "__main__":
    unittest.main()
