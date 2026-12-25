"""Whole-Agent pause (`hold.json`). Owner-only: a signed phone `hold` or the
owner's terminal. While on, work that arrives on its own waits in arrival order; the owner's own turns still run."""
from __future__ import annotations

import asyncio
import json
import time

PASS = ("harness-switch", "rescue-probe", "compact", "onboarding", "agentj-ask", "agentj-secret", "approval-review",
        "friend-main")


def path(st):
    return st.root / "hold.json"


def read(st) -> dict:
    """A broken file reads as paused (fail closed, like estop.json); an owner resume rewrites it."""
    try:
        d = json.loads(path(st).read_text())
    except FileNotFoundError:
        return {"on": False, "q": []}
    except (OSError, ValueError, UnicodeDecodeError):
        d = None
    if not isinstance(d, dict):
        return {"on": True, "at": 0, "by": "unreadable", "q": []}
    q = d.get("q") if isinstance(d.get("q"), list) else []
    return {**d, "on": d.get("on") is not False, "q": [x for x in q if isinstance(x, dict)]}


def edit(st, fn):
    with st.config_lock():
        d = read(st)
        out = fn(d)
        st.write_private(path(st), json.dumps(d, ensure_ascii=False).encode())
    return d, out


def on(host) -> bool:
    h = getattr(host, "hold", None)
    return type(h) is dict and h.get("on") is True


def _held(agent) -> list:
    return vars(agent).get("held", []) if agent is not None else []


def count(host) -> int:
    h = getattr(host, "hold", None)
    return (len(h.get("q") or ()) if type(h) is dict else 0) + len(_held(getattr(host, "agent", None)))


def msg(host) -> dict:
    h = host.hold
    return {"t": "hold_state", "on": on(host), "at": h.get("at", 0), "by": str(h.get("name") or h.get("by") or "")[:64],
            "queued": count(host)}


def changed(host) -> None:
    if callable(getattr(host, "_send_ready", None)) and callable(getattr(host, "_post", None)):
        m = msg(host)
        host._post(host._send_ready, lambda s: m)


def push(host, item: dict) -> None:
    def f(d):
        if not any(x.get("key") == item["key"] for x in d["q"]):
            d["q"].append({**item, "at": time.time()})
    host.hold["q"] = edit(host.st, f)[0]["q"]
    host.st.log("hold_queued", kind=item["k"])
    changed(host)


def task(sch, tid: str, minute: str) -> None:
    """A due scheduled task: one entry per task id however often it fires while paused; each minute is marked ran."""
    from .tasks import update
    push(sch.host, {"k": "task", "id": tid, "key": "task:" + tid})
    update(sch.st, lambda d: d["ran"].__setitem__(tid, minute))


def friend(host, fid: str, m: dict) -> None:
    push(host, {"k": "friend", "fid": fid, "m": {k: v for k, v in m.items() if k != "otg_bundle"},
                "key": f"friend:{fid}:{m['mid']}"})


def keep(agent, item) -> bool:
    """Agent.run: the main Agent's next queued Send waits unless the owner sent it or it continues the owner's action."""
    host = agent.host
    if not on(host) or getattr(host, "agent", None) is not agent or getattr(item, "sid", None) is None:
        return False
    from . import provenance
    if (item.device in PASS or getattr(item, "compact_resume", False)
            or item.device == "longtask" and getattr(item, "approval_origin", None) is not None
            or provenance.owner_intent(getattr(item, "source", None), item) or provenance.same_owner_send(host, item)):
        return False
    vars(agent).setdefault("held", []).append((time.time(), item))
    host.st.log("hold_queued", kind=str(item.device)[:40])
    changed(host)
    return True


def release(host, items: list) -> int:
    """Resume: persisted items (already cleared on disk) and held Agent items, in arrival order, each at most once."""
    agent = getattr(host, "agent", None)
    held = vars(agent).pop("held", []) if agent is not None else []
    rows = sorted([(x.get("at", 0), 0, i, x) for i, x in enumerate(items)] + [(t, 1, i, s) for i, (t, s) in enumerate(held)],
                  key=lambda r: r[:3])
    sends = []
    for _, kind, _, x in rows:
        if kind:
            sends.append(x)
            continue
        try:
            if x["k"] == "task":
                from .tasks import rows as task_rows
                sch = host.scheduler
                if any(r["id"] == x["id"] and r["enabled"] for r in task_rows(host.st, sch.workdir())):
                    sch.request(x["id"], "schedule")
                    sch.wake.set()
            elif x["k"] == "friend" and getattr(host, "peers", None) is not None:
                host.peers.release_held(x["fid"], x["m"])
        except Exception as e:  # noqa: BLE001 — one item never blocks the others
            host.st.log("hold_release", kind=str(x.get("k")), result=type(e).__name__)
    for s in reversed(sends):
        agent.q.put_nowait(s)
        agent.q._queue.rotate(1)
    return len(rows)


