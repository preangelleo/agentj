"""vr-cloud-claude-steer-1222: the owner's message during a running shared Claude Code turn goes INTO that turn.

It is the same cross-session frame Agent J always sends (`shared.claude_send`, priority "next"); it is only no longer held
back until the turn ends. Claude Code reads it at its next tool boundary (measured on 2.1.354). Never the terminal: no typed
text, no key, no confirmation answered.

Registered before it is written. Each insert keeps its own `TranscriptAttestation` (random record id) next to — never instead
of — the running turn's `native_request`, so what Claude reads back is known to be this message, and the running turn's own
source, trust and grants are left exactly as they were: neither lowered (not "outside input") nor raised.

    read in this turn     prompt hook with the turn's own prompt id, then a `queued_command` record with our record id
    became the next turn  the turn ended first (last words, Stop, a declined confirmation): the message is that turn's own
                          Send (`adopted`), attested by the ordinary delivered() path — nothing is written a second time
    never confirmed       `uncertain`: said so, never sent again
    everything stopped    refused in the prompt hook, now or after the stop is lifted: Claude Code drops it unread. The same for a
                          turn's own message that is written and not read yet (`handed`; also with the switch off)

Claude Code (2.1.354) silently drops a message whose whole text equals the sender's previous one within 30 s, so every
envelope here carries a random word (`stamp`). What is handed over and unread is also on disk (`shared_hook.STOPPED`: digests
and ids, no words): the refusal outlives a restart of the host, and the hook script can refuse with the host away.

Only what the owner wrote: phone / terminal, the verified WeChat, e-mail and Telegram private chat. A task another device's
Agent wrote, a message WeChat marks as forwarded, guests, friends, groups, webhooks, automation and host notes keep waiting in
the queue, as do slash commands, a voice note still being transcribed and anything behind an earlier waiting owner message.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from types import SimpleNamespace

from . import owner_channels, preferences, provenance, shared_hook, shared_turn_origin
from .codex_steer import _HOST_SENDS, UNCERTAIN, after_steers

KEY = "agent.insert_while_busy"     # the owner's switch, off by default, read at every message. Off = the queue as it always was; only
ENABLED = False                     # "stop everything" still takes back what is written and unread. ENABLED: on without the setting (tests)
RETRIES = 3                 # as codex_steer.RETRIES; written out: 0.30.23, still running after an upgrade, has no such name
TAKEN_WAIT = 20.0           # s for Claude Code's own "queued" record; without it (and unread) the write is unconfirmed
HOLD = 10.0                 # s a next-turn record waits for the host turn it belongs to
STOPPED = "stopped"         # "stop everything" took it back before it was read
HOOK_WAIT = 5.0             # s its prompt hook waits for the same (the hook itself may take 15)
ENDED_AFTER = 1.0           # s: our message opened a new native turn, so the one before it is over
IDLE_LOST = 20.0            # s an idle Claude Code may leave a handed-over message untouched; after that it does not hold it
KEEP = 8
SAME_WORDS = 60.0           # s after a stop in which a message gets the random word also with the switch off (measured window: 30)
TAIL = 4 << 20              # bytes of transcript searched for what was read while the host was away
HINT = {
    "zh": "这是主人在你干活时说的话。先用一两句话直接回答主人，再继续手上的事。主人改了决定就照新的做。"
          "要动手的新重活，先说一声，做完手上的再做，或派到后台。",
    "en": "The owner said this while you were working. Answer the owner directly in one or two sentences first, then carry on with "
          "the work in hand. If the owner changed a decision, follow the new one. For new heavy work, say so first and do it "
          "after the current work, or send it to the background.",
}


@dataclass(eq=False)
class Insert:
    att: object
    send: object
    text: str
    env: str                      # digest of the exact envelope
    at: float
    proc: object = None           # the Claude Code process that holds it
    state: str = "writing"        # writing → sent → read | uncertain | stopped
    queued: bool = False          # Claude Code's own record that it holds the message
    hooked: bool = False
    told: bool = False            # its prompt hook was answered: Claude Code is reading it
    over: bool = False            # everything was stopped: it may not run any more
    idle_at: float | None = None
    base: int = 0                 # characters of the turn's reply when it was read
    shown: str | None = None
    held_at: float | None = None
    closed: bool = False          # its page already said "unconfirmed"
    past: bool = False            # from disk: an earlier run of the host wrote it
    owed: bool = False            # read, and its answer still has to go back to the channel it came from


def on(a) -> bool:
    prefs = getattr(getattr(a, "host", None), "preferences", None)
    asked = ENABLED or isinstance(prefs, dict) and preferences.get(prefs, KEY, False) is True
    return asked and getattr(a, "steers", False) is True and not (getattr(a, "cfg", None) or {}).get("_workflow_ceo")


def rows(a) -> list:
    return a.__dict__.setdefault("inserts", [])


def handed(a) -> list:
    """The ordinary messages (each its own turn) that are written and not known to be read."""
    return a.__dict__.setdefault("handed_rows", [])


def watching(a) -> bool:
    return on(a) or bool(a.__dict__.get("inserts") or a.__dict__.get("handed_rows"))


def unread(a) -> list:
    return [r for r in a.__dict__.get("inserts", ()) if r.state in ("writing", "sent")]


# ------------------------------------------------------------------ may it go in now?
def _passed_on(send) -> bool:
    """wechat.to_main marks the source of a forwarded message. Same trust as before; it only may not go into a running turn."""
    src = getattr(send, "source", None)
    return isinstance(src, dict) and src.get("forwarded") is True


def _owner(host, send) -> str | None:
    """None = this Send speaks for the owner; else the fixed word why not."""
    from .switch_harness import HandoffSend, HelloSend
    if getattr(send, "sid", None) is None or isinstance(send, (HelloSend, HandoffSend)):
        return "not_say"
    if any(getattr(send, k, None) for k in _HOST_SENDS):
        return "not_say"
    if _passed_on(send):
        return "forwarded"                  # the owner passed it on, the words are someone else's
    src = getattr(send, "source", None)
    with contextlib.suppress(Exception):
        src = provenance.normalize(src)
        if (provenance.owner_intent(src, send) and provenance.owner_channel(src) != "hook"
                # as provenance.verified_owner_turn: a channel unbound (or bound anew) since then speaks for nobody
                and (src["kind"] not in provenance.BOUND_KINDS or owner_channels.still_bound(host, send, src))):
            return None
    return "not_owner"


def _emergency(a) -> bool:
    """The owner's "stop everything" — not a service hand-over, which only holds new work (agent.estopped is both)."""
    rec = getattr(a.host, "estop", None)
    return isinstance(rec, dict) and rec.get("on") is True


