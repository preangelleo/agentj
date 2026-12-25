"""Which running turn a local command belongs to, for the source line on its card. Never a grant.

Agent J is a tunnel: the owner's fingerprint decides. A caller is the Agent's own process when the kernel's parent chain
leads from it to the live session (or to a dispatched unit); what other turns that session ran before does not matter.
The turn running now decides the rest: a friend's, guest's, group's or webhook's turn keeps its own permissions.
"""
from __future__ import annotations

import contextvars
import copy
import os
from pathlib import Path

from . import approval_review as review
from .text import pick

HOPS = 64


def _unit(host, peer):
    """Reuse #519's existing kernel/signed-launch proof, never a requested unit name."""
    from . import peer_origin
    proc = Path('/proc')
    sender, receiver, ns = peer_origin._stat(proc, peer), peer_origin._stat(proc, os.getpid()), peer_origin._ns(proc)
    launches = getattr(host, 'peer_launch', None)
    if not launches or not sender or not receiver or not ns:
        return None
    origin = {'kind': 'peer', 'fromMode': 'bypass', 'verifiedPeerPid': peer, 'verifiedPeerProcStart': sender[2]}
    session = {'pid': os.getpid(), 'procStart': receiver[2], 'pidDomain': 'host:pid:' + ns}
    unit, _ = launches.verify(origin, session)
    return unit


def _ro_child(supervisor):
    """0319 S1: the light fence's one harness (fence.ro_wrap) or None."""
    from .core.process_evidence import row
    from .fence import bwrap_exe
    proc, b = Path('/proc'), bwrap_exe()
    try:
        s = proc / str(supervisor)
        if not b or not (s / 'exe').samefile(b):
            return None
        kids = (s / 'task' / str(supervisor) / 'children').read_text().split()
        c = proc / kids[0] if len(kids) == 1 else None
        if (c and (c / 'ns/pid').samefile(s / 'ns/pid') and not (c / 'ns/mnt').samefile(s / 'ns/mnt')
                and c.stat().st_uid == os.getuid() and (row(int(kids[0])) or (None,))[0] == supervisor):
            return int(kids[0])
    except (OSError, ValueError, TypeError):
        pass
    return None


def anchor(agent):
    """(pid, start token) of the live Agent process: the attached session, or the child this host started."""
    from .core.process_evidence import row, start_matches
    session = getattr(agent, 'session', None)
    if isinstance(session, dict):
        pid = session.get('pid')
        found = row(pid) if type(pid) is int else None
        return (pid, found[2]) if start_matches(session.get('procStart'), found) else None
    process = getattr(agent, 'proc', None)
    pid = getattr(process, 'pid', None)
    found = row(pid) if type(pid) is int and getattr(process, 'returncode', None) is None else None
    return (pid, found[2]) if found and found[0] == os.getpid() else None


def descends(peer, root):
    """The start token of `peer` when it is a process below `root`, same user on every hop, else None."""
    from .core.process_evidence import row
    if type(peer) is not int or not root or peer == root[0]:
        return None
    current, first, seen = peer, None, set()
    while current != root[0]:
        found = row(current) if current > 1 and current not in seen and len(seen) < HOPS else None
        if not found:
            return None
        first = first or found[2]
        seen.add(current)
        current = found[0]
    return first if (row(current) or (None,) * 3)[2] == root[1] else None


def _shown(host, origin):
    """A host-held record of this conversation that is the owner's own message."""
    return (isinstance(origin, dict) and origin.get('verified') is True and not origin.get('suspicious')
            and str(origin.get('session')) == str(host.hist.epoch))


def _turn_origin(host, agent):
    """The record shown on the card: the message that started the running turn, else the host's own line for a turn the
    host or the harness started (a finished background job, a heartbeat)."""
    send = getattr(agent, 'cur_send', None)
    for origin in (getattr(send, 'approval_origin', None), contextvars.Context().run(review.source, host)):
        if _shown(host, origin):
            return copy.deepcopy(origin)
    from . import approval_offlist
    typed = contextvars.Context().run(approval_offlist.source, host)
    label = typed.get('label') if typed.get('trust') in ('host', 'host_read') else None
    label = label or 'Agent J 接着做后台任务的结果'
    return {'message_id': None, 'root_message_id': None, 'trigger_message_id': None, 'session': str(host.hist.epoch),
            'channel': 'host', 'time': None, 'sender': label, 'text': label, 'verified': True, 'suspicious': False,
            'history_outside_window': False, 'initiator': '主 Agent J', 'chain': [],
            'task_record': f'host:{host.hist.epoch}:{getattr(send, "turn", None) or getattr(agent, "turn_gen", 0)}'}


def typed(host):
    """The prompt typed at the computer. The hook and the transcript may report one twice: its id says it is the same."""
    return getattr(host.agent, 'turn_prompt_id', None) or getattr(host, 'desktop_turn', None)


