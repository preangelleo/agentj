"""A4 (P139): who may change safety state through serve's control socket (control.sock, 0600, same uid).

The socket's file mode stops other users, not the Agent: in shared mode the owner's Claude/Codex session runs as the owner,
and an owned Agent's children are serve's own descendants. So the commands that change safety state — `resume` (lift the
emergency stop), `config_apply` (isolation, approvals …), `send` (speak as the host on every phone) and `revoke` (cut the
owner's phone off) — need a one-time claim, asked for on the same connection (like perm.sock's token, serve.on_perm):

- `{"cmd":"claim"}` → a token for this connection's peer process, single use, CLAIM_TTL s. It is refused when the peer
  (SO_PEERCRED / LOCAL_PEERPID) descends from a process serve runs or serves (owned Agent, scheduled task, the shared
  session), carries an Agent harness marker in its environment (Linux /proc, macOS KERN_PROCARGS2), has an environment
  that cannot be read (0.31.1; not on a host that was never paired), cannot be identified at all, or is `detached()`.
- `resume` additionally needs the remote pairing password, verified here by serve (the CLI checks it too), or — without one — a
  terminal on the caller's stdin.
- `passphrase_consent` / `passphrase_replace` (#118, pass_reset.py) also need a terminal on the caller's stdin, a paired
  remote's signed allow, and the one-use ticket that allow gave this same peer process.
- `config_apply` without a claim (an Agent running `agentj config set`, e.g. the agentj-config skill) still applies ordinary
  keys; a change to a SECURITY key becomes a signed approval card on the phone and is applied only after the owner allows it.

Same-uid code can always reach the owner's own terminal by other means; this closes the direct, silent path.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
import re
import subprocess
import sys

SENSITIVE = frozenset({"files_prepare", "wechat_terminal", "resume", "config_apply", "send", "revoke", "history_clear", "mail_cfg",
                       "notify",
                       "passphrase_consent", "passphrase_replace",    # #118: owner's terminal + a paired remote (pass_reset)
                       "terminal_cfg",
                       "pk_peer_host",
                       "agent_scope", "hold"})
CLAIM_TTL = 30
AGENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED",
             "OPENCODE", "AGENTJ_PERM_TOKEN", "AGENTJ_PERM_SOCK", "AGENTJ_FENCED")
SECURITY_PREFIXES = ("agent.allow_docker", "agent.approvals", "agent.high_risk_warnings", "agent.isolation",
                     "agent.session_mode", "agent.working_root", "agent.private_instructions_file",
                     "agent.default_agent", "approval.", "human.",
                     "jev.", "security.", "telegram.", "channels.", "updates.", "proxy.", "notify.")


SCOPE = {"isolation": ("agent.isolation", False), "docker": ("agent.allow_docker", True)}   # 0372 `agent_scope` words


def scope_word(req) -> str | None:
    w = req.get("widen")
    w = w[0] if isinstance(w, list) and len(w) == 1 else None
    return w if isinstance(w, str) and w in SCOPE else None


def ancestors(pid: int) -> list:
    from .shared_hook import ancestors as walk
    return walk(pid)


def _environ(pid: int) -> set | None:
    """The names in `pid`'s environment; None = not readable (0.31.1: never read as "no marker"). Linux /proc; macOS
    KERN_PROCARGS2 (term_mac — the kernel gives it for this user's processes only)."""
    if sys.platform == "darwin":
        try:
            from .term_mac import LIB
            got = LIB.args(pid)
        except Exception:  # noqa: BLE001 — unreadable
            return None
        return {e.split("=", 1)[0] for e in got[1] if "=" in e} if got else None
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            raw = f.read()
    except (OSError, TypeError, ValueError):
        return None
    return {kv.split(b"=", 1)[0].decode("ascii", "replace") for kv in raw.split(b"\0") if b"=" in kv}


def from_web_terminal(pid) -> bool:
    """w2-sec N-3: `pid` was started from a web terminal, also after leaving its process tree (setsid, script, nohup, a new tmux
    server, double fork): it carries the session's AGENTJ_TERM_TOKEN in its environment, or (Linux, where serve may make
    one) it lives in a web-terminal cgroup — which `env -i` does not leave. A process that drops the token AND moves itself
    out of the cgroup (or that a pre-existing tmux server / systemd-run / at starts) is not recognised: same-uid code can
    reach the owner's terminal by other means (module docstring)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    from .term_askpass import TOKEN_ENV
    from .term_pty import in_web_cgroup
    return TOKEN_ENV in (_environ(pid) or ()) or in_web_cgroup(pid)


def refusal(pid, serve_pid: int, agent_pids, never_paired: bool = False) -> str | None:
    """None = the peer may claim; else a short reason (logged, never shown with details). 0.31.1: an environment that
    cannot be read counts as an Agent's ("unreadable"), except on a host that was never paired (`never_paired`, serve's
    claim: no phone could approve the card, so the owner would be locked out)."""
    if not isinstance(pid, int) or pid <= 0:
        return "unverifiable"
    chain = ancestors(pid)
    if not chain:
        return "unverifiable"
    from . import shared_pty
    from .state import state_dir
    if shared_pty.helper_pid(state_dir()) in chain:
        return "agent"   # A detached managed Claude remains an Agent before the new serve binds it.
    if sys.platform.startswith("linux"):
        with contextlib.suppress(OSError):
            if "/agentj-shared-" in Path(f"/proc/{pid}/cgroup").read_text():
                return "agent"
    if pid != serve_pid and serve_pid in chain[1:]:
        return "agent"                       # a child of serve: owned Agent, scheduled task, bot, peer session
    if set(chain) & {p for p in agent_pids if isinstance(p, int) and p > 1}:
        return "agent"                       # inside the served (shared) session's process tree
    env = _environ(pid) if pid != serve_pid else set()
    if env is None and not never_paired:
        return "unreadable"
    if env and env & set(AGENT_ENV):
        return "agent"                       # run from an Agent harness (another Claude/Codex/OpenCode session)
    if pid != serve_pid and from_web_terminal(pid):
        return "terminal"                    # w2-sec N-3: started from a web terminal, then left serve's tree
    return None


TRANSIENT = re.compile(r"run-[0-9a-z]+(?:-[0-9a-z]+)*\.service|(?:atd|crond?|cronie|anacron)\.service")


def _cgroup(pid):
    from .term_pty import _cg_path
    return _cg_path(pid) if sys.platform.startswith("linux") else None


def _sid(pid):
    try:
        return os.getsid(pid)
    except (OSError, TypeError, ValueError):
        return None


def _ppid(pid):
    from .shared_hook import _ppid as ppid
    return ppid(pid)


def _comm(pid) -> str:
    with contextlib.suppress(OSError, TypeError):
        return Path(f"/proc/{int(pid)}/comm").read_text().strip()
    return ""


def detached(pid, serve_pid=None) -> str | None:
    """R2-A: None = may be the owner's terminal. Else: in serve's unit / an agentj-work scope; in a systemd-run, at or cron
    unit; no HOME (`env -i`); or its session leader's parent is the service manager. Unknown facts = None."""
    me = os.getpid() if serve_pid is None else serve_pid
    if type(pid) is not int or pid <= 1:
        return "unverifiable"
    if pid == me:
        return None
    cg, own = _cgroup(pid), _cgroup(me)
    if cg and own:
        with contextlib.suppress(Exception):
            from . import service
            if own.endswith("/" + service.name() + ".service") and (cg + "/").startswith(own + "/"):
                return "agent"
        if cg != own and any(p.startswith("agentj-work-") for p in cg.split("/")):
            return "agent"
        if cg != own and any(TRANSIENT.fullmatch(p) for p in cg.split("/")):
            return "detached"
    env = _environ(pid)
    if env is not None and "HOME" not in env:
        return "detached"
    sid = _sid(pid)
    if sid is None or sid == _sid(me) or sid not in ancestors(pid):
        return None                          # serve's own session, or the leader is gone: not judged here
    up = _ppid(sid)
    if up is not None and (up <= 1 or (sys.platform.startswith("linux") and _comm(up) == "systemd")):
        return "detached"
    return None


