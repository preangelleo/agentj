"""Which owner request a turn or a background job goes back to (vr-cloud-sameowner-turns-1224).

Agent J is a tunnel: a job the owner started, and the notice the host sends when that job ends, run with the settings the
owner chose for the harness. The record is made by the host where the request itself was verified, and is carried by the
host's own objects (a queued Send, a launch.json row, a pending completion). Message text and wire fields never set it.

A lineage is a tuple of pins. `()` is the owner at this computer, a paired remote or a bound owner channel. A pin names a
relationship that can be taken back (another device of the same owner, a registered owner webhook); it is re-checked on
every use, so removing or renewing that relationship ends everything that came from it. `None` means unknown.
"""
from __future__ import annotations

import hashlib
import json

PINS = 8


def _digest(*parts) -> str:
    return hashlib.sha256(json.dumps(["agentj-lineage", *parts], ensure_ascii=False).encode()).hexdigest()[:32]


def load(value):
    """The stored form (JSON) back to a lineage; anything else is None."""
    if not isinstance(value, (list, tuple)) or len(value) > PINS:
        return None
    if any(not isinstance(p, dict) or set(p) != {"k", "id", "pin"} or p["k"] not in ("device", "hook")
           or not all(isinstance(v, str) and 0 < len(v) <= 128 for v in p.values()) for p in value):
        return None
    return tuple(dict(p) for p in value)


def union(values):
    """Everything in `values` must be known; the result is live only while all of them are."""
    out = []
    for value in values:
        if (value := load(value)) is None:
            return None
        out += [p for p in value if p not in out]
    return tuple(out) if len(out) <= PINS else None


def _pin_live(host, pin) -> bool:
    if pin["k"] == "device":
        owner = host.peers.same_owner
        return owner.active(pin["id"]) and _digest(owner.row(pin["id"]).get("token")) == pin["pin"]
    svc = host.hooks
    row = svc.store.get(pin["id"])
    return row is not None and _digest(svc.owner_name(row), row["owner"]["binding"]) == pin["pin"]


def live(host, lineage) -> bool:
    lineage = load(lineage)
    try:
        return lineage is not None and all(_pin_live(host, p) for p in lineage)
    except Exception:  # noqa: BLE001 — a relationship we cannot read is not live
        return False


def _foreign(agent) -> bool:
    """A foreign envelope may still be running in this session (approval_offlist.source reads the same facts)."""
    fn = getattr(agent, "untrusted", None)
    return bool(callable(fn) and fn() and getattr(agent, "untrusted_foreign", True))


def of_send(host, send):
    """The lineage of one queued / running message, from the host's own constructors only."""
    from . import provenance
    if getattr(send, "hook_notice", None):
        return None                               # an outside caller's data, whatever the host wrapped around it
    if provenance.same_owner_send(host, send):
        return ({"k": "device", "id": send.fid, "pin": _digest(send.token)},)
    source = provenance.normalize(getattr(send, "source", None))
    if provenance.owner_intent(source, send):
        if source.get("kind") != "hook":
            return ()
        from .hook_service import owner_send
        return (({"k": "hook", "id": source["hook"], "pin": _digest(source["name"], source["binding"])},)
                if owner_send(host, send) else None)
    from .background_done import CompletionSend
    if source.get("kind") != "system" and type(send) is not CompletionSend:
        return None
    from .heartbeat import HeartbeatSend
    if type(send) is HeartbeatSend:
        return ()                                 # the owner's own standing instruction
    if getattr(send, "goal_step", None):
        steps = getattr(getattr(host, "goals", None), "steps", None)
        return () if steps is not None and steps.authorizes(host.agent, send) else None
    return load(getattr(send, "lineage", None))


def current(host):
    """The lineage of the main turn running now, or None. Re-checked on every call."""
    from . import provenance
    agent = getattr(host, "agent", None)
    try:
        send = getattr(agent, "cur_send", None)
        if send is None:
            return () if (agent is not None and provenance.is_owner(provenance.turn_source(agent))
                          and not provenance.untrusted_turn(agent)) else None
        value = of_send(host, send)
        if value is None or not live(host, value):
            return None
        if not provenance.owner_intent(send.source, send) and not provenance.same_owner_send(host, send) and _foreign(agent):
            return None
        return value
    except Exception:  # noqa: BLE001 — missing evidence is never the owner's
        return None


def turn_start(host) -> None:
    """Kept past the turn's end for what the host queues between turns (the note after a compaction)."""
    host.__dict__["_last_lineage"] = current(host)


def last(host):
    """The running turn's lineage, else that of the last one that ran."""
    if getattr(getattr(host, "agent", None), "cur_send", None) is not None:
        return current(host)
    value = host.__dict__.get("_last_lineage")
    return value if value is not None and live(host, value) else None


def caller(host, pid):
    """The lineage of a process asking the host for something: the running turn goes back to the owner and the kernel's
    parent chain leads from `pid` to this very session. None = not proven."""
    from . import approval_material
    agent = getattr(host, "agent", None)
    if getattr(agent, "research", False) or not approval_material.descends(pid, approval_material.anchor(agent)):
        return None
    return current(host)


def covers(host, src) -> bool:
    """The running turn is a host notice about the owner's own work, so it keeps the owner's sandbox. `src` is what
    approval_offlist.source answered for the same turn; its label and approval class stay as they are."""
    from . import host_turns
    try:
        return (src.get("type") in ("host_system", "host_notice") and getattr(host_turns._main_send(host), "lineage", None) is not None
                and current(host) is not None)
    except Exception:  # noqa: BLE001
        return False


def stamp(send, value):
    """Attach a lineage the host already holds to a system message it is about to queue."""
    if (value := load(value)) is not None:
        send.lineage = value
    return send
