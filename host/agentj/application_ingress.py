"""Transient transport evidence for an ordinary application call, never a grant.

Only real request handlers enter this scope. It cannot authorize native tools,
listed UV operations, a later frame, another task, or durable/peer delegation.
"""
from __future__ import annotations
import asyncio
import contextlib
import contextvars
import os
import sys
import time
from . import codex_procs, ctl_auth, provenance

_CURRENT = contextvars.ContextVar('agentj_application_frame', default=None)
_MAIL_REPLY = contextvars.ContextVar('agentj_completed_mail_reply', default=None)


def _process(pid):
    if type(pid) is not int or pid <= 1:
        return None
    if sys.platform.startswith('linux'):
        try:
            if os.stat(f'/proc/{pid}').st_uid != os.getuid():
                return None
        except OSError:
            return None
        return codex_procs.start_token(pid)
    from .core.process_evidence import snapshot
    row = snapshot(pid)
    return row[0] if row else None


def _live_same_owner_task(agent):
    from .same_owner import ForwardSend
    send = getattr(agent, 'cur_send', None)
    if (provenance.turn_source(agent).get('kind') != 'same_owner' or type(send) is not ForwardSend
            or send.approved or send.data.get('irt') or send.data.get('end')
            or send.state not in ('pending', 'delivering', 'delivered')):
        return False
    svc = send.owner.svc
    row = svc.guards.row(send.fid, send.data.get('mid')) or {}
    return (getattr(agent, 'host', None) is svc.host and svc.host.agent is agent
            and row.get('state') == 'claimed' and send.delivery_allowed())


def task_begin(host):
    """Record activation, not queue creation; TASK children retain a foreign birth span."""
    from .core.process_evidence import now
    agent = host.agent
    if not _live_same_owner_task(agent):
        return
    send, binding = agent.cur_send, _session_binding(host, agent)
    old = host.__dict__.get('_application_task_birth')
    if old is None or old[0] is not agent or old[1] is not send or old[2] != binding:
        host.__dict__['_application_task_birth'] = (agent, send, binding, now())


def _task_tree(host, pid, agent):
    """Only current claimed TASK descendants born in this activation generation.

    Every hop matters: a new child of a TASK-A helper cannot wash away that old
    helper's birth when TASK-B or an owner turn becomes current.
    """
    if not _live_same_owner_task(agent) or _sandboxed(agent):
        return False
    generation = host.__dict__.get('_application_task_birth')
    if (generation is None or generation[0] is not agent or generation[1] is not agent.cur_send
            or generation[2] != _session_binding(host, agent)):
        return False
    try:
        from .approval_material import _fence_init
        from .core.process_evidence import row, start_matches
        session = getattr(agent, 'session', None)
        if isinstance(session, dict) and type(session.get('pid')) is int:
            anchor = session['pid']
            if not start_matches(session.get('procStart'), row(anchor)):
                return False
        else:
            proc = getattr(agent, 'proc', None)
            anchor = getattr(proc, 'pid', None)
            if type(anchor) is not int or getattr(proc, 'returncode', None) is not None or not row(anchor):
                return False
        anchor_row = row(anchor)
        if anchor_row is None:
            return False
        chain, current = [], pid
        while current != anchor:
            if type(current) is not int or current <= 1 or current in {p for p, _ in chain} or len(chain) >= 64:
                return False
            evidence = row(current)
            if not evidence or (evidence[1] < generation[3] + SPAN_MARGIN
                                and not _harness_pty_hop(agent, pid, current, evidence, anchor)
                                and not (evidence[0] == anchor and _fence_init(anchor, current))):
                return False
            chain.append((current, evidence));current = evidence[0]
        return (bool(chain) and row(anchor) == anchor_row
                and all(row(p) == evidence for p, evidence in chain)
                and host.__dict__.get('_application_task_birth') is generation
                and _live_same_owner_task(agent))
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def _sandboxed(agent):
    source = provenance.turn_source(agent)
    return (getattr(agent, 'research', False) or source.get('kind') == 'friend_task'
            or (source.get('role') == 'group' and source.get('kind') != 'unknown')
            or (bool(getattr(agent, 'untrusted_state', None)) and getattr(agent, 'untrusted_foreign', False)
                and not _live_same_owner_task(agent)))


