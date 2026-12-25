"""Host-owned native busy dispatch; local socket kernel identity is the authority.

Run the existing Codex app-server adapter, or for an OpenCode main session
that harness's own adapter with the main cfg (R-0104), including Host approvals; never
raw exec outside its launching fence. No user configuration is written. Ambiguous
IPC outcomes must be inspected by key, never submitted a second time.
"""
from __future__ import annotations
import asyncio
import copy
import os
from pathlib import Path
import re
import sys
import time
import threading


ENTRY = ('use trusted Host entry from the current main harness: busy run --detach -- codex exec [--sandbox MODE] '
         '[--model MODEL] PROMPT | opencode run PROMPT; Claude Code '
         'uses its Agent tool or Bash run_in_background; other native plans use the Host workflow dispatcher')
# R-0104: after a dispatch the main turn ends at once; the Host's completion note (background_done) wakes it.
END_TURN = ('Background job accepted and queued: it starts when resources allow (`agentj busy list` shows 排队中 / queued, '
            'then 执行中 / running). Now reply one line to the owner (handed to <who>; you will report the result) and END '
            'THIS TURN: do not sleep, poll or wait for it here. Agent J wakes you with a completion note; then check the report.')


class Refusal(ValueError):

    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def refusal_answer(exc):
    return {'ok': False, 'state': 'not_accepted', 'category': getattr(exc, 'category', 'refused'), 'error': str(exc)}


async def fenced_request(host, req, pid, uid):
    """Only the two busy operations. No ctl proxy or caller-supplied peer."""
    from . import host_diagnostics, instance
    selected = req.get('selected_instance')
    if type(selected) is not int or selected != (host_diagnostics.host_instance(host.st) or instance.current()):
        return refusal_answer(Refusal('instance_mismatch', '请使用当前隔离会话的实例 / Use the current session instance'))
    op = req.get('t')
    fields = {k: v for k, v in req.items() if k not in ('t', 'selected_instance')}
    if not sys.platform.startswith('linux') or uid != os.getuid() or type(pid) is not int or pid <= 1:
        return refusal_answer(Refusal('caller_unverified', 'unverified caller'))
    if op == 'busy_list' and not fields:
        # friend sandboxes mount the same socket: the owner's task names are for the main session only
        if not _session_peer(host, pid, await asyncio.to_thread(caller_table, pid)):
            return refusal_answer(Refusal('caller_unverified', 'busy list belongs to the main session'))
        await asyncio.to_thread(host.busy.refresh_sources)
        return {'ok': True, 'busy': host.busy_msg()}
    if op != 'busy_native' or fields.keys() - {'key', 'argv', 'cwd', 'who', 'label', 'report'}:
        return refusal_answer(Refusal('bad_request', 'invalid busy request'))
    try:
        return await start(host, {'cmd': 'busy_native', **fields}, pid, uid)
    except ValueError as exc:
        key = fields.get('key')
        host.st.log('busy_native_refused', busy_refusal=getattr(exc, 'category', 'refused'),
                    **({'busy_key': key} if isinstance(key, str) and re.fullmatch(r'run:[a-f0-9]{12}', key) else {}))
        return refusal_answer(exc)


def caller_table(pid, platform=None):
    platform = platform or sys.platform
    if platform.startswith('linux'):
        from . import busy_launch
        return busy_launch.procs()
    if platform == 'darwin':
        from .core import process_evidence
        row = process_evidence.darwin_row(pid)
        return {pid: (row[0], None, f'{row[1]:.6f}', row[1])} if row else {}
    return {}


