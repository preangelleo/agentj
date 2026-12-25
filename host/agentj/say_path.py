"""vr-cloud-send-fast-1224: a phone message in three steps, so the phone waits for the first one only.

  record   its history page and its receipt line (P313), written side by side, both fsync'ed   → the phone hears `say_res ok`
  prepare  everything the Agent needs (notes, meeting words, model switch, …), one message at a time in arrival order
  hand     `handing`: one durable line right before a harness can see the words, then the harness gets them

Before, `say_res` came after "prepare" and through the queue every history update uses: while the AI works that queue is
full of its streaming text, so the phone's rocket flew far longer than while the AI is idle — on any disk.

Nothing is confirmed before it is recorded: when either write fails the phone is told so and the message leaves no trace.
A crash after "record" goes on with the message (upgrade_messages.resume), a crash after "handing" never runs it again."""
from __future__ import annotations

import asyncio
import contextvars
import time
from collections import deque

from . import bg, compose, humane, upgrade_messages

ARRIVED: contextvars.ContextVar = contextvars.ContextVar("say_frame_at", default=None)   # monotonic; set for relay frames
CANCEL_WAIT = 0.5           # s: the next frame of a phone waits this long for the answer to its 「取消」
FRAMES = ("say_res", "say_state")
WITH_SAY = ("say", "ping")          # frames that need not wait until the messages before them are recorded
AFTER_SAY = ("msg", "slash", "model_set")       # what these change must not overtake a message said before them


def _ms(since: float, until: float | None = None) -> int:
    return max(0, int(((time.monotonic() if until is None else until) - since) * 1000))


class Clock:
    """The steps of one message, in ms from the moment its frame arrived. Never its words."""

    def __init__(self, started: float):
        self.t0 = ARRIVED.get() or started
        self.steps: dict[str, int] = {"wait": _ms(self.t0, started)}       # behind this phone's earlier frames

    def step(self, name: str) -> None:
        self.steps[name] = _ms(self.t0)


# ------------------------------------------------------------ the phone's answers have their own queue
def is_say_frame(fn, args) -> bool:
    return (getattr(fn, "__name__", "") in ("_say_recv", "say_answer")
            or bool(args) and isinstance(args[-1], dict) and args[-1].get("t") in FRAMES)


def post(host, fn, args) -> None:
    """In order among themselves; only the one frame on the wire right now is ahead of them."""
    out = host.__dict__.setdefault("_say_out", deque())
    out.append((fn, args))
    task = host.__dict__.get("_say_out_task")
    if task is None or task.done():
        host._say_out_task = host._bg(_drain(host, out), "say_out")


async def _drain(host, out) -> None:
    while out:
        fn, args = out.popleft()
        try:
            await fn(*args)
        except Exception as e:  # noqa: BLE001 — as Host.post_loop: a vanished session costs nothing else
            bg.swallowed(host.st.log, "post_failed", e, why=getattr(fn, "__name__", "post"))


# ------------------------------------------------------------ record
def turnstile(host) -> asyncio.Lock:
    """One message at a time from "recorded" to "in the Agent's queue"; asyncio.Lock wakes its waiters in arrival order."""
    return host.__dict__.setdefault("_say_turnstile", asyncio.Lock())


async def settled(host) -> None:
    async with turnstile(host):
        pass


def recording(host, device: str, task: asyncio.Task) -> asyncio.Task:
    tasks = host.__dict__.setdefault("_say_records", {}).setdefault(device, set())
    tasks.add(task)

    def done(t):
        tasks.discard(t)
        if not tasks and host._say_records.get(device) is tasks:
            del host._say_records[device]
    task.add_done_callback(done)
    return task


async def said(host, device: str) -> None:
    """Every message this phone sent before now has its answer (or its place in the answers' queue)."""
    if tasks := host.__dict__.get("_say_records", {}).get(device):
        await asyncio.wait(set(tasks))


async def before(host, s, kind: str) -> None:
    """What this phone's next frame waits for, so that it finds the messages before it where it always did."""
    if kind not in WITH_SAY:
        await said(host, s.device)
    if kind in AFTER_SAY:
        await settled(host)


def record(host, s, sid: str, src: dict, blobs: list) -> tuple[compose.Send, dict, list]:
    """Start writing the message's page and receipt; memory knows both at once, in arrival order → (send, page, writes)."""
    page = host.hist.add(src, "", "open", {"queued": True})
    send = compose.Send(s.device, sid, page["id"], blobs=blobs, by=s.name or s.device)
    send.stops = host.__dict__.get("_stops", 0)
    host.sends.add(send)
    writes = [asyncio.ensure_future(host.hist.durable())]
    if (rc := getattr(host, "receipts", None)) is not None:
        seal, coordinates = upgrade_messages.seal_fresh(host, s, sid, page)
        rc.mark(s.device, sid, "recv", page["id"], seal=seal, reply_page=coordinates)
        writes.append(asyncio.ensure_future(rc.persist(s.device, sid, "recv", page["id"])))
    return send, page, writes


