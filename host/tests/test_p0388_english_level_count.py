"""0.30.88 English Words card: owner-chosen level, owner-set daily word count, 「再来一组」 and Agent-written word banks."""
import _hermetic  # noqa: F401
import contextlib
import io
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentj import jcards, jcards_learning, jcards_learning_english as en, wire

CID = en.CARD_ID
DEVICE = wire.device_id(b"E" * 32)
OTHER = wire.device_id(b"F" * 32)


def word(w, **extra):
    return {"word": w, "phonetic": "/x/", "pos": "adjective", "example": f"The {w} answer surprised everyone.",
            "meaning": f"Meaning of {w}.", "zh": "释义", "usage": f"Use {w} before a noun.", "patterns": f"{w} plan · {w} idea",
            **extra}


def words(prefix, n, start=0):
    return [word(f"{prefix}{chr(97 + (i // 676) % 26)}{chr(97 + (i // 26) % 26)}{chr(97 + i % 26)}") for i in range(start, start + n)]


class EnglishLevelCount(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="english-level-")
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name) / "state"
        self.root.mkdir()
        self.assertTrue(jcards.set_on(self.root, CID, True))

    def get(self, device=DEVICE):
        res = jcards.phone_get(self.root, CID, learning_device=device)
        self.assertTrue(res["ok"], res)
        return res["learning"]

    def op(self, op, device=DEVICE, revision=None, **fields):
        revision = self.get(device)["revision"] if revision is None else revision
        return jcards_learning.change(self.root, CID, device, {"op": op, "revision": revision, **fields})

    def mark_current(self, device=DEVICE):
        entry = self.get(device)["entry"]["id"]
        res = self.op("mark", device, entry=entry, done=True)
        self.assertTrue(res["ok"], res)
        return entry

    def test_default_level_keeps_the_bundled_words_and_revision(self):
        learning = self.get()
        self.assertEqual(learning["total"], 5)
        e = learning["english"]
        self.assertEqual((e["level"], e["daily"], e["goal"], e["need"], e["remaining"]), ("default", 5, 5, 0, 5))
        self.assertEqual([x["id"] for x in e["levels"]], list(en.LEVELS))
        self.assertEqual(e["presets"], [5, 10, 20, 50, 100])
        self.assertGreaterEqual(e["dailyMax"], 100)
        # An untouched card keeps the revision a phone already holds (no conflict after the upgrade).
        base = jcards_learning._sample_dataset(self.root, jcards.find(self.root, CID))
        self.assertEqual(jcards_learning._dataset(self.root, jcards.find(self.root, CID))[0], base[0])

    def test_finished_five_no_longer_locks_the_day(self):
        for _ in range(5):
            self.mark_current()
            learning = self.get()
            if learning["position"] < learning["total"]:
                self.assertTrue(self.op("jump", number=learning["position"] + 1)["ok"])
        e = self.get()["english"]
        self.assertEqual((e["doneToday"], e["goal"], e["remaining"]), (5, 5, 0))
        more = self.op("more")
        self.assertTrue(more["ok"], more)
        e = more["learning"]["english"]
        self.assertEqual((e["goal"], e["need"], e["more"]), (10, 5, True))         # another set → ask the Agent for 5
        self.assertTrue(en.add(self.root, "default", {"words": words("zz", 5)})["ok"])
        learning = self.get()
        self.assertEqual((learning["total"], learning["english"]["need"]), (10, 0))

    def test_level_switch_keeps_learned_words_and_opens_first_new_word(self):
        learned = self.mark_current()
        res = self.op("settings", level="cet6", daily=20)
        self.assertTrue(res["ok"], res)
        learning = res["learning"]
        self.assertIsNone(learning["entry"])                                      # nothing written for CET-6 yet
        self.assertEqual((learning["total"], learning["completed"]), (0, 1))
        self.assertEqual((learning["english"]["need"], learning["english"]["levelName"]), (19, "大学英语六级（CET-6）"))  # 1 already today
        self.assertEqual(learning["revision"], self.get()["revision"])           # the next tap does not conflict
        self.assertTrue(self.op("more")["ok"])
        for op, fields in (("jump", {"number": 1}), ("mark", {"entry": learned, "done": True})):
            self.assertEqual(self.op(op, **fields)["why"], "bad_request")
        # The learned bundled word is never written again at another level; same batch repeats are dropped too.
        added = en.add(self.root, "cet6", {"words": [word(learned), *words("cs", 3), word("csaaa")]})
        self.assertEqual((added["added"], len(added["skipped"]), added["bank"]), (3, 2, 3))
        learning = self.get()
        self.assertEqual((learning["entry"]["id"], learning["english"]["remaining"]), ("csaaa", 3))
        self.assertEqual(learning["entry"]["sections"][1], {"title": "中文释义", "text": "释义"})
        self.mark_current()
        self.assertEqual(self.get()["completed"], 2)
        back = self.op("settings", level="default", daily=5)["learning"]
        self.assertEqual(back["completed"], 2)                                    # learned records stay across levels
        self.assertNotEqual(back["entry"]["id"], learned)                         # opens at the first unlearned word
        self.assertEqual(en.read_settings(self.root)["level"], "default")

    def test_hundred_words_a_day_in_batches(self):
        self.assertTrue(self.op("settings", level="toefl", daily=100)["ok"])
        self.assertEqual(self.get()["english"]["need"], 100)
        for batch in range(4):
            res = en.add(self.root, "toefl", {"words": words("tf", 25, batch * 25)})
            self.assertEqual((res["added"], res["bank"]), (25, (batch + 1) * 25))
        self.assertEqual(en.add(self.root, "toefl", {"words": words("tf", 26)})["why"], "bad_shape")
        for _ in range(100):
            self.mark_current()
            learning = self.get()
            if learning["position"] < learning["total"]:
                self.op("jump", number=learning["position"] + 1)
        e = self.get()["english"]
        self.assertEqual((e["doneToday"], e["goal"], e["remaining"], e["need"]), (100, 100, 0, 0))
        e = self.op("more")["learning"]["english"]
        self.assertEqual((e["goal"], e["need"]), (200, 100))
        self.assertEqual(self.get(OTHER)["english"]["doneToday"], 0)              # progress stays per remote

    def test_settings_are_checked_and_stale_revisions_conflict(self):
        stale = self.get()["revision"]
        for level, daily in (("toeic", 5), ("cet4", 0), ("cet4", en.DAILY_MAX + 1), ("cet4", "20"), ("cet4", True)):
            self.assertEqual(self.op("settings", level=level, daily=daily)["why"], "bad_request")
        self.assertTrue(self.op("settings", level="cet4", daily=37)["ok"])        # any custom count up to the max
        self.assertEqual(self.op("settings", revision=stale, level="gre", daily=5)["why"], "conflict")
        self.assertEqual(self.get()["english"]["daily"], 37)
        for _ in range(en.EXTRA_MAX // 37):
            self.assertTrue(self.op("more")["ok"])
        self.assertFalse(self.get()["english"]["more"])
        self.assertEqual(self.op("more")["why"], "bad_request")

    def test_word_batches_are_validated_and_build_their_own_lessons(self):
        bad = [
            {"words": []}, {"words": "x"}, {"word": "x"}, {"words": [word("ok")], "extra": 1},
            {"level": "gre", "words": [word("ok")]},
        ]
        for payload in bad:
            self.assertEqual(en.add(self.root, "cet4", payload)["why"], "bad_shape", payload)
        for item in (word("two\nlines"), word("1abc"), word("ok", id="../x"), word("ok", example=""),
                     {"word": "ok", "meaning": "m"}, word("ok", zh="x" * 201), word("ok", usage="AKIA" + "Q3EGRKX7" + "PLM2VN4B")):
            res = en.add(self.root, "cet4", {"words": [word("fine"), item]})
            self.assertEqual((res["why"], res.get("at")), ("bad_word", 1), item)
        self.assertEqual(en.add(self.root, "toeic", {"words": [word("ok")]})["why"], "bad_level")
        res = en.add(self.root, "cet4", {"level": "cet4", "words": [word("well-being"), word("it's")]})
        self.assertTrue(res["ok"], res)
        bank, _ = en.read_bank(self.root, "cet4")
        self.assertEqual([x["id"] for x in bank], ["well-being", "its"])
        self.assertEqual(bank[0]["subtitle"], "/x/ · adjective")
        self.assertEqual([s["title"] for s in bank[0]["sections"]], ["Meaning", "中文释义", "Usage", "Common patterns"])
        jcards.set_on(self.root, CID, False)
        self.assertEqual(en.add(self.root, "cet4", {"words": [word("later")]})["why"], "not_found")

    def test_damaged_files_never_brick_the_card(self):
        (self.root / jcards_learning.PROGRESS_DIR).mkdir(mode=0o700)
        (self.root / jcards_learning.PROGRESS_DIR / f"{CID}.settings.json").write_text("{nope")
        self.assertEqual(self.get()["english"]["level"], "default")
        self.assertTrue(self.op("settings", level="ielts", daily=10)["ok"])
        (self.root / en.WORDS_DIR).mkdir(mode=0o700, exist_ok=True)
        (self.root / en.WORDS_DIR / f"{CID}.ielts.json").write_text("[]")
        self.assertEqual(self.get()["english"]["remaining"], 0)
        self.assertEqual(en.add(self.root, "ielts", {"words": [word("ok")]})["why"], "unreadable")
        self.assertEqual((self.root / en.WORDS_DIR / f"{CID}.ielts.json").read_text(), "[]")   # never overwritten

    def test_other_learning_cards_are_unchanged(self):
        self.assertFalse(en.applies({"official": False, "id": CID, "doc": {"template": "learning"}}))
        import test_learning_card as support
        helper = SimpleNamespace(base=self.root.parent)
        self.assertTrue(jcards.apply(self.root, support.LearningCardTest.course(helper))["ok"])
        learning = jcards.phone_get(self.root, "first-course", learning_device=DEVICE)["learning"]
        self.assertNotIn("english", learning)
        res = jcards_learning.change(self.root, "first-course", DEVICE,
                                     {"op": "settings", "level": "gre", "daily": 5, "revision": learning["revision"]})
        self.assertEqual(res["why"], "bad_request")

    def test_cli_inspect_add_and_the_fenced_path(self):
        args = jcards.parser().parse_args(["words", CID, "--level", "gre"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(jcards_learning_english_command(args, self.root), 0)
        shown = json.loads(out.getvalue())
        self.assertEqual((shown["level"], shown["bank"], shown["batchMax"]), ("gre", 0, en.BATCH_MAX))
        self.assertIn("Notice", shown["known"])
        batch = pathlib.Path(self.root.parent / "batch.json")
        batch.write_text(json.dumps({"words": words("gr", 3)}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(jcards_learning_english_command(
                jcards.parser().parse_args(["words", CID, "--level", "gre", "--file", str(batch)]), self.root), 0)
        self.assertEqual(json.loads(out.getvalue())["added"], 3)
        batch.write_text("{")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(jcards_learning_english_command(
                jcards.parser().parse_args(["words", CID, "--level", "gre", "--file", str(batch)]), self.root), 1)
        self.assertEqual(json.loads(out.getvalue())["why"], "bad_json")
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            jcards.parser().parse_args(["words", "tang-song-learning", "--level", "gre"])
        # Inside the fence the command asks serve; it never writes the bank itself.
        calls = []
        with patch("agentj.fence.inside", return_value=True), \
                patch("agentj.elevate.client_request", side_effect=lambda st, req, **kw: calls.append(req) or {"ok": True, "added": 1}):
            self.assertEqual(en._ask(self.root, {"op": "add", "level": "gre", "batch": {"words": []}})["added"], 1)
        self.assertEqual(calls, [{"t": "jcard_words", "op": "add", "level": "gre", "batch": {"words": []}}])
        with patch("agentj.fence.inside", return_value=True), \
                patch("agentj.elevate.client_request", return_value={"result": "unavailable"}):
            self.assertEqual(en._ask(self.root, {"op": "inspect", "level": "gre"})["why"], "no_serve")
        self.assertEqual(en.serve_request(self.root, {"op": "rm", "level": "gre"})["why"], "bad_shape")

    def via_elevate(self, req):
        """The real elevate.sock dispatch in serve (as test_p0388_card_data's FenceOn)."""
        import asyncio
        from unittest.mock import AsyncMock, Mock
        from agentj import elevate
        e = elevate.Elevator.__new__(elevate.Elevator)
        e.st = SimpleNamespace(root=self.root, log=lambda *a, **k: self.logged.append((a, k)))
        e.host = SimpleNamespace(st=e.st, agent=SimpleNamespace(session=None, cur_send=None, proc=None, kind="claude"), agent_cfg={},
                                 _agent_pids=lambda: set(), kp=SimpleNamespace(pub=b"h" * 32), channel="synthetic-channel",
                                 hist=SimpleNamespace(epoch="synthetic"), stopped=lambda: False, stopping=asyncio.Event())
        out = []

        async def go():
            r = asyncio.StreamReader()
            r.feed_data((json.dumps(req, ensure_ascii=False) + "\n").encode())
            r.feed_eof()
            w = SimpleNamespace(get_extra_info=lambda k: None, write=out.append, drain=AsyncMock(), close=Mock())
            await e.on_client(r, w)
        asyncio.run(go())
        return json.loads(b"".join(out))

    def test_fenced_request_through_the_real_elevate_dispatch(self):
        self.logged = []
        res = self.via_elevate({"t": "jcard_words", "op": "add", "level": "junior", "batch": {"words": words("jr", 2)}})
        self.assertEqual((res["ok"], res["added"]), (True, 2), res)
        for req in ({"op": "add", "level": "../x", "batch": {"words": [word("ok")]}},
                    {"op": "add", "level": ["junior"], "batch": {"words": [word("ok")]}},
                    {"op": "add", "level": "junior", "batch": {"words": words("jr", 26, 2)}},     # past the CLI's own check
                    {"op": "add", "level": "junior", "batch": "x"},
                    {"op": "rm", "level": "junior"}, {"op": "inspect", "level": 5}):
            self.assertFalse(self.via_elevate({"t": "jcard_words", **req})["ok"], req)
        self.assertEqual(len(en.read_bank(self.root, "junior")[0]), 2)
        actions = [k["action"] for a, k in self.logged if a and a[0] == "jcard_words"]
        self.assertEqual(actions[-2:], ["?", "inspect"])                                  # Agent text never logged
        self.assertTrue(all(set(k) == {"action", "result"} for a, k in self.logged if a and a[0] == "jcard_words"))

    def test_a_flood_from_the_fence_never_parks_serve(self):
        import threading
        self.assertTrue(en._SERVE.acquire())
        try:
            self.assertEqual(en.serve_request(self.root, {"op": "inspect", "level": "gre"})["why"], "busy")
        finally:
            en._SERVE.release()
        from agentj.state import State
        held, release = threading.Event(), threading.Event()

        def phone_write():
            with State(self.root).file_lock("card-learning"):
                held.set()
                release.wait(5)
        t = threading.Thread(target=phone_write)
        t.start()
        held.wait(5)
        try:
            with patch.object(en, "LOCK_WAIT", 0.2):
                self.assertEqual(en.add(self.root, "gre", {"words": [word("ok")]})["why"], "busy")
        finally:
            release.set()
            t.join()
        self.assertTrue(en.add(self.root, "gre", {"words": [word("ok")]})["ok"])

    def test_bank_files_are_never_followed_and_damage_stays_local(self):
        (self.root / en.WORDS_DIR).mkdir(mode=0o700)
        target = self.root.parent / "elsewhere.json"
        target.write_text(json.dumps({"schemaVersion": 1, "level": "cet4", "lessons": []}))
        (self.root / en.WORDS_DIR / f"{CID}.cet4.json").symlink_to(target)
        self.assertEqual(en.add(self.root, "cet4", {"words": [word("ok")]})["why"], "unreadable")
        self.assertEqual(json.loads(target.read_text())["lessons"], [])
        res = en.add(self.root, "kaoyan", {"words": [word("ok"), word("notice")]})    # cet4 damaged: other levels still work
        self.assertEqual((res["added"], res["skipped"]), (1, ["Notice"]))
        self.assertEqual(self.get()["english"]["level"], "default")

    def test_inspect_lists_the_level_and_only_the_latest_others(self):
        for level, n in (("cet4", 1000), ("cet6", 1000)):
            for b in range(n // 25):
                self.assertTrue(en.add(self.root, level, {"words": words({"cet4": "four", "cet6": "six"}[level], 25, b * 25)})["ok"])
        got = en.inspect(self.root, "gre")
        self.assertEqual((len(got["known"]), got["knownTotal"]), (en.KNOWN_OTHERS, 2005))
        got = en.inspect(self.root, "cet4")
        self.assertEqual(len(got["known"]), 1000 + en.KNOWN_OTHERS)
        self.assertEqual(got["known"][0], en.read_bank(self.root, "cet4")[0][0]["title"])


def jcards_learning_english_command(args, root):
    return en.command(args, root)


if __name__ == "__main__":
    unittest.main()
