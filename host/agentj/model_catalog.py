"""Fixed-HTTPS pure-data catalog; hash integrity, not a signature."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import threading
import stat
import time
import uuid
import urllib.error
import urllib.request

URL = "https://agentj.app/models/catalog-v1.json"
MAX_BYTES = 512 * 1024
REFRESH_SECONDS = 6 * 3600
CACHE_TTL = 7 * 86400
HARNESSES = frozenset(("claude", "codex", "opencode", "dsh", "kimi", "qwen", "gemini"))
EFFORTS = frozenset(("minimal", "low", "medium", "high", "xhigh"))
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,99}\Z")
_lock = threading.Lock()
_refresh_lock = threading.Lock()

def _pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("catalog duplicate key")
        out[key] = value
    return out

def _loads(raw):
    try:
        return json.loads(raw, object_pairs_hook=_pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("catalog number")))
    except (UnicodeError, RecursionError, TypeError) as exc:
        raise ValueError("catalog JSON") from exc

def _mapping(value, maximum=4096):
    if type(value) is not dict or len(value) > maximum:
        raise ValueError("catalog mapping")
    return value

def _id(value):
    if type(value) is not str or not _ID.fullmatch(value) or value in ("prototype", "constructor"):
        raise ValueError("catalog model id")

def validate(data):
    if (set(_mapping(data, 5)) != {"schema", "revision", "harnesses", "prices", "limits"}
            or data["schema"] != "agentj.models/v1"
            or type(data["revision"]) is not int or not 1 <= data["revision"] <= 9007199254740991):
        raise ValueError("catalog schema")
    for kind, rows in _mapping(data["harnesses"], len(HARNESSES)).items():
        if kind not in HARNESSES or type(rows) is not list or len(rows) > 512:
            raise ValueError("catalog harness")
        seen = set()
        defaults = 0
        for row in rows:
            keys = set(_mapping(row, 4))
            if not {"id", "name"} <= keys or not keys <= {"id", "name", "efforts", "default"}:
                raise ValueError("catalog model row")
            if "default" in row:
                if type(row["default"]) is not bool:
                    raise ValueError("catalog default")
                defaults += row["default"]
                if defaults > 1:
                    raise ValueError("catalog defaults")
            _id(row["id"])
            name, efforts = row["name"], row.get("efforts")
            if (row["id"] in seen or type(name) is not str or not name.strip() or len(name) > 120
                    or any(not c.isprintable() for c in name)):
                raise ValueError("catalog model name")
            seen.add(row["id"])
            if "efforts" in row:
                if (type(efforts) is not list or len(efforts) > len(EFFORTS)
                        or any(type(e) is not str or e not in EFFORTS for e in efforts)
                        or len(set(efforts)) != len(efforts)):
                    raise ValueError("catalog efforts")
    for mid, row in _mapping(data["prices"]).items():
        _id(mid)
        keys = set(_mapping(row, 4))
        if not {"in", "out", "cr"} <= keys or not keys <= {"in", "out", "cr", "cw"}:
            raise ValueError("catalog price keys")
        if any(row[k] == 0 for k in ("in", "out")):
            raise ValueError("catalog price")
        if any(type(v) not in (int, float) or not 0 <= v <= 10000 or not math.isfinite(v) for v in row.values()):
            raise ValueError("catalog price")
    for mid, row in _mapping(data["limits"]).items():
        _id(mid)
        keys = set(_mapping(row, 2))
        if not keys <= {"openai_input", "context"}:
            raise ValueError("catalog limit keys")
        if any(type(v) is not int or not 1 <= v <= 10000000 for v in row.values()):
            raise ValueError("catalog limit")
    return data

def decode(raw):
    if type(raw) is not bytes or len(raw) > MAX_BYTES:
        raise ValueError("catalog size")
    try:
        env = _loads(raw.decode("utf-8"))
    except UnicodeError as exc:
        raise ValueError("catalog UTF-8") from exc
    if set(_mapping(env, 2)) != {"sha256", "payload"}:
        raise ValueError("catalog envelope")
    text, digest = env["payload"], env["sha256"]
    if (type(text) is not str or type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("catalog digest")
    try:
        actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeError as exc:
        raise ValueError("catalog UTF-8") from exc
    if actual != digest:
        raise ValueError("catalog integrity")
    return validate(_loads(text))

def builtin():
    return validate(_loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8")))

_current = builtin()
_remote = False

def snapshot():
    with _lock:
        return copy.deepcopy(_current)

def cache_path(st):
    return st.root / "model-catalog-v1.json"

def _cache_dir(st):
    fd = os.open(st.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    if os.fstat(fd).st_uid != os.getuid():
        os.close(fd)
        raise OSError("catalog cache owner")
    return fd

def _read_cache(st):
    directory = _cache_dir(st)
    try:
        fd = os.open(cache_path(st).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            meta = os.fstat(fd)
            age = time.time() - meta.st_mtime
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                    or meta.st_size > MAX_BYTES or not 0 <= age <= CACHE_TTL):
                raise OSError("catalog cache metadata")
            with os.fdopen(fd, "rb", closefd=False) as src:
                return src.read(MAX_BYTES + 1)
        finally:
            os.close(fd)
    finally:
        os.close(directory)

def _write_cache(st, raw):
    directory = _cache_dir(st)
    name = ".catalog-" + uuid.uuid4().hex
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(fd, "wb") as dst:
            dst.write(raw)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(name, cache_path(st).name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass
        os.close(directory)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _download():
    if os.environ.get("AGENTJ_TEST") == "1":
        raise OSError("catalog test transport required")
    req = urllib.request.Request(URL, headers={"User-Agent": "agentj-models/1", "Accept": "application/json"})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=10) as response:
        return response.read(MAX_BYTES + 1)

def refresh(st):
    global _current, _remote
    with _refresh_lock:
        raw = None
        invalid = False
        online = False
        try:
            raw = _download()
            online = True
        except (OSError, TimeoutError, urllib.error.URLError, http.client.HTTPException):
            try:
                raw = _read_cache(st)
            except OSError:
                pass
        try:
            data = decode(raw) if raw is not None else builtin()
        except ValueError:
            invalid = True
            data = builtin()
        if invalid:
            try:
                cache_path(st).unlink(missing_ok=True)
            except OSError:
                pass
        elif online and raw is not None:
            try:
                _write_cache(st, raw)
            except OSError:
                pass
        with _lock:
            changed = data != _current
            _current = data
            _remote = raw is not None and not invalid
        return changed

def models(kind, native, *, blocked=(), allowed_providers=None, current=None):
    data = snapshot()
    hidden = set(blocked)
    hidden.update(r["id"] for r in native if r.get("hidden"))
    native_rows = {r["id"]: dict(r) for r in native if r["id"] not in hidden}
    out, additions, seen = [], [], set()
    for row in data["harnesses"].get(kind, []):
        mid = row["id"]
        if mid in hidden:
            continue
        original = native_rows.get(mid)
        if original is None and kind == "opencode" and ("/" not in mid or allowed_providers is not None
                                    and mid.split("/", 1)[0] not in allowed_providers):
            continue
        projected = dict(original) if original is not None else {k: copy.deepcopy(v) for k, v in row.items() if k != "default"}
        projected["name"] = row["name"]
        if row.get("default"):
            projected["catalog_default"] = True
        out.append(projected)
        if original is None:
            additions.append(projected)
        seen.add(mid)
    remainder = [row for mid, row in native_rows.items() if mid not in seen]
    out = out + remainder if _remote else remainder + out
    priority = ([r for r in out if r["id"] == current or current and r.get("resolved") == current]
                + [r for r in out if r.get("default") or r.get("catalog_default")] + additions + out)
    keep = set()
    for row in priority:
        if len(keep) == 40:
            break
        keep.add(row["id"])
    return [r for r in out if r["id"] in keep][:40]

async def update(host):
    st = getattr(host, "st", None)
    if st is None:
        return
    changed = await asyncio.to_thread(refresh, st)
    if changed:
        host.models_changed()

async def loop(host):
    while True:
        await update(host)
        await asyncio.sleep(REFRESH_SECONDS)
