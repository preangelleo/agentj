"""Host-held display origins for shared native turn boundaries; no grants or persistence."""
import copy
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from . import provenance, native_owner_launch
try:
    from .shared_hook import NATIVE_PEER_PREFIX, NATIVE_PEER_SUFFIX, unwrap  # noqa: F401 — the hook script runs without this package
except ImportError:             # an upgrade replaced the files under a running older Agent J: its shared_hook has none of these yet
    import importlib.util
    from pathlib import Path
    _s = importlib.util.spec_from_file_location('_agentj_shared_hook', Path(__file__).with_name('shared_hook.py'))
    _h = importlib.util.module_from_spec(_s)
    _s.loader.exec_module(_h)
    NATIVE_PEER_PREFIX, NATIVE_PEER_SUFFIX, unwrap = _h.NATIVE_PEER_PREFIX, _h.NATIVE_PEER_SUFFIX, _h.unwrap


def display_received(agent):
    att = getattr(agent, "native_request", None)
    return (isinstance(att, TranscriptAttestation) and att.received
            and getattr(agent, "cur_send", None) is att.send
            and (agent.session or {}).get("sessionId") == att.session_id
            and getattr(agent, "pending_source", None) == att.source
            and getattr(agent, "pending_text", None) == att.body)


def _valid(agent, origin):
    epoch = str(getattr(getattr(agent.host, 'hist', None), 'epoch', ''))
    return isinstance(origin, dict) and origin.get('session') == epoch and origin.get('verified') is True and not origin.get('suspicious')


@dataclass
class TranscriptAttestation:
    session_id: str
    request_id: str
    nonce: str
    record_id: str
    body: str
    source: dict
    send: object
    consumed: bool = False
    received: bool = False          # display only; never a turn/permission attestation
    created_at: float = field(default_factory=time.time)
    attested_prompt: str | None = None
    tag: str = ""                   # in the envelope (claude_steer.stamp): two messages with the same words are two messages
    queued: bool = False            # Claude Code's own record that it holds the message
    asked: bool = False             # its prompt hook was answered: Claude Code is reading it
    wrote: bool = False             # bytes went out: from here on a failure is uncertain, never "not sent"


def mint(agent, send, body):
    sid = (agent.session or {}).get("sessionId")
    rid = getattr(send, "sid", None)
    if not all(isinstance(x, str) and x for x in (sid, rid, body)):
        return None
    # record_id is the host frame id.  claude preserves it as origin.msg_id;
    # the transcript uuid is Claude-owned and therefore deliberately ignored.
    # Claude Code 2.1.3xx keeps a frame msg_id only when it is UUID-shaped
    # (/^[0-9a-f]{8}-…-[0-9a-f]{12}$/i) and silently drops anything else, so the
    # random record nonce is minted as a UUID4 (122 random bits).
    return TranscriptAttestation(sid, rid, secrets.token_hex(16), str(uuid.uuid4()), body,
                                 provenance.normalize(getattr(send, "source", None)), send)


def received(agent, item, text):
    """Observe native consumption even on Claude versions which omit origin.msg_id.

    This receipt clears queue display and correlates the final to the live Send.
    It never grants strict turn authority, sets input_seen, or changes
    source/approval authority (delivered does that).
    """
    att = getattr(agent, "native_request", None)
    session = agent.session or {}
    if (not isinstance(att, TranscriptAttestation) or att.received
            or session.get("sessionId") != att.session_id
            or getattr(agent, "cur_send", None) is not att.send
            or getattr(agent, "pending_source", None) != att.source
            or getattr(agent, "pending_text", None) != att.body
            or not _consumed(session, att, item, text)):
        return False
    origin = item["origin"]
    att.received = True
    agent.host.st.log("shared_input_consumed", agent="claude", matched_id="msg_id" in origin)
    # Late native consumption must also remove a queue marker created at timeout.
    for i, (tid, body) in enumerate(agent.held):
        if tid == getattr(att.send, "turn", None) and body == att.body:
            from . import held
            del agent.held[i]
            held.delivered(agent.host, tid)
            break
    return True


def record_of(session, att, item, text):
    """vr-cloud-claude-steer-1222: this exact record is this insert's delivery. The record id is required (no old-version
    leniency): an insert is only ever written to a Claude Code that echoes it."""
    origin = item.get("origin") if isinstance(item, dict) else None
    return (isinstance(origin, dict) and origin.get("msg_id") == att.record_id and session.get("sessionId") == att.session_id
            and _consumed(session, att, item, text))


