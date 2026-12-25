"""vr-cloud-pending-cards-1224 (PROTOCOL §10.2c): the owner's one list of confirmations that nobody has dealt with yet.

What counts is structure, never the meaning of the words: a finished page of the Agent with a `reply:` button, a 「执行」 code
block, a confirm / choose / form component or an open form; a page the Agent marked with `agentj pending mark`; a question
waiting for its answer; an ordinary approval card a remote put away. One page is one item. Fingerprint, key and pairing
cards never enter: they stay the cards they are.

An item leaves when the owner taps one of its buttons, submits its form, quotes the page, answers it directly after it with
one of its words, picks 「不用办了」, or when the Agent takes it down. Looking is not enough. Nothing here blocks, refuses or
reminds: the list only remembers. The one refusal is a tap on the same group of buttons from another remote within SAME_TIME
(`claim`): two remotes that answer the same question at once reach the Agent once, also when a page sends that tap again. Any
later tap, from either, is sent as ever.

Store: `<state>/pending-cards.json` (0600, written before it is announced). With `history off` it lives in memory only, as
the pages do. Titles come from the page's own (already masked) text; logs carry ids and reason words, never a title."""
from __future__ import annotations

import json
import re
import time
from collections import deque

from . import reply_cards, reply_choices as rc

CAP = "pend1"
TITLE_MAX, KEEP, SEND_MAX = 80, 1000, 200
# s, from the moment the first answer is recorded: only then the other remote is told (`pend_list`). About 1 s to get there on a
# slow mobile link, 2 s to notice it with the finger already on its way, 1 s back; the rest is room. A slow disk is not in it.
SAME_TIME = 5
G_RE = re.compile(r"[a-z0-9:._-]{1,40}")
NOT_AGENT = ("sys", "task", "cmd", "friend_report")                    # web replybtn.js agentWords, exactly
SHELL = re.compile(r"(?:sh|bash|zsh|shell|console|terminal|powershell|pwsh)", re.I)
HOST_ZH = re.compile(r"(?:^|(?<!不)(?<!别)(?<!勿)(?<!不要)(?<!不能)(?<!不可)(?<!不用)(?<!无需)(?<!不必)(?<!千万别))请?在\s*Agent J\s*主机(?:上|的网页终端中?)运行\s*[:：]$", re.I)
HOST_EN = re.compile(r"(?:(?:run\s+(?:it\s+|this\s+)?)?on the Agent J host|Run in the Agent J host['’]s web terminal)\s*[:：]$", re.I)
NOT_EN = re.compile(r"\b(?:not|never|don['’]t)\s+(?:run\s+(?:it\s+|this\s+)?)?(?:run\s+(?:it\s+|this\s+)?)?(?:on the Agent J host|in the Agent J host['’]s web terminal)\s*[:：]$", re.I)
LINK = r"\[([^\[\]]*)\]\((?:[^()]|\([^()]*\))*\)"                          # one level of ( ) in the address; no start scans past the next one
SENTENCE = re.compile(r"([^。！？!?；;\n]*)([。！？!?；;\n]|$)")
OWNER_KINDS = ("phone", "host", "wechat", "telegram", "email", "terminal")
NAME = "pending"
COMMAND = re.compile(r"\s*[/／](?:pending|待审批)(?:\s+(.*?))?\s*", re.S | re.I)
SAY = {
    "zh": ("〔主人命令 /pending〕主人想看待审批的任务。先读随包技能 agentj-pending。数量和编号只认下面这份主机清单。",
           "待审批 {n} 件，等得最久的在前（编号 · 时间 · 事情）：",
           "只列出了前 {m} 件，全部用 `agentj pending list` 看。",
           "清单现在是空的。用两三句大白话告诉主人：左下角这个按钮收着要主人定的事；AI 给了选项、表单或提问，主人还没答，就会出现在这里并显示数量；现在没有要处理的。",
           "主人还说："),
    "en": ("[Owner command /pending] The owner wants to see what is waiting for them. Read the bundled agentj-pending skill first. Only this list from the computer counts for numbers and ids.",
           "{n} waiting, the longest first (id · time · what):",
           "Only the first {m} are listed; `agentj pending list` shows all.",
           "The list is empty now. In two or three plain sentences tell the owner: the button at the bottom left keeps what they still have to decide; when the AI gives choices, a form or a question and the owner has not answered, it shows up there with a number; nothing needs them now.",
           "The owner also said: "),
}


