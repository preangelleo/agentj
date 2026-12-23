"""vr-cloud-hook-persist-tail-1223: `hook create` whose secret file cannot be written makes no hook, `rotate --secret-out` of a
resident hook reaches the host, a revocation the disk refuses stays a revocation (and says it is not saved), and the host tells
the page which Telegram group message is the owner's own. The phone cannot
pause an ended hook. The commands run for real, over the real hooks.sock."""
import _hermetic  # noqa: F401
from _testtmp import TEST_TMP
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentj import application_ingress, hook_service, hooks, provenance, report_actions, serve
from agentj.state import state_dir
import test_vr_cloud_hook_channel_tail_1223 as channel
import test_vr_cloud_hook_update_atomic_1222 as atomic
import test_0315b_r0081_owner_channel as owner_channel
from test_p366_hooks import FakeOrders, meta_for, run, svc, verified

FULL = channel.FULL
RESIDENT_CARD = "agentj secret request"


class Commands(channel.Outside):
    no_replace = channel.RotateWhenTheOwnersFileFails.no_replace
    cut_short = channel.RotateWhenTheOwnersFileFails.cut_short
    state_full = channel.RotateWhenTheOwnersFileFails.state_full
    disk_full = atomic.AWriteFails.disk_full

    def setUp(self):
        super().setUp()
        home = patch.dict(os.environ, {"HOME": str(Path(self.tmp) / "home")})
        home.start()
        self.addCleanup(home.stop)
        self.default = Path(self.tmp) / "home/.local/share/agentj-hooks"

    def files(self, d):
        return {p.name: p.read_bytes() for p in d.iterdir()} if d.exists() else {}

    def restart(self):
        self.host, self.s = svc(self.tmp, clock=lambda: self.now)

    @contextlib.contextmanager
    def record_cut_short(self):
        """The disk fills up in the middle of hooks.json: half of it is written beside the old one."""
        real = os.fdopen

        def fdopen(fd, mode="r", *a, **kw):
            if mode == "wb" and "/hooks/.hooks.json." in os.readlink(f"/proc/self/fd/{fd}"):
                with real(fd, mode, *a, **kw) as f:
                    f.write(b'{"v":1,"hooks":{')
                raise FULL
            return real(fd, mode, *a, **kw)
        with patch.object(hooks.os, "fdopen", fdopen):
            yield


