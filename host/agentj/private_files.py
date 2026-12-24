"""#329/#578: ephemeral paired-only cards, no caller-supplied paths.

Offers originate only in a completed reply's explicit references inside its working
folder. Each bounded Noise read is signed, sequential and bound to that live session.
"""
import asyncio
import hashlib
import json
import os
import re
import secrets
import stat
import time
import threading

from . import controls, media, private_cipher, seaturl, wire

CAP = 'privatefiles1'
TTL = 3600
MAX_OFFERS = 256
MAX_TRANSFERS = 64
_ID = re.compile(r'[0-9a-f]{32}')


class Downloads:
    def __init__(self, host, clock=time.monotonic):
        self.host, self.clock = host, clock
        self.offers, self.transfers = {}, {}
        self.lock = threading.RLock()
        from .private_direct import Direct
        self.direct = Direct(self)

    def prune(self):
        with self.lock:
            self._prune()

    def _prune(self):
        why = {k: self._stale(v) for k, v in self.offers.items()}
        self.offers = {k: v for k, v in self.offers.items() if not why[k]}
        for reason in filter(None, why.values()):
            self._dropped(reason)
        self.transfers = {k: v for k, v in self.transfers.items() if v['id'] in self.offers}
        self.direct.prune()

    def _stale(self, row):
        if self.clock() >= row['until']:
            return 'expired'
        if row['host_state'] is not self.host.st:
            return 'state_changed'
        if row['host_epoch'] != getattr(self.host, '_pairing_epoch', 0):
            return 'pairing_changed'
        if row['stop_epoch'] != self.stop_epoch():
            return 'stop_pressed'
        return None if self.origin_live(row['origin']) else 'reply_changed'

    def _dropped(self, reason):
        if hasattr(self.host.st, 'log'):
            self.host.st.log('private_file_dropped', reason=reason)

    def _page_digest(self, page):
        return hashlib.sha256(json.dumps({'src':page.get('src'), 'text':(page.get('reply') or {}).get('text'),
                                          'end':page.get('end')},sort_keys=True,ensure_ascii=False,separators=(',', ':')).encode()).hexdigest()

    def origin(self, turn):
        history = getattr(self.host, 'hist', None)
        if history is None or type(turn) is not int:
            return None
        page = history.get(turn)
        if page is None or page.get('end') == 'open':
            return None
        parts = getattr(history, 'parts', {})
        ids = next((ids for ids in parts.values() if turn in ids), [turn])
        pages = [(tid, history.get(tid)) for tid in ids]
        if any(page is None for _, page in pages):
            return None
        return {'history':history, 'epoch':str(history.epoch),
                'pages':[(tid, page, self._page_digest(page)) for tid,page in pages]}

    def origin_live(self, origin):
        if not origin:
            return False
        history = getattr(self.host, 'hist', None)
        return (history is origin['history'] and str(history.epoch) == origin['epoch']
                and all(history.get(tid) is page and self._page_digest(page) == digest
                        for tid,page,digest in origin['pages']))

    def offer(self, scanner, ref, *, turn=None, direct=False):
        with self.lock:
            return self._offer(scanner, ref, turn=turn, direct=direct)

    def fallback(self, scanner, ref, turn, archive, current):
        """Only the completed-page scanner supplies a locally screened ZIP or a rejected inline reference."""
        with self.lock:
            if not current():
                return None
            card = self._offer(scanner, ref, turn=turn, direct=True, fallback=True, archive=archive)
            if card and not current():
                self.offers.pop(card['id'], None)
                return None
            return card

    def _offer(self, scanner, ref, *, turn=None, direct=False, fallback=False, archive=None):
        self.prune()
        origin = self.origin(turn)
        if not origin:
            return None
        if not ref.explicit or '..' in ref.path.split('/'):
            return None
        # Same order as media.check: current folder, then working root.
        path, here = os.path.expanduser(ref.path), scanner.current()
        roots = [r for r in (here, scanner.workdir) if r]
        if not os.path.isabs(path):
            roots = roots[:1] if here and os.path.lexists(os.path.join(here, path)) else roots[-1:]
        for root in roots:
            raw = os.path.abspath(os.path.join(root, path))
            # No aliases, symlink components, outside scopes or generated-state paths.
            if raw == os.path.realpath(raw) and os.path.commonpath([raw, os.path.abspath(root)]) == os.path.abspath(root):
                break
        else:
            return None
        if archive is not None:
            if (not archive.get("archive") or archive.get("ref") != ref.text
                    or archive.get("root") != str(scanner.store)
                    or list(archive.get("parts", ())) != [archive.get("sha256")]):
                return None
            rec = archive
        else:
            rec, why = scanner.check(ref, owner=False, root=root, large=True)
            if why or not rec or rec['root'] != os.path.realpath(root):
                return None
        minimum = 8 * media.MIB if direct else media.CAPS[rec['kind']] + 1
        if rec['bytes'] > private_cipher.MAX_BYTES or (not fallback and rec['bytes'] < minimum):
            return None
        fd = media.open_rel(rec['root'], rec['parts'])
        try:
            s = os.fstat(fd)
            if (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) != (rec['dev'], rec['ino'], rec['bytes'], rec['mtime'], rec['ctime']):
                return None
            rec = {**rec, 'ctime': s.st_ctime_ns}
        finally:
            os.close(fd)
        for fid, row in self.offers.items():
            if (bool(row.get('direct')) == direct and row['rec'] == rec and row['agent'] is self.host.agent
                    and row['session'] == self.host.st.agent_session(self.host.agent.kind)
                    and row['stop_epoch'] == self.stop_epoch() and row['host_epoch'] == getattr(self.host, '_pairing_epoch', 0)
                    and row['host_state'] is self.host.st and row['origin'] == origin
                    and row['workdir'] == scanner.workdir and self.origin_live(origin)):
                return self.card(fid, row)
        if not self.origin_live(origin) or len(self.offers) >= MAX_OFFERS:
            return None
        return self._issue(rec, origin, scanner.workdir, direct)

    def pieces(self, scanner, recs, turn, current):
        """attachment_rescue only: records it just checked with the inline owner policy. All get an offer, or none does."""
        from .private_direct import source
        for rec in recs:
            source(rec)
        with self.lock:
            self.prune()
            origin = self.origin(turn)
            if (not origin or not scanner.workdir or not current() or len(self.offers) + len(recs) > MAX_OFFERS
                    or any(not 0 < rec['bytes'] <= private_cipher.MAX_BYTES for rec in recs)):
                return None
            return [self._issue(rec, origin, scanner.workdir, True) for rec in recs]

    def _issue(self, rec, origin, workdir, direct):
        fid = secrets.token_hex(16)
        ttl = 86400 if direct else TTL
        row = {'rec': rec, 'direct': direct, 'until': self.clock() + ttl, 'expires': int(time.time()) + ttl,
               'host_state': self.host.st, 'host_epoch': getattr(self.host, '_pairing_epoch', 0),
               'seat': self.host.channel, 'workdir': workdir, 'agent': self.host.agent, 'origin': origin,
               'session': self.host.st.agent_session(self.host.agent.kind), 'stop_epoch': self.stop_epoch()}
        self.offers[fid] = row
        return self.card(fid, row)

    def card(self, fid, row):
        return {**({'transport': 'https1', 'mime': row['rec']['mime'], 'expires_at': row['expires'],
                    'chunk_size': 65536} if row.get('direct') else {}),'id': fid, 'seat': row['seat'], 'bytes': row['rec']['bytes'],
                'expires': row['expires'], 'sha256': row['rec']['sha256'],
                'locator': f"/{seaturl.seat_id(row['seat'])}/#file={fid}"}

    def stop_epoch(self):
        # State-less test transports have no stop file. A real Host always does.
        return controls.estop_state(self.host.st) if hasattr(self.host.st, 'estop_path') else None

    def refusal(self, s, row):
        """As in attachment_delivery.refusal."""
        if not self.host._paired_live(s) or not self.host.st.sign_key(s.device):
            return 'unpaired'
        if self.host.stopped():
            return 'stop_pressed'
        if self.host.channel != row['seat']:
            return 'seat_changed'
        if self.host.media.workdir != row['workdir']:
            return 'workdir_changed'
        if self.host.agent is not row['agent']:
            return 'agent_changed'
        if self.host.st.agent_session(self.host.agent.kind) != row['session']:
            return 'session_changed'
        return self._stale(row)

    def live(self, s, row):
        return self.refusal(s, row) is None

    def read(self, row, offset):
        rec = row['rec']
        fd = media.open_rel(rec['root'], rec['parts'])
        try:
            def unchanged():
                s = os.fstat(fd)
                return (stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid()
                        and (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
                        == (rec['dev'], rec['ino'], rec.get('source_bytes', rec['bytes']), rec['mtime'], rec['ctime']))
            if not unchanged():
                raise media.Gone('changed')
            data = os.pread(fd, min(media.CHUNK, rec['bytes'] - offset), rec.get('offset', 0) + offset)
            if len(data) != min(media.CHUNK, rec['bytes'] - offset) or not unchanged():
                raise media.Gone('changed')
            return data
        finally:
            os.close(fd)

    async def on_phone(self, s, obj):
        if not wire.is_rid(obj.get('r')):
            return
        self.prune()
        req = obj.get('request')
        action = obj['t']
        why = 'unpaired' if not self.host._paired_live(s) else controls.check(
            self.host.st, self.host.nonces, self.host.channel, s.device, obj, action, {'request': req})
        controls.log(self.host.st, action=action, device=s.device, result=why or 'verified', obj={'request': req})
        result = {'ok': False, 'why': why or 'gone'}
        if not why and isinstance(req, dict):
            fid = req.get('id')
            row = self.offers.get(fid) if isinstance(fid, str) else None
            refused = self.refusal(s, row) if row else None
            if refused:
                self._dropped(refused)
            if row and req.get('seat') == row['seat'] and not refused:
                if action == 'private_file_revoke':
                    self.offers.pop(fid, None)
                    self.prune()
                    result = {'ok': True}
                elif req.get('info') is True:
                    result = {'ok': True, 'card': self.card(fid, row), 'name': row['rec']['name']}
                elif row.get('direct') and req.get('claim') is True:
                    result = await self.direct.claim(s, fid, row, req)
                else:
                    offset, transfer = req.get('offset'), req.get('transfer')
                    key = (s.device, transfer) if isinstance(transfer, str) and _ID.fullmatch(transfer) else None
                    entry = self.transfers.get(key)
                    legacy_direct = bool(row.get('direct'))
                    eligible = (key and type(offset) is int and 0 <= offset < row['rec']['bytes']
                                and ((entry and entry['session'] is s and entry['id'] == fid and entry['next'] == offset
                                      and entry['signer'] == self.host.st.sign_key(s.device))
                                     or (entry is None and offset == 0 and len(self.transfers) < MAX_TRANSFERS)))
                    refusal = None
                    if legacy_direct and eligible:
                        # Claim only a real first read, before any await. HTTPS/legacy claims are exclusive.
                        refusal = self.direct.legacy_claim(s, fid, row, transfer)
                        if refusal:
                            result = {'ok': False, 'why': refusal}
                    if eligible and not refusal:
                        entry = {'session': s, 'id': fid, 'next': -1, 'signer': self.host.st.sign_key(s.device)}
                        self.transfers[key] = entry  # reserve before await: no concurrent repeat
                        try:
                            data = await asyncio.to_thread(self.read, row, offset)
                            if legacy_direct:
                                from .private_direct import source
                                await asyncio.to_thread(source, row['rec'])
                            if (self.offers.get(fid) is row and self.live(s, row)
                                    and self.host.st.sign_key(s.device) == entry['signer']
                                    and (not legacy_direct or (self.direct.authority(row)
                                         and self.direct.claims.get(fid, {}).get('session') is s))):
                                entry['next'] = offset + len(data)
                                result = {'ok': True, 'offset': offset, 'd': wire.b64u(data),
                                          'last': entry['next'] == row['rec']['bytes'], 'sha256': hashlib.sha256(data).hexdigest()}
                                if legacy_direct and result['last']:
                                    self.offers.pop(fid, None)  # one successful legacy recipient consumes the same offer
                                    self.prune()
                            else:
                                self._dropped(self.refusal(s, row) or 'claim_changed')
                        except (media.Gone, OSError):
                            self.offers.pop(fid, None)
                            self._dropped('file_changed')
        message = {'t': 'private_file_res', 'r': obj.get('r'), **result}
        if result.get('ok') and 'key' in result:
            await self.direct.send_key(s, message, fid, row)
        else:
            await self.host.send_app(s, message)
