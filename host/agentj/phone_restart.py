"""P435: an owner-signed manual restart, preserving native permissions and the conversation.

Only reset.Desk calls this after signature verification. Never used by automatic support advice.
"""
from __future__ import annotations
import asyncio
import contextlib
import os
import signal
import sys
from . import agent, shared_pin


# Native launcher restrictions: copy only from the verified local process, never from a phone request.
# Values (including inline native settings) stay in memory; never log or serialize them.
VALUES = {'--permission-mode', '--permission-prompts', '--permission-prompt-tool', '--settings',
          '--setting-sources', '--agent', '--agents', '--max-budget-usd', '--max-turns'}
MULTI = {'--allowedTools', '--allowed-tools', '--disallowedTools', '--disallowed-tools',
         '--tools', '--mcp-config', '--add-dir', '--plugin-dir'}
SWITCHES = {'--restricted', '--bare', '--strict-mcp-config', '--dangerously-skip-permissions',
            '--allow-dangerously-skip-permissions'}


def native_flags(argv):
    out = []
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == '--':
            break
        key = arg.split('=', 1)[0]
        i += 1
        if key in SWITCHES:
            out.append(arg)
        elif key in VALUES | MULTI:
            out.append(arg)
            if '=' in arg:
                continue
            start = i
            if key in VALUES:
                if i < len(argv) and not argv[i].startswith('--'):
                    out.append(argv[i]); i += 1
            else:
                while i < len(argv) and not argv[i].startswith('-'):
                    out.append(argv[i]); i += 1
            if start == i:
                raise ValueError('native restriction argument missing')
    return out


# The runtime modes a restart puts back. bypassPermissions is never taken from observation, only from the launch flags.
MODES = ('auto', 'acceptEdits', 'plan', 'dontAsk')
WIDER = ('auto', 'acceptEdits', 'bypassPermissions')
MODE_SCAN = 4 * 1024 * 1024


def _latest(a, sid, key):
    """Rows of the conversation's own transcript that carry `key`, newest first."""
    import json
    from .shared import claude_transcript
    try:
        path = claude_transcript(a.cfg['dir'], sid)
        with open(path, 'rb') as f:
            f.seek(max(0, path.stat().st_size - MODE_SCAN))
            lines = f.read().split(b'\n')
    except (OSError, KeyError, TypeError):
        return
    for line in reversed(lines):
        if b'"%s"' % key.encode() not in line:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and isinstance(row.get(key), str):
            yield row


def last_version(a, sid):
    """The Claude Code version that last wrote this conversation."""
    return next((row['version'] for row in _latest(a, sid, 'version')), None)


def observed_mode(a, sid):
    """The permission mode the conversation last ran in, from its own transcript (main thread). '' = there is a conversation
    but its mode is not in the part read (MODE_SCAN) or the file is unreadable: the owner is told (MODE_UNREAD). None = nothing yet."""
    for row in _latest(a, sid, 'permissionMode'):
        if (row.get('type') in ('user', 'permission-mode') and not row.get('isSidechain')):
            return row['permissionMode']
    from .shared import claude_transcript
    try:
        with open(claude_transcript(a.cfg['dir'], sid), 'rb') as f:
            return '' if os.fstat(f.fileno()).st_size > MODE_SCAN or b'"type":"user"' in f.read().replace(b'": "', b'":"') else None
    except (FileNotFoundError, KeyError, TypeError):
        return None
    except OSError:
        return ''


MODE_UNREAD = ('重新打开了这段对话，但没读到它之前用的权限模式，所以没有恢复自动放行。要换模式，请在 Agent J 主机的终端里用 `claude --resume` 打开它，再按 Shift+Tab。',
               'The conversation was reopened, but the permission mode it was using could not be read, so automatic approval was not '
               'restored. To change the mode, open it in a terminal on the computer with `claude --resume` and press Shift+Tab.')
