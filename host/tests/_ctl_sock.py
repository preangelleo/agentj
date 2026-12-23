"""Bind a fixture server's control.sock; when that fails, say what is there and who holds it.

vr-cloud-zero-card-tail-1223: two journeys failed once with "Address ... is already in use" and left nothing to go on.
The bind itself is unchanged: no retry, no cleanup.
"""
import asyncio
import os
from pathlib import Path
import stat
import subprocess
import sys


def _holders_linux(path, info):
    """pid → command name of every process holding this unix-socket path, or (a plain file) the file itself open."""
    wanted = set()
    for line in Path("/proc/net/unix").read_text().splitlines()[1:]:
        part = line.split(None, 7)
        if len(part) == 8 and part[7] == str(path):
            wanted.add(f"socket:[{part[6]}]")
    out = {}
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                try:
                    hit = os.readlink(fd) in wanted
                    if not hit and info is not None and not stat.S_ISSOCK(info.st_mode):
                        now = fd.stat()
                        hit = (now.st_dev, now.st_ino) == (info.st_dev, info.st_ino)
                except OSError:
                    continue
                if hit:
                    out[int(proc.name)] = (proc / "comm").read_text().strip()
                    break
        except OSError:                     # gone, or another user's
            continue
    return out


def describe(path):
    path = Path(path)
    try:
        info = path.lstat()
    except OSError as exc:
        info, text = None, f"no file now ({type(exc).__name__})"
    else:
        kinds = ((stat.S_ISSOCK, "socket"), (stat.S_ISLNK, "symlink"), (stat.S_ISDIR, "directory"), (stat.S_ISREG, "regular file"))
        kind = next((name for test, name in kinds if test(info.st_mode)), "other")
        text = f"type={kind} inode={info.st_ino} dev={info.st_dev} mode={stat.filemode(info.st_mode)} uid={info.st_uid} mtime={info.st_mtime:.3f}"
    try:
        if sys.platform.startswith("linux"):
            held = ", ".join(f"pid {pid} ({name})" for pid, name in sorted(_holders_linux(path, info).items())) or "none visible"
        else:
            got = subprocess.run(["lsof", "-nP", "--", str(path)], capture_output=True, text=True, timeout=10).stdout.splitlines()[1:]
            held = ", ".join(f"pid {row.split()[1]} ({row.split()[0]})" for row in got) or "none visible"
    except (OSError, IndexError, subprocess.SubprocessError) as exc:
        held = f"unknown ({type(exc).__name__})"
    return f"control.sock bind failed: path={path} {text} holders=[{held}] self=pid {os.getpid()}"


async def bind(handler, path):
    try:
        return await asyncio.start_unix_server(handler, path=str(path))
    except OSError:
        print(describe(path), file=sys.stderr, flush=True)
        raise
