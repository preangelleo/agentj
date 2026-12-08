"""Inspector FAIL -> autofix: the repair registration must not depend on request order at Host.

Independent inspector reproduction (INSPECT-vr-dispatch-binding-0313, check-048): the wrapper's
start RPC is held until the repair registration reached Host. Before the fix the inspector payload
ran before its supervisor was pinned, so the repair was refused (rc=1) and the pin landed later.
"""
import _hermetic  # noqa: F401,I001

import asyncio
import contextlib
import cryptography
import json
import os
from pathlib import Path
import shlex
import signal
import sys
import unittest
from unittest import mock

import subprocess
import time

from agentj import application_ingress, busy, busy_launch, continuation, resource_policy
from test_0311_continuation import Flow, SESSION
import test_0313_dispatch_binding as binding

UNIT = binding.UNIT


NO_USER_BUS = {'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent/agentj-test-bus', 'XDG_RUNTIME_DIR': '/nonexistent'}


@unittest.skipUnless(sys.platform.startswith('linux'), 'dispatch process binding uses Linux /proc')
class DispatchFixture(Flow):
    end_turn = binding.Binding.end_turn
    notification = binding.Binding.notification

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.work = self.workdir()
        self.private = self.work / 'handoff'
        self.private.mkdir(mode=0o700)
        self.env = dict(os.environ, AGENTJ_STATE_DIR=str(self.host.st.root), PYTHONPATH=os.pathsep.join(
            (str(Path(busy.__file__).parents[1]), str(Path(cryptography.__file__).parents[1]))))
        self.env.pop('CLAUDE_CODE_TASK_ID', None)
        # The trampoline's busctl scope request must never reach the developer's user manager.
        self.env.update(NO_USER_BUS)
        bindir = self.work / 'bin'
        bindir.mkdir()
        python = bindir / 'python'
        python.symlink_to(sys.executable)
        self.console = bindir / 'agentj'
        self.console.write_text(
            f'#!{python}\nfrom agentj import busy\nfrom agentj.cli import main\n'
            'busy.capacity = lambda **kwargs: {"can_start": 2}\nmain()\n'
        )
        self.console.chmod(0o700)
        self.enterContext(mock.patch.object(sys, 'executable', str(python)))
        self.enterContext(mock.patch.object(busy, 'current_unit_of', return_value=UNIT))
        server = await asyncio.start_unix_server(self.host.on_ctl, path=str(self.host.st.sock_path))
        await self.enterAsyncContext(server)
        self.harness = await asyncio.create_subprocess_exec(
            '/bin/bash', stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            cwd=self.work, env=self.env, start_new_session=True)
        self.addAsyncCleanup(self.stop_process, self.harness)
        self.harness.stdin.write(b'echo ready\n')
        await asyncio.wait_for(self.harness.stdout.readline(), 5)
        pid = self.harness.pid
        self.agent.proc.pid = pid
        self.host.busy.context['own'] = {'pid': pid, 'proc_start': busy_launch.procs()[pid][2]}
        self.host.st.set_agent_session(self.agent.kind, SESSION)
        self.host.agent_turn_start(self.owner.text, self.owner)
        # Process births have kernel-tick precision. Keep registration after the turn opened.
        await asyncio.sleep(.05)

    async def stop_process(self, process):
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            await asyncio.wait_for(process.communicate(), 10)

    def reg_argv(self, name, cmd, *flags):
        return [str(self.console), 'busy', 'register', '--label', name, '--unit', UNIT,
                '--token-file', str(self.private / name), *flags, '--', *cmd]

    async def register_inspection(self, command):
        line = shlex.join(self.reg_argv('inspect', command, '--inspection')) + '; printf "%d\\n" "$?"\n'
        self.harness.stdin.write(line.encode())
        await self.harness.stdin.drain()
        rc = int(await asyncio.wait_for(self.harness.stdout.readline(), 10))
        self.assertEqual(rc, 0)
        self.end_turn()

    async def run_job(self, name, command, expected, timeout=25):
        process = await asyncio.create_subprocess_exec(
            str(self.console), 'busy', 'run', '--label', name, '--dispatch-token-file', str(self.private / name),
            '--', *command, cwd=self.work, env=self.env, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True)
        self.addAsyncCleanup(self.stop_process, process)
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        self.assertEqual(process.returncode, expected, (stdout, stderr))
        return stderr

    async def test_repair_ctl_requests_reordered(self):
        repair = [sys.executable, '-c', "from pathlib import Path; Path('repair.txt').write_text('ok\\n')"]
        repair_argv = self.reg_argv('repair', repair, '--repair')
        inspector = self.work / 'inspector.py'
        inspector.write_text(
            'from pathlib import Path\nimport subprocess, sys, time\n'
            "Path('verdict.txt').write_text('FAIL\\n')\n"
            f'rc = subprocess.run({repair_argv!r}, check=False).returncode\n'
            "Path('repair-registration.rc').write_text(str(rc))\n"
            'until = time.monotonic() + 5\n'
            'while not Path("pinned").exists() and time.monotonic() < until: time.sleep(.01)\n'
            'sys.exit(1)\n'
        )
        repair_seen = asyncio.Event()
        order = []
        frames = application_ingress.frames
        book = self.host.dispatch_registrations
        original_start, original_register = book.start, book.register

        async def delayed_start(*args):
            async for frame in frames(*args):
                if json.loads(frame).get('cmd') == 'busy_dispatch_start':
                    # On the old wrapper, yield the start frame only after the repair arrives.
                    # The fixed wrapper holds the inspector, so this wait times out first.
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(repair_seen.wait(), 3)
                yield frame

        def observe_start(*args):
            result = original_start(*args)
            order.append(('pin', result['ok']))
            (self.work / 'pinned').touch()
            return result

        def observe_register(req, *args):
            result = original_register(req, *args)
            if req.get('repair'):
                order.append(('repair', result['ok']))
                repair_seen.set()
            return result

        inspect = [sys.executable, str(inspector)]
        await self.register_inspection(inspect)
        with mock.patch.object(application_ingress, 'frames', delayed_start), \
                mock.patch.object(book, 'start', observe_start), mock.patch.object(book, 'register', observe_register):
            await self.run_job('inspect', inspect, 1)
        self.assertEqual((self.work / 'verdict.txt').read_text(), 'FAIL\n')
        repair_rc = int((self.work / 'repair-registration.rc').read_text())
        print(f'inspect=FAIL; repair registration rc={repair_rc}; Host order={order}', flush=True)
        self.assertEqual(repair_rc, 0, 'the registered inspector should be able to submit a repair')
        self.assertEqual(order, [('pin', True), ('repair', True)])
        await self.run_job('repair', repair, 0)
        # The completion turn lets the main Agent run the acceptance command without a card.
        self.notification()
        _, decision = await self.call('Bash', {'command': 'cat repair.txt'})
        self.assertEqual(decision['behavior'], 'allow', decision)
        self.assertFalse(self.cards())
        self.assertEqual((self.work / 'repair.txt').read_text(), 'ok\n')

    async def test_refused_pin_still_runs_inspector_without_repair(self):
        # Unchanged behaviour: a refused pin only removes the trusted repair path.
        inspection = ['/usr/bin/touch', 'inspector-ran']
        await self.register_inspection(inspection)
        with mock.patch.object(self.host.dispatch_registrations, 'start', return_value={'ok': False}):
            stderr = await self.run_job('inspect', inspection, 0)
        self.assertIn(b'inspector supervisor not pinned', stderr)
        self.assertTrue((self.work / 'inspector-ran').exists())



