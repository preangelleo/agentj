"""Process-local handoff for owner-authorized jobs launched outside the main harness."""
import argparse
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

from . import approval_review, busy, busy_launch, busy_native, continuation, names, provenance
from .state import State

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


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _contract(args, command, cwd):
    return {"argv": _digest(json.dumps(command, ensure_ascii=True)), "cwd": cwd, "ok_exit": getattr(args, "ok_exit", None),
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
                result = _ctl(root, "register", contract=_contract(args, command, os.getcwd()),
                              inspection=args.inspection, repair=args.repair, unit=args.unit)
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
        return _ctl(root, "claim", START_WAIT, ticket=token, contract=_contract(args, command, os.getcwd()))
    except (OSError, ValueError, AttributeError):
        return {}


def check_queue(root, key, *, poll=None):
    result = (_ctl(root, "ready", START_WAIT, key=key) if poll is None else
              _ctl(root, "wait", START_WAIT, key=key, poll=poll))
    if result.get("ok") is not True:
        raise QueueError("queue_timeout" if result.get("error") == "queue_timeout" else "dispatch_ticket")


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


def finish_cli(root, it, code):
    from .privacy import redact
    _ctl(root, "finish", key=it["key"], code=code, **busy.delivery_status(it, code),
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


class Book:
    """Called on the Host event loop after the process table has been sampled."""
    def __init__(self, host):
        self.host = host
        self.tickets = {}
        self.runs = {}

    def queued_chains(self):
        # Only affects cache eviction. Revocation, deadlines and consumption still win.
        return {t.chain for t in self.tickets.values()} | {r.ticket.chain for r in self.runs.values() if not r.admitted}

    def _live(self, ticket):
        book = self.host.agent.__dict__.get("_continuation_chains", {})
        return (book.get(ticket.chain) is ticket.grant and ticket.grant.live()
                and self.host.busy.launch.chain(ticket.chain) is not None)

    def _waiting(self, run):
        # This exact invocation already entered the wait while fully authorized. The
        # original Grant still expires normally for all other uses (including finish).
        if run is None or not run.waiting or run.admitted or time.monotonic() >= run.deadline or time.time() >= run.wall:
            return False
        agent = self.host.agent
        grant = run.ticket.grant
        return (agent is grant.agent and agent.__dict__.get("_continuation_chains", {}).get(run.ticket.chain) is grant
                and grant.epoch is agent.__dict__.get("_continuation_epoch") and continuation.enabled(agent)
                and self._inactive(run.ticket) == "grant_expired" and bool(grant.roots)
                and all(root.authority_live() for root in grant.roots))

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
        if provenance.owner_intent(getattr(send, "source", None), send) and (not provenance.untrusted_turn(agent) or owner_turn(agent)):
            opening = agent.__dict__.get("_continuation_opening")
            if opening is not None and grant and any(root.roster is opening and root.send is send for root in grant.roots):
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
        return (chain, grant) if grant and grant.live() else None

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
            owner = (parent.ticket.chain, parent.ticket.grant) if parent else None
        else:
            owner = self._owner(pid, table)
        if owner is None:
            return {"ok": False, "error": "no_owner_dispatch"}
        for key, row in list(self.tickets.items()):
            if not self._live(row):
                self.host.st.log("busy_dispatch_retired", reason=self._inactive(row))
                del self.tickets[key]
        self.runs = {key: run for key, run in self.runs.items() if self._pin(run, table)
                     and (self._live(run.ticket) or self._waiting(run))}
        if len(self.tickets) >= LIMIT or len(self.runs) >= LIMIT:
            return {"ok": False, "error": "dispatch_capacity"}
        token = secrets.token_hex(32)
        tick = int(time.clock_gettime(time.CLOCK_BOOTTIME) * busy_launch.HZ)
        depth = parent.ticket.depth + 1 if parent else 0
        self.tickets[_digest(token)] = Ticket(contract, *owner, inspection, unit, depth, tick)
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
        return "grant_expired" if any(time.monotonic() >= r.until or time.time() >= r.wall
                                      for r in ticket.grant.roots) else "grant_inactive"

    def _refusal(self, ticket, pid, table, contract, waiter=None):
        if ticket is None:
            return "invalid_ticket"
        if not self._live(ticket) and not self._waiting(waiter):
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
        it.update(started=table[pid][3], unit=ticket.unit,
                  restart_label=_digest(label) if label else None, **busy.end_meta(ticket.contract))
        self.runs[key] = Run(ticket, pid, table[pid][2], it, set(), time.monotonic() + QUEUE_LIMIT,
                             time.time() + QUEUE_LIMIT)
        self.host.st.log("busy_dispatch_claimed", task_id=key, inspection=ticket.inspection)
        return {"ok": True, "key": key, "since": it["since"], "inspection": ticket.inspection}

    def ready(self, req, pid, table):
        key = req.get("key")
        run = self.runs.get(key) if isinstance(key, str) else None
        waiting = req.get("cmd") == "busy_dispatch_wait"
        if (run is None or run.admitted or run.pid != pid or not self._pin(run, table)
                or waiting and req.get("poll", False) is not run.waiting):
            why = "admission_recheck"
        elif time.monotonic() >= run.deadline or time.time() >= run.wall:
            why = "queue_timeout"
            del self.runs[key]
        else:
            why = self._refusal(run.ticket, pid, table, run.ticket.contract, run)
            if why:
                del self.runs[key]
        if why:
            self.host.st.log("busy_dispatch_refused", reason=why)
            return {"ok": False, "error": "queue_timeout" if why == "queue_timeout" else "dispatch_ticket"}
        if waiting:
            run.waiting = True
        else:
            run.admitted = True
        return {"ok": True}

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
        if not self._live(run.ticket):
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
        if uid != os.getuid() or type(pid) is not int:
            return {"ok": False, "error": "dispatch_peer"}
        if req["cmd"] == "busy_dispatch_register":
            if not sys.platform.startswith("linux") or self.host.agent is None:
                return {"ok": False, "error": "no_owner_dispatch"}
            if pid in table:
                return self.register(req, pid, table)
        if pid not in table or self.host.agent is None:
            return {"ok": False, "error": "dispatch_peer"}
        if req["cmd"] == "busy_dispatch_claim":
            return self.claim(req, pid, table)
        if req["cmd"] in ("busy_dispatch_wait", "busy_dispatch_ready"):
            return self.ready(req, pid, table)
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
            and contract.keys() - {"after", "review"} == {"argv", "cwd", "ok_exit", *DISPLAY}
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
                and _contract(args, args.command[1:], os.readlink(proc / "cwd")) == contract
                and hashlib.sha256(raw).digest())
    except (OSError, ValueError, IndexError):
        return False