def asked(text) -> str | None:
    """The words after `/pending` or `/待审批` ("" when bare), or None when the message is something else."""
    m = COMMAND.fullmatch(text) if isinstance(text, str) else None
    return None if m is None else (m.group(1) or "").strip()


def agent_words(rows: list[dict], extra: str = "", lang: str = "zh") -> str:
    """What the Agent receives for `/pending`: this computer's list as it is right now (never starting with "/")."""
    head, some, more, none, also = SAY["en" if lang == "en" else "zh"]
    out = [head]
    if rows:
        out.append(some.format(n=len(rows)))
        out += [f"- {x['id']} · {time.strftime('%m-%d %H:%M', time.localtime(x['ts'] / 1000))} · {x['title']}" for x in rows[:30]]
        if len(rows) > 30:
            out.append(more.format(m=30))
    else:
        out.append(none)
    if extra:
        out.append(also + extra)
    return "\n".join(out)


def _plain(line: str) -> str:
    """One Markdown line as the words a reader sees. (On serve's loop, so the time grows with the length only.)"""
    s, out, at = re.sub("!" + LINK, "", line), [], 0
    for a, b, *_ in rc._links(s, 0):                                   # the buttons are not part of the title
        out.append(s[at:a])
        at = b
    s = re.sub(LINK, r"\1", "".join(out) + s[at:])
    s = re.sub(r"^\s*(?:#{1,6}\s+|[-*+]\s+|\d{1,3}[.)、]\s*|>\s?)+", "", s)
    s = re.sub(r"[*_`~|]+", "", s)
    return re.sub(r"\s+", " ", s).strip(" ·-—")


def clip(s) -> str:
    s = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= TITLE_MAX else s[:TITLE_MAX - 1].rstrip() + "…"


def _component(src: str):
    """The confirm / choose / form object the page would draw, or None (reply_cards.read: one reader for one block)."""
    v = reply_cards.read(src)[0]
    return v if v is not None and v["component"] in ("confirm", "choose", "form") else None


def _questions(p: str) -> list[str]:
    return [q for m in SENTENCE.finditer(p) if m.group(2) and m.group(2) in "？?" and len(q := m.group(0).strip()) > 1]


def scan(text: str) -> dict:
    """{groups: [[words], …], comps: [component, …], runs: [command, …], title} of one reply. Quotes and code never count."""
    groups, comps, runs, prose, at = [], [], [], [], []
    lines, i, label = str(text or "").split("\n"), 0, ""
    while i < len(lines):
        line, f = lines[i], rc._FENCE.match(lines[i])
        if f:
            mark, end = f.group(1), i + 1
            while end < len(lines) and not re.fullmatch(r"\s{0,3}%s{%d,}\s*" % (re.escape(mark[0]), len(mark)), lines[end]):
                end += 1
            lang, body = line.strip()[len(mark):].strip().split(" ")[0], "\n".join(lines[i + 1:end])
            one = SHELL.fullmatch(lang) and body.strip() and len(body) <= 4096 and not re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", body)
            if end < len(lines) and lang.lower() == "agentj" and (v := _component(body)):
                comps.append(v)
                at.append(len(prose))
            elif one and (HOST_ZH.search(label) or HOST_EN.search(label) and not NOT_EN.search(label)):
                runs.append(body.strip())
                at.append(len(prose))
            else:
                label = ""                                             # a text example can not pass the label on
            i = end + 1
            continue
        if rc._QUOTE.match(line):
            label = ""
        else:
            says = [w for _a, _b, lab, dest in rc._links(line, 0) if (w := rc.words(dest, lab))]
            if says:
                groups.append(says)
                at.append(len(prose))
            p = _plain(line)
            if p:
                prose.append(p)
                label = p
        i += 1
    before = prose[:max(at[0], 1) + (1 if groups else 0)] if at else prose
    asks = [q for p in before for q in _questions(p)]
    asks = asks[-1:] or [q for p in prose for q in _questions(p)][:1]
    title = asks[0] if asks else prose[0] if prose else comps[0]["title"] if comps else ""
    if runs and not asks and (HOST_ZH.search(title) or HOST_EN.search(title)):
        title = f"{title} {runs[0]}"
    return {"groups": groups, "comps": comps, "runs": runs, "title": clip(title)}


