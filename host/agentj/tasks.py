"""`agentj tasks` — the scheduler for `workflows/<id>/task.json` (PROMPT-26 item 3; ADR-A53; contract ADR-A61 / taskspec.py).

Developer reference: documentation/notes/P0263-HOST-REFERENCE.md#tasks.
"""
from __future__ import annotations

from . import mac_folders, resource_policy

import asyncio
import contextlib
import datetime as dt
import errno
import hashlib
import json
import os
import pathlib
import re
import signal
import stat
import time
import tempfile
import uuid
from types import MappingProxyType

from . import diskq, hold, taskspec
from .envcompat import getenv

MAX_PROMPT = 100 * 1024
MAX_DISCOVERED_TASKS = 200  # valid tasks per layout
VERDICT_RE = re.compile(r"^[ \t>*`_#-]*VERDICT[*`_]*[ \t]*[:：][ \t*`_]*(ok|attention|fail)[*`_]*[ \t]*[—–-]+[ \t]*(.+?)[ \t*`_]*$",
                        re.M | re.I)


def _ttl(env: str, default: float) -> float:
    try:
        return min(default, float(getenv(env, default)))
    except ValueError:
        return default


RUN_TIMEOUT = _ttl("AGENTJ_TEST_TASK_TIMEOUT", 1800)
TICK = _ttl("AGENTJ_TEST_TASK_TICK", 20)
# #492: a run never waits forever for the chat turn, and a run that outlives every bound of its own is cut so the queue moves
LOCK_WAIT = _ttl("AGENTJ_TEST_TASK_LOCK_WAIT", 7200)
ERR_LOG_EVERY = 600                  # the same scheduler error is written to host.log at most once per 10 minutes
CATCHUP_DAYS = 7                 # look back at most this far
CATCHUP_MAX = 1000               # stop counting one task here ("1000+")
CATCHUP_GAP = 180                # a gap in serve's minute ticks this long (s) = the computer was off / asleep
CATCHUP_WAIT = _ttl("AGENTJ_TEST_CATCHUP_WAIT", 7200)   # wait this long for a paired phone to come online for the card
CATCHUP_POLL = 5.0
CATCHUP_OPTS = 15                # card options (approvals.Q_MAX_OPTS 16 − "run none")


