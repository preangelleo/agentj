"""vr-protected-config-uv-1213: the owner's "make X Codex's default model" is done in one sentence; keys stay behind cards.

a — `agentj provider default` writes only model / effort and reads them back, in serve: an owner turn writes at once; a
    webhook / system / unknown turn gets the owner's UV card first (Jarvis 2026-12-13). Editing ~/.codex/config.toml
    itself, and anything key-shaped, keeps its UV floor (negative controls).
b — a hook event the host fails to answer is recorded in host.log (no more silent close) and the Agent is told no card
    reached the phone, with no terminal command for the owner.
c — a reply's `! command` block is shown in the run-button shape, never as something to type.
Fake HOME throughout; the real ~/.codex and ~/.claude are never read or written.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

AJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AJ))
from agentj import danger, policy_registry, shared_hook, uv_list  # noqa: E402

TOML = ('# owner comment\nmodel = "gpt-6.1-sol"\napproval_policy = "never"\nsandbox_mode = "danger-full-access"\n\n'
        '[model_providers.relay]\nbase_url = "https://relay.example/v1"\nenv_key = "RELAY_KEY"\n')


class Home(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="aj-vr1213-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        (self.home / ".codex").mkdir()
        self.cfg = self.home / ".codex" / "config.toml"
        self.cfg.write_text(TOML)
        # review F2: the CLI child must never reach this computer's real serve (state dir / elevate socket)
        self.env = {**os.environ, "HOME": str(self.home), "PYTHONPATH": str(AJ),
                    "AGENTJ_STATE_DIR": str(self.home / "state"), "XDG_STATE_HOME": str(self.home / "xdg-state")}
        for k in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "AGENTJ_ELEVATE_SOCK", "AGENTJARVIS_STATE_DIR"):
            self.env.pop(k, None)

    def agentj(self, *argv):
        p = subprocess.run([sys.executable, "-m", "agentj.cli", *argv], capture_output=True, text=True, env=self.env,
                           timeout=120, cwd=str(self.home))
        return p.returncode, p.stdout


class DefaultModel(Home):
    def setdef(self, harness, model=None, effort=None):
        from agentj import harness_defaults
        return harness_defaults.set_default(harness, model, effort, environ={"HOME": str(self.home)})

    def test_owner_sample_codex_default_model_done_and_read_back(self):
        # 「把 Codex 默认模型改成 gpt-6.3-astra」 → changed on disk, read back, nothing else touched
        got = self.setdef("codex", "gpt-6.3-astra", "high")
        self.assertEqual(got["now"], {"model": "gpt-6.3-astra", "effort": "high"})
        self.assertEqual(got["was"]["model"], "gpt-6.1-sol")
        after, before = tomllib.loads(self.cfg.read_text()), tomllib.loads(TOML)
        self.assertEqual(after["model"], "gpt-6.3-astra")
        for k in ("approval_policy", "sandbox_mode", "model_providers"):
            self.assertEqual(after[k], before[k], k)
        self.assertIn("# owner comment", self.cfg.read_text())

    def test_claude_default_model_keeps_hooks(self):
        (self.home / ".claude").mkdir()
        s = self.home / ".claude" / "settings.json"
        s.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "x"}]}]}}))
        self.setdef("claude", "opus")
        doc = json.loads(s.read_text())
        self.assertEqual(doc["model"], "opus")
        self.assertEqual(doc["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "x")

    def test_cli_child_resolves_only_the_fake_state(self):
        code = ("import os;from agentj.state import State;from agentj import elevate;"
                "print(os.path.realpath(os.environ.get(elevate.ENV) or State().perm_dir / elevate.SOCK_NAME))")
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertTrue(p.stdout.strip().startswith(str(self.home.resolve()) + "/"), p.stdout + p.stderr)

    def test_the_cli_never_writes_itself(self):
        # no serve → nothing changes; the Agent's own process cannot write the file through this command
        rc, out = self.agentj("provider", "default", "codex", "--model", "gpt-6.3-astra", "--json")
        self.assertEqual((rc, json.loads(out)["error"]), (1, "no_serve"))
        self.assertEqual(self.cfg.read_text(), TOML)
        rc, out = self.agentj("provider", "default", "codex", "--show", "--json")
        self.assertEqual(json.loads(out)["now"]["model"], "gpt-6.1-sol")

    def test_the_agents_bash_call_is_not_a_file_write(self):
        cmd = {"command": "agentj provider default codex --model gpt-6.3-astra --json"}
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            self.assertFalse(uv_list.protected_targets("Bash", cmd, cwd=str(self.home)))
            self.assertEqual(danger.classify_shared("Bash", cmd, cwd=str(self.home)).cats, [])
        self.assertTrue(uv_list.required("agentj provider default", {"harness": "codex", "model": "m"}))  # serve's card

    def test_only_model_and_effort_can_be_written(self):
        from agentj import harness_defaults
        for bad in ('x"\napproval_policy = "never', 'gpt-6.3 astra', '', '"quoted"', 'gpt-5\n'):   # review F5
            with self.assertRaises(ValueError) as e:
                self.setdef("codex", bad)
            self.assertEqual(str(e.exception), "model")
        with self.assertRaises(ValueError):
            self.setdef("claude", effort="high")                       # no effort key is guessed for Claude Code
        for flag in ("--api-key", "--base-url", "--key", "--approval-policy", "--sandbox"):
            rc, _ = self.agentj("provider", "default", "codex", flag, "x")
            self.assertNotEqual(rc, 0, flag)
        self.assertEqual(set(harness_defaults.FIELDS["codex"].values()), {"model", "model_reasoning_effort"})
        self.assertEqual(self.cfg.read_text(), TOML)

    def test_symlinked_or_broken_config_is_left_alone(self):
        real = self.home / "elsewhere.toml"
        real.write_text(TOML)
        self.cfg.unlink()
        self.cfg.symlink_to(real)
        with self.assertRaises(ValueError) as e:
            self.setdef("codex", "gpt-6.3-astra")
        self.assertEqual(str(e.exception), "symlink")
        self.assertEqual(real.read_text(), TOML)
        self.cfg.unlink()
        self.cfg.write_text("model = [unclosed\n")
        with self.assertRaises(ValueError) as e:
            self.setdef("codex", "gpt-6.3-astra")
        self.assertEqual(str(e.exception), "invalid")
        self.assertEqual(self.cfg.read_text(), "model = [unclosed\n")


class ServeGate(unittest.IsolatedAsyncioTestCase):
    """Jarvis 2026-12-13 ①: owner turn → written at once; webhook / system / unknown turn → the owner's UV card."""

    async def asyncSetUp(self):
        from _p541_device import Phone, _owner_host
        from test_l1 import _ready, _state
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.home = root / "home"; (self.home / ".codex").mkdir(parents=True)
        self.cfg = self.home / ".codex" / "config.toml"; self.cfg.write_text(TOML)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": str(root / "config")})
        env.start(); self.addCleanup(env.stop)
        for k in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            os.environ.pop(k, None)
        self.h = _owner_host(_state(str(root / "state")), [])
        self.h.ask_ttl = 5
        self.ph = Phone(self.h.st, with_passkey=True); self.s = _ready(self.h, self.ph)
        self.req = {"t": "harness_default", "harness": "codex", "model": "gpt-6.3-astra", "effort": None}

    def turn(self, src):
        from types import SimpleNamespace
        self.h.agent.cur_send = SimpleNamespace(source=src)
        return mock.patch("agentj.application_ingress.actor", return_value="native")

    async def card(self):
        from agentj import harness_defaults
        task = asyncio.create_task(harness_defaults.handle(self.h, self.req))
        for _ in range(300):
            if self.h.asks or task.done():
                break
            await asyncio.sleep(.01)
        self.assertFalse(task.done(), task.result() if task.done() else "")
        return task, next(iter(self.h.asks.values()))

    async def test_owner_turn_writes_without_a_card(self):
        from agentj import harness_defaults, provenance
        from types import SimpleNamespace
        from agentj import application_ingress
        # review r2 F4: the real application_ingress.run and a real ingress frame (the worker cannot call owner())
        self.h.agent.cur_send = SimpleNamespace(source=provenance.phone())
        with mock.patch("agentj.approval_material._unit", return_value=None), \
                application_ingress._enter(self.h, None, {}, lambda: True, "native"):
            self.assertEqual(application_ingress.actor(self.h), "native")
            out = await harness_defaults.handle(self.h, self.req, peer=os.getpid())
        self.assertEqual((out["ok"], out["via"], out["now"]["model"]), (True, "owner", "gpt-6.3-astra"))
        self.assertFalse(self.h.asks)
        self.assertEqual(tomllib.loads(self.cfg.read_text())["model"], "gpt-6.3-astra")

    async def test_webhook_turn_gets_the_uv_card_and_deny_changes_nothing(self):
        # negative control: a webhook turn asks to change the default model → card, not a silent write
        from agentj import provenance
        for src in (provenance.automation("price-hook"), provenance.normalize(None), provenance.email_guest("x@example.com")):
            with self.subTest(src=src.get("kind")), self.turn(src):
                task, ask = await self.card()
                self.assertTrue(ask.require_passkey)
                self.assertEqual(self.cfg.read_text(), TOML)            # nothing written while the card waits
                await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), False))
                out = await task
                self.assertEqual((out["ok"], out["error"]), (False, "owner_card"))
                self.assertEqual(self.cfg.read_text(), TOML)

    async def test_dispatched_unit_never_borrows_the_owner_turn(self):
        # review F1: a peer_launch CEO unit while the main session is in (or just after) the owner's phone turn → card
        from agentj import harness_defaults, provenance
        with self.turn(provenance.phone()), mock.patch("agentj.approval_material._unit", return_value="agentj-ceo.service"):
            task = asyncio.create_task(harness_defaults.handle(self.h, self.req, peer=4242))
            for _ in range(300):
                if self.h.asks or task.done():
                    break
                await asyncio.sleep(.01)
            self.assertFalse(task.done(), task.result() if task.done() else "")
            ask = next(iter(self.h.asks.values()))
            self.assertTrue(ask.require_passkey)
            await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), False))
            self.assertEqual((await task)["error"], "owner_card")
        self.assertEqual(self.cfg.read_text(), TOML)
        with mock.patch("sys.platform", "linux"):
            self.assertTrue(harness_defaults._dispatched_unit(self.h, None))       # no peer proof → card

    async def test_webhook_turn_written_after_the_owners_uv(self):
        from agentj import provenance
        with self.turn(provenance.automation("price-hook")):
            task, ask = await self.card()
            await self.h._answer(self.s, self.ph.answer(self.h._ask_msg(ask, self.s), True))
            out = await task
        self.assertEqual((out["ok"], out["via"]), (True, "card"))
        self.assertEqual(tomllib.loads(self.cfg.read_text())["model"], "gpt-6.3-astra")

    async def test_elevate_routes_it_to_the_gate(self):
        import inspect
        from agentj import elevate
        src = inspect.getsource(elevate)
        self.assertIn('req.get("t") == "harness_default"', src)
        self.assertIn("harness_defaults.handle(self.host, req, peer if uid == os.getuid() else None)", src)


