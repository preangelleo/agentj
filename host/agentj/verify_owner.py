"""`agentj verify-owner "<what>"`: an optional tool. The Agent calls it when it alone judges that a risky step may not
be the owner's own wish; the owner confirms with a fingerprint on a paired web app. Each call tells every bound owner
channel (Web App, WeChat, Telegram, mail). The host never opens this card by itself."""
from __future__ import annotations

import asyncio
import json
import sys
import time

from .text import pick

TOOL = "agentj verify-owner"
MAX_WHAT = 500
GAP = 60.0
EXIT = {"verified": 0, "declined": 3, "not_running": 1, "bad": 2, "busy": 4}


def _notice(lang) -> str:
    """The fixed text every owner channel gets. The Agent's line stays on the fingerprint card only (mail, WeChat
    and Telegram are not end-to-end encrypted)."""
    return pick(lang, "🔐 你的 Agent 请你验明主人身份。请在已配对的 Agent J 网页上看详情并扫指纹确认；不是你发起的就拒绝。",
                "🔐 Your Agent asks you to verify it's you. See the details on a paired Agent J web app and confirm with "
                "your fingerprint; decline if this wasn't you.")


async def _channels(host, text: str) -> list[str]:
    """Tell every bound owner channel; each failure is skipped. Never raises."""
    from . import card_reminder
    told = []
    try:
        if await host.broadcast(text) > 0:
            told.append("webapp")
    except Exception:  # noqa: BLE001
        pass
    for name, send in (("wechat", card_reminder._wechat), ("telegram", card_reminder._telegram)):
        try:
            if await send(host, "", text, lambda: not host.stopped()) == card_reminder.ACCEPTED:
                told.append(name)
        except Exception:  # noqa: BLE001
            pass
    mail = getattr(host, "mail", None)
    try:
        if mail is not None:
            res = await asyncio.wait_for(mail.send_notes([], "Agent J", text, to_owner=True, quiet=True), 60)
            if res.get("ok"):
                told.append("mail")
    except Exception:  # noqa: BLE001
        pass
    return told


def _shown(what: str) -> str | None:
    """The line as the card shows it; a credential-shaped line is refused (the card projection masks known values)."""
    from . import peer_guard
    return None if peer_guard.credential_shape(what) else what


def _proved(host, answer: dict) -> bool:
    """Only a fingerprint on a paired device counts; Full access and taps never answer this card."""
    proof = answer.get("grant_info") or {}
    device = proof.get("device")
    key = host.st.sign_key(device) if isinstance(device, str) else None
    return answer.get("behavior") == "allow" and proof.get("uv") is True and key is not None and key == proof.get("sign_pub")


async def run(host, req: dict) -> dict:
    what = _shown(" ".join(str(req.get("what") or "").split())[:MAX_WHAT])
    if not what:
        return {"ok": False, "result": "bad"}
    if host.stopped() or not host._approvers():
        return {"ok": False, "result": "declined", "told": []}      # nobody can confirm: tell no channel
    now = time.monotonic()
    if getattr(host, "_verify_owner_live", False) or now - getattr(host, "_verify_owner_at", -GAP) < GAP:
        return {"ok": False, "result": "busy"}       # one at a time, at most one per minute: no flooding
    host._verify_owner_live, host._verify_owner_at = True, now
    try:
        told = await _channels(host, _notice(getattr(host, "lang", None)))
        host.st.log("verify_owner", told=",".join(told) or "-")
        answer = await host.ask(TOOL, {"what": what}, batch=False, grant_info=True)
    finally:
        host._verify_owner_live = False
    return {"ok": True, "result": "verified" if _proved(host, answer) else "declined", "told": told}


def cmd(a) -> None:
    from .names import ServeBusy, ctl_call
    from .state import State
    try:
        res = ctl_call(State(), {"cmd": "verify_owner", "what": a.what}, timeout=a.wait_s + 30, max_bytes=64 * 1024)
    except ServeBusy:
        res = None
    res = res or {"ok": False, "result": "not_running"}
    print(json.dumps(res, ensure_ascii=False))
    sys.exit(EXIT.get(res.get("result"), 3))


def add_parser(sub) -> None:
    p = sub.add_parser("verify-owner", help="可选：请主人在已配对网页扫指纹验明身份（每次都通知所有已绑定的主人通道；谨慎使用）"
                                            " / optional: ask the owner to verify with a fingerprint on a paired web app "
                                            "(every bound owner channel is told; use sparingly)")
    p.add_argument("what", help="要做的事，一句话 / what you are about to do, one line")
    p.add_argument("--wait-s", type=float, default=600, help="最多等几秒 / seconds to wait")
    p.set_defaults(fn=cmd)