LIMITS_UNKNOWN = ('没有重启：读不到这段对话启动时的限制（例如禁用了哪些工具），直接重启会把它们丢掉。请在 Agent J 主机的终端里用原来的启动参数加 `--resume` 打开这段对话，手机会自动接过去。',
                  'Not restarted: the limits this conversation was started with (such as disallowed tools) could not be read, and a '
                  'restart would drop them. Open it in a terminal on the computer with your original options plus `--resume`; '
                  'the phone follows it there.')


def say(host, pair):
    from .text import pick
    return pick(getattr(host, 'lang', 'zh'), *pair)


def explain(host, res):
    """For restarts no phone page is waiting on: why nothing was started."""
    if res.get('why') == 'limits_unknown':
        host.agent_notice(say(host, LIMITS_UNKNOWN))


def with_mode(flags, mode):
    """vr-restart-attach-1222: the mode chosen while running (Shift+Tab, a setting since changed) is on no command line, so a
    restart from launch flags alone came back asking for every tool. Every other restriction flag stays as it was."""
    whole, i = [], 0
    while i < len(flags):                # a --permission-mode without its value is no choice of the owner's: dropped
        arg, value = flags[i], flags[i + 1] if i + 1 < len(flags) else ''
        if arg != '--permission-mode':
            whole += [arg] if arg != '--permission-mode=' and not arg.startswith('--permission-mode=-') else []
            i += 1
        else:
            whole += [arg, value] if value and not value.startswith('-') else []
            i += 1 if value.startswith('-') else 2
    flags = whole
    if mode not in (*MODES, 'default', ''):
        return list(flags)
    if not mode:                         # unreadable: it may have been a stricter one, so nothing wider comes back, not
        out = with_mode(flags, 'default')                  # from the launch and not from the owner's settings
        return out if any(x.partition('=')[0] == '--permission-mode' for x in out) else ['--permission-mode', 'default', *out]
    out, skip = [], False
    for i, arg in enumerate(flags):
        given = flags[i + 1] if arg == '--permission-mode' and i + 1 < len(flags) else arg.partition('=')[2]
        if skip:
            skip = False
        elif arg == '--dangerously-skip-permissions':
            out.append('--allow-dangerously-skip-permissions')     # still reachable, no longer the mode it starts in
        elif arg != '--permission-mode' and not arg.startswith('--permission-mode='):
            out.append(arg)
        elif mode == 'default' and given not in WIDER:
            out.append(arg)              # back to asking: only a launch mode wider than that is dropped
        else:
            skip = arg == '--permission-mode'
    return out if mode == 'default' else ['--permission-mode', mode, *out]


def terminals(host, directory, sid=''):
    """Live Claude sessions of this folder in the owner's own terminals: never a child of Agent J or of its PTY helper."""
    from . import shared_pty
    from .codex_procs import parent      # reads across users: root's login / sshd sit between a terminal and pid 1
    from .shared import claude_sessions
    helper = shared_pty.helper_pid(host.st.root)
    if helper is None and shared_pty.present(host.st.root):
        return []                        # a helper that does not answer: its children cannot be told from the owner's
    ours = {os.getpid(), helper, getattr(getattr(getattr(host, 'agent', None), 'native', None), 'pid', None)} - {None}
    out = []
    for d in claude_sessions(directory, sid, True):
        pid, seen = d['pid'], set()
        while type(pid) is int and pid > 1 and pid not in seen and len(seen) < 32 and pid not in ours:
            seen.add(pid)
            pid = parent(pid)
        if pid in (0, 1) and pid not in ours:     # the whole chain was read
            out.append(d)
    return out


async def attach_terminal(a, target):
    """Follow a session that is already open instead of starting a second copy of it."""
    a._repin(a.cfg.get('shared_session_id') or '', target, 'terminal')
    if not await a._bind_session(target):
        raise ValueError('terminal attach failed')
    if getattr(a, '_phone_restart_flags', []) is None:
        del a._phone_restart_flags       # it was about the copy just left, not about this session