def _agent_words(src: dict) -> bool:
    k = src.get("k")
    return k not in NOT_AGENT or (k == "task" and src.get("via") in ("same-owner", "official_assist")) or k == "official_assist"


def _own_reply(t: dict) -> bool:
    """web termcommands.js ownReply: only a page the owner started on the phone or at the computer offers 「执行」."""
    s = t.get("src") or {}
    return s.get("k") in ("phone", "host") and not any(s.get(x) for x in ("quote", "via", "forward", "external", "friend"))


def _owner_page(t: dict) -> bool:
    """web phone-activity.js ownerPage: a page the owner wrote (also in a group, by owner_id)."""
    s = t.get("src") or {}
    k = s.get("k")
    if k not in OWNER_KINDS:
        return False
    if k not in ("telegram", "email"):
        return True
    if isinstance(s.get("source_role"), str):
        return s["source_role"] == "owner" or (k == "telegram" and s.get("owner_id") is True)
    return not (k == "telegram" and str(s.get("dev") or "").startswith("telegram:-"))


def _owner_words(t: dict) -> str:
    s = t.get("src") or {}
    text = s.get("text") if isinstance(s.get("text"), str) else ""
    return (re.sub(r"^【[^\n]*】\n", "", text) if s.get("owner_id") is True else text).strip()


def _quotes(t: dict) -> list[int]:
    q = (t.get("src") or {}).get("quote")
    out = [q] + list(q.get("more") or []) if isinstance(q, dict) else []
    return [x["id"] for x in out if isinstance(x, dict) and type(x.get("id")) is int]


def _taken_back(t: dict) -> bool:
    """An answer the Agent certainly never got. (A page that may have reached it says so itself and is not asked again.)"""
    c = t.get("card") or {}
    return t.get("end") == "stopped" and (c.get("withdrawn") is True or c.get("dropped") is True) or c.get("undelivered") is True


def inspect(t: dict) -> dict | None:
    """What a finished page asks the owner for: {title, kind, says} or None."""
    src, reply = t.get("src") or {}, t.get("reply") or {}
    if t.get("end") == "open" or t.get("silent") is True or not _agent_words(src):
        return None
    form = t.get("form") or {}
    if form.get("state") == "open":
        return {"title": clip(form.get("title")) or scan(reply.get("text"))["title"], "kind": "form", "says": {}}
    if asked(_owner_words(t)) is not None:
        return None                                                    # the answer to /pending repeats the list, it is not one more item
    text = reply.get("text")
    if not isinstance(text, str) or not ("reply:" in text.lower() or "```" in text or "~~~" in text):
        return None
    s = scan(text)
    if src.get("via") == "official_assist" or src.get("k") == "official_assist":
        s.update(comps=[], runs=[])                                    # that page offers reply words only
    if src.get("k") == "auto" or t.get("end") != "done":
        s["comps"] = [c for c in s["comps"] if c["component"] != "choose"]
    if not _own_reply(t):
        s["runs"] = []
    kind = "reply" if s["groups"] else "component" if s["comps"] else "run" if s["runs"] else None
    if kind is None:
        return None
    says = {str(n): g for n, g in enumerate(s["groups"])}              # the page numbers its groups the same way
    says.update({f"c{n}": [f"{c['title']}: {x}" for x in c["choices"]] for n, c in enumerate(s["comps"]) if c["component"] == "confirm"})
    # a form / choice card sent as words (an older page, or held into the message box first) starts like this, then the owner's picks
    heads = []
    for c in [c for c in s["comps"] if c["component"] != "confirm"]:
        colon = reply_cards.T[reply_cards.lang_of(c)]["colon"]
        heads += [f"{c['title'].strip()}{colon}{q['label'].strip()} " for q in c.get("questions") or c["fields"]]
        if c["component"] == "form":
            heads.append(f"{c['title']}\n{c['fields'][0]['label']}: ")
    return {"title": s["title"], "kind": kind, "says": says, **({"heads": heads} if heads else {})}


