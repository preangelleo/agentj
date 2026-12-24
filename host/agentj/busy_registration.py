"""Process-local handoff for owner-authorized jobs launched outside the main harness."""
import argparse
import copy
import math
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import stat
import socket
import struct
import subprocess
import sys
import time

from . import (approval_review, busy, busy_launch, busy_native, continuation, local_service_notice, names, owner_channels, privacy,
               provenance, queued_exec, queued_transport)
from .state import State
from .text import pick
from .queued_authority import Order, Original

LIMIT = 128
TOKEN = re.compile(r"[a-f0-9]{64}")
UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,230}\.service")
AFTER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@:-]{0,240}")
MAX_REPAIRS = 3
DISPLAY = ("who", "kind", "label", "report", "harness")
# The inspection payload stays gated while the wrapper waits: wait for Host's definitive pin answer, not a
# short client timeout, so Host cannot pin a supervisor whose payload already ran (fix2b-fix1).
START_WAIT = 120
QUEUE_LIMIT = 72 * 3600
# A stopping, starting or absent serve decided nothing: the wrapper asks again instead of giving its order up.
AWAY = ("not_running", "host_starting", "host_stopping")
AWAY_POLL = 1
CLAIM_WAIT = 120
# A binding that cannot be read this moment decided nothing either: ask every second this long, then tell the owner, keep
# the order and look now and then, until its own time runs out.
UNREAD_LIMIT = 60
UNREAD_SLOW = 30
REGISTER_WAIT = 15


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _contract(args, command, cwd, pid=None):
    return {**queued_exec.contract(args, command, pid), "argv": _digest(json.dumps(command, ensure_ascii=True)), "cwd": cwd, "ok_exit": getattr(args, "ok_exit", None),
            **({"review": True} if getattr(args, "review_fd", None) is not None else {}),
            **({"after": args.after_unit} if getattr(args, "after_unit", None) else {}),
            **{field: getattr(args, field, None) for field in DISPLAY}}


def valid_after(units, own=None):
    return (isinstance(units, list) and len(units) <= 32 and all(
        isinstance(u, str) and AFTER.fullmatch(u) and u != own and u + ".service" != own for u in units))


def predecessor(unit):
    from . import fence
    target = unit if unit.endswith(".service") else unit + ".service"
    result = subprocess.run([fence.sysexe("systemctl"), "--user", "show", "--no-pager",
                             "-p", "ActiveState", "-p", "LoadState", "--", target],
                            capture_output=True, text=True, timeout=10)
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    state = fields.get("ActiveState")
    if result.returncode == 4 and fields.get("LoadState") == "not-found" and state == "inactive":
        return False
    if result.returncode or state not in ("inactive", "failed", "active", "activating", "deactivating",
                                          "reloading", "refreshing", "maintenance"):
        raise OSError("predecessor unavailable")
    return state not in ("inactive", "failed")


class QueueError(Exception):
    """A closed reason code for an admission failure before launch."""


def review(fd):
    """A private inherited socketpair carries only the snapshot handshake, never authorization."""
    channel = None
    try:
        if fd < 3 or not stat.S_ISSOCK(os.fstat(fd).st_mode):
            raise ValueError
        channel = socket.socket(fileno=fd)
        channel.set_inheritable(False)
        if (channel.family != socket.AF_UNIX or channel.type != socket.SOCK_STREAM
                or channel.getpeername() or channel.getsockname()
                or struct.unpack("3i", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != os.getuid()):
            raise ValueError
        channel.settimeout(120)
        channel.sendall(b"READY\n")
        if channel.recv(1) == b"1":
            return channel
    except (OSError, AttributeError, ValueError, OverflowError):
        pass
    if channel is not None:
        channel.close()
    raise QueueError("review_failed")


def wait_after(units, stop, path, on_wait, interval=30):
    for unit in units:
        while not stop.is_set() and path.exists():
            try:
                active = predecessor(unit)
            except (OSError, subprocess.SubprocessError, UnicodeError):
                raise QueueError("predecessor_query") from None
            if not active:
                break
            on_wait()
            stop.wait(interval)
        else:
            return False
    return not stop.is_set() and path.exists()


def _ctl(root, operation, timeout=5, **data):
    try:
        return (names.ctl_call(State(root), {"cmd": "busy_dispatch_" + operation, **data}, timeout)
                or {"ok": False, "error": "not_running"})
    except (OSError, ValueError, names.ServeBusy):
        return {}


def _after(result):
    """serve is there but could not read a binding: seconds until it wants to be asked again."""
    after = result.get("after")
    return after if type(after) is int and 0 < after <= UNREAD_SLOW and result.get("error") == "host_starting" else 0


def register_cli(root, args, command):
    path = Path(args.token_file)
    try:
        # Fail before minting if the caller cannot safely receive the credential.
        parent = path.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
                or stat.S_IMODE(parent.st_mode) != 0o700):
            raise ValueError
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        keep = False
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                os.fchmod(stream.fileno(), 0o600)
                contract, end = _contract(args, command, os.getcwd()), time.monotonic() + REGISTER_WAIT
                while True:
                    result = _ctl(root, "register", contract=contract,
                                  inspection=args.inspection, repair=args.repair, unit=args.unit)
                    if not _after(result) or time.monotonic() >= end:
                        break
                    time.sleep(_after(result))
                token = result.get("ticket")
                if isinstance(token, str) and TOKEN.fullmatch(token):
                    stream.write(token)
            if isinstance(token, str) and TOKEN.fullmatch(token):
                keep = True
                return 0
            if result.get("error") in ("no_owner_dispatch", "not_running") and not args.repair:
                return 3
        finally:
            if not keep:
                path.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        pass
    print("Agent J: dispatch registration unavailable or refused", file=sys.stderr)
    return 1


