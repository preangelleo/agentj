"""0.31.3 `agentj secret run` (ADR-0313-secret-run): a script uses saved secrets by name; the Agent gets masked output.
One Face ID card per script content (core), then reuse until the code changes, revocation or the signer is unpaired."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import select
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import quote, quote_plus

TOOL = "agentj secret run"
FILE = "secret-run-grants.json"
ID = re.compile(r"sr-[0-9a-f]{24}")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
INTERP = re.compile(r"python(?:3(?:\.\d{1,2})?)?|node|bash|sh|zsh|ruby|perl")
CODE = (".py", ".pyw", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".command", ".rb", ".pl", ".pm", ".mts", ".cts", ".so", ".dylib", ".pyd", ".node", ".pyc")
CONF = (".toml", ".yaml", ".yml", ".ini", ".cfg", ".conf", ".properties")      # 0319 R2-D: config is bound like code
CONF_JSON = re.compile(r"(?:package|(?:[^/]*[._-])?(?:config|settings|conf))(?:[._-][^/]*)?\.json5?", re.I)
SKIP, VENV = frozenset(("node_modules", ".git", "__pycache__")), frozenset((".venv", "venv"))   # __pycache__: unused (pyc prefix)
SNAP, MAX_LINKS, MAX_INTERP = "secret-run-snap", 20000, 256 << 20
SYSTEM = ("/usr", "/bin", "/sbin", "/opt/homebrew", "/System", "/Library", "/etc")
DROP = frozenset(("PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "NODE_OPTIONS", "NODE_PATH", "BASH_ENV", "ENV", "LD_PRELOAD",
                  "LD_LIBRARY_PATH", "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB"))
MAX_NAMES, MAX_ARGS, MAX_ARG_BYTES, MAX_FILE, MAX_CODE, MAX_GRANTS = 4, 64, 8192, 2 << 20, 200, 64
TIMEOUT, TIMEOUT_MAX, KEEPALIVE, CAPTURE, RUNNING = 1800, 7200, 15, 256 * 1024, 4
FIELDS = {"t", "names", "argv", "cwd", "timeout", "early"}
_LOCK = threading.Lock()
WITHHELD = "‹withheld: output and errors joined show a saved secret / 输出与错误拼起来会露出密钥，已隐去›\n"


class Refused(Exception):
    def __init__(self, why: str, detail: str | None = None):
        super().__init__(why)
        self.why, self.detail = why, detail


def variants(v: str) -> list[str]:
    """raw, hex, URL (± '/', %xx either case), JSON, base64 std / urlsafe ± padding, and base64's alignment-stable middle at offsets 0–2."""
    b = v.encode()
    url = (quote(v, safe=""), quote(v, safe="/"), quote_plus(v))
    out = {v, b.hex(), b.hex().upper(), *url, *(re.sub("%[0-9A-F]{2}", lambda m: m[0].lower(), u) for u in url),
           json.dumps(v)[1:-1], json.dumps(v, ensure_ascii=False)[1:-1]}
    for enc in (base64.b64encode, base64.urlsafe_b64encode):
        full = enc(b).decode()
        out |= {full, full.rstrip("=")}
        for k in range(3):
            mid = enc(b"\0" * k + b).decode()[(8 * k + 5) // 6:8 * (k + len(b)) // 6]
            if len(mid) >= 8:
                out.add(mid)
    return sorted(out, key=len, reverse=True)


def mask(text: str, values: dict) -> str:
    for s, n in sorted(((s, n) for n, v in values.items() for s in variants(v)), key=lambda p: -len(p[0])):
        text = text.replace(s, f"‹secret:{n}›")
    return text


def _plain(s) -> bool:
    return isinstance(s, str) and s != "" and not any(ord(c) < 32 or ord(c) == 127 for c in s)


def check(st, req) -> dict:
    from .fence import _under, owner_path
    if not isinstance(req, dict) or set(req) - FIELDS:
        raise Refused("bad_request")
    names, argv, cwd, timeout = req.get("names"), req.get("argv"), req.get("cwd"), req.get("timeout", TIMEOUT)
    if not (isinstance(names, list) and 1 <= len(names) <= MAX_NAMES and len(set(map(str, names))) == len(names)
            and all(isinstance(n, str) and NAME.fullmatch(n) for n in names)):
        raise Refused("bad_names")
    if not (isinstance(argv, list) and argv and all(map(_plain, argv))):
        raise Refused("bad_argv")
    if type(timeout) is not int or not 1 <= timeout <= TIMEOUT_MAX:
        raise Refused("bad_timeout")
    if not (isinstance(cwd, str) and cwd.startswith("/") and os.path.realpath(cwd) == cwd and os.path.isdir(cwd)):
        raise Refused("cwd_invalid")
    first, opts = os.path.basename(argv[0]), []
    if INTERP.fullmatch(first):
        interp = os.path.normpath(os.path.join(cwd, argv[0])) if "/" in argv[0] else shutil.which(argv[0], path=owner_path() or None)
        if not interp or not os.path.isfile(interp) or not os.access(interp, os.X_OK):
            raise Refused("interpreter_missing", argv[0])
        rest = argv[1:]
        if first.startswith("python") and rest[:1] == ["-u"]:
            opts, rest = ["-u"], rest[1:]
        if not rest or rest[0].startswith("-"):
            raise Refused("inline_code_refused")
        script, args = rest[0], rest[1:]
    elif "/" in argv[0]:
        interp, script, args = None, argv[0], argv[1:]
    else:
        raise Refused("not_a_script")
    if len(args) > MAX_ARGS or sum(len(a.encode()) for a in args) > MAX_ARG_BYTES:
        raise Refused("bad_argv")
    script = os.path.normpath(os.path.join(cwd, script))
    if os.path.islink(script):
        raise Refused("script_symlink")
    real = os.path.realpath(script)
    from . import cloudflare                 # R-0101 M2: cf's launcher always runs under serve's own Python, whatever was asked
    launcher = real == os.path.realpath(cloudflare.launcher_path())
    if launcher:                         # its arguments are the cf command itself (R-0101): not bound (0319 R2-D)
        interp, opts = sys.executable, []
    if any(_under(real, d) for d in SYSTEM):
        raise Refused("script_in_system_dir")
    if _under(real, os.path.realpath(str(st.root))):
        raise Refused("script_in_state")
    if interp is None and not os.access(real, os.X_OK):
        raise Refused("script_not_executable")
    return {"names": list(names), "interpreter": interp, "opts": opts, "script": real, "args": list(args), "cwd": cwd,
            "timeout": timeout, **({"launcher": True} if launcher else {})}


def _sha(path: str, own: bool, dst: str | None = None, cap: int = MAX_FILE) -> str:
    """sha256 of the bytes read; `dst` gets those very bytes (0319)."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | (os.O_NOFOLLOW if own else 0))
    out = None
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or (own and s.st_uid != os.getuid()):
            raise Refused("script_invalid")
        if s.st_size > cap:
            raise Refused("script_too_large" if own else "too_many_code_files")
        if dst:
            out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o500 if own or s.st_mode & 0o111 else 0o400)
        h, n = hashlib.sha256(), 0
        while chunk := os.read(fd, 1 << 16):
            n += len(chunk)
            if n > cap:
                raise Refused("script_too_large" if own else "too_many_code_files")
            h.update(chunk)
            while out is not None and chunk:
                chunk = chunk[os.write(out, chunk):]
        return h.hexdigest()
    finally:
        os.close(fd)
        out is None or os.close(out)


def _bound(f: str) -> bool:
    return f.lower().endswith(CODE + CONF) or bool(CONF_JSON.fullmatch(f))


def _link(src: str, dst: str | None, n: list) -> None:
    if dst:
        n[0] += 1
        if n[0] > MAX_LINKS:
            raise Refused("too_many_files")
        os.symlink(src, dst)


def _raise(e):
    raise e


def _top(path: str, name: str, dst: str | None = None, n: list | None = None) -> str:
    """.venv / venv (thousands of files): its entry names, pyvenv.cfg and the code files at its top level only."""
    h = hashlib.sha256()
    dst and os.mkdir(dst, 0o700)
    for e in sorted(os.listdir(path)):
        p = os.path.join(path, e)
        h.update(e.encode(errors="surrogateescape") + b"\0")
        if (e == "pyvenv.cfg" or e.lower().endswith(CODE)) and os.path.isfile(p):
            h.update(_sha(p, False, dst and os.path.join(dst, e)).encode())
        else:
            _link(p, dst and os.path.join(dst, e), n)
    return f"{name}/\0{h.hexdigest()}\n"


def core_of(spec: dict, snap: str | None = None) -> tuple[dict, int]:
    """(grant core, code files in the script's folder ≤ 4 deep, SKIP aside, VENV top level only); `snap` gets the copy."""
    try:
        folder = os.path.dirname(spec["script"])
        top = snap and os.path.join(snap, os.path.basename(folder) or "root")
        top and os.mkdir(top, 0o700)
        own, rows, n = _sha(spec["script"], True, top and os.path.join(top, os.path.basename(spec["script"]))), [], [0]
        for d, subs, files in os.walk(folder, onerror=_raise, followlinks=True):     # an unreadable folder: refused
            rel = os.path.relpath(d, folder)
            deep, keep = rel.count(os.sep) + (rel != ".") >= 4, []
            here = top and os.path.normpath(os.path.join(top, rel))
            for e in sorted(subs):
                into = here and os.path.join(here, e)
                if e in VENV:
                    if len(rows) >= MAX_CODE:
                        raise Refused("too_many_code_files")
                    rows.append(_top(os.path.join(d, e), os.path.normpath(os.path.join(rel, e)), into, n))
                elif e in SKIP or deep:
                    _link(os.path.join(d, e), into, n)
                else:
                    keep.append(e)
                    into and os.mkdir(into, 0o700)
            subs[:] = keep
            for f in sorted(files):
                name, p = os.path.normpath(os.path.join(rel, f)), os.path.join(d, f)
                mine = rel == "." and f == os.path.basename(spec["script"])
                if not _bound(f) or os.path.isdir(p):
                    mine or _link(p, here and os.path.join(here, f), n)
                    continue
                if len(rows) >= MAX_CODE:
                    raise Refused("too_many_code_files")
                try:
                    rows.append(f"{name}\0{own if mine else _sha(p, False, here and os.path.join(here, f))}\n")
                except Refused as e:
                    if e.why == "too_many_code_files":
                        raise
                    rows.append(f"{name}\0!\n")          # not a regular file: its presence still counts
                except OSError:
                    rows.append(f"{name}\0!\n")
        rows.sort()
    except OSError:
        raise Refused("script_invalid") from None
    i = spec["interpreter"]
    try:
        isha = i and _sha(os.path.realpath(i), False, cap=MAX_INTERP)       # R2-D: the interpreter by content
    except (OSError, Refused):
        raise Refused("interpreter_missing", os.path.basename(i)) from None
    return {"v": 2, "names": sorted(spec["names"]), "script": spec["script"], "script_sha256": own,
            "siblings_sha256": hashlib.sha256("".join(rows).encode()).hexdigest(), "interpreter": i,
            "interpreter_real": i and os.path.realpath(i), "interpreter_sha256": isha, "opts": spec["opts"],
            "args": None if spec.get("launcher") else spec["args"], "cwd": spec["cwd"]}, len(rows)


def snapshot(st) -> str:
    """A fresh 0700 folder in the state dir; old leftovers removed."""
    base = os.path.join(str(st.root), SNAP)
    with contextlib.suppress(FileExistsError):
        os.mkdir(base, 0o700)
    if os.path.islink(base) or os.stat(base).st_uid != os.getuid():
        raise Refused("state_unsafe")
    for e in os.listdir(base):
        with contextlib.suppress(OSError):
            if time.time() - os.lstat(os.path.join(base, e)).st_mtime > TIMEOUT_MAX + 600:
                shutil.rmtree(os.path.join(base, e))
    p = os.path.join(base, secrets.token_hex(8))
    os.mkdir(p, 0o700)
    return p


def core_sha(core: dict) -> str:
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_values(st, names) -> dict:
    from . import secret_xfer
    out = {}
    for n in names:
        spec = secret_xfer.registry_dest(st, n)
        raw = secret_xfer.read_value(spec) if spec else None
        try:
            v = bytes(raw).decode() if raw is not None else None
        except UnicodeDecodeError:
            v = None
        finally:
            if raw is not None:
                raw[:] = b"\0" * len(raw)
        if not v or "\0" in v:
            raise Refused("secret_missing", n)
        if len(v) < 8:
            raise Refused("secret_too_short_to_mask", n)
        out[n] = v
    return out


def stored_values(st) -> dict:
    from .elevate import read_results
    out = {}
    for n in {r.get("name") for r in read_results(st).values() if r.get("result") == "saved"}:
        if isinstance(n, str) and NAME.fullmatch(n):
            with contextlib.suppress(Refused):
                out.update(read_values(st, [n]))
    return out


def child_env(values: dict, base=None, pyc: str | None = None) -> dict:
    """`pyc`: a path the isolation hides (under the state dir, never created), so no planted __pycache__ / .pyc is
    loaded in place of the bound source."""
    from . import fence
    env = fence.launch_environment(base, kind="secret_run")       # the Agent's base, never the CLI's
    return {**{k: v for k, v in env.items() if k not in DROP and not k.startswith(("DYLD_", "AGENTJ_PERM_"))}, **values,
            **({"PYTHONPYCACHEPREFIX": pyc, "PYTHONDONTWRITEBYTECODE": "1"} if pyc else {})}


def fence_prefix(host, cwd: str) -> list[str]:
    """The Agent's own isolation ([] when the owner turned it off), started in `cwd`."""
    from . import fence
    cfg = getattr(host, "agent_cfg", None) or {}
    if not cfg.get("fence", True):
        return []
    work = cfg.get("dir")
    if not work or fence.problem(host.st, work):
        raise Refused("isolation_unavailable")
    a = fence.fence_argv(host.st, work, allow_docker=bool(cfg.get("docker")))
    if sys.platform != "darwin":
        if a[-3:-2] != ["--chdir"] or a[-1] != "--":
            raise Refused("isolation_unavailable")
        a[-2] = cwd
    return a


def _mac() -> bool:
    return sys.platform == "darwin"


HOLDER, PROBE_WAIT = "import time\nprint('r', flush=True)\ntime.sleep(60)", 30
MAC_READ = f"""
import ctypes, ctypes.util, sys
m = sys.stdin.read().encode()
b = ctypes.create_string_buffer(1 << 20)
n = ctypes.c_size_t(len(b))
c = ctypes.CDLL(ctypes.util.find_library('c'))
if c.sysctl((ctypes.c_int * 3)(1, 49, int(sys.argv[1])), 3, b, ctypes.byref(n), None, 0) != 0:
    sys.exit(1)
data = b.raw[:n.value]
# Require a positive control (the known holder argv) before concluding the environment is hidden.
print('seen' if m in data else 'unseen' if {HOLDER.encode()!r} in data else 'unclear')
"""


def read_other(prefix: list, pid: int, marker: str, code: str = MAC_READ) -> bool | None:
    """Read only the synthetic holder. An unsuccessful reader cannot prove absence."""
    with contextlib.suppress(OSError, subprocess.SubprocessError, UnicodeError):
        r = subprocess.run([*prefix, sys.executable, "-I", "-c", code, str(pid)], input=marker, capture_output=True,
                           text=True, timeout=PROBE_WAIT, env=child_env({}))
        if r.returncode == 0:
            return {"seen": True, "unseen": False}.get(r.stdout.strip())
    return None


def _probe_key(host):
    return ("env_probe", bool((getattr(host, "agent_cfg", None) or {}).get("fence", True)))


def _check_probe(host, key, seen=False):
    """Recheck after awaits: a parallel probe can only invalidate a previous negative."""
    if key is None:
        return
    if seen is True or _rt(host).get(key) is True:
        raise Refused("env_visible_confirmed")
    if seen is not False or key != _probe_key(host):
        raise Refused("probe_unclear")


def env_visible(host, cwd: str, reader=None) -> bool | None:
    """One bounded attempt per request. Only a confirmed exposure persists for this serve and isolation setting."""
    key, cache = _probe_key(host), _rt(host)
    if cache.get(key) is True:
        return True
    marker = "AJ" + secrets.token_hex(16)
    try:
        prefix = fence_prefix(host, cwd)
        p = subprocess.Popen([*prefix, sys.executable, "-I", "-c", HOLDER], env={**child_env({}), "AJ_PROBE": marker},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        try:
            # A partial line must not turn a successful select into an unbounded readline.
            if not select.select([p.stdout], [], [], PROBE_WAIT)[0] or os.read(p.stdout.fileno(), 2) != b"r\n":
                return None
            seen = (reader or read_other)(prefix, p.pid, marker)
            if seen is True:
                cache[key] = True
            if cache.get(key) is True:
                return True
            if seen is False and p.poll() is None and key == _probe_key(host):
                return False
        finally:
            p.stdout.close()
            p.kill()
            p.wait(timeout=PROBE_WAIT)
    except (Refused, OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


MAC_HINT = {
    "env_visible_confirmed": (
        "这台 Mac 上的其他进程能看到脚本环境，已停止注入密钥。请保留隔离，换到通过检查的主机，用 agentj secret run --name 按名授权。 / "
        "Another process can see the script environment on this Mac. Keep isolation on and use agentj secret run --name "
        "on a host that passes the check."),
    "probe_unclear": (
        "这台 Mac 未能确认脚本环境安全，未注入密钥。请检查隔离是否正常，再用 agentj secret run --name 重试，通过检查后才能按名注入。 / "
        "The environment check on this Mac was inconclusive. No secret was injected. Check isolation and retry "
        "agentj secret run --name. Injection requires a successful check."),
}


def load(st) -> dict:
    try:
        fd = os.open(os.path.join(str(st.root), FILE), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return {"v": 1, "grants": []}
    except OSError:
        raise Refused("state_unsafe") from None
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise Refused("state_unsafe")
        d = json.loads(f.read(1 << 20))
    if not isinstance(d, dict) or d.get("v") != 1 or not isinstance(d.get("grants"), list):
        raise Refused("state_unsafe")
    return d


def save(st, d: dict) -> None:
    st.write_private(os.path.join(str(st.root), FILE), json.dumps(d, sort_keys=True, ensure_ascii=False).encode())


def stale(st, row: dict, log=None) -> bool:
    """Live only while the signer is paired and its signed approval was for exactly this card (this core)."""
    from . import approvals
    if not st.sign_key(str(row.get("device"))):
        return True
    rows = [r for r in (approvals.read_log(st) if log is None else log) if r.get("id") == row.get("rid")]
    card, core = row.get("input"), row.get("core")
    return not (len(rows) == 1 and isinstance(card, dict) and isinstance(core, dict)
                and rows[0].get("tool") == TOOL and rows[0].get("device") == row.get("device")
                and rows[0].get("decision") == "allow" and rows[0].get("reason") == "device"
                and rows[0].get("input_sha256") == row.get("input_sha256") == approvals.input_digest(card)
                and card.get("core_sha256") == row.get("core_sha256") == core_sha(core)
                and approvals.check_record(st, rows[0]) == "ok")


def find(st, csha: str) -> dict | None:
    with _LOCK:
        rows = [r for r in load(st)["grants"] if r.get("core_sha256") == csha and not r.get("revoked")]
    return next((r for r in rows if not stale(st, r)), None)


def add(st, core: dict, rid: str, device: str, card: dict) -> str:
    from .approvals import input_digest
    gid, now = "sr-" + secrets.token_hex(12), int(time.time())
    with _LOCK:
        d = load(st)
        for r in d["grants"]:            # an older version of the same script + names is replaced
            if not r.get("revoked") and (r["core"]["script"], r["core"]["names"]) == (core["script"], core["names"]):
                r.update(revoked=True, revoked_at=now, revoked_by="replaced")
        live = [r for r in d["grants"] if not r.get("revoked")]
        if len(live) >= MAX_GRANTS:
            raise Refused("too_many_grants")
        gone = [r for r in d["grants"] if r.get("revoked") and r.get("revoked_by") != "replaced"]
        d["grants"] = gone[-MAX_GRANTS:] + live + [{
            "id": gid, "core": core, "core_sha256": core_sha(core), "rid": rid, "device": device, "created": now,
            "input": card, "input_sha256": input_digest(card),
            "uses": 0, "last_used": None, "revoked": False, "revoked_at": None, "revoked_by": None}]
        save(st, d)
    return gid


def use(st, gid: str) -> bool:
    """Count one run; False when revoked meanwhile (same lock, right before spawn)."""
    with _LOCK:
        d = load(st)
        row = next((r for r in d["grants"] if r.get("id") == gid), None)
        if row is None or row.get("revoked"):
            return False
        row.update(uses=int(row.get("uses") or 0) + 1, last_used=int(time.time()))
        save(st, d)
    return True


def revoke(st, gid, by=None) -> bool:
    if not isinstance(gid, str) or not ID.fullmatch(gid):
        return False
    with _LOCK:
        try:
            d = load(st)
        except (Refused, OSError, ValueError):
            return False
        row = next((r for r in d["grants"] if r.get("id") == gid and not r.get("revoked")), None)
        if row is None:
            return False
        row.update(revoked=True, revoked_at=int(time.time()), revoked_by=str(by or "cli")[:64])
        save(st, d)
    st.log("secret_run_revoke", id=gid, by=str(by or "cli")[:16])
    return True


def items(host) -> list[dict]:
    """Settings → Safety → automation grants rows (kind 'secret')."""
    from . import approvals
    st = host.st
    try:
        with _LOCK:
            rows = load(st)["grants"]
    except (Refused, OSError, ValueError):
        return []
    log, out = approvals.read_log(st), []
    for r in rows:
        if r.get("revoked_by") == "replaced" or not isinstance(r.get("core"), dict):
            continue
        out.append({"id": r["id"], "kind": "secret", "target": os.path.basename(r["core"]["script"]),
                    "actions": list(r["core"]["names"]), "to": [], "domains": [], "expires": None, "permanent": True,
                    "max_uses": None, "uses": int(r.get("uses") or 0), "created": r.get("created"),
                    "state": "revoked" if r.get("revoked") else "stale" if stale(st, r, log) else "live"})
    out.sort(key=lambda x: (x["state"] != "live", -(x["created"] or 0)))
    return out[:100]


def _home(p):
    h = os.path.expanduser("~")
    return "~" + p[len(h):] if p and h != "/" and (p == h or p.startswith(h + "/")) else p


def _shown(s: str) -> str:
    """Format / control characters written out."""
    import unicodedata
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs") else c for c in s)


def card_input(core: dict, files: int) -> dict:
    return {
        "action": ("Let this script use saved secrets by name. Later runs of the same script use them without asking "
                   "again. Revoke in Settings → Safety → Automation send grants. / 允许这个脚本按名字使用已存的密钥。之后"
                   "同一脚本自动使用、不再问你；可在 设置 → 安全 → 自动化外发授权 撤销。"),
        "names": core["names"], "script": _shown(_home(core["script"])),
        "interpreter": _shown(_home(core["interpreter"]) or "(the script itself / 脚本自身)"),
        "script_sha256": core["script_sha256"][:12], "code_files_in_folder": files,
        "args": "(any / 任意)" if core.get("args") is None else _shown(shlex.join(core["args"])), "cwd": _shown(_home(core["cwd"])),
        "limit": ("A change to the script or the code in its folder (subfolders included, up to 4 levels deep) asks you "
                  "again; in .venv / venv only the top level (pyvenv.cfg and its entries) is checked. Dependencies in "
                  "node_modules, installed in virtual environments or in the system are not in the fingerprint; they can "
                  "use these keys just like the script. Other arguments, another working folder, a changed interpreter or "
                  "config file (.toml / .yaml / .ini / config*.json) also ask again. The Agent only sees masked output. / "
                  "脚本和它目录里（含子目录，最深 4 层）的代码改了会重新请你确认；换参数、换工作目录、解释器或配置文件变了也会；.venv / venv 只核对顶层（pyvenv.cfg 和目录清单）；node_modules / 虚拟环境里装的包 / "
                  "系统里的依赖不在指纹里，它们和脚本一样能用这把密钥。Agent 只看到打码后的输出。"),
        "core_sha256": core_sha(core),
    }


def _verified(host, answer: dict, tool_input: dict, csha: str) -> str | None:
    """relay_full._verified for this tool: a paired device's signed allow with fresh UV for this exact card."""
    from . import approvals
    if answer.get("behavior") != "allow":
        r = answer.get("reason")
        return "denied" if r == "device" else (r if isinstance(r, str) and re.fullmatch(r"[a-z_]{1,40}", r) else "not_approved")
    proof = answer.get("grant_info") or {}
    rid, device, pub = proof.get("rid"), proof.get("device"), proof.get("sign_pub")
    from . import approval_level
    full = approval_level.zero_card_proof(host, proof)     # vr-full-allow-zero-card-1220c: signed Full access, audited
    if not (rid and device and pub and (proof.get("uv") is True or full) and host.st.sign_key(device) == pub):
        return "fresh_owner_uv_required"
    log = approvals.read_log(host.st)
    rows = [r for r in log if r.get("id") == rid]
    # A Full access row verifies through its signed approval_set control ('auto'); a card row by its own signature.
    want = "auto" if full else "ok"
    if not (tool_input.get("core_sha256") == csha and len(rows) == 1 and rows[0].get("tool") == TOOL
            and rows[0].get("decision") == "allow"
            and (rows[0].get("reason") == "level_harness" and rows[0].get("grant") == proof["full_access"] if full else
                 rows[0].get("reason") == "device" and rows[0].get("device") == device)
            and rows[0].get("input_sha256") == approvals.input_digest(tool_input)
            and approvals.check_record(host.st, rows[0], {r.get("id"): r for r in log}) == want):
        return "approval_not_bound"
    used = _rt(host)["used"]
    if rid in used:
        return "approval_used"
    used.add(rid)
    return None


def _rt(host) -> dict:
    return host.__dict__.setdefault("_secret_run", {"used": set(), "procs": {}, "stops": {}})


def _caller(host, first: bool, auto) -> str | None:
    """Group / OTG turns never; a card needs a live application-ingress frame (as relay_full); a reuse also runs from
    the owner's scheduled task when the caller is a process of that very run (automation_grant.identity kind task)."""
    from . import application_ingress, plaza_perms
    gate = plaza_perms.turn_gate(host)
    if gate["gated"]:
        return gate["why"]
    if application_ingress.allowed(host) or (not first and (auto or {}).get("kind") == "task"):
        return None
    return "application_ingress_unverified"


def _refused(host, why: str, detail=None, **log) -> dict:
    with contextlib.suppress(Exception):
        host.st.log("secret_run", result=why, **log)
    return {"ok": False, "status": "refused", "error": why, "started": False, **({"detail": detail} if detail else {})}


async def handle(host, req: dict, emit=None, peer=None) -> dict:
    """→ {ok, status: completed|failed|timeout|stopped|refused|unknown, exit_code, stdout, stderr, grant, card, started}."""
    mark = {"started": False}
    try:
        return await _handle(host, req, emit, mark, peer)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 — a fixed answer, never a traceback or a value
        with contextlib.suppress(Exception):
            host.st.log("secret_run", result="host_error", error=type(e).__name__)
        return {"ok": False, "status": "unknown" if mark["started"] else "refused", "error": "host_error",
                "started": mark["started"]}


async def _run_refused(host, error, *, carded=False, **log):
    result = _refused(host, error.why, error.detail, **log)
    if error.why in MAC_HINT:
        result.update(hint=MAC_HINT[error.why], card=carded)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(host.broadcast(result["hint"], frm="notice"), 3)
    return result


async def _handle(host, req, emit, mark, peer) -> dict:
    from . import fence

    def say(ev):
        with contextlib.suppress(Exception):
            emit and emit(ev)
    st = host.st
    try:
        spec = await asyncio.to_thread(check, st, req)
        if host.stopped() or host.stopping.is_set():
            raise Refused("estop" if host.stopped() else "serve_stop")
        if fence.SHARED_PROC[0]:
            raise Refused("shared_proc_exposes_env")
        mac_key = _probe_key(host) if _mac() else None
        if mac_key:
            seen = await asyncio.to_thread(env_visible, host, spec["cwd"])
            _check_probe(host, mac_key, seen)
        values = await asyncio.to_thread(read_values, st, spec["names"])
        known = {**await asyncio.to_thread(stored_values, st), **values}
        if any(mask(a, known) != a for a in spec["args"]):
            raise Refused("secret_in_argv")
        core, files = await asyncio.to_thread(core_of, spec)
        csha = core_sha(core)
        await asyncio.to_thread(fence_prefix, host, spec["cwd"])
        row = await asyncio.to_thread(find, st, csha)
        _check_probe(host, mac_key)
    except Refused as e:
        return await _run_refused(host, e)
    from . import automation_grant
    auto = row and await asyncio.to_thread(automation_grant.identity, host, peer)
    why = _caller(host, row is None, auto)
    if why:
        return _refused(host, why)
    log = {"core_sha256": csha[:12], "keys": core["names"], "name": _home(core["script"])}
    carded, rid, gid = row is None, row and row.get("rid"), row and row["id"]
    if carded:
        if len(_rt(host)["procs"]) >= RUNNING:
            return _refused(host, "busy")
        tool_input = card_input(core, files)
        say({"stage": "card"})
        ask = asyncio.ensure_future(host.ask(TOOL, tool_input, batch=False, grant_info=True, always_ask=True,
                                             require_passkey=True))
        try:
            while not ask.done():
                await asyncio.wait({ask}, timeout=KEEPALIVE)
                ask.done() or say({"stage": "card", "waiting": True})
        finally:
            ask.cancel()
        answer = ask.result()
        why = await asyncio.to_thread(_verified, host, answer, tool_input, csha)
        if why:
            return _refused(host, why, **log)
        rid, device = answer["grant_info"]["rid"], answer["grant_info"]["device"]
        try:
            gid = await asyncio.to_thread(add, st, core, rid, device, tool_input)
        except Refused as e:
            return _refused(host, e.why, request=rid, **log)
        with contextlib.suppress(Exception):
            host.activity("grant", by=host._dname(device), scope=f"{TOOL} {' '.join(core['names'])} → "
                                                                  f"{os.path.basename(core['script'])}")
    snap = None
    try:                                   # what runs is what was bound: a private copy, hashed as copied (0319 TOCTOU)
        prefix = await asyncio.to_thread(fence_prefix, host, spec["cwd"])
        if prefix and not _mac():
            snap = await asyncio.to_thread(snapshot, st)
        if core_sha((await asyncio.to_thread(core_of, spec, snap))[0]) != csha:
            raise Refused("script_changed")
        _check_probe(host, mac_key)
        values = await asyncio.to_thread(read_values, st, spec["names"])
        if fence.SHARED_PROC[0]:                      # problem() may have opened it since the first look
            raise Refused("shared_proc_exposes_env")
        if host.stopped() or host.stopping.is_set():
            raise Refused("estop" if host.stopped() else "serve_stop")
        if len(_rt(host)["procs"]) >= RUNNING:
            raise Refused("busy")
        _check_probe(host, mac_key)
        if not await asyncio.to_thread(use, st, gid):
            raise Refused("grant_revoked")
        _check_probe(host, mac_key)
    except Refused as e:
        await _drop(snap)
        return await _run_refused(host, e, carded=carded, id=gid, **log)
    script = spec["script"]
    if snap:                               # only this child sees it (its own tmpfs over the state dir)
        prefix[prefix.index("--chdir"):prefix.index("--chdir")] = ["--ro-bind", snap, snap]
        script = os.path.join(snap, os.path.basename(os.path.dirname(script)) or "root", os.path.basename(script))
    argv = [*prefix, *([spec["interpreter"], *spec["opts"]] if spec["interpreter"] else []), script, *spec["args"]]
    mark["started"] = True
    try:
        res = await _run(host, argv, child_env(values, pyc=os.path.join(str(st.root), "no-pycache")), spec,
                         {**known, **values}, say)
    finally:
        await _drop(snap)
    res.update(grant=gid, card=carded)
    ms = res.pop("_ms")
    with contextlib.suppress(Exception):
        st.log("secret_run", id=gid, result=res["status"], code=res.get("exit_code"), ms=ms, card=carded, request=rid, **log)
    if not carded:
        with contextlib.suppress(Exception):
            host.activity("auto", tool=TOOL, t=os.path.basename(core["script"]))
    return res


async def _drop(snap) -> None:
    if snap:
        with contextlib.suppress(Exception):
            await asyncio.shield(asyncio.to_thread(shutil.rmtree, snap, True))


async def _run(host, argv, env, spec, values, say) -> dict:
    """`values` = every readable stored secret (output masking); the child's env holds only the asked ones."""
    from . import relay_full
    rt, began, run_id = _rt(host), time.monotonic(), secrets.token_hex(8)
    try:
        proc = await asyncio.create_subprocess_exec(*argv, cwd=spec["cwd"], env=env, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                    start_new_session=True)
    except OSError:
        return {"ok": False, "status": "failed", "error": "spawn_failed", "exit_code": None, "stdout": "", "stderr": "",
                "started": True, "_ms": 0}
    wait_t = asyncio.ensure_future(proc.wait())
    rt["procs"][run_id] = (proc, wait_t)
    if host.stopped() or host.stopping.is_set():       # stop-everything landed while it was starting
        rt["stops"][run_id] = "estop" if host.stopped() else "serve_stop"
        await relay_full._stop(proc, wait_t, 3)
    say({"stage": "started"})

    async def pump(stream, buf):
        while chunk := await stream.read(65536):
            buf += chunk
            del buf[:max(0, len(buf) - CAPTURE)]
    out_b, err_b = bytearray(), bytearray()
    pumps = (asyncio.ensure_future(pump(proc.stdout, out_b)), asyncio.ensure_future(pump(proc.stderr, err_b)))
    timed_out = False
    try:
        while not wait_t.done():
            left = began + spec["timeout"] - time.monotonic()
            if left <= 0:
                timed_out = True
                await relay_full._stop(proc, wait_t, 3)
                break
            await asyncio.wait({wait_t}, timeout=min(KEEPALIVE, left))
            wait_t.done() or say({"stage": "running", "seconds": int(time.monotonic() - began)})
        relay_full._group_kill(proc)
        await relay_full._drain(pumps)
    except asyncio.CancelledError:
        await relay_full._stop(proc, wait_t, 3)
        for t in pumps:
            t.cancel()
        raise
    finally:
        rt["procs"].pop(run_id, None)
    rc, stop = proc.returncode, rt["stops"].pop(run_id, None)

    def shown():
        o, e = (mask(b.decode("utf-8", "replace"), values) for b in (out_b, err_b))
        if mask(o + e, values) != o + e or mask(e + o, values) != e + o:     # a value split across the two streams
            o = e = WITHHELD
        return [relay_full.redact_output(x, spec["cwd"], list(values.values())) for x in (o, e)]
    out, err = await asyncio.to_thread(shown)
    status = "stopped" if stop else "timeout" if timed_out else "completed" if rc is not None and rc >= 0 else "failed"
    return {"ok": status == "completed" and rc == 0, "status": status, "exit_code": rc if rc is None or rc >= 0 else 128 - rc,
            "stdout": out, "stderr": err,
            "seconds": round(time.monotonic() - began, 1), "started": True, **({"why": stop} if stop else {}),
            "_ms": int((time.monotonic() - began) * 1000)}


async def stop_all(host, why: str) -> int:
    """Stop-everything / serve stopping: each running child's process group gets TERM, then KILL."""
    from . import relay_full
    rt = _rt(host)
    jobs = list(rt["procs"].items())
    for run_id, _ in jobs:
        rt["stops"][run_id] = why
    await asyncio.gather(*(relay_full._stop(p, w, relay_full.STOP_GRACE) for _, (p, w) in jobs), return_exceptions=True)
    if jobs:
        with contextlib.suppress(Exception):
            host.st.log("secret_run", result="stopped", why=why, count=len(jobs))
    return len(jobs)


async def query(host, req: dict) -> dict:
    """elevate.sock `{t: secret_runs, op: list | revoke, id}`; revoking only narrows."""
    from . import automation_grant, plaza_perms
    if plaza_perms.turn_gate(host)["gated"]:
        return {"ok": False, "error": "group_source"}
    op = req.get("op") if isinstance(req, dict) else None
    if op == "revoke":
        ok = await asyncio.to_thread(revoke, host.st, req.get("id"), "cli")
        if ok:
            host.activity("grant_end", why=f"revoked {req.get('id')}")
            with contextlib.suppress(Exception):
                await automation_grant.push(host)
        return {"ok": ok, **({} if ok else {"error": "not_found"}), "items": await asyncio.to_thread(items, host)}
    if op == "list":
        return {"ok": True, "items": await asyncio.to_thread(items, host)}
    return {"ok": False, "error": "bad_request"}


HINT = {"secret_missing": "agentj secret request --name {d}",
        "inline_code_refused": "script files only, no -c / -e / -m / stdin / 只能运行脚本文件",
        "not_a_script": "<interpreter> <script> | ./<script>",
        "secret_in_argv": "no secret values in arguments; read the variable / 参数里不能带密钥值"}


def _call(path, req: dict, progress, timeout: float) -> tuple[str, dict | None]:
    """('ok', answer) · ('not_running', None): never sent · ('unknown', None): sent, no answer (never resent)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect(str(path))
        except OSError:
            return "not_running", None
        try:
            s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
            f = s.makefile("rb")
            while line := f.readline(16 * CAPTURE):
                obj = json.loads(line)
                if not (isinstance(obj, dict) and obj.get("t") == "card"):
                    return ("ok", obj) if isinstance(obj, dict) else ("unknown", None)
                progress(obj)
        except (OSError, ValueError):
            pass
        return "unknown", None


def _progress(ev: dict) -> None:
    stage = "waiting" if ev.get("waiting") else ev.get("stage")
    line = {"card": "确认卡已发到遥控器，等主人 Face ID（首次授权）/ card sent to the owner's remote (first use)",
            "waiting": "确认卡仍在等主人处理 / the card is still waiting", "started": "已开始 / started",
            "running": f"仍在运行 / still running {ev.get('seconds')} s"}.get(stage)
    line and print("SECRET_RUN: " + line, file=sys.stderr, flush=True)


def command(a) -> int:
    from . import names as nm
    from .state import State
    argv = ([a.id] if a.id else []) + list(getattr(a, "command", None) or [])
    if not a.name or not argv:
        print("usage: agentj secret run --name <NAME> -- <interpreter> <script> [args…]", file=sys.stderr)
        return 2
    req = {"t": "secret_run", "names": a.name, "argv": argv, "cwd": os.path.realpath(os.getcwd()),
           "timeout": a.timeout or TIMEOUT}
    st = State()
    how, res = _call(nm.elevate_sock(st), req, (lambda ev: None) if a.json else _progress, KEEPALIVE * 8)
    res = res or {"ok": False, "status": "refused" if how == "not_running" else "unknown",
                  "error": "host_unreachable" if how == "not_running" else "outcome_unknown", "started": how != "not_running"}
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        sys.stdout.write(res.get("stdout") or "")
        sys.stdout.flush()
        sys.stderr.write(res.get("stderr") or "")
        why = res.get("error") or res.get("why") or ""
        hint = res.get("hint") or HINT.get(why, "").format(d=res.get("detail") or "<NAME>")
        print(f"SECRET_RUN: {res.get('status')} exit={res.get('exit_code')} grant={res.get('grant', '-')} "
              f"card={'yes' if res.get('card') else 'no'}" + (f" — {why}" if why else "") + (f" · {hint}" if hint else ""),
              file=sys.stderr)
    if res.get("status") in ("completed", "failed") and isinstance(res.get("exit_code"), int):
        return res["exit_code"] & 255
    return {"unknown": 4, "timeout": 124, "stopped": 124}.get(res.get("status"), 2)


def runs_command(a) -> int:
    from . import names as nm
    from .state import State
    if getattr(a, "command", None) or a.id:
        print("usage: agentj secret runs [--revoke <id>] [--json]", file=sys.stderr)
        return 2
    st = State()
    req = {"t": "secret_runs", "op": "revoke", "id": a.revoke} if a.revoke else {"t": "secret_runs", "op": "list"}
    how, res = _call(nm.elevate_sock(st), req, lambda ev: None, 30)
    res = res or {"ok": False, "error": "host_unreachable"}
    if a.json or a.revoke:
        print(json.dumps(res, ensure_ascii=False))
    else:
        for it in res.get("items") or []:
            print(f"{it['id']}  {it['state']:<8} {it['target']}  {','.join(it['actions'])}  uses={it['uses']}")
    return 0 if res.get("ok") else 2
