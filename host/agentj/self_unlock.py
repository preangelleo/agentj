"""Local edits to Agent J's own program files: the Agent may edit them directly (0.33.0, no unlock). This module backs
up and records those edits, checks them after an upgrade, reapplies a recorded patch and manages the local extension
directory. The command keeps its name `agentj unlock-self` for these subcommands."""
from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

TOOL = "agentj unlock-self"
EDITS = "local-edits"
MANIFEST = "manifest.json"
EXT_DIR = ".agentj-local"
EXT_SUBDIRS = ("skills", "plugins", "overlays")
MAX_FILE, MAX_TOTAL = 2 << 20, 50 << 20              # security 0319-finish M3: backup limits


# ------------------------------------------------------------------ upgrades replace local edits: keep a copy first
def _sha(path: str) -> str:
    import base64
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return "sha256=" + base64.urlsafe_b64encode(h.digest()).rstrip(b"=").decode()


def _plain(path: Path, inside: Path) -> bool:
    """M3: a regular file (no link, no device), small enough, really inside `inside`."""
    import stat as _stat
    try:
        s = os.lstat(path)
        return _stat.S_ISREG(s.st_mode) and s.st_size <= MAX_FILE and path.resolve().is_relative_to(inside)
    except (OSError, RuntimeError, ValueError):
        return False


def _rel_ok(r: str) -> bool:
    return r.startswith("agentj/") and not os.path.isabs(r) and ".." not in Path(r).parts and "\0" not in r


def local_edits() -> list[str]:
    """Package files of the installed agentj that differ from its wheel RECORD, plus added .py files (relative paths).
    Security 0319-finish M3: RECORD lines with `..` / absolute paths, links, devices and oversized files are skipped."""
    from importlib import metadata
    try:
        dist = metadata.distribution("agentj")
        files = list(dist.files or [])
    except (metadata.PackageNotFoundError, OSError):
        return []
    pkg = Path(__file__).resolve().parent
    known, out = set(), []
    for f in files:
        if not _rel_ok(str(f)):
            continue
        p = Path(dist.locate_file(f))
        if not _plain(p, pkg):
            continue
        p = p.resolve()
        known.add(str(p))
        if f.hash is None or "__pycache__" in f.parts:
            continue
        try:
            if _sha(str(p)) != f"{f.hash.mode}={f.hash.value}":
                out.append(str(f))
        except OSError:
            continue
    if not known or str(pkg / "__init__.py") not in known:        # a source checkout: nothing to compare
        return []
    for p in pkg.rglob("*.py"):
        if "__pycache__" not in p.parts and _plain(p, pkg) and str(p.resolve()) not in known:
            out.append("agentj/" + str(p.relative_to(pkg)))
    return sorted(out)


_SNAP_RE = re.compile(r"^\d{8}-\d{6}-")


def _read_plain(path: Path, inside: Path) -> bytes | None:
    if not _plain(path, inside):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as f:
            data = f.read(MAX_FILE + 1)
    except OSError:
        return None
    return data if len(data) <= MAX_FILE else None


def _write_under(root: Path, rel: str, data: bytes) -> bool:
    dst = root / rel
    if not dst.resolve().is_relative_to(root.resolve()):
        return False
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for parent in reversed(dst.relative_to(root).parents[:-1]):
        with contextlib.suppress(FileExistsError):
            (root / parent).mkdir(mode=0o700)
    try:
        dst.write_bytes(data)
        return True
    except OSError:
        return False


def _edits_top(st) -> Path:
    top = Path(st.root) / EDITS
    top.mkdir(mode=0o700, exist_ok=True)
    return top


def load_manifest(st) -> dict:
    p = Path(st.root) / EDITS / MANIFEST
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("entries"), list):
            return doc
    except (OSError, ValueError):
        pass
    return {"schema": 1, "entries": []}


def save_manifest(st, doc: dict) -> Path:
    p = _edits_top(st) / MANIFEST
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return p


