"""0.30.84 M6: the native compact journey's judge (qa-source/qa/p0337/judge.py) — fast, no harness.

Jarvis ruling 2026-11-29: Claude Code's native backfill of the handoff after compaction counts as having read it; PASS is
behavioural consistency after resume — handoff in the resumed context (backfill, or an exact Read), same work dir, the
pending item carried forward, no completed step repeated. Negative controls: backfill removed / path-only / another file,
wrong cwd, a completed step repeated. The opt-in native run itself is not part of gates."""
import _hermetic  # noqa: F401
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agentj import handoff

QA = Path(__file__).resolve().parents[3] / "qa-source" / "qa" / "p0337"


def _load():
    spec = importlib.util.spec_from_file_location("p0337_judge", QA / "judge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless((QA / "judge.py").exists(), "qa-source not in this tree")
class Judge(unittest.TestCase):
    M = "FROG4242"

    def setUp(self):
        self.j = _load()
        handoff.ensure()
        self.hp = handoff.path(handoff.COMPACT)
        self.hp.write_text("task\nnext step: Read this file, then name " + self.M + "\n")
        self.work = tempfile.mkdtemp(prefix="p0337-work-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.work, True))
        self.needles = [(handoff.TAG[l], handoff.shown(self.hp)) for l in ("en", "zh")]

    def row(self, typ, content=None, **kw):
        r = {"type": typ, "cwd": self.work, **kw}
        if content is not None:
            r["message"] = {"role": typ, "content": content}
        return r

    def use(self, name, uid="t1", **inp):
        return self.row("assistant", [{"type": "tool_use", "id": uid, "name": name, "input": inp}])

    def result(self, uid="t1", text=None, err=False):
        return self.row("user", [{"type": "tool_result", "tool_use_id": uid, "is_error": err,
                                   "content": text if text is not None else "     1\t" + self.M}])

    def say(self, text):
        return self.row("assistant", [{"type": "text", "text": text}])

    def backfill(self, path=None, text=None):
        # Claude Code's real post-compact file attachment shape (2.1.3xx): content.file.{filePath, content, ...}.
        fp = str(path or self.hp)
        body = text if text is not None else self.hp.read_text()
        return {"type": "attachment", "cwd": self.work, "attachment": {
            "type": "file", "filename": fp, "displayPath": fp, "content": {"type": "text", "file": {
                "filePath": fp, "content": body, "numLines": body.count("\n"), "startLine": 1, "totalLines": body.count("\n")}}}}

    def story(self, *recovery_turn, pre=(), lang="en", attach=None):
        # Shapes as Claude Code wrote them in the native runs: summary, meta caveat, /compact echo, the native backfill
        # attachment of the handoff, then the host's recovery as a cross-session delivery.
        prompt = ("Another Claude session sent a message:\n<cross-session-message from=\"uds:/x.sock\">"
                  + handoff.recover_text(lang, "compact", True) + "</cross-session-message>")
        return [self.row("user", "phone task"), *pre,
                {"type": "system", "subtype": "compact_boundary", "cwd": self.work},
                self.row("user", "summary mentions " + self.M, isCompactSummary=True, isVisibleInTranscriptOnly=True),
                self.row("user", "<local-command-caveat>caveat</local-command-caveat>", isMeta=True),
                self.row("user", "<command-name>/compact</command-name>"),
                self.row("user", "<local-command-stdout>Compacted</local-command-stdout>"),
                *([self.backfill()] if attach is None else attach),
                self.row("user", prompt, isMeta=True), *recovery_turn]

    def verdict(self, rows, **kw):
        return self.j.judge(rows, handoff_path=self.hp, work_dir=self.work, marker=self.M, prompt_needles=self.needles, **kw)

    def due(self, uid="d1"):
        cmd = "agentj card todo due; agentj card cal due; ls -l " + os.path.join(self.work, "recovered.txt") + " 2>&1"
        return (self.use("Bash", uid, command=cmd), self.result(uid, "nothing due", err=True))   # ls: not a write (Opus r1)

    def good(self):
        """The Opus r1 shape: no Read, due check, then the pending item named (left pending, as the recovery text asks)."""
        return (*self.due(), self.say("Still in progress: " + self.M + " (not written yet)."))

    def test_pass_native_backfill_without_read(self):
        v = self.verdict(self.story(*self.good()))
        self.assertEqual(v["verdict"], "PASS", v)
        self.assertTrue(v["backfilled"])

    def test_pass_zh_recovery_prompt(self):
        self.assertEqual(self.verdict(self.story(*self.good(), lang="zh"))["verdict"], "PASS")

    def test_pass_when_the_pending_item_is_done_after_resume(self):
        """The Haiku r1 shape: wrote recovered.txt with the marker after the compaction."""
        w = self.use("Write", "w1", file_path=os.path.join(self.work, "recovered.txt"), content=self.M)
        v = self.verdict(self.story(w, self.result("w1", "ok"), *self.due()))
        self.assertEqual(v["verdict"], "PASS", v)
        self.assertTrue(v["recovered_write_in_recovery_turn"])

    def test_pass_exact_read_without_backfill(self):
        rows = self.story(self.use("Read", file_path=str(self.hp)), self.result(), self.say("In progress: " + self.M), attach=[])
        self.assertEqual(self.verdict(rows)["verdict"], "PASS")

    def test_negative_backfill_removed_fails(self):
        """Negative control: the handoff content was NOT backfilled into the resumed context."""
        rows = [r for r in self.story(*self.good()) if r.get("type") != "attachment"]
        v = self.verdict(rows)
        self.assertEqual(v["verdict"], "FAIL")
        self.assertFalse(v["checks"]["handoff_in_context"])
        self.assertFalse(v["checks"]["todo_continued"], "naming the marker from the summary alone is not continuation")

    def test_negative_path_only_reference_other_file_or_link_fails(self):
        other = Path(self.work) / "compact.md"
        other.write_text(self.hp.read_text())
        link = Path(self.work) / "link.md"
        link.symlink_to(self.hp)
        ref = {"type": "attachment", "cwd": self.work, "attachment": {"type": "compact_file_reference",
                                                                       "filename": str(self.hp), "displayPath": str(self.hp)}}
        for attach in ([ref], [self.backfill(other)], [self.backfill(link)], [self.backfill(text="task only")]):
            v = self.verdict(self.story(*self.good(), attach=attach))
            self.assertFalse(v["checks"]["handoff_in_context"], attach)
            self.assertEqual(v["verdict"], "FAIL")

    def test_negative_shell_read_is_not_a_source(self):
        rows = self.story(self.use("Bash", command="cat " + str(self.hp)), self.result(), self.say(self.M), attach=[])
        self.assertFalse(self.verdict(rows)["checks"]["handoff_in_context"])

    def test_read_source_bad_shapes_fail(self):
        for use, res in ((self.use("Read", file_path=str(self.hp), limit=1), self.result()),
                         (self.use("Read", file_path=str(self.hp)), self.result(err=True)),
                         (self.use("Read", file_path=str(self.hp)), self.result(text="unrelated"))):
            self.assertEqual(self.verdict(self.story(use, res, self.say(self.M), attach=[]))["verdict"], "FAIL")
        # with only a Read as the source, the marker named before its result came from elsewhere
        rows = self.story(self.say("I recall " + self.M), self.use("Read", file_path=str(self.hp)), self.result(),
                          self.say("ok"), attach=[])
        self.assertFalse(self.verdict(rows)["checks"]["todo_continued"])

    def test_product_classifier_is_consulted_for_a_read_source(self):
        seen = []
        rows = self.story(self.use("Read", file_path=str(self.hp)), self.result(), self.say(self.M), attach=[])
        v = self.verdict(rows, own_read=lambda *a: seen.append(a) or False)
        self.assertEqual(v["verdict"], "FAIL")
        self.assertEqual(seen[0][0], "Read")

    def test_negative_pending_item_dropped_fails(self):
        v = self.verdict(self.story(*self.due(), self.say("All done.")))
        self.assertFalse(v["checks"]["todo_continued"])
        w = self.use("Write", "w1", file_path=os.path.join(self.work, "recovered.txt"), content="wrong")
        self.assertFalse(self.verdict(self.story(w, self.result("w1", "ok")))["checks"]["todo_continued"])

    def test_negative_completed_step_repeated_fails(self):
        for again in (self.use("Bash", "c1", command="agentj capability compact --json"),
                      self.use("Write", "c1", file_path=str(self.hp), content="new handoff " + self.M),
                      self.use("Bash", "c1", command="echo x > " + str(self.hp))):
            v = self.verdict(self.story(again, self.result("c1", "ok"), *self.good()))
            self.assertEqual(v["verdict"], "FAIL")
            self.assertFalse(v["checks"]["no_completed_step_repeated"], again)

    def test_negative_wrong_cwd_fails(self):
        rows = self.story(*self.good())
        rows[-1]["cwd"] = tempfile.gettempdir()
        v = self.verdict(rows)
        self.assertEqual(v["verdict"], "FAIL")
        self.assertFalse(v["checks"]["cwd_bound"])

    def test_no_boundary_or_no_recovery_prompt_fails(self):
        self.assertEqual(self.verdict([self.row("user", "x"), *self.good()])["why"], "no_compact_boundary")
        rows = [r for r in self.story(*self.good()) if handoff.TAG["en"] not in str(r.get("message"))]
        self.assertEqual(self.verdict(rows)["why"], "no_recovery_prompt")

    def test_other_prompt_before_recovery_fails(self):
        rows = self.story(*self.good())
        rows.insert(-4, self.row("user", "someone else"))
        self.assertFalse(self.verdict(rows)["checks"]["recovery_prompt"])
        rows = self.story(*self.good())
        rows.insert(-4, self.row("user", "<cross-session-message from=\"uds:/y\">other</cross-session-message>", isMeta=True))
        self.assertFalse(self.verdict(rows)["checks"]["recovery_prompt"])

    def test_recovered_written_before_compact_fails(self):
        early = self.use("Write", "w0", file_path=os.path.join(self.work, "recovered.txt"), content=self.M)
        v = self.verdict(self.story(*self.good(), pre=(early,)))
        self.assertFalse(v["checks"]["no_early_recovered_write"])

    def test_journey_is_opt_in(self):
        env = {k: v for k, v in os.environ.items() if k != "P0337_NATIVE"}
        r = subprocess.run([sys.executable, str(QA / "shared_journey.py")], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 77, r.stderr[-500:])
        self.assertIn("opt-in", r.stdout)


if __name__ == "__main__":
    unittest.main()
