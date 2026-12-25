






from __future__ import annotations

import argparse
import hashlib
import signal
import contextlib
import copy
from collections import deque
import json
import os
import re
import subprocess
from . import fence
import shutil
import stat
import sys
import threading
import time
import uuid
from pathlib import Path

COLORS = 9
MAX_ITEMS = 32                 # on the wire; the phone shows up to 6 robots (12 on a wide screen of a strong computer) and "+n"
ITEM_TTL = 12 * 3600           # an item file without a live pid (or a lost close) is gone after this long
TEMP_TTL = 3 * 3600            # a sub-agent whose close never arrived
BG_DONE = ("completed", "failed", "killed", "stopped", "error", "cancelled")
PENDING_TTL = 120              # PreToolUse(Agent) description waiting for its SubagentStart
RECONCILE_AFTER = 30           # 0393: a background sub-agent missing from the harness's own live-task list this long is gone
WHO_MAX = 24
LABEL_MAX = 120
LAST_MAX = 160
REPORT_PATH_MAX = 400
REPORT_HEAD_MAX = 240
REPORT_READ = 16 * 1024
PROGRESS_MAX = 120
LOAD_EVERY = 5
LOAD_STEP = 0.05              # … and the change that is worth a message
GENERIC = {"", "general-purpose", "general", "explore", "plan", "claude", "fork", "task", "agent", "default",
           "worker", "explorer", "subagent", "build"}
CODEX_FINAL = ("completed", "errored", "shutdown", "interrupted", "notFound")
OUTCOMES = ("completed", "failed", "interrupted", "unknown")
CODEX_OUTCOME = {"completed": "completed", "errored": "failed", "shutdown": "interrupted", "interrupted": "interrupted",
                 "notFound": "unknown", "failed": "failed"}
NATIVE_OUTCOME = {"completed": "completed", "succeeded": "completed", "failed": "failed", "error": "failed",
                  "stopped": "interrupted", "killed": "interrupted", "cancelled": "interrupted", "interrupted": "interrupted"}
_REASON = re.compile(r"[a-z0-9_]{1,32}")
OC_SUFFIX = re.compile(r"\s*\(@([\w.-]{1,40}) subagent\)\s*$")     # OpenCode titles a child "<description> (@<agent> subagent)"
AGENT_TOOLS = ("Agent", "Task")
UNIT_RE = re.compile(r"^agentj-p\d+[\w.-]*\.service$")
_CTRL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x1f\x7f]")


def clean(s, n: int) -> str:
    return _CTRL.sub("", s).strip()[:n] if isinstance(s, str) else ""


def short(text) -> str:



    if isinstance(text, str):
        text = re.sub(r"[\t\n\r\v\f\u2028\u2029]+", " ", text)     # line breaks are spaces, not glue (clean drops them)
    s = " ".join(clean(text, 4 * LABEL_MAX).split())
    return s if len(s) <= LABEL_MAX else s[:LABEL_MAX - 1].rstrip() + "…"


def who_of(agent_type) -> str | None:

    s = clean(agent_type, WHO_MAX)
    return None if s.lower() in GENERIC else s


def pidns() -> str:

    try:
        return os.readlink("/proc/self/ns/pid")[:64]
    except OSError:
        return ""


RECEIPT_MAX = 16384
HEARTBEAT = 30                 # `agentj busy run` in another PID namespace touches its file this often …
STALE = 120                    # … and serve drops it after this long without one
_BORN = time.time()


def item(key: str, who, kind: str, label="", lk=None, since=None, pid=None, session=None, ns=None, report=None, **meta) -> dict:
    d = {"key": key, "who": clean(who, WHO_MAX) or None, "kind": "ceo" if kind == "ceo" else "temp",
         "label": short(label) if label else "", "since": int(since or time.time())}
    if isinstance(report, str) and report.strip():
        d["report"] = clean(report, REPORT_PATH_MAX)
    if lk in ("schedule", "dispatch"):
        d["lk"] = lk
    if isinstance(pid, int) and pid > 0:
        from .busy_probe import start_id
        d["pid"] = pid
        if start_id(pid):
            d["proc_start"] = start_id(pid)
        if isinstance(ns, str) and ns:
            d["ns"] = ns[:64]
    if session:
        d["session"] = clean(session, 80)
    d.update(task_meta(meta))
    return d


META_LIMITS = {"harness": 32, "model": 100, "effort": 24, "cwd": 400, "workflow": 80, "role": 80, "parent": 80, "where": 40, "todo": 20}


_SSH_ARG = set("bcDEeFIiJLlmOoPpQRSWw")          # ssh options that take a value
_WAIT_LOOP = re.compile(r"^\s*(?:until|while)\b[\s\S]*\bsleep\b")


def remote_of(cmd, aliases=()) -> str | None:
    """The machine a shell command runs on when it is sent away: `olares-run …` → "Olares", `ssh [opts] <alias> …` → the ssh
    alias (user@ dropped). A bare IP address is never shown (→ "ssh"). None = this computer."""
    import shlex
    if not isinstance(cmd, str) or not cmd.strip():
        return None
    if re.search(r"(?:^|[\s;&|(])(?:\S*/)?olares-run\b", cmd):
        return next((r["name"] for r in aliases if r.get("host") == "olares-run"), "Olares")
    m = re.search(r"(?:^|[\s;&|(])(?:\S*/)?ssh\s+(.*)", cmd)
    if not m:
        return None
    try:
        words = shlex.split(m.group(1).split("\n", 1)[0])
    except ValueError:
        words = m.group(1).split()
    skip = False
    for w in words:
        if skip:
            skip = False
            continue
        if w.startswith("-"):
            skip = len(w) == 2 and w[1] in _SSH_ARG
            continue
        host = w.rsplit("@", 1)[-1]
        label = next((r["name"] for r in aliases if r.get("host") == host.strip("[]")), None)
        if label:
            return clean(label, 40)
        if re.fullmatch(r"[\d.]+|[0-9a-fA-F:]+:[0-9a-fA-F:]*|\[.*\]", host):
            return "ssh"
        return clean(host, 40) if re.fullmatch(r"[A-Za-z][\w.-]{0,39}", host) else "ssh"
    return None


def wait_loop(cmd) -> bool:
    """`until grep -q … ; do sleep 5; done` — an Agent polling for something, not a worker: never a 「临时助理」 robot."""
    return isinstance(cmd, str) and bool(_WAIT_LOOP.match(cmd))


PLACES = ("cwd", "workflow")            # decide which company a task belongs to: matched by the real name, shown redacted


def task_meta(meta):
    """The fields a task shows, redacted. When redaction changed a PLACES name beyond `~`, the real one goes along as `raw_<k>`
    for matching on this computer only: Board.items() drops it, so no list, phone or CLI ever sees it."""
    from .privacy import identifier, names_credential, redact
    out = {}
    for k, n in META_LIMITS.items():
        v = clean(meta.get(k), n) if isinstance(meta.get(k), str) else ""
        if v:
            out[k] = identifier(v) if k == "todo" else redact(v)
            if k in PLACES:
                raw = v if out[k] != v else original(meta, k)
                if raw and raw != out[k] and os.path.expanduser(out[k]) != raw and not names_credential(raw):
                    out["raw_" + k] = raw
    return out


def original(it: dict, k: str):
    """The real name behind a shown PLACES field — `raw_<k>` only while it still redacts to what is shown, else the shown one."""
    from .privacy import redact
    raw, v = it.get("raw_" + k), it.get(k)
    return raw if isinstance(raw, str) and isinstance(v, str) and raw != v and redact(clean(raw, META_LIMITS[k])) == v else v


def sys_load(getloadavg=getattr(os, "getloadavg", None), cpus=os.cpu_count) -> float | None:


    if getloadavg is None:
        return None
    try:
        one = float(getloadavg()[0])
    except (OSError, ValueError, TypeError, IndexError):
        return None
    if one != one or one < 0:
        return None
    return round(min(1.0, one / max(1, cpus() or 1)), 2)



def _guard_test_root(root) -> Path:
    path = Path(root)
    if os.environ.get("AGENTJ_TEST") == "1" or "unittest.runner" in sys.modules or "pytest" in sys.modules:
        try:
            import pwd
            home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        except (ImportError, KeyError):
            home = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~"))
        try:
            relative = path.resolve().relative_to((home / ".local/state").resolve())
        except ValueError:
            return path
        from .state_paths import LEGACY_STATE
        if relative.parts and (re.fullmatch(r"agentj(?:-[0-9]+)?", relative.parts[0]) or relative.parts[0] == Path(LEGACY_STATE).name):
            raise RuntimeError("test process refused real Agent J busy state; use an isolated state root")
    return path


def busy_dir(root) -> Path:
    return _guard_test_root(root) / "busy"


def items_dir(root) -> Path:
    return _guard_test_root(root) / "agentperm" / "busy"


def _board_locked(fn):
    def wrapped(self, *args, **kwargs):
        lock = self.__dict__.get("_lock")
        if lock is None:    # built without __init__ (tests) or a copy: the lock is never copied, each Board gets its own
            lock = self.__dict__.setdefault("_lock", threading.RLock())
        with lock:
            return fn(self, *args, **kwargs)
    wrapped.__name__ = fn.__name__
    wrapped.__doc__ = fn.__doc__
    return wrapped


def _safe(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", key)[:80]


def write_item(root, it: dict) -> Path:
    d = items_dir(root)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = d / (_safe(it["key"]) + ".json")
    if len(json.dumps(it, ensure_ascii=False).encode()) > 4096:         # read_items refuses a longer file
        it = {k: v for k, v in it.items() if not k.startswith("raw_")}
    tmp = d / f".{p.name}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(it, f, ensure_ascii=False)
    os.replace(tmp, p)
    return p


def remove_item(root, key: str) -> bool:
    try:
        (items_dir(root) / (_safe(key) + ".json")).unlink()
        return True
    except OSError:
        return False


# vr-cloud-progress-card-1223 (PROTOCOL §22.2): a job's own steps. The job appends lines, the host only merges them.
CARD_KEEP, CARD_MAX = 24 * 3600, 10
STEP_MAX, STEP_LINE, STEP_FILE = 12, 1024, 4 * 1024 * 1024
STEP_STATES = ("active", "done", "failed", "waiting")
QUIET_AFTER = 10               # minutes without a line before the card says so; a plan may set its own per step
TASK_RE = re.compile(r"run:[0-9a-f]{12}")
_STEP_ID = re.compile(r"[\w.-]{1,32}")


def progress_path(root, task: str) -> Path:
    return items_dir(root) / "progress" / (_safe(task) + ".jsonl")


def _step_lines(data: bytes, task: str):
    """Newest first: this task's well-formed lines."""
    for raw in reversed(data.split(b"\n")):
        with contextlib.suppress(ValueError):
            e = json.loads(raw)
            if isinstance(e, dict) and e.get("task") == task and type(e.get("run")) is int and type(e.get("seq")) is int:
                yield e


def write_step(root, task: str, run: int | None, entry: dict, create=True, check=None) -> tuple[int, str | None]:
    """Append one line under the file lock; the number is counted here, never given. run None = the next run.
    → (run, why it was not written | None)"""
    import fcntl
    p = progress_path(root, task)
    if create:
        p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(p, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | (os.O_CREAT if create else 0), 0o600)
    with os.fdopen(fd, "rb+", buffering=0) as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        data = f.read()
        last = max(_step_lines(data, task), key=lambda e: (e["run"], e["seq"]), default={"run": 0, "seq": 0})
        if run is None:
            run = last["run"] + 1
        if last["run"] > run:
            return run, "这项任务已经重做，旧的一次不再更新 / this job was started again; the older run no longer updates"
        if last["run"] == run and "end" in last:
            return run, "这次运行已经结束 / this run has ended"
        plan = next((e["plan"] for e in _step_lines(data, task) if e["run"] <= run and isinstance(e.get("plan"), list)), None)
        if check and (why := check(plan if last["run"] == run else None)):
            return run, why
        if entry.get("plan") is True:         # a new run of the same job starts from the plan it had
            if not plan:
                return run, "no plan"
            entry = {"plan": plan}
        line = json.dumps({"v": 1, "task": task, "run": run, "seq": last["seq"] + 1 if last["run"] == run else 1,
                           "at": int(time.time() * 1000), **entry}, ensure_ascii=False, separators=(",", ":")).encode()
        if len(line) > STEP_LINE:
            return run, f"一行最多 {STEP_LINE} 字节，请写短些 / one line holds {STEP_LINE} bytes; use shorter words"
        if len(data) > STEP_FILE and "end" not in entry:
            return run, "进度文件满了 / the progress file is full"
        f.write((b"" if not data or data.endswith(b"\n") else b"\n") + line + b"\n")
    return run, None


def apply_step(c: dict, task: str, e, now: float) -> str | None:
    """One line into one card, in place; → why it was dropped. Run first, then number; the clock never decides."""
    if not isinstance(e, dict) or e.get("v") != 1 or any(type(e.get(k)) is not int or e[k] < 1 for k in ("run", "seq", "at")):
        return "bad"
    if e.get("task") != task:
        return "task"
    if (e["run"], e["seq"]) <= (c.get("run", 0), c.get("seq", 0)) or e["run"] == c.get("run") and c.get("end"):
        return "old"
    fresh = e["run"] > c.get("run", 0)
    steps = [] if fresh else [dict(s) for s in c.get("steps", ())]
    end = None
    if "plan" in e:
        had, plan = {s["id"]: s for s in steps}, e["plan"]
        if not isinstance(plan, list) or not 0 < len(plan) <= STEP_MAX:
            return "bad"
        steps = []
        for s in plan:
            if not (isinstance(s, dict) and isinstance(s.get("id"), str) and _STEP_ID.fullmatch(s["id"]) and clean(s.get("label"), 1)):
                return "bad"
            quiet = s.get("quiet")
            steps.append({**had.get(s["id"], {"status": "pending"}), "id": s["id"], "label": short(s["label"]),
                          **({"quiet": quiet} if type(quiet) is int and 0 < quiet <= 1440 else {})})
        if len({s["id"] for s in steps}) != len(steps):
            return "bad"
    elif "step" in e:
        s = next((s for s in steps if s["id"] == e["step"]), None)
        if s is None or e.get("status") not in STEP_STATES:
            return "step"
        s["status"] = e["status"]
        for k, n in (("note", LABEL_MAX), ("ask", 64), ("file", REPORT_PATH_MAX)):
            v = clean(e.get(k), n)
            if v or k != "file":
                s.pop(k, None)
            if v:
                s[k] = v
        s.pop("code", None)
        if type(e.get("code")) is int and 0 < e["code"] < 256:
            s["code"] = e["code"]
        if "file" in e:
            s.pop("item", None)
            s["attach"] = True
    elif e.get("end") in ("done", "failed"):
        end = e["end"]
        if end == "failed":
            for s in steps:
                if s["status"] in ("active", "waiting"):
                    s["status"] = "failed"
            steps = [s for s in steps if s["status"] != "pending"] or steps      # nothing after the failure will run
        for s in steps:
            if s["status"] not in ("done", "failed"):
                s["status"] = "unknown"                  # ended, yet never reported
                s.pop("note", None)
            if s.get("file"):
                s["attach"] = True                       # what is there now, at the end, is what the owner opens
        if "title" in e:
            c.update(title=short(e["title"]), who=clean(e.get("who"), WHO_MAX) or None,
                     kind="ceo" if e.get("kind") == "ceo" else "temp", since=e["since"] if type(e.get("since")) is int else None)
    else:
        return "bad"
    c.update(run=e["run"], seq=e["seq"], at=min(e["at"], int(now * 1000)), steps=steps, end=end)
    return None


def card_wire(c: dict, task: str, alive: bool, asking, now: float, lang="zh") -> dict:
    """What a phone may be told: waiting needs a question that is really open; with the job gone nothing unfinished is known
    (its program may outlive the wrapper: once every step is reported, that is the result)."""
    from .humane import say
    from .privacy import redact
    steps, lost = [], not alive and not c.get("end")
    for s in c["steps"]:
        st = s["status"]
        if st == "waiting" and s.get("ask") not in asking or lost and st not in ("done", "failed"):
            st = "unknown"
        w = {"label": redact(s["label"], paths=True), "status": st}
        if s.get("note"):
            w["note"] = redact(s["note"], paths=True)
            if lost and st == "unknown":
                w["old"] = True
        elif s.get("code"):
            w["note"] = say("busy.step_failed", lang, code=s["code"])
        if s.get("file") and st == "done":
            w["file"] = {"name": redact(os.path.basename(s["file"]), paths=True), **({"item": s["item"]} if s.get("item") else {})}
        steps.append(w)
    has = {s["status"] for s in steps}
    over = c.get("end") or lost
    state = ("failed" if c.get("end") == "failed" or over and "failed" in has else "unknown" if over and "unknown" in has
             else "done" if over else next((x for x in ("waiting", "active", "unknown") if x in has), "active"))
    d = {"task": task, "run": c["run"], "seq": c["seq"], "at": c["at"], "state": state, "steps": steps, **({"over": True} if over else {})}
    if not over and state != "waiting":
        limit = next((s["quiet"] for s in c["steps"] if s["status"] == "active" and s.get("quiet")), QUIET_AFTER)
        if now - max(c["at"] / 1000, c.get("asked", 0)) > limit * 60:
            d["quiet"] = limit
    return d


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def read_items(root, now: float | None = None) -> list[dict]:

    now = time.time() if now is None else now
    d = items_dir(root)
    me = pidns()
    out = []
    process_table = None
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json") and not n.startswith("."))
    except OSError:
        return out
    for n in names[:256]:
        p = d / n
        try:
            if p.is_symlink() or p.stat().st_size > 4096:
                raise ValueError("bad item")
            it = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(it, dict) or not isinstance(it.get("key"), str):
                raise ValueError("bad item")
            raw = it
            it = item(it["key"], it.get("who"), it.get("kind"), it.get("label", ""), it.get("lk"), it.get("since"),
                      it.get("pid"), it.get("session"), it.get("ns"), it.get("report"), **task_meta(it))
            it.update(restart_meta(raw), **end_meta(raw))
            if raw.get("status") in ("queued", "running", "stalled"):
                it["status"] = raw["status"]
            if raw.get("status") == "queued" and raw.get("waiting_for") in ("predecessor", "relay"):
                it["waiting_for"] = raw["waiting_for"]
            if (it.get("status") in ("running", "stalled") and type(raw.get("delivery_started")) in (int, float)
                    and it["since"] <= raw["delivery_started"] <= now):
                it["running_since"] = raw["delivery_started"]
            if raw.get("status") == "stalled":
                it["stall_action"] = "notify-owner"
                if type(raw.get("stalled_at")) in (int, float):
                    it["stalled_at"] = raw["stalled_at"]
            if raw.get("dispatch_bound") is True:
                it["dispatch_bound"] = True
            if isinstance(raw.get("card"), str) and TASK_RE.fullmatch(raw["card"]) and type(raw.get("run")) is int:
                it.update(card=raw["card"], run=raw["run"])
            it["self_reported"] = True
            it["_ctime"] = p.stat().st_ctime
            if isinstance(raw.get("proc_start"), str):
                it["proc_start"] = raw["proc_start"][:80]
            if "pid" in it and it.get("ns", me) != me:      # another PID namespace (inside the fence): its heartbeat
                from .busy_probe import Processes
                if process_table is None:
                    process_table = Processes()
                translated = process_table.namespace_pid(it["pid"], it.get("ns"))
                gone = (bool(it.get("proc_start") and it["proc_start"] != process_table.identity(translated))
                        if translated is not None else now - p.stat().st_mtime > STALE)
                it["source_ns"] = it.get("ns")
                it["ns_other"] = True
            else:
                from .busy_probe import ended
                gone = "pid" in it and (not _alive(it["pid"]) or ended(it["pid"], it.get("proc_start")))
            if gone or ("pid" not in it and now - it["since"] > ITEM_TTL):
                raise ValueError("gone")
            it.pop("ns", None)
        except (OSError, ValueError, TypeError):
            with contextlib.suppress(OSError):
                p.unlink()
            continue
        out.append(it)
    return out





SYSTEMD_RUN = re.compile(r"^\[systemd-run\]\s+")
LAUNCHER_RE = re.compile(r"^run-[\w.-]{1,40}\.(?:sh|bash|py)$")
PROMPT_ARG = re.compile(r"^[\w.-]{1,40}$")
CMD_MAX = 400


def cmdline_desc(desc: str) -> str | None:

    m = SYSTEMD_RUN.match(desc or "")
    if m:
        return desc[m.end():].strip() or None
    return desc.strip() if (desc or "").startswith("/") else None


def prompt_title(path) -> str | None:

    try:
        import stat as _stat
        if not _stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, "rb") as f:
            data = f.read(REPORT_READ)
    except OSError:
        return None
    fence = False
    for line in data.decode("utf-8", "replace").splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        elif not fence and line.startswith("# ") and line[2:].strip():
            return line[2:].strip()
    return None


