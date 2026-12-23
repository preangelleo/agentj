"""Keep the managed shared Claude terminal outside the replaceable host process.

Only the locally owned terminal uses this helper. The state directory protects
the Unix socket. The helper owns the child and passes a duplicate PTY master to
serve, so reconnecting never entails spawning or signalling a registered PID.
"""
from __future__ import annotations

import array
import asyncio
import contextlib
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentj.shared_hook import peer_pid

SOCKET = "claude-pty.sock"
STOP = b"S" * 20


def address(root):
    root = Path(root)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("shared PTY requires a private state directory")
    return root / SOCKET


def socket_owner(path):
    with contextlib.suppress(OSError):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(.2)
            peer.connect(str(path))
            pid, uid = peer_pid(peer)
            if uid == os.getuid():
                return pid
    return None


def present(root):
    """A helper may be there: False only when nothing listens (no socket, or one left by a helper that is gone)."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(.2)
            peer.connect(str(address(root)))
    except (FileNotFoundError, ConnectionRefusedError):
        return False
    except (OSError, TypeError):
        pass
    return True


def helper_pid(root):
    with contextlib.suppress(OSError, TypeError):
        return socket_owner(address(root))
    return None


class Terminal:
    def __init__(self, pid, connection, helper=None):
        self.pid = pid
        self.helper = helper
        self.connection = connection

    @property
    def returncode(self):
        try:
            return None if self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) else 0
        except BlockingIOError:
            return None
        except OSError:
            return 0

    def close(self):
        self.connection.close()

    def terminate(self):
        self.connection.sendall(b"T")

    def kill(self):
        self.connection.sendall(b"K")

    async def wait(self):
        while self.returncode is None:
            await asyncio.sleep(.05)
        return self.returncode


def process_argv(pid):
    """The exact argument list of a process of this user. ValueError when the system does not give it."""
    if sys.platform == "darwin":
        from agentj import term_mac
        got = term_mac.LIB.args(pid)     # (argv, environment): the environment is dropped here
        argv = got[0] if got else []
        if any("\ufffd" in v for v in argv):
            argv = []
    else:
        argv = [os.fsdecode(v) for v in Path(f"/proc/{int(pid)}/cmdline").read_bytes().removesuffix(b"\0").split(b"\0")]
    if not argv or not argv[0]:
        raise ValueError("process arguments unavailable")
    return argv


def launch_argv(terminal):
    """What the managed Claude was started with, from the helper that started it: a program can rewrite its own argument
    list (Node's process.title does), our helper never does. The open connection proves the helper is still that process."""
    argv = process_argv(terminal.helper)
    at = argv.index("--")                # ValueError when absent
    if Path(argv[at - 1]).name != SOCKET or not argv[at + 1:] or terminal.returncode is not None:
        raise ValueError("managed terminal arguments unavailable")
    return argv[at + 1:]


def connect(root, expected_pid=None, *, expected_helper=None):
    path = address(root)
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(1)
        conn.connect(str(path))
        peer, uid = peer_pid(conn)
        if uid != os.getuid() or (expected_helper is not None and peer != expected_helper):
            raise PermissionError("shared PTY peer identity")
        conn.sendall(f"{expected_pid or 0:020d}".encode())
        fds = array.array("i")
        data, messages, flags, _ = conn.recvmsg(40, socket.CMSG_SPACE(fds.itemsize),
                                                socket.MSG_WAITALL | getattr(socket, "MSG_CMSG_CLOEXEC", 0))
        for level, kind, value in messages:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(value[:len(value) - len(value) % fds.itemsize])
        try:
            if len(fds) != 1 or flags & socket.MSG_CTRUNC or len(data) != 40 or not data.isdigit():
                raise ValueError("shared PTY unavailable")
            pid, helper = int(data[:20]), int(data[20:])
            if expected_helper is not None and helper != expected_helper:
                raise ValueError("shared PTY helper changed")
            from agentj.core.process_evidence import row
            evidence = row(pid)
            if (helper != peer or not evidence or evidence[0] != helper
                    or (expected_pid is not None and pid != expected_pid)):
                raise ValueError("shared PTY process changed")
            os.set_inheritable(fds[0], False)
            conn.setblocking(False)
            return Terminal(pid, conn, helper), fds.pop()
        finally:
            for fd in fds:
                os.close(fd)
    except BaseException:
        conn.close()
        raise


def shutdown(root):
    """Explicit local service stop/uninstall. No registry PID is signalled."""
    with contextlib.suppress(OSError):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(6)
            conn.connect(str(address(root)))
            conn.sendall(STOP)
            conn.recv(1)


async def start(root, argv, *, cwd, env):
    path = address(root)
    # The new helper takes the lock itself. An existing terminal always wins.
    proc = subprocess.Popen(
        [sys.executable, "-I", str(Path(__file__).resolve()), str(path), "--", *argv],
        cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        for _ in range(120):
            if proc.poll() is not None:
                break
            try:
                return await asyncio.to_thread(connect, root, expected_helper=proc.pid)
            except (FileNotFoundError, ConnectionRefusedError, TimeoutError, ValueError):
                await asyncio.sleep(.05)
        raise ValueError("managed shared PTY did not start")
    except BaseException:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
            await asyncio.to_thread(proc.wait)
        raise


def withheld(pid):
    """The kernel refuses to show this live process's environment: serve makes itself non-dumpable (fence.no_dump), so an
    ordinary user's helper can never read its own Host's. Not true for a process that is gone (or a platform without /proc)."""
    try:
        with open(f"/proc/{pid}/environ", "rb"):
            pass
    except PermissionError:
        return True
    except OSError:
        pass
    return False


def run(path, argv):
    import fcntl
    import select
    import signal
    import struct
    import termios
    from agentj import ctl_auth
    from agentj.resource_policy import _work_scope

    path = address(Path(path).parent)
    scope = unit = None
    if sys.platform.startswith("linux"):
        origin = Path("/proc/self/cgroup").read_text().strip().split("/")[-1]
        if origin.endswith(".service"):
            unit = origin
        if _work_scope(detached=True):
            scope = f"agentj-shared-{os.getpid()}.scope"
        elif unit:
            return
    if hasattr(os, "setpriority"):
        with contextlib.suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, 0, max(10, os.getpriority(os.PRIO_PROCESS, 0)))
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            Path("/proc/self/oom_score_adj").write_text("200")
    lock = os.open(path.with_suffix(".lock"), os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with contextlib.ExitStack() as cleanup:
        cleanup.callback(os.close, lock)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        path.unlink(missing_ok=True)
        server = cleanup.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        server.bind(str(path))
        cleanup.callback(path.unlink, missing_ok=True)
        path.chmod(0o600)
        server.listen(4)
        master, slave = os.openpty()
        cleanup.callback(os.close, master)
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
            child = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        finally:
            os.close(slave)
        conn = stop_peer = None

        def stop(signum, frame):
            raise SystemExit(128 + signum)

        signal.signal(signal.SIGTERM, stop)
        try:
            while child.poll() is None:
                readable, _, _ = select.select([server, conn] if conn else [server], [], [], .25)
                if conn in readable:
                    try:
                        data = conn.recv(1)
                    except OSError:
                        data = b""
                    if data == b"T":
                        child.terminate()
                    elif data == b"K":
                        child.kill()
                    elif not data:
                        conn.close()
                        conn = None
                if server in readable:
                    peer, _ = server.accept()
                    try:
                        peer.settimeout(1)
                        pid, uid = peer_pid(peer)
                        if uid != os.getuid() or pid is None:
                            continue
                        requested = peer.recv(20, socket.MSG_WAITALL)
                        if requested == STOP:
                            if ctl_auth.refusal(pid, os.getpid(), {child.pid}, never_paired=bool(unit) or withheld(pid)) is not None:
                                continue
                            stop_peer, peer = peer, None
                            if scope:
                                subprocess.run(["/usr/bin/busctl", "--user", "call", "org.freedesktop.systemd1",
                                                "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager",
                                                "StopUnit", "ss", scope, "replace"],
                                               capture_output=True, timeout=3)
                            break
                        if conn is not None or requested not in (b"0" * 20, f"{child.pid:020d}".encode()):
                            continue
                        if pid != socket_owner(path.parent / "control.sock"):
                            continue
                        if unit:
                            live = subprocess.run(["/usr/bin/systemctl", "--user", "show", "-p", "MainPID",
                                                   "--value", unit], capture_output=True, timeout=2)
                            if live.returncode or live.stdout.strip() != str(pid).encode():
                                continue
                        # The Host can have a nondumpable environment, with or without a unit and after a restart too: that
                        # alone does not refuse the control socket's owner. A readable Agent mark still does.
                        if ctl_auth.refusal(pid, os.getpid(), {child.pid}, never_paired=bool(unit) or withheld(pid)) is not None:
                            continue
                        peer.sendmsg([f"{child.pid:020d}{os.getpid():020d}".encode()],
                                     [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [master]))])
                        conn, peer = peer, None
                    except (OSError, subprocess.SubprocessError):
                        pass
                    finally:
                        if peer is not None:
                            peer.close()
        finally:
            if conn is not None:
                conn.close()
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            if stop_peer is not None:
                stop_peer.close()


if __name__ == "__main__" and sys.argv[2:3] == ["--"]:
    run(sys.argv[1], sys.argv[3:])