def snapshot_baseline(st, version: str, pkg_dir: Path | None = None) -> Path | None:
    """Snapshot clean original package .py files once per version before editing so diffs/patches are exact."""
    pkg = Path(pkg_dir).resolve() if pkg_dir else Path(__file__).resolve().parent
    top = _edits_top(st) / "baseline"
    top.mkdir(mode=0o700, exist_ok=True)
    dst_root = top / version
    if (dst_root / ".ready").is_file():
        return dst_root
    dst_root.mkdir(mode=0o700, exist_ok=True)
    total = 0
    for p in sorted(pkg.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        r = "agentj/" + str(p.relative_to(pkg))
        if not _rel_ok(r):
            continue
        data = _read_plain(p, pkg)
        if data is None or total + len(data) > MAX_TOTAL:
            continue
        if _write_under(dst_root, r, data):
            total += len(data)
    (dst_root / ".ready").write_text(str(int(time.time())), encoding="utf-8")
    for old in sorted((p for p in top.iterdir() if p.is_dir()), key=lambda x: x.stat().st_mtime)[:-2]:
        with contextlib.suppress(OSError):
            shutil.rmtree(old)
    return dst_root


def _make_hunks(old_lines: list[str], new_lines: list[str]) -> list[dict]:
    hunks = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old_lines, new_lines).get_opcodes():
        if tag == "equal":
            continue
        hunks.append({
            "before": old_lines[max(0, i1 - 2):i1],
            "removed": old_lines[i1:i2],
            "added": new_lines[j1:j2],
            "after": old_lines[i2:min(len(old_lines), i2 + 2)],
        })
    return hunks


def _find_subseq(lines: list[str], pat: list[str], start: int = 0) -> int:
    if not pat:
        return start if start <= len(lines) else -1
    n = len(pat)
    for i in range(start, len(lines) - n + 1):
        if lines[i:i + n] == pat:
            return i
    return -1


def record_edits(st, version: str, summary: str = "", files: list[str] | None = None,
                 pkg_dir: Path | None = None) -> dict | None:
    """Back up originals + edited files, generate unified diff patch, and record into <state>/local-edits/manifest.json."""
    pkg = Path(pkg_dir).resolve() if pkg_dir else Path(__file__).resolve().parent
    base = pkg.parent
    rel = sorted(r for r in (local_edits() if files is None else files) if _rel_ok(r))
    if not rel:
        return None
    top = _edits_top(st)
    baseline = top / "baseline" / version
    base_sha, patched_sha, patch_parts, hunks_by_file, kept, total = {}, {}, [], {}, [], 0
    ts_id = f"fix-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(2).hex()}"
    bdir = top / "backups" / ts_id
    for r in rel:
        src = base / r
        cur = _read_plain(src, pkg)
        if cur is None or total + len(cur) > MAX_TOTAL:
            continue
        total += len(cur)
        orig = _read_plain(baseline / r, baseline) if baseline.is_dir() else None
        cur_h = "sha256=" + hashlib.sha256(cur).hexdigest()
        orig_h = ("sha256=" + hashlib.sha256(orig).hexdigest()) if orig is not None else None
        if orig_h == cur_h:
            continue
        bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_under(bdir / "edited", r, cur)
        if orig is not None:
            _write_under(bdir / "orig", r, orig)
            old_lines = orig.decode("utf-8", errors="replace").splitlines(keepends=True)
            new_lines = cur.decode("utf-8", errors="replace").splitlines(keepends=True)
            diff_txt = "".join(difflib.unified_diff(old_lines, new_lines, fromfile=f"a/{r}", tofile=f"b/{r}"))
            if diff_txt:
                patch_parts.append(diff_txt)
            hunks = _make_hunks(old_lines, new_lines)
            if hunks:
                hunks_by_file[r] = hunks
            base_sha[r] = orig_h
        patched_sha[r] = cur_h
        kept.append(r)
    if not kept:
        return None
    doc = load_manifest(st)
    for e in doc["entries"]:
        if e.get("status") == "active" and e.get("from_version") == version and e.get("patched_sha256") == patched_sha:
            return e
    pdir = top / "patches"
    pdir.mkdir(mode=0o700, exist_ok=True)
    pfile = pdir / f"{ts_id}.patch"
    pfile.write_text("".join(patch_parts), encoding="utf-8")
    os.chmod(pfile, 0o600)
    entry = {
        "id": ts_id, "kind": "bugfix", "from_version": version, "created_at": int(time.time()),
        "summary": summary or f"local fix ({', '.join(kept[:3])})", "files": kept,
        "backup_dir": str(bdir), "patch_file": str(pfile),
        "base_sha256": base_sha, "patched_sha256": patched_sha, "hunks": hunks_by_file,
        "status": "active", "resolved_in": None,
    }
    doc["entries"].append(entry)
    doc["entries"] = doc["entries"][-30:]
    save_manifest(st, doc)
    st.log("self_mod_record", id=ts_id, files=len(kept), version=version)
    return entry