def waiting_orders(host):
    """Labels of the waiting `busy run` orders this restart ends: those whose authority is pinned to this very Agent process
    (queued_authority.Original). The owner's own direct orders stay queued (queued_authority.Order)."""
    runs = getattr(getattr(host, 'dispatch_registrations', None), 'runs', None)
    if not isinstance(runs, dict):
        return []
    from . import privacy
    return [privacy.redact(str(r.ticket.contract.get('label') or ''))[:60] for r in runs.values()
            if r.waiting and not r.admitted
            and ((order := getattr(r.ticket, 'order', None)) is None or order.ended)]


def tell_orders(host, labels):
    if not labels:
        return
    from .text import pick
    host.st.log('phone_restart_orders', count=len(labels))
    names = '、'.join(x for x in labels[:3] if x)
    host.agent_notice(pick(getattr(host, 'lang', 'zh'),
                           f'重启时有 {len(labels)} 个排队中的派单' + (f'（{names}）' if names else '') + '失效了，命令没有启动。需要的话请让我重新派一次。',
                           f'{len(labels)} queued job(s)' + (f' ({names})' if names else '') + ' lost their authorisation in this '
                           'restart and did not start. Ask me to dispatch them again if you still need them.'))


def terminal_restart_required(a, selected=None) -> bool:
    """macOS cannot preserve an external shared process's restart profile."""
    if sys.platform != "darwin" or getattr(a, "kind", None) != "claude":
        return False
    if (getattr(a, "cfg", None) or {}).get("session_mode") != "shared":
        return False
    selected = selected or getattr(a, "session", None)
    native = getattr(a, "native", None)
    return bool(selected and (native is None or native.pid != selected.get("pid")))


class TerminalRestartRequired(ValueError):
    pass


def launched(a, sid, flags=None):
    """Remember, bound to that very process and conversation, the restrictions the managed Claude runs with: `flags` when it was
    started just now, else (taken over alive after a service restart) read back from its launch. In memory only."""
    native = a.native
    if native is None:                   # closed meanwhile
        return None
    if flags is None:
        from . import shared_pty
        with contextlib.suppress(OSError, ValueError):        # stays None = unknown, never taken for "none"
            flags = native_flags(shared_pty.launch_argv(native))
    flags = None if flags is None else list(flags)
    a._launch_flags = (native.pid, flags, sid)
    return flags


def known(a, sid):
    """What this actor knows with no process to ask: how its own copy of this conversation was started, else the limits it was
    handed. () = none were ever set; None = there may be some, unreadable."""
    last = getattr(a, '_launch_flags', None)
    return last[1] if last and sid and last[2] == sid else getattr(a, '_phone_restart_flags', ())


def profile(a, sid=None):
    attached = getattr(a, 'session', None)
    selected = attached
    if not selected and sid:
        from .shared import claude_sessions
        rows = claude_sessions(a.cfg['dir'], sid)
        if not rows and getattr(a, '_launch_flags', (0, 0, None))[2] == sid and (flags := known(a, sid)) is not None:
            return list(flags)           # it ended, and this actor started it or took it over
        if len(rows) != 1:
            raise ValueError('native restriction profile unavailable')
        selected = rows[0]
    if not selected:
        if (flags := known(a, sid)) is None:
            raise ValueError('native restriction profile unavailable')
        return list(flags)
    if terminal_restart_required(a, selected):
        raise TerminalRestartRequired
    if not attached:
        a.session = selected
    native = getattr(a, 'native', None)
    if native is not None and native.pid == selected.get('pid'):
        pid, flags, _sid = getattr(a, '_launch_flags', (None, None, None))
        if pid != native.pid or flags is None:       # taken over after a service restart, on any platform; else the ones it was given
            flags = launched(a, selected.get('sessionId')) if getattr(native, 'helper', None) else getattr(a, '_phone_restart_flags', None)
        if flags is not None:
            return list(flags)
        if getattr(native, 'returncode', None) is not None or getattr(native, 'helper', None) or sys.platform != 'linux':
            raise ValueError('native restriction profile unavailable')      # never [] for "not known"
    from .shared import _same_process
    if not selected.get('procStart') or not _same_process(selected):
        raise ValueError('process identity unavailable')
    from .shared_pty import process_argv
    argv = process_argv(selected['pid'])
    if not _same_process(selected):
        raise ValueError('process identity changed')
    return native_flags(argv)


