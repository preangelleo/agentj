"""Host-owned review adapter for independently sealed approval controllers (#541).

This never grants an operation. The original controller retains password, UV,
execution, delivery and timeout ownership; only safe display context is shared.
"""
from __future__ import annotations

import asyncio
import copy
import re
import secrets
import time

from . import approval_review as review, wire


class AuthorityChanged(RuntimeError):
    pass


class ChatExpired(AuthorityChanged):
    """The chat input expired before its destination write."""


class LiveContextMoved(AuthorityChanged):
    """0.30.7 (P541 N4b / N5a): the live task / source pinned when the owner's answer was accepted moved before the write.
    `why` is the typed reason the card ends with (elev_done / secret result / Settings answer): `new_task_during_validation`
    once the value passed its check, `new_task` before any check passed. Never carries a value or a message text."""
    REASONS = ('new_task', 'new_task_during_validation')

    def __init__(self, validated: bool = False):
        super().__init__()
        self.why = self.REASONS[1] if validated else self.REASONS[0]


def _current_context(host):
    # Compare Host-held live origin, not the request worker's frozen contextvars.
    from . import provenance
    tokens=[(review.ORIGIN,review.ORIGIN.set(None)),
            (provenance._REQUEST,provenance._REQUEST.set(provenance._UNSET)),
            (provenance._TASK,provenance._TASK.set(None))]
    try:return review.snapshot(host),host._task_id()
    finally:
        for variable,token in reversed(tokens):variable.reset(token)


def live_context(host):
    """(live task id, digest of the live source) — pinned by Elevator._save across its validation wait."""
    source, task = _current_context(host)
    return task, review.digest(source)


def _current_source(host):
    return _current_context(host)[0]


def _current_task(host):
    return _current_context(host)[1]


def _context_allows(adapter,host):
    if (host.stopped() or host.agent is not adapter.review_agent
            or str(host.hist.epoch)!=adapter.envelope['session']):return False
    current=review.digest(_current_source(host))
    if _current_task(host)==adapter.live_task_id and current==adapter.live_source_digest:return True
    # Only the exact Host outbox object can bridge a question continuation.
    send=getattr(host.agent,'cur_send',None)
    meta=getattr(send,'approval_review',None)
    eid=getattr(adapter,'review_host_event',None)
    item=host.__dict__.get('_approval_event_outbox',{}).get(eid)
    return bool(isinstance(meta,dict) and isinstance(item,dict)
                and meta.get('event_id')==eid and meta.get('id')==adapter.rid
                and meta.get('op')=='question' and item.get('op')=='question'
                and item.get('request_id')==adapter.rid and item.get('turn')==getattr(send,'turn',None)
                and item.get('target')==adapter.review_thread==review.thread_ref(host.agent)
                and item.get('status') in ('queued','acknowledged')
                and current==review.digest(item.get('origin'))==review.digest(adapter.review_origin))


