"""P506 #271: main Agent requests its own fixed /compact through capability.sock.

No target, command text or approval answer is accepted. The peer must descend from
the currently served process, have owner provenance and have written a fresh handoff.
The existing command queue runs it after this turn; the caller never waits for itself.
#449: a heartbeat beat that carried the host's own context notice (>= half the window) holds a one-shot invite; during
that beat the same request is accepted without an owner turn (still: own process tree, fresh handoff, not stopped,
not an untrusted or delegated turn). The invite is consumed when the queued compaction runs.
2026-12-24: a proven request from the owner's other device is the owner's; see peer_proof for how it lasts until then.
"""
from __future__ import annotations
import asyncio
import contextlib
import copy
import hashlib
import json
import secrets
import stat
import os
import time
from types import SimpleNamespace
from . import compact_status, compactprep, handoff, provenance, shared_hook
from .agent import Cmd
from .slash import Result

TEXT = {
 'queued': ('交接已确认，压缩已排队；结束本轮后执行，结果会显示在当前对话。', 'Handoff checked; compaction is queued for after this turn. Its result will appear in this conversation.'),
 'shape': ('这里只接受本会话的压缩请求，不能指定命令或其他会话。', 'Only this conversation can be compacted; commands and other targets are not accepted.'),
 'unsupported': ('当前 AI 接口尚未接入自行压缩；交接已保留，请用 Agent J 网页的压缩按钮，并查看返回的具体原因。', 'This AI interface is not wired for self-compaction yet. Keep the handoff, use Compact in the Agent J web app and check the returned reason.'),
 'not_ready': ('当前会话还没有可核实的输入连接；交接保留，请在 Agent J 网页重新连接会话后再试。', 'This conversation has no verifiable input connection yet. Keep the handoff and reconnect the conversation in the Agent J web app, then retry.'),
 'caller': ('无法确认请求来自当前主会话；没有压缩任何会话。', 'The caller could not be verified as the current main conversation; nothing was compacted.'),
 'source': ('没有压缩：这轮不是主人的消息，也不是带压缩邀请的那次心跳（只在那一轮用一次）。请主人从手机发一条消息，在那一轮再运行。',
            'Not compacted: not an owner message, nor the heartbeat that carried the invite (that turn only, once). Ask the owner to send a phone message and run it in that turn.'),
 'handoff': ('请先按 agentj-handoff 写好交接，再请求自行压缩。', 'Write the handoff with agentj-handoff before requesting compaction.'),
 'stopped': ('Agent J 已急停，没有排入压缩。', 'Agent J is stopped; no compaction was queued.'),
 'stale': ('会话已更换，或交接已不再新鲜；这次自行压缩已取消，请重新写交接后再试。', 'The conversation changed or its handoff is no longer fresh. This compaction was cancelled; update the handoff and retry.'),
}
# fix/compact-queue-1129: name the one thing to fix, so the Agent fixes it once instead of rewriting a valid handoff.
HANDOFF = {
 'missing': ('没有找到交接 {path}（或为空、不是普通文件）。写好后再运行一次。', 'No handoff at {path} (missing, empty or not a regular file). Write it, then run this once more.'),
 'used': ('{path}（写于 {at}）已被 {last} 的压缩用过。合并之后的进展再运行一次；格式没问题。', '{path} (written {at}) was used by the {last} compaction. Merge what happened since, then run this once more; the format is fine.'),
 'old': ('{path} 写于 {at}，超过 15 分钟。合并最新进展再运行一次；格式没问题。', '{path} was written at {at}, over 15 minutes ago. Merge the latest progress, then run this once more; the format is fine.'),
 'too_large': ('{path} 超过 1 MB，精简后再运行一次。', '{path} is over 1 MB. Shorten it, then run this once more.'),
}
STALE = {'session': ('会话已更换', 'the conversation changed'), 'expired': ('排队授权已过期', 'the queued authorization expired'),
 'handoff_changed': ('排队后交接被改动，请再运行一次 compact', 'the handoff changed after queueing; run compact again'),
 'turn': ('排队后又插入了一轮不经队列的对话', 'another turn ran outside the queue after queueing')}


def detail(host, why):
    return TEXT[why][1 if getattr(host, 'lang', 'zh') == 'en' else 0]


