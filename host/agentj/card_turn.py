"""One validity rule for every approval card (0.31.1, chairman 2026-12-05 21:05).

A card belongs to the turn that issued it: the owner's own words that started that turn and the exact command on the
card (input digest, signed envelope). For an *owner card*, later system / webhook / heartbeat / peer turns and the end of
the issuing turn never void it. Only these do: the command changes (new input = new card), the card expires, the Agent /
conversation / host it was asked in is gone or stopped, or the owner sends a new message that withdraws (`withdraws`).

Owner cards are issued only where the asker is positively identified as the live owner turn (security r3: strict by
default) — the main harness's own permission request with no scope, child or socket caller; a control / elevate socket
caller whose process proof (caller origin) is the live owner message; a Settings-page secret card of the verified paired
owner. Every other card keeps the strict live-turn rule, so a background turn can never borrow a card, and an allow
always resolves only the request that asked (never another command).
"""
from __future__ import annotations

import contextvars
import re

OWNER_TYPES = ('owner_remote', 'owner_terminal', 'owner_channel')

# A withdrawal must be explicit (ADR-1205e). QA r1–r4 found every looser reading voids the owner's own cards in ordinary
# chat (「别停」「那张银行卡取消了」「发错群了，撤回了」「我没说要撤回那张卡」「if it times out, cancel the request」), the
# very complaint this redesign fixes. So the WHOLE message (after an optional name / particle and an optional closed-set
# tail such as 「不要存了」) must be one withdrawal sentence, words adjacent, no filler: 「撤回那张卡」「那个审批不批了」
# 「取消审批」「cancel that request」「Don't approve it」, or only 「撤回」「不批了」. Anything else is not a withdrawal
# — the owner taps 「拒绝」 on the card. Text over 60 characters is never read; no pattern nests a quantifier (security r4
# F-1: no catastrophic backtracking on the owner-message path).
_STRIP = re.compile('[\U0001F000-\U0001FAFF☀-➿️‍「」『』"“”\'`*]')
_DEM = r'(?:这|那|上|刚才那|刚刚那|刚才的|刚刚的)(?:一)?(?:张|个|条)?'
_CARD = r'(?:审批卡|确认卡|卡片?|审批|审批请求|请求)'
_CARD_B = r'(?:审批卡|确认卡|卡片?|审批|审批请求)'      # 「上个请求取消了」 is an HTTP request (QA r4)
_VERB = r'(?:撤回|撤销|作废|取消|拒绝|驳回|不批准?|别批准?|不要批准?|先别批)'
_DONE = r'(?:作废|不要了|取消|撤回|撤销|算了|拒绝|(?:先)?(?:别|不|不要)批(?:准)?)'
_ZH = (rf'(?:{_VERB}(?:掉)?{_DEM}{_CARD}|把?{_DEM}{_CARD_B}(?:就|也|我)?{_DONE}|(?:撤回|撤销|取消|拒绝)(?:卡片|审批|审批卡|审批请求)'
       rf'|审批(?:撤回|撤销|取消|作废)|撤回|撤销|不批|别批|先别批|不要批|不批准)(?:吧|了|啦|掉)?(?:吧|啦)?')
_EN = (r'(?:please\s)?(?:(?:cancel|withdraw|revoke|reject|deny|scrap)\s(?:that|this|the|my|your)\s(?:last\s|pending\s)?'
       r'(?:approval\s)?(?:card|request|approval)|(?:don.?t|do\snot)\sapprove\s(?:it|this|that|the\scard|the\srequest)'
       r'|withdraw|revoke)(?:\splease)?')
_LEAD = r'(?:(?:agent\sj|那就|那|还是|算了|好吧|好的|不好意思|哦|嗯|actually|ok|okay|sorry)[,，、\s]*)?'
_TAIL = (r'(?:[,，、;；.。!！\s]+(?:(?:先|就|也)?(?:别|不要|不用)(?:改|存|保存|发|关|开|动|执行|装|删|弄)(?:了|吧)?'
         r'|谢谢|thanks|thank\syou|i\schanged\smy\smind|改主意了))?')
_WHOLE = re.compile(rf'{_LEAD}(?:{_ZH}|{_EN}){_TAIL}[,，、;；.。!！\s]*', re.I)