class CreateWhenTheSecretFileFails(Commands):
    KINDS = {"file": (["--preset", "callback", "--life", "ttl"], "file:{out}/k.secret"),
             "env": (["--preset", "callback", "--life", "once"], "env:{out}/app.env#KEY"),
             "default": (["--preset", "hmac"], None),
             "sealed": (["--preset", "hmac", "--encrypt"], "file:{out}/k.secret"),
             "resident": (["--preset", "github"], "file:{out}/k.secret"),
             "url": (["--preset", "form", "--life", "ttl"], "file:{out}/k.secret")}

    def create(self, kind, *more):
        args, dest = self.KINDS[kind]
        return self.cli("create", *args, *more, *(["--secret-out", dest.format(out=self.out)] if dest else []))

    def lay(self, there):
        for p in self.out.iterdir():
            p.unlink()
        if there:
            self.old_files({"id": "x" * 22})

    @contextlib.contextmanager
    def default_full(self):
        real = os.replace

        def replace(src, dst):
            if Path(dst).parent == self.default:
                raise FULL
            return real(src, dst)
        with patch.object(os, "replace", replace):
            yield

    def test_no_hook_is_made(self):
        self.make("ttl")                             # another hook, so there is a record to compare
        url_only = lambda: self.no_replace(url=True)  # noqa: E731
        own = [k for k in self.KINDS if k != "default"]
        for name, broken, words, kinds in (("replace", self.no_replace, "hook 没有建", own), ("half written", self.cut_short, "hook 没有建", own),
                                           ("url file", url_only, "hook 没有建", ["url"]), ("default place", self.default_full, "hook 没有建", ["default"]),
                                           ("the host cannot save the key", self.state_full, "没有保存成功", list(self.KINDS)),
                                           ("the host cannot save the record", self.disk_full, "没有保存成功", list(self.KINDS)),
                                           ("the record is cut short", self.record_cut_short, "没有保存成功", list(self.KINDS))):
            for kind in kinds:
                for there in (False, True):
                    with self.subTest(broken=name, kind=kind, there=there):
                        self.lay(there)
                        before = self.state(), self.outside(), self.files(self.default)
                        self.host.broadcasts.clear()
                        with broken():
                            out, end = self.create(kind)
                        self.assertIn(words, str(end))
                        if words == "hook 没有建":
                            self.assertIn("No space left on device", str(end), "and why")
                        self.assertEqual(out.getvalue(), "")
                        self.assertEqual((self.state(), self.outside(), self.files(self.default)), before, "no half-made hook, no stray file")
                        self.assertEqual(self.host.broadcasts, [])
        for kind in self.KINDS:                      # and with room again the same command works
            self.lay(True)
            self.assertIsNone(self.create(kind)[1])

    def test_a_refused_destination_makes_none_either(self):
        (self.out / "link").symlink_to(self.out / "elsewhere")
        (self.out / "repo" / ".git").mkdir(parents=True)
        for dest, words in ((f"file:{self.out}/link", "符号链接"), (f"file:{state_dir()}/k", "状态目录"), (f"file:{self.out}/repo/k", "git"),
                            ("nowhere", "--secret-out")):
            with self.subTest(dest=dest):
                before = self.state()
                self.assertIn(words, str(self.cli("create", "--preset", "hmac", "--secret-out", dest)[1]))
                self.assertEqual(self.state(), before)

    def test_what_changed_while_the_file_was_written(self):
        real = hook_service._write_secret

        def restart():
            self.s.asked.clear()

        def fill():
            while len(self.s.store.live()) < hooks.HOOKS_MAX:
                self.make("ttl")

        def owner_gone():
            gone = patch.object(application_ingress, "allowed", return_value=False)
            gone.start()
            self.addCleanup(gone.stop)
        for between, kind, words in ((restart, "file", "请再运行一次"), (owner_gone, "resident", "✗"), (fill, "file", "20")):
            with self.subTest(between=between.__name__):
                self.lay(True)
                files, seen = self.outside(), []

                def write(*a):
                    where = real(*a)
                    between()
                    seen.append(self.state())
                    return where
                with patch.object(hook_service, "_write_secret", write):
                    _, end = self.create(kind)
                self.assertIn(words, str(end))
                self.assertEqual((self.state(), self.outside()), (seen[0], files))

    def test_with_room_the_command_answers_as_before(self):
        for kind, (args, dest) in self.KINDS.items():
            for as_json in (True, False):
                with self.subTest(kind=kind, json=as_json):
                    self.lay(True)
                    out, end = self.create(kind, *(["--json"] if as_json else []))
                    self.assertIsNone(end)
                    h = max(self.s.store.live(), key=lambda x: list(self.s.store.doc["hooks"]).index(x["id"]))
                    key = self.s.store.keys(h["id"])[0].decode()
                    where = dest.format(out=self.out).partition(":")[2] if dest else f"{self.default}/{h['id']}.secret"
                    text = out.getvalue()
                    self.assertNotIn(key, text)
                    if as_json:
                        res = json.loads(text)
                        self.assertEqual(res, {"hook": self.s.view(h), "pending": False, "secret_file": where, "secret_source": "generated",
                                               "e2e": kind == "sealed", "honest": hook_service.HONEST})
                    else:
                        want = [hook_service._fmt_hook(self.s.view(h))] + ([hook_service._seal_lines(self.s.view(h))] if kind == "sealed" else [])
                        want += [f"  密钥已写入 / secret written to: {where}（0600，不会打印；交给发起方时用 $(cat 路径)）"]
                        want += [f"  完整 URL（含令牌）/ full URL with token: {self.out}/{h['id']}.url"] if kind == "url" else []
                        self.assertEqual(text, "\n".join([*want, "  " + hook_service.HONEST]) + "\n")
                    path = Path(where.partition("#")[0])
                    self.assertTrue(path.read_text().endswith((f"KEY={key}" if kind == "env" else key) + "\n"))
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    if kind == "url":
                        self.assertEqual((self.out / (h["id"] + ".url")).read_text(), self.s.url(h, key) + "\n")
                    self.assertFalse(getattr(self.s, "asked", None), "nothing is kept waiting")
                    self.assertTrue(run(self.s.cli({"t": "test", "id": h["id"]}))["ok"], "it takes a delivery")

    def test_no_file_no_second_request(self):
        for args, src in ((["--preset", "stripe"], "stripe_later"), (["--preset", "hmac", "--secret-file", str(self.out / "k.secret")], "file")):
            with self.subTest(src=src):
                self.lay(True)
                files = self.outside()
                out, end = self.cli("create", "--json", *args)
                self.assertIsNone(end)
                res = json.loads(out.getvalue())
                self.assertEqual((res["secret_source"], res["secret_file"]), (src, None))
                self.assertEqual(self.outside(), files)
                self.assertTrue(self.s.store.keys(res["hook"]["id"]))

    def test_the_second_request_makes_what_the_first_one_asked_for(self):
        import hashlib
        self.s.orders = FakeOrders({atomic.OID: {"max": 1, "life": ["once", "ttl"]}})
        ask = lambda **kw: run(self.s.cli({"t": "create", **kw}))  # noqa: E731
        for _ in range(2):
            one = ask(hook={"preset": "callback"}, order=atomic.OID, hold=True)
        tag = hashlib.sha256(one["secret"].encode()).hexdigest()
        self.assertEqual(self.s.store.doc["hooks"], {})
        res = ask(hook={"preset": "callback", "life": "resident", "target": "main"}, take=tag)
        self.assertTrue(res["ok"], res)
        self.assertNotIn("secret", res)
        h = self.s.store.get(one["hook"]["id"])
        self.assertEqual((h["life"], h["target"], h["created"]["by"]), ("once", "order:" + atomic.OID, "order:" + atomic.OID))
        self.assertEqual(ask(take=tag)["why"], "create_again", "once only")
        other = hashlib.sha256(self.s.asked[0][1]).hexdigest()
        self.assertEqual(ask(take=other)["why"], "no_grant", "the order's limit is checked again")
        self.assertEqual(len(self.s.store.doc["hooks"]), 1)

    def test_an_older_command_or_host_still_works_with_this_one(self):
        res = run(self.s.cli({"t": "create", "hook": {"preset": "hmac"}}))
        self.assertEqual(self.s.store.keys(res["hook"]["id"]), [res["secret"].encode()])
        real = self.s.cli
        with patch.object(self.s, "cli", lambda req: real({k: v for k, v in req.items() if k != "hold"})):
            self.assertIsNone(self.create("url")[1])
        h = next(h for h in self.s.store.live() if h["auth"]["kind"] == "token")
        self.assertEqual((self.out / "k.secret").read_bytes(), self.s.store.keys(h["id"])[0] + b"\n")


