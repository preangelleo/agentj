"""vr-cloud-small-tail-1223, the independent security review: one test (or more) for each finding, all against the real code."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from agentj import accounts, auth_rescue as ar, auto_update, bounded_plan, claude_auth, cloud, code_leave, instance  # noqa: E402
from agentj import local_record as lr, local_relink as rl  # noqa: E402
from agentj.state import State  # noqa: E402
import test_p258_auth_rescue as base  # noqa: E402
import test_vr_small_tail_code_leave_1223 as leave  # noqa: E402
import test_vr_small_tail_marker_1223 as marker  # noqa: E402

OLD, NEW = leave.OLD, leave.NEW
STAGE, SAVED = ".record-" + "a" * 24, "record-" + "k" * 24

# argv: state folder, control plane. A disk with no room at all: a real 256K tmpfs, filled to the last byte, the last block
# of the log included. Runs in a private mount namespace.
FULL = """
import os,sys,pathlib,shutil,subprocess,errno
small=pathlib.Path(sys.argv[1]);api=sys.argv[2]
subprocess.run(['mount','-t','tmpfs','-o','size=256k','full',str(small)],check=True)
from agentj import cloud,code_leave
from agentj.state import State
os.environ['AGENTJ_STATE_DIR']=str(small/'state');st=State(small/'state');st.init(relay='ws://127.0.0.1:1')
cloud.write_cloud(st,{'api':api,'host_id':'A'*22,'tenant':{'slug':'acme-co','name':'Acme'},'linked_at':1,'last_seq':0,'via':'code'})
st.log_path.write_bytes(b'x'*4095+b'\\n')
f=os.open(small/'fill',os.O_WRONLY|os.O_CREAT,0o600)
for size in (4096,1):
    try:
        while True:os.write(f,b'\\0'*size)
    except OSError as e:assert e.errno==errno.ENOSPC