def boot(host) -> None:
    """serve start: items left by a terminal resume while serve was down run now, once."""
    if host.hold["q"] and not host.hold["on"]:
        host.hold, out = edit(host.st, lambda d: [] if d["on"] else (d["q"], d.update(q=[]))[0])
        release(host, out)


async def set_(host, want: bool, by: str, name: str) -> None:
    def f(d):
        if d["on"] == want and d.get("by") != "unreadable":
            return None
        out = [] if want else d["q"]
        d.update(on=want, at=int(time.time()), by=by[:80], name=name[:64], q=d["q"] if want else [])
        return out
    d, out = await asyncio.to_thread(edit, host.st, f)
    host.hold = d
    if out is not None:
        host.st.log("hold", status="on" if want else "off", device=by[6:] if by.startswith("phone:") else None)
        host.activity("hold" if want else "hold_off", by=name)
        from .text import pick
        lang = getattr(host, "lang", "zh")
        if want:
            text = pick(lang, f"已暂停（{name}）：这一轮照常做完；之后定时任务、Webhook、好友消息、心跳和后台通知先排队，你的消息照常交给 Agent。",
                        f"Paused ({name}): the current turn finishes; scheduled tasks, webhooks, friend messages, heartbeat and "
                        "background notices wait in a queue. Your own messages still reach the Agent.")
        else:
            n = release(host, out)
            text = pick(lang, f"已恢复（{name}）：排队的 {n} 件按到达顺序开始执行。", f"Resumed ({name}): {n} queued items start in arrival order.")
        host.task_notice(text)
    changed(host)


async def phone(host, s, r, obj: dict) -> None:
    """The signed phone frame {"t":"hold","on":bool,...}: checked and logged exactly like estop / resume."""
    from . import controls
    target = {"on": obj.get("on") is True}
    why = controls.check(host.st, host.nonces, host.channel, s.device, obj, "hold", target)
    if why:
        host.st.log("control_refused", device=s.device, action="hold", reason=why)
        controls.log(host.st, action="hold", device=s.device, result="refused:" + why)
        host.activity("control_refused", action="hold", by=s.name or s.device, why=why)
        return await host._ctl_res(s, r, "hold", False, why=why)
    result = "ok"
    try:
        await set_(host, target["on"], "phone:" + s.device, s.name or s.device)
    except OSError:
        result = "io"
    controls.log(host.st, action="hold", device=s.device, result=result, obj=target,
                 sig=obj.get("sig") if isinstance(obj.get("sig"), str) else None, n=obj.get("n"), ts=obj.get("ts"))
    await host._ctl_res(s, r, "hold", result == "ok", **({} if result == "ok" else {"why": result}))


def cli(a) -> None:
    """`agentj pause [on|off|status]`; over the control socket when serve runs (claim: never an Agent), else the file."""
    from . import names
    from .state import State
    st = State()
    if a.what == "status":
        d = read(st)
        try:
            res = names.ctl_call(st, {"cmd": "status"}, 10)
        except names.ServeBusy:
            res = None
        n = ((res or {}).get("hold") or {}).get("queued", len(d["q"]))
        print(("⏸ 已暂停 / paused" if d["on"] else "未暂停 / not paused") + f" · 排队 {n} / {n} queued")
        return
    want = a.what != "off"
    try:
        res = names.ctl_call(st, {"cmd": "hold", "on": want}, 15)
    except names.ServeBusy:
        raise SystemExit("agentj serve 在运行但没有响应 / serve is not answering")
    if res is not None and not res.get("ok", True):
        raise SystemExit("✗ 只有主人在自己的终端或已配对手机上能暂停 / 恢复 / only the owner (terminal or paired phone)")
    if res is None:
        from .fence import inside
        if inside():
            raise SystemExit("✗ 只有主人能暂停 / 恢复 / only the owner")
        edit(st, lambda d: d.update(on=want, at=int(time.time()), by="terminal", name="终端"))
        st.log("hold", status="on" if want else "off")
    print("⏸ 已暂停：这一轮照常做完，之后自动来的工作排队；恢复：`agentj resume` / paused" if want else
          "✓ 已恢复：排队的工作按到达顺序执行 / resumed")