class RotateAResidentHookToAChosenPlace(Commands):
    def rows(self):
        plain, link = self.make("resident"), self.make("resident", preset="form", auth={})
        return [(plain, f"file:{self.out}/k.secret", "k.secret"), (plain, f"env:{self.out}/app.env#KEY", "app.env"),
                (link, f"file:{self.out}/k.secret", "k.secret"), (plain, "file:k.secret", "k.secret")]

    def rotate(self, h, *more, answer=None):
        self.host.ask.reset_mock()
        self.host.ask.side_effect = answer or (lambda *a, **k: {"behavior": "allow"})
        cwd = os.getcwd()
        os.chdir(self.out)                            # `file:k.secret`: the caller's directory, not the host's
        try:
            return self.cli("rotate", h["id"], "--json", "--grace", "0", *more)
        finally:
            os.chdir(cwd)

    def test_the_new_secret_goes_where_the_command_says_after_the_same_card(self):
        for h, dest, name in self.rows():
            for there in (False, True):
                with self.subTest(dest=dest[-12:], kind=h["auth"]["kind"], there=there):
                    for p in self.out.iterdir():
                        p.unlink()
                    if there:
                        self.old_files(h)
                    before = self.state(), self.outside(), self.s.store.keys(h["id"])
                    host_dir = os.getcwd()

                    async def answer(*a, **k):
                        self.assertEqual((self.state(), self.outside(), self.s.store.keys(h["id"])), before, "nothing before the owner says yes")
                        os.chdir(host_dir)            # the host is another process, in its own directory
                        return {"behavior": "allow"}
                    out, end = self.rotate(h, "--secret-out", dest, answer=answer)
                    self.assertIsNone(end)
                    key = self.s.store.keys(h["id"])[0]
                    self.assertNotEqual([key], before[2])
                    full = f"{self.out}/{name}"
                    self.assertEqual(json.loads(out.getvalue())["secret_file"], full + ("#KEY" if "#" in dest else ""))
                    self.assertTrue(Path(full).read_bytes().endswith(b"%s%s\n" % (b"KEY=" if "#" in dest else b"", key)))
                    self.assertEqual(self.files(self.default), {}, "nothing in the default place")
                    if h["auth"]["kind"] == "token":
                        self.assertEqual((self.out / f"{h['id']}.url").read_text(), self.s.url(h, key.decode()) + "\n")
                    self.assertNotIn(key.decode(), out.getvalue())
                    # the approval: one card, the same tool and fields as without --secret-out
                    self.host.ask.assert_called_once()
                    tool, inp = self.host.ask.call_args.args
                    self.assertEqual((tool, self.host.ask.call_args.kwargs), (RESIDENT_CARD, {"batch": False}))
                    self.assertEqual(set(inp), {"card", "hook", "rotate", "destination", "replacement_sha256", "grace", "hook_sha256", "key_generation"})
                    self.assertEqual(inp["destination"], dest.replace("file:k.secret", f"file:{full}"))

    def test_without_it_the_default_place_as_before(self):
        h = self.make("resident")
        sent, real = [], self.s.cli
        with patch.object(self.s, "cli", lambda req: (sent.append(dict(req)), real(req))[1]):
            out, end = self.rotate(h)
        self.assertIsNone(end)
        self.assertEqual(sent, [{"t": "rotate", "id": h["id"], "grace": "0", "hold": True}])
        self.assertEqual(json.loads(out.getvalue())["secret_file"], f"{self.default}/{h['id']}.secret")
        self.assertEqual(self.host.ask.call_args.args[1]["destination"], f"file:{self.default}/{h['id']}.secret")
        self.host.ask.assert_called_once()

    def test_denied_or_not_writable_changes_nothing(self):
        for h, dest, _ in self.rows()[:3]:
            for name, broken, answer, words in (("denied", contextlib.nullcontext, {"behavior": "deny"}, "not_approved"),
                                                ("full", self.no_replace, {"behavior": "allow"}, "write_failed"),
                                                ("half written", self.cut_short, {"behavior": "allow"}, "write_failed"),
                                                ("not saved", self.disk_full, {"behavior": "allow"}, "not_saved"),
                                                ("record cut short", self.record_cut_short, {"behavior": "allow"}, "not_saved")):
                with self.subTest(dest=dest[-12:], kind=h["auth"]["kind"], why=name):
                    self.old_files(h)
                    before = self.state(), self.outside(), self.files(self.default)
                    with broken():
                        out, _ = self.rotate(h, "--secret-out", dest, answer=lambda *a, **k: answer)
                    self.assertEqual(json.loads(out.getvalue())["why"], words)
                    self.assertEqual((self.state(), self.outside(), self.files(self.default)), before)
                    self.host.ask.assert_called_once()