def claim_cli(root, args, command):
    path = Path(args.dispatch_token_file)
    try:
        parent = path.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
                or stat.S_IMODE(parent.st_mode) != 0o700):
            return {}
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size != 64):
                return {}
            token = stream.read(65).decode("ascii")
            if not TOKEN.fullmatch(token) or not os.path.samestat(info, path.lstat()):
                return {}
            path.unlink()
        contract, end = _contract(args, command, os.getcwd()), time.monotonic() + CLAIM_WAIT
        while True:
            result = _ctl(root, "claim", START_WAIT, ticket=token, contract=contract)
            if not _after(result) and (result.get("error") not in AWAY or "sealed" in contract or time.monotonic() >= end):
                return result
            time.sleep(_after(result) or AWAY_POLL)
    except (OSError, ValueError, AttributeError):
        return {}


def check_queue(root, key, *, poll=None, stop=None, path=None, away=True):
    """With `stop` and `path`, a serve that is away is waited for until the order is stopped or runs out. Without `away`
    (a sealed order, pinned to this very serve) only a serve that says "ask again" is."""
    end, again = time.monotonic() + QUEUE_LIMIT, {}
    while True:
        result = (_ctl(root, "ready", START_WAIT, key=key) if poll is None else
                  _ctl(root, "wait", START_WAIT, key=key, poll=poll, **again))
        if result.get("ok") is True:
            return result
        if (stop is None or not away) and not _after(result) or result and result.get("error") not in AWAY:
            raise QueueError("queue_timeout" if result.get("error") == "queue_timeout" else "dispatch_ticket")
        if time.monotonic() >= end:
            raise QueueError("queue_timeout")
        again = {"again": True}          # an unanswered first wait may already be recorded
        if stop is None:
            time.sleep(_after(result))
            continue
        stop.wait(_after(result) or AWAY_POLL)
        if stop.is_set() or not path.exists():
            return {}


def start_cli(root, key, child):
    return _ctl(root, "start", START_WAIT, key=key, child=child).get("ok") is True


def peer_waiting(writer):
    """True while the requesting wrapper still holds its control connection open (kernel view, no read)."""
    hangup = select.POLLHUP | select.POLLERR | select.POLLNVAL | getattr(select, "POLLRDHUP", 0)
    try:
        poll = select.poll()
        poll.register(writer.get_extra_info("socket").fileno(), select.POLLIN | hangup)
        # The wrapper sends nothing after its request: readable now means EOF.
        return not any(events & (hangup | select.POLLIN) for _, events in poll.poll(0))
    except (AttributeError, OSError, ValueError):
        return False


def finish_cli(root, it, code, cwd=None):
    from .privacy import redact
    _ctl(root, "finish", key=it["key"], code=code, **busy.delivery_status(it, code, cwd),
         stop_signal=it.get("stop_signal"), stop_reason=it.get("stop_reason"), harness_task=it.get("harness_task"),
         log_tail=redact(it.get("log_tail", ""), paths=True)[-2048:])


@dataclass
class Ticket:
    contract: dict
    chain: str
    grant: continuation.Grant
    inspection: bool
    unit: str
    depth: int
    issue_tick: int
    wrapper: bytes | None = None
    original: Original | None = None
    order: Order | None = None
    unread: float | None = None      # since when its binding could not be read
    miss: str | None = None          # what the last check could not read
    told: bool = False               # the owner knows, until this order can be read again