async def recorded(host, send, page, writes: list) -> bool:
    """Both are on the disk. False = not recorded, and nothing of it is left: the same sid counts as new again."""
    ok = False
    try:
        ok = all(r is not False and not isinstance(r, BaseException)
                 for r in await asyncio.gather(*writes, return_exceptions=True))
    finally:
        if not ok:
            send.state = "failed"
            host.hist.discard(page["id"])
            host.sends.forget(send.device, send.sid)
            if (rc := getattr(host, "receipts", None)) is not None:
                rc.forget(send.device, send.sid)
            host.uploads.release(send.blobs)
    if ok:
        host.hist_emit([page])
    else:
        host.st.log("say_record", device=send.device, result="write_failed")
    return ok


# ------------------------------------------------------------ prepare
def taken_back(host, send) -> bool:
    """「全停」 was pressed after this message was recorded; lifting it does not bring back what was said before it."""
    return send.stops != host.__dict__.get("_stops", 0)


def unread(host, device: str, turn) -> bool:
    """That message never reaches the Agent (stopped, taken back or failed first): the same words again are no re-send."""
    send = next((x for x in host.sends.items.values() if x.device == device and x.turn == turn), None)
    return send is not None and (send.state in ("cancelled", "failed") or send.state == "pending" and hasattr(send, "stops")
                                 and taken_back(host, send))


def undelivered(host, send, page) -> None:
    """Confirmed, but it could not go on: its page says it did not reach the Agent, and it can be sent again."""
    if send.state not in ("pending", "failed"):
        return
    send.state = "failed"
    host.uploads.release(send.blobs)
    if getattr(send, "form_id", None):
        host.forms.reopen(send.form_id)
    rc = getattr(host, "receipts", None)
    if rc is not None and rc.used(send.device, send.sid):
        rc.mark(send.device, send.sid, "done")
    if host.hist.get(page["id"]) is page and page["end"] == "open":
        host.hist_update(page["id"], text=humane.of(host, "say.restart_lost"), end="failed", card={})
    if (pend := getattr(host, "pend", None)) is not None:
        pend.unheard(send.device, send.sid, send.turn)      # §10.2c: what it answered waits again
    host._post(host._send_device, send.device, {"t": "say_state", "sid": send.sid, "s": "failed"})


async def prepare(host, s, send, page, answered: asyncio.Task, accept, clock: Clock) -> None:
    async with turnstile(host):                             # taken before the record is done: arrival order is the order
        await asyncio.wait({answered})
        if answered.cancelled() or answered.exception() is not None or answered.result() is not True:
            return
        try:
            rc = getattr(host, "receipts", None)
            if rc is not None and any(r["s"] == "held" and d == send.device for (d, _), r in list(rc.items.items())):
                await upgrade_messages.resume(host)         # said before a restart: first
            if send.state != "pending":                     # taken back meanwhile
                return
            paired = getattr(send, "paired", None)
            if (paired is not None and not host.st.is_allowed(paired)) or host.stopped() or taken_back(host, send) \
                    or await accept() is None:
                undelivered(host, send, page)               # e.g. its phone was removed, or 「全停」, while the disk was busy
                return
        except Exception as e:  # noqa: BLE001 — the phone was told ok: the page must say what became of it
            bg.swallowed(host.st.log, "say_prepare_failed", e, every=0)
            undelivered(host, send, page)
            return
        clock.step("queued")
        send.say_clock = clock


# ------------------------------------------------------------ hand
async def handing(host, send) -> None:
    """Awaited right before a harness can see the words. A sealed line promises "never handed over": end that promise on the
    disk first, so no restart runs the message twice. Only a sealed line needs it; a disk that refuses the write now took
    the message a moment ago: it is logged and the message goes on (a restart in that state could repeat it)."""
    rc = getattr(host, "receipts", None)
    row = rc.items.get((getattr(send, "device", None), getattr(send, "sid", None))) if rc is not None else None
    if row is None or row["s"] != "recv" or "seal" not in row:
        return
    write = rc.mark(send.device, send.sid, "deliv", send.turn, reply_page=row.get("reply_page"), notice_only=True)
    if write is not None and not await asyncio.wrap_future(write):
        host.st.log("say_record", device=send.device, result="handing_write_failed")


def handed(host, send) -> None:
    clock = getattr(send, "say_clock", None)
    if clock is None:
        return
    send.say_clock = None
    clock.step("handed")
    host.st.log("say_handed", id=send.turn, wait_ms=clock.steps["wait"], recorded_ms=clock.steps.get("recorded"),
                queued_ms=clock.steps.get("queued"), handed_ms=clock.steps["handed"])


def phone_time(host, s, obj: dict) -> None:
    """`say_time`: the same message as its phone saw it, ms from the tap. Numbers only, next to `say_ack` in host.log."""
    send = host.sends.get(s.device, obj.get("sid")) if isinstance(obj.get("sid"), str) else None
    if send is None:
        return
    ms = {f"phone_{k}_ms": v for k in ("sent", "recv", "res") if type(v := obj.get(k)) is int and 0 <= v <= 3_600_000}
    host.st.log("say_phone", cid=s.cid, device=s.device, id=send.turn, **ms)
