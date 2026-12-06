"""0.31.1: the package stays installable by the 0.30.51 / 0.30.52 updaters already in the field.

Fleet 12-04: CpCy3Z (0.30.51 → 0.30.95) and YWUoIR (0.30.52 → 0.31.0) stopped with install_artifact_changed. Those
updaters cannot be changed. Before installing they run their own package checks on the downloaded wheel:

- lock_for:  agentj/upgrade.lock at most 2 MB, its SHA-256 equal to repair-sources.json `host_lock_sha256`;
- catalog:   every wheel row a files.pythonhosted.org CDN URL with a sha256 hash and a size up to 100 MB;
- selection: every dependency carries a wheel (they never build an sdist).

This file loads that exact code out of the signed 0.30.51 / 0.30.52 wheels in /dl (digest and release signature
checked first) and runs it on this tree's package files, so a lock or packaging change that would strand those hosts
fails here, in the upgrade-recovery gate, before a release.

Their own fault is pinned too, because no package can meet it: they write the rollback dependency cache of the
running version with the process umask (0664 under Ubuntu's 002) and then refuse those files, before reading anything
from the target. The phone card's one line (web/public/js/old-updater-line.js) is the repair; it must tighten the store
those updaters actually use and re-run their own apply. The live run of both versions is .jarvis/old_installer_matrix.py.
"""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import tomllib
import unittest
import zipfile

from _testtmp import TEST_TMP

AJ = Path(__file__).resolve().parents[2]
HOST = AJ / "host"
DL = AJ / "site/public/dl"
LINE = AJ / "web/public/js/old-updater-line.js"
SOURCES = ("0.30.51", "0.30.52")
CURRENT_FILES = ("agentj/upgrade.lock", "agentj/repair-sources.json")


def _version(name):
    m = re.fullmatch(r"agentj-(\d+)\.(\d+)\.(\d+)-py3-none-any\.whl", name)
    return tuple(map(int, m.groups())) if m else None


def signed_wheel(version):
    """The published bytes, anchored to their digest file and the release signature before any code is loaded."""
    from agentj import minisign
    path = DL / f"agentj-{version}-py3-none-any.whl"
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if (DL / (path.name + ".sha256")).read_text().split()[0] != digest:
        raise AssertionError(f"{version}: /dl wheel differs from its digest file")
    identity = minisign.verify(payload, Path(str(path) + ".minisig").read_text(), minisign.keyring("release"))
    if identity != f"agentj-host/v1 version={version} sha256={digest}":
        raise AssertionError(f"{version}: not the signed release")
    return payload


def current_package():
    """This tree's package files as the wheel carries them (both are shipped verbatim), plus its Requires-Dist."""
    project = tomllib.loads((HOST / "pyproject.toml").read_text())["project"]
    metadata = "Metadata-Version: 2.4\nName: agentj\nVersion: 0.0.0\n" + "".join(
        f"Requires-Dist: {r}\n" for r in project.get("dependencies", []))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in CURRENT_FILES:
            archive.writestr(name, (HOST / name).read_bytes())
        archive.writestr("agentj-0.0.0.dist-info/METADATA", metadata)
    return buffer.getvalue()


HAVE_SOURCES = all((DL / f"agentj-{v}-py3-none-any.whl").is_file() for v in SOURCES)
NO_SOURCES = "the signed 0.30.5x wheels live in the release tree's /dl, not in the public export"


