"""Final-reply silence and owner-facing projections (P551). Raw local history stays intact."""
MARKER = "〔静默消息〕"
EN_MARKER = "[silent]"
# Compatibility only: never instruct an Agent to emit the former marker.
LEGACY_MARKER = "〔不回群〕"
MARKERS = (MARKER, EN_MARKER, LEGACY_MARKER)


def is_silent(text):
    return isinstance(text, str) and text.strip() in MARKERS


def has_edge_marker(text):
    """The legacy rule, only for historical proof and protecting earlier report fragments."""
    return isinstance(text, str) and (text.strip().startswith(MARKERS) or text.strip().endswith(MARKERS))


def strip_markers(text):
    if not isinstance(text, str):
        return text
    if not any(marker in text for marker in MARKERS):
        return text
    original = text
    for marker in MARKERS:
        text = text.replace(marker, "")
    if type(original) is not str and hasattr(original, "__dict__"):
        # Channel-avatar replies carry approved attachments on a str subclass.
        value = str.__new__(type(original), text)
        value.__dict__.update(original.__dict__)
        return value
    return text


def owner_send(send):
    """Only live Host-created sends. Ignore history labels, display names and message text."""
    from . import provenance
    from .compose import Send
    if type(send) is Send:
        return provenance.owner_intent(send.source, send)
    if send is None:
        return False
    from .same_owner import ForwardSend
    return (type(send) is ForwardSend and type(send.source) is provenance.HostDelegated
            and send.source.get("kind") == "same_owner")


def receipt(lang):
    return "Received." if lang == "en" else "收到。"


def needs_receipt(page):
    if not page or page.get("end") != "open" or page.get("silent") is True:
        return False
    # A retained approval, form, or media result is itself a visible response.
    if page.get("form") or page.get("login") or page.get("media"):
        return False
    text = strip_markers((page.get("reply") or {}).get("text", ""))
    return isinstance(text, str) and not text.strip()


def fold_reply(host, tid, marker):
    """Commit a marker only after the active turn has reached its final output."""
    page = host.hist.get(tid)
    reply = (page or {}).get("reply") or {}
    prior = reply.get("text", "")
    if prior.strip() and not is_silent(prior):
        ids = next((parts for parts in getattr(host.hist, "parts", {}).values() if tid in parts), [tid])
        for part in ids:
            old = ((host.hist.get(part) or {}).get("reply") or {})
            host.hist_update(part, text=marker, pre=old.get("text", ""))
    else:
        changed = host.hist_update(tid, append=marker)
        if changed and getattr(host, "cur_turn", None) == tid:
            host.cur_turn = changed[-1]["id"]
    host.st.log("silent_folded", turn=tid)


def finish_agent_reply(host):
    pending = host.__dict__.pop("_pending_silent_reply", None)
    if (pending is not None and getattr(host, "cur_turn", None) == pending[0]
            and not getattr(host, "cur_failed", False) and not getattr(getattr(host, "agent", None), "halting", False)):
        if getattr(host, "wait_note", None):
            host.turn_wait_note(None)
        fold_reply(host, *pending)
        host.turn_text = False


def public_turn(turn):
    """A copy for the phone; silence never exposes its body in the main stream."""
    out = dict(turn)
    src = out.get("src")
    if isinstance(src, dict) and "_mixed_marker_reply" in src:
        out["src"] = {k: v for k, v in src.items() if k != "_mixed_marker_reply"}
    reply = dict(turn.get("reply") or {})
    hidden = turn.get("silent") is True or is_silent(reply.get("text"))
    out["reply"] = {k: strip_markers(v) if isinstance(v, str) else v for k, v in reply.items()}
    if hidden:
        if "silent_raw" in out["reply"]:
            out["reply"]["text"] = out["reply"].pop("silent_raw")
        out["silent"] = True
        pre = "\n\n".join(v for v in (out["reply"].get("pre", ""), out["reply"].get("text", "")) if v)
        from .history import PART_MAX, _cut_units
        out["reply"]["pre"] = pre[:_cut_units(pre, PART_MAX)]
        out["reply"]["text"] = ""
        out.pop("media", None)
        out.pop("media_skip", None)
    return out


# Replies/history are display copies. Approval/secret/config frames remain byte-exact:
# they contain payloads the owner signs or retrieves, not Agent reply prose.
DISPLAY_MESSAGES = frozenset(("msg", "hist_turn", "hist_page", "hist_found"))
OPAQUE_FIELDS = frozenset(("goal_add", "owner_grant", "sig", "signature", "value"))


def _display(obj):
    if isinstance(obj, str):
        return strip_markers(obj)
    if isinstance(obj, list):
        return [_display(v) for v in obj]
    if not isinstance(obj, dict):
        return obj
    if isinstance(obj.get("reply"), dict):
        obj = public_turn(obj)
    return {k: v if k in OPAQUE_FIELDS else _display(v) for k, v in obj.items()}


def public_message(obj):
    """Last-mile reply/history guard; never rewrite secret or approval contracts."""
    if not isinstance(obj, dict) or obj.get("t") not in DISPLAY_MESSAGES:
        return obj
    out = _display(obj)
    # #551b: deployed readers predate `silent` and recognize only this exact
    # sentinel. Put it back after prose cleanup; it is wire state, never raw prose.
    def legacy_state(value):
        if isinstance(value, list):
            return [legacy_state(v) for v in value]
        if not isinstance(value, dict):
            return value
        value = {k: v if k in OPAQUE_FIELDS else legacy_state(v) for k, v in value.items()}
        if value.get("silent") is True and isinstance(value.get("reply"), dict):
            value["reply"]["text"] = LEGACY_MARKER
        return value
    return legacy_state(out)
