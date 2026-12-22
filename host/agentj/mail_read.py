"""Bounded IMAP reads, completion receipts and Seen acknowledgments."""
from __future__ import annotations
import contextlib
import email
import email.policy
import hashlib
import imaplib
import json
import re

from . import mail as M

NAME = 'read-receipts.json'


_IMAP_WINDOW = 4096
UID_WINDOW = 65536  # under 1 MB even when every UID is 10 digits
_UID_LIMIT = 2**32


def imap_stage_error(e, stage):
    if isinstance(e, imaplib.IMAP4.error) and "got more than" in str(e) and "bytes" in str(e):
        return M.MailError("imap_" + stage + "_line_too_long")
    if isinstance(e, M.MailError):
        return e
    return M.MailError("imap_login_failed" if stage == "login" else "imap_" + stage)


def imap_call(stage, fn, *args, **kwargs):
    try:
        typ, data = fn(*args, **kwargs)
        if typ != "OK":
            raise M.MailError("imap_" + stage)
        return data
    except Exception as e:
        raise imap_stage_error(e, stage) from None


def uid_search(c, bounds, *, by_uid=False):
    criteria = ("UID", bounds) if by_uid else (bounds,)
    rows = imap_call("search", c.uid, "SEARCH", None, *criteria)
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], bytes):
        raise M.MailError("imap_search")
    tokens = rows[0].split()
    if any(not x.isdigit() or len(x) > 10 or not 0 < int(x) < _UID_LIMIT for x in tokens):
        raise M.MailError("imap_search")
    uids = sorted(map(int, tokens))
    if len(set(uids)) != len(uids):
        raise M.MailError("imap_search")
    return uids


def inbox(c):
    rows = imap_call("select", c.select, "INBOX", readonly=True)
    if not isinstance(rows, list) or not rows or not isinstance(rows[-1], bytes) or not rows[-1].isdigit() or len(rows[-1]) > 10:
        raise M.MailError("imap_select")
    count = int(rows[-1])
    if count >= _UID_LIMIT:
        raise M.MailError("imap_select")
    return count


def response_uint(c, field, *, optional=False):
    rows = getattr(c, "untagged_responses", None)
    if not isinstance(rows, dict):
        raise M.MailError("imap_select")
    if field not in rows and optional:
        return None
    values = rows.get(field)
    if not isinstance(values, list) or len(values) != 1:
        raise M.MailError("imap_select")
    raw = values[0]
    if not isinstance(raw, bytes) or not raw.isdigit() or len(raw) > 10:
        raise M.MailError("imap_select")
    value = int(raw)
    if not 0 < value < _UID_LIMIT:
        raise M.MailError("imap_select")
    return value


def latest_uids(c, count, limit, ceiling=_UID_LIMIT - 1):
    out = []
    while count > 0 and len(out) < limit:
        first = max(1, count - _IMAP_WINDOW + 1)
        rows = uid_search(c, f"{first}:{count}")
        # A sequence window (unlike a UID range) must cover every selected position.
        # Retry on a concurrent expunge instead of recording a partial history scan.
        if len(rows) != count - first + 1 or rows[0] < first or (out and rows[-1] >= out[0]):
            raise M.MailError("imap_search")
        out[:0] = [uid for uid in rows if uid <= ceiling]
        count = first - 1
    return out[-limit:] if limit else []


def uid_top(c, count):
    next_uid = response_uint(c, "UIDNEXT", optional=True)
    if next_uid is not None:
        if next_uid <= count:
            raise M.MailError("imap_select")
        return next_uid - 1
    if not count:
        return 0
    rows = uid_search(c, str(count))
    if len(rows) != 1 or rows[0] < count:
        raise M.MailError("imap_search")
    return rows[0]


def _fetch_uint(raw):
    if not isinstance(raw, bytes) or len(raw) > 10 or not raw.isdigit():
        raise M.MailError("imap_fetch")
    value = int(raw)
    if value >= _UID_LIMIT:
        raise M.MailError("imap_fetch")
    return value


