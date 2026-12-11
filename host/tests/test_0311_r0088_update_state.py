"""R-0088 (0.31.11): every route's successful upgrade refreshes auto-update.json — decision=upgraded, the version and
the route (auto / phone / terminal) — once the new version is read back; a failed, rolled-back or downgrading attempt
leaves the earlier decision as it was.

Before: a phone /update or a terminal `agentj update apply` that installed and restarted fine left auto-update.json at
the night worker's last word (`install_failed`, `no_newer`), which doctor and support then read.

Readback points (the new version itself records, so an older updater upgrading to this one is covered too):
- phone /update job → the new serve's receipt (phone-update-result.json, re-checked by doctor) → source "phone";
- terminal apply (in-process, no service) → upgraded.json marker → the new serve → source "terminal";
- terminal apply with a service → pending record → the new CLI's recovery worker writes the marker → the new serve;
- nightly / idle worker → auto_update.run after its own version + health readback → source "auto"; an older worker's
  `ok` result is reconciled by the new serve when it delivers the notice.
Isolation: temporary HOME / state / XDG; systemctl / launchctl / loginctl are PATH stubs; nothing is installed.
"""
import _hermetic  # noqa: F401
import json
import os
import pathlib
import pwd
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from agentj import __version__, auto_update, phone_update, service, service_recovery, update  # noqa: E402
from agentj.state import State  # noqa: E402

OLD = "0.1.0"
OK_ROWS = [{"id": "version", "status": "ok"}, {"id": "state", "status": "ok"}, {"id": "serve", "status": "ok"},
           {"id": "service", "status": "ok"}]
FAIL_ROWS = [r for r in OK_ROWS if r["id"] != "version"] + [{"id": "version", "status": "fail", "summary": "x"}]
INFO = {"kind": "uv", "where": "/fake", "legacy": False}
STALE = {"day": "2026-12-09", "attempted": False, "decision": "install_failed"}