class Adapter:
    def __init__(self, host, card, *, tool, action, fields, render, rotate, finish, refresh, visible=None):
        self.host, self.card = host, card
        self.rid, self.deadline = card['id'], card['deadline']
        self.tool, self.tool_input = tool, {'display_fields': list(fields)}
        if tool == 'SecretInput' and card.get('_chat_input') is not None:
            self.tool_input['operation_sha256'] = card['_chat_operation']
        self.input_sha = review.digest(self.tool_input)
        self.task = self.task_scope = None
        self.summary = '\n'.join(fields)
        self.reason, self.goal_what = action, ''
        self.cats = ['credentials']
        self.only = card.get('only')
        self.fut = card.get('fut') or asyncio.get_running_loop().create_future()
        self.render, self.rotate, self.finish = render, rotate, finish
        self.refresh = refresh
        self.visible = visible or (lambda session: True)
        self.events = {}
        self.terminal = False
        self.rebind('pending')
        host.__dict__.setdefault('_approval_special', {})[self.rid] = self

    def rebind(self, state):
        origin = copy.deepcopy(getattr(self, 'review_origin', None))
        review.bind(self.host, self, origin)
        if not hasattr(self,'live_source_digest'):
            self.live_source_digest=review.digest(_current_source(self.host))
            self.live_task_id=_current_task(self.host)
        if self.tool == 'AdminCommand':
            self.envelope['close_intent'] = True
            self.envelope['confirmation_trigger'] = review.safe_text(self.card.get('cmd'), 2000)
        self.envelope['special'] = {'tool': self.tool, 'fields_sha256': self.input_sha}
        if self.tool == 'SecretPickup':
            source = self.envelope['source']
            self.envelope['special']['pickup_uv_allowed'] = pickup_source_allowed(source)
        self.digest = review.digest(self.envelope)
        self.review_state = self.card['review_state'] = state
        self.card['envelope_sha256'] = self.digest
        self.card['revision'] = self.review_revision
        self.refresh()

    def decorate(self, message):
        return {**message, 'approval_v': 2, 'envelope': copy.deepcopy(self.envelope),
                'envelope_sha256': self.digest, 'revision': self.review_revision,
                'review_state': self.review_state}

    def ended(self, result):
        self.terminal = True
        self.review_state = ('expired' if result in ('expired', 'timeout') else
                             'completed' if result in ('picked', 'saved', 'done') else
                             'unknown' if result == 'unknown' else
                             'denied' if result in ('declined', 'denied') else 'revoked')
        self.card['review_state'] = self.review_state
        if self.card.get('fut') is not self.fut and not self.fut.done():
            self.fut.set_result({'result': result})
        registry = self.host.__dict__.setdefault('_approval_special', {})
        ended = [rid for rid, adapter in registry.items() if adapter.terminal]
        for rid in ended[:-64]:
            registry.pop(rid, None)

    def denied(self):
        if getattr(self, 'deny_event', None):
            return
        self.deny_event = secrets.token_hex(16)
        review.submit_event(self.host, self, 'deny', self.deny_event)

    async def broadcast(self):
        await self.host._send_ready(lambda session: self.render(session) if self.visible(session) else None)

    async def on_phone(self, session, obj):
        from . import approval_trace
        state = self.host.st
        op, eid = obj.get('op'), obj.get('event_id')
        result = {'t': 'approval_review_result', 'id': self.rid, 'op': op, 'ok': False}
        if op in ('dismiss', 'verify_failed') and isinstance(eid, str) and re.fullmatch(r'[A-Za-z0-9_-]{16,80}', eid):
            result['event_id'] = eid
        verified = False

        def observed(outcome):
            if verified and self.host.st is state:
                approval_trace.receipt(state, self.rid, session.device, op, 2, outcome, revision=obj.get('revision'))

        async def refuse(reason):
            observed('expired' if reason == 'expired' else 'refused')
            await self.host.send_app(session, {**result, 'why': reason})
        if not self.visible(session):
            return await refuse('wrong_remote')
        key = self.host.st.sign_key(session.device)
        if self.tool == 'SecretPickup' and self.card.get('pickup_keys', {}).get(session.device) != key:
            return await refuse('wrong_remote')
        try:
            message = review.review_message(self.host.channel, session.device, self.rid, op,
                                            obj.get('revision'), eid, obj.get('envelope_sha256'))
            signature = wire.unb64u(obj.get('sig', ''))
        except (ValueError, TypeError):
            return await refuse('shape')
        if not key or not review.verify(key, signature, message):
            return await refuse('bad_signature')
        verified = True
        event_key = (session.device, eid)
        if event_key in self.events:
            if self.events[event_key]['op'] != op:
                return await refuse('event_conflict')
            observed('replayed')
            return await self.host.send_app(session, self.events[event_key])
        if obj.get('revision') != self.review_revision or obj.get('envelope_sha256') != self.digest:
            return await refuse('stale_revision')
        # Hotfix 2026-11-10: a signed deny only ends the card (never grants), so a card whose turn moved on can still
        # be closed by its owner instead of sitting there blocking a fresh request until it times out.
        context_ok = (pickup_context_allows(self.card, self.host) if self.tool == 'SecretPickup' and op != 'renew'
                      else secret_input_context_allows(self.card, self.host, expired=op == 'renew')
                      if self.tool == 'SecretInput' and (op != 'renew' or self.card.get('_chat_input') is not None)
                      else _context_allows(self,self.host))
        if op != 'deny' and not context_ok:
            return await refuse('authority_changed')
        if op == 'renew':
            if self.review_state != 'expired' or self.card.get('busy') or not self.terminal:
                return await refuse('not_safely_expired')
            if not getattr(self, 'renew_event', None):
                self.renew_event = eid
                review.submit_event(self.host, self, 'renew', eid)
            result.update(ok=True, state='restart_requested', event_id=self.renew_event,
                          why='new_request_required')
        elif self.terminal or self.card.get('busy') or time.monotonic() >= self.deadline:
            return await refuse('expired' if time.monotonic() >= self.deadline else 'gone')
        elif op in ('dismiss', 'verify_failed'):
            if (self.tool != 'AdminCommand' or self.review_state != 'pending'
                    or not self.host._paired_live(session)
                    or (op == 'verify_failed' and not state.passkey_of_device(session.device))):
                return await refuse('gone')
            terminal = 'dismissed' if op == 'dismiss' else 'verification_failed'
            self.finish(terminal)
            result.update(ok=True, event_id=eid, state=terminal)
        elif op == 'deny':
            self.review_device = session.device
            if context_ok:      # security review S2: an out-of-context deny only closes the card; no event into today's history
                self.denied()
            observed('accepted')
            self.finish('declined' if self.tool == 'SecretPickup' else 'denied')
            result.update(ok=True, event_id=eid, state='denied')
        elif op == 'question':
            if self.review_state != 'questioned':
                self.rotate()
                self.rebind('questioned')
                self.question_event = eid
                self.review_device = session.device
                owner_text = review.submit_event(self.host, self, 'question', eid, obj.get('biometric'), session.device)
                self.card['review_detached'] = True
                pause = self.card.get('review_pause')
                if pause is not None and not pause.done():
                    pause.set_result(self.rid)
                await self.host._send_ready(lambda target: {'t': 'approval_questioned', 'id': self.rid,
                    'event_id': eid, 'owner_text': owner_text, 'revision': self.review_revision,
                    'ask': self.render(target)} if self.visible(target) else None)
            result.update(ok=True, event_id=self.question_event, ask=self.render(session))
        elif op == 'reopen':
            self.rotate()
            self.rebind('pending')
            await self.broadcast()
            result.update(ok=True, event_id=eid, ask=self.render(session))
        else:
            return await refuse('shape')
        self.events[event_key] = result
        while len(self.events) > 128:
            self.events.pop(next(iter(self.events)))
        if op != 'deny':
            observed('accepted')
        self.host.st.log('approval_review', id=self.rid, op=op, device=session.device,
                         revision=self.review_revision)
        await self.host.send_app(session, result)