async def exercise(self, hold):
    """Independent inspector fixture (INSPECT-vr-dispatch-binding-0313-fix2b, check-025/031/034).

    `hold` delays Host's handling of the wrapper's start frame past the old 5 s client timeout:
    'repair' = until the repair registration reached Host (at most 9 s), a number = fixed sleep."""
    repair = [sys.executable, "-c", "from pathlib import Path; Path('repaired').write_text('ok')"]
    repair_argv = self.reg_argv("repair", repair, "--repair")
    inspector = self.work / "inspect_local.py"
    inspector.write_text(
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "Path('inspect_verdict').write_text('FAIL')\n"
        f"rc = subprocess.run({repair_argv!r}, check=False).returncode\n"
        "Path('reg_rc').write_text(str(rc))\n"
        "deadline = time.monotonic() + 8\n"
        "while not Path('host_pinned').exists() and time.monotonic() < deadline: time.sleep(.01)\n"
        "sys.exit(1)\n"
    )
    inspect = [sys.executable, str(inspector)]
    await self.register_inspection(inspect)
    observed = []
    t0 = time.monotonic()
    repair_seen = asyncio.Event()
    frames = application_ingress.frames
    book = self.host.dispatch_registrations
    start, register = book.start, book.register

    async def ingress(*args):
        async for frame in frames(*args):
            if json.loads(frame).get("cmd") == "busy_dispatch_start":
                observed.append(("start_arrived", round(time.monotonic() - t0, 2)))
                if hold == "repair":
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(repair_seen.wait(), 9)
                elif hold:
                    await asyncio.sleep(hold)
            yield frame

    def observe_register(req, pid, table):
        result = register(req, pid, table)
        if req["repair"]:
            observed.append(("repair", result["ok"], result.get("error"), round(time.monotonic() - t0, 2)))
            repair_seen.set()
        return result

    def observe_start(req, pid, table):
        result = start(req, pid, table)
        pinned_same_child = result["ok"] and book.runs[req["key"]].supervisor == (req["child"], table[req["child"]][2])
        observed.append(("pin", result["ok"], pinned_same_child, round(time.monotonic() - t0, 2)))
        (self.work / "host_pinned").touch()
        return result

    with mock.patch.object(application_ingress, "frames", ingress), mock.patch.object(book, "start", observe_start), \
            mock.patch.object(book, "register", observe_register):
        stderr = await self.run_job("inspect", inspect, 1, timeout=40)
    self.assertEqual((self.work / "inspect_verdict").read_text(), "FAIL")
    rc = int((self.work / "reg_rc").read_text())
    print(f"Host events={observed}; repair registration rc={rc}; unconfirmed warning={b'not pinned' in stderr}", flush=True)
    self.assertTrue(any(event[0:3] == ("pin", True, True) for event in observed), observed)
    self.assertEqual(rc, 0, "repair registration must succeed when Host can pin the same live supervisor")
    await self.run_job("repair", repair, 0)
    self.notification()
    grant_live = continuation.current(self.host) is not None
    command = "test -f repaired"
    _, decision = await self.call("Bash", {"command": command})
    self.assertEqual(decision["behavior"], "allow")
    self.assertFalse(self.cards())
    completed = subprocess.run(["/bin/bash", "-c", command], cwd=self.work, env=self.env, check=False)
    self.assertEqual(completed.returncode, 0)
    self.assertEqual((self.work / "repaired").read_text(), "ok")
    print(f"completion grant={grant_live}; permission={decision['behavior']}; approval cards={len(self.cards())}; "
          f"acceptance rc={completed.returncode}", flush=True)
    self.assertTrue(grant_live)


