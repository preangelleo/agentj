"""One-shot service-manager jobs survive replacement of the main service tree.

Records/logs contain only version, lifecycle state and fixed error codes. No
credential is copied to job arguments, plists or logs.
"""
from __future__ import annotations
import asyncio
import contextlib
from contextvars import ContextVar
import json
import os
import plistlib
import subprocess
import time
import uuid
from . import restart_gate, service
from . import fence
from pathlib import Path

RECORD = 'service-recovery.json'
NOTICE = 'service-recovery-notice.json'


def receipt_path():
    # F14 callers cannot read/write host keys. This metadata-only handoff lives
    # beside the service definition, so it survives the caller's sandbox.
    if service.platform() == 'macos':
        return Path(service.plist_path(service.name())).with_suffix('.recovery.json')
    return Path(service.unit_dir()) / (service.name() + '.recovery.json')


def read(st):
    records = []
    for p in (st.root / RECORD, receipt_path()):
        try:
            rec = json.loads(p.read_text())
            if isinstance(rec, dict) and isinstance(rec.get('at'), (float, int)):
                records.append(rec)
        except (OSError, ValueError):
            pass
    return max(records, key=lambda r:r['at']) if records else None


# Only fixed diagnostics may enter the old upgrader's stderr (and hence its P277 report).
_GATES = ('not_idle', 'no_answer', 'serve_replaced', 'pty_child', 'work_scope', 'proc_unreadable',
          'recheck_busy', 'gate_error', 'commit_refused', *('not_bridged:' + code for code in (
    'window', 'phone', 'lane', 'not_legacy', 'status_busy', 'generic_busy', 'board_full', 'board_empty', 'impact')))
_WHERE = ('wait', 'final', 'commit')
_bridge_reason = ContextVar('bridge_reason', default=None)


def record(st, status, target, reason=None, *, external=False, verified_upgrade=False, gate=None, where=None):
    rec = {'status': status, 'target': target, 'at': time.time()}
    worker = os.environ.get('AGENTJ_JOB_LABEL', '')
    if not external and worker.startswith('net.agentj.recovery.') and service.JOB_RX.fullmatch(worker):
        rec['worker'] = worker
    if gate in _GATES:
        rec['gate'] = gate
    if where in _WHERE:
        rec['where'] = where
    if verified_upgrade:
        rec['source'] = 'upgrade_worker'
    if reason:
        rec['reason'] = reason
    data = json.dumps(rec).encode()
    if external:
        p = receipt_path(); p.parent.mkdir(parents=True, exist_ok=True)
        service._write(str(p), data, 0o600)
    try:
        st.write_private(st.root / RECORD, data)
        if status == 'failed':
            st.write_private(st.root / NOTICE, data)
    except PermissionError:
        if not external:
            raise
    if not external:
        receipt_path().unlink(missing_ok=True)
    return rec


