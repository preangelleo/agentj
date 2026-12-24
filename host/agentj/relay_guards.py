"""P410 local request lifecycle. Metadata only; no retries or automatic execution.
Envelope is authenticated by PeerNet, not a claim to owner authority. Legacy messages
start a chain at the immediate sender. Replies keep the envelope but are never tasks.
"""
from __future__ import annotations

import re
import secrets

HEX = re.compile(r'[0-9a-f]{32}')
FINAL = {'done', 'released', 'expired', 'cancelled', 'loop', 'hops', 'rate', 'shape', 'blocked'}
ADMISSION = {'admission_filter', 'admission_error', 'admission_secret_scan', 'relationship', 'queue_full', 'handoff_unknown',
             'action_nonce', 'action_capacity', 'durability', 'main_unavailable', 'submit_failed', 'task_plan', 'quota', 'delivery_guard', 'admission_interrupted'}
REASONS = {
    'loop': ('这条转交绕回了原来的 Agent J 主机，已停止。', 'This request came back to its starting computer and was stopped.'),
    'hops': ('这条请求已转交超过 4 次，已停止。', 'This request was handed on more than 4 times and was stopped.'),
    'rate': ('这位好友发得太快，请等一分钟再试。', 'This friend is sending too quickly. Try again in a minute.'),
    'shape': ('转交信息不完整，已停止，请重新发起。', 'The handover details are incomplete. Start a new request.'),
    'released': ('对方认领后一直没回复，已释放请求；可以重新派或取消。已开始的工作可能仍在运行，请先核实，避免重复。', 'No reply after the request was claimed. It is released; you can reassign or cancel. Work may still be running: check first to avoid duplicates.'),
    'expired': ('请求一直没人认领，已过期；可以重新派或取消。', 'Nobody claimed this request before it expired. You can reassign or cancel.'),
    'cancelled': ('请求已取消，没有自动重派。', 'The request was cancelled. It was not automatically reassigned.'),
}


def message(reason, lang):
    return REASONS[reason][lang != 'zh']


def diagnostic(fid, mid, state, reason, lang):
    zh = lang == 'zh'
    if reason == 'durability_unconfirmed':
        text = '持久化未确认，请先核实，勿重发。' if zh else 'Persistence unconfirmed. Check before resending.'
    elif state == 'claimed':
        text = '请求已认领，请先核实接收设备，避免重复执行。' if zh else 'Claimed. Check the receiving device before resending.'
    elif state == 'pending':
        text = '请求已保留，等待主 Agent 恢复，无需重发。' if zh else 'Saved; waiting for the main Agent. No resend needed.'
    elif reason == 'admission_secret_scan':
        text = ('本机隐私检查暂不可用，报告尚未交给主 Agent；检查恢复后请重新发送。' if zh else
                'The local privacy check is unavailable. The report was not handed to the main Agent; resend after it recovers.')
    elif reason == 'queue_full':
        text = '等待队列已满，请稍后重新发送。' if zh else 'The waiting queue is full. Send again later.'
    else:
        text = '请求未交给主 Agent，请核对原因后重新发起。' if zh else 'Not handed to the main Agent. Check the reason before resending.'
    return f'{fid} · {mid}: {text} ({reason})'


