"""Relay exact-session Esc route; no permission or text injection."""
import json
import os
import subprocess
import sys

from .owner_tool import run

HERDR_ENV = "AGENTJ_HERDR"
TIMEOUT_S = 4.0

SENT, IDLE, BLOCKED, NO_PANE, UNAVAILABLE = "sent", "idle", "blocked", "no_pane", "unavailable"
# Herdr's agent_status words: a key goes only to a pane it sees as working.
_QUIET = {"idle", "done"}
_BLOCKED = {"blocked"}


def herdr_find(ask=True) -> tuple[str | None, str | None]:
    """(program, None) or (None, missing | refused | unofficial | unchecked); see owner_tool."""
    from . import owner_tool
    from .fence import exe, serving
    override = os.environ.get(HERDR_ENV)
    if override and serving():      # SECURITY-1205: in serve the override passes the same check as sudo; the owner's CLI keeps it
        try:
            return exe("herdr", HERDR_ENV), None
        except OSError:
            return None, "refused"
    return (override, None) if override else owner_tool.find("herdr", ask=ask)


def herdr_bin(ask=True) -> str | None:
    return herdr_find(ask)[0]


def no_herdr() -> str:
    """Why there is no Herdr to use: no_herdr (not installed) · herdr_refused · herdr_unofficial · herdr_unchecked."""
    why = herdr_find()[1]
    return "herdr_" + why if why in ("refused", "unofficial", "unchecked") else "no_herdr"


def no_pane(binary) -> str:
    """Why Herdr shows no pane for the session: its running server is another version, or the window is not in Herdr."""
    try:
        p = run([binary, "agent", "list"], TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return "no_exact_pane"
    for text in (p.stdout, p.stderr) if p.returncode else ():
        try:
            err = json.loads(text)["error"]
            if err["code"] == "protocol_mismatch":
                return "herdr_old_client" if "is older than server" in str(err.get("message")) else "herdr_old_server"
        except (ValueError, KeyError, TypeError):
            continue
    return "no_exact_pane"


def _run(binary: str, *args: str) -> dict | None:
    try:
        p = run([binary, *args], TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    try:
        return json.loads(p.stdout or "null")
    except ValueError:
        return {}


def _pane_from_env(pid) -> str | None:
    if type(pid) is not int or pid <= 0:
        return None
    if sys.platform == "darwin":
        from .term_mac import LIB
        got = LIB.args(pid)  # kernel separates argv and env; never parse ps's combined display
        env = got[1] if got else []
    else:
        try:
            with open(f"/proc/{pid}/environ", "rb") as f:
                env = f.read().decode(errors="replace").split("\0")
        except OSError:
            return None
    panes = [kv.partition("=")[2] for kv in env if kv.startswith("HERDR_PANE_ID=")]
    return panes[0] if len(panes) == 1 and panes[0] else None


def _agents(binary) -> list[dict]:
    out = _run(binary, "agent", "list") or {}
    res = out.get("result") if isinstance(out, dict) else None
    agents = res.get("agents") if isinstance(res, dict) else None
    return agents if isinstance(agents, list) else []


def locate(session: dict, binary: str) -> tuple[str | None, str | None]:
    """(pane_id, herdr agent_status) for `session`, or (None, None)."""
    sid = session.get("sessionId")
    agents = [a for a in _agents(binary) if isinstance(a, dict) and a.get("pane_id")]
    matches = [a for a in agents if sid and isinstance(a.get("agent_session"), dict)
               and a["agent_session"].get("value") == sid]
    if len(matches) > 1:
        return None, None
    pane = _pane_from_env(session.get("pid"))
    if pane:
        rows = [a for a in agents if a["pane_id"] == pane]
        if len(rows) != 1 or (matches and matches[0]["pane_id"] != pane):
            return None, None
        return pane, rows[0].get("agent_status")
    if matches:
        return matches[0]["pane_id"], matches[0].get("agent_status")
    return None, None


def interrupt(session: dict) -> str:
    """Send one Esc to `session`'s pane if (and only if) it is working.

    Returns sent|idle|blocked|no_pane|unavailable.
    """
    binary = herdr_bin()
    if not binary:
        return UNAVAILABLE
    pane, status = locate(session, binary)
    if not pane:
        return NO_PANE
    if status in _BLOCKED:
        return BLOCKED
    if status in _QUIET:
        return IDLE
    if status not in {"working", "busy", "running"}:
        return UNAVAILABLE
    ok = _run(binary, "agent", "send-keys", pane, "esc") is not None
    return SENT if ok else UNAVAILABLE