def _epoch(a) -> int:
    return getattr(a, "_switch_epoch", 0)          # one more with every "stop everything" (shared.halt)


def _stale(a, send) -> bool:
    """Submitted before a "stop everything" that has been lifted since: the queue would have dropped it."""
    return getattr(send, "stop_epoch", None) not in (None, _epoch(a))


def _mine(a, x) -> bool:
    from .agent import Cmd
    return isinstance(x, Cmd) or getattr(x, "state", None) == "pending" and _owner(a.host, x) is None


def _waits(a, x) -> bool:
    """Something of the owner's that came earlier: nothing of theirs may overtake it (codex_steer._holds: an upgrade's held one too)."""
    if _mine(a, x):
        return True
    with contextlib.suppress(Exception):
        return (getattr(x, "sid", None) is not None and getattr(x, "state", None) == "pending" and bool(getattr(x, "recovery_checkpoint", None))
                and not any(getattr(x, k, None) for k in _HOST_SENDS if k != "recovery_checkpoint")
                and provenance.owner_intent(getattr(x, "source", None), x))
    return False


def _behind(a, send) -> bool:
    for x in list(a.q._queue):
        if x is send:
            return False
        about = _passed_on(x) and getattr(x, "state", None) == "pending" and _channel(x) == _channel(send)
        if about or _waits(a, x):              # about: a forward, then words about it in the same chat
            return True
    return False


def _compacting(a) -> bool:
    return a.status == "compacting" or a.state.snapshot().get("compacting") is True


def _asking(a) -> bool:
    return bool(getattr(a.menu_desk, "current", None) or a.state.status == "waiting" or a.__dict__.get("open_cards") or a._asks_open())


def eligible(a, send) -> str | None:
    """None = may go in now; else why not (a fixed word for host.log and the queue row). Reads only."""
    from . import claude_inbound, slash
    from .agent import estopped
    if not on(a):
        return "off"                        # switched off a moment ago: nothing new goes in, and the order stays (_in_order)
    if getattr(a, "isolation_pending", False):
        return "isolation_pending"
    if (why := _owner(a.host, send)) is not None:
        return why
    if getattr(send, "delivery_prepare", None) is not None:
        return "card"                       # a submitted form waits its turn: its hand-over is recorded first (Agent.deliver)
    text, ready = getattr(send, "text", ""), getattr(send, "ready", None)
    if (getattr(send, "prep", None) is not None and not (ready is not None and ready.done())
            or not isinstance(text, str) or not text.strip() or slash.parse(text)):
        return "not_plain"
    if getattr(send, "state", None) != "pending":
        return "state"
    cur = getattr(a, "cur_send", None)
    if cur is None or not a.phone_turn:
        return "compacting" if _compacting(a) else "no_turn"
    if _owner(a.host, cur) is not None:
        return "turn_not_owner"
    if (cur.state != "delivered" or a.done.is_set() or a.halting or estopped(a.host) or a.native_request is None
            or not isinstance(a.session, dict) or not isinstance(a.session.get("messagingSocketPath"), str)):
        return "no_turn"
    if getattr(a, "lock_cmd", None) is not None or _behind(a, send):
        return "behind_queue"
    if getattr(a.menu_desk, "current", None):
        return "menu"                       # Claude Code's own menu: wait for the owner's answer before anything is handed over
    try:
        if claude_inbound.hold_reason(a.cfg.get("dir")):
            return "inbound_hold"           # the owner told Claude Code to hold such messages
    except Exception:  # noqa: BLE001 — unreadable settings: the queue, as before
        return "inbound_hold"
    return None


