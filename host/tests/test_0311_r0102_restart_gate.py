"""R-0102 (paid tickets st_cGnLX, st_3iACt): an independent background job — e.g. `agentj busy run` started over ssh —
outlives a serve restart, yet the restart gate (maintenance_ready → Board.has_running_work) counted it as busy, waited
READY_LIMIT and refused: the upgrade never landed. The install card's impact() already left it out.

Jarvis 12-11: the restart gate counts only work this restart would kill or interrupt — serve's own children and
control group, units that stop with the serve unit, a PTY serve holds, harness (in-process) background work, turns,
cards and signed approvals. A job proven independent no longer blocks; anything unprovable still does.

Isolated fixtures only: a fake /proc tree, a `systemctl` stand-in first on PATH that only answers `show`, patched
`ps` / getpgid for macOS. Nothing reaches the real service manager."""
import _hermetic  # noqa: F401,I001

import asyncio
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from agentj import auto_update, busy, ctl_auth, service, service_recovery
from agentj.state import State

try:
    from agentj import restart_work
except ImportError:          # before the fix: the gate has no notion of independent work
    restart_work = None

SERVE = os.getpid()          # survives_restart's default serve pid
UNIT = 'agentj-r0102'
SERVE_CG = f'/user.slice/user-1000.slice/user@1000.service/app.slice/{UNIT}.service'
SSH_CG = '/user.slice/user-1000.slice/session-7.scope'
FREE_SCOPE_CG = '/user.slice/user-1000.slice/user@1000.service/app.slice/agentj-work-810.scope'
BOUND_SCOPE_CG = '/user.slice/user-1000.slice/user@1000.service/app.slice/agentj-work-820.scope'
PTS_MAJOR = 136

SYSTEMCTL = '''#!/bin/sh
# R-0102 stand-in: records every call; answers only `--user show <unit> ...`; never a real manager.
printf '%s\\n' "$*" >> "$R0102_CALLS"
[ "$1" = "--user" ] || exit 1
case "$2" in
  show) [ -f "$R0102_SHOW" ] && [ "$3" = "$R0102_UNIT" ] || exit 1; cat "$R0102_SHOW" ;;
  --no-block) exit 0 ;;
  *) exit 1 ;;
esac
'''


def tty(index):
    """tty_nr of /dev/pts/<index>."""
    major, minor = PTS_MAJOR + index // 256, index % 256
    return (major << 8) | (minor & 0xff) | ((minor & ~0xff) << 12)


def fake_proc(root, procs, *, own_cg=SERVE_CG, linux=True, serve_ptys=()):
    """procs: pid → (ppid, cgroup, pgrp, session, tty_nr)."""
    root = Path(root)
    for pid, (ppid, cg, pgrp, sid, tty_nr) in procs.items():
        p = root / str(pid)
        p.mkdir(parents=True)
        (p / 'stat').write_text(f'{pid} (job (x)) S {ppid} {pgrp} {sid} {tty_nr} -1 0\n')
        (p / 'cgroup').write_text(f'0::{cg}\n')
    me = root / 'self'
    me.mkdir()
    if linux:
        (me / 'stat').write_text(f'{SERVE} (agentj) S 1 {SERVE} {SERVE} 0 -1 0\n')
        (me / 'cgroup').write_text(f'0::{own_cg}\n')
        (me / 'fdinfo').mkdir()
        for fd, index in enumerate(serve_ptys, 30):
            (me / 'fdinfo' / str(fd)).write_text(f'pos:\t0\nflags:\t02\nmnt_id:\t1\ntty-index:\t{index}\n')
        (me / 'fdinfo' / '0').write_text('pos:\t0\nflags:\t0\nmnt_id:\t1\n')
    return root


def job(key, pid=None, **extra):
    return {'key': key, 'who': None, 'kind': 'temp', 'label': 'nightly export', 'since': 1, **(
        {'pid': pid} if pid is not None else {}), **extra}


def make_host(st):
    return NS(st=st, agent=NS(status='idle'), peers=None, asks={}, questions={}, _open_question=lambda: False,
              elevate=NS(cards={}, out=None, login=None, contacts=None), capabilities=NS(cards={}),
              scheduler=NS(current_id=None, waiting=[], workdir=lambda: None),
              busy=busy.Board(st.root), stopping=asyncio.Event(), turn_lock=asyncio.Lock(),
              term_desk=NS(term=None, opening=None), _agent_pids=set)