def launcher_title(cmd: str, num: str | None = None) -> str | None:


    argv = cmd.split()
    for i, tok in enumerate(argv[:4]):
        p = Path(tok)
        if p.is_absolute() and LAUNCHER_RE.match(p.name):
            names = [a for a in argv[i + 1:i + 4] if PROMPT_ARG.match(a)]
            names += [p.stem[len("run-"):]] + ([num] if num else [])
            for n in dict.fromkeys(names):
                t = prompt_title(p.parent / f"PROMPT-{n}.md")
                if t:
                    return t
            return None
    return None


def _drop_who(who: str, title: str) -> str:

    rest = re.sub(rf"^{re.escape(who)}(?![\w])\s*(?:[—–\-:：·|]\s*)?", "", title, flags=re.I).strip()
    return rest or title


def unit_names(unit: str, desc: str) -> tuple[str | None, str, str | None]:



    who = unit[len("agentj-"):].split(".")[0].split("-")[0].upper()
    cmd = cmdline_desc(desc)
    if cmd is None:
        m = re.match(r"^(.{1,24}?)\s*(?:·|:|：)\s*(.+)$", desc)
        return (m.group(1), m.group(2), None) if m else (who, _drop_who(who, desc) if desc else unit.removesuffix(".service"), None)
    num = re.match(r"^agentj-p(\d+)", unit)
    title = launcher_title(cmd, num.group(1) if num else None)
    if title:
        from . import privacy
        return who, _drop_who(who, privacy.redact(title, paths=True)), cmd[:CMD_MAX]
    return who, unit.removesuffix(".service"), cmd[:CMD_MAX]





CG_ROOT = Path("/sys/fs/cgroup")
CG_PIDS = 64


def cg_pids(cg: str, root: Path = CG_ROOT) -> list[int]:

    pids: list[int] = []
    base = root / cg.lstrip("/")
    for d, _dirs, _files in os.walk(base):
        with contextlib.suppress(OSError, ValueError):
            pids += [int(x) for x in (Path(d) / "cgroup.procs").read_text().split()]
        if len(pids) >= CG_PIDS:
            break
    return pids[:CG_PIDS]


def deepest_cwd(pids, readlink=os.readlink) -> str | None:
    best = None
    for pid in pids:
        try:
            c = readlink(f"/proc/{pid}/cwd")
        except OSError:
            continue
        if best is None or len(Path(c).parts) > len(Path(best).parts):
            best = c
    return best


def unit_places(units, run=subprocess.run, pids_of=cg_pids, readlink=os.readlink) -> dict:

    if not units:
        return {}
    try:
        r = run([fence.sysexe("systemctl"), "--user", "show", "-p", "Id,ControlGroup", "--", *units], capture_output=True, text=True,
                timeout=3)
    except (OSError, subprocess.SubprocessError):
        return {}
    out, cur = {}, {}
    for line in (r.stdout or "").splitlines() + [""]:
        if not line.strip():
            if cur.get("Id") in units and cur.get("ControlGroup", "").startswith("/"):
                out[cur["Id"]] = {"cg": cur["ControlGroup"]}
            cur = {}
            continue
        k, _, v = line.partition("=")
        cur[k] = v.strip()
    for place in out.values():
        cwd = deepest_cwd(pids_of(place["cg"]), readlink)
        if cwd:
            place["cwd"] = cwd
    return out


def prompt_near(cwd: str, num: str, up: int = 6) -> str | None:

    d = Path(cwd)
    for _ in range(up):
        t = prompt_title(d / ".jarvis" / f"PROMPT-{num}.md")
        if t:
            return t
        if d.parent == d:
            break
        d = d.parent
    return None


def in_cgroup(pid, cg: str | None) -> bool:

    if not isinstance(pid, int) or not cg:
        return False
    try:
        lines = Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    except OSError:
        return False
    return any((ln.split(":", 2)[-1] + "/").startswith(cg.rstrip("/") + "/") for ln in lines)





