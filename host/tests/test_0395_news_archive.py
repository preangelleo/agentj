"""0395: the packaged release-note archive holds only notes the offline reader can show.

Every entry of assets/news/history.json.xz is stored under the version it carries, so `agentj news --release X` reads
it (an entry keyed by another version than its own is refused by the reader and is dead weight in the core wheel). The
released 0.30.94 note reads from the archive with the content it shipped with."""
import _hermetic  # noqa: F401
import json
import lzma
import unittest

from agentj import news_notes


class Archive(unittest.TestCase):
    def history(self):
        raw = lzma.decompress((news_notes.DIR / "history.json.xz").read_bytes())
        self.assertLessEqual(len(raw), news_notes.MAX_BYTES)
        return json.loads(raw)

    def test_every_archived_note_is_readable_under_its_own_version(self):
        history = self.history()
        self.assertGreaterEqual(len(history), 15)
        for version, entry in history.items():
            with self.subTest(version=version):
                self.assertEqual(entry.get("version"), version)
                if (news_notes.DIR / f"{version}.json").exists():
                    continue                    # a loose file takes precedence over the archive
                res = news_notes.load(version)
                self.assertTrue(res["ok"], res)
                self.assertEqual(len(res["items"]), len(entry["items"]))
                for lang in ("zh", "en"):
                    self.assertIn(version, news_notes.render(res, lang).split("\n")[0])

    def test_released_0_30_94_note_reads_from_the_archive(self):
        self.assertIn("0.30.94", self.history())
        self.assertFalse((news_notes.DIR / "0.30.94.json").exists())
        res = news_notes.load("0.30.94")
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["items"]), 4)
        self.assertTrue(res["items"][0]["zh"]["what"].startswith("弹窗里的操作按钮统一为实底"))
        self.assertTrue(res["items"][3]["en"]["what"].startswith("On a Mac, the setup and repair tool"))


if __name__ == "__main__":
    unittest.main()
