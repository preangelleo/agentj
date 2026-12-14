"""Maintenance handoff shared by package and repository installers."""

import json
import os
from pathlib import Path
import re
import subprocess
import time
from tempfile import NamedTemporaryFile
from uuid import uuid4

PURPOSE = "maintenance"
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_ROOT = Path("/proc")
LEGACY_WAIT = 300
LEGACY_POLL = 2
LEGACY_CONTROL_TIMEOUT = 2
LEGACY_MANAGER_TIMEOUT = 4
LEGACY_RECHECK = 30   # co-086342 (0.31.7): a pre-0.31.2 serve is sampled again for this long, not once
CUTOVER_RECEIPT = "legacy-cutover.json"


def bound_socket_timeout(sock, time_left):
    if time_left is None:
        return
    remaining = time_left()
    if remaining <= 0:
        raise TimeoutError("maintenance control deadline")
    sock.settimeout(remaining)


def readiness(call):
    """Return True only with positive idle evidence, None on a missing socket."""
    answer = call({"cmd": "upgrade_ready", "purpose": PURPOSE})
    if answer is None:
        return None
    if not isinstance(answer, dict):
        return False
    if answer.get("purpose") == PURPOSE:
        return answer.get("ok") is True and answer.get("ready") is True
    # Versions before this purpose used their generic idle check for unknown purposes.
    # Never send "upgrade": that mode can exempt the initiating or stuck turn.
    if answer.get("ok") is not True or answer.get("ready") is not True:
        return False
    return _legacy_status_idle(call({"cmd": "status"}))


R0102 = (0, 31, 11)       # serves from here judge restart-surviving work themselves (restart_work)
BOARD_LISTED_MAX = 32     # = busy.MAX_ITEMS: a full list may hide work the old serve did not judge


def _plain_version(value):
    m = re.fullmatch(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})", value) if isinstance(value, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def board_only_busy(call, why=None):
    """vr-ticket-g44 (option A, Jarvis 2026-12-12): a pre-R-0102 serve still counts board work that outlives its restart as
    busy. → (listed count, serve version) when its own answers say nothing but such work keeps it busy, else None:
    status idle (turn, asks, task); its generic busy check false; its upgrade impact (P203: the restart_split of the
    listed board work, cards, friends, tasks, queue) lists only a task due soon; and there IS listed board work to explain
    the refusal. Not visible here (residual, see ARCHITECTURE): terminal page, secret run, relay --full, auth rescue,
    native background / shared-session registry, sub-second admissions, and a `bg` the old impact() could not compute."""
    status = call({"cmd": "status"})
    version = status.get("version") if isinstance(status, dict) else None
    plain = _plain_version(version)
    note = why.append if why is not None else (lambda code: None)   # st_OASFAk: the closed refusal code, for host.log
    if plain is None or plain >= R0102:
        return note("not_legacy")
    if not _legacy_status_idle(status):
        return note("status_busy")
    generic = call({"cmd": "upgrade_ready"})       # no purpose: the old serve's `not busy(host)`
    if not (isinstance(generic, dict) and generic.get("ok") is True and generic.get("ready") is True):
        return note("generic_busy")
    board = call({"cmd": "busy_list"})            # first: it refreshes the sources the impact then judges
    busy = board.get("busy") if isinstance(board, dict) and board.get("ok") is True else None
    tasks = busy.get("tasks") if isinstance(busy, dict) else None
    if not isinstance(tasks, list) or not 0 < len(tasks) < BOARD_LISTED_MAX:
        return note("board_full" if isinstance(tasks, list) and tasks else "board_empty")
    impact = call({"cmd": "upgrade_impact"})
    items = impact.get("items") if isinstance(impact, dict) and impact.get("ok") is True else None
    if not isinstance(items, list) or any(not isinstance(x, dict) or x.get("k") != "task_soon" for x in items):
        return note("impact")
    return len(tasks), version


def _legacy_status_idle(status):
    return bool(isinstance(status, dict) and status.get("ok") is True
                and (status.get("agent_status") == "idle"
                     or (status.get("agent_status") == "none" and status.get("agent") is None))
                and status.get("asks") == 0
                and "task_running" in status and status["task_running"] is None)


def commit(call):
    """A current host queues the restart itself in the same idle decision."""
    request = {"cmd": "upgrade_ready", "purpose": PURPOSE, "commit": True}
    answer = call(request)
    if answer is None:
        raise TimeoutError("maintenance handoff receipt missing")
    if answer.get("purpose") != PURPOSE:
        return None
    scheduled = answer.get("scheduled")
    if scheduled is None:
        raise TimeoutError("maintenance handoff outcome unknown")
    return scheduled is True


