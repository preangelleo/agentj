"""Single-use, ordered queue status observations. A transcript can only consume evidence."""
import hashlib
import time
import uuid

from . import continuation, queued_transport
from .queued_authority import digest


def ambiguous(agent):
    """A skipped journal record must never bridge two parts of an active queue proof."""
    host = agent.host
    book = getattr(host, 'dispatch_registrations', None)
    if (getattr(host, '_queue_delivery', None) or
            (book and (book.tickets or any(not r.admitted or r.controlled for r in book.runs.values())))):
        continuation.other_input(agent)


def tool_results(item):
    msg = item.get('message')
    blocks = msg.get('content') if isinstance(msg, dict) else None
    return (not item.get('isMeta') and 'origin' not in item and 'turnOrigin' not in item
            and isinstance(blocks, list) and bool(blocks)
            and all(isinstance(b, dict) and b.get('type') == 'tool_result'
                    and isinstance(b.get('tool_use_id'), str) and b['tool_use_id'] for b in blocks))


def observe(agent, item, offset, text, journal, raw):
    """One event-loop operation. Nothing in the record can create an observation."""
    host = agent.host
    try:
        book = host.dispatch_registrations
        mid = item['origin']['msg_id']
        sent = host.queued_notice_receipts.pop(mid)
        if getattr(host, '_queue_delivery', None) is not None:
            if raw != queued_transport._wire(item) + b'\n':
                return False
            queued_transport.acknowledge(agent, sent, item, journal)
        ack = host.queued_notice_acks.pop(mid)
        session = agent.session
        receiver = (session['pid'], session['procStart'], session['pidDomain'].rsplit(':pid:', 1)[1],
                    session['sessionId'])
        origin = item['origin']
        if (ack is sent or sent != ack or host.queued_notice_receipts or host.queued_notice_acks
                or sent.boot is not book or sent.epoch is not agent.__dict__.get('_queue_epoch')
                or host.agent is not agent or sent.receiver != receiver or item['sessionId'] != receiver[3]
                or sent.sequence != book.notice_sequence + 1 or sent.offset != offset
                or sent.msg_id != mid or str(uuid.UUID(mid, version=4)) != mid
                or sent.sender[:3] != (origin['verifiedPeerPid'], origin['verifiedPeerProcStart'], receiver[2])
                or sent.producer[2] != receiver[2] or not sent.sender[3] or not sent.producer[3]
                or not sent.task or sent.frame_digest != digest(item)
                or sent.content_digest != hashlib.sha256(text.encode()).digest()
                or not 0 < sent.wall - time.time() <= 30 or not 0 < sent.mono - time.monotonic() <= 30):
            return False
        book.notice_sequence = sent.sequence
        book.notified(agent)
        return True
    except (OSError, AttributeError, ValueError, IndexError, KeyError, TypeError, UnicodeError):
        return False
