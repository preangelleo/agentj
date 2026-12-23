"""vr-cloud-hook-channel-tail-1223: `owner-channel on` on a full disk, `rotate` of an ended hook, `rotate` of a hook without a
card when the owner's file cannot be written (the real command line over the real hooks.sock), and the first-run round trip
that only a phone may complete."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import argparse
import asyncio
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import application_ingress, first_run, hook_service, hooks, serve
from agentj.state import state_dir
import test_0315b_r0081_owner_channel as owner_channel
from test_l1 import _state
from test_p366_hooks import run, verified
import test_vr_cloud_hook_update_atomic_1222 as atomic

FULL = OSError(errno.ENOSPC, "No space left on device")


async def command(svc, *argv):
    """`agentj hook …` against `svc` over a real unix socket. → (what it printed on stdout, how it ended: None or SystemExit)."""
    ap = argparse.ArgumentParser()
    hook_service.add_parser(ap.add_subparsers())
    a = ap.parse_args(["hook", *argv])

    def go():
        try:
            a.fn(a)
        except SystemExit as e:
            return e
    with tempfile.TemporaryDirectory(dir=TEST_TMP) as d:
        path, out = d + "/s", io.StringIO()
        server = await asyncio.start_unix_server(svc.on_client, path=path)
        try:
            with patch.object(hook_service, "sock_paths", lambda: [path]), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()), \
                    patch.object(application_ingress, "native", lambda *a: contextlib.nullcontext()):
                return out, await asyncio.to_thread(go)
        finally:
            server.close()


class OwnerChannelOnOnAFullDisk(owner_channel.Base):
    disk_full = atomic.AWriteFails.disk_full

    def state(self):
        root = self.svc.store.dir
        return json.dumps(self.svc.store.doc), {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    async def test_nothing_is_registered(self):
        for earlier in (False, True):                  # never registered · registered and switched off before
            with self.subTest(earlier=earlier):
                h = self.svc.store.get(self.h["id"])
                self.assertEqual("owner_off" in h, earlier)
                before = self.state()
                with self.disk_full(), self.assertRaises(OSError):
                    await self.register()
                self.assertEqual(self.state(), before)
                self.assertEqual(json.loads(before[1]["hooks.json"]), self.svc.store.doc, "memory = disk")
                self.assertIsNone(self.svc.owner_name(self.svc.store.get(self.h["id"])))
                self.assertEqual(self.svc.widening, set())
                self.assertTrue((await self.register())["ok"], "with room again it registers")
                await self.assert_owner_turn()
                self.assertTrue((await self.register(on=False))["ok"])

    async def test_the_command_says_it_was_not_saved(self):
        for on in (True, False):
            with self.subTest(on=on):
                before = self.state()
                with self.disk_full():
                    _, end = await command(self.svc, "owner-channel", self.h["id"], *(["on", "--sender", owner_channel.SENDER] if on else ["off"]))
                self.assertIn("没有保存成功", str(end), "not 「Agent J is not running」")
                self.assertEqual(self.state(), before)
            self.assertTrue((await self.register(on=True))["ok"])


class Outside(atomic.Base):
    """The owner's own files, outside the state directory."""

    def setUp(self):
        super().setUp()
        self.out = Path(self.tmp) / "outside"
        self.out.mkdir()

    def outside(self):
        return {p.name: (os.readlink(p) if p.is_symlink() else p.read_bytes(), p.lstat().st_mode, p.lstat().st_ino, p.lstat().st_mtime_ns)
                for p in self.out.iterdir()}

    def cli(self, *argv):
        with verified():
            return run(command(self.s, *argv))

    def old_files(self, h):
        for name, raw in {"k.secret": b"old-secret\n", "app.env": b"A=1\nKEY=old-secret\nB=2", h["id"] + ".url": b"https://old.example/t\n"}.items():
            (self.out / name).write_bytes(raw)
            (self.out / name).chmod(0o640 if name == "app.env" else 0o600)