class Fixture(unittest.TestCase):
    platform = 'linux'
    linux_proc = True

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='aj-r0102-')))
        self.assertNotEqual(os.path.realpath(os.path.expanduser('~')), _hermetic._REAL_HOME, 'isolated HOME only')
        self.base = base
        bindir = base / 'bin'
        bindir.mkdir()
        ctl = bindir / 'systemctl'
        ctl.write_text(SYSTEMCTL)
        ctl.chmod(ctl.stat().st_mode | stat.S_IXUSR)
        self.calls = base / 'calls'
        self.show = base / 'show'
        self.stops_with()
        self.enterContext(patch.dict(os.environ, {
            'PATH': f'{bindir}{os.pathsep}{os.environ.get("PATH", "")}', 'AGENTJ_SERVICE_NAME': UNIT,
            'R0102_CALLS': str(self.calls), 'R0102_SHOW': str(self.show), 'R0102_UNIT': UNIT + '.service'}))
        self.enterContext(patch.object(service, 'platform', return_value=self.platform))
        self.st = State(base / 'state')
        self.st.root.mkdir(mode=0o700)
        self.host = make_host(self.st)
        self.board = self.host.busy
        self.procs = {
            # ssh login → shell → `agentj busy run` → the job: no serve ancestor, its own session and cgroup
            700: (1, SSH_CG, 700, 700, tty(3)),
            701: (700, SSH_CG, 701, 700, tty(3)),
            702: (701, SSH_CG, 701, 700, tty(3)),
            # the same, after `busy run --kind temp` moved itself into an unbound work scope
            810: (701, FREE_SCOPE_CG, 701, 700, tty(3)),
            # serve's child and grandchild (an Agent's foreground `busy run`)
            600: (SERVE, SERVE_CG, SERVE, SERVE, 0),
            601: (600, SERVE_CG, SERVE, SERVE, 0),
            # double-forked away but still in serve's control group
            650: (1, SERVE_CG, 650, 650, 0),
            # CEO work: reparented, in an agentj-work scope that BindsTo the serve unit
            820: (1, BOUND_SCOPE_CG, 820, 820, 0),
            # reparented, own cgroup, but its terminal is a PTY whose master serve holds
            830: (1, SSH_CG, 830, 830, tty(9)),
            # reparented into serve's process group
            840: (1, SSH_CG, SERVE, 840, 0),
        }
        self.proc = fake_proc(base / 'proc', self.procs, linux=self.linux_proc, serve_ptys=(9,))
        if restart_work is not None:
            self.enterContext(patch.object(restart_work, 'PROC', self.proc))
        self.enterContext(patch.object(busy.Board.restart_split, '__defaults__', (
            lambda v, **kw: busy.survives_restart(v, proc=self.proc, **kw),)))

    def stops_with(self, bound=('agentj-work-820.scope',), part_of=('agentj-p500.service',), required=()):
        self.show.write_text(f'BoundBy={" ".join(bound)}\nConsistsOf={" ".join(part_of)}\n'
                             f'RequiredBy={" ".join(required)}\nRequisiteOf=\nPropagatesStopTo=\n')

    def gate(self, *items, mem=None):
        self.board.outside = [dict(i) for i in items]
        self.board.mem.clear()
        if mem:
            self.board.mem.update(mem)
        return auto_update.maintenance_ready(self.host)

    def manager_calls(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def logged(self):
        try:
            rows = [json.loads(x) for x in self.st.log_path.read_text().splitlines()]
        except FileNotFoundError:
            return []
        return [r for r in rows if r.get('ev') == 'upgrade_gate']


class LinuxSystemd(Fixture):
    def test_independent_busy_run_does_not_block(self):
        self.assertTrue(self.gate(job('run:aaaaaaaaaaaa', 702)), 'ssh `agentj busy run` survives the restart')
        self.assertTrue(self.gate(job('run:bbbbbbbbbbbb', 810)), 'unbound work scope survives the restart')
        self.assertTrue(self.gate(job('unit:agentj-p400.service')), 'a dispatch unit outside the serve unit')
        self.assertTrue(auto_update.install_ready(self.host))
        self.assertEqual(auto_update.impact(self.host), [], 'install card and restart gate agree')
        self.assertTrue(any(c.startswith(f'--user show {UNIT}.service') for c in self.manager_calls()))

    def test_work_this_restart_ends_still_blocks(self):
        for pid, why in ((600, "serve's child"), (601, "serve's grandchild"), (650, "serve's control group"),
                         (820, 'scope bound to the serve unit'), (830, 'PTY held by serve'),
                         (840, "serve's process group")):
            with self.subTest(why):
                self.assertFalse(self.gate(job('run:cccccccccccc', pid)), why)
                self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702), job('run:cccccccccccc', pid)), why)
        self.assertFalse(self.gate(job('unit:agentj-p500.service')), 'PartOf the serve unit')
        self.stops_with(required=('agentj-p400.service',))
        self.assertFalse(self.gate(job('unit:agentj-p400.service')), 'Requires= the serve unit')

    def test_harness_background_turn_and_approvals_still_block(self):
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702), mem={'own:task:1': job('own:task:1')}),
                         'harness background work (Claude Bash / sub-agent) ends with its session')
        self.host.agent.status = 'working'
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), 'a turn in progress')
        self.host.agent.status = 'idle'
        pending = asyncio.get_event_loop_policy().new_event_loop()
        self.addCleanup(pending.close)
        self.host.asks = {'a1': NS(fut=pending.create_future())}
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), 'a signed approval card is waiting')
        self.host.asks = {}
        self.host.elevate.cards = {'s1': {'fut': pending.create_future()}}
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), 'a sudo / secret card is waiting')
        self.host.elevate.cards = {}
        self.host.term_desk.term = object()
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), "the owner's terminal PTY")
        self.host.term_desk.term = None
        self.assertTrue(self.gate(job('run:aaaaaaaaaaaa', 702)))

    def test_unprovable_stays_busy(self):
        for it, why in ((job('run:dddddddddddd'), 'no pid'), (job('run:dddddddddddd', 999), 'no /proc entry'),
                        (job('run:dddddddddddd', 702, ns_other=True), 'another PID namespace'),
                        (job('run:dddddddddddd', '702'), 'pid is not a number')):
            with self.subTest(why):
                self.assertFalse(self.gate(it), why)
        self.show.unlink()
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), 'the manager cannot list what stops with serve')
        self.assertFalse(self.gate(job('unit:agentj-p400.service')))

    def test_self_reported_unit_key_is_not_a_unit(self):
        """Security review N1: a registration file can name itself `unit:…`; only the systemd scan's unit entries skip
        the pid checks. A file entry is judged by its pid like any other — serve's child stays busy."""
        for pid, why in ((600, "serve's child"), (650, "serve's control group"), (840, "serve's process group")):
            with self.subTest(why):
                self.assertFalse(self.gate(job('unit:agentj-p400.service', pid, self_reported=True)), why)
        self.assertFalse(self.gate(job('unit:agentj-p400.service', self_reported=True)), 'no pid: unprovable')
        self.assertTrue(self.gate(job('unit:agentj-p400.service', 702, self_reported=True)), 'an independent pid')
        self.assertTrue(self.gate(job('unit:agentj-p400.service')), 'the scan\'s own unit entry, unchanged')

    def test_serve_not_under_its_systemd_unit_stays_busy(self):
        for own in ('/user.slice/user-1000.slice/session-2.scope', SERVE_CG.replace(UNIT, 'other')):
            with self.subTest(own):
                (self.proc / 'self' / 'cgroup').write_text(f'0::{own}\n')
                self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), 'restart reach unknown: conservative')

    def test_systemd_handoff_restarts_with_only_independent_work(self):
        real = Path
        fake_cg = self.proc / 'self' / 'cgroup'
        def P(*a):
            return real(fake_cg) if a == ('/proc/self/cgroup',) else real(*a)
        with patch.object(service_recovery, 'Path', P), patch.object(ctl_auth, 'refusal', return_value=None):
            self.board.outside = [job('run:cccccccccccc', 600)]
            self.assertFalse(service_recovery.issue_systemd_maintenance(self.host, 42, os.getuid()))
            self.assertNotIn(f'--user --no-block restart {UNIT}.service', self.manager_calls())
            self.assertTrue(any(r.get('status') == 'busy' and r.get('kind') == 'background' for r in self.logged()),
                            self.logged())
            self.board.outside = [job('run:aaaaaaaaaaaa', 702)]
            self.assertTrue(service_recovery.issue_systemd_maintenance(self.host, 42, os.getuid()))
        self.assertIn(f'--user --no-block restart {UNIT}.service', self.manager_calls())
        self.assertTrue(self.host.stopping.is_set())


