"""0387 (support ticket NBX1, 0.30.84 → 0.30.86 doctor_failed / failed_checks=main-config): upgrading from 0.30.84 or an
older install must not fail, or roll back, on the owner's own settings, work folder or files.

The main-config check was byte-identical in 0.30.84 and 0.30.86: one try around the settings file, the work folder, the
owner's CLAUDE.md / AGENTS.md and the identity build, so any owner-data condition the old version already had became
`main-config ✗` — an upgrade blocker for every updater since 0.30.80 — and on the nightly path the same settings file was
even reported as `main-core` "Packaged identity integrity failed" and rolled back. Contract:
- legacy owner shapes (an entry this version does not accept, a JSON5 syntax slip, a relative work folder, a GBK settings
  file or CLAUDE.md, an unreadable settings file / work folder, `"agent": null` from early installs, the in-process `core`
  harness) never block, under this version's UPGRADE_CHECKS nor under the sets of updaters already installed
  (0.30.80–0.30.87 with main-config, ≤ 0.30.79 without); the doctor never crashes on them;
- what is not owner data still blocks, with a closed `config_reason` and one sentence the owner can read in the update
  result and on the phone, never only the id `main-config`;
- the host's `health` op carries only closed reasons.
Fake HOME / XDG / state, no network, no service manager, no real configuration touched.
"""
import _hermetic  # noqa: F401
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from _testtmp import TEST_TMP
from test_p277_upgrade_diag import _Env, NEW
from agentj import doctor, preferences, update, wizard, working_root
from agentj.state import State

# The UPGRADE_CHECKS of updaters already in the field (frozen copies: an old updater judges the new doctor's rows).
FIELD_SETS = {
    "0.30.80-0.30.87": frozenset(("version", "python", "platform", "state", "relay", "dashboard", "service", "serve",
                                  "upgrade-restart", "main-core", "main-config", "main-inject")),
    "<=0.30.79": frozenset(("version", "python", "platform", "state", "relay", "dashboard", "service", "serve",
                            "upgrade-restart", "main-core", "main-inject")),
}
ROOT_USER = hasattr(os, "geteuid") and os.geteuid() == 0


