"""Versioned learning-card lesson data and private per-paired-remote progress."""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import pathlib
import re
import secrets
import unicodedata

from . import jcards, privacy
from .state import State

SCHEMA_PATH = jcards.PKG / "learning.schema.json"
DEFAULT_BYTES = 256 * 1024
MAX_BYTES = 1024 * 1024
MAX_LESSONS = 512
MAX_LESSON_BYTES = 32 * 1024
MAX_BODY_CHARS = 8000
MAX_PROGRESS = 8192
MAX_PROGRESS_BYTES = 1024 * 1024
ENTRY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{16}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_READ = os.O_RDONLY | jcards._NOFOLLOW | getattr(os, "O_NONBLOCK", 0)


def _text(value, limit, multiline=False) -> bool:
    allowed = "\n\t" if multiline else ""
    return (isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())
            and all(c in allowed or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value))


def _sections(value) -> bool:
    return (isinstance(value, list) and len(value) <= 12
            and all(isinstance(x, dict) and set(x) == {"title", "text"}
                    and _text(x["title"], 120) and _text(x["text"], 6000, multiline=True) for x in value))


def _sources(value) -> bool:
    return (isinstance(value, list) and len(value) <= 8
            and all(isinstance(x, dict) and set(x) == {"title", "url"}
                    and _text(x["title"], 120) and jcards.href_ok(x["url"]) for x in value))


