"""Learning cards through the normal registry, paired handler and Plaza bundle entry points."""
import _hermetic  # noqa: F401
import asyncio
import concurrent.futures
import datetime
import hashlib
import json
import os
import pathlib
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import bundle, jcards, jcards_pkg, serve, wire

DEVICE_A = wire.device_id(b"A" * 32)
DEVICE_B = wire.device_id(b"B" * 32)


def lesson(key, **fields):
    return {
        "id": key, "title": f"Lesson {key}", "subtitle": "唐",
        "body": "第一行\n第二行\n",
        "sections": [{"title": "解读", "text": "第一段\n\n第二段"}],
        "sources": [{"title": "底本", "url": "https://example.com/public-text"}],
        **fields,
    }


class LearningCardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="learning-card-")
        self.addCleanup(temp.cleanup)
        self.base = pathlib.Path(temp.name)
        self.root = self.base / "state"
        self.root.mkdir()

    def course(self, directory="input", cid="first-course", *, lessons=None, version="1", **extra):
        folder = self.base / directory
        (folder / "sample").mkdir(parents=True, exist_ok=True)
        doc = {
            "schemaVersion": 1, "id": cid, "version": version,
            "name": {"zh": "学习卡", "en": "Learn at home"},
            "description": {"zh": "按自己的进度学", "en": "Practice at your pace"},
            "icon": "book", "accent": "noir", "template": "learning",
            "data": {"file": "lessons.json"}, **extra,
        }
        (folder / "card.json").write_text(json.dumps(doc), encoding="utf-8")
        if lessons is not False:
            value = {"schemaVersion": 1, "lessons": [lesson("a"), lesson("b")] if lessons is None else lessons}
            (folder / "sample" / "lessons.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return folder

    def get(self, cid="first-course", device=DEVICE_A):
        return jcards.phone_get(self.root, cid, learning_device=device)

    def request(self, op, revision=None, cid="first-course", device=DEVICE_A, **fields):
        from agentj import jcards_learning
        if revision is None:
            revision = self.get(cid, device)["learning"]["revision"]
        return jcards_learning.change(self.root, cid, device, {"op": op, "revision": revision, **fields})

    def test_bundled_english_keeps_legacy_progress_and_card_switch(self):
        cid = "english-word-learning"
        bundled = jcards.official_dir(cid)
        # SHA-256 of the exact preview sample before promotion, including all lesson IDs.
        preview = {
            "card.json": "dcb5d9967babd5f44d322ec316647d7d5f898feee67e1c5ebb04007d9bf88755",
            "sample/words.json": "b63e1729f0fc5a76db30c547becf3d29c2e670b51f0de9f2ec02db39950c359d",
        }
        for relative, digest in preview.items():
            self.assertEqual(hashlib.sha256((bundled / relative).read_bytes()).hexdigest(), digest)
        old_sample = self.base / "formerly-private-course"
        shutil.copytree(bundled, old_sample)

        with patch.object(jcards, "OFFICIAL", tuple(key for key in jcards.OFFICIAL if key != cid)):
            self.assertTrue(jcards.apply(self.root, old_sample)["ok"])
            self.assertFalse(jcards.find(self.root, cid)["official"])
            self.assertTrue(self.request("jump", cid=cid, number=2)["ok"])
            entry = self.get(cid)["learning"]["entry"]["id"]
            self.assertTrue(self.request("mark", cid=cid, entry=entry, done=True)["ok"])
            before = self.get(cid)["learning"]

        state = next((self.root / "cards-learning").glob("*.json"))
        saved = state.read_bytes()
        rows = [row for row in jcards.phone_list(self.root)["cards"] if row["id"] == cid]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["official"])
        self.assertTrue(rows[0]["on"])
        self.assertNotIn(cid, [row["id"] for row in jcards.phone_list(self.root, include_learning=False)["cards"]])
        self.maxDiff = None
        promoted = dict(self.get(cid)["learning"])
        self.assertEqual(promoted.pop("english")["level"], "default")     # 0.30.88: level + daily count, defaults
        self.assertEqual(promoted, before)
        self.assertEqual(state.read_bytes(), saved)
        self.assertEqual((jcards.home(self.root) / "active" / cid / "sample/words.json").read_bytes(),
                         (old_sample / "sample/words.json").read_bytes())

    def test_existing_custom_course_with_english_id_stays_private(self):
        cid = "english-word-learning"
        original = self.course(cid=cid)
        with patch.object(jcards, "OFFICIAL", tuple(key for key in jcards.OFFICIAL if key != cid)):
            self.assertTrue(jcards.apply(self.root, original)["ok"])
            self.assertTrue(self.request("jump", cid=cid, number=2)["ok"])

        rows = [item for item in jcards.phone_list(self.root)["cards"] if item["id"] == cid]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["official"])
        self.assertEqual(self.get(cid)["learning"]["position"], 2)
        exported = self.base / "exported"
        self.assertTrue(jcards.export(cid, exported, root=self.root)["ok"])
        self.assertEqual((exported / "sample/lessons.json").read_bytes(), (original / "sample/lessons.json").read_bytes())
        self.assertTrue(jcards.apply(self.root, self.course("next", cid=cid, version="2"))["ok"])
        self.assertEqual(self.get(cid)["learning"]["position"], 2)
        self.assertTrue(jcards_pkg.rollback(self.root, cid)["ok"])
        self.assertTrue(jcards.set_on(self.root, cid, True))
        self.assertEqual(self.get(cid)["learning"]["position"], 2)

        fresh_root = self.base / "fresh-state"
        fresh_root.mkdir()
        self.assertFalse(jcards.apply(fresh_root, original)["ok"])
        self.assertTrue(jcards.find(fresh_root, cid)["official"])

    def test_validation_requires_real_ordered_curriculum(self):
        for label, opts in {
            "empty": {"lessons": []},
            "missing": {"lessons": False},
            "duplicate": {"lessons": [lesson("a"), lesson("a")]},
            "credential-id": {"lessons": [lesson("AKIA" + "Q3EGRKX7" + "PLM2VN4B")]},
            "nested": {"lessons": [lesson("a", body={"text": "x"})]},
            "script": {"lessons": [lesson("a", scripts=["x"])]},
            "unsafe-link": {"lessons": [lesson("a", sources=[{"title": "unsafe", "url": "javascript:alert(1)"}])]},
            "credential-link": {"lessons": [lesson("a", sources=[{"title": "unsafe", "url": "https://example.com/?token=xxx"}])]},
            "server": {"server": {"port": 4567}},
            "wrong-file": {"data": {"file": "lessons.txt"}},
            "too-large": {"data": {"file": "lessons.json", "maxBytes": 1024},
                          "lessons": [lesson("a", body="a" * 1024)]},
        }.items():
            with self.subTest(label=label):
                self.assertTrue(jcards.load(self.course(label, **opts))[1])
        path = self.course("valid", lessons=[lesson(str(n)) for n in range(300)])
        self.assertEqual(jcards.load(path)[1], [])
        large = self.course("large", lessons=[lesson(str(n), body="詩" * 700) for n in range(300)],
                            data={"file": "lessons.json", "maxBytes": 1024 * 1024})
        self.assertGreater((large / "sample" / "lessons.json").stat().st_size, 256 * 1024)
        self.assertEqual(jcards.load(large)[1], [])

    def test_exact_original_multi_device_multi_card_and_host_restart(self):
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        self.assertTrue(jcards.apply(self.root, self.course("other", "other-course"))["ok"])
        initial = self.get()["learning"]
        self.assertEqual(initial["entry"]["body"], "第一行\n第二行\n")
        self.assertEqual(initial["entry"]["sections"][0]["text"], "第一段\n\n第二段")
        self.assertEqual((initial["position"], initial["today"], initial["completed"]), (1, None, 0))
        self.assertFalse(initial["reminder"])
        self.assertFalse((self.root / "cards-learning").exists())
        self.assertEqual(self.request("jump", number=2)["learning"]["today"], 2)
        saved = self.request("mark", entry="b", done=True)["learning"]
        self.assertEqual((saved["position"], saved["completed"], saved["done"]), (2, 1, True))
        self.assertEqual(self.get()["learning"], saved)
        self.assertEqual(self.get(device=DEVICE_B)["learning"]["completed"], 0)
        self.assertEqual(self.get("other-course")["learning"]["position"], 1)
        self.assertFalse(jcards.data_dir(self.root, "first-course").exists())

    def test_learning_units_follow_configuration_on_get_and_jump(self):
        from agentj import jcards_learning

        self.assertTrue(jcards.apply(self.root, self.course(unit_label={"zh": "首", "en": "poem"}))["ok"])
        page = self.get()["learning"]
        self.assertEqual(page["unit_label"], "首")
        jump = jcards_learning.change(self.root, "first-course", DEVICE_A,
                                      {"op": "jump", "revision": page["revision"], "number": 2}, lang="en")
        self.assertEqual(jump["learning"]["unit_label"], "poem")
        self.assertEqual(jcards.phone_get(self.root, "first-course", "en")["learning"]["unit_label"], "poem")
        for label in ("", "\n首", {"zh": "首"}, {"zh": "首", "en": False}, {"x": "首"}, 1):
            with self.subTest(label=label):
                self.assertTrue(jcards.load(self.course("bad-unit", unit_label=label))[1])

    def test_simplified_variant_keeps_canonical_content_and_formatting(self):
        from agentj import hsearch

        original = "處處聞啼鳥。  ＡBc\n\t夜來風雨聲。\n"
        sections = [{"title": "詞義", "text": "聞｜聽到  ＡBc\n覺｜睡覺"}]
        course = [lesson("a", body=original, sections=sections), lesson("b", body="English ABC", sections=[])]
        self.assertTrue(jcards.apply(self.root, self.course(lessons=course))["ok"])
        canonical = self.get()["learning"]
        self.assertNotIn("simplified", canonical)
        self.assertTrue(jcards.apply(self.root, self.course("alternate", lessons=course, learningScript="t2s"))["ok"])
        state = self.get()["learning"]
        self.assertEqual(state["entry"], canonical["entry"])
        self.assertNotEqual(state["revision"], canonical["revision"])
        self.assertEqual(state["simplified"], {
            "body": "处处闻啼鸟。  ＡBc\n\t夜来风雨声。\n",
            "sections": [{"title": "词义", "text": "闻｜听到  ＡBc\n觉｜睡觉"}],
        })
        self.assertEqual(hsearch.simplified(original), state["simplified"]["body"])
        same = self.request("jump", number=2)["learning"]
        self.assertEqual(same["entry"]["body"], "English ABC")
        self.assertEqual(same["simplified"], {"body": "English ABC", "sections": []})

    def test_learning_script_rejects_other_modes_or_templates(self):
        for script in ("s2t", True, None, {"type": "t2s"}):
            with self.subTest(script=script):
                card = self.course("bad-script", learningScript=script)
                self.assertIn("learning_script", {e["code"] for e in jcards.load(card)[1]})
        other = self.course("notes-script", learningScript="t2s", template="checklist")
        self.assertIn("learning_script", {e["code"] for e in jcards.load(other)[1]})

    def test_reapply_and_rollback_track_ids_and_exact_version(self):
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        self.request("jump", number=2)
        before = self.request("mark", entry="b", done=True)["learning"]["revision"]
        updated = self.course("update", lessons=[lesson("b", body="New text"), lesson("a")], version="2")
        self.assertTrue(jcards.apply(self.root, updated)["ok"])
        state = self.get()["learning"]
        self.assertEqual((state["entry"]["body"], state["position"], state["done"]), ("New text", 1, True))
        self.assertEqual(self.request("jump", revision=before, number=2)["why"], "conflict")
        self.assertTrue(jcards_pkg.rollback(self.root, "first-course")["ok"])
        self.assertEqual(self.get()["why"], "off")
        self.assertTrue(jcards.set_on(self.root, "first-course", True))
        self.assertEqual(self.get()["learning"]["entry"]["body"], "第一行\n第二行\n")
        self.assertTrue(self.get()["learning"]["done"])
        self.assertEqual(self.get()["learning"]["position"], 2)

    def test_lesson_mutations_are_typed_atomic_and_revisioned(self):
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        rev = self.get()["learning"]["revision"]
        for op, params in [("jump", {"number": True}), ("jump", {"number": 0}), ("jump", {"number": 3}),
                           ("mark", {"entry": "b", "done": True}),
                           ("mark", {"entry": "a", "done": 1}), ("reminder", {"enabled": "yes"}),
                           (["bad"], {})]:
            with self.subTest(op=op, params=params):
                self.assertEqual(self.request(op, rev, **params)["why"], "bad_request")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(self.request, "mark", rev, entry="a", done=True),
                       workers.submit(self.request, "jump", rev, number=2)]
            results = [job.result() for job in futures]
        self.assertEqual(sorted(result.get("why", "ok") for result in results), ["conflict", "ok"])

    def test_daily_reminder_rolls_over_and_can_stay_off(self):
        from agentj import jcards_learning
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        with patch.object(jcards_learning, "local_day", return_value="2026-11-30"):
            self.assertTrue(self.request("reminder", enabled=True)["learning"]["due"])
            self.assertFalse(self.request("mark", entry="a", done=True)["learning"]["due"])
            self.assertFalse(self.get(device=DEVICE_B)["learning"]["due"])
        with patch.object(jcards_learning, "local_day", return_value="2026-12-01"):
            state = self.get()["learning"]
            self.assertTrue(state["due"])
            self.assertIsNone(state["today"])
            self.assertFalse(self.request("reminder", enabled=False)["learning"]["due"])
        with patch.object(jcards_learning, "local_day", return_value=datetime.date(2026, 12, 2).isoformat()):
            self.assertFalse(self.get()["learning"]["due"])

    def test_failed_activation_preserves_active_curriculum(self):
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        updated = self.course("new", lessons=[lesson("a", body="New text")], version="2")
        original_replace = os.replace

        def cannot_activate(src, dest, **kwargs):
            if str(src).startswith(".stage-") and dest == "first-course":
                raise OSError(5, "activation failed")
            original_replace(src, dest, **kwargs)

        with patch.object(jcards.os, "replace", side_effect=cannot_activate):
            self.assertFalse(jcards.apply(self.root, updated)["ok"])
        self.assertEqual(self.get()["learning"]["entry"]["body"], "第一行\n第二行\n")

    def test_package_and_clone_exclude_progress_and_plaza_still_needs_review(self):
        path = self.course()
        self.assertTrue(jcards.apply(self.root, path)["ok"])
        self.assertTrue(self.request("jump", number=2)["ok"])
        exported = self.base / "exported"
        self.assertTrue(jcards.export("first-course", exported, root=self.root)["ok"])
        self.assertEqual(sorted(str(p.relative_to(exported)) for p in exported.rglob("*") if p.is_file()),
                         ["card.json", "sample/lessons.json"])
        self.assertEqual((exported / "sample" / "lessons.json").read_bytes(),
                         (path / "sample" / "lessons.json").read_bytes())
        manifest = exported / "card.json"
        doc = json.loads(manifest.read_text())
        doc["id"] = "cloned-course"
        manifest.write_text(json.dumps(doc))
        self.assertTrue(jcards.apply(self.root, exported)["ok"])
        self.assertEqual(self.get("cloned-course")["learning"]["position"], 1)
        packaged = self.base / "pack"
        self.assertTrue(jcards_pkg.pack(self.root, "cloned-course", packaged)["ok"])
        files = {str(p.relative_to(packaged)): p.read_bytes() for p in packaged.rglob("*")
                 if p.is_file() and p != packaged / "manifest.json"}
        self.assertEqual(jcards_pkg.preflight(files), [])
        packed, package = bundle.build(packaged)
        self.assertLessEqual(len(packed), bundle.MAX_BUNDLE)
        self.assertEqual(package["type"], "card")
        self.assertLessEqual(len(files["card/sample/lessons.json"]), bundle.MAX_FILE)
        self.assertEqual(set(files), {"README.md", "card/card.json", "card/sample/lessons.json"})
        root2 = self.base / "other-state"
        root2.mkdir()
        self.assertTrue(jcards_pkg.install(root2, files,
                        {"name": "cloned-course", "version": "1.0.0", "sha256": "0" * 64})["ok"])
        self.assertFalse(jcards.set_on(root2, "cloned-course", True))
        self.assertEqual(jcards.phone_get(root2, "cloned-course", learning_device=DEVICE_A)["why"], "off")
        installed = jcards.home(root2) / "active" / "cloned-course" / "sample" / "lessons.json"
        approved_content = installed.read_bytes()
        installed.write_bytes(approved_content.replace(b"Lesson a", b"Lesson X"))
        self.assertFalse(jcards.set_on(root2, "cloned-course", True, seen=jcards_pkg.digest(doc)))
        installed.write_bytes(approved_content)
        self.assertTrue(jcards.set_on(root2, "cloned-course", True, seen=jcards_pkg.digest(doc)))
        self.assertEqual(jcards.phone_get(root2, "cloned-course", learning_device=DEVICE_A)["learning"]["position"], 1)
        installed.write_bytes(approved_content.replace(b"Lesson a", b"Lesson X"))
        self.assertEqual(jcards.phone_get(root2, "cloned-course", learning_device=DEVICE_A)["why"], "bad_data")

    def test_links_and_bad_rollback_are_rejected(self):
        folder = self.course()
        self.assertTrue(jcards.apply(self.root, folder)["ok"])
        self.assertTrue(jcards.apply(self.root, self.course("new", version="2"))["ok"])
        dormant = next((jcards.home(self.root) / "dormant").iterdir())
        sample = dormant / "sample" / "lessons.json"
        sample.unlink()
        sample.symlink_to(folder / "sample" / "lessons.json")
        self.assertFalse(jcards_pkg.rollback(self.root, "first-course")["ok"])
        sample = jcards.home(self.root) / "active" / "first-course" / "sample" / "lessons.json"
        sample.unlink()
        sample.symlink_to(folder / "sample" / "lessons.json")
        self.assertEqual(self.get()["why"], "bad_data")
        self.assertFalse(jcards_pkg.pack(self.root, "first-course", self.base / "pack")["ok"])

    def test_handler_scope_ignores_wire_device_selector(self):
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        st = SimpleNamespace(root=self.root, log=Mock(), is_allowed=Mock(return_value=True))
        host = SimpleNamespace(st=st, lang="en", agent_cfg=None, send_app=AsyncMock(), stopped=lambda: False)
        paired = SimpleNamespace(device=DEVICE_A, pub=b"A" * 32)
        for feature, listed in (({}, False), ({"learning": 1}, False), ({"learning": True}, True)):
            asyncio.run(serve.Host.on_jcard(host, paired, "jcard_list", {"r": "list1", **feature}))
            ids = {card["id"] for card in host.send_app.await_args.args[1]["cards"]}
            self.assertEqual("first-course" in ids, listed)
        asyncio.run(serve.Host.on_jcard(host, paired, "jcard_get",
                                       {"id": "first-course", "r": "r1", "device": DEVICE_B}))
        response = host.send_app.await_args.args[1]
        self.assertTrue(response["ok"])
        asyncio.run(serve.Host.on_jcard(host, paired, "jcard_learning",
                                       {"id": "first-course", "r": "r2", "device": DEVICE_B, "op": "jump", "number": 2,
                                        "revision": response["learning"]["revision"]}))
        self.assertEqual(host.send_app.await_args.args[1]["learning"]["position"], 2)
        self.assertEqual(self.get(device=DEVICE_B)["learning"]["position"], 1)
        self.assertIn("jcard_learning", jcards.PHONE_TYPES)
        rev = host.send_app.await_args.args[1]["learning"]["revision"]
        host.st.is_allowed.return_value = False
        asyncio.run(serve.Host.on_jcard(host, paired, "jcard_learning",
                                       {"id": "first-course", "r": "r3", "op": "jump", "number": 1, "revision": rev}))
        self.assertEqual(host.send_app.await_args.args[1]["why"], "stopped")
        self.assertEqual(self.get()["learning"]["position"], 2)

    def test_corrupt_progress_is_never_overwritten(self):
        self.assertTrue(jcards.apply(self.root, self.course())["ok"])
        self.assertTrue(self.request("jump", number=2)["ok"])
        state = next((self.root / "cards-learning").glob("*.json"))
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        corrupt = b"wrong data"
        state.write_bytes(corrupt)
        self.assertEqual(self.get()["why"], "unreadable")
        self.assertEqual(self.request("jump", revision="0" * 64, number=1)["why"], "unreadable")
        self.assertEqual(state.read_bytes(), corrupt)


if __name__ == "__main__":
    unittest.main()
