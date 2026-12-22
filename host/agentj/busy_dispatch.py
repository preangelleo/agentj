"""Independent busy dispatch with bounded metadata-only progress."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import threading
import time

STALL_AFTER = 600
UNREACHABLE = ('没连上 Agent J 服务，隔离会话只能用本实例的后台任务通道。请在主机终端检查同一实例的 '
               'agentj service status，确认服务和 CLI 都已更新。 / Host not reachable (service offline or control socket '
               'hidden inside the Agent sandbox). Check agentj service status for the same instance on the host '
               'and make sure both service and CLI are up to date.')


def _fenced_call(st, op, **fields):
    # One connection only. Preserve ctl_call's distinction between a missing
    # listener and an ambiguous outcome after sending. Never proxy a ctl frame.
    from types import SimpleNamespace
    from . import host_diagnostics, instance, names
    from .state import State
    path = names.elevate_sock(st)
    # Reject an explicit --instance that disagrees with a mounted seat
    # before sending the brief. Custom state roots are checked by the Host.
    selected = instance.current()
    if host_diagnostics.host_instance(State(path.parent.parent)) not in (None, selected):
        return {'ok': False, 'category': 'instance_mismatch',
                'error': '请使用当前隔离会话的实例 / Use the current session instance'}
    return names.ctl_call(SimpleNamespace(sock_path=path),
                          {'t': op, 'selected_instance': selected, **fields}, timeout=10)


def list_tasks(st):
    from . import fence, names
    from .cli import _ctl_quiet
    if not (sys.platform.startswith('linux') and fence.inside()):
        return _ctl_quiet(st, {'cmd': 'busy_list'})
    try:
        reply = _fenced_call(st, 'busy_list')
        if (reply and reply.get('ok') is True and isinstance(reply.get('busy'), dict)
                and isinstance(reply['busy'].get('tasks'), list)):
            return reply
        return None
    except names.ServeBusy:
        return None


class NotAccepted(RuntimeError):
    exit_code = 3

    def __init__(self, category, error):
        self.category = category
        super().__init__(f'未接单 / not_accepted (category={category}): {error}; nothing was queued or started, '
                         'the background list stays empty; tell the owner why, fix the cause, then dispatch again')


class OutcomeUnknown(RuntimeError):
    exit_code = 4
    category = 'outcome_unknown'

    def __init__(self, key):
        super().__init__(f'结果不明 / outcome_unknown: Host launch outcome unknown; inspect {key} with '
                         '`agentj busy list --json`; never replay. 主机未返回有效回执，请按任务编号核对，切勿重派。')


class Progress:
    action = 'record-only'

    def __init__(self, now, snapshot):
        self.last = now
        self.snapshot = snapshot
        self.stalled = False
        self.lock = threading.Lock()

    def output(self, now):
        with self.lock:
            self.last = now
            self.stalled = False

    def observe(self, now, snapshot):
        with self.lock:
            if snapshot != self.snapshot:
                self.snapshot = snapshot
                self.last = now
                self.stalled = False
            if not self.stalled and now - self.last >= STALL_AFTER:
                self.stalled = True
                return True
        return False


def tree_snapshot(cwd, limit=256):
    """Bounded top-level metadata, no content, symlink traversal or home scan."""
    cwd = Path(cwd).absolute()
    home = Path.home().absolute()
    if cwd == home or cwd in home.parents or cwd == Path('/'):
        return ()
    out = []
    try:
        with os.scandir(cwd) as entries:
            for i, entry in enumerate(entries):
                if i >= limit:
                    break
                if entry.name.startswith('.') or entry.is_symlink():
                    continue
                info = entry.stat(follow_symlinks=False)
                out.append((entry.name, info.st_mtime_ns, info.st_size))
    except OSError:
        pass
    return tuple(sorted(out))


def write_probe(cwd):
    """Verify the work directory before launch, remove exactly our own file."""
    fd, name = tempfile.mkstemp(prefix='.agentj-write-probe-', dir=cwd)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(b'agentj busy write probe\n')
            stream.flush()
    finally:
        Path(name).unlink(missing_ok=True)


def reject_bypass(cmd):
    forbidden = {'--dangerously-skip-permissions', '--dangerously-bypass-approvals-and-sandbox',
                 '--yolo', '--allow-dangerously-skip-permissions'}
    if any(arg.split('=', 1)[0] in forbidden for arg in cmd):
        raise ValueError('unsafe permission bypass is not supported by busy run')


def _bash_file(cmd):
    import re
    return (len(cmd) == 2 and cmd[0] == 'bash' and isinstance(cmd[1], str)
            and re.fullmatch(r'[\w./][\w./ -]*', cmd[1]) is not None)


def detached_bash_file(inp):
    """Select a more specific refusal only. Never authorize a script by name."""
    import shlex
    argv = inp.get('command', inp.get('cmd'))
    if isinstance(argv, str):
        if '\n' in argv or '\r' in argv:
            return False
        try:
            argv = shlex.split(argv)
        except ValueError:
            return False
    return (isinstance(argv, list) and argv[:5] == ['agentj', 'busy', 'run', '--detach', '--']
            and _bash_file(argv[5:]))


def check_detach(cmd):
    # A user manager executes outside a bwrap/sandbox-exec session. Never escape
    # that confinement merely because the manager socket happens to be visible.
    if os.environ.get('AGENTJ_FENCED') == '1' or os.environ.get('CODEX_SANDBOX_NETWORK_DISABLED') == '1':
        raise ValueError('detached manager cannot preserve this session sandbox; use foreground busy run')
    reject_bypass(cmd)
    # Native configuration can widen permissions independently of argv. Until
    # a trusted session-bound policy receipt is available, do not pretend that
    # copying argv proves the effective sandbox or approval policy.
    names = {Path(arg).name for arg in cmd if isinstance(arg, str)}
    if names & {'codex', 'claude', 'opencode', 'codex.js', 'claude.js', 'opencode.js'}:
        raise ValueError('native sandbox/approval cannot be verified for detached harness; use session-managed dispatch')
    if cmd and Path(cmd[0]).name in {'sh', 'bash', 'zsh', 'fish', 'env'}:
        if _bash_file(cmd):
            from .refusal_intent import DETACHED_BASH
            raise ValueError(' / '.join(DETACHED_BASH))
        raise ValueError('detached shell wrappers cannot prove the session permission boundary; use a direct command')


def manager_command(platform, label, argv, cwd, log):
    if not platform.startswith('linux'):
        raise ValueError('systemd is Linux only')
    return ['/usr/bin/systemd-run', '--user', '--quiet', '--collect', '--unit=' + label,
            '--property', 'Restart=no', '--property', 'Nice=10', '--property', 'CPUWeight=20',
            '--property', 'IOWeight=20', '--working-directory=' + cwd,
            '--property=StandardOutput=null', '--property=StandardError=null', '--', *argv]


def launchd_job(label, argv, cwd, log):
    return {'Label': label, 'ProgramArguments': argv, 'WorkingDirectory': cwd,
            'RunAtLoad': True, 'KeepAlive': False, 'Nice': 10,
            'ProcessType': 'Background', 'LowPriorityIO': True,
            'StandardOutPath': '/dev/null', 'StandardErrorPath': '/dev/null'}


def detach(root, a, cmd, key):
    """Start one supervisor, then wait for its actual busy registration or receipt."""
    from . import busy
    # Native work stays owned by the authenticated Host adapter, including its
    # existing approval broker. A user manager must never run a naked native CLI.
    if cmd and Path(cmd[0]).name in {'codex', 'claude', 'opencode'}:
        from . import fence, names
        from .state import State
        reject_bypass(cmd)
        write_probe(os.getcwd())
        request = {'key': key, 'argv': cmd, 'cwd': os.getcwd()}
        request.update({name: getattr(a, name, None) for name in ('who', 'label', 'report')})
        try:
            st = State(root)
            if sys.platform.startswith('linux') and fence.inside():
                answer = _fenced_call(st, 'busy_native', **request)
                if answer and answer.get('result') == 'refused' and answer.get('why') == 'shape':
                    raise NotAccepted('host_unreachable', UNREACHABLE)
                if answer is not None and answer.get('ok') is not False:
                    if not (answer.get('ok') is True and answer.get('state') == 'queued' and answer.get('key') == key):
                        raise OutcomeUnknown(key)
            else:
                answer = names.ctl_call(st, {'cmd': 'busy_native', **request}, timeout=10)
        except names.ServeBusy:
            raise OutcomeUnknown(key) from None
        if answer is None:
            raise NotAccepted('host_unreachable', UNREACHABLE)
        if not answer.get('ok'):
            raise NotAccepted(str(answer.get('category') or 'refused')[:40], str(answer.get('error') or 'refused by the Host')[:400])
        print(json.dumps(answer, ensure_ascii=False))
        return 0
    check_detach(cmd)
    write_probe(os.getcwd())
    argv = [sys.executable, '-m', 'agentj', 'busy', 'run', '--launch-token', key, '--managed']
    for name in ('who', 'label', 'kind', 'report', 'harness', 'model', 'workflow', 'role', 'parent', 'todo'):
        value = getattr(a, name, None)
        if value:
            argv += ['--' + name, value]
    for path in (getattr(a, 'watch', []) or [])[:16]:
        argv += ['--watch', path]
    if getattr(a, 'watch_git', False):
        argv += ['--watch-git']
    if getattr(a, 'ok_exit', None):
        argv += ['--ok-exit', ','.join(map(str, a.ok_exit))]
    argv += ['--', *cmd]
    # Managers do not inherit the caller environment. Pin only the busy state
    # root; never ask the manager to copy credentials or authentication config.
    argv = ['/usr/bin/env', 'AGENTJ_STATE_DIR=' + str(Path(root).absolute()), *argv]
    label = 'agentj-busy-' + key.split(':', 1)[1]
    log = str(busy.items_dir(root) / (busy._safe(key) + '.log'))
    manager = 'session-supervisor'
    # Absence of a user bus permits a process-session fallback. An attempted
    # manager launch never falls back, because its result may be ambiguous.
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if sys.platform.startswith('linux') and runtime and Path(runtime, 'bus').exists() and Path('/usr/bin/systemd-run').exists():
        manager = 'systemd'
        result = subprocess.run(manager_command(sys.platform, label, argv, os.getcwd(), log),
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        if result.returncode:
            raise RuntimeError('manager rejected launch; not replayed')
    elif sys.platform == 'darwin':
        from . import service
        from .state import _write_private
        directory = busy.items_dir(root)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (label + '.plist')
        _write_private(path, plistlib.dumps(launchd_job(label, argv, os.getcwd(), log)))
        result = service._launchctl('bootstrap', service._gui(), str(path), timeout=10)
        if result.returncode:
            raise RuntimeError('launchd outcome unknown or rejected; not replayed')
        manager = 'launchd'
    else:
        # No shell, no inherited terminal, no process-group dependency on caller.
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    ack = busy.items_dir(root) / ('.ack-' + busy._safe(key))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if ack.exists():
            result = json.loads(ack.read_text())
            ack.unlink(missing_ok=True)
            print(f'{result["key"]} manager={manager}; sandbox/approval=native unchanged; no permission bypass')
            return 0
        time.sleep(.05)
    raise RuntimeError('launch unconfirmed; inspect this key, do not replay: ' + key)


def codex_session_snapshot(root, tid, now=None, limit=256):
    """Only this native thread's fixed dated rollout directory, metadata only."""
    import datetime
    import re
    if not isinstance(tid, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,128}', tid):
        return ()
    root = Path(root) / 'sessions'
    now = datetime.datetime.now(datetime.timezone.utc) if now is None else now
    out = []
    for delta in (0, 1):
        directory = root / (now - datetime.timedelta(days=delta)).strftime('%Y/%m/%d')
        if any(p.is_symlink() for p in (directory, *directory.parents)):
            continue
        try:
            with os.scandir(directory) as entries:
                for i, entry in enumerate(entries):
                    if i >= limit:
                        break
                    if entry.is_symlink() or not entry.name.endswith('-' + tid + '.jsonl'):
                        continue
                    info = entry.stat(follow_symlinks=False)
                    out.append((entry.name, info.st_mtime_ns, info.st_size))
        except OSError:
            pass
    return tuple(sorted(out))


