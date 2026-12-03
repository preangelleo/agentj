"""Local, metadata-only observations of an approval card, never approval authority."""
from collections import Counter, deque
import errno
import json
import os
import re
import stat

from . import approvals, wire

_CARD = re.compile(r"[A-Za-z0-9_-]{1,32}")
_DEVICE = re.compile(r"[A-Za-z0-9_-]{8,16}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ACTIONS = frozenset(("allow", "allow_batch", "deny", "question", "reopen", "renew", "dismiss", "verify_failed"))
_RECEIPTS = frozenset(("accepted", "replayed", "closed", "expired", "refused"))
_FINALS = frozenset(("allow", "allow_batch", "deny", "questioned", "unanswered", "offline", "timeout",
                     "no_device", "serve_stop", "agent_gone", "estop", "authority_changed", "gone",
                     "done", "denied", "declined", "failed", "stopped", "saved", "picked", "refused", "unknown",
                     "dismissed", "verification_failed", "bad_password", "locked"))
_LINE_LIMIT = 65536


def card_id(value):
    return isinstance(value, str) and _CARD.fullmatch(value) is not None


def _short(device):
    return device[:8] if isinstance(device, str) and _DEVICE.fullmatch(device) else None


def receipt(st, rid, device, action, version, result, *, revision=None):
    """Only call after the matching action has passed its existing signature check."""
    try:
        short = _short(device)
        if short and card_id(rid) and action in _ACTIONS and version in (1, 2) and result in _RECEIPTS:
            st.log("approval_trace", id=rid, action=action, device=short, version=version, result=result,
                   **({"signed_revision": revision} if _revision(revision) else {}))
    except Exception:  # The diagnostics must never interrupt the decision or its existing audit.
        pass


def observe_answer(host, ask, session, obj, result):
    """Check a controller-refused answer against a known card ID for observation only."""
    try:
        from . import list_approval
        if not list_approval.state_live(host, ask):
            return
        version = obj.get("approval_v")
        revision = None
        ok, batch, signature = obj.get("ok"), obj.get("batch", False), obj.get("sig")
        if type(ok) is not bool or type(batch) is not bool or not isinstance(signature, str) or len(signature) > 100:
            return
        if version is None:
            shown = getattr(ask, "legacy_digest", ask.digest)
        elif type(version) is int and version == 2:
            shown = obj.get("envelope_sha256")
            if not isinstance(shown, str) or not _DIGEST.fullmatch(shown):
                return
            current = getattr(ask, "review_revision", None)
            if shown == getattr(ask, "envelope_digest", None) and current == obj.get("revision"):
                revision = current
        else:
            return
        picks = obj.get("allow_add")
        if picks is not None and (not isinstance(picks, list) or len(picks) > 64
                                  or any(not isinstance(p, str) or len(p) > 320 for p in picks)):
            return
        if batch and not ok:
            return
        action = "allow_batch" if batch else "allow" if ok else "deny"
        key = host.st.sign_key(session.device)
        scope = ask.scope_text if batch else None
        if key and approvals.verify(key, wire.unb64u(signature), host.channel, session.device, ask.rid,
                                    action, shown, scope, picks, task_scope=ask.task_scope, approval_v=version):
            receipt(host.st, ask.rid, session.device, action, version or 1, result, revision=revision)
    except Exception:  # Even a failed lookup or malformed late answer has no effect on the controller.
        pass


def _records(path, rid):
    """Stream one local log and project only the requested id."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ELOOP):
            return
        raise
    with os.fdopen(fd, "rb") as file:
        mode = os.fstat(file.fileno()).st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            return
        while line := file.readline(_LINE_LIMIT + 1):
            if len(line) > _LINE_LIMIT:
                while line and not line.endswith(b"\n"):
                    line = file.readline(_LINE_LIMIT + 1)
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if (isinstance(record, dict) and record.get("id") == rid and type(record.get("ts")) is int
                    and 0 <= record["ts"] <= 253402300799):
                yield record


def _revision(value):
    return type(value) is int and 1 <= value <= 2**31 - 1


def _action(record, action, version, result):
    device = _short(record.get("device"))
    if (device and isinstance(action, str) and action in _ACTIONS and type(version) is int and version in (1, 2)
            and isinstance(result, str) and result in _RECEIPTS):
        revision = record.get("signed_revision")
        return {"at": record["ts"], "action": action, "device": device, "version": version, "receipt": result,
                **({"revision": revision} if version == 2 and _revision(revision) else {})}
    return None


def _final(record, value):
    return {"at": record["ts"], "final": value} if isinstance(value, str) and value in _FINALS else None


def _approval_final(record):
    reason = record.get("reason")
    return _final(record, record.get("decision") if reason == "device" else reason)


def _acceptance_key(row):
    return row["action"], row["device"], row["version"]


def lookup(st, rid):
    """Join existing Host lifecycle and signed-decision logs. The result contains no signature material."""
    timeline = deque(maxlen=128)
    has_receipts = False
    seen_card = False
    for path in (st.log_path.with_name(st.log_path.name + ".1"), st.log_path):
        for record in _records(path, rid):
            event = record.get("ev")
            row = None
            if event == "ask":
                seen_card = True
            elif event == "approval_trace":
                row = _action(record, record.get("action"), record.get("version"), record.get("result"))
                has_receipts |= row is not None
            elif event == "approval_review":
                # Before the dedicated receipts, this line was emitted only after a verified successful intent.
                row = _action(record, record.get("op"), 2, "accepted")
                if row:
                    row["_legacy_review"] = True
            elif event == "ask_done" and seen_card:
                row = _approval_final(record)
            elif event == "ask_parked":
                reason = record.get("reason")
                if isinstance(reason, str):
                    row = _final(record, {"question": "questioned", "no_remote": "offline", "unanswered": "unanswered"}.get(reason))
            elif event in ("elev_done", "sout_done"):
                row = _final(record, record.get("result"))
            if row:
                timeline.append(row)
    accepted = Counter()
    review_copies = Counter()
    projected = deque(maxlen=timeline.maxlen)
    for row in timeline:
        if row.get("receipt") == "accepted":
            key = _acceptance_key(row)
            if row.pop("_legacy_review", False):
                # The receipt precedes its older-format review line. Match one copy at a time.
                if review_copies[key]:
                    review_copies[key] -= 1
                    continue
            else:
                accepted[key] += 1
                review_copies[key] += 1
        projected.append(row)
    timeline = projected
    for record in _records(st.approvals_path, rid):
        if record.get("kind") is not None:
            continue
        if record.get("reason") == "device":
            try:
                valid = approvals.check_record(st, record) in ("ok", "ok_removed")
            except (TypeError, ValueError):
                valid = False
            if not valid:
                continue
            row = _action(record, record.get("decision"), record.get("approval_v", 1), "accepted")
            if row:
                key = _acceptance_key(row)
                if accepted[key]:
                    accepted[key] -= 1
                else:
                    timeline.append(row)
        elif not (seen_card or has_receipts):
            continue
        row = _approval_final(record)
        if row and row not in timeline:
            timeline.append(row)
    return sorted(timeline, key=lambda row: row["at"])
