"""`agentj unlink` of a seat (PROTOCOL §7 "Seat leave"): the local record goes first, and a marker on disk keeps what the account
page still has to be told until it was. cloud.py itself writes no file but cloud.json (F11)."""
from __future__ import annotations

import json
import time

from . import cloud, diskq


def pending(st) -> dict | None:
    """The seat that was unlinked here and that the account page may still show as this host's, as a link."""
    try:
        d = json.loads(cloud.leave_path(st).read_text())
        d = {"api": cloud.check_url(d["api"]), "host_id": d["host_id"], "tenant": {"slug": d["slug"]}, "via": "seat",
             **({"ended": True} if d.get("ended") is True else {})}       # the cloud said so: only the remotes are left to remove
    except (OSError, ValueError, KeyError, TypeError, RecursionError, cloud.CloudError):
        return None
    return d if (isinstance(d["host_id"], str) and cloud._HOST_ID.fullmatch(d["host_id"])
                 and isinstance(d["tenant"]["slug"], str) and cloud._SLUG.fullmatch(d["tenant"]["slug"])) else None


def subject(st) -> dict | None:
    """What `agentj unlink` is about, for the owner's verification: the link, or else the unfinished unlink of an earlier one."""
    return cloud.read_cloud(st) or pending(st)


def _aside(path) -> bool:
    """A folder in the marker's place is nothing of ours: moved aside, not emptied."""
    folder = path.is_dir() and not path.is_symlink()
    if folder:
        path.rename(path.with_name(f"{path.name}.folder-{time.time_ns()}"))
    return folder


def drop(st) -> None:
    """No marker any more (the caller holds the cloud lock)."""
    path = cloud.leave_path(st)
    if not _aside(path):
        path.unlink(missing_ok=True)


def unlink(st, link: dict, marker: bool = True) -> bool:
    """Remove the local record of `link` (False: it is not the current one any more). For a seat, what is left to tell the
    account page is on disk first: killed at any point after this, `agentj unlink` / `agentj login` finish it. OSError: the state folder cannot be written.
    marker=False: the owner chose to go on without telling the account page."""
    with cloud.cloud_lock(st):
        if not cloud.same_link(cloud.read_cloud(st), link):
            return False
        if link["via"] == "seat" and marker:
            _aside(cloud.leave_path(st))
            st.write_private(cloud.leave_path(st), json.dumps({"api": link["api"], "host_id": link["host_id"], "slug": link["tenant"]["slug"]}).encode())
            diskq.sync_dir(cloud.leave_path(st))
        elif not marker:
            drop(st)                             # one of an earlier run would hold the next login
        st.cloud_path.unlink()
        diskq.sync_dir(cloud.leave_path(st))     # gone for good before the cloud hears of it: see `own`
        return True


def finish(st, gone=lambda: None) -> dict | None:
    """Send the pending seat-leave; None = nothing is pending. It names the old binding, so it can never leave a newer one.
    "left" also answers a repeat of this host's own leave; "not_found" = the seat was ended on the account page:
    `gone` then removes the remotes, before the marker goes, so that a crash in between does it again."""
    p = pending(st)
    if p is None:
        return None
    r = {"status": "not_found"} if p.get("ended") else cloud.seat_leave(st, p["api"], host=p["host_id"])
    if r["status"] == "not_found":
        if not p.get("ended"):
            p = _ended(st, p)
        gone()
    if r["status"] in ("left", "not_found"):
        with cloud.cloud_lock(st):
            if pending(st) == p:
                drop(st)
    return r


def _ended(st, p: dict) -> dict:
    """The answer is kept: if the remotes cannot all be removed now, the next run does not depend on the cloud to say it again."""
    with cloud.cloud_lock(st):
        if pending(st) == p:
            try:
                st.write_private(cloud.leave_path(st), json.dumps({"api": p["api"], "host_id": p["host_id"], "slug": p["tenant"]["slug"],
                                                                   "ended": True}).encode())
            except OSError:
                return p                         # a full disk: the marker as it was still stands, and the cloud is asked again
            return {**p, "ended": True}
    return p


def give_up(st, p: dict) -> None:
    """The owner decided, with a fresh verification, not to wait for the account page any longer: `p` is not sent again, and the
    next login is free. The old seat stays bound there until an account admin removes this host."""
    with cloud.cloud_lock(st):
        if pending(st) == p:
            drop(st)
    st.log("seat_leave", result="given_up")


def own(st, link: dict) -> bool | None:
    """The cloud says that `link` is not bound, and the record is still here: was it this host's own unlink? Only when a marker
    names the same binding on the same server (killed or powered off in the middle of `unlink`) can that be, and then the cloud knows: True = its
    own leave, False = the account page, None = no answer now."""
    p = pending(st)
    if p is None or (p["host_id"], p["api"]) != (link["host_id"], cloud.check_url(link["api"])):
        return False
    if p.get("ended"):
        return False
    return {"left": True, "not_found": False}.get(cloud.seat_leave(st, p["api"], host=p["host_id"])["status"])