class OrderBoundary(DispatchFixture):
    """fix2b-fix1: Host answers the start RPC later than the wrapper's old 5 s client timeout."""

    async def test_pin_first(self):
        await exercise(self, None)

    async def test_repair_first_when_start_exceeds_client_timeout(self):
        await exercise(self, "repair")

    async def test_fixed_delay_beyond_client_timeout(self):
        await exercise(self, 8)

    async def test_wrapper_gave_up_host_never_pins_late(self):
        # A wrapper that stopped waiting has released its payload: a late pin would contradict an
        # already refused repair, so Host refuses it too (consistent "trusted repair unavailable").
        # Host only accepts the `agentj` console beside the interpreter: shorten its wait in place.
        console = self.console.read_text()
        self.console.write_text(console.replace(
            'busy.capacity', 'from agentj import busy_registration\nbusy_registration.START_WAIT = 1\nbusy.capacity', 1))
        repair_argv = self.reg_argv('repair', ['/usr/bin/true'], '--repair')
        inspector = self.work / 'gave_up.py'
        inspector.write_text(f'import subprocess, sys\nfrom pathlib import Path\n'
                             f'Path("reg_rc").write_text(str(subprocess.run({repair_argv!r}).returncode))\nsys.exit(1)\n')
        inspect = [sys.executable, str(inspector)]
        await self.register_inspection(inspect)
        book, events, repair_seen = self.host.dispatch_registrations, [], asyncio.Event()
        frames, handle = application_ingress.frames, book.handle

        async def held(*args):
            async for frame in frames(*args):
                if json.loads(frame).get('cmd') == 'busy_dispatch_start':
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(repair_seen.wait(), 9)
                yield frame

        def observe(req, *args, **kwargs):
            result = handle(req, *args, **kwargs)
            if req['cmd'] == 'busy_dispatch_start' or req.get('repair'):
                events.append(('pin' if req['cmd'] == 'busy_dispatch_start' else 'repair', result['ok']))
                repair_seen.set()
            return result

        try:
            with mock.patch.object(application_ingress, 'frames', held), mock.patch.object(book, 'handle', observe):
                stderr = await self.run_job('inspect', inspect, 1, timeout=40)
                for _ in range(100):
                    if len(events) == 2:
                        break
                    await asyncio.sleep(.05)
        finally:
            self.console.write_text(console)
        print(f'gave up: Host events={events}', flush=True)
        self.assertIn(b'inspector supervisor not pinned', stderr)
        self.assertEqual(int((self.work / 'reg_rc').read_text()), 1)
        self.assertEqual(events, [('repair', False), ('pin', False)])
        self.assertTrue(all(run.supervisor is None for run in book.runs.values()))

class Gate(unittest.TestCase):
    def run_gated(self, release):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'ran'
            gate, writer = os.pipe()
            try:
                child = subprocess.Popen(resource_policy.work_argv(['/usr/bin/touch', str(marker)], gate),
                                         pass_fds=(gate,), env=dict(os.environ, **NO_USER_BUS))
            finally:
                os.close(gate)
            if release:
                os.write(writer, b'1')
            os.close(writer)
            return child.wait(10), marker.exists()

    def test_payload_waits_for_release(self):
        self.assertEqual(self.run_gated(True), (0, True))

    def test_launcher_gone_never_runs_payload(self):
        self.assertEqual(self.run_gated(False), (126, False))