def withdraws(text) -> bool:
    """True only when the whole message is one explicit withdrawal of the card (see above); unsure is False."""
    if not isinstance(text, str) or len(text) > 60:
        return False
    t = re.sub(r'\s+', ' ', _STRIP.sub('', text)).strip()
    return bool(t) and _WHOLE.fullmatch(t) is not None


_UNKNOWN = object()     # the live authority could not be read: a strict card that can never be approved
HOSTED = object()       # R-0087 held-notify card: not owner, no turn


def _authority(host):
    try:
        return host._approval_live_authority()
    except (TypeError, ValueError, AttributeError, KeyError, OSError):
        return _UNKNOWN


class Issued:
    __slots__ = ('host', 'agent', 'epoch', 'task_epoch', 'kind', 'dir', 'owner', 'revoked', 'strict')

    def __init__(self, host, owner):
        self.host, self.agent, self.epoch = host, host.agent, str(host.hist.epoch)
        self.task_epoch = host.__dict__.get('task_epoch')
        self.kind, self.dir = getattr(host.agent, 'kind', None), (host.agent_cfg or {}).get('dir')
        self.owner, self.revoked = bool(owner), revocations(host)
        self.strict = None if owner else _authority(host)


def owner_source(origin, typed=None) -> bool:
    """The origin is the owner's own verified words (host-held snapshot; never a tool field), not quoted material."""
    return (isinstance(origin, dict) and origin.get('verified') is True and origin.get('suspicious') is not True
            and (typed is None or (typed.get('type') in OWNER_TYPES and typed.get('trust') == 'owner')))


# Set only where a socket proved its caller's process (serve.on_ctl caller_origin, elevate chat / probe / caller origin):
# (host, task_record of the proven origin, the exact `approval_review.ORIGIN` object of that request). Capture checks the
# record is still the live owner record (a context copied into a later turn never counts, security r3 M-1) and that the
# request's ORIGIN is still that very object with no child / peer scope on top (security r4 F-3).
VERIFIED = contextvars.ContextVar('card_turn_verified_caller', default=None)


def verified(host, origin):
    """Mark this request context as a proven caller of `origin` (returns the reset token, or None when not proven)."""
    if isinstance(origin, dict) and origin.get('verified') is True and isinstance(origin.get('task_record'), str):
        return VERIFIED.set((host, origin['task_record'], origin))
    return None


def _no_child(host) -> bool:
    """No Claude Task child, Codex child pin or shared-session child request is on this context (security r4 F-3)."""
    from . import claude_children, codex_children, provenance
    return (claude_children.request(host) is None and codex_children._ACTIVE.get() is None
            and provenance._shared_child(getattr(host, 'agent', None)) is provenance._UNSET)


def _delivered(host) -> bool:
    """Shared session: the phone message the label comes from has reached the native session, and the session is not
    marked untrusted (security r4 F-2, the same proof as approval_material's native_delivery_unproven)."""
    from . import provenance
    agent = getattr(host, 'agent', None)
    if isinstance(getattr(agent, 'session', None), dict) and getattr(agent, 'phone_turn', False) \
            and not getattr(agent, 'phone_seen', False):
        return False
    return not provenance.untrusted_turn(agent)


def _no_scope(host) -> bool:
    """The main harness asking for itself: no socket frame, no origin_scope (children / peers / brokers / terminals), no
    scheduled-task scope, no independent or same-host request (security r3 M-2 / L-1)."""
    from . import application_ingress, approval_review, provenance
    return (application_ingress._CURRENT.get() is None and approval_review.ORIGIN.get() is None
            and provenance.task_scope() is None and provenance._REQUEST.get() is provenance._UNSET)


def _settings_owner(origin, typed) -> bool:
    """A secret card the owner opened on a live paired Settings page (elevate._request: host-built settings_origin,
    scoped only after the paired creator is verified as the owner). No chat turn: it is the owner's own card."""
    return (isinstance(origin, dict) and isinstance(typed, dict) and origin.get('verified') is True
            and origin.get('suspicious') is not True and isinstance(origin.get('settings_page'), (tuple, list))
            and [c.get('kind') if isinstance(c, dict) else None for c in origin.get('chain') or ()] == ['settings']
            and typed.get('type') == 'settings' and typed.get('trust') == 'host' and typed.get('owner_dispatch') is True)