class _Isolated:
    """Temporary HOME + state + XDG, PATH stubs for the service managers, a stale nightly record."""

    def isolate(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-r0088-")
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        real = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
        self.assertFalse((os.path.realpath(root) + os.sep).startswith(real + os.sep), "test HOME must not be the real home")
        stubs = root / "bin"
        stubs.mkdir()
        self.calls = root / "manager-calls.log"
        for tool in ("systemctl", "launchctl", "loginctl"):
            p = stubs / tool
            p.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{self.calls}"\nexit 1\n')
            p.chmod(0o755)
        env = mock.patch.dict(os.environ, {
            "HOME": str(root), "XDG_CONFIG_HOME": str(root / ".config"), "XDG_CACHE_HOME": str(root / ".cache"),
            "XDG_STATE_HOME": str(root / ".local/state"), "AGENTJ_STATE_DIR": str(root / "state"),
            "PATH": str(stubs) + os.pathsep + os.environ.get("PATH", "")})
        env.start()
        self.addCleanup(env.stop)
        self.assertNotEqual(os.path.realpath(os.environ["HOME"]), real)
        self.st = State()
        self.st.init(relay="ws://127.0.0.1:1")
        auto_update.write(self.st, dict(STALE))
        self.addCleanup(self.no_mutating_manager_call)

    def no_mutating_manager_call(self):
        text = self.calls.read_text() if self.calls.exists() else ""
        for word in (" start", " restart", " link", " enable", " load", " bootstrap", " kickstart"):
            self.assertNotIn(word, text)

    def rec(self):
        return auto_update.read(self.st)

    def assert_upgraded(self, source, frm=OLD, to=__version__):
        r = self.rec()
        self.assertEqual((r.get("decision"), r.get("version"), r.get("source"), r.get("upgraded_from")),
                         ("upgraded", to, source, frm), r)
        self.assertIsInstance(r.get("upgraded_at"), int)
        self.assertEqual((r.get("day"), r.get("attempted")), (STALE["day"], STALE["attempted"]),
                         "the nightly schedule fields are not touched")

    def assert_unchanged(self):
        r = self.rec()
        self.assertEqual(r.get("decision"), "install_failed", r)
        for k in ("version", "source", "upgraded_at", "upgraded_from"):
            self.assertNotIn(k, r)


class NewServe(_Isolated, unittest.IsolatedAsyncioTestCase):
    """The restarted (new) serve's startup receipt is the readback for the phone and terminal routes."""

    def setUp(self):
        self.isolate()
        from agentj.serve import Host
        for p in (mock.patch("agentj.update.web_state", return_value="older"),
                  mock.patch("agentj.service.sweep_jobs", return_value=[]),
                  mock.patch.object(service, "status", return_value={"kind": "systemd", "installed": True, "active": "active"}),
                  mock.patch.object(service, "legacy_status", return_value={"installed": False})):
            p.start()
            self.addCleanup(p.stop)
        self.h = Host(self.st)
        self.h.cmd_card = mock.Mock()
        self.h._post = mock.Mock()
        self.h.cmd_turn = mock.Mock(return_value=1)

    async def notice(self, rows=OK_ROWS):
        with mock.patch("agentj.doctor.run", return_value=rows):
            await self.h.upgraded_notice()

    # --- phone /update -------------------------------------------------------------------------------------------
    def phone_result(self, **kw):
        rec = {"from": OLD, "to": __version__, "result": "ok", "reason": "upgraded", "counts": [4, 0, 0], **kw}
        self.st.write_private(self.st.root / phone_update.RESULT, json.dumps(rec).encode())

    async def test_phone_update_reads_back_upgraded(self):
        self.phone_result()
        await self.notice()
        self.assert_upgraded("phone")

    async def test_phone_update_failing_doctor_is_not_upgraded(self):
        self.phone_result()
        await self.notice(FAIL_ROWS)
        self.assert_unchanged()

    async def test_phone_update_failure_is_not_upgraded(self):
        self.phone_result(result="failed", reason="install_failed", to="99.0.0")
        await self.notice()
        self.assert_unchanged()

    async def test_phone_update_rollback_is_not_upgraded(self):
        self.phone_result(result="rolled_back", reason="service_restart_failed", to="99.0.0", rollback="ok")
        await self.notice()
        self.assert_unchanged()

    # --- terminal `agentj update apply` ----------------------------------------------------------------------------
    def terminal_apply(self, version_seen):
        def run(argv, **kw):
            if argv[-1] == "--version":
                return subprocess.CompletedProcess(argv, 0, f"agentj {version_seen}", "")
            if argv[-2:] == ["doctor", "--json"]:
                return subprocess.CompletedProcess(argv, 0, json.dumps({"checks": OK_ROWS}), "")
            return subprocess.CompletedProcess(argv, 0, "ok\n", "")
        with mock.patch.object(update, "__version__", OLD), mock.patch.object(update, "install_kind", return_value=INFO), \
                mock.patch.object(update, "new_argv", return_value=["agentj"]), mock.patch.object(update, "writable", return_value=True):
            return update.apply(self.st, __version__, plan_fn=lambda st, info, target: update.commands(info, target),
                                check_fn=lambda: {"status": "newer", "latest": __version__}, run=run, svc_on=False,
                                rollback_fn=lambda st: None, fenced=False)

    async def test_terminal_apply_reads_back_upgraded(self):
        res = self.terminal_apply(__version__)
        self.assertEqual((res["result"], res["reason"]), ("ok", "upgraded"))
        await self.notice()
        self.assert_upgraded("terminal")

    async def test_terminal_apply_wrong_version_is_not_upgraded(self):
        res = self.terminal_apply(OLD)
        self.assertEqual(res["reason"], "not_upgraded")
        await self.notice()
        self.assert_unchanged()

    async def test_terminal_apply_with_service_reads_back_upgraded(self):
        """With a service the old CLI only writes the pending record; the new CLI's recovery worker restarts, reads the
        live version back and writes the marker; the new serve records it."""
        update.write_pending(self.st, OLD, __version__, INFO, None)
        with mock.patch.object(service_recovery, "process_version", return_value=__version__), \
                mock.patch.object(service_recovery, "restart_siblings", return_value=[]), \
                mock.patch.object(service_recovery, "cleanup_job"):
            rc = service_recovery.run(self.st, __version__, timeout=0.4, install=lambda st: None,
                                      status=lambda: {"active": "active"}, ready=lambda st: "idle")
        self.assertEqual(rc, 0)
        await self.notice()
        self.assert_upgraded("terminal")

    async def test_terminal_marker_failing_doctor_is_not_upgraded(self):
        update.write_marker(self.st, OLD, __version__)
        await self.notice(FAIL_ROWS)
        self.assert_unchanged()

    async def test_downgrade_or_foreign_marker_is_not_upgraded(self):
        for frm, to in (("999.0.0", __version__), (OLD, "99.0.0"), (None, __version__)):
            with self.subTest(frm=frm, to=to):
                update.write_marker(self.st, frm, to)
                await self.notice()
                self.assert_unchanged()


class Nightly(_Isolated, unittest.TestCase):
    """The auto worker records its own verified success; a failure / rollback does not."""

    def setUp(self):
        self.isolate()
        from test_p83_auto_update import Worker
        self.worker = Worker("test_full_install_verify_restart_and_persisted_result")
        self.worker.st, self.worker.tmp = self.st, self.tmp

    def test_auto_worker_reads_back_upgraded(self):
        r = self.worker.run_worker()
        self.assertEqual(r["result"], "ok")
        self.assert_upgraded("auto", frm=__version__, to="99.0.0a1")

    def test_auto_worker_rollback_is_not_upgraded(self):
        r = self.worker.run_worker(fail=True)
        self.assertEqual(r["result"], "rolled_back")
        self.assertNotEqual(self.rec().get("decision"), "upgraded")
        self.assertNotIn("source", self.rec())

    def test_older_worker_ok_is_reconciled_by_the_new_serve(self):
        """An older (pre-R-0088) worker left only result=ok + decision=verified; the new version's notice reconciles."""
        rec = {**STALE, "decision": "verified", "notice_pending": True, "result_at": int(time.time()),
               "result": {"from": OLD, "to": __version__, "result": "ok", "reason": "upgraded", "attempt": "a" * 32}}
        auto_update.write(self.st, rec)
        self.assertIsNotNone(auto_update.take_notice(self.st, harness=None))
        self.assert_upgraded("auto")

    def test_older_worker_failure_is_not_reconciled(self):
        rec = {**STALE, "notice_pending": True, "result_at": int(time.time()),
               "result": {"from": __version__, "to": "99.0.0", "result": "rolled_back", "reason": "uv_failed"}}
        auto_update.write(self.st, rec)
        auto_update.take_notice(self.st, harness=None)
        self.assert_unchanged()


if __name__ == "__main__":
    unittest.main()