@dataclass
class Run:
    ticket: Ticket
    pid: int
    start: str
    item: dict
    children: set[bool]
    deadline: float
    wall: float
    supervisor: tuple[int, str] | None = None
    admitted: bool = False
    waiting: bool = False
    detached: bool = False
    controlled: bool = False
    checked: tuple = ()

    def timely(self):
        now = time.monotonic(), time.time()
        if not (math.isfinite(now[0]) and math.isfinite(now[1]) and now[0] < self.deadline
                and now[1] < self.wall and (not self.checked or all(a >= b for a, b in zip(now, self.checked)))):
            return False
        self.checked = now
        return True


class Book:
    """Called on the Host event loop after the process table has been sampled."""
    def __init__(self, host):
        self.host = host
        self.tickets = {}
        self.runs = {}
        self.notice_sequence = 0
        self.notice_receiver = None
        self.frozen, self.saved = False, None
        self.unread_told = set()

    # ------------------------------------------------ the owner's queued orders across a restart (vr-queued-ticket-1222)
    @property
    def path(self):
        return self.host.st.root / "busy" / "orders.json"

    def _orders(self):
        """(order, has it entered its queue) of everything that has not started."""
        rows = [(t, False) for t in self.tickets.values()] + [(r.ticket, r.waiting) for r in self.runs.values() if not r.admitted]
        return [(t.order, entered) for t, entered in rows if t.order is not None]

    def save(self):
        """The file mirrors the orders that may still start. False only when one that may not could still be read back."""
        def row(t):
            return {"contract": t.contract, "chain": t.chain, "unit": t.unit, "tick": t.issue_tick,
                    "wrapper": t.wrapper.hex() if isinstance(t.wrapper, bytes) else None,
                    "pins": t.order.pins()}
        tickets = {key: row(t) for key, t in self.tickets.items() if t.order and not t.order.ended}
        runs = {key: {**row(r.ticket), "pid": r.pid, "start": r.start, "item": r.item, "deadline": r.deadline,
                      "wall": r.wall, "waiting": r.waiting}
                for key, r in self.runs.items() if not r.admitted and r.ticket.order and not r.ticket.order.ended}
        body = json.dumps({"tickets": tickets, "runs": runs}).encode() if tickets or runs else None
        if body == self.saved:
            return True
        from .state import _write_private
        try:
            if body is not None:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                _write_private(self.path, body)
                self.saved = body
                return True
        except OSError:
            self.host.st.log("busy_dispatch_orders", result="unsaved")
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            return False
        self.saved = None
        return True

    def restore(self):
        """Called once by a starting serve, before its control socket answers. Every pin is checked again at each use."""
        self.saved = b""                         # whatever is there gets rewritten below
        try:
            data = json.loads(self.path.read_text())
            if self.host.stopped():
                raise ValueError
            for key, row in [*data["tickets"].items(), *data["runs"].items()]:
                contract, pins = row["contract"], row["pins"]
                if (len(self.tickets) >= LIMIT or len(self.runs) >= LIMIT or pins["boot"] != self.host.busy.launch.boot
                        or not _valid_contract(contract) or "sealed" in contract or not UNIT.fullmatch(row["unit"])):
                    continue
                ticket = Ticket(contract, row["chain"], None, False, row["unit"], 0, row["tick"],
                                bytes.fromhex(row["wrapper"]) if row["wrapper"] else None)
                ticket.order = Order(ticket, pins)
                if key in data["tickets"]:
                    self.tickets[key] = ticket
                elif queued_exec.identity(row["pid"]) == [row["pid"], row["start"]]:
                    self.runs[key] = Run(ticket, row["pid"], row["start"], row["item"], set(), row["deadline"],
                                         row["wall"], waiting=row["waiting"] is True)
        except FileNotFoundError:
            self.saved = None
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            self.tickets, self.runs = {}, {}
        self.save()
        self.host.st.log("busy_dispatch_orders", result="restored", count=len(self.tickets) + len(self.runs))

    def withdraw(self):
        """An owner or safety withdrawal, or a cleared conversation, ends every order that has not started, also for the next serve."""
        for order, _ in self._orders():
            order.ended = True
        self.save()

    def cleared(self):
        """The conversation is gone: also what only this process could start (sealed, inspection) goes with it."""
        self.withdraw()
        self.tickets.clear()
        self.runs = {key: run for key, run in self.runs.items() if run.admitted and not run.controlled}

    def _unread_channel(self, ticket):
        """The owner channel of this order whose binding cannot be read right now."""
        sources = [ticket.order.source] if ticket.order else [r.source.get("kind") for r in ticket.grant.roots] if ticket.grant else []
        for kind in {s for s in sources if s in provenance.BOUND_KINDS}:
            try:
                owner_channels.read(self.host, kind)
                self.unread_told.discard(kind)
            except owner_channels.Unreadable:
                return kind
        return None

    def _hold(self, ticket, run=None):
        """The answer for an order that was just refused only because something could not be read, if nobody ended it:
        neither started nor given up. Reading again here would take a failure that is over for a refusal.
        A detached run's stored order has ended, not the run (`notified`); a withdrawal still ends that at its next check."""
        kind, order = ticket.miss, ticket.order
        if kind is None or order and order.ended and not (run and run.detached) or self.host.stopped():
            return None
        now = time.monotonic()
        ticket.unread = now if ticket.unread is None else ticket.unread
        late = now - ticket.unread >= UNREAD_LIMIT
        if late and not ticket.told and kind not in self.unread_told:
            ticket.told = True
            if kind != "host":           # a channel is the same trouble for all its orders, the host's records are each order's own
                self.unread_told.add(kind)
            self.host.st.log("busy_dispatch_unread", channel=kind)
            zh, en = {"wechat": ("微信绑定", "WeChat binding"), "telegram": ("Telegram 绑定", "Telegram binding"),
                      "email": ("邮箱设置", "mail settings")}.get(kind, ("主机状态", "host state"))
            label = privacy.redact(ticket.contract.get("label") or ticket.unit)
            local_service_notice.host_notice(self.host, "order_unread", pick(
                self.host.lang, f"后台任务「{label}」还在排队，没有丢，但{zh}一直读不出来，所以先不启动。读得出来后会自动继续。"
                "请检查主机磁盘；如果是文件坏了，重新绑定后再派一次。",
                f"The queued job “{label}” is kept but not started: the {en} cannot be read. It goes on by itself once "
                "that works again. Please check the computer's disk; if the file is damaged, bind again and give the job once more."))
        return {"ok": False, "error": "host_starting", "after": UNREAD_SLOW if late else 1}

    def other_input(self):
        """Input the owner did not send ends an order that has not entered its queue yet."""
        for order, entered in self._orders():
            order.ended |= not entered
        self.save()

    def suspend(self):
        """serve is stopping: the orders stay on disk as they are now, and this Book decides nothing more."""
        if not self.frozen:
            for order, _ in self._orders():
                order.settle()
            self.save()
            self.frozen = True

    def queued_chains(self):
        # Only affects cache eviction. Revocation, deadlines and consumption still win.
        return {t.chain for t in self.tickets.values()} | {r.ticket.chain for r in self.runs.values() if not r.admitted}

    def _live(self, ticket):
        book = self.host.agent.__dict__.get("_continuation_chains", {})
        return (ticket.grant is not None and book.get(ticket.chain) is ticket.grant and ticket.grant.live()
                and self.host.busy.launch.chain(ticket.chain) is not None)

    def _authorized(self, ticket, table, run=None):
        original = ticket.original
        entered = bool(run and run.waiting)
        ticket.miss = self._unread_channel(ticket)
        if ticket.miss is None and ticket.order is not None:
            if ticket.order.live(self.host, entered):
                ticket.unread, ticket.told = None, False
                return True
            try:
                ticket.miss = "host" if ticket.order.unread else None
                if not ticket.order.bound(self.host):
                    return False   # the owner unbound that channel
            except owner_channels.Unreadable:
                ticket.miss = ticket.order.source
        if ticket.miss:
            return False           # starting takes a fresh read; _hold keeps it
        ticket.unread, ticket.told = None, False
        if ticket.order is not None:
            if ticket.grant is None:
                return False       # read back from disk: nothing of the old process can speak for it
        # vr-dispatch-after-ticket-1220: the owner's fixed order has entered its queue. Admission keeps
        # every original pin and withdrawal; it no longer needs this session's continuation, which any
        # Monitor, peer or terminal input ends. Its completion carries no authority (finish needs _live).
        held = entered and "sealed" not in ticket.contract and not run.detached
        if original is not None:
            if not original.live(ticket, table, entered, held):
                return False
            if run and (run.detached or held):
                return True
        # Existing .20 expiry exception (including inspection) needs the original
        # ordinary chain. It can never survive a notification or explicit revoke.
        if entered and self._inactive(ticket) == "grant_expired":
            agent, grant = self.host.agent, ticket.grant
            return (agent is grant.agent and agent.__dict__.get("_continuation_chains", {}).get(ticket.chain) is grant
                    and grant.epoch is agent.__dict__.get("_continuation_epoch") and continuation.enabled(agent)
                    and bool(grant.roots) and all(root.authority_live() for root in grant.roots))
        return self._live(ticket)

    def notified(self, agent):
        # Called synchronously on the event loop. No unclaimed or derived ticket survives.
        for run in self.runs.values():
            ticket = run.ticket
            if (ticket.original is not None and (not run.admitted or run.controlled)
                    and agent.__dict__.get("_continuation_chains", {}).get(ticket.chain) is ticket.grant
                    and ticket.grant.epoch is agent.__dict__.get("_continuation_epoch")):
                run.detached = True
                if ticket.order is not None:
                    ticket.order.ended = True        # from here on it rests on the transport proof of this process alone
        self.other_input()
        continuation.end_continuation(agent)

    @staticmethod
    def _cwd(pid, expected):
        try:
            return os.readlink(f"/proc/{pid}/cwd") == expected
        except OSError:
            return False

    @staticmethod
    def _pin(run, table):
        return run.pid in table and table[run.pid][2] == run.start

    def _owner(self, pid, table):
        host = self.host
        agent = host.agent
        if agent is None:
            return None
        chain = busy_native.main_launch_chain(host, pid, table)
        send = agent.cur_send
        if chain is None or send is None:
            return None
        grant = agent.__dict__.get("_continuation_chains", {}).get(chain)
        from .hook_service import owner_turn
        direct = provenance.verified_owner_turn(agent) or (provenance.owner_intent(getattr(send, "source", None), send)
                                                       and (not provenance.untrusted_turn(agent) or owner_turn(agent)))
        if direct:
            opening = agent.__dict__.get("_continuation_opening")
            if not grant or not grant.roots or not any(root.send is send for root in grant.roots):
                return None
            if opening is not None and any(root.roster is opening and root.send is send for root in grant.roots):
                opening.bind()
        else:
            # The socket's request origin is not the main adapter's completion source.
            # A fresh main peer and the current launch window were proved above.
            origin = approval_review.ORIGIN.set(None)
            try:
                if continuation.current(host) is not grant:
                    return None
            finally:
                approval_review.ORIGIN.reset(origin)
        return (chain, grant, direct) if grant and grant.live() else None

    def _parent(self, pid, table, contract, inspection):
        for run in self.runs.values():
            if (run.supervisor is None or inspection in run.children or run.ticket.depth >= MAX_REPAIRS
                    or contract["cwd"] != run.ticket.contract["cwd"] or not self._pin(run, table)
                    or not self._live(run.ticket)):
                continue
            supervisor, start = run.supervisor
            if supervisor not in table or table[supervisor][2] != start:
                continue
            ancestor = table[pid][0]
            seen = {pid}
            while ancestor in table and ancestor not in seen and len(seen) < 64:
                if ancestor == supervisor:
                    return run
                seen.add(ancestor)
                ancestor = table[ancestor][0]
        return None

    def register(self, req, pid, table):
        contract = req.get("contract")
        inspection, repair, unit = req.get("inspection"), req.get("repair"), req.get("unit")
        if (not _valid_contract(contract) or type(inspection) is not bool or type(repair) is not bool
                or not isinstance(unit, str) or not UNIT.fullmatch(unit) or not valid_after(contract.get("after", []), unit)
                or not self._cwd(pid, contract["cwd"])):
            return {"ok": False, "error": "dispatch_contract"}
        parent = self._parent(pid, table, contract, inspection) if repair else None
        if repair:
            owner = (parent.ticket.chain, parent.ticket.grant, False) if parent else None
        else:
            owner = self._owner(pid, table)
        if owner is None:
            return {"ok": False, "error": "no_owner_dispatch"}
        if self._unread_channel(Ticket(contract, owner[0], owner[1], inspection, unit, 0, 0)):
            return {"ok": False, "error": "host_starting", "after": 1}
        for key, row in list(self.tickets.items()):
            if not self._authorized(row, table) and (self._inactive(row) == "grant_expired" or not self._hold(row)):
                self.host.st.log("busy_dispatch_retired", reason=self._inactive(row))
                del self.tickets[key]
        self.runs = {key: run for key, run in self.runs.items() if self._pin(run, table)
                     and (run.admitted and not run.controlled and self._live(run.ticket)
                          or (not run.admitted or run.controlled) and run.timely()
                          and (self._authorized(run.ticket, table, run) or self._hold(run.ticket, run)))}
        if len(self.tickets) >= LIMIT or len(self.runs) >= LIMIT:
            return {"ok": False, "error": "dispatch_capacity"}
        token = secrets.token_hex(32)
        tick = int(time.clock_gettime(time.CLOCK_BOOTTIME) * busy_launch.HZ)
        depth = parent.ticket.depth + 1 if parent else 0
        chain, grant, direct = owner
        ticket = Ticket(copy.deepcopy(contract), chain, grant, inspection, unit, depth, tick)
        if direct and not inspection and not repair and (provenance.is_owner(self.host.agent.cur_send.source)
                                                        or provenance.verified_owner_turn(self.host.agent)):
            try:
                ticket.original = Original(self.host, grant, chain, contract, unit)
                if not ticket.original.live(ticket, table, False):
                    raise ValueError
            except (OSError, AttributeError, IndexError, KeyError, TypeError, ValueError):
                return {"ok": False, "error": "no_owner_dispatch"}
            ticket.order = Order.capture(self.host, ticket)
        if "sealed" in contract and (not ticket.original or not queued_exec.registered(contract, pid)):
            return {"ok": False, "error": "dispatch_contract"}
        self.tickets[_digest(token)] = ticket
        if parent:
            parent.children.add(inspection)
        try:
            if not (Path("/proc") / str(pid) / "exe").samefile(sys.executable):
                self.host.st.log("busy_dispatch_cli_mismatch", reason="register_exe_mismatch")
        except OSError:
            pass
        self.host.st.log("busy_dispatch_registered", inspection=inspection, repair=repair)
        return {"ok": True, "ticket": token}

    @staticmethod
    def _inactive(ticket):
        if ticket.grant is None and ticket.order is not None:
            return "grant_expired" if time.time() >= ticket.order.wall else "grant_inactive"
        return "grant_expired" if any(time.monotonic() >= r.until or time.time() >= r.wall
                                      for r in ticket.grant.roots) else "grant_inactive"

    def _refusal(self, ticket, pid, table, contract, waiter=None):
        if ticket is None:
            return "invalid_ticket"
        if not self._authorized(ticket, table, waiter):
            return self._inactive(ticket)
        if contract != ticket.contract:
            return "contract_mismatch"
        if int(table[pid][2]) < ticket.issue_tick:
            return "wrapper_predates_ticket"
        if busy.current_unit_of(pid) != ticket.unit:
            return "unit_mismatch"
        wrapper = _matches_wrapper(pid, ticket.contract)
        if not wrapper or ticket.wrapper is not None and ticket.wrapper != wrapper:
            try:
                same_exe = (Path("/proc") / str(pid) / "exe").samefile(sys.executable)
            except OSError:
                same_exe = False
            return "wrapper_argv_mismatch" if same_exe else "wrapper_exe_mismatch"
        ticket.wrapper = wrapper
        return None

    def claim(self, req, pid, table):
        token = req.get("ticket")
        ticket = self.tickets.pop(_digest(token), None) if isinstance(token, str) and TOKEN.fullmatch(token) else None
        why = self._refusal(ticket, pid, table, req.get("contract"))
        if why == "grant_inactive" and (hold := self._hold(ticket)):
            self.tickets[_digest(token)] = ticket
            return hold
        if why or len(self.runs) >= LIMIT:
            why = why or "dispatch_capacity"
            self.host.st.log("busy_dispatch_refused", reason=why)
            return {"ok": False, "error": "dispatch_ticket"}
        key = "run:" + secrets.token_hex(6)
        if key in self.runs or self.host.busy.launch.ok(key):
            return {"ok": False, "error": "dispatch_capacity"}
        fields = {field: ticket.contract[field] for field in DISPLAY}
        it = busy.item(key, **fields, cwd=ticket.contract["cwd"])
        label = fields["label"]
        it.update(started=table[pid][3], unit=ticket.unit, completion_source="inspect" if ticket.inspection else "dispatch-ceo",
                  restart_label=_digest(label) if label else None, **busy.end_meta(ticket.contract))
        now = time.monotonic(), time.time()
        self.runs[key] = Run(ticket, pid, table[pid][2], it, set(), now[0] + QUEUE_LIMIT,
                             now[1] + QUEUE_LIMIT, checked=now)
        self.host.st.log("busy_dispatch_claimed", task_id=key, inspection=ticket.inspection)
        return {"ok": True, "key": key, "since": it["since"], "inspection": ticket.inspection,
                **({"server": queued_exec.identity()} if "sealed" in ticket.contract else {})}

    def ready(self, req, pid, table):
        key = req.get("key")
        run = self.runs.get(key) if isinstance(key, str) else None
        waiting = req.get("cmd") == "busy_dispatch_wait"
        if (run is None or run.admitted or run.pid != pid or not self._pin(run, table)
                or waiting and req.get("poll", False) is not run.waiting and req.get("again") is not True):
            why = "admission_recheck"
            if run and run.pid == pid and not self._pin(run, table):
                del self.runs[key]
        elif getattr(self.host, "_queue_delivery", None) and not waiting:
            continuation.invalidate(self.host.agent)
            why = "notice_unconfirmed"
            del self.runs[key]
        elif not run.timely():
            why = "queue_timeout"
            del self.runs[key]
        else:
            why = self._refusal(run.ticket, pid, table, run.ticket.contract, run)
            if why in ("grant_inactive", "grant_expired" if run.waiting else None) and (hold := self._hold(run.ticket, run)):
                return hold
            if why:
                del self.runs[key]
        if why:
            self.host.st.log("busy_dispatch_refused", reason=why)
            return {"ok": False, "error": "queue_timeout" if why == "queue_timeout" else "dispatch_ticket"}
        if waiting:
            first = not run.waiting
            run.waiting = True
            if first and run.ticket.original is not None:
                queued_transport.waiting(self, run)
        else:
            run.admitted = True
            if run.ticket.order and not self.save():         # still readable as waiting: a restart could start it twice
                del self.runs[key]
                self.host.st.log("busy_dispatch_refused", reason="order_unsaved")
                return {"ok": False, "error": "dispatch_ticket"}
            run.controlled = run.detached or "sealed" in run.ticket.contract
            if run.controlled:
                return {"ok": True, "controlled": True, "server": queued_exec.identity(),
                        "sealed": "sealed" in run.ticket.contract}
        return {"ok": True}

    def cancel(self, key):
        # busy_native.stop has already checked the kernel uid and exact key.
        # Revoke before replying, independently of when the CLI removes its file.
        run = self.runs.get(key)
        if run and (not run.admitted or run.controlled):
            del self.runs[key]
            self.save()
            self.host.st.log("busy_dispatch_refused", reason="cancelled")

    def execute(self, req, pid, table, connected):
        key = req.get("key")
        run = self.runs.get(key) if isinstance(key, str) else None
        refused = {"ok": False, "error": "dispatch_ticket"}
        if not run or not run.admitted or not run.controlled or table[pid][0] != run.pid:
            return refused
        # The sole child attempt burns the reservation even on a failed check.
        del self.runs[key]
        if (not connected or not connected() or getattr(self.host, "_queue_delivery", None)
                or not run.timely() or not self._pin(run, table)
                or not queued_exec.verify(req, run, pid, table, self.host.st.sock_path)
                or self._refusal(run.ticket, run.pid, table, run.ticket.contract, run)
                or not run.ticket.original or not run.ticket.original.caught_up()
                or not run.timely() or not connected()):
            self.host.st.log("busy_dispatch_refused", reason="final_recheck")
            return refused
        # Event-loop linearization point. No await between recheck, consumption and reply.
        self.host.st.log("busy_dispatch_execution", result="released")
        return {"ok": True, "execution": req["nonce"]}

    def start(self, req, pid, table):
        key, child = req.get("key"), req.get("child")
        run = self.runs.get(key) if isinstance(key, str) else None
        row = table.get(child) if type(child) is int else None
        if (run is None or run.pid != pid or not self._pin(run, table) or not self._live(run.ticket)
                or not run.ticket.inspection or run.supervisor is not None or row is None or row[0] != pid):
            return {"ok": False, "error": "dispatch_start"}
        run.supervisor = child, row[2]
        return {"ok": True}

    def finish(self, req, pid, table):
        key, code = req.get("key"), req.get("code")
        run = self.runs.get(key) if isinstance(key, str) else None
        if (run is None or run.pid != pid or not self._pin(run, table)
                or type(code) is not int or not -255 <= code <= 255):
            return {"ok": False, "error": "dispatch_finish"}
        del self.runs[key]
        if run.controlled or "sealed" in run.ticket.contract or not self._live(run.ticket):
            return {"ok": False, "error": "dispatch_finish"}
        it = dict(run.item, foreign=False, chain=run.ticket.chain)
        it.update(busy.restart_meta({k: req.get(k) for k in ("stop_signal", "stop_reason")}))
        it.update(busy.end_meta({"harness_task": req.get("harness_task")}))
        if req.get("delivery") in ("delivered", "unfinished"):
            it.update(delivery=req["delivery"], delivery_reason=busy.clean(req.get("delivery_reason"), 80),
                       log_tail=req["log_tail"][-2048:] if isinstance(req.get("log_tail"), str) else "")
        self.host.busy.finish(it, exit_code=code)
        self.host.st.log("busy_dispatch_finished", task_id=key, code=code, inspection=run.ticket.inspection)
        return {"ok": True}

    def handle(self, req, pid, uid, table, peer_waiting=None):
        try:
            return self._handle(req, pid, uid, table, peer_waiting)
        finally:
            self.save()

    def _handle(self, req, pid, uid, table, peer_waiting):
        if uid != os.getuid() or type(pid) is not int:
            return {"ok": False, "error": "dispatch_peer"}
        if req["cmd"] == "busy_dispatch_register":
            if not sys.platform.startswith("linux") or self.host.agent is None:
                return {"ok": False, "error": "no_owner_dispatch"}
            if pid in table:
                return self.register(req, pid, table)
        if req["cmd"] in ("busy_dispatch_claim", "busy_dispatch_wait", "busy_dispatch_ready") and (
                self.frozen or self.host.agent is None):
            return {"ok": False, "error": "host_stopping" if self.frozen else "host_starting"}
        if pid not in table or self.host.agent is None:
            return {"ok": False, "error": "dispatch_peer"}
        if req["cmd"] == "busy_dispatch_claim":
            return self.claim(req, pid, table)
        if req["cmd"] in ("busy_dispatch_wait", "busy_dispatch_ready"):
            return self.ready(req, pid, table)
        if req["cmd"] == "busy_dispatch_execute":
            return self.execute(req, pid, table, peer_waiting)
        if req["cmd"] == "busy_dispatch_start":
            # A wrapper that stopped waiting already released its payload; a late pin could follow a
            # refused repair. Checked on the loop together with the pin, so no request slips between.
            if peer_waiting is not None and not peer_waiting():
                self.host.st.log("busy_dispatch_start_abandoned")
                return {"ok": False, "error": "dispatch_start"}
            return self.start(req, pid, table)
        if req["cmd"] == "busy_dispatch_finish":
            return self.finish(req, pid, table)
        return {"ok": False, "error": "dispatch_peer"}


