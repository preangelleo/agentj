"""0311 (0.31.1, chairman 12-04 23:2x): when is the owner's shared Claude session *stuck*?

The 12-04 incident: a phone /compact landed in a native Claude Code menu; under 全放行 the menu's phone card was answered
`autonomous` (nobody saw it), the menu desk kept it as "known", so neither the stuck notice nor any foreground action came —
the owner's messages waited 24 minutes until he found 紧急修复 himself. This module is the one judgement the phone uses to
turn Stop and the reply card's bottom-left disc into 「恢复会话连接」 (the signed `rescue_do repair` of 紧急修复).

Stuck (any one, owner's own shared Claude session only, never during 全部停下):
- `dialog` / `no_dequeue`: native_advisory already named it (`_stuck_ep`): the registry stayed `waiting` with nothing of ours
  to wait for, or a written message was never dequeued.
- `menu`: a native menu is on screen with no live phone card for it for STUCK_MENU_S, while owner input waits.
- `idle_unconsumed`: owner input has waited STUCK_IDLE_S while the native registry sat idle/waiting and no hook or transcript
  line came for as long (the 「工作中/蓝色却没有输出」 mismatch `shared_state_warning` logs every minute).
A running native turn (registry `busy`), a tool or a sub-agent working, an approval card, an ask or a menu card the owner
can answer are never stuck. Thresholds are deliberately conservative (the incident's mismatch lasted 24 minutes).
"""
from __future__ import annotations

import time

STUCK_MENU_S = 45.0       # = native_advisory.STUCK_WAITING_S: a menu nobody has a card for
STUCK_IDLE_S = 120.0      # owner input waiting on an idle native with no hook / transcript traffic (= web END_AFTER_S)
WHYS = ("menu", "dialog", "no_dequeue", "idle_unconsumed")


def _shared(a) -> bool:
    return (a is not None and getattr(a, "kind", None) == "claude" and hasattr(a, "menu_desk")
            and (getattr(a, "cfg", None) or {}).get("session_mode") == "shared")


def owner_pending(a) -> bool:
    """Owner input the native has not taken yet: a phone turn whose words were not seen, a held message, a queued item, or
    a /compact · /clear not typed yet."""
    if getattr(a, "phone_turn", False) and (not a.input_seen.is_set() or (a.__dict__.get("_stuck_ep") or ("",))[0] == "dialog"):
        return True                 # the second: the running phone turn itself stopped at a dialog nobody holds a card for
    if getattr(a, "held", None) and not _policy_hold(a):
        return True
    q = getattr(a, "q", None)
    if q is not None and not q.empty():
        return True
    cmd = getattr(a, "cur_cmd", None)
    return cmd is not None and not getattr(cmd, "cancelled", False) and not getattr(cmd, "native_started", False)


def _policy_hold(a) -> bool:
    """A held message the owner's own inbound setting keeps back (claude_inbound) is not a native that stopped taking
    input — as native_advisory.unaccepted() already treats it (QA r1)."""
    try:
        from . import claude_inbound
        return bool(claude_inbound.hold_reason((getattr(a, "cfg", None) or {}).get("dir")))
    except Exception:  # noqa: BLE001 — unreadable settings never make a session stuck
        return True


def _card_live(desk) -> bool:
    task = getattr(desk, "task", None)
    return task is not None and not task.done()


def judge(a, now=None) -> str | None:
    """→ one of WHYS, or None. Reads only in-memory adapter state (observe() keeps the registry fields fresh)."""
    if not _shared(a):
        return None
    host = getattr(a, "host", None)
    stopped = getattr(host, "stopped", None)
    if callable(stopped) and stopped():
        return None
    now = time.monotonic() if now is None else now
    pending = owner_pending(a)
    if not pending:
        a._stuck_pending_since = None
        return None
    if getattr(a, "_stuck_pending_since", None) is None:
        a._stuck_pending_since = now
    if (a.state.status == "waiting" and getattr(a.state, "card", True)) or a._asks_open() or getattr(a, "open_cards", None):
        return None                                     # an approval / ask card is in front of the owner: not stuck
    ep = a.__dict__.get("_stuck_ep")
    if ep and ep[0] in ("dialog", "no_dequeue"):
        return ep[0]
    desk = a.menu_desk
    if getattr(desk, "current", None):
        if _card_live(desk):
            a._stuck_menu_since = None
            return None                                 # the owner has its card
        since = a.__dict__.get("_stuck_menu_since")
        if since is None:
            a._stuck_menu_since = since = now
        return "menu" if now - since >= STUCK_MENU_S else None
    a._stuck_menu_since = None
    reg, reg_since = getattr(a, "_reg_status", None), getattr(a, "_reg_since", None)
    if reg not in ("idle", "waiting") or reg_since is None:
        return None                                     # busy / shell / unknown: the native is (or may be) working
    quiet = min(now - reg_since, now - getattr(a, "main_seen_at", now), now - a._stuck_pending_since)
    return "idle_unconsumed" if quiet >= STUCK_IDLE_S else None


def tick(a) -> None:
    """observe(): judge, and on a change log it and re-send the phone's status (Stop / the card disc follow it)."""
    try:
        why = judge(a)
    except (AttributeError, TypeError, ValueError):
        why = None
    old = a.__dict__.get("_stuck_why")
    if why == old:
        return
    a._stuck_why = why
    a._stuck_at = time.monotonic() if why else None
    host = a.host
    host.st.log("shared_session_stuck", why=why or old, result="on" if why else "off")
    changed = getattr(host, "status_changed", None)
    if callable(changed):
        changed()


def view(host) -> dict | None:
    """The status message's `stuck` field: {why, s} while the served shared session is judged stuck, else None."""
    a = getattr(host, "agent", None)
    if not _shared(a):
        return None
    why = a.__dict__.get("_stuck_why")
    if why not in WHYS:
        return None
    stopped = getattr(host, "stopped", None)
    if callable(stopped) and stopped():
        return None
    at = a.__dict__.get("_stuck_at") or time.monotonic()
    return {"why": why, "s": max(0, min(86400, int(time.monotonic() - at)))}


def current(host) -> str | None:
    v = view(host)
    return v["why"] if v else None