def _consumed(session, att, item, text):
    """A native user record that is, in full, the host's own envelope for `att`, written after the send."""
    origin = item.get("origin") if isinstance(item, dict) else None
    if (not isinstance(item, dict) or item.get("type") != "user"
            or item.get("sessionId") != att.session_id or item.get("isMeta") is not True
            or not isinstance(origin, dict) or origin.get("kind") != "peer"
            or ("msg_id" in origin and origin["msg_id"] != att.record_id)
            or any(item.get(k) for k in ("synthetic", "ignored", "isCompactSummary", "isSidechain"))):
        return False
    # A rewind/truncated transcript must not acknowledge a previous identical send.
    from datetime import datetime
    try:
        stamp = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
        if stamp.tzinfo is None or int(stamp.timestamp() * 1000) < int(att.created_at * 1000):
            return False
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False
    addr = session.get("messagingSocketPath")
    if isinstance(text, str) and text.startswith(NATIVE_PEER_PREFIX) and text.endswith(NATIVE_PEER_SUFFIX):
        text = text[len(NATIVE_PEER_PREFIX):-len(NATIVE_PEER_SUFFIX)]
    if not isinstance(addr, str) or not addr or text != provenance.envelope(addr, att.body, provenance.delivery_source(att.send, att.source), att.tag):
        return False
    return True


def received_queued(agent, item):
    """vr-stale-queue-1216: Claude Code 2.1.29x hands a message that arrives mid-turn to the model as an `attachment`
    of type `queued_command` (no UserPromptSubmit, no user item). The same display-only receipt as received(): it lets
    the input wait accept the Send instead of marking it held after the native already took it."""
    att = getattr(agent, "native_request", None)
    view = queued_view(item)
    if (view is None or not isinstance(att, TranscriptAttestation)
            or view[0]["origin"].get("msg_id") != att.record_id):       # security review N1: this form always carries our record id
        return False
    return received(agent, *view)


def queued_view(item):
    """(the attachment as a user record, its text) or None."""
    a = item.get("attachment") if isinstance(item, dict) else None
    origin = a.get("origin") if isinstance(a, dict) else None
    if (not isinstance(a, dict) or a.get("type") != "queued_command" or not isinstance(a.get("prompt"), str)
            or not isinstance(origin, dict)):
        return None
    from datetime import datetime
    stamps = [x for x in (a.get("timestamp"), item.get("timestamp")) if x]
    try:
        stamps.sort(key=lambda x: datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp())
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None
    if not stamps:
        return None
    view = {"type": "user", "sessionId": item.get("sessionId"), "isMeta": a.get("isMeta"), "origin": origin,
            "timestamp": stamps[0],                           # N2: the earlier stamp must be after the send too
            **{k: item.get(k) for k in ("synthetic", "ignored", "isCompactSummary", "isSidechain")}}
    return view, a["prompt"]


def phone_prompt(agent, event):
    """Identify a pending phone delivery to correlate with a native prompt hook."""
    att = getattr(agent, 'native_request', None)
    prompt = event.get('prompt_id')
    session = agent.session or {}
    address = session.get('messagingSocketPath')
    body = event.get('prompt')
    if isinstance(body, str) and body.startswith(NATIVE_PEER_PREFIX) and body.endswith(NATIVE_PEER_SUFFIX):
        body = body[len(NATIVE_PEER_PREFIX):-len(NATIVE_PEER_SUFFIX)]
    if (isinstance(att, TranscriptAttestation) and att.source == provenance.phone()
            and getattr(agent, 'cur_send', None) is att.send
            and getattr(agent, 'pending_source', None) == att.source
            and getattr(agent, 'pending_text', None) == att.body
            and event.get('session_id') == att.session_id == session.get('sessionId')
            and isinstance(prompt, str) and prompt and isinstance(address, str) and address
            and body == provenance.envelope(address, att.body, att.source, att.tag)):
        return att, prompt
    return None