# ------------------------------------------------------------------ hand it over
async def steer(a, send):
    """True = handed to Claude Code · UNCERTAIN = the write broke half-way (never sent again) · None = everything was stopped meanwhile ·
    False = nothing was written, the caller queues it."""
    if (why := eligible(a, send)) is not None:
        send.steer_why = why
        return False
    result = "error"
    try:
        async with send.lock:
            from .agent import _say_handing
            if send.state == "pending" and not _stale(a, send):
                await _say_handing(a, send)             # as in Agent.deliver: every check below still counts at the write
            if _stale(a, send):
                result = STOPPED
                return False
            guard = getattr(send, "delivery_allowed", None)
            if callable(guard) and not guard():
                result = "state"
                return False
            if (why := eligible(a, send)) is not None:
                result = why
                return False
            from . import compactprep, continuation, shared
            source = provenance.normalize(send.source)
            note = compactprep.due_note(a)
            text = note + "\n" + send.text if note else send.text
            att = shared_turn_origin.mint(a, send, provenance.body(text, source))
            if att is None:
                result = "state"
                return False
            stamp(a, att)
            row = Insert(att, send, text, _digest(a, text, source, att), time.monotonic(), _proc(a))
            rows(a).append(row)                             # known before Claude Code can possibly read it
            sync(a)
            send.state = "delivering"
            try:
                await asyncio.to_thread(shared.claude_send, {**a.session, "_agentj_transcript_attestation": att}, text, source)
            except BaseException as e:
                if isinstance(e, Exception) and not att.wrote:
                    rows(a).remove(row)
                    if row.over:
                        result = STOPPED
                        return None
                    send.state, result = "pending", "claude_gone"
                    return False
                if row.over and isinstance(e, Exception):
                    result = STOPPED
                    return None
                row.state = send.state = result = UNCERTAIN
                if note:
                    compactprep.take_note(a)
                if isinstance(e, Exception):
                    return UNCERTAIN
                raise
            if note:
                compactprep.take_note(a)
            continuation.accepted(a, send)
            if row.over:                                    # everything was stopped while it was being written
                result = STOPPED
                return None
            if row.state == "writing":
                row.state = "sent"
            send.state, result = "delivered", "sent"
            return True
    finally:
        if result != "sent":
            send.steer_why = "uncertain" if result == UNCERTAIN else result
        with contextlib.suppress(Exception):
            a.host.st.log("claude_steer", result=result, id=getattr(send, "turn", None))


def _row(a, send):
    return next((r for r in rows(a) if r.send is send), None)


def _told(a, send, ok) -> None:
    row = _row(a, send)
    if ok is UNCERTAIN and row is not None:
        doubt(a, row)
    elif ok and row is not None and row.state != UNCERTAIN:
        if row.state == "sent":
            show(a, row, _stage(a))
        _call(a, "say_delivered", send)
        a._heal_delivered()


def _call(a, name, *args, **kw):
    with contextlib.suppress(Exception):
        fn = getattr(a.host, name, None)
        return fn(*args, **kw) if callable(fn) else None


def submit(a, item, enqueue) -> None:
    """In arrival order: whatever comes while one is being written waits for it."""
    why = eligible(a, item)
    if why is not None and getattr(item, "sid", None) is not None:
        item.steer_why = why
    if why is None or a.steer_n:
        a.steer_n += 1
        with contextlib.suppress(AttributeError):
            item.stop_epoch = _epoch(a)
        a._steer_bg(_in_order(a, item, enqueue))
    else:
        enqueue(item)
        if why == "behind_queue":
            queued(a)


async def _in_order(a, item, enqueue) -> None:
    from .agent import drop_stopped
    lock = a.__dict__.setdefault("steer_lock", asyncio.Lock())
    try:
        if getattr(item, "sid", None) is None or _owner(a.host, item) is not None:
            return await after_steers(a, item, lambda x: _drop(a, x) if _stale(a, x) else enqueue(x))
        async with lock:
            ok = False
            try:
                ok = await steer(a, item)
            finally:
                if ok is False and item.state == "pending":
                    drop_stopped(a.host, item) if _emergency(a) or _stale(a, item) else enqueue(item)
            _told(a, item, ok)
    finally:
        a.steer_n = max(0, a.steer_n - 1)


def _drop(a, x) -> None:
    from .agent import drop_stopped
    drop_stopped(a.host, x) if getattr(x, "state", None) == "pending" else _call(a, "queue_dropped", x)     # as shared.halt does


def own_page(a, x) -> bool:
    """shared._merge_queued (a turn Claude Code has not picked up yet): leave this one to us. A turn that takes no insert —
    a friend's, or none to speak of — merges as it always did."""
    return any(r.state not in (UNCERTAIN, STOPPED) for r in a.__dict__.get("inserts", ())) or _mine(a, x) and (
        getattr(x, "sid", None) is None or eligible(a, x) not in ("turn_not_owner", "no_turn"))


def _head(a):
    return next((x for x in list(a.q._queue) if _waits(a, x)), None)


def drainable(a) -> bool:
    x = _head(a)
    return x is not None and getattr(x, "steer_tries", 0) < RETRIES and eligible(a, x) is None


def queued(a) -> None:
    """A message that had to wait goes in as soon as it can (menu answered, voice note transcribed, …)."""
    if on(a) and not a.steer_n and drainable(a):
        a.steer_n += 1
        a._steer_bg(_drain(a))


