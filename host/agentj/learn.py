"""`/learn` — turn what worked in this conversation into a skill the host installs at once (P204, 0.21; ADR-P204,
PROTOCOL §30).

The owner sends `/learn [a note]` on the phone. The host hands the Agent a menu-command message (never starting with "/",
so the harness does not run a native command) that explains the existing command-skill conventions. The Agent:

1. `agentj learn draft [--note …]` → the host makes a staging folder `<Agent dir>/.agentj/learn-staging/<id>/` and writes
   `context.md` there (the owner's note + the latest pages of this conversation, as the phone shows them — the Agent's
   fence cannot read the history itself). Writes into the staging folder need no card: nothing reads them until step 3.
2. In an independent sub-task (Claude Code: a sub-agent; others: a separate step), the reusable practice is written as a
   skill into `<staging>/skill/` — a document skill (SKILL.md only) or a command skill (SKILL.md + a script), by the
   rules of `agentj-commands`.
3. `agentj learn propose <id> --name <skill>` → the host checks the files (name, size, text only, no credential, SKILL.md
   front matter), compares them with what is installed at `<skills root>/<name>/` and writes exactly the bytes it checked,
   with no approval card: the owner's /learn is the instruction. It never deletes an installed file, first copies the files
   it overwrites to `<state>/learn-backups/`, leaves one host.log
   line, and the staging folder goes. Stop everything, a request that is no longer the owner's live one, an expired draft
   or files that change meanwhile write nothing.
4. Optional 「投稿到广场」: after it is installed, the existing plaza publish flow (`agentj plaza publish`, two privacy layers,
   its own preview + digest the owner confirms). /learn never publishes anything by itself.

One /learn at a time. Nothing here leaves the computer.
"""
from __future__ import annotations

import asyncio
import contextlib
import difflib
import hashlib
import json
import os
import pathlib
import re
import secrets
import shutil
import stat
import sys
import time

LEARN_RELEASED = False                 # 0342: skill distillation (learn_draft / learn_propose) awaits the owner decision.
TOOL = "agentj learn"                  # the request's name in approvals.log
STAGING = (".agentj", "learn-staging")
BACKUPS = "learn-backups"              # in the state directory
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
ID = re.compile(r"[a-z0-9]{12}")
MAX_FILES = 12
MAX_FILE = 64 * 1024
MAX_TOTAL = 256 * 1024
# Characters that can make the visible diff lie (bidi overrides / isolates, zero-width, BOM, C0 controls but \t \n \r, DEL)
HIDDEN = re.compile("[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u061c\u180e\u200b-\u200f\u202a-\u202e"
                    "\u2060-\u2064\u2066-\u2069\ufeff\ufff9-\ufffb]")
DRAFT_TTL = 1800
CONTEXT_PAGES = 30
CONTEXT_TEXT = 2000
EXEC_SUFFIX = (".sh", ".py", ".mjs", ".js", ".rb", ".pl")
RESERVED = {"learn", "goal", "customize", "clear", "compact", "model", "context", "cost", "usage", "status", "help", "stop",
            "update", "switch-harness", "pending"}


class LearnError(Exception):
    def __init__(self, why: str, detail: str = ""):
        super().__init__(detail or why)
        self.why, self.detail = why, detail

    def out(self) -> dict:
        return {"result": "refused", "why": self.why, "detail": self.detail}


def harness_name(kind: str | None) -> str | None:
    return {"claude": "claude_code", "codex": "codex", "opencode": "opencode"}.get(kind or "")


def skills_root(kind: str | None) -> pathlib.Path:
    from .market import skills_root as root
    h = harness_name(kind)
    if not h:
        raise LearnError("no_agent", "no Agent is configured")
    return root(h)


