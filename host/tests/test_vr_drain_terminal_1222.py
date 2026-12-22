"""vr-cloud-drain-terminal-1222: one read without data must not end the managed terminal's screen for good.

Real PTYs and a real event loop; the last class adds the real PTY helper around a stand-in Claude."""
import _hermetic  # noqa: F401,I001
import asyncio
import errno
import fcntl
import os
import pty
import signal
import struct
import sys
import termios
import time
import tty
import unittest
from unittest.mock import AsyncMock, Mock, patch

from _pty_host import as_host
from agentj import shared
import test_vr_restart_attach_1222 as ra

SID = ra.SID
EMPTY = {"eagain": BlockingIOError(errno.EAGAIN, "again"), "eintr": InterruptedError(errno.EINTR, "interrupted"),
         "empty": b"", "hangup": OSError(errno.EIO, "I/O error")}


class Reads:
    """os.read of one descriptor answers from `script` first; every other read is the real one."""

    def __init__(self, fd, script=()):
        self.fd, self.script, self.count, self.real = fd, list(script), 0, os.read

    def __call__(self, fd, n):
        if fd != self.fd:
            return self.real(fd, n)
        self.count += 1
        if self.script:
            r = self.script.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        return self.real(fd, n)


@unittest.skipUnless(os.name == "posix", "requires PTYs")
class Drain(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        host = Mock()
        host.lang = "en"
        host.st.agent_session.return_value = None
        host.question = AsyncMock(return_value=("timeout", None))
        self.host = host
        self.a = shared.SharedClaudeAgent(host, {"kind": "claude", "dir": "/nonexistent", "session_mode": "shared"})
        self.a.loop = asyncio.get_running_loop()
        self.a.native = Mock(pid=123, returncode=None)
        master, self.slave = pty.openpty()
        self.name = os.ttyname(self.slave)
        tty.setraw(self.slave)
        self.a._watch_terminal(master)
        self.addCleanup(self.close)

    def close(self):
        self.a._close_terminal()
        self.close_slave()

    def close_slave(self):
        if self.slave is not None:
            os.close(self.slave)
            self.slave = None

    def text(self):
        return self.a.menu_desk.surface.text()

    async def shows(self, word, seconds=10):
        os.write(self.slave, word.encode() + b"\r\n")
        self.assertTrue(await ra.until(lambda: word in self.text(), seconds), f"{word!r} never reached the screen")

    def closed(self):
        return [c.kwargs for c in self.host.st.log.call_args_list if c.args == ("shared_terminal_closed",)]

    def watched(self):
        """The loop still reads this terminal, or will look again by itself."""
        try:
            self.a.loop._selector.get_key(self.a.master)
            return True
        except (KeyError, ValueError):
            return self.a._drain_timer is not None

    async def test_real_empty_reads_in_a_row_then_later_output(self):
        await self.shows("BEFORE")
        for _ in range(5):
            self.a._drain_terminal()            # nothing written: the kernel's own EAGAIN
        await self.shows("AFTER")
        self.assertEqual(self.closed(), [])

    async def test_every_kind_of_empty_read_is_waited_out(self):
        for kind, result in EMPTY.items():
            with self.subTest(kind=kind):
                reads = Reads(self.a.master, [result] * 4)
                with patch.object(shared.os, "read", reads):
                    await self.shows(f"AFTER-{kind}")
                    self.assertEqual(reads.script, [])
                self.assertEqual(self.closed(), [])
                await self.shows(f"AGAIN-{kind}")

    async def test_other_end_closed_for_a_moment_and_opened_again(self):
        await self.shows("BEFORE")
        self.close_slave()                      # the kernel's own EIO: no process holds the terminal
        await asyncio.sleep(.4)
        self.assertEqual(self.closed(), [])
        self.slave = os.open(self.name, os.O_RDWR | os.O_NOCTTY)
        await self.shows("AFTER")
        self.assertEqual(self.closed(), [])
        self.assertIsNone(self.a._hangup_at)

    async def test_a_silent_reopening_ends_the_hangup(self):
        with patch.object(shared, "TERMINAL_PAUSE_MAX", .1):
            self.close_slave()
            await asyncio.sleep(.4)
            first = self.a._hangup_at
            self.assertIsNotNone(first)
            self.slave = os.open(self.name, os.O_RDWR | os.O_NOCTTY)
            await asyncio.sleep(.6)
            self.assertFalse(self.a._hung_up())
            self.close_slave()                  # a new hangup, counted from now
            self.assertTrue(await ra.until(lambda: self.a._hangup_at not in (None, first)))
        self.assertEqual(self.closed(), [])

    async def test_resize_ends_nothing(self):
        for rows in (39, 40, 24, 40):
            fcntl.ioctl(self.a.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, 120, 0, 0))
            self.a._drain_terminal()
        await self.shows("AFTER")

    async def test_waiting_does_not_spin(self):
        # `empty` / `hangup`: the other end is really closed, so the descriptor stays readable; `eagain`: unread data
        # keeps it readable while every read says "nothing". Each would call back without a pause in between.
        for kind in ("eagain", "empty", "hangup"):
            with self.subTest(kind=kind):
                if kind == "eagain":
                    os.write(self.slave, b"pending\r\n")
                else:
                    self.close_slave()
                reads = Reads(self.a.master, [EMPTY[kind]] * 200_000)
                with patch.object(shared.os, "read", reads):
                    cpu, t0 = time.process_time(), time.monotonic()
                    await asyncio.sleep(1.5)
                    cpu, wall = time.process_time() - cpu, time.monotonic() - t0
                self.assertGreater(reads.count, 1, "still looking")
                self.assertLess(reads.count, wall / shared.TERMINAL_PAUSE + 5)
                self.assertLess(cpu, wall * .3)
                self.assertTrue(self.watched())

    async def test_a_long_hangup_of_a_live_process_is_recorded_once(self):
        with patch.object(shared, "TERMINAL_WAIT_LOG_S", .1):
            self.close_slave()
            waiting = lambda: [c for c in self.host.st.log.call_args_list if c.args == ("shared_terminal_waiting",)]  # noqa: E731
            self.assertTrue(await ra.until(waiting))
            await asyncio.sleep(1)              # further looks at the same hangup
            self.assertEqual(len(waiting()), 1)
        self.assertTrue(self.watched())

    async def test_process_exit_ends_the_reading_with_one_record(self):
        await self.shows("BEFORE")
        self.close_slave()
        await asyncio.sleep(.1)
        self.a.native.returncode = 1
        self.assertTrue(await ra.until(self.closed))
        self.assertFalse(self.watched())
        self.a._close_terminal()
        await asyncio.sleep(.2)
        self.assertEqual([(c["agent"], c["reason"]) for c in self.closed()], [("claude", "process_exited")])

    async def test_host_closing_a_hung_terminal_leaves_a_record_and_no_timer(self):
        self.close_slave()
        self.assertTrue(await ra.until(lambda: self.a._hangup_at is not None))
        self.a._close_terminal()
        self.assertIsNone(self.a._drain_timer)
        self.assertEqual([c["reason"] for c in self.closed()], ["closed_by_host"])

    async def test_unusable_descriptor_ends_the_reading_and_names_the_error(self):
        with patch.object(shared.os, "read", Reads(self.a.master, [OSError(errno.ENXIO, "gone")])):
            self.a._drain_terminal()
        self.assertEqual([(c["reason"], c["errno"]) for c in self.closed()], [("descriptor_unusable", "ENXIO")])
        self.assertIsNone(self.a.master, "no key goes to, and no menu is read from, a dead terminal")

    def test_record_fields_reach_the_log_file(self):
        from agentj.state import State
        self.assertLessEqual({"agent", "reason", "errno", "waited_s"}, State.LOG_FIELDS)


