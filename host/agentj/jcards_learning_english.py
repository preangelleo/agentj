"""0.30.88 English Words: owner level + daily count; the Agent adds words with `agentj card words` (fenced: serve via
elevate.sock). The host builds each lesson, drops words already on the card and keeps banks in serve's private state."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import pathlib
import re
import sys
import threading
import time

from . import jcards, jcards_learning as jl, privacy
from .state import State

CARD_ID = "english-word-learning"
NAMES = {"default": "日常常用词|Everyday words", "junior": "初中|Middle school", "senior": "高中|High school",
         "cet4": "大学英语四级（CET-4）|CET-4", "cet6": "大学英语六级（CET-6）|CET-6", "kaoyan": "考研英语|Kaoyan",
         "toefl": "托福（TOEFL）|TOEFL", "ielts": "雅思（IELTS）|IELTS", "gre": "GRE|GRE"}
LEVELS = tuple(NAMES)
PRESETS, DAILY_MAX, EXTRA_MAX = (5, 10, 20, 50, 100), 200, 4000
BATCH_MAX, BANK_MAX, BANK_BYTES, WORD_BYTES = 25, 3000, 4 << 20, 4096
KNOWN_OTHERS, LOCK_WAIT = 1000, 3.0
WORD = re.compile(r"[A-Za-z][A-Za-z'’ -]{0,47}")
FIELDS = {"word": 48, "phonetic": 80, "pos": 40, "example": 400, "meaning": 400, "zh": 200, "usage": 400, "patterns": 400}
SECTIONS = (("meaning", "Meaning"), ("zh", "中文释义"), ("usage", "Usage"), ("patterns", "Common patterns"))
WORDS_DIR = "cards-learning-words"
BLANK = {"level": "default", "daily": 5, "extra_day": None, "extra": 0}
_SERVE = threading.Lock()   # one fenced request at a time; the rest are told busy
_BANKS: dict = {}           # checked banks by file version


def applies(card) -> bool:
    return bool(card) and card.get("official") is True and card.get("id") == CARD_ID and card["doc"]["template"] == "learning"


def level_name(level, lang) -> str:
    return NAMES.get(level, NAMES["default"]).split("|")[lang == "en"]


def _fail(why) -> dict:
    return {"ok": False, "id": CARD_ID, "why": why}


def _read(root, directory, name):
    with jl._private_dir(root, directory) as d:
        fd = os.open(name, jl._READ, dir_fd=d)
        st = os.fstat(fd)
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns), fd


def read_settings(root, cid=CARD_ID) -> dict:
    try:
        raw, cut = jcards._read_fd(_read(root, jl.PROGRESS_DIR, f"{cid}.settings.json")[1], 4096)
    except FileNotFoundError:
        return dict(BLANK)
    o = json.loads(raw or b"", object_pairs_hook=jl._unique_fields)
    if (cut or not isinstance(o, dict) or set(o) != set(BLANK) or o["level"] not in LEVELS
            or type(o["daily"]) is not int or not 1 <= o["daily"] <= DAILY_MAX
            or type(o["extra"]) is not int or not 0 <= o["extra"] <= EXTRA_MAX
            or not (o["extra_day"] is None or jl._valid_id(o["extra_day"], jl.DAY))):
        raise ValueError("settings")
    return o


def safe_settings(root, cid=CARD_ID) -> dict:
    """A damaged file falls back to the bundled behaviour (the next save replaces it)."""
    try:
        return read_settings(root, cid)
    except (OSError, ValueError, RecursionError):
        return dict(BLANK)


def save_settings(root, card, settings) -> None:
    jl._save_private(root, jl.PROGRESS_DIR, f"{card['id']}.settings.json", jl._json(settings))


def goal(s, today) -> int:
    return s["daily"] + (s["extra"] if s["extra_day"] == today else 0)


def read_bank(root, level, cid=CARD_ID) -> tuple[list, bytes]:
    """A level's lessons (fresh list) and bytes; a checked file is reused while dev/inode/size/mtime stay the same."""
    try:
        key, fd = _read(root, WORDS_DIR, f"{cid}.{level}.json")
    except FileNotFoundError:
        return [], b""
    slot = (str(root), cid, level)
    if _BANKS.get(slot, (None,))[0] == key:
        os.close(fd)
        return list(_BANKS[slot][1]), _BANKS[slot][2]
    raw, cut = jcards._read_fd(fd, BANK_BYTES)
    o = json.loads(b"" if cut else raw or b"", object_pairs_hook=jl._unique_fields)
    lessons = o.get("lessons") if isinstance(o, dict) and set(o) == {"schemaVersion", "level", "lessons"} \
        and o["schemaVersion"] == 1 and o["level"] == level else None
    if not isinstance(lessons, list) or len(lessons) > BANK_MAX or len({x.get("id") for x in lessons if isinstance(x, dict)}) != len(lessons) \
            or not all(not set(x) - {"id", "title", "subtitle", "body", "sections"} and jl._valid_id(x.get("id"))
                       and jl._text(x.get("title"), 120) and jl._text(x.get("body"), jl.MAX_BODY_CHARS, multiline=True)
                       and ("subtitle" not in x or jl._text(x["subtitle"], 160)) and jl._sections(x.get("sections"))
                       for x in lessons):
        raise ValueError("bank")
    _BANKS[slot] = (key, tuple(lessons), raw)
    return list(lessons), raw


