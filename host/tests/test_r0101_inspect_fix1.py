"""R-0101 fix1: the independent inspector's FAIL checks (INSPECT-vr-r0101-cfcli-1210, check-026/033/025/032) as tests.
check-033: the source entry under a clean HOME knows `agentj cloudflare` / `agentj cf` (no `Unknown command`, exit 2).
check-026: bundled_skills.json ships agentj-cloudflare and its SKILL.md.
check-025/032: the wrapper's five promised behaviours and the macOS path run and pass (named tests, not a grep)."""
import _hermetic  # noqa: F401
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

HOST = pathlib.Path(__file__).resolve().parents[1]
UNKNOWN = "Unknown command"
# login refused · .env hidden + telemetry off + token never shown · no token, no run · macOS (darwin pins, DYLD, card file)
BEHAVIOURS = {
    "login": ["Wrapper.test_refuses_stored_logins_and_profiles"],
    "dotenv_telemetry_masked": ["Wrapper.test_dotenv_hidden_telemetry_off_token_from_card_only_and_masked",
                                "Wrapper.test_f9_a_token_split_across_stdout_and_stderr_is_withheld",
                                "Setup.test_status_never_prints_the_token"],
    "no_token": ["Wrapper.test_no_token_no_run"],
    "install": ["Install.test_pinned_install_is_checked_and_idempotent",
                "Install.test_unsupported_computer_gets_one_sentence_and_nothing_changes",
                "Setup.test_setup_opens_the_phone_secret_card_for_a_private_file"],
    "macos": ["MacOS.test_darwin_builds_are_pinned", "MacOS.test_dyld_and_mac_home_are_replaced",
              "MacOS.test_token_read_with_env_line_format", "Install.test_platform_keys"],
}


class InspectorCheck033(unittest.TestCase):
    def agentj(self, *args):
        with tempfile.TemporaryDirectory(prefix="r0101-fix1-") as t:
            for d in ("home", "tmp", "run"):
                os.mkdir(os.path.join(t, d))
            env = {"PATH": "/usr/bin:/bin", "HOME": f"{t}/home", "TMPDIR": f"{t}/tmp", "XDG_RUNTIME_DIR": f"{t}/run",
                   "PYTHONPATH": str(HOST), "AGENTJ_TEST": "1"}
            p = subprocess.run([sys.executable, "-B", "-m", "agentj.cli", *args], cwd=t, env=env, capture_output=True,
                               text=True, timeout=120)
            return p.returncode, p.stdout, p.stderr

    def test_help_lists_cloudflare_and_cf(self):
        rc, out, err = self.agentj("--help")
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"\bcloudflare\b")
        self.assertRegex(out, r"\bcf\b")

    def test_cloudflare_help_shows_install_setup_status(self):
        rc, out, err = self.agentj("cloudflare", "--help")
        self.assertEqual(rc, 0, err)
        for word in ("install", "setup", "status", "uninstall"):
            self.assertIn(word, out)

    def test_cf_is_a_known_command_that_points_to_the_install(self):
        rc, out, err = self.agentj("cf", "--help")
        self.assertNotIn(UNKNOWN, out + err)
        self.assertNotEqual(rc, 2, err)
        self.assertIn("agentj cloudflare install", out + err)        # clean HOME: cf not installed yet


class InspectorCheck026(unittest.TestCase):
    def test_bundled_skill_agentj_cloudflare_ships(self):
        manifest = json.loads((HOST / "agentj/bundled_skills.json").read_text())
        self.assertIn("agentj-cloudflare", json.dumps(manifest))
        skill = (HOST / "agentj/skills/agentj-cloudflare/SKILL.md").read_text()
        for must in ("agentj secret", "--per-page", "total_count", "--dry-run"):
            self.assertIn(must, skill)


class InspectorCheck025(unittest.TestCase):
    def test_wrapper_and_macos_behaviours_run_green(self):
        names = [f"test_r0101_cloudflare.{n}" for group in BEHAVIOURS.values() for n in group]
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        stream = io.StringIO()
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
        self.assertEqual(result.testsRun, len(names), stream.getvalue())
        self.assertTrue(result.wasSuccessful(), stream.getvalue())
        self.assertFalse(result.skipped, stream.getvalue())


if __name__ == "__main__":
    unittest.main()
