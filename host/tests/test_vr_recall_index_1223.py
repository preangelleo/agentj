"""vr-0332-integ3-1223: every change of a long history redacted all of it on the event loop (2000 pages: seconds, and the phone
said the computer does not answer). Only the pages that are returned are redacted, and each text once."""
import _hermetic  # noqa: F401
import datetime as dt
import pathlib
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentj import history, privacy, recall
from test_l1 import _state

PAGES, SIZE = 2000, 1000                                    # 2 sides × 1000 characters × 2000 pages: 4 million characters
KEY = "sk-" + "Q7" * 24


def before(turns, query="", days=None, date=None, limit=recall.LIMIT, now=None):
    """recall.search as it was: redact every page that matches, then sort and cut."""
    words = [w.casefold() for w in (query or "").split() if w][:20]
    since = now - days * 86400 if days else None
    out, seen = [], set()
    for t, archived in turns:
        if not isinstance(t, dict) or type(t.get("id")) is not int or t["id"] in seen:
            continue
        src, reply = (t.get(k) if isinstance(t.get(k), dict) else {} for k in ("src", "reply"))
        ts = t.get("ts") if isinstance(t.get("ts"), (int, float)) else 0
        if since is not None and ts / 1000 < since or date and recall._day(ts) != date:
            continue
        hay = " ".join(x for x in (src.get("text"), reply.get("text"), src.get("name")) if isinstance(x, str)).casefold()
        if not all(w in hay for w in words):
            continue
        seen.add(t["id"])
        said, answer = (x.get("text") if isinstance(x.get("text"), str) else "" for x in (src, reply))
        out.append({"id": t["id"], "ts": int(ts), "time": dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M") if ts else "",
                    "who": recall._who(src), "said": recall._cut(privacy.redact(said)), "reply": recall._cut(privacy.redact(answer)),
                    "archived": archived})
    out.sort(key=lambda h: (h["ts"], h["id"]), reverse=True)
    return out[:max(1, min(int(limit or recall.LIMIT), recall.LIMIT_MAX))]


def page(i, size=SIZE, at=1_790_000_000_000):
    words = f"第 {i} 页：部署 deploy 检查日志，结果正常；see the report for run {i}. "
    said = (words * (size // len(words) + 1))[:size]
    if i % 7 == 0:                                          # a key across the place where the excerpt is cut
        said = said[:recall.EXCERPT - 10] + " " + KEY + " " + said[:size - recall.EXCERPT]
    return {"id": i, "ts": at + i * 60_000, "src": {"k": "phone", "name": f"phone {i % 3}", "text": said},
            "reply": {"text": (f"回复 {i} " + words * (size // len(words) + 1))[:size]}, "end": "done"}


class Search(unittest.TestCase):
    def test_same_hits_as_before(self):
        turns = [(page(i), i < 60) for i in range(1, 181)]
        turns += [(page(3), False), ("x", False), ({"id": "4"}, False), ({"id": 900}, True),
                  ({"id": 901, "ts": 5, "src": {"text": 7}, "reply": None}, False), ({"id": 902, "ts": None, "src": {"text": KEY}}, False)]
        now = (turns[100][0]["ts"]) / 1000
        day = recall._day(turns[100][0]["ts"])
        for args in ({}, {"limit": 50}, {"limit": 1}, {"limit": 0}, {"query": "DEPLOY 日志"}, {"query": "回复 17", "limit": 50}, {"query": "phone 2"},
                     {"query": "没有这个词"}, {"query": KEY[:20]}, {"days": 0.05}, {"date": day, "limit": 50}, {"query": "report", "days": .01, "limit": 30}):
            with self.subTest(**args):
                want = before(turns, **{"now": now, **args})
                self.assertEqual(recall.search(turns, **{"now": now, **args}), want)
                self.assertNotIn(KEY[:12], repr(want))

    def test_only_returned_pages_are_redacted(self):
        turns = [(page(i), False) for i in range(5000, 5300)]
        with patch.object(privacy, "redact", side_effect=privacy.redact) as redact:
            recall.search(turns, limit=8)
            texts = [c.args[0] for c in redact.call_args_list if len(c.args[0]) > 100]
            self.assertEqual(len(texts), 16)
            recall.search(turns, limit=8)                   # the same pages again: nothing is redacted twice
            self.assertEqual(len([c for c in redact.call_args_list if len(c.args[0]) > 100]), 16)


class LongHistory(unittest.TestCase):
    def test_a_change_in_four_million_characters_is_quick(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp); work = root / "work"; work.mkdir()
            st = _state(root); hist = history.History(st)
            hist.turns.update((i, page(i)) for i in range(1, PAGES + 1))
            hist.next_id = PAGES + 1
            srv = recall.Server(SimpleNamespace(st=st, hist=hist, agent_cfg={"dir": str(work)}))
            srv.start_index()
            self.assertGreaterEqual(sum(len(t["src"]["text"]) + len(t["reply"]["text"]) for t, _ in srv.turns()), 3_900_000)
            spent = []
            for i in range(6):
                hist.turns[PAGES]["reply"]["text"] = f"新回复 {i} " + "好" * SIZE
                at = time.thread_time()                     # this thread's own work: another test on the computer does not count
                srv.refresh_index()
                spent.append(time.thread_time() - at)
            print("refresh ms:", [round(s * 1000) for s in spent])
            self.assertLess(sorted(spent)[len(spent) // 2], .2)
            with patch("pathlib.Path.cwd", return_value=work):
                row = recall.from_index(recall.check({"t": "recall", "limit": 50}))
            self.assertEqual([(h["id"], h["said"], h["reply"]) for h in row["hits"]],
                             [(h["id"], h["said"], h["reply"]) for h in before(srv.turns(), limit=50)])


if __name__ == "__main__":
    unittest.main()
