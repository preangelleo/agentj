"""Keep undelivered messages and already-completed replies across upgrades.

Only a host-sealed, never-submitted receipt is eligible. An unsealed recv/deliv
state cannot prove that, even if the history page still looks queued.
"""
import asyncio
import json
import time
import weakref

from cryptography.exceptions import InvalidSignature

from . import compose, diskq, history, humane, phone_update, provenance, service_recovery, silent, task_resume, wire
from .text import drop_replacement

DOMAIN = b"agentj:upgrade-held-phone-say:v1\x00"
MAX_AGE = phone_update.LEASE


def ordinary_phone_page(page, device, *, opening=False):
    if not page or page.get("form") or page.get("silent"):
        return False
    source = page["src"]
    text = source.get("text")
    return (source.get("k") == "phone" and source.get("dev") == device
            and source.get("source_kind") == "phone" and source.get("source_role") == "owner"
            and isinstance(text, str) and text.strip() and (opening or not text.lstrip().startswith(("/", "／", "!")))
            and not any(key in source for key in ("att", "quote", "term", "form"))
            and not page["reply"].get("part"))


def _page_coordinates(hist, page, device, *, opening=False):
    if hist.on and ordinary_phone_page(page, device, opening=opening):
        stamp = page.get("ts")
        if type(stamp) is int and stamp > 0:
            return hist.epoch, stamp
    return None


def bind_reply_page(host, send, page, *, opening=False):
    """Pin the original store before queueing, so a live history reload cannot reuse its page number."""
    if host.hist.get(send.turn) is not page:
        return
    proof = _page_coordinates(host.hist, page, send.device, opening=opening)
    if proof is not None:
        setattr(send, "goal_plan_page" if opening else "restart_page", (weakref.ref(host.hist), proof))


def reply_page_coordinates(host, send, *, opening=False):
    bound = getattr(send, "goal_plan_page" if opening else "restart_page", None)
    if bound and bound[0]() is host.hist:
        current = _page_coordinates(host.hist, host.hist.get(send.turn), send.device, opening=opening)
        if current == bound[1]:
            return current
    return None


def matches_reply_page(hist, page, device, coordinates):
    return coordinates is not None and _page_coordinates(hist, page, device) == coordinates


def answered_page(hist, device, turn, coordinates):
    """Reconcile a stale delivery receipt with its already-final history page."""
    page = hist.get(turn)
    if (not matches_reply_page(hist, page, device, coordinates) or page.get("end") != "done"
            or page.get("silent") is True):
        return False
    text = page["reply"].get("text")
    return isinstance(text, str) and bool(text.strip()) and not silent.is_silent(text)


def checkpoint_reply(agent, proc, result):
    """Save an exact native terminal reply before the adapter's remaining async work."""
    host, send = agent.host, agent.cur_send
    if (result.get("subtype") != "success" or result.get("is_error") is not False or agent.halting
            or proc is not agent.proc or proc is not agent.turn_proc or not agent.own_turns()
            or type(send) is not compose.Send or send.state != "delivered" or send.source != provenance.phone()
            or getattr(host, "cur_turn", None) != send.turn or host.cur_failed or not host.hist.on
            or host.receipts.state(send.device, send.sid) != "deliv"):
        return
    session = result.get("session_id")
    if not isinstance(session, str) or not session or agent.init.get("session_id") != session:
        return
    phone = getattr(send, "phone_binding", None)
    page = host.hist.get(send.turn)
    if (phone is None or not phone.revision or not phone.matches(host, phone.session())
            or reply_page_coordinates(host, send) is None or page["end"] != "open"):
        return
    raw = result.get("result")
    if not isinstance(raw, str) or silent.is_silent(raw):
        return
    text = wire.well_formed(silent.strip_markers(drop_replacement(raw)))
    prior = page["reply"]["text"]
    if not text.strip() or wire.units(text) > history.PART_MAX or (prior and prior != text):
        return
    if not prior:
        host.agent_text(text)
    host.hist_update(send.turn, end="done")