class PendingCards:
    def __init__(self, host):
        self.host, self.st = host, host.st
        self.path = self.st.root / "pending-cards.json"
        self.items: dict[int, dict] = {}       # id → {ts, title, kind, says, heads?, past?, mark?, not?}
        self.settled: dict[int, dict] = {}     # id → {how, at, turn?, item}
        # "id:group" → {ok, sids: {sid: its page | 0 none | None on its way in | False cut off by a restart}, by: {sid: [remote, when]}}
        self.claims: dict[str, dict] = {}
        self.late: deque = deque(maxlen=256)                           # sids that came at the same time as another remote's
        self.folded: set[str] = set()          # approval cards a remote put away (memory: the cards are, too)
        self.since, self.rev, self._live = 0, 0, ()
        self._load()

    # ------------------------------------------------------------ store
    @property
    def hist(self):
        return self.host.hist

    def _load(self) -> None:
        if not self.hist.on:
            self.purge()
            self.since = self.hist.next_id
            return
        try:
            v = json.loads(self.path.read_text("utf-8"))
            since = v["since"]
            items = {int(k): x for k, x in v["items"].items() if isinstance(x, dict) and isinstance(x.get("title"), str)}
            settled = {int(k): x for k, x in v["settled"].items() if isinstance(x, dict)}
            claims = {k: x for k, x in v["claims"].items() if isinstance(x, dict)}
            if type(since) is not int or since > self.hist.next_id:    # another history (reset / restored): start again
                raise ValueError("history")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.since = self.hist.next_id                             # nothing written before this version is dug up
            self._save()
            return
        self.since, self.items, self.settled = since, items, settled
        for x in [*items.values(), *(x.get("item") or {} for x in settled.values())]:
            if type(x.get("not")) is int:                              # written by a 0.33.5 preview
                x["not"] = [x["not"]]
        for x in claims.values():
            x["sids"] = {s: False if n is None else n for s, n in (x.get("sids") or {}).items()}
            x["by"] = {s: (x.get("by") or {}).get(s) or [x.get("dev"), 0] for s in x["sids"]}    # `dev`: a 0.33.5 preview
        self.claims = {k: x for k, x in claims.items() if x.get("ok")}
        self._cut_off()
        # a page that ended, or an answer that got its own page, just before the last stop
        self.observe([t for i, t in list(self.hist.turns.items()) if i >= since], quiet=True)
        # a tap that was on its way in and left no page never reached the Agent: its question still waits, anyone may answer
        self.claims.update({k: {**x, "ok": True} for k, x in claims.items() if int(k.split(":")[0]) in self.settled})

    def _cut_off(self) -> None:
        """Second taps the last stop cut off: the page one of them got is its page; an answer nobody has any more waits again."""
        for k, c in [(int(key.split(":")[0]), c) for key, c in self.claims.items() if any(n is False for n in c["sids"].values())]:
            old = ((self.settled.get(k) or {}).get("item") or {}).get("not", ())
            for tid, t in list(self.hist.turns.items()):
                s = next((s for s, n in c["sids"].items() if n is False and c["by"][s][0] == (t.get("src") or {}).get("dev")), None)
                if s and k in _quotes(t) and _owner_page(t) and not _taken_back(t) and tid not in old and tid not in c["sids"].values():
                    c["sids"][s] = tid
        for k, x in list(self.settled.items()):
            if x.get("turn", 0) is None and x.get("item"):
                got = [n for key, c in self.claims.items() if key.startswith(f"{k}:") for n in c["sids"].values() if n]
                if got:
                    x["turn"] = max(got)
                else:
                    self.items[k] = x["item"]
                    del self.settled[k]
                    self.claims = {c: v for c, v in self.claims.items() if not c.startswith(f"{k}:")}

    def _save(self) -> None:
        if not self.hist.on:
            return
        if len(self.settled) > KEEP:
            for k in sorted(self.settled)[:-KEEP]:
                del self.settled[k]
                self.since = max(self.since, k + 1)
            self.claims = {k: v for k, v in self.claims.items() if int(k.split(":")[0]) >= self.since or int(k.split(":")[0]) in self.items}
        data = {"v": 1, "since": self.since, "items": self.items, "settled": self.settled, "claims": self.claims}
        try:
            self.st.write_private(self.path, json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"))
        except OSError:
            self.st.log("pending_cards", result="write_failed")        # the list still works until the next start

    def purge(self) -> None:
        """The pages were deleted from this computer: their titles go too."""
        self.items, self.settled, self.claims = {}, {}, {}
        self.path.unlink(missing_ok=True)

    # ------------------------------------------------------------ what the history says
    def observe(self, turns, quiet: bool = False) -> None:
        """Every page added or changed passes here (serve.hist_emit)."""
        changed = False
        for t in turns:
            try:
                changed |= self._see(t)
            except Exception:  # noqa: BLE001 — a list must never cost a page
                self.st.log("pending_cards", result="scan_failed")
        if changed:
            self._save()
            if not quiet:
                self.publish()

    def _see(self, t: dict) -> bool:
        tid = t.get("id")
        if type(tid) is not int:
            return False
        changed = False
        if _taken_back(t):                                             # the answer never went: its question waits again
            changed = self._lost(turn=tid)
        elif _owner_page(t):
            changed |= self._answered(t)
        old = self.items.get(tid)
        if t.get("cards"):                                             # §29.4: a form / chooser of this page was submitted
            if old:
                self._settle(tid, "answer", card=True)
            return changed or bool(old)
        if (gone := self.settled.get(tid)) and gone.get("card") and gone.get("item"):   # … and opened again: it never went
            old = self.items[tid] = gone["item"]
            del self.settled[tid]
            changed = True
        if old and old.get("mark"):
            if not old["title"] and t.get("end") != "open":
                old["title"] = scan((t.get("reply") or {}).get("text"))["title"]
                changed = True
            return changed
        if tid in self.settled or (tid < self.since and not old):
            return changed
        got = inspect(t)
        if got is None:
            if old:                                                    # e.g. the form was cancelled, expired or answered
                form = (t.get("form") or {}).get("state")
                self._settle(tid, "answer" if form == "answered" else "gone")
                changed = True
            return changed
        if old and all(old.get(k) == v for k, v in got.items()):
            return changed
        self.items[tid] = {**(old or {}), "ts": t.get("ts") or int(time.time() * 1000), **got}
        if not old:
            for later in [x for i, x in list(self.hist.turns.items()) if i > tid]:   # answered while it was being written
                if tid in self.items and _owner_page(later) and not _taken_back(later):
                    self._answered(later, only=tid)
        return True

    def _answered(self, t: dict, only: int | None = None) -> bool:
        tid, words, quoted, changed = t["id"], _owner_words(t), _quotes(t), False
        if (t.get("src") or {}).get("card"):                           # §29.4: a submitted form; the page it is on says so (`cards`)
            words = ""
        for k in [only] if only is not None else list(self.items):
            x = self.items.get(k)
            if x is None or k >= tid or tid in x.get("not", ()):
                continue
            said = next((g for g, w in (x.get("says") or {}).items() if words in w), None)
            if k in quoted or (not quoted and said is not None and not x.get("past")) or any(h in words for h in x.get("heads") or ()):
                if said is not None:
                    key, dev = f"{k}:{said}", (t.get("src") or {}).get("dev")
                    c = self.claims.get(key) or {"sids": {}, "by": {}}
                    if tid not in c["sids"].values():                  # the tap this page came from, or words of their own
                        s = next((s for s, n in c["sids"].items() if n is None and c["by"][s][0] == dev), f"t{tid}")
                        c = self._tap(key, dev, s, tid, (t.get("ts") or 0) / 1000)
                    c["ok"] = True
                self._settle(k, "answer", turn=tid)
                changed = True
            elif not x.get("past"):
                x["past"] = changed = True                             # only the owner's first page after it can answer unquoted
        return changed

    def unheard(self, dev, sid, turn) -> None:
        """This message was taken in but never handed to the Agent (serve.receipts_restart, say_path.undelivered,
        upgrade_messages): nothing sends it again. If it answered a page, that page waits again — the owner decides."""
        t = self.hist.get(turn) if turn is not None else None
        quoted = [x for k in (_quotes(t) if t else ()) if (x := self.items.get(k) or (self.settled.get(k) or {}).get("item"))]
        for x in quoted:                                               # typed under it, with or without a button of its own
            x["not"] = sorted({*x.get("not", ()), turn})
        if self._lost(turn, dev, sid, unheard=True) or quoted:
            self._save()
            self.publish()

    def _lost(self, turn=None, dev=None, sid=None, unheard: bool = False) -> bool:
        """This one answer never went. Its page waits again, unless the same button was tapped once more and that answer stands."""
        def it(c, s, n):
            return turn is not None and n == turn or sid is not None and s == sid and c["by"][s][0] == dev
        hit = {int(k.split(":")[0]) for k, c in self.claims.items() if any(it(c, s, n) for s, n in c["sids"].items())}
        hit |= {k for k, x in self.settled.items() if turn is not None and x.get("turn") == turn}
        for k in hit:
            stands, pages = [], {turn} - {None}
            for key, c in [(key, c) for key, c in self.claims.items() if key.startswith(f"{k}:")]:
                left = {s: n for s, n in c["sids"].items() if not it(c, s, n)}
                pages |= {n for s, n in c["sids"].items() if s not in left and n}
                if not any(n is not False for n in left.values()):
                    del self.claims[key]
                elif len(left) < len(c["sids"]):
                    c["sids"], c["by"] = left, {s: c["by"][s] for s in left}
                    stands += [n for n in left.values() if n is not False]
            x = self.settled.get(k)
            if x is None or not x.get("item") or x["how"] != "answer":
                continue
            if unheard:                                                # that page never answers it, also when the history is read again
                x["item"]["not"] = sorted({*x["item"].get("not", ()), *(pages or {x.get("turn")} - {None})})
            if stands:
                x["turn"] = max((n for n in stands if n is not None), default=None)      # None: on its way in, `finish` tells
            elif x.get("turn", 0) is None or (x.get("turn") in pages if pages and x.get("turn") else unheard or turn is not None):
                self.items[k] = x["item"]
                del self.settled[k]
        return bool(hit)

    def _settle(self, k: int, how: str, turn: int | None = None, card: bool = False) -> None:
        x = self.items.pop(k, None)
        if x is not None:
            self.settled[k] = {"how": how, "at": int(time.time() * 1000), **({"turn": turn} if turn else {}), **({"card": True} if card else {}), "item": x}
            self.st.log("pending_cards", result=how, count=len(self.items))

    # ------------------------------------------------------------ cards that are open right now
    def live(self) -> list[dict]:
        out = []
        h = self.host
        for q in list(getattr(h, "questions", {}).values()):
            if not q.fut.done():
                first = q.qs[0] if q.qs else {}
                out.append({"id": "q:" + q.qid, "ts": self._since("q:" + q.qid), "kind": "question", "title": clip(first.get("q") or first.get("question") or first.get("h"))})
        self.folded &= set(getattr(h, "asks", {}))
        for rid in self.folded:
            a = h.asks[rid]
            if not a.fut.done() and self.ordinary(a):
                out.append({"id": "a:" + rid, "ts": self._since("a:" + rid), "kind": "approval", "title": clip(a.summary or a.tool)})
        return out

    def _since(self, key: str) -> int:
        seen = self.__dict__.setdefault("_first", {})
        if len(seen) > 256:
            seen.clear()
        return seen.setdefault(key, int(time.time() * 1000))

    @staticmethod
    def ordinary(a) -> bool:
        """An approval without a fingerprint, and not one meant for a single device (pairing, keys)."""
        from . import pair_card
        return not (a.require_passkey or a.only or a.tool == pair_card.TOOL or a.cred)

    def fold(self, rid) -> None:
        a = getattr(self.host, "asks", {}).get(rid) if isinstance(rid, str) else None
        if a is not None and not a.fut.done() and self.ordinary(a):
            self.folded.add(rid)
            self.touch()

    def touch(self) -> None:
        """A question or a card opened or closed: tell the remotes only when the list really changed."""
        now = tuple(x["id"] for x in self.live())
        if now != self._live:
            self._live = now
            self.publish()

    # ------------------------------------------------------------ out
    def rows(self) -> list[dict]:
        out = []
        for k, x in self.items.items():
            t = self.hist.get(k)
            if t is not None and t.get("end") == "open":
                continue                                               # marked while it is still being written
            out.append({"id": k, "ts": x["ts"], "kind": x["kind"], "title": x["title"], **({} if t is not None else {"gone": True})})
        return sorted(out + self.live(), key=lambda x: x["ts"])

    def message(self) -> dict:
        rows = self.rows()
        return {"t": "pend_list", "rev": self.rev, "n": len(rows), "items": rows[:SEND_MAX]}

    def publish(self) -> None:
        self.rev += 1
        try:
            self.host._post(self.host._send_p33, lambda s: self.message())
        except RuntimeError:                                           # no loop yet (start-up): `ready` sends it
            pass

    # ------------------------------------------------------------ the owner's remote
    def begin(self, dev: str, sid: str, pend) -> tuple[str | None, str | None]:
        """Before a say with `pend` is admitted → (why it is refused or None, claim key or None)."""
        if not isinstance(pend, dict) or type(pend.get("id")) is not int:
            return None, None
        g = pend.get("g")
        if not isinstance(g, str) or not G_RE.fullmatch(g):
            return None, None                                          # a form the owner typed out: settles, never refused
        key = f"{pend['id']}:{g}"
        if pend.get("held") is True and pend["id"] in self.settled and pend["id"] not in self.items:
            by = {d for k, c in self.claims.items() if k.startswith(f"{pend['id']}:") for d, _at in c["by"].values()}
            if by != {dev}:                                            # tapped offline, dealt with since: words of the past
                return "settled", None
        had = self.claims.get(key) or {"by": {}, "sids": {}}
        others = [at for d, at in had["by"].values() if d != dev]
        if others and not had.get("ok"):
            self.late.append(sid)
            return "too_many", None                                    # the first one is still on its way in: ask again
        if others and sid in self.late or any(0 <= time.time() - at < SAME_TIME for at in others):
            self.late.append(sid)                                      # its page sends the same tap again: no later one
            return "settled", None
        if had["sids"].get(sid) in (None, False):                      # any other tap: one more message, as ever
            self._tap(key, dev, sid, None)
            self._save()
        return None, key

    def _tap(self, key: str, dev, sid: str, page, at: float | None = None) -> dict:
        c = self.claims.setdefault(key, {"sids": {}, "by": {}})
        c["sids"][sid], c["by"][sid] = page, [dev, time.time() if at is None else at]
        return c

    def finish(self, pend, key: str | None, took: bool, turn: int | None = None, dev=None, sid=None) -> None:
        hit = took and isinstance(pend, dict) and type(pend.get("id")) is int and pend["id"] in self.items
        if hit:
            self._settle(pend["id"], "answer", turn=turn)
        if key is not None and took:
            self._tap(key, dev, sid, turn or 0)["ok"] = True
            if (x := self.settled.get(pend["id"])) and x.get("turn", 0) is None:
                x["turn"] = turn or 0
        elif key is not None:
            before = len(self.items)
            self._lost(dev=dev, sid=sid)
            hit = len(self.items) != before
        if key is not None or hit:
            self._save()
        if hit:
            self.publish()

    async def on_phone(self, s, obj: dict) -> None:
        if not self.host._paired_live(s):
            return
        t = obj.get("t")
        if t == "pend_get":
            return await self.host.send_app(s, self.message())
        if t == "pend_fold":
            return self.fold(obj.get("id"))
        k, how = obj.get("id"), obj.get("how")
        if type(k) is not int or how not in ("dismiss", "button"):
            return
        if k in self.items:
            self._settle(k, how)
            self._save()
            self.st.log("pending_cards", result=how, device=s.device)
            self.publish()
        await self.host.send_app(s, {"t": "pend_res", "id": k, "ok": True})

    def command(self, text: str, words, lang: str = "zh") -> str:
        """The owner's `/pending`, `words` being the message without its channel header → the Agent's words. Anything else unchanged."""
        extra = asked(words)
        if extra is None or not text.endswith(words):
            return text
        init = getattr(getattr(self.host, "agent", None), "init", None)
        if NAME in ((init.get("skills") if isinstance(init, dict) else None) or []) and words.lstrip()[1:].lower().startswith(NAME):
            return text                                              # a skill of the owner's own called `pending` stays that skill
        return text[:len(text) - len(words)] + agent_words(self.rows(), extra, lang)

    # ------------------------------------------------------------ the Agent (`agentj pending`)
    def on_ctl(self, req: dict) -> dict:
        op = req.get("op")
        if op == "list":
            return {"ok": True, "items": self.rows()}
        if op == "mark":
            k = req.get("id") if type(req.get("id")) is int else getattr(self.host, "cur_turn", None)
            t = self.hist.get(k) if k is not None else None
            if t is None:
                return {"ok": False, "error": "no_page"}
            title = clip(req.get("title")) or (scan((t.get("reply") or {}).get("text"))["title"] if t.get("end") != "open" else "")
            self.settled.pop(k, None)
            old = self.items.get(k) or {}
            self.items[k] = {"ts": t.get("ts") or int(time.time() * 1000), "says": {}, "kind": "mark", **old, "mark": True, "title": title or old.get("title", "")}
            self._save()
            self.publish()
            return {"ok": True, "id": k, "title": self.items[k]["title"]}
        if op == "done":
            ids = req.get("ids")
            if not isinstance(ids, list) or not 0 < len(ids) <= 64 or not all(type(x) is int for x in ids):
                return {"ok": False, "error": "args"}
            hit = [k for k in dict.fromkeys(ids) if k in self.items]
            for k in hit:
                self._settle(k, "agent")
            if hit:
                self._save()
                self.publish()
            return {"ok": True, "done": hit, "skipped": [k for k in dict.fromkeys(ids) if k not in hit]}
        return {"ok": False, "error": "op"}