class ARevocationTheDiskRefuses(Commands):
    @contextlib.contextmanager
    def nothing_new(self):
        """No write works at all, not even an empty file or a rename; a file can still be removed."""
        real = os.open

        def refuse(path, flags, *a, **kw):
            if flags & os.O_CREAT and "/hooks/" in str(path):
                raise FULL
            return real(path, flags, *a, **kw)

        def no(*a, **kw):
            raise FULL
        with patch.object(hooks.os, "open", refuse), patch.object(hooks.os, "replace", no):
            yield

    FAULTS = ("disk_full", "record_cut_short", "nothing_new")

    def deliver(self, h, key, **meta):
        body = json.dumps({"type": "paid", "n": os.urandom(4).hex()}).encode()
        hd, tok = hooks.sign_test(h, key, body, self.now)
        return run(self.s.handle({**meta_for(h, hd, tok, ip="198.51.100.7"), **meta}, body))[0]

    def revoked_but_not_saved(self, broken, **spec):
        h = self.make(spec.pop("life", "ttl"), **spec)
        key, before = self.s.store.keys(h["id"])[0], self.state()
        self.assertEqual(self.deliver(h, key), 200)
        before = self.state()
        with getattr(self, broken)():
            out, end = self.cli("revoke", h["id"])
        self.assertEqual(out.getvalue(), "")
        self.assertIn("还没写进磁盘", str(end))
        self.assertIn("已停止接收", str(end))
        self.assertNotIn("没在运行", str(end))
        disk, was = self.state()[1], before[1]
        marks = {} if broken == "nothing_new" else {f"secrets/{h['id']}.revoked": b""}
        gone = {f"secrets/{h['id']}.json", f"secrets/{h['id']}.seal.json"}
        self.assertEqual(disk, {**{k: v for k, v in was.items() if k not in gone}, **marks}, "the old record whole, no secret, no stray file")
        want = json.loads(before[0])
        want["hooks"][h["id"]].update(state="revoked", ended=round(self.now))
        self.assertEqual(json.loads(self.state()[0]), want)
        return h, key

    def refuses(self, h, key, code=410):
        with self.disk_full():
            for more in ({}, {"local": True}):
                self.assertEqual(self.deliver(h, key, **more), code)
        with self.nothing_new():
            self.assertEqual(self.deliver(h, key), code, "no room to log it: the same answer")
        self.assertEqual(self.s.store.get(h["id"]).get("count"), 1)
        self.assertNotIn(h["id"], json.loads(self.s.ids_text())["h"])

    def test_it_takes_nothing_any_more_and_says_it_is_not_saved(self):
        for broken in self.FAULTS:
            for spec in ({}, {"life": "resident"}, {"e2e": False, "life": "once", "wake": None}):
                with self.subTest(broken=broken, spec=spec):
                    h, key = self.revoked_but_not_saved(broken, **spec)
                    self.refuses(h, key)
                    self.assertTrue(self.host.broadcasts, "the phone is told to re-read")
                    for t, more in (("update", {"set": {"name": "x"}}), ("rotate", {}), ("update", {"set": {"life": "resident"}})):
                        self.assertEqual(run(self.s.cli({"t": t, "id": h["id"], **more})), {"ok": False, "why": "revoked"})
                    listed, _ = self.cli("list")
                    row = next(x for x in listed.getvalue().split("\n") if h["id"][:8] in x)
                    self.assertIn("还没写进磁盘", row, "never listed as simply revoked, nor missing")
                    self.assertTrue(run(self.s.cli({"t": "show", "id": h["id"]}))["hook"]["unsaved"])
                    self.s.store.save()

    def test_a_restart_before_it_could_be_saved(self):
        for broken in self.FAULTS:
            with self.subTest(broken=broken):
                h, key = self.revoked_but_not_saved(broken)
                self.assertEqual(json.loads(self.state()[1]["hooks.json"])["hooks"][h["id"]]["state"], "active", "all the disk knows")
                self.restart()                                          # the disk is still full
                self.assertEqual(self.s.store.keys(h["id"]), [])
                if broken == "nothing_new":                             # not even an empty mark could be left: back, but without a secret
                    self.assertEqual(self.deliver(h, key), 401)
                with self.disk_full():
                    if broken != "nothing_new":
                        self.assertEqual(self.s.store.get(h["id"])["state"], "revoked")
                        self.refuses(h, key)
                        self.assertIn(h["id"], [x["id"] for x in run(self.s.cli({"t": "list"}))["hooks"] if x.get("unsaved")])
                self.assertTrue(run(self.s.cli({"t": "revoke", "id": h["id"]}))["ok"])
                self.saved(h)

    def saved(self, h):
        doc, files = self.state()
        self.assertEqual(json.loads(files["hooks.json"]), json.loads(doc), "memory = disk")
        self.assertEqual(json.loads(doc)["hooks"][h["id"]]["state"], "revoked")
        self.assertEqual([n for n in files if n.startswith("secrets/" + h["id"])], [])
        self.assertEqual(self.s.store.unsaved, set())
        view = run(self.s.cli({"t": "show", "id": h["id"]}))["hook"]
        self.assertNotIn("unsaved", view)
        self.assertNotIn(h["id"], [x["id"] for x in run(self.s.cli({"t": "list"}))["hooks"]])
        self.restart()
        self.assertEqual(self.s.store.get(h["id"])["state"], "revoked", "and after a restart")

    def test_the_next_write_that_works_saves_it(self):
        def other_hook():
            self.assertTrue(self.update(self.other, {"note": "x"})["ok"])

        def other_delivery():
            self.assertEqual(self.post(self.other, {"type": "paid", "n": os.urandom(4).hex()})[0], 200)

        def again():
            self.assertTrue(run(self.s.cli({"t": "revoke", "id": self.h["name"]}))["ok"], "by its name too")

        def by_itself():
            async def go():
                self.s._save_later()
                for _ in range(200):
                    await asyncio.sleep(0.01)
                    if self.s._late.done():
                        return
            with patch.object(hook_service, "SAVE_RETRY", 0.01):
                run(go())
            self.assertTrue(self.s._late.done())

        def stop():
            run(self.s.stop())

        def start():
            self.restart()
            self.s.store.prune()
        for how in (other_hook, other_delivery, again, by_itself, stop, start):
            for broken in ("disk_full", "record_cut_short"):
                with self.subTest(how=how.__name__, broken=broken):
                    self.other = self.make("ttl", name="other-" + os.urandom(2).hex())
                    self.h, _ = self.revoked_but_not_saved(broken, name="gone-" + os.urandom(2).hex())
                    how()
                    self.saved(self.h)

    def test_it_keeps_trying_while_the_disk_is_full(self):
        async def go():
            with verified(), patch.object(hook_service, "SAVE_RETRY", 0.01):
                with self.disk_full():
                    res = await self.s.cli({"t": "revoke", "id": h["id"]})
                    self.assertEqual((res["ok"], res["why"]), (False, "revoke_not_saved"))
                    await asyncio.sleep(0.1)
                    self.assertEqual(self.s.store.unsaved, {h["id"]})
                self.host.broadcasts.clear()
                await asyncio.wait_for(self.s._late, 5)
                self.assertTrue(self.host.broadcasts, "the phone re-reads once it is saved")
        h = self.make("ttl")
        run(go())
        self.saved(h)

    def test_serve_starts_with_the_disk_still_full_and_catches_up(self):
        h, key = self.revoked_but_not_saved("disk_full")
        self.restart()

        async def go():
            with patch.object(hook_service, "SAVE_RETRY", 0.01), patch.object(hook_service, "SOCK_NAME", "s"), patch.dict(os.environ):
                with self.disk_full():
                    await self.s.start()
                    body = b"{}"
                    hd, tok = hooks.sign_test(h, key, body, self.now)
                    self.assertEqual((await self.s.handle(meta_for(h, hd, tok), body))[0], 410)
                await asyncio.wait_for(self.s._late, 5)
                await self.s.stop()
        run(go())
        self.saved(h)

    def test_another_change_that_fails_does_not_bring_it_back(self):
        other = self.make("ttl")
        h, key = self.revoked_but_not_saved("disk_full")
        before = self.state()
        with self.disk_full(), self.assertRaises(OSError):
            self.update(other, {"note": "x"})
        self.assertEqual(self.state(), before)
        self.refuses(h, key)
        self.update(other, {"note": "x"})
        self.saved(h)

    def test_the_phone_is_not_told_it_worked(self):
        for broken in self.FAULTS:
            with self.subTest(broken=broken):
                h = self.make("resident")
                self.host.send_app = AsyncMock()
                s = SimpleNamespace(device="dev1")
                say = lambda **kw: run(self.s.on_phone(s, kw["t"], {"r": "A" * 22, **kw}))  # noqa: E731
                with getattr(self, broken)():
                    say(t="hook_set", op="revoke", id=h["id"])
                    self.assertEqual(self.host.send_app.call_args.args[1], {"t": "hook_list_res", "r": "A" * 22, "ok": False, "why": "revoke_not_saved"})
                    say(t="hook_list")
                    row = next(x for x in self.host.send_app.call_args.args[1]["hooks"] if x["id"] == h["id"])
                    self.assertEqual((row["state"], row.get("unsaved")), ("revoked", True))
                say(t="hook_set", op="revoke", id=h["id"])
                res = self.host.send_app.call_args.args[1]
                self.assertEqual((res["ok"], [x.get("unsaved") for x in res["hooks"] if x["id"] == h["id"]]), (True, [None]))

    def test_with_room_a_revocation_is_as_before(self):
        h = self.make("resident", e2e=True)
        out, end = self.cli("revoke", h["id"], "--json")
        self.assertIsNone(end)
        self.assertEqual(json.loads(out.getvalue()), {"ok": True, "hook": self.s.view(h)})
        self.assertNotIn("unsaved", out.getvalue())
        self.assertIsNone(getattr(self.s, "_late", None))
        self.assertEqual([p.name for p in (Path(self.tmp) / "hooks/secrets").iterdir()], [])
        out, end = self.cli("revoke", self.make("ttl", name="plain")["id"])
        self.assertIsNone(end)
        self.assertTrue(out.getvalue().startswith("· 已撤销 "))


