"""0395 (a paid host refused `not_owner` every night for 22 days: no ticket, a notice that only said "原因：not_owner"):
the unattended refusal tells the owner the one repair step and reaches support once, as fixed fields.

Fake home under TEST_TMP; another account's ownership is the `upgrade_owner.LSTAT` seam (no sudo, no chown); fake support
channel, no network, no installer."""
import _hermetic  # noqa: F401,I001
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

from agentj import __version__, auto_update, owned_paths, support, update, upgrade_diag, upgrade_owner
from agentj.state import State

NEW = "999.9.9"
NEWER = "999.9.10"
ME = os.getuid()
USER = "catherine"
DAY = 24 * 3600


class Ch:
    signed, st = True, None

    def __init__(self):
        self.sent = []

    def send(self, f):
        self.sent.append(f)
        return 200, {"thread": "st_" + "M" * 22, "seq": 1}


class Host(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-0395-", dir=os.environ.get("TEST_TMP"))
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(os.path.realpath(self.tmp.name)) / "Users" / USER
        self.tool = self.home / ".local/share/uv/tools/agentj"
        (self.tool / "bin").mkdir(parents=True)
        (self.home / ".local/bin").mkdir(parents=True)
        self.entry = self.home / ".local/bin/agentj"
        self.entry.write_text("#!/bin/sh\n")
        self.cache = self.home / ".cache/agentj-upgrade"
        (self.cache / "upgrade-cache").mkdir(parents=True)
        self.foreign = set()                    # paths (and everything below) another account owns
        self.owner = 0
        env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
               "AGENTJ_STATE_DIR": str(self.home / ".local/state/agentj"), "XDG_CACHE_HOME": str(self.home / ".cache"),
               upgrade_diag.REPORT_ENV: ""}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("UV_TOOL_BIN_DIR", "XDG_BIN_HOME", "UV_CACHE_DIR", "UV_TOOL_DIR", "XDG_DATA_HOME", "XDG_STATE_HOME",
                  "CLAUDE_CONFIG_DIR", "CODEX_HOME", auto_update.SCHEDULE_ENV):
            os.environ.pop(k, None)
        for target, name, value in ((upgrade_owner, "LSTAT", self.lstat), (upgrade_owner, "_user", lambda uid: USER),
                                    (upgrade_owner, "HOME_OF", lambda uid: str(self.home)), (sys, "prefix", str(self.tool))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.st = State()
        self.st.init(relay="ws://127.0.0.1:1")
        self.paths = owned_paths.inventory(str(self.home), os.environ, self.st.root)

    def lstat(self, path):
        real = os.lstat(path)
        path = os.path.normpath(str(path))
        fields = list(real)
        fields[4] = self.owner if any(path == r or path.startswith(r + os.sep) for r in self.foreign) else ME
        return os.stat_result(fields)

    def night(self, latest=NEW, cache=None):
        """One unattended attempt from scratch (what the nightly / idle worker runs)."""
        def no_download(st, version, **kw):
            raise urllib.error.URLError("no network in this test")
        info = {"kind": "uv", "where": str(self.tool), "legacy": False}
        with mock.patch.object(update, "install_kind", return_value=info), \
                mock.patch.object(update, "new_argv", return_value=["agentj"]), \
                mock.patch.object(auto_update, "install_commands", return_value=[["uv", "tool", "install", "--force", "w"]]), \
                mock.patch("agentj.phone_update.release"), mock.patch("agentj.service_recovery.cleanup_job"):
            return auto_update.run(self.st, check_fn=lambda: {"status": "newer", "latest": latest},
                                   cache=cache or no_download, runner=mock.Mock(), restart=lambda v: None)

    def support(self, ch):
        return (mock.patch.object(support, "channel_for", return_value=ch), mock.patch.object(support, "remember"),
                mock.patch("agentj.privacy.local_identity", return_value=("Catherines-MacBook", USER)))


class Kinds(Host):
    def test_each_owned_path_has_one_closed_kind(self):
        service = self.paths[-1]
        cases = ((self.tool.parent.parent, ["program"]), (self.entry, ["entry"]), (self.st.root, ["state"]),
                 (self.cache, ["cache"]), (self.home / ".cache/uv", ["program"]),
                 (self.home / ".config/opencode/opencode.json", ["ai_config"]),
                 (self.home / ".claude/settings.json", ["ai_config"]), (service, ["service"]))
        for path, kinds in cases:
            with self.subTest(path=path.name):
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists():
                    path.write_text("")
                self.foreign = {str(path)}
                self.assertEqual(upgrade_owner.blocked()["kinds"], kinds)
        self.foreign = {str(self.entry), str(self.cache)}
        self.assertEqual(upgrade_owner.blocked()["kinds"], ["cache", "entry"])
        self.assertEqual(upgrade_diag.owner_paths(["cache", "entry", "/Us" "ers/x", USER]), "entry, cache")

    def test_kinds_follow_the_inventory_order(self):
        names = [("state", 3), ("cache", 2), ("program", 2), ("entry", 1), ("ai_config", 5)]
        self.assertEqual(list(upgrade_owner.KINDS), [k for k, n in names for _ in range(n)])
        p = [str(x) for x in self.paths]
        self.assertTrue(p[3].endswith("agentj-upgrade") and p[4].endswith("upgrade-cache"))
        self.assertTrue(p[5].endswith("/uv") and p[6].endswith("uv/tools") and p[7].endswith("bin/agentj"))
        self.assertTrue(p[8].endswith("settings.json") and p[12].endswith("opencode.jsonc"))
        self.assertTrue(all("net.agentj.host" in x or x.endswith("/jobs") for x in p[13:]))


class Notice(Host):
    def test_nightly_refusal_tells_the_owner_the_repair_step(self):
        self.foreign = {str(self.tool.parent.parent)}
        with mock.patch.object(upgrade_diag, "after_failure", side_effect=lambda st, res, **kw: res):
            r = self.night()
        self.assertEqual((r["result"], r["reason"], r["phase"], r["owner_kind"]), ("failed", "not_owner", None, "root"))
        zh, en = auto_update.notice(r, "zh"), auto_update.notice(r, "en")
        self.assertIn(upgrade_owner.sentence(r, "zh"), zh)             # the manual path's own guidance, word for word
        self.assertIn(upgrade_owner.sentence(r, "en"), en)
        self.assertIn("管理员密码卡", zh)
        self.assertIn("administrator-password card", en)
        self.assertIn(f"仍是 {__version__}", zh)
        self.assertIn(f"still on {__version__}", en)
        for text in (zh, en):                                           # the fix line (paths, account) stays out of the notice
            self.assertNotIn(USER, text)
            self.assertNotIn(str(self.home), text)
        self.assertEqual(auto_update.take_notice(self.st, "zh", harness=None), zh)

    def test_another_account_is_named_as_such(self):
        self.foreign, self.owner = {str(self.entry)}, ME + 1
        with mock.patch.object(upgrade_diag, "after_failure", side_effect=lambda st, res, **kw: res):
            r = self.night()
        self.assertEqual(r["owner_kind"], "other")
        self.assertIn("另一个账号", auto_update.notice(r, "zh"))
        self.assertIn("another account", auto_update.notice(r, "en"))

    def test_other_download_failures_keep_their_notice(self):
        with mock.patch.object(upgrade_diag, "after_failure", side_effect=lambda st, res, **kw: res):
            r = self.night()
        self.assertEqual(r["reason"], "download_failed")
        self.assertNotIn("管理员密码卡", auto_update.notice(r, "zh"))


class Receipt(Host):
    FIXED = {"from", "to", "result", "reason", "step", "owner_paths"}

    def nights(self, ch, *attempts):
        a, b, c = self.support(ch)
        with a, b, c:
            for at, latest in attempts:
                with mock.patch.object(upgrade_diag.time, "time", return_value=at):
                    r = self.night(latest)
                self.assertEqual(r["reason"], "not_owner")

    def test_one_fixed_field_receipt(self):
        self.foreign = {str(self.tool.parent.parent), str(self.entry)}
        ch = Ch()
        self.nights(ch, (1_800_000_000, NEW))
        self.assertEqual(len(ch.sent), 1)
        sent = ch.sent[0]
        self.assertNotIn("attach", sent)
        lines = sent["body"].split("\n")
        self.assertEqual(lines[0], upgrade_diag.META_HEAD)
        self.assertEqual(lines[1:], [f"from: {__version__}", f"to: {NEW}", "result: failed", "reason: not_owner",
                                     "step: download", "owner_paths: program, entry"])
        self.assertEqual({ln.split(": ", 1)[0] for ln in lines[1:]}, self.FIXED)
        self.assertTrue(support.metadata_ok(sent["body"]))
        for leak in (USER, "Catherines", str(self.home), "/", "agentj sudo", "chown", "root"):
            self.assertNotIn(leak, sent["body"])

    def test_receipt_names_only_what_refused_the_upgrade(self):
        """Security review note 2: paths that no longer refuse (download cache, OpenCode config) are not in the receipt."""
        opencode = self.home / ".config/opencode/opencode.json"
        opencode.parent.mkdir(parents=True)
        opencode.write_text("{}")
        self.foreign = {str(self.entry), str(self.cache), str(opencode)}
        self.assertEqual(upgrade_owner.blocked()["kinds"], ["ai_config", "cache", "entry"])     # doctor's view
        ch = Ch()
        self.nights(ch, (1_800_000_000, NEW))
        self.assertEqual(ch.sent[0]["body"].split("\n")[-1], "owner_paths: entry")
        self.foreign = {str(self.cache), str(opencode)}
        self.assertIsNone(upgrade_diag.owner_paths())

    def test_owner_paths_is_a_closed_form(self):
        ok = upgrade_diag.metadata_body({"from": "0.30.10", "to": NEW, "result": "failed", "reason": "not_owner",
                                         "step": "download", "owner_paths": "state, ai_config", "owner_kind": "root",
                                         "subreason": "internal_error", "exception_type": "ValueError",
                                         "fix": "agentj sudo -- chown -R -h catherine /Us" "ers/catherine/.cache"})
        self.assertTrue(support.metadata_ok(ok))
        self.assertEqual({ln.split(": ", 1)[0] for ln in ok.split("\n")[1:]}, self.FIXED)
        for bad in ("owner_paths: /Us" "ers/catherine", "owner_paths: catherine", "owner_paths: cache, state",
                    "owner_paths: state, state", "owner_paths: state,cache", "owner_paths: ", "owner_paths: uv"):
            with self.subTest(bad=bad):
                self.assertFalse(upgrade_diag.meta_line_ok(bad))
                self.assertFalse(support.metadata_ok(ok.replace("owner_paths: state, ai_config", bad)))

    def test_second_night_and_next_release_file_nothing_then_weekly(self):
        self.foreign = {str(self.st.root)}
        ch = Ch()
        t = 1_800_000_000
        self.nights(ch, (t, NEW), (t + 4 * 3600, NEW), (t + DAY - 60, NEW))
        self.assertEqual(len(ch.sent), 1, "the idle and the night attempt of one day: one receipt")
        self.nights(ch, (t + DAY + 60, NEWER), (t + 3 * DAY, NEWER), (t + 7 * DAY - 60, NEW))
        self.assertEqual(len(ch.sent), 1, "a newer release does not open another ticket for the same stuck host")
        self.nights(ch, (t + 7 * DAY + 60, NEWER), (t + 8 * DAY, NEWER))
        self.assertEqual(len(ch.sent), 2, "still stuck a week later: one more")
        self.assertIn("owner_paths: state", ch.sent[1]["body"].split("\n"))

    def test_reporting_switched_off_sends_nothing(self):
        self.foreign = {str(self.entry)}
        ch = Ch()
        with mock.patch.dict(os.environ, {upgrade_diag.REPORT_ENV: "off"}):
            self.nights(ch, (1_800_000_000, NEW))
        self.assertEqual(ch.sent, [])

    def test_manual_refusal_still_sends_nothing(self):
        self.foreign = {str(self.entry)}
        ch = Ch()
        res = {"from": __version__, "to": NEW, "result": "refused", "reason": "not_owner", "step": "download", "exit": 2}
        a, b, c = self.support(ch)
        with a, b, c:
            upgrade_diag.after_failure(self.st, update.owner_check(res), lang="zh")
        self.assertEqual(ch.sent, [])
        self.assertNotIn("support", res)
        self.assertIn("管理员密码卡", res["tell_owner"])

    def test_other_failures_keep_the_daily_key(self):
        a = {"from": "0.30.10", "to": NEW, "reason": "download_failed"}
        self.assertEqual(upgrade_diag.report_every(a), upgrade_diag.REPORT_EVERY)
        self.assertEqual(upgrade_diag.report_every({**a, "reason": "not_owner"}), upgrade_diag.SELF_INFLICTED_EVERY)
        self.assertFalse(upgrade_diag.same_failure(a, {**a, "to": NEWER}))
        self.assertTrue(upgrade_diag.same_failure({**a, "reason": "not_owner"}, {**a, "reason": "not_owner", "to": NEWER}))
        self.assertFalse(upgrade_diag.same_failure({**a, "reason": "not_owner"}, {**a, "reason": "not_owner", "from": "0.30.11"}))


if __name__ == "__main__":
    unittest.main()
