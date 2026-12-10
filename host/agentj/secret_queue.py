"""R-0084: a verified owner phone turn's secret request, refused only for background overlap, waits for the overlap to
end and then goes through the original card entry (`Elevator.native_secret_request`). A ticket is never an approval:
it lives only in this serve's memory, holds no secret value and ends with its turn, session, pairing, stop,
withdrawal or TTL.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from pathlib import Path

from . import approval_material, card_turn, privacy

TTL, MAX, POLL = 900, 4, 2.0        # MAX = elevate.MAX_OPEN: every released ticket can open its card
KEYS = ("name", "names", "purpose", "dest", "cwd", "verify_url", "verify_header", "replace")


def _anchor(agent):
    from .core.process_evidence import row
    session = getattr(agent, "session", None)
    pid = session.get("pid") if isinstance(session, dict) else getattr(getattr(agent, "proc", None), "pid", None)
    r = row(pid) if type(pid) is int else None
    return (pid, str(r[2]), r[1]) if r else None


def _pairing(host, send):
    if hasattr(send, "phone_binding"):
        b = send.phone_binding
        return [b.device, b.epoch, b.revision] if b is not None and b.still_paired(host) else None
    rec = host.st.devices().get(getattr(send, "device", None))
    return [send.device, getattr(host, "_pairing_epoch", 0), rec.get("pair_revision")] if rec else None


class Queue:
    def __init__(self, elevator):
        self.el, self.host = elevator, elevator.host
        self.tickets: dict[str, dict] = {}
        self.task = None

    async def offer(self, req, peer, refused):
        host = self.host
        proof = await asyncio.to_thread(approval_material.queued_secret_chat, host, peer)
        if proof is None:
            return {**refused, "queue": "not_queued", "queue_reason": "owner_turn_unverified"}
        agent, origin = proof
        send = agent.cur_send
        raw = getattr(send, "approval_origin", None)
        bound = (send is not None and isinstance(raw, dict) and origin.get("message_id") == send.turn == raw.get("message_id")
                 and host.__dict__.get("_approval_origins", {}).get(send.turn) == raw
                 and origin.get("task_record") == raw.get("task_record"))
        body = {"t": "secret", **{k: req[k] for k in KEYS if k in req}}
        strings = [v for v in body.values() if isinstance(v, str)] + list(body.get("names") or ())
        anchor, pairing = _anchor(agent), _pairing(host, send) if send is not None else None
        why = ("parameters_not_storable" if any(privacy.owner_text(v) != v for v in strings) else
               "binding_unavailable" if anchor is None or pairing is None or not bound else None)
        key = hashlib.sha256(json.dumps([origin.get("task_record"), getattr(send, "turn", None), body],
                                        sort_keys=True).encode()).hexdigest()
        if why is None and (same := next((t for t in self.tickets.values() if t["key"] == key), None)):
            return self._receipt(refused, same, duplicate=True)
        if why is None and len(self.tickets) >= MAX:
            why = "queue_full"
        if why:
            return {**refused, "queue": "not_queued", "queue_reason": why}
        host._task_id()                           # pin the task epoch, as card_turn.capture does
        now, tid = time.time(), secrets.token_hex(16)
        record = {"id": tid, "request": body, "session": str(host.hist.epoch), "agent_generation": list(anchor[:2]),
                  "turn": send.turn, "task_record": origin.get("task_record"), "task_epoch": host.__dict__.get("task_epoch"),
                  "pairing": pairing, "created": int(now), "expires": int(now) + TTL}
        t = self.tickets[tid] = {"key": key, "record": record, "agent": agent, "send": send, "origin": origin,
                                 "raw": raw, "born": anchor[2], "revoked": card_turn.revocations(host),
                                 "deadline": time.monotonic() + TTL}
        host.st.log("secret_queue_added", id=tid, turn=send.turn)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._watch(), context=contextvars.Context())   # no request scope
        return self._receipt(refused, t)

    @staticmethod
    def _receipt(refused, t, duplicate=False):
        return {**refused, "queue": "queued", "ticket": t["record"]["id"], "retry_after": "background_tasks_end_in_this_turn",
                "expires_in": max(0, int(t["deadline"] - time.monotonic())), **({"duplicate": True} if duplicate else {})}

    def invalid(self, t, released=False):
        """Why the ticket no longer belongs to its owner turn, or None. Every fact is re-read from the live Host."""
        h, r, agent, send = self.host, t["record"], t["agent"], t["send"]
        if not released and time.monotonic() >= t["deadline"]:
            return "expired"
        if h.stopped() or h.stopping.is_set():
            return "stopped"
        if card_turn.revocations(h) != t["revoked"]:
            return "withdrawn"
        if _pairing(h, send) != r["pairing"]:
            return "unpaired"
        if (h.agent is not agent or str(h.hist.epoch) != r["session"] or h.__dict__.get("task_epoch") != r["task_epoch"]
                or list((_anchor(agent) or ())[:2]) != r["agent_generation"]):
            return "session_changed"
        if (agent.cur_send is not send or send.turn != h.cur_turn or send.state in ("cancelled", "failed")
                or getattr(send, "approval_origin", None) is not t["raw"]
                or h.__dict__.get("_approval_origins", {}).get(send.turn) != t["raw"]):
            return "turn_ended"
        return None if approval_material._secret_turn(agent, send) else "source_changed"

    def _why(self, t, released=False):
        try:
            return self.invalid(t, released)
        except Exception:  # noqa: BLE001 — unreadable host state never releases a ticket
            return "unreadable"

    def _occupied(self, t):
        try:
            return approval_material.lineage_blocked(self.host, t["agent"], t["born"])
        except Exception:  # noqa: BLE001 — cannot read the overlap: still occupied until the ticket expires
            return True

    async def _watch(self):
        while self.tickets:
            await asyncio.sleep(POLL)
            for tid, t in list(self.tickets.items()):
                why = self._why(t)
                if why is None and await asyncio.to_thread(self._occupied, t):
                    continue
                why = why or self._why(t) or "released"
                self.tickets.pop(tid, None)
                self.host.st.log("secret_queue_done", id=tid, reason=why)
                if why == "released":
                    published = asyncio.get_running_loop().create_future()
                    task = asyncio.create_task(self.el.native_secret_request(
                        t["record"]["request"], t["agent"], t["origin"], lambda t=t: self._why(t, True) is None,
                        published, proven=False))
                    self.el.bg.add(task)
                    task.add_done_callback(self.el.bg.discard)

    def close(self):
        if self.task is not None:
            self.task.cancel()


def _task_file(agent, task):
    """Claude Code's own output file for `task` in this shared session: <TMPDIR>/claude-<uid>/<cwd slug>/<sessionId>/
    tasks/<id>.output, from the harness process's own environment and cwd (Linux /proc). None when unknown."""
    session = getattr(agent, "session", None)
    if not sys.platform.startswith("linux") or not isinstance(session, dict):
        return None
    pid, sid = session.get("pid"), session.get("sessionId")
    if type(pid) is not int or not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid):
        return None
    env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    base = next((x.split(b"=", 1)[1] for key in (b"CLAUDE_CODE_TMPDIR=", b"TMPDIR=") for x in env
                 if x.startswith(key) and len(x) > len(key)), b"/tmp")      # first match, as getenv
    base = os.fsdecode(base)
    slug = re.sub(r"[^A-Za-z0-9]", "-", os.readlink(f"/proc/{pid}/cwd"))
    return Path(base) / f"claude-{os.getuid()}" / slug / sid / "tasks" / f"{task}.output"


