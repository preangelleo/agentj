"""The managed terminal's owner is separate from the serve process."""
import _hermetic  # noqa: F401
import asyncio
import os
import socket
from pathlib import Path
import sys
import tempfile
import unittest

from agentj import shared_pty
from _pty_host import as_host


@unittest.skipUnless(os.name == "posix", "requires Unix sockets and PTYs")
class SharedTerminalTests(unittest.IsolatedAsyncioTestCase):
    @as_host
    async def test_pty_and_child_survive_host_exit_and_can_be_adopted(self):
        with tempfile.TemporaryDirectory(prefix="aj-pty-", dir="/tmp") as root:
            # This is the first Host's process. It acquires the terminal and then
            # exits without waiting for either the broker or the synthetic Claude.
            program = """
import asyncio, os, socket, sys
from agentj import shared_pty
async def main():
    control = socket.socket(socket.AF_UNIX)
    control.bind(sys.argv[1] + "/control.sock")
    control.listen()
    proc, fd = await shared_pty.start(sys.argv[1], [sys.executable, '-c',
        'import time; print("terminal-ready", flush=True); time.sleep(30)'],
        cwd=sys.argv[1], env=os.environ.copy())
    print(proc.pid, flush=True)
    os._exit(0)
asyncio.run(main())
"""
            env = dict(os.environ, PYTHONPATH=str(Path(shared_pty.__file__).resolve().parents[1]))
            first = await asyncio.create_subprocess_exec(sys.executable, "-c", program, root, env=env,
                                                         stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.PIPE)
            try:
                output, stderr = await asyncio.wait_for(first.communicate(), 15)
                self.assertEqual(first.returncode, 0, stderr.decode(errors="replace")[-1000:])
                pid = int(output)
                control_path = str(Path(root) / "control.sock")
                Path(control_path).unlink()
                with self.assertRaises(ValueError):
                    await asyncio.to_thread(shared_pty.connect, root, pid)
                server = socket.socket(socket.AF_UNIX)
                self.addCleanup(server.close)
                server.bind(control_path)
                server.listen()
                with self.assertRaises(ValueError):
                    await asyncio.to_thread(shared_pty.connect, root, pid + 1)
                native, master = await asyncio.to_thread(shared_pty.connect, root, pid)
                try:
                    self.assertEqual(native.pid, pid)
                    self.assertIsNone(native.returncode)
                    data = await asyncio.wait_for(asyncio.to_thread(os.read, master, 1024), 3)
                    self.assertIn(b"terminal-ready", data)
                    native.terminate()
                    await asyncio.wait_for(native.wait(), 5)
                finally:
                    native.close()
                    os.close(master)
            finally:
                if first.returncode is None:
                    first.kill()
                    await first.wait()
                await asyncio.to_thread(shared_pty.shutdown, root)

    async def test_refuses_a_non_private_state_directory(self):
        with tempfile.TemporaryDirectory(prefix="aj-pty-", dir="/tmp") as root:
            os.chmod(root, 0o755)
            with self.assertRaises(PermissionError):
                shared_pty.address(root)
