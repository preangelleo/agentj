"""fix/compact-queue-1129: the host's record of the last /compact for `agentj capability compact status`.
Reason codes and context numbers only; never message text, handoff contents or credentials."""
import json
import time

FILE = "compact-status.json"


def load(st):
    try:
        d = json.loads((st.root / FILE).read_text())
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _ctx(host):
    try:
        from .context_snapshot import current, number, percent
        c = current(host)
        c = {**c, "max": c.get("window", c.get("max"))}      # the limit the percentage is measured against
        out = {k: c[k] for k in ("used", "max", "pct", "at") if number(c.get(k))}
        if "pct" not in out and percent(c) is not None:
            out["pct"] = round(percent(c), 1)
        return out or None
    except Exception:  # noqa: BLE001 — no meter (units, CLI)
        return None


def event(host, ev, **kw):
    """queued / refused / started / done / cancelled; advisory, never raises."""
    st = getattr(host, "st", None)
    try:
        d, now = load(st), round(time.time(), 3)
        run = d.get("run") or {}
        d["events"] = (d.get("events") or [])[-11:] + [{"ev": ev, "at": now, "harness": getattr(getattr(host, "agent", None), "kind", None),
                                                        **{k: v for k, v in kw.items() if v is not None}}]
        if ev == "queued":
            run = {**(run if run.get("state") == "queued" else {}), "state": ev, "queued_at": now, "by": kw.get("by")}
        elif ev == "started":
            run.update(state="running", started_at=now, before=_ctx(host))
            run.pop("after", None)
        elif ev == "done":
            a, b = _ctx(host), run.get("before") or {}
            a = a if a and a.get("at", 0) > b.get("at", 0) else None
            run.update(state="done" if kw.get("result") == "ok" else "failed", done_at=now, result=kw.get("result"), after=a, after_pending=a is None)
        elif ev == "refused" and kw.get("why") in ("shape", "not_ready", "unsupported", "caller"):
            pass                                 # unverified caller: an event only, never overwrites the last run
        elif ev == "cancelled" or run.get("state") != "queued":
            run.update(state=ev, ended_at=now, why=kw.get("why"))
        d["run"] = run
        st.write_private(st.root / FILE, json.dumps(d).encode())
    except Exception:  # noqa: BLE001
        pass


def meter(host):
    """The first context reading after a finished compaction is its "after" (OpenCode reports it with the next reply)."""
    st = getattr(host, "st", None)
    try:
        d = load(st)
        run, a = d.get("run") or {}, _ctx(host)
        if run.get("after_pending") and a and a.get("at", 0) > run.get("done_at", 0):
            run.update(after=a, after_pending=False, after_source="next_reply")
            st.write_private(st.root / FILE, json.dumps(d).encode())
    except Exception:  # noqa: BLE001
        pass


def _read(c, en):
    if not c:
        return "unknown" if en else "未知"
    k = lambda n: f"{n / 1000:.1f}k" if isinstance(n, (int, float)) and n >= 1000 else str(n)
    return k(c.get("used")) + (" / " + k(c["max"]) if c.get("max") else "") + (f" ({c['pct']:.0f}%)" if "pct" in c else "")


def status(host):
    d, now, en = load(host.st), _ctx(host), getattr(host, "lang", "zh") == "en"
    run, hm = d.get("run") or {}, lambda t: time.strftime("%H:%M", time.localtime(t)) if t else "?"
    s = run.get("state")
    from .agent import Cmd
    a = getattr(host, "agent", None)
    queued = any(isinstance(x, Cmd) and x.name == "compact" and not x.cancelled
                 for x in [getattr(a, "lock_cmd", None), *list(getattr(getattr(a, "q", None), "_queue", ()) or ())])
    if s in ("done", "failed"):
        lines = [(f"Last compaction ran at {hm(run.get('done_at'))}: {s} ({run.get('result')})." if en
                  else f"最近一次压缩 {hm(run.get('done_at'))} 已执行：{'完成' if s == 'done' else '失败'}（{run.get('result')}）。"),
                 ("Before: " if en else "执行前：") + _read(run.get("before"), en),
                 ("After: " if en else "执行后：") + (_read(run["after"], en) if run.get("after") else
                  ("not measured yet; reported with the next reply" if en else "还没读到，接口要到下一条回复才报告"))]
    elif s == "queued":
        lines = [f"Queued at {hm(run.get('queued_at'))}; runs after this turn." if en else f"{hm(run.get('queued_at'))} 已排队，本轮结束后执行。"]
    elif s == "running":
        lines = ["Compaction is running now." if en else "压缩正在执行。"]
    elif s:
        lines = [f"Last request {s} at {hm(run.get('ended_at'))}: {run.get('why')}." if en
                 else f"最近一次请求 {hm(run.get('ended_at'))} {'被取消' if s == 'cancelled' else '被拒绝'}：{run.get('why')}。"]
    else:
        lines = ["No compaction recorded yet." if en else "还没有压缩记录。"]
    lines.append(("Context now: " if en else "当前上下文：") + _read(now, en) + (("; a compaction is queued" if en else "；现在有压缩在排队") if queued else ""))
    return {"result": "ok", "run": run, "events": d.get("events") or [], "context_now": now, "queued_now": queued, "detail": "\n".join(lines)}
