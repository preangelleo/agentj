"""Opt-in Linux session adapter for a fixed queue status. No command or free text API.

Only the registered session process can listen. The receiving adapter commits
through its own ordered journal writer. Host never appends to a transcript.
"""
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import socket
import struct
import time
import uuid

from . import peer_origin
from .queued_authority import digest

TEXT = 'A registered background command is waiting to start.'
LIMIT = 4096


@dataclass(frozen=True)
class Record:
    boot: object
    epoch: object
    producer: tuple
    sender: tuple
    receiver: tuple
    task: str
    sequence: int
    offset: int
    msg_id: str
    content_digest: bytes
    frame_digest: bytes
    wall: float
    mono: float


def process(pid, session):
    proc = Path('/proc')
    root = proc / str(pid)
    ns = os.readlink(root / 'ns/pid').split(':', 1)[1]
    start = peer_origin._stat(proc, pid)
    if (not start or not session or ns != peer_origin._ns() or peer_origin._uid(proc, pid) != os.getuid()):
        raise ValueError
    return (pid, start[2], ns, session)


def image(pid):
    info = os.stat(f'/proc/{pid}/exe')
    return info.st_dev, info.st_ino


def _address(receiver):
    return b'\0agentj.queue.v1.' + digest(receiver).hex().encode()


def _packet(channel, peer):
    data, aux, flags, _ = channel.recvmsg(LIMIT, socket.CMSG_SPACE(12))
    if (not data or flags or len(aux) != 1 or aux[0][:2] != (socket.SOL_SOCKET, socket.SCM_CREDENTIALS)
            or struct.unpack('3i', aux[0][2])[:2] != (peer[0], os.getuid())
            or process(peer[0], peer[3]) != peer):
        raise ValueError
    return data


def _peer(channel, peer):
    actual = channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    if struct.unpack('3i', actual)[:2] != (peer[0], os.getuid()) or process(peer[0], peer[3]) != peer:
        raise ValueError


def _frame(sender, receiver, sequence, mid):
    return dict(type='user', isMeta=True, sessionId=receiver[3], queueSequence=sequence,
                origin=dict(kind='peer', fromMode='prompting', verifiedPeerPid=sender[0],
                            verifiedPeerProcStart=sender[1], msg_id=mid),
                message=dict(role='user', content=TEXT))


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def _receipt(frame, offset):
    return _wire([frame['origin']['msg_id'], frame['queueSequence'], offset, digest(frame).hex()])


class Receiver:
    """Session-side endpoint. Pin the supervising Host at startup, never from an incoming frame."""
    def __init__(self, session, host_pid, host_start):
        self.receiver = process(os.getpid(), session)
        self.sender = process(host_pid, session)
        if self.sender[1] != host_start or host_pid == os.getpid():
            raise ValueError
        self.sequence = 0
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        self.listener.bind(_address(self.receiver))
        self.listener.listen(1)

    def receive(self, commit):
        channel, _ = self.listener.accept()
        with channel:
            channel.settimeout(5)
            _peer(channel, self.sender)
            frame = json.loads(_packet(channel, self.sender))
            mid = frame['origin']['msg_id']
            expected = _frame(self.sender, self.receiver, self.sequence + 1, mid)
            if str(uuid.UUID(mid, version=4)) != mid or digest(frame) != digest(expected):
                raise ValueError
            offset = commit(_wire(expected) + b'\n')
            if type(offset) is not int or offset < 0:
                raise ValueError
            self.sequence += 1
            channel.sendall(_receipt(expected, offset))


def discard(host):
    pending = host.__dict__.pop('_queue_delivery', None)
    if pending:
        pending[0].close()
        pending[1].cancel()
    for name in ('queued_notice_receipts', 'queued_notice_acks'):
        host.__dict__.get(name, {}).clear()


def _expired(agent, record):
    from . import continuation
    host = agent.host
    if getattr(host, 'queued_notice_receipts', {}).get(record.msg_id) is record:
        discard(host)
        continuation.invalidate(agent)


def waiting(book, run):
    """Only the first authenticated wait of a sealed direct dispatch produces a transition."""
    import asyncio
    from . import continuation
    host, agent = book.host, book.host.agent
    session = getattr(agent, 'session', None)
    if not isinstance(session, dict) or 'sealed' not in run.ticket.contract:
        return
    channel = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        if getattr(host, '_queue_delivery', None):
            raise ValueError
        receiver = process(session['pid'], session['sessionId'])
        if receiver[1] != session['procStart'] or not session['pidDomain'].endswith(':pid:' + receiver[2]):
            raise ValueError
        channel.setblocking(False)
        channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        try:
            channel.connect(_address(receiver))
        except ConnectionRefusedError:
            return  # no adapter installed, no status sent, no exception to normal revocation
        _peer(channel, receiver)
        producer = process(run.pid, run.ticket.unit)
        if producer[1] != run.start or not os.path.samefile(f'/proc/{run.pid}/exe', '/proc/self/exe'):
            raise ValueError
        sender = process(os.getpid(), session['sessionId'])
        mid = str(uuid.uuid4())
        if book.notice_receiver != receiver:
            book.notice_receiver, book.notice_sequence = receiver, 0
        seq = book.notice_sequence + 1
        frame = _frame(sender, receiver, seq, mid)
        journal = agent.transcript.stat()
        if journal.st_size != agent.offset:
            raise ValueError
        record = Record(book, agent._queue_epoch, producer, sender, receiver, run.item['key'], seq,
                        agent.offset, mid, hashlib.sha256(TEXT.encode()).digest(), digest(frame),
                        time.time() + 30, time.monotonic() + 30)
        images = tuple(image(p[0]) for p in (producer, sender, receiver))
        host.queued_notice_receipts, host.queued_notice_acks = {mid: record}, {}
        timer = asyncio.get_running_loop().call_later(30, _expired, agent, record)
        host._queue_delivery = channel, timer, run, journal, images
        channel.sendall(_wire(frame))
        channel = None  # owned by the pending slot
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
        continuation.invalidate(agent)
    finally:
        if channel is not None:
            channel.close()


def acknowledge(agent, record, frame, journal):
    """Nonblocking. An absent or late kernel receipt cannot save a wait."""
    host = agent.host
    channel, timer, run, before, images = host._queue_delivery
    peers = record.producer, record.sender, record.receiver
    if (not os.path.samestat(before, journal) or not os.path.samestat(before, agent.transcript.stat())
            or record.boot.runs.get(record.task) is not run or not run.waiting
            or any(process(p[0], p[3]) != p for p in peers)
            or tuple(image(p[0]) for p in peers) != images
            or _packet(channel, record.receiver) != _receipt(frame, record.offset)):
        raise ValueError
    channel.close()
    timer.cancel()
    del host._queue_delivery
    host.queued_notice_acks[record.msg_id] = replace(record, frame_digest=digest(frame))
