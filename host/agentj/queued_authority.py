"""Pins for a single original dispatch. Never a grant and never stored in the launch cache.

`Original` holds the pins of the process that registered it; `Order` is what stays of it when that process is replaced."""
import contextlib
from datetime import datetime
import hashlib
import itertools
import json
import os
import stat
import time

from . import accounts, busy_native, cloud, continuation, isolation, owner_channels, preference_values, provenance, shared_hook
from .approval_material import feedback_pairing_live
from .state_present import _present


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).digest()


def _seat(host, device=None):
    """The account, harness login and the pairing of the ordering `device`, all read from this host's own state. Another
    phone paired meanwhile changes nothing about the order (review-1223 P8)."""
    link = cloud.read_cloud(host.st)
    if not link and _present(host.st.cloud_path):
        raise ValueError('unreadable link')
    account = (link['api'], link['host_id'], link['tenant']['slug'], link['linked_at']) if link else None
    harness = accounts.load(host.st.root)['harness'].get(host.agent.kind, {})
    pairing = (host.st.devices().get(device) or {}).get('pair_revision') if device else None
    return [account, harness.get("active"), harness.get("switched"), pairing]


def _identity(host, device=None):
    agent = host.agent
    session = getattr(agent, 'session', None)
    return digest([busy_native._authority(host), *_seat(host, device), str(host.hist.epoch), getattr(host, 'isolation_epoch', None),
                   [session.get(k) for k in ('pid', 'sessionId', 'startedAt', 'procStart', 'pidDomain')]
                   if isinstance(session, dict) else continuation._session(agent)[0]])


class Original:
    """Captured only on the original owner branch. No additional signing material."""
    def __init__(self, host, grant, chain, contract, unit):
        self.host, self.agent, self.grant = host, host.agent, grant
        self.book, self.launch, self.hist = host.dispatch_registrations, host.busy.launch, host.hist
        self.chain, self.unit, self.command = chain, unit, digest(contract)
        self.roots, self.epoch = grant.roots, grant.epoch
        self.root, = self.roots
        root = self.root
        self.send, self.anchor = root.send, root.roster
        self.source, self.origin, self.record = grant.original
        self.turn, self.device = self.send.turn, self.send.device
        self.values = digest([self.source, self.origin, self.send.text])
        self.identity = _identity(host, self.device)
        self.generation = self.agent.__dict__.setdefault('_queue_epoch', grant.epoch)
        self.withdrawal = self.agent.__dict__.setdefault('_dispatch_epoch', grant.epoch)
        self.until, self.wall = root.until, root.wall
        self.kernel = None
        if "sealed" in contract and isinstance(getattr(self.agent, "session", None), dict):
            self.kernel = self._process()
            self.journal = self.agent.transcript.lstat()
            if not stat.S_ISREG(self.journal.st_mode):
                raise ValueError

    def caught_up(self):
        """No unclassified record may cross the final release boundary."""
        if self.kernel is None:
            return True
        try:
            info = self.agent.transcript.lstat()
            return (os.path.samestat(info, self.journal) and info.st_size == self.agent.offset
                    and not self.agent.discard_line)
        except (OSError, AttributeError):
            return False

    def _process(self):
        from .queued_transport import process, image
        session = self.agent.session
        pid = session['pid']
        row = process(pid, session['sessionId'])
        if row[1] != session['procStart'] or not session['pidDomain'].endswith(':pid:' + row[2]):
            raise ValueError
        return row, image(pid)

    def live(self, ticket, table, entered, held=False):
        """`held`: a claimed, waiting run. Other session input cannot end it; withdrawals still do."""
        from .same_owner import live_forward
        try:
            host, agent, root, send = self.host, self.agent, self.root, self.send
            session = getattr(agent, 'session', None)
            if isinstance(session, dict):
                pid, start = session.get('pid'), session.get('procStart')
                if not start or pid not in table or table[pid][2] != start:
                    return False
            return ((self.kernel is None or self._process() == self.kernel)
                    and host.agent is agent and agent.host is host and host.dispatch_registrations is self.book
                    and host.busy.launch is self.launch and host.hist is self.hist
                    and (held or self.generation is agent.__dict__.get('_queue_epoch'))
                    and self.withdrawal is agent.__dict__.get('_dispatch_epoch')
                    and ticket.grant is self.grant and self.grant.agent is agent
                    and self.grant.epoch is self.epoch and self.grant.roots is self.roots
                    and root.roster is self.anchor and root.send is send and self.anchor.agent is agent
                    and root.until == self.until and root.wall == self.wall
                    and self.turn == send.turn and self.device == send.device
                    and send.source is self.source and send.approval_origin is self.origin
                    and host.__dict__.get('_approval_origins', {}).get(self.turn) is self.record
                    and self.record == self.origin == root.origin
                    and self.values == digest([send.source, send.approval_origin, send.text])
                    and (provenance.owner_intent(self.source, send) or live_forward(host, send))
                    and self.identity == _identity(host, self.device)
                    and ticket.chain == self.chain and ticket.unit == self.unit
                    and not ticket.inspection and not ticket.depth and digest(ticket.contract) == self.command
                    and continuation.enabled(agent) and root.authority_live()
                    and (entered or (not root.expired and time.monotonic() < self.until
                                     and time.time() < self.wall and self.launch.chain(self.chain) is not None)))
        except (OSError, AttributeError, KeyError, TypeError, ValueError, IndexError):
            return False

    def carried(self, order, entered):
        """Every in-memory pin except the session process: that one may be replaced (Agent restart, terminal resume)."""
        host, root, send, ticket = self.host, self.root, self.send, order.ticket
        return (host.dispatch_registrations is self.book and host.busy.launch is self.launch and host.hist is self.hist
                and ticket.grant is self.grant and self.grant.epoch is self.epoch and self.grant.roots is self.roots
                and root.roster is self.anchor and root.send is send and self.anchor.agent is self.agent
                and root.until == self.until and root.wall == self.wall
                and self.turn == send.turn and self.device == send.device
                and send.source is self.source and send.approval_origin is self.origin
                and host.__dict__.get('_approval_origins', {}).get(self.turn) is self.record
                and self.record == self.origin == root.origin
                and self.values == digest([send.source, send.approval_origin, send.text])
                and root.source == provenance.normalize(send.source) and send.state not in ('cancelled', 'failed')
                and root.state is host.st and root.estop is host.estop and str(host.hist.epoch) == root.epoch
                and order.isolation_epoch == getattr(host, 'isolation_epoch', None) and feedback_pairing_live(host, send)
                and (entered or (not root.expired and self.launch.chain(self.chain) is not None)))


