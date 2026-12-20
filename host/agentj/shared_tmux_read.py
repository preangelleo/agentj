"""Read-only, default local tmux surface for a pinned shared Claude session.

Call off the event loop, only while the same registry entry is waiting. Bind the
pane to the live process and screen, never to a caller-provided pane or socket.
No credential, argv, scrollback or environment inspection.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import subprocess

from . import fence
from .core import process_evidence


_FORMAT = "#{pane_id} #{pane_pid} #{pane_tty} #{pane_dead} #{pane_in_mode} #{pane_input_off} #{synchronize-panes}"


def _default_socket():
    return Path("/tmp") / f"tmux-{os.getuid()}" / "default"


def _output(*cmd):
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                       env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, timeout=2, check=True)
    return p.stdout.decode("utf-8")


def _tty(pid):
    fields = _output(fence.exe("ps"), "-ww", "-o", "pgid=", "-o", "tpgid=", "-o", "tty=", "-o", "state=",
                     "-p", str(pid)).split()
    if len(fields) != 4:
        return None
    group, foreground, tty, state = fields
    if group != foreground or group != str(pid) or state[0] in "TXZt":
        return None
    if re.fullmatch(r"(?:pts/[0-9]+|ttys[0-9]+)", tty):
        return "/dev/" + tty
    return None


def _pane(rows, leader, tty):
    matches = [row.split() for row in rows.splitlines() if tty in row.split()]
    if len(matches) == 1:
        pane = matches[0]
        if re.fullmatch(r"%[0-9]+", pane[0]) and pane[1:] == [str(leader), tty, "0", "0", "0", "0"]:
            return pane[0]
    return None


def _target(session):
    if not hasattr(os, "getsid") or not isinstance(session, dict):
        return None
    sock = _default_socket()
    folder, f = sock.parent.lstat(), sock.lstat()
    # tmux creates a 0660 socket inside its private 0700 directory.
    if (not stat.S_ISDIR(folder.st_mode) or not stat.S_ISSOCK(f.st_mode)
            or folder.st_uid != os.getuid() or f.st_uid != os.getuid()
            or folder.st_mode & 0o077 or f.st_mode & 0o007):
        return None
    pid, sid = session.get("pid"), session.get("sessionId")
    if not isinstance(sid, str) or not sid or type(pid) is not int or pid <= 1:
        return None
    birth = process_evidence.row(pid)
    if not process_evidence.start_matches(session.get("procStart"), birth):
        return None
    tty = _tty(pid)
    if not tty:
        return None
    binary = fence.exe("tmux")
    rows = _output(binary, "-S", str(sock), "list-panes", "-a", "-F", _FORMAT)
    # tmux's first process in the pane is the kernel session leader, even
    # when it is the launching shell rather than the foreground process.
    pane = _pane(rows, os.getsid(pid), tty)
    if pane:
        return ("tmux", binary, str(sock), pane, f.st_dev, f.st_ino, pid, birth, tty, sid)
    return None


def read(session):
    """(visible UTF-8 text, opaque comparable route), or None on any uncertainty."""
    try:
        route = _target(session)
        if route:
            _, binary, sock, pane, *_ = route
            text = _output(binary, "-S", sock, "capture-pane", "-p", "-t", pane)
            if text and _target(session) == route:
                return text, route
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def revalidate(session, route, expected_text, live):
    """Require exactly the displayed screen, original process, and a still-live request."""
    return bool(expected_text and live() and read(session) == (expected_text, route) and live())