def _valid_contract(contract):
    return (isinstance(contract, dict) and contract.get("review", True) is True
            and queued_exec.valid(contract) and contract.keys() - {"after", "review", "sealed"} == {"argv", "cwd", "ok_exit", *DISPLAY}
            and valid_after(contract.get("after", []))
            and isinstance(contract["argv"], str) and TOKEN.fullmatch(contract["argv"])
            and isinstance(contract["cwd"], str) and contract["cwd"].startswith("/") and len(contract["cwd"]) <= 4096
            and contract["kind"] in ("ceo", "temp")
            and (contract["ok_exit"] is None or bool(busy.end_meta(contract)))
            and all(contract[key] is None or isinstance(contract[key], str) and len(contract[key]) <= limit
                    for key, limit in (("who", 255), ("label", 512), ("report", 4096), ("harness", 128))))


class _QuietParser(argparse.ArgumentParser):
    def exit(self, status=0, message=None):
        raise ValueError("dispatch argv")

    def error(self, message):
        raise ValueError("dispatch argv")


def _matches_wrapper(pid, contract):
    """Check the live console invocation independently of the claim payload."""
    proc = Path("/proc") / str(pid)
    try:
        with (proc / "cmdline").open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                return False
            words = raw.split(b"\0")
        if len(words) < 6 or words[-1] or words[2:4] != [b"busy", b"run"]:
            return False
        console = Path(sys.executable).with_name("agentj")
        if not (proc / "exe").samefile(sys.executable) or not console.samefile(os.fsdecode(words[1])):
            return False
        if b"--help" in words[4:words.index(b"--", 4)] or b"-h" in words[4:words.index(b"--", 4)]:
            return False
        parser = _QuietParser(add_help=False)
        busy.add_parser(parser.add_subparsers(dest="cmd", required=True, parser_class=_QuietParser))
        args = parser.parse_args([os.fsdecode(word) for word in words[2:-1]])
        return (bool(args.dispatch_token_file) and args.command[0] == "--" and not args.detach
                and _contract(args, args.command[1:], os.readlink(proc / "cwd"), pid=pid) == contract
                and hashlib.sha256(raw).digest())
    except (OSError, ValueError, IndexError):
        return False
