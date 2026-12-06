"""Support outbox (0311 always-send, chairman 12-05): every message to the official Agent J support desk is written here
first, sent at once and retried by serve until the desk confirms it. No caller, session or mode judgement happens before
sending; the only step is credential redaction (support.prepare), which replaces and never refuses. The destination is
the existing pinned support endpoint (support.channel_for → cloud.api_url / the install session base)."""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pathlib
import re
import secrets
import stat
import time

BACKOFF = (15, 30, 60, 120, 300)
TICK = 15
PER_TICK = 20               # entries tried per flush: a flooded folder cannot flood the desk
MAX_FILE = 64 * 1024
MAX_ENTRIES = 200
_ID = re.compile(r"q_[A-Za-z0-9_-]{16}")
_NONCE = re.compile(r"fault_[A-Za-z0-9_-]{22}")


def folder(st) -> pathlib.Path:
    if st is not None and hasattr(st, "root") and st.exists():
        return st.root / "support" / "outbox"
    return pathlib.Path(os.environ.get("AGENTJ_SUPPORT_OUTBOX") or os.path.expanduser("~/.agentj-install/support-outbox"))


def _dir(path) -> None:
    """The outbox folder is a real 0700 directory; a symlink in its place is refused (OSError)."""
    d = path.parent
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    for p in (d, d.parent):
        if stat.S_ISLNK(os.lstat(p).st_mode):
            raise OSError("support outbox is a symlink")
    os.chmod(d, 0o700)


def _save(path, entry) -> None:
    from . import diskq
    _dir(path)
    diskq.write(path, json.dumps(entry, ensure_ascii=False).encode(), flags=getattr(os, "O_NOFOLLOW", 0))


def _read(path, discard=False) -> dict | None:
    """A regular file of at most MAX_FILE bytes, opened without following links or blocking on a FIFO. With discard, a
    file that can never be an entry (link, FIFO, oversize, not our JSON) is removed so it cannot hold a read slot."""
    import errno
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        if discard and exc.errno == errno.ELOOP:
            drop(path)
        return None
    e = None
    try:
        info = os.fstat(fd)
        if stat.S_ISREG(info.st_mode) and info.st_size <= MAX_FILE:
            e = json.loads(os.read(fd, MAX_FILE + 1).decode("utf-8", "replace"))
    except ValueError:
        pass
    except OSError:
        return None
    finally:
        os.close(fd)
    if isinstance(e, dict) and _ID.fullmatch(str(e.get("id"))) and path.name == e["id"] + ".json":
        return e
    if discard:
        drop(path)
    return None


def valid(entry) -> bool:
    """Whatever wrote the file (the outbox itself, or an agent with the same rights), only these shapes are sent."""
    from . import support
    body, attach, thread = entry.get("body"), entry.get("attach"), entry.get("thread")
    return (entry.get("kind") in support.KINDS
            and isinstance(body, str) and bool(body.strip()) and len(body) <= support.MAX_TEXT
            and (attach is None or isinstance(attach, str) and len(attach) <= support.MAX_ATTACH)
            and (thread is None or isinstance(thread, str) and bool(support._THREAD.fullmatch(thread)))
            and entry.get("lang") in (None, "zh", "en")
            and isinstance(entry.get("nonce"), str) and bool(_NONCE.fullmatch(entry["nonce"])))


def put(st, kind, draft, *, thread=None, lang=None, hits=0) -> pathlib.Path:
    """Durable first: the redacted message is on disk before the first attempt. `fault_` nonces let a lost answer be
    recovered from the desk's receipt (support.Channel.fault_receipt) instead of sending twice."""
    qid = "q_" + secrets.token_urlsafe(12)[:16]
    entry = {"v": 1, "id": qid, "at": int(time.time()), "kind": kind, "body": draft["body"], "attach": draft.get("attach"),
             "lang": lang, "thread": thread, "nonce": "fault_" + secrets.token_urlsafe(16)[:22], "hits": hits,
             "tries": 0, "next": int(time.time()) + 60, "scrub": 0}   # the caller tries first
    path = folder(st) / (qid + ".json")
    _save(path, entry)
    return path