@unittest.skipUnless(sys.platform == "linux", "pty helper and /proc")
class Reconnects(unittest.IsolatedAsyncioTestCase):
    """After a real end the existing reconnect brings the screen back (real Host, helper, stand-in Claude)."""
    for _n in ("asyncSetUp", "asyncTearDown", "install", "starts", "history", "agent", "background", "events"):
        locals()[_n] = getattr(ra.Live, _n)
    del _n

    async def readable(self, a):
        """The screen follows this terminal's output: a mark typed into it comes back."""
        mark = os.urandom(4).hex()
        slave = os.open(f"/proc/{a.session['pid']}/fd/1", os.O_WRONLY | os.O_NOCTTY)
        try:
            os.write(slave, b"\r\n" + mark.encode() + b"\r\n")
        finally:
            os.close(slave)
        self.assertTrue(await ra.until(lambda: mark in a.menu_desk.surface.text()), self.logs[-10:])

    @as_host
    async def test_dead_descriptor_of_a_live_claude_is_replaced_by_the_helper(self):
        self.history("default")
        a = await self.background()
        await self.readable(a)
        pid = a.session["pid"]
        with patch.object(shared.os, "read", Reads(a.master, [OSError(errno.ENXIO, "gone")])):
            a._drain_terminal()
        self.assertIsNone(a.master)
        self.assertTrue(await ra.until(lambda: self.events("shared_pty_reattached")), self.logs[-10:])
        await self.readable(a)
        self.assertEqual((a.session["pid"], len(self.starts())), (pid, 1), "same process, nothing restarted")

    @as_host
    async def test_killed_claude_is_recorded_and_reconnected(self):
        self.history("default")
        a = await self.background()
        await self.readable(a)
        old = a.session["pid"]
        os.kill(old, signal.SIGKILL)
        self.assertTrue(await ra.until(lambda: self.events("shared_terminal_closed")), self.logs[-10:])
        self.assertTrue(await ra.until(lambda: a.session is None and a.status == "down"), "the layer above knows")
        # A Claude that ended by itself is not restarted unasked (test_p0313_main_down): the phone's Reconnect does it.
        self.assertTrue((await a.reconnect())["ok"], self.logs[-10:])
        self.assertNotEqual(a.session["pid"], old)
        await self.readable(a)


if __name__ == "__main__":
    unittest.main()