def _eval_file_state(cur_bytes: bytes | None, base_h: str | None, patched_h: str | None,
                     hunks: list[dict] | None) -> str:
    if cur_bytes is None:
        return "conflict"
    cur_h = "sha256=" + hashlib.sha256(cur_bytes).hexdigest()
    if patched_h and cur_h == patched_h:
        return "fixed"
    if not hunks:
        return "pending" if (base_h and cur_h == base_h) else "conflict"
    cur_lines = cur_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
    all_fixed = all(
        _find_subseq(cur_lines, h["before"] + h["added"] + h["after"]) >= 0
        and (not h["removed"] or _find_subseq(cur_lines, h["before"] + h["removed"] + h["after"]) < 0)
        for h in hunks
    )
    if all_fixed:
        return "fixed"
    if base_h and cur_h == base_h:
        return "pending"
    all_match = all(_find_subseq(cur_lines, h["before"] + h["removed"] + h["after"]) >= 0 for h in hunks)
    return "pending" if all_match else "conflict"


def check_after_upgrade(st, running: str, pkg_dir: Path | None = None) -> dict:
    """After an upgrade: archive patches already fixed upstream; flag unfixed ones for one-command reapply."""
    pkg = Path(pkg_dir).resolve() if pkg_dir else Path(__file__).resolve().parent
    base = pkg.parent
    doc = load_manifest(st)
    archived, pending, conflicts, changed = [], [], [], False
    for e in doc["entries"]:
        if e.get("kind") != "bugfix" or e.get("from_version") == running:
            continue
        if e.get("status") == "archived_official_fix":
            if e.get("resolved_in") == running:
                archived.append(e)
            continue
        states = []
        for r in e.get("files") or []:
            if not _rel_ok(r):
                states.append("conflict")
                continue
            cur = _read_plain(base / r, pkg)
            states.append(_eval_file_state(
                cur, (e.get("base_sha256") or {}).get(r),
                (e.get("patched_sha256") or {}).get(r), (e.get("hunks") or {}).get(r),
            ))
        if states and all(s == "fixed" for s in states):
            e["status"], e["resolved_in"], changed = "archived_official_fix", running, True
            pfile = Path(e.get("patch_file") or "")
            if pfile.is_file():
                adir = _edits_top(st) / "archive"
                adir.mkdir(mode=0o700, exist_ok=True)
                dest = adir / pfile.name
                with contextlib.suppress(OSError):
                    shutil.copy2(pfile, dest)
                    e["archive_file"] = str(dest)
            archived.append(e)
        elif states and all(s in ("fixed", "pending") for s in states):
            if e.get("status") != "pending_reapply":
                e["status"], changed = "pending_reapply", True
            pending.append(e)
        else:
            if e.get("status") != "conflict":
                e["status"], changed = "conflict", True
            conflicts.append(e)
    if changed:
        save_manifest(st, doc)
    return {"archived": archived, "pending": pending, "conflicts": conflicts, "entries": doc["entries"]}