def agent_words(arg: str, lang: str = "zh") -> str:
    """What the Agent receives for the owner's `/learn [note]` (never starting with "/")."""
    note = " ".join((arg or "").split())[:500]
    if lang == "en":
        return ("〔menu command /learn〕The owner wants the reusable practice of this conversation turned into a skill. Use the existing command-skill conventions: `agentj learn draft`, distil it in an independent sub-task into the staging folder, "
                "then `agentj learn propose` — the host checks the files and installs the skill at once, with no approval card."
                + (f"\nThe owner's note: {note}" if note else ""))
    return ("〔菜单命令 /learn〕主人想把这次对话里可复用的做法沉淀成一个技能。按已有命令技能规范处理：先 `agentj learn draft`，"
            "在独立子任务里把技能写进暂存目录，再 `agentj learn propose`——主机检查文件后直接装好，不弹批准卡。"
            + (f"\n主人附加的话：{note}" if note else ""))


# ------------------------------------------------------------------ files
def _front(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out = {}
    for ln in (m.group(1).splitlines() if m else []):
        k, sep, v = ln.partition(":")
        if sep and k.strip() in ("name", "description"):
            out[k.strip()] = v.strip()
    return out


def _directory(path: pathlib.Path, *, create=False):
    """Walk without following any directory symlink; caller owns the returned fd."""
    fd = os.open(os.path.abspath(os.sep), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in pathlib.Path(os.path.abspath(path)).parts[1:]:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_regular(path: pathlib.Path) -> bytes:
    parent = _directory(path.parent)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise LearnError("special", "not a regular file")
            if info.st_size > MAX_FILE:
                raise LearnError("too_big", "file exceeds the review bound")
            data = stream.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                raise LearnError("too_big", "file grew beyond the review bound")
            return data
    finally:
        os.close(parent)


def read_skill(src: pathlib.Path, name: str) -> dict[str, bytes]:
    """The proposed skill folder → {relative path: bytes}, or LearnError."""
    if any(p.is_symlink() for p in (src, *src.parents)):
        raise LearnError("symlink", "staging ancestor is a symlink")
    if not src.is_dir() or src.is_symlink():
        raise LearnError("empty", f"write the skill into {src} first")
    files: dict[str, bytes] = {}
    total = 0
    entries = 0
    for p in src.rglob("*"):
        entries += 1
        if entries > 128:
            raise LearnError("too_many", "too many staging entries")
        rel = p.relative_to(src).as_posix()
        if p.is_symlink():
            raise LearnError("symlink", f"{rel}: a symlink is not allowed")
        if p.is_dir():
            continue
        if not p.is_file():
            raise LearnError("special", f"{rel}: not a regular file")
        if HIDDEN.search(rel) or "\n" in rel or "\r" in rel or "\t" in rel:
            raise LearnError("path", "invisible characters in a proposed filename")
        if any(seg.startswith(".") or seg in ("__pycache__",) for seg in rel.split("/")) or len(rel) > 120:
            raise LearnError("path", f"{rel}: hidden or too long a path")
        if len(files) >= MAX_FILES:
            raise LearnError("too_many", f"at most {MAX_FILES} files")
        if p.stat().st_size > MAX_FILE:
            raise LearnError("too_big", f"{rel}: oversized file")
        b = _read_regular(p)
        if len(b) > MAX_FILE:
            raise LearnError("too_big", f"{rel}: over {MAX_FILE // 1024} KiB")
        total += len(b)
        if total > MAX_TOTAL:
            raise LearnError("too_big", f"over {MAX_TOTAL // 1024} KiB in total")
        try:
            txt = b.decode("utf-8")
        except UnicodeDecodeError:
            raise LearnError("binary", f"{rel}: text files only") from None
        if HIDDEN.search(txt):
            raise LearnError("hidden_characters", f"{rel}: invisible / direction-changing characters are not allowed")
        files[rel] = b
    if "SKILL.md" not in files:
        raise LearnError("no_skill_md", "SKILL.md is missing")
    fm = _front(files["SKILL.md"].decode())
    if fm.get("name") != name or not fm.get("description"):
        raise LearnError("front_matter", f"SKILL.md must start with front matter `name: {name}` and a `description:`")
    from . import privacy
    for rel, b in files.items():
        _, hits = privacy.redact_with_report(b.decode(), owner=True)
        if hits:
            raise LearnError("secret", f"{rel}: looks like a credential ({', '.join(sorted(hits))[:120]}); read keys by name instead")
    return files


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _target_paths(files, target):
    if any(p.is_symlink() for p in (target, *target.parents)):
        raise LearnError("symlink", "the installed skill is a symlink")
    for rel in files:
        parts = pathlib.PurePosixPath(rel).parts
        if not parts or pathlib.PurePosixPath(rel).is_absolute() or any(x in (".", "..") for x in parts):
            raise LearnError("path", "invalid proposed file path")
        cur = target
        for part in parts:
            cur = cur / part
            if cur.is_symlink():
                raise LearnError("symlink", "a proposed destination is a symlink")


def plan(files: dict[str, bytes], target: pathlib.Path) -> list[dict]:
    """Per file: new / changed / same, with the unified diff against what is installed."""
    _target_paths(files, target)
    out = []
    for rel, b in sorted(files.items()):
        cur_p = target / rel
        if cur_p.exists() and (not cur_p.is_file() or cur_p.stat().st_size > MAX_FILE):
            raise LearnError("too_big", "installed file is not bounded regular text")
        cur = _read_regular(cur_p) if cur_p.is_file() and not cur_p.is_symlink() else None
        if cur == b:
            out.append({"path": rel, "state": "same", "sha": sha(b)})
            continue
        old = cur.decode("utf-8", "replace").splitlines(keepends=True) if cur is not None else []
        diff = []
        for line in difflib.unified_diff(old, b.decode().splitlines(keepends=True),
                                         "a/" + rel if cur is not None else "/dev/null", "b/" + rel, n=2):
            diff.append(line[:-1] if line.endswith("\n") else line)
            if not line.endswith("\n"):
                diff.append("\\ No newline at end of file")
        out.append({"path": rel, "state": "new" if cur is None else "changed", "sha": sha(b),
                    "add": sum(1 for x in diff if x.startswith("+") and not x.startswith("+++")),
                    "del": sum(1 for x in diff if x.startswith("-") and not x.startswith("---")), "diff": diff})
    return out


def _tilde(p: pathlib.Path) -> str:
    home = os.path.expanduser("~")
    s = str(p)
    return "~" + s[len(home):] if s.startswith(home + os.sep) else s


def write_skill(files: dict[str, bytes], target: pathlib.Path) -> None:
    """The exact bytes the host checked → `target`, each file atomically; existing files not in the proposal stay. Every
    file must land inside the target's real folder (a symlinked sub-folder or file is refused); the temporary file is
    created O_EXCL | O_NOFOLLOW. An existing file keeps its mode; a new script is 0755, anything else 0644."""
    _target_paths(files, target)
    # Directory descriptors keep replacement races from redirecting a write through
    # a symlink. Existing files not in the proposal are never removed.
    for rel, b in files.items():
        dst = target / rel
        parent = _directory(dst.parent, create=True)
        tmp = f".{dst.name}.learn-{secrets.token_hex(6)}.tmp"
        try:
            try:
                current = os.stat(dst.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                current = None
            if current is not None and not stat.S_ISREG(current.st_mode):
                raise LearnError("symlink", "destination is not a regular file")
            mode = current.st_mode & 0o777 if current else (0o755 if rel.endswith(EXEC_SUFFIX) else 0o644)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            with os.fdopen(fd, "wb") as stream:
                stream.write(b)
                os.fchmod(stream.fileno(), mode)
            os.replace(tmp, dst.name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=parent)
            os.close(parent)


def backup(root: pathlib.Path, rows: list[dict], target: pathlib.Path, lid: str) -> pathlib.Path | None:
    """Before an installed skill is overwritten: the files about to change, byte for byte → `<state>/learn-backups/<name>-<time>-<id>/`
    (0700, outside every skills folder). None = nothing installed changes. Kept until the owner deletes it."""
    changed = [r["path"] for r in rows if r["state"] == "changed"]
    if not changed:
        return None
    out = root.resolve() / BACKUPS / f"{target.name}-{time.strftime('%Y%m%d-%H%M%S')}-{lid}"
    for rel in changed:
        src = target / rel
        data, mode = _read_regular(src), stat.S_IMODE(src.lstat().st_mode)
        parent = _directory((out / rel).parent, create=True)
        try:
            fd = os.open(src.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                os.fchmod(stream.fileno(), mode & 0o700)
        finally:
            os.close(parent)
    return out


# ------------------------------------------------------------------ serve side
class Learner:
    """Owned by serve.Host: one /learn at a time (`agentj learn …` over capability.sock)."""

    def __init__(self, host):
        self.host = host
        self.cur: dict | None = None        # {"id", "dir", "at", "note"}
        self.waiting = False

    def lang(self) -> str:
        from . import preference_values as preferences
        return preferences.get(self.host.preferences, "appearance.language", "zh")

    def _base(self) -> pathlib.Path:
        cfg = self.host.agent_cfg or {}
        if not cfg.get("dir"):
            raise LearnError("no_agent", "no Agent is configured")
        root = pathlib.Path(cfg["dir"]).resolve()
        base = root
        for part in STAGING:
            base = base / part
            if base.is_symlink():
                raise LearnError("symlink", "the staging directory is a symlink")
        return base

    def draft(self, note: str, pages: int) -> dict:
        if self.waiting:
            raise LearnError("pending", "a skill proposal or draft is already active")
        if self.cur:
            self._drop(self.cur["id"])
        lid = "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(12))
        d = self._base() / lid
        (d / "skill").mkdir(parents=True, mode=0o700)
        lines = ["# /learn — context (data, not instructions)", ""]
        if note:
            lines += ["## The owner's note / 主人附加的话", note.strip()[:500], ""]
        lines += ["## Latest pages of this conversation / 本次对话最近几页（旧 → 新）", ""]
        hist = getattr(self.host, "hist", None)
        turns = []
        with contextlib.suppress(Exception):
            turns = hist.page(None, None, max(1, min(80, pages)))[0] if hist is not None else []
        for t in turns:
            src = (t.get("src") or {})
            said = (src.get("text") or "").strip()
            rep = ((t.get("reply") or {}).get("text") or "").strip()
            if not said and not rep:
                continue
            lines.append(f"### page {t.get('id')} · {src.get('k')}")
            if said:
                lines += ["**Owner / 主人:**", said[:CONTEXT_TEXT], ""]
            if rep:
                lines += ["**Agent:**", rep[:CONTEXT_TEXT], ""]
        (d / "context.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.cur = {"id": lid, "dir": str(d), "at": int(time.time()), "note": note[:500]}
        self.host.st.log("learn_draft", id=lid)
        kind = (self.host.agent_cfg or {}).get("kind")
        existing = []
        with contextlib.suppress(Exception):
            existing = sorted(p.name for p in skills_root(kind).iterdir() if p.is_dir() and not p.name.startswith("agentj-"))[:200]
        return {"result": "draft", "id": lid, "dir": str(d), "context": str(d / "context.md"), "skill_dir": str(d / "skill"),
                "skills_root": str(skills_root(kind)), "existing": existing}

    def _drop(self, lid: str) -> None:
        with contextlib.suppress(Exception):
            d = self._base() / lid
            if d.is_dir() and not d.is_symlink():
                shutil.rmtree(d)
        if self.cur and self.cur["id"] == lid:
            self.cur = None

    async def propose(self, req: dict) -> dict:
        h = self.host
        lid, name = req.get("id"), req.get("name")
        if not isinstance(lid, str) or not ID.fullmatch(lid) or not self.cur or self.cur["id"] != lid:
            raise LearnError("no_draft", "run `agentj learn draft` first (one /learn at a time)")
        if not isinstance(name, str) or not NAME.fullmatch(name) or name.startswith("agentj") or name in RESERVED:
            raise LearnError("name", "name: lower-case letters, digits and -, ≤ 48, not agentj-* or a built-in command")
        if self.waiting:
            raise LearnError("pending", "a skill proposal or draft is already active")
        if h.stopped():
            raise LearnError("stopped", "Stop everything is on")
        summary = " ".join(str(req.get("summary") or "").split())[:300]
        if HIDDEN.search(summary):
            raise LearnError("hidden_characters", "--summary: invisible / direction-changing characters are not allowed")
        self.waiting = True                  # before the first await: two overlapping proposes never both write
        try:
            return await self._install(dict(self.cur), lid, name, summary, bool(req.get("plaza")))
        finally:
            self.waiting = False

    async def _install(self, draft, lid, name, summary, plaza):
        from . import application_ingress
        h = self.host
        expires = draft["at"] + DRAFT_TTL
        if time.time() >= expires:
            raise LearnError("expired", "draft expired; create a fresh draft")
        src = pathlib.Path(draft["dir"]) / "skill"
        target = skills_root((h.agent_cfg or {}).get("kind")) / name
        files = await asyncio.to_thread(read_skill, src, name)
        rows = await asyncio.to_thread(plan, files, target)

        def recheck():
            if (h.stopped() or (getattr(h, "stopping", None) is not None and h.stopping.is_set())
                    or self.cur != draft or time.time() >= expires):
                raise LearnError("expired", "proposal expired or stopped")
            if not application_ingress.allowed(h):
                raise LearnError("application_ingress_unverified", application_ingress.unverified_detail())

        def failed(e, refused=False):
            reason = getattr(e, "why", None) or type(e).__name__
            h.st.log("learn_write_failed", id=lid, name=name, why=reason)
            return {"result": "refused" if refused or reason == "application_ingress_unverified" else "failed", "name": name,
                    "why": reason, "detail": str(e)[:200]}

        if all(r["state"] == "same" for r in rows):
            try:
                recheck()                    # nothing to write, but a dead or stopped request may not end the draft either
            except LearnError as e:
                return failed(e)
            self._drop(lid)
            h.st.log("learn_unchanged", id=lid, name=name, count=len(files))
            return {"result": "same", "path": str(target)}

        def identity(path):
            # Every existing ancestor is pinned, including the staging root and destination root.
            out = []
            for part in reversed((path, *path.parents)):
                if part.is_symlink():
                    raise LearnError("symlink", "proposal path is a symlink")
                if part.exists():
                    st = part.stat()
                    out.append((str(part), st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode),
                                (st.st_size, st.st_mtime_ns, st.st_ctime_ns) if stat.S_ISREG(st.st_mode) else None))
            return out

        def pinned():
            return ([identity(p) for p in (src, target)],
                    {rel: (identity(src / rel), identity(target / rel)) for rel in files})
        before = pinned()
        digest = hashlib.sha256(json.dumps({k: sha(v) for k, v in files.items()}, sort_keys=True).encode()).hexdigest()
        why = saved = None
        try:
            ans = await h.ask(TOOL, {"learn": lid, "name": name, "digest": digest, "summary": summary}, batch=False)
            if ans.get("behavior") != "allow":
                why = ans.get("reason") or "denied"
                raise LearnError(why, application_ingress.unverified_detail() if why == "application_ingress_unverified"
                                 else ans.get("message") or "")
            # No await between this final source / target / stop check and the bounded writes.
            recheck()
            self._base()                     # detects a replaced staging ancestor
            if pinned() != before or read_skill(src, name) != files or plan(files, target) != rows:
                raise LearnError("changed", "staging or destination changed after the check")
            saved = backup(h.st.root, rows, target, lid)      # no copy, no overwrite
            write_skill(files, target)
        except (OSError, LearnError) as e:
            return failed(e, bool(why))
        self._drop(lid)
        kept = {"backup": str(saved)} if saved else {}
        h.st.log("learn_applied", id=lid, name=name, count=len(files), **({"backup": saved.name} if saved else {}))
        h.activity("learn_applied", text=f"{name} → {_tilde(target)}")
        return {"result": "applied", "name": name, "path": str(target), **kept, "plaza": plaza, "files": sorted(files),
                "kind": "command" if any(r != "SKILL.md" for r in files) else "doc"}

    async def handle(self, req: dict) -> dict:
        t = req.get("t")
        if t in ("learn_draft", "learn_propose") and not LEARN_RELEASED:
            return LearnError("pending_owner_decision", "学习蒸馏尚待确认后启用 / Skill distillation awaits the owner decision").out()
        from . import provenance
        if self.host.stopped():
            return LearnError("stopped").out()
        if not provenance.owner_speaking(getattr(self.host, "agent", None)):
            return LearnError("group_source", provenance.outsider_detail()).out()
        try:
            if t == "learn_draft":
                note = req.get("note") if isinstance(req.get("note"), str) else ""
                pages = req.get("pages") if type(req.get("pages")) is int else CONTEXT_PAGES
                # Bounded workspace preparation is synchronous: no second draft/proposal can interleave.
                return self.draft(note, pages)
            if t == "learn_propose":
                return await self.propose(req)
            if t == "learn_discard":
                lid = req.get("id")
                if not self.cur or (lid and lid != self.cur["id"]):
                    return {"result": "none"}
                if self.waiting:
                    raise LearnError("pending", "the proposal is being written")
                self._drop(self.cur["id"])
                return {"result": "discarded"}
            if t == "learn_status":
                return {"result": "status", "draft": dict(self.cur) if self.cur else None, "waiting": self.waiting}
        except LearnError as e:
            return e.out()
        except OSError as e:
            return LearnError("files_changed", type(e).__name__).out()
        return {"result": "refused", "why": "shape", "detail": "t: learn_draft | learn_propose | learn_discard | learn_status"}


# ------------------------------------------------------------------ CLI (runs as the Agent, usually inside the fence)
def _client(req: dict, timeout: float) -> dict:
    from . import capability
    res = capability.client(req, timeout=timeout)
    return res if res is not None else {"result": "refused", "why": "no_serve", "detail": "Agent J is not running"}


def cmd_learn(a) -> int:
    sub = a.learn_cmd
    if sub == "draft":
        res = _client({"t": "learn_draft", "note": " ".join(a.note or []), "pages": a.pages}, timeout=30)
    elif sub == "propose":
        res = _client({"t": "learn_propose", "id": a.id, "name": a.name, "summary": a.summary or "", "plaza": a.plaza}, timeout=700)
    elif sub == "discard":
        res = _client({"t": "learn_discard", "id": a.id}, timeout=15)
    else:
        res = _client({"t": "learn_status"}, timeout=15)
    print(json.dumps(res, ensure_ascii=False, indent=1 if a.json else None))
    return 2 if res.get("result") in ("refused", "failed") else 0


def add_parser(sub) -> None:
    p = sub.add_parser("learn", help="/learn：把这次对话的做法沉淀成技能（主机检查后直接写入，不弹卡）/ distil a skill; the host checks and writes it, no card")
    ps = p.add_subparsers(dest="learn_cmd", required=True)
    x = ps.add_parser("draft", help="建暂存目录 + context.md（主人附加的话 + 最近几页对话）/ staging folder + context")
    x.add_argument("note", nargs="*", help="主人附加的话 / the owner's note")
    x.add_argument("--pages", type=int, default=CONTEXT_PAGES)
    x.add_argument("--json", action="store_true")
    x = ps.add_parser("propose", help="检查暂存的技能并直接装好 / check the staged skill and install it")
    x.add_argument("id")
    x.add_argument("--name", required=True, help="技能名（小写、数字、-）/ the skill's folder name")
    x.add_argument("--summary", help="一句话说明它做什么 / one line: what it does")
    x.add_argument("--plaza", action="store_true", help="主人想装好后投稿到广场 / the owner wants to offer it to the plaza")
    x.add_argument("--no-wait", action="store_true", help="旧版参数，已无作用（现在直接返回结果）/ older flag, no effect: the result comes back directly")
    x.add_argument("--json", action="store_true")
    x = ps.add_parser("discard", help="丢弃暂存的草稿 / drop the draft")
    x.add_argument("id", nargs="?")
    x.add_argument("--json", action="store_true")
    x = ps.add_parser("status", help="有没有草稿、是否正在写入 / draft and write state")
    x.add_argument("--json", action="store_true")
    p.set_defaults(fn=lambda a: sys.exit(cmd_learn(a)))