async def _drain(a) -> None:
    from .agent import drop_stopped, estopped
    try:
        async with a.__dict__.setdefault("steer_lock", asyncio.Lock()):
            while drainable(a):
                x = _head(a)
                x.steer_tries, x.steering, ok, x.stop_epoch = getattr(x, "steer_tries", 0) + 1, True, False, _epoch(a)
                try:
                    ok = await steer(a, x)
                finally:
                    x.steering = bool(ok)
                    if ok is False and (estopped(a.host) or _stale(a, x) or getattr(x, "drop_after_steer", False)):
                        drop_stopped(a.host, x)
                    if x.state != "pending":
                        with contextlib.suppress(ValueError):
                            a.q._queue.remove(x)
                    _told(a, x, ok)
                if not ok:
                    return
    finally:
        a.steer_n = max(0, a.steer_n - 1)


# ------------------------------------------------------------------ what the phone shows
def _stage(a) -> str:
    return "confirm" if _asking(a) else "compact" if _compacting(a) else "wait"


def show(a, row, kind: str) -> None:
    if row.shown != kind:
        row.shown = kind
        _call(a, "msg_inserting", row.send, kind)


def _proc(a):
    s = a.session if isinstance(getattr(a, "session", None), dict) else {}
    return [s.get("pid"), s.get("procStart")]


def _same(a, row) -> bool:
    s = a.session
    return isinstance(s, dict) and s.get("sessionId") == row.att.session_id and _proc(a) == row.proc


def _lives(proc) -> bool:
    from .shared import _same_process
    try:
        os.kill(proc[0], 0)
        return _same_process({"pid": proc[0], "procStart": proc[1]})
    except (OSError, TypeError, ValueError, IndexError, OverflowError):
        return False


def _settled(a, row) -> bool:
    """Nothing can come of it any more: its process or conversation is gone, or Claude Code has been idle long enough."""
    if not isinstance(a.session, dict):
        return False
    return _let_go(a, row) if _same(a, row) else _proc(a) == row.proc or not _lives(row.proc)


def tick(a) -> None:
    """observe(), four times a second. Doubt follows evidence, never the length of a command."""
    load(a)
    if a.__dict__.get("inserts"):
        for row in unread(a):
            if row.state != "sent" or getattr(row.send, "adopted", None) is row:
                continue
            if not _same(a, row) or not (row.queued or row.hooked) and time.monotonic() - row.at > TAKEN_WAIT:
                doubt(a, row)
            elif row.shown != "next":
                show(a, row, _stage(a))
        past = [r for r in rows(a) if r.state in (UNCERTAIN, STOPPED)]
        extra = [r for r in past if r.state == UNCERTAIN and not r.over][:-KEEP]
        rows(a)[:] = [r for r in rows(a) if r not in extra and not (r in past and _settled(a, r))]
    if a.__dict__.get("handed_rows"):
        handed(a)[:] = [r for r in handed(a) if r.state == "writing" or not (_was_read(r) or _settled(a, r))]
    sync(a)
    if on(a):
        queued(a)


def _let_go(a, row) -> bool:
    """Settled for good: Claude Code has been idle long enough to have read it, had it held it."""
    if a.native_busy() or a.__dict__.get("_reg_status") not in (None, "idle"):
        row.idle_at = None
        return False
    row.idle_at = row.idle_at or time.monotonic()
    return time.monotonic() - row.idle_at > IDLE_LOST


def _turn_reply(host) -> str:
    """Everything the running turn has said on its page so far (a long reply spans several parts)."""
    tid, hist = getattr(host, "cur_turn", None), host.hist
    ids = next((ids for ids in getattr(hist, "parts", {}).values() if tid in ids), [tid])
    return "".join(((hist.get(i) or {}).get("reply") or {}).get("text", "") for i in ids if i is not None)


def _channel(send) -> str | None:
    return provenance.owner_channel(getattr(send, "source", None))


def _read(a, row) -> None:
    """Claude Code took it into the running turn (its own record, our record id)."""
    if row.state == "read":
        return
    was = row.state
    row.state, row.send.state = "read", "delivered"
    with contextlib.suppress(Exception):
        row.base = len(_turn_reply(a.host))
    with contextlib.suppress(Exception):
        a.host.st.log("claude_steer", result="read", id=row.send.turn, was=was, ms=int((time.monotonic() - row.at) * 1000))
    owed = _channel(row.send) is not None and not row.closed      # its answer still has to go back where it came from
    _call(a, "msg_steered", row.send, **({"owed": True} if owed else {}))
    row.owed = owed
    guard = getattr(a, "main_thread_guard", None)
    if guard is not None and not unread(a):
        guard.waiting_at = None


def doubt(a, row) -> None:
    """Handed over, never confirmed. Said once, never sent again; a later record from Claude Code still corrects it."""
    row.state = row.send.state = UNCERTAIN
    if row.closed:
        return
    row.closed = True
    if getattr(a.host, "cur_turn", None) == row.send.turn:
        a.host.turn_shown = True                   # said below: not an "empty turn" as well
    row.send.__dict__.pop("adopted", None)
    with contextlib.suppress(Exception):
        a.host.st.log("claude_steer", result="unconfirmed", id=row.send.turn, queued=row.queued)
    _call(a, "say_uncertain", row.send)
    _call(a, "msg_steered", row.send, uncertain=True)
    _return(a, row)