class _Frame:
    def __init__(self, host, writer, frame, check, kind, terminal_turn):
        self.host, self.writer, self.frame = host, writer, frame
        self.check, self.kind = check, kind
        self.terminal_turn = terminal_turn
        self.task = asyncio.current_task()
        self.state = host.st
        self.host_key = host.kp.pub
        self.channel = host.channel
        self.epoch = str(host.hist.epoch)
        self.closed = False

    def _transport_live(self, check=None):
        try:
            return (not self.closed and self.task is not None and not self.task.done()
                    and self.host.st is self.state and self.host.kp.pub == self.host_key
                    and self.host.channel == self.channel and str(self.host.hist.epoch) == self.epoch
                    and not self.host.stopped() and not self.host.stopping.is_set() and (check or self.check)())
        except (OSError, ValueError, AttributeError, TypeError):
            return False

    def live(self):
        return _CURRENT.get() is self and asyncio.current_task() is self.task and self._transport_live()

    def worker_live(self):
        # Only a synchronous worker awaited by the same still-live frame. An
        # inherited asyncio task never gains transport intent from this method.
        try:
            if asyncio.current_task() is not None:
                return False
        except RuntimeError:
            pass
        return _CURRENT.get() is self and self._transport_live()


@contextlib.contextmanager
def _enter(host, writer, frame, check, kind, *, terminal_turn=None):
    row = _Frame(host, writer, frame, check, kind, terminal_turn)
    token = _CURRENT.set(row)
    try:
        yield
    finally:
        row.closed = True
        _CURRENT.reset(token)


def _session_binding(host, agent):
    session = getattr(agent, 'session', None)
    values = tuple((key, session.get(key)) for key in ('sessionId', 'session_id', 'id', 'pid', 'procStart', 'pidDomain')) if isinstance(session, dict) else ()
    return (id(session), values, getattr(agent, 'kind', None), getattr(agent, 'tid', None), getattr(agent, 'sid', None),
            getattr(agent, 'proc', None), (getattr(agent, 'cfg', None) or {}).get('dir'),
            (getattr(host, 'agent_cfg', None) or {}).get('dir'))


def native(host, writer, frame, pid, uid):
    """Existing Host-held invocation/launch proof plus the actual kernel peer.

    An ancestor PID or a current owner/system label alone is insufficient. Old
    guest children cannot borrow the native process's later owner turn.
    """
    from . import approval_material
    start = _process(pid) if uid == os.getuid() else None
    agent = host.agent
    session = getattr(agent, 'session', None)
    binding = _session_binding(host, agent)
    send = getattr(agent, 'cur_send', None)
    task_source = provenance.turn_source(agent).get('kind') == 'same_owner'
    scope = approval_material._direct_scope(host, pid) if start else None
    if scope is not None and scope.get('kind') == 'unknown_agent':
        scope = None
    def local_shell():
        return ctl_auth.refusal(pid, os.getpid(), host._agent_pids()) is None and ctl_auth.has_tty(pid)

    terminal = bool(start and local_shell())
    # #0302 (chairman 2026-11-09: outside the UV list we do not block what the harness allows). The strict
    # _direct_scope/_darwin_scope proof needs every hop born after the *current* turn began, so the owner's own background
    # jobs, Codex persistent exec shells and macOS harness helpers were refused (Linux included per Jarvis 15:4x). owner_local admits a kernel same-uid live caller that descends from the live session
    # process with no hop born inside a non-owner turn span (host-held spans), during an owner turn.
    # Liveness only: UV, bounded plans and approval proofs keep their strict origin checks.
    task_local = bool(start and task_source and _task_tree(host, pid, agent))
    owner_local = bool(start and not task_source and not terminal and scope is None and _owner_tree(host, pid, agent))
    def check():
        if not start or _process(pid) != start or writer.is_closing():
            return False
        if task_source:
            return (task_local and host.agent is agent and getattr(agent, 'cur_send', None) is send
                    and binding == _session_binding(host, agent) and _task_tree(host, pid, agent))
        if terminal:
            return local_shell()
        if owner_local:
            return (host.agent is agent and getattr(agent, 'session', None) is session
                    and binding == _session_binding(host, agent) and _owner_tree(host, pid, agent))
        return (host.agent is agent and getattr(agent, 'session', None) is session
                and not _sandboxed(agent) and binding == _session_binding(host, agent)
                and scope is not None and approval_material._scope_live(host, scope, pid))
    def terminal_turn():
        return (host.agent is agent and not getattr(agent, 'phone_turn', False)
                and getattr(agent, 'cur_send', None) is None
                and not getattr(agent, 'peer_low', False)
                and provenance.turn_source(agent).get('kind') == 'terminal'
                and not provenance.untrusted_turn(agent)
                and generation == turn_generation())

    def turn_generation():
        prompt = getattr(agent, 'turn_prompt_id', None)
        if prompt:
            return (prompt,)  # the hook and transcript may observe this same prompt separately
        return (getattr(host, 'desktop_turn', None), getattr(agent, 'turn_gen', None),
                getattr(agent, '_desktop_native_id', None), getattr(agent, 'desktop_message_id', None))

    generation = turn_generation()
    local_turn = (owner_local or (scope is not None and scope.get('kind') == 'desktop')) and terminal_turn()
    kind = 'task_local' if task_local else 'terminal' if terminal else 'owner_local' if owner_local else 'native'
    def terminal_check():
        if terminal:
            return _process(pid) == start and not writer.is_closing() and local_shell()
        return terminal_turn() and check()

    return _enter(host, writer, frame, check, kind, terminal_turn=terminal_check if terminal or local_turn else None)


