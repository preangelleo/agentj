"""Explicit, pinned GitHub JSON imports for declarative learning cards."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import socket
import threading
import time
import urllib.parse

from . import jcards_learning as learning
from . import privacy

HOST = "raw.githubusercontent.com"
MAX_SOURCES = 4
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 20_000
DEADLINE = 12.0
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")
SOURCE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")


def _pinned(value, length: int) -> bool:
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def valid_specs(specs) -> bool:
    if not isinstance(specs, list) or not 1 <= len(specs) <= MAX_SOURCES:
        return False
    keys = {"id", "repo", "commit", "path", "sha256", "items", "fields", "credit", "license"}
    seen = set()
    for spec in specs:
        if not isinstance(spec, dict) or set(spec) != keys:
            return False
        key, path, items, fields = (spec[k] for k in ("id", "path", "items", "fields"))
        if (not learning._valid_id(key, SOURCE_ID) or key in seen or not learning._valid_id(spec["repo"], REPO)
                or not _pinned(spec["commit"], 40) or not _pinned(spec["sha256"], 64)
                or not learning._text(path, 200) or not path.lower().endswith(".json")
                or any(c in path for c in "?#%\\") or any(p in ("", ".", "..") for p in path.split("/"))
                or not isinstance(items, list) or not 1 <= len(items) <= 8
                or any(p != "*" and not learning._valid_id(p, KEY) for p in items)
                or not isinstance(fields, dict) or not {"title", "body"} <= fields.keys() <= {"title", "subtitle", "body"}
                or any(not learning._valid_id(f, KEY) for f in fields.values())
                or not learning._text(spec["credit"], 80) or not learning._text(spec["license"], 32)):
            return False
        display_and_address = (spec["repo"], path, spec["credit"], spec["license"])
        if any(privacy.owner_text(text, mask_access_codes=True) != text for text in display_and_address):
            return False
        seen.add(key)
    return True


def valid_ref(ref, known) -> bool:
    return (isinstance(ref, dict) and {"source", "index"} <= ref.keys() <= {"source", "index", "title", "corrections"}
            and learning._valid_id(ref["source"], SOURCE_ID) and ref["source"] in known
            and type(ref["index"]) is int and 0 <= ref["index"] < MAX_RECORDS
            and ("title" not in ref or learning._text(ref["title"], 120))
            and _valid_corrections(ref.get("corrections", [])))


def _valid_corrections(rows) -> bool:
    return (isinstance(rows, list) and len(rows) <= 12
            and all(isinstance(row, dict) and set(row) == {"from", "to"}
                    and learning._text(row["from"], 1000, multiline=True)
                    and learning._text(row["to"], 1000, multiline=True) for row in rows))


def fetch(spec: dict, until: float) -> bytes:
    """One credential-free TLS GET to a constant host. No redirect, decompression or proxy."""
    left = until - time.monotonic()
    if left <= 0:
        raise TimeoutError("source request timed out")
    client = http.client.HTTPSConnection(HOST, timeout=left)
    path = "/" + spec["repo"] + "/" + spec["commit"] + "/" + urllib.parse.quote(spec["path"], safe="/")

    active_socket = None

    def interrupt():
        sock = active_socket or client.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    timer = threading.Timer(left, interrupt)
    timer.daemon = True
    timer.start()
    try:
        client.request("GET", path)
        active_socket = client.sock
        response = client.getresponse()
        if response.status != 200 or response.getheader("Content-Encoding") not in (None, "identity"):
            raise ValueError("unexpected source HTTP response")
        raw = response.read(MAX_SOURCE_BYTES + 1)
        if len(raw) > MAX_SOURCE_BYTES or time.monotonic() > until:
            raise ValueError("source too large or late")
        return raw
    finally:
        timer.cancel()
        client.close()


def _records(raw: bytes, spec: dict) -> list:
    if len(raw) > MAX_SOURCE_BYTES or hashlib.sha256(raw).hexdigest() != spec["sha256"]:
        raise ValueError("source size or SHA-256 mismatch")
    current = [json.loads(raw.decode("utf-8"), object_pairs_hook=learning._unique_fields)]
    for part in spec["items"]:
        if part == "*":
            if any(not isinstance(value, list) for value in current) or sum(map(len, current)) > MAX_RECORDS:
                raise ValueError("bad source array")
            current = [item for value in current for item in value]
        else:
            if any(not isinstance(value, dict) or part not in value for value in current):
                raise ValueError("bad source path")
            current = [value[part] for value in current]
    if not current or len(current) > MAX_RECORDS:
        raise ValueError("missing source records")
    return current


def _materialize(lesson: dict, spec: dict, records: list) -> dict:
    ref = lesson["remote"]
    row = records[ref["index"]]
    fields = spec["fields"]
    if not isinstance(row, dict) or row.get(fields["title"]) != ref.get("title", lesson["title"]):
        raise ValueError("source title does not match")
    body = row.get(fields["body"])
    if isinstance(body, list):
        if (not body or len(body) > learning.MAX_BODY_CHARS
                or not all(isinstance(line, str) for line in body)
                or sum(map(len, body)) + len(body) - 1 > learning.MAX_BODY_CHARS):
            raise ValueError("source body exceeds lesson limits")
        body = "\n".join(body)
    if not learning._text(body, learning.MAX_BODY_CHARS, multiline=True):
        raise ValueError("invalid source body")
    for correction in ref.get("corrections", ()):
        original = correction["from"]
        if body.count(original) != 1:
            raise ValueError("correction does not match exactly once")
        body = body.replace(original, correction["to"], 1)
        if len(body) > learning.MAX_BODY_CHARS:
            raise ValueError("correction exceeds lesson limits")
    result = {key: value for key, value in lesson.items() if key != "remote"}
    result["body"] = body
    subtitle = row.get(fields.get("subtitle", ""))
    if "subtitle" not in result and isinstance(subtitle, str) and subtitle.strip():
        result["subtitle"] = subtitle
    attribution = {"title": f"{spec['credit']} ({spec['license']})",
                   "url": "https://github.com/" + spec["repo"] + "/tree/" + spec["commit"]}
    result["sources"] = lesson.get("sources", []) + [attribution]
    return result


def materialize(doc: dict, lessons: list, eligible) -> bytes:
    """Fetch each referenced source once and join by pinned position, with the source title as a check."""
    until = time.monotonic() + DEADLINE
    specs = {spec["id"]: spec for spec in doc["learningSources"]}
    datasets, output = {}, []
    remaining = doc["data"].get("maxBytes", learning.DEFAULT_BYTES) - len(learning._json({"schemaVersion": 1, "lessons": []}))
    for lesson in lessons:
        ref = lesson.get("remote")
        if ref is not None:
            key = ref["source"]
            spec = specs[key]
            if key not in datasets:
                if not eligible():
                    raise ValueError("source review no longer active")
                datasets[key] = _records(fetch(spec, until), spec)
            lesson = _materialize(lesson, spec, datasets[key])
        size = len(learning._json(lesson))
        remaining -= size + bool(output)
        if size > learning.MAX_LESSON_BYTES or remaining < 0:
            raise ValueError("materialized course exceeds size limits")
        output.append(lesson)
    return learning._json({"schemaVersion": 1, "lessons": output})