def launch_job(st, argv, purpose='recovery', *, restart=False, extra_env=None, label=None):
    """Ask a manager to spawn; never fork the worker in the host's cgroup/job."""
    from . import olares_supervisor
    if olares_supervisor.enabled():
        if restart:
            raise service.ServiceError('olares_bad_job')
        return olares_supervisor.submit(st, argv, purpose, extra_env)
    label = label or 'net.agentj.' + purpose + '.' + uuid.uuid4().hex
    env, _ = service.service_env()
    env['AGENTJ_STATE_DIR'] = str(st.root)
    env.update(extra_env or {})
    env['HOME'] = os.path.expanduser('~')
    env['AGENTJ_JOB_LABEL'] = label
    service.user_runtime_dir()      # co-086342: a missing or another uid's XDG_RUNTIME_DIR → ours, before it is copied
    for key in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
        if os.environ.get(key):
            env[key] = os.environ[key]
    if os.environ.get('AGENTJ_SERVICE_NAME'):
        env['AGENTJ_SERVICE_NAME'] = service.name()
    if service.platform() == 'linux':
        why = []    # co-086342: each launcher's own reason, shown under the error line
        cmd = ['systemd-run', '--user', '--collect', '--quiet', '--unit=' + label]
        if restart:
            cmd += ['--property=Restart=on-failure', '--property=RestartSec=5']
        cmd += ['--setenv=' + k for k in env]
        try:
            r = subprocess.run(fence.sysargv(cmd) + argv, capture_output=True, timeout=15, env={**os.environ, **env})
        except OSError:
            r = None
        if r is None or r.returncode:
            why.append(_said('systemd-run', r))
            bus = ['busctl', '--user', '--', 'call', 'org.freedesktop.systemd1',
                   '/org/freedesktop/systemd1', 'org.freedesktop.systemd1.Manager',
                   'StartTransientUnit', 'ssa(sv)a(sa(sv))', label + '.service', 'replace', str(7 if restart else 5),
                   'Description', 's', 'Agent J service recovery',
                   'Type', 's', 'exec', 'CollectMode', 's', 'inactive-or-failed',
                   'Environment', 'as', str(len(env)), *[k + '=' + v for k, v in env.items()],
                   'ExecStart', 'a(sasb)', '1', argv[0], str(len(argv)), *argv, 'false', '0']
            if restart:
                bus[-1:-1] = ['Restart', 's', 'on-failure', 'RestartSec', 't', '5000000']
            try:
                r = subprocess.run(fence.sysargv(bus), capture_output=True, timeout=15)
            except OSError:
                r = None
            if r is None or r.returncode:
                why.append(_said('busctl', r))
                no = service.systemd_problem()
                raise service.ServiceError(no if no in service.NO_MANAGER else 'recovery_launch_failed', '; '.join(why))
    elif service.platform() == 'macos':
        path = Path(service.job_plist_path(label))
        path.parent.mkdir(parents=True, exist_ok=True)
        env['AGENTJ_JOB_PLIST'] = str(path)
        job = {'Label': label, 'ProgramArguments': argv, 'EnvironmentVariables': env,
               'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False} if restart else False,
               'StandardOutPath': str(st.root / 'service-recovery.log'),
               'StandardErrorPath': str(st.root / 'service-recovery.log')}
        st.write_private(path, plistlib.dumps(job))
        r = service._launchctl('bootstrap', service._gui(), str(path))
        if r.returncode:
            path.unlink(missing_ok=True)
            raise service.ServiceError('recovery_launch_failed')
    else:
        raise service.ServiceError('unsupported_os')


def _said(tool, r):
    err = getattr(r, 'stderr', None)
    err = err.decode(errors='replace') if isinstance(err, bytes) else err if isinstance(err, str) else ''
    line = err.strip().splitlines()[:1] or ['could not be started' if r is None else f'exit {r.returncode}']
    return f'{tool}: ' + ''.join(c if c.isprintable() else '?' for c in line[0][:200])   # printed on the owner's terminal


def cleanup_job(st):
    path = os.environ.get('AGENTJ_JOB_PLIST')
    label = os.environ.get('AGENTJ_JOB_LABEL', '')
    if service.platform() == 'macos' and path and service.JOB_RX.fullmatch(label):
        for p in (Path(service.job_plist_path(label)), Path(service.plist_path(label))):
            if str(p) == path:
                p.unlink(missing_ok=True)
                service._launchctl('bootout', service._gui() + '/' + label)


def legacy_auto(st, target):
    """The old manager sets this label on its updater. A stale job alone must never stall phone or drift."""
    from . import __version__, auto_update
    label = os.environ.get('AGENTJ_JOB_LABEL', '')
    if not label.startswith('net.agentj.autoupdate.') or not service.JOB_RX.fullmatch(label):
        return False
    job = auto_update.read(st, auto_update.JOB)
    source = restart_gate._plain_version(job.get('from'))
    return (source is not None and source < (0, 31, 13) and job.get('phase') == 'installed'
            and job.get('to') == target == __version__)


def legacy_install(st, argv, target):
    """0.31.3 captures stderr only for a nonzero hand-off, losing refusals in the ordinary async receipt."""
    label = 'net.agentj.recovery.' + uuid.uuid4().hex
    end = time.monotonic() + READY_LIMIT + 60
    try:
        _schedule(st, argv, target, label=label)
    except (OSError, subprocess.SubprocessError, service.ServiceError):
        return 'restart_refused code=launch_failed gate=unknown where=launch'
    while time.monotonic() < end:
        rec = read(st) or {}
        if rec.get('worker') == label and rec.get('target') == target:
            if rec.get('status') == 'ok':
                return None
            if rec.get('status') in ('failed', 'rolled_back'):
                code, gate, where = rec.get('reason'), rec.get('gate'), rec.get('where')
                if code not in ('maintenance_busy', 'recovery_version_mismatch', 'rolled_back', 'restart_failed'):
                    code = 'recovery_failed'
                return (f"restart_refused code={code} gate={gate if gate in _GATES else 'unknown'} "
                        f"where={where if where in _WHERE else 'worker'}")
        time.sleep(max(0, min(.25, end - time.monotonic())))
    return 'restart_refused code=receipt_timeout gate=unknown where=wait'


def schedule(st, argv, target, *, job=None):
    _schedule(st, argv, target, job=job)


