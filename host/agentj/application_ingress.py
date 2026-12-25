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


def unread(agent):
    """The host sent the phone's message into the shared session and Claude has not read it: what runs is still what ran before."""
    from .shared_turn_origin import display_received
    return bool(getattr(agent, 'phone_turn', False) and not getattr(agent, 'phone_seen', False) and not display_received(agent))


def _sandboxed(agent):
    from . import native_owner_launch
    source = provenance.turn_source(agent)
    # A turn started without a message, or the quiet after it: a background job or timer with no owner record, or the note
    # after an outsider's turn was compacted. A message Claude has not read yet does not change whose turn that is.
    alone = (getattr(agent, 'cur_send', None) is None and source.get('kind') == 'system'
             or getattr(agent, 'native_turn', False) is True and unread(agent))
    return (getattr(agent, 'research', False) or source.get('kind') == 'friend_task'
            or (source.get('role') == 'group' and source.get('kind') != 'unknown')
            or alone and (getattr(agent, 'untrusted_foreign', False) or getattr(agent, 'resumes_outsider', False)) is True
            or native_owner_launch.links(agent) is None         # the channel or device this turn came from is not theirs any more
            or bool(getattr(agent, 'untrusted_state', None)) and (
                getattr(agent, 'untrusted_foreign', False) or source.get('kind') == 'same_owner' and not _live_same_owner_task(agent)))


def guest(agent):
    """A friend, a guest, a group or a device no longer linked wrote what the Agent works on now."""
    send = getattr(agent, 'cur_send', None)
    for source in (provenance.turn_source(agent), provenance.normalize(getattr(send, 'source', None))):
        kind = source.get('kind')
        if (kind in ('friend', 'friend_task', 'wechat_task', 'official_assist')
                or kind != 'unknown' and source.get('role') == 'group'
                or kind == 'same_owner' and not provenance.same_owner_send(agent.host, send)):
            return True
    # The session took an outside message in while the host still holds the owner's.
    taken_in = (send is not None and getattr(agent, 'untrusted_state', None) and getattr(agent, 'untrusted_foreign', False)
                and (provenance.owner_intent(getattr(send, 'source', None), send)
                     or provenance.same_owner_send(agent.host, send)))
    return bool(getattr(agent, 'research', False) or taken_in)


def outsider(agent):
    """The turn running now, or the last one, is known to be an outsider's. Where the source is gone (a compaction) or can no
    longer be checked (their other device's turn is over), the answer kept from that turn stands."""
    if (getattr(agent, 'cur_send', None) is None
            and provenance.turn_source(agent).get('kind') in ('unknown', 'same_owner')):
        return bool(getattr(agent, 'resumes_outsider', False) or getattr(agent, 'peer_low', False))
    return bool(_sandboxed(agent) or not _owner_turn(agent))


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
        self.why = None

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
def _enter(host, writer, frame, check, kind, *, terminal_turn=None, why=None, pid=None):
    row = _Frame(host, writer, frame, check, kind, terminal_turn)
    row.why, row.pid = why, pid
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
    """The actual kernel peer: the owner's local terminal, or a process of the live Agent (approval_material.scope)."""
    from . import approval_material
    start = _process(pid) if uid == os.getuid() else None
    agent = host.agent
    binding = _session_binding(host, agent)
    def local_shell():
        return ctl_auth.refusal(pid, os.getpid(), host._agent_pids()) is None and ctl_auth.has_tty(pid)

    terminal = bool(start and local_shell())
    scope = approval_material.scope(host, pid) if start and not terminal else None
    def check():
        if not start or _process(pid) != start or writer.is_closing():
            return False
        if terminal:
            return local_shell()
        return (scope is not None and host.agent is agent and binding == _session_binding(host, agent)
                and approval_material.scope_live(host, scope, pid))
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
    local_turn = scope is not None and scope['kind'] == 'desktop' and terminal_turn()
    same_owner = scope is not None and provenance.turn_source(agent).get('kind') == 'same_owner'
    kind = 'terminal' if terminal else 'task_local' if same_owner else 'native'
    def terminal_check():
        return check() if terminal else terminal_turn() and check()

    return _enter(host, writer, frame, check, kind, terminal_turn=terminal_check if terminal or local_turn else None,
                  why=(agent, binding, _owner_turn(agent)), pid=pid)