class RotateAnEndedHook(Outside):
    def ended(self):
        def revoke(h):
            self.assertTrue(run(self.s.cli({"t": "revoke", "id": h["id"]}))["ok"])

        def expire(h):
            h["expires"] = round(self.now) - 1

        def use(h):
            self.assertEqual(self.post(h, {"type": "paid", "n": h["id"]})[0], 200)
        for name, life, end, why, spec in (
                ("revoked", "ttl", revoke, "revoked", {}), ("revoked once", "once", revoke, "revoked", {}),
                ("revoked resident", "resident", revoke, "revoked", {}), ("revoked sealed", "ttl", revoke, "revoked", {"e2e": True}),
                ("revoked url token", "ttl", revoke, "revoked", {"preset": "form", "auth": {}}),
                ("revoked stripe", "resident", revoke, "revoked", {"preset": "stripe", "auth": {}}),
                ("expired", "ttl", expire, "ended", {}), ("expired sealed", "ttl", expire, "ended", {"e2e": True}),
                ("used", "once", use, "ended", {})):
            h = self.make(life, **spec)
            end(h)
            self.s.store.get(h["id"])
            self.assertNotEqual(h["state"], "active")
            self.host.broadcasts.clear()
            yield name, h, why

    def test_every_form_is_refused_and_writes_nothing(self):
        for name, h, why in self.ended():
            for more in ({}, {"grace": 0}, {"secret": "a-new-secret-value"}, {"secret": "short"}, {"enc_key": True}, {"hold": True},
                         {"take": "0" * 64}, {"secret_out": f"file:{self.out}/k.secret"}):
                with self.subTest(hook=name, more=more):
                    before = self.state(), self.outside()
                    self.assertEqual(run(self.s.cli({"t": "rotate", "id": h["id"], **more})), {"ok": False, "why": why})
                    self.assertEqual((self.state(), self.outside()), before)
                    self.assertEqual((self.s.store.keys(h["id"]), self.s.store.seal_keys(h["id"])), ([], []))
        self.host.ask.assert_not_called()
        self.assertEqual(self.host.broadcasts, [])

    def test_the_command_says_make_a_new_one_and_leaves_the_files(self):
        for name, h, _ in self.ended():
            for there in (False, True):
                with self.subTest(hook=name, there=there):
                    for p in self.out.iterdir():
                        p.unlink()
                    if there:
                        self.old_files(h)
                    before = self.state(), self.outside()
                    _, end = self.cli("rotate", h["id"], "--secret-out", f"file:{self.out}/k.secret")
                    self.assertIn("请新建", str(end))
                    self.assertEqual((self.state(), self.outside()), before)