def live_record(host):
    """The main thread's live turn record, outside every scope (scheduled task, child/peer origin_scope, independent or
    same-host request): a request is the owner's only when its own origin *is* this record (security r2 M1)."""
    from . import approval_offlist, approval_review
    ctx = contextvars.Context()
    return ctx.run(approval_review.source, host), ctx.run(approval_offlist.source, host)


def capture(host, origin=None, typed=None, *, owner=None, harness=False, hosted=False) -> Issued:
    """One owner decision for every card, strict by default: the request's own host-held origin must be the live owner
    message record (same `message:` record, no chain on either side), *and* the asker is positively identified — the main
    harness's own permission request (`harness=True`, no scope) or a socket caller proven by its process (`VERIFIED`)
    for that same record. A verified paired owner's Settings-page secret card is an owner card. `owner=` is only the
    sealed-pickup rule (owner delivery)."""
    try:
        if hosted:
            host._task_id()
            issued = Issued(host, False)
            issued.strict = HOSTED
            return issued
        return _capture(host, origin, typed, owner, harness)
    except (TypeError, ValueError, AttributeError, KeyError, OSError):
        dead = Issued.__new__(Issued)                 # unreadable host state: a card that can never be approved
        for k in Issued.__slots__:
            setattr(dead, k, None)
        dead.owner, dead.strict = False, _UNKNOWN
        return dead


def _capture(host, origin, typed, owner, harness):
    from . import approval_offlist, approval_review
    host._task_id()                                   # pin the task epoch before it is read
    if owner is None:
        origin = approval_review.snapshot(host) if origin is None else origin
        typed = approval_offlist.source(host) if typed is None else typed
        try:
            live_origin, live_typed = live_record(host)
        except (AttributeError, TypeError, ValueError, KeyError):
            live_origin, live_typed = None, None
        record = origin.get('task_record') if isinstance(origin, dict) else None
        live_rec = live_origin.get('task_record') if isinstance(live_origin, dict) else None
        same = bool(owner_source(origin, typed) and owner_source(live_origin, live_typed)
                    and isinstance(record, str) and record.startswith('message:') and record == live_rec
                    and not origin.get('chain') and not live_origin.get('chain'))
        proven = VERIFIED.get()
        owner = _settings_owner(origin, typed) or bool(
            same and _no_child(host)
            and ((harness and _no_scope(host) and _delivered(host))
                 or (isinstance(proven, tuple) and proven[0] is host and proven[1] == record
                     and approval_review.ORIGIN.get() is proven[2])))
    return Issued(host, owner)


def live(host, issued, *, questioned=False, child=None) -> bool:
    """The card's issuing turn still stands. Deadline, signature, UV and input digest stay with each controller."""
    if (type(issued) is not Issued or issued.host is not host or host.agent is not issued.agent
            or str(host.hist.epoch) != issued.epoch or host.__dict__.get('task_epoch') != issued.task_epoch
            or getattr(host.agent, 'kind', None) != issued.kind or (host.agent_cfg or {}).get('dir') != issued.dir
            or host.stopped() or host.stopping.is_set()):
        return False
    if child is not None:
        from . import claude_children
        return (type(child) is claude_children.Request and child.roster.agent is issued.agent
                and child.child is not None and type(child.launch) is claude_children.Launch
                and child.live() and revocations(host) == issued.revoked)
    if issued.owner:
        return revocations(host) == issued.revoked
    return issued.strict is not _UNKNOWN and (questioned or issued.strict is HOSTED or _authority(host) == issued.strict)


def revocations(host) -> int:
    return host.__dict__.get('_card_revocations', 0)


def owner_said(host, text) -> bool:
    """A new message in the owner's own words that withdraws: every earlier owner card ends (a deny, never a grant)."""
    if not withdraws(text):
        return False
    host._card_revocations = revocations(host) + 1
    for a in list((getattr(host, 'asks', None) or {}).values()):
        fut = getattr(a, 'fut', None)
        issued = getattr(a, 'card_issued', None)
        if issued is not None and issued.owner and fut is not None and not fut.done() and not live(host, issued):
            a.withdrawn = 'owner_withdrew'
            fut.set_result(('deny', None, None, None))
    return True