def _hm(t):
    return time.strftime('%H:%M', time.localtime(t)) if t else '?'


def handoff_detail(host, agent, code):
    if agent.cfg.get('session_mode') == 'shared' and agent.kind == 'claude':
        path, at = handoff.shown(handoff.path(handoff.COMPACT)), handoff.mtime(handoff.COMPACT)
    else:
        path, p = compactprep.handover_path(agent), compactprep.probe(agent.cfg.get('dir', ''), compactprep.FILE)
        at = p and p[0]
    key = compactprep.session_key(agent)
    last = compactprep.load(agent.host.st).get(key, {}).get('at') if key else None
    return HANDOFF[code][getattr(host, 'lang', 'zh') == 'en'].format(path=path, at=_hm(at), last=_hm(last))


def stale_detail(host, why):
    en = getattr(host, 'lang', 'zh') == 'en'
    reason = STALE.get(why, (why, why))[en]
    return TEXT['stale'][en] + (f' Reason: {reason}.' if en else f'原因：{reason}。')


def marker(agent):
    session = getattr(agent, 'session', None)
    sid = session.get('sessionId') if isinstance(session, dict) else None
    if not sid:
        sid = agent.host.st.agent_session(agent.kind)
    return (id(agent), agent.kind, sid, (getattr(agent, 'cfg', {}) or {}).get('dir'), getattr(agent.host, 'turn_t0', 0)) if sid else None


def roots(agent):
    values = [getattr(getattr(agent, name, None), 'pid', None) for name in ('proc', 'native')]
    for name in ('session', 'writer'):
        row = getattr(agent, name, None)
        if isinstance(row, dict):
            values.append(row.get('pid'))
    return {v for v in values if type(v) is int and v>1}


def handoff_problem(agent, at_run: bool = False) -> str | None:
    """None, or why the handoff cannot back this compaction: missing / used (by the last compaction) / old (> FRESH at
    queue time) / too_large. fix/compact-queue-1129: an unused handoff from the previous turn is accepted (M1 11-29: the
    "this turn only" rule cost a whole turn rewriting a valid one); its bytes are still bound at queue time."""
    cfg = getattr(agent, 'cfg', {})
    now = time.time()
    if cfg.get('session_mode') == 'shared' and agent.kind == 'claude':
        m = handoff.mtime(handoff.COMPACT)
        if m is None or m > now + 60:
            return 'missing'
        done = getattr(agent, 'compacted_at', None)
        if done is not None and m <= done:
            return 'used'
        if done is None and not at_run:     # unknown last compaction (serve restart): only this turn's handoff counts
            created = getattr(getattr(agent, 'cur_send', None), 'created', None)
            if isinstance(created, (int, float)) and m < time.time() - (time.monotonic() - created) - 1:
                return 'used'
        if not at_run and now - m > compactprep.FRESH:
            return 'old'
        return None if handoff_binding(agent) is not None else 'too_large'
    probe = compactprep.probe(cfg.get('dir', ''), compactprep.FILE)
    if not probe or probe[0] > now + 1:
        return 'missing'
    if probe[1] > compactprep.READ_MAX:
        return 'too_large'
    key = compactprep.session_key(agent)
    last = compactprep.load(agent.host.st).get(key, {}).get('at', 0) if key else 0
    if not probe[0] > (last or 0):
        return 'used'
    if not at_run and now - probe[0] > compactprep.FRESH:
        return 'old'
    return None


def fresh(agent):
    return handoff_problem(agent) is None


REQUIRED = ('1', '2', '5', '6')     # agentj-handoff: sections 1, 2, 5 and 6 are required; the others may be dropped


