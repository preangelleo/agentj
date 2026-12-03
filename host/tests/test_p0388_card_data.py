"""0.30.88 (ticket st_o_kcUT8op97g5fU2RcN56g item 4): `agentj card data get|set` reads / replaces an owner card's data file
through the host — inside the Agent fence over elevate.sock (its view of the state folder is empty), outside it directly —
with the template's checks and an atomic replace, and never any other path."""
import _hermetic  # noqa: F401  (first: a throw-away AGENTJ_STATE_DIR for this process)
import asyncio
import contextlib
import copy
import io
import json
import os
import pathlib
import tempfile
import unittest
import unittest.mock
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from agentj import elevate, fence, jcards, jcards_card_data

AJ = pathlib.Path(__file__).resolve().parents[2]
SAMPLE = {"items": [{"id": "a1", "text": "买牛奶", "done": False}, {"id": "a2", "text": "Pay the bill", "done": True}]}


def checklist_card():
    doc = copy.deepcopy(json.loads((jcards.official_dir("todo") / "card.json").read_text(encoding="utf-8")))
    doc.update({"id": "errands", "name": {"zh": "杂事", "en": "Errands"}, "aliases": []})
    return doc


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="p0388-")
        self.addCleanup(t.cleanup)
        self.tmp = pathlib.Path(t.name)
        self.root = self.tmp / "state"
        self.root.mkdir()
        doc = checklist_card()
        folder = self.tmp / "card"
        (folder / "sample").mkdir(parents=True)
        (folder / "card.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        (folder / "sample" / doc["data"]["file"]).write_text(json.dumps(SAMPLE, ensure_ascii=False), encoding="utf-8")
        r = jcards.apply(self.root, folder)
        self.assertTrue(r["ok"], r)
        self.data = jcards.data_dir(self.root, "errands") / doc["data"]["file"]
        self.assertTrue(self.data.is_file())
        env = {k: v for k, v in os.environ.items() if k not in (fence.FENCED_ENV, elevate.ENV, *fence._SOCK_ENV)}
        p = unittest.mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def cli(self, *args, state=None, stdin=None):
        os.environ["AGENTJ_STATE_DIR"] = str(state or self.root)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                unittest.mock.patch("sys.stdin", SimpleNamespace(buffer=io.BytesIO(stdin or b""))):
            code = jcards.command(["data", *args])
        return code, out.getvalue(), err.getvalue()

    def new_file(self, obj, name="new.json"):
        p = self.tmp / name
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return str(p)

    def leftovers(self):
        return sorted(n for n in os.listdir(self.data.parent) if n.endswith(".tmp"))


class FenceOff(Base):
    """Isolation off: the command runs on the host itself (serve is never asked)."""

    def test_get_set_locally_checked_and_atomic(self):
        def no_serve(*a, **k):
            raise AssertionError("outside the fence the command must not need serve")
        with unittest.mock.patch.object(elevate, "client_request", no_serve):
            code, out, _ = self.cli("get", "errands", "--json")
            got = json.loads(out)
            self.assertEqual((code, got["ok"], json.loads(got["text"])), (0, True, SAMPLE))
            ino = self.data.stat().st_ino
            # batch "delete": the owner ticked two items done → the skill sets the remaining list
            keep = {"items": [{"id": "a3", "text": "新的一条"}]}
            code, out, _ = self.cli("set", "errands", "--file", self.new_file(keep), "--revision", got["revision"], "--json")
            r = json.loads(out)
            self.assertEqual((code, r["ok"]), (0, True), r)
            self.assertEqual(json.loads(self.data.read_text(encoding="utf-8")), keep)
            self.assertNotEqual(self.data.stat().st_ino, ino)                    # replaced by rename, not rewritten in place
            self.assertEqual(self.data.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.leftovers(), [])
            self.assertEqual(r["revision"], jcards_card_data.revision(self.data.read_bytes()))
            # the stale revision from before → conflict, nothing written
            code, out, _ = self.cli("set", "errands", "--file", self.new_file(SAMPLE), "--revision", got["revision"], "--json")
            self.assertEqual((code, json.loads(out)["why"]), (1, "conflict"))
            self.assertEqual(json.loads(self.data.read_text(encoding="utf-8")), keep)
            # the template's checks run before anything is written
            now = self.data.read_bytes()
            for bad, why in (("{not json", "bad_json"), ({"items": "x"}, "bad_shape"),
                             ({"items": [{"id": "a", "text": "x"}, {"id": "a", "text": "y"}]}, "dup_id"),
                             ({"items": [{"text": ""}]}, "bad_item"), ({"items": [{"text": "x", "done": "yes"}]}, "bad_item"),
                             ({"items": [{"text": "x", "id": "../a"}]}, "bad_item"),
                             ({"items": [{"text": "x"}] * (jcards.ITEMS_MAX + 1)}, "too_many"),
                             ("x" * (jcards.DATA_DEFAULT + 1), "too_large")):
                code, out, _ = self.cli("set", "errands", "--file", self.new_file(bad), "--json")
                self.assertEqual((code, json.loads(out)["why"]), (1, why), bad if isinstance(bad, str) else json.dumps(bad)[:60])
            self.assertEqual(self.data.read_bytes(), now)
            self.assertEqual(self.leftovers(), [])
            # stdin, plain output
            code, out, err = self.cli("set", "errands", "--file", "-", stdin=json.dumps(SAMPLE).encode())
            self.assertEqual(code, 0, err)
            self.assertIn("revision", out)
            code, out, err = self.cli("get", "errands")
            self.assertEqual((code, json.loads(out)), (0, SAMPLE))
            self.assertIn("revision " + jcards_card_data.revision(self.data.read_bytes()), err)

    def test_only_an_owner_cards_own_data_file(self):
        for cid, why in (("todo", "official"), ("notes", "official"), ("nope", "not_found"), ("../x", "not_found")):
            code, out, _ = self.cli("set", cid, "--file", self.new_file(SAMPLE), "--json")
            self.assertEqual((code, json.loads(out)["why"]), (1, why), cid)
        self.assertEqual(json.loads(self.cli("get", "todo", "--json")[1])["use"], "agentj card todo")
        # a link planted in place of the data file (or of the folder) is never followed, read or written through
        outside = self.tmp / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        self.data.unlink()
        self.data.symlink_to(outside)
        for args in (("get", "errands", "--json"), ("set", "errands", "--file", self.new_file(SAMPLE), "--json")):
            code, out, _ = self.cli(*args)
            self.assertEqual((code, json.loads(out)["why"]), (1, "refused"))
        self.assertEqual(outside.read_text(encoding="utf-8"), "{}")
        self.data.unlink()
        folder = self.data.parent
        for n in os.listdir(folder):
            os.unlink(folder / n)
        folder.rmdir()
        (self.tmp / "elsewhere").mkdir()
        folder.symlink_to(self.tmp / "elsewhere")
        code, out, _ = self.cli("set", "errands", "--file", self.new_file(SAMPLE), "--json")
        self.assertEqual((code, json.loads(out)["why"]), (1, "refused"))
        self.assertEqual(os.listdir(self.tmp / "elsewhere"), [])


class Review(Base):
    """Security review 0388 F1–F5."""

    def test_hard_link_lock_nesting_plaza_and_secrets(self):
        # F1: a hard link planted at the data name is never read back (macOS lets a fenced process link())
        hidden = self.tmp / "hidden.json"
        hidden.write_text('{"items": ["marker"]}', encoding="utf-8")
        self.data.unlink()
        os.link(hidden, self.data)
        for args in (("get", "errands", "--json"), ("set", "errands", "--file", self.new_file(SAMPLE), "--revision", "0" * 64, "--json")):
            code, out, _ = self.cli(*args)
            self.assertEqual((code, json.loads(out)["why"]), (1, "refused"), args)
            self.assertNotIn("marker", out)
        self.assertEqual(hidden.read_text(encoding="utf-8"), '{"items": ["marker"]}')
        self.data.unlink()
        self.data.write_text(json.dumps(SAMPLE), encoding="utf-8")
        self.data.chmod(0o600)
        # F2: a lock held by someone else → busy within the bound, never an unbounded wait
        import fcntl
        import time
        fd = os.open(self.data.parent / ".data-write.lock", os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        t0 = time.monotonic()
        with unittest.mock.patch.object(jcards_card_data, "LOCK_WAIT", 0.3):
            code, out, _ = self.cli("set", "errands", "--file", self.new_file(SAMPLE), "--json")
        self.assertEqual((code, json.loads(out)["why"]), (1, "busy"))
        self.assertLess(time.monotonic() - t0, 5)
        fcntl.flock(fd, fcntl.LOCK_UN)
        # F3: deep nesting is bad_json, not a crash of serve's handler
        r = jcards_card_data.serve_request(self.root, {"op": "set", "id": "errands", "text": "[" * 30000 + "]" * 30000})
        self.assertEqual(r["why"], "bad_json")
        # F5: text privacy.redact would mask never goes to the Agent
        key = "AKIA" + "Q3EGRKX7" + "PLM2VN4B"
        self.data.write_text(json.dumps({"items": [{"id": "k", "text": "key " + key}]}), encoding="utf-8")
        code, out, _ = self.cli("get", "errands", "--json")
        self.assertEqual((code, json.loads(out)["why"]), (1, "secret_like"))
        self.assertNotIn(key, out)
        # F4: a plaza card the owner has not approved is refused
        from agentj import jcards_pkg
        with unittest.mock.patch.object(jcards_pkg, "sources", lambda root: {"errands": [{"card_sha": "x"}]}):
            for args in (("get", "errands", "--json"), ("set", "errands", "--file", self.new_file(SAMPLE), "--json")):
                code, out, _ = self.cli(*args)
                self.assertEqual((code, json.loads(out)["why"]), (1, "review"), args)


class FenceOn(Base):
    """Isolation on: the Agent's view of the state folder is empty; the command goes to serve on elevate.sock and serve —
    the real elevate dispatch — reads / writes the host's file."""

    def elevator(self):
        e = elevate.Elevator.__new__(elevate.Elevator)
        e.st = SimpleNamespace(root=self.root)
        e.host = SimpleNamespace(st=e.st, agent=SimpleNamespace(session=None, cur_send=None, proc=None, kind="claude"), agent_cfg={},
                                 _agent_pids=lambda: set(), kp=SimpleNamespace(pub=b"h" * 32), channel="synthetic-channel",
                                 hist=SimpleNamespace(epoch="synthetic"), stopped=lambda: False, stopping=asyncio.Event())
        return e

    def test_fenced_command_goes_through_serve(self):
        view = self.tmp / "fence-view"              # what the fenced Agent sees of the state folder: nothing
        view.mkdir()
        sock = self.root / "agentperm" / elevate.SOCK_NAME
        os.environ.update({fence.FENCED_ENV: "1", elevate.ENV: str(sock)})
        self.assertTrue(fence.inside())
        e, calls = self.elevator(), []

        def via_serve(st, req, timeout=0, on_card=None, path=None):
            calls.append((req, str(path)))
            out = []

            async def go():
                r = asyncio.StreamReader()
                r.feed_data((json.dumps(req, ensure_ascii=False) + "\n").encode())
                r.feed_eof()
                w = SimpleNamespace(get_extra_info=lambda k: None, write=out.append, drain=AsyncMock(), close=Mock())
                await e.on_client(r, w)
            asyncio.run(go())
            return json.loads(b"".join(out))

        with unittest.mock.patch.object(elevate, "client_request", via_serve):
            code, out, _ = self.cli("get", "errands", "--json", state=view)
            got = json.loads(out)
            self.assertEqual((code, json.loads(got["text"])), (0, SAMPLE), got)
            self.assertEqual(calls[-1], ({"t": "jcard_data", "op": "get", "id": "errands"}, str(sock)))
            keep = {"items": [SAMPLE["items"][0]]}
            code, out, _ = self.cli("set", "errands", "--file", self.new_file(keep), "--revision", got["revision"], "--json",
                                    state=view)
            self.assertEqual((code, json.loads(out)["ok"]), (0, True), out)
            self.assertEqual(json.loads(self.data.read_text(encoding="utf-8")), keep)   # the host's file changed
            self.assertEqual(calls[-1][0]["t"], "jcard_data")
            self.assertEqual(list(view.iterdir()), [])                                 # nothing landed in the fence's view
            self.assertEqual(self.leftovers(), [])
            # serve checks again (a bad body or another card is refused there, not only in the client)
            now = self.data.read_bytes()
            code, out, _ = self.cli("set", "errands", "--file", self.new_file("[1, 2]"), "--json", state=view)
            self.assertEqual((code, json.loads(out)["why"]), (1, "bad_item"))
            for req in ({"t": "jcard_data", "op": "set", "id": "todo", "text": "{}"},
                        {"t": "jcard_data", "op": "set", "id": "errands", "text": "[]", "revision": "../../x"},
                        {"t": "jcard_data", "op": "set", "id": "errands", "text": 5},
                        {"t": "jcard_data", "op": "rm", "id": "errands"}):
                self.assertFalse(via_serve(None, req)["ok"], req)
            self.assertEqual(self.data.read_bytes(), now)
        # serve not running → a plain answer, never a fallback write into the fence's view
        with unittest.mock.patch.object(elevate, "client_request", lambda *a, **k: {"result": "unavailable"}):
            code, out, _ = self.cli("set", "errands", "--file", self.new_file(SAMPLE), "--json", state=view)
            self.assertEqual((code, json.loads(out)["why"]), (1, "no_serve"))
        self.assertEqual(list(view.iterdir()), [])


class Docs(unittest.TestCase):
    def test_skill_routes_data_changes_through_the_command(self):
        text = (AJ / "host/agentj/skills/agentj-cards/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("agentj card data get <id> --json", text)
        self.assertIn("agentj card data set <id> --file", text)
        self.assertNotIn("write `<file>.tmp`, then rename", text)
        self.assertNotIn("Put data locations", text)

    def test_subcommand_is_registered(self):
        self.assertIn("data", jcards.SUBCOMMANDS)
        cli_doc = (AJ / "docs/CLI.md").read_text(encoding="utf-8")
        self.assertIn("agentj card data", cli_doc)


if __name__ == "__main__":
    unittest.main()