def delivered(agent, item, text):
    """Admit only the host-held, record-level attestation for this delivery."""
    att = getattr(agent, "native_request", None)
    sid = (agent.session or {}).get("sessionId")
    if not isinstance(att, TranscriptAttestation) or att.consumed or sid != att.session_id:
        return
    if (getattr(agent, "cur_send", None) is not att.send
            or getattr(agent, "pending_source", None) != att.source
            or getattr(agent, "pending_text", None) != att.body):
        return
    origin = item.get("origin") if isinstance(item, dict) else None
    if (not isinstance(item, dict) or item.get("sessionId") != att.session_id
            or item.get("isMeta") is not True
            or not isinstance(origin, dict) or origin.get("kind") != "peer"
            or origin.get("msg_id") != att.record_id
            or any(item.get(k) for k in ("synthetic", "ignored", "isCompactSummary", "isSidechain"))):
        return
    sender = provenance.delivery_source(att.send, att.source)
    expected = re.compile(
        r'<cross-session-message from="uds:[^"\n]*" from-name="'
        + re.escape(provenance.from_name(sender) + '" ' + provenance.attributes(sender) + provenance.tagged(att.tag) + '>\n'
                    + provenance.header(sender) + '\n')
        + re.escape(att.body)
        + re.escape('\n</cross-session-message>')
    )
    # The transcript item is the record boundary.  Require the complete item
    # to be exactly the host envelope; prefixes/suffixes are another record or
    # an injection and must never satisfy this attestation.  The only accepted
    # framing is Claude's own fixed peer wrapper (2.1.296+), exact on both
    # sides, and only once the record-id nonce above has matched.
    if (isinstance(text, str) and text.startswith(NATIVE_PEER_PREFIX) and text.endswith(NATIVE_PEER_SUFFIX)
            and len(text) > len(NATIVE_PEER_PREFIX) + len(NATIVE_PEER_SUFFIX)):
        text = text[len(NATIVE_PEER_PREFIX):-len(NATIVE_PEER_SUFFIX)]
    if not isinstance(text, str) or expected.fullmatch(text) is None:
        return
    att.consumed = True
    agent.native_source = att.source
    agent.resumes_outsider, agent.rests_on = False, ()
    agent.phone_seen = True
    agent.input_seen.set()
    if agent.untrusted_state == "pending":
        agent._mark_untrusted("running", agent._outsiders(att.send))
    origin = getattr(att.send, "approval_origin", None)
    if provenance.is_owner(att.source) and not agent.untrusted() and _valid(agent, origin):
        agent._owner_approval_origin = (sid, copy.deepcopy(origin))
        prompt = item.get("promptId")
        if att.source == provenance.phone() and isinstance(prompt, str) and prompt:
            att.attested_prompt = prompt
    if getattr(att.send, 'continuation', None):
        from . import continuation
        continuation.link(agent.host)
    return True

def prepare(agent, source):
    """A fresh Host system delivery may resume only its session's proven owner context."""
    agent._native_approval_origin = None
    agent._native_owner_launch = agent._native_followup = None
    owner = agent.__dict__.get('_owner_approval_origin')
    if (source == provenance.system() and not agent.untrusted() and owner
            and owner[0] == (agent.session or {}).get('sessionId') and _valid(agent, owner[1])):
        agent.cur_send.approval_origin = copy.deepcopy(owner[1])


def launched(agent, name, event):
    if (name in ('SessionEnd', 'SessionStart') and not event.get('agent_id')
            and event.get('session_id') == (agent.session or {}).get('sessionId')):
        agent.__dict__.pop('_owner_approval_origin', None)
        agent._native_approval_origin = None
        agent._native_owner_launch = agent._native_followup = None
        agent.__dict__.pop('_owner_launch_pending',None)
        if name == 'SessionStart' and event.get('source') == 'compact':
            return
        for key in ('_native_task_origins', '_owner_background_calls', '_owner_cancelled_tasks', '_owner_cancel_overflow'):
            agent.__dict__.pop(key, None)
        return
    if name == 'PreToolUse' and not event.get('agent_id'):
        from . import approval_review
        native_owner_launch.before(agent,event,approval_review.snapshot(agent.host))
        return
    if name not in ('PostToolUse','PostToolUseFailure') or event.get('agent_id'):
        return
    response = event.get('tool_response') or {}
    if not isinstance(response, dict):
        return
    if event.get('tool_name') in ('TaskStop','KillShell','KillBash'):
        inp=event.get('tool_input') or {}
        for task in (inp.get('task_id'),inp.get('shell_id'),inp.get('bash_id')):
            key=f'shared-{agent.kind}:{(agent.session or {}).get("sessionId")}:{task}'
            cancelled=agent.__dict__.setdefault('_owner_cancelled_tasks',set())
            if len(cancelled)<4096:cancelled.add(key)
            elif key not in cancelled:agent._owner_cancel_overflow=True
            row=agent.__dict__.get('_native_task_origins',{}).get(key)
            if row is not None:
                row['owner_launch'] = row['followup'] = None
            active=getattr(agent,'_native_owner_launch',None)
            if active and any(k==key for _,k,_ in active[1]):agent._native_owner_launch=None
            agent._native_followup = None
    tid = response.get('backgroundTaskId') or (response.get('agentId') if response.get('isAsync') or response.get('status') == 'async_launched' else None)
    exact=native_owner_launch.after(agent,event,isinstance(tid,str) and bool(tid))
    if name!='PostToolUse':exact=None
    agent._native_launch_decision=(event,bool(exact and exact['trusted']))
    if not isinstance(tid, str) or not tid:
        return
    origin = exact['origin'] if exact is not None else None
    owner_launch = exact['owner_launch'] if exact is not None else None
    sid = (agent.session or {}).get('sessionId')
    key = f'shared-{agent.kind}:{sid}:{tid}'
    if agent.__dict__.get('_owner_cancel_overflow') or key in agent.__dict__.get('_owner_cancelled_tasks',set()):
        origin=owner_launch=None
        agent._native_launch_decision=(event,False)
    # This runs before Board.hook_event; save the origin with the exact native
    # launch and resolve its generation after the Board commits that same event.
    rows = agent.__dict__.setdefault('_native_task_origins', {})
    rows[key] = {'followup': exact.get('followup') if exact else None, 'origin': copy.deepcopy(origin), 'generation': None, 'owner_launch':owner_launch,'trusted':bool(exact and exact['trusted']) and not agent.__dict__.get('_owner_cancel_overflow') and key not in agent.__dict__.get('_owner_cancelled_tasks',set())}
    while len(rows) > 64:
        rows.pop(next(iter(rows)))