def _schedule(st, argv, target, *, job=None, label=None):
    if job is not None:
        from .phone_update import outcome_path
        outcome_path(st, job)  # validate the opaque job ID before forwarding it
    try:
        record(st, 'pending', target, external=True)
    except OSError as e:
        e.step = 'write ' + receipt_path().name
        raise
    try:
        args = argv + ['service', 'install', '--recovery-worker', target] + (['--peer-upgrade-job', job] if job else [])
        launch_job(st, args, **({'label': label} if label else {}))
    except Exception as e:
        reason = e.reason if isinstance(e, service.ServiceError) and e.reason in service.NO_MANAGER else 'launch_failed'
        record(st, 'failed', target, reason, external=True)
        raise


HANDOFF = 'upgrade-handoff'     # #460: doctor's row when its upgrade repair scheduled the restart (update.resume_handoff)
HANDED = ('✓ 服务重启已由主机（隔离外）交给独立任务 / the host (outside the Agent fence) scheduled the service restart')


def via_host(st, target):
    """#460: inside the Agent fence (P591) the user's service manager is out of reach; the host outside the fence does this
    hand-off over elevate.sock. Upgrade op `service` (0.26.8a2+ host: it runs this same `--deferred` itself); an older host
    lacks it, so its `health` op runs this version's doctor outside the fence, whose upgrade repair schedules the restart from
    the host's own pending record. Fixed ops only, no argv crosses. → exit code."""
    import sys
    from . import update
    r = update._host(st, 'service', 180, to=target)
    if r is not None:
        if r.get('tail'):
            print(r['tail'], file=sys.stderr)
        rc = r['rc'] if isinstance(r.get('rc'), int) else 1
        if rc == 0:
            print(HANDED)
        return rc
    h = update._host(st, 'health', update.HEALTH_TIMEOUT + 30) if update._host(st, 'ping', 10) else None
    if any(isinstance(x, dict) and x.get('id') == HANDOFF and x.get('status') == 'ok' for x in (h or {}).get('checks') or []):
        print(HANDED)
        return 0
    print('✗ 在 Agent 的隔离环境里够不到 systemd，主机（隔离外）也没能安排服务重启（command=elevate.sock upgrade phase=service at=' + time.strftime('%Y-%m-%dT%H:%M:%S%z') + '）；'
          '请从已配对手机发 /update，由主机来升级 / inside the Agent fence systemd is out of reach and the host outside the fence '
          'could not schedule the restart either; send /update from the paired phone so the host upgrades', file=sys.stderr)
    return 1


READY_LIMIT = 600     # Maximum wait for ordinary package maintenance. A timeout leaves the host running.
READY_POLL = 2.0


def wait_ready(st, *, limit=READY_LIMIT, poll=READY_POLL, ctl=None, sleep=time.sleep, purpose=None, job=None, manager_status=None):
    """P142 (A12): before restarting, wait until the running serve has no sudo/secret card, no open approval or question,
    no turn in flight (owned or shared) and no task — `upgrade_ready` over the control socket; an older serve without it
    answers from `status`. Returns idle | not_running | timeout. purpose="upgrade" (0.26.10 #484): serve does not wait on
    the turn that launched the upgrade nor on a stuck turn, and tells the phone it restarts when the task ends."""
    from .names import ServeBusy, ctl_call
    ctl = ctl or ctl_call
    request = {'cmd': 'upgrade_ready', **({'purpose': purpose} if purpose else {}), **({'job': job} if job else {})}
    end = time.monotonic() + limit
    while True:
        try:
            if purpose == restart_gate.PURPOSE:
                _bridge_reason.set(None)  # Only this sample may explain the refusal, even after a previous bridge miss.
                agreed = restart_gate.readiness(lambda message: ctl(st, message, 10))
                bridge = _night_bridge(st) if agreed is False else None
                if bridge is not None:
                    agreed = bridge.sample(lambda message: ctl(st, message, 10)) and _night_bridge(st) is bridge
                if agreed is None and manager_status is not None:
                    # Socket absence while the manager still has a process is unknown, including startup.
                    if manager_status().get('active') not in ('inactive', 'failed', 'not_loaded'):
                        agreed = False
                r = None if agreed is None else {'ok': True, 'ready': agreed}
            else:
                r = ctl(st, request, 10)
            if r is not None and r.get('ok') is not True and purpose not in (service.CLAUDE_RESTART, restart_gate.PURPOSE):
                s = ctl(st, {'cmd': 'status'}, 10)
                r = None if s is None else {'ok': True, 'ready': s.get('ok') is True and s.get('agent_status') in ('idle', None)
                                                              and not s.get('asks') and not s.get('task_running')}
        except ServeBusy:
            if job is not None:
                return 'handoff_unknown'  # the live host can disappear before it returns the receipt
            r = {'ok': True, 'ready': False}
        if r is None:
            return 'not_running'
        if (r.get('ok') is True and r.get('ready') is True
                and (purpose != service.CLAUDE_RESTART or r.get('purpose') == purpose)):
            return 'idle'
        if time.monotonic() >= end:
            return 'timeout'
        sleep(poll)


