"""Independent Claude source evidence from its Host-owned output pipe."""
import asyncio
import contextlib
import contextvars
import copy
import time
from dataclasses import dataclass

from . import approval_review, continuation, provenance, trust_taint

KEEP = 512
LAUNCH_TTL = 3600
HOLD_SILENCE = 30
HOLD_MAX = 120        # s one Host input waits at most
CHILD_WAIT = 2.0
UNKNOWN = object()
_ACTIVE = contextvars.ContextVar('claude_native_approval', default=None)


@dataclass
class Launch:
    roster: object
    send: object
    source: dict
    origin: dict
    epoch: str
    estop: object
    state: object
    device: str | None
    key: bytes | None
    until: float
    wall: float
    expired: bool = False

    @classmethod
    def capture(cls, roster, send, ttl=LAUNCH_TTL):
        host = roster.agent.host
        if send is None or roster.agent.cur_send is not send:
            return None
        source = provenance.normalize(send.source)
        origin = getattr(send, 'approval_origin', None)
        epoch = str(host.hist.epoch)
        if (not provenance.owner_intent(source, send) or not isinstance(origin, dict)
                or origin.get('verified') is not True or origin.get('suspicious')
                or origin.get('session') != epoch or origin.get('message_id') != send.turn
                or origin != host.__dict__.get('_approval_origins', {}).get(send.turn)):
            return None
        device = send.device if source.get('kind') == 'phone' else None
        key = host.st.sign_key(device) if device else None
        if source.get('kind') == 'phone' and not key:
            return None
        until, wall = time.monotonic() + ttl, time.time() + ttl
        if ttl == continuation.TTL:
            until = float(origin['host_received_monotonic']) + ttl
            wall = origin['time'] / 1000 + ttl
        return cls(roster, send, source, copy.deepcopy(origin), epoch, host.estop, host.st, device, key, until, wall)

    def live(self):
        self.expired |= time.monotonic() >= self.until or time.time() >= self.wall
        return not self.expired and self.authority_live()

    def authority_live(self):
        from .approval_material import feedback_pairing_live
        from .hook_service import owner_send
        host = self.roster.agent.host
        return (self.roster.live() and host.st is self.state
                and host.estop is self.estop and str(host.hist.epoch) == self.epoch
                and self.send.state not in ('cancelled', 'failed')
                and self.source == provenance.normalize(self.send.source)
                and self.send.approval_origin == self.origin
                and (self.source.get('kind') != 'hook' or owner_send(host, self.send))
                and (not self.device or (self.state.sign_key(self.device) == self.key
                                         and feedback_pairing_live(host, self.send))))


@dataclass
class Child:
    launch: Launch | None
    task: str
    run: str
    parent_call: str
    external_read: bool = False
    ended: bool = False
    background: bool = False
    owner_background: bool = False

    def live(self):
        return (not self.ended and self.launch is not None
                and self.launch.roster.children.get(self.parent_call) is self
                and (self.launch.authority_live() if self.owner_background else self.launch.live()))


@dataclass
class Call:
    ident: str
    message: str
    tool: str
    digest: str
    is_child: bool
    child: Child | None
    notice: tuple | None
    claimed: bool = False
    conflicting: bool = False
    bracket: object = None
    started: bool = False
    isolated: bool = False
    owner_send: object = None
    waiting: bool = False
    parent: object = None
    task: object = None
    proof: object = None
    run: tuple | None = None
    closed: bool = False
    read: object = None
    prior: Child | None = None
    previous: "Call | None" = None
    reported_run: object = None
    completed: bool = False
    approved: bool = False


class ReadTurn:
    """Short-lived evidence for an exact Read. Never exposed as a Launch or continuation."""
    def __init__(self, roster, launch):
        host = roster.agent.host
        self.launch, self.send, self.bracket = launch, roster.send, roster.bracket
        self.state, self.stop, self.epoch = host.st, host.estop, host.hist.epoch
        self.pairing = getattr(host, '_pairing_epoch', None)
        self.paths = tuple(getattr(self.send, 'report_paths', ()) or ()) if not launch else ()

    def live(self, roster, *, historical=False):
        agent, send = roster.agent, self.send
        h = agent.host
        if not historical and (roster.turn != 'host' or roster.bracket is not self.bracket
                               or not (roster.opener is agent.cur_send is send)):
            return False
        if (not roster.live() or roster.pending or roster.fused
                or h.st is not self.state or h.estop is not self.stop or h.hist.epoch != self.epoch
                or self.pairing != getattr(h, '_pairing_epoch', None) or getattr(h, '_unbinding_all', False)
                or send.state in ('failed', 'cancelled')):
            return False
        if self.launch:
            return self.launch.live()
        return (provenance.unattended_send(send) and (historical or provenance.unattended_turn(agent) == 'system')
                and tuple(getattr(send, 'report_paths', ()) or ()) == self.paths)