class LegacyHost(unittest.TestCase):
    """A host as 0.30.84 leaves it: initialised, work folder recorded and bootstrapped, Codex as the main Agent."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-0387-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
                                           "XDG_STATE_HOME": str(self.home / ".local/state"),
                                           "AGENTJ_STATE_DIR": str(self.home / "state"), "PATH": "/usr/bin:/bin"})
        env.start()
        self.addCleanup(env.stop)
        for target in ("agentj.names.ctl_call",):
            p = mock.patch(target, return_value=None)
            p.start()
            self.addCleanup(p.stop)
        self.st = State()
        self.root = self.home / "coding"
        self.st.init(_setup_root=self.root)
        self.root.mkdir(exist_ok=True)
        working_root.record(self.st, self.root)
        wizard.bootstrap_root(self.root)
        self.st.set_agent_config("codex", str(self.root))
        self.prefs = preferences.path()
        self.addCleanup(self._unlock)

    def _unlock(self):
        for p in (self.root, self.root / "AGENTS.md", self.prefs):
            if p.exists():
                os.chmod(p, 0o700 if p.is_dir() else 0o600)

    def settings(self, text):
        self.prefs.parent.mkdir(parents=True, exist_ok=True)
        self.prefs.write_text(text)

    def state_agent(self, value):
        cfg = json.loads(self.st.config_path.read_text())
        cfg["agent"] = value
        self.st.config_path.write_text(json.dumps(cfg))

    def shapes(self):
        root = str(self.root)
        out = {
            "settings_unknown_key": lambda: self.settings('{version:1, agent:{working_root:"%s", legacy_flag:true}}' % root),
            "settings_syntax": lambda: self.settings('{version:1, agent:{working_root:"%s",,}' % root),
            "settings_relative_root": lambda: self.settings('{version:1, agent:{working_root:"coding"}}'),
            "settings_old_enum": lambda: self.settings('{version:1, appearance:{language:"zh-CN"}}'),
            "settings_gbk": lambda: self.prefs.write_bytes(
                self.prefs.read_bytes().replace(b"{", "{// 中文注释\n".encode("gbk"), 1)),
            "claude_md_gbk": lambda: (self.root / "CLAUDE.md").write_bytes(
                (self.root / "CLAUDE.md").read_bytes() + "\n主人的说明\n".encode("gbk")),
            "agent_null": lambda: self.state_agent(None),
            "agent_dir_number": lambda: self.state_agent({"kind": "codex", "dir": 5}),
            "harness_core": lambda: self.state_agent({"kind": "core", "dir": root}),
        }
        if not ROOT_USER:
            out.update({
                "settings_unreadable": lambda: os.chmod(self.prefs, 0),
                "agents_md_unreadable": lambda: os.chmod(self.root / "AGENTS.md", 0),
                "root_unlistable": lambda: os.chmod(self.root, 0o300),
            })
        return out

    def nightly_rows(self):
        """doctor --upgrade-only (the nightly worker's health step) with the service manager and serve stubbed."""
        with mock.patch.object(doctor.service, "status", return_value={}), \
                mock.patch.object(doctor.service, "legacy_status", return_value={}), \
                mock.patch.object(doctor, "_serve_status", return_value={}), \
                mock.patch.object(doctor, "_seen", return_value={}), \
                mock.patch.object(doctor, "check_upgrade_restart", return_value=None), \
                mock.patch.object(doctor, "check_local_patches", return_value=doctor._c("local-patches", doctor.OK, "none")):
            return [r for r in doctor.run_upgrade(self.st) if r["id"].startswith(("main-", "work-"))]

    def blockers_under(self, rows, checks):
        with mock.patch.object(update, "UPGRADE_CHECKS", checks):
            return update.upgrade_blockers(rows)[0]

    def test_legacy_owner_shapes_never_block_any_updater(self):
        for name, make in self.shapes().items():
            with self.subTest(shape=name):
                self.setUp_fresh()
                make()
                full = doctor.check_main_identity(self.st)    # update apply / phone /update: the full doctor
                nightly = self.nightly_rows()                 # the nightly worker: doctor --upgrade-only
                for label, rows in (("full", full), ("nightly", nightly)):
                    self.assertTrue(rows and all(r["status"] in ("ok", "warn", "fail") for r in rows), (label, rows))
                    for field, checks in {**FIELD_SETS, "this version": update.UPGRADE_CHECKS}.items():
                        self.assertEqual(self.blockers_under(rows, checks), [], (label, field, rows))
                    self.assertFalse(any(r["id"] == "main-core" and r["status"] == "fail" for r in rows),
                                     "owner settings are never a package-integrity fault")
                    for r in rows:   # a named finding is a fixed sentence plus its closed word, never only an id
                        if "config_reason" in r:
                            self.assertIn(r["config_reason"], update.MAIN_CONFIG_REASONS)
                            self.assertEqual(r["summary"], " / ".join(update.MAIN_CONFIG_REASONS[r["config_reason"]]))
                            self.assertNotIn(str(self.home), r["summary"] + r["hint"])

    def setUp_fresh(self):
        """Each shape starts again from the 0.30.84 host (subTests share one setUp)."""
        self._unlock()
        self.doCleanups()
        self.setUp()

    def test_settings_shape_is_named_not_hidden(self):
        self.settings('{version:1, agent:{working_root:"%s", legacy_flag:true}}' % self.root)
        rows = {r["id"]: r for r in doctor.check_main_identity(self.st)}
        self.assertEqual((rows["main-config"]["status"], rows["main-config"]["config_reason"]), ("warn", "settings_invalid"))
        self.assertIn("设置文件", rows["main-config"]["summary"])
        self.assertIn("work-root", rows, "the work folder is still checked from the host's own record")

    @unittest.skipIf(ROOT_USER, "root reads any mode")
    def test_unreadable_work_folder_is_a_work_root_finding(self):
        os.chmod(self.root, 0o300)
        rows = {r["id"]: r for r in doctor.check_main_identity(self.st)}
        self.assertEqual((rows["work-root"]["status"], rows["work-root"]["config_reason"]), ("fail", "root_unreadable"))
        self.assertNotIn("main-config", rows)

    def test_damaged_host_state_still_blocks_with_a_sentence(self):
        self.st.config_path.write_text("{")
        rows = doctor.check_main_identity(self.st)
        row = next(r for r in rows if r["id"] == "main-config")
        self.assertEqual((row["status"], row["config_reason"]), ("fail", "host_state_unreadable"))
        for checks in FIELD_SETS.values():
            if "main-config" in checks:
                self.assertEqual(self.blockers_under(rows, checks), ["main-config"])
        self.assertEqual(update.config_reason_of(rows), "host_state_unreadable")
        text = update.health_text((0, 0, 1), "zh", rows, verified_upgrade=True)
        self.assertIn("Agent 配置与工作目录", text)
        self.assertIn(update.MAIN_CONFIG_REASONS["host_state_unreadable"][0], text)
        self.assertIn(update.MAIN_CONFIG_REASONS["host_state_unreadable"][1],
                      update.health_text((0, 0, 1), "en", rows, verified_upgrade=True))


class ApplyFrom0384(_Env):
    """update.apply's health step fed the new doctor's own rows for a 0.30.84-era host."""

    def go(self, main_rows):
        rows = [{"id": "version", "status": "ok"}, {"id": "state", "status": "ok"}, {"id": "serve", "status": "ok"},
                {"id": "service", "status": "ok"}, *main_rows]

        def run(argv, **kw):
            if argv[-1] == "--version":
                return subprocess.CompletedProcess(argv, 0, f"agentj {NEW}", "")
            if argv[-2:] == ["doctor", "--json"]:
                return subprocess.CompletedProcess(argv, int(any(r["status"] == "fail" for r in rows)),
                                                   json.dumps({"checks": rows}), "")
            return subprocess.CompletedProcess(argv, 0, "ok\n", "")
        with mock.patch.object(update.time, "sleep"):
            return self.apply(run, svc_on=False)

    def test_settings_entry_from_an_older_version_upgrades(self):
        row = doctor._config_row("main-config", "settings_invalid", doctor.WARN, "agentj config validate --json")
        res = self.go([row, {"id": "work-root", "status": "warn", "summary": "~/coding"}])
        self.assertEqual((res["result"], res["reason"]), ("ok", "upgraded"))

    def test_unreadable_work_folder_upgrades_and_stays_visible(self):
        row = doctor._config_row("work-root", "root_unreadable", doctor.FAIL)
        res = self.go([row])
        self.assertEqual((res["result"], res["reason"]), ("ok", "upgraded"))
        self.assertIn("work-root", res["pending_checks"])

    def test_real_fault_names_a_sentence_in_the_result(self):
        row = doctor._config_row("main-config", "host_state_unreadable", doctor.FAIL)
        res = self.go([row])
        self.assertEqual((res["reason"], res["failed_checks"], res["config_reason"]),
                         ("doctor_failed", ["main-config"], "host_state_unreadable"))
        block = update.result_block(res)
        self.assertIn("config_reason: host_state_unreadable — " + update.MAIN_CONFIG_REASONS["host_state_unreadable"][0], block)

    def test_host_health_op_keeps_only_closed_config_reasons(self):
        rows = [{"id": "main-config", "status": "fail", "summary": "s", "config_reason": "identity_unbuildable"},
                {"id": "work-root", "status": "fail", "summary": "s", "config_reason": "/home/someone/private"}]
        with mock.patch.object(update, "install_kind", return_value={"kind": "uv", "where": "/fake", "legacy": False}), \
                mock.patch.object(update, "new_argv", return_value=["agentj"]):
            out = update.host_op(self.st, {"op": "health"}, {},
                                 run=lambda *a, **kw: subprocess.CompletedProcess([], 1, json.dumps({"checks": rows}), ""))
        self.assertEqual(out["checks"][0]["config_reason"], "identity_unbuildable")
        self.assertNotIn("config_reason", out["checks"][1])


if __name__ == "__main__":
    unittest.main()