def missing_sections(agent) -> list[str]:
    """Advisory only, never a refusal: required `## N.` sections absent from the handoff."""
    if agent.cfg.get('session_mode') == 'shared' and agent.kind == 'claude':
        try:
            with open(handoff.path(handoff.COMPACT), 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as fh:
                data = fh.read(compactprep.READ_MAX) if stat.S_ISREG(os.fstat(fh.fileno()).st_mode) else b''
        except OSError:
            return []
    else:
        data = compactprep.read(agent.cfg.get('dir', ''), compactprep.FILE)
    import re
    have = set(re.findall(r'(?m)^#{2,3}\s*(\d)\s*[.、．)]', (data or b'').decode('utf-8', 'replace')))
    return [n for n in REQUIRED if n not in have] if data else []


_UNKNOWN = object()


def turn_source(agent):
    """Require an explicit host-verified source; a Send alone proves no owner origin."""
    send = getattr(agent, 'cur_send', None)
    if send is not None:
        src = getattr(send, 'source', _UNKNOWN)
        return src
    # Internal OpenCode turns have no Send and must not create an owner origin.
    if agent.kind == 'opencode' and getattr(agent, 'out_src_known', False) is not True:
        return _UNKNOWN
    # OpenCode retains the source of native continuations; shared Claude has pending_source.
    return getattr(agent, 'out_src', getattr(agent, 'pending_source', _UNKNOWN))


def heartbeat_invite(host, agent):
    """#449: the token of the current beat's self-compact invite, if the host issued one for this session; else None."""
    send = getattr(agent, 'cur_send', None)
    hb = getattr(host, 'heartbeat', None)
    try:
        from .heartbeat import HeartbeatSend, session_key
    except Exception:  # noqa: BLE001
        return None
    token = getattr(send, 'compact_invite', None)
    if type(send) is not HeartbeatSend or hb is None or not hb.has_invite(token, session_key(agent)):
        return None
    # A beat is a host-written system turn (never an owner turn). Its source must still be exactly that — no paired,
    # task or request scope ranking it as someone else's, no delegated turn, no untrusted shared-terminal input.
    if provenance.turn_source(agent).get('kind') != 'system' or provenance.delegated_turn(agent) or getattr(agent, 'peer_low', False):
        return None
    req = provenance._REQUEST.get()
    if req is not provenance._UNSET and provenance.normalize(req).get('kind') not in ('system', 'phone', 'terminal'):
        return None
    fn = getattr(agent, 'untrusted', None)
    if callable(fn) and fn() and getattr(agent, 'untrusted_foreign', True):    # 0317: shared marks its beat
        return None
    return token


def owner_channel(src):
    if not isinstance(src, dict):
        return False
    src = provenance.normalize(src)
    return src['role'] == 'owner' and src['kind'] in ('phone', 'terminal')


AUTH_TTL = 1800.0    # fix/compact-queue-1129: was 300 s; a long turn after queueing expired it silently (same bound as heartbeat INVITE_TTL)
_ABSENT = object()


def handoff_binding(agent):
    """Bind the exact handoff bytes; never accept a substituted link or oversized file."""
    if agent.cfg.get('session_mode') != 'shared' or agent.kind != 'claude':
        probe = compactprep.probe(agent.cfg.get('dir', ''), compactprep.FILE)
        return probe if probe and probe[1] <= compactprep.READ_MAX else None
    try:
        p = handoff.path(handoff.COMPACT)
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, 'O_CLOEXEC', 0))
        with os.fdopen(fd, 'rb') as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or not 0 < st.st_size <= compactprep.READ_MAX:
                return None
            data = f.read(compactprep.READ_MAX + 1)
        return str(p), st.st_mtime_ns, st.st_size, hashlib.sha256(data).digest()
    except OSError:
        return None


def origin_binding(agent):
    # These are host-owned native-turn observations, not inferred owner identities.
    # Cleanup may clear cur_send; a new native source or generation cancels the request.
    return tuple(copy.deepcopy(v) if isinstance(v, dict) else v for v in
                 (getattr(agent, k, _ABSENT) for k in ('turn_gen', 'pending_source', 'native_source', 'out_src')))


def record_path(st):
    return st.root / 'self-compact-source.json'


def peer_proof(agent, binding):
    """2026-12-24: a request from the owner's other device is proven while its turn runs; afterwards its claim is closed and
    cannot be proven again. What was proven is written down with the request: which message, which pairing (a hash, never
    the token), which handoff. It gives nothing by itself: guard also needs the queued command and the live pairing."""
    send = agent.cur_send
    return {'v': 1, 'nonce': secrets.token_hex(16), 'fid': send.fid, 'mid': str(send.data.get('mid')), 'turn': send.turn,
            'pairing': hashlib.sha256(send.token.encode()).hexdigest(),
            'handoff': hashlib.sha256(repr(binding).encode()).hexdigest(), 'at': int(time.time())}


