"""P490. Durable, public credential tombstones; no private credential material.

The journal is written before removing allowlist entries. Every allowlist read filters it,
so a crash between those writes fails closed. Only signed snapshots may advance it.
"""
from __future__ import annotations
import hashlib
import json
import os
import re
import time
import uuid
from . import cloud, diskq, notices, wire
from .state_present import _present

CONTEXT = 'agentj-credential-revoke-v1'
POLL_CONTEXT = 'agentj-credential-revoke-poll-v1'
HEX = re.compile(r'[0-9a-f]{64}')
TARGET = re.compile(r'[a-z0-9.-]{1,253}:[0-9a-f]{64}')
MAX_TARGETS = 256
MAX_JOURNAL = 128000
NEW_BINDING_ROOM = MAX_TARGETS*85 + 8192     # journal bytes a new binding needs: all it can revoke, and `devices`
MAX_BINDINGS = 64
SYNC_TIMEOUT = 12.0
SEQ_ROOM = 10000     # poll sequences per write of their file
# a verified list that the journal cannot take on: `keep_out` has removed whoever it revokes
REFUSED_LIST = ('revocation_unowned', 'revocation_capacity', 'revocation_regression', 'revocation_epoch', 'revocation_binding')


class NotBound(ValueError):
    """The cloud says that this host is in no account any more."""

def target(pk):
    return pk.get('rp','m.agentj.app')+':'+fingerprint(pk['id'])