async def end_selected(a):
    """Terminate exactly the attached Claude process, not its terminal or any other session.

    Linux pidfd binds the signal to the verified process. Elsewhere require the registry's
    process-start identity on every signal; missing identity fails closed.
    """
    from .shared import claude_sessions, _same_process
    selected = a.session
    if not selected:
        return
    pid, sid = selected.get('pid'), selected.get('sessionId')
    if a.native and a.native.pid == pid:
        return  # the owned child handle (including an already reaped child) is authoritative
    rows = claude_sessions(a.cfg['dir'], sid)
    if not any(r.get('pid') == pid for r in rows):
        raise ValueError('selected process unverified')
    if not selected.get('procStart') or not _same_process(selected):
        raise ValueError('process identity unavailable')
    fd = None
    try:
        if hasattr(os, 'pidfd_open') and hasattr(signal, 'pidfd_send_signal'):
            fd = os.pidfd_open(pid)
        elif not selected.get('procStart'):
            raise ValueError('process identity unavailable')
        def alive():
            try:
                os.kill(pid, 0)
                return _same_process(selected)
            except ProcessLookupError:
                return False
        def send(sig):
            if not alive():
                return
            if fd is not None:
                signal.pidfd_send_signal(fd, sig)
            else:
                os.kill(pid, sig)
        send(signal.SIGTERM)
        for _ in range(50):
            if not alive():
                return
            await asyncio.sleep(.1)
        send(signal.SIGKILL)
        for _ in range(20):
            if not alive():
                return
            await asyncio.sleep(.1)
        raise ValueError('selected process did not exit')
    finally:
        if fd is not None:
            os.close(fd)


async def prepare(a, sid):
    if a.kind == 'claude' and a.cfg.get('session_mode') == 'shared':
        from .shared import claude_sessions
        if sid and hasattr(a, 'host') and (open_now := await asyncio.to_thread(terminals, a.host, a.cfg['dir'], sid)):
            want = getattr(a, '_restart_target', None) or {}
            return await attach_terminal(a, next((d for d in open_now if (d['pid'], d.get('procStart')) == (
                want.get('pid'), want.get('procStart'))), open_now[0]))
        if getattr(a, '_phone_restart_flags', []) is None:
            raise ValueError('native restriction profile unavailable')      # never start one without the owner's limits
        await a.ordinary_start(resume=sid, extra_flags=getattr(a, '_phone_restart_flags', []))
        rows = [r for r in claude_sessions(a.cfg['dir']) if r['pid'] == a.native.pid]
        if len(rows) != 1 or (sid and rows[0]['sessionId'] != sid):
            raise ValueError('startup session unconfirmed')
        a._repin(sid, rows[0], 'phone_restart')
        if not await a.attach(False):
            raise ValueError('attach failed')
        return
    if a.kind == 'opencode':
        if not await a._spawn():
            raise ValueError('native connection failed')
    # #484: Codex's `_ready` (spawn the app-server Agent J owns, then resume the thread) — `_thread` alone wrote to the
    # stopped app-server, so every reopen of a Codex session failed and dropped the conversation pin
    fn = {'claude': '_ensure', 'codex': '_ready', 'opencode': '_session_ok'}[a.kind]
    if not await getattr(a, fn)():
        raise ValueError('native resume failed')