def cpu_snapshot(pid, start=None, root=Path("/proc")):
    """Only pinned process counters; never argv, environment or transcript text."""
    try:
        fields = (root / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        if start is not None and fields[19] != start:
            return None
        return fields[19], sum(int(fields[i]) for i in (11, 12, 13, 14))
    except (OSError, ValueError, IndexError):
        return None


def supervise(child, cwd, update, managed=False, watch=()):
    """Drain both streams concurrently. Forward foreground bytes unchanged."""
    from .privacy import redact
    pin = cpu_snapshot(child.pid)
    def snapshot():
        return (cpu_snapshot(child.pid, pin[0]) if pin else None,
                tuple(tree_snapshot(path) for path in watch))
    progress = Progress(time.monotonic(), snapshot())
    tails = ['', '']

    def pump(stream, target, index):
        pending = b''
        overflow = False
        try:
            while True:
                data = os.read(stream.fileno(), 4096)
                if not data:
                    break
                was_stalled = progress.stalled
                progress.output(time.monotonic())
                if was_stalled:
                    update({"status": "running", "stalled_at": None})
                if not managed:
                    try:
                        target.buffer.write(data)
                        target.buffer.flush()
                    except (AttributeError, OSError, ValueError):
                        # Python test capture has no binary stream.
                        with contextlib.suppress(OSError, ValueError):
                            target.write(data.decode('utf-8', 'replace'))
                            target.flush()
                for part in data.splitlines(keepends=True):
                    if not overflow:
                        pending += part
                    if len(pending) > 16384:
                        pending = b''
                        overflow = True
                    if part.endswith(b'\n'):
                        text = '[oversized output omitted]' if overflow else redact(pending.decode('utf-8', 'replace'), paths=True)
                        tails[index] = (tails[index] + text)[-2048:]
                        pending, overflow = b'', False
            if pending or overflow:
                text = '[oversized output omitted]' if overflow else redact(pending.decode('utf-8', 'replace'), paths=True)
                tails[index] = (tails[index] + text)[-2048:]
        finally:
            stream.close()

    threads = [threading.Thread(target=pump, args=(stream, target, i), daemon=True)
               for i, (stream, target) in enumerate(((child.stdout, sys.stdout), (child.stderr, sys.stderr)))]
    for thread in threads:
        thread.start()
    while child.poll() is None:
        was_stalled = progress.stalled
        if progress.observe(time.monotonic(), snapshot()):
            update({'status': 'stalled', 'stall_action': 'notify-owner', 'stalled_at': time.time()})
        elif was_stalled and not progress.stalled:
            update({'status': 'running', 'stalled_at': None})
        time.sleep(.25)
    for thread in threads:
        thread.join(timeout=1)
    return child.returncode, redact('\n'.join(tails), paths=True)[-2048:]


def reserve_capacity(path, available, now=None, *, first_slot=False):
    """Serialize admission until load catches up (capacity-bounded, 60s)."""
    import fcntl
    from .state import _write_private
    now = time.time() if now is None else now
    path = Path(path)
    fd = os.open(path.parent / '.admission.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if not path.exists():
            return False
        recent = 0
        with os.scandir(path.parent) as entries:
            for index, entry in enumerate(entries):
                if index >= 256:
                    # Never admit when the bounded scan cannot establish room.
                    return False
                if entry.name.startswith('.') or not entry.name.endswith('.json') or entry.is_symlink():
                    continue
                try:
                    if entry.stat(follow_symlinks=False).st_size > 4096:
                        continue
                    other = json.loads(Path(entry.path).read_text())
                    # A peer can start between the resource sample and this lock.
                    if first_slot and other.get('status') in ('running', 'stalled'):
                        return False
                    admitted = other.get('admitted_at')
                    if type(admitted) in (int, float) and 0 <= now - admitted < 60:
                        recent += 1
                except (OSError, ValueError, AttributeError):
                    continue
        if recent >= available:
            return False
        own = json.loads(path.read_text())
        own['admitted_at'] = now
        _write_private(path, json.dumps(own, ensure_ascii=False).encode())
        return True
    finally:
        os.close(fd)