def reapply_patch(st, entry_id: str, running: str, pkg_dir: Path | None = None) -> dict:
    """One-command reapply of a recorded bugfix patch."""
    pkg = Path(pkg_dir).resolve() if pkg_dir else Path(__file__).resolve().parent
    base = pkg.parent
    doc = load_manifest(st)
    entry = next((e for e in doc["entries"] if e.get("id") == entry_id), None)
    if entry is None:
        return {"ok": False, "why": "not_found", "detail": f"未找到补丁 {entry_id} / patch not found: {entry_id}"}
    if entry.get("status") == "archived_official_fix":
        return {"ok": True, "already_fixed": True, "detail": "已由官方修复，本地补丁已归档 / Already fixed in the official release; local patch archived"}
    staged: list[tuple[str, Path, bytes, bytes]] = []
    for r in entry.get("files") or []:
        if not _rel_ok(r):
            return {"ok": False, "why": "unsafe_path", "detail": r}
        target = base / r
        cur = _read_plain(target, pkg)
        if cur is None:
            return {"ok": False, "why": "missing_target", "detail": r}
        hunks = (entry.get("hunks") or {}).get(r)
        if not hunks:
            return {"ok": False, "why": "no_hunks", "detail": r}
        lines = cur.decode("utf-8", errors="replace").splitlines(keepends=True)
        for h in hunks:
            pat_old = h["before"] + h["removed"] + h["after"]
            pat_new = h["before"] + h["added"] + h["after"]
            idx = _find_subseq(lines, pat_old)
            if idx < 0:
                if _find_subseq(lines, pat_new) >= 0 and (not h["removed"] or _find_subseq(lines, pat_old) < 0):
                    continue
                return {"ok": False, "why": "conflict", "detail": f"补丁与新版冲突：{r} / patch conflict in {r}"}
            lines[idx:idx + len(pat_old)] = pat_new
        staged.append((r, target, cur, "".join(lines).encode("utf-8")))
    bdir = _edits_top(st) / "backups" / f"{entry_id}-pre-reapply-{time.strftime('%Y%m%d-%H%M%S')}"
    bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for r, target, old_bytes, new_bytes in staged:
        _write_under(bdir, r, old_bytes)
        target.write_bytes(new_bytes)
    entry["from_version"] = running
    entry["status"] = "reapplied"
    entry["reapplied_at"] = int(time.time())
    save_manifest(st, doc)
    st.log("self_mod_reapply", id=entry_id, files=len(staged), version=running)
    return {"ok": True, "id": entry_id, "files": [r for r, _, _, _ in staged], "backup_dir": str(bdir)}


def ext_root(home: Path | None = None) -> Path:
    """Independent local directory for owner-built new features (never overwritten by upgrades)."""
    return (Path(home) if home else Path.home()) / EXT_DIR


def init_ext_dir(home: Path | None = None) -> dict:
    root = ext_root(home)
    root.mkdir(mode=0o700, exist_ok=True)
    dirs = {}
    for name in EXT_SUBDIRS:
        d = root / name
        d.mkdir(mode=0o700, exist_ok=True)
        dirs[name] = str(d)
    return {
        "root": str(root), "dirs": dirs,
        "load_guide": {
            "skills": "放 <name>/SKILL.md（并软链或放到 ~/.agents/skills/ / ~/.claude/skills/ / ~/.config/opencode/skills/ 由 harness 自动加载）",
            "plugins": "放独立脚本/CLI/模块（通过技能、agentj fn 或定时任务调用，不改包内文件）",
            "overlays": "放本机覆盖配置或扩展数据（升级不碰 ~/.agentj-local/）",
        },
    }