def _ids(root, level, card) -> set:
    """Lesson ids already on the card: the sample and every level but `level` (damaged ones skipped)."""
    out = {x["id"] for x in (jl._sample_dataset(root, card) or (0, []))[1]}
    for lv in LEVELS:
        if lv != level:
            with contextlib.suppress(OSError, ValueError, RecursionError):
                out |= {x["id"] for x in read_bank(root, lv)[0]}
    return out


def _lesson(item) -> dict | None:
    """One Agent word → a lesson; only the listed fields, the host makes the id and section titles."""
    if (not isinstance(item, dict) or set(item) - set(FIELDS) or not {"word", "example", "meaning"} <= set(item)
            or not all(jl._text(v, FIELDS[k]) and privacy.owner_text(v, mask_access_codes=True) == v for k, v in item.items())):
        return None
    word = " ".join(item["word"].split())
    key = re.sub(r"[ -]+", "-", re.sub(r"['’]", "", word.lower())).strip("-")[:64]
    sub = " · ".join(item[k].strip() for k in ("phonetic", "pos") if k in item)
    lesson = {"id": key, "title": word[:1].upper() + word[1:], **({"subtitle": sub} if sub else {}), "body": item["example"].strip(),
              "sections": [{"title": t, "text": item[k].strip()} for k, t in SECTIONS if k in item]}
    return lesson if WORD.fullmatch(word) and jl._valid_id(key) and len(jl._json(lesson)) <= WORD_BYTES else None


