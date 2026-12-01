"""Pinned learning sources, using local fixture bytes in place of GitHub transport."""
import _hermetic  # noqa: F401
import hashlib
import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from agentj import jcards, jcards_pkg
import test_learning_card as support

RECORDS = {"content": [{"content": [{"chapter": "原题", "author": "作者", "paragraphs": ["原文誤。", "原文二。"]}]}]}
RAW = json.dumps(RECORDS, ensure_ascii=False).encode()


class PinnedSourceTest(unittest.TestCase):
    setUp = support.LearningCardTest.setUp
    course = support.LearningCardTest.course
    get = support.LearningCardTest.get
    request = support.LearningCardTest.request

    def remote_course(self, name="remote", raw=RAW, **over):
        source = {
            "id": "tang", "repo": "author/poems", "commit": "1" * 40, "path": "古詩/詩集.json",
            "sha256": hashlib.sha256(raw).hexdigest(), "items": ["content", "*", "content", "*"],
            "fields": {"title": "chapter", "subtitle": "author", "body": "paragraphs"},
            "credit": "Open corpus", "license": "MIT",
        }
        source.update(over)
        row = {"id":"p1", "title":"展示名", "sections":[], "remote":{"source":"tang", "index":0, "title":"原题",
               "corrections":[{"from":"原文誤。", "to":"原文正。"}]}}
        return self.course(name, lessons=[support.lesson("sample"), row], learningSources=[source])

    def test_source_manifest_validation_rejects_unpinned_or_arbitrary_network(self):
        for field, value in [("repo", "https://example.com/bad"), ("path", "../poems.json"), ("path", "x.json?x=1"),
                             ("path", "%2e%2e/data.json"), ("path", "AKIA" + "Q3EGRKX7" + "PLM2VN4B.json"),
                             ("commit", "main"), ("sha256", "anything"),
                             ("items", ["content", 1]), ("fields", {"body": "paragraphs"})]:
            with self.subTest(field=field, value=value):
                self.assertTrue(jcards.load(self.remote_course(**{field: value}))[1])
        self.assertFalse(jcards.load(self.remote_course())[1])

    def test_only_reviewed_enable_downloads_and_cache_survives_reenable(self):
        from agentj import jcards_learning_sources
        path = self.remote_course()
        with patch.object(jcards_learning_sources, "fetch", return_value=RAW) as fetch:
            self.assertTrue(jcards.apply(self.root, path)["ok"])
            self.assertEqual(self.get()["why"], "off")
            card = jcards.find(self.root, "first-course")
            self.assertEqual(card["doc"]["learningSources"][0]["sha256"], hashlib.sha256(RAW).hexdigest())
            self.assertFalse(jcards.set_on(self.root, "first-course", True))
            self.assertFalse(jcards.set_on(self.root, "first-course", True, seen="wrong", egress=lambda: True))
            fetch.assert_not_called()
            digest = jcards_pkg.digest(card["doc"])
            self.assertIn("raw.githubusercontent.com", jcards_pkg.summary_text(card["doc"], "en", None))
            self.assertTrue(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: True))
            self.assertEqual(fetch.call_count, 1)
            entry = self.request("jump", number=2)["learning"]["entry"]
            self.assertEqual(entry["body"], "原文正。\n原文二。")
            self.assertEqual(entry["title"], "展示名")
            self.assertEqual(entry["subtitle"], "作者")
            self.assertIn("MIT", entry["sources"][-1]["title"])
            self.assertTrue(jcards.set_on(self.root, "first-course", False))
            self.assertTrue(jcards.set_on(self.root, "first-course", True))
            self.assertEqual(self.get()["learning"]["entry"], entry)
            self.assertEqual(fetch.call_count, 1)
            out = self.base / "packed"
            self.assertTrue(jcards_pkg.pack(self.root, "first-course", out)["ok"])
            raw = (out / "card" / "sample" / "lessons.json").read_text()
            self.assertIn('"remote"', raw)
            self.assertNotIn("原文二", raw)

    def test_cached_enable_rechecks_eligibility_before_switch_write(self):
        from agentj import jcards_learning_sources

        self.assertTrue(jcards.apply(self.root, self.remote_course())["ok"])
        digest = jcards_pkg.digest(jcards.find(self.root, "first-course")["doc"])
        with patch.object(jcards_learning_sources, "fetch", return_value=RAW):
            self.assertTrue(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: True))
        self.assertTrue(jcards.set_on(self.root, "first-course", False))
        with patch.object(jcards_learning_sources, "fetch") as fetch:
            self.assertFalse(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: False))
            checks = iter((True, False))
            self.assertFalse(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: next(checks)))
            self.assertFalse(jcards.find(self.root, "first-course")["on"])
            self.assertTrue(jcards.set_on(self.root, "first-course", True))
            fetch.assert_not_called()

    def test_hash_conflict_and_guarded_correction_fail_closed(self):
        from agentj import jcards_learning_sources
        path = self.remote_course()
        self.assertTrue(jcards.apply(self.root, path)["ok"])
        doc = jcards.find(self.root, "first-course")["doc"]
        digest = jcards_pkg.digest(doc)
        with patch.object(jcards_learning_sources, "fetch", return_value=RAW + b" "):
            self.assertFalse(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: True))
        self.assertFalse(jcards.find(self.root, "first-course")["on"])
        self.assertFalse(any((self.root / "cards-learning-data").glob("*.json")))
        with patch.object(jcards_learning_sources, "fetch", return_value=RAW) as fetch:
            self.assertFalse(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: False))
            fetch.assert_not_called()
        data = path / "sample" / "lessons.json"
        course = json.loads(data.read_text())
        course["lessons"][1]["remote"]["corrections"][0]["from"] = "不匹配"
        data.write_text(json.dumps(course, ensure_ascii=False))
        self.assertTrue(jcards.apply(self.root, path)["ok"])
        with patch.object(jcards_learning_sources, "fetch", return_value=RAW):
            self.assertFalse(jcards.set_on(self.root, "first-course", True, seen=digest, egress=lambda: True))
        self.assertFalse(any((self.root / "cards-learning-data").glob("*.json")))

    def test_stop_between_datasets_prevents_another_request(self):
        from agentj import jcards_learning_sources

        path = self.remote_course()
        manifest = path / "card.json"
        doc = json.loads(manifest.read_text())
        doc["learningSources"].append({**doc["learningSources"][0], "id": "song"})
        manifest.write_text(json.dumps(doc))
        sample = path / "sample" / "lessons.json"
        data = json.loads(sample.read_text())
        other = data["lessons"][1]
        data["lessons"].append({**other, "id": "p2", "remote": {**other["remote"], "source": "song"}})
        sample.write_text(json.dumps(data))
        self.assertTrue(jcards.apply(self.root, path)["ok"])
        allowed = True

        def first_source(_spec, _until):
            nonlocal allowed
            allowed = False
            return RAW

        with patch.object(jcards_learning_sources, "fetch", side_effect=first_source) as fetch:
            ok = jcards.set_on(self.root, "first-course", True, seen=jcards_pkg.digest(doc), egress=lambda: allowed)
        self.assertFalse(ok)
        fetch.assert_called_once()
        self.assertFalse(any((self.root / "cards-learning-data").glob("*.json")))

    def test_fenced_cli_stages_only_matching_course_annotations(self):
        from agentj import jcards_learning_annotations, jcards_learning_sources

        path = self.remote_course()
        manifest = path / "card.json"
        doc = json.loads(manifest.read_text())
        doc["learningAnnotations"] = True
        manifest.write_text(json.dumps(doc))
        self.assertTrue(jcards.apply(self.root, path)["ok"])
        with patch.object(jcards_learning_sources, "fetch", return_value=RAW):
            self.assertTrue(jcards.set_on(self.root, "first-course", True, seen=jcards_pkg.digest(doc), egress=lambda: True))
        lesson = self.request("jump", number=2)["learning"]
        self.assertTrue(lesson["annotate"])
        fenced = self.base / "fenced"
        shutil.copytree(self.root / "agentperm", fenced / "agentperm")
        self.assertFalse(jcards_learning_annotations.inspect(fenced, "first-course", "p1")["ok"])

        output = self.base / "notes.json"
        sections = [{"title": "解读", "text": "按底本补充的文字"}]
        for revision in ("0" * 64, lesson["annotationRevision"]):
            output.write_text(json.dumps({"lessonRevision": revision, "sections": sections}))
            with patch("agentj.state.state_dir", return_value=fenced), redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(jcards.command(["annotate", "first-course", "p1", "--file", str(output)]), 0)
            self.assertTrue(json.loads(stdout.getvalue())["ok"])
            shutil.copytree(fenced / "agentperm" / "cards-data", self.root / "agentperm" / "cards-data", dirs_exist_ok=True)
            view = self.get()["learning"]
            self.assertEqual(view["entry"]["body"], lesson["entry"]["body"])
            self.assertEqual(view["entry"]["sections"], sections if revision == lesson["annotationRevision"] else [])
    def test_oversized_records_and_normalized_courses_fail_before_another_fetch(self):
        from agentj import jcards_learning_sources

        for size, repeat in ((8001, 1), (600, 4)):
            with self.subTest(size=size, repeat=repeat):
                row = {"chapter": "原题", "paragraphs": ["a" * size]}
                raw = json.dumps({"content": [{"content": [row]}]}, ensure_ascii=False).encode()
                path = self.remote_course(raw=raw)
                manifest = path / "card.json"
                doc = json.loads(manifest.read_text())
                doc["data"]["maxBytes"] = 2400
                doc["learningSources"].append({**doc["learningSources"][0], "id": "later"})
                manifest.write_text(json.dumps(doc))
                sample = path / "sample" / "lessons.json"
                data = json.loads(sample.read_text())
                lesson = data["lessons"][1]
                ref = {"source": "tang", "index": 0, "title": "原题"}
                data["lessons"] = [{**lesson, "id": f"entry{i}", "remote": ref} for i in range(repeat)]
                data["lessons"].append({**lesson, "id": "later", "remote": {**ref, "source": "later"}})
                sample.write_text(json.dumps(data))
                self.assertTrue(jcards.apply(self.root, path)["ok"])
                with patch.object(jcards_learning_sources, "fetch", return_value=raw) as fetch:
                    result = jcards.set_on(self.root, "first-course", True, seen=jcards_pkg.digest(doc), egress=lambda: True)
                self.assertFalse(result)
                fetch.assert_called_once()
                self.assertFalse(any((self.root / "cards-learning-data").glob("*.json")))

    def test_https_fixed_host_utf8_path_and_redirect_refusal(self):
        from agentj import jcards_learning_sources
        spec = jcards.load(self.remote_course())[0]["learningSources"][0]
        with patch.object(jcards_learning_sources.http.client, "HTTPSConnection") as connection:
            conn = connection.return_value
            response = conn.getresponse.return_value
            response.status = 302
            with self.assertRaises(ValueError):
                jcards_learning_sources.fetch(spec, jcards_learning_sources.time.monotonic() + 2)
            self.assertEqual(connection.call_args.args, ("raw.githubusercontent.com",))
            req = conn.request.call_args
            self.assertEqual(req.args, ("GET", "/author/poems/" + "1" * 40 + "/%E5%8F%A4%E8%A9%A9/%E8%A9%A9%E9%9B%86.json"))
            self.assertEqual(conn.request.call_count, 1)
            response.read.assert_not_called()
            conn.close.assert_called_once()
