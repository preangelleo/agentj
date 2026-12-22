"""Host-side last resort for an oversized owner attachment: private download, then ZIP, then numbered pieces.

Runs in a worker thread after attachment_delivery has confirmed the owner page is still live. The reference is one the
host itself resolved. Every route starts from media.check with the inline owner policy, so nothing the inline route
refuses (outside the folder, credentials, private state) can leave here.
"""
import hashlib
import os

from . import attachment_delivery, media, reply_archive
from .private_cipher import MAX_BYTES

MAX_PARTS = 40                       # 4 GB. The phone lists at most 48 notes per page.
MAX_NOTES = media.MAX_ITEMS * 2
FOLDER_MAX = 4 * MAX_BYTES           # a folder ZIP is a real copy in the 512 MiB media store
INLINE = media.CAPS['file']
WHY = {'secret': 'secret', 'key_file': 'secret', 'key_content': 'secret', 'private': 'secret',
       'outside': 'outside', 'too_big': 'too_long', 'too_many': 'too_many'}


class Stuck(Exception):
    """No route can deliver. The reason is one of our own words, safe for a support report."""


class Page:
    """What one page already shows, plus what the rescue adds to it."""

    def __init__(self, host, scanner, tid, owner_page, items, skips, live, *, archive=True):
        self.host, self.scanner, self.tid, self.owner_page, self.live = host, scanner, tid, owner_page, live
        self.items, self.skips = list(items), list(skips)
        self.stored = 0
        self.archive = archive        # a ZIP is only made for the owner's own work, like reply_archive.pack

    def room(self, sizes):
        return (len(self.items) + len(sizes) <= media.MAX_ITEMS and all(n <= INLINE for n in sizes)
                and sum(x['bytes'] for x in self.items) + sum(sizes) <= media.PAGE_BYTES)

    def inline(self, rec):
        self.items.append(self.scanner.register(rec, self.owner_page))

    def private(self, recs, skip=None):
        """Every piece gets its download card, or none does."""
        if not skip and len(self.skips) + len(recs) > MAX_NOTES:
            return False
        cards = self.host.private_files.pieces(self.scanner, recs, self.tid, self.live)
        if not cards:
            return False
        if skip:
            self.skips = [{**x, 'name': recs[0]['name'], 'download': cards[0]} if x is skip else x for x in self.skips]
        else:
            self.skips += [{'name': r['name'], 'why': 'too_big', 'bytes': r['bytes'], 'download': c}
                           for r, c in zip(recs, cards)]
        return True


def _checked(page, ref):
    """→ (record, is_folder). Raises Stuck."""
    rec, why = page.scanner.check(ref, owner=True, large=MAX_PARTS * MAX_BYTES)
    if rec and not why:
        return rec, False
    if why:
        raise Stuck(WHY.get(why, 'gone'))
    if not page.archive:
        raise Stuck('folder' if os.path.isdir(attachment_delivery.where(page.scanner, ref)) else 'gone')
    rec, why = reply_archive.pack(page.scanner, ref, limit=FOLDER_MAX - page.stored)
    if why or not rec:
        raise Stuck(WHY.get(why, 'gone'))
    _keep(page, rec)
    return rec, True


def _keep(page, rec):
    """Name a stored ZIP in the media table first, so the store clean-up does not take it."""
    page.stored += rec['bytes']
    page.scanner.register(rec, page.owner_page)
    page.scanner._gc()


def _zip(page, rec, ref):
    try:
        packed = reply_archive.pack_file(page.scanner, rec, ref)
    except (media.Gone, OSError, ValueError):
        return None                  # a full disk or a changed file: the pieces need no copy and recheck the source
    if packed is None:
        return None
    if page.room([packed['bytes']]):
        page.inline(packed)
        return 'zip_inline'
    _keep(page, packed)
    return 'zip' if page.private([packed]) else None


def _pieces(rec, size):
    """Ranges of the checked source, hashed in one pass that must still match the whole-file hash."""
    count = -(-rec['bytes'] // size)
    fd = media.open_rel(rec['root'], list(rec['parts']))
    try:
        whole, out = hashlib.sha256(), []
        for i in range(count):
            start, piece = i * size, hashlib.sha256()
            length = min(size, rec['bytes'] - start)
            pos = 0
            while pos < length:
                data = os.pread(fd, min(media.SCAN_SLICE, length - pos), start + pos)
                if not data:
                    raise media.Gone('changed')
                whole.update(data)
                piece.update(data)
                pos += len(data)
            suffix = f'.{i + 1:03d}'
            stem = rec['name']
            while media.wire.units(stem) > media.NAME_MAX - len(suffix):
                stem = stem[:-1]
            out.append({**rec, 'name': stem + suffix, 'mime': 'application/octet-stream', 'kind': 'file',
                        'bytes': length, 'sha256': piece.hexdigest(), 'offset': start, 'source_bytes': rec['bytes']})
    finally:
        os.close(fd)
    if whole.hexdigest() != rec['sha256']:
        raise media.Gone('changed')
    return out


def _split(page, rec):
    if rec['bytes'] > MAX_BYTES:
        recs = _pieces(rec, MAX_BYTES)
        if page.private(recs):
            return 'split', len(recs)
    sizes = [min(INLINE, rec['bytes'] - o) for o in range(0, rec['bytes'], INLINE)]
    if not page.room(sizes):
        return '', 0
    # No download slot is free: small stored copies still travel as ordinary attachments.
    recs = _pieces(rec, INLINE)
    for r in recs:
        fd = media.open_rel(r['root'], list(r['parts']))
        try:
            data = os.pread(fd, r['bytes'], r['offset'])
        finally:
            os.close(fd)
        blob = page.scanner._put(data)
        if blob != r['sha256']:
            raise Stuck('storage' if blob is None else 'gone')
        store = str(page.scanner.store)
        # 'generated': served only from the stored copy, never from the whole source file.
        r.update(blob=blob, store=store, generated=True, offset=0)
    for r in recs:
        page.inline(r)
    return 'split_inline', len(recs)


def deliver(page, ref, skip=None, *, whole=False, name=None):
    """name: shown and saved instead of the file's own, when two folders have the same one.
    → ('private' | 'zip' | 'zip_inline' | 'split' | 'split_inline', pieces). Raises Stuck when no route is left."""
    try:
        rec, folder = _checked(page, ref)
        if name:
            rec = {**rec, 'name': media.bounded_name(name + '.zip' if folder else name)}
        if not page.live():
            raise Stuck('ended')
        if rec['bytes'] <= MAX_BYTES and page.private([rec], skip if skip and skip.get('bytes') == rec['bytes'] else None):
            return 'private', 1
        if whole:
            raise Stuck('busy')
        if not folder and page.archive and (route := _zip(page, rec, ref)):
            return route, 1
        if folder and page.room([rec['bytes']]):
            page.inline(rec)
            return 'zip_inline', 1
        if not page.live():
            raise Stuck('ended')
        route, count = _split(page, rec)
        if count:
            return route, count
        raise Stuck('busy')
    except media.Gone:
        raise Stuck('gone') from None
    except OSError:
        raise Stuck('storage') from None
    except ValueError:                   # bad data, not the disk
        raise Stuck('error') from None