try:st.log('x')
except OSError as e:print('log',e.errno)
print(code_leave.unlink(st,cloud.read_cloud(st)),st.cloud_path.exists())
"""
# The same through the kernel's file size limit, for computers that do not let a user mount anything.
LIMIT = """
import resource,signal,sys
from agentj import cloud,code_leave
from agentj.state import State
st=State();link=cloud.read_cloud(st)
signal.signal(signal.SIGXFSZ,signal.SIG_IGN);resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))
print(code_leave.unlink(st,link),st.cloud_path.exists())
"""


class Unlink(leave.CodeLeave):
    def child(self, *argv):
        r = subprocess.run(argv, cwd=HERE.parent, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return r.stdout.split()

    def test_m1_no_write_possible_still_unlinks(self):
        cp = leave.Cloud()
        cp.down()
        self.link(cp)
        self.assertEqual(self.child(sys.executable, "-c", LIMIT), ["failed", "False"])     # offline, and it could not be noted
        self.assertFalse(self.st.cloud_path.exists())
        with leave.Cloud() as cp:                                                           # online: told all the same
            self.link(cp)
            self.assertEqual(self.child(sys.executable, "-c", LIMIT), ["left", "False"])
            self.assertEqual(cp.hosts, {OLD: False})

    def test_m1_a_disk_that_is_really_full_still_unlinks(self):
        jail = ["unshare", "-Urm"]
        if subprocess.run([*jail, "true"], capture_output=True).returncode:
            return self.test_m1_no_write_possible_still_unlinks()                           # no user namespaces here
        small = pathlib.Path(self.dir) / "small"
        small.mkdir()
        cp = leave.Cloud()
        cp.down()
        self.assertEqual(self.child(*jail, sys.executable, "-c", FULL, str(small), cp.url), ["log", "28", "failed", "False"])

    def test_m1_the_command_itself_ends_well_when_the_log_cannot_be_written(self):
        """The owner's `agentj unlink`, whole."""
        code = LIMIT.split("print(")[0].replace("st=State();link=cloud.read_cloud(st)", "from agentj import cli") + "sys.argv=['agentj','unlink'];cli.main()"
        with leave.Cloud() as cp:
            self.link(cp)
            with leave.OwnerUV(self.st):
                self.assertIn("已经把这台Agent", self.child(sys.executable, "-c", code))      # after the line about the local record
            self.assertEqual((cp.hosts, self.st.cloud_path.exists()), ({OLD: False}, False))

    def test_l1_a_row_with_another_address_never_signs_off_the_binding_in_use(self):
        with leave.Cloud() as here, leave.Cloud() as elsewhere:
            self.link(here)
            self.st.write_private(self.st.root / "code_leave_pending.json",
                                  json.dumps([{"api": elsewhere.url, "host_id": OLD, "slug": "acme-co"}]).encode())
            self.assertEqual((code_leave.waiting(self.st), code_leave.flush(self.st)), (False, {}))
            self.assertEqual((here.notices, elsewhere.notices), ([], []))

    def test_q5_an_address_that_is_no_account_page_is_never_asked(self):
        rows = [{"api": api, "host_id": OLD, "slug": "acme-co"} for api in ("http://example.com", "https://u:p@example.com", "file:///etc", "x", 7, None)]
        self.st.write_private(self.st.root / "code_leave_pending.json", json.dumps(rows).encode())
        with mock.patch.object(code_leave, "tell", side_effect=AssertionError("asked")):
            self.assertEqual((code_leave.pending(self.st), code_leave.waiting(self.st), code_leave.flush(self.st)), ([], False, {}))

    def test_l2_not_found_is_said_as_it_is(self):
        with leave.Cloud() as cp:
            self.link(cp)
            cp.script = [(404, {"error": "not_found"})]
            out = self.unlink()
            self.assertTrue(cp.hosts[OLD])                                                  # still listed there
            for words in ("已删掉这台Agent J 主机上的账号记录", "没有找到这台主机的绑定", "请主人打开账号页核对", "check the account page"):
                self.assertIn(words, out)
            self.assertNotIn("已经把这台Agent J 主机移出账号", out)
            self.assertNotIn("was taken out of the account", out)

    def test_l10_another_binding_than_the_confirmed_one_is_left_alone(self):
        with leave.Cloud() as cp:
            self.link(cp)
            confirmed = cloud.read_cloud(self.st)
            for change in ({"host_id": NEW}, {"linked_at": 2}, {"via": "seat"}):
                cloud.write_cloud(self.st, {**confirmed, **change})
                before = self.st.cloud_path.read_bytes()
                self.assertEqual(code_leave.unlink(self.st, confirmed), "changed", change)
                self.assertEqual((self.st.cloud_path.read_bytes(), self.waiting(), cp.notices), (before, [], []))
            cloud.write_cloud(self.st, {**confirmed, "last_seq": 9})                        # a report went out meanwhile: the same binding
            self.assertEqual(code_leave.unlink(self.st, confirmed), "left")

    def test_l10_the_command_says_that_nothing_was_unlinked(self):
        code = ("import sys\nfrom unittest import mock\nfrom agentj import cli,code_leave,cloud\nfrom agentj.state import State\n"
                "real=code_leave.unlink\ndef late(st,link):\n cloud.write_cloud(st,{**link,'host_id':'B'*22});return real(st,link)\n"
                "code_leave.unlink=late\nsys.argv=['agentj','unlink'];cli.main()")
        with leave.Cloud() as cp:
            self.link(cp)
            with leave.OwnerUV(self.st):
                r = subprocess.run([sys.executable, "-c", code], cwd=HERE.parent, env=self.env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("nothing unlinked", r.stderr)
            self.assertEqual((cloud.read_cloud(self.st)["host_id"], cp.notices, self.waiting()), (NEW, [], []))


# argv: state folder, socket?, hidden?, workspace, lock. An older host with a state folder of its own that is recording: it
# listens on its control socket, holds only its own lock, and (like serve) does not let others see which files it has open.
OTHER = """
import fcntl,os,pathlib,socket,sys
from agentj import fence
work=os.open(sys.argv[4],os.O_RDONLY)
root=pathlib.Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True);s=None
if sys.argv[2]=='socket':s=socket.socket(socket.AF_UNIX);s.bind(str(root/'control.sock'));s.listen()
lock=root/sys.argv[5];lock.parent.mkdir(parents=True,exist_ok=True)
f=os.open(lock,os.O_RDWR|os.O_CREAT,0o600);fcntl.flock(f,fcntl.LOCK_EX)
if sys.argv[3]=='hidden':fence.no_dump()
print('ready',flush=True);sys.stdin.read()
"""


class Sweep(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="aj-rv-", dir="/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.home, True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.st = State(self.home / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        self.root = self.home / ".agentj-local"
        self.root.mkdir(mode=0o700)
        self.backup = self.root / "record-backups"
        # Only the processes a test starts: whatever else runs on this computer must not decide a result.
        self.pids, self.disk, real = {os.getpid()}, None, pathlib.Path.read_text

        def read_text(path, *a, **k):
            text = real(path, *a, **k)
            if str(path) != "/proc/locks":
                return text
            rows = [r.split() for r in text.splitlines()]
            rows = [r for r in rows if r[1] != "->" and int(r[4]) in self.pids]
            for r in rows if self.disk else ():
                r[5] = self.disk + ":" + r[5].rsplit(":", 1)[1]
            return "\n".join(map(" ".join, rows))
        locks = mock.patch.object(pathlib.Path, "read_text", read_text)
        locks.start()
        self.addCleanup(locks.stop)

    def stage(self, name=STAGE):
        p = self.root / name
        p.mkdir(mode=0o700)
        (p / "README.md").write_bytes(b"ou")
        return p

    def sweep(self):
        fd = os.open(self.root, lr.DIR)
        try:
            return lr.sweep(self.st, fd, self.root, {"README.md": b"ours\n"})
        finally:
            os.close(fd)

    def swapped(self, again=False):
        """The owner's folder takes the place of the checked one right before the move (and, `again`, the name is taken after)."""
        stage, mine, real = self.stage(), self.home / "mine", bounded_plan._rename_exclusive
        mine.mkdir()
        (mine / "diary.txt").write_text("mine\n")

        def rename(*a):
            stage.rename(self.root / "aside")
            mine.rename(stage)
            real(*a)
            if again:
                stage.mkdir()
        return mock.patch.object(bounded_plan, "_rename_exclusive", rename)

    def test_l4_a_folder_that_was_not_the_checked_one_goes_back_and_is_named(self):
        with self.swapped():
            moved, kept = self.sweep()
        self.assertEqual((moved, kept), ([], [{"path": str(self.root / STAGE), "reason": "changed_while_moving"}]))
        self.assertEqual((self.root / STAGE / "diary.txt").read_text(), "mine\n")
        self.assertFalse((self.backup / SAVED).exists())

    def test_l4_what_cannot_go_back_is_named_where_it_is(self):
        with self.swapped(again=True):
            moved, kept = self.sweep()
        self.assertEqual(moved, [])
        self.assertIn({"path": str(self.backup / SAVED), "reason": "changed_while_moving"}, kept)
        self.assertEqual((self.backup / SAVED / "diary.txt").read_text(), "mine\n")
        self.assertEqual(self.sweep()[0], [], "never called this program's own later")

    def test_l4_the_placeholder_of_an_unregistered_number_too(self):
        slot, mine, real = self.root / "features/f1", self.home / "mine", bounded_plan._rename_exclusive
        slot.mkdir(parents=True)
        mine.mkdir()
        (mine / "diary.txt").write_text("mine\n")
        fd = os.open(self.root, lr.DIR)
        self.addCleanup(os.close, fd)
        info = slot.stat()

        def rename(*a):
            slot.rename(self.root / "aside")
            mine.rename(slot)
            real(*a)
        with mock.patch.object(bounded_plan, "_rename_exclusive", rename), self.assertRaises(lr.Refused) as e:
            lr.set_aside(self.st, fd, "features", "f1", [info.st_dev, info.st_ino])
        self.assertEqual((e.exception.details["residue"], e.exception.details["reason"]), (str(slot), "changed_while_moving"))
        self.assertEqual((slot / "diary.txt").read_text(), "mine\n")

    def test_s3_links_are_not_followed(self):
        mine = self.home / "mine"
        mine.mkdir()
        (mine / "README.md").write_bytes(b"ou")
        mine.chmod(0o700)
        (self.root / STAGE).symlink_to(mine)
        self.assertEqual(self.sweep(), ([], [{"path": str(self.root / STAGE), "reason": "unreadable_content"}]))
        (self.root / STAGE).unlink()
        self.stage()
        self.backup.symlink_to(mine)
        self.assertEqual(self.sweep(), ([], [{"path": str(self.root / STAGE), "reason": "move_failed"}]))
        self.assertEqual([p.name for p in mine.iterdir()], ["README.md"])

    def other(self, *how, workspace=None, place=None, lock="local-patches.lock"):
        """A second host, holding its lock (recording, unless another one is named) until the block ends."""
        @contextlib.contextmanager
        def run():
            root = str(place or tempfile.mkdtemp(prefix="elsewhere-", dir=self.home) + "/agentj")
            p = subprocess.Popen([sys.executable, "-c", OTHER, root, *how, str(workspace or self.root), lock], cwd=HERE.parent,
                                 env={**os.environ, "PYTHONPATH": str(HERE.parent)}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            self.pids.add(p.pid)
            try:
                self.assertEqual(p.stdout.readline(), "ready\n")
                yield
            finally:
                p.communicate("")
        return run()

    def kept(self, stage, reason="in_use"):
        self.assertEqual(self.sweep(), ([], [{"path": str(stage), "reason": reason}]))

    def moves(self):
        """A fresh leftover goes to the backups."""
        self.stage()
        got = self.sweep()
        for left in list(self.root.iterdir()):
            shutil.rmtree(left) if left.is_dir() else left.unlink()
        self.assertEqual(got, ([str(self.backup / SAVED)], []))

    def test_r1_a_lock_below_a_state_folder_is_no_record(self):
        for lock in ("browser/start.lock", "a/b/c.lock", "preferences.lock"):
            with self.subTest(lock), self.other("socket", "hidden", lock=lock):
                self.moves()
                with self.other("socket", "hidden"):                                        # and a third host that does record
                    stage = self.stage()
                    self.kept(stage)
                shutil.rmtree(stage)

    def test_r1_a_host_that_does_not_listen_yet_is_known_by_its_numbered_folder(self):
        place = instance.state_root(2)
        self.assertIn(self.home, place.parents)
        place.mkdir(parents=True)
        for name in ("host_x25519.key", "config.json"):
            (place / name).write_text("{}")
        self.assertEqual(instance.numbers(), [2])
        for lock in ("preferences.lock", "browser/start.lock"):
            with self.subTest(lock), self.other("no", "hidden", place=place, lock=lock):
                self.moves()
        with self.other("no", "hidden", place=place):
            self.kept(self.stage())

    def test_r1_a_hidden_lock_found_nowhere_still_moves_nothing_recent(self):
        stage = self.stage()
        for lock in ("local-patches.lock", "preferences.lock", "browser/start.lock"):
            with self.subTest(lock), self.other("no", "hidden", lock=lock):                 # not listening, its folder unknown
                self.kept(stage)
        with self.other("socket", "hidden", lock="browser/start.lock"):
            with mock.patch.object(lr, "ENTRIES", 0, create=True):                          # too much to search
                self.kept(stage)
            self.disk = "ff:ff"                                                             # the same number on another disk
            self.kept(stage)

    def test_l11_a_process_that_proc_does_not_show_still_holds_its_lock(self):
        """vr-0334-integ1-1224 (hidepid): the lock is in the table, /proc/<pid> is not there. Once the lock is gone too, it had ended."""
        shown = pathlib.Path.read_text
        with self.other("no", "hidden"):
            [other] = self.pids - {os.getpid()}

            def hidepid(path, *a, **k):
                if str(path).startswith(f"/proc/{other}/"):
                    raise FileNotFoundError(2, "hidepid")
                return shown(path, *a, **k)
            with mock.patch.object(pathlib.Path, "read_text", hidepid):
                stage = self.stage()
                self.kept(stage)
                shutil.rmtree(stage)
                tables = []

                def ended(path, *a, **k):
                    text = hidepid(path, *a, **k)
                    if str(path) == "/proc/locks":
                        tables.append(1)
                        return text if len(tables) == 1 else ""
                    return text
                with mock.patch.object(pathlib.Path, "read_text", ended):
                    self.moves()

    def test_l12_a_second_name_of_the_lock_does_not_clear_it(self):
        away = self.home / "away/agentj"
        known = instance.state_root(2)
        known.mkdir(parents=True)
        for name in ("host_x25519.key", "config.json"):
            (known / name).write_text("{}")
        with self.other("no", "hidden", place=away):
            os.link(away / "local-patches.lock", known / "x.lock")
            self.kept(self.stage())

    def test_l13_our_own_lock_number_on_another_disk_is_not_our_lock(self):
        """Two disks can hand out the same file number; only the row of this very process is our own lock."""
        shown = pathlib.Path.read_text
        with self.other("no", "hidden"), self.st.file_lock("local-patches"):
            [other], mine = self.pids - {os.getpid()}, os.stat(self.st.root / "local-patches.lock").st_ino

            def same_number(path, *a, **k):
                text = shown(path, *a, **k)
                if str(path) != "/proc/locks":
                    return text
                rows = [r.split() for r in text.splitlines()]
                for r in rows:
                    if int(r[4]) == other:
                        r[5] = f"ff:fe:{mine}"
                return "\n".join(map(" ".join, rows))
            with mock.patch.object(pathlib.Path, "read_text", same_number):
                self.kept(self.stage())

    def test_r1_btrfs_names_another_device_and_our_own_lock_shows_which(self):
        self.disk = "ff:ff"
        with self.other("socket", "hidden", lock="browser/start.lock"), self.st.file_lock("local-patches"):
            self.moves()

    def test_r2_a_link_is_named_as_what_it_is_whoever_is_recording(self):
        mine = self.home / "mine"
        mine.mkdir(mode=0o700)
        (mine / "README.md").write_bytes(b"ou")
        (self.root / STAGE).symlink_to(mine)
        for how, lock in ((("socket", "hidden"), "local-patches.lock"), (("socket", "open"), "local-patches.lock"),
                          (("no", "hidden"), "preferences.lock"), (("socket", "hidden"), "browser/start.lock")):
            with self.subTest(how, lock=lock), self.other(*how, lock=lock):
                self.kept(self.root / STAGE, "unreadable_content")
        self.assertTrue((self.root / STAGE).is_symlink())
        self.assertEqual([p.name for p in mine.iterdir()], ["README.md"])

    def test_l5_a_host_with_its_own_state_folder_that_is_recording_keeps_its_folder(self):
        for number, how in enumerate((("socket", "hidden"), ("socket", "open"), ("no", "open"), ("no", "hidden"))):
            with self.subTest(how):
                stage = self.stage(".record-" + str(number) * 24)
                with self.other(*how):
                    self.assertEqual(self.sweep(), ([], [{"path": str(stage), "reason": "in_use"}]))
                    self.assertTrue(stage.is_dir())
                shutil.rmtree(stage)

    def test_l5_once_it_is_done_or_when_it_records_elsewhere_the_folder_moves(self):
        self.stage()
        with self.other("socket", "open"):
            self.assertEqual(self.sweep()[0], [])
        with self.other("socket", "open", workspace=self.home):                             # another workspace
            self.assertEqual(self.sweep(), ([str(self.backup / SAVED)], []))

    def test_l5_when_it_cannot_be_told_only_an_old_folder_moves(self):
        stage = self.stage()
        with mock.patch.object(lr, "recording", return_value=None):
            self.assertEqual(self.sweep(), ([], [{"path": str(stage), "reason": "in_use"}]))
            old = time.time() - 2 * 3600
            os.utime(stage, (old, old))
            self.assertEqual(self.sweep(), ([str(self.backup / SAVED)], []))

    def test_l6_a_backup_is_reported_once_whatever_becomes_of_the_log(self):
        self.stage()
        self.assertEqual(self.sweep()[0], [str(self.backup / SAVED)])
        self.st.log_path.unlink()
        self.assertEqual(self.sweep(), ([], []))
        self.assertEqual([p.name for p in self.backup.iterdir()], [SAVED], "only backups in there")
        note = self.root / ".backups-reported"
        self.assertEqual(note.stat().st_mode & 0o777, 0o600)
        note.unlink()                                               # as after a power cut before the note
        self.assertEqual(self.sweep()[0], [str(self.backup / SAVED)])
        self.assertEqual(self.sweep()[0], [])

    def test_l8_without_an_absolute_path_no_command_is_named(self):
        folder = self.home / "source"
        folder.mkdir()
        (folder / "run.py").write_text("x\n")
        (folder / "run.py").chmod(0o664)
        fd = os.open(folder, lr.DIR)
        self.addCleanup(os.close, fd)

        def details(call):
            with self.assertRaises(lr.Refused) as e:
                call()
            return e.exception.details
        calls = (lambda: lr.read(fd, "run.py"), lambda: rl.facts(fd))
        for call in calls:
            self.assertEqual(details(call)["fix"], f"chmod -R go-w -- {folder}")
        real = os.readlink

        def readlink(p, *a, **k):
            if str(p).startswith("/proc/"):
                raise FileNotFoundError(2, "no /proc")
            return real(p, *a, **k)
        with mock.patch.object(os, "readlink", readlink):
            for call in calls:
                got = details(call)
                self.assertNotIn("fix", got)
                self.assertEqual((got["path"], got["mode"]), ("run.py", "0664"))
            folder.chmod(0o775)
            got = details(calls[1])
            self.assertNotIn("fix", got)
            self.assertNotIn(got["path"], (".", "./"))


class Installer(unittest.TestCase):
    def test_l7_a_stricter_umask_of_the_owner_stays(self):
        with tempfile.TemporaryDirectory(prefix="aj-rv-") as top:
            top = pathlib.Path(top)
            tool = top / "pipx"
            tool.write_text('#!/bin/sh\nmkdir -p "$OUT/lib" && echo x > "$OUT/lib/a.py"\n')
            tool.chmod(0o755)
            for mask, folder in ((0o000, 0o755), (0o002, 0o755), (0o022, 0o755), (0o027, 0o750), (0o077, 0o700)):
                for proc in (True, False):                                                  # False: a system without /proc
                    with self.subTest(oct(mask), proc=proc):
                        out, real = top / f"{mask:o}-{proc}", open
                        opened = mock.patch("builtins.open", lambda p, *a, **k: real("/nonexistent" if p == "/proc/self/status" else p, *a, **k))
                        old = os.umask(mask)
                        try:
                            with opened if not proc else mock.patch.object(self, "id"):
                                done = auto_update.quiet([str(tool), "install", "x.whl"], env={**os.environ, "OUT": str(out)})
                        finally:
                            left = os.umask(old)
                        self.assertEqual((done.returncode, left), (0, mask))
                        self.assertEqual({(p.stat().st_mode & 0o777) for p in (out, out / "lib")}, {folder})
                        self.assertEqual((out / "lib/a.py").stat().st_mode & 0o777, folder & 0o666)


class Switched(marker.Marker):
    def accounts_with(self, **other):
        a = {"id": "aaaaaaaa", "name": "A", "added": 1, "last_quota": None, "method": "token", "minted": "2026-12-22"}
        b = {"id": "bbbbbbbb", "name": "B", "added": 1, "last_quota": None, **other}
        d = accounts.load(self.st.root)
        d["harness"]["claude"] = {"active": a["id"], "items": [a, b]}
        fd = accounts._open_dir(self.st.root, (accounts.DIR, "claude"))
        for item in (a, b):
            if item["method"] == "token":
                accounts._write_at(fd, item["id"] + ".token", base.OAT02.encode())
        os.close(fd)
        accounts._save(self.st.root, d)

    async def switch(self):
        with mock.patch.object(claude_auth, "conflict_sources", return_value={}):
            res = await asyncio.to_thread(accounts.switch_sync, self.st.root, "claude", "bbbbbbbb")
        self.assertTrue(res["ok"], res)

    async def test_l9_the_date_of_a_login_never_reaches_the_account_switched_to(self):
        for other, date in (({"method": "token", "minted": "2026-01-02"}, "2026-01-02"), ({"method": "login"}, None)):
            for meta in (False, True):                                                      # only the marker / nothing could be written
                with self.subTest(other["method"], meta=meta):
                    self.accounts_with(**other)
                    self.disk(meta=meta)
                    self.assertEqual((await self.login("paste"))["result"], "recovered")
                    if meta:
                        self.broken = False                                                 # room again, then the switch
                    await self.switch()
                    self.broken = False
                    self.r._settle_subscription()
                    got = ar.read_meta(self.st)
                    self.assertEqual((got.get("claude") or {}).get("minted"), date)
                    self.assertNotIn("subscription_due", got)
                    self.assertNotIn(self.st.root, claude_auth.DUE)
                    mock.patch.stopall()
                    super().setUp()

    async def test_l9_a_switch_made_by_another_process_counts_too(self):
        self.accounts_with(method="token", minted="2026-01-02")
        self.disk()
        await self.login("paste")
        due = dict(claude_auth.DUE)
        await self.switch()
        claude_auth.DUE.update(due)                                                         # `agentj account` cannot reach serve's memory
        self.broken = False
        self.assertFalse(self.r._settle_subscription())
        self.assertEqual(ar.read_meta(self.st)["claude"]["minted"], "2026-01-02")

        self.accounts_with(method="login")                                                  # and the next login is a new one
        self.marker.unlink(missing_ok=True)
        claude_auth.DUE.update(due)
        self.broken = True
        await self.login("login")
        self.broken = False
        self.assertFalse(self.r._settle_subscription())
        self.assertTrue(self.marker.is_file())

    async def test_r4_a_path_as_text_names_the_same_state_folder(self):
        root = str(self.st.root)
        self.accounts_with(method="login")
        claude_auth.due(root)
        self.assertEqual(list(claude_auth.DUE), [self.st.root])
        self.assertTrue(claude_auth._still_due(root))
        self.assertTrue(claude_auth.subscription_selected(root))
        self.assertTrue(claude_auth.settle_subscription(self.st))
        self.assertTrue(self.marker.is_file())
        self.assertEqual((claude_auth._still_due(root), claude_auth.DUE), (False, {}))

    async def test_l9_without_a_switch_it_is_still_written(self):
        self.accounts_with(method="login")
        self.disk(meta=True)
        await self.login("paste")
        self.broken = False
        self.assertFalse(self.r._settle_subscription())
        self.assertTrue(self.marker.is_file())
        self.assertEqual(ar.read_meta(self.st)["claude"]["route"], "setup_token")


for _cls, _base in ((Unlink, leave.CodeLeave), (Switched, marker.Marker)):
    for _name in tuple(n for n in dir(_base) if n.startswith("test_")):
        setattr(_cls, _name, None)

if __name__ == "__main__":
    unittest.main()