class _Bridge:
    """vr-ticket-g44 (option A): restart_gate.board_only_busy must hold for LEGACY_RECHECK s in a row; host.log says why."""

    def __init__(self, st):
        self.st, self.since, self.last, self.noted = st, None, None, False

    def sample(self, call):
        why = []
        try:
            proof = restart_gate.board_only_busy(call, why)
        except Exception:
            self.since = None       # an unanswered sample breaks the run (security review F2)
            raise
        if proof is None:
            self.since = None
            _not_bridged(self.st, why[0])
            return False
        now = time.monotonic()
        if self.since is None or now - self.last > BRIDGE_GAP:
            self.since = now        # unobserved for too long: hold again
        self.last = now
        if now - self.since < restart_gate.LEGACY_RECHECK:
            return False
        if not self.noted:
            self.noted = True
            with contextlib.suppress(OSError):
                self.st.log('upgrade_gate', status='bridged', reason='board_only', serve=proof[1], count=proof[0],
                            held=str(restart_gate.LEGACY_RECHECK))
        return True


_BRIDGES = {}
BRIDGE_GAP = 60     # s between two positive proofs (the wait's polls; the install steps before the final check)
NIGHT_HOURS = range(3, 7)     # the unattended attempt starts 03:00–05:00 local; its waits may run past 05:00


def _not_bridged(st, code):
    """st_OASFAk: the first time per worker that a closed check refuses the bridge, host.log names it (no content)."""
    _bridge_reason.set('not_bridged:' + code)
    if (str(st.root), code) not in _NOTED:
        _NOTED.add((str(st.root), code))
        with contextlib.suppress(OSError):
            st.log('upgrade_gate', status='not_bridged', reason=code)


_NOTED = set()


def _night_bridge(st, now=None):
    """Only the unattended upgrade to this very version (job when=night, phase installed, local 03:00–07:00; idle: 22–08)."""
    from . import __version__, auto_update
    job, at, t = auto_update.read(st, auto_update.JOB), auto_update.read(st).get('phone_at'), time.localtime(now)
    if job.get('phase') != 'installed' or job.get('to') != __version__:
        return None
    when = job.get('when')
    window = t.tm_hour in NIGHT_HOURS if when == 'night' else when == 'idle' and bool(t.tm_zone) and not 8 <= t.tm_hour < 22
    quiet = when == 'night' or (type(at) in (int, float) and 1.6e9 < at < 1e11 and time.time() - at >= auto_update.IDLE)
    if not (window and quiet):
        _not_bridged(st, 'phone' if window else 'window' if when in ('night', 'idle') else 'lane')
        return None
    return _BRIDGES.setdefault(str(st.root), _Bridge(st))


def _legacy_cutover(st):
    from .names import ServeBusy, ctl_call

    try:
        return restart_gate.legacy_source(lambda req: ctl_call(st, req, 6))
    except ServeBusy:
        return False


def _observed_ctl():   # co-aa0545: remembers the last answer: not_idle | no_answer
    from .names import ServeBusy, ctl_call
    last = ['not_idle']

    def ctl(st, req, timeout):
        try:
            answer = ctl_call(st, req, timeout)
        except ServeBusy:
            last[0] = 'no_answer'
            raise
        last[0] = 'no_answer' if answer is None else 'not_idle'
        return answer
    return ctl, last


def _refused(st, why, where):
    with contextlib.suppress(OSError):
        st.log('upgrade_gate', status='refused', reason=why, where=where)
    error = service.ServiceError('maintenance_busy')
    error.gate, error.where = (_bridge_reason.get() if where != 'commit' else None) or why, where
    return error


def require_maintenance(st, *, limit=READY_LIMIT, manager_status=None, allow_legacy_cutover=False, until=None):
    if allow_legacy_cutover and _legacy_cutover(st):
        return 'legacy_cutover'  # restart_systemd owns the bounded wait
    if until is not None:     # co-aa0545: the worker's one READY_LIMIT, not a second full wait
        limit = max(0, min(limit, until - time.monotonic()))
    ctl, last = _observed_ctl()
    result = wait_ready(st, limit=limit, purpose=restart_gate.PURPOSE,
                        manager_status=manager_status or service.status, ctl=ctl)
    if result not in ('idle', 'not_running'):
        raise _refused(st, last[0], 'wait')
    return result


