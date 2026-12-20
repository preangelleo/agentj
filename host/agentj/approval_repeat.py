"""R-0113 (ARCHITECTURE)."""
import secrets
import time

SECS = 600
KEY = "_approval_repeat"


def _live(host, rec):
    agent = host.agent
    return (time.monotonic() < rec["until"] and agent is rec["agent"] and getattr(agent, "cur_send", None) is rec["send"]
            and host._approval_live_authority() == rec["authority"] and host.st.sign_key(rec["device"]) == rec["sk"]
            and rec["device"] in host._approvers() and not host.stopped() and not host.stopping.is_set())


def note(host, key, rid, device, sk, authority, send):
    rec = {"rid": rid, "device": device, "sk": sk, "authority": authority, "send": send, "agent": host.agent,
           "until": time.monotonic() + SECS}
    if device and sk and send is not None and _live(host, rec):
        book = host.__dict__.setdefault(KEY, {})
        for k in [k for k, r in book.items() if r["send"] is not send]:
            del book[k]
        book[key] = rec


def invalidate_shared(host, call):
    book = host.__dict__.get(KEY) or {}
    for key in list(book):
        if key[:2] == ("shared-claude", call):
            del book[key]


def take(host, key):
    rec = (host.__dict__.get(KEY) or {}).pop(key, None)
    return rec if rec is not None and _live(host, rec) else None


def allowed(host, rec, tool, inp, subject, receipt):
    from . import approvals
    rid, agent, g = secrets.token_hex(16), getattr(host.agent, "kind", "?"), rec["rid"]
    if subject.record(host, rid=rid, agent=agent, tool=tool, input_sha256=approvals.input_digest(inp),
                      shown_sha256=approvals.shown_digest(tool, "[repeat]"), decision="allow", reason="repeat",
                      device=rec["device"], grant=g, auto="repeat", cats=[]) is None:
        return {"behavior": "deny", "reason": "state_authority_changed"}
    host.st.log("ask_done", id=rid, agent=agent, tool=tool, decision="allow", reason="repeat", card=False, grant=g)
    if isinstance(receipt, dict):
        receipt.update(id=rid, reason="repeat", approval_card_shown=False)
    return {"behavior": "allow", "updatedInput": inp}
