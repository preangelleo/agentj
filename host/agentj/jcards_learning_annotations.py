"""Local learning-card commentary generated on the owner's request."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re

from . import jcards, jcards_learning

MAX_BYTES = 32 * 1024
DIR = "lesson-annotations"
REVISION = re.compile(r"[0-9a-f]{64}")


def revision(entry: dict) -> str:
    source = [entry.get("title"), entry.get("subtitle"), entry["body"]]
    return hashlib.sha256(jcards_learning._json(source)).hexdigest()


def _path(cid: str, entry: dict) -> tuple[tuple, str]:
    return ("cards-data", cid, DIR), f"{entry['id']}.{revision(entry)}.json"


def _valid(payload, revision: str) -> bool:
    return (isinstance(payload, dict) and set(payload) == {"lessonRevision", "sections"}
            and payload["lessonRevision"] == revision
            and bool(payload["sections"]) and jcards_learning._sections(payload["sections"]))


def _parse(raw):
    try:
        return json.loads(raw, object_pairs_hook=jcards_learning._unique_fields) if raw is not None else None
    except (ValueError, RecursionError):
        return None


def read(root, cid: str, entry: dict) -> list | None:
    """Only the current text's commentary. Bad or old local notes leave the lesson readable."""
    parts, name = _path(cid, entry)
    try:
        with jcards._dirfd(root, parts) as fd:
            raw, cut = jcards._read_fd(os.open(name, jcards_learning._READ, dir_fd=fd), MAX_BYTES)
    except OSError:
        return None
    payload = _parse(None if cut else raw)
    return payload["sections"] if _valid(payload, revision(entry)) else None


def _card(root, cid: str) -> dict | None:
    card = jcards.find(root, cid)
    if card and card["on"] and card["doc"].get("learningAnnotations") is True:
        return card
    return None


def _lesson(data, lesson_id: str) -> dict | None:
    return next((entry for entry in data[1] if entry["id"] == lesson_id), None) if data else None


def inspect(root, cid: str, lesson_id: str) -> dict:
    card = _card(root, cid)
    entry = _lesson(jcards_learning._dataset(root, card), lesson_id) if card else None
    if not entry:
        return {"ok": False, "why": "unavailable"}
    return {"ok": True, "lessonRevision": revision(entry), "entry": jcards_learning._entry(entry)}


def store(root, cid: str, lesson_id: str, payload) -> dict:
    card = _card(root, cid)
    if not card:
        return {"ok": False, "why": "unavailable"}
    active = jcards_learning._dataset(root, card)
    entry = _lesson(active, lesson_id)
    wanted = payload.get("lessonRevision") if isinstance(payload, dict) else None
    if entry and not entry["sections"]:
        version = revision(entry)
        if isinstance(wanted, str) and REVISION.fullmatch(wanted) and wanted != version:
            return {"ok": False, "why": "conflict"}
    elif active is None and card["doc"].get("learningSources"):
        # The Agent's fence can read the manifest but not the fetched cache. A version handed
        # over by the owner is safe to stage: view() still matches it to the real cached lesson.
        reference = _lesson(jcards_learning._sample_dataset(root, card), lesson_id)
        if not reference or reference["sections"] or "remote" not in reference:
            return {"ok": False, "why": "unavailable"}
        version = wanted
    else:
        return {"ok": False, "why": "unavailable"}
    if (not isinstance(version, str) or not REVISION.fullmatch(version)
            or not _valid(payload, version) or len(jcards_learning._json(payload)) > MAX_BYTES // 2):
        return {"ok": False, "why": "bad_data"}
    parts = ("cards-data", card["id"], DIR)
    name = f"{lesson_id}.{version}.json"
    try:
        jcards._write_json(root, parts, name, payload)
    except OSError:
        return {"ok": False, "why": "unreadable"}
    return {"ok": True, "id": cid, "lesson": lesson_id}


def register(subparsers) -> None:
    p = subparsers.add_parser("annotate", help="查看学习条目或保存本机解读 / inspect a lesson or save local commentary")
    p.add_argument("id", help="学习卡 ID / learning card ID")
    p.add_argument("lesson", help="条目 ID / lesson ID")
    p.add_argument("--file", type=pathlib.Path, help="lessonRevision + sections 的 JSON 文件 / commentary JSON file")


def command(args, root) -> int:
    if args.file is None:
        result = inspect(root, args.id, args.lesson)
    else:
        result = store(root, args.id, args.lesson, _parse(jcards._read_file(args.file.expanduser(), MAX_BYTES)))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1