def parse(argv):
    """`codex exec …` / `opencode run PROMPT` → (prompt, opts); opts['harness'] names a non-Codex kind."""
    from . import background
    if (not isinstance(argv, list) or not 2 <= len(argv) <= 64
            or any(not isinstance(v, str) or '\x00' in v or len(v) > 65536 for v in argv)):
        raise ValueError('invalid native argv')
    if background._harness(argv) == 'codex' and argv[1:2] in (['exec'], ['e']):
        kind, i, valued, flags = 'codex', 2, ('--sandbox', '-s', '--model', '-m'), ('--json', '--ephemeral', '--skip-git-repo-check')
    elif argv[0] == 'opencode' and argv[1:2] == ['run']:
        kind, i, valued, flags = 'opencode', 2, (), ()        # the main session's own model and provider, nothing chosen here
    else:
        raise ValueError(ENTRY)
    prompt, opts = [], ({} if kind == 'codex' else {'harness': kind})
    while i < len(argv):
        value = argv[i]
        name, eq, inline = value.partition('=')
        if name in valued:
            i += 1
            if not eq and i >= len(argv):
                raise ValueError('missing native option value')
            opts['sandbox' if name in ('--sandbox', '-s') else 'model'] = inline if eq else argv[i]
            i += 0 if eq else 1
        elif value in flags:
            i += 1
        elif value.startswith('-'):
            raise ValueError('native option cannot preserve Host policy: ' + name)
        else:
            prompt.append(value)
            i += 1
    if len(prompt) != 1 or not prompt[0].strip() or len(prompt[0]) > 65536:
        raise ValueError('one explicit native prompt is required')
    from .codex_perm import MODES
    if 'sandbox' in opts and opts['sandbox'] not in MODES:
        raise ValueError('unknown sandbox')
    from . import slash
    if slash.parse(prompt[0]) is not None:
        raise ValueError('native slash commands use the current Host session entry')
    return prompt[0], opts


class _TerminalOrigin(dict):
    """R-0047 item 3: the origin policy() itself builds for an independent owner terminal (kernel/TTY gate passed).
    Host-made type only; a deep copy keeps it, a wire / JSON dict never is one."""


class Dispatch:
    """R-0047 item 3 (chairman 11-18): the immutable, host-held binding of ONE native busy dispatch, made in start().

    Its approvals are classified by the origin verified at dispatch time — never the main thread's turn that happens
    to be running when the approval arrives, never approval_review.ORIGIN — and only while this exact dispatch is live.
    `label` is approval_offlist's typed source for it: trust `host` only for a verified owner (or independent owner
    terminal) origin; a friend / same-owner / external origin stays `external`, a host / system one `host_read`,
    anything else `unknown`. Never `owner_dispatch`; money / irreversible calls still take the Face ID card
    (uv_list.FINGERPRINT_SOURCES), never `fingerprint_headless`."""
    __slots__ = ('key', 'binding', 'item', 'state', 'agent', 'epoch', 'estop', 'authority', 'label', 'task', 'ended',
                 'watchers')

    def __init__(self, host, key, binding, item, origin):
        from . import approval_offlist
        self.key, self.binding, self.item = key, binding, item
        self.state, self.agent, self.epoch, self.estop = host.st, host.agent, str(host.hist.epoch), host.estop
        task_id = getattr(host, '_task_id', None)
        if callable(task_id):
            task_id()        # list_approval initializes the host task epoch lazily; pin it before the snapshot
        self.authority = _authority(host)
        self.task, self.ended, self.watchers = None, False, set()
        # The main turn at dispatch time, read by the same host-held rules as any approval (ctl handler context).
        typed = approval_offlist.source(host)
        verified = isinstance(origin, dict) and origin.get('verified') is True and not origin.get('suspicious')
        if type(origin) is _TerminalOrigin and verified:
            trust, name = 'host', ('本机终端', 'local terminal')     # independent owner terminal; its --sandbox ceiling stays
        elif typed.get('type') == 'automation':
            trust, name = 'external', None  # incoming message, not a read-only Host job
        elif typed.get('trust') == 'owner':
            # _session_peer admits ordinary dispatch with an unverified / suspicious origin: never trusted from that.
            trust, name = ('host' if verified else 'unknown'), None
        else:
            trust, name = {'external': 'external', 'host': 'host_read', 'host_read': 'host_read'}.get(
                typed.get('trust'), 'unknown'), None
        if name is None:
            name = (typed.get('label', ''), typed.get('label_en', ''))
        self.label = approval_offlist.dispatch_label(name, trust)
        self.label['audit_turn'] = getattr(host, 'cur_turn', None)

    def end(self):
        """Authority first, then every pending approval of this dispatch is answered `gone` (refused, no allow)."""
        self.ended = True
        for fire in list(self.watchers):
            fire()

    def live(self, host):
        """Not done / stopped, no emergency stop since start (even if resumed), same State / epoch / main agent /
        task epoch / working folder, and still the registered dispatch of its key."""
        try:
            row = host.__dict__.get('_busy_native', {}).get(self.key) or {}
            return (not self.ended and row.get('dispatch') is self and (self.task is None or not self.task.done())
                    and host.st is self.state and host.agent is self.agent and not host.stopped()
                    and not host.stopping.is_set() and host.estop is self.estop
                    and str(host.hist.epoch) == self.epoch and _authority(host) == self.authority)
        except (AttributeError, TypeError, KeyError, ValueError):
            return False