def confirm_maintenance(st, *, manager_status=None):
    """co-aa0545: the last idle check before unloading the serve. One busy / unanswered sample is no refusal: recheck for
    LEGACY_RECHECK s (as co-086342). READY_LIMIT + LEGACY_RECHECK + start stays inside the old updater's 90 s + READY_LIMIT."""
    end = time.monotonic() + restart_gate.LEGACY_RECHECK
    ctl, last = _observed_ctl()
    while True:
        result = wait_ready(st, limit=0, purpose=restart_gate.PURPOSE,
                            manager_status=manager_status or service.status, ctl=ctl)
        if result in ('idle', 'not_running'):
            return result
        if time.monotonic() + restart_gate.LEGACY_POLL > end:
            raise _refused(st, last[0], 'final')
        time.sleep(restart_gate.LEGACY_POLL)


def _gate_ready(host):
    """R-0102: the restart gate's verdict, noting the busy kind in host.log; an older in-process auto_update (mixed
    install) has no `note`."""
    from . import auto_update
    try:
        return auto_update.maintenance_ready(host, note=True)
    except TypeError:
        return auto_update.maintenance_ready(host)


def issue_systemd_maintenance(host, pid, uid):
    """Called on the host loop. Admit no phone work between the idle decision and stop."""
    from . import ctl_auth

    unit = service.name() + ".service"
    try:
        group = Path("/proc/self/cgroup").read_text().strip()
    except OSError:
        return False
    if (uid != os.getuid() or not group.endswith("/" + unit)
            or ctl_auth.refusal(pid, os.getpid(), host._agent_pids()) is not None
            or not _gate_ready(host)):
        return False
    try:
        result = service._systemctl("--no-block", "restart", unit, timeout=5)
    except (service.ServiceError, OSError, subprocess.SubprocessError):
        return None
    # RestartUnit can kill the systemctl child in the same cgroup before it exits.
    if result.returncode <= 0:
        host._systemd_maintenance_handoff = True
        host.stopping.set()
    return True if result.returncode == 0 else None


def restart_systemd(st, unit, *, allow_legacy_cutover=True):
    from .names import ServeBusy, ctl_call

    def current_pid(timeout=5):
        return service._systemctl("show", unit, "-p", "MainPID", "--value", timeout=timeout).stdout.strip()

    previous = current_pid()
    if previous.isdecimal() and int(previous) > 0:
        def sample(req, *, time_left=None):
            try:
                if time_left is None:
                    return ctl_call(st, req, 6)
                return ctl_call(st, req, restart_gate.LEGACY_CONTROL_TIMEOUT, time_left=time_left)
            except ServeBusy:
                return None

        until = time.monotonic() + restart_gate.LEGACY_RECHECK   # co-086342: one budget for both waits below
        try:
            accepted = restart_gate.commit(lambda req: ctl_call(st, req, 6))
        except (ServeBusy, TimeoutError):  # A stop between issuing the manager request and its receipt cannot be retried blindly.
            accepted = restart_gate.unanswered_commit(sample, until=until)   # co-086342: … unless it has no commit protocol
            if accepted is None and current_pid() != previous:
                return      # the manager already replaced that serve (a rollback's crashed new serve): nothing to restart
        if accepted is not None:
            if not accepted:
                raise _refused(st, 'commit_refused', 'commit')
            if not restart_gate.wait_restarted(current_pid, previous):
                raise service.ServiceError("maintenance_restart_unconfirmed")
            return
        def query(*args):
            try:
                result = service._systemctl(*args, timeout=5)
            except service.ServiceError as exc:
                raise OSError("legacy manager query failed") from exc
            result.check_returncode()
            return result.stdout

        why = []
        try:
            ready = restart_gate.prepare_legacy_restart(
                sample, query, unit, previous, state=st.root,
                read_pid=lambda: current_pid(restart_gate.LEGACY_MANAGER_TIMEOUT),
                allow_cutover=allow_legacy_cutover,
                poll_call=sample, why=why, until=until)
        except (OSError, ServeBusy, service.ServiceError, subprocess.SubprocessError):
            ready = False
            why.append('gate_error')
        if not ready:
            raise _refused(st, why[-1] if why else 'not_idle', 'commit')
    else:
        confirm_maintenance(st)       # co-aa0545
    service._systemctl("restart", unit, check=True)


