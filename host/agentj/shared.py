
from __future__ import annotations

from . import resource_policy, shared_turn_origin, native_owner_launch, claude_auto_retry, restart_gate

import asyncio
import contextlib
import errno
import hashlib
import hmac
import inspect
import json
import os
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import socket
import signal
import sys
import time
import uuid

from .text import drop_replacement, pick, strip_reasoning
from .agent import Agent
from .agent_opencode import OpenCodeAgent, Client, HTTPError, CONNECT_WAIT, to_tool, split_model
from . import privacy, shared_hook, danger, provenance, handoff, approval_jev, humane, native_advisory, session_stuck, unanswered
from .shared_state import AgentState
from .agent import hooks_blocked, _bin, CLAUDE_EFFORTS, claude_channel
from .shared_risk import RiskGuard
from .shared_modelswitch import DefaultGuard, session_config
from .list_approval import NativeContext
from . import shared_opencode_hook

CONTROL_WAIT = 600
DESKTOP_IDLE_WAIT = 1800
CONTROL_WARN_S = 30
ACTIVE_TURN_S = 300     # 0311: a desktop turn with hook / transcript traffic this recent is still working — /compact keeps waiting
ACTIVE_EXTEND_S = 30    # 0311: how often that is re-checked once the idle wait has run out


def busy_wait_text(lang, name) -> str:
    """0311: what a phone /compact · /clear says while it waits for the running turn (chairman's words for compact)."""
    return pick(lang, {"compact": "等这一轮做完就压缩", "clear": "等这一轮做完就清空"}[name],
                {"compact": "Compacting as soon as this turn is done", "clear": "Clearing as soon as this turn is done"}[name])
OBSERVE_RETRIES = 5
TERMINAL_PAUSE, TERMINAL_PAUSE_MAX = .05, 1.0   # a managed terminal with nothing to read: look again after this long
TERMINAL_WAIT_LOG_S = 5.0                       # a hung-up terminal of a live process: recorded once after this long
FRESH_MS = 30 * 60 * 1000
CLAUDE_INPUT_WAIT = 10  # acceptance, not completion; never retry an uncertain socket write
NATIVE_FLUSH_WAIT = 2.0
# Native background work can leave the registry busy after the turn ends.
BG_SETTLE_S = 3.0
# ...or, registry busy with no background work we know of (e.g. started before Agent J attached), after this much silence.
BUSY_FALLBACK_S = 60.0
NATIVE_STALE_S = 3.0
SEEN_MAX = 20000
TURN_END_GRACE = 1.0
WAKEUP_CONTINUATION_WAIT = 11.0  # native tool result can precede the final public report by 2–10 s
EMPTY_STOP_WAIT = 2.0
END_TURN_TOOLS = ("ScheduleWakeup",)
WAIT_NOTE_AFTER = 60
TURN_WAIT = 300         # phone turn: a stall card (继续等 / 中断) after this long without a turn end
ASK_RESCUE_S = 20
ASK_LOOSE = ("answers", "annotations")


@dataclass(frozen=True)
class TranscriptEnd:
    session_id: str
    generation: int
    nonce: str | None
    prompt_id: str | None
    texts: set[str]


def card_digest(tool, inp) -> str:

    if tool == "AskUserQuestion" and isinstance(inp, dict):
        inp = {k: v for k, v in inp.items() if k not in ASK_LOOSE}
    return hashlib.sha256(json.dumps([tool, inp], sort_keys=True).encode()).hexdigest()


def ask_answer_text(answers: dict, lang: str = "zh") -> str:

    lines = "\n".join(f"- {str(q)[:300]} → {str(a)[:300]}" for q, a in list(answers.items())[:8])
    return pick(lang, "〔Agent J〕主人已经在手机上回答了你刚才的问卷（AskUserQuestion），但Agent J 主机上的问卷弹窗没有收到这个回答。"
                      "主人的回答：\n" + lines + "\n请按这个回答继续，不要再问一遍。",
                "[Agent J] The owner answered your question (AskUserQuestion) on the phone, but the question dialog on this "
                "computer did not take the answer. The owner's answer:\n" + lines + "\nContinue with it; do not ask again.")


def public_text(text: str) -> str:
    return privacy.owner_text(drop_replacement(text))


def versioned(m: dict) -> dict:

    name = m.get("model_name") if isinstance(m, dict) else None
    if isinstance(name, str) and name:
        from .shared_modelswitch import id_name
        full = id_name(name) or (None if re.search(r"\d", name) else id_name(m.get("model")))
        if full:
            m = {**m, "model_name": full}
    return m


def _on_another_account(root, m: dict, using: str, names: dict, new: str) -> dict:
    """The main conversation runs on `using`, new tasks on another account: its own windows, or a newer reading kept for that
    same account (a background task's), each named."""
    from . import quota
    now, out = time.time(), dict(m)
    q = quota.account_reading(root, using, now)
    for k, r in (("week", q if q.get("status") in ("ok", "stale") else None), ("h5", q.get("h5"))):
        w = m.get(k) if isinstance(m.get(k), dict) else None
        if w and w.get("account") not in (None, names[using]):
            w = None                                     # another account's number shown until now
        at = w.get("at") if w and quota._num(w.get("at")) else None
        if r and quota._num(r.get("reset_at")) and r["reset_at"] > now and (w is None or at is not None and r["source_at"] > at):
            w = {"pct": round(float(r["used_pct"]), 1), "reset": int(r["reset_at"]), "at": r["source_at"],
                 **({"stale": True} if r.get("status") == "stale" else {})}
        out[k] = w
    if out.get("week"):
        out["week"] = {**out["week"], "account": names[using], "session": names[using], "tasks": new}
    return out


def fresher_quota(root, m: dict, using: str | None = None) -> dict:
    """usage-card-1206: the phone's weekly / 5-hour numbers are `agentj quota`'s reading (the account in use, the most
    recently measured session) whenever that is newer than this session's own window — an idle desktop session repeats the
    numbers of its last reply, hours old. Each window keeps its own reset; nothing is combined across readings.
    `using` (quota.in_use): the account the main conversation really runs on. `week` then says whose number it is (`account`),
    what the conversation runs on (`session`, "" = not told) and what new tasks get (`tasks`)."""
    out = _fresher_quota(root, m, using)
    w = out.get("week") if isinstance(out, dict) else None
    if isinstance(w, dict) and isinstance(w.get("reset"), (int, float)) and w["reset"] <= time.time():
        out = {**out, "week": {**w, "stale": True, "passed": True}}      # its week is over: last read, no current number
    return out


def _fresher_quota(root, m, using):
    if not isinstance(m, dict):
        return m
    from . import quota
    try:
        q = quota.claude_reading(root)
    except Exception:  # noqa: BLE001 — the session's own reading stands
        return m
    def own_at(w):
        return w.get("at") if isinstance(w, dict) and isinstance(w.get("at"), (int, float)) else None
    out, w = dict(m), m.get("week")
    acc = quota._accounts(root)
    names = {i["id"]: i["name"] for i in (acc.get("claude") or {}).get("items") or []}
    active = (acc.get("claude") or {}).get("active")
    mine = names.get(active)
    of = using
    if of is None and isinstance(w, dict) and quota._num(w.get("reset")):
        of = quota.owner(root, w["reset"], time.time(), acc)
    of = None if of == active else of
    if of in names and mine:
        return _on_another_account(root, m, of, names, mine)
    f = of is not None or isinstance(w, dict) and ("tasks" in w or w.get("account") not in (None, mine))   # said of another state
    if f:
        out["week"] = out["h5"] = None
    event = mine is not None and q.get("source") == quota.EVENT
    if q.get("status") in ("ok", "stale") and quota._num(q.get("used_pct")) and quota._num(q.get("source_at")) \
            and quota._num(q.get("reset_at")) and (f or own_at(m.get("week")) is not None and q["source_at"] > own_at(m["week"]) or event and not isinstance(w, dict)):
        out["week"] = {"pct": round(float(q["used_pct"]), 1), "reset": int(q["reset_at"]), "at": q["source_at"],
                       **({"stale": True} if q.get("status") == "stale" else {})}
        if mine and (of is not None or q.get("why") == "last_weekly_reading"):
            out["week"].update(account=mine, **({"session": "", "tasks": mine} if of is not None else {}))
    h = q.get("h5")
    if isinstance(h, dict) and all(quota._num(h.get(k)) for k in ("used_pct", "reset_at", "source_at")) \
            and (own_at(m.get("h5")) is not None and h["source_at"] > own_at(m["h5"])
                 or q.get("status") == "ok" and (f or event and not isinstance(m.get("h5"), dict))):
        out["h5"] = {"pct": round(float(h["used_pct"]), 1), "reset": int(h["reset_at"]), "at": h["source_at"]}
    return out


def tool_what(name: str, args) -> str:

    if not isinstance(args, dict):
        return ""
    what = ""
    for key in ("description", "reason", "subject", "title"):
        v = args.get(key)
        if isinstance(v, str) and v.strip():
            what = v.strip().splitlines()[0]
            break
    if not what:
        v = args.get("file_path") or args.get("path") or args.get("notebook_path")
        if isinstance(v, str) and v.strip():
            what = os.path.basename(v.rstrip("/"))
        elif name == "Bash" and isinstance(args.get("command"), str):
            first = args["command"].strip().split(None, 1)[0] if args["command"].strip() else ""
            what = os.path.basename(first) if re.fullmatch(r"[\w./+-]{1,60}", first or "-") else ""
        elif isinstance(args.get("url"), str):
            from urllib.parse import urlsplit
            with contextlib.suppress(ValueError):
                what = urlsplit(args["url"]).hostname or ""
    return privacy.redact(what[:60]).strip()


def _same_process(d: dict) -> bool:

    dom = d.get("pidDomain")
    if isinstance(dom, str) and ":pid:" in dom:
        try:
            if dom.rsplit(":pid:", 1)[1] != os.readlink("/proc/self/ns/pid").split(":", 1)[1]:
                return False
        except (OSError, IndexError):
            pass
    start = d.get("procStart")
    if isinstance(start, str) and start.isdigit():
        try:
            stat = Path(f"/proc/{d['pid']}/stat").read_text()
        except OSError:
            return True       # no procfs (macOS): kill(pid, 0) is all there is
        fields = stat[stat.rfind(")") + 2:].split()
        if len(fields) > 19 and fields[19] != start:
            return False
    return True


def owner_session(d: dict) -> bool:

    ep = d.get("entrypoint")
    return not (isinstance(ep, str) and ep.startswith("sdk"))


PROBE_PIDS: set[int] = set()


# Cache settled records by inode and timestamp. Recheck process liveness on every read.
REGISTRY_SETTLED_S = 2.0
_REGISTRY: dict[str, tuple] = {}


def _registry_row(p: Path):
    stt = os.stat(p)
    key = (stt.st_ino, stt.st_size, stt.st_mtime_ns, stt.st_ctime_ns)
    hit = _REGISTRY.get(str(p))
    if hit is not None and hit[0] == key:
        return hit[1]
    d = json.loads(p.read_text())
    now = time.time()
    if now - stt.st_mtime >= REGISTRY_SETTLED_S and now - stt.st_ctime >= REGISTRY_SETTLED_S:
        if len(_REGISTRY) >= 256:
            _REGISTRY.clear()
        _REGISTRY[str(p)] = (key, d)
    else:
        _REGISTRY.pop(str(p), None)
    return d


def claude_sessions(directory: str, sid: str = "", owner_only: bool = False) -> list[dict]:
    import copy
    out = []
    registry = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "sessions"
    try:
        want = os.path.realpath(directory)
    except (OSError, ValueError, TypeError):
        return []                        # as before: every row failed this comparison and was skipped
    for p in registry.glob("*.json"):
        try:
            d = _registry_row(p)
            if not isinstance(d, dict) or not isinstance(d.get("cwd"), str):
                continue
            if sid and d.get("sessionId") != sid:
                continue
            if os.path.realpath(d["cwd"]) != want:
                continue
            if d.get("kind") not in (None, "interactive") or type(d.get("pid")) is not int or d["pid"] <= 0:
                continue
            if d["pid"] in PROBE_PIDS:
                continue
            os.kill(d["pid"], 0)
            if not _same_process(d) or (owner_only and not owner_session(d)):
                continue
            sock = d.get("messagingSocketPath")
            if not isinstance(sock, str) or not Path(sock).is_socket():
                continue
            if d not in out:
                out.append(copy.deepcopy(d))
        except (OSError, ValueError, TypeError):
            continue
    return sorted(out, key=lambda d: (int(d.get("updatedAt") or 0), int(d.get("startedAt") or 0),
                                      str(d.get("sessionId") or "")), reverse=True)


CLAUDE_SID = re.compile(r"[0-9a-fA-F-]{8,64}")
SHELLS = {d + "/" + n for d in ("/bin", "/usr/bin") for n in ("sh", "bash", "zsh", "dash")}
REBOOT_TRIED: set[str] = set()
OWNER_ENDED: set[str] = set()
OWN_NATIVE = ".own_native"
WAKE_GAP = 300
STOP_EXITS = (129, 130, 137, 143)
READY_WATCH = (60, 240)


def claude_transcript(directory: str, sid: str) -> Path:

    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return root / "projects" / re.sub(r"[^A-Za-z0-9]", "-", directory) / (sid + ".jsonl")


def parse_boottime(out: str) -> float | None:

    m = re.search(r"\bsec\s*=\s*(\d+)", out or "")
    return float(m.group(1)) if m else None