def _authority(host):
    """The long-lived part of Host._approval_live_authority (a detached dispatch outlives the turn that made it)."""
    from . import approval_review
    return approval_review.digest([host.__dict__.get('task_epoch'), getattr(host.agent, 'kind', None),
                                   (getattr(host, 'agent_cfg', None) or {}).get('dir')])


def stop(host, req, pid, uid):
    """security r1 (Codex F3 / Claude F4): `agentj busy stop run:<key>` for a native dispatch, through the Host.
    The binding ends and its pending approvals are refused BEFORE the job is cancelled; stopping only removes
    authority, so any same-user caller may ask (as removing the board file always could)."""
    key = req.get('key')
    if uid != os.getuid() or not isinstance(key, str) or not re.fullmatch(r'run:[a-f0-9]{12}', key):
        return {'ok': False, 'error': 'invalid busy key'}
    book = getattr(host, 'dispatch_registrations', None)
    if book is not None:
        book.cancel(key)
    row = host.__dict__.get('_busy_native', {}).get(key)
    if row is None:
        return {'ok': True, 'native': False}
    if type(row.get('dispatch')) is Dispatch:
        row['dispatch'].end()
    task = row.get('task')
    running = task is not None and not task.done()
    if running:
        task.cancel()
    host.st.log('busy_native_stop', key=key, running=running)
    return {'ok': True, 'native': True, 'stopped': running}


def _main_peer(host, pid, table, platform=None):
    from . import provenance
    source = provenance.turn_source(host.agent)
    if ((source.get('role') == 'group' and source.get('kind') != 'unknown')
            or source.get('kind') == 'friend_task'):
        return False
    return _session_peer(host, pid, table, platform)


def _session_peer(host, pid, table, platform=None):
    """Process membership permits native dispatch, never owner attribution."""
    agent = host.agent
    if not (platform or sys.platform).startswith('linux') or getattr(agent, 'research', False):
        return False
    session = getattr(agent, 'session', None)
    if isinstance(session, dict):
        root, start = session.get('pid'), session.get('procStart')
    else:
        proc = getattr(agent, 'proc', None)
        root = getattr(proc, 'pid', None)
        if proc is None or getattr(proc, 'returncode', None) is not None:
            return False
        contexts = getattr(getattr(host, 'busy', None), 'context', {})
        start = next((v.get('proc_start') for v in contexts.values()
                      if isinstance(v, dict) and v.get('pid') == root), None)
    if not start or root not in table or str(start) != table[root][2]:
        return False
    current, seen = pid, set()
    while current in table and current not in seen and len(seen) < 64:
        if current == root:
            return True
        seen.add(current)
        current = table[current][0]
    return False


def main_launch_chain(host, pid, table):
    """Only a fresh descendant in the current trusted launch window can attach its job to that window."""
    from .busy_launch import MARGIN
    launch = host.busy.launch
    if not launch.current_chain() or not _main_peer(host, pid, table):
        return None
    agent = host.agent
    session = getattr(agent, 'session', None)
    root = session.get('pid') if isinstance(session, dict) else getattr(agent.proc, 'pid', None)
    if not isinstance(session, dict) and type(root) is int:
        from .approval_material import _ro_child
        root = _ro_child(root) or root      # 0319 S1: the light fence's harness, as if unfenced
    if pid == root:
        return None
    with launch.lock:
        window = launch.open
        if not window or not window[1] or not window[2] or any(end is None for _, end in launch.taint):
            return None
        while pid != root:  # _main_peer already proved a bounded path to this pinned root in the same table
            parent, _, _, started = table[pid]
            if started < window[0] or any(start - MARGIN <= started <= end + MARGIN
                                          for start, end in launch.taint):
                return None
            pid = parent
        return window[2]