def unanswered_commit(call, *, until=None):
    """co-086342 (0.31.7): a commit whose receipt timed out may have queued the restart, unless the serve predates the
    commit protocol: such a serve ignores `commit` and cannot have. Ask again without commit for up to LEGACY_RECHECK s.
    A legacy answer → None (take the legacy path). A current answer or no answer → True (wait for the restart, as before).
    `until`: a monotonic deadline shared with the legacy re-sampling (one LEGACY_RECHECK budget for both)."""
    end = time.monotonic() + LEGACY_RECHECK if until is None else until
    while True:
        answer = call({"cmd": "upgrade_ready", "purpose": PURPOSE})
        if isinstance(answer, dict) and answer.get("purpose") == PURPOSE:
            return True
        if (isinstance(answer, dict) and answer.get("ok") is True and isinstance(answer.get("ready"), bool)
                and "purpose" not in answer):
            return None
        if time.monotonic() + LEGACY_POLL > end:
            return True
        time.sleep(LEGACY_POLL)


def _legacy_probe(call):
    answer = call({"cmd": "upgrade_ready", "purpose": PURPOSE})
    if not (isinstance(answer, dict) and answer.get("ok") is True
            and isinstance(answer.get("ready"), bool) and "purpose" not in answer):
        return False, None
    return answer["ready"], call({"cmd": "status"})


def _is_0312(status):
    return isinstance(status, dict) and status.get("ok") is True and status.get("version") == "0.31.2"


def legacy_source(call):
    """Identify the one old protocol eligible for a time-limited cutover."""
    _, status = _legacy_probe(call)
    return _is_0312(status)


def reconnect_payload(root):
    """Recognize the recovery code in a gray snapshot or an installed payload."""
    pkg = root / 'agentj'
    return ((pkg / 'shared_pty.py').is_file() and (pkg / 'restart_gate.py').is_file()
            and (pkg / 'shared.py').is_file() and (pkg / 'serve.py').is_file()
            and b'restart_gate.cutover_session(' in (pkg / 'shared.py').read_bytes()
            and b'"session_help"' in (pkg / 'serve.py').read_bytes())


def cutover_session(state):
    """Read the short-lived recovery receipt for the last shared Claude session."""
    try:
        data = json.loads((state / CUTOVER_RECEIPT).read_text())
        if 0 <= time.time() - data["at"] < 600 and isinstance(data["session"], str):
            return data["session"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _last_shared_session(state):
    try:
        sid = json.loads((state / "agent.json").read_text()).get("claude")
    except (OSError, ValueError, AttributeError):
        return None
    return sid if isinstance(sid, str) and re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid) else None


def _record_cutover(state, expected=None):
    sid = _last_shared_session(state)
    if sid is None or (expected is not None and sid != expected):
        return False
    with NamedTemporaryFile(mode="w", dir=state, delete=False) as receipt:
        tmp = Path(receipt.name)
        try:
            json.dump({"at": time.time(), "session": sid}, receipt)
            receipt.close()
            os.replace(tmp, state / CUTOVER_RECEIPT)
        finally:
            tmp.unlink(missing_ok=True)
    return True


def prepare_gray_legacy_restart(call, systemctl, unit, previous, *, state, read_pid, idle):
    """Switch an idle legacy gray Host to a payload that can reopen its saved session."""
    if not previous.isdecimal() or int(previous) <= 0 or read_pid() != previous:
        return False
    start = _process_start(previous)
    ready, status = _legacy_probe(call)
    if start is None or not ready or not _legacy_status_idle(status) or not idle():
        return False
    sid = _last_shared_session(state)
    child = None
    try:
        owns_pty = _owns_pty(previous)
    except PermissionError:
        # Linux can hide a sibling's fdinfo. Tie the registered session to a
        # direct Host child so scope migration and a later retry keep the proof.
        child = _registered_child(previous, sid)
        if child is None:
            return False
        owns_pty = True
    if owns_pty and (sid is None or not _legacy_shared_attached(status)):
        return False
    if not _preserve_scopes(systemctl, unit):
        return False
    ready, status = _legacy_probe(call)
    if not (ready and _legacy_status_idle(status) and idle()
            and read_pid() == previous and _process_start(previous) == start):
        return False
    if owns_pty:
        return (_legacy_shared_attached(status) and (child is None or _registered_child(previous, sid) == child)
                and _record_cutover(state, expected=sid))
    return not _owns_pty(previous)


def _legacy_shared_attached(status):
    observed = status.get('harness_readiness')
    return (status.get('claude_shared') is True and isinstance(observed, dict)
            and observed.get('ready') is True and observed.get('code') == 'attached')