def ctty(pid) -> int | None:
    """w2-sec M-1: the controlling terminal's device number (Linux /proc/<pid>/stat field 7, tty_nr); 0 = none, None = unreadable."""
    try:
        with open(f"/proc/{int(pid)}/stat", "rb") as f:
            s = f.read().decode("utf-8", "replace")
        nr = int(s[s.rindex(")") + 2:].split()[4])
    except (OSError, ValueError, IndexError, TypeError):
        return None
    return os.makedev((nr >> 8) & 0xFFF, (nr & 0xFF) | ((nr >> 12) & 0xFFF00)) if nr else 0


def has_tty(pid) -> bool:
    return _has_tty(pid) and detached(pid) is None


def _has_tty(pid) -> bool:
    """The peer's stdin is a terminal (Linux /proc). P176: macOS has no /proc — there the peer's controlling terminal (`ps`).
    w2-sec M-1: on Linux the controlling terminal decides too: a process whose controlling terminal is a live web-terminal
    PTY is never "at the computer" (`</dev/tty` there has rdev 5,0, not the PTY's), and stdin = /dev/tty means "use the
    controlling terminal" (none → no terminal)."""
    from .term_pty import live_tty
    if from_web_terminal(pid):          # w2-sec N-3: nor a new terminal (script, tmux, setsid) opened from inside one
        return False
    try:
        link = os.readlink(f"/proc/{pid}/fd/0")
        if link.startswith(("/dev/pts/", "/dev/tty")):
            c = ctty(pid)
            if c is None or (c and live_tty(rdev=c)):
                return False
            if link == "/dev/tty":
                return bool(c)
            return not live_tty(rdev=os.stat(f"/proc/{pid}/fd/0").st_rdev)
        return False
    except (OSError, TypeError):
        pass
    if sys.platform != "darwin" or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        tty = subprocess.run(["/bin/ps", "-o", "tty=", "-p", str(pid)], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(tty) and tty not in ("?", "??", "-") and not live_tty(name=tty)


class DuplicateKey(ValueError):
    """P318: two spellings of one flattened key (`{"agent": {"x": 1}, "agent.x": 2}`): never let the later one win silently."""


def _flat(d, prefix=""):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            part = _flat(v, key) if isinstance(v, dict) and v else {key: v}
            dup = set(part) & set(out)
            if dup:
                raise DuplicateKey(sorted(dup)[0])
            out.update(part)
    return out


def security_changes(old: dict, new: dict) -> list:
    """Security keys whose effective value differs between two validated configurations. Each schema security key is
    compared through preferences.get — the accessor the runtime reads with — so no spelling of a key can hide a change;
    security-prefixed keys outside the schema (validate refuses them anyway) are compared flattened, duplicates raise."""
    from . import preferences
    old, new = old or {}, new or {}
    keys = {k for k in preferences.SCHEMA if k.startswith(SECURITY_PREFIXES)}
    out = {k for k in keys if preferences.get(old, k) != preferences.get(new, k)}
    a, b = _flat(old), _flat(new)
    rest = {k for k in set(a) | set(b) if k.startswith(SECURITY_PREFIXES) and not any(k == s or k.startswith(s + ".") for s in keys)}
    out |= {k for k in rest if a.get(k) != b.get(k)}
    for key, tighter in ONE_WAY.items():
        before, after = (_as_set(preferences.get(x, key)) for x in (old, new))
        if (after - before) if tighter == "add" else (before - after):
            out.add(key)
    return sorted(out)


ONE_WAY = {"agent.disabled_harnesses": "add", "agent.fallback_skip": "remove"}


def _as_set(v) -> set:
    return {x for x in v if isinstance(x, str)} if isinstance(v, list) else set()
