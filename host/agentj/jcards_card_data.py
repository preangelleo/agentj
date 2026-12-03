"""0.30.88 `agentj card data get|set` — read or replace one owner card's data file through the host.

Inside the Agent fence the host's state folder is an empty mount (Linux) or denied (macOS), and a direct write into
`agentperm/` counts as changing Agent J itself, so the old instruction "write the data file atomically yourself" could not
work there (ticket st_o_kcUT8op97g5fU2RcN56g). The fenced command asks serve on the Agent-facing elevate.sock; outside the
fence it runs here. Both end in the same functions below, which:

- touch only `<state>/agentperm/cards-data/<id>/<data.file>` of an installed owner card whose template is `notes` or
  `checklist` and whose data is a file (official cards keep their own commands: note · todo · cal; learning, fitness and
  server cards are refused) — never another path, so no permission is added to the fence;
- check the new bytes against the template (UTF-8, ≤ maxBytes; checklist: the JSON shape the card reads, ≤ 200 items,
  non-empty text ≤ 300 chars, unique ids) before anything is written;
- write atomically: an O_EXCL temp file in the card's data folder (opened level by level without following links), fsync,
  then rename over the old name, under the same lock the phone's notebook edits use; with `--revision` (the sha256 that
  `get` printed) a change made in between is refused instead of overwritten.

Security review 0388 (F1–F5): the file read back must be a regular file with one link owned by this user (a hard link planted
in the fence's agentperm view could otherwise hand serve's view of a hidden state file to the Agent — macOS allows link());
the lock is taken without blocking (a lock held by the Agent answers `busy`, never parks serve's worker threads); deeply nested
JSON is `bad_json`; a plaza card the owner has not approved is refused; `get` refuses text that privacy.redact would mask, so
a credential the owner typed into a card never reaches the model. A narrow, logged exception to #428 (serve writes only this
one file of a card, which the fence can already write).
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import stat
import sys
import time
import uuid

from . import jcards as cards

OPS = ("get", "set")
TEMPLATES = ("notes", "checklist")
LOCK_WAIT = 3.0                          # seconds serve waits for the data lock before answering busy
REVISION_RE = re.compile(r"[0-9a-f]{64}")
ITEM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")
OWN_COMMAND = {"notes": "agentj card note", "todo": "agentj card todo", "calendar": "agentj card cal",
               "obsidian": "agentj card obsidian", "files": "agentj card files"}
WHY = {
    "not_found": ("没有这张卡（agentj card list）", "no such card (agentj card list)"),
    "official": ("官方卡片用它自己的命令", "official cards have their own command"),
    "unsupported": ("只有 notes / checklist 模板、数据是文件的自建卡片可以这样读写", "only your own notes / checklist cards with a data file"),
    "too_large": ("超过这张卡的 maxBytes", "larger than the card's maxBytes"),
    "bad_utf8": ("不是 UTF-8 文本", "not UTF-8 text"),
    "bad_text": ("文本里有 NUL 字符", "the text contains a NUL character"),
    "bad_json": ("不是合法 JSON", "not valid JSON"),
    "bad_shape": ("checklist 要是条目数组或 {\"items\": [...]}", "a checklist is an array of items or {\"items\": [...]}"),
    "too_many": ("条目超过 200 条", "more than 200 items"),
    "bad_item": ("有一条格式不对（text 非空且 ≤ 300 字，id 为 1–32 位字母数字 _ -，done 只能是 true/false）",
                 "an item is malformed (non-empty text ≤ 300 chars, id 1–32 of A-Z a-z 0-9 _ -, done true/false)"),
    "dup_id": ("条目 id 重复", "two items share an id"),
    "bad_revision": ("--revision 要是 get 打印的 64 位 sha256", "--revision must be the 64-hex sha256 that get printed"),
    "conflict": ("数据在 get 之后被改过，重新 get 再改", "the data changed since get; get it again"),
    "refused": ("数据目录或文件不是普通文件（有链接）", "the data folder or file is not a plain file (a link)"),
    "unreadable": ("读不了数据文件", "the data file cannot be read"),
    "no_serve": ("隔离里要经 serve 读写，serve 没有回答（agentj status）", "inside the fence this goes through serve, which did not answer"),
    "busy": ("serve 没有回答，稍后再试", "serve did not answer; try again"),
    "bad_op": ("只有 get / set", "only get / set"),
    "review": ("广场卡片要主人先在手机设置里看过并打开", "a plaza card must first be approved by the owner on the phone"),
    "secret_like": ("数据里有像密钥的内容，不交给 Agent；请主人在手机上改", "the data holds something credential-like; the owner edits it on the phone"),
    "off": ("这张卡没打开，或没开 itemToggle", "the card is off or has no itemToggle"),
    "bad_item": ("没有这一条，或它的 id 不唯一", "no such item, or its id is not unique"),
}


def revision(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _fail(cid, why: str, **more) -> dict:
    return {"ok": False, "id": cid if isinstance(cid, str) else None, "why": why, **more}


def _card(root, cid) -> tuple[dict | None, str | None]:
    if not isinstance(cid, str) or not cards.ID_RE.fullmatch(cid):
        return None, "not_found"
    c = cards.find(root, cid)
    if not c:
        return None, "not_found"
    if c["official"]:
        return c, "official"
    d = c["doc"]
    from . import jcards_pkg
    plaza = jcards_pkg.sources(root)
    if cid in plaza and not jcards_pkg.approved(root, cid, d, plaza):
        return c, "review"
    if d["template"] not in TEMPLATES or "file" not in d["data"] or "get" in d["data"]:
        return c, "unsupported"
    f = d["data"]["file"]
    if not isinstance(f, str) or not cards.FILE_RE.fullmatch(f) or cards.DENY_RE.search(f):
        return c, "refused"
    return c, None


def _read_own(root, c: dict) -> tuple[bytes | None, str | None, bool]:
    """Like jcards._read, but the file must also have exactly one link and belong to this user (F1)."""
    most = _limit(c)
    try:
        with cards._dirfd(root, ("cards-data", c["id"])) as d:
            fd = os.open(c["doc"]["data"]["file"], os.O_RDONLY | cards._NOFOLLOW | getattr(os, "O_NONBLOCK", 0), dir_fd=d)
            with os.fdopen(fd, "rb") as fh:
                st = os.fstat(fh.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
                    return None, "refused", False
                raw = fh.read(most + 1)
    except FileNotFoundError:
        return None, "empty", False
    except OSError as e:
        return None, ("refused" if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK) else "unreadable"), False
    return raw[:most], None, len(raw) > most


def _limit(c: dict) -> int:
    return int(c["doc"]["data"].get("maxBytes", cards.DATA_DEFAULT))


def check(template: str, raw: bytes, most: int) -> dict | None:
    """The bytes a card of this template may hold → None, or {why, at?}. Stricter than the reader (which skips odd rows)."""
    if len(raw) > most:
        return {"why": "too_large", "max": most}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {"why": "bad_utf8"}
    if "\x00" in text:
        return {"why": "bad_text"}
    if template == "notes":
        return None
    try:
        doc = json.loads(text) if text.strip() else None
    except (json.JSONDecodeError, RecursionError):
        return {"why": "bad_json"}
    rows = doc.get("items") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        return {"why": "bad_shape"}
    if len(rows) > cards.ITEMS_MAX:
        return {"why": "too_many", "max": cards.ITEMS_MAX}
    seen = set()
    for i, r in enumerate(rows):
        if isinstance(r, str):
            r = {"text": r}
        if not isinstance(r, dict):
            return {"why": "bad_item", "at": i}
        t = r.get("text")
        if not isinstance(t, str) or not t.strip() or len(t) > cards.ITEM_TEXT_MAX:
            return {"why": "bad_item", "at": i}
        if "done" in r and type(r["done"]) is not bool:
            return {"why": "bad_item", "at": i}
        if "id" in r:
            if not isinstance(r["id"], str) or not ITEM_ID_RE.fullmatch(r["id"]):
                return {"why": "bad_item", "at": i}
            if r["id"] in seen:
                return {"why": "dup_id", "at": i}
            seen.add(r["id"])
    return None


def get(root, cid) -> dict:
    c, why = _card(root, cid)
    if why:
        return _fail(cid, why, **({"use": OWN_COMMAND[cid]} if why == "official" and cid in OWN_COMMAND else {}))
    raw, problem, cut = _read_own(root, c)
    if problem not in (None, "empty"):
        return _fail(cid, problem)
    if cut:
        return _fail(cid, "too_large", max=_limit(c))
    raw = raw or b""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _fail(cid, "bad_utf8")
    from . import privacy
    if privacy.redact(text, owner=True) != text:
        return _fail(cid, "secret_like")
    return {"ok": True, "id": cid, "template": c["doc"]["template"], "file": c["doc"]["data"]["file"],
            "maxBytes": _limit(c), "revision": revision(raw), "bytes": len(raw), "text": text,
            **({"empty": True} if problem == "empty" else {})}


def set_data(root, cid, text, rev=None) -> dict:
    c, why = _card(root, cid)
    if why:
        return _fail(cid, why, **({"use": OWN_COMMAND[cid]} if why == "official" and cid in OWN_COMMAND else {}))
    if rev is not None and (not isinstance(rev, str) or not REVISION_RE.fullmatch(rev)):
        return _fail(cid, "bad_revision")
    if not isinstance(text, str):
        return _fail(cid, "bad_utf8")
    try:
        body = text.encode("utf-8")
    except UnicodeEncodeError:
        return _fail(cid, "bad_utf8")
    bad = check(c["doc"]["template"], body, _limit(c))
    if bad:
        return _fail(cid, **bad)
    lock = ".notes-write.lock" if c["doc"]["template"] == "notes" else ".data-write.lock"   # notes: the phone's lock too
    name = c["doc"]["data"]["file"]
    try:
        with cards._dirfd(root, ("cards-data", cid), create=True) as d:
            lockfd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NONBLOCK | cards._NOFOLLOW, 0o600, dir_fd=d)
            try:
                if not stat.S_ISREG(os.fstat(lockfd).st_mode):
                    return _fail(cid, "refused")
                import fcntl
                until = time.monotonic() + LOCK_WAIT
                while True:
                    try:
                        fcntl.flock(lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= until:
                            return _fail(cid, "busy")
                        time.sleep(0.05)
                cur, problem, cut = _read_own(root, c)
                if problem not in (None, "empty"):
                    return _fail(cid, problem)
                if rev is not None and (cut or revision(cur or b"") != rev):
                    return _fail(cid, "conflict")
                tmp = f".{name}.{uuid.uuid4().hex}.tmp"
                try:
                    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | cards._NOFOLLOW, 0o600, dir_fd=d)
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(body)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, name, src_dir_fd=d, dst_dir_fd=d)
                    with contextlib.suppress(OSError):
                        os.fsync(d)
                finally:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(tmp, dir_fd=d)
            finally:
                os.close(lockfd)
    except OSError as e:
        return _fail(cid, "refused" if e.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK) else "unreadable")
    return {"ok": True, "id": cid, "template": c["doc"]["template"], "file": name, "revision": revision(body), "bytes": len(body)}


def toggle(root, cid, item, done, rev, lang: str = "zh") -> dict:
    """0.30.88 jcard_item: the paired owner ticks one row (`item` = the id shown) through set_data; no Agent turn."""
    c, why = _card(root, cid)
    if why:
        return _fail(cid, why)
    if c["doc"]["template"] != "checklist" or c["doc"].get("itemToggle") is not True or not c["on"]:
        return _fail(cid, "off")
    if not isinstance(item, str) or not ITEM_ID_RE.fullmatch(item) or type(done) is not bool:
        return _fail(cid, "bad_item")
    if not isinstance(rev, str) or not REVISION_RE.fullmatch(rev):
        return _fail(cid, "bad_revision")
    raw, problem, cut = _read_own(root, c)
    if problem or cut:
        return _fail(cid, "too_large" if cut else problem)
    if revision(raw) != rev:
        return _fail(cid, "conflict")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return _fail(cid, "bad_json")
    rows = doc.get("items") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        return _fail(cid, "bad_shape")
    at = cards.item_index(rows).get(item, [])
    if len(at) != 1:
        return _fail(cid, "bad_item")
    i = at[0]
    rows[i] = {"text": rows[i], "done": done} if isinstance(rows[i], str) else {**rows[i], "done": done}
    text = json.dumps(doc, ensure_ascii=False, indent=2 if b"\n" in raw.strip() else None) + ("\n" if raw.endswith(b"\n") else "")
    r = set_data(root, cid, text, rev)
    if not r.get("ok"):
        return r
    # the row's buttons from the bytes just written (security review L1)
    shown, _bad = cards._items(text.encode("utf-8"))
    rows = [{**it, "id": sid} for it, sid in zip(shown, cards._safe_ids([it["id"] for it in shown]))]
    row = next((x for x in rows if x["id"] == item), None)
    acts = [cards._act(c, a, lang if lang in ("zh", "en") else "zh", root, row) for a in c["doc"].get("itemActions", [])] if row else None
    return {"ok": True, "id": cid, "item": item, "done": done, "revision": r["revision"], **({"acts": acts} if row else {})}


def serve_request(root, req: dict) -> dict:
    """elevate.sock `{"t": "jcard_data", "op": "get"|"set", "id", "text"?, "revision"?}` — the fenced command's way in.
    Every field is checked again here; the answer never names a host path."""
    op, cid = req.get("op"), req.get("id")
    if op == "get":
        return get(root, cid)
    if op == "set":
        return set_data(root, cid, req.get("text"), req.get("revision"))
    return _fail(cid, "bad_op")


def _ask(root, req: dict) -> dict:
    from . import elevate, fence
    from .names import elevate_sock
    from .state import State
    if not fence.inside():
        return serve_request(root, req)
    st = State(root)
    res = elevate.client_request(st, {"t": "jcard_data", **req}, timeout=30, path=elevate_sock(st))
    if res.get("result") == "unavailable":
        return _fail(req.get("id"), "no_serve")
    if not isinstance(res, dict) or "ok" not in res:
        return _fail(req.get("id"), "busy")
    return res


def add_parser(ps) -> None:
    x = ps.add_parser("data", help="经主机读写自建卡片的数据文件（隔离里也能用）/ read or replace your card's data file through the host")
    x.add_argument("op", choices=["get", "set"], help="get 打印数据 · set 校验后原子替换 / get prints it · set checks, then replaces it atomically")
    x.add_argument("id", help="卡片 id（agentj card list）/ a card id")
    x.add_argument("--file", metavar="PATH", help="set：新内容所在文件，- 为标准输入 / set: the new content, - for stdin")
    x.add_argument("--revision", metavar="SHA256", help="set：get 打印的 revision，期间被改过就拒绝 / set: the revision get printed")
    x.add_argument("--json", action="store_true", help="机器可读输出 / machine-readable output")


def _say(r: dict) -> str:
    zh, en = WHY.get(r.get("why"), (r.get("why") or "?", r.get("why") or "?"))
    extra = ""
    if r.get("use"):
        extra = f"：{r['use']}"
    elif "at" in r:
        extra = f"（第 {r['at'] + 1} 条 / item {r['at'] + 1}）"
    return f"✗ {r.get('why')}：{zh} / {en}{extra}"


def command(a, root) -> int:
    js = getattr(a, "json", False)
    if a.op == "get":
        r = _ask(root, {"op": "get", "id": a.id})
        if js:
            print(json.dumps(r, ensure_ascii=False))
        elif r.get("ok"):
            sys.stdout.write(r["text"])
            print(f"revision {r['revision']}", file=sys.stderr)
        else:
            print(_say(r), file=sys.stderr)
        return 0 if r.get("ok") else 1
    if not a.file:
        print("✗ set 要 --file <路径>（- 为标准输入）/ set needs --file <path> (- for stdin)", file=sys.stderr)
        return 2
    try:
        if a.file == "-":
            raw = sys.stdin.buffer.read(cards.DATA_MAX + 1)
        else:
            with open(os.path.expanduser(a.file), "rb") as fh:
                raw = fh.read(cards.DATA_MAX + 1)
    except OSError as e:
        print(f"✗ {a.file}: {e.strerror}", file=sys.stderr)
        return 2
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        r = _fail(a.id, "bad_utf8")
    else:
        r = _fail(a.id, "too_large", max=cards.DATA_MAX) if len(raw) > cards.DATA_MAX else \
            _ask(root, {"op": "set", "id": a.id, "text": text, **({"revision": a.revision} if a.revision else {})})
    if js:
        print(json.dumps(r, ensure_ascii=False))
    elif r.get("ok"):
        print(f"✓ {a.id} 数据已更新（{r['bytes']} 字节），刷新卡片可见 / data replaced; refresh the card\nrevision {r['revision']}")
    else:
        print(_say(r), file=sys.stderr)
    return 0 if r.get("ok") else 1
