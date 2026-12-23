"""Pins for a single original dispatch. Never a grant and never stored in the launch cache.

`Original` holds the pins of the process that registered it; `Order` is what stays of it when that process is replaced."""
import hashlib
import json
import os
import stat
import time

from . import accounts, busy_native, cloud, continuation, isolation, preference_values, provenance
from .approval_material import feedback_pairing_live
from .state_present import _present


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).digest()


def _seat(host):
    """The account, harness login and paired devices of this host, all read from its own state."""
    link = cloud.read_cloud(host.st)
    if not link and _present(host.st.cloud_path):
        raise ValueError('unreadable link')
    account = (link['api'], link['host_id'], link['tenant']['slug'], link['linked_at']) if link else None
    harness = accounts.load(host.st.root)['harness'].get(host.agent.kind, {})
    devices = sorted((did, row.get('pair_revision')) for did, row in host.st.devices().items())
    return [account, harness.get("active"), harness.get("switched"), devices]


def _identity(host):
    agent = host.agent
    session = getattr(agent, 'session', None)
    return digest([busy_native._authority(host), *_seat(host), str(host.hist.epoch), getattr(host, 'isolation_epoch', None),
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
        self.identity = _identity(host)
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
                    and self.identity == _identity(host)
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
        now = getattr(host.agent, 'session', None)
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
                # The same process on another conversation was moved there, not restarted.
                and (order.process is None or not isinstance(now, dict)
                     or (now.get('pid'), now.get('procStart')) != order.process[:2] or now.get('sessionId') == order.process[2])
                and (entered or (not root.expired and self.launch.chain(self.chain) is not None)))


class Order:
    """vr-queued-ticket-1222: a queued order stays with what was registered, not with the process that registered it.

    Bound to the command, folder and arguments (the contract), the owner (source, device, its signing key), this host and
    seat, the boot and the estop record. Kept in <state>/busy/orders.json until the order starts, is withdrawn or runs out.
    No ticket secret is stored, and the record grants nothing beyond this one start."""
    SOURCES = ('phone', 'terminal', 'wechat', 'telegram', 'email')
    PINS = ('contract', 'unit', 'source', 'device', 'key', 'seat', 'boot', 'estop', 'until', 'wall')

    def __init__(self, ticket, pins, original=None):
        self.ticket, self.original, self.ended = ticket, original, False
        self.isolation_epoch = self.process = None
        for name in self.PINS:
            setattr(self, name, pins[name])

    @classmethod
    def capture(cls, host, ticket):
        """Only the owner's own direct order. A friend, another seat or a hook keeps the process-bound rule."""
        original = ticket.original
        source = provenance.normalize(original.source)
        boot = host.busy.launch.boot
        if ('sealed' in ticket.contract or not boot or source.get('role') != 'owner' or source.get('kind') not in cls.SOURCES
                or not provenance.owner_intent(source, original.send)):
            return None
        order = cls(ticket, dict(contract=digest(ticket.contract).hex(), unit=ticket.unit, source=source['kind'],
                                 device=original.root.device, key=cls._key(host, original.root.device), seat=cls._where(host),
                                 boot=boot, estop=cls._estop(host), until=original.until, wall=original.wall), original)
        order.isolation_epoch = getattr(host, 'isolation_epoch', None)
        session = getattr(host.agent, 'session', None)
        if isinstance(session, dict):
            order.process = session.get('pid'), session.get('procStart'), session.get('sessionId')
        return order

    @staticmethod
    def _key(host, device):
        key = host.st.sign_key(device) if device else None
        return hashlib.sha256(key).hexdigest() if key else None

    @staticmethod
    def _estop(host):
        return [bool(host.estop.get('on')), host.estop.get('at', 0)]

    @staticmethod
    def _where(host):
        epoch = str(host.hist.epoch) if host.hist.on else None      # without a history file it is only the serve start time
        return digest([host.st.signing_pub().hex(), *_seat(host), host.agent.kind, (host.agent_cfg or {}).get('dir'), epoch,
                       preference_values.get(host.preferences, isolation.KEY, None)]).hex()

    def live(self, host, entered):
        try:
            ticket = self.ticket
            return (not self.ended and host.agent is not None and not host.stopped() and not host.stopping.is_set()
                    and continuation.enabled(host.agent) and self.boot == host.busy.launch.boot
                    and self.estop == self._estop(host) and self.contract == digest(ticket.contract).hex()
                    and self.unit == ticket.unit and not ticket.inspection and not ticket.depth
                    and (self.source != 'phone' or self.key is not None) and self.key == self._key(host, self.device)
                    and self.seat == self._where(host)
                    and (entered or (time.monotonic() < self.until and time.time() < self.wall))
                    and (self.original is None or self.original.carried(self, entered)))
        except (OSError, AttributeError, KeyError, TypeError, ValueError, IndexError):
            return False

    def settle(self):
        """serve is stopping: what only its memory knows about the owner's own message is decided now."""
        if self.original is not None and self.original.send.state in ('cancelled', 'failed'):
            self.ended = True