def _opened_by_clear(path):
    """When a `/clear` opened this Claude Code conversation, 0 if none did. Its first records say so."""
    with open(path, encoding='utf-8', errors='replace') as lines:
        for line in itertools.islice(lines, 40):
            if '<command-name>/clear</command-name>' in line:
                row = json.loads(line)
                words = row.get('message', {}).get('content')
                if row.get('type') == 'user' and isinstance(words, str) and words.startswith('<command-name>/clear</command-name>'):
                    return datetime.fromisoformat(row['timestamp']).timestamp()
    return 0


class Order:
    """vr-queued-ticket-1222: a queued order stays with what was registered, not with the process that registered it.

    Bound to the command, folder and arguments (the contract), the owner (source, device, its signing key, the binding of the
    channel it came through), this host and seat, the conversation, the boot and the estop record. Kept in
    <state>/busy/orders.json until the order starts, is withdrawn or runs out.
    No ticket secret is stored, and the record grants nothing beyond this one start."""
    PINS = ('contract', 'unit', 'source', 'device', 'key', 'channel', 'seat', 'process', 'boot', 'estop', 'until', 'wall')
    LATER = ('channel', 'process')       # 0.33.2 wrote its orders without these, and every paired phone into `seat`

    def __init__(self, ticket, pins, original=None):
        self.ticket, self.original, self.ended = ticket, original, False
        self.isolation_epoch, self.unread = None, False
        self.old = not any(name in pins for name in self.LATER)
        for name in self.PINS:
            setattr(self, name, None if self.old and name in self.LATER else pins[name])

    def pins(self):
        return {name: getattr(self, name) for name in self.PINS if not (self.old and name in self.LATER)}

    @classmethod
    def capture(cls, host, ticket):
        """Only the owner's own direct order. A friend, another seat or a hook keeps the process-bound rule."""
        original = ticket.original
        source = provenance.normalize(original.source)
        boot = host.busy.launch.boot
        channel = owner_channels.bound(host, source)
        if ('sealed' in ticket.contract or not boot
                or source.get('role') != 'owner' or source.get('kind') not in provenance.OWNER_KINDS
                or channel is None and provenance.owner_channel(source) is not None        # no longer bound
                or not provenance.owner_intent(source, original.send)):
            return None
        session = getattr(host.agent, 'session', None)
        process = [session.get(k) for k in ('pid', 'procStart', 'sessionId')] if isinstance(session, dict) else None
        order = cls(ticket, dict(contract=digest(ticket.contract).hex(), unit=ticket.unit, source=source['kind'],
                                 device=original.root.device, key=cls._key(host, original.root.device), seat=cls._where(host, original.root.device),
                                 channel=channel, process=process,
                                 boot=boot, estop=cls._estop(host), until=original.until, wall=original.wall), original)
        order.isolation_epoch = getattr(host, 'isolation_epoch', None)
        return order

    def bound(self, host):
        """The channel the owner gave this order through is still bound as it was then."""
        if self.source not in provenance.BOUND_KINDS:
            return self.source in provenance.OWNER_KINDS       # a phone or the terminal has no channel to unbind
        now = owner_channels.read(host, self.source).values()
        if isinstance(self.channel, list):       # from 0.33.2, which of his addresses it was is not known: all of them
            return bool(self.channel) and all(row in now for row in self.channel)
        return self.channel is not None and self.channel in now

    def _renew(self, host):
        """An order 0.33.2 left behind, once: by that version's own rule first, then what it did not write down has to be
        shown by what else is on disk. What cannot be told counts against the order. After this it is one of today's."""
        from . import shared
        given = self.wall - continuation.TTL     # when the owner's message came in
        # That version took no work from Telegram.
        if self.source == 'telegram' or self.seat != self._where(host, self.device, old=True) or self._cleared_since(host, given):
            return False
        channel = owner_channels.unchanged_since(host, self.source, given) if self.source in provenance.BOUND_KINDS else None
        if channel == []:
            return False
        session = getattr(host.agent, 'session', None)
        if not isinstance(session, dict) and (sid := host.st.agent_session(host.agent.kind)):
            rows = shared.claude_sessions(host.agent_cfg['dir'], sid) if host.agent.kind == 'claude' else []
            session = rows[0] if rows else {'sessionId': sid}
        self.process = [session.get(k) for k in ('pid', 'procStart', 'sessionId')] if isinstance(session, dict) else None
        self.seat, self.channel, self.old = self._where(host, self.device), channel, False
        return True

    def _cleared_since(self, host, given):
        """Whose conversation it was is not written down either, so any one of this folder cleared since then counts. Claude
        Code opens the conversation after a `/clear` with that command, also where no hook of ours recorded it."""
        from . import shared
        if not host.hist.on and _present(host.hist.meta_path) and host.hist.meta_path.stat().st_ctime > given:
            return True                  # `history clear --all` with history off: the only thing that writes this file then
        try:
            for path in (host.st.root / shared_hook.CLEARED).iterdir():
                if shared_hook.SID.fullmatch(path.name) and int(path.read_text()) >= self.ticket.issue_tick:
                    return True
        except FileNotFoundError:
            pass
        if host.agent.kind != 'claude':
            return False
        folder = host.agent_cfg['dir']
        for folder in {folder, os.path.realpath(folder)}:
            with contextlib.suppress(FileNotFoundError), os.scandir(shared.claude_transcript(folder, 'x').parent) as rows:
                if any(row.name.endswith('.jsonl') and row.stat().st_mtime >= given and _opened_by_clear(row.path) >= given
                       for row in rows):
                    return True
        return False

    def _cleared(self, host):
        """Its conversation was cleared after it was given. Claude Code's own SessionEnd hook wrote that down, also while
        no serve was running and whether or not that terminal is still open (shared_hook.note_cleared)."""
        sid = self.process and self.process[2]
        if not isinstance(sid, str) or not shared_hook.SID.fullmatch(sid):
            return False
        try:
            return int((host.st.root / shared_hook.CLEARED / sid).read_text()) >= self.ticket.issue_tick
        except FileNotFoundError:
            return False

    def _moved(self, host):
        """The process that gave the order is still there but on another conversation: `/clear`, not a restart."""
        if self.process is None or self.process[0] is None:
            return False
        now = getattr(host.agent, 'session', None)
        if not isinstance(now, dict):            # a starting serve has not attached yet; the session's own record knows
            from . import shared
            rows = shared.claude_sessions(host.agent_cfg['dir']) if host.agent.kind == 'claude' else []
            now = next((r for r in rows if [r.get('pid'), r.get('procStart')] == self.process[:2]), {})
        return [now.get('pid'), now.get('procStart')] == self.process[:2] and now.get('sessionId') != self.process[2]

    @staticmethod
    def _key(host, device):
        key = host.st.sign_key(device) if device else None
        return hashlib.sha256(key).hexdigest() if key else None

    @staticmethod
    def _estop(host):
        return [bool(host.estop.get('on')), host.estop.get('at', 0)]

    @staticmethod
    def _where(host, device, old=False):
        epoch = str(host.hist.epoch) if host.hist.on else None      # without a history file it is only the serve start time
        seat = _seat(host, device)
        if old:                          # as 0.33.2 counted it
            seat[-1] = sorted((did, row.get('pair_revision')) for did, row in host.st.devices().items())
        return digest([host.st.signing_pub().hex(), *seat, host.agent.kind, (host.agent_cfg or {}).get('dir'), epoch,
                       preference_values.get(host.preferences, isolation.KEY, None)]).hex()

    def live(self, host, entered):
        self.unread = False
        try:
            ticket = self.ticket
            return (not self.ended and host.agent is not None and not host.stopped() and not host.stopping.is_set()
                    and continuation.enabled(host.agent) and self.boot == host.busy.launch.boot
                    and self.estop == self._estop(host) and self.contract == digest(ticket.contract).hex()
                    and self.unit == ticket.unit and not ticket.inspection and not ticket.depth
                    and (self.source != 'phone' or self.key is not None) and self.key == self._key(host, self.device)
                    and (not self.old or self._renew(host)) and self.seat == self._where(host, self.device) and self.bound(host)
                    and not self._moved(host) and not self._cleared(host)
                    and (entered or (time.monotonic() < self.until and time.time() < self.wall))
                    and (self.original is None or self.original.carried(self, entered)))
        except OSError:
            self.unread = True           # not an answer: the Book keeps the order and asks again
            return False
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            return False

    def settle(self):
        """serve is stopping: what only its memory knows about the owner's own message is decided now."""
        if self.original is not None and self.original.send.state in ('cancelled', 'failed'):
            self.ended = True