class AnEndedHook(Commands):
    """Revoked, expired or used, named by its full id: the phone's pause / resume say so and write nothing (`rotate`: channel_tail)."""
    WHY = {"revoked": "revoked", "expired": "ended", "used": "ended"}

    def ended(self, how):
        h = self.make({"used": "once"}.get(how, "ttl"), e2e=how != "used")
        if how == "revoked":
            self.assertTrue(run(self.s.cli({"t": "revoke", "id": h["id"]}))["ok"])
        elif how == "expired":
            h["expires"] = round(self.now) - 1
        else:
            self.assertEqual(self.post(h, {"type": "paid"})[0], 200)
        self.assertEqual(self.s.store.get(h["id"])["state"], how)
        return h

    def test_the_phone_cannot_pause_or_resume_it(self):
        s = SimpleNamespace(device="dev1")
        for how, why in self.WHY.items():
            h = self.ended(how)
            for op in ("pause", "resume"):
                with self.subTest(how=how, op=op):
                    self.host.send_app = AsyncMock()
                    before = self.state()
                    run(self.s.on_phone(s, "hook_set", {"r": "A" * 22, "op": op, "id": h["id"]}))
                    self.assertEqual(self.host.send_app.call_args.args[1], {"t": "hook_list_res", "r": "A" * 22, "ok": False, "why": why})
                    self.assertEqual(self.state(), before)

    def test_a_stray_key_file_goes_at_the_next_start(self):
        """Left by a `rotate` of an ended hook before this fix. Only a file whose hook is on record as ended is taken."""
        gone = [self.ended(how) for how in self.WHY]
        old = self.ended("revoked")
        old["ended"] -= hooks.KEEP + 1                   # its record goes at the same start
        live = self.make("ttl", e2e=True)
        self.s.store.save()
        d = Path(self.tmp) / "hooks/secrets"
        keep = self.files(d)
        self.assertEqual(set(keep), {live["id"] + ".json", live["id"] + ".seal.json"})
        for h in [*gone, old]:
            for end in (".json", ".seal.json"):
                (d / (h["id"] + end)).write_bytes(b'{"cur":"c3RyYXk"}')
        keep["B" * 22 + ".json"] = b'{"cur":"dW5rbm93bg"}'            # no record of it: not ours to judge
        (d / ("B" * 22 + ".json")).write_bytes(keep["B" * 22 + ".json"])
        self.restart()
        self.s.store.prune()
        self.assertEqual(self.files(d), keep)
        self.assertNotIn(old["id"], self.s.store.doc["hooks"])