@contextlib.contextmanager
def _lock(root):
    """State.file_lock("card-learning") without parking serve: TimeoutError after LOCK_WAIT."""
    fd = os.open(pathlib.Path(root) / "card-learning.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        end = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise TimeoutError from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def add(root, level, payload) -> dict:
    """Append one checked batch to a level's bank; repeats (any level, the sample, the batch) are skipped."""
    card = jcards.find(root, CARD_ID)
    if not applies(card) or not card["on"]:
        return _fail("not_found")
    if level not in LEVELS:
        return _fail("bad_level")
    words = payload.get("words") if isinstance(payload, dict) and set(payload) <= {"level", "words"} else None
    if not isinstance(words, list) or not 1 <= len(words) <= BATCH_MAX or payload.get("level", level) != level:
        return _fail("bad_shape")
    lessons = [_lesson(x) for x in words]
    if None in lessons:
        return {**_fail("bad_word"), "at": lessons.index(None)}
    try:
        with _lock(root):
            bank = read_bank(root, level)[0]
            taken = _ids(root, level, card) | {x["id"] for x in bank}
            skipped = []
            for x in lessons:
                if x["id"] in taken:
                    skipped.append(x["title"])
                else:
                    taken.add(x["id"])
                    bank.append(x)
            raw = jl._json({"schemaVersion": 1, "level": level, "lessons": bank})
            if len(bank) > BANK_MAX or len(raw) > BANK_BYTES:
                return _fail("full")
            if len(skipped) < len(lessons):
                jl._save_private(root, WORDS_DIR, f"{CARD_ID}.{level}.json", raw)
    except TimeoutError:
        return _fail("busy")
    except (OSError, ValueError, RecursionError):
        return _fail("unreadable")
    return {"ok": True, "id": CARD_ID, "level": level, "added": len(lessons) - len(skipped), "skipped": skipped, "bank": len(bank)}


def inspect(root, level) -> dict:
    card = jcards.find(root, CARD_ID)
    if not applies(card) or not card["on"]:
        return _fail("not_found")
    if level not in LEVELS:
        return _fail("bad_level")
    try:
        mine = [x["title"] for x in read_bank(root, level)[0]]
    except (OSError, ValueError, RecursionError):
        return _fail("unreadable")
    others = [x["title"] for x in (jl._sample_dataset(root, card) or (0, []))[1]]
    for lv in LEVELS:
        if lv != level:
            with contextlib.suppress(OSError, ValueError, RecursionError):
                others += [x["title"] for x in read_bank(root, lv)[0]]
    return {"ok": True, "id": CARD_ID, "level": level, "levelName": level_name(level, "zh"), "bank": len(mine),
            "batchMax": BATCH_MAX, "known": mine + others[-KNOWN_OTHERS:], "knownTotal": len(mine) + len(others)}


# ---------------------------------------------------------------- the card's dataset and phone operations
def dataset(root, card, base):
    """(fingerprint, lessons, settings): the bundled sample only at the default level, then that level's bank."""
    if base is None:
        return None
    s = safe_settings(root, card["id"])
    try:
        bank, raw = read_bank(root, s["level"], card["id"])
    except (OSError, ValueError, RecursionError):
        bank, raw = [], b"damaged"          # shown empty; add() refuses rather than overwrite it
    sample = base[1] if s["level"] == "default" else []
    ids = {x["id"] for x in sample}
    fp = base[0] if s == BLANK and not raw else hashlib.sha256(   # untouched: the phone's revision stays valid
        base[0].encode() + jl._json(s) + hashlib.sha256(raw).hexdigest().encode()).hexdigest()
    return fp, sample + [x for x in bank if x["id"] not in ids], s


def view(s, lessons, completed, today, lang) -> dict:
    done = sum(v == today for v in completed.values())
    target, left = goal(s, today), sum(x["id"] not in completed for x in lessons)
    return {"level": s["level"], "levelName": level_name(s["level"], lang),
            "levels": [{"id": k, "name": level_name(k, lang)} for k in LEVELS],
            "daily": s["daily"], "presets": list(PRESETS), "dailyMax": DAILY_MAX, "goal": target, "doneToday": done,
            "remaining": left, "need": max(0, min(DAILY_MAX, target - done - left)),
            "more": _next(s, done, today) - s["daily"] <= EXTRA_MAX, "batchMax": BATCH_MAX,
            "command": f"agentj card words {CARD_ID}"}


def first_open(lessons, completed):
    return next((x["id"] for x in lessons if x["id"] not in completed), None)


def _next(s, done, today) -> int:
    """「再来一组」: one more daily count on top of today's goal or what was learned today, whichever is higher."""
    return max(goal(s, today), done) + s["daily"]


def update(root, card, s, state, obj, today) -> str | None:
    """Phone ops `settings` {level, daily} and `more`; the caller holds the card-learning lock."""
    if obj.get("op") == "settings":
        level, daily = obj.get("level"), obj.get("daily")
        if level not in LEVELS or type(daily) is not int or not 1 <= daily <= DAILY_MAX:
            return "bad_request"
        if level != s["level"]:
            state["position"] = None        # a new level opens at its first unlearned word
        s.update(level=level, daily=daily, extra_day=None, extra=0)   # today's goal restarts at the new count
        return None
    if obj.get("op") == "more":
        target = _next(s, sum(v == today for v in state["completed"].values()), today)
        if target - s["daily"] > EXTRA_MAX:
            return "bad_request"
        s.update(extra_day=today, extra=target - s["daily"])
        return None
    return "bad_request"


# ---------------------------------------------------------------- CLI: agentj card words
def register(subparsers) -> None:
    p = subparsers.add_parser("words", help="英语单词卡：查看某水平的词库或分批写入新词（隔离里也能用）/ English Words: inspect a level or add a batch of words")
    p.add_argument("id", choices=[CARD_ID], help="英语单词卡 / the English Words card")
    p.add_argument("--level", required=True, choices=list(LEVELS), help="水平 / level")
    p.add_argument("--file", metavar="PATH", help="一批 1–25 个词的 JSON 文件，- 为标准输入 / a JSON batch of 1–25 words, - for stdin")


def serve_request(root, req) -> dict:
    """elevate.sock {"t": "jcard_words", "op": "inspect"|"add", "level", "batch"?}: one at a time, others busy."""
    op = req.get("op")
    if op not in ("inspect", "add"):
        return _fail("bad_shape")
    if not _SERVE.acquire(blocking=False):
        return _fail("busy")
    try:
        return inspect(root, req.get("level")) if op == "inspect" else add(root, req.get("level"), req.get("batch"))
    finally:
        _SERVE.release()


def _ask(root, req) -> dict:
    from . import elevate, fence
    from .names import elevate_sock
    if not fence.inside():
        return serve_request(root, req)
    st = State(root)
    res = elevate.client_request(st, {"t": "jcard_words", **req}, timeout=30, path=elevate_sock(st))
    if not isinstance(res, dict) or res.get("result") == "unavailable":
        return _fail("no_serve")
    return res if "ok" in res else _fail("busy")


def command(args, root) -> int:
    if args.file is None:
        res = _ask(root, {"op": "inspect", "level": args.level})
    else:
        try:
            raw = sys.stdin.buffer.read(1 << 18 | 1) if args.file == "-" else jcards._read_file(pathlib.Path(args.file).expanduser(), 1 << 18)
            batch = json.loads(raw) if raw and len(raw) <= 1 << 18 else None
        except (ValueError, RecursionError):
            batch = None
        res = _fail("bad_json") if batch is None else _ask(root, {"op": "add", "level": args.level, "batch": batch})
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1
