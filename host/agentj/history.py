"""Persistent chat history (PROTOCOL §10.5, PROMPT-33; relay `bridge/history.py`): every page the phone shows is one turn
{source, reply}, kept on the Agent J host so a host restart loses nothing and a phone can page back.

Store (`config.json` `history`, default on): `<state>/history/current.jsonl` (dir 0700, file 0600) — one JSON line per change
of a turn, appended (the last line of an id wins), rewritten atomically to the newest KEEP turns once it passes COMPACT_AT
lines — and `<state>/history/meta.json` {epoch, next_id, undo}. `history off` = the newest MEM_KEEP turns in memory only
(epoch = the serve start time, so a phone never mixes two runs).

A turn: {"id", "ts" (ms), "src": Src, "reply": {"text", "part"?: [k, N], "pre"?}, "end": open|done|stopped|failed, "card"?, "login"? (0269: {agent, why}),
"media"?, "media_skip"? (F21, PROTOCOL §13: files the finished reply shows — media.py), "use"? (P204, §29: the turn's
spend & speed — usage.py)}.
Src = {"k": phone|host|agent|sys|task|cmd|telegram|auto|friend_report|support, "dev"?, "name"?, "text", "quote"?, "att"?, "local"?, "via"? (agent only, P132: loop|task)}. The reply of a turn = every
finished reply text of that Agent turn joined by a blank line — results only, never tool calls; a reply over PART_MAX UTF-16
units continues on the next page (`part`), nothing is truncated.

Reset (`/clear`): current.jsonl → `archive/<epoch>-<UTC stamp>.jsonl` (newest ARCHIVE_KEEP kept), epoch + 1, ids keep growing;
undo (「撤销清空」) moves that archive back as current with epoch + 1 again (what was said after the clear is archived in turn,
never lost). Text on disk is the customer's own, next to where the harness keeps its own transcript (Invariant 23); it
leaves the Agent J host only inside §3 transport messages.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import errno
import itertools
import json
import os
import threading
import time

from . import diskq, wire

KEEP = 500
COMPACT_AT = 600
MEM_KEEP = 100
ARCHIVE_KEEP = 10
PART_MAX = 200_000          # UTF-16 units of one page's reply
PAGE_MAX = 50
PAGE_BYTES = 2 * 1024 * 1024
FILE_MAX = 32 * 1024 * 1024  # current.jsonl is compacted once it passes this many bytes (P33-C06), as well as COMPACT_AT lines
KEEP_BYTES = 16 * 1024 * 1024  # what compaction (and memory) keeps: the newest turns up to KEEP and up to this many JSON bytes
SRC_KINDS = ("phone", "host", "agent", "sys", "task", "cmd", "telegram", "auto", "friend_report", "support")   # #541 support: untrusted external advice
ENDS = ("open", "done", "stopped", "failed")
SEP = "\n\n"


def enabled(st) -> bool:
    try:
        return st.config().get("history", "on") != "off"
    except (OSError, ValueError):
        return True


def set_enabled(st, on: bool) -> None:
    with st.config_lock():
        cfg = st.config()
        cfg["history"] = "on" if on else "off"
        st.write_private(st.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())


def _units(s: str) -> int:
    return wire.units(s)


def _cut_units(s: str, n: int) -> int:
    """Index in s where the first n UTF-16 units end (never inside a pair)."""
    u = 0
    for i, ch in enumerate(s):
        u += 2 if ord(ch) > 0xFFFF else 1
        if u > n:
            return i
    return len(s)


_TOGETHER = ("line", "meta", "sync")


class History:
    def __init__(self, st, on: bool | None = None):
        self.st = st
        self.changed = None  # optional local recall snapshot observer; never changes persisted history
        self.on = enabled(st) if on is None else on
        self.dir = st.root / "history"
        self.turns: dict[int, dict] = {}     # current epoch, oldest first
        self.epoch = 0
        self.next_id = 1
        self.undo: str | None = None         # the archive 「撤销清空」 would restore
        self.lines = 0
        self.parts: dict[int, list[int]] = {}   # first part id → every part id (memory only; for N)
        self.size: dict[int, int] = {}       # id → bytes of its newest JSON line (memory bound, P33-C06)
        self.mem = 0                         # sum(self.size.values())
        self.fbytes = 0                      # bytes in current.jsonl
        self._lk = threading.Lock()
        self._ops: list[tuple] = []          # not on the disk yet, in order (see _put)
        self._failing = False
        self._linked = False                 # current.jsonl's directory entry is known to be on the disk
        self._kept: tuple | None = None      # (epoch, undo) of the newest meta.json
        self._landed: tuple | None = None    # … of the one on the disk
        self._mlk = threading.Lock()         # meta.json has two lanes
        self._lane = f"history:{self.dir}"
        if not diskq.on_loop():              # an earlier store of this process may still be writing (on the loop: await durable())
            diskq.later(self._lane, lambda: None)
        if self.on:
            self._load()
        else:
            self.epoch = int(time.time())

    def _notify(self) -> None:
        if self.changed:
            try:
                self.changed()
            except Exception:
                self.st.log("history_observer_fail")

    # ------------------------------------------------------------ disk
    @property
    def cur_path(self):
        return self.dir / "current.jsonl"

    @property
    def meta_path(self):
        return self.dir / "meta.json"

    @property
    def arch_dir(self):
        return self.dir / "archive"

    def _mkdir(self, d) -> None:
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d, 0o700)

    def _load(self) -> None:
        try:
            m = json.loads(self.meta_path.read_text())
            if isinstance(m, dict):
                self.epoch = int(m.get("epoch") or 0)
                self.next_id = max(1, int(m.get("next_id") or 1))
                self.undo = m.get("undo") if isinstance(m.get("undo"), str) else None
                self._kept = self._landed = (self.epoch, self.undo)
        except (OSError, ValueError, TypeError):
            pass
        self.turns, self.lines = self._read(self.cur_path)
        self._resize()
        try:
            self.fbytes = self.cur_path.stat().st_size
        except OSError:
            self.fbytes = 0
        if self.turns:
            self.next_id = max(self.next_id, max(self.turns) + 1)
        if self.lines > COMPACT_AT or self.fbytes > FILE_MAX or self.mem > KEEP_BYTES:
            self._compact()

    @staticmethod
    def _read(path) -> tuple[dict, int]:
        try:
            with open(path, encoding="utf-8") as f:
                return History._turns(f)
        except (OSError, UnicodeDecodeError):
            return {}, 0

    @staticmethod
    def _turns(lines) -> tuple[dict, int]:
        turns, n = {}, 0
        for line in lines:
            n += 1
            try:
                t = json.loads(line)
            except ValueError:
                continue
            if isinstance(t, dict) and type(t.get("id")) is int and isinstance(t.get("src"), dict) \
                    and isinstance(t.get("reply"), dict):
                turns.pop(t["id"], None)
                turns[t["id"]] = t
        return dict(sorted(turns.items())), n

    # vr-cloud-send-fast-1224: memory is the truth and every change is one op, written in order on this store's own disk lane
    # (diskq.later) — never on serve's loop. An op leaves the queue once it is on the disk: a failed one is tried again, in
    # order, with the next change.
    def _put(self, *ops) -> bool:
        """Queue ops and start writing → False when a write is known to have failed (a busy disk is not a failure)."""
        with self._lk:
            self._ops.extend(ops)
        try:
            diskq.later(self._lane, self._drain)
        except OSError:
            pass                                     # logged by _drain
        return not self._failing

    def _drain(self) -> None:
        while True:
            with self._lk:
                if not self._ops:
                    self._failing = False
                    return
                batch = [self._ops[0]]
                if batch[0][0] in _TOGETHER:          # what waited together is one append and one fsync
                    batch = list(itertools.takewhile(lambda op: op[0] in _TOGETHER, self._ops))
            try:
                self._write(batch)
            except BaseException as e:
                with self._lk:
                    self._failing = True
                    waiting = [op for op in self._ops if op[0] == "sync"]
                    self._ops = [op for op in self._ops if op[0] != "sync"]
                for op in waiting:
                    op[1].set_exception(e)
                self.st.log("history_write_fail")
                raise
            done = {id(op) for op in batch}
            with self._lk:
                self._ops = [op for op in self._ops if id(op) not in done]

    def _write(self, batch: list) -> None:
        kind, *arg = batch[0]
        if kind == "cur":
            self._linked = False
            self._mkdir(self.dir)
            self.st.write_private(self.cur_path, arg[0])
        elif kind == "archive":
            self._mkdir(self.arch_dir)
            self.st.write_private(self.arch_dir / arg[0], arg[1])
            olds = sorted(self.arch_dir.glob("*.jsonl"), key=lambda p: (p.stat().st_mtime, p.name))
            for p in olds[:-ARCHIVE_KEEP]:
                if p.name != arg[0]:
                    with contextlib.suppress(OSError):
                        p.unlink()
        elif kind == "unlink":
            for p in arg[0]:
                with contextlib.suppress(OSError):
                    p.unlink()
        else:
            self._mkdir(self.dir)
            meta = next((op for op in reversed(batch) if op[0] == "meta"), None)
            if meta is not None:
                with self._mlk:
                    # pages may have been added since it was queued: the newest next_id, unless a newer reset is on its way
                    self.st.write_private(self.meta_path, self._meta_text(meta[2]) if meta[2] == self._kept else meta[1])
                    self._landed = meta[2]
            lines = [op[1] for op in batch if op[0] == "line"]
            waiting = [op[1] for op in batch if op[0] == "sync"]
            if lines:
                try:
                    size = self.cur_path.stat().st_size
                except FileNotFoundError:
                    size, self._linked = 0, False
                try:
                    self.st.append_private(self.cur_path, "\n".join(lines))
                except OSError:
                    with contextlib.suppress(OSError):
                        os.truncate(self.cur_path, size)     # the lines come again: no torn one before them
                    raise
                with self._lk:                       # they are in the file: a failed fsync below never appends them twice
                    done = {id(op) for op in batch if op[0] != "sync"}
                    self._ops = [op for op in self._ops if id(op) not in done]
            if waiting:
                if not diskq.on_disk(self.cur_path, folder=not self._linked):
                    raise OSError(errno.EIO, "fsync")
                self._linked = True                  # the name needs it once per file, not once per message
                for fut in waiting:
                    fut.set_result(True)

    async def durable(self) -> bool:
        """Every change made so far is on the disk (True), or could not be put there. Memory-only history: at once."""
        if not self.on:
            return True
        fut: concurrent.futures.Future = concurrent.futures.Future()
        fut.set_running_or_notify_cancel()          # a waiter that goes away never cancels it
        with self._lk:
            self._ops.append(("sync", fut))
        diskq.later(self._lane, self._drain, wait=False)
        try:
            return await asyncio.wrap_future(fut)
        except Exception:  # noqa: BLE001 — logged by _drain
            return False

    def discard(self, tid: int) -> None:
        """A page nobody was told about (its message could not be recorded) goes, from the disk too."""
        if self.turns.pop(tid, None) is None:
            return
        self.mem -= self.size.pop(tid, 0)
        if self.on:
            self._compact()

    def _meta(self, undo) -> tuple:
        return "meta", self._meta_text((self.epoch, undo)), (self.epoch, undo)

    def _meta_text(self, kept: tuple) -> bytes:
        return json.dumps({"epoch": kept[0], "next_id": self.next_id, "undo": kept[1]}).encode()

    def _save_meta(self, moved: bool = False) -> None:
        """`moved`: only next_id did. It goes to the disk on a lane of its own, so a new page never waits for a second file."""
        if not self.on:
            return
        now = (self.epoch, self.undo)
        if not moved or self._kept != now:
            self._kept = now
            self._put(self._meta(self.undo))
            return

        def write():
            with self._mlk:
                if self._kept == now == self._landed:        # else a newer whole one is there, or on its way
                    self.st.write_private(self.meta_path, self._meta_text(now))
        try:
            diskq.later(self._lane + ":meta", write)
        except OSError:
            self.st.log("history_write_fail")

    def _resize(self) -> None:
        self.size = {i: len(json.dumps(t, ensure_ascii=False).encode()) + 1 for i, t in self.turns.items()}
        self.mem = sum(self.size.values())

    def _set_size(self, tid: int, n: int) -> None:
        self.mem += n - self.size.get(tid, 0)
        self.size[tid] = n

    def _trim(self, keep: int) -> None:
        """Oldest turns go until ≤ keep turns and ≤ KEEP_BYTES of JSON (the newest one always stays)."""
        while self.turns and (len(self.turns) > keep or (self.mem > KEEP_BYTES and len(self.turns) > 1)):
            tid = next(iter(self.turns))
            self.turns.pop(tid)
            self.mem -= self.size.pop(tid, 0)

    def _append(self, t: dict) -> None:
        line = json.dumps(t, ensure_ascii=False)
        n = len(line.encode()) + 1
        if t["id"] in self.turns:
            self._set_size(t["id"], n)
        self.last_write_ok = not self.on  # memory-only history is committed in memory
        if not self.on:
            self._trim(MEM_KEEP)
            return
        self.last_write_ok = self._put(("line", line))
        self.lines += 1
        self.fbytes += n
        # P33-C06: every change appends the whole turn, so a long reply streamed in many pieces grows the file fast —
        # compact on bytes as well as lines; the file stays ≤ FILE_MAX (+ one line), memory ≤ the file
        if self.lines > COMPACT_AT or self.fbytes > FILE_MAX:
            self._compact()

    def _compact(self) -> None:
        self._trim(KEEP)
        data = "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in self.turns.values()).encode()
        with self._lk:                               # the whole file: what waited for it is in it (bounds the queue too)
            waiting = [op for op in self._ops if op[0] == "sync"]
            self._ops = [op for op in self._ops if op[0] not in ("line", "cur", "sync")]
        self._put(("cur", data), *waiting)
        self.lines = len(self.turns)
        self.fbytes = len(data)

    # ------------------------------------------------------------ turns
    def add(self, src: dict, reply: str = "", end: str = "open", card: dict | None = None, ts: int | None = None,
            form: dict | None = None, login: dict | None = None) -> dict:
        t = {"id": self.next_id, "ts": int(ts if ts is not None else time.time() * 1000), "src": src,
             "reply": {"text": reply}, "end": end}
        from .silent import is_silent
        if is_silent(reply):
            t["silent"] = True
        if card:
            t["card"] = card
        if form:
            t["form"] = form
        if login:
            t["login"] = login
        self.next_id += 1
        self.turns[t["id"]] = t
        self._save_meta(moved=True)
        self._append(t)
        self._notify()
        return t

    def get(self, tid) -> dict | None:
        return self.turns.get(tid) if type(tid) is int else None

    def update(self, tid: int, *, append: str | None = None, end: str | None = None, card: dict | None = None,
               text: str | None = None, media: tuple | None = None, pre: str | None = None,
               att_asr: dict | None = None, login: dict | None = None, use: dict | None = None,
               form: dict | None = None, cards: list | None = None) -> list[dict]:
        """Change one turn; returns every turn that changed (an append past PART_MAX adds a continuation page and renumbers
        the parts), the last one being where the next append goes. [] when the id is gone. text = replace the reply (a
        command's interim line → its result). pre (P351) = the process notes a silent turn folds away ("" drops them)."""
        t = self.turns.get(tid)
        if t is None:
            return []
        changed = [t]
        first = t
        next_id = self.next_id
        from .silent import is_silent
        final = text if text is not None else append
        silent_final = is_silent(final) if final is not None else None
        old_ids = next((list(ids) for ids in self.parts.values() if tid in ids), [tid])
        if text is not None and silent_final and _units(text) > PART_MAX:
            t["reply"]["silent_raw"] = text  # local original survives the text= replacement cap
        elif text is not None:
            t["reply"].pop("silent_raw", None)
        if att_asr:
            att = t["src"].get("att") if isinstance(t.get("src"), dict) else None
            for i, a in att_asr.items():
                if isinstance(att, list) and type(i) is int and 0 <= i < len(att) and isinstance(att[i], dict):
                    att[i]["asr"] = a
        if text is not None:
            t["reply"]["text"] = text[:_cut_units(text, PART_MAX)]
        if pre is not None:
            if pre:
                t["reply"]["pre"] = pre[:_cut_units(pre, PART_MAX)]
            else:
                t["reply"].pop("pre", None)
        if append:
            cur = t["reply"]["text"]
            joined = cur + SEP + append if cur else append
            while _units(joined) > PART_MAX:
                cut = _cut_units(joined, PART_MAX)
                t["reply"]["text"] = joined[:cut]
                joined = joined[cut:]
                head = next((h for h, ids in self.parts.items() if tid in ids), tid)
                ids = self.parts.setdefault(head, [tid])
                nt = {"id": self.next_id, "ts": int(time.time() * 1000), "src": dict(t["src"]), "reply": {"text": ""},
                      "end": t["end"]}
                self.next_id += 1
                self.turns[nt["id"]] = nt
                ids.append(nt["id"])
                for k, i in enumerate(ids, 1):
                    self.turns[i]["reply"]["part"] = [k, len(ids)]
                changed = [self.turns[i] for i in ids]
                t, tid = nt, nt["id"]
            t["reply"]["text"] = joined
        if silent_final is not None:
            affected = {x["id"]: x for x in [*(self.turns[i] for i in old_ids), *changed]}
            for x in affected.values():
                if silent_final:
                    x["silent"] = True
                else:
                    x.pop("silent", None)
            changed = list(affected.values())
        if end in ENDS:
            for x in changed:
                x["end"] = end
        if card is not None:
            t["card"] = card
        if use is not None:
            t["use"] = use
        if form is not None:
            first["form"] = form
            if first not in changed:
                changed.insert(0, first)
        if cards is not None:                  # vr-cloud-form-submit-1224: what was submitted from this reply's forms (reply_cards.record)
            t["cards"] = cards
        if login is not None:                  # 0269-login: {agent, why} — the page draws 「重新登录」 under this reply
            t["login"] = login
        if media is not None:                  # F21 (§13): (media, media_skip) of a finished page — set as a whole
            for k, v in zip(("media", "media_skip"), media):
                if v:
                    t[k] = v
                else:
                    t.pop(k, None)
        if self.next_id != next_id:
            self._save_meta(moved=True)        # (it used to be rewritten — tmp, rename, fsync — for every streamed chunk)
        for x in changed:
            self._append(x)
        self._notify()
        return changed

    def meta(self) -> dict:
        ids = list(self.turns)
        return {"epoch": self.epoch, "first": ids[0] if ids else 0, "last": ids[-1] if ids else 0, "count": len(ids)}

    def page(self, before=None, after=None, limit: int = PAGE_MAX) -> tuple[list[dict], bool]:
        """Oldest first. after: the turns just newer than that id (catch-up); before: the turns just older; neither: the
        newest. Fewer than `limit` when PAGE_BYTES would be passed; `more` = there is more in that direction."""
        limit = max(1, min(int(limit), PAGE_MAX))
        ts = list(self.turns.values())
        if type(after) is int:
            pool = [t for t in ts if t["id"] > after]
            out, more = pool[:limit], len(pool) > limit
            size = 0
            for i, t in enumerate(out):
                size += len(wire.dumps(t))
                if size > PAGE_BYTES and i:
                    out, more = out[:i], True
                    break
            return out, more
        pool = [t for t in ts if t["id"] < before] if type(before) is int else ts
        out, more = pool[-limit:], len(pool) > limit
        size = 0
        for i in range(len(out) - 1, -1, -1):
            size += len(wire.dumps(out[i]))
            if size > PAGE_BYTES and i < len(out) - 1:
                out, more = out[i + 1:], True
                break
        return out, more

    # ------------------------------------------------------------ reset (/clear) and undo
    def _new_epoch(self) -> None:
        """Work the owner queued in the conversation that ends here ends with it, also when no serve is running and when
        history is off (then no epoch on disk would tell the next serve; vr-cloud-telegram-owner-1222)."""
        self.epoch += 1
        with contextlib.suppress(OSError):
            (self.st.root / "busy" / "orders.json").unlink(missing_ok=True)

    def _archive(self, why: str) -> str | None:
        if not self.turns:
            return None
        if not self.on:
            return "memory"
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        name = f"{self.epoch}-{stamp}.jsonl"
        n = 1
        while (self.arch_dir / name).exists():
            n += 1
            name = f"{self.epoch}-{stamp}-{n}.jsonl"
        data = "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in self.turns.values()).encode()
        op = ("archive", name, data)
        if not self._put(op):                        # known to have failed: nothing changes, the caller says so
            with self._lk:
                self._ops = [x for x in self._ops if x is not op]
            raise OSError(errno.EIO, "archive")
        return name

    def _archived(self, name: str) -> dict:
        with self._lk:                               # not on the disk yet: from what waits to be written
            data = next((op[2] for op in self._ops if op[0] == "archive" and op[1] == name), None)
        return self._read(self.arch_dir / name)[0] if data is None else self._turns(data.decode().splitlines())[0]

    def reset(self, why: str = "clear") -> str | None:
        """A new conversation: archive what is there, start from zero (epoch + 1, ids keep growing). Returns the archive name
        (None: nothing to archive — then nothing changes). The archive stays restorable by undo_reset."""
        try:
            name = self._archive(why)
        except OSError:
            self.st.log("history_archive_fail")
            return None
        if name is None:
            return None
        self._mem_undo = dict(self.turns) if not self.on else None
        self.turns, self.parts, self.lines, self.size, self.mem, self.fbytes = {}, {}, 0, {}, 0, 0
        self._new_epoch()
        self.undo = name
        if self.on:
            self._compact()                          # empty now
        self._save_meta()
        self._notify()
        return name

    def undo_reset(self) -> bool:
        """「撤销清空」: the archive the last reset made becomes current again (what was said since is archived), epoch + 1."""
        name, self.undo = self.undo, None
        if not name:
            return False
        if not self.on:
            back = getattr(self, "_mem_undo", None) or {}
            self.turns, self.parts = dict(back), {}
            self._resize()
            self._new_epoch()
            self._notify()
            return True
        turns = self._archived(name)
        if not turns:
            self._save_meta()
            return False
        with contextlib.suppress(OSError):
            self._archive("undo")
        self.turns, self.parts = turns, {}
        self._resize()
        self.next_id = max(self.next_id, max(turns) + 1)
        self._new_epoch()
        self._compact()                              # current first: a crash in between leaves the archive, never neither
        self._put(("unlink", [self.arch_dir / name]))
        self._save_meta()
        self._notify()
        return True

    def on_disk(self) -> tuple[int, int]:
        """(files, bytes) of history on the Agent J host — current.jsonl + every archive — whether history is on or off now
        (`history off` stops writing; it does not delete what is there, P33-C07)."""
        n = b = 0
        for p in [self.cur_path, *(self.arch_dir.glob("*.jsonl") if self.arch_dir.is_dir() else [])]:
            with contextlib.suppress(OSError):
                s = p.stat()
                if s.st_size:
                    n, b = n + 1, b + s.st_size
        return n, b

    def purge(self) -> int:
        """`agentj history clear --all` (P33-C07): delete current.jsonl and every archive — not undoable; the pages in memory
        go too and the epoch moves on (a phone starts from an empty history). Returns how many files were deleted."""
        gone = []

        def delete():
            for p in [self.cur_path, *(self.arch_dir.glob("*.jsonl") if self.arch_dir.is_dir() else [])]:
                with contextlib.suppress(OSError):
                    p.unlink()
                    gone.append(p)
        with self._lk:                               # nothing that waited is written after this
            waiting, self._ops = self._ops, []
        for op in waiting:
            if op[0] == "sync":
                op[1].set_result(False)
        n = None if diskq.later(self._lane, delete).done() else self.on_disk()[0]
        n = len(gone) if n is None else n            # a busy disk: they go in a moment; how many are there now
        self.turns, self.parts, self.lines, self.size, self.mem, self.fbytes = {}, {}, 0, {}, 0, 0
        self._mem_undo = None
        self.undo = None
        self._new_epoch()
        if self.dir.is_dir():                      # meta (epoch / next id / undo) even when history is off now
            self._kept = (self.epoch, None)
            self._put(self._meta(None))
        self._notify()
        return n

    def archives(self) -> list[str]:
        if not self.on or not self.arch_dir.is_dir():
            return []
        return [p.name for p in sorted(self.arch_dir.glob("*.jsonl"), key=lambda p: (p.stat().st_mtime, p.name))]
