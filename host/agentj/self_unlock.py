"""Owner unlock of Agent J's own program files (chairman 12-15: the light fence's read-only bind only guards against
accidental edits). One phone card, then the Agent may edit Agent J's code until the time runs out; state, pairing,
approvals, units and env stay read-only. ARCHITECTURE ADR-0319-s1-readonly."""
from __future__ import annotations

import asyncio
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
FILE = "self-unlock.json"
EDITS = "local-edits"
MANIFEST = "manifest.json"
EXT_DIR = ".agentj-local"
EXT_SUBDIRS = ("skills", "plugins", "overlays")
DEFAULT, LONGEST, CARD_TTL = 1800, 8 * 3600, 600
MAC_ZH = "解锁期间新开的会话，重启后才恢复隔离。"
MAC_EN = "Sessions started while unlocked regain read-only protection only after you restart them."
MAC_NOTE = MAC_ZH + " / " + MAC_EN
MAC_END = ("Mac 解锁已结束。" + MAC_ZH + "请现在重启这些会话。 / The Mac unlock has ended. "
           + MAC_EN + " Please restart those sessions now.")
HINT = ("这是防误改：Agent J 自己的程序文件平时只读。主人要改，运行 `agentj unlock-self --for 30m`（手机 Face ID 确认一次，到期自动恢复；"
        "改动会直接影响 Agent J 自己，包括审批和配对怎么执行）"
        " / Accident guard: Agent J's own program files are read-only. If the owner wants them changed: "
        "`agentj unlock-self --for 30m` (one Face ID confirmation on the phone, re-locks by itself; the changes act on Agent J "
        "itself, including how approvals and pairing run)")
if sys.platform == "darwin":
    HINT = HINT.replace("到期自动恢复", MAC_ZH.rstrip("。")).replace("re-locks by itself", MAC_EN.rstrip("."))
MAX_FILE, MAX_TOTAL = 2 << 20, 50 << 20              # security 0319-finish M3: backup limits