def entries(st) -> list[dict]:
    out = []
    with contextlib.suppress(OSError):
        d = folder(st)
        if stat.S_ISLNK(os.lstat(d).st_mode):
            return out
        for p in sorted(d.glob("q_*.json"))[:MAX_ENTRIES]:     # a flooded folder costs a bounded read per tick
            e = _read(p, discard=True)
            if e is not None:
                out.append(e)
    out.sort(key=lambda e: e.get("at", 0) if isinstance(e.get("at"), int) else 0)
    return out


@contextlib.contextmanager
def _claim(path):
    """One sender per entry (serve's loop, the CLI's first attempt); a held entry is skipped, never sent twice."""
    try:   # a separate lock file: _save replaces the entry's inode
        fd = os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError:
        yield False
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


_TOKEN = re.compile(r"[A-Za-z0-9+/=_\-.]{20,}")
_ASSIGN = re.compile(r"(?i)((?:key|secret|token|pass\w*|pwd|pw|auth\w*|credential\w*)[\"']?\s*[:=]\s*)[^\s\"'<>]+")
_URL_PASS = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s/:@]+:)[^\s/@]+@", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
_DIGITS = re.compile(r"\+?\d[\d \-]{6,}\d")
_WORD = re.compile(r"[^\s]+")


def scrub(text: str, level: int) -> str:
    """Stronger replacement after the desk's own scan refused a message (secret_detected): level 1 masks every long
    token, assignment value, URL password, e-mail and phone-like number; level 2 keeps only short plain words; level 3
    sends only the placeholder (the desk still learns that a report arrived)."""
    if level >= 3:
        return "<redacted>"
    if level >= 1:
        text = _URL_PASS.sub(r"\1<redacted>@", text)
        text = _ASSIGN.sub(r"\1<redacted>", text)
        text = _EMAIL.sub("<email>", text)
        text = _DIGITS.sub("<number>", text)
        text = _TOKEN.sub("<redacted>", text)
    if level >= 2:
        text = _WORD.sub(lambda m: m.group(0) if len(m.group(0)) <= 16 and not re.search(r"\d", m.group(0))
                         or m.group(0).startswith("<") else "<x>", text)
    return text


def fields(draft, ch, thread=None, lang=None, nonce=None) -> dict:
    from . import support
    f = {"kind": draft["kind"], "body": draft["body"]} if "kind" in draft else {"body": draft["body"]}
    for k, v in (("attach", draft.get("attach")), ("lang", lang), ("thread", thread)):
        if v:
            f[k] = v
    if ch.signed:
        f["nonce"] = nonce or secrets.token_urlsafe(16)[:22]
        if thread in support._install_threads() and support._install_id():
            f["link"] = support._install_id()
    return f


def _fields(entry, ch) -> dict:
    return fields(entry, ch, entry.get("thread"), entry.get("lang"), entry["nonce"])


