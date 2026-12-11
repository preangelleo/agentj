"""R-0102: which live background-board work a planned serve restart would end — the restart gate waits only for that.

Same judgment as the install card (impact → Board.restart_split → busy.survives_restart), run on every live entry before
the phone's display filter, plus fail-closed additions. Linux: serve must be its own systemd unit; work counts when it
descends from serve, sits in serve's control group or in a unit that stops with it (BoundBy / ConsistsOf / RequiredBy /
RequisiteOf / PropagatesStopTo), shares serve's process group, or has a PTY whose master serve holds. macOS: the launchd
job's parent chain and process group (one `ps`). Harness-owned (in-process) entries always count. Any other manager,
anything unreadable → it counts (the old behaviour)."""
from __future__ import annotations
from pathlib import Path

from . import busy, service

PROC = Path('/proc')
STOPS_WITH = ('BoundBy', 'ConsistsOf', 'RequiredBy', 'RequisiteOf', 'PropagatesStopTo')


def interrupted(board) -> int:
    """How many live entries of `board` a serve restart now would end (0 = none; harness entries short-cut the count)."""
    if board is None or not board.has_running_work():
        return 0
    try:
        with board._unlocked():
            native, outside = len(board.mem), [dict(v) for v in board.outside]
    except Exception:  # noqa: BLE001 — a board this cannot read: its work counts
        return 1
    if native or not outside:
        return native
    judge = Judge()
    return sum(1 for v in outside if not judge(v))


def _stat(proc, pid):
    """(pgrp, tty_nr) from /proc/<pid>/stat."""
    s = (proc / str(pid) / 'stat').read_text()
    f = s[s.rindex(')') + 2:].split()
    return int(f[2]), int(f[4])


def _pts(tty_nr):
    major, minor = (tty_nr >> 8) & 0xfff, (tty_nr & 0xff) | ((tty_nr >> 12) & 0xfff00)
    return (major - 136) * 256 + minor if 136 <= major <= 143 else None


class Judge:
    def __init__(self, proc=None):
        self.proc = PROC if proc is None else proc
        self.linux = (self.proc / 'self' / 'stat').exists()
        self._stops = self._parents = self._ptys = False      # False = not read yet

    def __call__(self, it, parents=None) -> bool:
        """True only when `it` is proven to keep running across the restart."""
        if str(it.get('key', '')).startswith('unit:') and it.get('self_reported'):
            it = {**it, 'key': ''}      # review N1: a registration file naming itself `unit:` is judged by its pid
        try:
            return self._linux(it) if self.linux else self._macos(it, parents)
        except Exception:  # noqa: BLE001 — unprovable: it counts
            return False

    def _unit(self):
        unit = service.name() + '.service'
        own = busy._own_cg(self.proc)
        return unit if own and own.rstrip('/').endswith('/' + unit) else None

    def stops(self):
        if self._stops is False:
            self._stops = None
            unit = self._unit()
            if unit:
                r = service._systemctl('show', unit, '--all', *(a for k in STOPS_WITH for a in ('-p', k)), timeout=2)
                rows = dict(ln.split('=', 1) for ln in (r.stdout or '').splitlines() if '=' in ln)
                if r.returncode == 0 and all(k in rows for k in STOPS_WITH[:4]):
                    self._stops = {unit, *(u for k in STOPS_WITH for u in rows.get(k, '').split())}
        return self._stops

    def ptys(self):
        if self._ptys is False:
            held = set()
            for fd in (self.proc / 'self' / 'fdinfo').iterdir():
                with_index = [ln for ln in fd.read_text().splitlines() if ln.startswith('tty-index:')]
                held.update(int(ln.split(':', 1)[1]) for ln in with_index)
            self._ptys = held
        return self._ptys

    def _linux(self, it):
        stops = self.stops()
        if not stops:
            return False
        key = str(it.get('key', ''))
        if key.startswith('unit:'):
            return key[5:] not in stops
        if not busy.survives_restart(it, proc=self.proc):
            return False
        pid = it['pid']
        pgrp, tty_nr = _stat(self.proc, pid)
        if pgrp == _stat(self.proc, 'self')[0]:
            return False
        if tty_nr and (_pts(tty_nr) is None or _pts(tty_nr) in self.ptys()):
            return False
        line = next(ln for ln in (self.proc / str(pid) / 'cgroup').read_text().splitlines() if ln.startswith('0::'))
        return not any(part in stops for part in line[3:].split('/'))

    def _macos(self, it, parents):
        if service.platform() != 'macos':
            return False
        if parents is None and isinstance(it.get('pid'), int):
            if self._parents is False:
                self._parents = busy.ps_parents()
            parents = self._parents
            if parents is None:
                return False
        return busy.survives_restart(it, proc=self.proc, parents=parents)
