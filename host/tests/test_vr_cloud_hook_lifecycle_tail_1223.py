"""vr-cloud-hook-lifecycle-tail-1223: ids that start with `-` on the command line, an ended hook stays ended, the resident limit
for a temporary hook that turns resident, and two more commands a full disk leaves exactly as they were (owner channel off,
rotate with a generated secret written to the owner's file)."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import argparse
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from agentj import hook_service, hooks
import test_0315b_r0081_owner_channel as owner_channel
from test_p366_hooks import run, verified
import test_vr_cloud_hook_update_atomic_1222 as atomic

DASHED = ("-" + "Ab3_x-9" * 3, "-h" + "Zq7-k_2w5R" * 2, "--" + "nAme5-t_0v" * 2, "-1" + "2345678901" * 2)
FULL = OSError(errno.ENOSPC, "No space left on device")


def parse(argv):
    ap = argparse.ArgumentParser()
    hook_service.add_parser(ap.add_subparsers())
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        try:
            return ap.parse_args(["hook", *argv])
        except SystemExit as e:
            raise AssertionError(f"{argv} → exit {e.code}: {(out.getvalue() + err.getvalue())[-300:]}") from None


class IdsThatStartWithADash(atomic.Base):
    # every subcommand that takes an id: words before it, words after it, what they must still mean
    COMMANDS = {"show": ([], ["--json"], {"json": True}), "revoke": (["--json"], [], {"json": True}),
                "test": (["--body", "x"], ["--via-relay"], {"body": "x", "via_relay": True}),
                "logs": (["--limit", "3"], ["--show", "d0"], {"limit": 3, "show": "d0"}),
                "update": (["--name=n", "--wake-o", "a=b"], ["--life", "resident", "--ip", "198.51.100.1"],
                           {"name": "n", "wake_on": "a=b", "life": "resident", "ip": ["198.51.100.1"]}),
                "rotate": (["--enc-key", "--grace", "0"], ["--secret-out", "file:/x"],
                           {"enc_key": True, "grace": "0", "secret_out": "file:/x"}),
                "forward": (["--header", "A: b"], ["--body", "-"], {"header": ["A: b"], "body": "-"}),
                "owner-channel": ([], ["on", "--sender", "x.service"], {"state": "on", "sender": "x.service"}),
                "wait": (["--timeout", "90s"], ["--json"], {"timeout": "90s", "json": True})}

    def test_ten_thousand_new_ids_start_with_a_letter_or_a_digit(self):
        ids = [hooks.new_id() for _ in range(10_000)]
        self.assertEqual([i for i in ids if not (i[0].isascii() and i[0].isalnum())], [])
        self.assertTrue(all(hooks.ID_RE.fullmatch(i) and len(hooks.unb64u(i)) == 16 for i in ids), "same shape as before")
        self.assertEqual(len(set(ids)), len(ids))

    def test_every_command_takes_them_as_they_are(self):
        for hid in DASHED:
            self.assertTrue(hooks.ID_RE.fullmatch(hid), hid)
            for ref in (hid, hid[:8]):                        # the whole id, and the 8 characters `hook list` prints
                for cmd, (before, after, want) in self.COMMANDS.items():
                    state = after[:1] if cmd == "owner-channel" else []
                    for argv in ([cmd, ref, *state], [cmd, *before, ref, *after], [cmd, ref, *state, *before, *after[len(state):]]):
                        with self.subTest(argv=argv):
                            a = parse(argv)
                            self.assertEqual(a.id, ref)
                            if len(argv) > 2 + len(state):
                                self.assertEqual({k: getattr(a, k) for k in want}, want)

    def test_options_and_mistakes_mean_what_they_did(self):
        for argv, code in ((["update", "-h"], 0), (["update", "--help"], 0), (["update"], 2), (["update", "--name", "n"], 2),
                           (["update", "x", "--no-such-option"], 2), (["update", "x", "-json"], 2), (["update", "x", "--name"], 2),
                           (["update", "x", "--name", "--no-such"], 2), (["show", DASHED[0], DASHED[2]], 2),
                           (["owner-channel", DASHED[0], "maybe"], 2), (["show", "-x"], 2)):
            with self.subTest(argv=argv), self.assertRaisesRegex(AssertionError, f"exit {code}:"):
                parse(argv)
        self.assertEqual(parse(["update", "--", DASHED[0]]).id, DASHED[0])
        self.assertEqual(parse(["update", "my-hook", "--name", "n"]).id, "my-hook")

    def test_update_from_the_command_line_reaches_the_hook(self):
        for hid in DASHED:
            with patch.object(hooks, "new_id", return_value=hid):
                h = self.make("ttl", name="old")
            for ref, name in ((hid, "whole"), (hid[:8], "short")):
                with self.subTest(ref=ref), contextlib.redirect_stdout(io.StringIO()), \
                        patch.object(hook_service, "ask", lambda req, timeout=30: run(self.s.cli(req))):
                    a = parse(["update", ref, "--name", name])
                    a.fn(a)
                    self.assertEqual(self.s.store.get(hid)["name"], name)
            self.works(h)

    def test_the_real_agentj_command(self):
        """The whole `agentj` parser in its own process: no serve here, so the hook command itself must be what answers (5)."""
        for hid in DASHED[:2]:
            with self.subTest(hid=hid):
                r = subprocess.run([sys.executable, "-m", "agentj.cli", "hook", "update", hid, "--life", "resident"],
                                   cwd=Path(hooks.__file__).parents[1], capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 5, r.stdout[-300:] + r.stderr[-600:])


class AnEndedHookStaysEnded(atomic.Base):
    def test_a_revoked_hook_is_not_brought_back(self):
        for life in ("ttl", "once", "resident"):
            h = self.make(life)
            self.assertTrue(run(self.s.cli({"t": "revoke", "id": h["id"]}))["ok"])
            self.host.broadcasts.clear()
            for name, fields in atomic.combos():
                for more in ({"life": "resident"}, {}):
                    with self.subTest(life=life, with_=name, more=more):
                        self.refused(h, {**fields, **more}, {"ok": False, "why": "revoked"})
            self.assertEqual((h["state"], self.s.store.keys(h["id"])), ("revoked", []))
        self.assertIn("已撤销，请新建", hook_service._why({"why": "revoked"}))

    def test_nor_an_expired_or_used_one(self):
        gone, used = self.make("ttl", ttl="1h"), self.make("once")
        self.assertEqual(self.post(used, {"type": "paid"})[0], 200)
        self.assertEqual(used["state"], "used")
        self.now += 3601
        self.assertEqual(self.s.store.get(gone["id"])["state"], "expired")
        self.host.broadcasts.clear()
        for h in (gone, used):
            with self.subTest(state=h["state"]):
                self.refused(h, {"life": "resident", "name": "n"}, {"ok": False, "why": "ended"})
        self.assertIn("请新建", hook_service._why({"why": "ended"}))


class TheResidentLimit(atomic.Base):
    def test_turning_resident_counts_like_a_new_one(self):
        kept = [self.make("resident") for _ in range(hooks.RESIDENT_MAX)]
        temp, once = self.make("ttl"), self.make("once")
        new = run(self.s.cli({"t": "create", "hook": {"preset": "callback", "life": "resident"}}))
        self.assertEqual(new["why"], "quota_resident")
        for h in (temp, once):
            for name, fields in atomic.combos():
                with self.subTest(life=h["life"], with_=name):
                    self.refused(h, {**fields, "life": "resident"}, new)
        self.works(temp)
        self.assertTrue(self.update(kept[0], {"life": "resident", "name": "n"})["ok"], "it is resident already: nothing to count")
        self.assertTrue(run(self.s.cli({"t": "revoke", "id": kept[0]["id"]}))["ok"])
        self.assertTrue(self.update(temp, {"life": "resident"})["ok"])
        self.assertEqual(self.update(once, {"life": "resident"})["why"], "quota_resident")

    def test_the_last_place_can_be_taken_with_a_full_list(self):
        """20 live hooks is the limit for new ones; turning one of them resident adds none."""
        for _ in range(hooks.RESIDENT_MAX - 1):
            self.make("resident")
        temps = [self.make("ttl") for _ in range(hooks.HOOKS_MAX - hooks.RESIDENT_MAX + 1)]
        self.assertTrue(self.update(temps[0], {"life": "resident"})["ok"])
        self.assertEqual(self.update(temps[1], {"life": "resident"})["why"], "quota_resident")


class OwnerChannelOffOnAFullDisk(owner_channel.Base):
    disk_full = atomic.AWriteFails.disk_full

    @contextlib.contextmanager
    def log_cut_short(self):
        """The disk fills up in the middle of the revocation line."""
        real = os.fdopen

        def fdopen(fd, mode="r", *a, **kw):
            if mode != "a":
                return real(fd, mode, *a, **kw)
            with real(fd, mode, *a, **kw) as f:
                f.write('"ri')
            raise FULL
        with patch.object(hooks.os, "fdopen", fdopen):
            yield

    def state(self):
        root = self.svc.store.dir
        return json.dumps(self.svc.store.doc), {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    async def test_the_registration_stays_whole(self):
        for earlier in (False, True):                          # without and with an older revocation in owner-off.log
            self.assertTrue((await self.register())["ok"])
            for broken in (self.disk_full, self.log_cut_short):
                with self.subTest(earlier=earlier, broken=broken.__name__):
                    before = self.state()
                    self.assertEqual("owner-off.log" in before[1], earlier)
                    with broken(), self.assertRaises(OSError):
                        await self.register(on=False)
                    self.assertEqual(self.state(), before)
                    self.assertTrue(self.svc.store.get(self.h["id"]).get("owner"))
                    await self.assert_owner_turn()
            self.assertTrue((await self.register(on=False))["ok"])
            self.assertTrue(self.svc.store.owner_revoked("rid-2" if earlier else "rid-1"), "off still ends it for good")
            self.assertNotIn("owner", self.svc.store.get(self.h["id"]))


class RotateOnAFullDisk(atomic.Base):
    disk_full = atomic.AWriteFails.disk_full

    def setUp(self):
        super().setUp()
        self.out = Path(self.tmp) / "outside"
        self.out.mkdir()
        self.host.ask.return_value = {"behavior": "allow"}

    def outside(self):
        return {p.name: (p.read_bytes(), p.stat().st_mode, p.stat().st_ino, p.stat().st_mtime_ns) for p in self.out.iterdir()}

    def rotate(self, h, dest):
        async def go():
            with verified():
                return await self.s.cli({"t": "rotate", "id": h["id"], "grace": 0, "secret_out": dest})
        return run(go())

    def cases(self):
        """(hook, --secret-out), the files there before."""
        plain, link = self.make("resident"), self.make("resident", preset="form", auth={})
        self.assertEqual(link["auth"]["kind"], "token")
        old = {"plain.secret": b"old-secret\n", "app.env": b"A=1\nKEY=old-secret\nB=2", "link.secret": b"old-token\n",
               link["id"] + ".url": b"https://old.example/token\n"}
        rows = [(plain, f"file:{self.out}/plain.secret"), (plain, f"env:{self.out}/app.env#KEY"), (link, f"file:{self.out}/link.secret")]
        return rows, old

    def lay(self, files):
        for p in self.out.iterdir():
            p.unlink()
        for name, raw in files.items():
            (self.out / name).write_bytes(raw)
            (self.out / name).chmod(0o640 if name.endswith(".env") else 0o600)

    def both_ways(self, broken, check):
        rows, old = self.cases()
        for files in (old, {}):
            for h, dest in rows:
                with self.subTest(dest=dest.rpartition("/")[2], there=bool(files)):
                    self.lay(files)
                    before = self.state(), self.outside()
                    with broken():
                        check(h, dest)
                    self.assertEqual((self.state(), self.outside()), before)
                    self.assertEqual(self.s.widening, set())

    def save_fails(self, h, dest):
        with self.assertRaises(OSError):
            self.rotate(h, dest)

    def test_the_record_cannot_be_saved(self):
        self.both_ways(self.disk_full, self.save_fails)

    def test_the_record_cannot_be_saved_and_there_are_no_hard_links(self):
        @contextlib.contextmanager
        def broken():
            with self.disk_full(), patch.object(os, "link", side_effect=PermissionError(errno.EPERM, "no links")):
                yield
        rows, old = self.cases()
        for h, dest in rows:
            with self.subTest(dest=dest.rpartition("/")[2]):
                self.lay(old)
                before = self.state(), {k: v[:2] + v[3:] for k, v in self.outside().items()}
                with broken():
                    self.save_fails(h, dest)
                self.assertEqual((self.state(), {k: v[:2] + v[3:] for k, v in self.outside().items()}), before)

    def test_the_owners_file_cannot_be_written(self):
        for last in (False, True):                 # the secret itself · the secret is written, the URL file beside it is not
            @contextlib.contextmanager
            def broken():
                real = os.replace

                def replace(src, dst):
                    if Path(dst).parent == self.out and not str(src).endswith(".old") and (str(dst).endswith(".url") or not last):
                        raise FULL
                    return real(src, dst)
                with patch.object(os, "replace", replace):
                    yield
            rows, old = self.cases()
            for files in (old, {}):
                for h, dest in rows[2:] if last else rows:
                    with self.subTest(dest=dest.rpartition("/")[2], there=bool(files), last=last):
                        self.lay(files)
                        before = self.state(), self.outside()
                        with broken():
                            self.assertEqual(self.rotate(h, dest), {"ok": False, "why": "write_failed"})
                        self.assertEqual((self.state(), self.outside()), before, "no stray file either")

    def test_with_room_it_still_rotates_and_leaves_nothing_else(self):
        rows, old = self.cases()
        for files in (old, {}):
            for h, dest in rows:
                with self.subTest(dest=dest.rpartition("/")[2], there=bool(files)):
                    self.lay(files)
                    res = self.rotate(h, dest)
                    self.assertTrue(res["ok"], res)
                    key = self.s.store.keys(h["id"])[0].decode()
                    name = Path(dest.partition("#")[0]).name
                    want = dict(files)
                    want[name] = (b"A=1\nB=2\n" if files and name == "app.env" else b"") + (
                        f"KEY={key}\n" if name == "app.env" else key + "\n").encode()
                    if name == "link.secret":
                        want[h["id"] + ".url"] = (self.s.url(h, key) + "\n").encode()
                    self.assertEqual({k: v[0] for k, v in self.outside().items()}, want)
                    self.assertEqual((self.out / name).stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