async def launchd_claude_readiness(host, job, pid, uid):
    def authorized():
        if not service.launchd_claude_worker_registered(job, pid) or not service.launchd_claude_service_process():
            return False
        rec = service.launchd_claude_pending(host.st.root)
        return bool(rec and rec.get('job') == job)

    if job is not None and (uid != os.getuid() or not await asyncio.to_thread(authorized)):
        return False
    current = getattr(host, '_claude_launchd_handoff', None)
    if job is not None and current and current[0] == job:
        return await asyncio.shield(current[1])  # the worker lost its receipt
    # No await after this final verdict before issuing the manager command. In-flight admissions count too.
    if host.stopped() or not _gate_ready(host):
        return False
    if job is None:
        return True
    try:
        child = service.issue_launchd_claude_bootout()
    except OSError:
        return False

    async def finish():
        if await asyncio.to_thread(child.wait) == 0:
            return True  # let launchd signal normal shutdown and take down the job definition
        host._claude_launchd_handoff = None
        return False

    done = host._bg(finish(), 'claude_launchd_bootout')
    host._claude_launchd_handoff = (job, done)
    return await asyncio.shield(done)


def launchd_reload_claude_worker(st):
    """Reload only the verified host plist through launchd, after any active work finishes."""
    label = os.environ.get('AGENTJ_JOB_LABEL', '')
    if not service.launchd_claude_worker_registered(label, os.getpid()):
        return 1
    status = 'failed'
    purpose = service.CLAUDE_RESTART
    try:
        time.sleep(1)  # let the paired request's acknowledgement leave the service before it is unloaded
        while True:
            rec = service.launchd_claude_pending(st.root)
            if not rec or rec.get('job') != label:
                return 1
            waited = wait_ready(st, purpose=purpose)
            if waited == 'timeout':
                continue
            if (waited == 'idle' and service.launchd_claude_pending(st.root) == rec
                    and service.reload_launchd_claude(snapshot=rec['plist'], handoff=lambda: wait_ready(
                        st, purpose=purpose, job=label, limit=0))):
                with st.file_lock(purpose):
                    if service.launchd_claude_pending(st.root) == rec:
                        service._claude_restart_path(st.root).unlink(missing_ok=True)
                status = 'reloaded'
                return 0
            time.sleep(READY_POLL)
    except (OSError, subprocess.SubprocessError, service.ServiceError):
        return 1
    finally:
        with contextlib.suppress(OSError):
            st.log('claude_launchd_restart', status=status)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            cleanup_job(st)


STABLE_S = 12.0   # ticket U33rz: launchd shows `running` for the half second a crash-looping serve lives (ThrottleInterval 5)


def process_version(st) -> str | None:
    """Read the version from the live serve, not from the newly installed disk package."""
    try:
        from .names import ctl_call
        r = ctl_call(st, {"cmd": "status"}, 10)
    except Exception:
        return None
    v = r.get("version") if isinstance(r, dict) else None
    return v if isinstance(v, str) else None


def stays_up(status, timeout: float, stable: float | None = None) -> None:
    """The new service is active AND stays active for `stable` s in a row (≤ a quarter of the timeout), else
    ServiceError('recovery_inactive') — so a crash loop after an upgrade rolls back instead of being recorded as ok."""
    from . import service
    stable = min(STABLE_S, timeout / 4) if stable is None else stable
    end = time.monotonic() + timeout
    since = None
    while True:
        now = time.monotonic()
        if status().get('active') == 'active':
            since = now if since is None else since
            if now - since >= stable:
                return
        else:
            since = None
        if now >= end + (stable if since is not None else 0):
            raise service.ServiceError('recovery_inactive')
        time.sleep(.25)