def unlocked(st, now: float | None = None) -> float | None:
    """The unlock's end (epoch seconds) while it lasts, else None."""
    try:
        until = float(json.loads((Path(st.root) / FILE).read_text(encoding="utf-8"))["until"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    now = time.time() if now is None else now
    return until if now < until <= now + LONGEST + 60 else None      # L2: never longer than an unlock can be


def open_roots(st=None) -> list[str]:
    """Agent J's code the classifier lets the Agent write while the owner's unlock lasts (else [])."""
    from . import fence, owner_call, provenance
    from .state import State
    try:
        # M4: a file lease is not a turn identity. Only a live paired frame or
        # owner broker call may use it; a task cannot inherit its parent's scope.
        if provenance.task_scope() is not None:
            return []
        paired = provenance._paired_source()
        source = provenance._REQUEST.get()
        if source is not provenance._UNSET and not provenance.is_owner(source):
            return []
        if paired is provenance._UNSET:
            if not (provenance.is_owner(source) and owner_call.bound()):
                return []
        elif not provenance.is_owner(paired):
            return []
        st = st or State()
        if unlocked(st) is None:
            return []
        return fence.self_code_paths(st)        # L7: exactly the mounts an unlock opens (the interpreter stays protected)
    except Exception:  # noqa: BLE001 - cannot tell: locked
        return []


def parse_for(text) -> int:
    m = re.fullmatch(r"\s*(\d{1,5})\s*([smh]?)\s*", str(text or ""))
    if not m:
        raise ValueError("--for: 例如 30m、2h / e.g. 30m or 2h")
    secs = int(m[1]) * {"s": 1, "": 60, "m": 60, "h": 3600}[m[2]]
    if not 60 <= secs <= LONGEST:
        raise ValueError("--for: 1 分钟到 8 小时 / between 1 minute and 8 hours")
    return secs


def _write(st, doc) -> None:
    p = Path(st.root) / FILE
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def _summary(en: bool, secs: int, paths: list[str]) -> str:
    mins = max(1, secs // 60)                  # L3: the clock starts at the approval, so the card shows the length only
    shown = "\n".join(p.replace(os.path.expanduser("~"), "~", 1) for p in paths[:4]) + ("\n…" if len(paths) > 4 else "")
    mac = sys.platform == "darwin"
    if en:
        end = (f"Unlock ends {mins} min after approval" if mac else f"Re-locks {mins} min after you allow")
        return (f"Unlock Agent J's own program files for {mins} min?\nThey are read-only only to stop accidental edits. "
                f"Allow: {'New sessions' if mac else 'Agents on this computer'} may change Agent J's code:\n{shown}\n{end} "
                f"(or `agentj unlock-self --off`). {MAC_EN + ' ' if mac else ''}The next upgrade replaces local changes; a copy is kept first.\n"
                "Pairing and approval records and Agent J's state stay read-only, but changed code acts on Agent J itself "
                "(including how approvals and pairing run). Allow only when you want it changed.")
    end = "后解锁结束" if mac else "自动恢复只读"
    who = "新开的会话" if mac else "这台 Agent J 主机上的 Agent "
    return (f"解锁 Agent J 自己的程序文件 {mins} 分钟？\n平时只读只是为了防误改。批准后，{who}可以改 Agent J 的代码：\n"
            f"{shown}\n批准后 {mins} 分钟{end}（也可以运行 `agentj unlock-self --off`）。{MAC_ZH if mac else ''}下次升级会覆盖本地改动，升级前会先备份一份。\n"
            "配对记录、审批记录和 Agent J 的状态文件仍然只读；但改过的代码会直接影响 Agent J 自己（包括审批和配对怎么执行），"
            "只在你自己要改时批准。")


def _proof(st, inp, ans):
    from . import approvals
    g = ans.get("grant_info") or {}
    rid, dev, pub = g.get("rid"), g.get("device"), g.get("sign_pub")
    if ans.get("behavior") != "allow" or not (rid and dev and pub) or st.sign_key(dev) != pub:
        return None
    rows = [r for r in approvals.read_log(st) if r.get("id") == rid]
    return rid if (len(rows) == 1 and rows[0].get("tool") == TOOL and rows[0].get("decision") == "allow"
                   and rows[0].get("reason") == "device" and rows[0].get("device") == dev
                   and rows[0].get("input_sha256") == approvals.input_digest(inp)
                   and approvals.check_record(st, rows[0]) == "ok") else None


async def _relock_at(host, until: float) -> None:
    await asyncio.sleep(max(0.0, until - time.time()))
    await relock(host, "expired")


async def relock(host, why: str) -> dict:
    st = host.st
    if why == "expired" and unlocked(st) is not None:     # extended meanwhile: its own timer re-locks
        return {"ok": True, "until": unlocked(st)}
    with contextlib.suppress(Exception):
        from . import __version__
        await asyncio.to_thread(record_edits, st, __version__, "auto")
    mac_notice = sys.platform == "darwin" and (Path(st.root) / FILE).is_file()
    with contextlib.suppress(FileNotFoundError):
        (Path(st.root) / FILE).unlink()
    from . import fence
    failed: list = []
    n = await asyncio.to_thread(fence.set_code_writable, st, False, None, failed)
    st.log("self_unlock", status="locked" if not failed else "relock_partial", reason=why, fences=n, failed=len(failed))
    if sys.platform == "darwin":
        if mac_notice:
            with contextlib.suppress(Exception):
                host.agent_notice(MAC_END)
    elif why == "expired" or failed:             # L1: a fence that did not read back read-only is said, not hidden
        with contextlib.suppress(Exception):
            host.agent_notice("Agent J 自己的程序文件已恢复只读（主人解锁到期）。 / Agent J's own program files are read-only again "
                              "(the owner's unlock ended)." if not failed else
                              f"Agent J 的程序文件已恢复只读，但有 {len(failed)} 个正在运行的会话没能改回只读，重启这个会话即可。"
                              f" / {len(failed)} running session(s) could not be set read-only again; restart that session.")
    return {"ok": True, "locked": True, **({"not_relocked": len(failed)} if failed else {})}


def _arm(host, until: float) -> None:
    old = host.__dict__.get("_self_unlock_timer")
    if old is not None and not old.done():
        old.cancel()
    host.__dict__["_self_unlock_timer"] = asyncio.ensure_future(_relock_at(host, until))


async def resume(host) -> None:
    """serve start: an unlock that ended while serve was down is closed; a live one gets its timer back."""
    st = host.st
    until = unlocked(st)
    if until is not None:
        _arm(host, until)
    elif (Path(st.root) / FILE).exists():
        await relock(host, "expired")


async def request(host, req: dict, peer) -> dict:
    """elevate.sock `{t:'self_unlock', op: unlock | off | status, secs}` (the CLI)."""
    from . import automation_grant, fence, policy_registry
    st, op = host.st, req.get("op")
    if op == "status":
        return {"ok": True, "until": unlocked(st)}
    if op == "off":
        return await relock(host, "owner")
    if op != "unlock":
        return {"ok": False, "why": "shape", "detail": "op: unlock | off | status"}
    try:
        secs = parse_for(f"{int(req.get('secs'))}s")
    except (TypeError, ValueError) as e:
        return {"ok": False, "why": "shape", "detail": str(e)}
    if not automation_grant.owner_turn(host, peer, await asyncio.to_thread(automation_grant.owner_facts, host, peer)):
        st.log("self_unlock", status="refused", reason="owner_turn")
        return {"ok": False, "why": "owner_turn", "detail": "只有主人自己的回合（手机网页、本机终端或已认证的主人渠道）才能请求解锁；"
                "请主人在自己的对话里说要改 Agent J 的代码 / Only the owner's own turn can ask for the unlock."}
    if await asyncio.to_thread(automation_grant.context_refusal, host):
        return {"ok": False, "why": "context"}
    pending = host.__dict__.get("_self_unlock_card")
    if pending is not None and not pending.done():
        return {"ok": False, "why": "card_pending"}
    paths = await asyncio.to_thread(fence.self_code_paths, st)
    if not paths:
        return {"ok": False, "why": "no_install", "detail": "这里不是装好的 Agent J（源码运行），没有只读的程序文件 / not an installed Agent J"}
    en = str(getattr(host, "lang", "") or "").startswith("en")
    inp = {"summary": _summary(en, secs, paths), "secs": secs, "paths": paths, "nonce": os.urandom(8).hex()}
    card = asyncio.ensure_future(host.ask(TOOL, inp, batch=False, grant_info=True, always_ask=True, require_passkey=True,
                                          ttl=CARD_TTL, _company_proposal=policy_registry.HOST_CARD,
                                          _front={"title": "解锁 Agent J 程序文件？", "title_en": "Unlock Agent J's program files?"}))
    host.__dict__["_self_unlock_card"] = card
    ans = await card
    rid = await asyncio.to_thread(_proof, st, inp, ans)
    if rid is None or host.stopped():
        st.log("self_unlock", status="denied")
        return {"ok": False, "why": "denied", "detail": ans.get("message") or "主人没有批准 / not approved"}
    until = time.time() + secs              # the clock starts at the owner's approval
    with contextlib.suppress(Exception):
        from . import __version__
        await asyncio.to_thread(snapshot_baseline, st, __version__)
    await asyncio.to_thread(_write, st, {"until": until, "request": rid, "device": (ans.get("grant_info") or {}).get("device")})
    n = await asyncio.to_thread(fence.set_code_writable, st, True)
    _arm(host, until)
    st.log("self_unlock", status="unlocked", secs=secs, request=rid, fences=n)
    return {"ok": True, "until": until, "fences": n}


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
    """One-command reapply of a recorded bugfix patch. Requires an active owner UV unlock (`agentj unlock-self`)."""
    if unlocked(st) is None:
        return {"ok": False, "why": "locked", "detail": HINT}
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
            parts.append(f"官方新版未修复（{ids}），解锁后可一键重新打补丁：`agentj unlock-self --reapply {first}` / "
                         f"Not fixed in the new release ({ids}); unlock then reapply: `agentj unlock-self --reapply {first}`")
        if chk["conflicts"]:
            ids = ", ".join(e["id"] for e in chk["conflicts"])
            parts.append(f"本地补丁与新版冲突需人工核对（{ids}）/ Local patch conflict needs review ({ids})")
    return "；".join(parts) if parts else None


# ------------------------------------------------------------------ CLI
def add_parser(sub) -> None:
    x = sub.add_parser("unlock-self", help="主人解锁 Agent J 自己的程序文件、管理自改补丁与本地扩展目录 / "
                                         "unlock Agent J's own program files, manage local bug-fix patches and extension dir")
    x.add_argument("--for", dest="for_", default="30m", metavar="TIME", help="多久，如 30m、2h（最长 8h）/ how long, e.g. 30m, 2h (max 8h)")
    x.add_argument("--summary", default="", help="配合 --record：这次修复的一句话说明 / short note for --record")
    x.add_argument("--json", action="store_true", help="输出 JSON / print JSON")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--off", action="store_true", help="结束解锁并记录改动，Mac 上请重启解锁期间新开的会话 / end unlock and record edits. On Mac, restart sessions opened while unlocked")
    g.add_argument("--status", action="store_true", help="看现在是否解锁 / show whether it is unlocked")
    g.add_argument("--record", action="store_true", help="备份当前 bug 修复并生成补丁记入本地自改清单 / back up edits & record patch")
    g.add_argument("--list", action="store_true", help="列出本地自改清单与独立扩展目录 / list self-mod patches and local extensions")
    g.add_argument("--check", action="store_true", help="对照当前版本检查自改补丁（官方已修则归档，未修提示重打）/ check patches after upgrade")
    g.add_argument("--reapply", metavar="ID", help="一键重新打回指定补丁（需先解锁）/ reapply a recorded patch (requires unlock)")
    g.add_argument("--ext-dir", action="store_true", help="初始化并显示新功能独立扩展目录 ~/.agentj-local/ / show local extension dir")
    x.set_defaults(fn=cmd)


def cmd(a) -> None:
    from . import __version__
    from .elevate import client_request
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
                print(f"! {e['id']}: 官方新版未修复，解锁后可一键重新打补丁：agentj unlock-self --reapply {e['id']}")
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
    if a.status:                                   # read locally: works with serve down too
        res = {"ok": True, "until": unlocked(st)}
    elif a.off:
        res = client_request(st, {"t": "self_unlock", "op": "off"}, timeout=60)
    else:
        try:
            req = {"t": "self_unlock", "op": "unlock", "secs": parse_for(a.for_)}
        except ValueError as e:
            sys.exit("✗ " + str(e))
        res = client_request(st, req, timeout=CARD_TTL + 120)
    until = res.get("until")
    if res.get("ok") and sys.platform == "darwin":
        if until:
            print("Mac 新会话解锁至 / New sessions unlocked until " + time.strftime("%H:%M", time.localtime(until)), MAC_NOTE)
        else:
            print(MAC_END if a.off else "Mac 未解锁 / Mac unlock inactive. " + MAC_NOTE)
    elif res.get("ok") and until:
        print("✓ Agent J 自己的程序文件已解锁，到 " + time.strftime("%H:%M", time.localtime(until)) + " 自动恢复只读 / unlocked until "
              + time.strftime("%H:%M", time.localtime(until)))
    elif res.get("ok"):
        print("✓ Agent J 自己的程序文件是只读的（防误改）/ Agent J's own program files are read-only (accident guard)")
    else:
        print("✗ " + json.dumps(res, ensure_ascii=False))
        sys.exit(2)