class GateLog(Fixture):
    """③ a refusal names the busy work: the serve answers the worker's poll and notes the kind (closed words, no text
    the Agent wrote) once per change; the worker's own refusal line follows."""

    def ctl(self):
        def call(st, req, timeout=None, **_):
            self.assertEqual(req, {'cmd': 'upgrade_ready', 'purpose': 'maintenance'})
            return {'ok': True, 'purpose': 'maintenance', 'ready': auto_update.maintenance_ready(self.host, note=True)}
        return call

    def test_refusal_names_the_work(self):
        from agentj import names
        self.board.outside = [job('run:cccccccccccc', 600)]
        self.host.agent.status = 'working'
        with patch.object(names, 'ctl_call', side_effect=self.ctl()), \
                patch.object(service_recovery, 'READY_POLL', 0.001):
            with self.assertRaisesRegex(service.ServiceError, 'maintenance_busy'):
                service_recovery.require_maintenance(self.st, limit=0.05, manager_status=lambda: {'active': 'active'})
            self.host.agent.status = 'idle'
            with self.assertRaisesRegex(service.ServiceError, 'maintenance_busy'):
                service_recovery.require_maintenance(self.st, limit=0.05, manager_status=lambda: {'active': 'active'})
            self.board.outside = [job('run:aaaaaaaaaaaa', 702)]
            self.assertEqual(service_recovery.require_maintenance(
                self.st, limit=0.05, manager_status=lambda: {'active': 'active'}), 'idle')
        rows = [(r.get('status'), r.get('kind'), r.get('reason')) for r in self.logged()]
        self.assertEqual(rows, [('busy', 'turn', None), ('refused', None, 'not_idle'),
                                ('busy', 'background', None), ('refused', None, 'not_idle')], rows)
        busy_rows = [r for r in self.logged() if r.get('status') == 'busy']
        self.assertEqual([r.get('count') for r in busy_rows], [None, 1])
        self.assertFalse(any('nightly export' in json.dumps(r) for r in self.logged()), 'no Agent-written label')