def attach(host, card, **kwargs):
    adapter = Adapter(host, card, **kwargs)
    card['review_adapter'] = adapter
    return adapter


def decorate(card, message):
    adapter = card.get('review_adapter')
    return adapter.decorate(message) if adapter is not None else message


def pending(card):
    return card.get('review_state', 'pending') == 'pending'


def phone_origin(host, session, action, mode=None):
    """Called only after the native signed phone control/UV check; never from an Agent-supplied description."""
    from . import provenance
    live = getattr(host, '_paired_live', None)
    labels = {
        'terminal_login': ('解锁这台遥控器的网页终端，需要确认 Agent J 主机登录密码。',
                           'Unlock the web terminal on this remote using the Agent J host login password.'),
        'terminal_enable': ('启用这台遥控器的网页终端，需要确认 Agent J 主机登录密码。',
                            'Enable the web terminal on this remote using the Agent J host login password.'),
        'vault_share': ('让这台遥控器使用已保存的 Agent J 主机登录密码。',
                        'Let this remote use the saved Agent J host login password.'),
    }
    if action not in labels or not callable(live) or not live(session) or \
            mode is not None and mode not in ('line', 'pty', 'enable'):
        return {}
    text = labels[action][1 if getattr(host, 'lang', 'zh') == 'en' else 0]
    turn = host.hist_add({'k': 'phone', 'dev': session.device, 'name': '你', 'text': text}, '', 'done')
    origin = review.remember(host, turn, provenance.phone())
    origin['owner_action'] = {'action': action, 'device': session.device,
                              **({'mode': mode} if mode is not None else {})}
    return origin