def _valid_id(value, pattern=ENTRY_ID) -> bool:
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def parse(raw: bytes | None, doc: dict, *, allow_remote=True) -> tuple[list | None, str]:
    """Validate the bounded payload. Error descriptions carry field locations, never authored content."""
    if raw is None:
        return None, "a regular sample file is required"
    if len(raw) > doc["data"].get("maxBytes", DEFAULT_BYTES):
        return None, "the sample exceeds data.maxBytes"
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None, "expected UTF-8 JSON with unique object fields"
    if (not isinstance(data, dict) or set(data) != {"schemaVersion", "lessons"}
            or type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1
            or not isinstance(data["lessons"], list) or not 1 <= len(data["lessons"]) <= MAX_LESSONS):
        return None, "expected schemaVersion 1 and 1–512 lessons"
    from . import jcards_learning_sources

    known = {spec["id"] for spec in doc.get("learningSources", [])}
    seen = set()
    for i, lesson in enumerate(data["lessons"], 1):
        if not isinstance(lesson, dict) or set(lesson) - {"id", "title", "subtitle", "body", "sections", "sources", "remote"}:
            return None, f"lesson {i}: unknown fields or not an object"
        key = lesson.get("id")
        if not _valid_id(key) or key in seen or privacy.owner_text(key, mask_access_codes=True) != key:
            return None, f"lesson {i}: id missing, invalid or repeated"
        remote = "remote" in lesson
        valid_body = (_text(lesson.get("body"), MAX_BODY_CHARS, multiline=True) if not remote else
                      allow_remote and "body" not in lesson and jcards_learning_sources.valid_ref(lesson["remote"], known))
        if (not _text(lesson.get("title"), 120) or not valid_body
                or ("subtitle" in lesson and not _text(lesson["subtitle"], 160))
                or not _sections(lesson.get("sections")) or not _sources(lesson.get("sources", []))
                or (remote and len(lesson.get("sources", [])) >= 8)):
            return None, f"lesson {i}: invalid title, subtitle, body, sections or sources"
        if len(_json(lesson)) > MAX_LESSON_BYTES:
            return None, f"lesson {i}: exceeds 32 KiB"
        seen.add(key)
    return data["lessons"], ""


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def _json(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sample_at(fd: int, doc: dict) -> bytes | None:
    """A checked manifest's sample, reached without following any link within the card."""
    try:
        sample = os.open("sample", jcards._DIRFLAGS, dir_fd=fd)
        try:
            raw, cut = jcards._read_fd(os.open(doc["data"]["file"], _READ, dir_fd=sample), MAX_BYTES)
            return None if cut else raw
        finally:
            os.close(sample)
    except OSError:
        return None


def sample_in(folder: pathlib.Path, doc: dict) -> bytes | None:
    """Read the sample from a proposed card folder at validate/apply time."""
    try:
        fd = os.open(folder, jcards._DIRFLAGS)
        try:
            return sample_at(fd, doc)
        finally:
            os.close(fd)
    except OSError:
        return None


def installed(root, card) -> tuple[bytes | None, bytes | None]:
    """Read the manifest and sample from a single active directory generation."""
    if card["official"]:
        manifest = jcards._read_file(card["dir"] / "card.json", jcards.MANIFEST_MAX)
        return manifest, sample_in(card["dir"], card["doc"])
    try:
        with jcards._dirfd(root, ("cards", "active", card["id"])) as fd:
            manifest, cut = jcards._read_fd(os.open("card.json", _READ, dir_fd=fd), jcards.MANIFEST_MAX)
            current, errors = jcards.parse(None if cut else manifest, legacy_id=card["id"])
            if errors or current != card["doc"]:
                return None, None
            return manifest, sample_at(fd, current)
    except OSError:
        return None, None


def _failure(cid, why) -> dict:
    return {"ok": False, "id": cid if _valid_id(cid, jcards.ID_RE) else None, "why": why}


def _sample_dataset(root, card):
    manifest, raw = installed(root, card)
    if manifest is None:
        return None
    if raw is not None and not card["official"]:
        from . import jcards_pkg

        source = jcards_pkg.source(root, card["id"], card["doc"])
        if source is not None and source.get("sample_sha") != hashlib.sha256(raw).hexdigest():
            return None
    lessons, _ = parse(raw, card["doc"])
    if lessons is None:
        return None
    return hashlib.sha256(manifest + b"\0" + raw).hexdigest(), lessons


CACHE_DIR = "cards-learning-data"
PROGRESS_DIR = "cards-learning"


def _cached(root, card, fingerprint: str):
    name = f"{card['id']}.{fingerprint}.json"
    try:
        with _private_dir(root, CACHE_DIR) as fd:
            raw, cut = jcards._read_fd(os.open(name, _READ, dir_fd=fd), MAX_BYTES)
    except OSError:
        return None
    return parse(None if cut else raw, card["doc"], allow_remote=False)[0]


def _english(card) -> bool:
    from . import jcards_learning_english
    return jcards_learning_english.applies(card)


def _dataset(root, card):
    data = _sample_dataset(root, card)
    if data is not None and _english(card):    # 0.30.88: the chosen level's words (jcards_learning_english)
        from . import jcards_learning_english
        return jcards_learning_english.dataset(root, card, data)[:2]
    if data is None or not card["doc"].get("learningSources"):
        return data
    fingerprint, _lessons = data
    cached = _cached(root, card, fingerprint)
    return (fingerprint, cached) if cached is not None else None


def prepare(root, card, egress=None) -> bool:
    """Make the local source cache on reviewed enable. A ready cache requires no network."""
    from . import jcards_learning_sources

    try:
        with State(pathlib.Path(root)).file_lock("card-learning-source"):
            data = _sample_dataset(root, card)
            if data is None:
                return False
            fingerprint, lessons = data
            if _cached(root, card, fingerprint) is not None:
                return True
            if egress is None or not egress():
                return False
            raw = jcards_learning_sources.materialize(card["doc"], lessons, egress)
            if parse(raw, card["doc"], allow_remote=False)[0] is None or not egress():
                return False
            current = jcards.find(root, card["id"])
            if current is None or _sample_dataset(root, current) != data:
                return False
            _save_private(root, CACHE_DIR, f"{card['id']}.{fingerprint}.json", raw)
            return True
    except (OSError, ValueError, IndexError, RecursionError, jcards_learning_sources.http.client.HTTPException):
        return False


def local_day() -> str:
    return datetime.date.today().isoformat()


def _blank() -> dict:
    return {"position": None, "visit_date": None, "completed": {}, "reminder": False}


@contextlib.contextmanager
def _private_dir(root, directory, *, create=False):
    path = pathlib.Path(root) / directory
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, jcards._DIRFLAGS)
    try:
        yield fd
    finally:
        os.close(fd)