def policy(host, req, pid, uid):
    from . import approval_material, busy_launch, codex_perm, ctl_auth, owner_lineage
    if uid != os.getuid() or type(pid) is not int or pid <= 1:
        raise Refusal('caller_unverified', 'unverified caller; use the paired Host session')
    table = caller_table(pid)
    if pid not in table:
        raise Refusal('caller_not_live', 'caller process is not live')
    try:
        text, opts = parse(req.get('argv', []))
    except Refusal:
        raise
    except ValueError as exc:
        raise Refusal('bad_command', str(exc)) from None
    kind = opts.get('harness', 'codex')
    agent = host.agent
    if agent is None or getattr(agent, 'kind', None) != kind or not isinstance(getattr(agent, 'cfg', None), dict):
        raise Refusal('session_mismatch', 'native plan must match the verified current ' + ('Codex' if kind == 'codex' else kind) + ' session')
    cfg = copy.deepcopy(agent.cfg)
    origin = approval_material.verified_caller_origin(host, pid)
    if (not origin or origin.get('verified') is not True or origin.get('suspicious')) and _session_peer(host, pid, table):
        # Ordinary work inherits the native session, never synthetic owner authority.
        origin = copy.deepcopy(origin or {})
    elif ((not origin or origin.get('verified') is not True or origin.get('suspicious'))
            and not sys.platform.startswith('linux') and owner_lineage.caller(host, pid) is not None):
        # macOS: no /proc table for _session_peer. The caller is a process of this very session, in a turn that goes
        # back to the owner (their own, their other device's, or a host notice about the work they started).
        origin = copy.deepcopy(origin or {})
    elif not origin or origin.get('verified') is not True or origin.get('suspicious'):
        if not sys.platform.startswith('linux'):
            raise Refusal('source_unverified', 'unknown source; on this platform dispatch only from inside the paired Host owner session')
        if (origin is not None or ctl_auth.refusal(pid, os.getpid(), host._agent_pids())
                or not ctl_auth.has_tty(pid) or 'sandbox' not in opts):
            raise Refusal('source_unverified', 'unknown source; dispatch inside the paired Host owner session, or use an independent owner terminal with explicit --sandbox')
        # An independent terminal is authenticated by the existing kernel/TTY gate;
        # it still runs through Host approvals and the configured Agent fence.
        origin = _TerminalOrigin({'verified': True, 'suspicious': False, 'channel': 'terminal',
                                  'session': str(host.hist.epoch), 'text': '', 'chain': []})
    if kind != 'codex':
        # R-0104: OpenCode runs through the same adapter class, cfg (fence, model, permission settings) and Host
        # approvals as the main session; there is no per-turn sandbox to narrow and nothing here widens it.
        if 'sandbox' in opts:
            raise Refusal('bad_command', 'native option cannot preserve Host policy: --sandbox')
        if (not isinstance(req.get('cwd'), str) or not Path(req['cwd']).is_absolute() or not cfg.get('dir')
                or str(Path(req['cwd']).absolute()) != str(Path(cfg['dir']).absolute())):
            raise Refusal('cwd_mismatch', 'dispatch cwd must be the verified session working directory')
        cfg.update(kind=kind, _workflow_ceo=True, session_mode='independent', follow_harness=False, _native_permissions={})
        return text, cfg, origin, 'session', table[pid][2]
    thread = getattr(agent, 'thread', None)
    if not isinstance(thread, dict):
        raise Refusal('session_unverified', 'current session sandbox is unverified; attach via the Host first')
    sb = thread.get('sandbox')
    ceiling = codex_perm.mode_of(sb)
    modes = codex_perm.MODES
    if ceiling not in modes:
        raise Refusal('session_unverified', 'current session sandbox is unverified; attach via the Host first')
    requested = opts.get('sandbox', ceiling)
    effective = modes[min(modes.index(requested), modes.index(ceiling))]
    if not isinstance(req.get('cwd'), str) or not Path(req['cwd']).is_absolute() or not cfg.get('dir'):
        raise Refusal('cwd_mismatch', 'dispatch cwd must be the verified session working directory')
    cwd = str(Path(req['cwd']).absolute())
    if cwd != str(Path(cfg['dir']).absolute()):
        raise Refusal('cwd_mismatch', 'dispatch cwd must be the verified session working directory')
    # A simple workspace sandbox cannot reproduce arbitrary extra-root policies.
    # Narrow such a policy rather than broadening its roots/network defaults.
    if effective == 'workspace-write' and isinstance(sb, dict) and any(
            sb.get(k) for k in ('writableRoots', 'writable_roots', 'excludeTmpdirEnvVar', 'excludeSlashTmp')):
        effective = 'read-only'
    native = {}
    human = getattr(agent, 'human', {}) or {}
    for wire, key in (('approvalPolicy', 'approval_policy'), ('approvalsReviewer', 'approvals_reviewer')):
        value = thread.get(wire)
        if value is None:
            value = human.get(key)
        if isinstance(value, (str, dict)):
            native[wire] = copy.deepcopy(value)
    cfg.update(_workflow_ceo=True, session_mode='independent', follow_harness=False, _native_permissions=native)
    if opts.get('model'):
        cfg['model'] = opts['model']
    return text, cfg, origin, effective, table[pid][2]