def cancel(a, only=None) -> None:
    """Everything is stopped: whatever Claude Code has not read is taken back. It still holds the message, so the prompt hook
    refuses it when its turn comes, also after the stop is lifted (_refuse)."""
    load(a)
    if not a.__dict__.get("inserts") and not a.__dict__.get("handed_rows"):
        return
    with contextlib.suppress(OSError):
        if a.session is not None and a.transcript and a.transcript.is_file():
            a.read_transcript()                    # what it already read was read
    for row in list(rows(a)):
        if row.state == "read" or only is not None and row is not only:
            continue
        row.over = True
        if row.state == UNCERTAIN or row.state == STOPPED:
            continue
        if row.told:
            doubt(a, row)                          # its record is not here yet, but Claude Code is reading it
        else:
            _halted(a, row)
    if only is None and (on(a) or _emergency(a)):
        for row in [r for r in handed(a) if not _was_read(r)]:
            row.over = True
            if row.state != "writing":             # else written() does it, as soon as the write is through
                _take_back(a, row)
    sync(a)


def _take_back(a, row) -> None:
    """An ordinary message, written and unread: from here on it is refused like the others. Its host turn ends now."""
    handed(a).remove(row)
    rows(a).append(row)
    a.held = [h for h in getattr(a, "held", []) if h[0] != getattr(row.send, "turn", None)]
    _halted(a, row)
    if a.native_request is row.att and (ev := a.__dict__.get("_taken_back")) is not None:
        ev.set()


def _halted(a, row) -> None:
    row.state, row.send.state, row.over, row.closed = STOPPED, "cancelled", True, True
    a._took_at = time.monotonic()
    row.send.__dict__.pop("adopted", None)
    if getattr(a.host, "cur_turn", None) == row.send.turn:
        a.host.turn_shown = True
    with contextlib.suppress(Exception):
        a.host.st.log("claude_steer", result=STOPPED, id=row.send.turn)
    _call(a, "msg_halted", row.send)


def _refuse(a, row, lang) -> dict:
    """Measured on 2.1.354: Claude Code drops exactly this message, writes no record of it, asks once and goes on as it was. The
    row stays until Claude Code is idle (tick), so a copy that was asked about first does not use the refusal up."""
    if row in handed(a):
        _take_back(a, row)
    elif row is not None and row.state not in (STOPPED, "read"):       # read: this answer comes too late to be true
        _halted(a, row)
    a._took_at = time.monotonic()
    sync(a)
    with contextlib.suppress(Exception):
        a.host.st.log("claude_steer", result="refused", id=getattr(getattr(row, "send", None), "turn", None))
    return {"decision": "block", "reason": shared_hook.REFUSED[lang]}


# ------------------------------------------------------------------ the ordinary message of a turn, and the note on disk
def _digest(a, text, source, att) -> str:
    return shared_hook.digest(provenance.envelope(a.session["messagingSocketPath"], text, source, att.tag))


def stamp(a, att) -> None:
    """Measured on 2.1.354: Claude Code compares the whole text with the sender's last one (same words 0.5-28 s apart: the second
    is dropped without a record; 32 s: kept). A different word in the envelope is enough; frame fields are not."""
    load(a)                                        # right after a restart: what was stopped before it
    if att is not None and (on(a) and _owner(a.host, att.send) is None or any(r.over for r in a.__dict__.get("inserts", ()))
                            or time.monotonic() - a.__dict__.get("_took_at", float("-inf")) < SAME_WORDS):
        att.tag = secrets.token_hex(6)


def _was_read(row) -> bool:
    return row.told or row.att.asked or row.att.received or row.att.consumed


def hand(a, text, source, since):
    """Right before shared.turn() / _merge_queued() writes: the row written() closes, or None (nothing to know it by)."""
    if on(a) and since != _epoch(a):               # everything was stopped, and that lifted, while it waited for its turn
        from .agent import Withdrawn
        _drop(a, a.cur_send)
        raise Withdrawn()
    att = a.native_request
    if not isinstance(att, shared_turn_origin.TranscriptAttestation) or not isinstance(a.session, dict) \
            or not isinstance(a.session.get("messagingSocketPath"), str):
        return None
    row = Insert(att, att.send, text, _digest(a, text, source, att), time.monotonic(), _proc(a))
    handed(a).append(row)
    return row


def written(a, row) -> None:
    if row is None or row not in handed(a):
        return
    if not row.att.wrote:
        handed(a).remove(row)
        return
    row.state = "sent"
    if row.over:                                   # everything was stopped while it was being written
        _take_back(a, row)
        sync(a)


def asked(a) -> None:
    """The prompt hook of the turn's own message, in the form without an envelope."""
    if isinstance(a.native_request, shared_turn_origin.TranscriptAttestation):
        a.native_request.asked = True