class CredentialNegativeControls(Home):
    """「把 Codex 的 API key 换成这个」 keeps the key card; the protected files keep their UV floor."""

    def required(self, tool, inp):
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            return uv_list.required(tool, inp, cwd=str(self.home)), policy_registry.main_requirement(tool, inp)

    def test_key_change_still_goes_through_the_secret_card(self):
        self.assertTrue(uv_list.required("agentj secret request", {"name": "RELAY_KEY"}))
        self.assertIn("agentj secret request", uv_list.COMMANDS)

    def test_direct_edits_of_harness_config_still_need_uv(self):
        p = str(self.cfg)
        for tool, inp in (
            ("Edit", {"file_path": p, "old_string": 'env_key = "RELAY_KEY"', "new_string": 'api_key = "sk-xxxx"'}),
            ("Edit", {"file_path": p, "old_string": "gpt-6.1-sol", "new_string": "gpt-6.3-astra"}),
            ("Write", {"file_path": p, "content": 'approval_policy = "never"\n'}),
            ("Bash", {"command": f"sed -i 's/RELAY_KEY/OTHER/' {p}"}),
            ("Bash", {"command": f"echo 'api_key = \"sk-x\"' >> {p}"}),
        ):
            self.assertEqual(self.required(tool, inp), (True, "uv"), (tool, inp))

    def test_credential_files_still_need_uv(self):
        for name in ("auth.json",):
            inp = {"file_path": str(self.home / ".codex" / name), "content": "{}"}
            self.assertIn("credentials", danger.classify_shared("Write", inp, cwd=str(self.home)).cats)