SPAN_MARGIN = 0.05     # seconds; widens every non-owner span (clock granularity), always toward refusing
SPAN_KEEP = 256


def open_span(host, native=False, *, pending_phone_prompt=None):
    """A non-owner turn (friend / visitor / group / external channel / webhook / harness turn on foreign content) began:
    every process born from now until it ends is guest-born and can never get the owner_local frame.
    native=True (security r4 N5): the host only notices a harness-started turn after the fact, so the span starts at
    the previous span close (the owner's previous turn's jobs were born before it) instead of "now"."""
    from .core.process_evidence import now
    from . import approval_material
    approval_material.clock_check(host)                 # R-0052 r2: span times share the macOS continuity reference
    spans = host.__dict__.setdefault('_nonowner_spans', [])
    host.__dict__.pop('_pending_phone_span', None)  # another guest observation leaves any open span intact
    if not spans or spans[-1][1] is not None:
        start = now()
        if native:
            start = min(start, host.__dict__.get('_span_closed_at') or host.__dict__.get('_nonowner_floor') or start)   # r4b note 1
        span = [start, None]
        spans.append(span)
        if pending_phone_prompt is not None:
            host._pending_phone_span = (span, *pending_phone_prompt)
    while len(spans) > SPAN_KEEP:                      # forgotten history only ever refuses more
        dropped = spans.pop(0)
        host.__dict__['_nonowner_floor'] = max(host.__dict__.get('_nonowner_floor') or 0.0, dropped[1] or now())


def attest_phone_span(host, attestation, prompt_id):
    """Retract only the provisional span created by this exact native prompt."""
    pending = host.__dict__.get('_pending_phone_span')
    spans = host.__dict__.get('_nonowner_spans') or []
    if (pending and spans and spans[-1] is pending[0] and spans[-1][1] is None
            and pending[1] is attestation and pending[2] == prompt_id):
        spans.pop()
        host.__dict__.pop('_pending_phone_span', None)


def close_span(host):
    from .core.process_evidence import now
    from . import approval_material
    approval_material.clock_check(host)
    spans = host.__dict__.get('_nonowner_spans') or []
    host.__dict__.pop('_pending_phone_span', None)
    t = now()
    if spans and spans[-1][1] is None:
        spans[-1][1] = t
    host.__dict__['_span_closed_at'] = t


