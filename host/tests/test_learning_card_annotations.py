"""Learning commentary is local, source-bound and separate from course and progress."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import jcards, jcards_learning_annotations as notes


class AnnotationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="learning-notes-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "state"
        self.root.mkdir()
        self.course = self.base / "course"
        (self.course / "sample").mkdir(parents=True)
        self.entry = {"id": "one", "title": "One", "body": "First line\nSecond line\n", "sections": []}

    def activate(self, *, script=None, **changes):
        manifest = {
            "schemaVersion": 1, "id": "example", "version": "1",
            "name": {"zh": "示例", "en": "Example"}, "description": {"zh": "示例课程", "en": "Example course"},
            "icon": "book", "accent": "noir", "template": "learning",
            "data": {"file": "lessons.json"}, "learningAnnotations": True,
        }
        if script is not None:
            manifest["learningScript"] = script
        (self.course / "card.json").write_text(json.dumps(manifest))
        (self.course / "sample" / "lessons.json").write_text(
            json.dumps({"schemaVersion": 1, "lessons": [{**self.entry, **changes}]}))
        result = jcards.apply(self.root, self.course)
        self.assertTrue(result["ok"], result)

    def test_notes_round_trip_without_mutating_curriculum_or_progress(self):
        self.activate()
        snapshot = notes.inspect(self.root, "example", "one")
        self.assertEqual(snapshot["entry"]["body"], self.entry["body"])
        self.assertTrue(jcards.phone_get(self.root, "example")["learning"]["annotate"])
        payload = {"lessonRevision": snapshot["lessonRevision"], "sections": [{"title": "Usage", "text": "A reading"}]}
        self.assertTrue(notes.store(self.root, "example", "one", payload)["ok"])
        view = jcards.phone_get(self.root, "example")["learning"]
        self.assertEqual(view["entry"]["body"], self.entry["body"])
        self.assertEqual(view["entry"]["sections"], payload["sections"])
        self.assertFalse(view.get("annotate", False))
        self.assertEqual(view["completed"], 0)
        export = self.base / "export"
        self.assertTrue(jcards.export("example", export, root=self.root)["ok"])
        self.assertEqual(json.loads((export / "sample" / "lessons.json").read_text())["lessons"], [self.entry])
        self.activate(body="New edition")
        self.assertIsNone(notes.read(self.root, "example", {**self.entry, "body": "New edition"}))
        self.assertEqual(notes.store(self.root, "example", "one", payload)["why"], "conflict")

    def test_closed_payload_and_authored_sections(self):
        self.activate()
        payload = {"lessonRevision": notes.inspect(self.root, "example", "one")["lessonRevision"],
                   "sections": [{"title": "Usage", "text": "A reading"}], "body": "Replacement"}
        self.assertEqual(notes.store(self.root, "example", "one", payload)["why"], "bad_data")
        self.assertIsNone(notes.read(self.root, "example", self.entry))
        del payload["body"]
        self.activate(sections=[{"title": "Authored", "text": "Keep these"}])
        self.assertEqual(notes.store(self.root, "example", "one", payload)["why"], "unavailable")
        self.assertEqual(jcards.phone_get(self.root, "example")["learning"]["entry"]["sections"][0]["title"], "Authored")

    def test_fenced_writer_can_only_attach_to_exact_current_text(self):
        reference = {"id": "one", "title": "One", "remote": {"source": "public", "index": 0}, "sections": []}
        card = {"id": "example", "on": True, "doc": {"learningAnnotations": True, "learningSources": [1]}}
        payload = {"lessonRevision": notes.revision(self.entry), "sections": [{"title": "Usage", "text": "A reading"}]}
        with (patch.object(jcards, "find", return_value=card),
              patch.object(notes.jcards_learning, "_dataset", return_value=None),
              patch.object(notes.jcards_learning, "_sample_dataset", return_value=("checked", [reference]))):
            self.assertTrue(notes.store(self.root, "example", "one", payload)["ok"])
            for invalid in ("../outside", 1, None):
                self.assertEqual(notes.store(self.root, "example", "one", {**payload, "lessonRevision": invalid})["why"],
                                 "bad_data")
        self.assertEqual(notes.read(self.root, "example", self.entry), payload["sections"])
        self.assertIsNone(notes.read(self.root, "example", {**self.entry, "body": "Different text"}))

    def test_only_canonical_version_accepts_annotation_and_projects_both_scripts(self):
        self.activate(body="春眠不覺曉", script="t2s")
        initial = jcards.phone_get(self.root, "example")["learning"]
        canonical_revision = initial["annotationRevision"]
        self.assertEqual(initial["simplified"]["body"], "春眠不觉晓")
        self.assertEqual(initial["entry"]["body"], "春眠不覺曉")
        sections = [{"title": "逐字拆解", "text": "覺｜睡覺\n曉｜天亮"}]
        wrong = notes.revision({**initial["entry"], "body": "春眠不觉晓"})
        self.assertEqual(notes.store(self.root, "example", "one", {"lessonRevision": wrong, "sections": sections})["why"],
                         "conflict")
        self.assertTrue(notes.store(self.root, "example", "one",
                                    {"lessonRevision": canonical_revision, "sections": sections})["ok"])
        state = jcards.phone_get(self.root, "example")["learning"]
        self.assertEqual(state["entry"]["sections"], sections)
        self.assertEqual(state["simplified"]["sections"], [{"title": "逐字拆解", "text": "觉｜睡觉\n晓｜天亮"}])

    def test_refuse_symlink_annotations_directory(self):
        self.activate()
        d = jcards.data_dir(self.root, "example")
        d.mkdir(parents=True)
        target = self.base / "target"
        target.mkdir()
        (d / "lesson-annotations").symlink_to(target, target_is_directory=True)
        payload = {"lessonRevision": notes.inspect(self.root, "example", "one")["lessonRevision"],
                   "sections": [{"title": "Usage", "text": "A reading"}]}
        self.assertEqual(notes.store(self.root, "example", "one", payload)["why"], "unreadable")
        self.assertEqual(list(target.iterdir()), [])