async def start(host, req, pid, uid, *, relay_profile=None):
    from . import busy, approval_review, busy_launch, owner_lineage
    from .core import process_evidence
    if host.stopped():
        raise Refusal('stopped', 'Stop everything is on; native dispatch was not started')
    key = req.get('key')
    if not isinstance(key, str) or not re.fullmatch(r'run:[a-f0-9]{12}', key):
        raise Refusal('bad_request', 'invalid busy key')
    text, cfg, origin, mode, proc_start = policy(host, req, pid, uid)
    if relay_profile is not None:
        from .agentsrelay_dispatch import pinned_profile
        cfg['_agentsrelay_provider'] = pinned_profile(relay_profile)
        cfg['model'] = cfg['_agentsrelay_provider'].model
    rows = host.__dict__.setdefault('_busy_native', {})
    digest = approval_review.digest(req)
    if key in rows:
        if rows[key]['binding'] != (pid, proc_start, digest):
            raise Refusal('bad_request', 'busy key already bound')
        return rows[key]['receipt']
    if len(rows) >= 128:
        raise Refusal('capacity', 'native dispatch book full; inspect existing work')
    kind = 'opencode' if cfg.get('kind') == 'opencode' else 'codex'
    it = busy.item(key, req.get('who'), 'ceo', req.get('label', ''), report=req.get('report'), cwd=cfg['dir'], harness=kind)
    it.update(started=time.time(), status='queued')
    if relay_profile is not None:
        it['waiting_for'] = 'relay'
    busy.write_item(host.st.root, it)
    # Host-held source, without pinning the Host PID as a worker ancestor.
    launch = host.busy.launch
    table = busy_launch.procs()
    chain = main_launch_chain(host, pid, table) if table.get(pid, (None, None, None))[2] == proc_start else None
    lineage = () if type(origin) is _TerminalOrigin else owner_lineage.caller(host, pid)
    born = (process_evidence.row(pid) or (None, 0))[1]
    with launch.lock:
        if sys.platform == 'darwin' and lineage is not None and launch.open and launch.open[1] and born >= launch.open[0]:
            chain = launch.open[2]       # the same proof as main_launch_chain, from the macOS process rows
        launch.jobs[key] = {f: str(it.get(f) or '')[:400] for f in ('who', 'label', 'report')} | busy.restart_meta(it)
        if chain:
            launch.jobs[key]['chain'] = chain
        if lineage is not None:
            launch.jobs[key]['lineage'] = lineage
        launch.dirty = True
    launch.save()
    receipt = {'ok': True, 'key': key, 'manager': 'host-native-adapter',
               'harness': 'codex app-server' if kind == 'codex' else kind + ' (main session adapter)',
               'sandbox': mode if kind == 'codex' else 'main session settings, Agent J fence', 'model': cfg.get('model') or getattr(host.agent, 'thread', {}).get('model'), 'approval': copy.deepcopy(cfg['_native_permissions'].get('approvalPolicy', 'native default')), 'fence': bool(cfg.get('fence', True)),
               'network': 'not checked: no approved probe target', 'state': 'queued', 'next': 'end_turn', 'detail': END_TURN}
    try:
        dispatch = Dispatch(host, key, (pid, proc_start, digest), it, origin)
    except (AttributeError, TypeError, ValueError, KeyError):
        dispatch = None       # fail closed: an unbound runner's approvals are `unknown`, the dispatch itself is unchanged
    rows[key] = {'binding': (pid, proc_start, digest), 'receipt': receipt, 'dispatch': dispatch,
                 'queued_since': it['since']}
    token = approval_review.ORIGIN.set(copy.deepcopy(origin))
    try:
        if relay_profile is not None:
            from . import agentsrelay_dispatch
            agentsrelay_dispatch.runtime(host)['rows'][key] = {'status': 'queued'}
            task = asyncio.create_task(agentsrelay_dispatch.run_queued(host, cfg, text, mode, it))
        else:
            task = asyncio.create_task(run(host, cfg, text, mode, it))
    finally:
        approval_review.ORIGIN.reset(token)
    rows[key]['task'] = task
    if dispatch is not None:
        dispatch.task = task
    return receipt