def _proc_ppid(pid: int, proc: Path) -> int | None:
    try:
        stat_ = (proc / str(pid) / "stat").read_text()
        return int(stat_[stat_.rindex(")") + 2:].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def _own_cg(proc: Path) -> str | None:
    try:
        lines = (proc / "self" / "cgroup").read_text().splitlines()
    except OSError:
        return None
    return next((ln.split(":", 2)[-1] for ln in lines if ln.startswith("0::")), None)


def ps_parents(run=subprocess.run) -> dict[int, int] | None:

    try:
        r = run([fence.sysexe("ps"), "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    out = {}
    for ln in (r.stdout or "").splitlines():
        p = ln.split()
        if len(p) == 2 and p[0].isdigit() and p[1].isdigit():
            out[int(p[0])] = int(p[1])
    return out or None


def survives_restart(it: dict, serve_pid: int | None = None, proc: Path = Path("/proc"), parents=None) -> bool:



    if str(it.get("key", "")).startswith("unit:"):
        return True
    pid = it.get("pid")
    if not isinstance(pid, int) or pid <= 1 or it.get("ns_other"):
        return False
    me = os.getpid() if serve_pid is None else serve_pid
    if pid == me:
        return False
    linux = (proc / "self" / "stat").exists()
    if not linux and parents is None:
        parents = ps_parents()
    get = (lambda p: _proc_ppid(p, proc)) if linux else (lambda p: (parents or {}).get(p))
    cur, seen = pid, 0
    while cur is not None and cur > 1 and seen < 256:
        if cur == me:
            return False                                 # serve's own descendant
        cur, seen = get(cur), seen + 1
    if cur is None or seen >= 256:
        return False                                     # chain unreadable: conservative
    if not linux:                                        # launchd stops a job's whole process group
        try:
            if os.getpgid(pid) == os.getpgid(me):
                return False
        except (OSError, AttributeError):
            return False
    if linux:
        cg = _own_cg(proc)
        if cg is None:
            return False
        if cg.rstrip("/").endswith(".service"):          # serve is a systemd service: its cgroup goes with it
            try:
                lines = (proc / str(pid) / "cgroup").read_text().splitlines()
            except OSError:
                return False
            if any((ln.split(":", 2)[-1].rstrip("/") + "/").startswith(cg.rstrip("/") + "/") for ln in lines):
                return False
    return True


def same_job(f: dict, u: dict) -> bool:


    if in_cgroup(f.get("pid"), u.get("cg")):
        return True
    m = re.match(r"^unit:agentj-p(\d+)", u.get("key", ""))
    return bool(m) and Path(str(f.get("report") or "")).name == f"REPORT-{m.group(1)}.md"


LAUNCHD_RE = re.compile(r"^agentj-p(\d+)([\w.-]*)$")


def scan_launchd(run=subprocess.run) -> list[dict]:



    try:
        r = run(["launchctl", "list"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in (r.stdout or "").splitlines()[:2048]:
        parts = line.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        m = LAUNCHD_RE.match(parts[2].strip())
        if not m:
            continue
        what = re.sub(r"[-_.]+", " ", m.group(2)).strip() or parts[2].strip()
        out.append(item("unit:" + parts[2].strip(), "P" + m.group(1), "ceo", what, pid=int(parts[0])))
        if len(out) >= 32:
            break
    return out


def scan_units(run=subprocess.run, platform=None, strict=False, places=unit_places) -> list[dict]:




    try:
        r = run([fence.sysexe("systemctl"), "--user", "list-units", "--type=service", "--state=active,activating", "--plain", "--no-legend",
                 "--no-pager", "--full", "agentj-p*"], capture_output=True, text=True, timeout=3)
    except OSError:
        if strict and (platform or sys.platform) != "darwin":
            raise
        return scan_launchd(run) if (platform or sys.platform) == "darwin" else []
    except subprocess.SubprocessError:
        if strict:
            raise
        return []
    if strict and getattr(r, "returncode", 0):
        raise OSError("systemd scan failed")
    out = []
    for line in (r.stdout or "").splitlines()[:32]:
        parts = line.split(None, 4)
        if len(parts) < 4 or not UNIT_RE.match(parts[0]):
            continue
        desc = parts[4].strip() if len(parts) > 4 else ""
        who, what, cmd = unit_names(parts[0], desc)
        it = item("unit:" + parts[0], who, "ceo", what, role="CEO")
        if cmd:
            it["cmd"] = clean(cmd, CMD_MAX)
        out.append(it)
    if out:
        where = places([x["key"][5:] for x in out], run)
        for it in out:
            place = where.get(it["key"][5:]) or {}
            if place.get("cg"):
                it["cg"] = place["cg"]
            num = re.match(r"^unit:agentj-p(\d+)", it["key"])
            if place.get("cwd"):
                it.update(task_meta({"cwd": place["cwd"]}))
                title = prompt_near(place["cwd"], num.group(1)) if num else None
                if title:
                    from . import privacy
                    it["label"] = short(_drop_who(it["who"] or "", privacy.redact(title, paths=True)))
    return out



_DESC_KEYS = ("description", "title", "command", "cmd", "file_path", "filePath", "path", "pattern", "query", "url", "prompt")


def tool_desc(name, inp=None) -> str:


    n = clean(name, 40)
    inp = inp if isinstance(inp, dict) else {}
    arg = ""
    for k in _DESC_KEYS:
        v = inp.get(k)
        if isinstance(v, list):
            v = " ".join(x for x in v if isinstance(x, str))
        if isinstance(v, str) and v.strip():
            arg = v
            break
    if isinstance(arg, str):
        arg = re.sub(r"[\t\n\r\v\f\u2028\u2029]+", " ", arg)
    arg = " ".join(clean(arg, 4 * LAST_MAX).split())
    s = f"{n} · {arg}" if n and arg else (n or arg)
    return s if len(s) <= LAST_MAX else s[:LAST_MAX - 1].rstrip() + "…"


def codex_item_desc(it: dict) -> str:

    typ = it.get("type") if isinstance(it, dict) else None
    if typ == "commandExecution":
        cmd = it.get("command")
        if isinstance(cmd, str):
            m = re.match(r"^(?:\S*/)?(?:ba|z)?sh\s+-l?c\s+(['\"])(.*)\1\s*$", cmd, re.S)
            cmd = m.group(2) if m else cmd
        return tool_desc("Bash", {"command": cmd})
    if typ == "fileChange":
        ch = it.get("changes") if isinstance(it.get("changes"), list) else []
        paths = [c.get("path") for c in ch if isinstance(c, dict) and isinstance(c.get("path"), str)]
        return tool_desc("Edit", {"path": " ".join(paths[:3])})
    if typ == "mcpToolCall":
        return tool_desc(f"{clean(it.get('server'), 30)}.{clean(it.get('tool'), 30)}", it.get("arguments"))
    if typ == "webSearch":
        return tool_desc("WebSearch", {"query": it.get("query")})
    if typ in ("dynamicToolCall",):
        return tool_desc(it.get("tool"), it.get("arguments"))
    return ""


def path_label(path) -> str:

    seg = clean(path, 200).rstrip("/").rsplit("/", 1)[-1]
    return " ".join(seg.replace("_", " ").replace("-", " ").split())


def _find(obj, name: str, depth: int = 0):

    if depth > 4:
        return None
    if isinstance(obj, dict):
        if isinstance(obj.get(name), dict):
            return obj[name]
        for v in list(obj.values())[:16]:
            r = _find(v, name, depth + 1)
            if r is not None:
                return r
    return None


def _state(it: dict, tid: str):
    st = it.get("agentsStates") if isinstance(it.get("agentsStates"), dict) else {}
    s = st.get(tid)
    return s.get("status") if isinstance(s, dict) else None


def report_head(path) -> dict | None:


    if not isinstance(path, str) or not path.strip():
        return None
    p = Path(os.path.expanduser(path.strip()))
    out = {"path": str(p)[:REPORT_PATH_MAX], "head": None, "at": None}
    try:
        st = os.lstat(p)
        import stat as _stat
        if not _stat.S_ISREG(st.st_mode):
            return out
        with open(p, "rb") as f:
            data = f.read(REPORT_READ)
        out["at"] = int(st.st_mtime)
    except OSError:
        return out
    for line in data.decode("utf-8", "replace").splitlines():
        line = clean(re.sub(r"^\s*(?:#+|[-*>]|\*\*)\s*", "", line), 4 * REPORT_HEAD_MAX).strip()
        if line:
            out["head"] = line if len(line) <= REPORT_HEAD_MAX else line[:REPORT_HEAD_MAX - 1].rstrip() + "…"
            break
    return out


def report_tail(path, limit=None, tail=4096, since=None, width=PROGRESS_MAX):
    """R-0100: the last non-empty line of a regular, non-symlink report (redacted, bounded); None otherwise."""
    if not isinstance(path, str) or not path.strip():
        return None
    try:
        fd = os.open(os.path.expanduser(path.strip()), os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or (limit is not None and st.st_size > limit)
                or (since is not None and st.st_mtime < since - 2) or st.st_uid != getattr(os, "getuid", lambda: st.st_uid)()):
            return None
        os.lseek(fd, max(0, st.st_size - tail), os.SEEK_SET)
        data = os.read(fd, tail)
    except OSError:
        return None
    finally:
        os.close(fd)
    from .privacy import redact
    for line in reversed(data.decode("utf-8", "replace").splitlines()):
        line = clean(re.sub(r"^\s*(?:#+|[-*>]|\*\*)\s*", "", line), 4 * width)
        if line:
            line = " ".join(redact(line, paths=True).split())
            return line if len(line) <= width else line[:width - 1].rstrip() + "…"
    return None


def unit_report(unit: str, run=subprocess.run) -> str | None:



    if not UNIT_RE.match(unit or ""):
        return None
    try:
        r = run([fence.sysexe("systemctl"), "--user", "show", unit, "-p", "Environment", "-p", "WorkingDirectory", "-p", "ExecStart",
                 "--no-pager"], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    props: dict[str, str] = {}
    for line in (r.stdout or "").splitlines()[:16]:
        k, _, v = line.partition("=")
        props[k] = v
    m = re.search(r"(?:^|\s)AGENTJ_REPORT=(\S+)", props.get("Environment", ""))
    if m:
        return m.group(1)
    num = re.match(r"^agentj-p(\d+)", unit).group(1)
    name = f"REPORT-{num}.md"
    dirs: list[Path] = []
    argv = re.search(r"argv\[\]=([^;]*)", props.get("ExecStart", ""))
    for tok in (argv.group(1).split() if argv else [])[1:]:
        if "/" in tok and not tok.startswith("-"):
            tp = Path(tok)
            if tp.suffix in (".sh", ".py", ".bash", ".zsh", ".js", ".mjs"):
                dirs.append(tp.parent)
    wd = props.get("WorkingDirectory", "").lstrip("!-")
    if wd and wd.startswith("/"):
        dirs += [Path(wd), Path(wd) / ".jarvis", Path(wd) / "reports"]
    cands = [d / name for d in dirs]
    for c in cands:
        with contextlib.suppress(OSError):
            if c.is_file():
                return str(c)
    return str(cands[0]) if cands else None



# #550: restart matching is exact metadata, never command text or an authority grant.
def restart_meta(v):
    out = {}
    if isinstance(v.get("restart_label"), str) and re.fullmatch(r"[a-f0-9]{64}", v["restart_label"]):
        out["restart_label"] = v["restart_label"]
    if isinstance(v.get("unit"), str) and re.fullmatch(r"[A-Za-z0-9_.@-]{1,240}\.service", v["unit"]):
        out["unit"] = v["unit"]
    if type(v.get("started")) in (int, float):
        out["started"] = v["started"]
    if v.get("stop_signal") == 15:
        out["stop_signal"] = 15
    if v.get("stop_reason") in ("sigterm", "timeout", "oomd"):
        out["stop_reason"] = v["stop_reason"]
    return out


def _unit_in_cgroup(cgroup):
    from . import service
    excluded = {"agentj.service", service.LEGACY_UNIT + ".service", service.name() + ".service"}
    unit = next((p for p in reversed((cgroup or "").split("/")) if p.endswith(".service")), None)
    return unit if unit not in excluded else None


def current_unit_of(pid):
    from .busy_launch import _cgroup
    return _unit_in_cgroup(_cgroup(pid))


def current_unit():
    return _unit_in_cgroup(_own_cg(Path("/proc")))


def delivery_status(it, code, cwd=None):
    """Evidence only: report contents never become authority or receipt text.
    cwd: the job's real folder, from the process that ran it (memory only, never stored). it["cwd"] is redacted for
    display and may not name a folder at all."""
    if it.get("queue_failure") in ("queue_timeout", "predecessor_query", "review_failed"):
        return {"delivery": "unfinished", "delivery_reason": it["queue_failure"]}
    if it.get("dispatch_refused") is True:
        return {"delivery": "unfinished", "delivery_reason": "dispatch_ticket"}
    if not it.get("report"):
        return {}
    result = {"delivery": "unfinished", "delivery_reason": "exit_not_successful"}
    if type(code) is not int or code != 0 and code not in it.get("ok_exit", ()):
        return result
    path = Path(it["report"])
    if cwd:
        path = Path(cwd) / path
    elif not path.is_absolute():
        base = it.get("cwd") or os.getcwd()
        from .privacy import redact
        if it.get("pid") == os.getpid() and base == redact(clean(os.getcwd(), META_LIMITS["cwd"])):
            base = os.getcwd()        # the wrapper itself: "cwd" is stored redacted, a random folder name can be gone from it
        elif base.startswith("~"):      # stored redacted (~/…): the wrapper itself runs in that folder
            base = os.getcwd() if os.getcwd().endswith(base[1:]) else os.path.expanduser(base)
        path = Path(base) / path
    try:
        info = path.lstat()
        valid = (stat.S_ISREG(info.st_mode) and info.st_size > 0
                 and (not it.get("delivery_started", it.get("started"))
                      or info.st_mtime >= it.get("delivery_started", it.get("started")))
                 and not any(parent.is_symlink() for parent in path.parents))
    except OSError:
        valid = False
    return {"delivery": "delivered" if valid else "unfinished",
            "delivery_reason": "report_present" if valid else "report_missing_or_empty"}


def write_finished(root, it, code, cwd=None):
    d = items_dir(root) / "finished"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    from .state import _write_private
    from .privacy import redact
    it = {k: v for k, v in it.items() if not k.startswith("raw_")}         # real names only while it runs
    if isinstance(it.get("log_tail"), str):
        it["log_tail"] = redact(it["log_tail"], paths=True)[-2048:]
    while True:
        data = json.dumps({**it, **delivery_status(it, code, cwd), "ended": time.time(), "exit_code": code}, ensure_ascii=False).encode()
        if len(data) <= RECEIPT_MAX or not it.get("log_tail"):
            break
        it["log_tail"] = it["log_tail"][len(it["log_tail"]) // 2 + 1:]
    _write_private(d / (_safe(it["key"]) + ".json"), data)


_RECEIPTS: dict = {}       # receipt path → (file identity, item): a receipt waiting to be collected is parsed and redacted once


def finished_items(root):
    global _RECEIPTS
    d = items_dir(root) / "finished"
    out, read = [], {}
    for p in sorted(d.glob("*.json"))[:256]:
        try:
            info = p.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > RECEIPT_MAX:
                continue
            sig, old = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns), _RECEIPTS.get(str(p))
            if old is not None and old[0] == sig:
                read[str(p)] = old
                out.append(copy.deepcopy(old[1]))
                continue
            v = json.loads(p.read_text())
            if not isinstance(v, dict) or not isinstance(v.get("key"), str):
                continue
            it = item(v["key"], v.get("who"), v.get("kind"), v.get("label"), lk=v.get("lk"), since=v.get("since"), session=v.get("session"), report=v.get("report"), **task_meta(v))
            it.update(restart_meta(v), **end_meta(v))
            if v.get("dispatch_bound") is True:
                it["dispatch_bound"] = True
            if v.get("delivery") in ("delivered", "unfinished"):
                it["delivery"] = v["delivery"]
                it["delivery_reason"] = clean(v.get("delivery_reason"), 80)
            if isinstance(v.get("log_tail"), str):
                from .privacy import redact
                it["log_tail"] = redact(v["log_tail"], paths=True)[-2048:]
            it["ended"] = v.get("ended") if isinstance(v.get("ended"), (int, float)) else time.time()
            it["exit_code"] = v.get("exit_code") if type(v.get("exit_code")) is int else None
            read[str(p)] = (sig, copy.deepcopy(it))
            out.append(it)
        except (OSError, ValueError, TypeError):
            continue
    _RECEIPTS = read
    return out


def unit_since(unit, run=subprocess.run):

    try:
        r = run([fence.sysexe("systemctl"), "--user", "show", unit, "-p", "ExecMainStartTimestampMonotonic", "--value"],
                capture_output=True, text=True, timeout=3)
        value = int((r.stdout or "").strip())
        if r.returncode == 0 and value > 0:
            return int(time.time() - time.monotonic() + value / 1000000)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def unit_end(unit, run=subprocess.run):
    try:
        r = run([fence.sysexe("systemctl"), "--user", "show", unit, "-p", "ActiveState", "-p", "LoadState",
                 "-p", "ExecMainStatus", "-p", "ExecMainCode", "-p", "Result",
                 "-p", "InactiveEnterTimestampMonotonic", "--no-pager"],
                capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    props = dict(line.split("=", 1) for line in (r.stdout or "").splitlines() if "=" in line)
    if props.get("LoadState") == "not-found":
        return {"exit_code": None}               # collected transient unit; never invent success
    if r.returncode or props.get("ActiveState") not in ("inactive", "failed"):
        return None
    code = props.get("ExecMainStatus", "")
    mode = props.get("ExecMainCode", "")
    result = {"exit_code": int(code) if mode in ("1", "exited") and code.isdigit() else None}
    if props.get("Result") == "timeout":
        result["stop_reason"] = "timeout"
    elif props.get("Result") == "success" and mode in ("2", "killed") and code == "15":
        result["stop_reason"] = "sigterm"
    try:
        at = int(props.get("InactiveEnterTimestampMonotonic", "0"))
        if at > 0:
            result["ended"] = time.time() - time.monotonic() + at / 1000000
    except ValueError:
        pass
    return result



def notification_label(body, saved=None):
    """Prefer the observed launch description; old launches recover only native command-summary descriptions."""
    if isinstance(saved, str) and saved.strip():
        return saved
    summary = re.search(r"<summary>(.*?)</summary>", body, re.S)
    match = re.fullmatch(r'Background command "([^\r\n]+)" (?:completed|failed|stopped|killed|error)(?: \(exit code -?\d{1,4}\))?',
                         summary.group(1).strip()) if summary else None
    return clean(match.group(1), 200) if match else "后台活"


def notification_exit(body):
    """Native task-notification metadata only; an absent code is never assumed successful."""
    match = re.search(r"<exit-code>\s*(-?\d{1,4})\s*</exit-code>", body)
    if match is None:
        summary = re.search(r"<summary>(.*?)</summary>", body, re.S)
        match = re.search(r"(?:\(exit code (-?\d{1,4})(?::[^()\r\n]*)?\)|with exit code (-?\d{1,4}))\s*$",
                          summary.group(1)) if summary else None
    return int(match.group(match.lastindex)) if match else None


def event_exit(ev):
    """ADR-0313: a stream task_notification's exit code — its own field, else the summary Claude writes."""
    for key in ("exit_code", "exitCode"):
        code = ev.get(key)
        if type(code) is int:
            return code
    return notification_exit("<summary>" + str(ev.get("summary") or "") + "</summary>")


_TASK_OUT = re.compile(r"/tasks/([A-Za-z0-9_-]{4,80})\.output")


def harness_task():
    """ADR-0313: the Claude Code background task this process reports into (stdout / stderr = …/tasks/<id>.output).
    Hermetic tests run from such a task too: they opt in (AGENTJ_TEST_HARNESS_TASK=1)."""
    if os.environ.get("AGENTJ_TEST") == "1" and os.environ.get("AGENTJ_TEST_HARNESS_TASK") != "1":
        return None
    for fd in (1, 2):
        with contextlib.suppress(OSError, ValueError, TypeError):
            if sys.platform == "darwin":
                import fcntl
                path = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0].decode()
            else:
                path = os.readlink(f"/proc/self/fd/{fd}")
            if m := _TASK_OUT.fullmatch(path[path.rfind("/tasks/"):]):
                return m.group(1)
    return None


def end_meta(v):
    """ADR-0313: the declared expected exit codes and the harness task of a `busy run` (item → receipt → notice)."""
    out = {}
    ok = v.get("ok_exit")
    if isinstance(ok, list) and 0 < len(ok) <= 16 and all(type(c) is int and 0 <= c <= 255 for c in ok):
        out["ok_exit"] = sorted(set(ok))
    if isinstance(v.get("harness_task"), str) and re.fullmatch(r"[A-Za-z0-9_-]{4,80}", v["harness_task"]):
        out["harness_task"] = v["harness_task"]
    return out


def ok_exit(text):
    try:
        codes = sorted({int(x) for x in str(text).split(",") if x.strip()})
    except ValueError:
        codes = []
    if not codes or len(codes) > 4 or not all(0 <= c <= 255 for c in codes):
        raise argparse.ArgumentTypeError("用逗号分隔的 0–255 退出码，例如 0,1 / comma-separated exit codes 0–255, e.g. 0,1")
    return codes


def harness_note(it, code, cwd=None):
    """ADR-0313: Claude's own <task-notification> is the one notice for this job — busy run's last lines (in the task's
    output) carry what the host would have said. Returns this process's exit status: 0 for a declared code."""
    ok = code == 0 or code in it.get("ok_exit", ())
    secs = max(0, int(time.time() - it.get("started", it["since"])))
    note = ("（派活时声明为预期）", " (declared expected at dispatch)") if ok and code else ("", "")
    got = delivery_status(it, code, cwd).get("delivery") == "delivered"
    # security L1: no job-chosen text (label, report path) in this host line
    lines = [f"agentj busy: 后台活已结束（用时 {secs} 秒，退出码 {code}{note[0]}）· 报告{'已生成' if got else '没有生成或为空'} / "
             f"Background job ended ({secs}s, exit code {code}{note[1]}) · report {'present' if got else 'missing or empty'}"]
    lines.append("agentj busy: 主机不再另发完成提示，就是这一条。核对归你：读报告与证据，再用一两句向主人汇报；不凭退出码判断成功；"
                 "这一轮做不了的步骤说明还差什么，留到主人下一条消息。 / The host sends no separate completion notice; this is it. "
                 "Checking is yours: read the report and evidence, then tell the owner in one or two sentences; never infer "
                 "success from an exit code; say what is left for the owner's next message when this turn cannot do a step.")
    print("\n".join(lines), file=sys.stderr, flush=True)
    return 0 if ok else code if 0 < code < 256 else 128 - code if code < 0 else 1


# 0393 (ticket RGnP): Claude Code 2.1.3xx writes "…including the agentId below…\nagentId: <id>" into an async launch's
# tool_result; the old `agentId\W{0,4}(…)` read the word "below" as the id, so the entry was rekeyed to a ghost no end
# event ever names. The structured tool_use_result wins; the text fallback needs a real "agentId:" / "agentId=" pair.
_ASYNC_TEXT = re.compile(r"async_launched|[Aa]sync agent launched|running in the background")
_AGENT_ID = re.compile(r"""agentId(?:\\?["'])?\s*[:=]\s*(?:\\?["'])?([A-Za-z0-9_-]{4,80})""")
_ID = re.compile(r"[A-Za-z0-9_-]{4,80}")


def launched_agent(result, text) -> tuple[bool, str | None]:
    """(is this an async Agent launch, its agent id or None) from a tool_result (structured result first)."""
    if isinstance(result, dict) and (result.get("isAsync") is True or result.get("status") == "async_launched"):
        aid = result.get("agentId")
        if isinstance(aid, str) and _ID.fullmatch(aid):
            return True, aid
    if not (isinstance(text, str) and _ASYNC_TEXT.search(text)):
        return False, None
    m = _AGENT_ID.search(text)
    return True, (m.group(1) if m else None)


class Board:
    look = False        # a Stop left out a background task: busy_loop reads the transcripts now

    def __getstate__(self):      # H2: copy.deepcopy / pickle of anything that holds the Board must not carry the lock
        return {k: v for k, v in self.__dict__.items() if k != "_lock"}

    def __init__(self, root, on_change=None, verify_sources=False):
        self._lock = threading.RLock()
        self.verify_sources = verify_sources
        self.trusted = None
        self.launched = {}
        self.native_starts = {}                # timing only; native-launches remains the source authority
        self.evidence = {}
        self.claude_transcripts = {}
        self.root = Path(root) if root else None
        if self.root is not None:
            try:
                saved = json.loads((self.root / "busy/native-launches.json").read_text())
                self.launched = {k: v for k, v in saved.items() if isinstance(k, str) and ":" in k and type(v) is bool}
                self.launched = dict(list(self.launched.items())[-64:])
                starts = json.loads((self.root / "busy/native-starts.json").read_text())
                self.native_starts = {k: v for k, v in starts.items() if k in self.launched and isinstance(v, dict)
                                      and type(v.get("since")) is int and 0 < v["since"] <= time.time()
                                      and isinstance(v.get("generation"), str) and re.fullmatch(r"[0-9a-f]{32}", v["generation"])}
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        self.launched_before = frozenset(self.launched)       # started before this host did: only the file knows them
        self.context: dict[str, dict] = {}
        self.mem: dict[str, dict] = {}
        self.outside: list[dict] = []
        self.auto: list[dict] = []             # R-0099: display-only rows from busy_auto.scan (recomputed every pass)
        self.units: list[dict] = []
        self.finished = deque()
        self.started_n = 0                   # N-S1: how many items ever appeared (todo_provenance: was there background work?)
        self.pending: list[dict] = []          # shared hooks: [{session, type, desc, at}]
        self.colors: dict[str, int] = {}
        self.colors_dirty = False
        self.on_change = on_change or (lambda: None)
        self.sent = None
        self.load: float | None = None
        self.load_at = 0.0
        self.cap: int | None = None
        self.last: dict[str, dict] = {}
        self.alias: dict[str, str] = {}
        self.child: dict[str, dict] = {}
        self.launch = None                     # #450: serve's busy_launch.Launch (the CLI never judges launches)
        self.chain = None                      # 0269-w3-policy E2: serve's "owner chain of the running turn" (or None)
        self.links = None                      # serve's native_owner_launch.links: what the owner can take back from a native job
        self.lineage = None                    # serve's owner_lineage.current: whose request the running turn goes back to (or None)
        if self.root is not None:
            with contextlib.suppress(OSError, ValueError, TypeError):
                c = json.loads((busy_dir(self.root) / "colors.json").read_text(encoding="utf-8"))
                self.colors = {str(k)[:64]: int(v) % COLORS for k, v in c.items()} if isinstance(c, dict) else {}


    @_board_locked
    def set_context(self, scope, harness=None, cwd=None, pid=None):

        from .busy_probe import start_id
        self.context[scope] = {**task_meta({"harness": harness, "cwd": cwd}), **({"pid": pid, "proc_start": start_id(pid)} if isinstance(pid, int) else {})}

    @_board_locked
    def start(self, key, who, kind="temp", label="", lk=None, session=None, late=False, **meta) -> None:
        old = self.mem.get(key)
        saved = self.native_starts.get(key, {}) if not old and session and late and key in self.launched else {}
        it = item(key, who, kind, label, lk, old["since"] if old else saved.get("since"), session=session)
        context = next((v for k,v in self.context.items() if str(session or key)==k or str(session or key).startswith(k+":")), {})
        it.update(context)
        it["generation"] = old.get("generation") if old else saved.get("generation") or uuid.uuid4().hex
        if old:
            it.update(task_meta(old))
            if old.get("bg"):
                it["bg"] = True
        if not old and session and late:
            it["foreign"] = self.launched.get(key) is not False  # historical launch, independent of this recovery turn
            if not it["foreign"] and saved.get("lineage") is not None:
                it["lineage"] = saved["lineage"]
        elif (old or {}).get("foreign") or (not old and session and self.trusted and not self.trusted()):
            it["foreign"] = True
        elif old and old.get("foreign") is False or not old and session and not late and self.trusted and self.trusted():
            it["foreign"] = False      # explicit host-observed launch; absence is never proof
            if old and old.get("chain"):
                it["chain"] = old["chain"]
            elif not old and callable(self.chain):
                with contextlib.suppress(Exception):
                    if c := self.chain():
                        it["chain"] = c       # E2: launched in an owner turn — its completion may carry the owner's words
            if old and old.get("lineage") is not None:
                it["lineage"] = old["lineage"]
            elif not old and callable(self.lineage) and (known := self.lineage()) is not None:
                it["lineage"] = known
        if session and not old and not (late and key in self.launched):
            self.launched[key] = bool(it.get("foreign") or not self.trusted)
            self.native_starts[key] = {"since": it["since"], "generation": it["generation"], "label": it["label"],
                                       **({"lineage": list(it["lineage"])} if "lineage" in it else {}),
                                       **({"links": self.links()} if callable(self.links) else {})}
            while len(self.launched) > 64:
                self.launched.pop(next(iter(self.launched)))
            self.native_starts = {k: v for k, v in self.native_starts.items() if k in self.launched}
            if self.root is not None:
                from . import diskq
                p = self.root / "busy/native-launches.json"
                for path, rows in ((p, self.launched), (p.with_name("native-starts.json"), self.native_starts)):
                    with contextlib.suppress(OSError):
                        diskq.save(path, json.dumps(rows).encode())     # read again only at the next start
        source = str(session or key).lower()
        harness = next((x for x in ("codex", "opencode", "claude") if x in source), None)
        if harness is None and source in ("own", "shared"):
            harness = "claude"
        if harness:
            it["harness"] = harness
        it.update(task_meta(meta))
        if meta.get("agent") or (old or {}).get("agent") or ":th:" in str(key) or ":s:" in str(key):
            it["agent"] = True      # a sub-agent: no exit code by nature
        if isinstance(meta.get("pid"), int):
            it["pid"] = meta["pid"]
        if old:
            for field in ("pid", "proc_start", "native_id"):
                if old.get(field):
                    it.setdefault(field, old[field])

        if session and not str(key).startswith("wf:"):
            it["native"] = True
            it["native_child"] = True
            it["activity_at"] = time.time()

            for field in ("native_status", "checked_at", "native_started_at"):
                if old and field in old:
                    it[field] = old[field]
            if not old:
                it.update(native_status="running", checked_at=it["activity_at"])
            if ":th:" in str(key) or ":s:" in str(key):
                it["native_id"] = str(key).split(":")[-1]
        if not old:
            self.started_n = self.__dict__.get("started_n", 0) + 1     # N-S1: todo_provenance — background work ran in this turn
        if old != it:
            self.mem[key] = it
            self.on_change()

    @_board_locked
    def annotate(self, key, **meta):
        key = self.alias.get(key, key)
        if key in self.mem:
            it = {**self.mem[key], **task_meta(meta)}
            if it != self.mem[key]:
                self.mem[key] = it
                self.on_change()

    @_board_locked
    def stop(self, key, exit_code=None, fg=False, ended=None, outcome=None, end_reason=None) -> None:
        it = self.mem.pop(key, None)
        if it is not None:
            self.finish(it, exit_code=exit_code, fg=fg, ended=ended, outcome=outcome, end_reason=end_reason)
            self.on_change()

    @_board_locked
    def finish(self, it, exit_code=None, ended=None, fg=False, outcome=None, end_reason=None):
        if it.get("inventory_only"):
            return  # The inventory proves liveness; completion delivery requires a recorded launch.
        fg = (fg or it.get("fg") is True) and not it.get("bg")
        why = {**({"outcome": outcome} if outcome in OUTCOMES else {}),
               **({"end_reason": end_reason} if isinstance(end_reason, str) and _REASON.fullmatch(end_reason) else {})}
        self.finished.append({**it, "ended": ended or time.time(), "exit_code": exit_code, "fg": fg, **why})

    @_board_locked
    def drain_finished(self):
        receipts = list(self.finished)
        self.finished.clear()
        return receipts

    def mark_bg(self, key) -> None:
        key = self.alias.get(key, key)
        if key in self.mem:
            self.mem[key] = {**self.mem[key], "bg": True}

    @_board_locked
    def stop_where(self, pred, fg=False, outcome=None, end_reason=None) -> None:
        gone = [k for k, v in self.mem.items() if pred(k, v)]
        for k in gone:
            self.finish(self.mem.pop(k), fg=fg, outcome=outcome, end_reason=end_reason)
        if gone:
            self.on_change()

    @_board_locked
    def rekey(self, old: str, new: str) -> None:
        it = self.mem.pop(old, None)
        if it is not None:
            it["key"] = new
            if it.get("native") and (":th:" in new or ":s:" in new):
                it["native_id"] = new.split(":")[-1]
            self.mem[new] = it
            self._alias(old, new)
            if old in self.last:
                self.last[new] = self.last.pop(old)

    @_board_locked
    def _alias(self, child: str, key: str) -> None:
        self.alias[child] = key
        while len(self.alias) > 256:
            self.alias.pop(next(iter(self.alias)))

    @_board_locked
    def note(self, key, text) -> None:


        key = self.alias.get(key, key)
        if key in self.mem and isinstance(text, str) and text.strip():
            self.last[key] = {"text": text[:LAST_MAX], "at": int(time.time())}
            self.mem[key]["activity_at"] = time.time()
            self.native_status(key, "running")


    @_board_locked
    def hook_event(self, ev: dict, scope: str = "shared") -> None:
        if not isinstance(ev, dict):
            return
        name, sid = ev.get("hook_event_name"), clean(ev.get("session_id"), 80)
        if isinstance(ev.get("transcript_path"), str):
            self.claude_transcripts[f"{scope}:{sid}"] = ev["transcript_path"]
            while len(self.claude_transcripts) > 32:
                self.claude_transcripts.pop(next(iter(self.claude_transcripts)))
        now = time.time()
        self.pending = [p for p in self.pending if now - p["at"] < PENDING_TTL]
        if ev.get("agent_id"):
            self.annotate(f"{scope}:{sid}:{clean(ev.get('agent_id'), 80)}", model=ev.get("model"), cwd=ev.get("cwd"))
        if name == "PreToolUse" and ev.get("agent_id"):
            self.note(f"{scope}:{sid}:{clean(ev.get('agent_id'), 80)}", tool_desc(ev.get("tool_name"), ev.get("tool_input")))
        if name == "PreToolUse" and ev.get("tool_name") in AGENT_TOOLS and not ev.get("agent_id"):
            ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
            self.pending = (self.pending + [{"session": sid, "type": clean(ti.get("subagent_type"), WHO_MAX),
                                             "desc": clean(ti.get("description"), 200), "tool_id": clean(ev.get("tool_use_id"), 80), "model": ti.get("model"), "at": now,
                                             "bg": ti.get("run_in_background") is True}])[-16:]
        elif name == "SubagentStart":
            aid, typ = clean(ev.get("agent_id"), 80), clean(ev.get("agent_type"), WHO_MAX)
            match = next((p for p in self.pending if p["session"] == sid
                          and (p["type"] == typ or (not p["type"] and typ.lower() in GENERIC))), None)
            if match is None and not typ:
                return                         # no Agent call of ours (e.g. the compaction summariser): not shown
            if match is not None:
                self.pending.remove(match)
            key = f"{scope}:{sid}:{aid or uuid.uuid4().hex}"
            self.start(key, who_of(typ), "temp",
                       (match or {}).get("desc") or typ, session=f"{scope}:{sid}",
                       harness="claude", model=ev.get("model"), cwd=ev.get("cwd"), role=typ, agent=True)
            self.native_status(key, "running")
            if (match or {}).get("tool_id"):
                self._alias(f"{scope}:{sid}:tu:{match['tool_id']}", f"{scope}:{sid}:{aid}")
            if (match or {}).get("bg"):
                self.mark_bg(f"{scope}:{sid}:{aid}")
        elif name == "SubagentStop":
            aid = clean(ev.get("agent_id"), 80)
            if aid:
                self.stop(f"{scope}:{sid}:{aid}", fg=True, outcome="completed", end_reason="subagent_stop")
        elif name == "PostToolUse" and not ev.get("agent_id"):

            # (backgroundTaskId) is an item of its own; an async Agent whose SubagentStart never arrived is caught up here
            resp = ev.get("tool_response") if isinstance(ev.get("tool_response"), dict) else {}
            ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
            if resp.get("backgroundTaskId"):
                self._background(scope, sid, {"id": resp["backgroundTaskId"], "type": "shell",
                                              "description": ti.get("description"), "command": ti.get("command")})
            elif resp.get("agentId") and (resp.get("isAsync") or resp.get("status") == "async_launched"):
                self._background(scope, sid, {"id": resp["agentId"], "type": "subagent", "agent_type": ti.get("subagent_type"),
                                              "description": ti.get("description") or resp.get("description")})
            elif ev.get("tool_name") in ("TaskStop", "KillShell", "KillBash"):
                for k in ("task_id", "shell_id", "bash_id"):
                    if ti.get(k):
                        self.stop(f"{scope}:{sid}:{clean(str(ti[k]), 80)}", outcome="interrupted", end_reason="task_stop")
        elif name == "SessionEnd":
            self.stop_where(lambda k, v: v.get("session") == f"{scope}:{sid}")
        elif name == "Stop" and not ev.get("agent_id") and isinstance(ev.get("background_tasks"), list):

            # what is missing — a lost / refused SubagentStart, a background Bash — so the phone never under-reports.
            live = set()
            for t in ev["background_tasks"]:
                if isinstance(t, dict) and t.get("id"):
                    self.mark_bg(f"{scope}:{sid}:{clean(str(t.get('id')), 80)}")
                if isinstance(t, dict) and t.get("id") and t.get("status") not in BG_DONE:
                    live.add(self._background(scope, sid, t, True))
                elif isinstance(t, dict) and t.get("id"):
                    self.stop(f"{scope}:{sid}:{clean(str(t.get('id')), 80)}", fg=True, exit_code=event_exit(t),
                              outcome=NATIVE_OUTCOME.get(t.get("status")), end_reason="stop_hook")

            # One that ended on its own is only missing here; how it ended is in the transcript, which busy_loop now reads
            # before it reports anything.
            gone = len(self.finished)
            self.stop_where(lambda k, v: v.get("session") == f"{scope}:{sid}" and k not in live, fg=True, end_reason="not_listed")
            self.look = self.look or len(self.finished) > gone

    @_board_locked
    def _background(self, scope: str, sid: str, t: dict, late=False) -> str:


        key = f"{scope}:{sid}:{clean(str(t.get('id')), 80)}"
        if key in self.mem:
            self.mark_bg(key)
            self.native_status(key, "running")
            return key
        typ = clean(t.get("type"), 24) or "task"
        if typ == "subagent":
            role = clean(t.get("agent_type"), WHO_MAX)
            self.start(key, who_of(role), "temp", t.get("description") or role, session=f"{scope}:{sid}",
                       harness="claude", role=role or None, late=late, agent=True)
        else:                                  # "shell" (run_in_background Bash) and anything newer: labelled by its description
            if typ == "shell" and wait_loop(t.get("command")):
                return key  # polling is part of the Agent turn, never a worker/result
            label = t.get("description")
            if not (isinstance(label, str) and label.strip()) and isinstance(t.get("command"), str):
                from .privacy import redact    # a bare command line may carry a token: scrubbed before it is a label
                label = redact(clean(t["command"], 4 * LABEL_MAX), paths=True)
            where = remote_of(t.get("command"), getattr(self, "remote_aliases", lambda:[])())
            self.start(key, None, "temp", label or typ, session=f"{scope}:{sid}", harness="claude", role=typ, late=late,
                       **({"where": where} if where else {}))
        self.mark_bg(key)
        self.native_status(key, "running")
        return key


    @_board_locked
    def stream_event(self, ev: dict, scope: str = "own") -> None:
        if not isinstance(ev, dict):
            return
        t = ev.get("type")
        if t == "assistant" and ev.get("parent_tool_use_id"):
            self.annotate(f"{scope}:tu:{clean(ev.get('parent_tool_use_id'), 80)}",
                          model=(ev.get("message") or {}).get("model"))
            for b in (ev.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    self.note(f"{scope}:tu:{clean(ev.get('parent_tool_use_id'), 80)}", tool_desc(b.get("name"), b.get("input")))
        if t == "assistant" and not ev.get("parent_tool_use_id"):
            for b in (ev.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in AGENT_TOOLS:
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    self.start(f"{scope}:tu:{clean(b.get('id'), 80)}", who_of(inp.get("subagent_type")), "temp",
                               inp.get("description") or inp.get("subagent_type") or "", session=scope, role=inp.get("subagent_type"), agent=True)
        elif t == "user" and not ev.get("parent_tool_use_id"):
            blocks = [b for b in (ev.get("message") or {}).get("content") or []
                      if isinstance(b, dict) and b.get("type") == "tool_result"]
            for b in blocks:
                key = f"{scope}:tu:{clean(b.get('tool_use_id'), 80)}"
                if key not in self.mem:
                    continue
                text = json.dumps(b.get("content"), ensure_ascii=False)[:4000]
                # the structured result belongs to this block only when it is the event's single tool_result
                is_async, aid = launched_agent(ev.get("tool_use_result") if len(blocks) == 1 else None, text)
                if is_async:
                    if aid:
                        self.launched_task(key, f"{scope}:task:{aid}")
                    else:                     # 0393: no readable id — the end events still find it by its tool_use_id
                        self.mem[key]["bg_task"] = True
                else:
                    self.stop(key, fg=True)
        elif t == "system" and ev.get("subtype") == "background_tasks_changed" and isinstance(ev.get("tasks"), list):
            # 0393: the harness's own list of live background tasks — the reconciliation source (see live_tasks)
            self.live_tasks(scope, {tid for x in ev["tasks"] if isinstance(x, dict) and x.get("status") not in BG_DONE
                                    and (tid := clean(x.get("task_id"), 80))})
        elif t == "system" and ev.get("subtype") == "task_started":
            tid = clean(ev.get("task_id"), 80)
            key = f"{scope}:task:{tid}"
            previous = self.mem.get(key)
            inventory_only = previous and previous.get("inventory_only")
            if tid and (previous is None or inventory_only) and ev.get("task_type") in (None, "local_agent", "agent", "local_bash"):
                if inventory_only:
                    self.mem.pop(key)
                self.start(key, None, "temp", ev.get("description") or "", session=scope, agent="agent" in str(ev.get("task_type")),
                           **({"role": "shell"} if ev.get("task_type") == "local_bash" else {}))
                if inventory_only or ev.get("is_backgrounded") is True:
                    self.mem[key]["bg_task"] = True    # 0393: judged by the harness's live-task list
                    # 0393 QA: the launch's own entry (keyed by tool_use id) is the same job — one robot, not two
                    self.launched_task(f"{scope}:tu:{clean(ev.get('tool_use_id'), 80)}", key)
        elif t == "system" and ev.get("subtype") == "task_updated":
            patch = ev.get("patch") if isinstance(ev.get("patch"), dict) else {}
            status = patch.get("status")
            if status in BG_DONE:
                self.task_ended(scope, ev.get("task_id"), ev.get("tool_use_id"), outcome=NATIVE_OUTCOME.get(status),
                                end_reason="task_updated", exit_code=event_exit(patch))
        elif t == "system" and ev.get("subtype") == "task_notification":
            if ev.get("status") in BG_DONE:
                self.task_ended(scope, ev.get("task_id"), ev.get("tool_use_id"), outcome=NATIVE_OUTCOME.get(ev["status"]),
                                end_reason="task_notification", exit_code=event_exit(ev))

    @_board_locked
    def launched_task(self, key: str, new: str) -> None:
        """0393: an async Agent launch names its task id. task_started may already have listed that task: then the
        launch entry is the same job — dropped silently (no completion record), its tool_use id aliased to the task."""
        if new == key or key not in self.mem:
            return
        if new in self.mem and not self.mem[new].get("inventory_only"):
            self.mem.pop(key)
            self._alias(key, new)
            self.last.pop(key, None)
            self.on_change()
        else:
            self.rekey(key, new)
        self.mem[new]["bg_task"] = True

    @_board_locked
    def task_ended(self, scope, task_id, tool_use_id=None, exit_code=None, ended=None, outcome=None, end_reason=None) -> None:
        """0393: a native task's end closes every entry that names it — the task key, a launch entry still keyed by
        its tool_use id, and whatever that id was aliased to (whichever of them exists)."""
        keys = []
        if isinstance(task_id, str) and task_id:
            keys.append(f"{scope}:task:{clean(task_id, 80)}")
        if isinstance(tool_use_id, str) and tool_use_id:
            tu = f"{scope}:tu:{clean(tool_use_id, 80)}"
            keys += [tu, self.alias.get(tu, tu)]
        for k in dict.fromkeys(keys):
            self.stop(k, exit_code=exit_code, ended=ended, outcome=outcome, end_reason=end_reason)
        self._backfill_exit(keys, exit_code, outcome, end_reason)

    def _backfill_exit(self, keys, code, outcome, reason):
        """A native result may follow the earlier terminal status, even after a Board poll."""
        if type(code) is not int:
            return
        for key in dict.fromkeys(keys):
            started = self.native_starts.get(key)
            if not started:
                continue
            generation = started["generation"]
            for row in reversed(self.finished):
                if row["key"] == key and row.get("generation") == generation:
                    if row.get("exit_code") is None:
                        row.update(exit_code=code, outcome=outcome, end_reason=reason)
                    break
            else:
                # Metadata only: can update a matching receipt; cannot create a new result.
                self.finished.append({"key": key, "since": started["since"], "generation": generation,
                                      "exit_code": code, "outcome": outcome, "end_reason": reason, "exit_backfill": True})

    @_board_locked
    def live_tasks(self, scope, live: set, now: float | None = None) -> None:
        """Reconcile Claude's authoritative background list, including jobs first seen in it."""
        now = time.time() if now is None else now
        prefix = f"{scope}:task:"
        if scope == "own":
            for tid in live:
                key = prefix + tid
                if key not in self.mem:
                    # This evidence blocks maintenance without creating launch provenance.
                    self.mem[key] = {**item(key, None, "temp", since=now, session=scope, harness="claude"),
                                     "inventory_only": True, "bg_task": True}
        for k, v in self.mem.items():
            if v.get("session") != scope:
                continue
            tid = k[len(prefix):] if k.startswith(prefix) else k.rsplit(":", 1)[-1]
            if tid in live:
                v.pop("absent_at", None)
                v["bg_task"] = True
            elif v.get("bg_task"):
                v.setdefault("absent_at", now)

    def _expire_absent(self, now: float) -> None:
        # Silence avoids duplicating the harness's own completion notice.
        for k in [k for k, v in self.mem.items() if "absent_at" in v and now - v["absent_at"] >= RECONCILE_AFTER]:
            del self.mem[k]

    def session_gone(self, scope: str = "own") -> None:


        self.stop_where(lambda k, v: v.get("session") == scope, outcome="unknown", end_reason="process_ended")
        self.claude_transcripts.pop(scope, None)
        for k in [k for k in self.child if k.startswith(scope + ":")]:
            del self.child[k]


    def codex_event(self, method: str, p: dict, scope: str = "codex") -> None:
        if not isinstance(p, dict) or not isinstance(method, str):
            return
        th = clean(p.get("threadId"), 80)
        if method in ("item/started", "item/completed"):
            it = p.get("item") if isinstance(p.get("item"), dict) else {}
            typ = it.get("type")
            if typ == "collabAgentToolCall":
                self._codex_collab(method, it, scope)
            elif typ == "subAgentActivity":
                tid = clean(it.get("agentThreadId"), 80)
                k = f"{scope}:th:{tid}"
                if it.get("kind") in ("completed", "interrupted"):
                    self.stop(k, outcome=it["kind"], end_reason="subagent_activity")
                elif it.get("kind") == "started" and tid:


                    c = self.child.setdefault(k, {})
                    c.setdefault("label", path_label(it.get("agentPath")))
                    while len(self.child) > 128:
                        self.child.pop(next(iter(self.child)))
                    if k not in self.mem:
                        self.start(k, c.get("who"), "temp", c.get("label") or "", session=scope, **task_meta(c))
            elif th and method == "item/started" and f"{scope}:th:{th}" in self.mem:
                self.note(f"{scope}:th:{th}", codex_item_desc(it))
        elif method == "thread/started":
            t = p.get("thread") if isinstance(p.get("thread"), dict) else {}
            spawn = _find(t.get("source"), "thread_spawn")
            tid = clean(t.get("id"), 80)
            if tid and isinstance(spawn, dict):
                k = f"{scope}:th:{tid}"
                who = who_of(spawn.get("agent_role")) or who_of(spawn.get("agent_nickname"))
                c = self.child.setdefault(k, {})
                c["who"] = who
                c.update(task_meta({"model": t.get("model"), "cwd": t.get("cwd"), "effort": t.get("reasoningEffort"), "role": spawn.get("agent_role")}))
                self.annotate(k, **task_meta(c))
                if k in self.mem and who and self.mem[k]["who"] != who:
                    self.mem[k] = {**self.mem[k], "who": who}
                    self.on_change()
        elif method == "turn/started" and th and f"{scope}:th:{th}" in self.child:
            k = f"{scope}:th:{th}"
            c = self.child[k]
            self.start(k, c.get("who"), "temp", c.get("label") or "", session=scope, **task_meta(c))
        elif method == "turn/completed" and th:
            t = p.get("turn") if isinstance(p.get("turn"), dict) else {}
            self.stop(f"{scope}:th:{th}", outcome=CODEX_OUTCOME.get(t.get("status"), "unknown"), end_reason="turn_completed")

    def _codex_collab(self, method: str, it: dict, scope: str) -> None:
        tool, status = it.get("tool"), it.get("status")
        recv = [clean(x, 80) for x in it.get("receiverThreadIds") or [] if isinstance(x, str) and x][:16]
        if tool == "spawnAgent":
            pk = f"{scope}:spawn:{clean(it.get('id'), 80)}"
            label = it.get("prompt") or ""
            if status == "failed":
                self.stop(pk)
            elif recv:
                for r in recv:
                    k = f"{scope}:th:{r}"
                    c = self.child.setdefault(k, {})
                    c.setdefault("label", short(label) if label else "")
                    while len(self.child) > 128:
                        self.child.pop(next(iter(self.child)))
                    if k in self.mem:              # its turn/started came first: give it the spawn's label
                        if not self.mem[k]["label"] and c["label"]:
                            self.mem[k] = {**self.mem[k], "label": c["label"]}
                            self.on_change()
                        continue
                    if _state(it, r) in CODEX_FINAL:
                        continue
                    if pk in self.mem:
                        self.rekey(pk, k)
                        self.mem[k] = {**self.mem[k], "who": c.get("who")}
                        self.on_change()
                    else:
                        self.start(k, c.get("who"), "temp", c.get("label") or label, session=scope, **task_meta(c))
                self.stop(pk)
            elif method == "item/started":
                self.start(pk, None, "temp", label, session=scope)
            else:
                self.stop(pk)
        states = it.get("agentsStates") if isinstance(it.get("agentsStates"), dict) else {}
        for tid, st in list(states.items())[:32]:
            if isinstance(st, dict) and st.get("status") in CODEX_FINAL:
                self.stop(f"{scope}:th:{clean(tid, 80)}", outcome=CODEX_OUTCOME[st["status"]], end_reason="agent_state")
        if tool == "closeAgent" and method == "item/completed" and status == "completed":
            for r in recv:     # closed by the main Agent: its result is not known to be delivered
                self.stop(f"{scope}:th:{r}", outcome="interrupted", end_reason="close_agent")


    def opencode_event(self, ev: dict, sid, scope: str = "opencode", turn_on: bool = False) -> None:



        if not isinstance(ev, dict) or not sid:
            return
        t = ev.get("type")
        p = ev.get("properties") if isinstance(ev.get("properties"), dict) else {}
        if t == "message.updated":
            info = p.get("info") if isinstance(p.get("info"), dict) else {}
            if info.get("sessionID") != sid:
                model = info.get("modelID")
                provider = info.get("providerID")
                self.annotate(f"{scope}:s:{clean(info.get('sessionID'), 80)}",
                              model=f"{provider}/{model}" if provider and model else model)
        if t == "message.part.updated":
            part = p.get("part") if isinstance(p.get("part"), dict) else {}
            if part.get("type") != "tool":
                return
            st = part.get("state") if isinstance(part.get("state"), dict) else {}
            inp = st.get("input") if isinstance(st.get("input"), dict) else {}
            if part.get("sessionID") == sid and part.get("tool") == "task":
                k = f"{scope}:task:{clean(part.get('callID') or part.get('id'), 80)}"
                if st.get("status") in ("pending", "running"):
                    self.start(k, who_of(inp.get("subagent_type")), "temp",
                               inp.get("description") or inp.get("subagent_type") or "", session=scope, agent=True)
                    self.native_status(k, "running")
                    meta = st.get("metadata") if isinstance(st.get("metadata"), dict) else {}
                    if isinstance(meta.get("sessionId"), str):
                        self._alias(f"{scope}:s:{clean(meta['sessionId'], 80)}", k)
                elif st.get("status") in ("completed", "error"):
                    self.stop(k, fg=turn_on, outcome=NATIVE_OUTCOME[st["status"]], end_reason="task_part")
            elif isinstance(part.get("sessionID"), str):
                self.note(f"{scope}:s:{clean(part['sessionID'], 80)}", tool_desc(part.get("tool"), inp) or clean(st.get("title"), 200))
        elif t == "session.created":
            info = p.get("info") if isinstance(p.get("info"), dict) else {}
            cid = clean(info.get("id"), 80)
            if info.get("parentID") == sid and cid and f"{scope}:s:{cid}" not in self.alias:
                mine = set(self.alias.values())
                free = [k for k, v in self.mem.items() if v.get("session") == scope and k.startswith(f"{scope}:task:")
                        and k not in mine]
                if free:
                    self._alias(f"{scope}:s:{cid}", free[-1])

    def opencode2_event(self, ev: dict, sid, scope: str = "opencode", turn_on: bool = False) -> None:



        if not isinstance(ev, dict) or not sid:
            return
        t = ev.get("type")
        p = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if not isinstance(t, str):
            return
        if t in ("session.created", "session.updated"):
            info = p.get("info") if isinstance(p.get("info"), dict) else p
            cid = clean(info.get("id") or p.get("sessionID"), 80)
            if info.get("parentID") != sid or not cid:
                return
            k = f"{scope}:s:{cid}"
            title = info.get("title") if isinstance(info.get("title"), str) else ""
            m = OC_SUFFIX.search(title)
            c = self.child.setdefault(k, {})
            c.update(who=who_of(info.get("agent") or (m.group(1) if m else None)), label=OC_SUFFIX.sub("", title))
            c.update(task_meta({"model": info.get("model"), "cwd": info.get("directory"), "role": info.get("agent")}))
            if t == "session.created" or k in self.mem:
                self.start(k, c["who"], "temp", c["label"], session=scope, **task_meta(c))
            return
        cid = clean(p.get("sessionID"), 80)
        k = f"{scope}:s:{cid}"
        if not cid or k not in self.child:
            return
        if t in ("session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"):
            self.stop(k, fg=turn_on, outcome=NATIVE_OUTCOME[t.rsplit(".", 1)[1]], end_reason="session_execution")
        elif t == "session.execution.started":
            self.start(k, self.child[k].get("who"), "temp", self.child[k].get("label") or "", session=scope)

            self.mem[k] = {**self.mem[k], "native_started_at": time.time()}
            self.native_status(k, "running")
        elif t.startswith("session.tool"):
            # Code Mode: the calls inside an `execute` script are only listed in the script's own progress.
            md = p.get("metadata") if t == "session.tool.progress" and isinstance(p.get("metadata"), dict) else {}
            calls = [c for c in md.get("toolCalls") or [] if isinstance(c, dict)] if isinstance(md.get("toolCalls"), list) else []
            if calls:
                p = next((c for c in reversed(calls) if c.get("status") == "running"), calls[-1])
            self.note(k, tool_desc(p.get("tool") or p.get("name"), p.get("input")))


    def _unlocked(self):
        """The Board lock for a short apply step. Audit 11-22 N-H1: refresh_outside / refresh_sources / sample_load /
        reconcile_claude run in worker threads and used to hold the lock across systemctl, /proc walks and vm_stat (3–5 s
        timeouts each) while the event loop needs the same lock on every harness event. They now gather with no Board lock
        held and take it only to read a snapshot or to apply one. `_scan` serialises the worker-side gathers among
        themselves; the event loop never takes it."""
        lock = self.__dict__.get("_lock")
        if lock is None:
            lock = self.__dict__.setdefault("_lock", threading.RLock())
        return lock

    def _scanning(self):
        scan = self.__dict__.get("_scan")
        if scan is None:
            scan = self.__dict__.setdefault("_scan", threading.Lock())
        return scan

    def refresh_outside(self, units: bool = True, run=subprocess.run) -> bool:
        with self._scanning():       # worker threads / the CLI only — never the event loop
            return self._refresh_outside(units, run)

    def _refresh_outside(self, units, run) -> bool:
        lock = self._unlocked()
        with lock:                                   # snapshot
            context = dict(getattr(self, "context", None) or {})
            known_units = list(getattr(self, "units", []))
        # ---- gather: files, /proc, systemctl — no Board lock held
        files = read_items(self.root) if self.root is not None else []
        L = getattr(self, "launch", None)
        if L is not None:
            table, sids = L.scan(context)
            for it in files:
                L.judge(it, context, table, sids)
        for it in files:
            it.pop("_ctime", None)
        def known(it):
            if L is not None and not it.get("dispatch_bound") and L.ok(it["key"]):
                base = {k: v for k, v in it.items() if k not in ("restart_label", "unit", "started")}
                return {**base, **L.fields(it["key"]), "foreign": False}
            return {**it, "foreign": True}
        receipts = finished_items(self.root) if self.root is not None else []
        ended, new_units = [], known_units           # only this method (serialised by _scan) replaces self.units
        if units:
            try:
                scanned = scan_units(run, strict=True)
            except (OSError, subprocess.SubprocessError):
                scanned = None                  # an unavailable bus is not a completion
            if scanned is not None:
                old = {it["key"]: it for it in known_units}
                current = {it["key"] for it in scanned}
                retained = []
                for it in known_units:
                    if it["key"] not in current:
                        result = unit_end(it["key"][5:], run)
                        if result is None:
                            retained.append(it)  # still running, or lookup failed: try next scan
                        elif not it.get("covered"):
                            ended.append(({**it, "foreign": True, **restart_meta(result)}, result.get("exit_code"), result.get("ended")))
                for it in scanned:
                    if it["key"] in old:
                        it.update(since=old[it["key"]]["since"], report=old[it["key"]].get("report"),
                                  **({"covered": True} if old[it["key"]].get("covered") else {}))
                    else:
                        it["report"] = unit_report(it["key"][5:], run)
                        it["since"] = unit_since(it["key"][5:], run) or it["since"]
                new_units = scanned + retained
        covered = [u for u in new_units
                   if any(in_cgroup(f.get("pid"), u.get("cg")) for f in files)]   # kernel match only (a report name can be forged)
        same = {id(u) for u in new_units if any(same_job(f, u) for f in files)}
        # ---- apply: memory only
        with lock:
            for receipt in receipts:
                self.finish(known(receipt), receipt.get("exit_code"), receipt.get("ended"))
            for it, code, at in ended:
                self.finish(it, code, at)
            self.units = new_units
            for u in covered:
                u["covered"] = True
            got = files + [u for u in new_units if not u.get("covered") and id(u) not in same]
            live = {it["key"] for it in got}
            receipted = {v["key"] for v in self.finished}
            for it in self.outside:
                if not it["key"].startswith("unit:") and it["key"] not in live and it["key"] not in receipted:
                    self.finish(known(it), end_reason="no_receipt" if it["key"].startswith("run:") else None)   # unwrapped pid/stop: exit code is unknowable
            changed = got != self.outside
            if live - {it["key"] for it in self.outside}:
                self.started_n = self.__dict__.get("started_n", 0) + 1     # N-S1: an outside job appeared (todo_provenance)
            self.outside = got
        if L is not None:
            L.save()
        return changed

    @_board_locked
    def native_status(self, key, status, now=None):

        v = self.mem.get(key)
        if v is None:
            return
        if status == "done":
            self.stop(key)
        else:
            v["native_status"] = status
            if status == "running":
                v["checked_at"] = time.time() if now is None else now
                v["activity_at"] = v["checked_at"]

    def reconcile_claude(self, scope, transcript=None):
        lock = self._unlocked()
        with lock:
            self.look = False
            paths = {scope: transcript} if transcript else dict(self.claude_transcripts)
            seen = self.__dict__.setdefault("_reconciled", {})
        for owner, path in paths.items():
            with lock:
                if not path or not (any(v.get("session") == owner for v in list(self.mem.values()))
                                    or any(k.startswith(owner + ":") for k in self.native_starts)):
                    continue
            try:
                stt = os.stat(path)
            except OSError:
                stt = None
            with lock:
                mark = None if stt is None else (str(path), stt.st_ino, stt.st_size, stt.st_mtime_ns, stt.st_ctime_ns,
                                                 self._reconcile_state())
                if mark is not None and seen.get(owner) == mark:
                    continue
                seen.pop(owner, None)
            try:
                with open(path, 'rb') as f:
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - 262144))
                    if size > 262144:
                        f.readline()
                    lines = f.read(262144).splitlines()
            except OSError:
                continue
            with lock:
                if mark is not None and mark[-1] != self._reconcile_state():
                    mark = None              # the board moved while the file was read: apply, but never remember this pass
                self._reconcile_apply(owner, lines, mark, seen)

    def _reconcile_apply(self, owner, lines, mark, seen):       # caller holds the Board lock
        if True:    # (kept at the old loop-body indent: the lines below are unchanged)
            clock_bound = False
            # Same native evidence contract as the shared tailer/recovery reader:
            # an enqueue alone is not completion; consume only its exact removal.
            from .completion_recovery import native_ids, native_text
            enqueued = set()
            for line in lines:
                try:
                    ev = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(ev, dict):
                    continue
                if ev.get("isSidechain"):
                    continue

                message = ev.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                ids = native_ids(ev, enqueued)
                if ids:
                    for notification in re.findall(r"<task-notification>(.*?)</task-notification>", native_text(ev), re.S):
                        tid = re.search(r"<task-id>([A-Za-z0-9_-]{1,80})</task-id>", notification)
                        status = re.search(r"<status>(completed|failed|stopped|killed|error)</status>", notification)
                        if tid and status and tid.group(1) in ids:
                            key = f"{owner}:{tid.group(1)}"
                            task_key = f"{owner}:task:{tid.group(1)}"
                            recovered_end = None
                            # Restart may see completion before any running Stop. Only the exact
                            # host-recorded launch + generation can reconstruct that missing item.
                            if key not in self.mem and task_key not in self.mem and key in self.launched and key in self.native_starts:
                                from datetime import datetime
                                try:
                                    ended = datetime.fromisoformat(str(ev.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
                                except (ValueError, OverflowError, OSError):
                                    continue
                                if not self.native_starts[key]["since"] <= ended <= time.time() + 1:
                                    clock_bound = clock_bound or ended > time.time() + 1   # may pass on a later pass
                                    continue
                                self.start(key, None, session=owner, late=True,
                                           label=notification_label(notification, self.native_starts[key].get("label")))
                                self.mark_bg(key)
                                recovered_end = ended
                            code = notification_exit(notification)
                            self.stop(task_key, exit_code=code, outcome=NATIVE_OUTCOME.get(status.group(1)),
                                      end_reason="task_notification")
                            self.stop(key, exit_code=code, ended=recovered_end,
                                      outcome=NATIVE_OUTCOME.get(status.group(1)), end_reason="task_notification")
                            self._backfill_exit((task_key, key), code, NATIVE_OUTCOME.get(status.group(1)), "task_notification")
                            tu = re.search(r"<tool-use-id>([A-Za-z0-9_-]{1,80})</tool-use-id>", notification)
                            if tu:       # 0393: an entry still keyed by its launch (tool_use id) ends with it too
                                self.task_ended(owner, None, tu.group(1), exit_code=code,
                                                outcome=NATIVE_OUTCOME.get(status.group(1)), end_reason="task_notification")
                if ev.get("type") == "user":
                    parts = [part for part in (content if isinstance(content, list) else [])
                             if isinstance(part, dict) and part.get("type") == "tool_result"]
                    result = ev.get("toolUseResult") if len(parts) == 1 else None    # 0393: the structured launch result
                    for part in parts:
                        key = f"{owner}:tu:{clean(part.get('tool_use_id'), 80)}"
                        target = self.alias.get(key, key)
                        if target in self.mem:
                            text = json.dumps(part.get("content"), ensure_ascii=False)[:4000]
                            if target != key:
                                if not launched_agent(result, text)[0]:
                                    self.stop(target, fg=True)
                            else:
                                self.stream_event({"type": "user", "message": {"content": [part]},
                                                   **({"tool_use_result": result} if isinstance(result, dict) else {})}, owner)
                elif ev.get("type") == "system" and ev.get("subtype") in ("task_notification", "task_updated"):
                    self.stream_event(ev, owner)
            if mark is not None and not clock_bound and mark[-1] == self._reconcile_state():
                seen[owner] = mark       # nothing changed by this pass either: the next identical pass is a no-op

    def _reconcile_state(self):
        """What reconcile_claude's effects depend on besides the transcript (see H10 above)."""
        return (frozenset(self.mem), frozenset(self.alias.items()), frozenset(self.launched.items()),
                frozenset((k, v.get("since"), v.get("generation"), v.get("label")) for k, v in self.native_starts.items()))

    def refresh_sources(self, processes=None):
        from .busy_probe import Processes, fields
        lock = self._unlocked()
        with lock:                                   # snapshot (N-H1: the /proc pass below runs with no Board lock held)
            rows = [dict(v) for v in list(self.mem.values()) + self.outside]
            context = {k: dict(v) for k, v in getattr(self, "context", {}).items()}
        processes = processes or Processes()
        auto = []
        if context:
            from .busy_auto import scan
            mine = {c.get("pid") for c in context.values()}
            try:
                auto = scan(context, processes, {v.get("pid") for v in rows} - mine)
            except Exception:  # noqa: BLE001 — display only: a failed scan shows nothing extra
                auto = []
        rows += auto
        found, exited, progress = {}, [], {}
        for v in rows:
            had = v.get("pid")
            if (v.get("native_child") and (v.get("session") or "").startswith("shared-claude:")
                    and isinstance(had, int) and had > 1):
                start = v.get("proc_start")
                live = processes.identity(had)
                if (live and start and live != start) or (not live and not _alive(had)):
                    exited.append(v)
                    continue
            if v.get("cg") and not had:
                pids = cg_pids(v["cg"])
                if pids:
                    v["pid"] = pids[0]
            f = fields(v, processes)
            if f or v.get("pid") != had:
                found[v["key"]] = (had, v.get("pid"), f)
            if f and (line := report_tail(v.get("report"))):
                progress[v["key"]] = line
        with lock:                                   # apply, by key: the loop may have replaced an item's dict meanwhile
            now = {v["key"]: v for v in list(self.mem.values()) + self.outside}
            for v in exited:
                current = self.mem.get(v["key"])
                if current and all(current.get(k) == v.get(k) for k in ("pid", "proc_start", "generation")):
                    self.stop(v["key"], outcome="unknown", end_reason="process_ended")
            evidence = {}
            for key, (had, pid, f) in found.items():
                v = now.get(key)
                if v is None or v.get("pid") not in (had, pid):      # gone, or it is another process now: next pass
                    continue
                if pid and not v.get("pid"):
                    v["pid"] = pid
                if f:
                    if v.get("proc_start") and v["proc_start"] != f["source"]["start"]:
                        continue
                    if not v.get("proc_start"):
                        v["proc_start"] = f["source"]["start"]
                    evidence[key] = f
            evidence |= {k: {} for k, v in now.items() if v.get("status") == "queued" and not v.get("pid") and v.get("started", 0) >= _BORN}
            self.auto = [v for v in auto if v["key"] in found and found[v["key"]][2]]
            evidence.update({v["key"]: found[v["key"]][2] for v in self.auto})
            self.evidence = evidence
            self.progress = progress

    @_board_locked
    def has_running_work(self) -> bool:
        # A live entry can precede the source scan or fall beyond the phone's display limit.
        self._expire_absent(time.time())
        return bool(self.mem or self.outside)

    @_board_locked
    def items(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        def uncertain(v):
            return v.get("native_child") and v.get("harness") in ("claude", "opencode")
        for v in self.mem.values():
            if uncertain(v):
                v["status"] = "running" if (v.get("native_status") == "running" and now - v.get("checked_at", 0) <= TEMP_TTL) else "unknown"
        # Known Claude background work can be quiet for longer than TEMP_TTL. Its terminal event,
        # native task inventory or session end retires it, rather than time since the last tool call.
        for k, v in list(self.mem.items()):
            if (v["kind"] == "temp" and now - max(v["since"], v.get("activity_at", 0), v.get("checked_at", 0)) > TEMP_TTL
                    and (k not in self.evidence or uncertain(v))
                    and not (v.get("harness") == "claude" and (v.get("bg") or v.get("bg_task")))):
                del self.mem[k]
        self._expire_absent(now)
        for k in [k for k in self.last if k not in self.mem]:
            del self.last[k]
        all_ = sorted([v for v in list(self.mem.values()) + self.outside + getattr(self, "auto", []) if not self.verify_sources or v["key"] in self.evidence], key=lambda v: (v["since"], v["key"]))[:MAX_ITEMS]
        used: set[int] = set()
        reserved = {c for w, c in self.colors.items()}
        out = []
        for i, v in enumerate(all_):
            name = ("n:" + v["who"]) if v["who"] else None
            c = self.colors.get(name) if name else None
            if c is None or c in used:
                free = [x for x in range(COLORS) if x not in used]
                pick = [x for x in free if x not in reserved] or free
                c = pick[0] if pick else (out[-1]["c"] + 1) % COLORS if out else 0
                if name and name not in self.colors:
                    self.colors[name] = c
                    self.colors_dirty = True
            used.add(c)
            out.append({"id": v["key"][-40:], "who": v["who"], "kind": v["kind"], "label": v["label"],
                        **({"lk": v["lk"]} if v.get("lk") else {}), "since": v["since"], "c": c, **{k: x for k, x in task_meta(v).items() if not k.startswith("raw_")}, **(self.evidence.get(v["key"], {})), **({"status": v["status"]} if "status" in v else {}),
                        **{k: v[k] for k in ("waiting_for", "running_since") if k in v},
                        **({"progress": p} if (p := self.__dict__.get("progress", {}).get(v["key"])) else {}),
                        **({"auto": True} if v.get("auto") else {})})
        return out

    def refresh_cards(self, attach=lambda path: None, log=lambda *a, **k: None, now=None) -> bool:
        """Merge new progress lines (a worker thread, right after refresh_outside: a job writes its end line before its item
        goes). Position and state are kept in busy/cards.json, so a new serve goes on from the line after the last one."""
        if self.root is None:
            return False
        now, asking = time.time() if now is None else now, getattr(self, "asking", set)()
        saved, d = busy_dir(self.root) / "cards.json", items_dir(self.root) / "progress"
        with self._unlocked():
            old = getattr(self, "cards", None)
            live = {(v.get("card", v["key"]), v.get("run", 1)): v for v in self.outside}
        if old is None:
            try:
                old = json.loads(saved.read_text(encoding="utf-8"))
                old = {k: v for k, v in old.items() if TASK_RE.fullmatch(k) and isinstance(v["steps"], list) and isinstance(v["pos"], int)}
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                old = {}
        cards = copy.deepcopy(old)
        found = {"run:" + p.name[4:-6]: p for p in d.glob("run_*.jsonl")} if d.is_dir() else {}
        for task, p in found.items():
            if not TASK_RE.fullmatch(task):
                continue
            c = cards.get(task) or {"steps": [], "pos": 0}
            dropped: dict[str, int] = {}
            try:
                with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                    info = os.fstat(f.fileno())
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    if c.get("ino") != info.st_ino or info.st_size < c["pos"]:
                        c.update(ino=info.st_ino, pos=0)
                    f.seek(c["pos"])
                    data = f.read(2 * STEP_FILE)
            except OSError:
                continue
            data = data[:data.rfind(b"\n") + 1]          # a half-written line waits for its end
            c["pos"] += len(data)
            for raw in data.splitlines():
                try:
                    e = json.loads(raw) if len(raw) <= STEP_LINE else None
                except (ValueError, RecursionError):
                    e = None
                if why := apply_step(c, task, e, now):
                    dropped[why] = dropped.get(why, 0) + 1
            for why, n in dropped.items():
                log("busy_step_dropped", task=task, reason=why, count=n)
            for s in c["steps"]:
                if s.pop("attach", None):
                    s.pop("item", None)
                    with contextlib.suppress(Exception):          # no file, an empty one or a refused one: a name, no link
                        if got := attach(s["file"]):
                            s["item"] = got
            cards[task] = c
        for task, c in list(cards.items()):
            v = live.get((task, c.get("run", 1)))
            if v:
                c.update(title=v["label"], who=v["who"], kind=v["kind"], since=v["since"])
                c.pop("ended", None)
                # The owner's time does not count: silence is measured from when the question was last open (kept to the minute).
                if now - c.get("asked", 0) > 60 and any(s["status"] == "waiting" and s.get("ask") in asking for s in c["steps"]):
                    c["asked"] = int(now)
            elif c["steps"]:
                c.setdefault("ended", min(c["at"] / 1000, now) if c.get("end") else now)
        running = {t for t, _ in live}
        over = sorted((t for t, c in cards.items() if "ended" in c or t not in running), key=lambda t: cards[t].get("ended", 0), reverse=True)
        for i, task in enumerate(over):
            c = cards[task]
            if c["steps"] and i < CARD_MAX and now - c["ended"] <= CARD_KEEP:
                continue
            with contextlib.suppress(OSError):
                progress_path(self.root, task).unlink()
            del cards[task]
        with self._unlocked():
            self.cards = cards
        if cards != old:
            from .state import _write_private
            saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_private(saved, json.dumps(cards, ensure_ascii=False).encode())
        return cards != old

    def _with_cards(self, m: dict, now=None) -> dict:
        now = time.time() if now is None else now
        cards, asking, lang = getattr(self, "cards", None) or {}, getattr(self, "asking", set)(), getattr(self, "lang", lambda: "zh")()
        rows = {v["key"][-40:]: (v.get("card", v["key"]), v.get("run", 1)) for v in self.outside} if cards else {}
        live = set(rows.values())
        for t in m["tasks"]:
            task, run = rows.get(t["id"], (None, 0))
            c = cards.get(task)
            if c and c["steps"] and c["run"] == run:
                t["card"] = card_wire(c, task, True, asking, now, lang)
                c["c"] = t["c"]                      # its robot stays the same one after the end
        over = [{"id": k, "who": c.get("who"), "kind": c.get("kind") or "temp", "label": c.get("title") or "", "since": c.get("since"),
                 "ended": int(c["ended"]), "c": c.get("c", int(k[4:], 16) % COLORS),
                 "card": card_wire(c, k, False, asking, now, lang)}
                for k, c in cards.items() if (k, c.get("run")) not in live and "ended" in c]
        if over:
            m["ended"] = sorted(over, key=lambda x: -x["ended"])
        return m

    def restart_split(self, survives=survives_restart) -> tuple[int, int]:



        listed = {v["id"] for v in self.items() if not v.get("auto")}       # R-0099 rows: display only
        outside = [v for v in self.outside if v["key"][-40:] in listed]
        kw = {}
        if any(isinstance(v.get("pid"), int) for v in outside) and not Path("/proc/self/stat").exists():
            kw["parents"] = ps_parents()
        keep = sum(1 for v in outside if survives(v, **kw))
        return len(listed) - keep, keep

    @_board_locked
    def places(self) -> dict:
        """{shown id: {cwd, workflow}} with the real names, for matching a task to its company on this computer."""
        rows = list(self.mem.values()) + list(self.outside) + getattr(self, "auto", [])
        return {v["key"][-40:]: {k: original(v, k) for k in PLACES if v.get(k)} for v in rows if any("raw_" + k in v for k in PLACES)}

    def find(self, wid) -> tuple[dict, dict | None] | None:

        if not isinstance(wid, str) or not wid:
            return None
        v = next((x for x in list(self.mem.values()) + list(self.outside) + getattr(self, "auto", []) if x["key"][-40:] == wid), None)
        if v is None or (self.verify_sources and v["key"] not in self.evidence):
            return None
        v = {**v, **self.evidence.get(v["key"], {})}
        last = self.last.get(v["key"])
        return dict(v), (dict(last) if last else None)

    def detail(self, wid, run=subprocess.run) -> dict | None:

        f = self.find(wid)
        return detail_of(f[0], f[1], run) if f else None

    def take_colors(self) -> dict | None:

        if not self.colors_dirty:
            return None
        self.colors_dirty = False
        return dict(list(self.colors.items())[-64:])

    def sample_load(self, now: float | None = None, read=None, cap_read=None) -> bool:


        now = time.monotonic() if now is None else now
        lock = self._unlocked()
        with lock:
            if self.load_at and now - self.load_at < LOAD_EVERY:
                return False
            self.load_at = now
        v = (read or sys_load)()                 # N-H1: getloadavg / vm_stat / capacity run with no Board lock held
        c = (cap_read or self.sample_cap)()
        with lock:
            if v is None or self.load is None:
                changed = (v is None) != (self.load is None)
            else:
                changed = abs(v - self.load) > LOAD_STEP
            if changed:
                self.load = v
            if c != self.cap:
                self.cap = c
                changed = True
            return changed

    def sample_cap(self) -> int | None:


        fn = globals().get("capacity")
        if fn is None:
            return None
        try:
            running = sum(t.get("status") not in ("queued", "unknown") for t in self.items())
            return max(1, min(64, running + int(fn(running)["can_start"])))
        except Exception:  # noqa: BLE001 — display only
            return None

    @_board_locked
    def msg(self, by=None) -> dict:
        tasks = self.items()
        m = self._with_cards({"t": "busy", "tasks": tasks, "by": by, **counts(tasks)})
        if self.load is not None:
            m["load"] = self.load
        if self.cap is not None:
            m["cap"] = self.cap
        return m


def detail_of(v: dict, last: dict | None, run=subprocess.run) -> dict:



    from . import privacy

    def red(s):
        return privacy.redact(s, paths=True) if isinstance(s, str) else s
    wid = v["key"][-40:]
    d = {"id": wid, "who": v["who"], "kind": v["kind"], "label": v["label"], "since": v["since"],
         **({"lk": v["lk"]} if v.get("lk") else {})}
    d.update({k: v[k] for k in ("detected", "reported", "conflict", "source", "live_pids", "status", "waiting_for", "running_since") if k in v})
    src = v["key"].split(":", 1)[0]
    d["src"] = ("unit" if src == "unit" else "file" if src in ("cli", "run") else "workflow" if src == "wf"
                else "codex" if src.endswith("codex") else "opencode" if src.endswith("opencode") else "claude")
    if v.get("where"):
        d["where"] = red(v["where"])
    if last:
        d["last"] = {"text": red(last["text"]), "at": last["at"]}
    if v.get("cmd"):
        d["cmd"] = red(v["cmd"])[:CMD_MAX]
    path = v.get("report") or (unit_report(v["key"][5:], run) if src == "unit" else None)
    rep = report_head(path) if path else None
    if rep:
        d["report"] = {"path": red(rep["path"]), "head": red(rep["head"]) if rep["head"] else None, "at": rep["at"]}
    return d


def save_colors(root, colors: dict) -> None:
    d = busy_dir(root)
    with contextlib.suppress(OSError):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = d / f".colors.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(colors, f, ensure_ascii=False)
        os.replace(tmp, d / "colors.json")



PER_JOB_MIB = 700            # a headless Agent (claude -p / codex exec / opencode run) and its tools, typical resident size
RESERVE_MIB = 1024           # kept free for the owner's own programs
CPU_SHARE = 0.8              # normal budget after the first worker
CAP_MAX = 16


def _mem_available_mib() -> int | None:


    with contextlib.suppress(OSError, ValueError):
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    if sys.platform == "darwin":
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"page size of (\d+) bytes", out)
            page = int(m.group(1)) if m else 4096
            counts = re.findall(r"Pages (?:free|inactive|speculative):\s+(\d+)", out)
            return sum(map(int, counts)) * page // (1024 * 1024) if counts else None
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                return int(ms.ullAvailPhys // (1024 * 1024))
    return None


def _pressure_high():
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError, UnicodeError):
            for row in Path("/proc/pressure/memory").read_text().splitlines():
                fields = row.split()
                if fields and (limit := {"some": 20, "full": 10}.get(fields[0])):
                    for value in fields[1:]:
                        if value.startswith("avg10="):
                            with contextlib.suppress(ValueError):
                                if limit <= float(value[6:]) <= 100:
                                    return True
    return False


def _oomd(pid, started, code):
    # SIGKILL alone cannot identify the sender. Match the user manager's
    # kill receipt, this boot, child scope and job lifetime. No journal payload is retained.
    if code == -signal.SIGKILL and sys.platform.startswith("linux"):
        unit = f"agentj-work-{pid}.scope"
        with contextlib.suppress(OSError, subprocess.SubprocessError, UnicodeError):
            r = subprocess.run(["/usr/bin/journalctl", "--user", "-b", "--no-pager", "-o", "cat",
                                "--since", f"@{started:.6f}", "-n", "1", "_SYSTEMD_USER_UNIT=init.scope",
                                "_COMM=systemd", "USER_UNIT=" + unit, "MESSAGE_ID=d989611b15e44c9dbf31e3c81256e4ed"],
                               capture_output=True, text=True, timeout=3)
            return r.returncode == 0 and r.stdout.startswith(unit + ": systemd-oomd killed ")
    return False


def capacity(running: int = 0, cores: int | None = None, load: float | None = -1.0, avail_mib: int | None = -1) -> dict:



    cores = cores if cores is not None else (os.cpu_count() or 1)
    if load == -1.0:
        load = None
        with contextlib.suppress(OSError, AttributeError):
            load = round(os.getloadavg()[0], 2)
    pressure = avail_mib == -1 and _pressure_high()
    if avail_mib == -1:
        avail_mib = _mem_available_mib()
    cpu_room = cores * CPU_SHARE - load if load is not None else cores / 2 - running
    # Only CPU can yield the first slot.
    floor = running == 0 and cpu_room < 1
    if floor:
        cpu_room = 1
    mem_room = (avail_mib - RESERVE_MIB) / PER_JOB_MIB if avail_mib is not None else cpu_room
    more = max(0, min(CAP_MAX, int(min(cpu_room, mem_room))))
    tight = "memory" if avail_mib is not None and (mem_room < 1 or mem_room < cpu_room) else "cpu"
    if pressure:
        more, tight = 0, "memory_pressure"
    if not more:
        zh, en = REASONS[tight] + "，新任务排队中", f"queued ({tight})"
    elif floor:
        zh, en = "当前无任务运行，保留一个启动名额", "one first-worker slot"
    else:
        zh, en = f"可再起 {more} 条", f"room for {more} more"
    return {"cores": cores, "load1": load, "mem_available_mib": avail_mib, "running": running, "can_start": more,
            "limited_by": tight if more < CAP_MAX else None,
            "first_slot": floor and more == 1, "advice_zh": zh, "advice_en": en}


WARN_AFTER = 600
WARNING = ("后台已排队 10 分钟以上，请用 agentj busy list 查看原因，勿重复提交。",
           "Queued for 10 minutes or more. Check agentj busy list. Do not resubmit.")
REASONS = {
    "memory": "可用内存不足",
    "memory_pressure": "内存压力过高",
    "cpu": "CPU 负载高",
    "admission": "等待启动名额",
    "predecessor": "等待前序任务",
    "relay": "等待中继并发名额",
}


def _diagnostic(argv):
    name, args = Path(argv[0]).name, argv[1:]
    if name in ("uptime", "vm_stat", "free") and not args:
        target = Path("/usr/bin") / name
    elif name == "agentj":
        target = Path(sys.executable).parent / "agentj"
        if args[:2] in (["doctor", "--read-only"], ["busy", "capacity"]):
            allowed, flags = {"--json"}, args[2:]
        elif args[:2] == ["busy", "show"] and len(args) >= 3 and not args[2].startswith("-"):
            allowed, flags = {"--json", "--no-units"}, args[3:]
        elif args[:2] == ["busy", "list"]:
            allowed, flags = {"--json", "--no-units"}, args[2:]
        else:
            return None
        if len(flags) != len(set(flags)) or not set(flags) <= allowed:
            return None
    else:
        return None
    resolved = shutil.which(argv[0])
    if resolved and os.path.realpath(resolved) == os.path.realpath(target):
        return [str(target), *args]
    return None


def _queue_details(tasks, root):
    queued = [t for t in tasks if t.get("status") == "queued"]
    if not queued:
        return
    c = _capacity_at(root)
    now = time.time()
    reason = c["limited_by"] if not c["can_start"] else "admission"
    for task in queued:
        age = max(0, int(now - task["since"]))
        task.update(waited_seconds=age, limited_by=task.get("waiting_for", reason),
                    load1=c["load1"], mem_available_mib=c["mem_available_mib"])
        if age >= WARN_AFTER and task.get("waiting_for") != "predecessor":     # that one is meant to wait
            task["warning"] = WARNING[0]
            task["warning_en"] = WARNING[1]


def _queue_text(task):
    reason = task["limited_by"]
    mem = task["mem_available_mib"]
    load = task["load1"]
    return (f"{REASONS.get(reason, '等待资源')} (limited_by={reason}) · load1={load if load is not None else '—'} · "
            f"mem={mem if mem is not None else '—'} MiB" +
            (f" · {task['warning']} / {task['warning_en']}" if task.get("warning") else ""))


def _verified_since(host, item):
    key = item["key"]
    evidence = host.busy.evidence.get(key)
    if evidence is None:
        return None
    if not item.get("pid"):
        row = getattr(host, "_busy_native", {}).get(key, {})
        task = row.get("task")
        if task is not None and not task.done() and not task.cancelling():
            return row.get("queued_since")
        return None
    source = evidence.get("source", {})
    pid, start = source.get("pid"), source.get("start")
    if not pid or not start:
        return None
    if item.get("dispatch_bound"):
        run = host.dispatch_registrations.runs.get(key)
        if run and run.waiting and not run.admitted and (run.pid, run.start) == (pid, start):
            return run.item["since"]
        return None
    launch = host.busy.launch
    with launch.lock:
        pin = launch.jobs.get(key)
        if isinstance(pin, dict) and (pin.get("pid"), pin.get("proc_start")) == (pid, start):
            return pin.get("started")
    return None


def notify_queue(host, now=None):
    """One fixed system notice per batch of verified waiters."""
    board = host.busy
    now = time.time() if now is None else now
    queued = {v["key"]: v for v in board.outside if v.get("status") == "queued"}
    # Waiting for the job before it is what was asked for: its 10 minutes start when that job is over.
    ahead = host.__dict__.setdefault("_busy_queue_ahead", {})
    ahead.update((key, now) for key, v in queued.items() if v.get("waiting_for") == "predecessor")
    for key in ahead.keys() - queued.keys():
        del ahead[key]
    told = host.__dict__.setdefault("_busy_queue_warned", set())
    told.intersection_update(queued)
    if not queued or host.agent is None or host.stopped():
        return
    overdue = {key for key, v in queued.items() if key not in told
               and (since := _verified_since(host, v)) is not None and now - max(since, ahead.get(key, since)) >= WARN_AFTER}
    if not overdue:
        return
    from . import local_service_notice, owner_lineage, provenance
    from .compose import Send
    text = WARNING[host.lang == "en"]
    page = local_service_notice.open_page(host, "busy_wait", text)
    send = Send("busy_wait", uuid.uuid4().hex, page["id"], text=text, by="busy_wait", source=provenance.system())
    fields = getattr(board.launch, "fields", lambda key: {})
    owner_lineage.stamp(send, owner_lineage.union([fields(key).get("lineage") for key in overdue]))
    host.agent.submit(send)
    told.update(overdue)


def _running_at(root):
    return sum(v.get("status") in ("running", "stalled") for v in read_items(root))


def _capacity_at(root):
    return capacity(running=_running_at(root))



def wait_capacity(stop, path=None, interval=LOAD_EVERY, *, on_wait=None):
    """Queue against observed resources. Signals and busy stop cancel before exec."""
    announced = warned = False
    started = time.monotonic()
    while not stop.is_set():
        if path is not None and not path.exists():
            return False
        sample = _capacity_at(path.parents[2]) if path is not None else capacity(running=0)
        available = sample["can_start"]
        if available > 0:
            from .busy_dispatch import reserve_capacity
            if path is None or reserve_capacity(path, available, first_slot=sample.get("first_slot", False)):
                return not stop.is_set()
        if on_wait:
            on_wait()
        if not announced:
            print("机器紧，等待资源；可取消 / queued for resources; cancellable", file=sys.stderr)
            announced = True
        if not warned and time.monotonic() - started >= WARN_AFTER:
            print(" / ".join(WARNING), file=sys.stderr)
            warned = True
        stop.wait(interval)
    return False


STATE_LABELS = {"queued": "排队中 / queued", "running": "执行中 / running", "stalled": "停滞 / stalled"}


def state_label(t) -> str:
    return STATE_LABELS.get(t.get("status"), "") if isinstance(t, dict) else ""


def _root(a):
    from .state import state_dir
    return state_dir()


def counts(tasks: list[dict]) -> dict:





    unknown = sum(t.get("status") == "unknown" for t in tasks)
    return {"task_count": len(tasks) - unknown, "unknown_count": unknown,
            "live_process_count": len({p for t in tasks for p in t.get("live_pids", [])})}


def _dur(sec):
    m = int(sec) // 60
    return (f"{m // 60} 小时 {m % 60} 分", f"{m // 60}h{m % 60}m") if m >= 60 else (f"{m} 分钟", f"{m}m")


STEP_USAGE = """用法 / usage:
  agentj busy step plan ID=名称 … [--quiet ID=分钟]
  agentj busy step ID active|done|failed|waiting [备注] [--file 路径] [--ask 问题编号]
  agentj busy step ID -- 命令 …"""


def cmd_step(root, words) -> int:
    """A job reports its own step. A mistake here says why and never stops the job; `-- command` keeps the command's exit code."""
    cut = words.index("--") if "--" in words else len(words)
    cmd, words, opts = words[cut + 1:], iter(words[:cut]), {"--file": [], "--ask": [], "--quiet": []}
    rest = []
    for w in words:
        name, eq, value = w.partition("=")
        if name in opts:
            opts[name].append(value if eq else next(words, ""))
        else:
            rest.append(w)
    task, run = os.environ.get("AGENTJ_BUSY_TASK", ""), os.environ.get("AGENTJ_BUSY_RUN", "")

    def report(entry, check=None):
        if not TASK_RE.fullmatch(task) or not re.fullmatch(r"[1-9]\d{0,8}", run):
            why = "不在 agentj busy run 启动的任务里，没有记录 / not inside a job started by agentj busy run"
        else:
            try:
                why = write_step(root, task, int(run), entry, check=check)[1]
            except OSError as exc:
                why = f"写不了进度文件 / cannot write the progress file ({exc.__class__.__name__})"
        if why:
            print("agentj busy step: " + why, file=sys.stderr)

    def step(status, note="", **more):
        def check(plan):
            ids = [s.get("id") for s in plan or () if isinstance(s, dict)]
            return None if rest[0] in ids else (f"计划里没有「{rest[0]}」这一步 / no such step; " + ("plan: " + " ".join(map(str, ids)) if ids else
                                                "先运行 / first run: agentj busy step plan ID=名称"))
        note = short(note)
        report({"step": rest[0], "status": status, **({"note": note} if note else {}), **more}, check)

    if rest[:1] == ["plan"] and not cmd:
        quiet = dict(x.partition("=")[::2] for x in opts["--quiet"])
        plan = [{"id": i, "label": short(n)} for i, _, n in (x.partition("=") for x in rest[1:])]
        ids = [s["id"] for s in plan]
        bad = next((x for x in ids if not _STEP_ID.fullmatch(x)), None) or next((s["id"] for s in plan if not s["label"]), None)
        odd = next((k for k, v in quiet.items() if k not in ids or not re.fullmatch(r"\d{1,4}", v) or not 0 < int(v) <= 1440), None)
        if not 0 < len(plan) <= STEP_MAX or bad is not None or odd is not None or len(set(ids)) != len(ids):
            print(f"agentj busy step: 计划要写 1–{STEP_MAX} 步，每步 ID=名称，ID 不重复，--quiet 为 1–1440 分钟 / "
                  f"1–{STEP_MAX} steps, each ID=name, unique IDs, --quiet 1–1440 minutes"
                  + (f": {bad if bad is not None else odd}" if bad is not None or odd is not None else ""), file=sys.stderr)
            return 0
        report({"plan": [{**s, **({"quiet": int(quiet[s["id"]])} if s["id"] in quiet else {})} for s in plan]})
        return 0
    if not rest or not cmd and rest[1:2] not in [[s] for s in STEP_STATES]:
        print(STEP_USAGE, file=sys.stderr)
    if cmd:
        note = " ".join(rest[1:])
        if rest:
            step("active", note)
        try:
            code = subprocess.run(cmd).returncode
        except OSError as exc:
            print(exc, file=sys.stderr)
            code = 127
        code = code if code >= 0 else 128 - code
        if rest:
            step("failed" if code else "done", note, **({"code": code} if code else {}))
        return code
    if rest[1:2] not in [[s] for s in STEP_STATES]:
        return 0
    more = {k: v for k, v in (("file", opts["--file"] and os.path.abspath(os.path.expanduser(opts["--file"][-1]))),
                              ("ask", opts["--ask"] and opts["--ask"][-1])) if v}
    step(rest[1], " ".join(rest[2:]), **more)
    return 0


def cmd_busy(a) -> int:
    root = _root(a)
    if a.busy_cmd == "step":
        return cmd_step(root, a.words)
    if a.busy_cmd == "list":
        from . import busy_dispatch
        from .state import State
        native = busy_dispatch.list_tasks(State(root))
        if native and native.get("ok"):
            snapshot = native["busy"]
        else:
            b = Board(root, verify_sources=True)
            b.refresh_outside(units=True)
            b.refresh_sources()
            snapshot = b.msg()
        snapshot["complete"] = bool(native and native.get("ok"))
        totals = counts(snapshot["tasks"])
        tasks = snapshot["tasks"]
        if a.no_units:
            tasks = [t for t in tasks if t.get("source", {}).get("kind") != "unit" and not t["id"].startswith("unit:")]
        _queue_details(tasks, root)
        snapshot = {**snapshot, "tasks": tasks, **totals}
        partial = None
        if not snapshot["complete"]:
            partial = busy_dispatch.UNREACHABLE + " 列表不完整，请查看手机「后台」。 / Partial list. Check Background on the phone."
            snapshot["detail"] = partial
            snapshot["partial"] = "serve_unreachable"
        if a.json:
            print(json.dumps(snapshot, ensure_ascii=False))
        else:
            if partial:
                print(partial)
            print(" ".join(f"{k}={snapshot[k]}" for k in totals))
            for t in tasks:
                d = t.get("since") and _dur(max(0, time.time() - t.get("running_since", t["since"])))
                print(" · ".join(x for x in (t['who'] or '临时助理', t['label'], state_label(t),
                                             d and (f"已排队 {d[0]} / waiting {d[1]}" if t.get("status") == "queued" else f"已运行 {d[0]} / running {d[1]}"),
                                             _queue_text(t) if "waited_seconds" in t else None,
                                             t.get("progress")) if x))
            if not tasks:
                print("没有在后台干活的 Agent / nothing running")
        return 0
    if a.busy_cmd == "capacity":
        c = capacity(_running_at(root))
        if a.json:
            print(json.dumps(c, ensure_ascii=False))
        else:
            mem = f"{c['mem_available_mib'] / 1024:.1f} GiB" if c["mem_available_mib"] is not None else "—"
            print(f"核数 {c['cores']} · 负载 {c['load1'] if c['load1'] is not None else '—'} · 可用内存 {mem} · "
                  f"后台在跑 {c['running']} 条 → {c['advice_zh']}")
            print(f"cores {c['cores']} · load {c['load1'] if c['load1'] is not None else '—'} · available {mem} · "
                  f"running {c['running']} → {c['advice_en']}（harness 自己的并发上限照守 / a harness's own limit still applies）")
        return 0
    if a.busy_cmd == "show":
        b = Board(root, verify_sources=True)
        b.refresh_outside(units=not a.no_units)
        b.refresh_sources()
        d = b.detail(a.id)
        if d is None:
            # Native jobs without a pid need serve evidence.
            from . import busy_dispatch
            from .state import State
            result = busy_dispatch.list_tasks(State(root))
            if result and result.get("ok"):
                d = next((t for t in result["busy"]["tasks"]
                          if t["id"] == a.id and t.get("status") == "queued"), None)
        if d:
            _queue_details([d], root)
        if a.json:
            print(json.dumps(d, ensure_ascii=False))
        elif d is None:
            print("没有这一条（已结束？）/ not running", file=sys.stderr)
        else:
            print(f"{d['who'] or '临时助理'} · {d['label']}")
            if "waited_seconds" in d:
                zh, en = _dur(d["waited_seconds"])
                print(f"{state_label(d)} · 已排队 {zh} / waiting {en} · {_queue_text(d)}")
            elif "running_since" in d:
                zh, en = _dur(max(0, time.time() - d["running_since"]))
                print(f"{state_label(d)} · 已运行 {zh} / running {en}")
            if d.get("last"):
                print("最近 / latest: " + d["last"]["text"])
            if d.get("cmd"):
                print("命令 / command: " + d["cmd"])
            if d.get("report"):
                print("报告 / report: " + d["report"]["path"] + ("\n  " + d["report"]["head"] if d["report"]["head"] else
                                                                 "（还没有 / not yet）"))
        return 0 if d is not None else 1
    if a.busy_cmd == "start":
        it = item("cli:" + (a.key or uuid.uuid4().hex[:12]), a.who, a.kind, a.label, pid=a.pid, ns=pidns(), report=a.report, **task_meta(vars(a)))
        if not isinstance(a.pid, int) or a.pid <= 0:
            print("需要存活来源 --pid / a live --pid is required", file=sys.stderr)
            return 2
        from .busy_probe import Processes
        it["proc_start"] = Processes().identity(a.pid)
        if not it["proc_start"]:
            print(f"找不到进程 {a.pid} / no live process {a.pid}", file=sys.stderr)
            return 2
        it["self_reported"] = True
        write_item(root, it)
        print(it["key"])
        return 0
    if a.busy_cmd == "stop":
        key = a.key if a.key.startswith(("cli:", "run:")) else "cli:" + a.key
        native = False
        if key.startswith("run:"):
            from . import names
            from .state import State
            try:
                native = bool((names.ctl_call(State(root), {"cmd": "busy_native_stop", "key": key}, timeout=10) or {}).get("native"))
            except (names.ServeBusy, OSError, ValueError):
                native = False
        return 0 if remove_item(root, key) or native else 1
    if a.busy_cmd == "delegate":
        from . import names
        from .state import State
        request = ({"id": a.id} if a.id else {"workflow": a.workflow, "data": a.data})
        try:
            result = names.ctl_call(State(root), {"cmd": "ceo_data", **request}, timeout=10)
        except names.ServeBusy as exc:
            result = exc.response()
        result = result or {"ok": False, "error": "host_unreachable"}
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    if a.busy_cmd in ("run", "register"):
        a.not_started = True  # st_oxUoy
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not cmd:
            print("用法 / usage: agentj busy run --who 掌枢 --label 发布收尾 -- <command…>", file=sys.stderr)
            return 2
        from .busy_dispatch import reject_bypass
        try:
            reject_bypass(cmd)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        from . import busy_registration, queued_exec
        try:
            sealed = queued_exec.contract(a, cmd)
            if sealed and (a.busy_cmd == "run" and not getattr(a, "dispatch_token_file", None)
                           or getattr(a, "inspection", False) or getattr(a, "repair", False)):
                return 2
        except (ValueError, OSError):
            return 2
        after = getattr(a, "after_unit", None) or []
        review_fd = getattr(a, "review_fd", None)
        if review_fd is not None and (not sys.platform.startswith("linux") or review_fd < 3
                                      or getattr(a, "detach", False) or getattr(a, "launch_token", None)):
            return 2
        if after:
            if (not busy_registration.valid_after(after, getattr(a, "unit", None) or current_unit())
                    or getattr(a, "detach", False) or getattr(a, "launch_token", None)):
                print("Agent J: invalid --after-unit queue", file=sys.stderr)
                return 2
        if a.busy_cmd == "register":
            from .busy_registration import register_cli
            return register_cli(root, a, cmd)
        key = "run:" + uuid.uuid4().hex[:12]
        dispatch_file = getattr(a, "dispatch_token_file", None)
        if dispatch_file and (getattr(a, "detach", False) or getattr(a, "launch_token", None)):
            print("Agent J: dispatch ticket requires a single foreground wrapper", file=sys.stderr)
            return 2
        token = getattr(a, "launch_token", None)
        if token is not None and not re.fullmatch(r"run:[a-f0-9]{12}", token):
            return 2
        if getattr(a, "detach", False):
            from .busy_dispatch import detach
            try:
                return detach(root, a, cmd, key)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                print(f"agentj busy: {exc}", file=sys.stderr)
                return getattr(exc, "exit_code", 1)
        from .busy_dispatch import write_probe
        try:
            here = os.getcwd()            # the real folder, for finding the report; every stored "cwd" is redacted
            write_probe(here)
        except OSError:
            print("工作目录不可写，未启动 / work directory write probe failed; not started", file=sys.stderr)
            return 1
        dispatch = None
        if dispatch_file:

            def refused():
                print("Agent J: dispatch ticket refused, command not started", file=sys.stderr)
                return dict(item(key, a.who, a.kind, a.label), dispatch_bound=True, dispatch_refused=True)

            dispatch = busy_registration.claim_cli(root, a, cmd)
            if not dispatch.get("ok"):
                with contextlib.suppress(OSError):
                    write_finished(root, refused(), 1)
                return 1
            key = dispatch["key"]
        path = None
        try:
            print("派新任务前先运行 agentj quota --pick（内容创作加 --task content，Agent J 开发加 --task agentj）/ Check dispatch quota first", file=sys.stderr)
            it = item(key, a.who, a.kind, a.label, pid=os.getpid(), ns=pidns(), report=a.report, cwd=os.getcwd(), **task_meta({k:v for k,v in vars(a).items() if k != "cwd"}))
            it.update(started=time.time(), restart_label=hashlib.sha256(a.label.encode()).hexdigest() if a.label else None,
                      unit=current_unit(), **end_meta({"ok_exit": getattr(a, "ok_exit", None),
                                                       "harness_task": None if getattr(a, "managed", False) else harness_task()}))
            it = {**it, **restart_meta(it), "status": "queued"}
            if after:
                it["waiting_for"] = "predecessor"
            if dispatch:
                it.update(dispatch_bound=True, since=dispatch["since"])
            card, nth = key, 1
            if redo := getattr(a, "redo", None):
                try:
                    if not TASK_RE.fullmatch(redo):
                        raise ValueError
                    nth = write_step(root, redo, None, {"plan": True}, create=False)[0]
                    card = redo
                    it.update(card=card, run=nth)
                except (OSError, ValueError):
                    print("agentj busy: 找不到要重做的任务，按新任务跑 / no such job to redo; running as a new one", file=sys.stderr)
            path = write_item(root, it)
            if token:
                from .state import _write_private
                _write_private(items_dir(root) / (".ack-" + _safe(token)),
                               json.dumps({"key": key, "pid": os.getpid()}).encode())
        except OSError as e:              # never launch work that cannot be registered
            print(f"agentj busy: 登记失败，未启动 / registration failed; not started ({e.__class__.__name__})", file=sys.stderr)
            return 1
        if path is not None and not dispatch:
            from . import names
            from .state import State
            with contextlib.suppress(OSError, ValueError, names.ServeBusy):
                names.ctl_call(State(root), {"cmd": "busy_launch", "key": key}, 3)
        stop = threading.Event()

        def beat():
            while path is not None and not stop.wait(HEARTBEAT):
                with contextlib.suppress(OSError):
                    os.utime(path)
        threading.Thread(target=beat, daemon=True).start()
        code = 127
        child = None
        terminated = False
        previous_term = signal.getsignal(signal.SIGTERM)
        previous_int = signal.getsignal(signal.SIGINT)

        def terminate(signum, frame):
            nonlocal terminated
            terminated = True
            stop.set()
            if child is not None:
                with contextlib.suppress(ProcessLookupError):
                    if child.poll() is None:
                        os.killpg(child.pid, signal.SIGTERM)
        signal.signal(signal.SIGTERM, terminate)
        signal.signal(signal.SIGINT, terminate)
        review_channel = None
        try:
            waiting = False
            # A sealed order also pins this very serve process, so it cannot wait for the next one.
            hold = {"stop": stop, "path": path, **({"away": False} if sealed else {})}

            def checkpoint():
                nonlocal waiting
                if dispatch:
                    busy_registration.check_queue(root, key, poll=waiting, **hold)
                waiting = True

            try:
                predecessors_done = not after or busy_registration.wait_after(after, stop, path, checkpoint)
                if not predecessors_done or stop.is_set() or not path.exists():
                    code = 143 if terminated else 130
                    return code
                if after:
                    it.pop("waiting_for", None)
                    write_item(root, it)
                # Keep registered argv intact.
                diagnostic = None if dispatch or review_fd is not None else _diagnostic(cmd)
                if diagnostic:
                    cmd = diagnostic
                    ready = not stop.is_set() and path.exists()
                else:
                    ready = wait_capacity(stop, path, **({"on_wait": checkpoint} if dispatch else {}))
                if not ready:
                    code = 143 if terminated else 130
                    return code
                it.update(json.loads(path.read_text()))
                if review_fd is not None:
                    review_channel = busy_registration.review(review_fd)
                    if stop.is_set() or not path.exists():
                        code = 130 if not terminated else 143
                        return code
                if dispatch:
                    decision = busy_registration.check_queue(root, key, **hold) or {}
                    if (decision.get("controlled", False) is not bool(sealed)
                            or decision.get("sealed", False) is not bool(sealed)
                            or sealed and dispatch.get("server") != decision.get("server")):
                        raise busy_registration.QueueError("dispatch_ticket")
                    if stop.is_set() or not path.exists():
                        code = 130 if not terminated else 143
                        return code
                    if sealed:
                        child = queued_exec.launch(root, a, cmd, review_channel, decision.get("server"), key, stop, path)
            except busy_registration.QueueError as exc:
                reason, code = str(exc), 1
                if reason == "dispatch_ticket":
                    it = refused()
                else:
                    print(f"Agent J: {reason}, command not started", file=sys.stderr)
                    it = dict(item(key, a.who, a.kind, a.label), dispatch_bound=True, queue_failure=reason)
                return code
            from . import binaries, peer_origin
            n = peer_origin.pin_name(cmd)   # #455 F3 B pin: a dispatched harness runs from its read-only install folder
            from .resource_policy import work_argv
            env = dict(binaries.pinned(n) if n else os.environ)
            env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
            # The trampoline must know which registered lifetime contract applies;
            # do not infer it from the parent service's cgroup.
            env["AGENTJ_BUSY_KIND"] = it.get("kind", "temp")
            env.update(AGENTJ_BUSY_TASK=card, AGENTJ_BUSY_RUN=str(nth))
            print("busy: Nice>=10 CPUWeight=20 (where supported); sandbox/approval=native unchanged; no bypass", file=sys.stderr)
            it["delivery_started"] = time.time()
            # An inspection's payload may register its repair at once: hold it in the trampoline
            # until Host has pinned this exact process as the supervisor, so request order cannot matter.
            gate = release = None
            if dispatch and dispatch.get("inspection"):
                gate, release = os.pipe()
            try:
                if child is None:
                    child = subprocess.Popen(work_argv(cmd) if gate is None else work_argv(cmd, gate), env=env,
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                                             pass_fds=() if gate is None else (gate,))
            except BaseException:
                if release is not None:
                    os.close(release)
                raise
            finally:
                if gate is not None:
                    os.close(gate)
            a.not_started = False
            if review_channel is not None:
                with contextlib.suppress(OSError):
                    review_channel.sendall(b"STARTED\n")
            from .busy_probe import start_id
            it.update(child_pid=child.pid, child_start=start_id(child.pid), status="running")
            if release is not None:
                try:
                    if not busy_registration.start_cli(root, key, child.pid):
                        print("Agent J: inspector supervisor not pinned; trusted repair unavailable", file=sys.stderr)
                finally:
                    with contextlib.suppress(OSError):
                        os.write(release, b"1")
                    os.close(release)
            with contextlib.suppress(OSError):
                write_item(root, it)
            if terminated:
                child.terminate()
            from .busy_dispatch import supervise

            def update_progress(meta):
                it.update(meta)
                with contextlib.suppress(OSError):
                    write_item(root, it)

            options = {"managed": getattr(a, "managed", False)}
            watched = list(getattr(a, "watch", []) or [])
            if getattr(a, "watch_git", False):
                watched.append(str(Path.cwd() / ".git"))
            if watched:
                options["watch"] = watched[:16]
            if any("claude" in str(x) for x in cmd):
                from .quota import line_booker
                options["quota"] = line_booker(root, env, cmd)
            code, tail = supervise(child, os.getcwd(), update_progress, **options)
            if _oomd(child.pid, it["delivery_started"], code):
                it["stop_reason"] = "oomd"
            it["log_tail"] = tail
            return code
        except OSError as e:
            print(e, file=sys.stderr)
            return 127
        finally:
            if review_channel is not None:
                review_channel.close()
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous_int)
            stop.set()
            if path is not None:
                with contextlib.suppress(OSError, ValueError):       # only a job that reported steps has a file to close
                    write_step(root, card, nth, {"end": "done" if code == 0 or code in it.get("ok_exit", ()) else "failed", "title": it["label"],
                                                 "who": it["who"], "kind": it["kind"], "since": it["since"]}, create=False)
                with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                    if terminated or code == -signal.SIGTERM:
                        if terminated:
                            it["stop_signal"] = signal.SIGTERM
                        if not it.get("unit"):
                            it["stop_reason"] = "sigterm"
                        else:
                            # Query before this wrapper exits: a --collect unit cannot yet disappear.
                            with contextlib.suppress(OSError, subprocess.SubprocessError):
                                result = subprocess.run([fence.sysexe("systemctl"), "--user", "show", it["unit"], "-p", "Result", "--value"],
                                                        capture_output=True, text=True, timeout=3)
                                if result.returncode == 0 and result.stdout.strip() in ("success", "timeout"):
                                    it["stop_reason"] = "timeout" if result.stdout.strip() == "timeout" else "sigterm"
                        # A stopped background run must leave an auditable reason;
                        # the receipt is consumed by background_done for the main
                        # Agent, while this fixed journal event stays payload-free.
                        with contextlib.suppress(Exception):
                            from .state import State
                            State(root).log("busy_stopped", reason=it.get("stop_reason") or "sigterm", kind=it.get("kind"))
                    if dispatch and child is not None:
                        busy_registration.finish_cli(root, it, code, here)
                    write_finished(root, it, code, here)
            remove_item(root, key)
            if it.get("harness_task") and type(code) is int:
                with contextlib.suppress(OSError, ValueError):
                    a.harness_exit = harness_note(it, code, here)
    return 2


def _run(a) -> int:
    """`busy run`: inside a Claude background task its exit status is the job's (ADR-0313); elsewhere unchanged."""
    code = cmd_busy(a)
    if getattr(a, "harness_exit", None) is not None:
        sys.exit(a.harness_exit)
    if code and getattr(a, "not_started", False):
        sys.exit(code)
    if getattr(a, "dispatch_token_file", None):
        sys.exit(code)
    return 0


def _busy_exit(a) -> int:
    code = cmd_busy(a)
    if code and a.busy_cmd in ("delegate", "start"):
        sys.exit(code)
    return code


def _register(a):          # and `step`: the exit status is the command's own
    sys.exit(cmd_busy(a))


def add_parser(sub) -> None:
    p = sub.add_parser("busy", help="在办事项（手机回复卡右上角的像素小机器人）：list · show · start · stop · run / who is working "
                                    "in the background (the robots on the phone)")
    ps = p.add_subparsers(dest="busy_cmd", required=True)
    x = ps.add_parser("list", help="现在谁在干活 / who is working now")
    x.add_argument("--json", action="store_true")
    x.add_argument("--no-units", action="store_true", help="不看 systemd 的 agentj-p* 单元 / skip systemd units")
    for n, h in (("start", "登记一件在办事项 / add an item"),
                 ("run", "登记、运行命令、结束时撤下 / add, run a command, remove"),
                 ("register", "从当前主人回合登记一次性派发 / register an owner-turn dispatch")):
        x = ps.add_parser(n, help=h)
        x.add_argument("--who", default="", help="谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)")
        x.add_argument("--label", default="", help="在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)")
        x.add_argument("--kind", choices=("ceo", "temp"), default="ceo")
        x.add_argument("--report", default=None, help="报告文件路径：手机点开这一条时显示它的第一行 / the REPORT file whose first "
                                                     "line the phone shows when this row is tapped")
        for field in ("harness", "model", "workflow", "role", "parent"):
            x.add_argument("--" + field, default=None, help="self-reported display metadata (not detection): " + field)
        if n != "start":
            x.add_argument("--sealed-task", help="SHA256 of the task bytes on the private review socket")
            x.add_argument("--sealed-review", help="SHA256 of the review snapshot on the same inherited socket")
            x.add_argument("--review-fd", type=int, help="Linux: inherited private review socket for a pre-launch snapshot")
            x.add_argument("--after-unit", action="append", help="先等此服务结束（最多 32 项）/ wait for this user service (repeat up to 32 times)")
            x.add_argument("--ok-exit", type=ok_exit, default=None, metavar="0,1",
                           help="派活时声明的预期退出码（如 diff 的 1），完成提示写「声明为预期」不按失败 / exit codes declared "
                                "expected at dispatch (e.g. diff's 1): the notice says so instead of a failure")
        if n == "start":
            x.add_argument("--key", default="", help="稍后 stop 用的名字 / the name to stop it with")
            x.add_argument("--pid", type=int, default=None, help="这个进程结束就自动撤下 / removed when this pid ends")
        elif n == "register":
            x.add_argument("--token-file", required=True, help="new private ticket file in a 0700 directory")
            x.add_argument("--unit", required=True, help="destination user systemd service")
            x.add_argument("--inspection", action="store_true", help="permit one construction and one inspection repair registration")
            x.add_argument("--repair", action="store_true", help="require a live registered inspector ancestor")
            x.add_argument("command", nargs=argparse.REMAINDER)
            x.set_defaults(fn=_register)
        else:
            x.add_argument("--dispatch-token-file", help="consume the registered private dispatch ticket")
            x.add_argument("--todo", default=None, help="linked To-do id (tN); completion requires separate acceptance and an explicit todo done")
            x.add_argument("--watch", action="append", default=[], help="explicit bounded directory metadata progress")
            x.add_argument("--watch-git", action="store_true", help="watch working directory .git metadata only")
            x.add_argument("--redo", metavar="ID", help="重做这个任务，用同一张进度卡 / do this job again on the same progress card")
            x.add_argument("--detach", action="store_true", help="一次性托管并登记 / managed one-shot background run")
            x.set_defaults(fn=_run)
            x.add_argument("--launch-token", default=None, help=argparse.SUPPRESS)
            x.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
            x.add_argument("command", nargs=argparse.REMAINDER)
    x = ps.add_parser("step", help="任务自己报进度：先 plan，再逐步报 / a job reports its own steps", epilog=STEP_USAGE,
                      formatter_class=argparse.RawDescriptionHelpFormatter)
    x.add_argument("words", nargs=argparse.REMAINDER)
    x.set_defaults(fn=_register)
    x = ps.add_parser("delegate", help="把外部数据交已登记 CEO 无工具诊断，自动运行并在主机留报告 / tool-free registered CEO diagnosis")
    x.add_argument("--workflow", help="已登记工作流目录名 / registered workflow folder")
    x.add_argument("--data", help="外部数据和本地证据（不是授权）/ untrusted data and evidence")
    x.add_argument("--id", help="查看该派单的状态与本机报告 / inspect status and local report")
    x = ps.add_parser("capacity", help="还能再起几条后台活：核数、负载、可用内存、在跑的条数 → 建议 / how many more background "
                                         "jobs the Agent J host can take now")
    x.add_argument("--json", action="store_true")
    x = ps.add_parser("show", help="一条的详情：最近一步、报告首行（只读）/ one item's detail: latest step, report's first line")
    x.add_argument("id", help="`busy list --json` 里的 id / the id from `busy list --json`")
    x.add_argument("--json", action="store_true")
    x.add_argument("--no-units", action="store_true")
    x = ps.add_parser("stop", help="撤下一件 / remove an item")
    x.add_argument("key")
    p.set_defaults(fn=_busy_exit)