def run(st, target, *, timeout=45, install=None, status=None, ready=None, runner=None, job=None):
    from . import __version__
    from . import phone_update
    if job is not None:
        phone_update.outcome_path(st, job)
    recovered = False
    record(st, 'running', target)
    pending = None
    until = time.monotonic() + READY_LIMIT    # co-aa0545: one idle-wait budget per job
    try:
        from . import update, auto_update, upgrade_diag
        if __version__ != target:
            raise service.ServiceError('recovery_version_mismatch')
        auto_job = auto_update.read(st, auto_update.JOB)
        auto_active = auto_job.get('phase') in ('installing', 'installed', 'rollback') or (
            # vr-upgrade-svc-restart-1210: the restart a busy rollback left to this worker is not an upgrade to announce
            auto_job.get('phase') == 'done' and auto_job.get('failure') and auto_job.get('from') == target)
        pending = None if auto_active else update.read_pending(st, target)
        record(st, 'waiting', target)
        ctl, last = _observed_ctl()
        if ready:
            waited = ready(st)
        elif service.platform() == 'linux' and _legacy_cutover(st):
            waited = 'legacy_cutover'
        else:
            waited = wait_ready(st, purpose=restart_gate.PURPOSE, manager_status=service.status, ctl=ctl)
        st.log('upgrade_wait', status=waited)
        if waited not in ('idle', 'not_running', 'legacy_cutover'):
            raise _refused(st, last[0], 'wait')
        if waited != 'legacy_cutover':
            record(st, 'running', target)
        wrote_marker = not (st.root / update.UPGRADED).exists() and not (st.root / 'phone-update-result.json').exists() and not auto_active
        if wrote_marker:
            # A repair, sibling or package-drift restart has no apply record. The old
            # running service is still available here; the installed CLI is already the target.
            previous = pending.get('from') if pending else process_version(st)
            update.write_marker(st, previous if isinstance(previous, str) and update.parse(previous) else None, target)
        try:
            if install:
                install(st)
            else:
                service.install(st, ready_until=until)
            stays_up(status or service.status, timeout)
            live = process_version(st)
            # Older test/host control endpoints have no version field; the current endpoint does,
            # and an explicit mismatch is always a hard failure.
            if live != target and (job or live is not None):
                raise service.ServiceError("recovery_version_mismatch", "live process did not report target version")
        except Exception as error:
            if isinstance(error, service.ServiceError) and error.reason == 'maintenance_busy':
                if wrote_marker:
                    (st.root / update.UPGRADED).unlink(missing_ok=True)
                raise
            if pending and pending.get('old') and isinstance(pending.get('install'), dict):
                ok = update.roll_back(st, pending['install'], pending['old'], pending['from'], runner or subprocess.run)
                st.log('upgrade_rollback', status='ok' if ok else 'failed', reason='recovery_inactive')
                if ok:
                    if install:
                        install(st)
                    else:
                        service.install(st, allow_legacy_cutover=False)
                    stays_up(status or service.status, timeout)
                    record(st, 'rolled_back', target, 'rolled_back')
                    if not os.environ.get(SIBLING_ENV):
                        reason = error.reason if isinstance(error, service.ServiceError) else type(error).__name__
                        upgrade_diag.remember_recovery(st, pending, target, 'rolled_back', reason)
                    return 1
            raise
        verified = live == target and not os.environ.get(SIBLING_ENV)
        # A delayed worker must not consume another hand-off made while it waited.
        if pending:
            with st.file_lock('upgrade-pending'):
                if update.read_pending(st, target) == pending:
                    if verified:
                        upgrade_diag.remember_recovery(st, pending, target, 'ok', 'upgraded')
                    (st.root / update.PENDING).unlink(missing_ok=True)
        record(st, 'ok', target, verified_upgrade=verified)
        if verified and pending:
            auto_update.prune_upgrade_downloads(st, target, pending.get('from'))
        (st.root / NOTICE).unlink(missing_ok=True)
        restart_siblings(st, target)
        recovered = True
        return 0
    except Exception as e:
        reason = e.reason if isinstance(e, service.ServiceError) else type(e).__name__
        if reason != 'maintenance_busy' and not os.environ.get(SIBLING_ENV):
            with contextlib.suppress(Exception):
                phone = auto_update.read(st, phone_update.RESULT)     # installed, not yet taken by a new service
                if pending or phone.get('reason') == 'upgraded' and phone.get('to') == target:
                    upgrade_diag.remember_recovery(st, pending or upgrade_diag.read(st), target, 'failed', reason)
        record(st, 'failed', target, reason,
               gate=getattr(e, 'gate', None), where=getattr(e, 'where', None))
        return 1
    finally:
        if job:
            phone_update.record_outcome(st, job, target, 'restarted' if recovered else 'failed')
        cleanup_job(st)


SIBLING_ENV = 'AGENTJ_RECOVERY_SIBLING'


def restart_siblings(st, target, *, launch=None, active=None):
    """P180: every instance runs the same installed program, so after one instance's service is back on `target` the other
    instances' running services restart on it too — each through its own recovery job (it waits for its own idle serve).
    A job started for a sibling does not fan out again. → the instance numbers a job was launched for."""
    from . import instance
    if os.environ.get(SIBLING_ENV):
        return []
    me, out = instance.current(), []
    for n in instance.numbers():
        if n == me:
            continue
        try:
            env = dict(os.environ)
            instance.apply(n, env)
            if not (active or _sibling_active)(n, env):
                continue
            from .state import State
            (launch or launch_job)(State(instance.state_root(n)),
                                   service.agentj_argv() + ['--instance', str(n), 'service', 'install', '--recovery-worker', target],
                                   extra_env={SIBLING_ENV: '1'})
            out.append(n)
        except Exception:  # noqa: BLE001 — one sibling's failure never fails this instance's upgrade
            st.log('sibling_restart', status='failed', id=str(n))
    if out:
        st.log('sibling_restart', status='launched', count=len(out))
    return out