def explain(host):
    """Refusals only: (entry_clause, frame kind) from what native() stored; never re-runs a proof."""
    row = _CURRENT.get()
    if type(row) is not _Frame or row.host is not host:
        return 'no_frame', 'none'
    if not row.why:
        return 'unknown', row.kind
    agent, binding, owner = row.why
    if host.agent is not agent or binding != _session_binding(host, agent):
        return 'session_rebound', row.kind
    return 'not_agent_process' if owner else 'turn_not_owner', row.kind


def refused(host, op):
    """host.log `ingress_refused`: metadata only, one line per (Send, clause); repeats fold into count."""
    from . import policy_registry
    clause = 'unknown'
    try:
        clause, kind = explain(host)
        send = getattr(host.agent, 'cur_send', None)
        t, last = time.monotonic(), host.__dict__.get('_ingress_refused')
        if last and last[0] is send and last[1] == clause:
            last[2] += 1
            if t - last[3] < 60:
                return clause
            last[3] = t
        else:
            last = host.__dict__['_ingress_refused'] = [send, clause, 1, t]
        online = sorted(host._online_approvers())
        phone = provenance.normalize(getattr(send, 'source', None)).get('kind') == 'phone'
        device = getattr(send, 'device', None) if phone else None
        host.st.log('ingress_refused', op=op if op == 'plaza_install' or op in policy_registry.HOST_TOOLS else 'other',
                    entry_clause=clause, kind=kind, send_device=device,
                    send_device_online=device in host._online() if device else None,
                    online_approvers=len(online), checked=online[:4], count=last[2])
    except Exception:  # noqa: BLE001 — a diagnostic never changes the refusal
        pass
    return clause


def _owner_source(src, send=None):
    """provenance.owner_intent (paired phone, owner terminal, the owner's verified Telegram DM / own WeChat /
    DMARC-DKIM-aligned mail — never a webhook body), or the host's own system turns without hook_notice."""
    s = provenance.normalize(src)
    if provenance.owner_intent(src, send):
        return True
    return s.get('kind') == 'system' and s.get('role') == 'owner' and not getattr(send, 'hook_notice', None)


def _owner_turn(agent):
    """The turn running now is the owner's own (paired remote / owner terminal / their other device / a host turn such as
    background_done or heartbeat), never a friend / guest / group / webhook turn. Turns that ran earlier do not count."""
    if agent is None or _sandboxed(agent):
        return False
    try:
        send = getattr(agent, 'cur_send', None)
        if (_live_same_owner_task(agent) or provenance.owner_speaking(agent)
                or _owner_source(provenance.turn_source(agent), send)):
            return True
        from . import owner_lineage      # nothing is running: what the last turn left working is still that turn's
        return (send is None and not isinstance(getattr(agent, 'session', None), dict)
                and owner_lineage.last(agent.host) is not None)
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


def starter(host):
    """Who sent this control request, for records only — never a decision: `terminal`, `web_terminal`, `local` (no terminal),
    `agent:<kind>:<role>` = the turn the Agent is in now, plus `:unverified` when this process is not proven to be part of
    that turn, or `unknown`. Never `phone:` / `account:` (those mean a signed enable, tasks.Scheduler.request)."""
    from . import ctl_auth
    row = _CURRENT.get()
    if type(row) is not _Frame or row.host is not host or type(row.pid) is not int:
        return 'unknown'
    try:
        if row.kind == 'terminal':
            return 'terminal'
        if ctl_auth.from_web_terminal(row.pid):
            return 'web_terminal'
        why = ctl_auth.refusal(row.pid, os.getpid(), host._agent_pids())
        if why != 'agent':
            return 'local' if why is None else 'unknown'
        task = getattr(host, 'task_label', None)
        source = {'kind': 'scheduled_task', 'role': 'task'} if task else provenance.turn_source(host.agent)
        return f"agent:{source.get('kind')}:{source.get('role')}" + ('' if not task and row.check() else ':unverified')
    except Exception:  # noqa: BLE001 — a record never stops the command
        return 'unknown'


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
    if (tool not in policy_registry.HOST_TOOLS or tool in ('AskUserQuestion', 'SandboxOnce', 'AuthRescue')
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