def discover_extensions(home: Path | None = None) -> dict:
    root = ext_root(home)
    out = {"root": str(root), "skills": [], "plugins": [], "overlays": []}
    if not root.is_dir():
        return out
    for name in EXT_SUBDIRS:
        d = root / name
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.name.startswith(".") or p.is_symlink():
                continue
            if name == "skills" and p.is_dir() and (p / "SKILL.md").is_file():
                out["skills"].append(p.name)
            elif name != "skills":
                out[name].append(p.name)
    return out


def backup_edits(st, version: str) -> str | None:
    """Before an upgrade: copy the local edits (if any) to <state>/local-edits/<time>-<version>/ (newest 5 kept)
    and record a bugfix patch entry in the local self-mod manifest."""
    rel = local_edits()
    if not rel:
        return None
    pkg = Path(__file__).resolve().parent
    base, top = pkg.parent, _edits_top(st)
    d = top / f"{time.strftime('%Y%m%d-%H%M%S')}-{version}"        # L8: newest sorts last
    d.mkdir(mode=0o700)
    kept, total = [], 0
    for r in rel:
        src = base / r
        if not _rel_ok(r):
            continue
        data = _read_plain(src, pkg)
        if data is None or total + len(data) > MAX_TOTAL:
            continue
        if _write_under(d, r, data):
            total += len(data)
            kept.append(r)
    (d / "manifest.json").write_text(json.dumps({"from": version, "files": kept, "at": int(time.time())}, ensure_ascii=False),
                                     encoding="utf-8")
    with contextlib.suppress(Exception):
        record_edits(st, version, "pre-upgrade", files=kept, pkg_dir=pkg)
    for old in sorted(p for p in top.iterdir() if p.is_dir() and _SNAP_RE.match(p.name))[:-5]:
        with contextlib.suppress(OSError):
            shutil.rmtree(old)
    st.log("self_edits_backup", files=len(rel), version=version)
    return str(d)


def edits_notice(st, running: str, days: int = 14, pkg_dir: Path | None = None) -> str | None:
    """doctor: report upgrade backup + self-mod patch status (official-fixed archived vs pending reapply)."""
    parts = []
    with contextlib.suppress(OSError, ValueError):
        snaps = [p for p in (Path(st.root) / EDITS).iterdir() if p.is_dir() and _SNAP_RE.match(p.name)]
        if snaps:
            d = max(snaps, key=lambda p: p.name)
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            if m.get("from") != running and time.time() - float(m.get("at") or 0) <= days * 86400:
                parts.append(f"本地改动已被新版覆盖：{len(m.get('files') or [])} 个文件的备份在 {d} / "
                             f"Local changes were replaced by the upgrade; a copy of {len(m.get('files') or [])} file(s) is in {d}")
    with contextlib.suppress(Exception):
        chk = check_after_upgrade(st, running, pkg_dir=pkg_dir)
        if chk["archived"]:
            ids = ", ".join(e["id"] for e in chk["archived"])
            parts.append(f"已由官方修复，本地补丁已归档（{ids}）/ Already fixed in the official release; local patch archived ({ids})")
        if chk["pending"]:
            ids = ", ".join(e["id"] for e in chk["pending"])
            first = chk["pending"][0]["id"]
            parts.append(f"官方新版未修复（{ids}），可一键重新打补丁：`agentj unlock-self --reapply {first}` / "
                         f"Not fixed in the new release ({ids}); reapply: `agentj unlock-self --reapply {first}`")
        if chk["conflicts"]:
            ids = ", ".join(e["id"] for e in chk["conflicts"])
            parts.append(f"本地补丁与新版冲突需人工核对（{ids}）/ Local patch conflict needs review ({ids})")
    return "；".join(parts) if parts else None


