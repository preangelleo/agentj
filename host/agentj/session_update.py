"""ADR-0313-update-in-session: an Agent's in-session apply runs as the /update job; one result message back."""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time

MARKER = "session-update.json"
STALE = 2700
WAIT_AGENT = 120
_VER, _ID = re.compile(r"\d+(\.\d+){2}(\+local\d+)?"), re.compile(r"[a-z0-9_.-]{1,48}")


def _fit(value, pattern, other):
    """security U1: only a well-formed version / reason / check id reaches the session (state files are not trusted)."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else other


async def start(host, pid, caller) -> dict:
    from . import phone_update, update, upgrade_friend, __version__
    if update.market_managed():
        return {"ok": False, "why": "market_managed"}
    if caller != "fenced" and upgrade_friend._agent_tree(host, pid) is not True:   # security U2: a caller we cannot see is not ours
        return {"ok": False, "why": "not_hosted"}
    from . import owner_lineage, provenance
    send = getattr(host.agent, "cur_send", None)
    peer = send if provenance.turn_source(host.agent).get("kind") == "same_owner" else None
    if caller == "fenced" and peer is None:         # the owner's own fenced turn keeps its path (update._apply)
        return {"ok": False, "why": "not_hosted"}
    if host.stopped():
        return {"ok": False, "why": "estop"}
    if upgrade_friend.origin(host, pid, caller) is not None or peer is not None and not provenance.same_owner_turn(host.agent):
        return {"ok": False, "why": "friend_request"}
    if peer is not None and peer.owner.upgrade_bound(peer):     # one request, one upgrade
        return {"ok": False, "why": "upgrade_in_progress"}
    if not await asyncio.to_thread(phone_update.reserve, host.st):
        return {"ok": False, "why": "upgrade_in_progress"}
    target = job = None

    async def refuse(why):
        if job:
            await asyncio.to_thread(phone_update.record_outcome, host.st, job, target, "failed")
        await asyncio.to_thread(phone_update.release, host.st)
        return {"ok": False, "why": why}
    if peer is not None:
        found = await asyncio.to_thread(update.check)
        if found.get("status") != "newer":
            return await refuse("version_changed")
        target, job = found["latest"], secrets.token_hex(16)
        if not await peer.owner.start_upgrade(peer, target, job):
            return await refuse("request_changed")
        if host.stopped() or not provenance.same_owner_turn(host.agent) or host.agent.cur_send is not peer:
            return await refuse("estop" if host.stopped() else "request_changed")
    try:
        await asyncio.to_thread(host.st.write_private, host.st.root / MARKER, json.dumps(
            {"at": time.time(), "from": __version__, **({"peer": True} if peer is not None else {}),
             "lineage": owner_lineage.current(host)}).encode())
    except OSError:
        return await refuse("state_unwritable")
    host.upgrade_turn = None
    host.phone_upgrade_task = asyncio.create_task(
        host.phone_upgrade(None, None, target, job, session=True) if job else host.phone_upgrade(None, None, session=True))
    host.st.log("session_update", result="accepted", **({"kind": "same_owner"} if job else {}))
    return {"ok": True, "accepted": True, "from": __version__}


def _claim(st) -> dict | None:
    path = st.root / MARKER
    taken = path.with_name(f"{MARKER}.{os.getpid()}.{secrets.token_hex(4)}")
    try:
        os.rename(path, taken)
    except OSError:
        return None
    try:
        rec = json.loads(taken.read_text())
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}
    finally:
        taken.unlink(missing_ok=True)


def _peek(st) -> dict | None:
    try:
        rec = json.loads((st.root / MARKER).read_text())
        return rec if isinstance(rec, dict) else {}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}


def text(rec: dict, marker: dict, lang: str, receipt: str = "") -> str:
    from . import __version__
    en = lang == "en"
    ok = rec.get("result") == "ok"
    old = _fit(rec.get("from"), _VER, None) or _fit(marker.get("from"), _VER, "?")
    new = _fit(rec.get("to"), _VER, "?")
    counts = rec.get("counts")
    failing = [_fit(c.get("id"), _ID, "?") for c in rec.get("checks") or () if isinstance(c, dict) and c.get("status") == "fail"]
    if isinstance(counts, (list, tuple)) and len(counts) == 3:
        mark = f"(✓{counts[0]} !{counts[1]} ✗{counts[2]})"
        passed = ok and rec.get("reason") != "doctor_failed"
        doctor = (("passed " if en else "通过") if passed else
                  ("failed: " if en else "未通过：") + ", ".join(str(i) for i in failing[:8]) + " ") + mark
    else:
        doctor = "did not run" if en else "没有跑成"
    reason = _fit(rec.get("reason"), _ID, "unknown")
    if en:
        head = ("[Agent J host system message] The `agentj update apply` you ran in this session was carried out by the host "
                "outside the session.")
        lines = [head, f"Result: {'succeeded' if ok else 'failed'} ({reason})",
                 f"Version: {old} → {new} (the host now runs {__version__})", f"Self-check: {doctor}"]
        tail = ("Tell the owner the result in one or two sentences, as it is; a failure is a failure. Do not run the upgrade "
                "again.")
    else:
        head = "【Agent J 主机系统消息】你在本会话运行的 `agentj update apply` 已由主机在会话外执行完。"
        lines = [head, f"结果：{'成功' if ok else '失败'}（{reason}）", f"版本：{old} → {new}（主机现在仍在运行 {__version__}）"
                 if not ok else f"版本：{old} → {new}（主机现在运行 {__version__}）", f"自检：{doctor}"]
        tail = "用一两句把结果如实告诉主人，失败就照实说失败。不要再运行升级命令。"
    if marker.get("peer") is True:
        tail += (" The host sends the result to the device that asked; do not send it again." if en else
                 "主机会把结果发回请求升级的那台设备，不用再发。")
    if receipt:
        lines.append(("Host receipt: " if en else "主机回执：") + receipt)
    return "\n".join(lines + [tail])


async def report(host, rec: dict, *, receipt: str = "", wait_agent: float = 0) -> bool:
    if not isinstance(rec, dict):
        return False
    marker = await asyncio.to_thread(_claim, host.st)
    if marker is None:
        return False
    end = time.monotonic() + wait_agent
    while getattr(host, "agent", None) is None and time.monotonic() < end:
        await asyncio.sleep(.5)
    from . import owner_lineage, privacy, provenance
    from .compose import Send
    lang = "en" if getattr(host, "lang", "zh") == "en" else "zh"
    body = text(rec, marker, lang, receipt)
    if host.agent is None or host.stopped():
        host.st.log("session_update", result="no_agent", reason=str(rec.get("reason"))[:48])
        return False
    page = host.hist_add({"k": "agent", "via": "auto", "name": "agentj update", "text": privacy.owner_text(body)}, "", "open")
    send = Send("session_update", secrets.token_urlsafe(16), page["id"], text=body, by="session_update")
    send.source = provenance.system()
    owner_lineage.stamp(send, marker.get("lineage"))
    host.agent.submit(send)
    host.st.log("session_update", result="reported", reason=str(rec.get("reason"))[:48])
    return True


async def after_start(host, completed, warning, *, receipt: str = "") -> bool:
    if completed:
        return await report(host, completed, receipt=receipt, wait_agent=WAIT_AGENT)
    marker = await asyncio.to_thread(_peek, host.st)
    if marker is None:
        return False
    at = marker.get("at") if isinstance(marker.get("at"), (int, float)) else 0
    if isinstance(warning, dict) and isinstance(warning.get("at"), (int, float)) and warning["at"] >= at:
        from . import service_recovery
        rec = {"result": "failed", "reason": str(warning.get("reason") or warning.get("status") or "recovery_failed"),
               "from": marker.get("from"), "to": warning.get("target")}
        return await report(host, rec, receipt=service_recovery.failure_text(warning), wait_agent=WAIT_AGENT)
    if time.time() - at > STALE:
        rec = {"result": "failed", "reason": "unconfirmed", "from": marker.get("from"), "to": None}
        lang = getattr(host, "lang", "zh")
        note = ("The host never confirmed the upgrade result; check `agentj --version` and `agentj doctor`." if lang == "en"
                else "主机没有确认升级结果（没有确认是否装上）；请运行 `agentj --version` 和 `agentj doctor` 核对。")
        return await report(host, rec, receipt=note, wait_agent=WAIT_AGENT)
    return False