def heard(a, send) -> bool:
    """False = Claude Code never registered this turn's message: nothing may say it was received."""
    att = getattr(a, "native_request", None)
    if not isinstance(att, shared_turn_origin.TranscriptAttestation) or att.send is not send or not att.tag or not att.wrote:
        return True
    return att.queued or att.asked or att.received or att.consumed


def _path(a):
    return a.host.st.root / shared_hook.STOPPED


def _kept(a) -> bool:
    return "_noted" in a.__dict__ or (getattr(a, "cfg", None) or {}).get("_workflow_ceo") is True


def sync(a) -> None:
    """What Claude Code may still hold, on disk. Digests, record ids and page numbers only."""
    if "_noted" not in a.__dict__:
        return
    out = [{"session": r.att.session_id, "proc": r.proc, "rid": r.att.record_id, "env": r.env, "over": r.over, "said": r.state == STOPPED,
            "turn": getattr(r.send, "turn", None), "device": getattr(r.send, "device", None), "sid": getattr(r.send, "sid", None)}
           for r in [*rows(a), *handed(a)] if r.state != "read"]
    text = json.dumps(out)
    if text == a._noted:
        return
    try:
        a.host.st.write_private(_path(a), text.encode())
        a._noted = text
    except Exception as e:  # noqa: BLE001 — it still holds in memory; tried again at the next tick
        if a.__dict__.get("_note_failed") != type(e).__name__:
            a._note_failed = type(e).__name__
            a.host.st.log("claude_steer", result="note_failed", error=type(e).__name__)


def stop_noted(host, unmarked=None) -> bool:
    """After "stop everything": controls.set_estop marked every row on disk; an adapter that knows better (one was read just
    before) writes its own list. False = the list on disk does not say what was stopped."""
    a = getattr(host, "agent", None)
    if "_noted" in getattr(a, "__dict__", {}) and (unmarked or a._noted != "[]"):
        a._noted = None
        sync(a)
        unmarked = a._noted is None
    if unmarked:
        host.st.log("claude_steer", result="stop_unmarked", error=str(unmarked))
    return not unmarked


def load(a) -> None:
    """Once per adapter, as soon as it has its session: what an earlier run had handed over. Such a row can be refused or its page
    put right; it never says who is speaking."""
    if _kept(a) or not isinstance(getattr(a, "session", None), dict) or getattr(a, "transcript", None) is None:
        return
    a._noted = ""
    try:
        old = json.loads(_path(a).read_text())
        for r in old:
            row = Insert(SimpleNamespace(session_id=str(r["session"]), record_id=str(r["rid"])),
                         SimpleNamespace(turn=r["turn"], device=r["device"], sid=r["sid"], state=UNCERTAIN, source=None),
                         "", str(r["env"]), time.monotonic(), r["proc"], state=STOPPED if r["said"] else UNCERTAIN,
                         over=r["over"] is True, closed=True, past=True)
            if not any(x.att.record_id == row.att.record_id for x in rows(a) + handed(a)):
                rows(a).append(row)
    except FileNotFoundError:
        a._noted = "[]"
        return
    except Exception as e:  # noqa: BLE001 — unreadable: a stop in force still refuses, a lifted one no longer
        a.host.st.log("claude_steer", result="note_unreadable", error=type(e).__name__)
    if any(r.over for r in rows(a)):
        a._took_at = time.monotonic()
    ids = [r.att.record_id.encode() for r in rows(a) if r.past]
    with contextlib.suppress(OSError):
        with open(a.transcript, "rb") as f:        # read while the host was away
            f.seek(max(0, f.seek(0, 2) - TAIL))
            for line in f:
                if any(i in line for i in ids):
                    with contextlib.suppress(ValueError, TypeError, AttributeError):
                        item = json.loads(line)
                        view = shared_turn_origin.queued_view(item) or (item, (item.get("message") or {}).get("content"))
                        row = _proved(a, *view)
                        if row is not None and row.past:
                            _ran(a, row)
    sync(a)


# ------------------------------------------------------------------ evidence
def enqueued(a, item) -> None:
    """`queue-operation enqueue`: Claude Code holds the message. It carries no record id, so it proves only that."""
    if item.get("operation") != "enqueue" or not isinstance(item.get("content"), str):
        return
    env = shared_hook.digest(item["content"])
    for row in [r for r in handed(a) if r.env == env]:
        row.att.queued = True
    row = next((r for r in unread(a) if not r.queued and r.env == env), None)
    if row is not None:
        row.queued = True


def absorbed(a, item) -> None:
    """The `queued_command` attachment: read inside the running turn."""
    view = shared_turn_origin.queued_view(item)
    row = _proved(a, *view) if view else None
    if row is None:
        return
    if row.over or row.past:
        _ran(a, row)
    elif row in handed(a):
        handed(a).remove(row)                      # the turn's own message: shared_turn_origin.received_queued() has it
    else:
        _read(a, row)
        with contextlib.suppress(Exception):
            a._model_old()                         # a switch is queued: this turn, and so this answer, is still the old model's


