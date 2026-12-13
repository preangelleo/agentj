"""R-0099: display-only busy rows for long work a host session left running in the background (nohup claude -p, codex
exec, a script). Lineage is a host-read kernel fact, never a file the Agent writes: the process sits in the session
harness's tree but was adopted (parent not a shell; its process group's leader, the tool shell, is gone), or it left the tree and
carries the harness's inherited CLAUDE_PID. Under MIN_AGE seconds it is not shown. Never authority, a completion or
restart-blocking work: rows are recomputed on every pass and simply vanish when the process ends."""
from __future__ import annotations

import calendar
import contextlib
import os
import re
import subprocess
import time
from pathlib import Path

from . import busy_probe as P

MIN_AGE = 10
MAX_ROWS = 8
SHELLS = {"bash", "sh", "zsh", "dash", "fish", "ksh", "tcsh", "csh"}
INTERP = re.compile(r"python[0-9.]*|node|bun|deno|ruby|perl|bash|sh|zsh|dash")
SCRIPT = re.compile(r"[\w.+-]{1,80}\.(?:sh|bash|zsh|py|js|mjs|cjs|ts|rb|pl)")


def _now():
    return time.time()


def what(argv):
    """Label for work worth a robot: `claude -p`, `codex exec`, or `<interpreter> <script file>`; else None."""
    if not argv:
        return None
    n = Path(argv[0]).name.lstrip("-")
    js = n in ("node", "bun") and len(argv) > 1
    if n == "claude" or js and Path(argv[1]).name == "cli.js" and "claude" in argv[1]:
        return "claude -p" if any(a in ("-p", "--print") for a in argv[1:]) else None
    if n == "codex" or js and Path(argv[1]).name.startswith("codex"):
        return "codex exec" if "exec" in argv[1:4] else None
    if INTERP.fullmatch(n) and not {"-m", "-c", "-e"} & set(argv[1:3]):
        rest = [a for a in argv[1:8] if not a.startswith("-")]
        if rest and SCRIPT.fullmatch(Path(rest[0]).name):
            return f"{n} {Path(rest[0]).name}"
    return None


class _Facts:
    """Per-pass process facts: /proc on Linux, `ps` (C locale, UTC) where there is none."""

    def __init__(self, processes):
        self.rows, self.proc = processes.rows, processes.root
        self.linux = self.proc.exists()
        self._pgid = None
        self.btime = None
        if self.linux:
            with contextlib.suppress(OSError, ValueError, IndexError):
                self.btime = int(next(x for x in (self.proc / "stat").read_text().splitlines()
                                      if x.startswith("btime ")).split()[1])

    def epoch(self, token):
        try:
            if token.isdigit():
                return None if self.btime is None else self.btime + int(token) / os.sysconf("SC_CLK_TCK")
            return calendar.timegm(time.strptime(" ".join(token.split()), "%a %b %d %H:%M:%S %Y"))
        except (ValueError, OSError, AttributeError):
            return None

    def argv(self, pid):
        if self.linux:
            with contextlib.suppress(OSError):
                return [a for a in (self.proc / str(pid) / "cmdline").read_bytes()[:8192].decode("utf-8", "replace").split("\0") if a]
            return []
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            return P._ps("-p", str(pid), "-o", "args=").stdout.split()
        return []

    def name(self, pid):
        if self.linux:
            with contextlib.suppress(OSError):
                return (self.proc / str(pid) / "comm").read_text().strip().lstrip("-")
            return ""
        return Path(self.rows.get(pid, {}).get("exe") or "").name.lstrip("-")

    def pgid(self, pid):
        if self.linux:
            with contextlib.suppress(OSError, ValueError, IndexError):
                return int((self.proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[2])
            return None
        if self._pgid is None:
            self._pgid = {}
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                for line in P._ps("-axo", "pid=,pgid=").stdout.splitlines():
                    p = line.split()
                    if len(p) == 2 and p[0].isdigit() and p[1].isdigit():
                        self._pgid[int(p[0])] = int(p[1])
        return self._pgid.get(pid)

    def marked(self, pid, harness):
        """The process inherited CLAUDE_PID=<harness> (Claude Code sets it for its tool commands). Read, never kept."""
        want = f"CLAUDE_PID={harness}"
        if self.linux:
            with contextlib.suppress(OSError):
                return want.encode() in (self.proc / str(pid) / "environ").read_bytes()[:262144].split(b"\0")
            return False
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            return want in P._ps("-wwEp", str(pid), "-o", "command=").stdout.split()
        return False


def scan(contexts, processes, known=()):
    """contexts: Board.context ({scope: {harness, pid, proc_start}}). known: pids already on the board (not listed twice)."""
    now, f = _now(), _Facts(processes)
    rows = f.rows

    def chain(p):
        out = []
        while p in rows and len(out) < 64:
            out.append(p)
            p = rows[p]["ppid"]
        return out
    known = {p for p in known if isinstance(p, int) and p > 1}
    shadow = set(known)
    for k in known:
        shadow.update(chain(k))                       # a known job's launchers are the same job
    picked = {}
    for scope, c in contexts.items():
        hp = c.get("pid")
        row = rows.get(hp) if isinstance(hp, int) else None
        if row is None or (c.get("proc_start") and row["start"] != c["proc_start"]):
            continue
        h0 = f.epoch(row["start"])
        if h0 is None:
            continue
        for p, r in rows.items():
            if p == hp or p in picked or p in shadow:
                continue
            t = f.epoch(r["start"])
            if t is None or t < h0 or now - t < MIN_AGE:
                continue
            path = chain(p)
            if known & set(path):                     # inside a job already on the board
                continue
            label = what(f.argv(p))
            if not label:
                continue
            if hp in path:            # in the tree: only what a reaper adopted — its group's leader (the tool shell) is gone
                g = f.pgid(p)                 # (Codex starts MCP servers as their own group leaders: alive, not shown)
                if f.name(r["ppid"]) in SHELLS or g is None or g == p or g in rows or g == f.pgid(r["ppid"]):
                    continue
            elif c.get("harness") != "claude" or not f.marked(p, hp):
                continue
            picked[p] = {"key": f"{scope}:auto:{p}", "who": None, "kind": "temp", "label": label, "since": int(t),
                         "pid": p, "proc_start": r["start"], "auto": True,
                         **({"harness": label.split()[0]} if label in ("claude -p", "codex exec") else {})}
    top = [v for p, v in picked.items() if not any(x in picked for x in chain(p)[1:])]
    return sorted(top, key=lambda v: (v["since"], v["pid"]))[:MAX_ROWS]
