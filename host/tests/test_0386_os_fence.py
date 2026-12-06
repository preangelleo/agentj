"""Execute a harmless child through the main Agent's native launch wrapper.

The probe reads a synthetic file in a disposable state directory. It never
connects to a relay, a harness service, or a paired remote.
"""
import _hermetic  # noqa: F401
import asyncio
from pathlib import Path
import os
import shlex
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _testtmp import TEST_TMP
from agentj import fence, passkey, wire
from agentj.agent import ClaudeAgent
from agentj.state import State
from test_controls import sign
from test_l1 import Phone, _host, _ready


@unittest.skipUnless(sys.platform in ("linux", "darwin"), "Agent J fence platforms")
class NativeFence(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory(prefix="aj-386-", dir=TEST_TMP))
        self.home = Path(scratch).resolve()
        self.work = self.home / "work"
        self.work.mkdir()
        self.st = State(self.home / "state")
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "AGENTJ_TEST": "1",
               "AGENTJ_ASR_SHARED_DIR": str(self.home / "asr"),
               "XDG_CONFIG_HOME": str(self.home / "config"), "AGENTJ_STATE_DIR": str(self.st.root)}
        for key in ("SKILL_LINK", "HARNESS_PREPARE", "GOOGLE_PREINSTALL", "BROWSER_DETECT", "REACH_PROBE", "PLAZA_UV"):
            env[f"AGENTJ_{key}"] = "off"
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.st.init(relay="ws://127.0.0.1:1", _setup_root=self.work)
        self.st.set_agent_config("claude", str(self.work), record_root=False)
        self.fixture = self.st.root / "fence-probe-fixture"
        self.fixture.write_text("fixture\n")

    def run_child(self, cfg):
        agent = ClaudeAgent(SimpleNamespace(st=self.st), cfg)
        cmd = ["/bin/sh", "-c", 'if /bin/cat "$1" >/dev/null 2>&1; then echo readable; else echo hidden; fi',
               "probe", str(self.fixture)]
        argv = agent.launch_argv(cmd)
        self.assertIsNotNone(argv)
        child = subprocess.run(argv, cwd=self.work, env=os.environ.copy(),
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(child.returncode, 0, child.stderr)
        return child.stdout.strip()

    def test_new_host_can_read_fixture_with_default_isolation_off(self):
        cfg = self.st.agent_config()
        self.assertIs(cfg["fence"], False)
        self.assertEqual(self.run_child(cfg), "readable")

    def test_native_fence_hides_fixture(self):
        self.require_fence()
        cfg = self.st.agent_config()
        cfg["fence"] = True
        self.assertEqual(self.run_child(cfg), "hidden")


    def require_fence(self):
        why = fence.problem(self.st, str(self.work))
        if why:
            self.skipTest(why)

    def test_signed_changes_restart_live_harness_with_the_requested_native_fence(self):
        self.require_fence()
        wrapper = self.work / "claude"
        starts = self.work / "fence-results"
        fixture_arg = shlex.quote(str(self.fixture))
        output_arg = shlex.quote(str(starts))
        fake_claude = Path(__file__).with_name("fakeclaude.py")
        wrapper.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "--version" ]; then echo "2.1.285 (Claude Code)"; exit 0; fi\n'
            'if [ "$1" = "-p" ]; then\n'
            f"  if /bin/cat {fixture_arg} >/dev/null 2>&1; then echo readable; else echo hidden; fi >> {output_arg}\n"
            "fi\n"
            f'exec {shlex.quote(sys.executable)} {shlex.quote(str(fake_claude))} "$@"\n'
        )
        wrapper.chmod(0o700)
        os.environ["AGENTJ_CLAUDE_BIN"] = str(wrapper)
        # These private preferences, pair and WebAuthn keys only exist within the fixture.
        from agentj import config_migrations
        config_migrations.run(self.st)
        frames = []
        phone = Phone(self.st, with_passkey=True)
        host = _host(self.st, frames)
        replies = []
        host.emit = lambda event, **fields: replies.append(fields["text"]) if event == "agent_msg" else None

        async def wait_for(predicate):
            async with asyncio.timeout(15):
                while not predicate():
                    await asyncio.sleep(0.01)

        async def run():
            serve_task = asyncio.create_task(host.run())
            try:
                await wait_for(lambda: host.agent is not None)
                session = _ready(host, phone)
                session.p33 = True

                async def message(number):
                    prompt = f"fence probe {number}"
                    await host._app(session, {"t": "msg", "id": f"{number:016x}", "text": prompt, "ts": 0})
                    await wait_for(lambda: f"ECHO: {prompt}" in replies)
                    await wait_for(lambda: host.agent.status == "idle")

                async def switch(value, request_id):
                    before = host.host_info(session)["isolation"]
                    target = {"value": value, "revision": before["revision"]}
                    req = sign(phone, "isolation_set", target, {"t": "isolation_set", "r": request_id, "target": target})
                    await host._app(session, req)
                    offer = next(m for _, m in reversed(frames) if m.get("r") == request_id)
                    self.assertEqual(offer.get("why"), "passkey_required")
                    req["fa"] = phone.auth.assert_(wire.unb64u(offer["fa_ch"]), b"0", nonce=b"0")
                    await host._app(session, req)
                    result = next(m for _, m in reversed(frames) if m.get("r") == request_id)
                    self.assertTrue(result.get("ok"), result)
                    self.assertIs(result["isolation"]["target"], value)
                    self.assertEqual(result["isolation"]["status"], "next_message")

                await message(1)
                first = host.agent.proc
                session_id = self.st.agent_session("claude")
                self.assertTrue(session_id)
                initial = host.host_info(session)["isolation"]
                self.assertEqual((initial["status"], initial["effective"]), ("applied", False))
                await switch(True, "iso-to-on")
                await message(2)
                second = host.agent.proc
                self.assertIsNot(first, second)
                self.assertIsNotNone(first.returncode)
                fenced = host.host_info(session)["isolation"]
                self.assertEqual((fenced["status"], fenced["effective"]), ("applied", True))
                await switch(False, "iso-to-off")
                await message(3)
                self.assertIsNot(second, host.agent.proc)
                self.assertIsNotNone(second.returncode)
                self.assertEqual(self.st.agent_session("claude"), session_id)
                self.assertEqual(starts.read_text().splitlines(), ["readable", "hidden", "readable"])
                final = host.host_info(session)["isolation"]
                self.assertEqual((final["status"], final["effective"]), ("applied", False))

                # The unrestricted launcher could touch this file at the OS
                # level. The existing native tool gate must still ask for UV.
                from _p541_device import Phone as SignedAnswer
                from agentj.isolation import choice_path

                protected = choice_path(self.st)
                original_mtime = protected.stat().st_mtime_ns
                await host._app(session, {"t": "msg", "id": f"{4:016x}", "ts": 0,
                                          "text": f"RUN: touch {shlex.quote(str(protected))}"})
                await wait_for(lambda: any(m.get("t") == "ask" for _, m in frames))
                card = next(m for _, m in reversed(frames) if m.get("t") == "ask")
                self.assertTrue(card.get("passkey_required"), card)
                await host._app(session, SignedAnswer.answer(phone, card, False))
                await wait_for(lambda: host.agent.status == "idle")
                self.assertEqual(protected.stat().st_mtime_ns, original_mtime)
                self.assertIs(host.host_info(session)["isolation"]["target"], False)
            finally:
                host.stopping.set()
                try:
                    await asyncio.wait_for(asyncio.shield(serve_task), 5)
                finally:
                    if not serve_task.done():
                        serve_task.cancel()
                        await asyncio.gather(serve_task, return_exceptions=True)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
