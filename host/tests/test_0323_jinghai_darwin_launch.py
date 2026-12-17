"""vr-support-jinghai-1216 ③ (st_yuZUcFBj, co-22aee8, 0.31.20 macOS, Claude Code): after a background job the owner
launched, the completion turn's read-only checks kept being held for 「接着做」.

One cause sits under every macOS completion turn: `busy_launch.procs()` read only Linux /proc, so on macOS
`Launch.judge` / `accept_verified` never saw the job process and every owner-launched job stayed foreign — no owner
chain, no continuation grant, no task reads (ADR-#450 never ran on macOS). Fix: Launch alone reads a macOS twin of the
table (XNU proc_bsdinfo via libproc, same-uid processes, start_id = `ps -o lstart` under TZ=UTC as busy_probe.start_id
records). Without cgroups, any orphan launchd adopted since an untrusted turn keeps that turn's taint open (fail toward
foreign). Other procs() callers (caller proofs) are unchanged.

The whole real #450 suite (test_p450_launch_source: owner job known, group / other-session / forged / live-group-process
negatives) runs on the macOS branch, with libproc rows rendered from /proc like test_0311_switch_peer.darwin_rows.
"""
import _hermetic  # noqa: F401,I001
import os
import pathlib
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import busy_launch, busy_probe  # noqa: E402
from agentj.core import process_evidence  # noqa: E402

import test_0311_switch_peer as sp  # noqa: E402
import test_p450_launch_source as p450  # noqa: E402

ADOPTED = set()      # pids the fake kernel reports as adopted by launchd (macOS reparents orphans to pid 1)
FOREIGN = set()      # pids the fake kernel reports under another uid (setuid crontab, root sshd …): absent from the table


def darwin_row(pid):
    row = None if pid in FOREIGN else sp.darwin_rows(pid)
    return (1,) + row[1:] if row and pid in ADOPTED else row


def ended(pid, start=None):
    """busy_probe.ended off /proc: macOS answers from `ps -o stat` and never compares the start."""
    return darwin_row(pid) is None


def start_id(pid):
    row = darwin_row(pid)
    return " ".join(time.strftime(process_evidence._LSTART, time.gmtime(int(row[1]))).split()) if row else None


@unittest.skipUnless(p450.LINUX, "macOS kernel rows are rendered from /proc")
class DarwinLaunchSource(p450.LaunchSourceClaude):

    def setUp(self):
        ADOPTED.clear()
        FOREIGN.clear()
        for p in (mock.patch.object(busy_launch, "sys", NS(platform="darwin")),
                  mock.patch.object(busy_launch, "_darwin_pids", create=True, new=
                                    lambda: [int(d) for d in os.listdir("/proc") if d.isdigit() and int(d) > 1]),
                  mock.patch.object(process_evidence, "darwin_row", darwin_row),
                  mock.patch.object(busy_probe, "start_id", start_id),
                  mock.patch.object(busy_probe, "ended", ended)):
            p.start()
            self.addCleanup(p.stop)
        super().setUp()

    def test_darwin_table_is_the_launch_table(self):
        pid = self.spawn()
        row = busy_launch.launch_table()[pid]
        self.assertEqual(row[:3], (self.harness_proc.pid, os.getsid(pid), start_id(pid)))
        self.assertEqual(busy_launch.procs(), {}, "other procs() callers keep today's macOS answer")

    def test_orphan_adopted_after_a_group_turn_keeps_it_tainted(self):
        # no cgroup on macOS: a group-turn process that left the harness session and was adopted by launchd still counts
        self.away()
        escaped = self.spawner(new_session=True)

        def leave():
            pid = self.spawn(escaped)
            ADOPTED.add(pid)
            return pid
        self.turn(self.group(), launch=leave)
        self.host.busy.refresh_outside(units=False)       # as test_p450 …processes_ended…: a scan after the turn
        time.sleep(p450.STEP)
        key, pid = self.turn(self.owner())
        self.finish(key, pid)
        n = self.host.background_done
        n.collect()
        self.assertIsNot(next(v for v in n.pending.values() if v["task_id"] == key)["foreign"], False)


    def test_parent_under_another_uid_keeps_it_tainted(self):
        # security review F2-2: the walk stops at a live process outside the same-uid table (a setuid parent) → ours
        self.away()
        setuid_parent = self.spawner(new_session=True)
        FOREIGN.add(setuid_parent.pid)
        self.turn(self.group(), launch=lambda: self.spawn(setuid_parent))
        self.host.busy.refresh_outside(units=False)
        time.sleep(p450.STEP)
        key, pid = self.turn(self.owner())
        self.finish(key, pid)
        n = self.host.background_done
        n.collect()
        self.assertIsNot(next(v for v in n.pending.values() if v["task_id"] == key)["foreign"], False)

    def test_incomplete_process_list_never_closes_a_taint(self):
        # security review F2-1: libproc failing or a truncated list must not read as "nothing of that turn is alive"
        launch = busy_launch.Launch(self.st.root)
        launch.turn(False, now=time.time() + 60)       # an episode no live process can postdate: only the list decides
        launch.end(now=time.time() + 61)
        for broken in (OSError("libproc"), ValueError("short")):
            with mock.patch.object(busy_launch, "_darwin_pids", side_effect=broken):
                launch.scan({})
            self.assertIsNone(launch.taint[-1][1], broken)
        launch.scan({})
        self.assertIsNotNone(launch.taint[-1][1], "a complete table still closes it")


if __name__ == "__main__":
    unittest.main()
