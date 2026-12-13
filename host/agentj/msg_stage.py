from __future__ import annotations

import time

MARKS = (60, 300)
EVERY = 600
REPORTS = 8
TRACK = 64
_now = time.monotonic
UNSENT = ("pending", "delivering")


def _reg(host) -> dict:
    return vars(host).setdefault("_msg_wait", {})


def _int(x):
    return int(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 else None


def snapshot(host, send, state=None) -> dict:
    state = state or {}
    a, now = getattr(host, "agent", None), _now()
    status = getattr(a, "status", None)
    ready = getattr(send, "ready", None)
    lock = getattr(host, "turn_lock", None)
    if getattr(send, "state", None) == "delivering":
        stage = "delivering"
    elif ready is not None and not ready.done():
        stage = "transcribing"
    elif a is None or status == "down":
        stage = "agent_unresponsive"
    elif status == "working":
        stage = "agent_unresponsive" if state.get("stuck") else "waiting_turn_end"
    elif lock is not None and lock.locked():
        stage = "waiting_task"
    else:
        stage = "waiting_queue"
    out = {"stage": stage}
    if status == "working":
        t0, ev = getattr(host, "turn_t0", None), getattr(a, "event_at", None)
        out["behind"] = getattr(host, "cur_turn", None) if type(getattr(host, "cur_turn", None)) is int else None
        out["turn_age_s"] = _int(now - t0) if isinstance(t0, (int, float)) and t0 else None
        out["idle_s"] = _int(now - ev) if isinstance(ev, (int, float)) else None
        try:
            out["asking"] = bool(a._asks_open())
        except Exception:  # noqa: BLE001
            out["asking"] = False
    if a is not None and getattr(a, "q", None) is not None:
        out["count"] = a.q.qsize()
    return out


def _steer(send) -> str:
    why = getattr(send, "steer_why", None)
    if why is None:
        return "not_tried"
    return why if isinstance(why, str) and why.isidentifier() and len(why) <= 20 else "other"


def _tell(host, send, entry, snap) -> None:
    told = (snap.get("stage"), _steer(send))
    sid, post = getattr(send, "sid", None), getattr(host, "_post", None)
    if entry.get("told") == told or not isinstance(sid, str) or not callable(post):
        return
    entry["told"] = told
    post(host._send_device, send.device, {"t": "say_state", "sid": sid, "s": "held", "stage": told[0], "why": told[1]})


def pending(host, send) -> None:
    try:
        if getattr(send, "stage_watch", False) is not True or type(getattr(send, "turn", None)) is not int:
            return
        reg = _reg(host)
        if send.turn in reg:
            return
        while len(reg) >= TRACK:
            reg.pop(next(iter(reg)))
        entry = reg[send.turn] = {"send": send, "n": 0, "logged": False}
        snap = snapshot(host, send)
        a = getattr(host, "agent", None)
        lock = getattr(host, "turn_lock", None)
        if not (a is None or getattr(a, "status", None) in ("working", "down") or snap.get("count")
                or (lock is not None and lock.locked())):
            return
        entry["logged"] = True
        host.st.log("msg_pending", device=getattr(send, "device", None), id=send.turn, steer=_steer(send),
                    agent=getattr(a, "kind", None), **snap)
        _tell(host, send, entry, snap)
    except Exception:  # noqa: BLE001
        pass


def end(host, send, outcome: str) -> None:
    try:
        entry = _reg(host).pop(getattr(send, "turn", None), None)
        if entry is None or entry["send"] is not send or not entry["logged"]:
            return
        host.st.log("msg_wait_end", device=getattr(send, "device", None), id=send.turn, outcome=outcome,
                    waited_s=_int(_now() - send.created))
    except Exception:  # noqa: BLE001
        pass


def _mark(n: int) -> float:
    return MARKS[n] if n < len(MARKS) else MARKS[-1] + EVERY * (n - len(MARKS) + 1)


def tick(host, state=None) -> None:
    try:
        reg = _reg(host)
        now = _now()
        for page, entry in list(reg.items()):
            send = entry["send"]
            st = getattr(send, "state", None)
            if st not in UNSENT:
                end(host, send, st if st in ("delivered", "uncertain", "cancelled", "failed") else "other")
                continue
            waited = now - send.created
            if entry["logged"]:
                _tell(host, send, entry, snapshot(host, send, state))
            if entry["n"] >= REPORTS or waited < _mark(entry["n"]):
                continue
            while entry["n"] < REPORTS and waited >= _mark(entry["n"] + 1):
                entry["n"] += 1
            entry["n"] += 1
            entry["logged"] = True
            snap = snapshot(host, send, state)
            kids = (state or {}).get("children")
            host.st.log("msg_still_pending", device=getattr(send, "device", None), id=page, waited_s=_int(waited),
                        steer=_steer(send), **({"children": kids} if type(kids) is int else {}), **snap)
    except Exception:  # noqa: BLE001
        pass