def size_response(data, uid):
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], bytes):
        raise M.MailError("imap_fetch")
    m = re.fullmatch(rb"[1-9][0-9]* \((?:UID ([0-9]+) RFC822\.SIZE ([0-9]+)|RFC822\.SIZE ([0-9]+) UID ([0-9]+))\)", data[0], re.I)
    if not m or _fetch_uint(m[1] or m[4]) != uid:
        raise M.MailError("imap_fetch")
    return _fetch_uint(m[2] or m[3])


def body_response(data, uid, size):
    if not isinstance(data, list) or len(data) != 2 or not isinstance(data[0], tuple) or len(data[0]) != 2:
        raise M.MailError("imap_fetch")
    meta, raw = data[0]
    tail = data[1]
    if not all(isinstance(part, bytes) for part in (meta, raw, tail)):
        raise M.MailError("imap_fetch")
    before = re.fullmatch(rb"[1-9][0-9]* \((?:UID ([0-9]+) )?BODY\[\] \{([0-9]+)\}", meta, re.I)
    after = re.fullmatch(rb"(?: UID ([0-9]+))?\)", tail, re.I)
    if not before or not after or bool(before[1]) == bool(after[1]):
        raise M.MailError("imap_fetch")
    if _fetch_uint(before[1] or after[1]) != uid or _fetch_uint(before[2]) != len(raw) or size not in (None, len(raw)):
        raise M.MailError("imap_fetch")
    return raw


def expect_headers(c, todo, since):
    d = imap_call("fetch", c.uid, "FETCH", ",".join(map(str, todo)), "(UID INTERNALDATE RFC822.SIZE BODY.PEEK[HEADER])")   # one round trip
    if not isinstance(d, list):
        raise M.MailError("imap_fetch")
    seen = set()
    out = []
    for i in range(0, len(d), 2):
        part = d[i]
        if (not isinstance(part, tuple) or len(part) != 2 or
                not all(isinstance(field, bytes) for field in part) or i + 1 >= len(d)):
            raise M.MailError("imap_fetch")
        meta, raw = part
        tail = d[i + 1]
        if not isinstance(tail, bytes) or not re.fullmatch(rb"(?: UID [0-9]+)?\)", tail, re.I):
            raise M.MailError("imap_fetch")
        combined = meta + tail
        uids = re.findall(rb"\bUID ([0-9]+)\b", combined, re.I)
        sizes = re.findall(rb"\bRFC822\.SIZE ([0-9]+)\b", combined, re.I)
        literal = re.search(rb"\bBODY\[HEADER\] \{([0-9]+)\}$", meta, re.I)
        try:
            at = M._internaldate(meta)
        except (KeyError, ValueError, OSError, OverflowError):
            raise M.MailError("imap_fetch") from None
        if len(uids) != 1 or len(sizes) != 1 or not literal or at is None:
            raise M.MailError("imap_fetch")
        uid = _fetch_uint(uids[0])
        size = _fetch_uint(sizes[0])
        if uid not in todo or uid in seen or _fetch_uint(literal[1]) != len(raw) or len(raw) > size:
            raise M.MailError("imap_fetch")
        seen.add(uid)
        if at >= since and size <= M.MSG_MAX:
            out.append((uid, at, raw, size))
    if seen != set(todo):
        raise M.MailError("imap_fetch")
    return sorted(out)


def load(m, cfg):
    epoch = M.read_state(m.st)['uidvalidity']
    scope = hashlib.sha256(json.dumps([M.credential_destination(cfg), cfg['generation'], epoch]).encode()).hexdigest()
    d = M._read_json(M.root(m.st) / NAME, {})
    return d if d.get('scope') == scope else {'scope': scope, 'rows': {}}


def save(m, d):
    M._write(m.st, NAME, json.dumps(d, separators=(',', ':')).encode())


async def completed(m, cfg, epoch, uid, mid):
    if M.read_config(m.st) != cfg or str(M.read_state(m.st)['uidvalidity']) != str(epoch):
        return
    d = load(m, cfg)
    row = d['rows'].setdefault(mid, {'epoch': epoch, 'uid': uid, 'acked': False})
    save(m, d)                         # completion survives reconnect / STORE failure
    if row['acked']:
        return                        # owner may have manually changed it back to unread
    pw = m.password(cfg)
    if not pw:
        return
    try:
        import asyncio
        await asyncio.to_thread(M.mark_read, cfg, pw, row['epoch'], row['uid'], mid)
    except M.MailError as e:
        m.log('mark_read', result=e.why)
    else:
        if M.read_config(m.st) != cfg or str(M.read_state(m.st)['uidvalidity']) != str(epoch):
            return
        row['acked'] = True
        save(m, d)
        m.log('mark_read', result='ok', id=mid)