def _read_progress(root, name: str) -> dict:
    try:
        with _private_dir(root, PROGRESS_DIR) as fd:
            raw, cut = jcards._read_fd(os.open(name, _READ, dir_fd=fd), MAX_PROGRESS_BYTES)
    except FileNotFoundError:
        return _blank()
    if cut or raw is None:
        raise ValueError("progress file not readable")
    state = json.loads(raw, object_pairs_hook=_unique_fields)
    if (not isinstance(state, dict) or set(state) != set(_blank()) or type(state["reminder"]) is not bool
            or (state["position"] is not None and not _valid_id(state["position"]))
            or (state["visit_date"] is not None and not _valid_id(state["visit_date"], DAY))
            or not isinstance(state["completed"], dict) or len(state["completed"]) > MAX_PROGRESS
            or any(not _valid_id(k) or not _valid_id(v, DAY) for k, v in state["completed"].items())):
        raise ValueError("progress file not valid")
    return state


def _save_private(root, directory: str, name: str, raw: bytes) -> None:
    with _private_dir(root, directory, create=True) as fd:
        tmp = f".progress-{secrets.token_hex(8)}"
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | jcards._NOFOLLOW, 0o600, dir_fd=fd), "wb") as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp, dir_fd=fd)


def _revision(content_hash: str, state: dict) -> str:
    return hashlib.sha256(content_hash.encode() + _json(state)).hexdigest()


def _entry(lesson: dict) -> dict:
    def redact(text):
        return privacy.owner_text(text, mask_access_codes=True)

    return {"id": lesson["id"], "title": redact(lesson["title"]), "subtitle": redact(lesson.get("subtitle", "")),
            "body": redact(lesson["body"]),
            "sections": [{"title": redact(x["title"]), "text": redact(x["text"])} for x in lesson["sections"]],
            "sources": [{"title": redact(x["title"]), "url": x["url"]} for x in lesson.get("sources", [])]}


def _snapshot(root, card, data, state: dict, today: str, lang: str) -> dict:
    cid = card["id"]
    content_hash, lessons = data
    positions = {lesson["id"]: i for i, lesson in enumerate(lessons, 1)}
    revision = _revision(content_hash, state)      # of the stored state, before any display-only position below
    english = None
    if _english(card):
        from . import jcards_learning_english
        english = jcards_learning_english.safe_settings(root, cid)
        if not lessons:                             # a level the Agent has not written words for yet
            return {"ok": True, "id": cid, "template": "learning", "learning": {
                "total": 0, "position": 0, "completed": len(state["completed"]), "today": None,
                **({"unit_label": privacy.owner_text(jcards._pick(card["doc"]["unit_label"], lang), mask_access_codes=True)}
                   if card["doc"].get("unit_label") else {}), "done": False,
                "reminder": state["reminder"], "annotate": False, "due": False, "revision": revision, "entry": None,
                "english": jcards_learning_english.view(english, lessons, state["completed"], today, lang)}}
        if state["position"] not in positions:      # a new level opens at its first word not yet learned
            first = jcards_learning_english.first_open(lessons, state["completed"])
            state = {**state, "position": first} if first else state
    position = positions.get(state["position"], 1)
    entry = lessons[position - 1]
    annotation_revision = None
    if card["doc"].get("learningAnnotations") and not entry["sections"]:
        from . import jcards_learning_annotations
        sections = jcards_learning_annotations.read(root, cid, entry)
        if sections:
            entry = {**entry, "sections": sections}
        else:
            annotation_revision = jcards_learning_annotations.revision(entry)
    completed = {key: value for key, value in state["completed"].items() if key in positions}
    extra = {}
    if english is not None:
        from . import jcards_learning_english
        extra = {"english": jcards_learning_english.view(english, lessons, state["completed"], today, lang)}
    unit = card["doc"].get("unit_label")
    reading = _entry(entry)
    simplified_reading = {}
    if card["doc"].get("learningScript") == "t2s":
        from .hsearch import simplified

        simplified_reading = {"simplified": {
            "body": simplified(reading["body"]),
            "sections": [{"title": simplified(section["title"]), "text": simplified(section["text"])}
                         for section in reading["sections"]],
        }}
    return {"ok": True, "id": cid, "template": "learning",
            "learning": {"total": len(lessons), "position": position,
                         "completed": len(state["completed"]) if english is not None else len(completed),
                         **({"unit_label": privacy.owner_text(jcards._pick(unit, lang), mask_access_codes=True)} if unit else {}),
                         "today": positions.get(state["position"]) if state["visit_date"] == today else None,
                         "done": entry["id"] in completed, "reminder": state["reminder"], "annotate": annotation_revision is not None,
                         **({"annotationRevision": annotation_revision} if annotation_revision is not None else {}),
                         "due": state["reminder"] and len(completed) < len(lessons) and today not in completed.values(),
                         "revision": revision, "entry": reading, **simplified_reading, **extra}}