def _proved(a, item, text):
    origin = item.get("origin")
    rid = origin.get("msg_id") if isinstance(origin, dict) else None
    row = next((r for r in [*a.__dict__.get("inserts", ()), *a.__dict__.get("handed_rows", ())]
                if isinstance(rid, str) and r.att.record_id == rid and r.state != "read"), None)
    if row is None or not isinstance(text, str):
        return None
    if row.past:
        ok = item.get("sessionId", row.att.session_id) == row.att.session_id and shared_hook.digest(shared_turn_origin.unwrap(text)) == row.env
    else:
        ok = shared_turn_origin.record_of(a.session or {}, row.att, item, text)
    return row if ok else None


def _ran(a, row) -> None:
    """It was read although the owner had stopped everything (no hook of ours was asked), or while the host was away."""
    row.state = "read"
    row.send.state = "delivered"
    with contextlib.suppress(Exception):
        a.host.st.log("claude_steer", result="read", id=row.send.turn, was=STOPPED if row.over else UNCERTAIN)
    ran = row.over or (a.host.hist.get(row.send.turn) or {}).get("end") == "stopped"      # the mark never reached the disk
    if ran or on(a):                               # switched off and nothing stopped: the page stays as the restart left it
        _call(a, "msg_steered", row.send, **({"ran": True} if ran else {}))
    if row in rows(a):
        rows(a).remove(row)


def record(a, item, text) -> str | None:
    """A user record. "joined" = one of ours, taken together with the message that opened this turn · "hold" = ours, opening the
    next turn: not to be read before that turn has its host Send · None = not ours to judge here."""
    row = _proved(a, item, text)
    if row is not None and (row.over or row.past):
        _ran(a, row)
        return None
    if row is not None and row in handed(a):
        handed(a).remove(row)
        return None
    if row is None or a.native_request is row.att:
        return None
    if a.__dict__.get("_intake") is a.native_request is not None:
        prompt = item.get("promptId")
        if isinstance(prompt, str) and prompt:
            a.turn_prompt_id = prompt              # Claude Code ends the joint turn under the last message's prompt id
        _read(a, row)
        return "joined"
    now = time.monotonic()
    row.held_at = row.held_at or now
    if now - row.held_at > HOLD:
        a.host.st.log("claude_steer", result="unclaimed", id=row.send.turn)
        doubt(a, row)
        return None
    from .agent import estopped
    if row.state == UNCERTAIN and not estopped(a.host):    # late proof: it is the next turn after all
        row.state, row.send.state, row.closed = "sent", "delivered", False
        _call(a, "msg_inserting", row.send, "next")
        if a.cur_send is None:
            _adopt(a, [row])
    if now - row.held_at > ENDED_AFTER:
        _cut_short(a)
    return "hold"


def _cut_short(a) -> None:
    """Our message opens a new native turn, so the one before it is over. Declined at the computer or Esc there: no Stop is sent."""
    if (a.phone_turn and not a.done.is_set() and getattr(a.cur_send, "adopted", None) is None and a.native_request is not None
            and (a.native_request.received or a.native_request.consumed)):
        a._end_without_stop(a._turn_reply())
        a.done.set()


async def prompt_hook(a, event):
    """UserPromptSubmit. dict = our message: read in the running turn (context only, nothing about the turn changes), or refused
    because everything was stopped · False = ours, but its host turn never came · None = the ordinary path."""
    prompt, pid = event.get("prompt"), event.get("prompt_id")
    if event.get("agent_id") or not isinstance(prompt, str):
        return None
    load(a)
    body = shared_turn_origin.unwrap(prompt)
    env = shared_hook.digest(body)
    match = [r for r in [*a.__dict__.get("inserts", ()), *a.__dict__.get("handed_rows", ())]
             if r.env == env and r.att.session_id == event.get("session_id")]
    lang = "en" if str(getattr(a.host, "lang", "zh")).startswith("en") else "zh"
    row = next((r for r in match if r.over), None) or next(
        (r for r in match if not r.past and (r.state != "read" or not r.hooked)), match[0] if match else None)
    if row is None:                                # one of Agent J's, from before a restart or without a record: stopped is stopped
        return _refuse(a, None, lang) if _emergency(a) and shared_hook.ENVELOPE.fullmatch(body) else None
    if row.over or _emergency(a) and row.state != "read":
        return _refuse(a, row, lang)
    if row.past:
        return None
    row.hooked = True
    if row in handed(a):
        row.told = row.att.asked = True            # an ordinary message: the ordinary path answers
        return None
    answer = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext":
                                     provenance.hook_context(row.att.source) + "\n" + HINT[lang]}}
    row.told = True
    if a.native_request is row.att and a.cur_send is row.send:
        return None                                # this turn's own message
    if a.__dict__.get("_opened") is a.native_request is not None and a.cur_send is not None and pid != a.turn_prompt_id:
        a.turn_prompt_id = pid if isinstance(pid, str) and pid else a.turn_prompt_id     # opened together with it, before any work
        return answer
    if row.state == "read":                        # its record came first: opened together with the turn's own message
        a.turn_prompt_id = pid if isinstance(pid, str) and pid else a.turn_prompt_id
        return answer
    if a.cur_send is not None and not a.done.is_set() and (pid == a.turn_prompt_id if a.turn_prompt_id else a.native_request is not row.att):
        return answer
    row.told = False                               # not answered yet: it waits for the turn it opens
    since = time.monotonic()
    while time.monotonic() - since < HOOK_WAIT:
        if time.monotonic() - since > ENDED_AFTER:
            _cut_short(a)
        if row.over or _emergency(a):
            return _refuse(a, row, lang)
        if a.native_request is row.att and a.cur_send is row.send:
            row.told = True
            return None
        with contextlib.suppress(OSError):
            if a.transcript and a.transcript.is_file():
                a.read_transcript()
        if row.state == "read":
            row.told = True
            return answer
        await asyncio.sleep(.05)
    row.told = True
    return False