def _runner_host(host, dispatch=None):
    from . import owner_avatar
    from .list_approval import NativeContext
    class Context(NativeContext):
        def live(self, controller):
            return (controller is host and super().live(proxy)
                    and (dispatch is None or dispatch.live(controller)))
    class Proxy(owner_avatar._Host):
        def _native_audit_source(self):
            if type(dispatch) is not Dispatch or not dispatch.live(host):
                return None
            return dict(dispatch.label)

        async def ask(self, tool, inp, gone=None, **kw):
            context = kw.get('_native_context')
            if context is None and kw.get('_harness_permission'):
                context = NativeContext.capture(self.runner)
            if type(context) is NativeContext and context.live(self):
                kw['_native_context'] = Context(context.adapter, context.process, context.cwd, context.session)
            kw.pop('avatar', None)
            kw['background'] = ('busy_dispatch', dispatch)
            if dispatch is None:
                return await host.ask(tool, inp, gone, **kw)
            # A `busy stop` / job end while this approval waits (decision, audit, card) answers it `gone`.
            ended = asyncio.get_running_loop().create_future()
            def fire(_=None):
                if not ended.done():
                    ended.set_result(True)
            dispatch.watchers.add(fire)
            if gone is not None:
                gone.add_done_callback(fire)
            if dispatch.ended:
                fire()
            try:
                return await host.ask(tool, inp, ended, **kw)
            finally:
                dispatch.watchers.discard(fire)
        async def question(self, card, gone=None, **kw):
            # R-0104 security N1: a detached OpenCode runner's question would reach the phone as a main card (no dispatch
            # label, no stop binding); refused, the adapter answers reject. Codex keeps its existing path.
            if getattr(getattr(self, 'runner', None), 'kind', None) != 'codex':
                return 'refused', None
            return await host.question(card, gone, **kw)
    proxy = Proxy(host, 'Busy native dispatch', None)
    return proxy