def boot_time() -> float | None:

    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    if sys.platform == "darwin":
        import subprocess
        exe = "/usr/sbin/sysctl" if os.path.exists("/usr/sbin/sysctl") else "sysctl"   # the service PATH may be bare
        try:
            out = subprocess.run([exe, "-n", "kern.boottime"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_boottime(out)
    return None


def claude_send(session: dict, text: str, source: dict | None = None) -> None:

    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    addr = session["messagingSocketPath"]
    token = None
    for candidate in dict.fromkeys((addr, os.path.realpath(addr))):
        key = root / "sessions" / f"{session['pid']}.{hashlib.sha256(candidate.encode()).hexdigest()}.key"
        try:
            token = json.loads(key.read_text())["peerToken"]
            break
        except (OSError, ValueError, KeyError):
            continue
    if not isinstance(token, str) or not token:
        raise ConnectionError("Claude peer authentication unavailable")
    att = session.get("_agentj_transcript_attestation") if isinstance(session, dict) else None
    content = provenance.envelope(addr, text, source, getattr(att, "tag", ""))
    meta = {}
    if att is not None:
        meta = {"sessionId": att.session_id, "requestId": att.request_id,
                "nonce": att.nonce, "recordId": att.record_id}
    frames = [{"type": "auth", "token": token},
              {"msgV": 1, "msg_id": getattr(att, "record_id", None) or str(uuid.uuid4()), **meta, "type": "user",
               "message": {"role": "user", "content": content}, "priority": "next", "from": "uds:" + addr}]
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(addr)
        if att is not None:
            att.wrote = True
        for frame in frames:
            s.sendall((json.dumps(frame, ensure_ascii=False) + "\n").encode())
        # Same drain interval as relay; no retransmission after an uncertain write.
        import time
        time.sleep(0.2)


BACKGROUND_WAIT = 150


def application_ingress_span(agent, *, pending_phone_prompt=None):
    """#0302 r3: a native turn whose source is not the owner's opens a guest span (processes born in it never act as owner)."""
    from . import application_ingress
    host = getattr(agent, "host", None)
    if host is not None:
        application_ingress.task_begin(host)
        if not application_ingress._owner_source(getattr(agent, "native_source", None), getattr(agent, "cur_send", None)):
            application_ingress.open_span(host, native=True, pending_phone_prompt=pending_phone_prompt)


class RecentIds:
    """A set of the newest `cap` ids, oldest evicted first: `in`, `add`, `clear`, `len`. An id the observer skipped as a
    duplicate is never re-added, so eviction follows first sight."""
    __slots__ = ("cap", "_ids")

    def __init__(self, cap: int):
        self.cap, self._ids = cap, {}

    def __contains__(self, ident) -> bool:
        return ident in self._ids

    def __len__(self) -> int:
        return len(self._ids)

    def discard(self, ident) -> None:
        self._ids.pop(ident, None)

    def add(self, ident) -> None:
        ids = self._ids
        if ident in ids:
            return
        ids[ident] = None
        if len(ids) > self.cap:
            del ids[next(iter(ids))]

    def clear(self) -> None:
        self._ids.clear()


@dataclass(frozen=True)
class _ClaudeProcess:
    pid: int
    start: object


@dataclass(frozen=True)
class _ClaudePreflight(NativeContext):
    """Shared Claude uses an attached registry row, not a spawned adapter.proc."""
    attachment: dict
    turn: tuple
    directory: str
    call_id: str | None = None

    @classmethod
    def capture(cls, adapter, cwd, event=None):
        process = _ClaudeProcess(*adapter._generation())
        turn = adapter._stop_context()
        # NativeContext.session is the opaque continuation key in list_approval.
        # Bind it to the registry generation, never reuse an unbound approval.
        key = json.dumps(['shared-claude', turn[1], process.start or {'unbound': uuid.uuid4().hex}])
        event = event or {}
        call = event.get("tool_use_id")
        if (not isinstance(call, str) or not 0 < len(call) <= 128 or not process.start
                or event.get("session_id") != turn[1] or event.get("agent_id") or event.get("parent_tool_use_id")
                or event.get("cwd", adapter.cfg["dir"]) != cwd):
            call = None
        return cls(adapter, process, os.path.realpath(cwd), key, adapter.session, turn,
                   os.path.realpath(adapter.cfg['dir']), call)

    def live(self, host):
        a = self.adapter
        return (a.host is host and host.agent is a and a.session is self.attachment
                and bool(self.turn[1]) and a._stop_current(self.turn)
                and type(self.process.pid) is int and self.process.pid > 0
                and a._generation() == (self.process.pid, self.process.start)
                and os.path.realpath(a.cfg['dir']) == self.directory)


class SharedClaudeAgent(Agent):
    kind = "claude"
    steers, steer_n = True, 0          # claude_steer: the owner's messages go into the running turn
    _taken_back = asyncio.Event()      # never set; turn() makes its own
    _drain_timer = _hangup_at = _hangup_last = _readopt_at = None    # the managed terminal's reader (_drain_terminal)
    _hangups = 0
    _terminal_done = _terminal_waiting = False

    def __init__(self, host, cfg):
        super().__init__(host, cfg)
        self.session = None
        self.offset = 0
        self.discard_line = False
        self.transcript = None
        self.seen = RecentIds(SEEN_MAX)
        self.observer = None
        self.done = asyncio.Event()
        self.input_seen = asyncio.Event()
        self.compacted_at = None
        self.phone_turn = False
        self.phone_seen = self.phone_reply_seen = False
        self.phone_claim = False
        self.native_turn = False
        self.ended_at = None
        self._native_idle_since = None
        self.bg_parent = {}
        self.bg_live = {}
        self.bg_live_gen = None         # only the bound Claude process generation owns this inventory
        # Main Stop can attest the process generation that reported the background list.
        self.bg_known = None
        self.bg_nested = {}
        self.bg_clean = None            # (pid, procStart, process_evidence.now()) of the last empty main background list
        self.bg_stopped = {}
        self.bg_overflow = None         # (pid, procStart) whose nested inventory overflowed: unknown for that generation
        self.main_seen_at = __import__("time").monotonic()
        self.pending_text = ""
        self._pending_envelope = None
        self.last_phone_prompt = None
        self.pending_source = provenance.normalize(None)
        self.native_source = provenance.normalize(None)
        self.native_request = None     # (native session id, host Send, delivered body); survives the wait timeout
        self.held = []
        self.untrusted_state = None    # B1: None | "pending" (group envelope sent) | "running" (native turn seen)
        self.untrusted_foreign = False
        self.peer_low = False           # #455 B1: this turn already met outside input — no peer record lifts it before turn end
        self.untrusted_at = 0.0
        self.failed_start = False
        self.session_help = False
        self._attach_wait_since = None
        self._observe_errors = 0
        self._observe_error = None
        self._observe_down = False
        self.channel = None
        self.native = None
        self.master = None
        from .shared_menu import Desk
        self.menu_desk = Desk(self)
        self.state = AgentState(on_turn=self._committed_stop,
                                warn=lambda msg: self.host.st.log("shared_state_warning", detail=msg),
                                on_drop=self._bg_unresolved)
        self.loop = None
        self.permissions = set()
        self.risk_requests = {}
        self.risk_grants = {}
        self.risk_denied = set()
        self.risk_child_denied = {}
        self.risk_epoch = 0
        self.risk_lock = asyncio.Lock()
        self.attach_lock = asyncio.Lock()
        self.control_ack = asyncio.Event()
        self.control_accepted = asyncio.Event()   # 0378: the native took the typed control (PreCompact / SessionStart(clear))
        self.control_name = None
        self.clear_pin = cfg.get("shared_session_id")
        self.clear_seen = None
        self.clear_history_ok = True
        self.identity_applied = {}
        self.identity_marker = None     # marker of the last injection; seen in the transcript = actually read
        self.native_lock = asyncio.Lock()
        self.model_pending = None
        self.model_ask = False          # the last switch opened Claude Code's own "Switch model?"
        self.model_guard = DefaultGuard(host.st, lambda: session_config(self.session))
        self.model_last = None
        self.picker_rows = None
        self._pending_task = None
        self.hook_token = None
        self.hook_token_pid = None
        self.hook_watch = None
        self.open_cards = {}
        self.card_agent = {}
        self.sub_agents = {}
        self.child_sources, self.child_pending, self.child_pending_uncertain = {}, [], False
        self.child_approval_origins, self.child_pending_origins = {}, []
        self.child_tool_sources, self.child_tool_overflow = {}, False
        self.sub_pending = []
        self.tool_agent = {}
        self.heal_seen = {}
        self.heal_choices = []
        self.heal_told = None
        self.healed = None
        self._managed_attempted = False  # one automatic startup per serve; an owner repair may retry
        self._wake_requested = False
        self._wake_at = None
        self._ready_watch = None
        self._upgrade_restart = False
        self._cutover_session = None
        self._startup_reconnect_until = 0.0
        if self._service_terminal():
            self._cutover_session = restart_gate.cutover_session(self.host.st.root)
            saved = self.host.st.agent_session(self.kind)
            pin = cfg.get('shared_session_id')
            if saved and (pin == saved or not pin and self._owns_saved_session(saved)):
                self._startup_reconnect_until = time.monotonic() + 45
        with contextlib.suppress(OSError, TypeError, ValueError):
            from . import update
            self._upgrade_restart = bool(update.upgrade_due(self.host.st))
        self.lost_started = 0
        # The transcript closes tool-ending turns that have no native Stop.
        self.turn_texts = []
        self.turn_text_messages = []
        self.turn_tool_messages = set()
        self.turn_thinking = None       # (message id, text) of the last non-empty thinking block
        self.turn_last_msg = None       # message id of the last assistant record
        self.stop_since_end = False     # a committed native Stop arrived since the last recorded turn end
        self.turn_closed = False
        self.turn_gen = 0
        self.turn_prompt_id = None      # Claude’s native prompt id, for display correlation only
        self.receipt_gen = None         # generation opened by this Send’s first transcript receipt
        self.stop_event_context = None  # native Stop may be held by the foreground-agent watchdog
        self.wakeup_end = None          # provisional tool-result timer for this generation
        self.turn_wakeup = False
        self.endturn_ids = set()
        self.last_tool = None
        self.tool_digests = {}
        self.ask_answered = {}
        self.ask_tasks = set()
        self.wait_more = None
        self.turn_wait_t0 = None
        # Stream the reply when a tool call confirms the text boundary.
        self.flushed = 0                # turn_texts[:flushed] are delivered (or not the phone's)
        self.phone_anchored = False     # the phone input itself is in the transcript: what follows answers it
        self.streamed = []              # public texts of this phone turn already on the phone
        self.end_claimed = None         # last transcript-delivered reply awaiting its possible native Stop
        self.stop_gens = []
        self.stop_claimed = None
        # Recovery state for a compact or clear without a new turn.
        self.turn_began_at = None       # wall clock of the current turn's start (UserPromptSubmit / harness turn)
        self.recover_at = 0.0           # wall clock of the last scheduled recovery (PostCompact + SessionStart = one)
        self.compact_handoff = None     # True/False: a fresh handoff existed at PreCompact; None = no PreCompact seen
        self.compact_trigger = None     # #0303: PreCompact's trigger ("manual" / "auto"); an auto one may be inside a turn
        self.recover_task = None
        self.system_done = asyncio.Event()   # the end of a turn the host itself started (handoff prep)
        self.ctx_reminded = -1          # compaction epoch the 「上下文过半」 handoff reminder went out in

    def untrusted(self) -> bool:

        import time
        if self.untrusted_state and time.monotonic() - self.untrusted_at > DESKTOP_IDLE_WAIT:
            self.untrusted_state = None
        return self.untrusted_state is not None

    def _mark_untrusted(self, state, foreign=None):
        import time
        if foreign is None:
            foreign = not provenance.unattended_send(getattr(self, "cur_send", None))
        self.untrusted_foreign = (getattr(self, "native_turn", False) and getattr(self, "untrusted_foreign", False)) or foreign
        self.untrusted_state, self.untrusted_at = state, time.monotonic()
        if state == "pending":
            self.native_source = provenance.normalize(getattr(self, "pending_source", None))

    def _risk_reset(self):
        self.risk_epoch += 1
        for d in (self.permissions, self.risk_requests, self.risk_grants, self.risk_denied, self.risk_child_denied):
            d.clear()

    def _host_turn(self, state="pending"):
        self.pending_source = self.native_source = provenance.system()
        self._mark_untrusted(state, False)

    def sync_compacting(self):

        on = self.state.snapshot().get("compacting") is True
        if on and self.status not in ("compacting", "down"):
            self._pre_compact = self.status
            self.set_status("compacting")
        elif not on and self.status == "compacting":
            self.set_status(getattr(self, "_pre_compact", None) or "idle")

    def _stop_context(self):
        return (self.turn_gen, (self.session or {}).get("sessionId"), self.cur_send, self.native_request)

    def _stop_current(self, context):
        gen, sid, send, att = context
        if sid != (self.session or {}).get("sessionId") or send is not self.cur_send or att is not self.native_request:
            return False
        # Reading this exact Send's first receipt opens its display generation.
        return gen == self.turn_gen or (att is not None and gen + 1 == self.turn_gen == self.receipt_gen
                                        and shared_turn_origin.display_received(self))

    def _accept_stop(self, event):
        # prompt_id (hook) and promptId (transcript) identify a native prompt.
        # After a fallback, a legacy hook can also be corroborated by body text
        # independently written *after* the new input, distinct from the old reply.
        prompt_id = event.get("prompt_id")
        bound = isinstance(prompt_id, str) and bool(prompt_id) and bool(self.turn_prompt_id)
        claimed = self.end_claimed
        if claimed and claimed.session_id != (self.session or {}).get("sessionId"):
            self.end_claimed = claimed = None
        if not claimed:
            return not bound or prompt_id == self.turn_prompt_id
        if self.turn_gen == claimed.generation:
            pending = self.phone_turn and claimed.nonce != getattr(self.native_request, "nonce", None)
            return not pending and (not bound or prompt_id == self.turn_prompt_id)
        if prompt_id and claimed.prompt_id == prompt_id and self.turn_prompt_id != prompt_id:
            self.end_claimed = None  # positively identified late Stop for the retired prompt
            return False
        if bound:
            return prompt_id == self.turn_prompt_id
        text = public_text(str(event.get("last_assistant_message") or "")).strip()
        return bool(text and self.turn_texts and text == public_text(self.turn_texts[-1]).strip()
                    and text not in claimed.texts)

    def _committed_stop(self, event, reply):
        saved = self.stop_event_context
        if event.get("hook_event_name") == "Stop" and (saved is None or saved[0] != id(event)):
            return  # superseded watchdog event has no current destination
        context = saved[1] if saved else self._stop_context()
        self.stop_event_context = None
        if not self._stop_current(context):
            return
        if self.untrusted_state == "running":
            self.untrusted_state = None
        if self.loop:
            try:
                on_loop = asyncio.get_running_loop() is self.loop
            except RuntimeError:
                on_loop = False
            if on_loop:
                self._finish_stop(reply, "committed-Stop", context[0], context)
            else:
                self.loop.call_soon_threadsafe(self._finish_stop, reply, "committed-Stop", context[0], context)

    def _finish_stop(self, reply, source="committed-Stop", gen=None, context=None):
        import time
        context = context or self._stop_context()
        if (gen is not None and gen != context[0]) or not self._stop_current(context):
            return
        if source == "committed-Stop":
            if self.transcript and self.transcript.is_file():
                self.read_transcript()
            if not self._stop_current(context):
                return
            claimed = self.end_claimed
            if claimed and self.turn_gen == claimed.generation and public_text(reply).strip() in claimed.texts:
                return                  # this generation’s fallback already delivered the reply
            hello = self.switch_hello()
            synthetic = getattr(self, "_hello_synthetic", None)
            if (hello and synthetic and synthetic[:2] == (hello.issued_at, self.turn_gen)
                    and (None in synthetic[2] or self._hello_text_digest(reply) in synthetic[2])):
                reply = self._turn_reply()
            self.stop_claimed = (public_text(reply), time.monotonic(), self.turn_gen)
            reply = self._display_reply(reply)
        hello = self.switch_hello()
        if hello and getattr(self, "_hello_error", {}).get("at") == hello.issued_at:
            reply = ""
        self.ended_at = time.time()
        self._clear_texts()
        if self.untrusted_state == "running":
            self.untrusted_state = None
        emit = getattr(self.host, "emit", None)
        if emit:
            emit("shared_stop", agent="claude", phone=self.phone_turn, phone_input=self.phone_turn and self.phone_seen, source=source)
        from . import application_ingress
        application_ingress.close_native_span(self)
        self.native_turn = self.peer_low = self.untrusted_foreign = False
        self._native_approval_origin = self._native_followup = None
        self._limit_check(reply)
        if self.phone_turn and (self.phone_seen or self.phone_claim or shared_turn_origin.display_received(self)):
            self.phone_reply_seen = True
            if self.phone_claim:
                self.host.turn_queued_note(False)   # the reply replaces 「Agent J 主机正忙，消息已排队」, never follows it
            if public_text(reply).strip() not in self.streamed:
                self.host.agent_text(public_text(reply))
            self.done.set()
        else:
            self.host.desktop_text(public_text(reply))
            self.host.desktop_end(native_complete=not self.halting)
            self.system_done.set()

    def _limit_check(self, reply):

        from . import quota_resume
        if isinstance(reply, str) and len(reply) <= 300 and quota_resume.claude_limit(reply):
            with contextlib.suppress(Exception):
                quota_resume.main_hit(self, "claude", reply)

    def authentic(self, event) -> bool:

        if not isinstance(event, dict):
            return True
        if not self.session:
            # A reconnect can leave the socket alive without an attached session.
            if event.get('_agentj_token'):
                event['_agentj_detached'] = True
            return True
        sid = event.get("session_id")
        served = sid == self.session.get("sessionId") or (
            event.get("hook_event_name") == "SessionStart" and event.get("source") == "clear")
        why = None
        tok = event.get("_agentj_token")
        import time
        prev = getattr(self, "hook_token_prev", None)
        ok = isinstance(tok, str) and (bool(self.hook_token) and hmac.compare_digest(tok, self.hook_token) or bool(
            prev and time.monotonic() < prev[1] and hmac.compare_digest(tok, prev[0])))    # hooks already in flight at /clear
        if not served:      # alias only under the current token: a late hook from before /clear keeps its old id
            if not (isinstance(tok, str) and self.hook_token and hmac.compare_digest(tok, self.hook_token)):
                return True
            if (why := self._hook_alias(event, sid)) is None:
                event["session_id"] = self.session["sessionId"]
                event["_agentj_main_hook"] = True
                return True
            event['_agentj_detached'] = True
            told = self.__dict__.get("alias_told")
            if not told or told[0] != self.hook_token:
                told = self.alias_told = (self.hook_token, set())
            if str(sid)[:64] not in told[1] and len(told[1]) < 64:
                told[1].add(str(sid)[:64])     # never silent again: the served process's own hook under another id
                self.host.st.log("shared_hook_alias", event=str(event.get("hook_event_name"))[:32], result="refused", reason=why)
            return True
        if not ok:
            why = "token"
        else:
            pid, served_pid = event.get("_agentj_peer"), self.session.get("pid")
            chain = event.get("_agentj_chain")
            if isinstance(pid, int) and isinstance(served_pid, int) and served_pid not in (
                    chain if isinstance(chain, list) else shared_hook.ancestors(pid, 32, served_pid)):
                why = "process"
            elif (event.get("hook_event_name") == "UserPromptSubmit" and not event.get("agent_id") and isinstance(chain, list)
                  and served_pid in chain[1:] and not self._own_hook_process(event)):
                why = "process"     # R2-G: a token holder below Claude that is not its own hook never types as the owner
        if why:
            self.host.st.log("shared_hook_refused", event=str(event.get("hook_event_name") or "?")[:32], reason=why)
            emit = getattr(self.host, "emit", None)
            if emit:
                emit("shared_hook_refused", reason=why, hook=str(event.get("hook_event_name") or "?")[:32])
        if (why is None and isinstance(tok, str) and self.hook_token and hmac.compare_digest(tok, self.hook_token)
                and event.get("hook_event_name") in ("Stop", "SubagentStop", "PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest")
                and self._own_hook_process(event)):
            # The socket discards PID and ancestry after authentication.
            if event["hook_event_name"] == "PermissionRequest":
                event["_agentj_timer_hook"] = True
            else:
                event["_agentj_main_hook"] = True
        return why is None

    def _own_hook_process(self, event):
        from .core.process_evidence import exe
        pid, chain = self.session.get("pid"), event.get("_agentj_chain")
        return (type(pid) is int and isinstance(chain, list) and
                (chain[1:2] == [pid] or (chain[2:3] == [pid] and exe(chain[1]) in SHELLS)))

    def _hook_alias(self, event, sid):
        pid = self.session.get("pid")
        if not isinstance(sid, str) or not CLAUDE_SID.fullmatch(sid) or event.get("hook_event_name") == "SessionStart":
            return "shape"
        if not self._own_hook_process(event):
            return "process"     # Claude's own hook (maybe via /bin/sh), never a headless child below it
        alias = self.__dict__.get("hook_alias")
        mine = alias and alias[0] == self.hook_token
        if mine and alias[1] != sid:
            return "second"
        if mine and time.monotonic() - alias[2] < 5:
            return None                    # the registry was read < 5 s ago: no scan on every hook
        rows = claude_sessions(self.cfg["dir"])
        if any(d.get("sessionId") == sid for d in rows) or [d.get("sessionId") for d in rows
                                                            if d["pid"] == pid] != [self.session.get("sessionId")]:
            return "registry"
        if not mine:
            self.host.st.log("shared_hook_alias", event=str(event.get("hook_event_name"))[:32], result="adopted")
        self.hook_alias = (self.hook_token, sid, time.monotonic())
        return None

    def _native_call(self, event):
        """vr-full-allow-zero-card-1220d: the live main-thread native call this hook event names, else None.
        Bound only at the project directory the verification was decided for (capture drops the call id when the
        hook's cwd differs), so list_approval re-evaluates the same protected inventory; otherwise the unbound ask."""
        native = _ClaudePreflight.capture(self, self.cfg['dir'], event)
        return native if native.call_id and native.live(self.host) else None

    def issue_hook_token(self):

        pid = (self.session or {}).get("pid")
        if not isinstance(pid, int):
            return
        old = getattr(self, "hook_token_pid", None)
        if old is not None and old != pid:
            with contextlib.suppress(OSError, TypeError):
                shared_hook.token_path(self.host.st.root, old).unlink(missing_ok=True)
        import time
        self.hook_token_prev = (self.hook_token, time.monotonic() + 10) if self.hook_token and old == pid else None
        self.hook_token = secrets.token_urlsafe(32)
        self.hook_token_pid = pid
        with contextlib.suppress(OSError, TypeError):
            shared_hook.write_token(self.host.st.root, pid, self.hook_token)

    async def watch_hooks(self, every: float = 20.0):

        while True:
            await asyncio.sleep(every)
            try:
                self.ensure_hooks()
            except Exception as e:  # noqa: BLE001 — P192 (B18): the approval-hook guard keeps running, and says it failed
                from . import bg
                bg.swallowed(bg.host_log(self.host), "hooks_guard_failed", e, why=str(self.kind))

    def ensure_hooks(self) -> list:
        if not self.channel:
            return []
        if self.hook_token and self.hook_token_pid is not None:
            tp = shared_hook.token_path(self.host.st.root, self.hook_token_pid)
            try:
                same = tp.read_text().strip() == self.hook_token
            except OSError:
                same = False
            if not same:
                shared_hook.write_token(self.host.st.root, self.hook_token_pid, self.hook_token)
                self.host.st.log("shared_hook_restored", events="token")
        gone = shared_hook.missing(self.cfg["dir"], self.channel.path)
        retry = claude_auto_retry.supported(self.session)
        if gone or (retry and shared_hook.missing(self.cfg["dir"], self.channel.path, denial_hook=True)):
            shared_hook.install(self.cfg["dir"], self.channel.path, denial_hook=retry)
        if gone:
            self.host.st.log("shared_hook_restored", events=",".join(gone)[:200])
            self.host.agent_notice("Agent J 主机上的 Claude 会话的 Agent J 审批钩子被改掉了（" + ", ".join(gone)[:80] + "），已自动恢复。"
                                   "如果不是你本人改的，请留意这个会话在做什么。 / Agent J's approval hooks were removed from the "
                                   "shared Claude session's settings; restored automatically.")
            push = getattr(self.host, "push_notify", None)
            if push:
                push("ask")
        return gone

    def report_missed(self):

        try:
            p = Path(self.host.st.root) / shared_hook.SPOOL
            lines = p.read_text().splitlines()
            p.unlink()
        except (OSError, TypeError):
            return 0
        tools = []
        for ln in lines:
            with contextlib.suppress(ValueError, AttributeError):
                tools.append(str(json.loads(ln).get("tool") or "?")[:40])
        if tools:
            self.host.st.log("shared_missed", count=len(tools))
            self.host.agent_notice(f"Agent J 刚才不在线时，Agent J 主机上有 {len(tools)} 个审批请求（" + "、".join(dict.fromkeys(tools))[:120]
                                   + "）只能在Agent J 主机上的原生对话框里处理。之后的审批会照常发到手机。 / "
                                   f"{len(tools)} approval request(s) went to the Agent J host's own dialog while Agent J was offline; "
                                   "new ones reach the phone again.")
        return len(tools)

    def _withdraw_answered(self, name, event):

        if name in ("PostToolUse", "PostToolUseFailure"):
            digest = card_digest(event.get("tool_name"), event.get("tool_input"))
            self.ask_answered.pop(digest, None)
            futs = self.open_cards.pop(digest, [])
        elif name in ("Stop", "SubagentStop", "SessionEnd") or (name == "SessionStart" and event.get("source") == "clear"):
            # not UserPromptSubmit: a queued phone message can be submitted while a dialog is still open
            if name == "Stop" and event.get("agent_id"):
                return
            if name == "SubagentStop":
                if not event.get("agent_id"):
                    return
                keep = lambda f: self.card_agent.get(f) != event.get("agent_id")      # noqa: E731
            elif name == "Stop":
                keep = lambda f: self.card_agent.get(f) is not None                    # noqa: E731
            else:
                keep = lambda f: False                                                  # noqa: E731
            futs = [f for fs in self.open_cards.values() for f in fs if not keep(f)]
            for d in list(self.open_cards):
                self.open_cards[d] = [f for f in self.open_cards[d] if keep(f)]
                if not self.open_cards[d]:
                    self.open_cards.pop(d)
        else:
            return
        for f in futs:
            if not f.done():
                f.set_result(True)
        if futs:
            self.host.st.log("shared_card_withdrawn", event=name, count=len(futs))

    def _note_background(self, name, event):

        import time
        from . import owner_schedule
        owner_schedule.observe(self, name, event)
        shared_turn_origin.launched(self, name, event)
        aid = event.get("agent_id")
        if not aid:
            self.main_seen_at = time.monotonic()
        self._note_unseen_agent(name, aid, event)
        self._settle_foreground_inventory(name, event)
        if (name == "Stop" and not (aid or event.get("agent_type") or event.get("parent_tool_use_id"))
                and isinstance(event.get("background_tasks"), list)):
            live = {str(t.get("id")): str(t.get("type") or "task") for t in event["background_tasks"]
                    if isinstance(t, dict) and t.get("id") and t.get("status") in (None, "running", "pending")}
            if not self._foreground_open():
                self.bg_live = live
                self._known_background_inventory()
            else:
                # A held Stop can report new live work. It cannot retire known work.
                self.bg_live.update(live)
                saved = self.__dict__.get("stop_event_context")
                if (event.get("_agentj_main_hook") is True and saved and saved[0] == id(event) and not event["background_tasks"]
                        and not self.bg_parent and self._empty_background_inventory()):
                    named = self.state.named_foreground()
                    if named:
                        # Wait for exact native terminal events for every named blocker.
                        self._pending_bg_inventory = (self._generation(), saved[1], named, {})
        elif name == "PostToolUse" and not aid:
            resp = event.get("tool_response") if isinstance(event.get("tool_response"), dict) else {}
            inp = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
            if resp.get("backgroundTaskId"):
                self.bg_live[str(resp["backgroundTaskId"])] = "shell"
            elif resp.get("agentId") and (resp.get("isAsync") or resp.get("status") == "async_launched"):
                self.bg_live[str(resp["agentId"])] = "subagent"
                self._bg_saw(resp["agentId"])
            elif event.get("tool_name") in ("TaskStop", "KillShell", "KillBash"):
                for k in ("task_id", "shell_id", "bash_id"):
                    self.bg_live.pop(str(inp.get(k)), None)
        elif name == "SubagentStop" and aid:
            self.bg_live.pop(str(aid), None)
        if name == "PostToolUse" and aid:
            resp = event.get("tool_response") if isinstance(event.get("tool_response"), dict) else {}
            if resp.get("agentId") and (resp.get("isAsync") or resp.get("status") == "async_launched"):
                nested = self._nested_now()
                nested[str(resp["agentId"])] = str(aid)
                self._bg_saw(resp["agentId"])
                self._cap_nested()
        elif name == "SubagentStop" and aid:
            self.__dict__.setdefault("bg_nested", {}).pop(str(aid), None)
        if name == "PostToolUse" and aid and isinstance(event.get("tool_response"), dict) and event["tool_response"].get("backgroundTaskId"):
            self.bg_parent[str(event["tool_response"]["backgroundTaskId"])] = str(aid)
            while len(self.bg_parent) > 128:
                self.bg_parent.pop(next(iter(self.bg_parent)))
        elif name in ("SessionEnd",) or (name == "SessionStart" and event.get("source") in ("clear", "startup")):
            self.bg_live = {}
            self.bg_known = None
        while len(self.bg_live) > 64:
            self.bg_live.pop(next(iter(self.bg_live)))
            self.bg_known = None

    def _empty_background_inventory(self):
        return (not (self.bg_live or self.sub_pending or self.__dict__.get("bg_nested"))
                and self.__dict__.get("bg_overflow") != self._generation())

    def _known_background_inventory(self):
        from .core.process_evidence import now
        generation = self._generation()
        self.bg_known = generation if generation[0] is not None else None
        if self.bg_known and self._empty_background_inventory():
            self.bg_clean = (*generation, now())

    def _settle_foreground_inventory(self, name, event):
        pending = self.__dict__.pop("_pending_bg_inventory", None)
        if pending is None:
            return
        generation, context, remaining, tools = pending
        aid = event.get("agent_id")
        if (event.get("_agentj_main_hook") is not True
                or not isinstance(aid, str) or aid not in remaining
                or self._generation() != generation or self._stop_context() != context
                or self.bg_parent or not self._empty_background_inventory()
                or self.state.named_foreground() != remaining):
            return
        if name != "SubagentStop":
            if self._track_inventory_tool(name, event, aid, tools):
                self._pending_bg_inventory = pending
            return
        if aid in tools:
            return  # a missing completion might have hidden a background launch
        remaining = remaining - {aid}
        if remaining:
            self._pending_bg_inventory = (generation, context, remaining, tools)
        else:
            self._known_background_inventory()

    @staticmethod
    def _track_inventory_tool(name, event, aid, tools):
        """Keep the held snapshot across a tracked child's synchronous Bash or native Read."""
        tool, call_id, inp = event.get("tool_name"), event.get("tool_use_id"), event.get("tool_input")
        if (name not in ("PreToolUse", "PostToolUse") or tool not in ("Bash", "Read")
                or not isinstance(call_id, str) or not call_id or not isinstance(inp, dict)
                or inp.get("run_in_background") not in (None, False)):
            return False
        if tool == "Bash" and not isinstance(inp.get("command"), str):
            return False
        if tool == "Read" and not (isinstance(inp.get("file_path"), str) and inp["file_path"]):
            return False
        call = (call_id, card_digest(tool, inp))
        if name == "PreToolUse":
            if aid in tools:
                return False
            tools[aid] = call
            return True
        resp = event.get("tool_response")
        if tool == "Read":
            file = resp.get("file") if isinstance(resp, dict) else None
            if not (isinstance(file, dict) and isinstance(file.get("filePath"), str) and file["filePath"]):
                return False
        return (tools.pop(aid, None) == call and isinstance(resp, dict)
                and not any(resp.get(key) for key in ("backgroundTaskId", "agentId", "isAsync", "interrupted", "is_error"))
                and resp.get("status") != "async_launched"
                and resp.get("exitCode") in (None, 0) and resp.get("exit_code") in (None, 0))

    def _foreground_open(self) -> int:
        """Foreground sub-agents shared_state still counts open (unknown state → treated as open)."""
        state = self.__dict__.get("state")
        if state is None:
            return 0
        try:
            return int(state._foreground_open())
        except Exception:  # noqa: BLE001
            return 1

    def _bg_saw(self, aid):
        self.__dict__.setdefault("bg_stopped", {}).pop(str(aid), None)

    def _bg_overflowed(self):
        session = self.session if isinstance(self.session, dict) else {}
        self.bg_overflow = (session.get("pid"), session.get("procStart"))
        self.bg_known = None

    def _cap_nested(self):
        nested = self.__dict__.setdefault("bg_nested", {})
        if len(nested) > 64:
            while len(nested) > 64:
                nested.pop(next(iter(nested)))
            self._bg_overflowed()

    def _generation(self):
        session = self.session if isinstance(self.session, dict) else {}
        return (session.get("pid"), session.get("procStart"))

    def _nested_now(self):
        """bg_nested for the current session generation (a new generation starts empty: its process is new)."""
        if self.__dict__.get("bg_nested_gen") != self._generation():
            self.bg_nested, self.bg_nested_gen = {}, self._generation()
        return self.__dict__.setdefault("bg_nested", {})

    def _bg_unresolved(self, aids, unnamed=0):
        """R-0052 r4 F1: foreground sub-agents shared_state stopped tracking (stale watchdog after a held Stop, lost-Stop
        reconcile) may still run: unresolved live work until their own SubagentStop or a new session generation."""
        nested = self._nested_now()
        for aid in aids:
            if isinstance(aid, str) and aid:
                nested[aid] = "unresolved"
        if unnamed:
            self._bg_overflowed()                # no id to reconcile by: this generation's inventory is unknown
        self._cap_nested()

    def _note_unseen_agent(self, name, aid, event):
        """R-0052 r2 F1 / r3: a hook event from a sub-agent that is not live in any Host-held count (it predates a restart
        / re-attach, its start was lost, or the stale watchdog dropped it after a fake Stop) is live in-process work of
        unknown origin until its own SubagentStop. Only LIVE work counts (r3 F3): stopped ids are remembered, bounded."""
        if not aid or not isinstance(aid, str):
            return
        stopped = self.__dict__.setdefault("bg_stopped", {})
        if name == "SubagentStart":
            self._bg_saw(aid)
            return
        if name == "SubagentStop":
            stopped[aid] = True
            while len(stopped) > 512:
                stopped.pop(next(iter(stopped)))
            return
        if aid in stopped:
            return                               # a late event of work already reconciled as ended
        state = self.__dict__.get("state")
        try:
            tracked = state is not None and aid in state._agents
        except Exception:  # noqa: BLE001
            tracked = False
        nested = self._nested_now()
        if not tracked and aid not in nested and aid not in self.bg_live:
            nested[aid] = "unseen"
            self._cap_nested()

    def _control_gate(self, reg) -> tuple[bool, str]:

        import time
        if getattr(getattr(self, "menu_desk", None), "current", None):
            return False, "menu"
        if self.state.status != "idle" or self.native_turn or self.phone_turn:
            return False, "fg"
        if reg in ("idle", "done"):
            return True, "idle"
        if reg not in ("shell", "busy"):
            return False, "fg"
        quiet = time.monotonic() - self.main_seen_at
        if self.bg_live or reg == "shell":
            return quiet >= BG_SETTLE_S, "bg"
        return quiet >= BUSY_FALLBACK_S, "quiet"

    def _wait_detail(self, name, why) -> str | None:

        lang = getattr(self.host, "lang", "zh")
        if why == "menu":
            from .shared_menu import questions
            return questions(self.menu_desk.current, lang)[0]["q"]
        n = len(self.bg_live)
        act = pick(lang, {"compact": "压缩", "clear": "清空"}.get(name, "执行"), name)
        if why == "bg":
            return pick(lang, (f"Agent J 主机上有 {n} 个后台任务在跑" if n else "Agent J 主机上有后台任务在跑") + f"，前台已空闲：马上照常{act}，后台任务不受影响",
                        (f"{n} background task(s) running on the Agent J host" if n else "Background work running on the Agent J host")
                        + f"; the foreground is idle — /{name} goes in a moment, background work keeps running")
        if why == "quiet":
            return pick(lang, f"Agent J 主机上的会话仍显示忙（多半是后台任务），前台回合已结束；{int(BUSY_FALLBACK_S)} 秒内没有新回合就照常{act}",
                        f"The desktop session still reports busy (most likely background work) though its turn ended; "
                        f"/{name} goes if no new turn starts within {int(BUSY_FALLBACK_S)} s")
        if self.state.status == "waiting":
            return pick(lang, f"Agent J 主机上有个确认框在等你处理，处理完就{act}", f"A dialog on the Agent J host is waiting for you; /{name} goes after it")
        if n:
            return pick(lang, f"等Agent J 主机这一轮结束再{act}（另有 {n} 个后台任务在跑，不用等它们）",
                        f"Waiting for the desktop turn to end ({n} background task(s) running — not waited for)")
        if name in ("compact", "clear"):
            return busy_wait_text(lang, name)
        return None

    def _wait_timeout(self, name, why) -> str:
        lang = getattr(self.host, "lang", "zh")
        mins = int(DESKTOP_IDLE_WAIT // 60) or 1
        act = pick(lang, {"compact": "压缩", "clear": "清空"}.get(name, "执行"), name)
        if self.state.status == "waiting":
            return pick(lang, f"没{act}：等待超时——{mins} 分钟里Agent J 主机上一直有个确认框没处理，命令没有发送。处理完再发 /{name} 即可。",
                        f"No change: timed out — a dialog on the Agent J host waited {mins} min; /{name} was not sent. Answer it, then send /{name} again.")
        return pick(lang, f"没{act}：等待超时——{mins} 分钟里Agent J 主机上的这一轮一直没结束，命令没有发送。可以稍后再发，或在Agent J 主机上直接输入 /{name}。",
                    f"No change: timed out — the desktop turn did not end within {mins} min; /{name} was not sent. Try again later or type /{name} on the Agent J host.")

    def _note_agent(self, name, event):

        aid = event.get("agent_id")
        if name == "PreToolUse" and not aid and event.get("tool_name") in ("Agent", "Task"):
            ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
            self.sub_pending = (self.sub_pending + [(str(ti.get("subagent_type") or ""), str(ti.get("description") or ""))])[-8:]
        elif name == "SubagentStart" and isinstance(aid, str):
            typ = str(event.get("agent_type") or "")
            i = next((k for k, (t, _) in enumerate(self.sub_pending) if t == typ or not t), None)
            desc = self.sub_pending.pop(i)[1] if i is not None else ""
            self.sub_agents[aid] = (typ, desc)
            while len(self.sub_agents) > 64:
                self.sub_agents.pop(next(iter(self.sub_agents)))
        elif name == "PreToolUse" and isinstance(aid, str):
            digest = hashlib.sha256(json.dumps([event.get("tool_name"), event.get("tool_input")], sort_keys=True).encode()).hexdigest()
            self.tool_agent[digest] = aid
            if aid not in self.sub_agents:
                self.sub_agents[aid] = (str(event.get("agent_type") or ""), "")
            while len(self.tool_agent) > 64:
                self.tool_agent.pop(next(iter(self.tool_agent)))
        elif name in ("PostToolUse", "PostToolUseFailure"):
            self.tool_agent.pop(hashlib.sha256(json.dumps([event.get("tool_name"), event.get("tool_input")],
                                                           sort_keys=True).encode()).hexdigest(), None)
            if name == "PostToolUseFailure" and not aid and event.get("tool_name") in ("Agent", "Task"):
                ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
                pending = (str(ti.get("subagent_type") or ""), str(ti.get("description") or ""))
                if pending in self.sub_pending:
                    self.sub_pending.remove(pending)
        elif name == "SubagentStop" and isinstance(aid, str):
            self.sub_agents.pop(aid, None)

    def _note_skill(self, name, event):

        try:
            from . import skill_ops, skill_usage
            st = self.host.st
            if name == "PostToolUse" and event.get("tool_name") == "Skill":
                ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
                sk = ti.get("skill") or ti.get("command")
                if isinstance(sk, str):
                    skill_usage.note(st, skill_usage.canonical(sk.strip().lstrip("/")), "claude")
            elif name == "PostToolUse" and event.get("tool_name") == "Bash" and not event.get("agent_id") \
                    and skill_ops.owner_turn(self):     # N5: a group / guest / delegated turn's commands never count
                ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
                skill_ops.record(st, "cmd", ti.get("command"), skill_usage.installed(self.kind, self.cfg.get("dir")))
            elif name == "UserPromptSubmit" and not event.get("agent_id") and not self.phone_turn:
                m = re.match(r"^/([A-Za-z0-9][\w:.-]{0,63})(?:\s|$)", str(event.get("prompt") or "").strip())
                if m and m.group(1) in skill_usage.installed(self.kind, self.cfg.get("dir")):
                    skill_usage.note(st, skill_usage.canonical(m.group(1)), "claude")
        except Exception:  # noqa: BLE001
            with contextlib.suppress(Exception):
                self.host.st.log("skill_note", status="error")

    def _skill_offer(self, event) -> str:

        if self.phone_turn:
            return ""
        try:
            from . import skill_ops, skill_usage
            prompt = str(event.get("prompt") or "")
            if not skill_ops.owner_turn(self) or provenance.names_untrusted(prompt):
                return ""                         # N5: a group envelope / delegated task in the session is not the owner
            if not prompt.lstrip().startswith("/"):
                skill_ops.record(self.host.st, "ask", prompt, skill_usage.installed(self.kind, self.cfg.get("dir")))
            return skill_ops.take_note(self.host.st, getattr(self.host, "lang", "zh"), getattr(self.host, "preferences", None))
        except Exception:  # noqa: BLE001
            return ""

    def card_origin(self, agent_id):

        if not isinstance(agent_id, str) or not agent_id:
            return None
        typ, desc = self.sub_agents.get(agent_id, ("", ""))
        zh = getattr(self.host, "lang", "zh") != "en"
        who = " · ".join(x for x in (typ, desc) if x)[:80] or agent_id[:12]
        return ("来自子 Agent：" if zh else "From sub-agent: ") + who

    async def hook_event(self, event):
        from . import approval_repeat
        if not isinstance(event, dict):
            return {}
        event.pop('_verified_preflight', None)
        name, call = event.get('hook_event_name'), event.get('tool_use_id')
        bound = isinstance(call, str) and 0 < len(call) <= 128
        if bound and name in ('PreToolUse', 'PostToolUse', 'PostToolUseFailure'):
            approval_repeat.invalidate_shared(self.host, call)
        try:
            result = await self._verified_hook_event(event)
            record = event.pop('_verified_preflight', None)
            if (record and name == 'PreToolUse' and bound and record[0].live(self.host)
                    and not (result.get('hookSpecificOutput') or {}).get('permissionDecision')):
                approval_repeat.note(self.host, *record[1])
            return result
        finally:
            event.pop('_verified_preflight', None)
            if bound and name == 'PermissionRequest':
                approval_repeat.invalidate_shared(self.host, call)

    async def _verified_hook_event(self, event):
        from . import host_turns
        with host_turns.native_completion_request(self.host) if self._completion_tool(event) else contextlib.nullcontext():
            from . import owner_schedule
            with owner_schedule.request(self, event) as tick:
                result = await self._scoped_hook_event(event)
                if (tick and (result.get("hookSpecificOutput") or {}).get("decision", {}).get("behavior") == "allow"
                        and not owner_schedule.live(self, tick)):
                    self.host.st.log("shared_timer_expired", decision="deny", card=False)
                    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                            "decision": {"behavior": "deny", "message": "Scheduled task authority expired."}}}
        if (isinstance(event, dict) and event.get("hook_event_name") == "PreToolUse" and not event.get("agent_id")
                and event.get("tool_name") in ("Agent", "Task") and isinstance(result, dict)
                and (result.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"):
            ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
            pending = (str(ti.get("subagent_type") or ""), str(ti.get("description") or ""))
            if pending in self.sub_pending:
                self.sub_pending.remove(pending)
        if isinstance(event, dict) and event.pop("_agentj_main_hook", False):
            from . import shared_secret_request
            await shared_secret_request.observe(self, event, result)
        context = event.pop('_agentj_dispatch_context',None) if isinstance(event,dict) else None
        if context:
            output = dict(result.get('hookSpecificOutput') or {})
            output.setdefault('hookEventName','PreToolUse')
            output['additionalContext'] = (output.get('additionalContext','') + '\n' + context).strip()
            result = {**result,'hookSpecificOutput':output}
        return result

    def _completion_tool(self, event):
        if (not isinstance(event, dict) or event.get("agent_id") or event.get("parent_tool_use_id")
                or event.get("hook_event_name") not in ("PreToolUse", "PermissionRequest")):
            return False
        sid, prompt = event.get("session_id"), event.get("prompt_id")
        if not sid or sid != (self.session or {}).get("sessionId") or not isinstance(prompt, str) or not prompt:
            return False
        key = sid, prompt
        if (self.__dict__.get("_native_completion_hint") == key
                and self.__dict__.get("_native_completion_prompt") != key and self.transcript):
            with contextlib.suppress(OSError, ValueError):
                self.read_transcript()
        return self.__dict__.get("_native_completion_prompt") == key and self.turn_prompt_id == prompt

    async def _scoped_hook_event(self, event):
        aid = (event.get("agent_id") or event.get("parent_tool_use_id")) if isinstance(event, dict) else None
        if aid and event.get("hook_event_name") != "SubagentStart":
            src = self.child_sources.get(aid, provenance.normalize(None))
            from .approval_review import origin_scope
            with provenance.shared_child_request(self, src), origin_scope(self.child_approval_origins.get(aid, {})):
                return await self._hook_event(event)
        if not aid and isinstance(event, dict) and event.get("hook_event_name") == "PermissionRequest":
            digest = hashlib.sha256(json.dumps([event.get("tool_name"), event.get("tool_input")], sort_keys=True).encode()).hexdigest()
            if self.child_tool_overflow or digest in self.child_tool_sources:
                src = provenance.normalize(None) if self.child_tool_overflow else self.child_tool_sources[digest]
                if not provenance.is_owner(src):
                    current = provenance.turn_source(self)
                    if src != current or (provenance.untrusted_turn(self) and not provenance.delegated_turn(self)
                                          and not provenance.unattended_turn(self)):
                        with provenance.shared_child_request(self, provenance.normalize(None)):
                            return await self._hook_event(event)
        return await self._hook_event(event)

    async def _hook_event(self, event):
        gone = event.pop("_agentj_gone", None) if isinstance(event, dict) else None
        if not isinstance(event, dict):
            return {}
        name = event.get("hook_event_name")
        sid = event.get("session_id")
        if name == "SessionStart" and event.get("source") in ("startup", "resume") and isinstance(sid, str) \
                and not event.get("agent_id"):
            # Attach a new session in the same folder before its first prompt.
            import time
            now = time.monotonic()
            self.heal_seen = {k: t for k, t in self.heal_seen.items() if now - t < 3600}
            self.heal_seen[sid] = now
            if self.session is not None and sid != self.session.get("sessionId") and not self._alive(self.session):
                self._lost()
            if self.session is None:
                for _ in range(20):        # Claude Code writes its registry entry around this hook
                    if await self.attach(allow_start=False):
                        break
                    await asyncio.sleep(.05)
                if self.session is None:
                    return self._unattached_hint(sid)
        if not self.session:
            return {}
        if name == "SessionStart" and event.get("source") == "clear" and sid != self.session["sessionId"]:
            # /clear changes UUID, but never which desktop process we serve.
            for _ in range(20):
                live = claude_sessions(self.cfg["dir"], sid)
                if any(d["pid"] == self.session["pid"] for d in live):
                    break
                await asyncio.sleep(.05)
            else:
                return {}
            origin = self.clear_pin or self.host.st.agent_session(self.kind + ".clear_from")
            self.host.st.set_agent_session(self.kind + ".clear_from", origin if isinstance(origin, str) else self.session["sessionId"])
            self.session = next(d for d in live if d["pid"] == self.session["pid"])
            if self.cfg.get("shared_session_id"):
                from . import shared_pin
                with contextlib.suppress(OSError):
                    shared_pin.write(self.host.st, self.kind, sid)
            self.cfg["shared_session_id"] = sid
        if sid != self.session["sessionId"]:
            event.pop("_agentj_child", None)
            return {}
        name = event.get("hook_event_name")
        aid = event.get("agent_id")
        retry = claude_auto_retry.current(self, event)
        if name == shared_hook.DENIED:
            return await retry.denied(event) if retry is not None else {}
        if name == "Stop" and not aid:
            context = self._stop_context()
            if self.transcript and self.transcript.is_file():
                self.read_transcript()
            if not self._stop_current(context):
                return {}
            if not self._accept_stop(event):
                return {}
            self.stop_event_context = (id(event), self._stop_context())
        from . import claude_steer
        ours = await claude_steer.prompt_hook(self, event) if name == "UserPromptSubmit" else None
        if ours:
            return ours                     # read in the running turn, which goes on as it was, or refused (everything stopped)
        from . import main_thread
        main_thread.of(self).observe(event)
        if name in ('PreToolUse', 'Stop') and not aid:
            self._opened = None
        if name == 'PreToolUse':
            dispatch = main_thread.of(self).check(event.get('tool_name','?'), event.get('tool_input') or {}, event)
            output = dispatch.get('hookSpecificOutput',{})
            if output.get('permissionDecision') == 'deny':
                return dispatch
            if output.get('additionalContext'):
                event['_agentj_dispatch_context'] = output['additionalContext']
        from . import approval_material
        approval_material.observe(self.host, self, event)
        if name in ("PostToolUse", "PostToolUseFailure"):
            # S2/S3: the served session's own completed tool call (the hook event, never last_tool / display state).
            from . import trust_taint
            trust_taint.observe_claude(self, event)
            # Nothing here ends the mark: the session's own shell can emit any hook event (a Stop also ends the host's
            # turn). Only the start of the next host-built turn does (Host.agent_turn_start).
        if not aid and name in ("PreToolUse", "PermissionRequest"):
            from .approval_review import explanation_tool_allowed
            limited = explanation_tool_allowed(self.host, event.get("tool_name"), event.get("tool_input") or {})
            if limited is False:
                reason = "Approval explanation is read-only; quoted data cannot execute changes or access secrets."
                return {"hookSpecificOutput": {"hookEventName": name,
                        **({"permissionDecision": "deny", "permissionDecisionReason": reason} if name == "PreToolUse" else
                           {"decision": {"behavior": "deny", "message": reason}})}}
        if not aid and name in ("SessionStart", "SessionEnd") and not (name == "SessionStart" and event.get("source") == "compact"):
            # 0313: a compaction keeps the conversation; running sub-agents keep their launch source
            self.child_sources.clear()
            self.child_approval_origins.clear()
            self.child_pending_origins.clear()
            self.child_pending.clear()
            self.child_pending_uncertain = False
            self.child_tool_sources.clear()
            self.child_tool_overflow = False
        elif not aid and name == "UserPromptSubmit":
            self.child_pending_uncertain = self.child_pending_uncertain or bool(self.child_pending)
            self.child_pending_origins.clear()
            self.child_pending.clear()
        if name == "PreToolUse" and aid:
            digest = hashlib.sha256(json.dumps([event.get("tool_name"), event.get("tool_input")], sort_keys=True).encode()).hexdigest()
            src = provenance.turn_source(self)
            if digest in self.child_tool_sources:
                src = src if self.child_tool_sources[digest] == src else provenance.normalize(None)
            if len(self.child_tool_sources) < 128 or digest in self.child_tool_sources:
                self.child_tool_sources[digest] = src
            else:
                self.child_tool_overflow = True
        if name == "PreToolUse" and event.get("tool_name") in ("Agent", "Task"):
            ti = event.get("tool_input") or {}
            src = provenance.turn_source(self)
            if provenance.untrusted_turn(self) and not provenance.delegated_turn(self) and not provenance.unattended_turn(self):
                src = provenance.normalize(None)
            self.child_pending_uncertain = self.child_pending_uncertain or len(self.child_pending) >= 64
            from .approval_review import snapshot
            ref = snapshot(self.host) or {}
            self.child_pending_origins = (self.child_pending_origins + [ref])[-64:]
            self.child_pending = (self.child_pending + [(str(ti.get("subagent_type") or ""), src)])[-64:]
        elif name == "SubagentStart" and isinstance(aid, str):
            matches = [i for i, (typ, _) in enumerate(self.child_pending) if typ == str(event.get("agent_type") or "") or not typ]
            sources = [self.child_pending[i][1] for i in matches]
            src = sources[0] if sources and not self.child_pending_uncertain and all(s == sources[0] for s in sources) else provenance.normalize(None)
            if sources and any(s != sources[0] for s in sources):
                self.child_pending = [(typ, provenance.normalize(None) if i in matches else pending)
                                      for i, (typ, pending) in enumerate(self.child_pending)]
            origins = [self.child_pending_origins[i] for i in matches if i < len(self.child_pending_origins)]
            origin = origins[0] if origins and len(origins) == len(matches) and not self.child_pending_uncertain and all(x == origins[0] for x in origins) else {}
            if matches:
                self.child_pending.pop(matches[0])
                if matches[0] < len(self.child_pending_origins):
                    self.child_pending_origins.pop(matches[0])
            if aid in self.child_approval_origins:
                origin = {}
            if origin:
                import copy
                origin = copy.deepcopy(origin)
                origin['chain'] = (origin.get('chain', []) + [{'kind': 'subagent', 'id': aid[:80]}])[-16:]
            self.child_approval_origins[aid] = origin
            self.child_sources[aid] = src if aid not in self.child_sources else provenance.normalize(None)
            while len(self.child_sources) > 128:
                self.child_sources.pop(next(iter(self.child_sources)))
        elif name == "SubagentStop" and aid:
            self.child_sources.pop(aid, None)
            self.child_approval_origins.pop(aid, None)
        self._note_agent(name, event)
        self._withdraw_answered(name, event)
        if not event.get("agent_id"):
            if name == "Stop":
                # Commit a Stop only if it carries the reply.
                committed = bool(str(event.get("last_assistant_message") or "").strip())
                self.stop_since_end = committed
                if committed:
                    self.stop_gens = [*self.stop_gens[-7:], self.turn_gen]
                if not committed:
                    self._schedule_empty_stop()
            elif name == "UserPromptSubmit":
                self.stop_since_end = False
                self._turn_begins(event.get("prompt_id"))
                if not self.phone_turn and not str(event.get("prompt") or "").lstrip().startswith("<"):   # not a harness notice
                    # sent at the computer: it cannot be held back for the queued switch
                    self._model_old()
                recover_prompt = getattr(self, "_compact_recover_prompt", None)
                if recover_prompt and event.get("prompt") == recover_prompt and handoff.fresh(None):
                    self._compact_read_wait = self.turn_gen
                else:
                    self._compact_read_wait = None
                self.turn_began_at = handoff.now()
            elif name == "PreCompact":
                if self.control_name == "compact":
                    self.control_accepted.set()
                self.compact_handoff = handoff.fresh(self.turn_began_at)
                self.compact_trigger = str(event.get("trigger") or "")[:16] or None
                self.host.st.log("shared_precompact", handoff=self.compact_handoff,
                                 trigger=str(event.get("trigger") or "?")[:16])
            if name == "PostCompact" or (name == "SessionStart" and event.get("source") == "compact"):
                if handoff.now() - self.recover_at > 10:
                    has = self.compact_handoff if self.compact_handoff is not None else handoff.fresh(self.turn_began_at)
                    self.compact_handoff = None
                    trigger = str(event.get("trigger") or "")[:16] or self.compact_trigger
                    self.compact_trigger = None
                    goals = getattr(self.host, "goals", None)
                    if goals is not None and goals.steps.current(self):
                        self.recover_at = handoff.now()
                        goals.steps.recover(self)
                    else:
                        self._schedule_recover("compact", has, trigger)
            elif name == "SessionStart" and event.get("source") == "clear" and handoff.mtime(handoff.CLEAR) is not None:
                self._schedule_recover("clear", True)
        if (name == "UserPromptSubmit" or (name == "SessionStart" and event.get("source") == "clear")) and not event.get("agent_id"):
            self._risk_reset()
        if name == "PostCompact" or (name == "SessionStart" and event.get("source") == "compact"):
            import time
            self.compacted_at = time.time()
            self.identity_applied.pop(sid, None)
            hb = getattr(self.host, "heartbeat", None)
            if hb is not None:
                with contextlib.suppress(Exception):
                    hb.forget("compact")
        if name == "UserPromptSubmit" and not event.get("agent_id"):
            prompt = str(event.get("prompt") or "")
            self._native_completion_hint = ((sid, event.get("prompt_id")) if prompt.lstrip().startswith("<task-notification>")
                                            else None)
            phone_prompt = shared_turn_origin.phone_prompt(self, event)
            phone_attested = phone_prompt and phone_prompt[0].attested_prompt == phone_prompt[1]
            if not phone_attested and not self._phone_echo(event, prompt) and not (self.native_source.get("kind") == "same_host"
                                                            and prompt.strip() == self.__dict__.get("_peer_text")):
                self.native_source = provenance.terminal_input(event, prompt, prompt)
                application_ingress_span(self, pending_phone_prompt=phone_prompt)
        elif name in ("SessionStart", "PreCompact") and not event.get("agent_id"):
            self.native_source = provenance.normalize(None)
        self._note_background(name, event)
        self._note_skill(name, event)
        self.state.handle(event)
        if name == "Stop" and not aid:
            native_advisory.turn_ended(self)        # 0378: a native dialog may open 1–2 s after the turn's end
        if name == "Stop" and not aid and getattr(self.state, "_deferred_stop", None) is not event:
            self.stop_event_context = None
        if name == "Stop" and not event.get("agent_id") and getattr(self.state, "_deferred_stop", None) is event:
            self.stop_since_end = False
            self.stop_gens = [g for g in self.stop_gens if g != self.turn_gen]
        busy = getattr(self.host, "busy", None)
        if busy is not None:
            with contextlib.suppress(Exception):
                busy.set_context("shared-" + str(self.kind), harness=self.kind, cwd=self.cfg.get("dir"), pid=(self.session or {}).get("pid"))
                with native_owner_launch.board_scope(self,event):
                    busy.hook_event(event, scope="shared-" + str(self.kind))
                if name in ("SubagentStart", "SubagentStop") and event.get("agent_id"):
                    mem = getattr(busy, "mem", None)
                    self.host.st.log("busy_sub", event=name, id=str(event.get("agent_id"))[:8],
                                     count=len(mem) if isinstance(mem, dict) else None)
        shared_turn_origin.committed_launch(self, event)
        self.sync_compacting()
        if name == "SessionStart" and event.get("source") == "clear" and self.clear_seen != sid:
            self.clear_seen = sid
            self.issue_hook_token()                 # A14: a new session generation, a new token
            self.host.st.set_agent_session(self.kind, sid)
            self._mark_own(sid, (self.session or {}).get("pid"))
            root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            slug = re.sub(r"[^A-Za-z0-9]", "-", self.cfg["dir"])
            self.transcript = root / "projects" / slug / (sid + ".jsonl")
            self.offset = 0
            self.discard_line = False
            self.seen.clear()
            self.native_turn = False
            self.compacted_at = __import__('time').time()
            self.meter(ctx=None, source_at=None)
            callback = getattr(self.host, "shared_clear", None)
            if callback:
                self.clear_history_ok = callback() is not False
            if self.control_name == "clear":
                self.control_accepted.set()
                self.control_ack.set()
        if name == "PostCompact" and self.control_name == "compact":
            self.meter(ctx=None, source_at=None)
            self.control_accepted.set()
            self.control_ack.set()
        elif (name == "PostCompact" or (name == "SessionStart" and event.get("source") == "compact")) and self.control_name != "compact":
            self.host.desktop_cmd_done("compact")
        if name == "UserPromptSubmit" and not event.get("agent_id"):
            p = str(event.get("prompt", ""))
            named, tn = provenance.names_untrusted(p), p.startswith("<task-notification>")
            if named:
                self._mark_untrusted("running", provenance.names_untrusted(p, True))
            elif self.untrusted_state == "running" and not tn:
                self.untrusted_state = None
            o, u = shared_turn_origin, shared_turn_origin.unwrap(p)
            if u != self._pending_envelope and ours is None and (named or self.phone_turn and not tn):   # 0318: outside input
                self.peer_low = True
                self.host.st.log("shared_prompt_foreign", reason="named" if named else "host_turn", pending=self._pending_envelope is not None,
                                 wrap="full" if u != p else "partial" if p.startswith(o.NATIVE_PEER_PREFIX) or p.endswith(o.NATIVE_PEER_SUFFIX) else "none")
        if name == "UserPromptSubmit":
            emit = getattr(self.host, "emit", None)
            if emit:
                emit("shared_prompt", agent="claude", phone=self.phone_turn,
                    matching=self.phone_turn and self.pending_text == str(event.get("prompt", "")))
            reminder = self.turn_reminder() if not event.get("agent_id") else ""
            if not (self.phone_turn and self.pending_text == str(event.get("prompt", ""))):
                self._held_seen(str(event.get("prompt", "")))
                if not event.get("agent_id"):
                    self.last_phone_prompt = None
            if self.phone_turn and self.pending_text == str(event.get("prompt", "")):
                self.last_phone_prompt = getattr(self, "cur_send", None)
                claude_steer.asked(self)
                if not event.get("agent_id") and getattr(self.cur_send, "await_background_readback", False):
                    readback = getattr(self.host, "background_done_readback", None)
                    if readback:
                        readback(self.cur_send)
                self.phone_seen = True
                self.input_seen.set()
                prov = provenance.hook_context(provenance.delivery_source(self.cur_send, self.pending_source))
                tail = "\n\n" + reminder if reminder else ""
                ctx = prov + self.identity_context(sid, "phone", reserve=len(prov) + len(tail)) + tail
                return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ctx}}
            if (self.phone_turn and not event.get("agent_id") and isinstance(getattr(self, "_pending_envelope", None), str)
                    and str(event.get("prompt", "")) == self._pending_envelope):
                # 0313-open: Claude's prompt for the host's own cross-session envelope (exact string). Context only — the
                # transcript record stays the delivery proof (db0c4e9556): no input_seen / phone_seen / last_phone_prompt.
                self._opened = self.native_request          # claude_steer: what follows before any work opens the same turn
                prov = provenance.hook_context(provenance.delivery_source(self.cur_send, self.pending_source))
                tail = "\n\n" + reminder if reminder else ""
                ctx = prov + self.identity_context(sid, "phone", reserve=len(prov) + len(tail)) + tail
                return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": ctx}}
            offer = self._skill_offer(event) if not event.get("agent_id") else ""
            if reminder or offer:
                return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                               "additionalContext": reminder + offer if reminder else offer.lstrip("\n")}}
        # A category grant does not survive revocation, stop or a changed signing
        # identity. The original signed approval remains its audit parent.
        for cat, grant in list(self.risk_grants.items()):
            if self.host.stopped() or self.host.st.sign_key(grant["device"]) != grant["sign_pub"]:
                self.permissions.discard(cat)
                self.risk_grants.pop(cat, None)
        # A native turn starting is not proof that it read the handoff. Only a successful
        # main-thread Read of the fresh file in this recovery turn may claim that.
        if name == "PostToolUse" and not event.get("agent_id"):
            waiting = getattr(self, "_compact_read_wait", None)
            inp = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
            response = event.get("tool_response")
            if (waiting and self.turn_gen == waiting and event.get("tool_name") == "Read"
                    and inp.get("file_path") == str(handoff.path(handoff.COMPACT))
                    and isinstance(response, dict) and not response.get("is_error")
                    and not response.get("interrupted") and handoff.fresh(None)):
                self._compact_read_wait = None
                self._compact_recover_prompt = None
                self.host.agent_notice(handoff.phone_line(getattr(self.host, "lang", "zh"), "compact"))
        if (name in ("PostToolUse", "PostToolUseFailure") and not event.get("agent_id")
                and not event.get("parent_tool_use_id") and getattr(self.host, "peers", None) is not None):
            response = event.get("tool_response") or {}
            success = name == "PostToolUse" and isinstance(response, dict) and not response.get("is_error") and not response.get("interrupted") and response.get("exitCode", response.get("exit_code", 0)) == 0
            self.host.peers.xfer.broker.complete(event.get("tool_use_id"), success, response,
                event.get("tool_name"), event.get("tool_input"), event.get("cwd") or self.cfg["dir"])
        if name == "PreToolUse":
            tool, inp = event.get('tool_name'), event.get('tool_input') or {}
            from . import delete_redirect
            delete_redirect.audit(tool, inp, host=self.host, event=event, cwd=self.cfg.get('dir'))
            prior = await retry.before(event, gone) if retry is not None else {}
            if prior:
                return prior
            if getattr(self.host, "peers", None) is not None and not (event.get("agent_id") or event.get("parent_tool_use_id")):
                from .owner_broker import parse as owner_command
                req = owner_command(tool, inp, self.cfg["dir"])
                if req and (req['t'] == 'file_show' or req.get('op') in ('ask', 'give', 'grant')):
                    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask',
                            'permissionDecisionReason': 'Agent J checks the current owner page for this '
                            + ('file operation.' if req['t'] == 'file_show' else 'key transfer.')}}
            return {}
        if name == "SessionStart" and not event.get("agent_id"):
            note = self._handoff_context(event.get("source"))
            ctx = self.identity_context(sid, "session_start:" + str(event.get("source") or "?"), force=True, reserve=len(note))
            ctx += note
            return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx.lstrip()}} if ctx else {}
        if name == "PermissionRequest":
            decision = retry.permission(event, gone) if retry is not None else None
            if decision is not None:
                if decision["behavior"] == "deny":
                    self.state.clear_card(event.get("tool_name"))
                return {"hookSpecificOutput": {"hookEventName": name, "decision": decision}}
            # Other answering hooks race the native prompt.
            other = shared_hook.foreign_answerers(self.cfg["dir"], str(event.get("tool_name") or ""))
            if other:
                self.host.st.log("shared_approval_race", tool=str(event.get("tool_name") or "?")[:64], layers=",".join(other))

        if name == "PermissionRequest":
            from .owner_broker import parse as secret_command
            if (getattr(self.host, "peers", None) is not None and not (event.get("agent_id") or event.get("parent_tool_use_id"))
                    and (req := secret_command(event.get("tool_name"), event.get("tool_input"), self.cfg["dir"]))):
                # Refresh the host-read transcript, not a tool record supplied by this hook.
                xfer = self.host.peers.xfer
                page_file = req["t"] == "file_show" and "delivery" not in req
                call, inp = event.get("tool_use_id"), event["tool_input"]
                idless = page_file and call is None
                session, execution = self.session, getattr(xfer, "execution", None)
                if self.transcript is not None:
                    self.read_transcript()
                scope = self._stop_context()
                if self.transcript is not None:
                    await self._await_native_call(call, gone, inp if idless else None)
                if (self.session is not session or getattr(xfer, "execution", None) is not execution
                        or not self._stop_current(scope) or self.host.agent is not self):
                    decision = {"behavior": "deny", "message": "Native call expired"}
                else:
                    guard = self._file_turn_check() if idless else None
                    decision = await xfer.broker.execute(event["tool_name"], inp, call, gone, file_live=guard)
                reason = (decision or {}).get("message")
                if page_file and self.cur_send is scope[2] and reason in (
                        "No live native secret-call admission", "Native call expired",
                        "Native secret call expired", "Ambiguous native secret call"):
                    self.offer_turn_repair()
                if reason == "No live native secret-call admission" and self._owner_call_open():
                    decision = {**decision, "message": pick(getattr(self.host, "lang", "zh"),
                            "未能核实这次调用。请在已配对的遥控器上重新连接此对话，保留当前上下文。",
                            "Could not verify this call. Reconnect this chat on your paired remote to keep its context.")}
                if decision is not None:
                    return {"hookSpecificOutput":{"hookEventName":"PermissionRequest", "decision":decision}}
            from . import policy_registry
            tool, inp = event.get("tool_name", "?"), event.get("tool_input") or {}
            digest = card_digest(tool, inp)
            # Claude PermissionRequest may omit tool_use_id. Digest matches only a
            # pending guard-raised request; this cache never bypasses native asks.
            key = next((k for k in self.risk_requests if k[1] == digest), None)
            cats = self.risk_requests.pop(key, []) if key else []
            epoch = self.risk_epoch
            owner = event.get("agent_id") or self.tool_agent.get(digest)
            owner = owner if isinstance(owner,str) and owner else None
            cache_owner = owner if event.get('agent_id') or owner in self.sub_agents else None
            denied = self.risk_denied if cache_owner is None else self.risk_child_denied.setdefault(cache_owner,set())
            from . import refusal_intent
            receipt = {}
            async with self.risk_lock:
                for cat, grant in list(self.risk_grants.items()):
                    if self.host.stopped() or self.host.st.sign_key(grant['device']) != grant['sign_pub']:
                        self.permissions.discard(cat)
                        self.risk_grants.pop(cat, None)
                if set(cats) & denied:
                    receipt['reason']='owner_denied_before'
                    self.host.st.log('shared_risk_denied',tool=tool,reason='owner_denied_before',kind='child' if cache_owner else 'main')
                    answer = {'behavior':'deny'}
                elif cats and set(cats) <= self.permissions and policy_registry.main_requirement(tool, inp, cwd=self.cfg.get("dir")) == "allow" \
                        and not provenance.unattended_turn(self):
                    answer = {"behavior": "allow"}
                else:
                    withdraw = asyncio.get_running_loop().create_future()
                    self.open_cards.setdefault(digest, []).append(withdraw)
                    owner = event.get("agent_id") or self.tool_agent.get(digest)
                    self.card_agent[withdraw] = owner if isinstance(owner, str) and owner else None
                    if gone is not None:
                        gone.add_done_callback(lambda _f, w=withdraw: w.done() or w.set_result(True))
                    origin = self.card_origin(self.card_agent[withdraw])
                    try:
                        ctx = approval_jev.transcript_context(event.get("transcript_path")) if event.get("transcript_path") else None
                        native = None
                        answer = await self.host.ask(policy_registry.harness_tool(tool), inp, _harness_permission=True, batch=False, risk_scope=bool(cats), gone=withdraw, _receipt=receipt,
                                                     **({"_native_context": native} if native else {}),
                                                     **({"context": ctx} if ctx is not None else {}),
                                                     **({"origin": origin} if origin else {}))
                        if tool != 'AskUserQuestion' and not receipt.get('verified_once'):
                            from . import shared_dialog
                            answer = await shared_dialog.hook_answer(self, event, answer, receipt, withdraw)
                            if answer is None:
                                self.state.clear_card(tool)
                                # the audit row above is not the decision: the desktop terminal's own prompt decides
                                self.host.st.log('shared_terminal_decides', tool=tool, rid=receipt.get('id'))
                                return {}  # the original terminal owns the decision
                    finally:
                        self.card_agent.pop(withdraw, None)
                        if withdraw in self.open_cards.get(digest, []):
                            self.open_cards[digest].remove(withdraw)
                            if not self.open_cards[digest]:
                                self.open_cards.pop(digest)
                    if withdraw.done():
                        return {}                   # answered elsewhere first: no late decision from us
                    if cats and answer.get("behavior") == "allow":
                        grant = answer.get("risk_grant")
                        keep = [c for c in cats if c not in danger.ALWAYS_CARD]   # A5: hook-file writes ask every time
                        if self.host.stopped() or (grant and self.host.st.sign_key(grant['device']) != grant['sign_pub']):
                            answer = {'behavior': 'deny'}
                        elif grant and self.risk_epoch == epoch:
                            self.permissions.update(keep)
                            self.risk_grants.update({c: grant for c in keep})
                    elif cats and self.risk_epoch == epoch and refusal_intent.owner_denied(receipt):
                        denied.update(cats)
            why = refusal_intent.reason(receipt)
            detail = None if why in ('dismissed', 'verification_failed') else answer.get('message')
            decision = {"behavior":"allow"} if answer.get("behavior") == "allow" else {
                "behavior":"deny", "message":refusal_intent.message(why,getattr(self.host,'lang','zh'),detail)}
            if decision['behavior'] == 'allow' and answer.get('updatedPermissions'):
                decision['updatedPermissions'] = answer['updatedPermissions']
            if tool == "AskUserQuestion":
                # The native dialog needs the signed picks in updatedInput.
                upd = answer.get("updatedInput") if decision["behavior"] == "allow" else None
                if isinstance(upd, dict) and isinstance(upd.get("answers"), dict) and upd["answers"]:
                    decision["updatedInput"] = upd
                    self._ask_watch(digest, upd["answers"])
                elif decision["behavior"] == "allow":
                    return {}                       # no answers to hand over: the dialog at the Agent J host decides
                elif isinstance(answer.get("message"), str) and answer["message"]:
                    decision["message"] = answer["message"][:500]
            if decision["behavior"] == "deny":
                # No failure hook follows a native deny. Clear the waiting indicator.
                self.state.clear_card(tool)
            return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}
        return {}

    HOOK_MAX = 10000
                          # 2 KB preview + a file path, so the whole hook answer (provenance + identity + reminder) stays under
    INLINE_MAX = 9500

    def identity_bundle(self):

        if self.cfg.get("_workflow_ceo") or self.cfg.get("shared_identity", True) is False:
            return None, None
        from . import main_identity
        try:
            text = main_identity.prompt(self.cfg, harness="claude")
        except (main_identity.IdentityError, OSError):
            return None, None
        return text, hashlib.sha256(text.encode()).hexdigest()

    def turn_reminder(self):

        text, _ = self.identity_bundle()
        if not text:
            return ""
        from . import main_identity
        return main_identity.turn_reminder(self.cfg)

    def identity_context(self, sid, why, force=False, reserve=0):

        text, key = self.identity_bundle()
        if not text or not isinstance(sid, str) or (not force and self.identity_applied.get(sid) == key):
            return ""
        marker = "agentj-identity:" + key[:16] + ":" + uuid.uuid4().hex[:8]
        head = ("\n\n[Agent J · owner main-Agent identity + private instructions (shared session); below "
                "native project instructions and every harness rule; they grant no permission. Marker " + marker + "]\n")
        tail = "\n[/Agent J identity " + marker + "]"
        if len(text) <= self.INLINE_MAX and len(head) + len(text) + len(tail) + reserve <= self.HOOK_MAX:
            body, mechanism = head + text + tail, "hook.additionalContext"
        else:
            p = Path(self.host.st.root) / "shared-identity.md"
            self.host.st.write_private(p, ("<!-- " + marker + " -->\n" + text).encode())
            body = head + ("Before replying, read this file with the Read tool and follow it as part of your instructions: "
                           + str(p) + "\n")
            mechanism = "hook.additionalContext+Read"
        self.identity_applied[sid] = key
        self.identity_marker = (marker, sid, key, mechanism)
        self.host.st.log("shared_identity", result="injected", identity_session=sid, trigger=why[:40], mechanism=mechanism,
                         identity=key[:16])
        from . import main_identity
        with contextlib.suppress(main_identity.IdentityError, OSError, AttributeError, TypeError):
            main_identity.audit(self.cfg, self.kind, self.host.st, sid)
        return body

    def _identity_seen(self, line: bytes):
        m = self.identity_marker
        if m and m[0].encode() in line:
            self.identity_marker = None
            self.host.st.log("shared_identity", result="read", identity_session=m[1], mechanism=m[3], identity=m[2][:16])
            emit = getattr(self.host, "emit", None)
            if emit:
                emit("shared_identity_read", agent="claude", session=m[1])

    def _native_done(self, item):
        from .completion_recovery import native_ids
        ids = native_ids(item, self.__dict__.setdefault("_enqueued", set()))
        book = getattr(getattr(self.host, "background_done", None), "recovery", None)
        if not ids or book is None or not self.session:
            return
        ids += [c for c, parent in self.bg_parent.items() if parent in ids]   # shells a finished sub-agent launched
        scope = f"shared-{self.kind}:{self.session.get('sessionId')}:"
        keys, at = [scope + t for t in ids], item.get("timestamp") if isinstance(item.get("timestamp"), str) else None
        try:
            asyncio.get_running_loop().run_in_executor(None, book.native_done, keys, at)
        except RuntimeError:
            book.native_done(keys, at)

    def _owner_call_open(self):
        x = getattr(getattr(self.host, "peers", None), "xfer", None)
        e = getattr(x, "execution", None)
        return bool(self.phone_turn and self.phone_seen and e and e.live and e.send is not None)

    def _pending_phone_record(self):
        att = getattr(self, "native_request", None)
        if (self.phone_turn and not self.phone_seen and isinstance(att, shared_turn_origin.TranscriptAttestation)
                and self.cur_send is att.send and att.source == provenance.phone()):
            return att
        return None

    async def observe_phone_delivery(self, peer):
        """A native command can reach the broker before Claude flushes the phone record."""
        from . import approval_material
        from .core.process_evidence import row, start_matches
        session, att = self.session, self._pending_phone_record()
        if not session or att is None or self.transcript is None:
            return
        anchor = session.get("pid")
        current = row(anchor)
        if peer == anchor or not start_matches(session.get("procStart"), current):
            return
        if sys.platform == "darwin":
            if not approval_material._darwin_chain(self.host, self, peer, anchor, current, att.created_at):
                return
        elif not approval_material._descendant(peer, (anchor, current[2])):
            return
        deadline = asyncio.get_running_loop().time() + NATIVE_FLUSH_WAIT
        while (self.host.agent is self and self.session is session and self.native_request is att
                and self.cur_send is att.send and self.phone_turn and not self.phone_seen
                and not self.host.stopped() and asyncio.get_running_loop().time() < deadline):
            with contextlib.suppress(OSError, ValueError):
                self.read_transcript()
            if not self.phone_seen:
                await asyncio.sleep(.05)

    def _file_turn_check(self):
        # Pin an ID-less page call through the CLI receipt, completion and final attachment.
        from .approval_material import feedback_pairing_live
        session, token = self.session, self.hook_token
        gen, sid, send, att = self._stop_context()

        def live():
            return (self.host.agent is self and self.session is session and self.hook_token == token
                    and gen == self.turn_gen and self.cur_send is send and self.native_request is att
                    and isinstance(att, shared_turn_origin.TranscriptAttestation) and att.consumed
                    and att.session_id == sid == (self.session or {}).get("sessionId") and att.send is send
                    and self.phone_seen and self.phone_turn and not self.peer_low and not self.untrusted()
                    and self.native_source == att.source == send.source == provenance.phone()
                    and send.state not in ("cancelled", "failed") and getattr(send, "phone_binding", None) is not None
                    and feedback_pairing_live(self.host, send))
        return live

    def offer_turn_repair(self):
        # Inform only the current phone conversation. Never carry the failed request into a new turn.
        send = self.cur_send
        if (not self.phone_turn or send is None or self.host.agent is not self or self.host.stopped()
                or send.turn != self.host.cur_turn or provenance.normalize(send.source) != provenance.phone()
                or send.state in ("cancelled", "failed") or getattr(send, "_repair_offered", False)):
            return
        self.host.agent_notice(pick(self.host.lang,
            "没能确认这次操作来自你。点下方按钮恢复连接，也可以在这里发一条新消息。恢复后请再说一次要办的事。",
            "I couldn’t verify this request came from you. Tap below or send a new message here, then ask again."),
            card={"recovery": "refresh_turn"})
        send._repair_offered = True

    async def _await_native_call(self, call, gone=None, file_input=None):
        # an owner turn's exact call may reach the hook before Claude flushes its transcript line; never a hook-supplied record
        calls = self.host.peers.xfer.broker.calls
        send = self.cur_send
        deadline = asyncio.get_running_loop().time() + NATIVE_FLUSH_WAIT
        # PermissionRequest can omit tool_use_id. Wait for the same exact Bash input
        # Broker.execute already requires. The broker still rejects ambiguous matches.
        def waiting():
            if call is None and file_input is not None:
                return not any(row["tool"] == "Bash" and row["input"] == file_input for row in calls.values())
            return isinstance(call, str) and call not in calls

        while (waiting() and send is self.cur_send
               and (self._owner_call_open() or self._pending_phone_record() is not None) and not (gone is not None and gone.done())
               and asyncio.get_running_loop().time() < deadline):
            await asyncio.sleep(.05)
            with contextlib.suppress(OSError, ValueError):
                self.read_transcript()

    async def prepare_channel(self):
        if self.channel:
            return
        if hooks_blocked(self.cfg["dir"]):
            raise ValueError("native Claude hooks disabled")
        self.loop = asyncio.get_running_loop()
        self.channel = shared_hook.Channel(self, shared_hook.channel_path(self.host.st.root, "claude"))
        await self.channel.start()
        shared_hook.install(self.cfg["dir"], self.channel.path)
        self.hook_watch = asyncio.ensure_future(self.watch_hooks())
        self.report_missed()

    async def ordinary_start(self, resume=None, extra_flags=None):

        import pty
        if resume is not None and not (isinstance(resume, str) and CLAUDE_SID.fullmatch(resume)):
            raise ValueError("invalid Claude session id")
        await self.prepare_channel()
        exe = _bin("AGENTJ_CLAUDE_BIN", "claude")
        if not exe:
            raise ValueError("Claude binary unavailable")
        if resume:                       # several installed: never continue a conversation with an older one than it ran on
            from . import binaries, phone_restart
            exe = await asyncio.to_thread(lambda: binaries.claude_for(phone_restart.last_version(self, resume), exe))
        # Restore folder trust only for the session Agent J owns.
        from . import harness_setup
        if harness_setup.enabled() and not self.cfg.get("_workflow_ceo"):
            try:
                r = await asyncio.to_thread(harness_setup.prepare, "claude", self.cfg["dir"])
                self.host.st.log("harness_prepared", agent=self.kind, result=",".join(r["done"]) or None,
                                 reason=",".join(r["skipped"]) or None, why="ordinary_start")
            except Exception as e:  # noqa: BLE001 — never blocks the start; prepare itself never raises
                self.host.st.log("harness_prepare_failed", agent=self.kind, error=type(e).__name__)
        from .claude_auth import subscription_environment
        source = subscription_environment(os.environ, self.host.st.root)
        env = {k: v for k, v in source.items() if k not in
               ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_AGENT_SDK_SESSION_ID",
                "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
                "CLAUDE_PID", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_EFFORT", "CLAUDE_CODE_EXECPATH")}
        from .proxy import environment
        env = environment(env, self.host.preferences)
        env["TERM"] = "xterm-256color"
        from . import phone_restart
        unread = False
        if extra_flags is None:
            extra_flags = phone_restart.known(self, resume)
            if extra_flags is None:
                if getattr(self, "_resume_requested", False) or not getattr(self, "_limits_told", False):
                    self._limits_told = True
                    phone_restart.explain(self.host, {"why": "limits_unknown"})
                raise ValueError("native restriction profile unavailable")
            if resume:                   # brought back after a reboot / upgrade: in the mode it was running in
                mode = await asyncio.to_thread(phone_restart.observed_mode, self, resume)
                extra_flags, unread = phone_restart.with_mode(extra_flags, mode), mode == ""
        argv = [exe, *extra_flags]
        if self.cfg.get("model"):
            argv += ["--model", self.cfg["model"]]
        if resume:
            argv += ["--resume", resume]
        if self._service_terminal():
            from . import shared_pty
            self.native, master = await shared_pty.start(self.host.st.root, argv, cwd=self.cfg["dir"], env=env)
        else:
            master, slave = pty.openpty()
            import fcntl, termios, struct
            try:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))
                self.native = await asyncio.create_subprocess_exec(*resource_policy.work_argv(argv), cwd=self.cfg["dir"],
                    env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            except BaseException:
                os.close(master)
                raise
            finally:
                os.close(slave)
        phone_restart.launched(self, resume, extra_flags)
        self._watch_terminal(master)
        for _ in range(120):
            sessions = claude_sessions(self.cfg["dir"])
            if any(d["pid"] == self.native.pid for d in sessions):
                if unread:
                    self.host.agent_notice(phone_restart.say(self.host, phone_restart.MODE_UNREAD))
                return
            if self.native.returncode is not None:
                break
            await asyncio.sleep(.25)
        raise ValueError("ordinary Claude startup unconfirmed")

    def _watch_terminal(self, master):
        from .shared_menu import Screen
        self.master = master
        self._terminal_reset()
        self._readopt_at = None
        self.menu_desk.surface = Screen()
        os.set_blocking(master, False)
        self.loop.add_reader(master, self._drain_terminal)

    def _close_terminal(self):
        from . import shared_pty
        if self.master is not None:
            if self._hung_up() and not self._terminal_done:
                self._log_terminal_closed("closed_by_host")
            self._terminal_reset()
            if self.loop:
                self.loop.remove_reader(self.master)
            os.close(self.master)
            self.master = None
        if isinstance(self.native, shared_pty.Terminal):
            self.native.close()
        self.native = None

    def _drain_terminal(self):
        # Keep only the bounded visible surface for native-modal detection; hooks own turns.
        try:
            data = os.read(self.master, 65536)
        except (BlockingIOError, InterruptedError):
            self._pause_terminal(TERMINAL_PAUSE)       # readable a moment ago, nothing now: not an end
            return
        except OSError as e:
            if e.errno != errno.EIO:
                self._terminal_unusable(e)
                return
            data = b""
        if not data:                                   # EIO (Linux) / empty (macOS): nobody holds the other end now
            self._terminal_hangup()
            return
        if getattr(self, "_hangup_at", None) is not None:
            self._terminal_reset()
        self.menu_desk.surface.feed(data)

    # vr-cloud-drain-terminal-1222: one read without data used to end the screen for good, with no record.
    def _terminal_reset(self):
        if self._drain_timer is not None:
            self._drain_timer.cancel()
        self._drain_timer = self._hangup_at = self._hangup_last = None
        self._hangups = 0
        self._terminal_done = self._terminal_waiting = False

    def _pause_terminal(self, delay):
        """Stop watching for `delay`, then watch again: a level-triggered fd with nothing to read must not spin the loop."""
        if self.loop is None or self.master is None:
            return
        self.loop.remove_reader(self.master)
        if self._drain_timer is not None:
            self._drain_timer.cancel()
        self._drain_timer = self.loop.call_later(delay, self._resume_terminal)

    def _resume_terminal(self):
        self._drain_timer = None
        if self.master is not None:
            try:
                self.loop.add_reader(self.master, self._drain_terminal)
            except (OSError, ValueError) as e:
                self._terminal_unusable(e)

    def _hung_up(self):
        # Opened again without a word: no read tells us, the next look just finds nothing — so an old hangup expires.
        return self._hangup_last is not None and time.monotonic() - self._hangup_last < 3 * TERMINAL_PAUSE_MAX

    def _terminal_hangup(self):
        """No process holds the terminal. While ours is alive it may open it again; once it has exited this is the end and
        `observe` → `attach` reconnects."""
        now = time.monotonic()
        if not self._hung_up():
            self._terminal_reset()
            self._hangup_at = now
        self._hangup_last = now
        if self.native is None or self.native.returncode is not None:
            self._terminal_done = True
            if self.loop:
                self.loop.remove_reader(self.master)
            self._log_terminal_closed("process_exited")
            return
        if not self._terminal_waiting and now - self._hangup_at >= TERMINAL_WAIT_LOG_S:
            self._terminal_waiting = True
            self.host.st.log("shared_terminal_waiting", agent=self.kind, reason="hangup", waited_s=round(now - self._hangup_at, 1))
        self._pause_terminal(min(TERMINAL_PAUSE_MAX, TERMINAL_PAUSE * 2 ** min(self._hangups, 8)))
        self._hangups += 1

    def _terminal_unusable(self, error):
        """This descriptor is dead for good. When the managed terminal's helper still owns the live process it can hand out
        another one: `observe` asks for it."""
        from . import shared_pty
        self._log_terminal_closed("descriptor_unusable", error)
        master, self.master = self.master, None
        self._terminal_reset()
        if self.loop:
            with contextlib.suppress(OSError, ValueError):
                self.loop.remove_reader(master)
        with contextlib.suppress(OSError):
            os.close(master)
        if isinstance(self.native, shared_pty.Terminal) and self.native.returncode is None:
            self.native.close()
            self.native = None
            self._readopt_at = time.monotonic()

    def _log_terminal_closed(self, reason, error=None):
        code = getattr(error, "errno", None)
        self.host.st.log("shared_terminal_closed", agent=self.kind, reason=reason,
                         errno=errno.errorcode.get(code, code) if code else type(error).__name__ if error else None,
                         waited_s=round(time.monotonic() - self._hangup_at, 1) if self._hung_up() else 0)

    async def _readopt_terminal(self):
        if self._readopt_at is None or time.monotonic() < self._readopt_at:
            return
        async with self.attach_lock:
            if self.session is not None and self.native is None:
                await self._adopt_terminal(self.session)
                if self.native is None:
                    self._readopt_at = time.monotonic() + 5
                    return
            self._readopt_at = None

    def is_down(self):
        return self.failed_start

    def readiness(self):
        ready = self.session is not None and not self.failed_start and not self._observe_down
        return {"ready": ready, "code": "attached" if ready else "session_disconnected"}

    async def command(self, name, arg):
        from .slash import Result, HELP
        if name == "help":
            return Result(HELP + pick(getattr(self.host, "lang", "zh"), "\n共享 Claude：clear/compact 等当前回合结束后执行；成功以原生回执确认。", "\nShared Claude waits for the desktop turn and confirms native receipts."), "info")
        if name in ("context", "usage", "status", "cost", "model") and not arg:
            from . import claude_statusline
            m = await self._fresh_native()
            self.meter(**m)
            if name == "context":
                c = m.get("ctx") or {}
                return Result((pick(getattr(self.host, "lang", "zh"), "上下文：", "Context: ") + (str(c['pct']) + '%' if c.get('pct') is not None else pick(getattr(self.host, "lang", "zh"), "—（等待原生读数）", "— (awaiting native measurement)"))), "info")
            if name == "usage":
                return Result("5h: " + (str(m['h5']['pct']) + '%' if m.get('h5') else "—") + " · week: " + (str(m['week']['pct']) + '%' if m.get('week') else "—"), "info")
            if name == "cost":
                # Use the native session total for cost.
                usd = await asyncio.to_thread(claude_statusline.cost, self.host.st.root, (self.session or {}).get("sessionId"))
                if usd is None:
                    return Result("花费 / Cost: —（原生状态栏还没有本会话读数；开启 agentj config claude-statusline on / no native reading yet）", "info")
                return Result(f"花费 / Cost: ${usd:.2f}（本会话，Claude Code 原生状态栏读数 / this session, Claude Code's own status line）", "info")
            if name == "model":
                from . import shared_modelswitch as ms
                await self.refresh_models()
                names = " · ".join(dict.fromkeys(m_["id"] for m_ in self.models_cache)) or "opus · sonnet · fable · haiku"
                # Publish the native picker rows and the owner default.
                cur = self.cur_model()
                rows = [{"id": m_["id"], "name": m_.get("name") or m_["id"], "cur": m_["id"] == cur} for m_ in self.models_cache]
                d = next((r[len("Default ("):-1] for r in self._picker_rows() if r.startswith("Default (") and r.endswith(")")
                          and re.search(r"\d", r)), None)
                if not d or ms.key_of(d) not in {row["id"] for row in rows}:
                    rows.append({"id": "default", "name": pick(getattr(self.host, "lang", "zh"), "默认（" + (d or "你自己的默认模型") + "）",
                                                           "Default (" + (d or "your own default model") + ")"), "cur": False})
                return Result("Claude · " + str(m.get('model_name') or m.get('model') or '—') + " · " + str(m.get('effort') or '—')
                              + " · " + self.state.status + "\n/model <" + names + "|default> [" + "|".join(ms.EFFORTS) + "]", "info",
                              models=rows[:40])
            return Result("Claude · " + str(m.get('model_name') or m.get('model') or '—') + " · " + self.state.status, "info")
        if name == "model":
            return await self._model_command(arg)
        if name not in ("clear", "compact") or (name == "clear" and arg) or any(c in arg for c in '\r\n\x1b\x00'):
            return Result("此控制没有执行：共享终端没有可验证的接口；请在终端运行。 / Not executed: no verified shared control receipt; run it in the terminal.", "refused")
        if self.session is None and not await self.attach():
            return Result(pick(getattr(self.host, "lang", "zh"), "没清成：Claude 会话未连接", "No change: Claude session unavailable"), "error")
        # The phone queue already serializes phone turns. Also wait for DESKTOP turns, which do not occupy that queue.
        # A control is typed only while _control_ready holds, including retries after a signed menu choice.
        import time
        started = time.monotonic()
        deadline = started + DESKTOP_IDLE_WAIT
        warned = noted = False
        prepped = False
        shown = unknown = None

        def live_row(a):
            try:
                return native_advisory.registry(a)
            except (OSError, ValueError, TypeError, KeyError):
                return None
        while True:
            go, why, reg = await self._control_ready()
            if why == "cancelled":
                return Result(pick(getattr(self.host, "lang", "zh"), "已取消，未发送控制。", "Cancelled; control not sent."), "error")
            if why == "offline":
                return Result(pick(getattr(self.host, "lang", "zh"), "没清成：所选桌面会话已离线", "No change: selected desktop session offline"), "error")
            if why == "lock":
                return Result("没执行：模型切换正在进行，稍后再试。 / Not sent: a model switch is in progress.", "error")
            if go:
                if name == "compact" and not prepped and not handoff.fresh(self.turn_began_at):
                    prepped = True
                    await self._handoff_prep()
                    if getattr(self, "_prep_unaccepted", False):   # 0378 Q1: a native that cannot dequeue — not 300 s of it
                        return Result(native_advisory.unaccepted_text(self, name), "error")
                    noted = False
                    continue
                if why != "idle":
                    self.host.st.log("shared_control_background", cmd=name, why=why, tasks=len(self.bg_live), registry=str(reg)[:12])
                break
            if not native_advisory.unknown_wait(self, reg):
                unknown = None
            elif unknown is None:
                unknown = time.monotonic()
            elif time.monotonic() - unknown >= native_advisory.STUCK_WAITING_S:
                # 0378 Q2: a dialog nobody has a card for — end the control and free the queue, not 30 minutes of 「等…」
                self.host.st.log("shared_control_unaccepted", cmd=name, stage="gate", registry="waiting",
                                 waiting_for=native_advisory.waiting_for(live_row(self)), menu=None, level="warning")
                return Result(native_advisory.blocked_text(self, name), "error")
            detail = self._wait_detail(name, why)
            if not noted or detail != shown:
                if detail is None:
                    self.host.cmd_waiting(self.cur_cmd)
                else:
                    self.host.cmd_waiting(self.cur_cmd, detail)
                noted, shown = True, detail
            if not warned and time.monotonic() - started >= CONTROL_WARN_S:
                self.host.st.log("shared_control_wait_warning", cmd=name, seconds=30, why=why, tasks=len(self.bg_live), level="warning")
                warned = True
            if time.monotonic() >= deadline:
                if why == "fg" and time.monotonic() - self.main_seen_at < ACTIVE_TURN_S:
                    deadline = time.monotonic() + ACTIVE_EXTEND_S   # 0311: the turn is still working — keep the control queued
                else:
                    self.host.st.log("shared_control_timeout", cmd=name, why=why, tasks=len(self.bg_live), registry=str(reg)[:12])
                    return Result(self._wait_timeout(name, why), "error")
            await asyncio.sleep(.1)
        if self.cur_cmd is not None:
            self.cur_cmd.native_started = True
            self.host.hist_update(self.cur_cmd.turn, card={"cmd": name, "control_pending": True})
        self.control_ack.clear()
        self.control_accepted.clear()
        self.control_name = name
        lang = getattr(self.host, "lang", "zh")
        act = pick(lang, {"compact": "压缩", "clear": "清空"}[name], {"compact": "compacting", "clear": "clearing"}[name])
        try:
            text = '/' + name + (' ' + arg if arg else '')
            target = native_advisory.pty_identity(self)
            atomic = target is not None and native_advisory.single_chunk(self.session)

            async def typed():
                self._control_sent = (text, time.monotonic())
                if atomic:
                    os.write(self.master, text.encode() + b'\r')
                    why = 'sent'
                elif target is not None:
                    os.write(self.master, text.encode())
                    await asyncio.sleep(.1)
                    if not (await self._control_ready())[0] or native_advisory.pty_identity(self) != target:
                        return 'control_changed'
                    os.write(self.master, b'\r')
                    why = 'sent'
                else:
                    from .shared_controls import send
                    why = await asyncio.to_thread(send, self.session, text)
                if why == 'sent':
                    self.host.st.log("shared_control_sent", cmd=name, transport="pty" if target is not None else "herdr")
                return why
            sent_at = time.monotonic()
            why = await typed()
            from . import shared_controls
            self.no_route = why in shared_controls.NO_BINARY and (self.session or {}).get('sessionId')
            if why != 'sent':
                self.host.st.log("shared_control_failed", command=name, reason=why)
                return Result(shared_controls.failed(lang, name, why), "error")
            # 0378: acceptance (the native started on it) is its own, short wait; completion keeps CONTROL_WAIT. The dialog
            # that swallowed a control used to cost ten silent minutes and the messages queued behind it.
            if not (self.control_accepted.is_set() or self.control_ack.is_set()):
                self.host.cmd_waiting(self.cur_cmd, pick(lang, f"已发给主会话，等它开始{act}…", f"Sent to the main session; waiting for it to start {act}…"))
            retried, limit = False, time.monotonic() + min(native_advisory.CONTROL_ACCEPT_WAIT, CONTROL_WAIT)
            desk, menu_shown = self.menu_desk, None

            def closed_since():
                # the recognised advisory (dismissed by us) or — 0311 — a native menu the owner answered on the phone
                return max(getattr(self, "_advisory_closed", 0), getattr(desk, "closed_at", 0) or 0)
            while not (self.control_accepted.is_set() or self.control_ack.is_set()):
                left = limit - time.monotonic()
                if left <= 0:
                    await self.menu_desk.poll()
                    # 0311: a native menu took the keys and its card is in front of the owner (even under 全放行): the
                    # control stays queued until the owner answers it (bounded as the idle wait is), then is typed once more
                    if (atomic and not retried and getattr(desk, "current", None) and session_stuck._card_live(desk)
                            and time.monotonic() < started + DESKTOP_IDLE_WAIT and not (self.halting or self.host.stopped() is True)):
                        q = self._wait_detail(name, "menu")
                        if q != menu_shown:
                            self.host.cmd_waiting(self.cur_cmd, q)
                            menu_shown = q
                        limit = time.monotonic() + .5
                        continue
                    if retried or not atomic or closed_since() <= sent_at:
                        break
                if atomic and not retried and closed_since() > sent_at:
                    # one retry, only because the recognised advisory / an answered native menu took the keys and has
                    # left the screen since
                    retried = True
                    if (getattr(desk, "closed_at", 0) or 0) > (getattr(self, "_settle_at", None) or 0):
                        self._settle_at = desk.closed_at
                    while not native_advisory.settled(self) and not (self.halting or self.host.stopped() is True):
                        await asyncio.sleep(.1)
                    if self.control_accepted.is_set() or self.control_ack.is_set():
                        continue
                    # security F1: the same preconditions as the first typing, read now — a turn that started when the
                    # dialog closed may be at a permission box, and this Enter must never reach it. Not ready → nothing typed.
                    if not (await self._control_ready())[0] or self.control_accepted.is_set() or self.control_ack.is_set():
                        break
                    if native_advisory.pty_identity(self) != target or await typed() != 'sent':
                        break
                    limit = time.monotonic() + min(native_advisory.CONTROL_ACCEPT_WAIT, CONTROL_WAIT)
                    continue
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.control_accepted.wait(), min(max(left, .01), .5))
            if not (self.control_accepted.is_set() or self.control_ack.is_set()):
                row = await asyncio.to_thread(native_advisory.registry, self) or {}
                menu = getattr(self.menu_desk, "current", None)
                self.host.st.log("shared_control_unaccepted", cmd=name, registry=str(row.get("status"))[:12],
                                 waiting_for=native_advisory.waiting_for(row),
                                 menu=menu.get("kind") if isinstance(menu, dict) else None, level="warning")
                return Result(native_advisory.unaccepted_text(self, name), "error")
            if not (self.halting or self.host.stopped() is True):
                self.host.st.log("shared_control_accepted", cmd=name, ms=int((time.monotonic() - sent_at) * 1000))
                if not self.control_ack.is_set():
                    self.host.cmd_waiting(self.cur_cmd, pick(lang, f"主会话正在{act}…", f"The main session is {act}…"))
            try:
                await asyncio.wait_for(self.control_ack.wait(), CONTROL_WAIT)
            except asyncio.TimeoutError:
                return Result(pick(getattr(self.host, "lang", "zh"), "没清成：未收到原生回执，结果未确认；请核实桌面，勿重复发送。", "No confirmed change: native receipt timeout; check desktop before retrying."), "error")
            if self.halting or self.host.stopped() is True:
                return Result(pick(getattr(self.host, "lang", "zh"), "控制结果尚未确认，已停止等待；请核实Agent J 主机。", "Control unconfirmed; waiting stopped, check the desktop."), "error")
            self.host.st.log("shared_control_done", cmd=name, ms=int((time.monotonic() - sent_at) * 1000))
            self.read_statusline()
            if name == 'clear' and not self.clear_history_ok:
                return Result(pick(getattr(self.host, "lang", "zh"), "桌面已清空，但手机历史归档失败，旧页仍保留；请检查本机磁盘。", "Desktop cleared, but phone history archive failed; check local disk."), "error")
            return Result("", sep=name == 'clear')
        finally:
            self.control_name = None

    async def _control_ready(self):
        """→ (go, why, registry status): every precondition for typing a control, read now. One place for the first typing
        and the retry (security F1). why: idle · bg · quiet (go) · fg · menu · settle · lock · cancelled · offline."""
        if self.halting or self.host.stopped() is True or getattr(self.cur_cmd, "cancelled", False):
            return False, "cancelled", None
        if not self.session:
            return False, "offline", None
        ident = native_advisory.session_identity(self.session)
        await self.menu_desk.poll()             # handles the autocompact offer on our own pty
        if native_advisory.session_identity(self.session) != ident or self.menu_desk.stopping:
            return False, "offline", None
        live = claude_sessions(self.cfg['dir'], ident[0])
        if not live or native_advisory.session_identity(live[0]) != ident:
            return False, "offline", None
        reg = live[0].get('status')
        self.validate_session(reg)
        go, why = self._control_gate(reg)
        if go and not native_advisory.settled(self):
            go, why = False, "settle"           # 0378: idle must hold CONTROL_SETTLE_S past the turn end (dialog race)
        if go and (self.state.status != "idle" or self.native_turn or self.phone_turn):
            go, why = False, "fg"
        if go and self.native_lock.locked():
            go, why = False, "lock"
        if go and (self.halting or self.host.stopped() is True or getattr(self.cur_cmd, "cancelled", False)):
            go, why = False, "cancelled"
        return go, why, reg

    def _control_echo(self, text) -> bool:
        import time
        sent = getattr(self, "_control_sent", None)
        if sent and time.monotonic() - sent[1] < CONTROL_WAIT and text.strip() == sent[0]:
            self._control_sent = None
            return True

    EFFORTS = CLAUDE_EFFORTS
    MODEL_FIRST = 8.0           # seconds a phone message waits for a queued switch that is not under way yet
    MODEL_WATCH = 20.0          # seconds to wait for the status line to report the switched model / effort
    MODEL_TTL = 15 * 60         # a switch the desktop never became idle for is dropped (Relay's PENDING_TTL)

    def passthrough(self, name):
        # Relay parity: any other /name reaches the owner's session as their own text (its skills decide, e.g. a
        # self-slash skill); built-in controls above never do. Host commands were handled before this point.
        return bool(name) and name not in __import__("agentj.slash", fromlist=["x"]).WHITELIST + ("undo_clear",)

    def _read_native(self):
        from . import claude_statusline
        try:
            act = self.transcript.stat().st_mtime
        except (AttributeError, OSError):
            act = None
        m = claude_statusline.read(self.host.st.root, (self.session or {}).get("sessionId"), self.compacted_at, act)
        using = None
        with contextlib.suppress(Exception):
            from .quota import session_account
            using = session_account(self.host.st.root, self.session)
        return versioned(fresher_quota(self.host.st.root, m, using))

    def _native(self):

        from . import diskq
        if diskq.on_loop():
            cached = getattr(self, "_native_last", None)
            return dict(cached) if cached else {}
        m = self._read_native()
        self._native_last = m
        return dict(m)

    async def _fresh_native(self):
        of = self.session
        m = await asyncio.to_thread(self._read_native)
        if of is not self.session:
            return {}                    # read for the session the phone has just left: never shown as this one's
        self._native_last = m
        return dict(m)

    def cur_model(self):
        return self._key(self._native())

    @staticmethod
    def _key(n):
        from .shared_modelswitch import key_of
        return key_of(n.get("model_name"))

    def cur_effort(self):
        e = self._native().get("effort")
        return e if e in CLAUDE_EFFORTS else None

    def _picker_rows(self):
        if self.picker_rows is None:
            try:
                rows = json.loads((Path(self.host.st.root) / "claude-picker-rows.json").read_text())
                # Use legacy rows only when newer family aliases are unavailable.
                rows = rows.get("rows") if isinstance(rows, dict) and rows.get("v") == 2 else rows if isinstance(rows, list) \
                    and all(re.search(r"\d", r) or r.startswith("Default") for r in rows if isinstance(r, str)) else []
                self.picker_rows = rows if isinstance(rows, list) and all(isinstance(r, str) for r in rows) else []
            except (OSError, ValueError, TypeError):
                self.picker_rows = []
        return self.picker_rows

    def learn_picker_rows(self, rows):

        rows = [r for r in rows or [] if isinstance(r, str) and len(r) <= 64
                and re.fullmatch(r"(?:Default \()?(?:Opus|Sonnet|Fable|Haiku)\b[\w .()-]{0,48}|Default \(recommended\)", r)][:40]
        if not rows or rows == self.picker_rows:
            return
        self.picker_rows = rows
        with contextlib.suppress(OSError, AttributeError, TypeError):
            self.host.st.write_private(Path(self.host.st.root) / "claude-picker-rows.json", json.dumps({"v": 2, "rows": rows}).encode())

    async def refresh_models(self):

        from . import shared_modelswitch as ms
        learned = [r for r in self._picker_rows() if not r.startswith("Default")]
        await self._fresh_native()
        cur, native = self.cur_model(), self._native().get("model_name")
        # Until a real picker is seen, only the measured running model can honestly be offered.
        cache = list({ms.slug(r): {"id": ms.slug(r), "name": r, "efforts": list(ms.EFFORTS)} for r in learned}.values())
        if cur and cur not in {m["id"] for m in cache}:
            cache.insert(0, {"id": cur, "name": native, "efforts": list(ms.EFFORTS)})
        # The picker lists one version per family; the others are switched to by their full id. Only on a Claude service: what
        # runs now says so, or (nothing measured yet) the picker did. A cloud channel spells ids its own way: nothing is guessed.
        if not claude_channel(self._native().get("model")) and any(ms._VERSIONED.match(r) for r in ([native] if native else learned)):
            have = {m["id"] for m in cache}
            cache += [{"id": k, "name": ms.id_name(v), "efforts": list(ms.EFFORTS)} for k, v in ms.full_ids().items() if k not in have]
        self.models_cache = [{**m, "name": native} if m["id"] == cur and native else m for m in cache][:40]

    async def model_set(self, d):
        from . import shared_modelswitch as ms
        self.model_ask = False
        why = await self._model_label_set(d)
        if why == "blocked" and self.model_ask:           # its card is on the phone: the label's fixed words do not say so
            self.host.agent_notice(self._blocked_text(self.model_ask))
        now, last = time.monotonic(), getattr(self, "_model_refused", None)
        if why in ms.WHY and not (last and last[0] == why and now - last[1] < 60):
            # The label's toast has only fixed words: the reason and the next step are said in the conversation, once, not per tap.
            self._model_refused = (why, now)
            self.host.agent_notice(ms.why_text(getattr(self.host, "lang", "zh"), why))
        return why

    async def _model_label_set(self, d):
        # Old phones may submit a family alias removed from the deduplicated current catalogue.
        from . import shared_modelswitch as ms
        model = d.get("model")
        if isinstance(model, str):
            await self.refresh_models()
            if model not in {row["id"] for row in self.models_cache}:
                resolved = ms.resolve(model, self._picker_rows())
                if resolved in {row["id"] for row in self.models_cache}:
                    d = {**d, "model": resolved}
                elif model in {ms.slug(row) for row in ms.LEGACY}:
                    effort = d.get("effort")
                    if effort is not None and effort not in ms.EFFORTS:
                        return "unknown_effort"
                    return await self.apply_model(model, effort)
        return await super().model_set(d)

    def _blocked_text(self, ask):
        """Claude Code has a question open. `ask`: this very switch opened it ("Switch model?"); "effort" = the effort waits for it."""
        lang = getattr(self.host, "lang", "zh")
        if not ask:
            return pick(lang, "没切换：Claude Code 正开着一个对话框。请先处理那个对话框，再从手机发一次 /model。",
                        "Not switched: Claude Code has a dialog open. Answer it first, then send /model again.")
        return pick(lang, "还差一步：Claude Code 要你确认换型号，请在弹出的卡片上点「Yes, switch to …」。",
                    "One more step: Claude Code asks you to confirm the model. Tap “Yes, switch to …” on the card.") + (
                        pick(lang, "换好后请再发一次 /model 设思考强度。", " Then send /model again to set the effort.") if ask == "effort" else "")

    async def _offer_update(self):
        """The conversation still runs an older Claude Code than the one installed: say so, with a button where one can do it."""
        from . import binaries, phone_restart
        row = await asyncio.to_thread(native_advisory.registry, self) or {}
        exe = await asyncio.to_thread(binaries.claude_for, row.get("version"), _bin("AGENTJ_CLAUDE_BIN", "claude"))
        new, old = exe and binaries.claude_version(exe), re.match(r"(\d+)\.(\d+)\.(\d+)$", str(row.get("version")))
        if not new or not old or new <= tuple(map(int, old.groups())):
            return False
        lang, new = getattr(self.host, "lang", "zh"), ".".join(map(str, new))
        said = pick(lang, f"先更新会话：这段对话还在用 Claude Code {old[0]}，Agent J 主机上已有 {new}。",
                    f"Update the conversation first: it still runs Claude Code {old[0]}, and {new} is installed.")
        if phone_restart.terminal_restart_required(self):
            self.host.agent_notice(said + pick(lang, "请在 Agent J 主机上退出这个 Claude Code 窗口，再运行 `claude --continue`，然后从手机再发一次 /model。",
                                               "On the computer exit this Claude Code window, run `claude --continue`, then send /model again."))
        else:
            self.host.agent_recovery_notice(said + pick(lang, "点下方按钮重启，对话会保留，然后再发一次 /model。",
                                                        "Tap the button below to restart it; the conversation is kept. Then send /model again."))
        return True

    async def apply_model(self, model, effort, default=False, alias=None):

        from . import shared_modelswitch as ms
        if self.session is None and not await self.attach():
            return "no_session"
        if default:
            # Long press: the picker's Default row (the owner's own default model), session-only; plus the configured effort.
            m, e = "default", self.cfg.get("effort") if self.cfg.get("effort") in ms.EFFORTS else None
        else:
            await self._fresh_native()
            m, e = model or self.cur_model(), effort
            if m is None or not ms.valid_id(m):
                return "no_reading"   # current model unknown (no status line): an effort-only change has no row
            # Versioned IDs compare exactly. Bare names follow the picker alias.
            # So a typed "opus" always asks the picker: after a Claude Code update it may mean a newer version than the running one.
            if m == self.cur_model() and (e is None or e == self.cur_effort()) and not alias:
                self.model_pending = None
                self.read_statusline()
                return None
        return await self._model_apply(m, e, alias)

    async def _model_way(self):
        """The terminal this session really runs in → (Own | None, the reason when neither it nor Herdr can be used). Agent J's
        own terminal is asked first: with Herdr installed too, a pane id inherited from it would name somebody else's window."""
        from . import shared_modelswitch as ms
        if not native_advisory.owned(self):
            with contextlib.suppress(OSError, ValueError):
                await self._adopt_terminal(self.session)     # ours, but not taken over again (yet) after a serve restart
        if native_advisory.owned(self):
            return ms.Own(self, asyncio.get_running_loop()), None
        saved = self.host.st.agent_session(self.kind + OWN_NATIVE)
        return None, "detached" if isinstance(saved, str) and saved == self.session.get("sessionId") else None

    async def _model_settle(self, own):
        """The turn is over and the session about to say so (CONTROL_SETTLE_S, a registry written late): wait for that instead
        of queueing a switch in a session that is idle. Never for a turn or background work."""
        end = time.monotonic() + native_advisory.CONTROL_SETTLE_S + 1.5
        while (own._status() == "working" and self.state.status == "idle" and not self.native_turn and not self.phone_turn
               and not self.bg_live and not self.halting and time.monotonic() < end):
            await asyncio.sleep(.1)

    def _model_retry(self):
        """Try the queued switch now, if it is due and the session looks idle."""
        if self.model_pending and time.time() >= self.model_pending.get("next", 0) \
                and self.state.status == "idle" and not self.phone_turn and not self.native_lock.locked() \
                and (self._pending_task is None or self._pending_task.done()):
            self._pending_task = asyncio.create_task(self._apply_pending())

    async def _model_first(self):
        """A message sent after a switch is meant for the new model: a switch under way or due is let through first. Not for
        ever: behind a running desktop turn or a half-written line there it goes on, and _model_old says so."""
        end, limit, asked = time.monotonic() + self.MODEL_FIRST, time.monotonic() + 90, self.model_pending
        if asked:
            asked["next"] = 0                   # look again now, not at the next tick
        while (self.model_pending or self.native_lock.locked()) and not self.halting and self.host.stopped() is not True:
            now = time.monotonic()
            if now >= limit or not self.native_lock.locked() and (now >= end or self.state.status != "idle" or self.native_turn):
                return
            if self.model_pending is not asked and not self.native_lock.locked() and (self.model_pending or {}).get("why") == "input_not_empty":
                return                          # looked again just now: the words at the computer are still there
            self._model_retry()
            await asyncio.sleep(.05)

    def _model_old(self):
        """This message runs before the queued switch: say which model answers it."""
        p = self.model_pending
        if not p:
            return
        lang = getattr(self.host, "lang", "zh")
        names = {"default": pick(lang, "默认模型", "the default model"), **{m["id"]: m["name"] for m in self.models_cache}}
        cur, new = self.cur_model(), p["model"]
        want = " · ".join(x for x in (names.get(new) or new, p["effort"]) if x)
        now = " · ".join(x for x in (names.get(cur) or cur, self.cur_effort() if p["effort"] else None) if x) or pick(lang, "原来的模型", "the previous model")
        draft = p.get("why") == "input_not_empty"
        self.host.st.log("shared_model", result="message_first", model=new, effort=p["effort"])
        self.host.agent_notice(pick(lang, f"这条消息仍由 {now} 回答：切到 {want} 还在排队，"
                                    + ("Agent J 主机上那个输入框里有没发出的字，清掉或发出后就切。" if draft else "空下来就切。"),
                                    f"This message is still answered by {now}: the switch to {want} is waiting "
                                    + ("until the unsent text in the input box on the computer is sent or cleared." if draft
                                       else "until the session is free.")))

    async def _model_stop(self):
        """A switch cut off by a stop: no half-open model picker stays in a terminal that outlives us, no new default either."""
        from . import shared_modelswitch as ms
        if self.native_lock.locked() and native_advisory.owned(self) and ms.picker_open(self.menu_desk.surface.text()):
            with contextlib.suppress(OSError):
                os.write(self.master, b"\x1b")
        if not self.model_guard.clear:
            await asyncio.to_thread(self.model_guard.restore)

    async def _model_apply(self, model, effort, alias=None):
        from . import shared_modelswitch as ms
        import time
        if self.native_lock.locked() or self.state.status != "idle" or self.phone_turn:
            self.model_pending = {"model": model, "effort": effort, "at": time.time(), "alias": alias}
            self.host.st.log("shared_model", result="queued", model=model, effort=effort)
            return "queued"
        async with self.native_lock:
            started, mine = time.time(), self.model_pending     # one asked for while this one runs is newer: it stays queued
            own, detached = await self._model_way()
            if own is not None:
                await self._model_settle(own)
            guard = None if claude_channel((await self._fresh_native()).get("model")) else self.model_guard     # None: the picker only, no id is typed
            res = await asyncio.to_thread(ms.apply, self.session, model, effort, guard=guard, alias=alias, own=own)
            self.host.st.log("shared_model", result=res["result"], reason=res.get("why"), model=model, effort=effort,
                             transport="pty" if own is not None else "herdr", identity_session=(self.session or {}).get("sessionId"))
            if res.get("rows"):
                self.learn_picker_rows(res["rows"])
            if res["result"] == ms.BUSY:
                if self.model_pending is not mine:
                    return "queued"
                self.model_pending = {"model": model, "effort": effort, "at": started, "alias": alias, "next": time.time() + 2,
                                      "why": res.get("why")}
                return "queued"
            if self.model_pending is mine:
                self.model_pending = None
            self.model_ask = res.get("why") == "model_confirmation" and ("effort" if res.get("direct") and effort else "model")
            if res["result"] == ms.BLOCKED:
                return "blocked"
            if res["result"] == ms.GONE:
                return "own_gone" if own is not None else "herdr_gone"
            if res["result"] in (ms.NO_PANE, ms.UNAVAILABLE):
                return detached or (res["why"] if res.get("why") in ms.WHY else "no_pane")
            if res["result"] != ms.SENT:
                return "row_missing" if res.get("why") == "row_missing" else "failed"
            ok = await self._model_confirm(res.get("picked") or model, effort, started)
        self.host.st.log("shared_model", result="confirmed" if ok else "unconfirmed", model=model, effort=effort)
        await self.refresh_models()
        return None if ok else "unconfirmed"

    async def _model_confirm(self, model, effort, started):
        from .shared_modelswitch import key_of, matches
        import time
        deadline = time.monotonic() + self.MODEL_WATCH
        while True:
            n = await self._fresh_native()
            fresh = (n.get("source_at") or 0) >= started
            hit = (model == "default" and fresh) or matches(model, self._key(n))
            if hit and (effort is None or n.get("effort") == effort):
                self.meter(**n)
                return True
            if time.monotonic() >= deadline or self.halting:
                self.meter(**n)       # the pill settles on native truth, never on what we typed
                return False
            await asyncio.sleep(.5)

    async def _apply_pending(self):
        from . import shared_modelswitch as ms
        import time
        p = self.model_pending
        if not p:
            return
        if time.time() - p["at"] > self.MODEL_TTL:
            self.model_pending = None
            self.host.st.log("shared_model", result="expired", model=p["model"], effort=p["effort"])
            self.host.agent_notice(pick(getattr(self.host, "lang", "zh"), "没切成：等了 15 分钟都没轮到，这次切换已取消，仍用原来的模型。需要的话请再切一次。",
                                        "Not switched: it waited 15 minutes without a free moment and was cancelled; the model is unchanged. Switch again if you still want it."))
            return
        why = await self._model_apply(p["model"], p["effort"], p.get("alias"))
        if why == "queued":
            if self.model_pending and (self.model_pending["model"], self.model_pending["effort"]) == (p["model"], p["effort"]):
                self.model_pending = {**self.model_pending, "at": p["at"]}
            return
        changed = getattr(self.host, "models_changed", None)
        if changed:
            changed()
        if why is not None:
            self.host.agent_notice(ms.why_text(getattr(self.host, "lang", "zh"), why) if why in ms.WHY
                                   else self._blocked_text(self.model_ask) if why == "blocked" else humane.of(self, "shared.model_unconfirmed", why=why))

    async def _model_command(self, arg):

        from . import shared_modelswitch as ms
        from .slash import Result
        if any(c in arg for c in '\r\n\x1b\x00'):
            return Result("没执行：参数无效。 / Not executed: invalid argument.", "refused")
        words = arg.split()
        rows = self._picker_rows()
        model = effort = alias = None
        if len(words) == 1 and words[0].lower() in ms.EFFORTS:
            effort = words[0].lower()
        else:
            if words and words[-1].lower() in ms.EFFORTS + ("ultracode",):
                effort = words.pop().lower()
            model = ms.resolve(" ".join(words), rows) if words else None
            alias = words[0].lower() if len(words) == 1 and words[0].lower() in ms.FAMILIES else None
            if effort == "ultracode":
                return Result("没执行：ultracode 不是思考强度。 / ultracode is not an effort level.", "refused")
            if model is None:
                known = " ".join(dict.fromkeys(ms.slug(r) for r in (rows or ms.LEGACY) if not r.startswith("Default")))
                return Result("没执行：不认识的模型。可用：" + known + " default（也可写 opus / sonnet / fable / haiku）。 / Unknown model.", "refused")
        self.model_ask = False
        why = await (self.apply_model(None, None, default=True) if model == "default" and effort is None else self.apply_model(model, effort, alias=alias))
        n = await self._fresh_native()
        now = str(n.get("model_name") or "—") + " · " + str(n.get("effort") or "—")
        if why is None:
            return Result(humane.of(self, "shared.model_ok", reading=now), "ok")
        if why == "blocked":
            return Result(self._blocked_text(self.model_ask), "info" if self.model_ask else "error")
        if why in ("row_missing", "unconfirmed", "failed"):
            await self._offer_update()
        if why == "queued":
            return Result(humane.of(self, "shared.model_queued"), "info")
        if why == "row_missing":
            return Result(pick(getattr(self.host, "lang", "zh"), "没切成：Claude Code 的模型列表里没有这个选项，当前显示 " + now + "。请重新打开模型列表后重试。", "Not switched: Claude Code does not list this option. Currently displayed: " + now + ". Reopen the model list and retry."), "error")
        if why == "unconfirmed":
            return Result(pick(getattr(self.host, "lang", "zh"), "没切成：Claude Code 还没确认这个选项，当前显示 " + now + "。请重试；若仍失败，打开网页终端核对模型列表。", "Switch not confirmed by Claude Code. Currently displayed: " + now + ". Retry; if it fails again, open the web terminal to check available models."), "error")
        if why in ms.WHY:
            return Result(ms.why_text(getattr(self.host, "lang", "zh"), why), "error")
        return Result("没切换（" + why + "）：当前实际 " + now + "。 / Not switched.", "error")

    async def attach(self, allow_start=True):
        async with self.attach_lock:
            return await self._attach_selected(allow_start)

    def _alive(self, session) -> bool:
        return any(d["pid"] == session.get("pid") for d in claude_sessions(self.cfg["dir"]))

    def _lost(self):
        from . import continuation
        continuation.process_gone(self)

        if self.session is not None:
            self.lost_started = int(self.session.get("startedAt") or 0)
            self.host.st.log("shared_lost", agent="claude", session=str(self.session.get("sessionId", ""))[:8])
        if not self._ended_by_stop():
            sid = (self.session or {}).get("sessionId")
            if isinstance(sid, str):
                OWNER_ENDED.add(sid)
            native = self.native
            if not (native is not None and native.pid == (self.session or {}).get("pid") and native.returncode is None):
                self._mark_own(None)
        self._clear_texts()
        self.session = None

    def _ended_by_stop(self) -> bool:
        stopping = getattr(self.host, "stopping", None)
        if callable(getattr(stopping, "is_set", None)) and stopping.is_set() is True:
            return True
        native, pid = self.native, (self.session or {}).get("pid")
        if native is None or pid != native.pid:
            return False
        rc = native.returncode
        return isinstance(rc, int) and (rc < 0 or rc in STOP_EXITS)

    def _mark_own(self, sid, pid=None):
        native = self.native
        own = sid if sid and native is not None and native.returncode is None and pid == native.pid else None
        with contextlib.suppress(OSError, TypeError, ValueError):
            if own or self.host.st.agent_session(self.kind + OWN_NATIVE):
                self.host.st.set_agent_session(self.kind + OWN_NATIVE, own)
        last = getattr(self, "_launch_flags", None)
        if own and last and last[0] == pid:
            self._launch_flags = (*last[:2], own)      # /clear: another conversation in the same process

    def _may_bring_back(self, pinned) -> bool:
        if not pinned or pinned in OWNER_ENDED:
            return False
        if pinned in REBOOT_TRIED:
            return True
        with contextlib.suppress(OSError, TypeError, ValueError):
            return self.host.st.agent_session(self.kind + OWN_NATIVE) == pinned
        return False

    async def wake(self, why="delivery") -> bool:
        if self.session is not None and self._alive(self.session):
            return self.readiness()["ready"]
        if getattr(self.host, "stopped", lambda: False)():
            return False
        now = time.monotonic()
        if self._wake_at is not None and now - self._wake_at < WAKE_GAP:
            return False
        pinned = self.cfg.get("shared_session_id", "")
        if not self._may_bring_back(pinned):
            self.host.st.log("shared_wake", agent=self.kind, why=str(why)[:24], result="not_ours")
            return False
        self._wake_at = now
        ok = await self._bring_back(why)
        self.host.st.log("shared_wake", agent=self.kind, why=str(why)[:24], result="attached" if ok else "down")
        return ok

    async def _bring_back(self, why) -> bool:
        async with self.attach_lock:
            if self.session is not None and not self._alive(self.session):
                self._lost()
            pinned = self.cfg.get("shared_session_id", "")
            if self.session is None:
                if not self._may_bring_back(pinned):
                    return False
                REBOOT_TRIED.discard(pinned)
                self._wake_requested = why
                try:
                    await self._attach_selected(True)
                finally:
                    self._wake_requested = False
        return self.session is not None and self.readiness()["ready"]

    def _repin(self, old, new, how):
        sid = new["sessionId"]
        self.cfg["shared_session_id"] = sid
        self.healed = (old or "", sid, how)
        self.heal_choices = []
        self.host.st.log("shared_reconnect", agent="claude", old=(old or "")[:8], new=sid[:8], how=how)
        # Store the pin per harness.
        if old or how == "choice":
            from . import shared_pin
            with contextlib.suppress(OSError):
                shared_pin.write(self.host.st, self.kind, sid)

    def _heal(self, dead):

        rows = [d for d in claude_sessions(self.cfg["dir"], "", True) if d.get("sessionId") != dead]
        choice, how = None, ""
        if len(rows) == 1:
            choice, how = rows[0], "only"
        elif rows:
            told = [d for d in rows if d.get("sessionId") in self.heal_seen]
            newer = [d for d in rows if int(d.get("startedAt") or 0) > self.lost_started]
            if len(told) == 1:
                choice, how = told[0], "announced"
            elif self.lost_started and len(newer) == 1:
                choice, how = newer[0], "newer"
        if choice is None and rows:
            choice, how = rows[0], "recent"  # registry is newest-updated first, exact cwd + owner only
        if choice is None:
            self.heal_choices = []
            return []
        self._repin(dead, choice, how)
        return [choice]

    def heal_notice(self) -> str:
        lang = getattr(self.host, "lang", "zh")
        ids = "、".join(c[:8] for c in self.heal_choices) if lang != "en" else ", ".join(c[:8] for c in self.heal_choices)
        return pick(lang, f"Agent J 主机上这个目录开着 {len(self.heal_choices)} 个 Claude Code 会话（{ids}），之前那个已经关了，Agent J 不确定接哪个。"
                          "在你要用的那个会话里说一句「接上手机」，或在Agent J 主机上运行 agentj doctor --reconnect。",
                    f"{len(self.heal_choices)} Claude Code sessions are open in this folder ({ids}) and the previous one is gone; "
                    "Agent J cannot tell which one to follow. In the one you want, say \"connect my phone\", or run "
                    "agentj doctor --reconnect on the Agent J host.")

    def _unattached_hint(self, sid):

        if not any(d.get("sessionId") == sid for d in claude_sessions(self.cfg["dir"], "", True)):
            return {}
        ctx = ("[Agent J] The owner's phone (Agent J) is not attached to any Claude Code session in this folder right now. "
               "If the owner asks to connect the phone, or says the phone/web page shows grey or disconnected, run "
               "`agentj doctor --reconnect` here (it attaches the session that runs it) and tell the owner its one-line result.")
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}}

    @staticmethod
    def _reconnect_process(selected, evidence):
        from .core.process_evidence import start_matches
        if not evidence:
            return False
        if selected.get("procStart"):
            return start_matches(selected["procStart"], evidence)
        # Claude can omit procStart. Verify the registered messaging listener's kernel PID and UID instead.
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(.25)
                client.connect(selected["messagingSocketPath"])
                return shared_hook.peer_pid(client) == (selected["pid"], os.getuid())
        except (OSError, TypeError, ValueError):
            return False

    def _calling_session(self, peer):
        """Same-user socket peer to exactly one live registered Claude ancestor, with no argv/env inspection."""
        from .core.process_evidence import row
        chain, pid = {}, peer
        while type(pid) is int and pid > 1 and pid not in chain and len(chain) < 32:
            current = row(pid)
            if not current:
                break
            chain[pid] = current
            pid = current[0]
        matches = [d for d in claude_sessions(self.cfg["dir"]) if d["pid"] in chain]
        if len(matches) != 1:
            return None
        selected = matches[0]
        anchor = selected["pid"]
        if (anchor == peer or not owner_session(selected) or not self._reconnect_process(selected, chain[anchor])
                or not all(row(p) == evidence for p, evidence in chain.items())):
            return None
        from . import shared_pty
        if anchor != (self.session or {}).get("pid") and (os.getpid() in chain or shared_pty.helper_pid(self.host.st.root) in chain):
            return None                           # a child started by Agent J cannot take over the phone
        return selected, chain[anchor]

    def _reconnect_binding(self):
        sid = (self.session or {}).get("sessionId")
        if isinstance(sid, str) and CLAUDE_SID.fullmatch(sid) and self.readiness()["ready"]:
            if any(d.get("pid") == self.session.get("pid") for d in claude_sessions(self.cfg["dir"], sid)):
                return {"session": sid[:8]}
        return {}

    def _reconnect_busy(self):
        return (self.phone_turn or self.native_turn or self.native_lock.locked() or not self.q.empty()
                or self.state.status in ("working", "waiting", "compacting")
                or (getattr(self.host, "turn_lock", None) is not None and self.host.turn_lock.locked()))

    async def reconnect(self, choice=None, *, peer=None, match_caller=False, require_caller=False) -> dict:
        async with self.attach_lock:
            if match_caller and not choice:
                caller = self._calling_session(peer)
                if caller is not None:
                    target, identity = caller
                    res = await self._reconnect_choice(target, caller_identity=identity)
                    return {**res, **({"current_terminal": True} if res.get("ok") else {})}
                if require_caller:
                    return {"ok": False, "why": "caller_unverified", **self._reconnect_binding()}
            if choice:
                rows = [d for d in claude_sessions(self.cfg["dir"], owner_only=True)
                        if isinstance(d.get("sessionId"), str) and len(choice) >= 8 and d["sessionId"].startswith(choice)]
                if len(rows) != 1:
                    return {"ok": False, "why": "not_found", **self._reconnect_binding()}
                return await self._reconnect_choice(rows[0])
            if self.session is not None:
                binding = self._reconnect_binding()
                if binding:
                    if self.status == "down":
                        self.set_status("idle")
                    return {"ok": True, "changed": False, **binding}
                if not self._alive(self.session):
                    self._lost()
            self.heal_told = None
            self._managed_attempted = False
            # The paired owner's repair can resume a known conversation or create a managed one.
            # Unknown pins are never resumed; fresh startup retains the configured folder and permissions.
            pinned = self.cfg.get("shared_session_id", "")
            REBOOT_TRIED.discard(pinned)
            OWNER_ENDED.discard(pinned)
            self._resume_requested = True
            try:
                ok = await self._attach_selected(True)
            finally:
                self._resume_requested = False
            if ok:
                return {"ok": True, "changed": True, "session": self.session["sessionId"][:8]}
            if not self.heal_choices:
                self.heal_choices = [d["sessionId"] for d in claude_sessions(self.cfg["dir"], "", True)]
            return {"ok": False, "why": "ambiguous" if len(self.heal_choices) > 1 else "none",
                    "choices": [c[:8] for c in self.heal_choices]}

    async def _reconnect_choice(self, target, *, caller_identity=None):
        sid, pid = target["sessionId"], target["pid"]
        old = self.session or {}
        same = (old.get("sessionId"), old.get("pid")) == (sid, pid)
        if same and self._reconnect_binding():
            return {"ok": True, "changed": False, "session": sid[:8]}
        if not same and self._reconnect_busy():
            row = await asyncio.to_thread(native_advisory.registry, self)
            if native_advisory.blocked(self, row) or (session_stuck.current(self.host) and (row or {}).get("status") not in ("busy", "shell")):
                # vr-restart-attach-1222: that turn can never end; serve moves the phone over without waiting for it
                return {"ok": False, "why": "stuck", "_target": target}
            return {"ok": False, "why": "busy", **self._reconnect_binding()}
        if not same and native_advisory.owned(self) and not self._background_active():
            return {"ok": False, "why": "own_copy", "_target": target}    # idle: our background process ends with the move
        if not await self._bind_session(target, exact=True, caller_identity=caller_identity):
            return {"ok": False, "why": "target_unavailable", **self._reconnect_binding()}
        return {"ok": True, "changed": not same, "session": sid[:8]}

    def _reboot_plan(self, pinned, last_served):

        if not CLAUDE_SID.fullmatch(pinned or ""):
            return None
        try:
            transcript = claude_transcript(self.cfg["dir"], pinned)
            known = last_served == pinned and transcript.is_file()
            if getattr(self, "_resume_requested", False):
                return "resume_requested" if known else "new_managed"
            if pinned in OWNER_ENDED:
                return None
            if getattr(self, "_wake_requested", False):
                if not known:
                    return None
                return "resume_after_restart" if self._wake_requested == "ready_watch" else "resume_for_delivery"
            if known and getattr(self, "_cutover_session", None) == pinned:
                if getattr(self.host, "stopped", lambda: False)():
                    return None
                return "resume_after_upgrade"
            if self.host.st.agent_session(self.kind + OWN_NATIVE) == pinned:
                if getattr(self.host, "stopped", lambda: False)():
                    return None
                return "resume_after_restart" if known else "new_managed"
            from . import update
            if self._upgrade_restart or update.upgrade_due(self.host.st):
                return "resume_after_upgrade" if known else "new_managed"
        except (OSError, TypeError, ValueError):
            if getattr(self, "_resume_requested", False):
                return None
        boot = boot_time()
        if boot is None:
            return None
        try:
            mtime = claude_transcript(self.cfg["dir"], pinned).stat().st_mtime
        except FileNotFoundError:
            return "new_after_reboot" if last_served == pinned else None
        except OSError:
            return None
        return "resume" if mtime < boot else None

    async def _reboot_resume(self, pinned, *, same_only=False) -> list:

        last = self.host.st.agent_session(self.kind)
        plan = await asyncio.to_thread(self._reboot_plan, pinned, last if isinstance(last, str) else None)
        if plan is None or (same_only and not plan.startswith("resume")):
            return []
        REBOOT_TRIED.add(pinned)

        def log(result, **kw):
            self.host.st.log("shared_reboot_resume", agent=self.kind, how=plan, result=result, session=pinned[:8], **kw)
        try:
            await self.ordinary_start(resume=pinned if plan.startswith("resume") else None)
        except asyncio.CancelledError:
            await self._drop_native()
            raise
        except (OSError, ValueError) as e:
            log("failed", error=type(e).__name__)
            await self._drop_native()
            return []
        rows = [d for d in claude_sessions(self.cfg["dir"]) if d["pid"] == self.native.pid]
        if not rows or not isinstance(rows[0].get("sessionId"), str):
            log("failed", error="unregistered")
            await self._drop_native()
            return []
        new = rows[0]
        if same_only and new["sessionId"] != pinned:
            log("session_changed")
            self._repair_reason("session_changed")
            return []
        if plan.startswith("resume") and new["sessionId"] == pinned:
            log("same")
            lang = getattr(self.host, "lang", "zh")
            if plan == "resume":
                notice = pick(lang, f"Agent J 主机重启过，Agent J 已在后台重新打开你之前的 Claude Code 会话（{pinned[:8]}）并接上了。",
                                        f"The computer restarted; Agent J reopened your previous Claude Code session ({pinned[:8]}) "
                                        "in the background and is attached to it.")
            elif plan in ("resume_after_restart", "resume_for_delivery"):
                notice = pick(lang, f"Agent J 已在后台重新打开主 Agent 之前的 Claude Code 会话（{pinned[:8]}）并接上了"
                                    + ("（Agent J 服务重启过）。" if plan == "resume_after_restart" else "（有报告要交给它）。"),
                              f"Agent J reopened the main Agent's previous Claude Code session ({pinned[:8]}) in the background "
                              + ("after the Agent J service restarted." if plan == "resume_after_restart" else "to hand it a report."))
            else:
                notice = pick(lang, "程序升级或重新连接后，之前的 Claude 会话已重新接上。",
                              "Your previous Claude session is attached again after the upgrade or reconnect.")
            self.host.agent_notice(notice)
        else:
            self._repin(pinned, new, "resumed" if plan.startswith("resume") else "new_after_reboot")
            log("repinned", new=new["sessionId"][:8])
        return [new]

    async def _drop_native(self):

        if self.native is not None and self.native.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.native.terminate()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.native.wait(), 5)
            if self.native.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    self.native.kill()
                await self.native.wait()
        self._close_terminal()

    def _service_terminal(self):
        return self.host.__dict__.get("read_stdin") is False and not self.cfg.get("_workflow_ceo")

    def _owns_saved_session(self, saved):
        return saved in (self._cutover_session, self.host.st.agent_session(self.kind + OWN_NATIVE))

    def startup_reconnecting(self):
        return self.session is None and time.monotonic() < self._startup_reconnect_until

    def _finish_startup_reconnect(self):
        if self._startup_reconnect_until:
            self._startup_reconnect_until = 0.0
            self.host.push_status()

    def _repair_reason(self, reason):
        if self.session_help != reason:
            self.session_help = reason
            push = getattr(self.host, "push_status", None)
            if push is not None:
                push()

    async def _adopt_terminal(self, selected):
        if self.native is not None or not self._service_terminal():
            return
        sid, pid = selected["sessionId"], selected["pid"]
        if self.host.st.agent_session(self.kind + OWN_NATIVE) != sid:
            return
        from . import shared_pty
        try:
            self.native, master = await asyncio.to_thread(shared_pty.connect, self.host.st.root, pid)
        except (OSError, ValueError):
            return   # external terminal or legacy managed session; the native IPC is independent of the PTY
        self._watch_terminal(master)
        self._repaint(39)                # this Screen starts blank: a dialog already open would stay unreadable
        self.loop.call_later(.3, self._repaint, 40)
        from . import phone_restart
        await asyncio.to_thread(phone_restart.launched, self, sid)     # its limits, while it is alive to be asked
        self.host.st.log("shared_pty_reattached", agent=self.kind, session=sid[:8])

    def _repaint(self, rows):
        import fcntl, signal, struct, termios
        from . import shared_pty
        if self.master is not None:
            with contextlib.suppress(OSError):
                fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, 120, 0, 0))
                # This PTY is nobody's controlling terminal, so the kernel tells no one about the new size: tell the child our
                # own helper vouched for (SIGWINCH does nothing to a program that does not ask for it).
                if isinstance(self.native, shared_pty.Terminal) and self.native.returncode is None:
                    os.kill(self.native.pid, signal.SIGWINCH)

    async def _attach_selected(self, allow_start=True):
        ok = await self._attach_once(allow_start)
        if not ok and self.status == "idle":
            # Report the attachment state on the phone.
            self.set_status("down")
        return ok

    async def _attach_once(self, allow_start=True):
        if self.native is not None and self.native.returncode is not None:
            await self._drop_native()
        pinned = self.cfg.get("shared_session_id", "")
        strict = self._service_terminal() and not getattr(self, "_resume_requested", False)
        if strict and not pinned:
            saved = self.host.st.agent_session(self.kind)
            if saved and self._owns_saved_session(saved):
                pinned = self.cfg["shared_session_id"] = saved
        if pinned and pinned == self.host.st.agent_session(self.kind + ".clear_from"):
            self.cfg["shared_session_id"] = self.host.st.agent_session(self.kind) or pinned
        pinned = self.cfg.get("shared_session_id", "")
        self.heal_choices = []
        sessions = claude_sessions(self.cfg["dir"], pinned, strict or not pinned)
        if not sessions and pinned and not strict and (getattr(self, "_resume_requested", False)
                or not (self.native and self.native.returncode is None)):
            sessions = self._heal(pinned)
        resumed_cutover = False
        if not sessions and pinned and not self.heal_choices and self.native is None and allow_start and pinned not in REBOOT_TRIED:
            sessions = await self._reboot_resume(pinned, same_only=True) if strict else await self._reboot_resume(pinned)
            resumed_cutover = bool(sessions and strict and getattr(self, "_cutover_session", None) == pinned)
        if strict and pinned and len(sessions) != 1:
            now = time.monotonic()
            if self._attach_wait_since is None:
                self._attach_wait_since = now
            # A registry file and the native messaging socket can reappear on different ticks.
            if now - self._attach_wait_since >= 3:
                others = claude_sessions(self.cfg["dir"], owner_only=True)
                reason = "session_changed" if len(sessions) > 1 or any(row.get("sessionId") != pinned for row in others) else False
                self._repair_reason(reason)
            self.failed_start = True
            return False
        if (not sessions and not self.cfg.get("shared_session_id") and self.native is None and allow_start
                and not self._managed_attempted):
            self._managed_attempted = True
            try:
                await self.ordinary_start()
                sessions = [d for d in claude_sessions(self.cfg["dir"]) if d["pid"] == self.native.pid]
            except asyncio.CancelledError:
                await self._drop_native()
                raise
            except (OSError, ValueError):
                await self._drop_native()
        if len(sessions) > 1 and not pinned:
            self._repin("", sessions[0], "recent")
            sessions = sessions[:1]
        if len(sessions) != 1:
            if self.heal_choices and len(self.heal_choices) > 1:
                if self.heal_told != tuple(self.heal_choices):
                    self.heal_told = tuple(self.heal_choices)
                    self.local_fail(self.heal_notice())
                self.failed_start = True
                return False
            if not self.failed_start:
                self.local_fail(pick(getattr(self.host, "lang", "zh"), "Claude 会话没接上。请点「一键修复」；若仍未接上，点「请客服帮忙」。", "The Claude session is disconnected. Tap Repair; if it remains disconnected, tap Ask support."))
            self.failed_start = True
            return False
        attached = await self._bind_session(sessions[0], reattaching=bool(strict and pinned))
        if attached and strict and pinned and getattr(self, "_cutover_session", None) == pinned:
            self._cutover_session = None
            with contextlib.suppress(OSError):
                (self.host.st.root / restart_gate.CUTOVER_RECEIPT).unlink(missing_ok=True)
            if resumed_cutover:
                self.host.st.log("agent_reconnect", result="ok")
        return attached

    def _loss_for_choice(self, old, sid, pid):
        if (old.get("sessionId"), old.get("pid")) == (sid, pid):
            return
        self._lost()
        self._risk_reset()
        self.discard_line = False
        self.seen.clear()
        self.ended_at = self.last_phone_prompt = self.native_request = None
        self._observe_down = False
        self.meter(ctx=None, source_at=None)

    async def _bind_session(self, selected, *, exact=False, caller_identity=None, reattaching=False):
        sid, pid = selected.get("sessionId"), selected.get("pid")
        if not isinstance(sid, str) or not CLAUDE_SID.fullmatch(sid):
            return False
        await self.prepare_channel()
        if exact:
            from .core.process_evidence import row
            current = [d for d in claude_sessions(self.cfg["dir"], sid, True)
                       if d["pid"] == pid and d.get("procStart") == selected.get("procStart")]
            if len(current) != 1 or self._reconnect_busy():
                return False
            live = current[0]
            if caller_identity is not None:
                if row(pid) != caller_identity or live.get("messagingSocketPath") != selected.get("messagingSocketPath"):
                    return False
                if not self._reconnect_process(live, caller_identity) or row(pid) != caller_identity:
                    return False
            elif selected.get("procStart") and not self._reconnect_process(live, row(pid)):
                return False
            if getattr(self.host, "agent", self) is not self or getattr(self.host, "stopped", lambda: False)():
                return False
            selected = live
        if reattaching:
            from .core.process_evidence import row

            def current():
                match = [d for d in claude_sessions(self.cfg["dir"], sid, True)
                         if d.get("pid") == pid and d.get("procStart") == selected.get("procStart")
                         and d.get("messagingSocketPath") == selected.get("messagingSocketPath")]
                evidence = row(pid)
                if (len(match) == 1 and self._reconnect_process(match[0], evidence)
                        and self._reconnect_process({**match[0], "procStart": None}, evidence)
                        and evidence == row(pid)):
                    return match[0], evidence
                return None

            before = await asyncio.to_thread(current)
            if before is None:
                return False
            prior_native = self.native
            await self._adopt_terminal(before[0])
            after = await asyncio.to_thread(current)
            if (after is None or after[1] != before[1] or getattr(self.host, "agent", self) is not self
                    or self.host.stopped() or self.host.stopping.is_set()):
                if self.native is not prior_native:
                    self._close_terminal()
                return False
            selected = after[0]
        transcript = claude_transcript(self.cfg["dir"], sid)
        # A fresh terminal may not write its first transcript line until the first prompt.
        try:
            offset = transcript.stat().st_size if transcript.is_file() else None
        except OSError:
            return False
        fresh = offset is None and time.time() * 1000 - int(selected.get("startedAt") or 0) < FRESH_MS
        if offset is None and not fresh and not (self.native and self.native.pid == pid):
            if not exact and not self.failed_start:
                self.local_fail(pick(getattr(self.host, "lang", "zh"), "Claude 会话的 transcript 不可读，未投递。", "Claude transcript unavailable."))
                self.failed_start = True
            return False
        if exact:
            old = self.session or {}
            self._loss_for_choice(old, sid, pid)
            self._repin(self.cfg.get("shared_session_id", ""), selected, "choice")
        if self.held and (self.session or {}).get("pid") not in (None, pid):
            native_advisory.clear_held(self.host, self)   # 0378: another process now — unconfirmed, never held for good
        if self.session is not None:
            from . import continuation
            continuation.process_gone(self)
        if (self.session or {}).get("sessionId") != sid:
            self._native_last = None     # model / effort / usage of another conversation
        self.session = selected
        if getattr(self, "_launch_flags", (pid,))[0] != pid:
            del self._launch_flags       # following a process we did not start: our old copy no longer speaks for it
        generation = self._generation()
        if getattr(self, "bg_live_gen", None) != generation:
            self.bg_live.clear()
            self.bg_live_gen = generation
        if self.channel and claude_auto_retry.supported(selected):
            shared_hook.install(self.cfg["dir"], self.channel.path, denial_hook=True)
        if pid != self.hook_token_pid:
            self.issue_hook_token()
        self.transcript = transcript
        self.offset = offset or 0
        from . import shared_report_history
        shared_report_history.attach(self)
        busy = getattr(self.host, "busy", None)
        if busy is not None:
            busy.claude_transcripts[f"shared-{self.kind}:{sid}"] = str(self.transcript)
        self.host.st.set_agent_session(self.kind, sid)
        if not reattaching or self.native is not None:
            self._mark_own(sid, pid)
        book = getattr(getattr(self.host, "background_done", None), "recovery", None)
        if book is not None and self.transcript.is_file():
            self._native_scan = asyncio.create_task(asyncio.to_thread(book.scan_native, self.transcript, f"shared-{self.kind}:{sid}"))
        self.failed_start = False
        self.heal_told = None
        self._attach_wait_since = None
        self._repair_reason(False)
        self._retained_turn = reattaching and selected.get("status") in ("busy", "working", "waiting", "compacting")
        if self._retained_turn:
            self.native_turn = True
            self.set_status("working")
        elif self.status == "down":
            self.set_status("idle")
        self._finish_startup_reconnect()
        if self.healed and self.healed[1] == sid:
            self.healed = None
            self.host.agent_notice(humane.of(self, "shared.reattached", sid=sid[:8]))
        unanswered.moved(self.host, sid)
        # Refresh the catalogue at attach.
        with contextlib.suppress(Exception):
            await self.refresh_models()
            changed = getattr(self.host, "models_changed", None)
            if callable(changed):
                changed()
        return True

    def start(self):
        super().start()
        self.observer = asyncio.create_task(self.observe())
        self._ready_watch = asyncio.create_task(self.ready_watch())

    async def ready_watch(self, delays=None) -> str:
        if delays is None:
            delays = (5, *READY_WATCH) if self.startup_reconnecting() else READY_WATCH
        result = "skipped"
        for delay in delays:
            await asyncio.sleep(delay)
            if self.session is not None and self._alive(self.session):
                return result if result != "skipped" else "ready"
            if getattr(self.host, "stopped", lambda: False)() or getattr(self, "halting", False):
                return "stopped"
            if not self._may_bring_back(self.cfg.get("shared_session_id", "")):
                return "skipped"
            try:
                ok = await self._bring_back("ready_watch")
            except Exception:  # noqa: BLE001
                ok = False
            result = "repaired" if ok else "down"
            self.host.st.log("shared_ready_watch", agent=self.kind, after=delay, result=result)
            if ok:
                return result
        return result

    async def observe(self):
        from . import claude_steer
        while True:
            try:
                # First, and with no session attached too: a switch cut off by a restart must not leave its model as the default.
                if not self.model_guard.clear and not self.native_lock.locked():
                    await asyncio.to_thread(self.model_guard.restore)
                if self.session is None:
                    await self.attach()
                if self.session is not None and self.transcript is not None and self.transcript.is_file():
                    self.read_transcript()
                if self.session is not None:
                    row = native_advisory.registry(self)
                    reg = row.get("status") if row else None
                    if reg != getattr(self, "_reg_status", None):       # 0311: how long the registry has said this
                        self._reg_status, self._reg_since = reg, time.monotonic()
                    if row and row.get("version"):
                        self.session["version"] = row["version"]        # `/restart` renews the same process
                    self.validate_session(reg)
                    native_advisory.watch(self, row)
                    self._follow_terminal(row)
                    await self._readopt_terminal()
                await self.menu_desk.poll(force=False)
                session_stuck.tick(self)        # 0311: Stop / the reply card disc become 「恢复会话连接」 while stuck
                self.read_statusline()
                self.sync_compacting()
                claude_steer.tick(self)
                self._model_retry()
                if self._observe_errors:
                    self._observe_errors = 0
                    if self._observe_down and self.status == "down":
                        self._observe_down = False
                        self.failed_start = False
                        self.set_status("idle")
                        self.host.st.log("shared_observe_recovered")
            except Exception as e:  # noqa: BLE001 — P192 (B17): any error, not only OSError/ValueError — a KeyError in
                # one pass used to end this task for good (nobody awaits it). CancelledError is a BaseException: still stops.
                # Retry transient transcript errors.
                self._observe_error = type(e).__name__
                self._observe_errors += 1
                if self._observe_errors == OBSERVE_RETRIES:
                    self.host.st.log("shared_observe_down", exception_type=type(e).__name__, count=self._observe_errors)
                    self._observe_down = True
                    self.failed_start = True
                    self.set_status("down")
                    self.done.set()
                elif self._observe_errors < OBSERVE_RETRIES:
                    self.host.st.log("shared_observe_retry", exception_type=type(e).__name__, count=self._observe_errors)
            if self._startup_reconnect_until and not self.startup_reconnecting():
                self._finish_startup_reconnect()
            await asyncio.sleep(5 if self.session is None else 0.25 if not self._observe_errors else min(5, 0.25 * 2 ** self._observe_errors))

    def _follow_terminal(self, row):
        """vr-restart-attach-1222: the owner resumed this very conversation in a terminal while the phone was still on Agent
        J's background copy of it. The terminal is the one in use: move there and end the copy — at once when the copy
        cannot go on, else when its turn is over."""
        now = time.monotonic()
        if (now - getattr(self, "_follow_at", float("-inf")) < 2 or not native_advisory.owned(self)
                or getattr(self.host, "agent", None) is not self or self.host.stopped()):
            return
        self._follow_at = now
        sid, pid = self.session["sessionId"], self.session["pid"]
        if not any(d["pid"] != pid for d in claude_sessions(self.cfg["dir"], sid, True)):
            return
        def free(row):
            return not (self._reconnect_busy() or self._background_active()) or native_advisory.blocked(self, row)
        if not free(row):
            return
        from . import phone_restart

        async def go():
            found = [d for d in await asyncio.to_thread(phone_restart.terminals, self.host, self.cfg["dir"], sid) if d["pid"] != pid]
            if not found:
                return
            self._follow_at = float("inf")
            try:
                res = await phone_restart.run(self.host, target=found[0], still=lambda: self.host.agent is self
                                              and free(native_advisory.registry(self)))
            finally:
                self._follow_at = time.monotonic() + 30
            self.host.st.log("shared_follow_terminal", session=sid[:8], result="ok" if res.get("ok") else str(res.get("why"))[:24])
        self.host._bg(go(), "follow_terminal")

    def validate_session(self, status):
        # A turn taken over while it ran is over at registry idle, or once its end was seen and only a background shell is
        # left. The hook state follows a Stop 1.2 s later (or 10 s after a lost one): keep the mark until it has, because
        # nothing else takes back the "working" set at the takeover. A queued message sets and ends its own status.
        if getattr(self, "_retained_turn", False) and (status == "idle" or status == "shell" and not self.native_turn):
            self.native_turn = False
            lock = getattr(self.host, "turn_lock", None)
            if not self.phone_turn and self.state.status in ("idle", "none") and not (lock is not None and lock.locked()):
                self._retained_turn = False
                self.set_status("idle")
        if self.state.validate_against(status):
            self.native_turn = False
            if not self.phone_turn and self.status == "working":
                self.set_status("idle")
        self._reconcile_native(status)

    def _reconcile_native(self, status):

        import time
        if not (self.native_turn and status == "idle" and self.state.status in ("idle", "none") and not self.phone_turn):
            self._native_idle_since = None
            return
        now = time.monotonic()
        if self._native_idle_since is None:
            self._native_idle_since = now
        elif now - self._native_idle_since >= NATIVE_STALE_S:
            self._native_idle_since = None
            self.native_turn = False
            self.host.st.log("shared_native_turn_stale", why="registry_idle")

    def _line_of_ended_turn(self, item) -> bool:

        if self.ended_at is None:
            return False
        ts = item.get("timestamp")
        if not isinstance(ts, str):
            return False
        try:
            from datetime import datetime
            return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() <= self.ended_at
        except ValueError:
            return False

    def read_statusline(self):

        from . import diskq
        if not diskq.on_loop():
            self.meter(**self._native())
            return
        if getattr(self, "_native_reading", None) is not None:
            return

        async def run():
            try:
                self.meter(**await self._fresh_native())
            finally:
                self._native_reading = None
        from . import bg
        self._native_reading = bg.spawn(run(), "statusline_read", bg.host_log(self.host))

    def read_transcript(self):
        from . import claude_steer, continuation, queued_notice
        import time
        steers = claude_steer.watching(self)
        with self.transcript.open("rb") as f:
            if f.seek(0, 2) < self.offset:
                continuation.invalidate(self)
                self.offset = 0
                self.discard_line = False
            f.seek(self.offset)
            # Bounded per tick; never read tool results or child transcripts.
            for _ in range(100):
                start = self.offset
                line = f.readline(1024 * 1024 + 1)
                if not line:
                    break
                if self.discard_line or len(line) > 1024 * 1024:
                    queued_notice.ambiguous(self)
                    # Advance through oversized tool-result records in bounded
                    # chunks; otherwise one long line stalls every future turn.
                    self.offset = f.tell()
                    self.discard_line = not line.endswith(b"\n")
                    continue
                if not line.endswith(b"\n"):
                    break
                self.offset = f.tell()
                self._identity_seen(line)
                try:
                    item = json.loads(line)
                except (ValueError, RecursionError):
                    queued_notice.ambiguous(self)
                    continue
                if not isinstance(item, dict) or not isinstance(item.get("type"), str):
                    queued_notice.ambiguous(self)
                    continue
                ident = item.get("uuid")
                if ident is not None and not isinstance(ident, str):
                    queued_notice.ambiguous(self)
                    continue
                if ident and ident in self.seen:
                    if item.get("type") == "user" and not queued_notice.tool_results(item):
                        queued_notice.ambiguous(self)
                    continue
                if ident:
                    self.seen.add(ident)
                msg = item.get("message") or {}
                if not isinstance(msg, dict):
                    msg = {}
                role = item.get("type")
                if item.get("isSidechain"):
                    if role == "user" and not queued_notice.tool_results(item):
                        queued_notice.ambiguous(self)
                    continue
                if role in ("user", "queue-operation"):
                    self._native_done(item)
                if steers and role == "queue-operation":
                    claude_steer.enqueued(self, item)
                if role == "system" and item.get("subtype") == "turn_duration":
                    self._turn_recorded_end()
                    continue
                if role == "attachment":
                    prompt = (item.get("attachment") or {}).get("prompt") if isinstance(item.get("attachment"), dict) else None
                    shared_turn_origin.received_queued(self, item)     # vr-stale-queue-1216: mid-turn queued_command
                    if steers:
                        claude_steer.absorbed(self, item)
                    self._held_seen(prompt)
                    self._phone_anchor(prompt)
                    continue
                blocks = msg.get("content", "")
                if not isinstance(blocks, (str, list)) or isinstance(blocks, list) and any(
                        not isinstance(b, dict) or b.get("type") == "text" and not isinstance(b.get("text"), str)
                        or b.get("type") == "tool_result" and not isinstance(b.get("tool_use_id"), str) for b in blocks):
                    queued_notice.ambiguous(self)
                    continue
                text = blocks if isinstance(blocks, str) else "\n".join(
                    b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                if role in ("user", "assistant"):
                    self.main_seen_at = time.monotonic()
                if role == "assistant":
                    self._intake = self._opened = None
                    from .heartbeat_check import sample
                    u = msg.get('usage') or {}
                    inp, out = u.get('input_tokens'), u.get('output_tokens')
                    if type(inp) is int:
                        inp += sum(u.get(k, 0) for k in ('cache_read_input_tokens', 'cache_creation_input_tokens') if type(u.get(k, 0)) is int)
                    ended = self._line_of_ended_turn(item)
                    if self.phone_anchored and not ended:
                        sample(self, 'msg:' + str(msg.get('id') or ident), inp, out)
                    else:
                        hb = getattr(self.host, 'heartbeat', None)
                        if hb is not None:
                            hb.usage.observe('msg:' + str(msg.get('id') or ident))
                    if not ended:
                        self.native_turn = True
                    hello = self.switch_hello()
                    if (not ended and hello and self.phone_turn and self.receipt_gen == self.turn_gen
                            and shared_turn_origin.display_received(self)
                            and (item.get("isApiErrorMessage") is True or msg.get("model") == "<synthetic>")):
                        self._remember_hello_diagnostic(text, item.get("isApiErrorMessage") is True, hello.issued_at)
                        continue
                    self._turn_output(msg, blocks, item.get("cwd"))
                elif role == "user" and isinstance(blocks, list):
                    self._tool_results(blocks)
                if not text or role not in ("user", "assistant"):
                    if role == "user" and not queued_notice.tool_results(item):
                        queued_notice.ambiguous(self)
                    continue
                if role == "user":
                    if steers and (mine := claude_steer.record(self, item, text)):
                        if mine == "hold":
                            self.offset = start
                            self.seen.discard(ident)
                            break
                        continue
                    receipt = shared_turn_origin.received(self, item, text)
                    delivery_echo = shared_turn_origin.delivered(self, item, text)
                    if receipt or delivery_echo:
                        if getattr(self.cur_send, "await_background_readback", False):
                            self.host.background_done_readback(self.cur_send)
                        self.stop_since_end = False
                        self._turn_begins(item.get("promptId"))  # pre-delivery prose cannot answer this Send
                        self.receipt_gen = self.turn_gen
                        self._intake = self.native_request
                        if delivery_echo:
                            self.phone_anchored = True   # a2d12ce175: anchoring is granted only by delivered()
                    from .transcript_input import human_input, proactive_origin
                    if item.get("isMeta") and self._from_phone(item, text):
                        self._held_seen(text)
                        self._phone_anchor(text)
                    origin = item.get("origin")
                    peer = isinstance(origin, dict) and origin.get("kind") == "peer"
                    via = None if peer else proactive_origin(item, text)
                    ids = re.findall(r"<task-id>\s*([^<\s]+)\s*</task-id>", text) if via == "task" else []
                    for tid in ids:
                        self.bg_live.pop(tid, None)
                    if via:
                        b = getattr(self.host, "busy", None)
                        sid = (self.session or {}).get("sessionId")
                        from . import owner_schedule
                        if via == "loop" and owner_schedule.tick(self, item, text):
                            continuation.other_input(self)
                            self._host_turn("running")
                        elif ids and proactive_origin(item) == "task" and not self.untrusted() and shared_turn_origin.notification_trusted(self,ids) and all(getattr(b, "launched", {}).get(f"shared-{self.kind}:{sid}:{t}") is False for t in ids):
                            self._host_turn("running")
                        else:
                            if not delivery_echo:
                                continuation.other_input(self)
                            self.native_source = provenance.system()
                            self.untrusted_foreign = self.peer_low = True
                            from . import application_ingress
                            application_ingress.open_span(self.host)
                        self.native_turn = True
                        self.stop_since_end = False
                        self._turn_begins(item.get("promptId"))
                        official = ids and item.get("sessionId") == sid and proactive_origin(item) == "task"
                        if official:
                            self._native_completion_prompt = (sid, item.get("promptId"))
                        statuses = re.findall(r"<status>([^<]*)</status>", text)
                        shared_turn_origin.completed(self, ids, provenance.unattended_turn(self) == "system",
                            successful=bool(ids) and statuses == ["completed"] * len(ids),
                            finished=len(statuses) == len(ids) and all(s in ("completed", "failed") for s in statuses),
                            prompt=item.get("promptId") if official else None)
                        self.turn_began_at = handoff.now()
                        mark = getattr(self.host, "proactive_turn", None)
                        if mark:
                            mark(via)
                            self.host.proactive_input = public_text(text)  # display only, never provenance
                        continue
                    if delivery_echo or self._phone_echo(item, text):
                        if self.phone_turn:
                            self.phone_seen = True
                            self.input_seen.set()
                            self._phone_anchor(text)
                        continue
                    if self._peer_source(item, text):
                        if not queued_notice.observe(self, item, self.offset - len(line), text, os.fstat(f.fileno()), line):
                            continuation.other_input(self)
                        continue
                    if not human_input(item, blocks, text):
                        continuation.other_input(self)
                        self.native_source = provenance.normalize(None)
                        application_ingress_span(self)
                        self.peer_low = self.peer_low or self.native_turn or self.phone_turn
                        continue
                    self.stop_since_end = False
                    self._turn_begins(item.get("promptId"))
                    if self.untrusted_state == "pending" and provenance.names_untrusted(text):
                        self._mark_untrusted("running", provenance.names_untrusted(text, True))   # a native version that runs it without UserPromptSubmit
                    if self._from_phone(item, text):
                        continuation.other_input(self)
                        # Transcript labels and copied bodies are display data only.
                        # Only shared_turn_origin's host-held record attestation can
                        # upgrade a turn; all other phone-shaped input fails closed.
                        self.native_source = provenance.normalize(None)
                        application_ingress_span(self)
                        self.peer_low = self.peer_low or self.native_turn or self.phone_turn
                        self._held_seen(text)
                        continue
                    if self._control_echo(text):
                        continuation.other_input(self)
                        continue
                    continuation.other_input(self)
                    self.native_source = provenance.terminal_input(item, blocks, text)
                    application_ingress_span(self)
                    self.host.desktop_input(public_text(text), source=self.native_source)
                # Assistant prose is emitted only by the committed Stop payload.
                # Transcript timing is not a completion/ownership signal.
        if self.session is None:
            return
        live = claude_sessions(self.cfg["dir"], self.session["sessionId"])
        if not live and not any(d['pid'] == self.session['pid'] for d in claude_sessions(self.cfg['dir'])):
            self.failed_start = True
            self._repair_reason(False)
            self.set_status("down")
            self.done.set()
            self._lost()

    @staticmethod
    def _from_phone(item, text) -> bool:
        return any('from-name="' + name + '"' in text for name in provenance.FROM_NAMES) or (
            isinstance(item.get("origin"), dict) and item["origin"].get("name") in provenance.FROM_NAMES)

    def _phone_echo(self, item, text):
        """Hook records cannot attest a delivered phone turn.

        Only the host-created transcript record matcher may bind a phone turn;
        labels and body substrings are never evidence, including for late or
        cross-request records.
        """
        return False

    def _peer_source(self, item, text) -> bool:
        from . import peer_origin
        o = item.get("origin")
        if not (isinstance(o, dict) and o.get("kind") == "peer" and item.get("isMeta") is True):
            return False
        src, why = provenance.normalize(None), "agentj_names"
        cur = provenance.normalize(self.native_source)["kind"]
        if self._from_phone(item, text):
            pass                                         # Agent J's own envelopes (and anything quoting their names)
        elif self.cur_send is not None or self.phone_turn or self.untrusted():
            why = "host_delivery"
        elif self.peer_low or self.native_turn and cur not in ("phone", "terminal", "same_host"):
            why = "untrusted_turn_live"                  # B1: trust only goes down within a turn, until its end
        else:
            launches = getattr(self.host, "peer_launch", None)
            unit, why = launches.verify(o, self.session, busy=getattr(getattr(self.host, "busy", None), "launch", None)) if launches is not None else (None, "off")
            if unit:
                src = peer_origin.source(unit)
        self.peer_low = self.peer_low or src["kind"] != "same_host"
        self.native_source = src
        application_ingress_span(self)
        self._peer_text = text.strip() if src["kind"] == "same_host" else None
        self.host.st.log("shared_peer_source", result=src["kind"], reason=why)
        return True

    def _held_seen(self, text):

        if not isinstance(text, str) or not text:
            return
        prep = getattr(self, "_prep_text", None)
        if prep and prep in text:
            self._prep_taken.set()              # 0378 Q1: the native took the handoff prompt
        for i, (tid, body) in enumerate(self.held):
            if body and body in text and not (self.phone_turn and body == self.pending_text):
                del self.held[i]
                from . import held
                held.delivered(self.host, tid)
                return

    def _phone_anchor(self, text):

        # Phone anchoring is granted only by shared_turn_origin.delivered(),
        # never by a body substring or a transcript label.
        return

    def _clear_texts(self):
        if self.wakeup_end:
            self.wakeup_end.cancel()
            self.wakeup_end = None
        self.turn_wakeup = False
        self.endturn_ids.clear()
        self.turn_texts, self.turn_thinking, self.flushed = [], None, 0
        self.turn_text_messages.clear()
        self.turn_tool_messages.clear()

    def _system_report_turn(self):
        send = self.cur_send
        if not self.phone_turn or not (self.phone_seen or self.phone_claim or shared_turn_origin.display_received(self)):
            return False
        return any(getattr(send, name, None) for name in (
            "hook_notice", "background_done_ids", "heartbeat_key", "quota_resume_id", "auto_notify"))

    def _stream_texts(self):

        new, self.flushed = self.turn_texts[self.flushed:], len(self.turn_texts)
        if not (self.phone_turn and self.phone_anchored and (self.phone_seen or self.phone_claim)) or self.phone_reply_seen:
            return
        if self._system_report_turn():
            return  # the final reply determines whether the report belongs in main history
        for t in new:
            pub = public_text(t).strip()
            if (self.pending_source or {}).get("kind") in ("phone", "automation", "system"):
                from .silent import strip_markers
                pub = strip_markers(pub).strip()  # a marker-only block waits for the actual end
            if not pub:
                continue
            if self.phone_claim and not self.streamed:
                self.host.turn_queued_note(False)
            if not self.streamed:
                self.host.st.log("shared_text_streamed")
            self.streamed.append(pub)
            self.host.agent_text(pub)

    def _turn_begins(self, prompt_id=None):
        self.turn_prompt_id = prompt_id if isinstance(prompt_id, str) and prompt_id else None
        self.receipt_gen = None
        self.turn_closed = False
        self.turn_gen += 1
        self._clear_texts()
        self.last_tool = None

    @staticmethod
    def _hello_text_digest(text):
        return hashlib.sha256(public_text(text).strip().encode("utf-8", "replace")).digest()

    def _remember_hello_diagnostic(self, text, explicit, issued):
        from .claude_auth import switch_failure

        reason = switch_failure(text)
        if reason or explicit:
            self.record_hello_error(reason)
        identity = (issued, self.turn_gen)
        if getattr(self, "_hello_synthetic", ())[:2] != identity:
            self._hello_synthetic = (*identity, set())
        digests = self._hello_synthetic[2]
        if len(digests) < 16:
            digests.add(self._hello_text_digest(text))
        else:
            digests.add(None)  # Overflow: certify only observed model text, never an unverified Stop body.

    def _turn_output(self, msg, blocks, cwd=None):
        if not isinstance(blocks, list):
            blocks = [{"type": "text", "text": blocks}] if isinstance(blocks, str) else []
        if self.turn_closed:
            self.turn_closed = False
        self.turn_last_msg = msg.get("id")
        # Native logs can split one assistant message over several transcript records.
        message = self.turn_last_msg if isinstance(self.turn_last_msg, str) and self.turn_last_msg else object()
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and str(b.get("text") or "").strip():
                self.turn_texts.append(b["text"])
                self.turn_text_messages.append(message)
                self.last_tool = None
            elif b.get("type") == "thinking" and str(b.get("thinking") or "").strip():
                self.turn_thinking = (msg.get("id"), b["thinking"])
            elif b.get("type") == "tool_use" and isinstance(b.get("name"), str):
                if b["name"] not in (*END_TURN_TOOLS, "AskUserQuestion"):
                    self.turn_tool_messages.add(message)
                if self.wakeup_end:
                    self.wakeup_end.cancel()
                    self.wakeup_end = None
                self._stream_texts()
                if self.phone_turn and self.phone_seen and getattr(self.host, "peers", None) is not None:
                    # the native Bash cwd (Claude records it per line; the shell may have cd'd); attach keeps the root ceiling
                    self.host.peers.xfer.broker.register(b.get("id"), b["name"], b.get("input"),
                                                         cwd if isinstance(cwd, str) and os.path.isabs(cwd) else self.cfg["dir"])
                self.last_tool = (b["name"][:40], tool_what(b["name"], b.get("input")), handoff.now(), b.get("id"))
                if isinstance(b.get("id"), str):
                    self.tool_digests[b["id"]] = card_digest(b["name"], b.get("input"))
                    while len(self.tool_digests) > 64:
                        self.tool_digests.pop(next(iter(self.tool_digests)))
                if b["name"] in END_TURN_TOOLS and b.get("id"):
                    self.turn_wakeup = True
                    self.endturn_ids.add(b["id"])

    def _tool_results(self, blocks):

        for b in blocks:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            if getattr(self.host, "peers", None) is not None:
                self.host.peers.xfer.broker.complete(b.get("tool_use_id"), not b.get("is_error", False), b.get("content"))
            ident = b.get("tool_use_id")
            digest = self.tool_digests.pop(ident, None)
            if digest:
                # Detect a native result even when Escape produces no callback.
                self.ask_answered.pop(digest, None)
                futs = [f for f in self.open_cards.pop(digest, []) if not f.done()]
                for f in futs:
                    f.set_result(True)
                if futs:
                    self.host.st.log("shared_card_withdrawn", event="tool_result", count=len(futs))
            if self.last_tool and ident == self.last_tool[3]:
                self.last_tool = (self.last_tool[0], self.last_tool[1], None, ident)   # finished: the model thinks on
            if ident in self.endturn_ids:
                self.endturn_ids.discard(ident)
                if not self.stop_since_end and not self.turn_closed:
                    loop = self.loop
                    if loop is None:
                        with contextlib.suppress(RuntimeError):
                            loop = asyncio.get_running_loop()
                    if loop is None:
                        continue
                    if self.wakeup_end:
                        self.wakeup_end.cancel()
                    self.wakeup_end = loop.call_later(WAKEUP_CONTINUATION_WAIT, self._wakeup_timeout,
                                                     self.turn_gen, (self.session or {}).get("sessionId"))

    def _ask_watch(self, digest, answers):

        import time
        self.ask_answered[digest] = (dict(answers), time.monotonic())
        loop = self.loop
        if loop is None:
            with contextlib.suppress(RuntimeError):
                loop = asyncio.get_running_loop()
        if loop is not None:
            loop.call_later(ASK_RESCUE_S, self._ask_rescue, digest)

    def _ask_rescue(self, digest, why="timer"):

        keys = [digest] if digest is not None else list(self.ask_answered)
        for d in keys:
            item = self.ask_answered.pop(d, None)
            if item is not None and self.session is not None:
                task = asyncio.ensure_future(self._ask_send(item[0], why))
                self.ask_tasks.add(task)
                task.add_done_callback(self.ask_tasks.discard)

    async def _ask_send(self, answers, why):
        lang = getattr(self.host, "lang", "zh")
        ok = True
        try:
            await asyncio.to_thread(claude_send, self.session, ask_answer_text(answers, lang))
        except (OSError, ValueError, ConnectionError, KeyError, TypeError):
            ok = False
        self.host.st.log("shared_ask_rescue", why=why, result="sent" if ok else "error", n=len(answers))
        with contextlib.suppress(Exception):
            self.host.agent_notice(pick(lang,
                "Agent J 主机上的问卷弹窗没有收到你在手机上的回答。" + ("已把你的回答作为文字发给 Agent；" if ok else "回答没能转交给 Agent；")
                + "如果Agent J 主机上那个问卷还开着，在Agent J 主机上按 Esc 关掉它，Agent 就会按你的回答继续。",
                "The question dialog on the Agent J host did not take your phone answer. "
                + ("Your answer was sent to the Agent as text; " if ok else "The answer could not be handed to the Agent; ")
                + "if the question is still open on the Agent J host, press Esc there and the Agent continues with your answer."))

    def _wakeup_timeout(self, gen, sid):
        self.wakeup_end = None
        if sid and sid == (self.session or {}).get("sessionId") and gen == self.turn_gen:
            self._empty_stop_end(gen)

    def _schedule_empty_stop(self):
        loop = self.loop
        if loop is None:
            with contextlib.suppress(RuntimeError):
                loop = asyncio.get_running_loop()
        if loop is not None:
            loop.call_later(EMPTY_STOP_WAIT, self._empty_stop_end, self.turn_gen)

    def _empty_stop_end(self, gen):

        if self.transcript is not None and self.transcript.is_file():
            with contextlib.suppress(OSError, ValueError):
                self.read_transcript()
        if gen != self.turn_gen or self.turn_closed or self.stop_since_end or self.wakeup_end:
            return
        self.turn_closed = True
        reply = self._turn_reply()
        self.host.st.log("shared_turn_end_empty_stop", reply=bool(reply))
        self._end_without_stop(reply)

    def _display_reply(self, reply):
        from .silent import has_edge_marker, is_silent, strip_markers
        system_report = self._system_report_turn()
        texts = self.turn_texts
        if self.turn_tool_messages and (system_report or
                (not self.phone_turn and getattr(self.host, "desktop_turn", None) is None)):
            # A tool preamble is intermediate output, even if a later marker-only
            # Stop would otherwise recover it as a standalone report.
            texts, preambles = [], set()
            for message, body in zip(self.turn_text_messages, self.turn_texts):
                if message in self.turn_tool_messages:
                    preambles.add(public_text(body).strip())
                else:
                    texts.append(body)
            final = public_text(reply).strip()
            if final in preambles and not any(public_text(body).strip() == final for body in texts):
                reply = "[silent]"
        if system_report and is_silent(reply):
            if self.turn_wakeup or not strip_markers(reply).strip():
                # Preserve a separate public report on a later marker-only or scheduled end.
                report = [b for b in texts if b.strip() and not has_edge_marker(b)]
                if report:
                    return "\n\n".join(report)
            return reply
        # An explicit no-reply in a group, mail or other recipient's channel
        # remains that channel's contract. Only the main owner display recovers prose.
        if self.phone_turn and (self.pending_source or {}).get("kind") not in ("phone", "automation", "system"):
            return reply
        if not self.turn_wakeup and not is_silent(reply):
            return reply
        blocks = list(texts)
        if not blocks or blocks[-1].strip() != reply.strip():
            blocks.append(reply)
        streamed = self.streamed if self.phone_turn else ()
        visible = [strip_markers(block).strip() for block in blocks if block.strip() and not (system_report and is_silent(block))]
        pending = [block for block in visible if block and public_text(block) not in streamed]
        if pending:
            return "\n\n".join(pending)
        return next((block for block in reversed(visible) if block), reply)

    def _turn_reply(self):

        if self.turn_texts:
            return self._display_reply(self.turn_texts[-1].strip())
        if self.phone_turn and provenance.is_owner(self.pending_source) and self.turn_thinking \
                and self.turn_thinking[0] == self.turn_last_msg:
            return self.turn_thinking[1].strip()
        return ""

    def _turn_recorded_end(self):

        if self.turn_closed:
            return                      # the turn_duration after the end-turn tool's result: already handled
        if self.stop_since_end:
            self.stop_since_end = False
            # Stop's callback and the transcript observer may run in either order.
            # _finish_stop consumes the public blocks and clears this generation.
            return
        self.turn_closed = True
        reply = self._turn_reply()
        loop = self.loop
        if loop is None:
            with contextlib.suppress(RuntimeError):
                loop = asyncio.get_running_loop()
        if loop is None:
            return
        loop.call_later(TURN_END_GRACE, self._end_without_stop, reply, self.turn_gen)

    def _end_without_stop(self, reply, gen=None):
        import time
        if gen is not None and gen != self.turn_gen:
            return  # an older end cannot consume the next generation's page or prose
        if self.stop_since_end:         # the native Stop came after all (later than the transcript's end record)
            self.stop_since_end = False
            return
        # Deduplicate transcript and Stop completion by turn generation.
        claimed = self.stop_claimed
        if (gen is not None and gen in self.stop_gens) or (
                reply and claimed and claimed[2] == self.turn_gen and claimed[0] == public_text(reply) and time.monotonic() - claimed[1] < 60):
            self.host.st.log("shared_turn_end_dup_dropped")
            return
        phone = self.phone_turn and (self.phone_seen or self.phone_claim or shared_turn_origin.display_received(self))
        self.host.st.log("shared_turn_end_no_stop", phone=phone, reply=bool(reply))
        self._withdraw_answered("Stop", {})
        end = getattr(self.state, "end_without_stop", None)
        if end:
            end(reply or None)
        if reply:
            tail = self.turn_texts[-1] if self.turn_texts else reply
            self.end_claimed = TranscriptEnd((self.session or {}).get("sessionId"), self.turn_gen,
                                             getattr(self.native_request, "nonce", None), self.turn_prompt_id,
                                             {public_text(reply).strip(), public_text(tail).strip()})
            self._finish_stop(reply, source="turn-end", gen=self.turn_gen)
            return
        self._clear_texts()
        if self.untrusted_state == "running":
            self.untrusted_state = None
        self.native_turn = self.peer_low = False
        self.ended_at = time.time()
        emit = getattr(self.host, "emit", None)
        if emit:
            emit("shared_stop", agent="claude", phone=self.phone_turn, phone_input=phone, source="turn-end-empty")
        if phone and self.streamed:
            self.phone_reply_seen = True
            self.done.set()
        elif phone:
            if self.phone_claim:
                self.host.turn_queued_note(False)
            self.phone_reply_seen = True
            text = humane.of(self, "shared.empty_turn")
            note = getattr(self.host, "turn_wait_note", None)
            if note:
                note(text, final=True)
            else:
                self.host.agent_notice(text)
            self.done.set()
        else:
            self.host.desktop_end()
            self.system_done.set()

    def _handoff_context(self, source) -> str:

        lang = getattr(self.host, "lang", "zh")
        if source == "compact" and handoff.fresh(None):
            return "\n\n" + handoff.recover_text(lang, "compact", True)
        if source == "clear" and handoff.mtime(handoff.CLEAR) is not None:
            # Apply the host recovery once.
            return "\n\n" + handoff.recover_text(lang, "clear", True, handoff.path(handoff.CLEAR)) + (
                " If it is gone, it was renamed " + handoff.CLEAR_USED + " in the same folder: read that." if lang == "en" else
                "如果找不到，它已在同一目录改名为 " + handoff.CLEAR_USED + "，读那个。")
        return ""

    def _schedule_recover(self, kind, has, trigger=None):
        loop = self.loop
        if loop is None:
            with contextlib.suppress(RuntimeError):
                loop = asyncio.get_running_loop()
        if loop is None:
            return
        self.recover_at = handoff.now()
        self._compact_read_wait = None
        if self.recover_task and not self.recover_task.done():
            self.recover_task.cancel()
        self.recover_task = loop.create_task(self._recover(kind, has, self.turn_began_at, trigger))

    async def _recover_ready(self, kind, began, gen, patient):
        """None = idle, nobody else started a turn: send now; else why not. #0303: a manual /compact or a /clear waits
        RECOVER_BUSY_WAIT for the session to settle (it used to give up after 5 s — TB 10-13…10-17: `busy`, the owner
        waited); an automatic compaction keeps the 5 s look (a running turn goes on by itself)."""
        stale = 0
        tries = int(handoff.RECOVER_BUSY_WAIT / 0.25) if patient else 20
        why = None
        for _ in range(max(1, tries)):
            if self.turn_began_at != began or getattr(self, "turn_gen", 0) != gen or self.phone_turn:
                return "new_turn"
            if self.session is None or self.host.stopped() is True:
                return "offline"
            if self.state.status not in ("idle", "none"):
                why = "busy"            # Claude Code's automatic compaction inside a turn: the turn goes on by itself
            elif not await asyncio.to_thread(self._registry_quiet):
                why = "busy"
            elif self.native_turn and stale < 2:
                # Clear stale busy state when the native registry and host are idle.
                stale += 1
                why = "busy"
            else:
                if self.native_turn:
                    self.native_turn = False
                    self.host.st.log("shared_native_turn_stale", why="recover", kind=kind)
                return None
            await asyncio.sleep(0.25)
        return why

    async def _recover(self, kind, has, began, trigger=None):
        """P151 + #0303: the host's own 〔Agent J 系统提示〕 after a compaction / a /clear, delivered without waiting for the
        owner. A socket write is not a turn: the phone line 「…在翻交接笔记…」 is posted only once Claude Code started the
        native turn (UserPromptSubmit → turn_gen moves, the page turns blue). No start within RECOVER_START_WAIT or a
        failed write → re-send, RECOVER_TRIES attempts in all, each logged; then a truthful 「没能自动送到」 line."""
        await asyncio.sleep(handoff.RECOVER_DELAY)
        patient = trigger != "auto"
        gen = getattr(self, "turn_gen", 0)
        lang = getattr(self.host, "lang", "zh")
        where = None
        sent_once = False
        for attempt in range(1, handoff.RECOVER_TRIES + 1):
            why = await self._recover_ready(kind, began, gen, patient)
            if why == "new_turn" and sent_once:
                why = None              # our earlier write was taken late: that turn is the recovery
                started = True
            elif why:
                self.host.st.log("shared_handoff_recover", kind=kind, result=why, handoff=bool(has), attempt=attempt)
                return                  # busy after a write: the session is working (blue) — no claim either way
            else:
                started = False
            if not started:
                if kind == "clear" and where is None:
                    where = handoff.take_clear()
                    if where is None:
                        return
                text = handoff.recover_text(lang, kind, bool(has), where)
                try:
                    peers = getattr(self.host, "peers", None)
                    recovery = getattr(getattr(peers, "xfer", None), "recovery_source", None)
                    candidate = recovery(self) if callable(recovery) else None
                    from .owner_grant import resume_source
                    source = resume_source(candidate) if isinstance(candidate, dict) else provenance.system()
                    self._host_turn()
                    self._compact_recover_prompt = text if kind == "compact" and has and handoff.fresh(None) else None
                    self.pending_source = self.native_source = source
                    gen = getattr(self, "turn_gen", 0)
                    await asyncio.to_thread(claude_send, self.session, text, source)
                except (OSError, ConnectionError, KeyError, TypeError):
                    self.host.st.log("shared_handoff_recover", kind=kind, result="send_failed", handoff=bool(has),
                                     attempt=attempt)
                    await asyncio.sleep(handoff.RECOVER_GAP)
                    continue
                sent_once = True
                self.host.st.log("shared_handoff_recover", kind=kind, result="sent", handoff=bool(has), attempt=attempt)
                deadline = asyncio.get_running_loop().time() + handoff.RECOVER_START_WAIT
                while getattr(self, "turn_gen", 0) == gen and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.1)
                started = getattr(self, "turn_gen", 0) != gen
            if started:
                self.host.st.log("shared_handoff_recover", kind=kind, result="started", handoff=bool(has), attempt=attempt)
                if kind == "compact":
                    if not has or not handoff.fresh(None):
                        self._compact_read_wait = None
                        self.host.agent_notice("没找到新交接（文件不存在或已超过 24 小时）。" if lang != "en" else
                                               "No fresh handoff found (missing or older than 24 hours).")
                else:
                    self.host.agent_notice(handoff.phone_line(lang, kind))
                return
            self.host.st.log("shared_handoff_recover", kind=kind, result="not_started", handoff=bool(has), attempt=attempt)
            began, gen = self.turn_began_at, getattr(self, "turn_gen", 0)
            await asyncio.sleep(handoff.RECOVER_GAP)
        self.host.st.log("shared_handoff_recover", kind=kind, result="gave_up", handoff=bool(has))
        humane.continue_notice(self.host, humane.say("recover.stalled", lang))

    async def _handoff_prep(self) -> bool:

        lang = getattr(self.host, "lang", "zh")
        handoff.ensure()
        before = handoff.mtime(handoff.COMPACT)
        self.system_done.clear()
        text = handoff.prep_text(lang)
        self._prep_unaccepted, self._prep_text, self._prep_taken = False, text, asyncio.Event()
        gen = self.turn_gen
        if self.cur_cmd is not None:    # 0378 Q1: what is happening, on the command's page (not the idle-wait line)
            self.host.cmd_waiting(self.cur_cmd, pick(lang, "正在让主会话先写交接…", "Asking the main session to write the handoff first…"))
        try:
            self._host_turn()
            await asyncio.to_thread(claude_send, self.session, text, provenance.system())
        except (OSError, ConnectionError, KeyError, TypeError):
            self._prep_text = None
            self.host.st.log("shared_handoff_prep", result="send_failed")
            return False
        try:
            # acceptance has its own bound (as a phone Send's): its prompt hook / transcript record, a turn that began,
            # or the turn's end. PREP_WAIT is only for a handoff turn that did start.
            end = time.monotonic() + min(native_advisory.CONTROL_ACCEPT_WAIT, handoff.PREP_WAIT)
            while not (self._prep_taken.is_set() or self.system_done.is_set() or self.turn_gen != gen
                       or self.state.status == "working"):
                if time.monotonic() >= end:
                    try:
                        row = await asyncio.to_thread(native_advisory.registry, self)
                    except (OSError, ValueError, TypeError, KeyError):
                        row = None
                    self._prep_unaccepted = True
                    self.host.st.log("shared_control_unaccepted", cmd="compact", stage="handoff",
                                     registry=str((row or {}).get("status"))[:12], waiting_for=native_advisory.waiting_for(row),
                                     menu=None, level="warning")
                    self.host.st.log("shared_handoff_prep", result="unaccepted")
                    return False
                await asyncio.sleep(.1)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.system_done.wait(), handoff.PREP_WAIT)
        finally:
            self._prep_text = None
        after = handoff.mtime(handoff.COMPACT)
        ok = after is not None and after != before
        self.host.st.log("shared_handoff_prep", result="ok" if ok else "missing")
        return ok

    def _registry_quiet(self) -> bool:

        live = claude_sessions(self.cfg["dir"], (self.session or {}).get("sessionId", "")) if self.session else []
        if not live:
            return False
        reg = live[0].get("status")
        return reg == "idle" or (reg in ("shell", "busy") and (reg == "shell" or bool(self.bg_live))
                                 and self.state.status in ("idle", "none") and not self.phone_turn)

    def _background_active(self) -> bool:
        return bool(((self.bg_live and self.bg_live_gen == self._generation()) or self._nested_now())
                    and not (self.__dict__.get("_reg_status") == "idle" and time.monotonic() - self._reg_since >= BUSY_FALLBACK_S))

    def _registry_idle(self) -> bool:
        live = claude_sessions(self.cfg["dir"], (self.session or {}).get("sessionId", "")) if self.session else []
        return bool(live) and live[0].get("status") == "idle"

    def submit(self, text):
        from .switch_harness import HelloSend, HandoffSend
        if isinstance(text, (HelloSend, HandoffSend)):
            text._switch_epoch = getattr(self, "_switch_epoch", 0)
        if isinstance(text, HelloSend):
            self._hello_pending, self._hello_failed = True, False
        from . import claude_steer
        if claude_steer.on(self) or self.steer_n:       # one is still on its way in: whatever follows waits for it
            return claude_steer.submit(self, text, super().submit)
        super().submit(text)

    def steer_queued(self):
        from . import claude_steer
        claude_steer.queued(self)

    def handed_over(self):
        from . import claude_steer
        return bool(claude_steer.unread(self))

    async def settle_inserts(self):
        from . import claude_steer
        await claude_steer.settle(self)

    def _steer_bg(self, coro):
        from . import bg
        return bg.spawn(coro, "claude_steer", bg.host_log(self.host))

    def hello_deferred(self):
        return bool(getattr(self, "_hello_pending", False) or getattr(self, "_hello_waiting", False))

    def _hello_dropped(self):
        from .switch_harness import HelloSend
        if isinstance(self.cur_send, HelloSend):
            self._hello_pending, self._hello_failed = False, True

    async def _switch_idle(self):
        # The existing adapter queue owns this fixed host turn; cancellation drops it.
        from .switch_harness import HelloSend, HandoffSend
        if not isinstance(self.cur_send, (HelloSend, HandoffSend)):
            return True
        if getattr(self.cur_send, "_switch_epoch", 0) != getattr(self, "_switch_epoch", 0):
            return False
        self._hello_waiting = isinstance(self.cur_send, HelloSend)
        try:
            while self.native_busy() or not await asyncio.to_thread(self._registry_idle):
                if self.halting or self.host.stopped() or getattr(self.host, "agent", None) is not self or getattr(self.cur_send, "_switch_epoch", 0) != getattr(self, "_switch_epoch", 0):
                    return False
                await asyncio.sleep(.25)
            return (not self.halting and not self.host.stopped() and getattr(self.host, "agent", None) is self
                    and getattr(self.cur_send, "_switch_epoch", 0) == getattr(self, "_switch_epoch", 0))
        finally:
            self._hello_waiting = False

    async def turn(self, text):
        if self.session is None and not await self.attach():
            self._hello_dropped()
            return
        from . import claude_steer
        since, self._taken_back = getattr(self, "_switch_epoch", 0), asyncio.Event()     # set = "stop everything" took it back
        insert = claude_steer.adopted(self)          # already in Claude Code: this turn is its own, nothing is written again
        if insert is None:
            await self._model_first()
        if insert is None and not await self.menu_desk.wait_clear():
            self._hello_dropped()
            return
        if not await self._switch_idle():
            self._hello_dropped()
            return
        while self.native_lock.locked() and not self.halting and self.host.stopped() is not True:
            await asyncio.sleep(.05)            # keys are going into the terminal's menu right now: no message beside them
        # Cross-session messages need not emit UserPromptSubmit in every native
        # version; the phone turn boundary must also revoke prior risk grants.
        self._risk_reset()
        self.done.clear()
        self.input_seen.clear()
        self.phone_turn = True
        self.phone_seen = self.phone_reply_seen = self.phone_claim = False
        self.phone_anchored, self.streamed, self.flushed = False, [], len(self.turn_texts)
        source = provenance.normalize(getattr(getattr(self, "cur_send", None), "source", None))
        if provenance.is_owner(source):
            self._model_old()                   # nothing else ran since the lock was free: still the model that answers
        shared_turn_origin.prepare(self, source)
        if insert is not None:
            text = insert.text
        self.pending_source = self.native_source = source
        self.pending_text = provenance.body(text, source)   # what the transcript / prompt will show
        # 0313-open: the exact envelope claude_send writes — the prompt hook may add its context for it (never a latch)
        addr = self.session.get("messagingSocketPath") if isinstance(self.session, dict) else None
        sender = provenance.delivery_source(self.cur_send, source)
        # Keep the job's original escaping and authority even when the sender is Host.
        wire_text = self.pending_text if sender != source else text
        self.native_request = shared_turn_origin.mint(self, self.cur_send, self.pending_text) if insert is None else insert.att
        if insert is None:
            claude_steer.stamp(self, self.native_request)
        self._pending_envelope = (provenance.envelope(addr, wire_text, sender, getattr(self.native_request, "tag", ""))
                                  if isinstance(addr, str) else None)
        if getattr(self.cur_send, "background_done_ids", None):
            self.cur_send.await_background_readback = True
        if not provenance.is_owner(source):
            self._mark_untrusted("pending")
        try:
            from .switch_harness import HelloSend
            if isinstance(self.cur_send, HelloSend):
                self._hello_at = time.time()
                self._hello_pending = False
            if insert is None:
                row = claude_steer.hand(self, wire_text, sender, since)
                if isinstance(self.session, dict):
                    self.session["_agentj_transcript_attestation"] = self.native_request
                try:
                    await self.deliver(lambda: asyncio.to_thread(claude_send, self.session, wire_text, sender))
                finally:
                    if isinstance(self.session, dict):
                        self.session.pop("_agentj_transcript_attestation", None)
                    claude_steer.written(self, row)
            elif not await claude_steer.taken(self, insert):
                return
            try:
                await asyncio.wait_for(self._input_or_stop(), CLAUDE_INPUT_WAIT)
            except asyncio.TimeoutError:
                from . import claude_inbound
                # Display consumption keeps this Send alive through its native final;
                # it never sets the strict input/owner-attestation latches.
                accepted = (self.input_seen.is_set() or shared_turn_origin.display_received(self)
                            or await self._wait_busy_input(claude_inbound))
                if not accepted and not self._taken_back.is_set():
                    lang = self.cfg.get("language", "zh")
                    self.host.st.log("shared_input_unaccepted", agent="claude", waited=CLAUDE_INPUT_WAIT)
                    # Timeout is queue bookkeeping, not a native refusal. The existing
                    # page renderer owns the queue card; no separate unreceived sentence.
                    from . import held
                    tid = held.note(self.host, "") if hasattr(self.host, "hist") and hasattr(self.host, "hist_update") else None
                    if tid is not None:
                        self.held = (self.held + [(tid, self.pending_text)])[-5:]
                    # 0378: not taken by a native that is neither busy nor holding by the owner's setting = stuck
                    native_advisory.unaccepted(self, tid, self.native_busy() or claude_inbound.hold_reason(self.cfg.get("dir")))
                    return
            if self._taken_back.is_set():
                return                              # everything was stopped before Claude Code read it: refused there (claude_steer)
            native_advisory.recovered(self)
            unanswered.note(self.host, self.cur_send, (self.session or {}).get("sessionId"))
            await self._await_turn_end()
        except asyncio.TimeoutError:
            if await self._idle_reply():
                return
            if self.streamed:
                self.host.st.log("shared_turn_end_streamed")
                self.phone_reply_seen = True
                return
            lang = getattr(self.host, "lang", "zh")
            why = self._wait_line(lang, self._turn_waited())
            text = (pick(lang, "共享 Claude 没有确认这一回合结束：", "The shared Claude never confirmed the end of this turn: ")
                    + why + pick(lang, "。请在Agent J 主机核实。", ". Please check the Agent J host."))
            note = getattr(self.host, "turn_wait_note", None)
            if note:
                fn = getattr(self.host, "turn_failed", None)
                if fn:
                    fn()
                note(text, final=True)
            else:
                self.fail_notice(text)
        finally:
            if self.phone_reply_seen:
                unanswered.clear(self.host)
            self.phone_turn = self.phone_claim = False
            self._pending_envelope = None
            native_advisory.turn_ended(self)
            self.wait_more = None
            note = getattr(self.host, "turn_wait_note", None)
            if note:
                note(None)

    async def _input_or_stop(self):
        waits = [asyncio.ensure_future(e.wait()) for e in (self.input_seen, self._taken_back)]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()

    async def _idle_reply(self) -> bool:

        reply = self._turn_reply() if self.phone_seen or self.phone_claim else ""
        if reply and await asyncio.to_thread(self._registry_idle):
            self.host.st.log("shared_turn_end_no_stop", phone=True, reply=True, via="registry-idle")
            self._end_without_stop(reply)
            return True
        return False

    def _turn_waited(self) -> float:
        import time
        return time.monotonic() - (self.turn_wait_t0 or time.monotonic())

    def _wait_line(self, lang, secs) -> str:

        mins = max(1, int(secs // 60))
        tool = self.last_tool
        if tool and tool[2] is not None:
            name = tool[0] + ("：" + tool[1] if tool[1] and lang == "zh" else ": " + tool[1] if tool[1] else "")
            run = max(1, int((handoff.now() - tool[2]) // 60))
            return pick(lang, f"正在等待 {name}（已 {run} 分钟）", f"waiting for {name} ({run} min)")
        if tool:
            return pick(lang, f"{tool[0]} 已结束，Agent J 还在想（已 {mins} 分钟没有回复）",
                        f"{tool[0]} finished; Agent J is still thinking (no reply for {mins} min)")
        return pick(lang, f"Agent J 还在想（已 {mins} 分钟没有回复）", f"Agent J is still thinking (no reply for {mins} min)")

    def _show_wait(self, stall=False):
        note = getattr(self.host, "turn_wait_note", None)
        if not note:
            return
        lang = getattr(self.host, "lang", "zh")
        line = self._wait_line(lang, self._turn_waited())
        if stall:
            line = pick(lang, "共享 Claude 还没结束这一回合：", "The shared Claude has not ended this turn: ") + line
        note(line, stall=stall)

    async def _await_turn_end(self):

        import time
        loop = asyncio.get_running_loop()
        self.turn_wait_t0 = time.monotonic()
        self.wait_more = asyncio.Event()
        limit, stalled = loop.time() + TURN_WAIT, False
        while not self.done.is_set():
            left = limit - loop.time()
            if left <= 0:
                if stalled:
                    raise asyncio.TimeoutError
                if await self._idle_reply():
                    return
                stalled = True
                limit = loop.time() + TURN_WAIT
                self.host.st.log("shared_turn_stall", tool=(self.last_tool or ("-",))[0])
                self._ask_rescue(None, why="stall")
                self._show_wait(stall=True)
                continue
            waits = [asyncio.ensure_future(self.done.wait()), asyncio.ensure_future(self.wait_more.wait())]
            try:
                await asyncio.wait(waits, timeout=min(left, 10), return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in waits:
                    w.cancel()
            if self.done.is_set():
                return
            if self.wait_more.is_set():
                self.wait_more.clear()
                stalled, limit = False, loop.time() + TURN_WAIT
                self.host.st.log("shared_turn_wait_more")
                self._show_wait()
            elif self._turn_waited() >= WAIT_NOTE_AFTER:
                self._show_wait(stall=stalled)

    def native_busy(self) -> bool:
        return (self.state.status == "working" or self.native_turn or self.state.snapshot().get("compacting") is True
                or self.status == "compacting")

    async def _wait_busy_input(self, claude_inbound) -> bool:
        if not self.native_busy() or claude_inbound.hold_reason(self.cfg.get("dir")):
            return False
        self.phone_claim = True
        self.host.turn_queued_note(True)
        deadline = asyncio.get_running_loop().time() + DESKTOP_IDLE_WAIT
        try:
            while not (self.input_seen.is_set() or self.done.is_set() or self._taken_back.is_set() or getattr(self.native_request, "received", False)):
                left = deadline - asyncio.get_running_loop().time()
                if left <= 0:
                    return False
                await self._merge_queued()
                waits = [asyncio.ensure_future(self.input_seen.wait()), asyncio.ensure_future(self.done.wait())]
                try:
                    await asyncio.wait(waits, timeout=min(left, .25), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for w in waits:
                        w.cancel()
            return True
        finally:
            self.host.turn_queued_note(False)

    async def _merge_queued(self) -> None:

        q = getattr(self.q, "_queue", None)
        nxt = q[0] if q else None
        from .switch_harness import HelloSend, HandoffSend
        # A notice must get its own native turn. In particular, an unverified
        # completion has unknown provenance and must stay separate too.
        if (isinstance(nxt, (HelloSend, HandoffSend))
                or any(provenance.normalize(getattr(send, "source", None))["kind"] in ("system", "automation")
                       or getattr(send, "background_done_ids", None)
                       or getattr(send, "goal_step", None)
                       or getattr(send, "goal_plan_request", None)
                       for send in (getattr(self, "cur_send", None), nxt))):
            return
        from . import claude_steer
        if (claude_steer.on(self) or claude_steer.unread(self)) and claude_steer.own_page(self, nxt):
            return                      # it goes in on its own (claude_steer), one page each
        if getattr(nxt, "sid", None) is None or self.halting or not self.session:
            return
        since = getattr(self, "_switch_epoch", 0)
        self.q.get_nowait()
        if not await nxt.wait_ready() or nxt.state == "cancelled":
            return
        from . import continuation
        continuation.accepted(self, nxt)        # 0311 F1: queued before the running turn opened its grant → void it here
        merged = getattr(self.host, "turn_merged", None)
        if merged:
            merged()
        self.cur_send = nxt
        from . import trust_taint
        read = trust_taint.tainted(self)              # S2/S3: merged into the running turn — what it read stays read
        try:
            start = self.host.agent_turn_start      # a Host subclass may keep the older (text, send) signature
            start(nxt.text, nxt, **({"merged": True} if "merged" in inspect.signature(start).parameters else {}))
        finally:
            trust_taint.restore(self, read)
        from . import compactprep
        text = compactprep.decorate(self, nxt)
        source = provenance.normalize(getattr(nxt, "source", None))
        shared_turn_origin.prepare(self, source)
        self.pending_source, self.pending_text = source, provenance.body(text, source)
        self.native_source = source
        self.native_request = shared_turn_origin.mint(self, nxt, self.pending_text)
        claude_steer.stamp(self, self.native_request)
        if self.native_request is not None and source == provenance.phone():
            self.phone_seen = False   # the preceding input's receipt cannot attest this newly merged Send
        if not provenance.is_owner(source):
            self._mark_untrusted("pending")
        self.host.turn_queued_note(True)
        row = claude_steer.hand(self, text, source, since)
        if isinstance(self.session, dict):
            self.session["_agentj_transcript_attestation"] = self.native_request
        try:
            await self.deliver(lambda: asyncio.to_thread(claude_send, self.session, text, source))
        finally:
            if isinstance(self.session, dict):
                self.session.pop("_agentj_transcript_attestation", None)
            claude_steer.written(self, row)

    def _esc_sent(self):
        self._stop_esc_at = time.monotonic()
        self._stop_esc_turn = (self._stop_esc_at, getattr(self, "turn_gen", None), getattr(self, "cur_send", None))

    def _new_turn_since_esc(self) -> bool:
        """The next message opened its own turn after that Esc: this Stop is for that one. (Off with claude_steer: as before it.)"""
        from . import claude_steer
        if not claude_steer.on(self):
            return False
        at, gen, send = getattr(self, "_stop_esc_turn", (None, None, None))
        return (at is not None and at == self._stop_esc_at and gen != getattr(self, "turn_gen", None)
                and send is not getattr(self, "cur_send", None) and getattr(getattr(self, "native_request", None), "received", False) is True)

    async def halt(self, clear_queue=True, expected_target=None):
        from . import continuation
        continuation.invalidate(self)
        if expected_target is not None:
            from .main_thread import interrupt_route
            if not expected_target.live(self) or not interrupt_route(self)[0]:return False
            # This branch is only the Host-owned PTY. No await/Herdr thread can
            # replace the target between this final check and the Esc write.
            if not expected_target.live(self):return False
            os.write(expected_target.master,b"\x1b")
            self._stop_esc_at=time.monotonic()
            if expected_target.claude_done is not None:expected_target.claude_done.set()
            return True
        self.halting = True
        if self.control_name:
            self.control_ack.set()  # wake the wait; halting prevents a success claim
        busy = self.status == "working" or self.state.status == "working"
        if clear_queue:
            self._switch_epoch = getattr(self, "_switch_epoch", 0) + 1
            if self.hello_deferred():
                self._hello_pending, self._hello_waiting, self._hello_failed = False, False, True
            while not self.q.empty():
                item = self.q.get_nowait()
                if getattr(self.host, "queue_dropped", None):
                    self.host.queue_dropped(item)
            from . import claude_steer
            claude_steer.cancel(self)            # what Claude Code holds and has not read is taken back too
        # Esc must never answer a native approval dialog — while one of ours is open for it. With none, in Agent J's own
        # background terminal, nobody else can: Stop is the owner's word, and Esc there cancels the tool and ends the turn.
        orphan = (self.state.status == "waiting" and native_advisory.owned(self)
                  and native_advisory.blocked(self, {"status": getattr(self, "_reg_status", None)}))
        if self.state.status == "waiting" and not orphan:
            self.cannot_halt(pick(getattr(self.host, "lang", "zh"), "请先处理审批卡片。", "Resolve the approval card first."))
            return False
        if getattr(getattr(self, "menu_desk", None), "current", None):
            if session_stuck.current(self.host) or not session_stuck._card_live(self.menu_desk):
                # 0311: no live card for this menu (or the session is judged stuck): say the way out that works
                self.cannot_halt(pick(getattr(self.host, "lang", "zh"),
                                      "会话卡在 Claude Code 的一个提示框上。点「恢复会话连接」（或 设置 → 紧急修复 →「一键修复」）重启这个会话，对话会接着原来的。",
                                      "The session is stuck at a Claude Code dialog. Tap Reconnect session (or Settings → Emergency repair → "
                                      "One-tap repair) to restart it; the conversation continues."))
            else:
                self.cannot_halt(pick(getattr(self.host, "lang", "zh"), "Claude Code 正停在菜单，请在菜单卡片里选择退出。", "Claude Code is in a menu; choose Exit on its card."))
            return False
        if not (busy or orphan) or not self.session:
            return busy
        if getattr(self, "_stop_esc_pending", False) or (time.monotonic() - getattr(self, "_stop_esc_at", float("-inf")) < 2.0
                                                         and not self._new_turn_since_esc()):
            return busy                 # a second tap on the same turn: two Esc in a row open Claude Code's rewind menu
        if self.native and self.native.pid == self.session["pid"] and self.master is not None:
            os.write(self.master, b"\x1b")
            if orphan:
                self.state.end_without_stop()      # a cancelled dialog sends no Stop hook
                self.native_turn = False
            self._esc_sent()
            self.done.set()
            return True
        # Relay's validated Herdr route, bound to an exact session id.
        from .shared_interrupt import interrupt
        self._stop_esc_pending = True
        try:
            result = await asyncio.to_thread(interrupt, self.session)
        finally:
            self._stop_esc_pending = False
        if result == "sent":
            self._esc_sent()
            self.done.set()
        elif result != "idle":
            self.cannot_halt(pick(getattr(self.host, "lang", "zh"),
                                  "Agent J 主机上的 Claude Code 会话不能从手机中断（它的终端没有安全的中断通道），请在Agent J 主机上按 Esc。",
                                  "The Claude Code session on the Agent J host can't be stopped from the phone (its terminal has "
                                  "no safe interrupt route) — press Esc on the Agent J host."))
        return result == "sent"

    async def stop(self):
        from . import continuation
        continuation.process_gone(self)
        self._clear_texts()
        from . import claude_steer
        claude_steer.abandon(self)
        if self._ready_watch is not None:
            self._ready_watch.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ready_watch
        await self.menu_desk.stop()
        await self._model_stop()
        self.meter(model=None, model_name=None, effort=None, ctx=None, h5=None, week=None, source_at=None)
        # Dispose only the actor we launched. Never call Agent.halt on an owner TUI.
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        if self.observer:
            self.observer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.observer
        if self.hook_watch:
            self.hook_watch.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.hook_watch
            self.hook_watch = None
        if self.hook_token_pid is not None:
            with contextlib.suppress(OSError, TypeError):
                shared_hook.token_path(self.host.st.root, self.hook_token_pid).unlink(missing_ok=True)
            self.hook_token = self.hook_token_pid = None
        if self.channel:
            await self.channel.stop()
        from . import shared_pty
        stopping = getattr(self.host, "stopping", None)
        if isinstance(self.native, shared_pty.Terminal) and stopping is not None and stopping.is_set():
            self._close_terminal()
        else:
            await self._drop_native()



class _ExternalServer:
    # Lifecycle sentinel for inherited SSE/turn code, never an OS subprocess.
    returncode = None


def owner_password_note() -> str:

    from . import service
    try:
        env_file = service.env_file(service.name())
    except Exception:  # noqa: BLE001 — the note must never fail
        env_file = "<Agent J 服务的环境文件 / the Agent J service env file>"
    cmd = (f"agentj secret request --name OPENCODE_SERVER_PASSWORD --purpose '你Agent J 主机上 OpenCode server 的密码' "
           f"--dest env:{env_file}#OPENCODE_SERVER_PASSWORD")
    return ("你Agent J 主机上开着的 OpenCode server 要密码，Agent J 还没有这把密码（它不会去读别的程序的环境变量）。在Agent J 主机上运行："
            f"`{cmd}`，在手机的密钥卡片里贴上你启动 server 时设的 OPENCODE_SERVER_PASSWORD（用户名不是 opencode 的话，再用同样的方法存"
            " OPENCODE_SERVER_USERNAME），然后运行 `agentj service restart`。"
            f" / Your OpenCode server needs a password Agent J does not have (it never reads another program's environment). Run `{cmd}`,"
            " paste the server's OPENCODE_SERVER_PASSWORD on the phone's secret card (OPENCODE_SERVER_USERNAME too if it is not"
            " \"opencode\"), then `agentj service restart`.")


OC_SESSION = re.compile(r"ses[A-Za-z0-9_-]+")     # an OpenCode session id (Claude / Codex pins are UUIDs)
_UNSET = "agentj config unset agent.shared_opencode_port && agentj service restart"
OWNER_PORT_BAD = {
    "zh": f"设置里的 OpenCode 端口（agent.shared_opencode_port）不是有效端口，Agent J 没法连上你的 OpenCode。想让 Agent J 自己启动、"
          f"管理 OpenCode，在Agent J 主机上运行：`{_UNSET}`；要连你自己开着的 OpenCode server，就把它改成那个 server 的端口号。",
    "en": f"The OpenCode port in the settings (agent.shared_opencode_port) is not a valid port, so Agent J cannot reach your "
          f"OpenCode. To let Agent J start and manage OpenCode itself, run on the Agent J host: `{_UNSET}`; to use your own running "
          f"OpenCode server, set it to that server's port."}
OWNER_ATTACH_FAIL = {
    "zh": "设置里指定了你自己的 OpenCode server（端口 {port}），但 Agent J 连不上它或它里面没有指定的会话，这条消息没有交给它。"
          "先确认那个 OpenCode 正开着、端口和会话 ID 没写错；想让 Agent J 自己启动、管理 OpenCode，在Agent J 主机上运行：`" + _UNSET + "`。",
    "en": "The settings name your own OpenCode server (port {port}), but Agent J cannot reach it or the pinned session is not "
          "there; this message was not handed over. Check that OpenCode is running and the port / session ID are right; to let "
          "Agent J start and manage OpenCode itself, run on the Agent J host: `" + _UNSET + "`."}
OWNER_DOWN = {
    "zh": "你自己开的 OpenCode server（端口 {port}）没在运行——Agent J 主机重启后它不会自己起来。",
    "en": "Your own OpenCode server (port {port}) is not running — it does not come back by itself after the computer restarts."}
OWNER_DOWN_HOW = {
    "zh": "在 Agent J 主机上把它重新打开（端口 {port}），下一条消息就能接上；想让 Agent J 自己启动、管理 OpenCode，在 Agent J 主机上运行：`" + _UNSET + "`。",
    "en": "Open it again on the computer (port {port}) and the next message gets through; to let Agent J start and manage OpenCode "
          "itself, run on the computer: `" + _UNSET + "`."}
OWNER_DOWN_ASK = {"zh": "要我现在帮你在这个端口启动它吗？", "en": "Shall I start it on that port for you now?"}
OWNER_DOWN_OPTS = {
    "zh": [{"label": "帮我启动它（推荐）", "description": "在端口 {port} 启动 OpenCode，再接回你的会话"},
           {"label": "我自己处理", "description": "在 Agent J 主机上处理，Agent J 不动它，告诉你怎么做"}],
    "en": [{"label": "Start it (recommended)", "description": "Start OpenCode on port {port}, then reattach your session"},
           {"label": "I'll handle it myself", "description": "Agent J leaves it alone and tells you how"}]}
OWNER_DOWN_STARTED = {"zh": "已在端口 {port} 重新启动你的 OpenCode，并接回了会话。",
                      "en": "Restarted your OpenCode on port {port} and reattached the session."}
OWNER_DOWN_START_FAIL = {"zh": "没能在端口 {port} 启动你的 OpenCode。", "en": "Could not start your OpenCode on port {port}."}
OWNER_DOWN_PW = {
    "zh": "你自己开的 OpenCode server（端口 {port}）没在运行，而且它原来设过密码。Agent J 这里没有这把密码，不会不设密码就替你启动它——"
          "需要你的 OpenCode 密码：请在 Agent J 主机上自己启动它，或用密钥卡把密码交给 Agent J。",
    "en": "Your own OpenCode server (port {port}) is not running, and it had a password. Agent J does not have that password and "
          "will not start it without one — it needs your OpenCode password: start it on the computer yourself, or give the "
          "password to Agent J with the secret card."}
OWNER_DOWN_PW_OPTS = {
    "zh": [{"label": "用密钥卡提供密码", "description": "告诉你在 Agent J 主机上请求密钥卡的命令，贴好密码后 Agent J 就能用它启动"},
           {"label": "我自己启动", "description": "在 Agent J 主机上启动，Agent J 不动它，下一条消息自动接上"}],
    "en": [{"label": "Use a secret card", "description": "Shows the command that asks for the secret card; "
                                                                             "with the password Agent J can start it"},
           {"label": "I'll start it myself", "description": "Start it on the Agent J host; the next message reattaches"}]}
OWNER_PW_MARK = "owner-opencode.json"   # <state>/…: {"<port>": {"password": true}} — a fact about the server, never the value
OWNER_PW_HINTS = (".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".zshenv", ".config/fish/config.fish",
                  ".config/opencode/opencode.json", ".config/opencode/opencode.jsonc", ".config/opencode/.env")
OWNER_DOWN_ASKED: set[int] = set()      # ports this serve process already asked about (one card each, never a loop)
OWNER_STARTED: dict = {}                # port → the `opencode serve` we started for the owner (kept: it is theirs, never killed)
OWNER_START_WAIT = 30.0                 # s for a started server to listen


class SharedOpenCodeAgent(OpenCodeAgent):

    desktop_turn = False
    SUBAGENTS = False
    def __init__(self, host, cfg):
        super().__init__(host,cfg)
        self.risk=RiskGuard(self)
        self.risk_channel=None
        self.owned_server=False   # P59: True once Agent J started this ordinary server itself (restartable, same session)

    async def prepare_risk(self, owner=False):
        # Fixed control paths require the hook in every permission mode. Native
        # permissions still own all ordinary targets; no warning opt-in applies.
        if self.risk_channel:
            return
        self.risk_channel=shared_hook.Channel(self.risk,shared_hook.channel_path(self.host.st.perm_dir,'opencode'))
        await self.risk_channel.start()
        shared_opencode_hook.install(self.cfg['dir'],self.risk_channel.path)
        d,c=self.cfg['dir'],self.risk_channel.path
        self.hook_guard=asyncio.ensure_future(shared_hook.guard(self.host,'OpenCode',lambda:shared_opencode_hook.missing(d,c),
                                                                 lambda:shared_opencode_hook.install(d,c)))

    async def stop(self):
        await super().stop()
        if getattr(self,'hook_guard',None):
            self.hook_guard.cancel()
        if self.risk_channel:
            await self.risk_channel.stop()

    # P63: our own ordinary server (owned_server) follows the installed OpenCode — v2 = shared_opencode2 — and, being Agent
    # J's child, takes the owner's model choice and the phone's slash commands; an owner server stays text-only.
    def _own_protocol(self):
        return self.owned_server

    def _switch(self, version):
        from .shared_opencode2 import switch_shared
        return switch_shared(self, version)

    async def command(self, name, arg):
        initial = getattr(self, "attach_task", None)
        if initial is not None and not initial.done():
            await initial
        if self.v2:
            return await self.command(name, arg)      # switched to shared_opencode2 while starting
        if self.owned_server:
            return await OpenCodeAgent.command(self, name, arg)
        from .slash import Result
        if name in ("compact", "context", "cost", "usage", "status", "help"):
            res = await OpenCodeAgent.command(self, name, arg)
            if name == 'compact' and res.kind == 'ok':
                self.meter(ctx=None)
                with contextlib.suppress(OSError, ValueError, HTTPError, asyncio.TimeoutError):
                    await self.context_meter(include_quota=False)
            return res
        return Result(pick(getattr(self.host, "lang", "zh"), "没有执行：附加的 OpenCode 服务器不提供切换桌面会话的接口；用桌面 /new 新建、/model 换模型，再指定新 session id。", "Not executed: attached server cannot switch the desktop session; use /new or /model there, then select its session ID."), "error")

    async def apply_model(self, model, effort, default=False):
        if self.owned_server:
            return await super().apply_model(model, effort, default)
        return "unsupported"

    async def _session_ok(self):

        if not self.owned_server:
            return await super()._session_ok()
        if not self._transport_ready():
            self._startup_failure("session", "native_not_ready")
            return False
        if self.sid is not None and self.sid == self.host.st.agent_session(self.kind):
            return True
        self.cfg["shared_session_id"] = self.host.st.agent_session(self.kind) or ""
        try:
            await self._prepare()
            return True
        except (OSError, HTTPError, ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError) as e:
            self._startup_failure("session", type(e).__name__)
            return False

    def launch_argv(self, argv):
        from .provider_runtime import shared_launch
        return shared_launch(self, argv)

    async def _prepare(self):
        # Native server startup keeps native rules: no independent session_rules
        # or permission PATCH. Owned main identity is supplied on each phone turn.
        self.connected_at_start = None                # P63: which providers this owned serve has a key for (no_key class)
        if self.owned_server:
            with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
                st, pv = await self.client.request("GET", "/provider")
                if st == 200 and isinstance(pv, dict) and isinstance(pv.get("connected"), list):
                    self.connected_at_start = [x for x in pv["connected"] if isinstance(x, str)]
        sid = self.cfg.get("shared_session_id")
        if self.owned_server and isinstance(sid, str) and sid:
            # P59 (A167): our own server restarted (credentials / proxy changed): the same ordinary session again
            status, session = await self.client.request("GET", f"/session/{sid}")
            if (status == 200 and isinstance(session, dict) and session.get("id") == sid
                    and os.path.realpath(session.get("directory") or "") == os.path.realpath(self.cfg["dir"])):
                self.sid, self.rules = sid, []
                self.host.st.set_agent_session(self.kind, sid)
                await self._prime()
                return
        status, session = await self.client.request("POST", "/session", {"title": "Agent J shared"})
        if status != 200 or not isinstance(session, dict) or not isinstance(session.get("id"), str):
            raise HTTPError("ordinary session creation failed")
        if os.path.realpath(session.get("directory") or "") != os.path.realpath(self.cfg["dir"]):
            raise HTTPError("ordinary session has wrong project")
        self.sid = session["id"]
        self.rules = []
        self.cfg["shared_session_id"] = self.sid
        self.record_session(self.sid)
        await self._prime()

    async def _spawn(self):
        port = self.cfg.get("shared_opencode_port")
        pin = self.cfg.get("shared_session_id")
        if pin and not (isinstance(pin, str) and OC_SESSION.fullmatch(pin)):
            mine = self.host.st.agent_session(self.kind)
            self.cfg["shared_session_id"] = mine if isinstance(mine, str) and OC_SESSION.fullmatch(mine) else ""
            self.host.st.log("shared_pin_foreign", agent=self.kind)
        if not port:
            self.owned_server = True
            if not await self._installed_v2():
                await self.prepare_risk()
            else:
                from .main_opencode_hook import prepare
                await prepare(self)  # native v2 execute.before; no permission/model rewrite
            return await super()._spawn()
        if type(port) is not int or not 1 <= port <= 65535:
            self.failed_start = True
            self.local_fail(pick(getattr(self.host, "lang", "zh"), OWNER_PORT_BAD["zh"], OWNER_PORT_BAD["en"]))
            return False
        # Owner's server password is read from its native environment, never config
        # or phone input. Empty supports a native unauthenticated loopback server.
        self.client = Client(port, os.environ.get("OPENCODE_SERVER_PASSWORD", ""),
                             os.environ.get("OPENCODE_SERVER_USERNAME", "opencode"))
        self.proc = _ExternalServer()
        self.owner_unauthorized = self.owner_down = False
        if await self._owner_v2():
            # P64: the owner's v2 server is attached (text, cards, desktop mirroring) by shared_opencode2's owner class
            from .shared_opencode2 import OwnerOpenCodeV2Agent
            if os.environ.get("OPENCODE_SERVER_PASSWORD"):
                self._remember_owner_password(port)
            self.proc = None
            self.__class__ = OwnerOpenCodeV2Agent
            self.host.st.log("agent_protocol", agent=self.kind, version="v2", owner=True)
            return await self._spawn()
        if self.owner_unauthorized:                   # P64: the owner's server wants a password Agent J does not have
            self._remember_owner_password(port)
            self.proc = None
            self.failed_start = True
            self.local_fail(owner_password_note())
            return False
        if self.owner_down:
            self.proc = None
            return await self._owner_server_down(port)
        await self.prepare_risk(owner=True)          # the v1 pre-execution plugin on an owner's v1 server: opt-in
        try:
            await self._attach()
            if self.risk_channel:
                status, busy=await self.client.request('GET','/session/status')
                if status != 200 or not isinstance(busy,dict) or any(
                    (v or {}).get('type') != 'idle' for v in busy.values()):
                    raise HTTPError('native server busy; guard reload refused')
                # Native instance reload retains persisted session ids and owner
                # permissions. Never reload an instance with another active turn.
                status,_=await self.client.request('POST','/instance/dispose',{})
                if status not in (200,204):
                    raise HTTPError('native plugin reload unavailable')
                await self._attach()
                await asyncio.wait_for(self.risk.ready.wait(),CONNECT_WAIT)
            await self._prime()
            self._bg(self._events(self.proc))
            await asyncio.wait_for(self.connected.wait(), CONNECT_WAIT)
            await self._resync()
        except (OSError, ValueError, HTTPError, asyncio.TimeoutError):
            self.proc = None
            self.failed_start = True
            self.local_fail(pick(getattr(self.host, "lang", "zh"), OWNER_ATTACH_FAIL["zh"], OWNER_ATTACH_FAIL["en"]).format(port=port))
            return False
        if os.environ.get("OPENCODE_SERVER_PASSWORD"):
            self._remember_owner_password(port)       # attached with a password: a later restart must keep one
        return True

    def _pw_mark_path(self):
        root = getattr(self.host.st, "root", None)
        return Path(root) / OWNER_PW_MARK if isinstance(root, (str, os.PathLike)) else None

    def _remember_owner_password(self, port):

        path = self._pw_mark_path()
        if path is None:
            return
        try:
            data = json.loads(path.read_text()) if path.exists() else {}
            if not isinstance(data, dict):
                data = {}
            if (data.get(str(port)) or {}).get("password") is True:
                return
            data[str(port)] = {"password": True}
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, path)
        except (OSError, ValueError):
            pass

    def _owner_had_password(self, port) -> bool:

        path = self._pw_mark_path()
        with contextlib.suppress(OSError, ValueError, AttributeError):
            if path is not None and path.exists() and (json.loads(path.read_text()).get(str(port)) or {}).get("password") is True:
                return True
        home = Path(os.environ.get("HOME") or Path.home())
        for rel in OWNER_PW_HINTS:
            with contextlib.suppress(OSError, UnicodeError):
                for line in (home / rel).read_text(errors="replace").splitlines():
                    line = line.strip()
                    if "OPENCODE_SERVER_PASSWORD" in line and not line.startswith(("#", "//")):
                        return True
        return False

    async def _owner_needs_password(self, port, lang, down) -> bool:

        self.host.st.log("owner_opencode_password_needed", agent=self.kind, port=port)
        text = pick(lang, OWNER_DOWN_PW["zh"], OWNER_DOWN_PW["en"]).format(port=port)
        question = getattr(self.host, "question", None)
        choice = None
        if port not in OWNER_DOWN_ASKED and callable(question):
            OWNER_DOWN_ASKED.add(port)
            from . import ask
            try:
                card, _ = ask.build([{"question": text, "header": "OpenCode", "other": False,
                                      "options": OWNER_DOWN_PW_OPTS["en"] if lang == "en" else OWNER_DOWN_PW_OPTS["zh"]}], lang)
                decision, picks = await question(card, None, task=getattr(self.host, "task_label", None))
                choice = picks[0][0] if decision == "answer" and isinstance(picks, list) and picks and picks[0] else None
            except Exception as e:  # noqa: BLE001 — the text below still says it
                self.host.st.log("owner_opencode_card_failed", agent=self.kind, error=type(e).__name__)
            self.host.st.log("owner_opencode_choice", agent=self.kind, port=port, decision="password", choice=choice)
        self.failed_start = True
        how = pick(lang, OWNER_DOWN_HOW["zh"], OWNER_DOWN_HOW["en"]).format(port=port)
        self.local_fail(owner_password_note() if choice == 1 else text + how)
        return False

    async def _owner_server_down(self, port) -> bool:

        lang = getattr(self.host, "lang", "zh")
        down = pick(lang, OWNER_DOWN["zh"], OWNER_DOWN["en"]).format(port=port)
        how = pick(lang, OWNER_DOWN_HOW["zh"], OWNER_DOWN_HOW["en"]).format(port=port)
        self.host.st.log("owner_opencode_down", agent=self.kind, port=port)
        if not os.environ.get("OPENCODE_SERVER_PASSWORD") and self._owner_had_password(port):
            return await self._owner_needs_password(port, lang, down)
        question = getattr(self.host, "question", None)
        if port in OWNER_DOWN_ASKED or not callable(question):
            self.failed_start = True
            self.local_fail(down + how)
            return False
        OWNER_DOWN_ASKED.add(port)
        from . import ask
        decision, picks = "gone", None
        try:
            opts = [{**o, "description": o["description"].format(port=port)}
                    for o in (OWNER_DOWN_OPTS["en"] if lang == "en" else OWNER_DOWN_OPTS["zh"])]
            card, _ = ask.build([{"question": down + pick(lang, OWNER_DOWN_ASK["zh"], OWNER_DOWN_ASK["en"]),
                                  "header": "OpenCode", "options": opts, "other": False}], lang)
            decision, picks = await question(card, None, task=getattr(self.host, "task_label", None))
        except Exception as e:  # noqa: BLE001 — a card that cannot be shown falls back to the text, never an error page
            self.host.st.log("owner_opencode_card_failed", agent=self.kind, error=type(e).__name__)
        choice = picks[0][0] if decision == "answer" and isinstance(picks, list) and picks and picks[0] else None
        self.host.st.log("owner_opencode_choice", agent=self.kind, port=port, decision=decision, choice=choice)
        if choice == 1:
            reason = await self._start_owner_server(port)
            if reason is None:
                ok = await self._spawn()             # once: the port is in OWNER_DOWN_ASKED, a second "down" is text only
                if ok:
                    self.failed_start = False
                    self.host.agent_notice(pick(lang, OWNER_DOWN_STARTED["zh"], OWNER_DOWN_STARTED["en"]).format(port=port))
                return ok
            self.failed_start = True
            self.local_fail(pick(lang, OWNER_DOWN_START_FAIL["zh"], OWNER_DOWN_START_FAIL["en"]).format(port=port) + how)
            return False
        self.failed_start = True
        if choice == 2:
            self.local_fail(pick(lang, "好的，Agent J 不动它。", "OK, Agent J leaves it alone. ") + how)
        else:
            self.local_fail(down + how)
        return False

    async def _start_owner_server(self, port):

        exe = _bin("AGENTJ_OPENCODE_BIN", "opencode")
        if not os.environ.get("OPENCODE_SERVER_PASSWORD") and self._owner_had_password(port):
            reason = "password_missing"           # never a password-less start of a server that had one
        elif not exe:
            reason = "binary_missing"
        else:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *resource_policy.work_argv([exe, "serve", "--hostname", "127.0.0.1", "--port", str(port)]), cwd=self.cfg["dir"], env=dict(os.environ),
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    start_new_session=True)
            except OSError as e:
                reason, proc = type(e).__name__, None
            if proc is not None:
                OWNER_STARTED[port] = proc
                reason = await self._owner_listening(port, proc)
        self.host.st.log("owner_opencode_started", agent=self.kind, port=port, result=reason or "listening")
        return reason

    async def _owner_listening(self, port, proc):
        probe = Client(port, os.environ.get("OPENCODE_SERVER_PASSWORD", ""), os.environ.get("OPENCODE_SERVER_USERNAME", "opencode"))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + OWNER_START_WAIT
        while loop.time() < deadline:
            if proc.returncode is not None:
                return "exited"
            for path in ("/api/info", "/path"):       # v2 / v1: any HTTP answer means it listens
                try:
                    await asyncio.wait_for(probe.request("GET", path), 3)
                    return None
                except (OSError, ValueError, HTTPError, asyncio.TimeoutError):
                    continue
            await asyncio.sleep(.5)
        with contextlib.suppress(ProcessLookupError):  # never came up: not a server anyone can use — do not leave it behind
            proc.terminate()
        OWNER_STARTED.pop(port, None)
        return "not_listening"

    async def _installed_v2(self):
        if "opencode_binary" in getattr(self,"cfg",{}):
            from . import opencode_binary
            pin=self.cfg["opencode_binary"]
            return opencode_binary.valid(pin) and pin["version"].startswith("2.")
        from .harness import selected_version, opencode_v2
        exe = _bin("AGENTJ_OPENCODE_BIN", "opencode")
        return bool(exe) and opencode_v2(await asyncio.to_thread(selected_version, 'opencode', exe))

    async def _owner_v2(self):

        self.owner_down = False
        try:
            status, info = await self.client.request("GET", "/api/info")
        except (OSError, ValueError, HTTPError, asyncio.TimeoutError) as e:
            self.owner_down = isinstance(e, OSError) and not isinstance(e, TimeoutError)
            return False
        self.owner_unauthorized = status == 401
        return status == 200 and isinstance(info, dict) and isinstance(info.get("version"), str) \
            and info["version"].lstrip("v").startswith("2")

    async def _attach(self):
        sid = self.cfg.get("shared_session_id")
        if not isinstance(sid, str) or not re.fullmatch(r"ses[A-Za-z0-9_-]+", sid):
            raise HTTPError("exact session id required")
        status, session = await self.client.request("GET", f"/session/{sid}")
        if status != 200 or not isinstance(session, dict) or session.get("id") != sid:
            raise HTTPError("session unavailable")
        if os.path.realpath(session.get("directory") or "") != os.path.realpath(self.cfg["dir"]):
            raise HTTPError("wrong working directory")
        self.sid = sid
        self.rules = []
        self.host.st.set_agent_session(self.kind, sid)

    async def _prime(self):
        status, messages = await self.client.request("GET", f"/session/{self.sid}/message")
        if status != 200 or not isinstance(messages, list):
            raise HTTPError("messages unavailable")
        self.meter()  # P98: attached native identity, even without model/quota data.
        # Existing history is not replayed as fresh phone output.
        self.desktop_messages = set()
        self.message_roles = {}
        self.phone_messages = set()
        self.desktop_turn = False
        for message in messages:
            info = message.get("info") or {}
            self.desktop_messages.add(info.get("id"))
            self.message_roles[info.get("id")] = info.get("role")
            self.emitted.update(p.get("id") for p in message.get("parts") or [])

    def start(self):
        super().start()
        self.attach_task = asyncio.create_task(self._spawn())
        self.tasks.add(self.attach_task)
        self.attach_task.add_done_callback(self.tasks.discard)

    def _on_perm(self, req):
        # Reconnection calls this directly with /permission's server-wide list,
        # bypassing on_event. Keep that path confined to the selected session too.
        if req.get("sessionID") != self.sid:
            return
        super()._on_perm(req)

    def on_event(self, ev):
        p = ev.get("properties") or {}
        if ev.get("type") == "message.updated":
            info = p.get("info") or {}
            if info.get("sessionID") != self.sid:
                return
            mid = info.get("id")
            self.message_roles[mid] = None if info.get("synthetic") or info.get("ignored") else info.get("role")
            if (self.desktop_turn and self.message_roles[mid] == "assistant" and info.get("finish") == "stop"
                    and not info.get("error") and isinstance(info.get("parentID"), str)
                    and info["parentID"] == getattr(self, "desktop_message_id", None)):
                self.desktop_finished = True
            if info.get("role") == "user" and self.message_roles[mid] is None:
                self.native_source = self.out_src = provenance.normalize(None)
                application_ingress_span(self)
        if ev.get("type") == "message.part.updated":
            part = p.get("part") or {}
            mid = part.get("messageID")
            if part.get("sessionID") == self.sid and self.message_roles.get(mid) == "user":
                if part.get("type") == "text" and mid not in self.desktop_messages:
                    from .transcript_input import human_input
                    if not human_input(part, [part], part.get("text")):
                        return
                    self.desktop_messages.add(mid)
                    if mid not in self.phone_messages:
                        self.desktop_turn = True
                        self.desktop_finished = False
                        self.desktop_message_id = mid
                        self.risk.reset(mid)
                        self.native_source = provenance.terminal_input(part, [part], part.get("text") or "")
                        application_ingress_span(self)
                        self.out_src = self.native_source
                        self.host.desktop_input(public_text(part.get("text") or ""), source=self.native_source)
                return
        if ev.get("type") in ("permission.asked", "question.asked") and p.get("sessionID") != self.sid:
            return
        if ev.get("type") in ("permission.replied", "question.replied", "question.rejected"):
            # Desktop is a legitimate native approver. Resolve phone cards without
            # answering again, and never treat its native decisions as tampering.
            if p.get("sessionID") != self.sid:
                return
            rid = p.get("requestID")
            for pending in (self.pending, self.questions):
                f = pending.get(rid)
                if f and not f.done():
                    f.set_result(True)
            return
        if ev.get("type") in ("session.idle", "session.status") and p.get("sessionID") == self.sid:
            if ev.get("type") == "session.idle" or (p.get("status") or {}).get("type") == "idle":
                self.host.desktop_end(native_complete=self.desktop_turn and getattr(self, "desktop_finished", False))
                self.desktop_turn = False
                from . import application_ingress
                application_ingress.close_native_span(self)
        super().on_event(ev)

    def _text_part(self, part):
        if not isinstance(part, dict) or self.message_roles.get(part.get("messageID")) != "assistant":
            return
        if part.get("sessionID") != self.sid or part.get("type") != "text" or not (part.get("time") or {}).get("end"):
            return
        if part.get("id") in self.emitted or part.get("synthetic") or part.get("ignored"):
            return
        self.emitted.add(part.get("id"))
        if self.quiet:
            return
        text = public_text(strip_reasoning(part.get("text") or ""))
        if text:
            (self.host.desktop_text if self.desktop_turn else self.host.agent_text)(text)

    async def turn(self, text):
        self._note_turn()
        initial = getattr(self, "attach_task", None)
        if initial is not None and not initial.done():
            if not await initial:
                return
        if self.v2:                 # P63: switched to shared_opencode2 while starting
            return await self.turn(text)
        await self._creds_check()   # P59: only our own server (owned_server); never the owner's attached one
        if not await self._ensure_started():
            return
        if self.v2:
            return await self.turn(text)
        if self.owned_server and not await self._session_ok():
            return
        if self.risk_channel:
            try:
                await asyncio.wait_for(self.risk.ready.wait(),CONNECT_WAIT)
            except asyncio.TimeoutError:
                self.host.st.log('shared_guard_not_ready', agent=self.kind, channel=str(self.risk_channel.path))
                self.local_fail(pick(getattr(self.host, "lang", "zh"),
                    "手机审批守卫没有在 OpenCode 里就位，这条没有交给 Agent J（安全起见不放行）。请运行 `agentj doctor`，或在设置里关掉隔离后重试。",
                    "The phone approval guard did not come up inside OpenCode, so this message was not handed over (fails closed). "
                    "Run `agentj doctor`, or retry with isolation off."))
                return
        self.risk.reset()
        self.turn_done = asyncio.Event()
        self.turn_progress = __import__("time").monotonic()
        self.saw_busy = False
        self.provider_fail_noted = self.restart_after_turn = False
        mid = "msg" + uuid.uuid4().hex
        self.phone_messages.add(mid)
        self.turn_proc = self.proc
        from . import main_identity
        from .agent_opencode import turn_body
        main = self.owned_server and self.persist and not self.cfg.get('_workflow_ceo')
        body = {"messageID": mid, **turn_body(text, self.cfg, main)}
        m = split_model(self.cfg.get("model")) if self.owned_server else None
        if m:                       # P63: the owner's `agentj agent opencode --model` / phone /model on our own server
            body["model"] = m
        async def post():
            status, _ = await self.client.request("POST", f"/session/{self.sid}/prompt_async", body)
            if status not in (200, 204):
                raise HTTPError("prompt refused")
            return True
        await self.deliver(post)
        if main:
            if not hasattr(self, 'identity_sent'):
                self.identity_sent = {}
            self.identity_sent[self.sid] = body['system']
            main_identity.audit(self.cfg, self.kind, self.host.st, self.sid)
        await self._wait_turn()
        if self.owned_server and self.persist and self.collect is None:
            self.refresh_usage()
        if self.restart_after_turn and self.owned_server and self.proc and not isinstance(self.proc, _ExternalServer):
            self.restart_after_turn = False       # P60/P63: a key / provider failure — the next message gets a fresh serve
            self.host.st.log("agent_restart", agent=self.kind, reason="provider_failure")
            proc = self.proc
            await self._kill(proc)
            self._retire(proc)

    async def _catch_up(self):
        if not self.client or not self.sid:
            return
        owner = self._sync_owner()
        status, messages = await self.client.request("GET", f"/session/{self.sid}/message")
        if not self._sync_current(owner):
            return
        if status != 200 or not isinstance(messages, list):
            return
        for message in messages:
            info = message.get("info") or {}
            mid = info.get("id")
            self.message_roles[mid] = None if info.get("synthetic") or info.get("ignored") else info.get("role")
            if info.get("role") == "user" and self.message_roles[mid] is None:
                self.native_source = self.out_src = provenance.normalize(None)
                application_ingress_span(self)
            for part in message.get("parts") or []:
                if info.get("role") == "user":
                    self.on_event({"type": "message.part.updated", "properties": {"part": part}})
                else:
                    self._text_part(part)

    async def _kill(self, p):
        if not isinstance(p, _ExternalServer):
            return await super()._kill(p)
        # Connection disposal only, never the existing server's process tree.
        p.returncode = 0
        if self.proc is p:
            self.proc = None

    async def halt(self, clear_queue=True):
        busy = self.status == "working"
        if clear_queue:
            while not self.q.empty():
                item = self.q.get_nowait()
                if getattr(self.host, "queue_dropped", None):
                    self.host.queue_dropped(item)
        owner = (clear_queue or self.halt_quiet) and owner_opencode_turn(self)   # a person asked, not a task making room
        await self.interrupt_request(self.proc)
        if self.turn_done:
            self.turn_done.set()
        if owner:
            self.cannot_halt(opencode_cannot_stop(self))
        return busy


def owner_opencode_turn(agent) -> bool:

    td = getattr(agent, "turn_done", None)
    return bool(getattr(agent, "desktop_turn", False)) and not (td is not None and not td.is_set())


def opencode_cannot_stop(agent) -> str:
    return pick(getattr(agent.host, "lang", "zh"),
                "Agent J 主机上的 OpenCode 正在回答Agent J 主机上发的这一轮，手机停不了它，请在Agent J 主机上按 Esc。",
                "OpenCode on the Agent J host is answering a turn typed on the Agent J host; the phone can't stop it — "
                "press Esc on the Agent J host.")


def make_shared(host, cfg):
    if "shared_pin_owner" in cfg and cfg.get("kind") in ("claude", "codex", "opencode"):
        from . import shared_pin
        with contextlib.suppress(OSError):
            owner, seen = cfg["shared_pin_owner"] or "", host.st.agent_session(shared_pin.OWNER) or ""
            pin = shared_pin.sync(host.st, cfg["kind"], owner, cfg.get("dir"))
            if owner != seen:       # something was absorbed; else agent_config already resolved the same pin
                cfg["shared_session_id"] = pin
    if cfg.get("high_risk_warnings", False) and cfg["kind"] not in ("claude", "codex", "opencode"):
        return UnavailableSharedAgent(host, cfg)
    if cfg["kind"] == "claude":
        return SharedClaudeAgent(host, cfg)
    if cfg["kind"] == "opencode":
        return SharedOpenCodeAgent(host, cfg)
    if cfg["kind"] == "codex":
        from .shared_codex import SharedCodexAgent
        return SharedCodexAgent(host, cfg)
    return UnavailableSharedAgent(host, cfg)


class UnavailableSharedAgent(Agent):
    def __init__(self, host, cfg):
        super().__init__(host, cfg)
        self.kind = cfg["kind"]
    async def turn(self, text):
        self.local_fail(pick(getattr(self.host, "lang", "zh"), "共享模式的高危执行前拦截尚未验证，未投递；Codex 接续也尚未完成。", "Shared pre-execution guard and Codex continuation are not ready."))
