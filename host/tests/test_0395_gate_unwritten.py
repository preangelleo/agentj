"""0395: OpenCode's global config (opencode.json / opencode.jsonc) owned by another account no longer refuses an upgrade —
no upgrade step writes it (install, service rewrite, post-upgrade self-repair, serve / Agent start). Doctor still reports
it. Every path an upgrade does write (Claude settings + status-line record, Codex config, service files, state, program
files) refuses as before.

Fake home under TEST_TMP; another account's ownership is the `upgrade_owner.LSTAT` seam (no sudo, no chown)."""
import _hermetic  # noqa: F401,I001
import os
import pathlib
import re
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

from agentj import auto_update, doctor, owned_paths, update, upgrade_owner
from agentj.state import State

V = "999.9.9"
ME = os.getuid()
AJ = pathlib.Path(__file__).resolve().parents[1] / "agentj"


@unittest.skipIf(os.name != "posix" or ME == 0, "needs a non-root POSIX account")
class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-0395c-", dir=os.environ.get("TEST_TMP"))
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(os.path.realpath(self.tmp.name)) / "Users" / "catherine"
        self.tool = self.home / ".local/share/uv/tools/agentj"
        (self.tool / "bin").mkdir(parents=True)
        self.foreign = set()
        env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
               "AGENTJ_STATE_DIR": str(self.home / ".local/state/agentj")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("UV_TOOL_BIN_DIR", "XDG_BIN_HOME", "UV_CACHE_DIR", "UV_TOOL_DIR", "XDG_DATA_HOME", "XDG_STATE_HOME",
                  "XDG_CACHE_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", auto_update.SCHEDULE_ENV):
            os.environ.pop(k, None)
        for target, name, value in ((upgrade_owner, "LSTAT", self.lstat), (upgrade_owner, "_user", lambda uid: "catherine"),
                                    (upgrade_owner, "HOME_OF", lambda uid: str(self.home)), (sys, "prefix", str(self.tool))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.st = State()
        self.st.init(relay="ws://127.0.0.1:1")
        self.paths = [pathlib.Path(p) for p in owned_paths.inventory(str(self.home), os.environ, self.st.root)]
        self.opencode = [self.home / ".config/opencode/opencode.json", self.home / ".config/opencode/opencode.jsonc"]

    def lstat(self, path):
        real = os.lstat(path)
        path = os.path.normpath(str(path))
        fields = list(real)
        fields[4] = 0 if any(path == r or path.startswith(r + os.sep) for r in self.foreign) else ME
        return os.stat_result(fields)

    def own(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("{}")
        self.foreign = {str(path)}

    def test_opencode_config_does_not_refuse_and_doctor_still_reports(self):
        self.assertEqual([self.paths[i] for i in upgrade_owner.GATE_FREE[-2:]], self.opencode)
        for path in self.opencode:
            with self.subTest(path=path.name):
                self.own(path)
                self.assertIsNone(upgrade_owner.blocked(gate=True))
                with mock.patch.object(doctor, "_fenced", return_value=False):
                    row = doctor.check_install_dir()
                self.assertEqual((row["id"], row["status"]), ("install-dir", "warn"))
                self.assertIn(str(path), row["hint"])
                self.assertNotIn(str(path.parent) + " ", row["hint"] + " ")     # the file, never its folder

    def test_every_path_an_upgrade_writes_still_refuses(self):
        exempt = {self.paths[i] for i in upgrade_owner.GATE_FREE}
        kept = [p for p in self.paths if p not in exempt]
        names = {p.name for p in kept}
        self.assertLessEqual({"settings.json", "agentj-statusline.json", "config.toml", "host.log", "agentperm", "agentj",
                              "uv", "tools", "net.agentj.host.env"}, names)
        for path in kept:
            with self.subTest(path=str(path.relative_to(self.home))):
                self.own(path)
                self.assertIsNotNone(upgrade_owner.blocked(gate=True))
        self.own(self.opencode[0])
        self.foreign |= {str(self.home / ".claude/settings.json")}
        self.assertIsNotNone(upgrade_owner.blocked(gate=True))

    def test_both_upgrade_paths_get_past_the_gate(self):
        self.own(self.opencode[0])
        reached = []

        def no_download(*a, **kw):
            reached.append(1)
            raise urllib.error.URLError("no network in this test")
        info = {"kind": "uv", "where": str(self.tool), "legacy": False}
        with mock.patch.object(update, "install_kind", return_value=info), \
                mock.patch.object(update, "new_argv", return_value=["agentj"]), \
                mock.patch.object(auto_update, "install_commands", return_value=[["uv", "tool", "install", "--force", "w"]]), \
                mock.patch("agentj.upgrade_diag.after_failure", side_effect=lambda st, res, **kw: res), \
                mock.patch("agentj.phone_update.release"), mock.patch("agentj.service_recovery.cleanup_job"):
            r = auto_update.run(self.st, check_fn=lambda: {"status": "newer", "latest": V}, cache=no_download,
                                runner=mock.Mock(), restart=lambda v: None)
        self.assertEqual((r["reason"], len(reached)), ("download_failed", 1))
        with mock.patch.object(update, "verified_wheel", side_effect=no_download), self.assertRaises(urllib.error.URLError):
            update.verified_plan(None, {"kind": "pip", "where": str(self.tool)}, V)
        self.assertEqual(len(reached), 2)


class Writers(unittest.TestCase):
    """The exemption rests on who writes OpenCode's global config: owner-started commands only. A new writer shows up here
    and must be weighed against upgrade_owner.GATE_FREE before this list grows."""

    def users(self, pattern):
        return sorted(p.name for p in AJ.glob("*.py") if re.search(pattern, p.read_text()))

    def test_only_owner_commands_write_the_global_config(self):
        # every module that can name the global config file at all (provider_runtime only reads it;
        # provider_profiles.use / restore write it after the owner approves the card)
        self.assertEqual(self.users(r"\bconfig_file\("), ["ark.py", "bailian.py", "opencode_provider.py",
                                                         "provider_profiles.py", "provider_runtime.py", "provider_setup.py"])
        self.assertEqual(self.users(r"\bprovider_profiles\.(?:execute|command|use|restore)\b"), ["cli.py", "elevate.py"])
        self.assertEqual(self.users(r"\b(?:pp|profiles)\.(?:execute|command|use|restore)\b"), [])
        self.assertEqual(self.users(r"\b(?:op|opencode_provider)\._write\("), ["ark.py", "bailian.py", "provider_setup.py"])
        self.assertEqual(self.users(r"\bopencode_provider\.(?:add|remove)\(|\bop\.(?:add|remove)\("), ["ark.py"])
        self.assertEqual(self.users(r"ark_connect\.install\("), ["switch_harness.py"])     # link-if-absent, never an overwrite
        self.assertEqual(self.users(r"\bprovider_setup\.unify\b"), ["keys.py"])
        self.assertEqual(self.users(r"\bark_plan_fix\.apply\b"), ["reset.py"])
        self.assertEqual(self.users(r"\b(?:ark|bailian)\.install\("), ["ark_plan_fix.py"])

    def test_agent_start_passes_config_by_environment(self):
        text = (AJ / "agent_opencode.py").read_text()
        self.assertIn('env["OPENCODE_CONFIG_CONTENT"]', text)
        for name in ("agent_opencode.py", "agent_opencode2.py", "opencode_start.py", "harness_setup.py", "claude_statusline.py"):
            self.assertNotRegex((AJ / name).read_text(), r"opencode_provider\.(?:add|remove|_write)\(|\bop\._write\(")


if __name__ == "__main__":
    unittest.main()