def _sibling_active(n, env):
    old = dict(os.environ)
    try:
        os.environ.clear(); os.environ.update(env)
        s = service.status()
    finally:
        os.environ.clear(); os.environ.update(old)
    return s.get('installed') and s.get('active') == 'active'


def failure(st):
    rec = read(st)
    if rec and (rec.get('status') in ('failed', 'rolled_back') or
                rec.get('status') in ('pending', 'running') and time.time() - rec.get('at', 0) > 90):
        return rec
    return None


def acknowledge_after_start(st, active: bool):
    """0.30.25: a serve that is up under the service manager ends a *completed* failure (gave up, or a pending/running
    record older than 90 s) the way `agentj service start` does. `service restart` (rescue watchdog, phone repair, a
    plain systemctl restart) never did, so a healed host kept the old failure and the next upgrade's health step failed
    on `upgrade-restart` (Olares 11-16). A rollback stays visible (a warning, never a blocker); a recovery in flight
    (< 90 s) is not a failure and is left alone. → the acknowledged record, or None."""
    rec = failure(st)
    if not rec or not active or rec.get('status') == 'rolled_back' or rec.get('reason') == 'rolled_back':
        return None
    from . import __version__
    record(st, 'ok', __version__)
    (st.root / NOTICE).unlink(missing_ok=True)
    return rec


def failure_text(rec, *, mobile=False):
    if rec and rec.get('reason') == 'maintenance_busy':
        return service.MESSAGES['maintenance_busy']
    if mobile:
        if rec and rec.get('reason') == 'rolled_back':
            return ('新版本服务未启动，已自动回滚，原版本照常可用。可用「修复连接」检查状态。 / '
                    'The new service did not start; the previous version was restored. Use Repair connection to check its status.')
        return ('后台服务启动未完成。使用「修复连接」，或前往设置中的「紧急修复」。Agent J 主机离线时，请先唤醒它。 / '
                'Background service did not finish starting. Use Repair connection or Settings → Emergency repair. If the host is offline, wake that computer first.')
    if rec and rec.get('reason') in service.NO_MANAGER:
        return service.MESSAGES[rec['reason']]
    if rec and rec.get('reason') == 'rolled_back':
        return ('新版本的服务没能启动，已自动回滚到原来的版本，一切照旧。运行 `agentj doctor` 可查看详情。 / '
                'The new version\'s service did not start, so Agent J rolled back to the previous version; everything works as '
                'before. Run `agentj doctor` for details.')
    return ('升级后的服务启动未完成。运行 `agentj service start`，再运行 `agentj doctor`。 / '
            'The upgraded service did not finish starting. Run `agentj service start`, then `agentj doctor`.')


def _no_service(svc) -> bool:
    """vr-0316-notinstalled: the manager answered (outside the Agent fence) that neither the unit / LaunchAgent nor a
    legacy one is installed. A restart record (no_systemd from `--deferred`, or left by `service uninstall`) then says
    nothing about this host, and no-service hosts can never clear it: it must not fail every later upgrade."""
    if not isinstance(svc, dict) or svc.get('installed') is not False or svc.get('active') == 'bad_name' or \
            svc.get('kind') not in ('systemd', 'launchd', 'none') or fence.inside():
        return False
    try:
        return service.legacy_status().get('installed') is False
    except Exception:  # noqa: BLE001 — cannot tell: keep the failure
        return False


def health(st, svc):
    """Read-only doctor view; legacy failed/rolled_back receipts remain recognizable."""
    rec = failure(st)
    if not rec:
        return None
    if _no_service(svc):
        return ('warn', '有一条旧的服务重启失败记录，但这台主机没有安装后台服务，升级不需要重启服务，不影响升级。 / '
                'An old service-restart failure is on record, but no background service is installed on this host, so '
                'upgrades need no service restart and are not affected.')
    recovered = (rec.get('status') == 'rolled_back' or rec.get('reason') == 'rolled_back')
    if recovered and svc.get('active') == 'active':
        return ('warn', '已自动退回旧版、服务正常。 / Agent J automatically rolled back to the previous version; '
                'the service is running normally.')
    return ('fail', failure_text(rec) if not recovered else
            '已退回旧版，但服务尚未恢复正常。 / Rolled back, but the service is not running normally.')