def drop_record(host, auth):
    if auth.peer is not None:
        with contextlib.suppress(OSError):
            record_path(host.st).unlink(missing_ok=True)


def peer_live(host, auth, written):
    return (written is not None and written == auth.peer and provenance.same_owner_send(host, auth.send)
            and hashlib.sha256(auth.send.token.encode()).hexdigest() == auth.peer['pairing'])


def read_record(host):
    try:
        with open(record_path(host.st), 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as fh:
            return json.loads(fh.read(4096))
    except (OSError, ValueError):
        return None


def guard(agent, cmd):
    data = getattr(cmd, 'data', None) or {}
    if data.get('self_compact') is None:
        return None
    auth = getattr(agent, '_self_compact_authorization', None)
    if auth is None or auth.cmd is not cmd:
        compact_status.event(agent.host, 'cancelled', why='unauthorized')
        return Result(detail(agent.host, 'source'), 'refused')
    agent._self_compact_authorization = None  # one attempt, including failed validation
    written = read_record(agent.host) if auth.peer is not None else None
    drop_record(agent.host, auth)
    why = None
    if agent.host.agent is not agent or not marker(agent) or marker(agent)[:4] != auth.marker[:4]:
        why = 'session'
    elif time.monotonic() > auth.deadline:
        why = 'expired'
    elif handoff_binding(agent) != auth.handoff:
        why = 'handoff_changed'
    elif handoff_problem(agent, at_run=True):
        why = 'handoff_' + handoff_problem(agent, at_run=True)
    elif marker(agent) != auth.marker or origin_binding(agent) != auth.origin:
        why = 'turn'
    if why:
        agent.host.st.log('self_compact', result='stale', why=why)
        compact_status.event(agent.host, 'cancelled', why=why)
        return Result(stale_detail(agent.host, why), 'refused')
    if agent.host.stopped():
        compact_status.event(agent.host, 'cancelled', why='stopped')
        return Result(detail(agent.host, 'stopped'), 'refused')
    if auth.invite is not None:
        from .heartbeat import session_key
        hb = getattr(agent.host, 'heartbeat', None)
        if hb is None or not hb.take_invite(auth.invite, session_key(agent)):
            compact_status.event(agent.host, 'cancelled', why='invite')
            return Result(detail(agent.host, 'stale'), 'refused')
        return None
    # Authorize the captured request, not the now-idle source resolver. An unrelated
    # active Send or a lower-trust request context still cannot borrow that authority.
    send = getattr(agent, 'cur_send', None)
    retained = [getattr(agent, k) for k in ('pending_source', 'out_src') if hasattr(agent, k)]
    actor = SimpleNamespace(cur_send=SimpleNamespace(source=auth.source), untrusted=getattr(agent, 'untrusted', None))
    if auth.peer is not None:      # proven in its own turn; still the same pairing, and nobody else has spoken since
        refuse = (not peer_live(agent.host, auth, written) or provenance._REQUEST.get() is not provenance._UNSET
                  or any(not owner_channel(src) and provenance.normalize(src) != auth.source for src in retained)
                  or callable(actor.untrusted) and actor.untrusted())
    else:
        refuse = (any(not owner_channel(src) for src in retained)
                  or provenance.untrusted_turn(actor) or provenance.delegated_turn(actor))
    if (send is not None and (send is not auth.send or getattr(send, 'source', None) != auth.source)
            or data.get('self_compact_source') != auth.source or refuse):
        compact_status.event(agent.host, 'cancelled', why='source')
        return Result(detail(agent.host, 'source'), 'refused')
    return None


async def enqueue(host, req, pid):
    def refused(why, text=None, **extra):
        host.st.log('self_compact', result=why, **({'reason': extra['reason']} if 'reason' in extra else {}))
        compact_status.event(host, 'refused', why=why, reason=extra.get('reason'))
        return {'result':'refused', 'why':why, 'detail':text or detail(host, why), **extra}
    if req != {'t':'self_compact'}:
        return refused('shape')
    agent = getattr(host, 'agent', None)
    if agent is None:
        return refused('not_ready')
    if agent.kind not in ('claude','codex','opencode'):
        return refused('unsupported')
    if not marker(agent):
        return refused('not_ready')
    if type(pid) is not int or pid<=1:
        return refused('caller')
    chain = await asyncio.to_thread(shared_hook.ancestors, pid)
    if host.agent is not agent or not (set(chain) & roots(agent)):
        return refused('caller')
    if host.stopped():
        return refused('stopped')
    src = turn_source(agent)
    invite = heartbeat_invite(host, agent)
    other_device = provenance.same_owner_turn(agent)
    if invite is None and not other_device and (
            not owner_channel(src) or provenance.untrusted_turn(agent) or provenance.delegated_turn(agent)):
        return refused('source')
    nr = getattr(agent, 'no_route', None)
    if nr and nr == (agent.session or {}).get('sessionId'):
        from . import native_advisory as na, shared_controls as sc
        if na.pty_identity(agent) is None and not await asyncio.to_thread(sc.herdr_bin):      # 0317: no input route, it cannot run
            return refused('control', sc.failed(getattr(host, 'lang', 'zh'), 'compact', await asyncio.to_thread(sc.no_herdr)))
    problem = handoff_problem(agent)
    if problem:
        return refused('handoff', handoff_detail(host, agent, problem), reason=problem)
    binding = handoff_binding(agent)
    if binding is None:
        return refused('handoff', handoff_detail(host, agent, 'missing'), reason='missing')
    if other_device and not provenance.same_owner_turn(agent):      # an await above: still the same proven turn
        return refused('source')
    def written_proof():
        peer = peer_proof(agent, binding) if other_device else None
        if peer is not None:
            host.st.write_private(record_path(host.st), json.dumps(peer).encode())
        return peer
    missing = missing_sections(agent)
    hint = {'handoff_missing_sections': missing} if missing else {}
    pending = [x for x in list(agent.q._queue) if isinstance(x, Cmd) and x.name=='compact' and not x.cancelled]
    held = getattr(agent, '_self_compact_authorization', None)
    if pending:
        # fix/compact-queue-1129: a second request in the same turn (e.g. after completing the handoff) re-binds the queued
        # command to the handoff as it is now, after every check above passed again. Before, it answered "queued" while
        # the queued command still carried the old bytes and was refused at run time as stale.
        cmd = pending[0]
        if held is not None and held.cmd is cmd and held.invite is None and invite is None \
                and getattr(agent, 'cur_send', None) is held.send and provenance.normalize(src) == held.source \
                and (held.send is not None or (marker(agent), origin_binding(agent)) == (held.marker, held.origin)):
            held.handoff, held.origin, held.marker, held.peer = binding, origin_binding(agent), marker(agent), written_proof()
            held.deadline = time.monotonic() + AUTH_TTL
            host.st.log('self_compact', result='requeued')
            compact_status.event(host, 'queued', by='owner', rebind=True)
        return {'result':'queued', 'detail':detail(host, 'queued'), **hint}
    peer = written_proof()
    turn = host.cmd_turn(None, 'compact')
    data = {'self_compact':marker(agent), 'self_compact_source':provenance.normalize(src)}
    if invite is not None:
        data['self_compact_invite'] = invite
    cmd = Cmd('compact', '', 'Agent J', turn, data=data)
    agent._self_compact_authorization = SimpleNamespace(cmd=cmd, marker=marker(agent),
        deadline=time.monotonic()+AUTH_TTL, origin=origin_binding(agent), handoff=binding,
        source=provenance.normalize(src), send=getattr(agent, 'cur_send', None), invite=invite, peer=peer)
    auth = agent._self_compact_authorization
    loop = asyncio.get_running_loop()
    def expire():
        if getattr(agent, '_self_compact_authorization', None) is not auth:
            return
        left = auth.deadline - time.monotonic()
        if left > 0.01:                     # re-bound by a second request in the same turn
            loop.call_later(left, expire)
            return
        agent._self_compact_authorization = None
        drop_record(host, auth)
    loop.call_later(AUTH_TTL, expire)
    agent.submit(cmd)
    host.st.log('self_compact', result='queued', **({'by': 'heartbeat'} if invite is not None else {}))
    compact_status.event(host, 'queued', by='heartbeat' if invite is not None else 'owner')
    return {'result':'queued', 'detail':detail(host, 'queued'), **hint}