async def run(host, release=False, target=None, still=None):
    """One restart or move at a time. `still` is asked again once it is this one's turn."""
    async with host.__dict__.setdefault('_phone_restart_lock', asyncio.Lock()):
        if still is not None and not still():
            return {'ok': False, 'why': 'superseded'}
        return await _run(host, release, target, still)


async def _run(host, release, target, still=None):
    """release (#484): the shared-Codex desktop turn the phone's message waits behind was judged dead (reset.desktop_dead);
    the reopened actor delivers past it instead of waiting again. Queued and not-yet-delivered owner messages follow the
    reopened actor (never dropped: #484 「排队的消息接着发」); a message the harness already has is not sent twice.
    target (vr-restart-attach-1222): a session already open in the owner's terminal to follow; no owner terminal is ended."""
    if host.stopped():
        return {'ok': False, 'why': 'estop'}
    old = host.agent
    if old is None or old.kind not in ('claude', 'codex', 'opencode'):
        return {'ok': False, 'why': 'unavailable'}
    cfg = dict(old.cfg)
    sid = ((getattr(old, 'session', None) or {}).get('sessionId') if old.kind == 'claude' else None) \
        or cfg.get('shared_session_id') or host.st.agent_session(old.kind)
    flags, unread = [], False
    if target is not None:
        if not any((d['pid'], d.get('procStart')) == (target.get('pid'), target.get('procStart'))
                   for d in await asyncio.to_thread(terminals, host, cfg['dir'], target['sessionId'])):
            return {'ok': False, 'why': 'target_unavailable'}      # nothing has been ended yet
        try:                             # only used when that terminal is gone by then and a background one must be started
            flags = profile(old, sid)
        except (OSError, ValueError):
            flags = None
        sid = cfg['shared_session_id'] = target['sessionId']
        if flags is not None:
            mode = await asyncio.to_thread(observed_mode, old, sid)
            flags, unread = with_mode(flags, mode), mode == ''
    elif old.kind == 'claude' and cfg.get('session_mode') == 'shared':
        try:
            flags = profile(old, sid)
        except TerminalRestartRequired:
            return {'ok': False, 'why': 'terminal_restart'}
        except (OSError, ValueError) as e:
            host.st.log('phone_restart', agent=old.kind, result='limits_unknown', error=type(e).__name__)
            return {'ok': False, 'why': 'limits_unknown'}         # nothing has been ended
        if sid:
            mode = await asyncio.to_thread(observed_mode, old, sid)
            flags, unread = with_mode(flags, mode), mode == ''
        await end_selected(old)
    dead = None
    if release:
        path = getattr(old, 'wait_path', None) or getattr(old, 'rollout', None)
        try:
            dead = (str(path), path.stat().st_size) if path is not None else None
        except OSError:
            dead = None
    if still is not None and not still():
        return {'ok': False, 'why': 'superseded'}
    old.halting = True
    current = getattr(old, 'cur_send', None)
    queue = getattr(old, 'q', None)
    # Includes the message picked from q but still waiting for transcription (not yet cur_send).
    pending = [x for x in getattr(getattr(host, 'sends', None), 'items', {}).values()
               if getattr(x, 'state', None) == 'pending']
    if queue is not None:
        queued = set()
        while not queue.empty():
            queued.add(id(item := queue.get_nowait()))
            pending.append(item)
        pending = [x for x in pending if id(x) in queued or getattr(x, 'state', None) == 'pending']
    orders = waiting_orders(host)
    from . import native_advisory
    stale = native_advisory.take_held(old)
    native_advisory.drop_controls(host, old, pending)  # 0378 Q3: a waiting /compact · /clear is ended here, never orphaned or carried
    await old.stop()  # cancels the current actor and releases its turn lock; only owned native processes are killed
    ended = native_advisory.process_ended(old)   # only a native that is verifiably gone cannot run them
    if current is not None:
        # A delivered/uncertain write is never sent again; one the harness never got goes first in the reopened queue.
        if getattr(current, 'state', None) == 'pending' and all(x is not current for x in pending):
            pending.insert(0, current)
        if getattr(host, 'cur_turn', None) == getattr(current, 'turn', None):
            host.agent_turn_end()
    if queue is not None:
        later = []
        while not queue.empty():                 # arrivals while the old actor stopped come after the earlier ones
            later.append(queue.get_nowait())
        native_advisory.drop_controls(host, old, later)
        seen = set()
        for item in pending + later:
            if id(item) not in seen and getattr(item, 'state', None) != 'cancelled' and not getattr(item, 'cancelled', False):
                seen.add(id(item))
                queue.put_nowait(item)
    def replacement(activate=False):
        a = agent.make(host, cfg)
        a._phone_restart_flags = flags
        a._restart_target = target
        if dead is not None and hasattr(a, 'dead_turn'):
            a.dead_turn = dead       # #484: wait_desktop delivers past the dead desktop turn (same rollout, same size)
        if queue is not None:
            a.q = queue  # arrivals during reopening follow the replacement, not the stopped actor
        host.agent = a
        host.agent_cfg = dict(a.cfg)
        if activate:
            a.start()
        return a
    fresh = False
    try:
        res = await _reopen(host, old, cfg, sid, replacement, fresh, stale, ended)
        tell_orders(host, orders)
        if unread and res.get('ok') and not res.get('new') and getattr(host.agent, 'native', None) is not None:
            host.agent_notice(say(host, MODE_UNREAD))
        return res
    finally:
        native_advisory.redeliver(host, None, stale, None, ended)   # whatever was not queued again leaves the queue


