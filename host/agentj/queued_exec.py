"""One-shot Linux queue execution. No user program, shell or path is a trampoline.

Only closed system command shapes with no unsealed data sources qualify. The
original review socket supplies 1 + two network-order lengths + task + snapshot
and half-closes its write end. The task goes to stdin, never to an argument.
This file also runs as an isolated, standard-library-only child.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import subprocess
import sys
import time

LIMIT = 256 * 1024
HEX = re.compile("[0-9a-f]{64}")
SCRIPT = str(Path(__file__).resolve())


def identity(pid=None):
    pid = os.getpid() if pid is None else pid
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return [pid, fields[19]]


def supported(cmd):
    return (cmd in (["/usr/bin/sha256sum"], ["/usr/bin/wc", "-c"])
            or len(cmd) == 2 and cmd[0] == "/usr/bin/sleep"
            and bool(re.fullmatch("0|[1-9][0-9]{0,4}", cmd[1])) and int(cmd[1]) <= 86400)


def _image(fd):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o6022
            or not 0 < info.st_size <= 2 ** 20):
        raise ValueError
    raw = os.pread(fd, info.st_size, 0)
    if not raw.startswith(b"\x7fELF") or len(raw) != info.st_size:
        raise ValueError
    return hashlib.sha256(raw).hexdigest()


def _socket(pid, fd):
    info = os.stat(f"/proc/{pid}/fd/{fd}")
    if not stat.S_ISSOCK(info.st_mode):
        raise ValueError
    return info.st_ino


def _runtime():
    """Also invalidate a pending seal on interpreter or controller replacement."""
    info = os.stat(sys.executable)
    digest = hashlib.sha256(str((info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size)).encode())
    for path in (Path(SCRIPT), Path(SCRIPT).with_name("resource_policy.py")):
        with path.open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if not 0 < len(data) <= LIMIT:
            raise ValueError
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def contract(args, command, pid=None):
    task, review = getattr(args, "sealed_task", None), getattr(args, "sealed_review", None)
    if task is review is None:
        return {}
    fd = getattr(args, "review_fd", None)
    if (not sys.platform.startswith("linux") or not supported(command) or type(fd) is not int or fd < 3
            or not HEX.fullmatch(task or "") or not HEX.fullmatch(review or "")):
        raise ValueError
    with open(command[0], "rb") as tool:
        image = _image(tool.fileno())
    return {"sealed": dict(task=task, review=review, image=image, runtime=_runtime(),
                           fd=fd, socket=_socket(pid or os.getpid(), fd))}


def valid(c):
    if "sealed" not in c:
        return True
    seal = c["sealed"]
    return (c.get("review") is True and isinstance(seal, dict)
            and seal.keys() == {"task", "review", "image", "runtime", "fd", "socket"}
            and all(isinstance(seal[k], str) and HEX.fullmatch(seal[k]) for k in ("task", "review", "image", "runtime"))
            and all(type(seal[k]) is int and seal[k] >= 3 for k in ("fd", "socket")))


def registered(c, pid):
    s = c.get("sealed")
    try:
        return valid(c) and (s is None or (s["socket"] == _socket(pid, s["fd"]) and s["runtime"] == _runtime()))
    except (OSError, ValueError):
        return False


# linux/fcntl.h UAPI. Some Linux Python distributions omit the symbolic names.
_ADD_SEALS, _GET_SEALS = 1024 + 9, 1024 + 10
_SEALS = 1 | 2 | 4 | 8  # SEAL | SHRINK | GROW | WRITE


def _blob(fd):
    import fcntl
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= LIMIT
            or fcntl.fcntl(fd, _GET_SEALS) & _SEALS != _SEALS):
        raise ValueError
    return hashlib.sha256(os.pread(fd, info.st_size, 0)).hexdigest()


def _receive(channel, stack, args):
    import fcntl
    end = time.monotonic() + 30

    def read(n):
        data = bytearray()
        while len(data) < n:
            channel.settimeout(max(0, end - time.monotonic()))
            part = channel.recv(n - len(data))
            if not part:
                raise ValueError
            data.extend(part)
        return data

    sizes = struct.unpack("!II", read(8))
    fds = []
    for size, expected in zip(sizes, (args.sealed_task, args.sealed_review)):
        if not 0 < size <= LIMIT:
            raise ValueError
        fd = os.memfd_create("dispatch", os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC)
        stack.callback(os.close, fd)
        if os.write(fd, read(size)) != size:
            raise ValueError
        fcntl.fcntl(fd, _ADD_SEALS, _SEALS)
        if _blob(fd) != expected:
            raise ValueError
        fds.append(fd)
    channel.settimeout(max(0, end - time.monotonic()))
    check = select.poll()
    check.register(channel, select.POLLHUP | select.POLLERR | select.POLLNVAL)
    if channel.recv(1) or check.poll(0):
        raise ValueError
    return fds


def _argv(sock, server, key, fds, cmd):
    return [sys.executable, "-I", "-S", SCRIPT, str(sock), *map(str, server), key, *map(str, fds), "--", *cmd]


def _scoped(pid):
    from .busy_launch import _cgroup
    return (_cgroup(pid) or "").endswith(f"/agentj-work-{pid}.scope")


def verify(req, run, pid, table, sock):
    """Called synchronously on Host. Peer PID/uid come from the kernel."""
    from .busy import items_dir, _safe
    seal = run.ticket.contract.get("sealed")
    try:
        row = table[pid]
        proc = Path(f"/proc/{pid}")
        fds, cmd = req["fds"], req["argv"]
        item = items_dir(Path(sock).parent) / (_safe(req["key"]) + ".json")
        if (not seal or not stat.S_ISREG(item.lstat().st_mode) or not registered(run.ticket.contract, run.pid)
                or not isinstance(req["nonce"], str) or not HEX.fullmatch(req["nonce"])
                or not isinstance(fds, list) or len(fds) != 4 or not all(type(x) is int and x >= 3 for x in fds)
                or len(set(fds)) != 4 or not isinstance(cmd, list) or not supported(cmd)
                or hashlib.sha256(json.dumps(cmd).encode()).hexdigest() != run.ticket.contract["argv"]
                or row[:2] != (run.pid, pid) or identity(pid) != [pid, row[2]]
                or identity(run.pid) != [run.pid, run.start] or not _scoped(pid)
                or not (proc / "exe").samefile(sys.executable)
                or os.readlink(proc / "cwd") != run.ticket.contract["cwd"]):
            return False
        words = _argv(sock, identity(), req["key"], fds, cmd)
        if (proc / "cmdline").read_bytes() != b"\0".join(map(os.fsencode, [*words, ""])):
            return False
        for fd, name in zip(fds, ("task", "review", "image")):
            path = proc / "fd" / str(fd)
            if name == "image":
                if not path.samefile(cmd[0]):
                    return False
            elif os.readlink(path) != "/memfd:dispatch (deleted)":
                return False
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as src:
                if name == "image" and not os.path.samestat(os.fstat(src.fileno()), os.stat(cmd[0])):
                    return False
                if (_image if name == "image" else _blob)(src.fileno()) != seal[name]:
                    return False
        return identity(pid) == [pid, row[2]] and identity(run.pid) == [run.pid, run.start]
    except (KeyError, IndexError, OSError, TypeError, ValueError):
        return False


def launch(root, args, cmd, channel, server, key, stop, path):
    """Return a child only after the authenticated Host decision and exec handshake."""
    from .busy_registration import QueueError
    child = None
    try:
        with contextlib.ExitStack() as stack:
            task, review = _receive(channel, stack, args)
            if stop.is_set() or not path.exists():
                raise ValueError
            image = stack.enter_context(open(cmd[0], "rb"))
            rx, tx = os.pipe()
            stack.callback(os.close, rx)
            fds = [task, review, image.fileno(), tx]
            try:
                argv = _argv(Path(root) / "control.sock", server, key, fds, cmd)
                env = {k: os.environ[k] for k in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR") if k in os.environ}
                child = subprocess.Popen(argv, env=dict(env, AGENTJ_BUSY_KIND=args.kind), pass_fds=fds,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, start_new_session=True)
            finally:
                os.close(tx)
            end = time.monotonic() + 40
            result = b""
            while len(result) <= 1 and time.monotonic() < end and not stop.is_set() and path.exists():
                if not select.select([rx], [], [], .05)[0]:
                    continue
                data = os.read(rx, 2)
                if not data:
                    if result == b"1":
                        return child
                    break
                result += data
    except (OSError, ValueError, TypeError):
        pass
    if child is not None:
        child.kill()
        child.communicate()
    raise QueueError("dispatch_ticket")


def _authorize(sock, server, req):
    end = time.monotonic() + 30
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(30)
        client.connect(sock)
        pid, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid() or identity(pid) != server:
            return False
        client.sendall((json.dumps(req) + "\n").encode())
        buf = bytearray()
        while len(buf) <= 512:
            client.settimeout(max(0, end - time.monotonic()))
            part = client.recv(512)
            if not part:
                return False
            buf.extend(part)
            if b"\n" in buf:
                return bytes(buf) == (json.dumps({"ok": True, "execution": req["nonce"]}) + "\n").encode()
    return False


def _main():
    import runpy
    sock, pid, start, key, task, review, image, tx, sep, *cmd = sys.argv[1:]
    fds = list(map(int, (task, review, image, tx)))
    task, review, image, tx = fds
    if (sep != "--" or not supported(cmd)
            or not os.path.samestat(os.fstat(image), os.stat(cmd[0])) or not stat.S_ISFIFO(os.fstat(tx).st_mode)):
        return 126
    os.set_inheritable(tx, False)
    os.set_inheritable(review, False)
    os.set_inheritable(image, False)
    runpy.run_path(str(Path(SCRIPT).with_name("resource_policy.py")))["prepare_work"](cmd)
    req = dict(cmd="busy_dispatch_execute", key=key, nonce=os.urandom(32).hex(), fds=fds, argv=cmd)
    if not _authorize(sock, [int(pid), start], req):
        return 126
    # Independent open-file description of the *same sealed object*. No pathname input.
    with open(f"/proc/self/fd/{task}", "rb") as src:
        os.dup2(src.fileno(), 0)
    os.close(task)
    os.write(tx, b"1")
    try:
        os.execve(image, cmd, {})
    except OSError:
        os.write(tx, b"0")
        return 126


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (OSError, ValueError, IndexError):
        sys.exit(126)
