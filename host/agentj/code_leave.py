"""`agentj unlink` of a host that was added with the 8-character code (vr-cloud-small-tail-1223, PROTOCOL §7 "Seat leave").

The owner's verification and the local removal are cli.cmd_unlink's, unchanged. Here is only the notice to the account page:

- what has to be told is on disk (`code_leave_pending.json`, 0600: api, host id, account slug) before cloud.json goes, so an
  offline host, a crash or a restart loses nothing;
- a notice names the binding that ended. A late one can never take out a newer binding, and one whose binding is still the
  current one here (killed between the two steps) is not sent;
- one sender at a time (`code_leave.lock`, across serve and the CLI), which reads the list again under the lock: an answered
  notice is gone from the list and is never sent twice;
- it is dropped only on the account page's own answer: 200 `left`, or 404 with the body `not_found` (it has no such binding). No
  network, 5xx, 429 or a refusal by an older server keeps it, and serve tries again.
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import time

from . import cloud, diskq
from .poll_backoff import Backoff

EVERY, CAP = 60, 3600      # serve looks at the list every minute; between failed tries it waits 1 minute → 1 hour


def _path(st):
    return st.root / "code_leave_pending.json"


def pending(st) -> list[dict]:
    try:
        rows = json.loads(_path(st).read_bytes())
    except (OSError, ValueError, RecursionError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        with contextlib.suppress(KeyError, TypeError, cloud.CloudError):
            row = {"api": cloud.check_url(r["api"]), "host_id": r["host_id"], "slug": r["slug"]}
            if (isinstance(row["host_id"], str) and cloud._HOST_ID.fullmatch(row["host_id"])
                    and isinstance(row["slug"], str) and cloud._SLUG.fullmatch(row["slug"]) and row not in out):
                out.append(row)
    return out


def _save(st, rows: list[dict]) -> None:
    """The caller holds the cloud lock."""
    if rows:
        st.write_private(_path(st), json.dumps(rows).encode())
        diskq._sync(_path(st))               # the folder entry too: on disk before cloud.json goes
    else:
        _path(st).unlink(missing_ok=True)


def row_of(link: dict) -> dict:
    return {"api": link["api"], "host_id": link["host_id"], "slug": link["tenant"]["slug"]}


def _log(st, **kw) -> None:
    """A log line that cannot be written (the disk is full) must not stop an unlink or a notice."""
    with contextlib.suppress(OSError):
        st.log("code_leave", **kw)


def _same(a: dict | None, b: dict | None) -> bool:
    """One binding, whatever its report counter says."""
    return bool(a and b) and all(a.get(k) == b.get(k) for k in ("api", "host_id", "linked_at", "via"))


def unlink(st, link: dict) -> str | None:
    """Queue the notice, remove cloud.json, try to deliver at once. → None: there was no link any more | "changed": another
    binding than the `link` the owner said yes to is there now, nothing was done | "left" | "not_found" | "queued": serve goes
    on trying | "failed": it could be neither delivered nor written down. Nothing else here keeps the owner's unlink from
    happening."""
    row, queued = row_of(link), True
    with cloud.cloud_lock(st):
        if not st.cloud_path.exists():
            return None
        if not _same(cloud.read_cloud(st), link):
            return "changed"
        rows = pending(st)
        if row not in rows:
            try:
                _save(st, [*rows, row])
                if row not in pending(st):
                    raise OSError("short write")
            except OSError as e:
                queued = False
                _log(st, result="not_queued", exception_type=type(e).__name__)
        st.cloud_path.unlink()
    try:
        if not queued:
            res = tell(st, row)
            return res if res in DONE else "failed"
        res = flush(st).get(row["host_id"])
        if res is None and row not in pending(st):
            res = "left"                     # serve was faster
        return res if res in DONE else "queued"
    except Exception as e:  # noqa: BLE001 — the local unlink is done; the notice is only late
        _log(st, result="error", exception_type=type(e).__name__)
        return "queued" if queued else "failed"


def _current(st, row: dict) -> bool:
    """By the id alone: whatever address the row names, a signed "I have left" for the binding in use can be passed on."""
    link = cloud.read_cloud(st)
    return bool(link) and link["host_id"] == row["host_id"]


def tell(st, row: dict) -> str:
    """One signed notice. → "left" | "not_found" (both: done) | "rate_limited" | "http_…" | a transport error kind."""
    inner = {"v": 1, "t": "seat_leave", "channel": cloud.channel_of(st), "ts": int(time.time()), "code_host": row["host_id"]}
    try:
        status, obj = cloud.post_json(row["api"] + "/v1/host/seat-leave", cloud.envelope(cloud.CTX_SEAT_LEAVE, inner, st.signing_key()))
    except cloud.CloudError as e:
        res = e.kind
    else:
        res = ("left" if status == 200 and obj.get("status") == "left"
               else "not_found" if status == 404 and cloud.parse_error(obj) == "not_found"
               else "rate_limited" if status == 429 else cloud.status_class(status))
    _log(st, result=res)
    return res


DONE = ("left", "not_found")


def flush(st) -> dict:
    """Send what is waiting. → {host id: result} of this run; one that another process has just delivered is not in it."""
    out: dict = {}
    if not pending(st):
        return out
    fd = os.open(st.root / "code_leave.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        for row in pending(st):
            if _current(st, row):
                continue
            out[row["host_id"]] = res = tell(st, row)
            if res in DONE:
                with cloud.cloud_lock(st):
                    _save(st, [r for r in pending(st) if r != row])
    finally:
        os.close(fd)
    return out


def waiting(st) -> bool:
    """Something is to be sent now (a binding that is still the current one is not)."""
    return any(not _current(st, r) for r in pending(st))


async def loop(host) -> None:
    """serve: deliver what an offline `agentj unlink` left, also after a restart."""
    from .reporter import in_daemon_thread
    back = Backoff(base=EVERY, cap=CAP)
    while not host.stopping.is_set():
        wait = EVERY
        try:
            if waiting(host.st):
                res = await in_daemon_thread(flush, host.st)
                if any(r not in DONE for r in res.values()):
                    wait = max(EVERY, back.failed())
                else:
                    back.reset()
        except Exception as e:  # noqa: BLE001 — a notice must never stop serve
            _log(host.st, result="error", exception_type=type(e).__name__)
            wait = max(EVERY, back.failed())
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(host.stopping.wait(), wait)