class ARevokedOwnerChannelTheDiskRefuses(owner_channel.Base):
    disk_full = atomic.AWriteFails.disk_full

    @contextlib.contextmanager
    def log_cut_short(self):
        real = os.fdopen

        def fdopen(fd, mode="r", *a, **kw):
            if mode != "a":
                return real(fd, mode, *a, **kw)
            with real(fd, mode, *a, **kw) as f:
                f.write('"ri')
            raise FULL
        with patch.object(hooks.os, "fdopen", fdopen):
            yield

    async def test_it_speaks_for_nobody_and_is_voided_for_good_later(self):
        for n, broken in enumerate((self.disk_full, self.log_cut_short), 1):
            with self.subTest(broken=broken.__name__):
                h, _ = await self.create(f"chat-{n}")
                self.assertTrue((await self.register(h["id"]))["ok"])
                with broken():
                    res = await self.svc.cli({"t": "revoke", "id": h["id"]})
                self.svc._late.cancel()
                self.assertEqual((res["ok"], res["why"]), (False, "revoke_not_saved"))
                self.assertIsNone(self.svc.owner_name(h))
                again = hooks.Store(self.host.st.root)                 # the next serve reads the disk
                self.assertEqual((again.get(h["id"])["state"], again.keys(h["id"])), ("revoked", []))
                self.svc.store.save()
                self.assertTrue(self.svc.store.owner_revoked(f"rid-{n}"))
                self.assertEqual((h["owner_off"]["why"], "owner" in h), ("revoked", False))
                self.assertEqual((self.svc.store.dir / "owner-off.log").read_text(), "".join(f'"rid-{i}"\n' for i in range(1, n + 1)))