def credential_id(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 1400:
        raise ValueError('credential_id')
    if re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', value):
        return wire.b64u(uuid.UUID(value).bytes)
    if not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', value):
        raise ValueError('credential_id')
    raw = wire.unb64u(value.rstrip('='))
    if not raw or len(raw) > 1024:
        raise ValueError('credential_id')
    return wire.b64u(raw)


def fingerprint(value):
    return hashlib.sha256(wire.unb64u(credential_id(value))).hexdigest()


def read(st):
    p = st.root / 'credential_revocations.json'
    if not _present(p):
        return {'epoch': 0, 'fingerprints': [], 'devices': []}
    if p.stat().st_size > MAX_JOURNAL:
        raise ValueError('revocation_journal')
    j = json.loads(p.read_text())
    if (not isinstance(j, dict) or type(j.get('epoch')) is not int or j['epoch'] < 0
            or not isinstance(j.get('fingerprints'), list) or len(j['fingerprints']) > MAX_TARGETS
            or not all(isinstance(x, str) and TARGET.fullmatch(x) for x in j['fingerprints'])
            or not isinstance(j.get('local_fingerprints',[]),list) or not all(isinstance(x,str) and HEX.fullmatch(x) for x in j.get('local_fingerprints',[]))
            or type(j.get('cutoff',0)) is not int
            or not all(isinstance(j[k], str) and cloud._HOST_ID.fullmatch(j[k]) for k in ('binding','unowned_seen') if k in j)
            or not isinstance(j.get('past_bindings',[]), list) or len(j.get('past_bindings',[])) > MAX_BINDINGS
            or not all(isinstance(x, str) and cloud._HOST_ID.fullmatch(x) for x in j.get('past_bindings',[]))
            or not isinstance(j.get('devices'), list)
            or not all(isinstance(x, str) and cloud._DEVICE_ID.fullmatch(x) for x in j['devices'])):
        raise ValueError('revocation_journal')
    return j


def _mark(j):
    """What `binding` was written with. An older host keeps the field but not its meaning: it can move the epoch on for another
    binding (downgrade, new seat, upgrade), and then the mark no longer fits."""
    return hashlib.sha256(json.dumps([j.get('binding'), j['epoch'], sorted(j['fingerprints'])]).encode()).hexdigest()


def _owner(j):
    """The binding the journal's epoch belongs to, or None when nothing says so (written by an older host)."""
    return j.get('binding') if j.get('binding_mark') == _mark(j) else None


def acked(st, link):
    """The epoch this host may acknowledge to the binding in `link`: 0 until a signed snapshot of that binding was applied
    (the cloud answers 409 to an acknowledgement above its own epoch, and a new binding starts at 0)."""
    j = read(st)
    return j.get('ack_epoch', 0) if _owner(j) == link['host_id'] else 0


def _regression(old, q):
    if q['epoch'] < old['epoch'] or not set(old['fingerprints']).issubset(q['fingerprints']):
        return 'revocation_regression'
    if q['epoch'] == old['epoch'] and set(old['fingerprints']) != set(q['fingerprints']):
        return 'revocation_epoch'
    return None


def journal_for(st, q):
    """(the journal the verified snapshot `q` continues, whether `q` starts a new binding) or ValueError. Under devices_lock.

    Epochs only count within one binding. Its identity is `host`: the cloud makes a random id for every bind and never binds
    an unbound one again, and it is read from the snapshot's signed body only. A new binding starts from 0, but every
    credential the old one revoked moves to `local_fingerprints` and stays refused; a binding that was left never returns.
    A journal last written by an older host has no owner: a snapshot that continues it adopts it. One that would go back is refused, and
    its signed host is kept as `unowned_seen`: only a binding that comes after that one is known not to own the journal."""
    old, host = read(st), q['host']
    owner, past = _owner(old), old.get('past_bindings', [])
    if host != owner and host in past:
        raise ValueError('revocation_binding')
    if owner is None:
        was = old.get('binding')
        seen = old.get('unowned_seen') if old.get('unowned_mark') == _mark(old) else None  # an older host may have moved on since
        if _regression(old, q) is None:
            if was not in (None, host, *past):
                past = (past+[was])[-MAX_BINDINGS:]
            return {**{k: v for k, v in old.items() if k not in ('unowned_seen','unowned_mark')}, 'binding': host, **({'past_bindings': past} if past else {})}, False
        if seen in (None, host):
            if seen is None:
                _put(st, st.root/'credential_revocations.json', json.dumps({**old, 'unowned_seen': host, 'unowned_mark': _mark(old)}).encode())
            raise ValueError('revocation_unowned')
        owner = seen
        if was not in (None, host, seen, *past):
            past = past+[was]
    if owner == host:
        why = _regression(old, q)
        if why:
            raise ValueError(why)
        return old, False
    link = cloud.read_cloud(st)
    if not link or link['host_id'] != host:
        raise ValueError('revocation_binding')
    kept = set(old.get('local_fingerprints', [])) | {x.rsplit(':', 1)[-1] for x in old['fingerprints']}
    new = {k: v for k, v in old.items() if k not in ('ack_epoch', 'unowned_seen', 'unowned_mark')}
    new.update(binding=host, past_bindings=(past+[owner])[-MAX_BINDINGS:], epoch=0, fingerprints=[], local_fingerprints=sorted(kept))
    if len(json.dumps(new)) + NEW_BINDING_ROOM > MAX_JOURNAL:
        raise ValueError('revocation_capacity')  # a journal that cannot be read back closes the allowlist for good
    return new, True


def history(st):
    path=st.root/'credential_history.json'
    if not _present(path): return {}
    if path.stat().st_size>128000: raise ValueError('credential_history')
    data=json.loads(path.read_text())
    if not isinstance(data,dict) or not all(isinstance(k,str) and TARGET.fullmatch(k) and type(v) is int for k,v in data.items()):
        raise ValueError('credential_history')
    return data


def note_replaced(st, pk):
    rows=history(st);rows[target(pk)]=int(time.time())
    rows=dict(sorted(rows.items(),key=lambda kv:kv[1])[-512:])
    st.write_private(st.root/'credential_history.json',json.dumps(rows).encode())


def ancestors(rec):
    rows=rec.get('pk_ancestors',[]) if isinstance(rec,dict) else []
    if not isinstance(rows,list) or len(rows)>MAX_TARGETS or not all(isinstance(x,str) and TARGET.fullmatch(x) for x in rows):
        raise ValueError('credential_lineage')
    return set(rows)


def lineage_of(rec):
    """Every credential this device record stands for: its passkey and the ones that were replaced by it."""
    pk = rec.get('pk') if isinstance(rec, dict) else None
    lineage=ancestors(rec)
    if isinstance(pk,dict) and pk.get('id'): lineage.add(target(pk))
    return lineage


def blocked(st, did, rec, journal=None):
    j = read(st) if journal is None else journal
    if did in j['devices']:
        return True
    lineage=lineage_of(rec)
    return bool(lineage.intersection(j['fingerprints']) or any(x.rsplit(':',1)[-1] in j.get('local_fingerprints',[]) for x in lineage))


def snapshot(env, st, seq, now, keys=None, link=None):
    """The verified answer to poll `seq`, or None. `link` = the binding that was polled for (default: the current one)."""
    q = notices.opened(env, CONTEXT, keys)
    link = link or cloud.read_cloud(st)
    if not link or not isinstance(q, dict) or set(q) != {'v','host','seat','account','channel','seq','nonce','created_at','expires_at','epoch','fingerprints','queries'}:
        return None
    if (q['v'] != 1 or q['host'] != link['host_id'] or q['seat'] != link['host_id']
            or q['account'] != link['tenant']['slug'] or q['channel'] != st.config()['channel']
            or type(q['seq']) is not int or q['seq'] != seq
            or not isinstance(q['nonce'], str) or not cloud._UNBIND_ID.fullmatch(q['nonce'])
            or any(type(q[k]) is not int for k in ('created_at','expires_at','epoch'))
            or not 0 <= q['created_at'] < q['expires_at'] <= q['created_at']+300000 or q['epoch'] < 0
            or not isinstance(q['fingerprints'], list) or len(q['fingerprints']) > MAX_TARGETS
            or len(set(q['fingerprints'])) != len(q['fingerprints'])
            or not all(isinstance(x, str) and TARGET.fullmatch(x) for x in q['fingerprints'])):
        return None
    if not isinstance(q['queries'],list) or len(q['queries'])>1: return None
    for query in q['queries']:
        if (not isinstance(query,dict) or set(query)!={'id','fingerprints'}
                or not isinstance(query['id'],str) or not cloud._UNBIND_ID.fullmatch(query['id'])
                or not isinstance(query['fingerprints'],list) or len(query['fingerprints'])>32
                or not all(isinstance(x,str) and TARGET.fullmatch(x) for x in query['fingerprints'])): return None
    # Wall-clock skew is diagnostic only. Freshness is enforced by sync's
    # persisted request sequence and monotonic deadline, never the host wall clock.
    if not now-300000 <= q['created_at'] <= now+5000:
        st.log('credential_revoke_clock', ms=q['created_at']-now)
    return q


def _put(st, path, data):
    # Idle 4 s rounds: the same bytes already in our 0600 regular file are not written again (whoever wrote them synced them).
    try:
        m=os.lstat(path)
        if m.st_mode&0o177777==0o100600 and m.st_nlink==1 and m.st_uid==os.geteuid() and path.read_bytes()==data: return diskq.settle(path)
    except OSError: pass
    st.write_private(path,data)


class Revocations:
    def __init__(self, host):
        import asyncio
        from .poll_backoff import Backoff
        self.backoff = Backoff()
        self.host = host
        self.seq = int(time.time()*1000)
        self.reserved = 0  # up to here `seq` may go without another write
        self.lock = asyncio.Lock()
        self.results = []
        self.inflight = None
        self.clock = time.monotonic
        self.beat = [self.clock(), 0, 0]  # hour start, rounds, changed rounds

    def poll(self, link, seq, post=None):
        h = self.host
        from .security_rotation import view
        stage=view(h.st)
        body = {'rotation':{'stage':stage['stage'],'verified':len(stage['verified']),'old':len(stage['old'])},'v':1, 't':'credential_revoke', 'channel':h.channel, 'ts':int(time.time()),
                'seq':seq, 'epoch':acked(h.st,link), 'results':self.results}
        control = getattr(h, 'control', None)
        post = post or (control.post if control is not None and (control.safety_selected or getattr(control, 'retired', False)) else cloud.post_json)
        return post(cloud.api_url(h.st,link)+'/v1/host/credential-revoke',
                               cloud.envelope(POLL_CONTEXT,body,h.sk),max_response=64*1024)

    def reserve_seq(self):
        """Persist before send: a restart/clock rollback cannot reuse an earlier signed response's poll sequence. The file
        holds the end of a reserved range, so an unchanged round (every 4 s) writes nothing. Off the loop."""
        st = self.host.st
        with st.devices_lock():
            path=st.root/'credential_revoke_seq.json'
            last=json.loads(path.read_text()) if _present(path) else 0
            if type(last) is not int or not 0<=last<cloud.MAX_SEQ: raise ValueError('revocation_seq')
            seq=max(self.seq+1,last+1,int(time.time()*1000)); end=min(seq+SEQ_ROOM,cloud.MAX_SEQ-1)
            st.write_private(path,json.dumps(max(seq,end)).encode())
        self.seq, self.reserved = seq, end

    async def sync(self, *, post=None, force=False, link=None):
        """Required before relay acceptance; signed response binds this exact request, host and account.
        force: the owner waits for this one round, so it does not wait for the retry delay of the background rounds.
        link: a binding that is still open in the cloud although this host has already dropped its record (`before_leaving`)."""
        import asyncio
        from .reporter import in_daemon_thread
        async with self.lock:
            h = self.host; current = link is None; link = link or cloud.read_cloud(h.st)
            if not link:
                return True
            if (self.backoff.remaining() and not force) or (self.inflight is not None and not self.inflight.done()):
                raise ValueError('revocation_sync')
            if self.seq < self.reserved: self.seq += 1
            else: await diskq.run('revoke', self.reserve_seq)
            seq, reserved, self.reserved = self.seq, self.reserved, 0   # a round that fails gives the rest up
            deadline = time.monotonic() + SYNC_TIMEOUT
            from .poll_backoff import response_delay
            try:
                self.inflight = asyncio.ensure_future(in_daemon_thread(self.poll,link,seq) if post is None else in_daemon_thread(lambda: self.poll(link,seq,post)))
                self.inflight.add_done_callback(lambda done: None if done.cancelled() else done.exception())
                done, _ = await asyncio.wait({self.inflight}, timeout=SYNC_TIMEOUT)
                if not done: raise TimeoutError
                code, obj = self.inflight.result()
            except (cloud.CloudError, TimeoutError):
                self.backoff.failed()
                raise
            if code == 200:
                self.backoff.reset()
            else:
                self.backoff.failed(cloud.status_class(code), response_delay(code, obj))
            if code == 403 and cloud.parse_error(obj) == 'not_bound':
                raise NotBound('revocation_sync')
            # Checked against the binding that was asked for: if the seat changed meanwhile, what the old one revoked still counts.
            q = snapshot(obj.get('snapshot'),h.st,seq,int(time.time()*1000),link=link) if code == 200 else None
            if q is None or time.monotonic() >= deadline:
                raise ValueError('revocation_sync')
            try:
                await self.apply(q)
            except Exception:
                for fp in q['fingerprints']:
                    h.st.log('credential_revoke',actor='account',target=q['host'][:8],fingerprint=fp.rsplit(':',1)[-1],epoch=q['epoch'],phase='failed')
                raise
            now = cloud.read_cloud(h.st) if current else link
            if not now or now['host_id'] != link['host_id']:
                raise ValueError('revocation_sync')  # applied, but it is not the answer of the binding this host has now
            self.results = []
            journal=read(h.st)
            for query in q['queries']:
                items=[]
                for fp in query['fingerprints']:
                    current=[did[:8] for did,rec in h.st.devices().items()
                             if isinstance(rec.get('pk'),dict) and target(rec['pk'])==fp]
                    prior=[did[:8] for did,rec in h.st.devices().items() if fp in ancestors(rec)]
                    items.append({'fingerprint':fp.rsplit(':',1)[1],'devices':sorted(set(current+prior)),'status':'matched' if current else
                                  'revoked' if fp in journal['fingerprints'] or fp.rsplit(':',1)[-1] in journal.get('local_fingerprints',[]) else 'historical_overwritten' if prior or fp in history(h.st) else 'unknown_or_overwritten'})
                self.results.append({'id':query['id'],'items':items})
            self.reserved = reserved
            return True

    async def for_unlink(self, host_id):
        """`agentj unlink`, right before it leaves the seat: one full round, so that nothing the account page has revoked stays
        behind. It can only remove remotes. → {"ok"} or {"ok": False, "why"}."""
        h = self.host; link = cloud.read_cloud(h.st)
        if not link or link['host_id'] != host_id:
            return {'ok': False, 'why': 'changed'}
        try:
            await self.sync(force=True)
        except NotBound:
            await h.seat_unbound(link)  # what the next account sync would do
            return {'ok': False, 'why': 'not_bound', 'unbound': cloud.read_cloud(h.st) is None}
        except (cloud.CloudError, TimeoutError):
            return {'ok': False, 'why': 'network'}
        except Exception as e:  # noqa: BLE001 — whatever it was, nothing may be unlinked now
            return {'ok': False, 'why': str(e) if str(e) in REFUSED_LIST else 'refused'}
        # What was just taken over is on the disk before the cloud lets this host go: after a power cut nobody says it again.
        return {'ok': True} if await diskq.aon_disk(h.st.root/'credential_revocations.json', h.st.devices_path) else {'ok': False, 'why': 'disk'}

    async def keep_out(self, q):
        """The verified snapshot `q` cannot move the journal on. Whoever it revokes on today's allowlist goes all the same, and
        every credential it names stays refused as `local_fingerprints`, also one that no remote here has now and that would come
        back with a new pairing. This only tightens. No room for all of them: those of today's allowlist."""
        h = self.host; st = h.st

        def take():
            with st.devices_lock():
                try:
                    journal, raw = read(st), json.loads(st.devices_path.read_text())
                except (OSError, ValueError):
                    return {}  # a journal that cannot be read allows no remote at all
                hit = {did: lineage_of(rec).intersection(q['fingerprints']) for did, rec in raw.items()}
                hit = {did: fps for did, fps in hit.items() if fps}
                before = set(journal.get('local_fingerprints', []))
                named, listed = set(q['fingerprints']), set().union(*hit.values())
                # Everything it names, if a later binding still has its room (journal_for); else today's allowlist, as long as the
                # journal can be read back. The records below go in any case.
                for fps, room in ((named, NEW_BINDING_ROOM), (listed, 0)):
                    kept = before | {fp.rsplit(':',1)[-1] for fp in fps.difference(journal['fingerprints'])}
                    data = json.dumps({**journal, 'local_fingerprints': sorted(kept)}).encode()
                    if kept == before or len(data) + room <= MAX_JOURNAL:
                        break
                else:
                    kept = before
                with st.denied(hit):
                    if kept != before:
                        _put(st, st.root/'credential_revocations.json', data)
                    if hit:
                        _put(st, st.devices_path, json.dumps({k: v for k, v in raw.items() if k not in hit}).encode())
                return hit
        hit = await diskq.run('revoke', take)
        if not hit:
            return
        for did in hit:
            await diskq.run('revoke', lambda did=did: st.note_removed(did,'revoked'))
            await h._drop_device(did, 'credential_revoked', True)
        st.log('credential_revoke', epoch=q['epoch'], result='kept_out', count=len(hit))

    async def apply(self, q):
        h = self.host; st = h.st

        def pairing():  # the device of a pairing that this epoch ends
            pending=getattr(h,'pairing',None)
            session=h.sessions.get(pending.cid) if pending and pending.remote and pending.cid is not None else None
            return session.device if session and pending.remote.get('epoch',0)<q['epoch'] else None

        def take(paired):
            # One journal, one allowlist lock. Within a binding it cannot regress, even with overlapping polls/restarts.
            with st.devices_lock():
                old, rebound = journal_for(st, q)
                raw = json.loads(st.devices_path.read_text())
                victims = set(old['devices'])
                if q['epoch'] > old['epoch'] and paired:
                    victims.add(paired)  # includes a grant suspended after allowlist insertion, before completion
                for did, rec in raw.items():
                    if blocked(st,did,rec,{**old,'fingerprints':q['fingerprints']}):
                        victims.add(did)
                new={**old,'epoch':q['epoch'],'fingerprints':q['fingerprints'],'devices':sorted(victims)}
                # From here State.devices() makes all frames/restore/tickets of a victim fail, however long the disk takes.
                with st.denied(victims):
                    _put(st,st.root/'credential_revocations.json',json.dumps({**new,'binding_mark':_mark(new)}).encode())
                    _put(st,st.devices_path,json.dumps({k:v for k,v in raw.items() if k not in victims}).encode())
            return old, rebound, raw, victims
        # In a thread: this runs every 4 s, and a busy disk can hold the lock or a write for seconds.
        paired = pairing()
        try:
            old, rebound, raw, victims = await diskq.run('revoke', lambda: take(paired))
            late = pairing()
            if q['epoch'] > old['epoch'] and late and late not in victims:  # it got that far while the disk was busy
                def add():
                    with st.devices_lock(), st.denied({late}):
                        journal=read(st);journal['devices']=sorted(set(journal['devices'])|{late})
                        st.write_private(st.root/'credential_revocations.json',json.dumps(journal).encode())
                        rows=json.loads(st.devices_path.read_text());rows.pop(late,None)
                        _put(st,st.devices_path,json.dumps(rows).encode())
                await diskq.run('revoke', add)
                victims.add(late)
        except ValueError as refused:
            await self.keep_out(q)
            raise refused
        if q['epoch'] > old['epoch']:
            p = getattr(h,'pairing',None)
            if p and p.remote:
                h._pair_finish(p,{'ev':'denied','reason':'credential_revoked'})
            rp = getattr(h,'remote_pair',None)
            if rp:
                rp.pass_keys.clear(); rp.waiting = None
            for a in getattr(h,'asks',{}).values():
                if not a.fut.done(): a.fut.set_result(('deny',None,None,None))
            elev=getattr(h,'elevate',None)
            for card in (getattr(elev,'cards',{}) or {}).values():
                if card.get('cancel'): card['cancel'].set()
                if not card['fut'].done(): card['fut'].set_result({'result':'denied'})
                card['revoked']=True
            h.__dict__.pop('_parked_ok',None)
            h.__dict__.pop('_approval_repeat', None)
            for a in getattr(h,'questions',{}).values():
                fut = getattr(a,'fut',None)
                if fut and not fut.done(): fut.set_result(('gone',None,None,None,None))
        if rebound:
            st.log('credential_revoke',epoch=q['epoch'],result='rebound')
        cleanup=victims-set(old.get('cleaned',[]))
        cleanup.update(s.device for s in h.sessions.values() if s.device in victims)
        for did in cleanup:
            await diskq.run('revoke', lambda did=did: st.note_removed(did,'revoked'))
            await h._drop_device(did,'credential_revoked',True)

        def cleaned():
            with st.devices_lock():
                journal=read(st);journal['cleaned']=sorted(set(journal.get('cleaned',[]))|cleanup)
                st.write_private(st.root/'credential_revocations.json',json.dumps(journal).encode())
        if cleanup: await diskq.run('revoke', cleaned)
        for fp in set(q['fingerprints'])-set(old['fingerprints']):
            st.log('credential_revoke',actor='account',target=q['host'][:8],fingerprint=fp.rsplit(':',1)[-1],epoch=q['epoch'],phase='applied')
        changed=bool(cleanup or victims&raw.keys()) or q['epoch']!=old.get('ack_epoch')  # raw: a victim was still listed
        if changed:  # the 4 s poll logs changes only
            st.log('credential_revoke',epoch=q['epoch'],result='applied',count=len(victims))
        # ACK is a separate durable commit AFTER allowlist/session/resource cleanup and audit.
        # A journal-first crash must be re-applied, never acknowledged on the next poll as already complete.
        def ack():
            with st.devices_lock():
                journal=read(st)
                if _owner(journal)!=q['host']: raise ValueError('revocation_binding')
                journal['ack_epoch']=q['epoch']
                _put(st,st.root/'credential_revocations.json',json.dumps(journal).encode())
        await diskq.run('revoke', ack)
        b=self.beat;b[1]+=1;b[2]+=changed
        if self.clock()-b[0]>=3600:  # hourly liveness: count=rounds, change=rounds that changed state
            st.log('credential_revoke',result='alive',count=b[1],change=b[2]);self.beat=[self.clock(),0,0]

    async def run(self):
        import asyncio
        while True:
            control = getattr(self.host, 'control', None)
            if control is None or not control.safety_selected:
                try: await self.sync()
                except Exception: self.host.st.log('credential_revoke_sync',status='failed')
            await asyncio.sleep(4)


def before_leaving(st, link, removed):
    """An unlink that was cut short: until the cloud hears of it, the account page can still revoke remotes on the old seat. Take
    those over too, in the calling process (serve may not run). `removed` gets the device ids that went, also when the round did
    not succeed and this raises. A seat that is gone already has nothing more to say."""
    import asyncio
    from types import SimpleNamespace

    async def closed(*_):
        return 0

    def post(url, envelope, **kw):  # the server that is told about the leave, whatever the environment says
        return cloud.post_json(link['api']+'/v1/host/credential-revoke', envelope, **kw)
    before = set(st.devices())
    host = SimpleNamespace(st=st, channel=cloud.channel_of(st), sk=st.signing_key(), sessions={}, _drop_device=closed)
    try:
        asyncio.run(Revocations(host).sync(force=True, link=link, post=post))
    except NotBound:
        pass
    finally:
        removed(sorted(before-set(st.devices())))
    if not diskq.on_disk(st.root/'credential_revocations.json', st.devices_path):
        raise ValueError('disk')  # as in for_unlink


def require_compatible_version(st, version):
    """Security journals are monotonic: never install a host that ignores them.
    This protects supported update/rollback paths; an OS owner can still replace files manually.
    """
    if any(_present(st.root/name) for name in ('credential_revocations.json','security_rotation.json')):
        from .update import compare
        if compare(version, '0.25.5a1') not in (0,1):
            raise ValueError('revocation_downgrade_blocked')