def _registered_child(previous, sid):
    if sid is None:
        return None
    children = (PROC_ROOT / previous / 'task' / previous / 'children').read_text().split()
    registry = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'sessions'
    matches = []
    for pid in children:
        if not pid.isdecimal():
            continue
        try:
            row = json.loads((registry / (pid + '.json')).read_text())
        except (OSError, ValueError):
            continue
        start = _process_start(pid)
        if (start and isinstance(row, dict) and row.get('pid') == int(pid) and row.get('sessionId') == sid
                and row.get('kind') in (None, 'interactive') and row.get('procStart') in (None, start)):
            matches.append((pid, start))
    return matches[0] if len(matches) == 1 else None


def prepare_legacy_restart(call, systemctl, unit, previous, *, state, read_pid, poll_call, allow_cutover=True, why=None,
                           until=None):
    """Poll for a safe 0.31.2 cutover, then allow one restart of that generation."""
    ready, status = _legacy_probe(call)
    idle = ready and _legacy_status_idle(status)
    if not allow_cutover or not _is_0312(status):
        # co-086342 (0.31.7): one busy or unanswered sample right after the idle wait rolled the whole upgrade back.
        # Sample again until `until` (default LEGACY_RECHECK s); every pass keeps all the fail-closed checks, and the
        # serve must stay the same process (`previous`, same start time). `why` gets the last refusal (closed words).
        end = time.monotonic() + LEGACY_RECHECK if until is None else until
        start = _process_start(previous) if previous.isdecimal() else None
        while True:
            if idle and _preserve_and_confirm_idle(call, systemctl, unit, previous, why=why):
                return True
            if not idle and why is not None:
                why.append('not_idle' if isinstance(status, dict) else 'no_answer')
            if time.monotonic() + LEGACY_POLL > end:
                return False
            time.sleep(LEGACY_POLL)
            if start is None or read_pid() != previous or _process_start(previous) != start:
                if why is not None:
                    why.append('serve_replaced')
                return False
            ready, status = _legacy_probe(call)
            idle = ready and _legacy_status_idle(status)
            if allow_cutover and _is_0312(status):
                break               # a 0.31.2 serve whose first probe went unanswered: its own cutover branch below
    if not previous.isdecimal() or int(previous) <= 0:
        return False
    start = _process_start(previous)
    if start is None:
        return False
    end = time.monotonic() + LEGACY_WAIT
    phase_end = end - LEGACY_MANAGER_TIMEOUT
    verified = False

    def sample(request):
        deadline = time.monotonic() + LEGACY_CONTROL_TIMEOUT
        if deadline > phase_end:
            return None
        return poll_call(request, time_left=lambda: deadline - time.monotonic())

    def scope_query(*args):
        # Leave room for the systemd wrapper's bounded private socket and bus attempts.
        if phase_end - time.monotonic() < 10:
            raise TimeoutError("legacy scope query would exceed the wait")
        return systemctl(*args)

    while True:
        if idle and _preserve_and_confirm_idle(sample, scope_query, unit, previous, end=phase_end):
            break
        remaining = phase_end - time.monotonic()
        if remaining > 0:
            time.sleep(min(LEGACY_POLL, remaining))
        elif verified:
            break
        else:
            # Read back the Type=simple MainPID within the budget. Verify the
            # process start time again immediately before dispatch.
            if read_pid() != previous:
                return False
            verified = True
            phase_end = end
        idle = time.monotonic() < phase_end and readiness(sample)
    if (not verified and read_pid() != previous) or _process_start(previous) != start:
        return False
    if status.get("claude_shared") is True:
        _record_cutover(state)
    return True


def _preserve_and_confirm_idle(call, systemctl, unit, previous, *, end=None, why=None):
    """Move legacy work out of the stop transaction, then sample idle again."""
    note = why.append if why is not None else (lambda word: None)
    if end is not None and time.monotonic() >= end:
        return False
    try:
        try:
            pty = _owns_pty(previous, end=end)
        except PermissionError:    # co-086342: serve is non-dumpable (fence.no_dump); its fdinfo is closed to us
            pty = _child_on_pty(previous)
        if pty:
            note('pty_child')
            return False
        if not _preserve_scopes(systemctl, unit, end=end):
            note('work_scope')
            return False
    except (OSError, subprocess.SubprocessError):
        note('proc_unreadable')
        return False
    if (end is None or time.monotonic() < end) and readiness(call) is True:
        return True
    note('recheck_busy')
    return False


def _owns_pty(previous, *, end=None):
    for fd in (PROC_ROOT / previous / 'fdinfo').iterdir():
        if end is not None and time.monotonic() >= end:
            raise TimeoutError('PTY ownership deadline')
        try:
            if any(line.startswith('tty-index:') for line in fd.read_text().splitlines()):
                return True
        except FileNotFoundError:
            continue
    return False