def bind_refusal(host, peer, code):
    """The refused caller's output is written into the very file (st_dev, st_ino) Claude Code keeps for one live
    background task of this shared session, and the caller descends from that harness generation: that task's
    completion notice names the host refusal. Any doubt (macOS, unknown layout, look-alike path) records nothing."""
    from .busy import _TASK_OUT
    from .core import process_evidence
    agent = getattr(host, "agent", None)
    session = getattr(agent, "session", None)
    anchor, mem = _anchor(agent), getattr(getattr(host, "busy", None), "mem", None)
    if (type(peer) is not int or anchor is None or not isinstance(mem, dict) or not sys.platform.startswith("linux")
            or not isinstance(session, dict)
            or not process_evidence.start_matches(session.get("procStart"), process_evidence.row(anchor[0]))):
        return None
    for fd in (1, 2):
        try:
            path = os.readlink(f"/proc/{peer}/fd/{fd}")
            m = _TASK_OUT.fullmatch(path[path.rfind("/tasks/"):])
            if not m or not any(":tu:" not in k and k.rsplit(":", 1)[-1] == m.group(1) for k in list(mem)):
                continue
            mine, real = os.stat(f"/proc/{peer}/fd/{fd}"), os.stat(_task_file(agent, m.group(1)), follow_symlinks=False)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if stat.S_ISREG(real.st_mode) and (mine.st_dev, mine.st_ino) == (real.st_dev, real.st_ino):
            break
    else:
        return None
    snap = process_evidence.snapshot(anchor[0])
    if not snap or not process_evidence.descendant(peer, anchor[0], snap[0]):
        return None
    refusals = host.__dict__.setdefault("_secret_refusals", {})
    refusals[m.group(1)] = code
    while len(refusals) > 32:
        refusals.pop(next(iter(refusals)))
    return m.group(1)