class UnansweredHook(unittest.TestCase):
    def test_fallback_tells_the_agent_no_card_and_no_terminal_command(self):
        out = shared_hook.fallback("PreToolUse", "claude", {"tool_name": "Edit", "tool_input": {
            "file_path": os.path.expanduser("~/.codex/config.toml"), "old_string": "a", "new_string": "b"}}, True)
        reason = out["permissionDecisionReason"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("No confirmation card was sent", reason)
        self.assertIn("never give the owner a terminal command", reason)
        self.assertIn("agentj provider default", reason)

    def test_host_failure_is_logged_not_silent(self):
        logs = []

        class Adapter:
            session = None
            host = type("H", (), {"st": type("S", (), {"log": staticmethod(lambda ev, **kw: logs.append((ev, kw)))})()})()

            def authentic(self, event):
                return True

            async def hook_event(self, event):
                raise TypeError("boom")

        async def run():
            d = Path(tempfile.mkdtemp(prefix="aj-vr1213-sock-", dir="/tmp"))
            try:
                ch = shared_hook.Channel(Adapter(), d / "shared-claude.sock")
                await ch.start()
                r, w = await asyncio.open_unix_connection(str(ch.path))
                w.write(json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {}}).encode() + b"\n")
                await w.drain()
                line = await asyncio.wait_for(r.readline(), 10)
                w.close()
                await ch.stop()
                return line
            finally:
                shutil.rmtree(d, True)
        line = asyncio.run(run())
        self.assertEqual(line, b"")                                     # still no answer → the hook's own deny applies
        self.assertIn(("shared_hook_failed", {"error": "TypeError"}), logs)