class Roster:
    def __init__(self, agent, process):
        self.agent, self.process = agent, process
        self.session = self.pending = self.send = self.notice = self.merged = None
        self.offers, self.children, self.completed, self.calls = {}, {}, {}, {}
        # 0311: init opens a turn ('host' when it names a frame this Host wrote, else 'native'), the root result closes it
        self.written, self.turn, self.opener, self.brackets, self.due, self.seen = {}, None, None, False, 0.0, 0.0
        self.started, self.arrived = {}, {}
        self.owner_runs = {}      # st_EBCNrk: completed root background sub-agents an owner turn launched (owner_background)
        self.bracket, self.batch, self.at = None, [], 0.0
        self.idle, self.fused, self.first, self.owed = False, False, None, False
        self.owing = self.released = False
        self.closed_send = None
        self.counts = [0, 0]
        self.told = False
        self.fore, self.passed, self.blind = set(), 0.0, False
        self.observed = asyncio.Event()
        self.runs, self.receipts, self.recalls = {}, {}, {}
        self.switched = False
        self.interrupted = None

    def _wake(self):
        self.observed.set()
        self.observed = asyncio.Event()

    def live(self):
        agent = self.agent
        host = agent.host
        return (host.agent is agent and agent.proc is self.process and self.process.returncode is None
                and agent.__dict__.get('claude_children') is self and not agent.halting and not host.stopped()
                and not host.stopping.is_set())

    @staticmethod
    def _put(rows, key, value):
        if key in rows:
            return
        rows[key] = value
        if len(rows) > KEEP:
            rows.pop(next(iter(rows)))

    def _trim_children(self):
        if len(self.children) > KEEP:
            oldest_ended = next((key for key, child in self.children.items() if child.ended), None)
            if oldest_ended is not None:
                del self.children[oldest_ended]

    def _trim_calls(self):
        if len(self.calls) > KEEP:
            history = [key for key, call in self.calls.items() if not call.waiting
                       and ((child := self.children.get(key)) is None or child.ended)]
            for key in history[:-KEEP]:
                del self.calls[key]

    @contextlib.contextmanager
    def permission_wait(self, ident):
        call = self.calls[ident]
        call.waiting = True
        try:
            yield
        finally:
            call.waiting = False
            self._trim_calls()

    def sent(self, uuid, send):
        self.accept(send)
        if self.turn == 'native':
            self.notice = None
        self.pending = (uuid, send)
        self._put(self.written, uuid, send)

    def grant(self):
        value = self.notice[1] if self.notice else None
        return value if isinstance(value, continuation.Grant) else None

    def accept(self, send):
        if not self.live() or not continuation.input_message(send):
            return
        if not provenance.owner_intent(getattr(send, 'source', None), send):
            self.revoke(continuation.other_input)

    def revoke(self, end=None):
        (end or continuation.invalidate)(self.agent)
        if self.grant():
            self.notice = (self.notice[0], None, True)

    def _finish(self, event):
        first, self.first = self.first, None
        self.told = False
        self.batch.clear()
        self.arrived.clear()
        self.closed_send = self.agent.cur_send
        self.idle = True
        if first is not None:
            mismatch = first != _run(event)
            if mismatch:
                self.fused = True
                self.revoke()
                self.started.clear()
            self.agent.host.st.log('claude_continuation', id=first, allow=self.counts[0],
                                   deny=self.counts[1], result='fused' if mismatch else 'closed')
            if mismatch:
                continuation.fused(self.agent.host)

    def _open(self, mine, event):
        self.merged = self.interrupted = None
        rows, self.batch = self.batch, []
        self.bracket = object()
        self.notice, self.told = None, False
        if self.first is not None:  # a second init cannot close a granted turn
            self._finish({})
        if not rows or mine:
            return
        run = rows[0][0]
        grant = None
        if ('user_message_uuids' not in event and self.idle and self.pending is None
                and (self.agent.cur_send is None or self.agent.cur_send is self.closed_send)
                and 0 <= self.seen - self.at <= 1 and not self.fused):
            grant = continuation.merge(self.agent, [g for _, g in rows], hop=1)
        self.notice = (run, grant, True)
        if grant is not None:
            self.first, self.counts = run, [0, 0]
            self.agent.host.st.log('claude_continuation', id=run, hop=grant.hop, result='open')
            self.agent.host.activity('turn_start', by='background_done', text='')
            self.agent.host.status_changed()

    def native_open(self):
        now = time.monotonic()
        return (self.turn == 'native' and (bool(self.fore) or now - self.seen < HOLD_SILENCE)) or now < self.due

    async def settled(self):
        """Host input waits while a turn the Host did not open runs. → True when HOLD_MAX ended the wait."""
        start = time.monotonic()
        while start >= self.passed and self.native_open() and self.live():
            if time.monotonic() - start >= HOLD_MAX:
                self.passed = time.monotonic() + 5      # this input's write-side check passes
                self.agent.host.st.log('claude_native_turn', result='hold_expired')
                return True
            await asyncio.sleep(0.1)
        return False

    def note(self, event):
        self.owed = self.released = False
        kind, subtype = event.get('type'), event.get('subtype')
        sid = event.get('session_id')
        if not isinstance(sid, str) or not sid:
            return
        self.seen = time.monotonic()
        fresh = sid != self.session
        parent = event.get('parent_tool_use_id')
        if kind == 'system' and subtype == 'init' and fresh and not parent:
            if self.session is not None:
                self.switched |= bool(self.offers or self.children or self.recalls or self.interrupted)
                self.revoke()
            self.first, self.idle = None, False
            self.batch.clear()
            self.arrived.clear()
            self.session = sid
            self.send = self.notice = None
            for rows in (self.offers, self.children, self.completed, self.calls, self.started, self.fore, self.owner_runs, self.runs, self.receipts, self.recalls):
                rows.clear()
            self.turn = self.opener = self.merged = None
        if sid != self.session:
            return
        if kind == 'system' and subtype == 'init' and not parent:
            ids = event.get('user_message_uuids')
            mine = [self.written[u] for u in ids if isinstance(u, str) and u in self.written] if isinstance(ids, list) else []
            self.released, self.owing = self.owing and not mine, False   # jh1216 F2: another native turn first → old end
            if mine and not self.brackets:
                self.brackets = True
                self.agent.host.st.log('claude_native_turn', result='tracking')
            if self.brackets and (mine or not fresh):
                self._open(mine, event)
                self.turn, self.opener, self.due = ('host', mine[0], 0.0) if mine else ('native', None, 0.0)
                if not mine:
                    self.agent.host.st.log('claude_native_turn', result='open')
            self.idle = False
            return
        if not parent and (kind == 'assistant' or kind == 'user' and event.get('isReplay')
                           or kind == 'command_lifecycle' and event.get('state') in ('queued', 'started')):
            self.idle = False
        if kind == 'user' and not parent:
            origin = event.get('origin')
            if isinstance(origin, dict) and origin.get('kind') == 'task-notification':
                run = _run(event)
                receipt = self.receipts.pop(run, None)
                if run is None:
                    self.receipts.clear()
                self.interrupted = None
                launch, grant = self.arrived.pop(run, (None, None))
                if self.turn == 'native' and self.notice:
                    before = self.grant()
                    extra = continuation.merge(self.agent, [grant], hop=1)
                    joined = continuation.merge(self.agent, [before, extra], hop=0)
                    self.notice = (self.notice[0], joined, True)
                    if before and not joined:
                        continuation.invalidate(self.agent)
                        self.agent.host.st.log('claude_continuation', id=self.first, result='revoked')
                    return
                if self.turn == 'host' and launch is None and (row := self.started.get(run)):
                    # Step 1b also accepts the runtime echo without a separate notification.
                    self.started[run] = None
                    launch = row[2] if row[0].tool in ('Bash', 'Monitor') else None
                # st_EBCNrk: a root background sub-agent an owner turn launched (owner_background), completed, finishing
                # inside the owner's confirmed turn, is data in that turn — the turn stays the owner's, marked. Once per run.
                own = launch is not None and launch.live()
                done = self.completed.get(run)
                completed_child = self.owner_runs.get(run)
                merged = (not own and completed_child is not None
                          and isinstance(done, Launch) and done.authority_live())
                if ((own or merged) and self._owner_launch()
                        and trust_taint.mark(self.agent, 'external', local_completion=bool(
                            merged and not completed_child.external_read and event.get('isReplay') is True
                            and not event.get('message'))) is not None):
                    if merged:
                        del self.completed[run]
                        del self.owner_runs[run]
                    self.agent.host.st.log('claude_native_notice', result='owner_turn' if own else 'owner_turn_merged')
                    return
                if (self.turn == 'host' and self.send is not None and self.send is self.opener
                        and provenance.owner_intent(getattr(self.send, 'source', None), self.send)):
                    self.merged = run or '?'
                    if (receipt and self.runs.get(run) is receipt and not receipt.conflicting
                            and receipt.proof.live(self, historical=True)
                            and self.calls.get(receipt.ident) is receipt and event.get('isReplay') is True
                            and (owner := self._owner_launch()) and owner.live()
                            and trust_taint.mark(self.agent, 'external',
                                                 local_completion=not event.get('message')) is not None):
                        self.interrupted = ReadTurn(self, owner), receipt
                self.send = None
                child = self.completed.pop(run, None)
                self.owner_runs.pop(run, None)
                self.notice = (run, child)
                self.agent.host.st.log('claude_native_notice', result='matched' if child else 'unverified')
            elif event.get('isReplay') is True and self.pending and event.get('uuid') == self.pending[0]:
                if self.turn == 'native':
                    self.pending = None     # delivered; the turn keeps its source
                    self.agent.host.st.log('claude_native_turn', result='absorbed_input')
                else:
                    if not self.brackets and not self.blind:
                        # echoed, never named by an init: no bracket guard on this version (doctor shows it)
                        self.blind = True
                        self.agent.host.st.log('claude_native_turn', result='untracked')
                    # N7: a notice landed before this echo — its text is in the owner's turn: mark it, or stay demoted
                    if self.notice is not None and trust_taint.mark(self.agent, 'external') is None:
                        self.pending = None
                        self.agent.host.st.log('claude_native_notice', result='echo_unmarked')
                        return
                    self.send = self.pending[1]
                    self.pending = self.notice = self.merged = None
                    if isinstance(getattr(self.send, 'continuation', None), continuation.Grant):
                        continuation.link(self.agent.host)
            elif event.get('isReplay') is True or isinstance(origin, dict) or _foreign_user(event):
                self.idle = False
                self.revoke(continuation.other_input)
                self.send = self.notice = None
        elif kind == 'result' and not parent:
            # jh1216: a native turn's end while our written frame waits untaken is not that frame's end
            self.owing = self.owed = self.turn == 'native' and self.pending is not None and self.pending[1] is self.agent.cur_send is not None
            opened = self.first is not None
            self._finish(event)
            self.send = self.notice = self.turn = self.opener = self.merged = None
            if opened:
                self.agent.host.status_changed()
            self.fore.clear()
        elif kind == 'system' and subtype in ('task_started', 'task_notification'):
            self._task(event, subtype, parent)
            self._wake()
        elif kind == 'assistant':
            self._assistant(event, parent)

    def _owner_launch(self):
        if self.turn == 'host' and self.send is self.opener:
            return Launch.capture(self, self.send)

    def _task(self, event, subtype, parent):
        call, task, run = (event.get(name) for name in ('tool_use_id', 'task_id', 'run_id'))
        ids = all(isinstance(x, str) and 0 < len(x) <= 256 for x in (call, task, run))
        if ids and subtype == 'task_notification':
            self.fore.discard(run)
        elif ids and event.get('is_backgrounded') is False:
            self.fore.add(run)          # a running foreground tool is not silence
        started = subtype == 'task_started'
        local_agent = event.get('task_type') == 'local_agent'
        root = not (parent or event.get('parent_task_id') or event.get('agent_id'))
        made = self.calls.get(call) if ids else None
        if ids:
            self._read_event(made, task, run, event, started, root)
        else:
            if isinstance(call, str) and (invalid := self.calls.get(call)):
                invalid.closed = True
                if invalid.run:
                    self.runs[invalid.run[1]] = None
            if isinstance(run, str) and run in self.runs:
                self.runs[run] = None
        if started:
            if (root and event.get('is_backgrounded') is True and made and not made.is_child
                    and not made.conflicting and not made.started and made.bracket is self.bracket
                    and made.tool in (('Agent', 'Task') if local_agent else ('Bash', 'Monitor'))
                    and not made.isolated and run not in self.started and len(self.started) < KEEP):
                made.started = True
                launch = self._owner_launch()
                grant = self.grant() or continuation.current(self.agent.host)
                if launch:
                    grant = continuation.Grant(self.agent, (Launch.capture(self, self.send, continuation.TTL),))
                if self.fused or not grant or not grant.live() or grant.hop >= 3:
                    grant = None
                if launch or grant:
                    self.started[run] = (made, task, launch, grant)
            if not local_agent:
                return
        if not ids:
            if not started and self.turn is None:
                self._batch(None, None)
            return
        if started:
            old = self.children.get(call)
            if old is not None and (task, run) != (old.task, old.run):
                old.ended = True
                self._trim_children()
            if call in self.offers:
                launch, parent, external_read, background = self.offers.pop(call)
                if event.get('parent_task_id') == parent:
                    background = event.get('is_backgrounded', background) is True
                    owner_background = background and parent is None and launch is not None and launch.live()
                    self.children.setdefault(call, Child(launch, task, run, call, external_read,
                                                         background=background, owner_background=owner_background))
                    self._trim_children()
            return
        row = self.started.get(run)
        launch = grant = None
        if row:
            self.started[run] = None     # preserve one-use consumption across malformed receipts
            made, task_id, prior_launch, prior_grant = row
            if (root and (made.ident, task_id) == (call, task) and self.calls.get(call) is made
                    and not made.conflicting and event.get('is_backgrounded', True) is True
                    and event.get('status') in ('completed', 'failed')):
                # Local Agent results can open an idle restricted follow-up, but do not
                # reclassify an already-running owner turn as if a main-thread Bash returned.
                launch = prior_launch if made.tool in ('Bash', 'Monitor') else None
                grant = prior_grant
        if self.turn is None:
            self._batch(run, grant)
        elif grant or launch:
            self._put(self.arrived, run, (launch, grant))
        child = self.children.get(call)
        if child is not None and (task, run) == (child.task, child.run) and not child.ended:
            child.ended = True
            if event.get('status') == 'completed':
                if run in self.completed:
                    self.completed[run] = None
                    self.owner_runs.pop(run, None)
                else:
                    self._put(self.completed, run, child.launch)
                    if child.owner_background:
                        self._put(self.owner_runs, run, child)
            self._trim_children()
            self._trim_calls()
        if self.brackets and self.turn is None:
            self.due = time.monotonic() + 2     # the notification's own turn opens next
        self.agent.host.st.log('claude_native_completion', result='matched' if run in self.completed else 'unverified')

    def _read_event(self, made, task, run, event, started, root):
        # Keep one-use run tombstones. At capacity only the supplemental reads stop.
        if started:
            if run in self.runs:
                old = self.runs[run]
                if old:
                    old.closed = True
                self.runs[run] = None
            elif len(self.runs) < KEEP:
                self.runs[run] = made
            if not made or not made.proof or made.tool == 'Read':
                return
            shell = made.tool == 'Bash'
            if (not root or made.run or self.runs.get(run) is not made or made.closed or made.conflicting
                    or any(c is not made and c and c.run and c.run[0] == task and not c.closed for c in self.runs.values())
                    or (made.tool in ('Agent', 'Task') and made.ident not in self.offers)
                    or event.get('task_type') != ('local_bash' if shell else 'local_agent')
                    or not made.proof.live(self) or self.send is not made.owner_send
                    or (made.tool == 'SendMessage' and made.task != task)
                    or any(c.task == task and not c.ended for c in self.children.values())):
                made.closed = True
                return
            made.run = task, run
            return
        if made and made.closed and made.run:
            self.runs[made.run[1]] = None
        if run in self.receipts or (run in self.runs and self.runs[run] is not made):
            self.receipts.pop(run, None)
            self.runs[run] = None
        if made and made.proof and not made.closed:
            made.closed = True
            if (root and made.run == (task, run) and self.runs.get(run) is made
                    and event.get('status') == 'completed' and not made.conflicting
                    and made.proof.live(self, historical=True)):
                child = self.children.get(made.ident)
                if made.prior and event.get('task_type', 'local_agent') == 'local_agent':
                    made.completed = True
                elif (made.tool == 'Bash' and made.proof.live(self)
                        and event.get('task_type', 'local_bash') == 'local_bash'):
                    self.receipts[run] = made
                elif (child and child.background and not child.ended and (child.task, child.run) == made.run
                      and event.get('task_type', 'local_agent') == 'local_agent'):
                    made.completed = True
                    if not made.proof.launch:
                        self.receipts[run] = made

    def _batch(self, run, grant):
        if len(self.batch) >= KEEP:
            self.idle = False
            return
        if not self.batch:
            self.at = self.seen
        self.batch.append((run, grant))

    def _assistant(self, event, parent):
        message = event.get('message')
        identity = event.get('uuid')
        if (not isinstance(message, dict) or message.get('model') == '<synthetic>'
                or event.get('isReplay') or event.get('isApiErrorMessage') or not isinstance(identity, str)):
            return
        if not self.brackets and not parent and self.send is None and self.pending is None and self.notice is None and self.completed:
            self.notice = self.completed.popitem() if len(self.completed) == 1 else (None, None)
            self.owner_runs.pop(self.notice[0], None)
            self.agent.host.st.log('claude_native_notice', result='sole_completed_read' if self.notice[1] else 'unverified')
        child = self.children.get(parent) if isinstance(parent, str) else None
        if child is not None and event.get('agent_id') != child.task:
            child = None
        for block in message.get('content') or []:
            if not isinstance(block, dict) or block.get('type') != 'tool_use':
                continue
            ident, tool, inp = block.get('id'), block.get('name'), block.get('input')
            if not isinstance(ident, str) or not 0 < len(ident) <= 256 or not isinstance(tool, str) or not isinstance(inp, dict):
                continue
            digest = approval_review.digest(inp)
            old = self.calls.get(ident)
            if old is not None:
                if ((old.message, old.tool, old.digest, old.parent, old.task if parent else None, old.reported_run)
                        != (identity, tool, digest, parent, event.get('agent_id') if parent else None, event.get('run_id'))):
                    old.conflicting = True
                    self.offers.pop(ident, None)
                    if ident in self.children:
                        self.children[ident].ended = True
                        self._trim_children()
                continue
            if child and not child.external_read and trust_taint.tool_kind(tool, inp) is not None:
                child.external_read = True
            if tool in ('Agent', 'Task') and ident not in self.children and not inp.get('isolation'):
                launch = child.launch if child and child.live() and child.launch.live() else None
                if not parent and self.turn != 'native':
                    launch = Launch.capture(self, self.send)
                external_read = bool(child and child.external_read or trust_taint.foreign_read(self.agent))
                self._put(self.offers, ident, (launch, child.task if child else None, external_read,
                                               inp.get('run_in_background') is True))
            self.calls[ident] = row = Call(ident, identity, tool, digest, bool(parent), child, self.notice,
                                     bracket=self.bracket, isolated=bool(inp.get('isolation')),
                                     owner_send=self.send if not parent else None, parent=parent,
                                     task=event.get('agent_id') if parent else None, reported_run=event.get('run_id'))
            if (not row.isolated and identity and not event.get('isSidechain') and self.turn == 'host'
                    and self.send is self.opener is not None):
                if not parent and not event.get('agent_id') and not event.get('parent_task_id'):
                    self._read_offer(row, inp)
                elif child and child.ended and tool in ('Read', 'Bash'):
                    # A retained parent id alone never revives a child. Bind only an explicit new run.
                    recall = self.recalls.get(child.task)
                    if (recall and recall.prior is child and recall.run == (row.task, row.reported_run)
                            and event.get('parent_task_id', row.task) == row.task and not recall.closed):
                        row.child, row.read = None, recall
                elif tool in ('Read', 'Bash') and isinstance(parent, str) and isinstance(row.task, str):
                    made = self.calls.get(parent)
                    if (made and (tool == 'Read' or made.tool == 'SendMessage') and made.proof and made.tool in ('Agent', 'Task', 'SendMessage') and not made.closed
                            and event.get('parent_task_id', row.task) == row.task
                            and (child is None or child.launch is None)
                            and (made.proof.launch or inp.get('file_path') in made.proof.paths)):
                        row.read = made
            self._trim_calls()
        self._wake()

    def _read_offer(self, row, inp):
        from .background_done import CompletionSend
        launch = None
        if row.tool in ('Agent', 'Task'):
            launch = self.offers.get(row.ident, (None,))[0]
            if not launch and not (type(self.send) is CompletionSend and provenance.unattended_turn(self.agent) == 'system'):
                return
        elif row.tool == 'SendMessage':
            row.task = inp.get('to')
            if not isinstance(row.task, str) or len(self.recalls) >= KEEP:
                return
            row.previous = self.recalls.get(row.task)
            if row.previous and (not row.previous.completed or row.previous.owner_send is self.send):
                return
            prior = [c for c in self.children.values() if c.task == row.task]
            launch = self._owner_launch()
            if (not launch or not launch.device or len(prior) != 1 or not (old := prior[0]).ended
                    or not old.owner_background or not old.launch.live() or old.launch.send is self.send
                    or old.launch.device != launch.device or not self.calls.get(old.parent_call)
                    or not self.calls[old.parent_call].completed or self.calls[old.parent_call].conflicting):
                return
            self.recalls[row.task] = row
            row.prior = old
        elif row.tool == 'Read':
            launch = self._owner_launch()
            if not launch:
                return
        elif row.tool == 'Bash' and inp.get('run_in_background') is True:
            launch = self._owner_launch()
            if not launch:
                return
        else:
            return
        row.proof = ReadTurn(self, launch)

    def read_live(self, entry):
        made = entry.read
        if not made or made.conflicting or self.calls.get(made.ident) is not made:
            return False
        if entry.is_child:
            if not made.run or made.closed:
                return False
            previous = made.previous
            while previous:
                if (previous.prior is not made.prior or previous.conflicting or self.calls.get(previous.ident) is not previous
                        or self.runs.get(previous.run[1]) is not previous
                        or not previous.proof.live(self, historical=True)):
                    return False
                previous = previous.previous
            if old := made.prior:
                prior = self.calls.get(old.parent_call)
                if (self.children.get(old.parent_call) is not old or not prior or prior.conflicting
                        or self.runs.get(old.run) is not prior or not old.launch.live()
                        or not prior.proof.live(self, historical=True) or self.recalls.get(old.task) is not made
                        or any(c.task == old.task and not c.ended for c in self.children.values())):
                    return False
            task, run = made.run
            if not made.prior:
                child = self.children.get(made.ident)
                if (not child or child.ended or child.launch is not made.proof.launch
                        or (child.task, child.run) != made.run):
                    return False
            if (entry.task != task or self.runs.get(run) is not made or not made.proof.live(self)
                    or entry.reported_run is not None and entry.reported_run != run):
                return False
            if not self.notice:
                return self.send is made.owner_send
            # Clearing send stops both new Read bindings and late starts. The
            # original owner and bracket must still be live for this exact call.
            return (self.send is None and entry.notice is None and entry.bracket is self.bracket
                    and made.proof.launch is not None and self._interruption_live()
                    and task != self.interrupted[1].run[0])
        return (self.interrupted and self.interrupted[1] is made and self.notice is entry.notice
                and self._interruption_live()
                and (entry.proof.live(self) if entry.proof else made.tool == 'Bash'))

    def _interruption_live(self):
        if not self.interrupted or not self.notice:
            return False
        owner, receipt = self.interrupted
        return (owner.live(self) and self.calls.get(receipt.ident) is receipt and not receipt.conflicting
                and self.notice[0] == receipt.run[1] and self.runs.get(receipt.run[1]) is receipt
                and receipt.proof.live(self, historical=True)
                and trust_taint.tainted(self.agent) is not None)

    async def find(self, ident, tool, inp):
        if not self.live():
            return None
        # 0311: such a root call never falls through to the Host's current Send
        strict = self.turn == 'native' or (self.pending is not None and bool(self.completed or self.batch))
        ambiguous = (strict or self.switched or self.notice or self.offers or any(not c.ended for c in self.children.values())
                     or any(not c.completed for c in self.recalls.values()))
        if not isinstance(ident, str):
            return UNKNOWN if ambiguous else None
        # 0313: a live sub-agent's call may beat its stream line; wait longer for that evidence only
        wait = CHILD_WAIT if any(c.live() for c in self.children.values()) else 0.2
        start = time.monotonic()
        deadline = start + wait
        root = self._phone_root_send()
        while ident not in self.calls and (ambiguous or root is not None) and self.live():
            try:
                await asyncio.wait_for(self.observed.wait(), max(0, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                break
        entry = self.calls.get(ident)
        if entry is None or entry.conflicting or entry.claimed or (entry.tool, entry.digest) != (tool, approval_review.digest(inp)):
            # This connection also serves ordinary tools on older Claude versions.
            # Known child/notification work must never borrow the current Send.
            if entry and entry.read:
                entry.claimed = True
            return UNKNOWN if entry is not None or ambiguous or self.switched or self.notice or self.offers or any(
                not c.completed for c in self.recalls.values()) else None
        if entry.read:
            entry.claimed = True
            made = entry.read
            while (not made.run and not made.closed and not made.conflicting and not entry.conflicting
                   and self.calls.get(ident) is entry and made.proof.live(self) and self.send is made.owner_send):
                try:
                    await asyncio.wait_for(self.observed.wait(), max(0, start + CHILD_WAIT - time.monotonic()))
                except asyncio.TimeoutError:
                    return UNKNOWN
            if (time.monotonic() >= start + CHILD_WAIT or self.calls.get(ident) is not entry
                    or entry.conflicting or entry.digest != approval_review.digest(inp)
                    or not self.read_live(entry)):
                return UNKNOWN
            return entry
        if (not entry.is_child and self.interrupted and self.notice
                and (tool == 'Read' or (tool == 'Bash' and self.interrupted[1].tool == 'Bash'))
                and entry.bracket is self.bracket and self.interrupted[0].live(self)):
            if tool == 'Read' and entry.proof is None and entry.notice is self.notice:
                entry.proof = next((c.proof for c in self.calls.values()
                                    if c.approved and not c.conflicting and c.bracket is self.bracket
                                    and c.digest == entry.digest), None)
            if not entry.approved and (entry.proof or self.interrupted[1].tool == 'Bash'):
                entry.claimed = True
                entry.read, entry.notice = self.interrupted[1], self.notice
                return entry if self.read_live(entry) else UNKNOWN
        if not entry.is_child and self.notice and not entry.notice:
            entry.claimed = True
            return UNKNOWN
        if strict and not entry.is_child and (self.pending is not None or not entry.notice):
            return UNKNOWN
        if entry.is_child or entry.notice:
            entry.claimed = True
            return entry if entry.is_child or self.notice is entry.notice else UNKNOWN
        return None


    def read_allowed(self, digest):
        if self.send and self.send is self.opener and not self.notice and not trust_taint.tainted(self.agent):
            for row in self.calls.values():
                if (row.tool == 'Read' and row.proof and row.digest == digest and not row.conflicting
                        and row.proof.live(self)):
                    row.approved = True

    def _phone_root_send(self):
        send = self.send
        if (send is not None and self.agent.cur_send is send and self.notice is None and self.turn != 'native'
                and (not self.brackets or (self.turn == 'host' and self.opener is send))
                and provenance.normalize(send.source).get('kind') == 'phone'):
            return send
        return None

    def root_wait(self, ident, tool, inp):
        # Serving the local permission socket alone does not prove a main owner request.
        call = self.calls.get(ident) if isinstance(ident, str) else None
        send = self._phone_root_send()
        if (send is None or call is None or call.is_child or call.notice or call.claimed or call.conflicting
                or (call.tool, call.digest) != (tool, approval_review.digest(inp))
                or call.owner_send is not send or self.bracket is not call.bracket):
            return None
        launch = Launch.capture(self, send)
        if launch is None:
            return None
        call.claimed = True

        def live():
            return (launch.authority_live() and self._phone_root_send() is send and self.bracket is call.bracket
                    and self.calls.get(ident) is call and not call.conflicting)

        return live


MERGED = ("这一轮由主人发起，但后台任务完成提示（{run}）在本轮中途到达，主机已无法确认后面的步骤来自主人。"
          "请向主人说明原因。如需主人重新发起，在回复末尾放一个按钮：[继续](reply:继续)",
          "The owner started this turn, but a background completion notice ({run}) arrived inside it, so the host can no "
          "longer confirm the later steps come from the owner. Explain why. If the owner needs to start a new turn, "
          "end your reply with one button: [Continue](reply:Continue)")


def merged_note(host) -> str:
    """st_EBCNrk: why a step in an owner-started turn was refused — text for the Agent only, never a decision input."""
    agent = getattr(host, 'agent', None)
    roster = getattr(agent, '__dict__', {}).get('claude_children') if agent is not None else None
    run = getattr(roster, 'merged', None) if roster is not None and roster.process is getattr(agent, 'proc', None) else None
    if not isinstance(run, str):
        return ''
    label = run[:24]
    return '\n' + MERGED[0].format(run=label) + ' / ' + MERGED[1].format(run=label)


@dataclass(frozen=True)
class Request:
    roster: Roster
    call: Call | None
    child: Child | None
    notice: tuple | None
    launch: Launch | None
    task: object

    def live(self):
        return (self.roster.live()
                and (self.call is None or (self.roster.calls.get(self.call.ident) is self.call and not self.call.conflicting))
                and (not self.call or not self.call.read or self.roster.read_live(self.call))
                and (self.child is None or not self.child.ended)
                and (self.launch is None or (self.child.live() if self.child else self.launch.live()))
                and (self.notice is None or self.roster.notice is self.notice))



def _foreign_user(event):
    message = event.get('message')
    if event.get('isSynthetic') or not isinstance(message, dict):
        return False
    content = message.get('content')
    return (isinstance(content, str) or isinstance(content, list)
            and any(isinstance(block, dict) and block.get('type') != 'tool_result' for block in content))

def _run(event):
    origin = event.get('origin')
    if isinstance(origin, dict) and (origin.get('kind'), origin.get('producer')) == ('task-notification', 'session-task'):
        run = origin.get('runId')
        if isinstance(run, str) and 0 < len(run) <= 256:
            return run
    return None


def request(host):
    entry = _ACTIVE.get()
    if entry is not None and entry.roster.agent.host is host:
        try:
            if entry.task is asyncio.current_task():
                return entry
        except RuntimeError:
            pass
    return None


@contextlib.contextmanager
def scope(roster, binding):
    if binding is None:
        yield
        return
    call = None if binding is UNKNOWN else binding
    child, notice = (call.child, call.notice if not call.is_child else None) if call else (None, roster.notice)
    launch = None
    if child and child.live():
        launch = child.launch
    elif notice and call and notice[1] is not None and notice[1].live():
        launch = notice[1]
    origin = copy.deepcopy(launch.origin) if isinstance(launch, Launch) else {}
    if child and launch:
        origin['chain'] = [*origin.get('chain', []), {'kind': 'subagent', 'id': child.task}][-16:]
    token = _ACTIVE.set(Request(roster, call, child, notice, launch, asyncio.current_task()))
    try:
        with approval_review.origin_scope(origin):
            yield
    finally:
        _ACTIVE.reset(token)
