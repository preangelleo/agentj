"""vr-0332-integ2-1222 d: a link in the data-dir list (~/.nix-profile) never stops the fence from starting — with a crowded
HOME, or with a target under /tmp. The link cannot be swapped and the unit folders behind it stay read-only."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agentj import fence
from agentj.state import State


class LinkViews(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aj-links-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.d = pathlib.Path(tmp.name).resolve()
        self.home, self.rt = self.d / "home", self.d / "run"
        for folder in (".config/systemd/user", ".local/share/systemd/user", "work"):
            (self.home / folder).mkdir(parents=True)
        self.rt.mkdir()
        (self.home / ".dotfile").write_text("old")
        self.st = State(self.d / "state")
        self.st.init()
        self.alias = self.home / ".nix-profile"

    def profile(self, at):
        units = at / "share/systemd/user"
        units.mkdir(parents=True)
        (units / "own.service").write_text("original")
        self.alias.symlink_to(at)
        return units

    def argv(self, **env):
        return fence.bwrap_argv(self.st, str(self.home / "work"), home=str(self.home), runtime=str(self.rt),
                                environ={"XDG_RUNTIME_DIR": str(self.rt), **env})

    def linked(self):
        return self.argv(XDG_DATA_DIRS=f"{self.alias}/share:/usr/share")

    def run_in(self, a, script):
        return subprocess.run([*a, "/bin/sh", "-c", script], capture_output=True, text=True, timeout=60)

    def works(self):
        return bool(fence.bwrap_exe()) and self.run_in(self.argv(), "exit 0").returncode == 0

    def assert_held(self, a, units, *, visible=True):
        """In one real fence: the work folder is writable, the link and every unit folder are not."""
        tries = {"swap": f"mv '{self.alias}' '{self.alias}2'", "unlink": f"rm '{self.alias}'",
                 "relink": f"ln -sfn '{self.home}/work' '{self.alias}'",
                 "alias": f"echo x > '{self.alias}/share/systemd/user/own.service'",
                 "config": f"echo x > '{self.home}/.config/systemd/user/x.service'",
                 "local": f"echo x > '{self.home}/.local/share/systemd/user/x.service'"}
        if visible:
            tries.update(real=f"echo x > '{units}/own.service'", new=f"echo x > '{units}/x.service'",
                         folder=f"mv '{units}' '{units}2'")
        script = "".join(f"({cmd}) 2>/dev/null && echo {name}; " for name, cmd in tries.items())
        r = self.run_in(a, script + f"echo ok > '{self.home}/work/out'; echo new > '{self.home}/.dotfile'; echo started")
        self.assertEqual((r.returncode, r.stdout.split()), (0, ["started"]), r.stderr)
        self.assertEqual((self.home / "work/out").read_text(), "ok\n")
        self.assertEqual((self.home / ".dotfile").read_text(), "new\n")
        self.assertTrue(self.alias.is_symlink())
        self.assertEqual({p.name: p.read_text() for p in units.iterdir()}, {"own.service": "original"})
        for folder in (".config/systemd/user", ".local/share/systemd/user"):
            self.assertEqual(list((self.home / folder).iterdir()), [])

    def crowd(self, n=1100):
        for i in range(n):
            (self.home / f"note{i:04}.txt").write_text("")

    def test_crowded_home_starts(self):
        units = self.profile(self.home / ".local/state/nix/profiles/profile")
        self.crowd()
        a = self.linked()
        home = str(self.home)
        at = max(i for i in range(len(a) - 2) if a[i:i + 3] == ["--bind", home, home])
        self.assertIn(["--remount-ro", home], [a[i:i + 2] for i in range(at, len(a))], "the top level stays read-only")
        self.assertLess(len(a), 9000, "bubblewrap's own argument limit")
        if self.works():
            self.assert_held(a, units)
            r = self.run_in(a, f"ls '{home}' | wc -l; cat '{home}/note1099.txt' && echo x > '{home}/new'")
            self.assertEqual(r.stdout.split(), ["1101"], "every entry is still there")
            self.assertNotEqual(r.returncode, 0)

    def test_crowded_home_without_a_unit_folder_creates_none(self):
        self.profile(self.home / ".local/state/nix/profiles/profile")
        self.crowd()
        absent = self.home / "absent"
        a = self.argv(XDG_DATA_DIRS=f"{self.alias}/share:{absent}/share")
        if self.works():
            r = self.run_in(a, f"mkdir -p '{absent}/share/systemd/user' 2>/dev/null || echo refused")
            self.assertEqual((r.returncode, r.stdout.split()), (0, ["refused"]), r.stderr)
        self.assertFalse(absent.exists(), "neither the fence nor the Agent makes it on the host")

    def test_too_many_folders_still_refuse(self):
        self.profile(self.home / ".local/state/nix/profiles/profile")
        for i in range(2 * 1024 + 1):
            (self.home / f"d{i:04}").mkdir()
        with self.assertRaisesRegex(ValueError, "too large"):
            self.linked()

    def test_target_under_tmp_starts(self):
        other = tempfile.TemporaryDirectory(prefix="aj-nix-", dir="/tmp")
        self.addCleanup(other.cleanup)
        units = self.profile(pathlib.Path(other.name).resolve() / "store")
        for crowded in (False, True):
            with self.subTest(crowded=crowded):
                if crowded:
                    self.crowd()
                a = self.linked()
                target = str(units)
                self.assertFalse([x for x in a if x.startswith(target)], "nothing under the hidden /tmp comes back")
                if self.works():
                    self.assert_held(a, units, visible=False)
                    r = self.run_in(a, f"readlink '{self.alias}'; ls '{units}' 2>/dev/null; true")
                    self.assertEqual(r.stdout.split(), [os.readlink(self.alias)])

    def test_the_users_own_unit_folders_may_not_lead_there(self):
        """Review F2 stands, crowded or not: also for a folder the live manager reads, whatever the lists say."""
        other = tempfile.TemporaryDirectory(prefix="aj-nix-", dir="/tmp")
        self.addCleanup(other.cleanup)
        planted = pathlib.Path(other.name).resolve() / "planted"
        self.profile(planted)
        env = {"XDG_DATA_DIRS": f"{self.alias}/share"}
        read = [f"{self.alias}/share/systemd/user"]
        for crowded in (False, True):
            if crowded:
                self.crowd()
            with self.subTest(crowded=crowded, by="manager"), patch.object(fence, "_manager_unit_paths", return_value=read):
                with self.assertRaises(OSError):
                    self.argv(**env)
            for own in ({"XDG_DATA_HOME": f"{self.alias}/share"}, {"SYSTEMD_UNIT_PATH": read[0]}):
                with self.subTest(crowded=crowded, by=list(own)), self.assertRaises(OSError):
                    self.argv(**env, **own)
            self.argv(**env)                              # control: from the list alone it starts
        (self.home / ".config/environment.d").rmdir()
        (self.home / ".config/environment.d").symlink_to(planted)
        with self.assertRaises(OSError):
            self.argv()

    def test_link_deeper_in_the_profile_to_tmp_starts(self):
        other = tempfile.TemporaryDirectory(prefix="aj-nix-", dir="/tmp")
        self.addCleanup(other.cleanup)
        store = pathlib.Path(other.name).resolve() / "share"
        (store / "systemd/user").mkdir(parents=True)
        real = self.home / ".local/state/nix/profile"
        real.mkdir(parents=True)
        (real / "share").symlink_to(store)
        self.alias.symlink_to(real)
        a = self.linked()
        if self.works():
            r = self.run_in(a, f"mv '{self.alias}' '{self.alias}2' 2>/dev/null || echo held")
            self.assertEqual((r.returncode, r.stdout.split()), (0, ["held"]), r.stderr)


if __name__ == "__main__":
    unittest.main()