def pending(st):
    if phone_update.busy(st):
        return True
    record = service_recovery.read(st) or {}
    return (record.get("status") in ("pending", "running", "waiting")
            and 0 <= time.time() - record["at"] <= service_recovery.READY_LIMIT + 300)


def binding(host, session, sid, page, checkpoint=None):
    phone = getattr(session, "login_phone", None)
    if phone is None or not phone.revision or not phone.matches(host, session):
        return None
    # Controls writes the stop state by rename. Two stop/resume operations can share a wall-clock second.
    try:
        stamp = host.st.estop_path.stat()
        stop_generation = (stamp.st_dev, stamp.st_ino, stamp.st_mtime_ns)
    except FileNotFoundError:
        stop_generation = None
    except OSError:
        return None
    coordinates = [host.channel, wire.b64u(host.kp.pub), session.device, wire.b64u(phone.sign), stop_generation,
                   phone.revision, host.hist.epoch, page["id"], page["ts"], sid, page["src"]]
    if checkpoint is not None:
        coordinates.append(checkpoint)
    return DOMAIN + json.dumps(coordinates, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def seal_fresh(host, session, sid, page):
    """vr-cloud-send-fast-1224: → (seal | None, page coordinates | None) for a message being recorded. A sealed `recv` line
    is a message no harness has seen, so a restart goes on with it (`resume`); without a seal the restart only says that
    the message may need a resend, as before (attachments, quotes, forms, commands: their extra parts live in memory)."""
    coordinates = _page_coordinates(host.hist, page, session.device)
    if coordinates is None or provenance._paired_source() != provenance.phone():
        return None, coordinates
    payload = binding(host, session, sid, page)
    return (None if payload is None else wire.b64u(host.sk.sign(payload))), coordinates


def unrecorded(host):
    """At start: records a crash cut in half. The line and the page are written side by side, and the phone hears `ok` only
    after both; a half one was never confirmed, so it goes and the phone's own retry (same sid) counts as new."""
    rc, hist = host.receipts, host.hist
    if not hist.on or rc.broken:
        return
    gone = [(d, i) for (d, i), r in rc.items.items() if r.get("fresh") and hist.get(r["n"]) is None
            and (r.get("reply_page") or (None,))[0] == hist.epoch]
    for r in list(rc.interrupted):
        if r["s"] == "recv" and r["page"] and r["page"][0] == hist.epoch and hist.get(r["n"]) is None:
            rc.interrupted.remove(r)
            gone.append((r["d"], r["i"]))
    for d, i in gone:
        rc.forget(d, i)
    known, unsure = {(d, r["n"]) for (d, _), r in rc.items.items()}, {r["d"] for r in rc.interrupted if r["n"] is None}
    for tid, page in list(hist.turns.items()):
        src = page["src"]
        if (page["end"] == "open" and page.get("card") == {"queued": True} and src.get("k") == "phone" and "term" not in src
                and not page["reply"]["text"] and type(page.get("ts")) is int and time.time() - page["ts"] / 1000 < MAX_AGE
                and (src.get("dev"), tid) not in known and src.get("dev") not in unsure):
            hist.discard(tid)
            if src.get("card"):                     # a submitted form: open again, the phone's retry submits it anew
                from . import reply_cards
                reply_cards.drop(host, src["card"])
            if (mine := getattr(host, "pend", None)) is not None:
                mine.unheard(src.get("dev"), None, tid)     # §10.2c: what it answered waits again
            gone.append(tid)
    if gone:
        host.st.log("say_receipts", result="unrecorded", count=len(gone))


async def hold(host, session, sid, text, card=None):
    """No model, peer workflow, approval or native route has seen this message.

    `card` (reply_cards.ref: a form of a reply was submitted): sealed at any time, not only for an upgrade, and handed on
    at once. The seal stays until the moment the harness gets the words, so a restart in between sends them once."""
    phone = getattr(session, "login_phone", None)
    if (provenance._paired_source() != provenance.phone() or not host.hist.on or phone is None
            or not phone.revision or not phone.matches(host, session)):
        return None
    scope = task_resume.transition(host)
    if scope is None and card is None and not pending(host.st):
        return None
    kind = getattr(host.agent, "kind", None)
    workspace = task_resume.workspace(host)
    # Legacy receivers still understand the existing upgrade proof. New transition
    # checkpoints require the workspace and harness to be ascertainable.
    if scope and not workspace:
        return {"ok": False, "why": "other"}
    checkpoint = ({"transition": scope or ["upgrade", kind], "workspace": workspace}
                  if workspace and kind else None)
    src = {"k": "phone", "dev": session.device, "name": (session.name or session.device)[:64],
           "text": text, "source_kind": "phone", "source_role": "owner"}
    if scope and scope[0] == "switch":
        src["switch_resume_job"] = scope[1]
    if card is not None:
        src["card"] = card
    page = host.hist_add(src, "", "open", card={"queued": True})
    payload = binding(host, session, sid, page, checkpoint)
    if payload is None:
        host.hist_update(page["id"], end="failed", text=humane.of(host, "say.restart_lost"))
        return {"ok": False, "why": "not_paired"}
    try:
        seal = wire.b64u(host.st.signing_key().sign(payload))
    except (OSError, ValueError):
        host.hist_update(page["id"], end="failed", text=humane.of(host, "say.restart_lost"))
        return {"ok": False, "why": "other"}
    send = compose.Send(session.device, sid, page["id"])
    host.sends.add(send)
    coordinates = _page_coordinates(host.hist, page, session.device)
    write = host.receipts.mark(session.device, sid, "held", page["id"], seal=seal, reply_page=coordinates,
                               checkpoint=checkpoint)
    if (write is None or not all(await asyncio.gather(asyncio.wrap_future(write), host.hist.durable()))
            or not await diskq.aflush()):
        fail(host, session.device, sid, page, coordinates)
        return {"ok": False, "why": "other"}
    if card is not None:
        async with host.say_turnstile():            # after what this phone said before it
            await resume(host)
        if send.state == "failed":
            return {"ok": False, "why": "other"}
    kick(host)
    return {"ok": True, "state": "queued", "turn": page["id"]}


def fail(host, device, sid, page, coordinates):
    if placeholder := host.sends.get(device, sid):
        placeholder.state = "failed"
    host.receipts.mark(device, sid, "done")
    text = humane.of(host, "say.restart_lost")
    if page and page["src"].get("card"):
        from . import reply_cards
        reply_cards.reopen(host, page["id"])
    if (page and host.hist.get(page["id"]) is page
            and matches_reply_page(host.hist, page, device, coordinates)):
        if page["end"] == "open":
            host.hist_update(page["id"], text=text, end="failed", card={})
            if job := page["src"].get("switch_resume_job"):
                from . import switch_report
                switch_report.watch(host, job)
    else:
        host.hist_add({"k": "sys", "text": ""}, text, "done")
    if (mine := getattr(host, "pend", None)) is not None:
        mine.unheard(device, sid, page["id"] if page else None)     # §10.2c: what it answered waits again


async def resume(host):
    """Use the remaining authenticated session; never create a substitute owner."""
    if not host.agent or pending(host.st) or task_resume.transition(host):
        return
    agent = host.agent
    for device, sid in list(host.receipts.items):
        row = host.receipts.items.get((device, sid))
        if row is None or not _waiting(host, device, sid, row):
            continue
        page = host.hist.get(row["n"])
        session = next((s for s in host.sessions.values() if s.device == device and host._paired_live(s)), None)
        # A disconnected device may return. A revoked one cannot.
        if session is None and device in host.st.devices() and time.time() - row["t"] <= MAX_AGE:
            continue
        checkpoint = row.get("checkpoint")
        proof = binding(host, session, sid, page, checkpoint) if session and page else None
        current = (page and page["end"] == "open" and not page["reply"].get("text") and host.hist.on
                   and 0 <= time.time() - page["ts"] / 1000 <= MAX_AGE)
        verified = False
        if current and proof:
            try:
                host.st.signing_key().public_key().verify(wire.unb64u(row.get("seal", "")), proof)
                verified = True
            except (OSError, ValueError, TypeError, InvalidSignature):
                pass
        # Legacy rows can acquire page coordinates only from the verified sealed handoff.
        coordinates = _page_coordinates(host.hist, page, device) if verified else row.get("reply_page")
        if (not verified or host.stopped() or host.seat_refusal()
                or "checkpoint" in row and not task_resume.permits(host, checkpoint)):
            fail(host, device, sid, page, coordinates)
            continue
        if page["src"].get("card"):
            await _submit_card(host, session, device, sid, page, coordinates)
            continue
        # Acquire synchronously before awaiting IO: concurrent reconnects can never submit twice.
        fresh = row.get("fresh") is True            # keeps its seal: still not handed over, whatever happens until then
        write = host.receipts.mark(device, sid, "recv", page["id"], reply_page=coordinates,
                                   seal=row.get("seal") if fresh else None)
        if write is None or not await asyncio.wrap_future(write):
            fail(host, device, sid, page, coordinates)
            continue
        if (binding(host, session, sid, page, checkpoint) != proof or host.stopped() or host.seat_refusal()
                or checkpoint is not None and not task_resume.permits(host, checkpoint)):
            fail(host, device, sid, page, coordinates)
            continue
        # The platform holds the original authenticated words, never an approval.
        placeholder = host.sends.get(device, sid)

        def allowed(session=session, placeholder=placeholder, page=page, sid=sid, proof=proof, checkpoint=checkpoint):
            return (host.agent is agent and binding(host, session, sid, page, checkpoint) == proof
                    and not host.stopped() and not host.seat_refusal()
                    and not pending(host.st) and not task_resume.transition(host)
                    and (checkpoint is None or task_resume.permits(host, checkpoint))
                    and host.hist.get(page["id"]) is page and page["end"] == "open"
                    and (placeholder is None or placeholder.state != "cancelled"))

        from . import main_thread
        main_thread.owner_queued(host)
        if await host._accept(session, page["src"]["text"], sid, held_page=page, held_guard=allowed,
                              **({"held_once": False} if fresh else {})) is None:
            fail(host, device, sid, page, coordinates)


def _waiting(host, device, sid, row):
    """Sealed and in nobody's hands yet. A submitted form stays sealed while it queues for the Agent (`queued_card`)."""
    return row["s"] == "held" and not getattr(host.sends.get(device, sid), "queued_card", False)


def _any_waiting(host):
    return any(_waiting(host, device, sid, row) for (device, sid), row in host.receipts.items.items())


async def _submit_card(host, session, device, sid, page, coordinates):
    """Queue a sealed form answer. Until the harness takes it the seal is what a restart finds, and it is sent then;
    `recv` is written just before the hand-over, so from there on a restart never sends it again."""
    send = host.sends.get(device, sid)
    if send is None:                                 # after a restart: only the seal and its page are left
        send = compose.Send(device, sid, page["id"])
        host.sends.add(send)
    send.queued_card = True                          # synchronous: two reconnects never queue it twice
    phone = session.login_phone

    async def prepare():
        if not phone.still_paired(host):
            fail(host, device, sid, page, coordinates)
            return False
        write = host.receipts.mark(device, sid, "recv", page["id"], reply_page=_page_coordinates(host.hist, page, device))
        if write is not None:
            await asyncio.wrap_future(write)
        return True
    send.delivery_prepare = prepare

    def allowed():
        return send.state != "cancelled" and phone.still_paired(host)
    from . import main_thread
    main_thread.owner_queued(host)
    if await host._accept(session, page["src"]["text"], sid, held_page=page, held_guard=allowed) is None:
        fail(host, device, sid, page, coordinates)


def kick(host):
    if getattr(host, "_upgrade_messages_task", None) and not host._upgrade_messages_task.done():
        return
    if not _any_waiting(host):
        return
    async def drain():
        while not host.stopping.is_set() and _any_waiting(host):
            async with host.say_turnstile():        # before what the phone says next
                await resume(host)
            await asyncio.sleep(2)
    host._upgrade_messages_task = host._bg(drain(), "upgrade_held_messages")