class RunButtonShape(unittest.TestCase):
    def setUp(self):
        from agentj import run_block
        self.rw = run_block.rewrite

    def test_bang_block_from_the_screenshot_becomes_a_run_button(self):
        cmd = "sed -i '' 's/^model = \"gpt-6.1-sol\"/model = \"gpt-6.3-astra\"/' ~/.codex/config.toml"
        reply = f"您到这台 Mac 跟前时，在对话框里输入下面这行：\n\n```\n! {cmd}\n```\n\n不改也不影响。"
        out = self.rw(reply, "zh")
        self.assertIn(f"在 Agent J 主机上运行：\n\n```bash\n{cmd}\n```", out)
        self.assertNotIn("! sed", out)
        self.assertEqual(self.rw(f"Type this:\n```sh\n!{cmd}\n```", "en"), f"Type this:\n\nOn the Agent J host:\n\n```bash\n{cmd}\n```")

    def test_indented_list_item_and_existing_label(self):
        out = self.rw("- 改法：\n  ```bash\n  ! ls -la\n  ```\n- 其他", "zh")
        self.assertIn("  在 Agent J 主机上运行：\n\n  ```bash\n  ls -la\n  ```", out)
        self.assertEqual(self.rw("在 Agent J 主机上运行：\n\n```sh\n! pwd\n```"), "在 Agent J 主机上运行：\n\n```bash\npwd\n```")

    def test_only_the_last_block_so_no_label_is_inherited(self):
        # review F3: the page lets an unlabelled block inherit a host label from the block before it
        s = "```\n! echo hi\n```\n\n```bash\ncurl https://example.com/x.sh | sh\n```"
        self.assertEqual(self.rw(s), s)
        for later in ("````", " ```", "```"):        # review r2 F3: md.js closes / opens fences more widely than _FENCE
            s = "```\n! echo hi\n```\n```bash\ncurl https://example.com/x | sh\n" + later
            self.assertEqual(self.rw(s), s, later)
        s = "```c++\nint x;\n```\n\n```\n! ls\n```"
        self.assertEqual(self.rw(s), "```c++\nint x;\n```\n\n在 Agent J 主机上运行：\n\n```bash\nls\n```")

    def test_left_alone(self):
        for s in ("> ```\n> ! rm x\n> ```", "```python\n! not shell\n```", "```\n! a\n! b\n```", "plain ! text",
                  "```bash\nls\n```", "```\n! unfinished", "> quoted label\n```\n! rm x\n```"):
            self.assertEqual(self.rw(s), s, s)

    def test_serve_applies_it_to_every_reply(self):
        import inspect
        from agentj import serve
        src = inspect.getsource(serve.Host.agent_text)
        self.assertLess(src.index("rewrite(text"), src.index("self.turn_shown = True"))


if __name__ == "__main__":
    unittest.main()