def _child_on_pty(previous):
    """A PTY master serve keeps is for a child on the slave: a terminal tty or a /dev/pts fd 0-2. A child we cannot
    read counts as on one (fail closed)."""
    for task in (PROC_ROOT / previous / 'task').iterdir():
        try:
            kids = (task / 'children').read_text().split()
        except FileNotFoundError:
            if task.exists():       # no CONFIG_PROC_CHILDREN / an emulated /proc: no list is not «no PTY child»
                return True
            continue
        for kid in kids:
            try:
                if (PROC_ROOT / kid / 'stat').read_text().rsplit(')', 1)[1].split()[4] != '0':
                    return True
            except FileNotFoundError:
                continue
            for n in ('0', '1', '2'):
                try:
                    if os.readlink(PROC_ROOT / kid / 'fd' / n).startswith('/dev/pts/'):
                        return True
                except FileNotFoundError:
                    continue
                except PermissionError:
                    return True
    return False


def _properties(systemctl, unit, *keys):
    output = systemctl("show", unit, "--all", *(arg for key in keys for arg in ("-p", key)))
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def _bound_scopes(systemctl, unit):
    deps = _properties(systemctl, unit, "BoundBy", "ConsistsOf")
    return {scope for key in ("BoundBy", "ConsistsOf") for scope in deps[key].split()
            if re.fullmatch(r"agentj-work-[1-9][0-9]*\.scope", scope)}


def _preserve_scopes(systemctl, unit, *, end=None):
    try:
        scopes = _bound_scopes(systemctl, unit)
    except KeyError:
        return False
    for scope in sorted(scopes):
        if end is not None and time.monotonic() >= end:
            return False
        props = _properties(systemctl, scope, "ControlGroup", "Slice", "ActiveState")
        group = Path(props.get("ControlGroup", ""))
        if not group.is_absolute() or ".." in group.parts or group.name != scope:
            if props.get("ActiveState") in ("inactive", "failed"):
                continue
            return False
        source = CGROUP_ROOT / group.relative_to("/")
        pids = (source / "cgroup.procs").read_text().split()
        if not all(pid.isdecimal() and int(pid) > 1 for pid in pids):
            return False
        members = {}
        for pid in pids:
            current = _membership(pid)
            if current is None:
                continue
            start, path = current
            if path != str(group):
                return False
            members[pid] = start
        detached = f"agentj-preserved-{uuid4().hex}.scope"
        if members:
            if (end is not None and end - time.monotonic() < 5) or not props.get("Slice"):
                return False
            # Dependencies of an active transient scope cannot be reset at runtime.
            # Ask the manager to move the existing PIDs to a sibling with the same weights.
            subprocess.run(["/usr/bin/busctl", "--user", "call", "org.freedesktop.systemd1",
                            "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager",
                            "StartTransientUnit", "ssa(sv)a(sa(sv))",
                            detached, "fail", "6",
                            "Description", "s", "Agent J preserved work",
                            "PIDs", "au", str(len(members)), *members, "Slice", "s", props["Slice"],
                            "CPUWeight", "t", "20", "IOWeight", "t", "20",
                            "CollectMode", "s", "inactive-or-failed", "0"],
                           check=True, capture_output=True, timeout=5)
        settle = time.monotonic() + 2
        if end is not None:
            settle = min(settle, end)
        while not _scope_empty(source):
            remaining = settle - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(.02, remaining))
        for pid, start in members.items():
            current = _membership(pid)
            if current is not None and current != (start, str(group.with_name(detached))):
                return False
    try:
        return _bound_scopes(systemctl, unit) <= scopes
    except KeyError:
        return False


def _scope_empty(source):
    try:
        return "populated 0" in (source / "cgroup.events").read_text().splitlines()
    except FileNotFoundError:
        return not source.exists()


def _process_start(pid):
    try:
        stat = (PROC_ROOT / pid / "stat").read_text()
        return stat.rsplit(")", 1)[1].split()[19]
    except FileNotFoundError:
        return None
    except IndexError as exc:
        raise OSError("cannot identify process start") from exc


def _membership(pid):
    process = PROC_ROOT / pid
    try:
        start = _process_start(pid)
        if start is None:
            return None
        path = next(line[3:] for line in (process / "cgroup").read_text().splitlines() if line.startswith("0::"))
    except FileNotFoundError:
        return None
    except (IndexError, StopIteration) as exc:
        raise OSError("cannot identify scope member") from exc
    return start, path


def wait_restarted(read_pid, previous, *, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pid = read_pid()
        if pid.isdecimal() and int(pid) > 0 and pid != previous:
            return True
        time.sleep(.2)
    return False