class TheOwnersOwnGroupMessage(unittest.TestCase):
    def page(self, source):
        seen = []
        host = SimpleNamespace(st=SimpleNamespace(log=lambda *a, **k: None), agent=None, sessions={}, emit=lambda *a, **k: None,
                               _remember=lambda *a, **k: None, _setup_round_trip=AsyncMock(),
                               hist_add=lambda src, *a, **k: (seen.append(src), {"id": 1})[1])
        s = SimpleNamespace(device="telegram:-100:7", name="n", cid=0, source_kind=source["kind"], provenance=source)
        with patch.object(serve, "_hb_touch", lambda h: None), patch.object(report_actions, "phone_source", return_value=None):
            run(serve.Host._accept(host, s, provenance.header(source) + "\n" + provenance.body("派", source), None))
        return seen[0]

    def test_only_the_owner_is_marked_and_the_role_stays(self):
        P = provenance
        for source, mine in ((P.telegram_group(-100, 7, "family", 7), True), (P.telegram_group(-100, 8, "family", 7), None),
                             (P.telegram_group(-100, 8, "proxy", 7), None), (P.telegram_owner(7), None), (P.telegram_forward(7), None),
                             (P.email_owner("a@example.com"), None), (P.email_guest("b@example.com"), None), (P.wechat_owner(), None)):
            with self.subTest(source=source):
                src = self.page(source)
                self.assertEqual((src.get("owner_id"), src["source_kind"], src["source_role"]), (mine, source["kind"], source["role"]))
        self.assertRegex(self.page(P.telegram_group(-100, 7, "family", 7))["text"], r"\A【[^\n]*】\n派\Z", "what the page takes off again")


if __name__ == "__main__":
    unittest.main()