class MacLaunchd(Fixture):
    """launchd stops the serve job's process group; the parent chain comes from one `ps` call."""
    platform = 'macos'
    linux_proc = False

    def setUp(self):
        super().setUp()
        self.parents = {702: 701, 701: 700, 700: 1, 600: SERVE, 601: 600, 650: 1}
        self.pgid = {SERVE: SERVE, 702: 701, 701: 701, 700: 700, 600: SERVE, 601: SERVE, 650: SERVE}
        self.enterContext(patch.object(busy, 'ps_parents', side_effect=lambda *a, **k: self.parents))
        self.enterContext(patch.object(busy.os, 'getpgid', side_effect=lambda p: self.pgid[p]))

    def test_independent_busy_run_does_not_block(self):
        self.assertTrue(self.gate(job('run:aaaaaaaaaaaa', 702)))
        self.assertTrue(self.gate(job('unit:agentj-p400')), 'a separate launchd job')
        self.assertTrue(auto_update.install_ready(self.host))
        self.assertEqual(self.manager_calls(), [], 'no systemctl on macOS')

    def test_serve_job_work_and_unprovable_still_block(self):
        for pid, why in ((600, "serve's child"), (601, "serve's grandchild"), (650, "serve's process group")):
            with self.subTest(why):
                self.assertFalse(self.gate(job('run:cccccccccccc', pid)), why)
        self.parents = None
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)), '`ps` unavailable')

    def test_self_reported_unit_key_is_not_a_unit(self):
        for pid in (600, 601, 650):
            with self.subTest(pid):
                self.assertFalse(self.gate(job('unit:agentj-p400', pid, self_reported=True)))
        self.assertFalse(self.gate(job('unit:agentj-p400', self_reported=True)))
        self.assertTrue(self.gate(job('unit:agentj-p400', 702, self_reported=True)))

    def test_launchd_reload_waits_only_for_interrupted_work(self):
        async def ready():
            return await service_recovery.launchd_claude_readiness(self.host, None, 0, 0)
        self.host.stopped = lambda: False
        self.board.outside = [job('run:cccccccccccc', 600)]
        self.assertFalse(asyncio.run(ready()))
        self.board.outside = [job('run:aaaaaaaaaaaa', 702)]
        self.assertTrue(asyncio.run(ready()))


class OtherManagers(Fixture):
    """Neither a systemd unit nor macOS (Olares supervisor, a foreground serve): unchanged, every job counts."""
    platform = 'other'
    linux_proc = False

    def test_conservative(self):
        self.assertFalse(self.gate(job('run:aaaaaaaaaaaa', 702)))
        self.assertTrue(self.gate())


if __name__ == '__main__':
    unittest.main()
