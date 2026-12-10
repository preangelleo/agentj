"""vr-cc2341: Claude Code 2.1.341 `claude -p` stops before it continues a session begun on another account or API key
("Nothing was sent: this session can't continue on your current sign-in"); `--allow-account-switch` lets it continue.

Agent J passes the flag only for the switch it made itself between the owner's own registered accounts (#427
`agentj account use`, quota failover): the session was last started under registered Claude account A, the active
registered account is now B, and the installed Claude Code lists the flag (2.1.339 refuses it as an unknown option).
Never globally, never for a login Agent J did not register; interactive (shared) sessions keep Claude Code's own
question (the flag works only with --print). Values here are account ids and session ids, never a credential."""
from __future__ import annotations

import re
import subprocess

FLAG = "--allow-account-switch"
KEY = ".account"                 # agent.json "<kind>.account" = "<account id>_<session id>"
_REC = re.compile(r"([0-9a-f]{8})_([A-Za-z0-9-]{1,100})")
HELP_TIMEOUT = 20


def registered(root) -> tuple[str | None, set]:
    """(the active registered Claude account id or None, every registered id)."""
    from . import accounts
    hd = accounts.load(root)["harness"]["claude"]
    ids = {it["id"] for it in hd["items"]}
    return (hd["active"] if hd["active"] in ids else None), ids


def supported(exe: str | None) -> bool:
    """The installed Claude Code lists FLAG. Probed only when a switch is pending (rare), so never cached: an update or a
    downgrade in place is seen at once."""
    if not exe:
        return False
    from . import fence
    try:
        r = subprocess.run(fence.unfenced([exe, "--help"]), capture_output=True, text=True, timeout=HELP_TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False
    return re.search(re.escape(FLAG) + r"(?![\w-])", (r.stdout or "") + (r.stderr or "")) is not None


def plan(st, kind: str, sid: str | None, exe: str | None) -> tuple[str | None, bool]:
    """→ (the account id to record for this start, whether resuming `sid` gets FLAG). A refused switch keeps the old
    record, so the next start still knows the session began on the other account."""
    now, ids = registered(st.root)
    m = _REC.fullmatch(st.agent_session(kind + KEY) or "")
    if sid and not (m and m[2] == sid):
        return None, False        # security r1 F1: a pinned session Agent J did not start (shared takeover, undo) never
    if not sid or m[1] == now:    # gets a record, so it never gets FLAG; Claude Code's own refusal stands
        return now, False
    if now is not None and m[1] in ids and supported(exe):
        return now, True
    return m[1], False


def record(st, kind: str, sid: str, account: str | None) -> None:
    value = f"{account}_{sid}" if account else ""
    st.set_agent_session(kind + KEY, value if _REC.fullmatch(value) else None)


_REFUSED = re.compile(r"can.t continue on your current sign-in|this session belongs to another account", re.I)   # r1 F2
NOTICE = {"zh": "这段对话是在另一个 Claude 账号（或 API key）上开始的，Claude Code 没有在现在的账号上接着跑，这条消息没有发出去。"
                "要接着这段对话：在 Agent J 的账号列表里切回原来的账号再发；要用现在的账号：发 /clear 开一段新对话。",
          "en": "This conversation began on another Claude account (or API key), so Claude Code did not continue it on the "
                "current sign-in and nothing was sent. To continue it, switch back to that account in Agent J's account list "
                "and resend; to use the current account, send /clear to start a new conversation."}


def refused(text) -> bool:
    """Claude Code 2.1.341's refusal to continue another account's session (its own words, any case)."""
    return isinstance(text, str) and _REFUSED.search(text) is not None
