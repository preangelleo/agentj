"""Page-local, serialized media scans. History and owner routes keep their authorities."""
import asyncio
import copy
import re
from . import attachment_delivery as delivery, media, privacy


def explicit(text):
    return '\n'.join(m.group(0) for m in media._MDLINK.finditer(media._strip_fences(text)))


def unscanned(host, tid, reason, row={}):
    page = host.hist.get(tid) or row.get('page') or {}
    if ((row or page.get('end') != 'open') and media.refs((page.get('reply') or {}).get('text') or '')
            or delivery.owed(row)):
        delivery.dropped(host, tid, reason)


def schedule(host, tid):
    if tid is None:
        return
    if not host.media.workdir:
        return unscanned(host, tid, 'no_workdir')
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return unscanned(host, tid, 'no_loop')
    pages = getattr(host, '_media_pages', None)
    if pages is None:
        pages = host._media_pages = {}
    row = pages.get(tid)
    if row is None:
        frozen = copy.copy(host.media)
        cwd = host.media.current()
        frozen.current = lambda: cwd
        row = pages[tid] = {'generation': 0, 'scanner': frozen, 'job': None, 'keys': set()}
    row['page'] = page = host.hist.get(tid) or row.get('page') or {}
    if page.get('end') != 'open' or not host.hist.get(tid):
        delivery.settle_folder(host, row)
        delivery.capture(host, row, tid)
    row['generation'] += 1
    if row['job'] is not None and not row['job'].done():
        return
    job = row['job'] = loop.create_task(scan(host, tid, row))
    host.media_jobs.add(job)
    job.add_done_callback(host.media_jobs.discard)
    # Bounded transient bookkeeping; active jobs are never evicted.
    for old in list(pages):
        if len(pages) <= 128:
            break
        if old != tid and pages[old]['job'].done():
            pages.pop(old)


async def scan(host, tid, row):
    while True:
        await asyncio.sleep(.08)
        generation = row['generation']
        page = host.hist.get(tid)
        if page is None:
            return unscanned(host, tid, 'page_gone', row)
        ids = next((ids for ids in host.hist.parts.values() if tid in ids), [tid])
        text = '\n\n'.join(x['reply']['text'] for x in (host.hist.get(i) for i in ids) if x)
        text = re.sub(r':(?:codex-(?:file-)?citation|file-citation)\{[^}]*\}', '', text)
        if page.get('end') == 'open':
            text = explicit(text)
        sender = row.get('sender')
        pack = (page.get('end') == 'done' and sender and sender.turn in ids and delivery.live(host, row)
                and (host.hist.get(ids[0]) or {}).get('src', {}).get('k') == 'phone')
        def refused():
            if host.hist.get(tid) is not page:
                return 'page_gone'
            return delivery.refusal(host, row) if sender else None

        def current():
            return generation == row['generation'] and not refused()

        def given_up():
            why = refused()
            if why and (media.refs(text) or delivery.owed(row)):
                delivery.dropped(host, tid, why)
            return why

        if given_up():
            return
        detail = {'pack': bool(pack), 'archives': {}}
        try:
            options = {'delivery': detail} if page.get('end') != 'open' and explicit(text) else {}
            items, skips, keys = await asyncio.to_thread(row['scanner'].scan_keys, text, ids[0], **options)
        except Exception:
            host.st.log('media_scan_fail', turn=tid)
            items, keys = [], []
            skips = [{'name': privacy.owner_text(r.path.rsplit('/', 1)[-1])[:media.NAME_MAX], 'why': 'failed'} for r in media.refs(text) if r.explicit]
        if generation != row['generation']:
            continue
        if given_up():
            return
        if page.get('end') != 'open':
            # Only server-resolved explicit references become download offers; phone never sends a path.
            for ref in media.refs(text):
                if not ref.explicit:
                    continue
                skip = next((x for x in skips if x.get('why') == 'too_big' and x.get('ref') == ref.text), None)
                item = next((x for x in items if x.get('ref') == ref.text and x.get('bytes', 0) >= 8 * media.MIB), None)
                target = item if item is not None else skip
                if target is None:
                    continue
                try:
                    if not current():
                        break
                    archive = detail['archives'].get(ref.text)
                    if skip or archive:
                        if archive and skip:
                            await asyncio.to_thread(row['scanner'].register, archive, ids[0])
                            await asyncio.to_thread(row['scanner']._gc)
                        if not current():
                            break
                        card = await asyncio.to_thread(host.private_files.fallback, row['scanner'], ref, tid, archive, current)
                    else:
                        card = await asyncio.to_thread(host.private_files.offer, row['scanner'], ref, turn=tid, direct=True)
                    if not current():
                        break
                    if card:
                        target['download'] = card
                except (OSError, ValueError, media.Gone):
                    pass  # keep the honest existing too_big note
        if generation != row['generation']:
            continue
        if given_up():
            return
        if keys:
            from . import owner_route
            fresh = [pair for pair in keys if pair[1].get('sha256') not in row['keys']]
            row['keys'].update(pair[1].get('sha256') for pair in fresh)
            if fresh:
                await owner_route.offer_files(host, fresh, getattr(host, 'lang', 'zh'))
        if generation != row['generation']:
            continue
        if given_up():
            return
        items, skips = delivery.kept(row, page, items, skips)
        items, skips = delivery.merged(row, text, items, skips)     # a rescan keeps what the rescue already added
        if items or skips or page.get('media') or page.get('media_skip'):
            host.hist_update(tid, media=(items, skips))
            host.st.log('media_page', turn=tid, status=f'{len(items)}/{len(skips)}')
        await delivery.finish(host, row, ids, page, items, skips, text)
        return