class OldCode(unittest.TestCase):
    """The 0.30.51 / 0.30.52 updater modules, loaded from their signed wheels (no tests of its own)."""
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="oldinst-", dir=TEST_TMP))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.old = {}
        for version in SOURCES:
            payload = signed_wheel(version)
            folder = self.tmp / version / "agentj"
            folder.mkdir(parents=True)
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                for name in ("upgrade_wheels.py", "auto_update.py", "cli.py", "upgrade.lock"):
                    (folder / name).write_bytes(archive.read("agentj/" + name))
            spec = importlib.util.spec_from_file_location(f"old_upgrade_wheels_{version.replace('.', '_')}",
                                                          folder / "upgrade_wheels.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)   # stdlib-only at import time; nothing from this tree
            self.old[version] = (module, folder)

    def package_file(self, payload, name="agentj-0.0.0-py3-none-any.whl"):
        path = self.tmp / name
        path.write_bytes(payload)
        return path


@unittest.skipUnless(HAVE_SOURCES, NO_SOURCES)
class OldInstallerAcceptsThisPackage(OldCode):
    def check(self, payload, label):
        lock = zipfile.ZipFile(io.BytesIO(payload)).read("agentj/upgrade.lock")
        rows = [w for p in tomllib.loads(lock.decode())["package"] for w in p.get("wheels", [])]
        for version, (old, _) in self.old.items():
            with self.subTest(source=version, target=label):
                wheel = self.package_file(payload)
                data = old.lock_for(wheel)
                self.assertEqual(data, lock, "the old updater fell back to its own lock or refused this one")
                entries = old.catalog(data)
                self.assertEqual(len(entries), len(rows), "two wheel rows share a file name")
                packages = tomllib.loads(data.decode())["package"]
                self.assertEqual([p["name"] for p in packages if p["name"] != "agentj" and not p.get("wheels")], [],
                                 "the old updater cannot install a dependency without a wheel")

    def test_this_tree_passes_the_old_package_checks(self):
        self.check(current_package(), "tree")

    def test_the_newest_published_wheel_passes_the_old_package_checks(self):
        newest = max((p for p in DL.glob("agentj-*-py3-none-any.whl") if _version(p.name)), key=lambda p: _version(p.name))
        version = ".".join(map(str, _version(newest.name)))
        self.assertGreater(_version(newest.name), (0, 30, 52))
        self.check(signed_wheel(version), version)

    def test_each_rule_of_the_old_check_is_live(self):
        """Negative controls: the loaded code still refuses what it refused in the field."""
        good = current_package()
        def rewrite(lock=None, sources=None):
            buffer = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(good)) as src, zipfile.ZipFile(buffer, "w") as dst:
                for item in src.infolist():
                    body = src.read(item)
                    if item.filename == "agentj/upgrade.lock" and lock is not None:
                        body = lock
                    if item.filename == "agentj/repair-sources.json" and sources is not None:
                        body = sources
                    dst.writestr(item.filename, body)
            return buffer.getvalue()
        lock = (HOST / "agentj/upgrade.lock").read_bytes()
        sha = hashlib.sha256(lock).hexdigest()
        off_cdn = re.sub(rb'https://files\.pythonhosted\.org/(packages/[^"]+\.whl")', rb"https://example.com/\1", lock, count=1)
        too_big = re.sub(rb'(\.whl", hash = "sha256:[0-9a-f]{64}", size = )\d+', rb"\g<1>100000001", lock, count=1)
        self.assertNotEqual((off_cdn, too_big), (lock, lock))
        for version, (old, _) in self.old.items():
            with self.subTest(source=version):
                with self.assertRaisesRegex(ValueError, "install_artifact_changed"):
                    old.lock_for(self.package_file(rewrite(lock=lock + b"\n")))
                for bad in (off_cdn, too_big):
                    data = old.lock_for(self.package_file(rewrite(
                        lock=bad, sources=json.dumps({"host_lock_sha256": hashlib.sha256(bad).hexdigest()}).encode())))
                    with self.assertRaisesRegex(ValueError, "install_artifact_changed"):
                        old.catalog(data)
                self.assertEqual(old.lock_for(self.package_file(rewrite(
                    sources=json.dumps({"host_lock_sha256": sha}).encode()))), lock)


@unittest.skipUnless(HAVE_SOURCES, NO_SOURCES)
class OldInstallerOwnFault(OldCode):
    """Why a phone line, not a package: their rollback cache under umask 002 is refused by their own check."""

    def house(self, mode):
        dep = b"dependency wheel bytes"
        name = "dep-1.0-py3-none-any.whl"
        entries = {name: {"hash": "sha256:" + hashlib.sha256(dep).hexdigest(), "size": len(dep)}}
        folder = Path(tempfile.mkdtemp(dir=self.tmp))
        folder.chmod(0o700)
        (folder / name).write_bytes(dep)
        (folder / name).chmod(mode)
        return folder, entries

    def test_group_writable_cache_is_refused_by_the_old_code_and_a_tightened_one_is_not(self):
        for version, (old, _) in self.old.items():
            with self.subTest(source=version):
                folder, entries = self.house(0o664)
                with self.assertRaisesRegex(ValueError, "install_artifact_changed"):
                    old.verify_local(folder, entries)
                (folder / next(iter(entries))).chmod(0o644)   # what `chmod -R go-w` leaves
                old.verify_local(folder, entries)

    def test_old_writer_follows_the_process_umask(self):
        for version, (_, folder) in self.old.items():
            with self.subTest(source=version):
                source = (folder / "upgrade_wheels.py").read_text()
                self.assertIn("(staged / name).write_bytes(body)", source)       # no explicit mode: 0666 & ~umask
                self.assertNotIn("os.umask", source)

    def test_the_card_line_tightens_the_store_those_updaters_use(self):
        line, = re.findall(r"^export const OLD_UPDATER_FIX = '([^']+)';$", LINE.read_text(), re.M)
        for version, (_, folder) in self.old.items():
            with self.subTest(source=version):
                wheels = (folder / "upgrade_wheels.py").read_text()
                auto = (folder / "auto_update.py").read_text()
                cli = (folder / "cli.py").read_text()
                self.assertIn("store = pin.path.parent / 'dependencies'", wheels)
                self.assertIn("ARTIFACTS = 'install-artifacts'", auto)
                self.assertRegex(cli, r'"--yes"')
        self.assertEqual(line, "( umask 077; chmod -R go-w ~/.local/state/agentj/install-artifacts/dependencies; "
                               "agentj update apply --yes )")


if __name__ == "__main__":
    unittest.main()