def close_native_span(agent):
    """Native Stop / idle: close only when no non-owner Send is pending (security r4 C2); otherwise agent_turn_end does."""
    host = getattr(agent, 'host', None)
    send = getattr(agent, 'cur_send', None)
    if host is not None and (send is None or _owner_source(getattr(send, 'source', None), send)):
        close_span(host)


def note_turn(host, send):
    if getattr(host.agent, 'cur_send', None) is send:
        task_begin(host)
    if not _owner_source(getattr(send, 'source', None), send):
        open_span(host)


def _guest_born(host, born):
    """Born before this serve's history (floor) or inside any non-owner span (open spans run to now)."""
    floor = host.__dict__.get('_nonowner_floor')
    if floor is None or born < floor + SPAN_MARGIN:
        return True
    return any(start - SPAN_MARGIN <= born and (end is None or born <= end + SPAN_MARGIN)
               for start, end in host.__dict__.get('_nonowner_spans') or [])


def _owner_source(src, send=None):
    """One predicate for spans, owner_local and the shared-session helper (security r3/r4 merge requirement):
    Delegated tasks remain foreign birth spans. Only provenance.owner_intent (paired phone, owner terminal, the owner's verified Telegram DM /
    own WeChat / DMARC-DKIM-aligned mail — never a webhook body), or the host's own system turns without hook_notice."""
    s = provenance.normalize(src)
    if s.get('kind') == 'same_owner':
        return False  # task intent has a separate current-process generation check
    if provenance.owner_intent(src, send):
        return True
    return s.get('kind') == 'system' and s.get('role') == 'owner' and not getattr(send, 'hook_notice', None)


def _owner_tree(host, pid, agent):
    """owner_local admission: descends from the live session / owned Agent process (no serve children such as avatars
    or bots, no environment-variable claims), no hop born inside a non-owner turn span, during an owner turn."""
    if sys.platform != 'darwin' and not sys.platform.startswith('linux') or agent is None or type(pid) is not int:
        return False
    try:
        from .core.process_evidence import row as darwin_row, start_matches
        session = getattr(agent, 'session', None)
        if isinstance(session, dict) and type(session.get('pid')) is int:
            anchor, row = session['pid'], darwin_row(session['pid'])
            if not start_matches(session.get('procStart'), row):   # ADR-03031: macOS procStart is UTC lstart
                return False
        else:                                 # an Agent serve launched itself: its live child process is the anchor
            proc = getattr(agent, 'proc', None)
            anchor = getattr(proc, 'pid', None)
            row = darwin_row(anchor) if type(anchor) is int else None
            if type(anchor) is not int or getattr(proc, 'returncode', None) is not None or not row:
                return False
        if host.__dict__.get('_nonowner_floor') is None:   # nothing remembered before this serve: serve-era only
            me = darwin_row(os.getpid())
            if not me:
                return False
            host.__dict__['_nonowner_floor'] = me[1]
        from . import approval_material                    # R-0052 r1 F3: the guarded refusals apply here too
        if approval_material.lineage_blocked(host, agent, row[1]):
            return False
        current, seen = pid, set()
        while current != anchor:
            if type(current) is not int or current <= 1 or current in seen or len(seen) >= 64:
                return False
            seen.add(current)
            hop = darwin_row(current)
            if not hop or (_guest_born(host, hop[1]) and not _harness_pty_hop(agent, pid, current, hop, anchor)):
                return False
            current = hop[0]
        if not seen:
            return False                      # the session process itself is the native path, not this fallback
    except Exception:   # noqa: BLE001 — unknown ancestry is not the owner's
        return False
    return _owner_turn(agent)


def _harness_pty_hop(agent, caller, current, hop, anchor):   # ADR-0313-harness-pty
    from .core.process_evidence import exe, row
    path = getattr(agent, 'kind', None) == 'opencode' and current != caller and hop[0] == anchor and exe(current)
    pty = os.path.join(os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'opencode/bin/opencode-pty')
    return (bool(path) and os.path.basename(path) == 'opencode-pty'
            and os.path.dirname(os.path.dirname(path)) == os.path.realpath(pty) and row(current) == hop)