class RelayGuards:
    def __init__(self, svc):
        self.svc, self.store = svc, svc.store

    def envelope(self, value):
        from .peer import parse_id
        if not isinstance(value, dict) or set(value) != {'chain', 'origin', 'hops'}:
            return None
        chain, origin, hops = value.get('chain'), value.get('origin'), value.get('hops')
        if (not isinstance(chain, str) or not HEX.fullmatch(chain) or not isinstance(origin, str)
                or parse_id(origin) != origin or type(hops) is not int or not 1 <= hops <= 255):
            return None
        return dict(value)

    def outgoing(self, incoming=None):
        src = self.envelope(incoming)
        return {**src, 'hops': src['hops'] + 1} if src else {
            'chain': secrets.token_hex(16), 'origin': self.svc.keys.id, 'hops': 1}

    def rows(self):
        return self.store._read('relay-requests.json', {})

    @staticmethod
    def key(fid, mid, direction='in'):
        return f'{direction}:{fid}:{mid}'

    def row(self, fid, mid, direction='in'):
        return self.rows().get(self.key(fid, mid, direction))

    def remember(self, fid, m, direction='in'):
        key = self.key(fid, m['mid'], direction)
        with self.store._edit('relay-requests.json', {}) as d:
            if key not in d:
                # Keep tombstones for transport dedup. Bounded to the newest 8192 requests.
                while len(d) >= 8192:
                    terminal = next((k for k, r in d.items() if r['state'] in FINAL), None)
                    if terminal is None:
                        return False
                    del d[terminal]
                d[key] = {'friend': fid, 'mid': m['mid'], 'thread': m['thread'], 'relay': m['relay'],
                          'created': self.svc.clock(), 'state': 'pending', 'direction': direction}
                from . import upgrade_friend
                if (upgrade_friend.requested_version(m.get('text')) and self.svc.same_owner.active(fid)
                        and not m.get('irt') and not m.get('end')):
                    d[key]['target_upgrade'] = True
        return True

    def receipt(self, fid, mid, state):
        row = self.row(fid, mid) or {}
        reason = row.get('reason')
        self.svc._send(fid, {'t': 'relay_state', 'mid': mid, 'state': state,
                             **({'upgrade_pending': True} if state == 'claimed' and row.get('target_upgrade')
                                and row.get('upgrade_claimed') is None else {}),
                             **({'target_upgrade': True} if state == 'claimed' and row.get('upgrade_claimed') is not None else {}),
                             **({'why': reason} if isinstance(reason, str) and reason in ADMISSION else {})})
        # Stop the transport retry too. The richer state is an app receipt.
        self.svc._send(fid, {'t': 'pack', 'mid': mid, 's': 'got'})

    def state(self, fid, mid, state, direction='in'):
        changed = False
        with self.store._edit('relay-requests.json', {}) as d:
            r = d.get(self.key(fid, mid, direction))
            if r and r['state'] not in FINAL and r['state'] != state and not (r['state'] == 'claimed' and state == 'pending'):
                r['state'] = state
                r['updated'] = self.svc.clock()
                if state == 'claimed':
                    r['claimed'] = self.svc.clock()
                changed = True
        if changed:
            if direction == 'out' and state in FINAL:
                cancel = getattr(self.svc.net, 'cancel_message', None)
                if callable(cancel):
                    cancel(fid, mid)
            if direction == 'in' and state in ('released', 'expired', 'cancelled'):
                for ask in list(self.svc.asks.values()):
                    if ask.data.get('friend') == fid and ask.data.get('mid') == mid:
                        self.svc._decided(ask, 'deny', state)
            self.store.hist_set_status(fid, mid, state)
            if state in REASONS:
                name = self.store.name_of(fid)
                items, _ = self.store.hist_page(fid, n=500)
                text = next((x.get('text', '') for x in items if x.get('mid') == mid), '')
                from . import privacy
                summary = privacy.owner_text(text).replace('\n', ' ')[:80]
                self.svc.notice(f'{name} · {mid} · {summary}: ' + message(state, self.svc.lang))
            self.svc.changed(fid)
        return changed

    def block(self, fid, mid, reason, *, retry=False):
        # Local fixed codes only; never persist a peer reason or exception/body.
        if reason not in ADMISSION:
            raise ValueError('invalid admission reason')
        with self.store._edit('relay-requests.json', {}) as rows:
            row = rows.get(self.key(fid, mid))
            if not row or row['state'] not in ('pending', 'claimed') or row.get('reply_state') in ('sending', 'unknown', 'done'):
                return False
            row['reason'] = reason
            row['updated'] = self.svc.clock()
            claimed = row['state'] == 'claimed'
        if claimed:
            self.svc.notice(diagnostic(fid, mid, 'claimed', reason, self.svc.lang))
            return False
        state = 'pending' if retry else 'blocked'
        if retry or self.state(fid, mid, state):
            import asyncio
            from . import diskq
            if diskq.on_loop():
                job = asyncio.create_task(self.blocked_notice(fid, mid, state, reason))
                self.svc.jobs.add(job)
                job.add_done_callback(self.svc.jobs.discard)
            else:
                self.publish_block(fid, mid, state, reason, diskq.flush())
        return False

    async def blocked_notice(self, fid, mid, state, reason):
        from . import diskq
        self.publish_block(fid, mid, state, reason, await diskq.aflush())

    def publish_block(self, fid, mid, state, reason, durable):
        row = self.row(fid, mid) or {}
        if row.get('state') != state or row.get('reason') != reason:
            return  # Another transition owns its own receipt; never publish stale state.
        if not durable:
            self.svc.notice(diagnostic(fid, mid, state, 'durability_unconfirmed', self.svc.lang))
            return
        if callable(getattr(self.svc, '_send', None)):
            self.receipt(fid, mid, state)
        if state == 'blocked' and callable(getattr(self.svc, '_finish', None)):
            self.svc._finish(fid, mid, state)
        self.svc.notice(diagnostic(fid, mid, state, reason, self.svc.lang))

    def accept(self, fid, m):
        old = self.row(fid, m['mid'])
        if old:
            self.receipt(fid, m['mid'], old['state'])
            return False
        env = self.envelope(m.get('relay')) if 'relay' in m else self.outgoing()
        if 'relay' not in m:  # old sender: use its pinned ID, not our own
            env['origin'] = fid
        m['relay'] = env
        reason = 'shape' if env is None else 'hops' if env['hops'] > 4 else None
        if env and not (m.get('irt') or m.get('end')):
            # An ID generated here must never return as a new task, even if origin is changed.
            known = any(r['relay'] and r['relay']['chain'] == env['chain'] and
                        r['direction'] == 'out' and r['relay']['origin'] == self.svc.keys.id for r in self.rows().values())
            if env['origin'] == self.svc.keys.id or known:
                reason = 'loop'
        with self.store._edit('relay-rate.json', {}) as d:
            times = [t for t in d.get(fid, []) if t > self.svc.clock() - 60]
            if len(times) >= self.store.settings()['relay_per_minute']:
                reason = reason or 'rate'
            else:
                times.append(self.svc.clock())
            d[fid] = times
        if reason:
            # Invalid metadata isn't persisted; a fixed reason is safe for both owners.
            self.svc.notice(message(reason, self.svc.lang))
            self.receipt(fid, m['mid'], reason)
            self.svc.log('peer_relay', result=reason)
            return False
        if m.get("irt"):
            original = self.row(fid, m["irt"], "out")
            if original and original["relay"] == env and self.state(fid, m["irt"], "done", "out"):
                self.store.hist_set_status(fid, m["irt"], "replied")   # the answer says so: its receipt can be lost with a session
        if not (m.get('irt') or m.get('end')):
            if not self.remember(fid, m):
                self.receipt(fid, m['mid'], 'rate')
                return False
        return True

    def claim(self, fid, m):
        self.sweep()
        if m.get('irt') or m.get('end'):
            return True
        if not self.row(fid, m['mid']):
            # Direct local calls (including old question cards) use the same checks.
            if not self.accept(fid, m):
                return False
        r = self.row(fid, m['mid'])
        if not r or r['state'] != 'pending':
            return False
        self.state(fid, m['mid'], 'claimed')
        self.receipt(fid, m['mid'], 'claimed')
        return True

    async def begin_reply(self, fid, mid, *, report=False, retry_unknown=False, claim=None, upgrade_mid=None):
        """Durable CAS shared by old question approval and explicit report reply.

        The transport lifecycle may already be claimed. reply_state is a separate
        one-shot latch; a report may follow an automatic reply, but cannot repeat an owner reply.
        A crash or ambiguous send never automatically retries; startup marks it unknown.
        """
        from . import diskq
        with self.store._edit('relay-requests.json', {}) as d:
            row = d.get(self.key(fid, mid))
            if (not row or row.get('state') in (FINAL - ({'done'} if report else set()))
                    or row.get('reply_state', 'pending') not in ({'pending', 'unknown'} if report and retry_unknown else {'pending'})):
                self.svc.notice('这条消息已处理，请勿重复回复。' if self.svc.lang == 'zh'
                                else 'This message has already been handled. Do not reply again.')
                return False
            if upgrade_mid is not None:
                if not row.get('target_upgrade') or row.get('upgrade_reply_mid', upgrade_mid) != upgrade_mid:
                    return False
                row['upgrade_reply_mid'] = upgrade_mid
            row['reply_state'] = 'sending'
            if claim is not None:row['reply_claim'] = claim
        if await diskq.aflush():
            return True
        await self.release_reply(fid, mid, 'durability', claim=claim)
        return False

    def owns_reply(self, fid, mid, claim):
        row=self.row(fid,mid)
        return bool(claim and row and row.get('state') not in FINAL
                    and row.get('reply_state')=='sending' and row.get('reply_claim')==claim)

    async def release_reply(self, fid, mid, reason, *, claim=None):
        """Only a caller that knows transport was not accepted may release its latch."""
        from . import diskq
        with self.store._edit('relay-requests.json', {}) as d:
            row = d.get(self.key(fid, mid))
            if claim is not None and (not row or row.get('reply_claim') != claim or row.get('state') in FINAL):return False
            if row and row.get('reply_state') == 'sending':
                row.update(reply_state='pending', reply_reason=reason)
                if claim is not None:row.pop('reply_claim',None)
        self.svc.log('peer_reply', result='pending', reason=reason)
        return await diskq.aflush()

    def recover_replies(self):
        """Called once at service startup, before accepting any owner actions."""
        with self.store._edit('relay-requests.json', {}) as d:
            for row in d.values():
                if row.get('reply_state') == 'sending' and row.get('upgrade_reply_mid'):
                    # Retrying this exact outgoing mid is idempotent in PeerNet and at the recipient.
                    row.update(reply_state='pending', reply_reason='restart')
                    row.pop('reply_claim', None)
                elif row.get('reply_state') == 'sending':
                    row.update(reply_state='unknown', reply_reason='restart')
                    self.svc.log('peer_reply', result='unknown', reason='restart')

    async def finish_reply(self, fid, mid, *, claim=None):
        from . import diskq
        with self.store._edit('relay-requests.json', {}) as d:
            row = d.get(self.key(fid, mid))
            if claim is not None and (not row or row.get('reply_claim') != claim or row.get('state') in FINAL):return False
            if row and row.get('reply_state') == 'sending':
                row['reply_state'] = 'done'
                if claim is not None:row.pop('reply_claim',None)
        return await diskq.aflush()

    def complete(self, fid, mid):
        if self.state(fid, mid, 'done'):
            self.receipt(fid, mid, 'done')

    def receive(self, fid, obj):
        mid, state = obj.get('mid'), obj.get('state')
        if not isinstance(mid, str) or not isinstance(state, str) or state not in FINAL | {'claimed', 'pending'}:
            return
        prior = self.row(fid, mid, 'out')
        if not prior or prior.get('state') in FINAL or (prior.get('state') == 'claimed' and state == 'pending'):
            return
        bound = obj.get('target_upgrade') is True
        if state == 'claimed' and (bound or obj.get('upgrade_pending') is True) and self.svc.same_owner.active(fid):
            with self.store._edit('relay-requests.json', {}) as rows:
                lease = rows[self.key(fid, mid, 'out')]
                lease['target_upgrade'] = True  # hold the original claim while the addressed receiver binds the offer
                if bound:
                    lease.setdefault('upgrade_claimed', self.svc.clock())
        why = obj.get('why')
        if isinstance(why, str) and why in ADMISSION and (self.row(fid, mid, 'out') or {}).get('state') not in FINAL and self.row(fid, mid, 'out').get('reason') != why:
            with self.store._edit('relay-requests.json', {}) as rows:
                rows[self.key(fid, mid, 'out')]['reason'] = why
            self.svc.notice(diagnostic(fid, mid, state, why, self.svc.lang))
        self.state(fid, mid, state, 'out')

    def sweep(self):
        cfg, now = self.store.settings(), self.svc.clock()
        for r in self.rows().values():
            state = r['state']
            if state not in ('pending', 'claimed') or r.get('reply_state') in ('sending', 'unknown'):
                continue
            if state == 'pending' and r['direction'] == 'in' and not self.svc.same_owner.active(r['friend']):
                # #419: a same-owner request whose link is no longer active must not age into a silent 'expired'
                # ("nobody claimed") — it was never handed to the main Agent because the link ended.
                relation = self.svc.same_owner.row(r['friend'])
                # queue = same-owner only; forwarded also holds owner-approved handovers of plain friends (no link token)
                if r['mid'] in relation.get('queue', {}) or (relation.get('token') and r['mid'] in relation.get('forwarded', [])):
                    self.block(r['friend'], r['mid'], 'relationship')
                    continue
            if state == 'pending' and self.svc.same_owner.active(r['friend']):
                relation = self.svc.same_owner.row(r['friend'])
                if r['direction'] == 'out' or r['mid'] in relation.get('queue', {}):
                    continue
                if r['mid'] in relation.get('forwarded', []):
                    self.block(r['friend'], r['mid'], 'handoff_unknown')
                    continue
                if now >= r['created'] + cfg['relay_pending_seconds']:
                    self.block(r['friend'], r['mid'], 'admission_interrupted')
                    continue
            duration = cfg['relay_claim_seconds'] if state == 'claimed' else cfg['relay_pending_seconds']
            started = r.get('claimed', r['created'])
            if state == 'claimed' and r.get('target_upgrade'):
                started = max(started, r.get('upgrade_claimed', started))
                from .upgrade_friend import CLAIM_SECONDS
                duration = max(duration, CLAIM_SECONDS)
            if now < started + duration:
                continue
            end = 'released' if state == 'claimed' else 'expired'
            if self.state(r['friend'], r['mid'], end, r['direction']) and r['direction'] == 'in':
                self.receipt(r['friend'], r['mid'], end)
            elif r['direction'] == 'out':
                self.svc._send(r['friend'], {'t': 'relay_cancel', 'mid': r['mid']})
        # Never submit, replay, or kill a running task here.


def requests(store):
    """Read-only bounded lifecycle projection; no text, names, proofs or queue payloads."""
    relations = store._read('same-owner.json', {})
    result = []
    for row in store._read('relay-requests.json', {}).values():
        state = row.get('state')
        queued = row.get('mid') in relations.get(row.get('friend'), {}).get('queue', {})
        stage = ('answered' if state == 'done' else 'claimed' if state == 'claimed' else
                 'submitted' if state == 'pending' and queued and row.get('submitted') else
                 'queued' if state == 'pending' and queued else 'received' if state == 'pending' else 'failed')
        result.append({**{k: row.get(k) for k in ('friend', 'mid', 'direction', 'created', 'updated', 'claimed', 'state')},
                       'stage': stage, 'reason': row.get('reason') if isinstance(row.get('reason'), str) and row['reason'] in ADMISSION else None,
                       'reply_state': row.get('reply_state', 'pending')})
    return {'ok': True, 'requests': result}
