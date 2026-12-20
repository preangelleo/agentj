"""Pins for a single original dispatch. Never a grant and never stored in the launch cache."""
import hashlib
import json
import os
import stat
import time

from . import accounts, busy_native, cloud, continuation, provenance


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).digest()


def _identity(host):
    agent = host.agent
    session = getattr(agent, 'session', None)
    link = cloud.read_cloud(host.st)
    if not link and host.st.cloud_path.exists():
        raise ValueError('unreadable link')
    account = (link['api'], link['host_id'], link['tenant']['slug'], link['linked_at']) if link else None
    harness = accounts.load(host.st.root)['harness'].get(agent.kind, {})
    devices = sorted((did, row.get('pair_revision')) for did, row in host.st.devices().items())
    return digest([busy_native._authority(host), account, harness.get("active"), harness.get("switched"),
                   devices, str(host.hist.epoch), getattr(host, 'isolation_epoch', None),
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