def _owner_turn(agent):
    """The current turn is the owner's own (paired remote / owner terminal / a same-owner device task /
    a host system turn such as background_done or heartbeat), never a friend / guest / group / external channel."""
    if (agent is None or _sandboxed(agent)
            or (getattr(agent, 'untrusted_foreign', False) and not _live_same_owner_task(agent))):
        return False                      # security r2 N2: a harness turn reacting to guest content is not the owner's
    try:
        return provenance.owner_speaking(agent) or _owner_source(provenance.turn_source(agent), getattr(agent, 'cur_send', None))
    except Exception:   # noqa: BLE001 — unknown provenance is not the owner's
        return False


def paired(host, session, frame):
    binding = (session.cid, session.device, session.pub, host.st.sign_key(session.device))
    source = provenance._paired_source()
    state = provenance._PAIRED_REQUEST.get()
    admitted = (source is not provenance._UNSET and provenance.is_owner(source)
                and state is not provenance._UNSET and state[0] is asyncio.current_task())
    verify = state[1] if admitted else lambda: False
    def check():
        return (admitted and verify() and host._paired_live(session)
                and binding == (session.cid, session.device, session.pub, host.st.sign_key(session.device)))
    return _enter(host, session, frame, check, 'paired')


async def frames(host, reader, writer, pid, uid):
    """Close this frame before reading another; caller explicitly aclose()s on exit."""
    while line := await reader.readline():
        with native(host, writer, line, pid, uid):
            yield line


def current(host):
    row = _CURRENT.get()
    return row if type(row) is _Frame and row.host is host and row.live() else None


def terminal_request(host):
    """Return the existing terminal frame's liveness check, scoped to this request."""
    row = _CURRENT.get()
    if type(row) is not _Frame or row.host is not host or asyncio.current_task() is not row.task:
        return None
    if (row.terminal_turn is not None or row.kind == 'terminal') and row._transport_live(row.terminal_turn):
        return lambda: row._transport_live(row.terminal_turn)
    return None


def actor(host):
    row = current(host)
    return row.kind if row else None


def allowed(host):
    return current(host) is not None


def unverified_detail():
    from . import humane
    return ' / '.join(humane.template('card.application_ingress_unverified', lang) for lang in ('zh', 'en'))


@contextlib.contextmanager
def _completed_mail_reply(host, job):
    """Private, fixed reply executor only; never a generic application frame."""
    from .mail import _ReplyJob
    value = job if type(job) is _ReplyJob and job.host is host else None
    token = _MAIL_REPLY.set(value)
    try:
        yield
    finally:
        _MAIL_REPLY.reset(token)


def _completed_reply_allowed(host, tool, inp):
    from .mail import _ReplyJob
    job = _MAIL_REPLY.get()
    return (type(job) is _ReplyJob and job.host is host
            and tool == 'agentj mail reply' and job.authorizes(inp))


def ordinary(host, tool, inp):
    """Read current transport intent only; never emit a signature or capability."""
    from . import policy_registry, uv_list
    cwd = (getattr(host, 'agent_cfg', None) or {}).get('dir')
    if (tool not in policy_registry.HOST_TOOLS or tool in ('AskUserQuestion', 'SandboxOnce', 'AuthRescue', 'AgentJBoundedPlan')
            or uv_list.required(tool, inp, cwd=cwd, env=uv_list.host_environment(host))):
        return {'behavior': 'deny', 'reason': 'not_ordinary_application'}
    if not allowed(host) and not _completed_reply_allowed(host, tool, inp):
        return {'behavior': 'deny', 'reason': 'estop' if host.stopped() else 'application_ingress_unverified'}
    return {'behavior': 'allow', 'updatedInput': inp}


class Expired(Exception):
    pass


async def run(host, callback, *args, **kwargs):
    """Recheck inside an awaited IO worker, after the event-loop/worker handoff."""
    row = current(host)
    if row is None:
        raise Expired('application_ingress_unverified')
    def effect():
        if not row.worker_live():
            raise Expired('application_ingress_unverified')
        return callback(*args, **kwargs)
    return await asyncio.to_thread(effect)