def attempt(st, path, entry, ch=None) -> dict | None:
    """One delivery try. → {"thread", "seq"} once the desk holds the message; None = kept for a later retry."""
    from . import cloud, support
    if not valid(entry):
        _log(st, "support_outbox_dropped", reason="invalid_entry")
        drop(path)
        return None
    entry["tries"] = (entry.get("tries") if isinstance(entry.get("tries"), int) else 0) + 1
    entry["next"] = int(time.time()) + BACKOFF[min(entry["tries"] - 1, len(BACKOFF) - 1)]
    try:
        # redaction again on the exact text that leaves: the file may have been written by something other than put()
        draft, _ = support.prepare(entry["body"], entry.get("attach") or None, strict=False)
        ch = ch or support.channel_for(st)
        status, obj = ch.send(_fields({**entry, "body": draft["body"].strip() and draft["body"] or "<redacted>",
                                       "attach": draft.get("attach")}, ch))
    except (cloud.CloudError, support.SupportError, OSError, ValueError) as e:
        entry["error"] = type(e).__name__
        _save(path, entry)
        return None
    obj = obj if isinstance(obj, dict) else {}
    tid, err = obj.get("thread"), obj.get("error")
    if 200 <= status < 300 and isinstance(tid, str) and support._THREAD.fullmatch(tid):
        return _done(st, path, entry, tid, obj.get("seq") if isinstance(obj.get("seq"), int) else 0)
    if status == 409 and err == "replay" and ch.signed:      # an earlier try reached the desk; its answer was lost
        receipt = getattr(ch, "fault_receipt", None)
        got = (receipt and receipt(entry["nonce"])) or {"thread": None, "seq": 0}   # the nonce is stored: delivered
        return _done(st, path, entry, got["thread"], got["seq"])
    if err in ("thread_closed", "no_such_thread") and entry.get("thread"):
        entry["thread"], entry["next"] = None, 0               # ask again as a new thread
    elif err == "secret_detected" and entry.get("scrub", 0) < 3:
        entry["scrub"] = entry.get("scrub", 0) + 1
        for k in ("body", "attach"):
            if entry.get(k):
                entry[k] = scrub(entry[k], entry["scrub"])
        entry["next"] = 0
    elif err == "rate_limited" and isinstance(obj.get("retry_after"), int):
        entry["next"] = int(time.time()) + min(max(obj["retry_after"], 1), 3600)
    elif status in (400, 413, 422) and entry.get("scrub", 0) < 3:   # a form the desk refuses: send the placeholder
        entry["scrub"], entry["body"], entry["attach"], entry["next"] = 3, "<redacted>", None, 0
    elif status in (400, 413, 422):          # even the placeholder is refused: it can never be delivered
        _log(st, "support_outbox_dropped", reason=f"http_{status}")
        drop(path)
        return None
    entry["error"] = str(err or f"http_{status}")[:40]
    _save(path, entry)
    return None


def _done(st, path, entry, tid, seq) -> dict:
    from . import support
    if tid:
        support.remember(st if st is not None and hasattr(st, "root") and st.exists() else None, tid, entry["kind"], seq)
    drop(path)
    _log(st, "support_outbox_delivered", kind=entry["kind"], tries=entry.get("tries", 1), thread=tid)
    return {"thread": tid, "seq": seq}


def _log(st, event, **kw) -> None:
    if st is not None and hasattr(st, "log"):
        with contextlib.suppress(Exception):
            st.log(event, **kw)


def drop(path) -> None:
    for p in (path, path.with_suffix(".lock")):
        with contextlib.suppress(OSError):
            p.unlink()


def send_now(st, path, ch=None) -> dict | None:
    with _claim(path) as mine:
        if not mine:
            return None
        entry = _read(path)
        return attempt(st, path, entry, ch) if entry is not None else None


def flush(st, *, force=False) -> int:
    """Retry every due entry; → how many reached the desk. Serve calls this every TICK seconds."""
    sent, tried, now = 0, 0, time.time()
    for e in entries(st):
        nxt = e.get("next", 0)
        if not force and isinstance(nxt, (int, float)) and now < nxt <= now + 86400:   # a far-future "next" is due
            continue
        if tried >= PER_TICK:
            break
        tried += 1
        path = folder(st) / (e["id"] + ".json")
        try:                     # one bad entry never stops the ones after it
            with _claim(path) as mine:
                cur = _read(path) if mine else None
                if cur is not None:
                    sent += attempt(st, path, cur) is not None
        except Exception as exc:  # noqa: BLE001
            _log(st, "support_outbox_failed", reason=type(exc).__name__)
    return sent


async def loop(host) -> None:
    import asyncio
    while True:
        await asyncio.sleep(TICK)
        try:
            await asyncio.to_thread(flush, host.st)
            await asyncio.to_thread(flush, None)     # what an install-phase `agentj feedback send` queued
        except Exception as exc:  # noqa: BLE001 — the outbox never stops the host
            host.st.log("support_outbox_failed", reason=type(exc).__name__)
