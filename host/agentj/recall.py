"""`agentj recall` (F22 as a main-Agent skill, 0.15.2; PROTOCOL §15.4): the main Agent finds an earlier conversation by
keyword and date — 「接着昨天那件事」 without a conversation list on the phone (PRODUCT_SPEC §0.1 principle 2).

What is searched: the phone's pages (history.py) — the current conversation and the archives `/clear` left (≤ 10), the
user's words (`src.text`) and the Agent's replies. Read-only; results are excerpts (EXCERPT characters per side) passed
through privacy.redact, so a key pasted into an old message does not come back in clear.

Native harness sandboxes may deny Unix socket connections (Codex with network disabled). In that case a bounded
redacted export of the latest 50 excerpts is read from the current serve's explicit AGENTJ_RECALL_INDEX, under its
working root .agentj/recall/serve-*/index.json. History-off deletes it, shutdown removes it. A change of the history is
exported by a worker thread, never on serve's event loop: changes that arrive while one export runs share the next one. A
cleared or replaced history withdraws the export at once, and an export begun before that can no longer be published.
No state visibility or sandbox permissions are widened; older or unexcerpted text still needs the socket.

How the fenced Agent reaches it: the state directory is an empty tmpfs inside the fence (fence.py), so reading
`<state>/history` from the Agent's shell finds nothing. serve answers on `<state>/agentperm/recall.sock` — `agentperm/` is the
one folder bound back into the fence (like elevate.sock for `agentj sudo`); same-user peers only (SO_PEERCRED where the OS has
it; the socket is 0600 in a 0700 folder everywhere). serve also exports AGENTJ_RECALL_SOCK to the harness it starts, so a
custom state directory (AGENTJ_STATE_DIR is unset inside the fence) still works. Without serve (or unfenced on a computer
whose serve is down) the CLI reads the history files itself.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import contextlib
import datetime as dt
import heapq
import json
import os
import pathlib
import socket
import struct
import sys
import secrets
import stat
import hashlib
import re
import threading
import time

SOCK_NAME = "recall.sock"
ENV = "AGENTJ_RECALL_SOCK"
INDEX_ENV = "AGENTJ_RECALL_INDEX"
INDEX_MAX = 64 * 1024
EXCERPT = 300
LIMIT = 10
LIMIT_MAX = 50
Q_MAX = 200
REQ_MAX = 4096
STOP_WAIT = 5.0             # s: shutdown waits this long for an export that is giving up
CACHE_MAX = 1024            # redacted excerpts kept in memory (≤ EXCERPT characters each)


# ------------------------------------------------------------------ the search (pure over turns)
def _day(ts_ms) -> str:
    return dt.datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d") if isinstance(ts_ms, (int, float)) else ""


def _who(src: dict) -> str:
    k = src.get("k") if isinstance(src.get("k"), str) else "?"
    name = src.get("name") if isinstance(src.get("name"), str) else ""
    name = _redacted(name, 64)  # device labels are owner text too; redact before truncating a key prefix
    return (k + (":" + name if name else ""))[:80]


def _cut(s, n=EXCERPT) -> str:
    s = s if isinstance(s, str) else ""
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n] + "…"


_cache: "collections.OrderedDict[tuple, str]" = collections.OrderedDict()   # (SHA-256 of the text, cut) → its redacted cut
_cache_lock = threading.Lock()


def _redacted(s, n: int | None = None) -> str:
    """The WHOLE text redacted, then cut (`n` characters, or an excerpt) — a key across the cut is gone before the cut.
    The result is remembered; the text itself is not. Same text → same result: these rules read nothing but the text."""
    from .privacy import redact
    s = s if isinstance(s, str) else ""
    if not s:
        return ""
    key = (hashlib.sha256(s.encode("utf-8", "surrogatepass")).digest(), n)
    with _cache_lock:
        if (hit := _cache.get(key)) is not None:
            _cache.move_to_end(key)
            return hit
    out = redact(s)
    out = _cut(out) if n is None else out[:n]
    with _cache_lock:
        _cache[key] = out
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)
    return out


class Superseded(Exception):
    """The history was cleared, replaced or turned off while this export was being made."""


def _ts(t: dict):
    return t.get("ts") if isinstance(t.get("ts"), (int, float)) else 0


def _hit(t: dict, archived: bool) -> dict:
    src = t.get("src") if isinstance(t.get("src"), dict) else {}
    reply = t.get("reply") if isinstance(t.get("reply"), dict) else {}
    ts = _ts(t)
    return {"id": t["id"], "ts": int(ts), "time": dt.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M") if ts else "",
            "who": _who(src), "said": _redacted(src.get("text")), "reply": _redacted(reply.get("text")), "archived": archived}


def search(turns, query: str = "", days: float | None = None, date: str | None = None, limit: int = LIMIT,
           now: float | None = None) -> list[dict]:
    """turns: iterable of (turn, archived). Every word of the query (case-insensitive) must appear in the page (the user's
    words, the reply, the sender's name). Newest first. Excerpts are redacted — only those of the pages returned."""
    words = [w.casefold() for w in (query or "").split() if w][:20]
    now = time.time() if now is None else now
    since = now - days * 86400 if isinstance(days, (int, float)) and days > 0 else None
    limit = max(1, min(int(limit or LIMIT), LIMIT_MAX))
    best, seen = [], set()                        # best: a heap of the newest `limit` pages; ids are unique, so no ties
    for t, archived in turns:
        if not isinstance(t, dict) or type(t.get("id")) is not int or t["id"] in seen:
            continue
        ts = _ts(t)
        if since is not None and ts / 1000 < since:
            continue
        if date and _day(ts) != date:
            continue
        if words:
            src = t.get("src") if isinstance(t.get("src"), dict) else {}
            reply = t.get("reply") if isinstance(t.get("reply"), dict) else {}
            hay = " ".join(x for x in (src.get("text"), reply.get("text"), src.get("name")) if isinstance(x, str)).casefold()
            if not all(w in hay for w in words):
                continue
        seen.add(t["id"])
        row = (int(ts), t["id"], t, archived)
        if len(best) < limit:
            heapq.heappush(best, row)
        elif row[:2] > best[0][:2]:
            heapq.heapreplace(best, row)
    return [_hit(t, archived) for _, _, t, archived in sorted(best, key=lambda r: r[:2], reverse=True)]


def _read(path) -> list[dict]:
    from .history import History
    turns, _ = History._read(path)
    return list(turns.values())


def from_files(root: pathlib.Path, current: list[dict] | None = None):
    """(turn, archived) pairs: the current conversation (given, or current.jsonl) first, then the archives, newest first."""
    for t in current if current is not None else _read(root / "history" / "current.jsonl"):
        yield t, False
    for p in _archives(root):
        for t in _read(p):
            yield t, True


def _archives(root: pathlib.Path) -> list[pathlib.Path]:
    """Newest first."""
    with contextlib.suppress(OSError):
        return sorted((root / "history" / "archive").glob("*.jsonl"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return []


def check(req: dict) -> dict:
    """The request's fields, bounded; ValueError on anything else."""
    if not isinstance(req, dict) or req.get("t") != "recall":
        raise ValueError("shape")
    q = req.get("q") or ""
    days, date, limit = req.get("days"), req.get("date"), req.get("limit") or LIMIT
    if not isinstance(q, str) or len(q) > Q_MAX:
        raise ValueError("q")
    if days is not None and (not isinstance(days, (int, float)) or isinstance(days, bool) or not 0 < days <= 3650):
        raise ValueError("days")
    if date is not None:
        if not isinstance(date, str):
            raise ValueError("date")
        dt.date.fromisoformat(date)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 0 < limit <= LIMIT_MAX:
        raise ValueError("limit")
    return {"query": q, "days": days, "date": date, "limit": limit}


# ------------------------------------------------------------------ serve side
class Server:
    """Owned by serve.Host: `<state>/agentperm/recall.sock`, one JSON line in, one out."""

    def __init__(self, host):
        self.host = host
        self.server = None
        self.index_dir = None
        self.index_path = None
        self.work = None
        self._shown = None                 # (history, epoch) the export may show
        self._rev = 0                      # +1 = every export begun before is void
        self._lock = threading.Lock()      # _rev and the publishing rename; held for one rename / unlink only
        self._making = threading.Lock()    # one export at a time
        self._dirty = False
        self._closed = False               # shut down: nothing is exported any more
        self._task = None
        self._old: dict = {}               # archive file → {"sig", "ids": [(id, ts)], "hits": {id: hit}}

    @property
    def path(self) -> pathlib.Path:
        return self.host.st.perm_dir / SOCK_NAME

    async def start(self) -> None:
        st = self.host.st
        st.perm_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(st.perm_dir, 0o700)
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()
        old = os.umask(0o077)
        try:
            self.server = await asyncio.start_unix_server(self.on_client, path=str(self.path), limit=REQ_MAX)
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)
        self.start_index()
        os.environ[ENV] = str(self.path)      # the harness serve starts inherits it (fence: AGENTJ_STATE_DIR is unset)

    def start_index(self) -> None:
        """Native sandboxes may deny UDS even inside our fence. Expose bounded redacted data, never the state dir."""
        cfg = getattr(self.host, "agent_cfg", None)
        if not cfg:
            return
        from .main_identity import working_root
        try:
            self.work = working_root(cfg)
            dest = self.work / ".agentj" / "recall"
            fd = os.open(self.work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for part in (".agentj", "recall"):
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(part, 0o700, dir_fd=fd)
                    nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd); fd = nxt
                os.fchmod(fd, 0o700)
                # A new working root may not have inbox/handover's .agentj ignore yet. Keep every export out of git.
                try:
                    g = os.open(".gitignore", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    with os.fdopen(g, "wb") as f:
                        f.write(b"*\n")
                except FileExistsError:
                    g = os.open(".gitignore", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
                    with os.fdopen(g, "rb") as f:
                        if f.read(4) != b"*\n":
                            raise OSError("recall ignore differs")
                self.state_tag = hashlib.sha256(str(self.host.st.root.resolve()).encode()).hexdigest()[:16]
                self.clean_stale(fd)
                name = f"serve-{self.state_tag}-{os.getpid()}-{secrets.token_hex(8)}"
                os.mkdir(name, 0o700, dir_fd=fd)
                self.index_dir = dest / name
            finally:
                os.close(fd)
            self.index_path, self._closed = self.index_dir / "index.json", False
            os.environ[INDEX_ENV] = str(self.index_path)
            self.bind_history()
        except OSError:
            self.host.st.log("recall_index", result="unavailable")

    def clean_stale(self, dest) -> None:
        """Only dead-process exports of this state; never another live serve or arbitrary customer files."""
        fd = os.dup(dest)
        try:
            for name in os.listdir(fd):
                match = re.fullmatch(r"serve-" + self.state_tag + r"-(\d+)-[a-zA-Z0-9_]+", name)
                if not match:
                    continue
                try:
                    os.kill(int(match[1]), 0)
                except ProcessLookupError:
                    pass
                except (PermissionError, ValueError, OverflowError):
                    continue
                else:
                    continue
                try:
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        for leaf in ("index.json", "index.tmp"):
                            with contextlib.suppress(FileNotFoundError):
                                os.unlink(leaf, dir_fd=child)
                    finally:
                        os.close(child)
                    os.rmdir(name, dir_fd=fd)
                except OSError:
                    continue
        finally:
            os.close(fd)

    def bind_history(self) -> None:
        h = getattr(self.host, "hist", None)
        if h is not None:
            h.changed = self.refresh_index
        self.refresh_index()

    def refresh_index(self) -> None:
        """The history changed. On the event loop only the withdrawal of a cleared history happens here; the export itself
        is made by a worker thread. Without a loop (CLI, a worker thread) it is made at once."""
        if self.index_path is None or self._closed:
            return
        h = getattr(self.host, "hist", None)
        on = h is not None and h.on
        if not on or self._shown is None or self._shown[0] is not h or self._shown[1] != h.epoch:
            self._withdraw()
            self._shown = (h, h.epoch) if on else None
        if not on:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._make()
            return
        self._dirty = True
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._refresh(), name="recall_index")

    async def _refresh(self) -> None:
        while self._dirty:
            self._dirty = False
            await asyncio.to_thread(self._make)

    def _withdraw(self) -> None:
        """No export of what was there before: the file goes now, and one still being made is never published."""
        with self._lock:
            self._rev += 1
            try:
                self.remove_index()
            except OSError:
                self.host.st.log("recall_index", result="unavailable")

    def _make(self) -> None:
        with self._making:
            rev = self._rev
            h = getattr(self.host, "hist", None)
            if self._closed or self.index_path is None or h is None or not h.on:
                return
            try:
                epoch = h.epoch
                # At most 50 newest excerpts, both sides redacted; cards, attachments and full body never exported.
                hits = self._newest(list(h.turns.values()), rev)
                row = {"v": 1, "root": str(self.work), "epoch": epoch, "hits": hits}
                while len(json.dumps(row, ensure_ascii=False).encode()) > INDEX_MAX and hits:
                    hits.pop()
                self._publish(json.dumps(row, ensure_ascii=False).encode(), rev)
            except Superseded:
                return
            except Exception:  # noqa: BLE001 — an export that failed is withdrawn, never left out of date
                with self._lock:
                    if rev != self._rev:
                        return
                    with contextlib.suppress(OSError):
                        self.remove_index()
                self.host.st.log("recall_index", result="unavailable")

    def _newest(self, current: list[dict], rev: int) -> list[dict]:
        """search(self.turns(), limit=LIMIT_MAX), word for word, without reading an unchanged archive again: an archive file
        is written once, so its ids and times are remembered, with the excerpts the last export showed from it."""
        from .history import History
        files, old = {}, {}
        for p in _archives(self.host.st.root):
            self._current(rev)
            try:
                st = p.stat()
            except OSError:
                continue
            sig, known = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns), self._old.get(p.name)
            if known is None or known["sig"] != sig:
                known = {"sig": sig, "ids": [(t["id"], _ts(t)) for t in _read(p)], "hits": {}}
            files[p], old[p.name] = known, known
        self._old = old
        rows, seen = [], set()
        for t in current:
            if t["id"] not in seen:
                seen.add(t["id"])
                rows.append((int(_ts(t)), t["id"], t, None))
        for p, known in files.items():
            for tid, ts in known["ids"]:
                if tid not in seen:
                    seen.add(tid)
                    rows.append((int(ts), tid, None, p))
        rows = heapq.nlargest(LIMIT_MAX, rows, key=lambda r: r[:2])
        for p, known in files.items():
            want = {r[1] for r in rows if r[3] is p}
            known["hits"] = {i: x for i, x in known["hits"].items() if i in want}
            if missing := want - known["hits"].keys():
                turns, _ = History._read(p)
                for i in missing & turns.keys():
                    self._current(rev)
                    known["hits"][i] = _hit(turns[i], True)
        out = []
        for _, tid, t, p in rows:
            self._current(rev)
            hit = _hit(t, False) if p is None else files[p]["hits"].get(tid)
            if hit is not None:
                out.append(hit)
        return out

    def _current(self, rev: int) -> None:
        if rev != self._rev:
            raise Superseded

    def _publish(self, data: bytes, rev: int) -> None:
        fd = os.open(self.work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in self.index_dir.relative_to(self.work).parts:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd); fd = nxt
            tmp = "index.tmp"
            filefd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(filefd, "wb") as f:
                    f.write(data)
                with self._lock:
                    self._current(rev)
                    os.replace(tmp, "index.json", src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=fd)
        finally:
            os.close(fd)

    def remove_index(self, remove_dir=False) -> None:
        # Even failure cleanup must not traverse a directory swapped to a symlink by a same-user agent.
        parent = os.open(self.work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in (".agentj", "recall"):
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent); parent = nxt
            child = os.open(self.index_dir.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            try:
                for leaf in ("index.json", "index.tmp"):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(leaf, dir_fd=child)
            finally:
                os.close(child)
            if remove_dir:
                os.rmdir(self.index_dir.name, dir_fd=parent)
        finally:
            os.close(parent)

    async def stop(self) -> None:
        h = getattr(self.host, "hist", None)
        if h is not None and h.changed == self.refresh_index:
            h.changed = None
        self._dirty, self._closed = False, True
        if self.index_path is not None:
            self._withdraw()               # an export still being made is void from here on
        task, self._task = self._task, None
        if task is not None and not task.done() and task.get_loop() is asyncio.get_running_loop():
            await asyncio.wait({task}, timeout=STOP_WAIT)     # it gives up at the next page; its scratch file is gone then
        if self.index_path is not None:
            with contextlib.suppress(OSError):
                self.remove_index(remove_dir=True)
            if os.environ.get(INDEX_ENV) == str(self.index_path):
                os.environ.pop(INDEX_ENV, None)
        if self.server:
            self.server.close()
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()
            if os.environ.get(ENV) == str(self.path):
                os.environ.pop(ENV, None)

    def turns(self):
        h = getattr(self.host, "hist", None)
        cur = list(getattr(h, "turns", {}).values()) if h is not None else None   # memory: also when history is off
        return from_files(self.host.st.root, cur)

    async def on_client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            sock = w.get_extra_info("socket")
            if sock is not None and hasattr(socket, "SO_PEERCRED"):
                _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid():
                    return
            elif sock is not None and sys.platform == "darwin":
                from .core.process_evidence import peer_uid
                if peer_uid(sock) not in (None, os.getuid()):      # #0302: macOS LOCAL_PEERCRED
                    return
            try:
                req = check(json.loads(await asyncio.wait_for(r.readline(), 10)))
                hits = await asyncio.to_thread(lambda: search(self.turns(), **req))
                res = {"ok": True, "hits": hits}
                self.host.st.log("recall", result="ok", status=str(len(hits)))
            except (ValueError, asyncio.TimeoutError, asyncio.LimitOverrunError):
                res = {"ok": False, "why": "shape"}
                self.host.st.log("recall", result="refused")
            w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
            await w.drain()
        except (OSError, ConnectionError):
            pass
        finally:
            with contextlib.suppress(Exception):
                w.close()


# ------------------------------------------------------------------ CLI side (runs as the Agent, fenced or not)
def sock_paths() -> list[str]:
    out = []
    if os.environ.get(ENV):
        out.append(os.environ[ENV])
    with contextlib.suppress(Exception):
        from .state import State
        out.append(str(State().perm_dir / SOCK_NAME))
    return list(dict.fromkeys(out))


def ask(req: dict, timeout: float = 30) -> dict | None:
    """serve's answer, or None when no serve is listening."""
    for path in sock_paths():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            try:
                s.connect(path)
                s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                return json.loads(buf.split(b"\n", 1)[0])
            except (OSError, ValueError):
                continue
    return None


def from_index(args: dict) -> dict | None:
    """Only the explicit current serve's export, within this working root; never discover another root's history."""
    raw = os.environ.get(INDEX_ENV)
    if not raw or not pathlib.Path(raw).is_absolute():
        return None
    path = pathlib.Path(raw)
    if path.name != "index.json" or not path.parent.name.startswith("serve-") or path.parent.parent.name != "recall" or path.parent.parent.parent.name != ".agentj":
        return None
    root = path.parent.parent.parent.parent
    cwd = pathlib.Path.cwd().resolve()
    if cwd != root and root not in cwd.parents:
        return None
    fd = None
    try:
        # Open each component relative to its no-follow directory fd: no symlink swaps between checks and reads.
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in path.relative_to(root).parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = nxt
        filefd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(filefd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > INDEX_MAX:
                return None
            row = json.loads(f.read(INDEX_MAX + 1))
        if row.get("v") != 1 or row.get("root") != str(root) or not isinstance(row.get("hits"), list) or len(row["hits"]) > LIMIT_MAX:
            return None
        pairs = (({"id": h["id"], "ts": h["ts"], "src": {"k": h["who"], "text": h["said"]},
                   "reply": {"text": h["reply"]}}, h["archived"]) for h in row["hits"])
        return {"ok": True, "hits": search(pairs, **args), "bounded": True}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    finally:
        if fd is not None:
            os.close(fd)


def add_parser(sub) -> None:
    rc = sub.add_parser("recall", help="找以前聊过的事：关键词 + 日期（主 Agent 用）/ find an earlier conversation by keyword and date",
                        description="Searches the phone's pages on the Agent J host (current conversation + the archives /clear "
                                    "kept): every word must match. Read-only; excerpts are redacted. Works inside the fence "
                                    "through serve.")
    rc.add_argument("query", nargs="*", help="关键词（全部匹配）/ keywords (all must match); empty = the newest pages")
    rc.add_argument("--days", type=float, help="只看最近 N 天 / only the last N days")
    rc.add_argument("--date", help="只看这一天 YYYY-MM-DD / only this day")
    rc.add_argument("--limit", type=int, default=LIMIT, help=f"最多几条（≤ {LIMIT_MAX}）/ at most N hits")
    rc.add_argument("--json", action="store_true")
    rc.set_defaults(fn=cmd_recall)


def cmd_recall(a) -> None:
    req = {"t": "recall", "q": " ".join(a.query)[:Q_MAX], "days": a.days, "date": a.date,
           "limit": max(1, min(a.limit or LIMIT, LIMIT_MAX))}
    try:
        args = check(req)
    except ValueError as e:
        sys.exit(f"参数不对 / bad argument: {e}")
    res = ask(req)
    via = "serve"
    if res is None:
        res = from_index(args)
        via = "index"
    if res is None:                       # no serve: the files (unfenced; inside the fence the state dir is empty)
        from .state import State
        via = "files"
        root = State().root
        res = {"ok": True, "hits": search(from_files(root), **args)} if (root / "history").is_dir() else \
            {"ok": False, "why": "unavailable"}
    if a.json:
        print(json.dumps({**res, "via": via}, ensure_ascii=False, indent=1))
        sys.exit(0 if res.get("ok") else 1)
    if not res.get("ok"):
        sys.exit("找不到聊天记录：Agent J（serve）没有在运行，或这台Agent J 主机上还没有记录 / no history reachable: serve is not "
                 "running or nothing is kept yet")
    hits = res.get("hits") or []
    if not hits:
        print("没有找到 / nothing found")
        return
    for h in hits:
        print(f"#{h['id']}  {h['time']}  {h['who']}{'  (archived)' if h.get('archived') else ''}")
        if h.get("said"):
            print(f"  > {h['said']}")
        if h.get("reply"):
            print(f"  < {h['reply']}")