# ------------------------------------------------------------------ CLI
def add_parser(sub) -> None:
    x = sub.add_parser("unlock-self", help="管理对 Agent J 程序文件的本地改动（备份、补丁、扩展目录）/ "
                                         "manage local edits to Agent J's program files (backups, patches, extension dir)")
    x.add_argument("--summary", default="", help="配合 --record：这次修复的一句话说明 / short note for --record")
    x.add_argument("--json", action="store_true", help="输出 JSON / print JSON")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--record", action="store_true", help="备份当前 bug 修复并生成补丁记入本地自改清单 / back up edits & record patch")
    g.add_argument("--list", action="store_true", help="列出本地自改清单与独立扩展目录 / list self-mod patches and local extensions")
    g.add_argument("--check", action="store_true", help="对照当前版本检查自改补丁（官方已修则归档，未修提示重打）/ check patches after upgrade")
    g.add_argument("--reapply", metavar="ID", help="一键重新打回指定补丁 / reapply a recorded patch")
    g.add_argument("--ext-dir", action="store_true", help="初始化并显示新功能独立扩展目录 ~/.agentj-local/ / show local extension dir")
    x.set_defaults(fn=cmd)


def cmd(a) -> None:
    from . import __version__
    from .state import State
    st = State()
    if getattr(a, "ext_dir", False):
        info = init_ext_dir()
        if a.json:
            print(json.dumps(info, ensure_ascii=False))
        else:
            print(f"✓ 新功能独立扩展目录（升级不覆盖）/ Local extension dir (preserved across upgrades): {info['root']}")
            for k, v in info["dirs"].items():
                print(f"  - {k}: {v}  ({info['load_guide'][k]})")
        return
    if getattr(a, "record", False):
        entry = record_edits(st, __version__, getattr(a, "summary", "") or "")
        if a.json:
            print(json.dumps(entry or {"ok": False, "why": "no_edits"}, ensure_ascii=False))
        elif entry:
            print(f"✓ 已备份并记入本地自改清单：{entry['id']}（补丁：{entry['patch_file']}）/ Recorded patch {entry['id']}")
        else:
            print("没有检测到包内改动 / No local package edits detected")
        return
    if getattr(a, "list", False):
        out = {"manifest": load_manifest(st), "extensions": discover_extensions()}
        if a.json:
            print(json.dumps(out, ensure_ascii=False))
        else:
            entries = out["manifest"]["entries"]
            print(f"本地自改清单（{len(entries)} 条）/ Self-mod manifest ({len(entries)}):")
            for e in entries:
                print(f"  - {e['id']} [{e['status']}] v{e['from_version']} {', '.join(e.get('files') or [])}")
            ext = out["extensions"]
            print(f"独立扩展目录 {ext['root']}: skills={ext['skills']} plugins={ext['plugins']} overlays={ext['overlays']}")
        return
    if getattr(a, "check", False):
        chk = check_after_upgrade(st, __version__)
        if a.json:
            print(json.dumps(chk, ensure_ascii=False))
        else:
            for e in chk["archived"]:
                print(f"✓ {e['id']}: 已由官方修复，本地补丁已归档 / Already fixed in official release; archived")
            for e in chk["pending"]:
                print(f"! {e['id']}: 官方新版未修复，可一键重新打补丁：agentj unlock-self --reapply {e['id']}")
            for e in chk["conflicts"]:
                print(f"✗ {e['id']}: 与新版冲突，请人工核对 {e.get('patch_file')}")
            if not (chk["archived"] or chk["pending"] or chk["conflicts"]):
                print("✓ 没有待处理的本地补丁 / No pending local patches")
        return
    if getattr(a, "reapply", None):
        res = reapply_patch(st, a.reapply, __version__)
        if a.json:
            print(json.dumps(res, ensure_ascii=False))
        elif res.get("ok"):
            print(f"✓ {res.get('detail') or '已重新打回补丁 ' + str(res.get('id'))}")
        else:
            print("✗ " + str(res.get("detail") or res.get("why")))
            sys.exit(2)
        return
    print("Agent J 的程序文件 Agent 可以直接修改；升级前会先备份本地改动（agentj unlock-self --record 可手动记一版）。"
          " / Agent J's program files are writable for the Agent. Local edits are backed up before an "
          "upgrade (agentj unlock-self --record records one by hand).")