def source_allows(card,host):
    adapter=card.get('review_adapter')
    if adapter is None:
        return True  # non-review legacy controller retains its own independent authority checks
    source=adapter.envelope['source']
    if adapter.tool == 'SecretPickup':
        return pickup_context_allows(card, host)
    if adapter.tool == 'SecretInput':
        return secret_input_context_allows(card, host)
    return (adapter.card is card and adapter.host is host and not adapter.terminal
            and host.__dict__.get('_approval_special',{}).get(adapter.rid) is adapter
            and _context_allows(adapter,host))


def pickup_context_allows(card, host):
    """A sealed pickup is owner delivery, never a grant to a tool or an external sender.

    Unknown provenance is shown honestly. Fresh request-bound UV and the original
    recipient's unchanged approval key remain mandatory in Outbox._check.
    """
    adapter = card.get('review_adapter')
    if adapter is None or adapter.tool != 'SecretPickup':
        return False
    source = adapter.envelope['source']
    owner_or_unknown = pickup_source_allowed(source)
    return bool(owner_or_unknown and adapter.card is card and adapter.host is host and not adapter.terminal
                and host.__dict__.get('_approval_special', {}).get(adapter.rid) is adapter
                and not host.stopped() and host.agent is adapter.review_agent
                and str(host.hist.epoch) == adapter.envelope['session'])


def secret_input_context_allows(card, host, *, expired=False):
    """Hotfix 2026-11-10 (STARAY / chairman 12:52): a secret-input card is owner delivery into a pinned destination.

    `agentj secret request` waits 100 s and then tells the Agent the card stays valid for its whole TTL; binding it to
    the live turn/source digest refused every save made after that turn ended (shown as 「主机没有收下」). Like a
    sealed pickup, the card's own identity, the same Agent and history session and the paired signature (+ Face ID
    when required, checked in Elevator._check) decide; the turn that asked is not required to still be running.
    The source label stays displayed as captured and never grants anything.
    """
    adapter = card.get('review_adapter')
    if adapter is None or adapter.tool != 'SecretInput' or card.get('kind') != 'secret':
        return False
    chat = card.get('_chat_input')
    source = adapter.envelope['source']
    if chat is not None and not (chat.valid(host, card) and source.get('channel') == 'phone'
            and source.get('message_id') == chat.message and source.get('verified') is True and not source.get('suspicious')):
        return False
    own = bool(adapter.card is card and adapter.host is host
               and (not adapter.terminal or chat is not None and expired and adapter.review_state == 'expired')
               and host.__dict__.get('_approval_special', {}).get(adapter.rid) is adapter)
    if source.get('verified') is not True or source.get('suspicious') is True:
        # Security review R1: a card raised by an unverified / external turn keeps the live-turn rule — it must never
        # outlive that turn into the owner's next one, where an Agent-chosen destination / verify URL could be mistaken
        # for the owner's own request. (Host-held snapshot; the Agent cannot set `verified`.)
        return bool(own and _context_allows(adapter, host))
    return bool(own and not host.stopped() and host.agent is adapter.review_agent
                and str(host.hist.epoch) == adapter.envelope['session'])


def pickup_source_allowed(source):
    """Allow verified owner origins and genuinely unknown provenance to reach the UV check."""
    if source.get('role') in ('unknown_external', 'external_advice') or any(source.get(key) for key in (
            'material_unknown', 'material_ref', 'trigger_record', 'external_message_id', 'authorization_origin')):
        return False
    if source.get('verified') is True and source.get('suspicious') is not True:
        return True
    root = source.get('root') or {}
    return (source.get('channel') == 'unknown'
            and source.get('message_id') is None
            and source.get('root_message_id') is None
            and source.get('trigger_message_id') is None
            and root.get('channel') in (None, 'unknown')
            and root.get('message_id') is None)