async def run(host, cfg, text, mode, it):
    from . import busy, owner_avatar
    from .agent_codex import CodexAgent
    from .privacy import redact
    sandbox = ({'type': 'readOnly'} if mode == 'read-only' else
               {'type': 'workspaceWrite', 'writableRoots': [], 'networkAccess': False,
                'excludeTmpdirEnvVar': True, 'excludeSlashTmp': True} if mode == 'workspace-write' else
               {'type': 'dangerFullAccess'})
    class BusyCodex(CodexAgent):
        def _on_note(self, method, params):
            progress.output(time.monotonic())
            if it.get('status') == 'stalled':
                it.update(status='running', stalled_at=None)
            return super()._on_note(method, params)

        async def _retry_rate(self, why):
            # The first native turn may already have produced effects. Never
            # turn a quota/transport failure into a second dispatched turn.
            self.rate_retry = False
            self.turn_status = {'status': 'failed'}

        async def call(self, method, params=None, *args, **kw):
            if method == 'turn/start':
                params = {**(params or {}), 'sandboxPolicy': sandbox, **cfg.get('_native_permissions', {})}
                # Keep the approval adapter's own ceiling consistent with the turn.
                self.thread['sandbox'] = sandbox
            return await super().call(method, params, *args, **kw)

        def policy(self):
            value = super().policy()
            value.update(sandbox=mode, **cfg.get('_native_permissions', {}))
            return value
    row = (getattr(host, '__dict__', None) or {}).get('_busy_native', {}).get(it.get('key')) or {}
    dispatch = row.get('dispatch') if type(row.get('dispatch')) is Dispatch and row['dispatch'].item is it else None
    proxy = _runner_host(host, dispatch)
    if cfg.get('kind') == 'opencode':
        from .agent_opencode import OpenCodeAgent as Runner
    else:
        Runner = BusyCodex
    runner = Runner(proxy, cfg, persist=False)
    proxy.runner = runner
    code = None
    stop = threading.Event()
    admitted = False
    from .busy_dispatch import Progress, cpu_snapshot, codex_session_snapshot
    progress = Progress(time.monotonic(), None)
    pin = None
    worker = asyncio.current_task()
    async def heartbeat():
        nonlocal pin
        while True:
            if host.stopped():
                stop.set()
                worker.cancel()
                return
            if not admitted:
                # Don't overwrite wait_capacity's reservation.
                await asyncio.sleep(busy.HEARTBEAT)
                continue
            proc = getattr(runner, 'proc', None)
            if proc is not None:
                from .busy_probe import start_id
                it.update(pid=proc.pid, proc_start=start_id(proc.pid), child_pid=proc.pid)
                if pin is None:
                    pin = cpu_snapshot(proc.pid)
                snapshot = (cpu_snapshot(proc.pid, pin[0]) if pin else None,
                            len(getattr(runner, 'collect', []) or []),
                            codex_session_snapshot(runner.image_home, getattr(runner, 'tid', None))
                            if getattr(runner, 'image_home', None) else ())
                if progress.observe(time.monotonic(), snapshot):
                    it.update(status='stalled', stalled_at=time.time())
                elif not progress.stalled:
                    it.update(status='running', stalled_at=None)
            else:
                it['status'] = 'running'
            busy.write_item(host.st.root, it)
            await asyncio.sleep(busy.HEARTBEAT)
    beat = asyncio.create_task(heartbeat())
    try:
        path = busy.items_dir(host.st.root) / (busy._safe(it['key']) + '.json')
        if it.pop('waiting_for', None):
            busy.write_item(host.st.root, it)
        if not await asyncio.to_thread(busy.wait_capacity, stop, path):
            code = 130
            return code
        if host.stopped():
            code = 130
            return code
        if cfg.get('_agentsrelay_provider') is not None:
            from . import agentsrelay_dispatch
            # Native resource capacity can wait again after the Relay semaphore.
            # This is the final disclosure boundary before any provider dispatch.
            if not await agentsrelay_dispatch.execution_allowed(host, cfg, text, it):
                code = 126
                return code
            if host.stopped():
                code = 130
                return code
        admitted = True
        row.pop("queued_since", None)
        it["delivery_started"] = time.time()
        it.update(status="running", admitted_at=it["delivery_started"])
        busy.write_item(host.st.root, it)
        out, result = await runner.run_once(text)
        code = result if type(result) is int else None
        it['log_tail'] = redact((out or '') + '\n' + (getattr(runner, 'err_tail', '') or ''), paths=True)[-2048:]
    except asyncio.CancelledError:
        code = 130
        raise
    except (OSError, ValueError, RuntimeError):
        it['log_tail'] = 'native adapter failed; inspect delivery; outcome unknown; never replay automatically'
    finally:
        if dispatch is not None:
            dispatch.end()
        stop.set()
        beat.cancel()
        await asyncio.gather(beat, return_exceptions=True)
        busy.write_finished(host.st.root, it, code, cfg.get('dir'))
        busy.remove_item(host.st.root, it['key'])

    return code
