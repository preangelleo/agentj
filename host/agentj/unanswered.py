"""vr-restart-attach-1222: the owner's last phone message that reached a Claude session and got no reply there.

One small private record (turn, session, time), kept over a service restart. When the phone moves to another session it is
said once, so the message is never silently left behind. Nothing is replayed: the other session may have acted on it."""
from __future__ import annotations

import json
import time

from . import diskq
from .text import pick

NAME = "phone-unanswered.json"


def _page(host, turn) -> dict | None:
    return host.hist.get(turn) if type(turn) is int and getattr(host, "hist", None) is not None else None


def _made(page) -> int | None:
    """When the page was made. With history off a restart gives the numbers out again, so a number alone may be another message."""
    return (page or {}).get("ts")


def note(host, send, sid) -> None:
    from . import provenance
    turn = getattr(send, "turn", None)
    if type(turn) is not int or not isinstance(sid, str) or provenance.normalize(getattr(send, "source", None))["kind"] != "phone":
        return
    _keep(host, {"turn": turn, "sid": sid, "at": time.time(), "ts": _made(_page(host, turn))})


def _keep(host, row) -> None:
    """Known here at once; the file (None = none) follows on its own thread: a busy disk held serve's loop for seconds."""
    host.phone_unanswered = row
    try:
        diskq.save(host.st.root / NAME, None if row is None else json.dumps(row).encode(), write=host.st.write_private)
    except (OSError, AttributeError, TypeError):        # a bookkeeping note never fails the turn it is about
        if row is not None:
            host.st.log("phone_unanswered", result="unwritable")


def _row(host):
    """What this process noted last, else what an earlier one left in the file."""
    return host.phone_unanswered if "phone_unanswered" in vars(host) else json.loads((host.st.root / NAME).read_text())


def clear(host) -> None:
    if vars(host).get("phone_unanswered", True) is not None:       # nothing noted: no file to delete after every reply
        _keep(host, None)


def moved(host, sid) -> bool:
    """The phone is attached to `sid` now: say so once when the last message went to another session unanswered."""
    try:
        row = _row(host)
        turn, old, at = row["turn"], row["sid"], float(row["at"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False
    if old == sid or not isinstance(old, str):
        return False
    clear(host)
    page = _page(host, turn)
    if _made(page) != row.get("ts"):
        page = None                     # not the message this note is about: say it without quoting
    from . import privacy
    said = " ".join(privacy.redact(str(((page or {}).get("src") or {}).get("text") or "")).split())
    said = said[:40] + ("…" if len(said) > 40 else "")
    lang, when = getattr(host, "lang", "zh"), time.strftime("%H:%M", time.localtime(at))
    host.agent_notice(pick(lang, f"你 {when} 发的消息" + (f"「{said}」" if said else "") + f"送到了另一个会话（{old[:8]}），那边没有回答。"
                                 "手机现在接的是另一个会话，需要的话请再发一次。",
                           f"Your {when} message" + (f" \"{said}\"" if said else "") + f" went to another session ({old[:8]}) and was "
                           "not answered there. The phone is on a different session now; send it again if you still need it."))
    host.st.log("phone_unanswered", result="told", session=old[:8])
    return True