# ------------------------------------------------------------------ the turn is over
def _adopt(a, waiting) -> None:
    first = waiting[0]
    first.send.adopted = first
    for row in waiting:
        show(a, row, "next")
    a.q.put_nowait(first.send)
    a.q._queue.rotate(1)                           # it is already in Claude Code: nothing in our queue can come before it


async def settle(a) -> None:
    """Agent.run, before the turn's page closes: answers go back to the channels they came from; what was not read opens the next
    turn as its own message."""
    if not a.__dict__.get("inserts"):
        return
    from .agent import estopped
    async with a.__dict__.setdefault("steer_lock", asyncio.Lock()):
        with contextlib.suppress(OSError):
            if a.session is not None and a.transcript and a.transcript.is_file():
                a.read_transcript()
        told = set()
        for row in [r for r in rows(a) if r.state == "read"]:
            rows(a).remove(row)
            if not row.owed:
                continue
            try:
                _answer(a, row, told)
            except Exception as e:  # noqa: BLE001 — one reply, never the queue
                a.host.st.log("claude_steer", result="reply_failed", error=type(e).__name__)
        waiting = []
        for row in unread(a):
            if _emergency(a):
                cancel(a, row)
            elif not _same(a, row) or estopped(a.host) or getattr(a.host, "agent", a) is not a:
                doubt(a, row)
            else:
                waiting.append(row)
        if waiting:
            _adopt(a, waiting)


def _place(host, send, tid):
    """The one conversation an answer belongs to; None = every message has its own (e-mail thread, phone page)."""
    via = _channel(send)
    if via == "telegram":
        return via, str((getattr(host.telegram, "turn_routes", {}).get(tid) or ("?",))[0])
    return (via,) if via == "wechat" else None


def _answer(a, row, told) -> None:
    from . import silent
    host, send = a.host, row.send
    said = _turn_reply(host)
    text = (silent.strip_markers(said[row.base:] if len(said) >= row.base else said) or "").strip()
    end = "stopped" if a.halting else "failed" if getattr(host, "cur_failed", False) else "done"
    if not text and end == "done":
        text = silent.receipt(getattr(host, "lang", "zh"))
    host.hist_update(send.turn, text=text, end=end)
    place = _place(host, send, send.turn)
    main = _place(host, a.cur_send, getattr(host, "cur_turn", None)) if a.cur_send is not None else None
    again = place is not None and (place == main or place in told)     # that chat already gets this turn's words
    told.add(place)
    _return(a, row, again)


def _return(a, row, again=False) -> None:
    """The channel's own completion, once."""
    host, send = a.host, row.send
    page, via = host.hist.get(send.turn) if getattr(host, "hist", None) is not None else None, _channel(send)
    if page is not None and via in ("telegram", "wechat", "mail"):
        with contextlib.suppress(Exception):
            if via == "mail":
                host.mail._start_reply_job(page, (page.get("reply") or {}).get("text", ""))
            else:
                getattr(host, via).completed({**page, "silent": True} if again else page)


def adopted(a):
    """The Insert this turn's Send already is, or None (the ordinary write)."""
    row = getattr(a.cur_send, "adopted", None)
    return row if row is not None and row in rows(a) and row.state == "sent" and _same(a, row) else None


async def taken(a, row) -> bool:
    """turn(), instead of a second write: wait until Claude Code opens the turn with it. False = not this time (stopped again:
    settle() takes it up; never confirmed: said so)."""
    idle = time.monotonic()
    while True:
        if a.input_seen.is_set() or a.native_request.received:
            rows(a).remove(row)
            row.send.__dict__.pop("adopted", None)
            _call(a, "msg_inserting", row.send, None)
            return True
        if a.halting or row.over or not _same(a, row):
            break
        a.done.clear()                             # a native turn that ran first is not this message's answer
        with contextlib.suppress(OSError):
            a.read_transcript()
        if a.native_busy() or a.__dict__.get("_reg_status") not in (None, "idle"):
            idle = time.monotonic()
        elif time.monotonic() - idle > IDLE_LOST:
            doubt(a, row)
            return False
        await asyncio.sleep(.05)
    row.send.__dict__.pop("adopted", None)
    return False


def abandon(a) -> None:
    """The adapter goes away (another Agent, serve ends): nothing stays open without a word. What Claude Code may still hold stays
    on disk, for the next adapter and the hook script."""
    for row in list(a.__dict__.get("inserts", ())):
        if row.state in ("writing", "sent"):
            doubt(a, row)
        elif row.owed:
            _call(a, "hist_update", row.send.turn, end="stopped")
    sync(a)
    for k in ("inserts", "handed_rows", "_noted"):
        a.__dict__.pop(k, None)