class RotateWhenTheOwnersFileFails(Outside):
    @contextlib.contextmanager
    def no_replace(self, url=False):
        real = os.replace

        def replace(src, dst):
            if Path(dst).parent == self.out and not str(src).endswith(".old") and (not url or str(dst).endswith(".url")):
                raise FULL
            return real(src, dst)
        with patch.object(os, "replace", replace):
            yield

    @contextlib.contextmanager
    def cut_short(self):
        """The disk fills up in the middle of the secret itself."""
        real = os.fdopen

        def fdopen(fd, mode="r", *a, **kw):
            f = real(fd, mode, *a, **kw)
            if mode == "w" and Path(os.readlink(f"/proc/self/fd/{fd}")).parent == self.out:
                f.write("whs")
                f.close()
                raise FULL
            return f
        with patch.object(os, "fdopen", fdopen):
            yield

    @contextlib.contextmanager
    def state_full(self):
        """The owner's file is written; then the host cannot save the new secret."""
        real = os.replace

        def replace(src, dst):
            if Path(dst).parent.name == "secrets":
                raise FULL
            return real(src, dst)
        with patch.object(os, "replace", replace):
            yield

    def hooks_(self):
        """(hook, --secret-out)"""
        ttl, once, link = self.make("ttl"), self.make("once"), self.make("ttl", preset="form", auth={})
        self.assertEqual(link["auth"]["kind"], "token")
        return [(ttl, f"file:{self.out}/k.secret"), (ttl, f"env:{self.out}/app.env#KEY"), (once, f"file:{self.out}/k.secret"),
                (link, f"file:{self.out}/k.secret")]

    def lay(self, h, there):
        for p in self.out.iterdir():
            p.unlink()
        if there:
            self.old_files(h)

    def test_the_old_secret_stays_in_force(self):
        rows = self.hooks_()
        url_only = lambda: self.no_replace(url=True)  # noqa: E731
        for broken, words, only in ((self.no_replace, "密钥没换", rows), (self.cut_short, "密钥没换", rows),
                                    (url_only, "密钥没换", rows[3:]), (self.state_full, "没有保存成功", rows)):
            for h, dest in only:
                for there in (False, True):
                    for grace in ("0", "24h"):
                        with self.subTest(broken=getattr(broken, "__name__", ""), dest=dest[-12:], life=h["life"], there=there, grace=grace):
                            self.lay(h, there)
                            before, keys = (self.state(), self.outside()), self.s.store.keys(h["id"])
                            with broken():
                                _, end = self.cli("rotate", h["id"], "--grace", grace, "--secret-out", dest)
                            self.assertIn(words, str(end))
                            self.assertEqual((self.state(), self.outside()), before, "no stray file either")
                            self.assertEqual(self.s.store.keys(h["id"]), keys)
        self.works(rows[0][0])

    def test_nor_does_a_refused_destination_cost_it(self):
        h = self.make("ttl")
        (self.out / "k.secret").symlink_to(self.out / "elsewhere")
        (self.out / "repo" / ".git").mkdir(parents=True)
        for dest in (f"file:{self.out}/k.secret", f"file:{state_dir()}/k.secret", f"file:{self.out}/repo/k.secret", "nowhere"):
            with self.subTest(dest=dest):
                before = self.state()
                _, end = self.cli("rotate", h["id"], "--grace", "0", "--secret-out", dest)
                self.assertIn("✗", str(end))
                self.assertEqual(self.state(), before)
        self.works(h)

    def test_what_changed_in_between_is_not_overruled(self):
        real = hook_service._write_secret

        def revoke(h):
            run(self.s.cli({"t": "revoke", "id": h["id"]}))

        def resident(h):
            self.assertTrue(self.update(h, {"life": "resident"})["ok"])

        def restart(h):
            getattr(self.s, "held", []).clear()
        for between, words in ((revoke, "请新建"), (resident, "请重新运行"), (restart, "请重新运行")):
            with self.subTest(between=between.__name__):
                h = self.make("ttl")
                self.lay(h, True)
                files, seen = self.outside(), []

                def write(*a):
                    where = real(*a)
                    # in its own thread and loop: the command and the service are two processes
                    between(h)
                    seen.append(self.state())
                    return where
                with patch.object(hook_service, "_write_secret", write):
                    _, end = self.cli("rotate", h["id"], "--secret-out", f"file:{self.out}/k.secret")
                self.assertIn(words, str(end))
                self.assertEqual(self.outside(), files)
                self.assertEqual(self.state(), seen[0])
        self.host.ask.assert_not_called()

    def test_with_room_it_rotates_as_before(self):
        for h, dest in self.hooks_():
            for there in (False, True):
                with self.subTest(dest=dest[-12:], life=h["life"], there=there):
                    self.lay(h, there)
                    old = self.s.store.keys(h["id"])[0]
                    out, end = self.cli("rotate", h["id"], "--json", "--grace", "1h", "--secret-out", dest)
                    self.assertIsNone(end)
                    new, kept = self.s.store.keys(h["id"])
                    self.assertEqual(kept, old)
                    self.assertNotEqual(new, old)
                    res = json.loads(out.getvalue())
                    self.assertEqual(set(res), {"ok", "hook", "secret_source", "secret_file"})
                    self.assertEqual((res["secret_source"], res["secret_file"]), ("generated", dest.partition(":")[2]))
                    self.assertNotIn(new.decode(), out.getvalue())
                    name = "app.env" if "app.env" in dest else "k.secret"
                    want = f"KEY={new.decode()}\n" if name == "app.env" else new.decode() + "\n"
                    self.assertTrue((self.out / name).read_text().endswith(want))
                    self.assertEqual((self.out / name).stat().st_mode & 0o777, 0o600)
                    if h["auth"]["kind"] == "token":
                        self.assertEqual((self.out / (h["id"] + ".url")).read_text(), self.s.url(h, new.decode()) + "\n")
                    self.assertEqual({p.name for p in self.out.iterdir()} - {name, h["id"] + ".url"}, {"k.secret", "app.env"} - {name} if there else set())
                    self.assertFalse(getattr(self.s, "held", None), "nothing is kept waiting")

    def test_an_older_command_or_host_still_works_with_this_one(self):
        h = self.make("ttl")
        res = run(self.s.cli({"t": "rotate", "id": h["id"], "grace": 0}))        # an older command: one request, in force at once
        self.assertEqual(self.s.store.keys(h["id"]), [res["secret"].encode()])
        real = self.s.cli
        with patch.object(self.s, "cli", lambda req: real({k: v for k, v in req.items() if k != "hold"})):   # a host before `hold`
            _, end = self.cli("rotate", h["id"], "--grace", "0", "--secret-out", f"file:{self.out}/k.secret")
        self.assertIsNone(end)
        self.assertEqual((self.out / "k.secret").read_bytes(), self.s.store.keys(h["id"])[0] + b"\n")


class OnlyAPhoneCompletesTheRoundTrip(unittest.IsolatedAsyncioTestCase):
    async def test_a_channel_named_like_a_phone_does_not(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP) as tmp:
            st, shown = _state(tmp), []
            host = SimpleNamespace(st=st, setup_serve=lambda: None, push_setup=lambda snap, show=False: shown.append(snap))
            trip = lambda **kw: serve.Host._setup_round_trip(host, SimpleNamespace(name="张伟的 iPhone", **kw))  # noqa: E731
            with patch.object(first_run, "probe", return_value=("verified", None)):
                first_run.resume(st)
                rec = first_run.read(st)
                rec["exit"] = {"armed_at": int(time.time()), "evidence": None}
                first_run._save(st, rec)
                raw = first_run.read(st)
                for kind in ("email", "telegram", "wechat", "external_mcp", "hook"):
                    with self.subTest(kind=kind):
                        first_run._save(st, raw)
                        shown.clear()
                        await trip(source_kind=kind)
                        self.assertEqual((first_run.read(st), shown), (raw, []))
                first_run._save(st, raw)
                shown.clear()
                await trip()
                self.assertEqual(first_run.read(st)["exit"]["evidence"]["device"], "phone")
                self.assertEqual(len(shown), 1)


if __name__ == "__main__":
    unittest.main()