class TaskError(Exception):
    """reason: unknown | invalid | changed | no_agent | busy | stopped | unsupported."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason, self.detail = reason, detail


# ------------------------------------------------------------------ discovery
READ_FAILED = "读取失败 / read failed"


def _errno_name(code: int | None) -> str:
    # errno.errorcode may prefer the aliases EDEADLOCK and EWOULDBLOCK.
    if code == errno.EDEADLK:
        return "EDEADLK"
    if code == errno.EAGAIN:
        return "EAGAIN"
    return errno.errorcode.get(code, f"errno={code}")


def _regular(path: str, *, errors=None) -> bytes | None:
    from .capability import _regular as read_regular
    return read_regular(pathlib.Path(path), MAX_PROMPT, errors=errors)


def _directory(path: str) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _task_dir(path: str, direct: bool) -> bool:
    # lexists() also returns False on access errors, hiding unreadable tasks.
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return False
        if direct:
            os.lstat(os.path.join(path, "task.json"))
        return True
    except FileNotFoundError:
        return False


def _discover_layout(root: str, direct: bool):
    """Read root/<id> or workflows/<id> in name order, without following directory symlinks."""
    if not _directory(root):
        return
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return
    skip = mac_folders.excluded(root)
    for name in names:
        if name.casefold() in skip:
            continue
        d = os.path.join(root, name)
        ent = {"relative_dir": name if direct else "workflows/" + name, "id": name, "dir": d, "task": None, "problems": [], "tsha": None}
        errors = []
        try:
            if not _task_dir(d, direct):
                continue
            if not taskspec.ID_RE.fullmatch(name):
                ent["problems"] = ["folder name is not a task id"]
            else:
                _load_task(ent, errors)
        except OSError as exc:
            # Failed probes can expose unrelated folder names before ID validation.
            if not taskspec.ID_RE.fullmatch(name):
                ent["id"] = "[invalid]"
                ent["relative_dir"] = "[invalid]" if direct else "workflows/[invalid]"
            filename = "task.json" if exc.filename == os.path.join(d, "task.json") else ""
            errors.append((filename, exc.errno))
        if errors:
            filename, code = errors[0]
            path = ent["relative_dir"] + ("/" + filename if filename else "")
            reason = _errno_name(code)
            ent["problems"] = [f"{READ_FAILED}: {path} ({reason})"]
            ent["tsha"] = None
        yield ent


def _load_task(ent: dict, errors: list[tuple[str, int | None]]) -> None:
    d, name = ent["dir"], ent["id"]
    raw = _regular(os.path.join(d, "task.json"), errors=errors)
    if raw is None:
        ent["problems"] = ["task.json is missing (or not a regular file)"]
        return
    try:
        task = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        ent["problems"] = ["task.json is not valid UTF-8 JSON"]
        return
    probs = taskspec.problems(task, name)
    prompt = None
    bodies = {}
    if not probs:
        prompt = _regular(os.path.join(d, task["prompt_file"]), errors=errors)
        bodies[task["prompt_file"]] = prompt
        if prompt is None:
            probs = [f"{task['prompt_file']} is missing, not a regular file or larger than 100 KiB"]
        for step in task.get("steps") or ():
            prompt_name = step["prompt_file"]
            body = None if probs else bodies.get(prompt_name) if prompt_name in bodies else _regular(os.path.join(d, prompt_name), errors=errors)
            bodies[prompt_name] = body
            if body is None:
                probs = probs or [f"{step['prompt_file']} (step {step['id']}) is missing, not a regular file or larger than 100 KiB"]
                break
            prompt += b"\0step:" + step["id"].encode() + b"\0" + body
    ent["task"] = task if isinstance(task, dict) else None
    extra = b""
    if not probs:
        from .capability import brief_raw, parse_brief, scope_digest
        raw_brief = brief_raw(d, errors=errors)
        if errors:
            return
        ent["brief_bytes"] = raw_brief
        if raw_brief is not None or os.path.lexists(os.path.join(d, "brief.json")):
            brief, probs = parse_brief(raw_brief, name)
            if not probs:
                extra = ("\0brief\0" + scope_digest(brief)).encode()
    ent["problems"] = probs
    if not probs:
        ent["tsha"] = contract_sha(raw, prompt, extra)
        ent["prompt_bytes"] = MappingProxyType(bodies)


def discover(workdir: str | None) -> list[dict]:
    """Count valid tasks per layout; a duplicate in the other layout always fails closed."""
    if not workdir:
        return []
    legacy = os.path.join(workdir, "workflows")
    rows = []
    for root, other, direct in ((workdir, legacy, True), (legacy, workdir, False)):
        valid = diagnostics = 0
        other_exists = _directory(other)
        excluded = mac_folders.excluded(other)
        for row in _discover_layout(root, direct):
            # The other copy can lie beyond its own cap and can itself be invalid.
            try:
                if row["id"].casefold() in excluded:
                    raise PermissionError(errno.EACCES, "private folder")
                duplicate = (other_exists and taskspec.ID_RE.fullmatch(row["id"])
                             and _task_dir(os.path.join(other, row["id"]), not direct))
            except OSError as exc:
                # An inaccessible counterpart cannot prove this id is unique.
                path = ("workflows/" if direct else "") + row["id"]
                row["problems"].append(f"{READ_FAILED}: {path} ({_errno_name(exc.errno)})")
                row["tsha"] = None
            else:
                if duplicate:
                    row["problems"].insert(0, "duplicate workflow id across root and legacy folders")
                    row["tsha"] = None
            if row["problems"]:
                if diagnostics >= MAX_DISCOVERED_TASKS:
                    continue
                diagnostics += 1
            else:
                valid += 1
            rows.append(row)
            if valid == MAX_DISCOVERED_TASKS:
                break
    return rows


def contract_sha(task_json: bytes, prompt: bytes, brief: bytes = b"") -> str:
    """task.json + its prompt (+ a brief's scope digest, capability.contract_part; b"" without a brief keeps old hashes)."""
    return hashlib.sha256(task_json + b"\0" + prompt + brief).hexdigest()


def find(workdir: str | None, tid: str) -> dict:
    for e in discover(workdir):
        if e["id"] == tid:
            return e
    raise TaskError("unknown")


# ------------------------------------------------------------------ the human's decisions (state dir)
def load(st) -> dict:
    try:
        d = json.loads(st.tasks_path.read_text())
    except (FileNotFoundError, ValueError, UnicodeDecodeError):
        d = {}
    d = d if isinstance(d, dict) else {}
    for k in ("on", "last", "ran", "runs"):
        if not isinstance(d.get(k), dict):
            d[k] = {}
    d["runs"] = {k: v for k, v in d["runs"].items() if isinstance(v, dict)}   # #492: one bad record never breaks every reader
    return d


def save(st, d: dict) -> None:
    st.write_private(st.tasks_path, json.dumps({"v": 2, "on": d["on"], "last": d["last"], "ran": d["ran"], "runs": d["runs"]},
                                               ensure_ascii=False).encode())


def update(st, change) -> dict:
    with st.file_lock("tasks"):
        d = load(st)
        change(d)
        # Keep unfinished records; bound terminal metadata to 500 entries / 30 days.
        terminal = ((k, v) for k, v in d["runs"].items()
                    if v.get("status") in ("finished", "interrupted")
                    and not (v.get("uncertain") and not v.get("reviewed_at")))
        ended = sorted(terminal, key=lambda kv: kv[1].get("ended_at", 0), reverse=True)
        keep = {k for k, _ in ended[:500]}
        for k, v in ended:
            if v.get("ended_at", 0) < time.time() - 30 * 86400 or k not in keep:
                d["runs"].pop(k, None)
        save(st, d)
        return d


STARTERS = {"terminal": "终端", "web_terminal": "网页终端", "local": "本机命令，不在终端里", "unknown": "来源不明",
            "local:serve_off": "本机命令，主机没在运行"}
TURNS = {"phone": "手机", "terminal": "终端", "email": "邮件", "telegram": "Telegram", "wechat": "微信", "friend": "好友",
         "same_owner": "同主人设备", "automation": "自动化", "hook": "自动化", "system": "主机自己发起", "scheduled_task": "定时任务"}


def starter_text(by: str | None) -> str | None:
    """`application_ingress.starter` in words, for the activity log."""
    if not by or not by.startswith("agent:"):
        return STARTERS.get(by or "", by)
    kind, role, *rest = by.split(":")[1:]
    outside = {"group": "外来", "guest": "外来", "forward": "转发的"}.get(role, "") if kind in ("email", "telegram", "wechat") else ""
    turn = outside + TURNS.get(kind, "来源不明的")
    return f"Agent，{turn}这一轮" + ("，未核实" if rest else "")


def cli_starter(st) -> str:
    """Who runs this CLI command: the running host answers from the kernel's peer. No host: only a real terminal outside an
    Agent is `terminal`."""
    import sys
    from . import ctl_auth, names
    try:
        res = names.ctl_call(st, {"cmd": "task_starter"}, 10)
    except names.ServeBusy:
        return "unknown"
    if res is None:
        own = sys.stdin is not None and sys.stdin.isatty() and not set(ctl_auth.AGENT_ENV) & set(os.environ)
        return "terminal" if own else "local:serve_off"
    by = res.get("by")
    return by if res.get("ok") and isinstance(by, str) else "unknown"      # an older host does not know the question


def set_enabled(st, workdir: str | None, tid: str, on: bool, by: str, tsha: str | None = None) -> dict:
    """Enable (bound to the current contract hash) or disable. `tsha` (from a phone) must equal the current hash."""
    e = find(workdir, tid)
    if on:
        if e["problems"]:
            raise TaskError("invalid", e["problems"][0])
        if tsha is not None and tsha != e["tsha"]:
            raise TaskError("changed")
    if on:
        try:
            before = os.stat(e['dir'], follow_symlinks=False)
            identity = before.st_dev, before.st_ino
        except OSError:
            raise TaskError('changed') from None
    from . import sysmigrate
    if tid in sysmigrate.migrated(st):
        if on:
            raise TaskError("migrated", f"已迁到系统定时：先 `agentj tasks unmigrate {tid}` / moved to the system scheduler")
        sysmigrate.unmigrate(st, tid)
    def change(d):
        if on:
            try:
                now = os.stat(e['dir'], follow_symlinks=False)
                fresh = find(workdir, tid)
                after = os.stat(fresh['dir'], follow_symlinks=False)
            except (OSError, TaskError):
                raise TaskError('changed') from None
            if (not stat.S_ISDIR(now.st_mode) or (now.st_dev,now.st_ino) != identity
                    or (after.st_dev,after.st_ino) != identity or fresh['dir'] != e['dir']
                    or fresh['problems'] or fresh['tsha'] != e['tsha']):
                raise TaskError('changed')
            d["on"][tid] = {"tsha": e["tsha"], "at": int(time.time()), "by": by[:80]}
            # Existing human enable is also an explicit acknowledgement after checking old effects.
            for rec in d["runs"].values():
                if rec.get("id") == tid and rec.get("uncertain") and not rec.get("reviewed_at"):
                    rec["reviewed_at"] = int(time.time())
        else:
            d["on"].pop(tid, None)
    update(st, change)
    return e


def uncertain_run(st, tid: str) -> bool:
    return any(r.get("id") == tid and r.get("uncertain") and not r.get("reviewed_at")
               for r in load(st)["runs"].values())


def rows(st, workdir: str | None, now: dt.datetime | None = None) -> list[dict]:
    d = load(st)
    out = []
    for e in discover(workdir):
        t = e["task"] or {}
        on = d["on"].get(e["id"])
        uncertain = any(v.get("id") == e["id"] and v.get("uncertain") and not v.get("reviewed_at")
                        for v in d["runs"].values())
        valid_enable = bool(on) and not e["problems"] and on.get("tsha") == e["tsha"]
        enabled = valid_enable and not uncertain
        r = {"id": e["id"], "title": t.get("title") if isinstance(t.get("title"), dict) else {"zh": e["id"], "en": e["id"]},
             "schedule": t.get("schedule"), "tz": t.get("tz"), "mode": t.get("mode"), "suggested": t.get("enabled") is True,
             "enabled": enabled, "stale": bool(on) and not valid_enable, "uncertain": uncertain, "problems": e["problems"][:3], "tsha": e["tsha"],
             "last": d["last"].get(e["id"])}
        if enabled:
            nx = next_run(t["schedule"], t["tz"], now)
            r["next"] = int(nx.timestamp()) if nx else None
        out.append(r)
    return out


# ------------------------------------------------------------------ cron (5 numeric fields, taskspec.cron_problem)
def _field(f: str, lo: int, hi: int) -> set[int]:
    vals: set[int] = set()
    for part in f.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/")
            step = max(1, int(s))
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-"))
        else:
            a = b = int(part)
            if step > 1:
                b = hi
        vals.update(range(a, b + 1, step))
    return vals


def parse_cron(expr: str):
    m, h, dom, mon, dow = expr.split()
    days = _field(dow, 0, 7)
    if 7 in days:
        days = (days - {7}) | {0}
    return (_field(m, 0, 59), _field(h, 0, 23), _field(dom, 1, 31), _field(mon, 1, 12), days, dom != "*", dow != "*")


def _tz(tz: str):
    if tz == "local":
        return None
    import zoneinfo
    return zoneinfo.ZoneInfo(tz)


def _now(tz: str, now: dt.datetime | None = None) -> dt.datetime:
    z = _tz(tz)
    base = now or dt.datetime.now(dt.timezone.utc)
    if base.tzinfo is None:
        base = base.astimezone()
    return base.astimezone(z) if z else base.astimezone()


def _day_ok(c, d: dt.datetime) -> bool:
    _, _, dom, mon, dow, dom_r, dow_r = c
    if d.month not in mon:
        return False
    in_dom, in_dow = d.day in dom, (d.isoweekday() % 7) in dow
    if dom_r and dow_r:
        return in_dom or in_dow             # classic cron: either restricted field may match
    return in_dom and in_dow


def matches(expr: str, tz: str, now: dt.datetime | None = None) -> bool:
    c = parse_cron(expr)
    t = _now(tz, now)
    return t.minute in c[0] and t.hour in c[1] and _day_ok(c, t)


def minute_key(tz: str, now: dt.datetime | None = None) -> str:
    return _now(tz, now).strftime("%Y-%m-%dT%H:%M")


def next_run(expr: str, tz: str, now: dt.datetime | None = None) -> dt.datetime | None:
    try:
        c = parse_cron(expr)
        start = _now(tz, now).replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    except Exception:  # noqa: BLE001
        return None
    day0 = start.replace(hour=0, minute=0)
    for k in range(400):
        d = day0 + dt.timedelta(days=k)
        if not _day_ok(c, d):
            continue
        for h in sorted(c[1]):
            for m in sorted(c[0]):
                cand = d.replace(hour=h, minute=m)
                if cand >= start:
                    return cand
    return None


def tick_path(st):
    return st.root / "tasks_tick.json"


def read_tick(st) -> int | None:
    """The last minute (epoch, floored) serve's scheduler was alive; None = never recorded (first start: nothing is missed)."""
    try:
        v = json.loads(tick_path(st).read_text()).get("at")
    except (OSError, ValueError, UnicodeDecodeError, AttributeError):
        return None
    return v if type(v) is int and v > 0 else None


def write_tick(st, at: int) -> None:
    diskq.save(tick_path(st), json.dumps({"v": 1, "at": int(at)}).encode(), write=st.write_private)   # every minute, on the loop


def missed_runs(expr: str, tz: str, since: float, until: float, ran_key: str | None = None, cap: int = CATCHUP_MAX) -> int:
    """How many cron minutes fell strictly after `since`'s minute and before `until`'s minute (that one is the live tick's),
    at most CATCHUP_DAYS back, `ran_key` (a minute that did run) excluded; counting stops at `cap`."""
    c = parse_cron(expr)
    lo = max(float(since), float(until) - CATCHUP_DAYS * 86400)
    utc = dt.timezone.utc
    start = _now(tz, dt.datetime.fromtimestamp(lo, utc)).replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    end = _now(tz, dt.datetime.fromtimestamp(float(until), utc)).replace(second=0, microsecond=0)
    n = 0
    day0 = start.replace(hour=0, minute=0)
    for k in range(CATCHUP_DAYS + 2):
        d = day0 + dt.timedelta(days=k)
        if d > end:
            break
        if not _day_ok(c, d):
            continue
        for h in sorted(c[1]):
            for m in sorted(c[0]):
                cand = d.replace(hour=h, minute=m)
                if cand < start:
                    continue
                if cand >= end:
                    return n
                if ran_key and cand.strftime("%Y-%m-%dT%H:%M") == ran_key:
                    continue
                n += 1
                if n >= cap:
                    return n
    return n


def task_name(row: dict, lang: str) -> str:
    """The owner's own title, made safe for a phone line (one line, no control characters, ≤ 64)."""
    from .text import clean_line, pick
    t = row.get("title") if isinstance(row.get("title"), dict) else {}
    zh, en = t.get("zh"), t.get("en")
    name = pick(lang, zh if isinstance(zh, str) else "", en if isinstance(en, str) else "") or \
        (zh if isinstance(zh, str) else "") or row["id"]
    return clean_line(name, 64) or row["id"]


def missed(st, workdir: str | None, since: int, now: float | None = None, lang: str = "zh") -> list[dict]:
    """[{id, name, n}] for every enabled task with ≥ 1 run missed between `since` and now (see missed_runs)."""
    now = time.time() if now is None else now
    d = load(st)
    out = []
    for r in rows(st, workdir):
        if not r["enabled"]:
            continue
        on = d["on"].get(r["id"]) or {}
        lo = max(since, on.get("at") or 0) if type(on.get("at")) is int else since
        try:
            n = missed_runs(r["schedule"], r["tz"], lo, now, d["ran"].get(r["id"]))
        except Exception:  # noqa: BLE001 — a bad schedule is reported elsewhere, never here
            continue
        if n:
            out.append({"id": r["id"], "name": task_name(r, lang), "n": n})
    return out


def _times(n: int, lang: str) -> str:
    from .text import pick
    k = f"{n}+" if n >= CATCHUP_MAX else str(n)
    return pick(lang, f"{k} 次", f"{k}×")


def missed_text(miss: list[dict], lang: str, offer: bool, stopped: bool = False) -> str:
    """The one summary notice. Plain words for the owner; never names the machinery."""
    from .text import pick
    items = [f"{m['name']}（{_times(m['n'], lang)}）" if lang != "en" else f"{m['name']} ({_times(m['n'], lang)})"
             for m in miss[:10]]
    more = len(miss) - len(items)
    lst = pick(lang, "、".join(items) + (f" 等 {len(miss)} 个" if more > 0 else ""),
               ", ".join(items) + (f" and {more} more" if more > 0 else ""))
    text = pick(lang, f"Agent J 主机关机或休眠期间，定时任务错过了：{lst}。", f"While the computer was off or asleep, scheduled tasks missed: {lst}.")
    if stopped:
        text += pick(lang, "现在是「全部停下」状态，不会补跑。", " Everything is stopped right now, so nothing is run to make up.")
    elif offer:
        text += pick(lang, "想补跑的话，在弹出的卡片里勾选——每个任务只补跑一次；不勾就不补跑。",
                     " To make up, tick tasks on the card — each runs once; tick nothing and nothing runs.")
    else:
        text += pick(lang, "没有自动补跑。", " Nothing was run to make up.")
    return text


def _fit(s: str, room: float) -> str:
    from .ask import zi
    if zi(s) <= room:
        return s
    out = ""
    for ch in s:
        if zi(out + ch) > room - 1:
            break
        out += ch
    return out.rstrip() + "…"


def catchup_card(miss: list[dict], lang: str) -> tuple[list, list[str | None]]:
    """The multiple-choice card (ask.build, no "Other"): one option per task (label ≤ ask.LABEL_MAX 字), then "run none".
    → (card, the task id behind each option number − 1; None = run none)."""
    from . import ask
    from .text import pick
    prefix = pick(lang, "补跑一次：", "Run once: ")
    opts, ids, seen = [], [], set()
    for i, m in enumerate(miss[:CATCHUP_OPTS], 1):
        label = prefix + _fit(m["name"], ask.LABEL_MAX - ask.zi(prefix))
        if label in seen:
            label = prefix + _fit(f"{i}. {m['name']}", ask.LABEL_MAX - ask.zi(prefix))
        seen.add(label)
        desc = pick(lang, f"错过 {_times(m['n'], lang)} · {_fit(m['name'], 40)}",
                    f"missed {_times(m['n'], lang)} · {_fit(m['name'], 40)}")
        opts.append({"label": label, "description": desc})
        ids.append(m["id"])
    opts.append({"label": pick(lang, "都不补跑", "Run none"), "description": ""})
    ids.append(None)
    q = {"question": pick(lang, "Agent J 主机关机或休眠期间错过了这些定时任务。要补跑哪些？每个只补跑一次。",
                          "These scheduled tasks were missed while the computer was off or asleep. Run which ones now? "
                          "Each runs once."),
         "header": pick(lang, "错过的定时任务", "Missed tasks"), "multiSelect": True, "options": opts, "other": False}
    card, _ = ask.build([q], lang)
    return card, ids


def parse_verdict(text: str) -> tuple[str, str] | None:
    found = VERDICT_RE.findall(text or "")
    if not found:
        return None
    v, why = found[-1]
    return v.lower(), why.strip()


def prompt_bytes(e: dict, name: str) -> bytes:
    """Only instructions frozen by discovery and bound to this entry's tsha may run."""
    try:
        return e["prompt_bytes"][name]
    except KeyError:
        raise TaskError("changed", "Missing validated instructions; did not run") from None


def prompt_for(e: dict, research: bool, step: str = "", body: bytes | None = None) -> str:
    """`step` (P426 #181-5, wfrun.step_text): one node's instructions + what the earlier nodes left, after RUN.md. `body`
    (P570b): RUN.md as the caller already read and hash-checked it — not read again, no brief."""
    task, raw = e["task"], body
    body = (prompt_bytes(e, task["prompt_file"]) if raw is None else raw).decode("utf-8", "replace") + step
    relative = e.get("relative_dir", "workflows/" + e["id"])
    head = (f"[agentj 定时任务 / scheduled task] {relative}/{task['prompt_file']} — {task['title']['zh']} / "
            f"{task['title']['en']}. 说明里的相对路径以 {relative}/ 为准 / paths in the instructions are relative to "
            f"{relative}/.")
    if research:
        head += (" 这是只读运行：写文件、改动东西、对外发送的工具调用都会被拒绝；把结论写在回答里。/ Read-only run: every call that "
                 "writes, changes or sends is refused; put everything in your answer.")
    tail = ("\n\n---\n回答的最后一行必须是 `VERDICT: ok|attention|fail — 一句话`。/ End your answer with exactly one line "
            "`VERDICT: ok|attention|fail — <one sentence>`.")
    return head + "\n\n" + body.rstrip() + (brief_block(e) if raw is None else "") + tail + "\n"



def brief_block(e: dict) -> str:
    from .capability import brief_block as bb
    return bb(e)


# ------------------------------------------------------------------ the runner inside serve
@contextlib.asynccontextmanager
async def _held(lock: asyncio.Lock, wait: float):
    """#492: the chat-turn lock, waited for at most `wait` s — a turn that never ends no longer parks the whole queue."""
    try:
        await asyncio.wait_for(lock.acquire(), wait)
    except asyncio.TimeoutError:
        mins = max(1, int(wait // 60))
        raise TaskError("busy", f"对话一直占用 Agent 超过 {mins} 分钟，这次没有运行 / The chat turn held the Agent for over "
                                f"{mins} min; did not run") from None
    try:
        yield
    finally:
        lock.release()


class Scheduler:
    """Lives in serve. One run at a time; runs only while the stop switch is off."""

    def __init__(self, host):
        self.host = host
        self.current: asyncio.Task | None = None
        self.current_id: str | None = None
        self.proc = None
        self.runner = None                 # a Codex / OpenCode adapter running a task (run_once)
        self.waiting: list[tuple[str, str]] = []
        self.wake = asyncio.Event()
        self.instance_id = uuid.uuid4().hex  # ownership is never inferred from a reusable PID
        self.queued: dict[str, str] = {}
        self.recovered = False
        self.resume: dict[str, dict] = {}
        self.cur_resume: dict | None = None
        self.limit: dict | None = None
        self.last_tick: int | None = None
        self.ticked = False
        self.ticker: asyncio.Task | None = None
        self.offer: asyncio.Task | None = None   # the open "run once?" card (one at a time)
        self.plans: dict[str, dict] = {}
        self.step_state: dict | None = None
        self.present: set | None = None      # 0304 L3: task ids the last _due discovered (automation-grant sweep)

    @property
    def st(self):
        return self.host.st

    def workdir(self) -> str | None:
        c = self.host.agent_cfg
        return c["dir"] if c else None

    def recover(self) -> None:
        """Called by serve before accepting dispatches. Never executes or kills an old process."""
        if self.recovered:
            return
        recovered = []
        def change(d):
            for rec in d["runs"].values():
                if rec.get("status") not in ("queued", "running") or rec.get("instance_id") == self.instance_id:
                    continue
                if not isinstance(rec.get("id"), str):
                    rec.update(status="interrupted", ended_at=int(time.time()), uncertain=rec.get("status") == "running",
                               verdict="attention", line="unreadable run record / 运行记录不完整")
                    continue
                uncertain = rec["status"] == "running"
                lang = getattr(self.host, "lang", "zh")
                if uncertain:
                    line = ("Host restarted; old execution may still be active. Check outputs and external effects, then enable the workflow again."
                            if lang == "en" else "主机重启，无法确认旧执行是否结束；请核对已有产物和外部操作后由主人重新启用。")
                else:
                    line = ("Host restarted; queued run interrupted, not replayed."
                            if lang == "en" else "主机重启，排队运行已中断，未自动重跑。")
                rec.update(status="interrupted", ended_at=int(time.time()), uncertain=uncertain,
                           verdict="attention", line=line)
                path = os.path.join(self.workdir() or "", rec.get("report") or "")
                rec["report_available"] = bool(rec.get("report") and _regular(path) is not None)
                if rec["report_available"]:
                    rec["line"] += (" Existing report: " if lang == "en" else " 已有报告：") + rec["report"]
                d["last"][rec["id"]] = dict(rec, at=rec["ended_at"])
                recovered.append(dict(rec))
        update(self.st, change)
        from . import wfrun
        for res in recovered:
            with contextlib.suppress(Exception):
                r = wfrun.mark_cut(self.st, res["run_id"], res["id"], getattr(self.host, "lang", "zh"))
                if r:
                    res["resume"] = r
        caps = getattr(self.host, "capabilities", None)
        if caps is not None:
            try:
                recovered.extend(caps.recover_runs(load(self.st)["runs"]))
            except Exception as exc:  # noqa: BLE001 — the dispatch projection is repaired next start; scheduling goes on
                self._error("recover_dispatch", exc)
        self.recovered = True
        for res in recovered:
            try:
                self.host.task_finished(res)
            except Exception as exc:  # noqa: BLE001 — a notice that cannot be shown never stops the queue
                self._error("recover_notice", exc)

    def _error(self, where: str, exc: BaseException) -> None:
        """#492: a scheduler error is logged (host.log `task_sched_error`), never swallowed; the loop goes on."""
        key = (where, type(exc).__name__)
        now = time.monotonic()
        seen = self.__dict__.setdefault("_errs", {})
        if now - seen.get(key, -ERR_LOG_EVERY) < ERR_LOG_EVERY:
            return
        seen[key] = now
        with contextlib.suppress(Exception):
            self.st.log("task_sched_error", where=where, exception_type=type(exc).__name__)

    def completion_caller_known(self, pid):
        """A running native workflow's actual pinned process tree, never the main turn or caller env."""
        scope = getattr(self, "mail_scope", None)
        if not scope or not scope.get("live") or self.host.stopped():
            return False
        from . import workflow_mail
        if not any(p.returncode is None and workflow_mail.descendant(pid, p.pid, token)
                   for p, token in scope.get("mail_roots", [])):
            return False
        admission, contract = scope.get("mail_admission") or {}, scope.get("mail_contract") or {}
        journal = load(self.st)
        run = journal["runs"].get(admission.get("run_id")) or {}
        if (run.get("completion_known") is not True or run.get("status") != "running"
                or run.get("instance_id") != self.instance_id or admission.get("instance_id") != self.instance_id
                or run.get("id") != contract.get("workflow_id")):
            return False
        try:
            entry = find(self.workdir(), run["id"])
        except TaskError:
            return False
        if entry["problems"] or run.get("tsha") != entry["tsha"] or workflow_mail.task_contract(entry) != contract:
            return False
        if admission.get("scheduled"):
            on = journal["on"].get(run["id"]) or {}
            if on.get("tsha") != entry["tsha"] or not str(on.get("by", "")).startswith(("phone:", "account:")):
                return False
        return True

    def request(self, tid: str, trigger: str = "manual", minute: str | None = None, *, caller_known: bool = False,
                by: str | None = None) -> str:
        if self.current_id == tid or any(t == tid for t, _ in self.waiting):
            return self.queued.get(tid, "")
        if uncertain_run(self.st, tid):
            raise TaskError("busy", "旧执行是否结束尚未确认；核对产物和外部操作后，由主人重新启用。 / Old execution is uncertain; check effects, then have the owner enable the workflow again.")
        if len(self.waiting) >= 200:
            raise TaskError("busy")
        e = find(self.workdir(), tid)
        rid = uuid.uuid4().hex
        name = "run-" + rid + ".md"
        rec = {"run_id": rid, "id": tid, "tsha": e["tsha"], "trigger": trigger,
               "instance_id": self.instance_id, "status": "queued", "queued_at": int(time.time()),
               "report": f"{e.get('relative_dir', 'workflows/' + tid)}/reports/{name}"}
        if by:
            rec["by"] = by         # who asked for this run (application_ingress.starter): a record, not a permission
        on = load(self.st)["on"].get(tid) or {}
        # Only the host's authenticated phone/account enable is owner notification provenance.
        # CLI/manual/dispatch tasks remain main-session work, including an impossible-date one-shot.
        from . import notify, provenance
        owner_schedule = bool(trigger in ("schedule", "catch_up") and on.get("tsha") == e["tsha"]
                              and str(on.get("by", "")).startswith(("phone:", "account:")))
        rec["owner_notify"] = owner_schedule and notify.task_allowed(getattr(self.host, "preferences", None), tid, e["task"])
        rec["completion_known"] = owner_schedule or (trigger == "manual" and caller_known is True) or (trigger == "dispatch" and not provenance.untrusted_turn(getattr(self.host, "agent", None)))
        # 1220b: or started by the owner personally, bound to this request's kernel-verified caller (never turn state
        # alone, 0310 H1-r): the owner's local terminal, or a process of the current owner turn (`agent`, or
        # `desktop` typed into the shared session). Never from inside a live run (a terminal frame already excludes
        # agent/serve children), never a busy unit (its origin is fixed at launch).
        from . import application_ingress, approval_material, workflow_mail
        agent, frame = getattr(self.host, "agent", None), application_ingress.current(self.host)
        via = (frame.kind if frame is not None and trigger in ("manual", "dispatch") and provenance.task_scope() is None
               and (frame.kind == "terminal" or getattr(self.host, "task_label", None) is None) else None)
        run = getattr(self, "mail_scope", None) or {}
        if via and run.get("live") and any(p.returncode is None and workflow_mail.descendant(frame.pid, p.pid, token)
                                           for p, token in run.get("mail_roots", [])):
            via = None      # a caller inside the live run's pinned process tree (defense in depth for the terminal frame)
        scope = approval_material._direct_scope(self.host, frame.pid) if via == "native" else None
        proof = (approval_material.verified_caller_origin(self.host, frame.pid)
                 if isinstance(scope, dict) and scope.get("kind") in ("agent", "desktop") else None)
        rec["owner_started"] = owner_schedule or via == "terminal" or (
            via in ("owner_local", "native") and not provenance.untrusted_turn(agent)
            and (via == "owner_local" or isinstance(proof, dict) and proof.get("verified") is True and not proof.get("suspicious")))
        def change(d):
            if len(d["runs"]) >= 1000:
                raise TaskError("busy", "运行记录已满；请先核对未确认的运行 / Run journal full; review uncertain runs first")
            d["runs"][rid] = rec
            if minute is not None:
                d["ran"][tid] = minute
        update(self.st, change)  # commit before acknowledging acceptance or adding to the in-memory queue
        from . import approval_review
        origin=approval_review.snapshot(self.host) if trigger in ('manual','dispatch') else None
        approval_review.register_task_origin(self.host,rid,tid,origin)
        self.queued[tid] = rid
        self.waiting.append((tid, trigger))
        if by:
            self.st.log("task_queued", id=tid, kind=trigger, by=by)
        self.wake.set()
        return rid

    async def loop(self) -> None:
        """#492: never dies. recover() / _due() / one run failing is logged and retried; the queue is served every tick."""
        if self.ticker is None:
            self.ticker = asyncio.create_task(self._ticker())
            try:
                from .sysmigrate import offer
                self.migrate_card = asyncio.create_task(offer(self.host))
            except Exception as exc:  # noqa: BLE001
                self._error("migrate_card", exc)
        while True:
            try:
                await self._step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — a scheduler bug must never reach serve, nor stop scheduling
                self._error("loop", exc)
            self.wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.wake.wait(), TICK)
            me = asyncio.current_task()      # a cancel landing as the tick times out can surface as TimeoutError: honour it
            if me is not None and me.cancelling():
                raise asyncio.CancelledError

    def _budget(self, tid: str) -> float:
        """The longest one run may take before the loop cuts it: chat-turn wait + every step's own timeout + slack."""
        steps = 1
        with contextlib.suppress(Exception):
            steps = len((find(self.workdir(), tid)["task"] or {}).get("steps") or ()) or 1
        return LOCK_WAIT + RUN_TIMEOUT * steps + max(60.0, TICK * 3)

    async def _step(self) -> None:
        if not self.recovered:               # old queued / running records are fenced before anything new starts
            try:
                self.recover()
            except Exception as exc:  # noqa: BLE001 — retried next tick, logged; nothing runs over an unfenced journal
                self._error("recover", exc)
                return
        if not self.host.stopped():
            try:
                self._due()
            except Exception as exc:  # noqa: BLE001 — a schedule check failing must not starve 「立即运行」 / dispatch
                self._error("due", exc)
        present, self.present = getattr(self, "present", None), None
        if present is not None:
            from . import automation_grant
            if (self.st.root / automation_grant.FILE).exists():
                try:
                    await asyncio.to_thread(automation_grant.sweep_tasks, self.host, present)
                except Exception as exc:  # noqa: BLE001
                    self._error("grant_sweep", exc)
        while self.waiting and not self.host.stopped() and not hold.on(self.host):
            tid, trigger = self.waiting.pop(0)
            self.current_id = tid
            self.current = asyncio.create_task(self.run(tid, trigger))
            try:
                await asyncio.wait_for(asyncio.shield(self.current), self._budget(tid))
            except asyncio.TimeoutError:
                await self._cut_stuck(tid)
            except asyncio.CancelledError:
                if not self.current.done():  # the loop itself is being cancelled (serve stopping)
                    raise
            except Exception as exc:  # noqa: BLE001
                self._error("run", exc)
            finally:
                rid = self.queued.pop(tid, None)
                if rid and self.current is not None and self.current.done():
                    self._close_orphan(rid, tid)
                self.current, self.current_id = None, None

    async def _cut_stuck(self, tid: str) -> None:
        """#492: a run past its whole budget is cancelled so later runs are not blocked behind it forever."""
        self._error("stuck", TimeoutError())
        t = self.current
        t.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(asyncio.shield(t), 8)
        rid = self.queued.get(tid)
        if rid and not t.done():             # it ignores cancellation: its effects are unknown → uncertain, owner checks
            with contextlib.suppress(Exception):
                self._end_run(rid, {"id": tid, "status": "interrupted", "verdict": "attention", "uncertain": True,
                                    "line": "运行卡住，已中断；请核对产物 / Run stuck and was cut; check its effects"})

    def _close_orphan(self, rid: str, tid: str) -> None:
        """A run that crashed before writing its end leaves no queued / running record behind."""
        with contextlib.suppress(Exception):
            rec = load(self.st)["runs"].get(rid)
            if rec and rec.get("status") in ("queued", "running"):
                self._end_run(rid, {"id": tid, "status": "interrupted", "verdict": "fail",
                                    "line": "运行异常中断 / Run interrupted by an error"})

    def _due(self) -> None:
        if not self.host.agent_cfg:
            return
        d = load(self.st)
        found = rows(self.st, self.workdir())
        self.present = {r["id"] for r in found}
        for r in found:
            if not r["enabled"] or uncertain_run(self.st, r["id"]):
                continue
            try:
                if not matches(r["schedule"], r["tz"]):
                    continue
                key = minute_key(r["tz"])
            except Exception:  # noqa: BLE001
                continue
            if d["ran"].get(r["id"]) == key:
                continue
            try:
                if hold.on(self.host):
                    hold.task(self, r["id"], key)
                    continue
                self.request(r["id"], "schedule", minute=key)
            except Exception as exc:  # noqa: BLE001 — #492: one task failing never skips the others
                self._error("due_request", exc)

    async def _ticker(self) -> None:
        while True:
            with contextlib.suppress(Exception):     # a scheduler bug must never reach serve
                self.tick()
            await asyncio.sleep(TICK)

    def tick(self, now: float | None = None) -> list[dict]:
        """Record this minute; after a gap (serve was not running, or the computer slept) report what was missed."""
        now = time.time() if now is None else now
        m = int(now // 60 * 60)
        if not self.ticked:
            self.last_tick, self.ticked = read_tick(self.st), True
        prev = self.last_tick
        if prev == m:
            return []
        self.last_tick = m
        write_tick(self.st, m)                   # first: a crash below never reports the same gap twice
        if prev is None or m - prev < CATCHUP_GAP or not self.host.agent_cfg:
            return []
        lang = getattr(self.host, "lang", "zh")
        miss = missed(self.st, self.workdir(), prev, now, lang)
        if miss:
            self._missed(miss, lang)
        return miss

    def _missed(self, miss: list[dict], lang: str) -> None:
        host = self.host
        stopped = host.stopped()
        offer = not stopped and (self.offer is None or self.offer.done())
        self.st.log("task_missed", count=len(miss), result="stopped" if stopped else "offer" if offer else "notice")
        text = missed_text(miss, lang, offer, stopped)
        say = getattr(host, "task_notice", None) or getattr(host, "agent_notice", None)
        if say is not None:
            with contextlib.suppress(Exception):
                say(text)
        if offer:
            self.offer = asyncio.get_running_loop().create_task(self._offer(miss, lang))

    async def _offer(self, miss: list[dict], lang: str) -> list[str]:
        """Wait (bounded) until a paired phone is online, show the card, request one run of each ticked task."""
        host = self.host
        online = getattr(host, "_online_approvers", None) or getattr(host, "_approvers", None)
        end = time.monotonic() + CATCHUP_WAIT
        while online is not None and not online():
            if host.stopped() or time.monotonic() > end:
                self.st.log("task_catchup", result="stopped" if host.stopped() else "no_device", count=0)
                return []
            await asyncio.sleep(CATCHUP_POLL)
        if host.stopped():
            self.st.log("task_catchup", result="stopped", count=0)
            return []
        card, ids = catchup_card(miss, lang)
        decision, picks = await host.question(card, None, task=None)
        chosen = []
        if decision == "answer" and picks:
            nums = picks[0] if picks and isinstance(picks[0], list) else []
            if not any(0 < n <= len(ids) and ids[n - 1] is None for n in nums):     # "run none" wins over any tick
                chosen = [ids[n - 1] for n in nums if 0 < n <= len(ids) and ids[n - 1] is not None]
        started = []
        for tid in chosen:
            if host.stopped():
                break
            try:
                self.request(tid, "catch_up")
                started.append(tid)
            except TaskError as e:
                self.st.log("task_catchup_refused", id=tid, reason=e.reason)
        self.st.log("task_catchup", result=decision, count=len(started))
        return started

    async def stop_running(self) -> bool:
        """/stop: end the run in progress (if any); the queue and the schedule stay."""
        t = self.current
        if t is None or t.done():
            return False
        if getattr(self, 'mail_scope', None):
            self.mail_scope['live'] = False
        t.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(asyncio.shield(t), 8)
        return True

    async def stop_current(self) -> bool:
        """Stop everything: end the running task now (its process tree), forget the queue."""
        waiting, self.waiting = self.waiting, []
        for tid, trigger in waiting:
            rid = self.queued.pop(tid, None)
            if rid:
                # A full disk must never prevent cancellation of the actual running process.
                with contextlib.suppress(Exception):
                    self._end_run(rid, {"verdict": "fail", "line": "已急停，排队运行被中断 / Queued run stopped", "stopped": True})
        t = self.current
        if t is None or t.done():
            return False
        if getattr(self, 'mail_scope', None):
            self.mail_scope['live'] = False
        t.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(asyncio.shield(t), 8)
        return True

    async def run(self, tid: str, trigger: str) -> dict:
        host = self.host
        wd = self.workdir()
        rid = self.queued.get(tid)
        if not rid:
            rid = self.request(tid, trigger)
        if (tid, trigger) in self.waiting:
            self.waiting.remove((tid, trigger))
        rec = load(self.st)["runs"][rid]
        self.step_state = None
        res = {"id": tid, "run_id": rid, "status": "finished", "trigger": trigger, "verdict": "fail", "line": "", "readonly": False, "secs": 0.0}
        try:
            e = find(wd, tid)
        except TaskError:
            res["line"] = "工作流已移除 / Workflow removed"
            self._end_run(rid, res)
            return res
        title = (e["task"] or {}).get("title", {}).get("zh", tid) if isinstance((e["task"] or {}).get("title"), dict) else tid
        if getattr(host, "lang", "zh") == "en":
            title = (e["task"] or {}).get("title", {}).get("en") or title
        res["title"] = title
        if e["problems"]:
            res["line"] = "task.json 无效：" + e["problems"][0]
            self._finish(e, res)
            return res
        if rec["tsha"] != e["tsha"]:
            res["line"] = "合同已变更，没有运行 / Contract changed; did not run"
            self._finish(e, res)
            return res
        resume = self.resume.pop(tid, None) if trigger == "quota_resume" else None
        qr = getattr(host, "quota_resume", None)
        if qr is not None and trigger != "quota_resume":
            qr.owner_spoke("task:" + tid)
        if trigger in ("schedule", "catch_up") or (resume or {}).get("trigger") in ("schedule", "catch_up"):
            on = load(self.st)["on"].get(tid)
            if not on or on.get("tsha") != e["tsha"]:
                res["line"] = "定时任务已禁用，没有运行 / Schedule disabled; did not run"
                self._finish(e, res)
                return res
        research = e["task"]["mode"] == "research"
        res["readonly"] = research
        kind = host.agent_cfg["kind"] if host.agent_cfg else None
        note = None
        host.activity("task_run", id=tid, title=title, trigger=trigger, mode=e["task"]["mode"], by=starter_text(rec.get("by")))
        host.st.log("task_run", id=tid, kind=trigger, **({"by": rec["by"]} if rec.get("by") else {}))
        t0 = time.monotonic()
        run_started = time.time()
        lock = host.turn_lock
        try:
            async with _held(lock, LOCK_WAIT):       # waits for the chat turn to end; nothing else uses the Agent meanwhile
                if host.stopped():
                    res["line"] = "已急停，没有运行"
                    raise asyncio.CancelledError
                # The contract / enable can change while this run waits for the chat turn lock.
                e = find(self.workdir(), tid)
                if e["problems"] or rec["tsha"] != e["tsha"]:
                    raise TaskError("changed", "合同已变更，没有运行 / Contract changed; did not run")
                on = load(self.st)["on"].get(tid)
                if trigger in ("schedule", "catch_up") and (not on or on.get("tsha") != e["tsha"]):
                    raise TaskError("changed", "定时任务已禁用，没有运行 / Schedule disabled; did not run")
                from . import quota
                if resume and resume.get("to"):
                    kind = resume["to"]
                    note = (f"(run on {kind}: {resume['harness']} usage limit used up)" if getattr(host, "lang", "zh") == "en" else
                            f"（{resume['harness']} 额度用完，这次改用 {kind} 运行）")
                try:
                    routed, route_note = await quota.route(host, kind, e["task"], title)
                    if route_note is not None or routed != kind:
                        note = route_note
                    kind = routed
                except quota.QuotaBlocked as exc:
                    raise TaskError("quota", str(exc)) from exc
                except Exception:  # unavailable readings preserve the configured harness, never invented limits
                    pass
                run_started = time.time()
                update(self.st, lambda d: d["runs"][rid].update(status="running", started_at=run_started))
                caps = getattr(host, "capabilities", None)
                if caps is not None and trigger == "dispatch":
                    caps.run_started(tid, rid)
                # The atomic state is visible before any native tool can execute.
                from . import diskq
                host.task_label = title
                from .capability import brief_scope_for
                host.brief_scope = None if research else brief_scope_for(host.st, e)   # 0.18: confirmed brief, no card for its own outputs
                busy = getattr(host, "busy", None)
                tt = (e["task"] or {}).get("title")
                ceo = (tt.get("en") if getattr(host, "lang", "zh") == "en" else None) or title if isinstance(tt, dict) else title
                if busy is not None:
                    with contextlib.suppress(Exception):
                        busy.start("wf:" + tid, ceo, "ceo", "", lk="dispatch" if trigger == "dispatch" else "schedule",
                                   harness=kind, cwd=e.get("dir"), role="CEO")
                self.run_use = None
                try:
                    if not await diskq.aflush():
                        raise TaskError("busy", "运行记录未完成落盘，没有运行 / Run journal did not settle; did not run")
                    if host.agent:
                        await host.agent.halt(clear_queue=False)   # resumes on the next message; queued controls stay
                    self.cur_resume, self.limit = resume, None
                    from . import provenance
                    with provenance.task_run(owner=rec.get("owner_started") is True) as mail_scope:
                        if rid not in host.__dict__.get('_approval_task_refs',{}):
                            from . import approval_review
                            approval_review.register_task_origin(host,rid,tid)
                        mail_scope['approval_task_ref'] = rid
                        from . import workflow_mail
                        mail_scope['mail_contract'] = workflow_mail.task_contract(e)
                        mail_scope['mail_admission'] = {'run_id': rid, 'instance_id': self.instance_id,
                            'scheduled': trigger in ('schedule', 'catch_up') or (resume or {}).get('trigger') in ('schedule', 'catch_up'),
                            'research': research}
                        self.mail_scope = mail_scope
                        if e["task"].get("steps"):
                            from . import wfrun
                            out, code = await wfrun.run_steps(self, kind, e, research, rid, trigger)
                        else:
                            out, code = await asyncio.wait_for(self._exec_retry(kind, e, research, res), RUN_TIMEOUT)
                finally:
                    self._take_use(res)
                    if busy is not None:
                        with contextlib.suppress(Exception):
                            busy.stop("wf:" + tid, fg=True)
                    host.task_label = None
                    host.brief_scope = None
                    await self._kill()
            res["exit_code"] = code if type(code) is int else None
            v = parse_verdict(out)
            if v:
                res["verdict"], res["line"] = v[0], v[1][:300]
            else:
                res["line"] = "回答里没有 VERDICT 行（按失败处理）" if out.strip() else f"没有回答（{code}）"
            if note:
                res["line"], res["harness"] = (res["line"] + " " + note)[:300], kind
            if self.limit and not v:
                await self._limit_hit(e, title, kind, trigger, resume)
            res["report"] = await asyncio.to_thread(self._save, e, out, research, rid)
            self._check_report(e, res, run_started)
            from . import notify
            if not research and notify.task_allowed(getattr(host, "preferences", None), tid, e["task"]):
                extra = await asyncio.to_thread(notify.task_files, e["dir"], run_started)
                if extra:
                    res["deliver"] = list(dict.fromkeys([*(res.get("deliver") or []), *extra]))
        except asyncio.TimeoutError:
            res["status"] = "interrupted"
            res["line"] = f"超过 {int(RUN_TIMEOUT // 60) or 1} 分钟，已中断"
            await self._kill()
        except asyncio.CancelledError:
            res["line"] = res["line"] or "已急停，运行被中断"
            res["stopped"] = True
            res["status"] = "interrupted"
            await self._kill()
        except TaskError as err:
            res["line"] = err.detail or err.reason
        except Exception:
            res.update(status="interrupted", line="运行异常中断 / Run interrupted by an error")
            await self._kill()
        res["secs"] = round(time.monotonic() - t0, 1)
        if self.step_state is not None:
            from . import wfrun
            wfrun.res_fields(self, tid, res)
        self._finish(e, res)
        return res

    async def _exec_retry(self, kind, e, research, res):
        from . import task_retry, capability
        raw = e.get('brief_bytes')
        brief, problems = capability.parse_brief(raw, e['id']) if raw else (None, [])
        limit = (brief or {}).get('failure_policy', {}).get('retry_limit', 0)
        history = []
        while True:
            self.execution_failure, self.execution_ended = None, False
            out, code = await self._exec(kind, e, research)
            # Close and reap the actual old child before considering a replacement.
            proc = self.proc
            await self._kill()
            ended = self.execution_ended or proc is not None and proc.returncode is not None
            verdict = parse_verdict(out)
            if verdict and verdict[0] == 'ok' and code == 0:
                res.update(retry_count=len(history), retry_history=history, retry_advice='none')
                return out, code
            known = bool(verdict and type(code) is int or research and code in ('failed', 'error'))
            row = task_retry.result(self.execution_failure, code, history, ended=ended, known=known)
            res.update({k:v for k,v in row.items() if k != 'verdict'})
            res.update(retry_count=len(history), retry_history=[*history, row])
            if (not task_retry.allowed(row, len(history), limit) or self.host.stopped()
                    or problems or find(self.workdir(), e['id'])['tsha'] != e['tsha']):
                return out, code
            history.append(row)
            self.st.log('task_retry', id=e['id'], attempt=len(history), failure_kind=row['failure_kind'])
            await asyncio.sleep(min(30, 2 ** len(history)))
            latest = find(self.workdir(), e['id'])
            enabled = load(self.st)['on'].get(e['id'])
            scheduled = res.get('trigger') in ('schedule', 'catch_up')
            if (self.host.stopped() or latest['tsha'] != e['tsha'] or latest['problems']
                    or scheduled and (not enabled or enabled.get('tsha') != e['tsha'])):
                return out, code

    async def _limit_hit(self, e: dict, title: str, kind: str | None, trigger: str, resume: dict | None) -> None:
        """P314: one record for this task — after the reset, or at once on another account (quota.auto_switch on, the
        task does not pin its harness, that harness shows room and answers a handshake)."""
        qr = getattr(self.host, "quota_resume", None)
        lim, self.limit = self.limit, None
        if qr is None or not kind:
            return
        from . import quota
        from .quota_resume import SWITCH_DELAY
        to = None
        with contextlib.suppress(Exception):
            prefs = getattr(self.host, "preferences", None)
            if quota.auto_switch_on(prefs) and not quota.same_harness(prefs):   # R-0106: same-harness never reruns elsewhere
                rep = await asyncio.to_thread(quota.report, self.st.root, None, None, None,
                                              getattr(self.host, "meter_state", None))
                to = await quota.pick_alt(rep, kind, quota.allowed_harnesses(e["task"]), quota.handshake)
        first = (resume or {}).get("trigger", trigger)
        qr.hit("task:" + e["id"], kind, time.time() + SWITCH_DELAY if to else lim.get("at"), title,
               frm_resume=(resume or {}).get("id"), to=to, task={"trigger": first}, limit=lim.get("limit"),
               stale=lim.get("stale"))

    def _take_use(self, res: dict) -> None:
        """P204 (§29): the run's spend (tokens, dollars or — on a subscription login — no dollars) → res["use"]."""
        use, self.run_use = getattr(self, "run_use", None), None
        if not isinstance(use, dict):
            return
        q = getattr(self.host, "_quota_pct", None)
        sub = callable(q) and q() is not None
        if sub:
            use["b"] = "sub"
        # §29: a subscription login never shows a dollar figure, and a run is known to be API-billed only when the main
        # Agent's own harness ran it and the host has no subscription reading; anything else loses the estimate.
        if sub or not callable(q) or use.get("h") != (getattr(self.host, "agent_cfg", None) or {}).get("kind"):
            use.pop("usd_est", None)
        res["use"] = use

    def last_of(self, tid: str) -> dict | None:
        """The last run of a task as tasks.json keeps it (verdict, secs, use …), or None."""
        try:
            return load(self.st)["last"].get(tid)
        except Exception:  # noqa: BLE001 — display only
            return None

    @staticmethod
    def _check_report(e: dict, res: dict, since: float) -> None:
        from .capability import check_run_report      # 0.18: report.json vs brief, deliverables (capability.py)
        check_run_report(e, res, since)

    def _end_run(self, rid: str, res: dict) -> None:
        def change(d):
            rec = d["runs"][rid]
            rec.update({k: res[k] for k in ("verdict", "line", "readonly", "secs", "report_check", "uncertain", "exit_code",
                "failure_kind", "retry_advice", "root_cause_hash", "retry_count", "retry_history", "process_ended", "result_known") if k in res})
            rec.update(status="interrupted" if res.get("stopped") else res.get("status", "finished"), ended_at=int(time.time()))
            d["last"][rec["id"]] = dict(rec, at=rec["ended_at"])
        update(self.st, change)
        self.queued.pop(res.get("id", ""), None)

    def _finish(self, e: dict, res: dict) -> None:
        if res.get('verdict') != 'ok' and 'failure_kind' not in res:
            from .task_retry import result
            row = result(None, res.get('exit_code'), [], ended=False, known=False)
            res.update({k:v for k,v in row.items() if k != 'verdict'})
        if res.get('retry_advice') == 'escalate':
            res['line'] = (res.get('line', '') + ' 同类问题连续两次，请重新规划后再试。')[:300]
        if isinstance(res.get("line"), str):
            from . import privacy
            res["line"] = privacy.owner_text(res["line"])[:300]
        self._end_run(res["run_id"], res)  # failure is not disguised as done
        caps = getattr(self.host, "capabilities", None)
        if caps is not None and res.get("trigger") == "dispatch":
            caps.run_finished(e["id"], res)
        self.host.task_finished(res)

    def _save(self, e: dict, out: str, research: bool, run_id: str | None = None) -> str | None:
        rep = os.path.join(e["dir"], "reports")
        try:
            if os.path.lexists(rep) and stat.S_ISLNK(os.lstat(rep).st_mode):
                return None
            os.makedirs(rep, exist_ok=True)
            name = "run-" + run_id + ".md" if run_id else time.strftime("run-%Y%m%d-%H%M%S.md")
            head = "<!-- agentj tasks: " + ("只读运行 / read-only run (mode: research)" if research else "mode: normal") + " -->\n"
            fd = os.open(os.path.join(rep, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
            try:
                with os.fdopen(fd, "wb", closefd=False) as f:
                    f.write((head + out).encode("utf-8"))
                    f.flush()
                    os.fsync(f.fileno())
            finally:
                os.close(fd)
            return f"{e.get('relative_dir', 'workflows/' + e['id'])}/reports/{name}"
        except OSError:
            return None

    async def _kill(self) -> None:
        claim, self.perm_claim_file = getattr(self, "perm_claim_file", None), None
        if claim:
            with contextlib.suppress(OSError):
                os.unlink(claim)
        r = self.runner
        if r is not None:
            with contextlib.suppress(Exception):
                await r.stop()
        p, self.proc = self.proc, None
        if p is None or p.returncode is not None:
            return
        from .agent import _signal_tree
        _signal_tree(p, signal.SIGTERM)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(p.wait(), 5)
        _signal_tree(p, signal.SIGKILL)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(p.wait(), 5)

    async def _exec(self, kind: str | None, e: dict, research: bool, prompt: str | None = None) -> tuple[str, int | str]:
        from . import agent as agents
        from . import fence
        host = self.host
        cfg = dict(host.agent_cfg or {})
        if kind and cfg.get("kind") and kind != cfg["kind"]:
            from .quota import alt_cfg
            cfg = alt_cfg(cfg, kind)
        cfg["_workflow_ceo"] = True
        cfg["_delete_mode"] = "real"
        cfg.pop("working_root", None)
        cfg["dir"] = e["dir"]
        wd = cfg["dir"]
        prompt = prompt or prompt_for(e, research)
        if self.cur_resume:
            from .quota_resume import task_note
            prompt += task_note(self.cur_resume, getattr(host, "lang", "zh"))
        if kind == "claude":
            a = agents.ClaudeAgent(host, cfg)
            argv = a.argv(None, research=research)
            env = fence.auxiliary_environment(os.environ, "claude", extra_keep=tuple(k for k in fence._MAIN_ENV if k.startswith("FAKE_")), host_state=host.st)
            claim_env = host.new_perm_env(background="task", cwd=wd)
            token = claim_env.pop("AGENTJ_PERM_TOKEN")
            # The task harness receives only a path. The permission tool consumes
            # this 0600 one-time claim before the model gets its first prompt.
            fd, self.perm_claim_file = tempfile.mkstemp(prefix="task-claim-", dir=host.st.perm_dir)
            with os.fdopen(fd, "w") as f:
                f.write(token)
            claim_env["AGENTJ_PERM_CLAIM"] = self.perm_claim_file
            env.update(claim_env)
            src = agents.source_root()
            if src:
                env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            env["MCP_TOOL_TIMEOUT"] = str(int((host.ask_ttl + 60) * 1000))
            why = await asyncio.to_thread(agents.hooks_blocked, wd)
            if why:
                raise TaskError("unsupported", why)
        elif kind in ("codex", "opencode", "kimi", "qwen", "dsh"):
            if cfg.get("fence", True):
                why = await asyncio.to_thread(fence.problem, host.st, wd)
                if why:
                    raise TaskError("unsupported", fence.REASONS.get(why, why))
            if kind == "codex":
                from .agent_codex import CodexAgent as Runner
            elif kind == "kimi":
                from .agent_kimi import KimiAgent as Runner
            elif kind == "qwen":
                from .agent_qwen import QwenAgent as Runner
            elif kind == "dsh":
                from .agent_dsh import DshAgent as Runner
            else:
                from .agent_opencode import OpenCodeAgent as Runner
            self.runner = runner = Runner(host, cfg, persist=False, research=research)
            try:
                return await runner.run_once(prompt)
            finally:
                errors = getattr(runner, 'err_kind', None)
                if callable(errors):
                    native_kind = errors()
                    self.execution_failure = {'rate':'rate_limit'}.get(native_kind, native_kind)
                ended = list(getattr(runner, 'ended', ()))
                self.execution_ended = bool(ended) and all(p.returncode is not None for p in ended)
                tt = getattr(self.runner, "task_turn", None)
                if tt is not None:
                    with contextlib.suppress(Exception):
                        self.run_use = tt.finish()
                self.runner = None
                if getattr(runner, "limit_hit", None):
                    self.limit = runner.limit_hit
        else:
            raise TaskError("unsupported", "这个 Agent 还不能跑定时任务")
        if cfg.get("fence", True):
            why = await asyncio.to_thread(fence.problem, host.st, wd)
            if why:
                raise TaskError("unsupported", fence.REASONS.get(why, why))
            argv = await asyncio.to_thread(fence.wrap, host.st, argv, wd, allow_docker=cfg.get("docker", False))
        env = fence.launch_environment(env, cfg.get("docker", False), "claude")
        from . import quota
        signed_in = await asyncio.to_thread(quota.signed_in, host.st, env)
        self.proc = p = await asyncio.create_subprocess_exec(*resource_policy.work_argv(argv), cwd=wd, env=env, stdin=asyncio.subprocess.PIPE,
                                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                                             limit=agents.LINE_LIMIT, start_new_session=True)
        from . import workflow_mail
        workflow_mail.pin_current(p)
        texts: list[str] = []
        try:
            await asyncio.wait_for(host.perm_claimed.wait(), agents.CLAIM_WAIT)
        except asyncio.TimeoutError:
            raise TaskError("unsupported", "Claude Code 的批准通道没有接上") from None
        msg = json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}, ensure_ascii=False) + "\n"
        p.stdin.write(msg.encode())
        await p.stdin.drain()
        last, rate = "", None
        while line := await p.stdout.readline():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "assistant":
                m = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                        texts.append(b["text"])
            elif ev.get("type") == "rate_limit_event" and isinstance(ev.get("rate_limit_info"), dict):
                rate = ev["rate_limit_info"]
                await quota.host_event(host, signed_in, rate)
            elif ev.get("type") == "result":
                if isinstance(ev.get("result"), str):
                    last = ev["result"]
                from . import usage
                self.run_use = usage.from_claude_result(ev)
                from . import quota_resume
                v = quota_resume.judge("claude", last, rate, quota_resume.host_meters(host, "claude"), host.st.root) \
                    if ev.get("is_error") else None
                if v is not None:
                    quota_resume.mark_stale(host, "claude", v)
                    self.limit = {"harness": "claude", "at": v["at"], "limit": v["limit"],
                                  **({"stale": v["stale"]} if v.get("stale") else {})}
                break
        with contextlib.suppress(Exception):
            p.stdin.close()
        out = "\n\n".join(texts)
        if last and last.strip() not in out:
            out = (out + "\n\n" + last).strip()
        return out, p.returncode if p.returncode is not None else 0
