"""0395: ~/.cache/agentj-upgrade owned by another account no longer refuses the upgrade — the 0.30.7 private-folder
fallback is reached (the ownership gate used to refuse first), and that folder is then neither read nor written.
Everything else the gate checks (program files, uv folders, entry point, state) refuses as before.

Fake home under TEST_TMP; another account's ownership is the `upgrade_owner.LSTAT` seam (no sudo, no chown); the release
key and the download are fixtures (no network, no installer)."""
import _hermetic  # noqa: F401,I001
import base64
import hashlib
import io
import os
import pathlib
import stat
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentj import auto_update, doctor, minisign, owned_paths, update, upgrade_owner
from agentj.state import State

V = "999.9.9"
ME = os.getuid()


@unittest.skipIf(os.name != "posix" or ME == 0, "needs a non-root POSIX account")
class Host(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="aj-0395b-", dir=os.environ.get("TEST_TMP"))
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(os.path.realpath(self.tmp.name)) / "Users" / "catherine"
        self.tool = self.home / ".local/share/uv/tools/agentj"
        (self.tool / "bin").mkdir(parents=True)
        (self.home / ".local/bin").mkdir(parents=True)
        self.entry = self.home / ".local/bin/agentj"
        self.entry.write_text("#!/bin/sh\n")
        self.cache = self.home / ".cache/agentj-upgrade"
        (self.cache / "upgrade-cache").mkdir(parents=True)
        (self.home / ".cache/uv").mkdir()
        self.private_tmp = self.home / "tmp"
        self.private_tmp.mkdir()
        self.foreign = set()                    # paths (and everything below) another account owns
        self.owner = 0
        env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
               "AGENTJ_STATE_DIR": str(self.home / ".local/state/agentj")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("UV_TOOL_BIN_DIR", "XDG_BIN_HOME", "UV_CACHE_DIR", "UV_TOOL_DIR", "XDG_DATA_HOME", "XDG_STATE_HOME",
                  "XDG_CACHE_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", auto_update.SCHEDULE_ENV):
            os.environ.pop(k, None)
        for target, name, value in ((upgrade_owner, "LSTAT", self.lstat), (upgrade_owner, "_user", lambda uid: "catherine"),
                                    (upgrade_owner, "HOME_OF", lambda uid: str(self.home)), (sys, "prefix", str(self.tool)),
                                    (tempfile, "tempdir", str(self.private_tmp))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.st = State()
        self.st.init(relay="ws://127.0.0.1:1")

    def lstat(self, path):
        real = os.lstat(path)
        path = os.path.normpath(str(path))
        fields = list(real)
        fields[4] = self.owner if any(path == r or path.startswith(r + os.sep) for r in self.foreign) else ME
        return os.stat_result(fields)

    def tree(self, root):
        return sorted(str(p.relative_to(root)) for p in pathlib.Path(root).rglob("*"))


class Gate(Host):
    def test_only_the_download_cache_is_exempt(self):
        inside = self.cache / "upgrade-cache" / "left-by-sudo.whl"
        inside.write_bytes(b"x")
        for owner in (0, ME + 1):
            for path in (self.cache, self.cache / "upgrade-cache", inside):
                with self.subTest(owner=owner, path=path.name):
                    self.foreign, self.owner = {str(path)}, owner
                    self.assertIsNone(upgrade_owner.blocked(gate=True))
                    full = upgrade_owner.blocked()                      # doctor and the fix line still name it
                    self.assertEqual(full["owner_kind"], "root" if owner == 0 else "other")
                    self.assertIn(str(self.cache), " ".join(full["paths"]))

    def test_everything_else_still_refuses(self):
        for path in (self.tool, self.tool.parent, self.tool.parent.parent, self.home / ".cache/uv", self.entry,
                     self.st.root, self.st.root / "host.log"):
            for also_cache in (False, True):
                with self.subTest(path=str(path.relative_to(self.home)), also_cache=also_cache):
                    if not path.exists():
                        path.write_text("")
                    self.foreign = {str(path)} | ({str(self.cache)} if also_cache else set())
                    own = upgrade_owner.blocked(gate=True)
                    self.assertEqual(own["owner_kind"], "root")
                    self.assertTrue(own["fix"].startswith("agentj sudo --why"))

    def test_exemption_is_the_inventory_entry_not_a_path_match(self):
        """A uv cache configured onto the same folder is still a uv folder: it refuses."""
        paths = [str(p) for p in owned_paths.inventory(str(self.home), os.environ, self.st.root)]
        self.assertEqual([paths[i] for i in upgrade_owner.GATE_FREE[:2]], [str(self.cache), str(self.cache / "upgrade-cache")])
        self.foreign = {str(self.cache)}
        with mock.patch.dict(os.environ, {"UV_CACHE_DIR": str(self.cache)}):
            self.assertIsNotNone(upgrade_owner.blocked(gate=True))

    def test_doctor_still_reports_a_foreign_cache(self):
        self.foreign = {str(self.cache)}
        with mock.patch.object(doctor, "_fenced", return_value=False):
            row = doctor.check_install_dir()
        self.assertEqual((row["id"], row["status"]), ("install-dir", "warn"))
        self.assertIn(str(self.cache), row["hint"])

    def test_foreign_tree(self):
        self.assertFalse(upgrade_owner.foreign_tree(self.cache))
        self.assertFalse(upgrade_owner.foreign_tree(self.home / "missing"))
        self.foreign = {str(self.cache / "upgrade-cache")}
        self.assertTrue(upgrade_owner.foreign_tree(self.cache))
        self.assertFalse(upgrade_owner.foreign_tree(self.cache, uid=0))
        self.foreign = set()
        self.assertTrue(upgrade_owner.foreign_tree(self.cache, limit=0), "too large to prove ours: treated as not ours")
        self.assertFalse(upgrade_owner.foreign_tree(self.cache, limit=1))
        self.assertIsNone(upgrade_owner._foreign_inside(str(self.cache), ME, self.lstat, 0), "the gate's own walk is unchanged")
        self.foreign = {str(self.cache)}
        self.assertTrue(upgrade_owner.foreign_tree(self.cache))


class Nightly(Host):
    def night(self):
        reached = []

        def no_download(st, version, **kw):
            reached.append(version)
            raise urllib.error.URLError("no network in this test")
        info = {"kind": "uv", "where": str(self.tool), "legacy": False}
        with mock.patch.object(update, "install_kind", return_value=info), \
                mock.patch.object(update, "new_argv", return_value=["agentj"]), \
                mock.patch.object(auto_update, "install_commands", return_value=[["uv", "tool", "install", "--force", "w"]]), \
                mock.patch("agentj.upgrade_diag.after_failure", side_effect=lambda st, res, **kw: res), \
                mock.patch("agentj.phone_update.release"), mock.patch("agentj.service_recovery.cleanup_job"):
            r = auto_update.run(self.st, check_fn=lambda: {"status": "newer", "latest": V}, cache=no_download,
                                runner=mock.Mock(), restart=lambda v: None)
        return r, reached

    def test_root_owned_cache_gets_past_the_gate(self):
        self.foreign = {str(self.cache)}
        r, reached = self.night()
        self.assertTrue(reached, "the worker went on to its own (state directory) cache")
        self.assertEqual(r["reason"], "download_failed")             # this test's fake network, not the gate
        self.assertNotIn("owner_kind", r)

    def test_root_owned_program_dir_is_still_refused(self):
        for also_cache in (False, True):
            with self.subTest(also_cache=also_cache):
                self.foreign = {str(self.tool.parent.parent)} | ({str(self.cache)} if also_cache else set())
                r, reached = self.night()
                self.assertEqual((r["result"], r["reason"], r["phase"]), ("failed", "not_owner", None))
                self.assertEqual(reached, [])
                self.assertTrue(r["fix"].startswith("agentj sudo --why"))
                self.assertEqual(str(self.cache) in r["fix"], also_cache)     # the fix line still covers the cache


class Manual(Host):
    def setUp(self):
        super().setUp()
        key, kid = Ed25519PrivateKey.generate(), b"abcdefgh"
        keys = {minisign.key_id_hex(kid): base64.b64encode(b"Ed" + kid + key.public_key().public_bytes_raw()).decode()}
        k = mock.patch.object(minisign, "keyring", return_value=keys)
        k.start()
        self.addCleanup(k.stop)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr(f"agentj-{V}.dist-info/METADATA", f"Name: agentj\nVersion: {V}\n")
        self.body = out.getvalue()
        digest = hashlib.sha256(self.body).hexdigest()
        comment = f"agentj-host/v1 version={V} sha256={digest}"
        sig = key.sign(hashlib.blake2b(self.body, digest_size=64).digest())
        self.signature = ("untrusted comment: fixture\n" + base64.b64encode(b"ED" + kid + sig).decode() + "\ntrusted comment: "
                          + comment + "\n" + base64.b64encode(key.sign(sig + comment.encode())).decode() + "\n")
        self.digest = digest
        self.calls = []
        orig = auto_update.cached_wheel
        c = mock.patch.object(auto_update, "cached_wheel", lambda st, v, **kw: orig(st, v, fetch=self.fetch, **kw))
        c.start()
        self.addCleanup(c.stop)
        self.info = {"kind": "pip", "where": str(self.tool)}

    def fetch(self, url, limit):
        self.calls.append(url)
        if url.split("?")[0].endswith(".sha256"):
            return (self.digest + "\n").encode()
        return self.signature.encode() if url.endswith(".minisig") else self.body

    def assert_private(self, wheel):
        self.assertTrue(str(wheel).startswith(str(self.private_tmp) + os.sep), wheel)
        self.assertEqual(pathlib.Path(wheel).read_bytes(), self.body)
        folder = pathlib.Path(wheel).parent.parent
        meta = folder.lstat()                                           # the fallback's own checks are unchanged
        self.assertEqual((meta.st_uid, stat.S_IMODE(meta.st_mode)), (os.geteuid(), 0o700))
        self.assertEqual(auto_update.signed_cached_bytes(State(folder), V), self.body)

    def test_root_owned_cache_upgrades_through_the_private_folder(self):
        """The folder is writable here (no real chown): nothing may be staged in it all the same."""
        for owner in (0, ME + 1):
            for path in (self.cache, self.cache / "upgrade-cache"):
                with self.subTest(owner=owner, path=path.name):
                    self.foreign, self.owner, self.calls = {str(path)}, owner, []
                    before = self.tree(self.cache)
                    plan = update.verified_plan(None, self.info, V)
                    self.assert_private(plan[-1][-1])
                    self.assertEqual(len(self.calls), 3)
                    self.assertEqual(self.tree(self.cache), before)

    def test_a_wheel_planted_in_the_foreign_cache_is_never_used(self):
        d = self.cache / "upgrade-cache"
        (d / f"agentj-{V}-py3-none-any.whl").write_bytes(self.body)     # even a validly signed one: fetched afresh
        (d / f"agentj-{V}-py3-none-any.verified.json").write_text(
            '{"sha256": "%s", "signed": true, "signature": %s}' % (self.digest, __import__("json").dumps(self.signature)))
        self.foreign, self.owner = {str(self.cache)}, ME + 1
        self.assert_private(update.verified_wheel(V))
        self.assertEqual(len(self.calls), 3)

    def test_a_cache_too_large_to_scan_goes_to_the_private_folder(self):
        for i in range(upgrade_owner.SCAN_MAX + 1):
            (self.cache / f"f{i}").touch()
        self.assert_private(update.verified_wheel(V))

    def test_own_cache_is_used_as_before(self):
        wheel = update.verified_wheel(V)
        self.assertEqual(wheel.parent, self.cache / "upgrade-cache")
        self.assertEqual(update.verified_wheel(V), wheel)
        self.assertEqual(len(self.calls), 3, "the second call is a cache hit")

    def test_root_owned_program_dir_is_still_refused_before_any_download(self):
        for path in (self.tool.parent.parent, self.entry, self.home / ".cache/uv", self.st.root):
            for also_cache in (False, True):
                with self.subTest(path=path.name, also_cache=also_cache):
                    self.foreign = {str(path)} | ({str(self.cache)} if also_cache else set())
                    before = self.tree(self.private_tmp)
                    with self.assertRaisesRegex(ValueError, "not_owner"):
                        update.verified_plan(None, self.info, V)
                    self.assertEqual(self.calls, [])
                    self.assertEqual(self.tree(self.private_tmp), before)


if __name__ == "__main__":
    unittest.main()
