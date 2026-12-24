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
    """0.30.7 (P541 N4b / N5a), 0.31.1: the card's issuing turn (card_turn) stopped standing before the write.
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


def _current_source(host):
    return _current_context(host)[0]


def _context_allows(adapter,host):
    from . import card_turn
    if (host.stopped() or host.agent is not adapter.review_agent
            or str(host.hist.epoch)!=adapter.envelope['session']):return False
    if card_turn.live(host,getattr(adapter,'card_issued',None)):return True
    current=review.digest(_current_source(host))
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


def _shown_source(source):
    """What the card shows (display only): the recorded message when the host still holds it, else no text at all.

    `approval_material` keeps the message it replaced in `authorization_origin`. The verified / suspicious flags and the
    audit keys stay as recorded: showing the message never restores owner authority.
    """
    source = copy.deepcopy(source)
    if source.get('text') not in (review.NOT_FOUND, review.UNPROVEN):
        return source
    source['text'] = ''
    original = source.get('authorization_origin')
    if (isinstance(original, dict) and type(original.get('message_id')) is int and original.get('text')
            and original.get('session') == source.get('session')):
        source.update({key: copy.deepcopy(original.get(key)) for key in
                       ('message_id', 'trigger_message_id', 'channel', 'sender', 'text', 'time')})
        source['text'] = review.safe_text(source['text'], 1200)
    return source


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
        if tool == 'AdminCommand':
            from . import danger
            self.cats = danger.classify('Bash', {'command': card['cmd']}).cats or ['admin']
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
        if not hasattr(self,'card_issued'):
            from . import card_turn
            # The owner signs this card on a paired remote. Its source is shown, never judged, so a later turn does
            # not void it (vr-cloud-pickup-source-1224); an explicit owner withdrawal does. A Settings-page card keeps
            # its own owner rule (card_turn._settings_owner: the paired page that opened it).
            self.card_issued = card_turn.capture(self.host, self.envelope['source'],
                                                 owner=None if self.card.get('settings_origin') else True)
            self.card_revocations = card_turn.revocations(self.host)
        recorded, source = self.envelope['source'], _shown_source(self.envelope['source'])
        if source.get('text') != recorded.get('text'):
            self.envelope.update(source=source, title=review.safe_text(source['text'].split('\n')[0], 160))
        if self.tool == 'AdminCommand':
            self.envelope['close_intent'] = True
            self.envelope['confirmation_trigger'] = review.safe_text(self.card.get('cmd'), 2000)
        self.envelope['special'] = {'tool': self.tool, 'fields_sha256': self.input_sha}
        if self.tool == 'SecretPickup':
            self.envelope['special']['pickup_uv_allowed'] = True      # kept for earlier pages; no source decides it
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
            if context_ok:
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
        return True
    if adapter.tool == 'SecretPickup':
        return pickup_context_allows(card, host)
    if adapter.tool == 'SecretInput':
        return secret_input_context_allows(card, host)
    return (adapter.card is card and adapter.host is host and not adapter.terminal
            and host.__dict__.get('_approval_special',{}).get(adapter.rid) is adapter
            and _context_allows(adapter,host))


def pickup_context_allows(card, host):
    """The pickup card itself still stands: open, registered, host running, not withdrawn by the owner.

    A sealed pickup is owner delivery, never a grant to a tool or a sender. No source, turn, task or Agent decides it
    (vr-cloud-pickup-source-1224). The deadline, the recipient's unchanged pairing key, the nonce and a fresh
    request-bound UV remain mandatory in Outbox.on_phone / Outbox._check.
    """
    from . import card_turn
    adapter = card.get('review_adapter')
    if adapter is None:
        return True             # no review was attached (same as source_allows); Outbox.add always attaches one
    if adapter.tool != 'SecretPickup':
        return False
    return bool(adapter.card is card and adapter.host is host and not adapter.terminal and not host.stopped()
                and host.__dict__.get('_approval_special', {}).get(adapter.rid) is adapter
                and card_turn.revocations(host) == adapter.card_revocations)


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
    if chat is not None and not chat.valid(host, card):
        return False
    own = bool(adapter.card is card and adapter.host is host
               and (not adapter.terminal or chat is not None and expired and adapter.review_state == 'expired')
               and host.__dict__.get('_approval_special', {}).get(adapter.rid) is adapter)
    return bool(own and _context_allows(adapter, host))
