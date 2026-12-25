"""Exact in-memory owner launch holder; display origins and system labels confer nothing."""
import copy
import contextlib
import contextvars
import asyncio
import time
from pathlib import Path
from . import owner_lineage, provenance

_BOARD=contextvars.ContextVar('native_launch_trust',default=None)


class Launch:
    def __init__(self, agent, origin):
        from .busy_launch import CHAIN_TTL
        self.agent,self.host=agent,agent.host
        self.send=agent.cur_send
        self.source=copy.deepcopy(provenance.turn_source(agent))
        self.other_device=provenance.same_owner_turn(agent)
        if (not self.other_device and (not provenance.is_owner(self.source) or provenance.untrusted_turn(agent))
                or not isinstance(origin,dict) or not origin.get('verified') or origin.get('suspicious')):
            raise ValueError('not original owner launch')
        if (self.other_device or self.source.get('kind')=='phone') and not (agent.phone_turn and agent.phone_seen):raise ValueError('native owner delivery not observed')
        self.origin=copy.deepcopy(origin)
        self.terminal_id=getattr(self.host,'desktop_turn',None)
        if self.send is not None:
            if self.send.approval_origin!=origin:raise ValueError('different launch send')
        elif (self.source!=provenance.terminal() or origin.get('channel')!='terminal'
                or self.host.__dict__.get('_approval_origins',{}).get(self.terminal_id)!=origin):
            raise ValueError('no exact terminal holder')
        self.session={k:(agent.session or {}).get(k) for k in ('sessionId','pid','procStart','pidDomain','cwd')}
        self.transcript=Path(agent.transcript)
        self.state,self.epoch,self.estop=self.host.st,str(self.host.hist.epoch),self.host.estop
        self.identity=(self.host.channel,self.host.kp.pub)
        self.pairing_epoch=getattr(self.host,'_pairing_epoch',None)
        self.device=getattr(self.send,'device',None)
        self.key=self.state.sign_key(self.device) if self.device else None
        if self.other_device:self.device=self.key=None      # its proof is the link, checked in live(); no paired phone key
        if self.device and not self.key:raise ValueError('launch key')
        self.expires=time.monotonic()+CHAIN_TTL
        self.wall = origin['time'] / 1000 + CHAIN_TTL
        if not self.live(agent):raise ValueError('launch identity')

    def live(self,agent=None):
        try:
            if agent is None:
                agent = self.agent
            h=self.host
            original=(self.send is not None and self.send.state not in ('cancelled','failed')
                      and provenance.normalize(self.send.source)==self.source and self.send.approval_origin==self.origin
                      or self.send is None and h.__dict__.get('_approval_origins',{}).get(self.terminal_id)==self.origin)
            if self.other_device and not provenance.same_owner_send(h,self.send):return False   # link removed or renewed
            return (original and agent is self.agent and h.agent is agent and h.st is self.state and not h.stopped()
                and not h.stopping.is_set() and h.estop is self.estop and str(h.hist.epoch)==self.epoch
                and (h.channel,h.kp.pub)==self.identity and time.monotonic()<self.expires and time.time()<self.wall
                and getattr(h,'_pairing_epoch',None)==self.pairing_epoch and not getattr(h,'_unbinding_all',False)
                and {k:(agent.session or {}).get(k) for k in self.session}==self.session
                and Path(agent.transcript)==self.transcript
                and (not self.device or h.st.sign_key(self.device)==self.key))
        except (OSError,ValueError,TypeError,AttributeError):return False


def capture(agent,origin):
    try:return Launch(agent,origin)
    except (OSError,ValueError,TypeError,AttributeError,KeyError):return None


def activate(agent, rows, binding, successful):
    agent._native_owner_launch=None
    if not successful or not rows or agent.__dict__.get('_owner_cancel_overflow'):return
    first=rows[0][0]
    if (type(first) is not Launch or any(type(cap) is not Launch or cap.send is not first.send
            or cap.origin!=first.origin or not cap.live(agent) for cap,_,_ in rows)):return
    agent._native_owner_launch=(binding,tuple(rows))


def current(agent):
    """Return only the exact consumed completion holder, never latest-owner display state."""
    value=getattr(agent,'_native_owner_launch',None)
    try:
        if (agent.__dict__.get('_owner_cancel_overflow') or not value or value[0] is not getattr(agent,'_native_approval_origin',None)
                or provenance.unattended_turn(agent)!='system'):return None
        board=agent.host.busy
        for cap,key,generation in value[1]:
            if (type(cap) is not Launch or not cap.live(agent) or board.launched.get(key) is not False
                    or board.native_starts.get(key,{}).get('generation')!=generation):return None
        return value
    except (AttributeError,TypeError,ValueError):return None


def _call(agent,event):
    import hashlib,json
    if (event.get('agent_id') or event.get('parent_tool_use_id') or event.get('isSidechain') or event.get('session_id')!=(agent.session or {}).get('sessionId')
            or not isinstance(event.get('tool_use_id'),str) or not 1<=len(event['tool_use_id'])<=256):return None
    identity=[event.get('tool_name'),event.get('tool_input'),event.get('cwd',agent.cfg.get('dir')),event.get('prompt_id'),
              {k:(agent.session or {}).get(k) for k in ('sessionId','pid','procStart','pidDomain','cwd')},str(agent.transcript)]
    try:digest=hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    except (TypeError,ValueError):return None
    return ((agent.session['sessionId'],event['tool_use_id']),digest)