def committed_launch(agent, event):
    if event.get('hook_event_name') != 'PostToolUse':
        return
    response = event.get('tool_response') or {}
    if not isinstance(response, dict) or event.get('agent_id'):
        return
    tid = response.get('backgroundTaskId') or (response.get('agentId') if response.get('isAsync') or response.get('status') == 'async_launched' else None)
    key = f"shared-{agent.kind}:{(agent.session or {}).get('sessionId')}:{tid}"
    row = agent.__dict__.get('_native_task_origins', {}).get(key)
    if row is not None:
        board = getattr(agent.host, 'busy', None)
        row['generation'] = getattr(board, 'native_starts', {}).get(key, {}).get('generation')


def completed(agent, ids, trusted, *, successful=False, finished=False, prompt=None):
    """Consume exact native launches once; external/unknown launches never inherit owner."""
    board = getattr(agent.host, 'busy', None)
    sid = (agent.session or {}).get('sessionId')
    rows = agent.__dict__.get('_native_task_origins', {})
    from . import continuation
    origins, owners, grants, tasks = [], [], [], []
    agent._native_owner_launch = agent._native_followup = None
    exact = trusted and bool(ids)
    for tid in ids:
        key = f'shared-{agent.kind}:{sid}:{tid}'
        row = rows.pop(key, None)
        start = getattr(board, 'native_starts', {}).get(key, {})
        if not row or not row['generation'] or row['generation'] != start.get('generation'):
            exact = trusted = False
            continue
        exact = exact and row.get('trusted') is True and board.launched.get(key) is False
        cap = row.get('owner_launch')
        grants.append(row.get('followup'))
        tasks.append((key, row['generation']))
        if not _valid(agent, row['origin']):
            trusted = False
        else:
            origins.append(row['origin'])
            owners.append((cap,key,row['generation']))
    if exact and prompt and (successful or finished):
        grant = continuation.merge(agent, grants, hop=1, exact=True)
        if grant is not None:
            agent._native_followup = (grant, sid, prompt, agent.turn_gen, tuple(tasks))
    agent._native_approval_origin = None
    if trusted and origins and all(o == origins[0] for o in origins):
        origin = copy.deepcopy(origins[0])
        origin['chain'] = [*origin.get('chain', []), {'kind': 'native_task', 'id': ','.join(ids)}][-16:]
        agent._native_approval_origin = (sid, origin)
        native_owner_launch.activate(agent, owners, agent._native_approval_origin, successful)


def snapshot(agent):
    bound = getattr(agent, '_native_approval_origin', None)
    if (bound and not getattr(agent, 'phone_turn', False) and bound[0] == (agent.session or {}).get('sessionId')
            and provenance.unattended_turn(agent) == 'system' and _valid(agent, bound[1])):
        return copy.deepcopy(bound[1])
    return None


def notification_trusted(agent,ids):
    """The jobs' launch records. This host keeps the exact one in memory; after a restart the board's own file decides
    (the caller checks board.launched: the turn that started the job was not an outsider's)."""
    if agent.__dict__.get('_owner_cancel_overflow'):return False
    sid=(agent.session or {}).get('sessionId')
    rows=agent.__dict__.get('_native_task_origins',{})
    cancelled=agent.__dict__.get('_owner_cancelled_tasks',set())
    board=getattr(agent.host,'busy',None)
    starts=getattr(board,'native_starts',{})
    before=getattr(board,'launched_before',None)
    for tid in ids:
        key=f'shared-{agent.kind}:{sid}:{tid}'
        row=rows.get(key)
        if row is None and isinstance(before,frozenset) and key in before:
            row={'trusted':True,'generation':starts.get(key,{}).get('generation')}
        if (key in cancelled or not row or row.get('trusted') is not True or not row.get('generation')
                or row['generation']!=starts.get(key,{}).get('generation')):return False
    return bool(ids) and native_owner_launch.woken_by(agent,ids) is not None