def historical(m, cfg, password):
    """Read-only matching: legacy notice receipts only; seen[] is a bound, never a conclusion."""
    s = M.read_state(m.st)
    d = load(m, cfg)
    if d.get('legacy_scanned'):
        return []
    ids = set()
    baseline = False
    try:
        # A legacy baseline has no account digest. Any later config write makes its scope unprovable.
        changed = (M.root(m.st) / M.CONFIG).stat().st_mtime
        with m.st.log_path.open('rb') as f:
            for line in f:
                with contextlib.suppress(ValueError, TypeError):
                    r = json.loads(line)
                    if r.get('ev') == 'mail_baseline':
                        ids.clear()
                        baseline = isinstance(r.get('ts'), (int, float)) and r['ts'] + 1 >= changed
                    if baseline and r.get('ev') == 'mail_notice' and r.get('id') in s['seen'] and re.fullmatch('[0-9a-f]{32}', r.get('id', '')):
                        ids.add(r['id'])
    except OSError:
        pass
    ids -= set(d['rows'])
    if not ids or not s['last_uid'] or s['uidvalidity'] is None:
        d['legacy_scanned'] = True
        save(m, d)
        return []
    c = M.imap_login(cfg, password)
    try:
        count = inbox(c)
        epoch = str(response_uint(c, 'UIDVALIDITY'))
        if epoch != str(s['uidvalidity']):
            raise M.MailError('imap_select')
        todo = latest_uids(c, count, 1000, s['last_uid'])
        out = []
        for uid in todo:
            data = imap_call('fetch', c.uid, 'FETCH', str(uid),
                                '(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)] BODY.PEEK[]<0.2048>)')
            fields = {}
            uids = []
            if not isinstance(data, list) or len(data) != 3 or not isinstance(data[-1], bytes):
                raise M.MailError('imap_fetch')
            for part in data[:-1]:
                if not isinstance(part, tuple) or len(part) != 2 or not all(isinstance(x, bytes) for x in part):
                    raise M.MailError('imap_fetch')
                meta, raw = part
                uids.extend(re.findall(rb'\bUID ([0-9]+)\b', meta, re.I))
                match = re.search(rb'(BODY\[HEADER\.FIELDS \(MESSAGE-ID\)\]|BODY\[\]<0>) \{([0-9]+)\}$', meta, re.I)
                if not match or _fetch_uint(match[2]) != len(raw):
                    raise M.MailError('imap_fetch')
                key = 'body' if match[1].upper() == b'BODY[]<0>' else 'header'
                if key in fields or (key == 'body' and len(raw) > 2048):
                    raise M.MailError('imap_fetch')
                fields[key] = raw
            if not re.fullmatch(rb'(?: UID [0-9]+)?\)', data[-1], re.I):
                raise M.MailError('imap_fetch')
            uids.extend(re.findall(rb'\bUID ([0-9]+)\b', data[-1], re.I))
            if len(uids) != 1 or _fetch_uint(uids[0]) != uid or set(fields) != {'header', 'body'}:
                raise M.MailError('imap_fetch')
            mid = M.id_hash(M.msg_id(email.message_from_bytes(fields['header'], policy=email.policy.default)), fields['body'])
            if mid in ids:
                out.append((epoch, uid, mid))
        return out
    finally:
        with contextlib.suppress(Exception):
            c.logout()


async def reconcile(m, cfg, password):
    import asyncio
    if M.read_config(m.st) != cfg:
        return
    for mid, row in list(load(m, cfg)['rows'].items()):
        if not row['acked']:
            await completed(m, cfg, row['epoch'], row['uid'], mid)
    for epoch, uid, mid in await asyncio.to_thread(historical, m, cfg, password):
        await completed(m, cfg, epoch, uid, mid)
    if M.read_config(m.st) == cfg:
        d = load(m, cfg)
        d['legacy_scanned'] = True
        save(m, d)