async def _reopen(host, old, cfg, sid, replacement, fresh, stale, ended):
    from . import native_advisory
    async with host.turn_lock:
        for gid in list(getattr(host, 'grants', {})):
            host.end_grant(gid, 'turn_end')
        host.__dict__.pop('_parked_ok', None)
        host.__dict__.pop('_approval_repeat', None)
        for attempt in range(3):
            if host.stopped():
                replacement()  # do_resume starts this dormant actor after the owner's explicit resume
                return {'ok': False, 'why': 'estop'}
            a = replacement()
            try:
                await asyncio.wait_for(prepare(a, sid if not fresh else None), 45)
                if host.stopped():
                    await a.stop()
                    replacement()
                    return {'ok': False, 'why': 'estop'}
                actual = host.st.agent_session(a.kind)
                if a.cfg.get('session_mode') == 'shared' and actual:
                    shared_pin.write(host.st, a.kind, actual)
                    a.cfg['shared_session_id'] = actual
                host.agent_cfg = dict(a.cfg)
                if not fresh and ended:
                    native_advisory.redeliver(host, a, stale, sid, True)
                a.start()
                a.set_status('idle')
                host.st.log('phone_restart', agent=a.kind, result='new' if fresh else 'resumed')
                return {'ok': True, 'new': fresh}
            except asyncio.CancelledError:
                await a.stop()
                raise
            except Exception as e:  # noqa: BLE001
                host.st.log('phone_restart_attempt', agent=a.kind, fresh=fresh, error=type(e).__name__)
                await a.stop()
                if host.stopped() or fresh or attempt == 2:
                    dormant = replacement(activate=not host.stopped())
                    dormant.set_status('down')
                    return {'ok': False, 'why': 'estop' if host.stopped() else 'failed'}
                if sid and not attempt:
                    from .reset import write_undo
                    write_undo(host.st, old.kind, sid)
                cfg['shared_session_id'] = ''
                host.st.set_agent_session(old.kind, None)
                shared_pin.write(host.st, old.kind, '')
                fresh = True
                if not attempt and old.kind == 'claude' and cfg.get('session_mode') == 'shared':
                    # a session the owner has open here comes before a second, empty one in the background
                    open_now = await asyncio.to_thread(terminals, host, cfg['dir'])
                    if open_now:
                        sid, fresh = open_now[0]['sessionId'], False
    return {'ok': False, 'why': 'failed'}