def _holds(host,pins):
    """Every link in `pins` is still the one it was. Anything unreadable is not."""
    from .owner_channels import bound
    try:
        return isinstance(pins,(list,tuple)) and all(
            bound(host,p)==p['pin'] if p['k']=='channel' else owner_lineage.live(host,(p,)) for p in pins)
    except (AttributeError,KeyError,TypeError,ValueError,OSError):return False


def links(agent):
    """What the running turn rests on and the owner can take back: their channel's binding, their other device, a webhook of
    theirs. `()` for none, None once one of them is gone. A turn Claude started for finished jobs rests on what they did, also
    while a message waits beside it; what goes on after a turn (`agent.rests_on`), on what that turn did."""
    host,send=getattr(agent,'host',None),getattr(agent,'cur_send',None)
    kept=getattr(agent,'rests_on',()) if send is None or getattr(agent,'native_turn',False) is True else ()
    if not _holds(host,kept):return None
    own=_of_message(host,send) if send is not None else ()
    return None if own is None else [*kept,*(p for p in own if p not in kept)]      # a list, as the disk gives it back


def _of_message(host,send):
    source=provenance.normalize(getattr(send,'source',None))
    if source['kind']=='system':        # the host's own line stays the host's; what it starts rests on the jobs it tells of
        return owner_lineage.load(getattr(send,'lineage',None)) or ()
    if source['kind'] in provenance.BOUND_KINDS and provenance.owner_channel(source) is not None:
        from .owner_channels import bound,still_bound
        if not still_bound(host,send,source):return None
        return ({'k':'channel','kind':source['kind'],'sender':source.get('sender'),'pin':bound(host,source)},)
    if source['kind']=='same_owner':return owner_lineage.of_send(host,send)
    return owner_lineage.of_send(host,send) or () if source['kind']=='hook' else ()


def woken_by(agent,ids):
    """The links of the jobs whose end woke Claude, as noted when they started; None: one is gone, or was then already."""
    starts=getattr(agent.host.busy,'native_starts',{})
    sid=(agent.session or {}).get('sessionId')
    pins=[starts.get(f'shared-{agent.kind}:{sid}:{tid}',{}).get('links',()) for tid in ids]
    if any(p is None for p in pins):return None
    out=[]
    for p in (p for row in pins for p in row):
        if p not in out:out.append(p)
    return out if _holds(agent.host,out) else None


def told_of(agent,ids):
    """What the turn rests on once Claude heard that these jobs of the owner's ended: theirs, and what it rested on already."""
    running=getattr(agent,'cur_send',None) is not None or getattr(agent,'native_turn',False) is True
    kept,more=links(agent) if running else (),woken_by(agent,ids)
    return None if kept is None or more is None else [*kept,*(p for p in more if p not in kept)]


def _not_an_outsiders(agent):
    """What the running turn starts is no outsider's: the host's own turn, or the owner speaks (here, in their own channel, on
    their other device) and nothing from outside was taken into that turn."""
    from .application_ingress import _sandboxed
    return (not provenance.untrusted_turn(agent) or provenance.unattended_turn(agent) in ('system', 'scheduled_task')
            or provenance.owner_speaking(agent) and not _sandboxed(agent))


def before(agent,event,origin):
    call=_call(agent,event)
    if call is None:return
    key,digest=call
    seen=agent.__dict__.setdefault('_owner_background_calls',set())
    pending=agent.__dict__.setdefault('_owner_launch_pending',{})
    if key in seen or key in pending or len(seen)>=4096:return
    from . import continuation
    native=event.get('tool_name') in ('Bash','Agent','Task')
    owner = capture(agent, origin) if native else None
    grant = continuation.Grant(agent, (owner,)) if owner is not None else (
        continuation.permission_grant(agent.host) if native else None)
    pending[key]=(digest,{'origin':copy.deepcopy(origin) if native else None,
                         'owner_launch': owner, 'followup': grant,
                         'trusted': native and _not_an_outsiders(agent)})
    while len(pending)>64:pending.pop(next(iter(pending)))


def after(agent,event,background):
    call=_call(agent,event)
    if call is None:return None
    key,digest=call
    row=agent.__dict__.setdefault('_owner_launch_pending',{}).pop(key,None)
    if background:
        seen=agent.__dict__.setdefault('_owner_background_calls',set())
        if len(seen)<4096:seen.add(key)
    return row[1] if row and row[0]==digest else None


@contextlib.contextmanager
def board_scope(agent,event):
    value=agent.__dict__.pop('_native_launch_decision',None)
    if value is None or value[0] is not event:
        yield;return
    try:task=asyncio.current_task()
    except RuntimeError:task=None
    token=_BOARD.set((agent,task,value[1]))
    try:yield
    finally:_BOARD.reset(token)


def board_trusted(agent):
    value=_BOARD.get()
    try:task=asyncio.current_task()
    except RuntimeError:task=None
    if value is not None and value[0] is agent and value[1] is task:return value[2]
    from .application_ingress import _sandboxed
    from .hook_service import owner_turn
    return (not provenance.untrusted_turn(agent) or provenance.unattended_turn(agent) in ('system','scheduled_task')
            or (owner_turn(agent) or provenance.verified_owner_turn(agent)) and not _sandboxed(agent))