def scope(host, peer):
    """{kind: unit | agent | desktop, origin, …} of a live caller, or None: not this Agent's process, or the turn running
    now is someone else's."""
    from . import application_ingress, provenance
    from .core.process_evidence import row
    if type(peer) is not int:
        return None
    unit = _unit(host, peer)
    if unit:
        source = host.__dict__.get('_approval_launch_refs', {}).get(unit)
        found = row(peer)
        if found and isinstance(source, dict) and str(source.get('session')) == str(host.hist.epoch):
            return {'kind': 'unit', 'unit': unit, 'origin': copy.deepcopy(source), 'peer': (peer, found[2])}
    agent = getattr(host, 'agent', None)
    root = anchor(agent)
    token = descends(peer, root)
    if not token or not application_ingress._owner_turn(agent) or unpaired(host, getattr(agent, 'cur_send', None)):
        return None
    send = getattr(agent, 'cur_send', None)
    desktop = send is None and provenance.turn_source(agent).get('kind') == 'terminal'
    return {'kind': 'desktop' if desktop else 'agent', 'agent': agent, 'send': send, 'typed': typed(host) if desktop else None,
            'message': (getattr(send, 'approval_origin', None) or {}).get('root_message_id'), 'anchor': root,
            'peer': (peer, token), 'origin': _turn_origin(host, agent)}


def scope_live(host, held, peer):
    """The same process is still asking in the same turn."""
    now = scope(host, peer) if isinstance(held, dict) else None
    return (now is not None and now.get('agent') is held.get('agent') and now.get('send') is held.get('send')
            and all(now.get(k) == held.get(k) for k in ('kind', 'unit', 'typed', 'message', 'anchor', 'peer')))


def verified_caller_origin(host, peer):
    """The record of the turn this process belongs to, or None. Same fixed brokers, no latest-owner fallback."""
    held = scope(host, peer)
    return held['origin'] if held is not None else None


class Outside(dict):
    """The record of a turn that is not known to be the owner's. Its fill-in cards are kept apart (Elevator._held), also those
    the turn asks for in which Agent J explains one of them: that turn carries a copy."""


def secret_caller_origin(host, peer):
    """The record for a key's fill-in card. The owner types the value and signs the card, so nobody is asked who started the
    turn: any process of the live Agent gets one, `Outside` with an honest line when that was not the owner. Left out: a
    friend's or guest's task (their permissions are the owner's friend settings) and a message whose device is not paired any
    more."""
    origin = verified_caller_origin(host, peer)
    if origin is not None:
        return origin
    from . import application_ingress, provenance
    agent = getattr(host, 'agent', None)
    send = getattr(agent, 'cur_send', None)
    if (not descends(peer, anchor(agent)) or application_ingress.guest(agent) or unpaired(host, send)
            or getattr(send, 'state', None) in ('cancelled', 'failed')):
        return None
    hook = getattr(send, 'hook_notice', None) or provenance.turn_source(agent).get('kind') == 'automation'
    return _outside(host, *(('Webhook 触发的一轮，不是你发起的', 'A webhook started this turn, not you') if hook else UNKNOWN))


UNKNOWN = '没有查到这一轮是谁发起的', 'Agent J has no record of who started this turn'


def mail_caller_origin(host, peer):
    """The record for the mailbox password's card, which any command on this computer may ask for. None: the owner at their
    own terminal."""
    origin = secret_caller_origin(host, peer)
    if origin is not None:
        return origin
    from . import application_ingress, ctl_auth
    if ctl_auth.has_tty(peer) and ctl_auth.refusal(peer, os.getpid(), host._agent_pids()) is None:
        return None
    agent = getattr(host, 'agent', None)
    guest = descends(peer, anchor(agent)) and application_ingress.guest(agent)
    return _outside(host, *(('别人的消息引出的一轮，不是你发起的', "Someone else's message started this turn, not you") if guest else UNKNOWN))


def _outside(host, zh, en):
    agent, label = getattr(host, 'agent', None), pick(getattr(host, 'lang', 'zh'), zh, en)
    send = getattr(agent, 'cur_send', None)
    return Outside({
        'message_id': None, 'root_message_id': None, 'trigger_message_id': None, 'session': str(host.hist.epoch),
        'channel': 'host', 'time': None, 'sender': label, 'text': label, 'verified': True, 'suspicious': False,
        'history_outside_window': False, 'initiator': '主 Agent J', 'chain': [],
        'task_record': f'host:{host.hist.epoch}:{getattr(send, "turn", None) or getattr(agent, "turn_gen", 0)}'})


def verified_phone_chat(host, peer):
    """(agent, origin) when the running turn is one message from a phone that is still paired."""
    held = scope(host, peer)
    if held is None or held['kind'] != 'agent' or held['send'] is None:
        return None
    send, origin = held['send'], held['origin']
    if (origin.get('channel') != 'phone' or type(getattr(send, 'turn', None)) is not int
            or origin.get('message_id') != send.turn or not feedback_pairing_live(host, send)
            or getattr(send, 'state', None) in ('cancelled', 'failed')):
        return None
    return held['agent'], origin


def unpaired(host, send):
    """The running message came from a phone that was paired then and is not any more."""
    return getattr(send, 'phone_binding', None) is not None and not feedback_pairing_live(host, send)


def feedback_pairing_live(host, send):
    """Recheck any identity pinned at Host's authenticated phone ingress."""
    if not hasattr(send, 'phone_binding'):
        return True
    from .browser_login import RequestPhone
    binding = send.phone_binding
    return isinstance(binding, RequestPhone) and binding.device == send.device and binding.still_paired(host)