def view(root, card, device, *, lang="zh") -> dict:
    cid = card["id"]
    data = _dataset(root, card)
    if data is None:
        return _failure(cid, "bad_data")
    try:
        state = _read_progress(root, f"{cid}.{device}.json") if _valid_id(device, DEVICE_ID) else _blank()
    except (OSError, ValueError, RecursionError):
        return _failure(cid, "unreadable")
    return _snapshot(root, card, data, state, local_day(), lang)


def _update(state: dict, lessons: list, obj: dict, today: str) -> str | None:
    op = obj.get("op")
    if op == "reminder" and type(obj.get("enabled")) is bool:
        state["reminder"] = obj["enabled"]
        return None
    if not lessons:
        return "bad_request"
    if op == "jump" and type(obj.get("number")) is int and 1 <= obj["number"] <= len(lessons):
        key = lessons[obj["number"] - 1]["id"]
    elif op == "mark" and type(obj.get("done")) is bool:
        key = state["position"]
        if not any(x["id"] == key for x in lessons):
            key = lessons[0]["id"]
        if key != obj.get("entry"):
            return "bad_request"
        completed = state["completed"]
        if obj["done"]:
            if len(completed) >= MAX_PROGRESS and key not in completed:
                return "capacity"
            completed[key] = today
        else:
            completed.pop(key, None)
    else:
        return "bad_request"
    state.update(position=key, visit_date=today)
    return None


def _english_change(root, card, name, state, obj, today, eligible, lang) -> dict:
    """0.30.88 English Words: the level / daily count sheet and 「再来一组」. Progress (learned words) is kept as it is."""
    from . import jcards_learning_english

    settings = jcards_learning_english.safe_settings(root, card["id"])
    why = jcards_learning_english.update(root, card, settings, state, obj, today)
    if why:
        return _failure(card["id"], why)
    if eligible is not None and not eligible():
        return _failure(card["id"], "stopped")
    jcards_learning_english.save_settings(root, card, settings)
    data = _dataset(root, card)
    if data is None:
        return _failure(card["id"], "bad_data")
    first = jcards_learning_english.first_open(data[1], state["completed"])
    if first and (obj["op"] == "more" or state["position"] is None):
        state["position"] = first
    if state["position"] is not None:
        state["visit_date"] = today
    _save_private(root, PROGRESS_DIR, name, _json(state))      # the revision the phone gets is of what is on disk
    return _snapshot(root, card, data, state, today, lang)


def change(root, cid, device, obj: dict, *, eligible=None, lang="zh") -> dict:
    """The closed mutation surface. No application-defined actions or device selectors."""
    if not _valid_id(cid, jcards.ID_RE) or not _valid_id(device, DEVICE_ID):
        return _failure(cid, "bad_request")
    try:
        with State(pathlib.Path(root)).file_lock("card-learning"):
            card = jcards.find(root, cid)
            if not card or card["doc"]["template"] != "learning":
                return _failure(cid, "not_found")
            if not card["on"]:
                return _failure(cid, "off")
            data = _dataset(root, card)
            if data is None:
                return _failure(cid, "bad_data")
            name = f"{cid}.{device}.json"
            state = _read_progress(root, name)
            if obj.get("revision") != _revision(data[0], state):
                return _failure(cid, "conflict")
            today = local_day()
            if obj.get("op") in ("settings", "more") and _english(card):
                return _english_change(root, card, name, state, obj, today, eligible, lang)
            why = _update(state, data[1], obj, today)
            if why:
                return _failure(cid, why)
            if eligible is not None and not eligible():
                return _failure(cid, "stopped")
            _save_private(root, PROGRESS_DIR, name, _json(state))
            return _snapshot(root, card, data, state, today, lang)
    except (OSError, ValueError, RecursionError):
        return _failure(cid, "unreadable")
