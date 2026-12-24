"""Opt-out nightly upgrades. Private journal and verified wheels survive restart.

No credentials, terminal input, native-session clearing, or arbitrary checkout edits.
The manager owns a restartable worker independently of the serve cgroup.
"""
from __future__ import annotations
import contextlib
import errno
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from . import __version__, activity, controls, minisign, preferences, update, release_notes
from .state_present import _present

RECORD = 'auto-update.json'
JOB = 'auto-update-job.json'
IDLE = 1800
DISPATCH_BACKOFF = (300, 1800, 7200)
DISPATCH_GRACE = 120
SCHEDULE_ENV = "AGENTJ_AUTO_UPDATE_REQUEST"
MAX_WHEEL = 32 * 1024 * 1024
ORIGIN = 'https://agentj.app/dl/'
SELF_CHECK_TRIES = 3
SELF_CHECK_WAIT = 10
TRANSIENT_CHECKS = frozenset(('serve', 'service'))
# 0334: a network-class dependency install failure is retried with the same command and verified wheel, at most
# INSTALL_RETRIES times, all inside INSTALL_BUDGET s; a retry needs INSTALL_MIN_ATTEMPT s left and gets the remainder.
INSTALL_TIMEOUT = 900
INSTALL_RETRIES = 3
INSTALL_BACKOFF = (5, 15, 45)
INSTALL_BUDGET = INSTALL_TIMEOUT
INSTALL_MIN_ATTEMPT = 60
RETRYABLE_INSTALL = frozenset(('dependency_download_failed',))
ROLLBACK_RESERVE = 300
RETRY_FLOOR = 30


class DeferredInstall(Exception):
    """An unattended install lost permission or readiness before starting."""


class RetryExpired(Exception):
    """0334 r3: the retry deadline passed during the backoff or the re-hash — the previous failure stands."""


def retry_limit(started, lease_end=None):
    limit = started + INSTALL_BUDGET - ROLLBACK_RESERVE
    return limit if lease_end is None else min(limit, lease_end - INSTALL_TIMEOUT)
_UNSET_HARNESS = object()


def read(st, name=RECORD):
    try:
        r = json.loads((st.root / name).read_text())
        return r if isinstance(r, dict) else {}
    except (OSError, ValueError):
        return {}


def write(st, rec, name=RECORD):
    st.write_private(st.root / name, json.dumps(rec, ensure_ascii=False).encode())


def _mark_upgraded(rec, res, source):
    """R-0088: a read-back upgrade (result ok, `to` newer than `from`) → decision=upgraded + version + source, under the
    caller's config lock. Failed / rolled-back / downgrading / unknown-from results change nothing. → bool"""
    if not isinstance(res, dict) or res.get('result', 'ok') != 'ok' or update.compare(res.get('to'), res.get('from')) != 1:
        return False
    rec.update(decision='upgraded', version=res['to'], source=source, upgraded_from=res['from'], upgraded_at=int(time.time()))
    return True


def upgraded(st, res, source):
    """R-0088: any route's upgrade, once its new version is read back (auto worker, new serve's phone / terminal
    receipt). Never raises: the receipt goes out regardless."""
    try:
        with st.config_lock():
            rec = read(st)
            if _mark_upgraded(rec, res, source):
                write(st, rec)
                return True
    except (OSError, ValueError, TypeError):
        pass
    return False


def enabled(st):
    if update.market_managed():
        return False
    try:
        return preferences.get(preferences.effective(st), 'updates.auto_install', True) is True
    except (OSError, ValueError):
        return False


def command(args):
    import argparse
    p = argparse.ArgumentParser(prog='agentj config auto-update')
    p.add_argument('switch', choices=('on', 'off', 'status'))
    a = p.parse_args(args)
    if a.switch != 'status':
        rc = preferences.command(['set', 'updates.auto_install', 'true' if a.switch == 'on' else 'false'])
        if rc:
            return rc
    from .state import State
    st = State()
    print(json.dumps({'enabled': enabled(st), 'last': read(st).get('result'),
                      'window': '03:00–05:00 local time'}, ensure_ascii=False))
    return 0


def touch(st, now=None):
    """Only authenticated phone activity calls this; independent of log/history switches."""
    with st.config_lock():
        rec = read(st)
        rec['phone_at'] = time.time() if now is None else now
        write(st, rec)


def busy(host):
    a = host.agent
    return bool((a and (a.status != 'idle' or (getattr(a, 'q', None) and not a.q.empty()))) or _others_busy(host))


def maintenance_ready(host, note=False):
    """Planned restarts wait for the foreground and all tracked work the restart would end. R-0102: board work proven to
    outlive it (restart_work) no longer blocks. note=True (the restart gate's own polls): host.log names the busy kind
    once per change (closed words, no Agent-written text)."""
    kind, n = _maintenance_busy(host)
    if note:
        _note_busy(host, kind, n)
    return kind is None


def _maintenance_busy(host):
    from . import restart_work
    auth_rescue = getattr(host, "auth_rescue", None)
    a = host.agent
    if host.stopping.is_set():
        return "stopping", None
    if busy(host):
        return _busy_kind(host), None
    for kind, on in (("task", host.scheduler.waiting), ("turn", host.turn_lock.locked()),
                     ("phone_say", getattr(host, "_phone_say_admissions", 0)),
                     ("relay_full", getattr(host, "_relay_full", {}).get("active")),
                     ("secret", getattr(host, "_secret_run", {}).get("procs")),
                     ("terminal", host.term_desk.term or host.term_desk.opening),
                     ("auth_rescue", auth_rescue and auth_rescue._busy())):
        if on:
            return kind, None
    n = restart_work.interrupted(getattr(host, "busy", None))
    if n:
        return "background", n
    native_background_active = getattr(a, "_background_active", None)
    if callable(native_background_active) and native_background_active():
        return "native_background", None
    if callable(getattr(a, "_registry_idle", None)) and (
            a.attach_lock.locked() or a._reconnect_busy() or not a._registry_idle()):
        return "session", None
    return None, None


def _busy_kind(host):
    """Label only — busy() decided. A host shape this cannot read is plain 'busy'."""
    try:
        a = host.agent
        if a and (a.status != "idle" or (getattr(a, "q", None) and not a.q.empty())):
            return "turn"
        if host._open_question() or any(not x.fut.done() for x in host.asks.values()) or host.elevate.cards:
            return "card"
        return ("task" if host.scheduler.current_id else "bots" if getattr(getattr(host, "bots", None), "phone_tasks", None)
                else "friend")
    except Exception:  # noqa: BLE001
        return "busy"


def _note_busy(host, kind, n):
    if getattr(host, "_gate_noted", None) == (kind, n):
        return
    host._gate_noted = (kind, n)
    st = getattr(host, "st", None)
    if kind is not None and st is not None:
        with contextlib.suppress(OSError):
            st.log("upgrade_gate", status="busy", kind=kind, **({"count": n} if n else {}))


def install_ready(host):
    """vr-upgrade-svc-restart-1210: an unattended install starts only when the restart gate would let it finish; otherwise
    the package is replaced, the restart is refused (maintenance_busy) and the attempt rolls back."""
    return (not busy(host) and not impact(host) and not getattr(host, "_phone_say_admissions", 0)
            and maintenance_ready(host))


def _others_busy(host):
    """Everything busy() waits for except the main Agent's turn and queue."""
    ps = getattr(host.peers, 'sessions', None)
    return bool(host._open_question() or any(not a.fut.done() for a in host.asks.values())
                or host.scheduler.current_id or host.elevate.cards
                or getattr(getattr(host, 'bots', None), 'phone_tasks', None)
                or (ps and (ps.active or ps._procs))
                or (host.peers and (getattr(host.peers, 'jobs', None) or getattr(host.peers, 'asks', None))))


RESTART_WAIT_TEXT = ('已安装，等当前任务结束后重启（最多 10 分钟）。',
                     'Installed. Agent J restarts when the current task ends (at most 10 minutes).')


def restart_ready(host):
    """#484: the upgrade recovery worker's idle check → (ready, why). Never waits on the turn that launched this upgrade
    (serve.upgrade_turn) nor on a turn the watchdog judges stuck; still waits for cards, tasks, friends and every owner
    message not yet delivered: behind a stuck turn → 'stuck_queued' (serve runs `deliver_before_restart`, so a restart
    never drops it)."""
    # A phone say may still be fsyncing its receipt before it appears in the harness queue.
    if getattr(host, "_phone_say_admissions", 0):
        return False, "busy"
    if not busy(host):
        return True, None
    if _others_busy(host):
        return False, 'busy'
    a = host.agent
    cur = getattr(a, 'cur_send', None) if a is not None else None
    waiting = bool(a is not None and getattr(a, 'q', None) is not None and not a.q.empty()) or \
        (cur is not None and getattr(cur, 'state', None) == 'pending')
    heal = getattr(host, 'turn_heal', None)
    with contextlib.suppress(Exception):
        if heal is not None and heal.view().get('stuck'):
            return (False, 'stuck_queued') if waiting else (True, 'stuck_turn')
    t0 = getattr(host, 'turn_t0', None)
    if t0 and getattr(host, 'upgrade_turn', None) == t0 and not waiting:
        return True, 'launching_turn'
    return False, 'turn'


async def deliver_before_restart(host) -> bool:
    """'stuck_queued': the turn watchdog's own heal; the queue is kept. Never during the stop switch, never twice at
    once. → True when the queued message was delivered."""
    heal = getattr(host, 'turn_heal', None)
    if heal is None or host.stopped() or getattr(heal, 'healing', False):
        return False
    res = await heal.heal('watchdog', 'upgrade_queued')
    return bool(res.get('ok'))


SOON = 900


IMPACT_TEXT = {
    'turn': ('Agent J 正在进行的回合', "Agent J's turn in progress"),
    'shared_turn': ('共享会话里正在进行的回合', 'the turn running in the shared session'),
    'queue': ('排队等待的 {n} 条消息', '{n} queued message(s)'),
    'ask': ('{n} 张等待中的审批卡', '{n} approval card(s) waiting'),
    'question': ('{n} 张等待中的问题卡', '{n} question card(s) waiting'),
    'secret': ('{n} 张等待中的 sudo / 密钥卡', '{n} sudo / secret card(s) waiting'),
    'card': ('{n} 张其他待处理卡片（领取、登录、联系人、开工卡）', '{n} other open card(s) (pickup, sign-in, contact, opening)'),
    'friend_card': ('{n} 张好友卡', '{n} friend card(s)'),
    'friend': ('{n} 个正在进行的好友会话', '{n} friend session(s) in progress'),
    'task': ('正在跑的定时任务', 'a scheduled task that is running'),
    'task_queue': ('{n} 个排队的定时任务', '{n} scheduled task(s) queued'),
    'bots': ('{n} 个机器人后台操作', '{n} bot operation(s) in the background'),
    'bg': ('{n} 个后台任务（在办事项）', '{n} background task(s) (in progress list)'),
    'task_soon': ('{n} 个 15 分钟内要跑的定时任务', '{n} scheduled task(s) due within 15 minutes'),
}


def impact_text(items, lang='zh'):
    """One line per item, in the owner's language (unknown kinds are skipped)."""
    i = 1 if lang == 'en' else 0
    return [IMPACT_TEXT[x['k']][i].format(n=x['n']) for x in items if x.get('k') in IMPACT_TEXT]


def newer_known(st):
    """P203: the daily check (update.json) already saw a version newer than this one — no network here."""
    latest = update.read_rec(st).get('latest')
    return isinstance(latest, str) and update.compare(latest, __version__) == 1


def impact(host, caller=None, now=None):
    """P203: what restarting the host now would interrupt — the upgrade card's list, counts and kinds only (no text the
    Agent wrote). [] = nothing: upgrade at once. caller='agent': `agentj update apply` run by the Agent itself, whose own
    turn ends before the restart (the manager waits for an idle serve), so the running turn is not listed."""
    items = []
    def add(k, n=1):
        if n:
            items.append({'k': k, 'n': int(n)})
    a = host.agent
    shared = (getattr(host, 'agent_cfg', None) or {}).get('session_mode') == 'shared'
    if a and a.status != 'idle' and caller != 'agent':
        add('shared_turn' if shared else 'turn')
    q = getattr(a, 'q', None) if a else None
    with_q = q.qsize() if q is not None and hasattr(q, 'qsize') else 0
    add('queue', with_q)
    add('ask', sum(1 for x in host.asks.values() if not x.fut.done()))
    add('question', sum(1 for x in getattr(host, 'questions', {}).values() if not x.fut.done()))
    el = host.elevate
    add('secret', sum(1 for c in el.cards.values() if not c['fut'].done()))
    others = len(getattr(el.out, 'cards', {})) + len(getattr(el.login, 'cards', {}))
    others += sum(1 for c in getattr(el.contacts, 'cards', {}).values() if not c['fut'].done())
    others += sum(1 for c in getattr(host.capabilities, 'cards', {}).values() if not c.get('done'))
    add('card', others)
    peers = getattr(host, 'peers', None)
    if peers is not None:
        add('friend_card', len(getattr(peers, 'asks', {}) or {}))
        ps = getattr(peers, 'sessions', None)
        add('friend', (getattr(ps, 'active', 0) or 0) + len(getattr(peers, 'jobs', {}) or {}) if ps is not None else 0)
    sch = host.scheduler
    add('task', 1 if sch.current_id else 0)
    add('task_queue', len(sch.waiting))
    add('bots', len(getattr(getattr(host, 'bots', None), 'phone_tasks', None) or {}))
    board = getattr(host, 'busy', None)
    try:
        add('bg', board.restart_split()[0] if board is not None else 0)
    except Exception:  # noqa: BLE001 — a display list must never block an upgrade decision
        pass
    add('task_soon', soon(host, now))
    return items


def soon(host, now=None):
    """Enabled scheduled tasks whose next run is within SOON seconds (0 when none or unreadable)."""
    from . import tasks
    import datetime as dt
    wd = host.scheduler.workdir()
    if not wd:
        return 0
    now = time.time() if now is None else now
    try:
        rows = tasks.rows(host.st, wd, dt.datetime.fromtimestamp(now, dt.timezone.utc))
    except Exception:  # noqa: BLE001
        return 0
    return sum(1 for r in rows if r.get('enabled') and isinstance(r.get('next'), int) and r['next'] - now <= SOON)


def _primary_present():
    from . import instance
    return instance.exists(1)


def schedules_installs(st):
    """Only the responsible instance checks for automatic installs of the shared program."""
    from .instance import current, exists
    number = current()
    return enabled(st) and (number == 1 or not _primary_present() and not any(exists(i) for i in range(2, number)))


BEHIND_AFTER = 3 * 86400


def behind_notice(st, now=None):
    """Several instances share one program and only instance 1 upgrades it: a newer release known for BEHIND_AFTER with no
    upgrade in between → one phone notice per version on every instance (never an upgrade from here)."""
    from .instance import numbers
    now = time.time() if now is None else now
    rec = update.read_rec(st)
    latest, cur, since = rec.get('latest'), update.installed_version() or __version__, rec.get('behind')
    note = None
    if not (isinstance(latest, str) and update.compare(latest, cur) == 1 and len(numbers()) > 1 and update.auto_enabled(st)):
        if not since:
            return None
        rec.pop('behind')
    elif not isinstance(since, dict) or since.get('from') != cur:
        rec['behind'] = {'from': cur, 'at': now}
    elif now - since.get('at', now) < BEHIND_AFTER or since.get('noted') == latest:
        return None
    else:
        since['noted'] = latest
        note = (f"这台主机的 Agent J 已落后，请发 /update（本机 {cur}，最新 {latest}）。/ "
                f"This computer's Agent J is behind; send /update ({cur} here, {latest} latest).")
    st.write_private(st.root / 'update.json', json.dumps(rec).encode())
    return note


def uv_retry_scheduled(st, result):
    """A failed download of the verified uv repair may be retried by a future automatic install."""
    target = result.get('to')
    return ('uv_repair_doctor' in result and result.get('reason') == 'dependency_download_failed'
            and result.get('result') in ('failed', 'rolled_back') and result.get('from') == __version__
            and isinstance(target, str) and len(target) <= 80 and update.compare(target, __version__) == 1
            and schedules_installs(st))


def retry_scheduled(st, result):
    """A preparation that ran out of time changed nothing; the ordinary once-a-day schedule tries the same update again."""
    from . import upgrade_diag
    target = result.get('to')
    return (upgrade_diag.preparation_timed_out(result) and result.get('result') == 'failed'
            and upgrade_diag.install_unchanged(result) and result.get('from') == __version__ and isinstance(target, str) and len(target) <= 80
            and update.compare(target, __version__) == 1 and schedules_installs(st))


def due(st, *, now=None, blocked=False, stopped=False, rand=secrets.randbelow, newer=False):
    with st.config_lock():
        go = _due(st, now=now, blocked=blocked, stopped=stopped, rand=rand, newer=newer)
    return go or send_held(st) or False


def _due(st, *, now=None, blocked=False, stopped=False, rand=secrets.randbelow, newer=False):
    """One attempt each local date, waiting for idle within the night window.
    P203 「空闲时自动更新」: besides it, a newer version the daily check already saw (`newer`, no extra network) is installed
    the first time the host is idle — no turn, card or task, no phone input for IDLE s — at most once a day."""
    now = time.time() if now is None else now
    if not schedules_installs(st):
        return False
    local = time.localtime(now)
    day = time.strftime('%Y-%m-%d', local)
    rec = read(st)
    if rec.get('day') != day:
        rec.update(day=day, second=3*3600 + rand(2*3600), attempted=False, dispatch_retries=0)
        # A serve restart is not proof of thirty idle minutes.
        rec.setdefault('phone_at', now)
        write(st, rec)
    second = local.tm_hour*3600 + local.tm_min*60 + local.tm_sec
    schedule = rec.get('schedule') or {}
    if schedule:
        from . import phone_update
        if phone_update.busy(st) or now < schedule['requested_at'] + DISPATCH_GRACE:
            return False
        # The launcher never got a worker, or it disappeared and its lease expired.
        if schedule.get('day') == day:
            _defer_dispatch(rec, 'launch_failed', now)
        else:
            rec.pop('schedule', None)
        write(st, rec)
    after_retry = rec.get('retry_at')
    retry = isinstance(after_retry, (int, float))
    if retry and now < after_retry:
        return False
    if not retry and rec.get('idle_day') == day:
        return False
    installed_today = rec.get('install_targets') or {}
    if (not retry and newer and installed_today.get('day') == day
            and update.read_rec(st).get('latest') in installed_today.get('versions', ())):
        return False
    at_night = rec['second'] <= second < 5*3600 and not rec.get('attempted')
    if not at_night and not newer and not retry and second < 5*3600:
        return False
    if not at_night and not newer and not retry and rec.get('attempted'):
        return False
    reason = ('stopped' if stopped else 'busy' if blocked else
              'phone_recent' if now - rec.get('phone_at', now) < IDLE else 'check')
    if not at_night and not newer and not retry:
        reason = 'window_missed'
    if reason == 'check':
        lane = 'check' if at_night else 'idle'
        rec['schedule'] = {'id': secrets.token_hex(16), 'requested_at': now, 'lane': lane, 'day': day,
                           'state': 'requested'}
        rec.pop('retry_at', None)
        rec['decision'] = lane
        write(st, rec)
        return True
    if rec.get('decision') != reason:
        rec.update(attempted=reason == 'window_missed' or rec.get('attempted', False), decision=reason)
        write(st, rec)
        activity.record(st, 'auto_update', result='skipped', reason=reason, text='夜间自动升级顺延 / Nightly update deferred: '+reason)
    return False


def _defer_dispatch(rec, reason, now):
    schedule = rec.pop('schedule', {})
    retries = rec.get('dispatch_retries', 0)
    rec['decision'] = reason
    if retries < len(DISPATCH_BACKOFF):
        rec['retry_at'] = now + DISPATCH_BACKOFF[retries]
        rec['dispatch_retries'] = retries + 1
    else:
        rec.pop('retry_at', None)
        rec['attempted'] = True
        if schedule.get('lane') == 'idle':
            rec['idle_day'] = rec['day']


def _dispatch_result(st, request, reason, *, retry=False, started=False):
    if not request:
        return True
    with st.config_lock():
        rec = read(st)
        schedule = rec.get('schedule') or {}
        if schedule.get('id') != request:
            return False
        if retry:
            _defer_dispatch(rec, reason, time.time())
        elif started:
            schedule['state'] = 'started'
            rec['decision'] = reason
        else:
            rec.pop('schedule', None)
            rec['decision'] = reason
            rec['attempted'] = True
            if schedule.get('lane') == 'idle':
                rec['idle_day'] = rec['day']
        write(st, rec)
        return True


def _start_scheduled_install(st, request, target):
    if not request:
        return True
    with st.config_lock():
        rec = read(st)
        if (rec.get('schedule') or {}).get('id') != request:
            return False
        day = time.strftime('%Y-%m-%d', time.localtime(time.time()))
        installs = rec.get('install_targets') or {}
        versions = installs.get('versions', []) if day == installs.get('day') else []
        if target in versions:
            return False
        rec['install_targets'] = {'day': day, 'versions': [*versions, target]}
        write(st, rec)
        return True


DOWNLOAD_TIMEOUT = 90
DOWNLOAD_TRIES = 3
DOWNLOAD_BACKOFF = (3, 10)
DOWNLOAD_MAX_TRIES = 9
DOWNLOAD_WALL = 480
_series = None      # one deadline for every fetch of a release (_one_deadline)


def _transient(e):
    if isinstance(e, urllib.error.HTTPError):
        return e.code >= 500 or e.code in (408, 429)
    return isinstance(e, (OSError, http.client.HTTPException))


def _fresh_download_url(url):
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    nonce = 'r=' + secrets.token_hex(8)
    query = parts.query + '&' + nonce if parts.query else nonce
    return parts._replace(query=query).geturl()


def _header_values(headers, name):
    if hasattr(headers, 'get_all'):
        return headers.get_all(name, [])
    return [headers[name]] if name in headers else []


def _declared_download_length(values):
    if len(values) == 1 and re.fullmatch(r'[0-9]+', values[0]):
        # The size cap is below 10**19. Bound integer parsing even for an invalid giant length.
        return int((values[0].lstrip('0') or '0')[:20])
    return None


def _identity_download(headers):
    encoding = _header_values(headers, 'Content-Encoding')
    return not encoding or (len(encoding) == 1 and encoding[0].lower() == 'identity')


def _read_download(response, limit, expected):
    if expected is not None and expected > limit:
        raise ValueError('artifact_too_large')
    data = bytearray()
    try:
        while len(data) <= limit and (chunk := response.read(min(65536, limit + 1 - len(data)))):
            data += chunk
    except (OSError, http.client.HTTPException) as e:
        e.partial = bytes(data)     # 0395: what arrived before the link broke
        raise
    data = bytes(data)
    if len(data) > limit:
        raise ValueError('artifact_too_large')
    if expected is not None and len(data) < expected:
        raise http.client.IncompleteRead(data, expected - len(data))
    return data


def _read_download_suffix(response, prior, headers, lengths):
    if prior is None:
        raise http.client.IncompleteRead(b'')  # A full GET cannot be satisfied by an unsolicited partial response.
    partial, total, etag, source = prior
    offset = len(partial)
    remaining = total - offset
    if (getattr(response, 'url', None) != source or not _identity_download(headers)
            or _header_values(headers, 'ETag') != [etag]
            or _header_values(headers, 'Content-Range') != [f'bytes {offset}-{total - 1}/{total}']
            or (lengths and (_declared_download_length(lengths) != remaining
                             or _header_values(headers, 'Transfer-Encoding')))):
        raise http.client.IncompleteRead(b'', remaining)
    try:
        return partial + _read_download(response, remaining, remaining)
    except (OSError, http.client.HTTPException) as e:
        e.partial = partial + e.partial
        raise


def download(url, limit, *, sleep=time.sleep, opener=None):
    # Only wheels can be resumed. Their assembled bytes still have to pass the release checks below.
    from urllib.parse import urlsplit
    wheel = urlsplit(url).path.endswith('.whl')
    resume = None
    saw_truncation = refused = False
    empty, target, stop = 0, url, _series or time.monotonic() + DOWNLOAD_WALL
    for attempt in range(1, DOWNLOAD_MAX_TRIES + 1):
        headers = {'User-Agent': 'agentj-upgrade/1', 'Accept-Encoding': 'identity'}
        # A complete revalidation follows a refused resume, and takes the last empty slot after an unresumable cut.
        fresh = wheel and resume is None and (refused or saw_truncation and empty == DOWNLOAD_TRIES - 1)
        if fresh:
            target = _fresh_download_url(url)
        req = urllib.request.Request(target, headers=headers)
        kept = prior = resume
        resume = None
        answered = False
        if fresh:
            req.add_header('Cache-Control', 'no-cache')
        elif prior is not None:
            req.add_header('Range', f'bytes={len(prior[0])}-')
            req.add_header('If-Range', prior[2])
        try:
            with (opener or update.open_download)(req, timeout=DOWNLOAD_TIMEOUT) as response:
                answered = True
                headers = getattr(response, 'headers', None) or {}
                lengths = _header_values(headers, 'Content-Length')
                status = getattr(response, 'status', 200)
                expected = _declared_download_length(lengths)
                try:
                    if status == 206:
                        return _read_download_suffix(response, prior, headers, lengths)
                    # A 200 response to If-Range is a complete replacement, even if the validator changed.
                    prior = None
                    return _read_download(response, limit, expected)
                except (OSError, http.client.HTTPException) as e:
                    got = getattr(e, 'partial', b'')
                    etags = _header_values(headers, 'ETag')
                    source = getattr(response, 'url', None)
                    if status == 206:
                        if prior is not None and len(got) >= len(prior[0]):     # an accepted suffix, however short
                            resume = (got, *prior[1:])
                    elif (wheel and status == 200 and source and expected is not None and 0 < len(got) < expected <= limit
                            and not _header_values(headers, 'Transfer-Encoding') and _identity_download(headers)
                            and len(etags) == 1 and re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]{0,256}"', etags[0])):
                        resume = (got, expected, etags[0], source)
                    raise
        except Exception as e:  # noqa: BLE001 — re-raised unchanged; only the attempt count is attached
            rejected_range = kept is not None and isinstance(e, urllib.error.HTTPError) and e.code == 416
            if not answered and not rejected_range:
                resume = kept       # no answer at all: the prefix stands
            refused = kept is not None and resume is None
            empty += resume is None or len(resume[0]) <= (len(kept[0]) if kept else 0)
            if (empty >= DOWNLOAD_TRIES or attempt == DOWNLOAD_MAX_TRIES or time.monotonic() >= stop
                    or not (rejected_range or _transient(e))):
                e.download_attempts = attempt
                raise
            if rejected_range:
                e.close()  # The intermediary refused our Range; the next attempt reads the whole wheel.
            saw_truncation |= isinstance(e, http.client.IncompleteRead)
            sleep(DOWNLOAD_BACKOFF[max(empty, 1) - 1])


def cached_wheel(st, version, *, fetch=download, require_signature=True, fallback=None, path_kind=None):
    from . import upgrade_diag
    evidence = {'artifact_stage': 'cache', 'cache_status': 'miss'}
    if path_kind:
        evidence['cache_path'] = path_kind      # #0307: xdg | home | tmp — the kind of folder, never the folder
    try:
        return _cached_wheel(st, version, fetch=fetch, require_signature=require_signature, evidence=evidence,
                             fallback=fallback)
    except Exception as exc:  # Attach only fixed metadata; preserve original exception compatibility.
        import zipfile
        if isinstance(exc, zipfile.BadZipFile):
            evidence['subreason'] = 'bad_zip'
        if type(getattr(exc, 'download_attempts', None)) is int:   # #475
            evidence['download_attempts'] = exc.download_attempts
        import http.client
        if isinstance(exc, http.client.IncompleteRead):
            evidence['subreason'] = 'truncated'
        exc.artifact_diagnostic = upgrade_diag.artifact_fields(evidence)
        raise


def _cached_wheel(st, version, *, fetch, require_signature, evidence, fallback=None):
    """Published /dl wheel, SHA256, optional minisign bound to host/version/hash.
    Auto installs always require signature. Rollback accepts the previously cached
    verified bytes even if their release has since left the site's latest pointer.
    """
    if update.parse(version) is None:
        raise ValueError('bad_version')
    filename = f'agentj-{version}-py3-none-any.whl'
    path = st.root / 'upgrade-cache' / filename
    receipt = path.with_suffix('.verified.json')
    try:
        rec = json.loads(receipt.read_text())
        if (not isinstance(rec, dict) or not isinstance(rec.get('sha256'), str)
                or len(rec['sha256']) != 64 or any(c not in '0123456789abcdef' for c in rec['sha256'])
                or type(rec.get('signed')) is not bool
                or (rec['signed'] and not isinstance(rec.get('signature'), str))
                or (not rec['signed'] and rec.get('signature') is not None)
                or (require_signature and not rec['signed'])):
            evidence.update(cache_status='invalid', subreason='cache_receipt_invalid')
            raise ValueError('upgrade_cache_unreadable')
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        signature_ok = not require_signature or minisign.verify(data, rec.get('signature', ''), minisign.keyring('release')) == f'agentj-host/v1 version={version} sha256={digest}'
        if rec['sha256'] == digest and signature_ok:
            return path
    except (OSError, ValueError, KeyError):
        pass
    # A cache fault is recoverable; any subsequent refusal describes the downloaded bytes.
    evidence.pop('subreason', None)
    if not require_signature:
        # Site retains latest only. Repack the exact installed, RECORD-verified
        # distribution if its original published wheel has already disappeared.
        return installed_wheel(st, version)
    evidence['artifact_stage'] = 'wheel'
    data = fetch(ORIGIN + filename, MAX_WHEEL)
    digest = hashlib.sha256(data).hexdigest()
    evidence.update(artifact_stage='sha256', artifact_sha256=digest)
    stated = fetch(ORIGIN + filename + '.sha256', 256).decode().strip().split()
    stated = stated[0] if stated else ''
    evidence['stated_sha256'] = stated
    if stated != digest:
        # One independent same-origin read bypasses stale intermediary caches; no signature or source change.
        from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
        def refreshed(url):
            parts = urlsplit(url)
            query = urlencode([*parse_qsl(parts.query), ('r', secrets.token_hex(8))])
            return urlunsplit(parts._replace(query=query))
        data = fetch(refreshed(ORIGIN + filename), MAX_WHEEL)
        digest = hashlib.sha256(data).hexdigest()
        evidence['artifact_sha256'] = digest
        stated = fetch(refreshed(ORIGIN + filename + '.sha256'), 256).decode().strip().split()
        stated = stated[0] if stated else ''
        evidence['stated_sha256'] = stated
        if stated != digest:
            evidence['subreason'] = 'hash_mismatch'
            raise ValueError('artifact_hash_mismatch')
    signed = False
    if require_signature:
        evidence['artifact_stage'] = 'signature'
        signature = fetch(ORIGIN + filename + '.minisig', minisign.MAX_SIG).decode()
        evidence['subreason'] = 'signature_invalid'
        keys = minisign.keyring('release')
        parsed = minisign.parse_sig(signature)
        if parsed['key_id'] not in keys or parsed['key_id'] in minisign.REVOKED:
            evidence['subreason'] = 'untrusted_key'
        comment = minisign.verify(data, signature, keys)
        if comment != f'agentj-host/v1 version={version} sha256={digest}':
            evidence['subreason'] = 'comment_mismatch'
            raise ValueError('artifact_signature_mismatch')
        signed = True
    # Wheel identity is checked before replacement, not inferred from a filename.
    import io, zipfile
    evidence.update(artifact_stage='identity', subreason='bad_zip')
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        evidence['subreason'] = 'identity_mismatch'
        meta = z.read(f'agentj-{version}.dist-info/METADATA').decode()
        if f'\nName: agentj\n' not in '\n'+meta or f'\nVersion: {version}\n' not in '\n'+meta:
            evidence['subreason'] = 'identity_mismatch'
            raise ValueError('artifact_identity_mismatch')
    evidence.update(artifact_stage='cache', subreason='internal_error')
    body = json.dumps({'sha256': digest, 'signed': signed, 'signature': signature if signed else None}).encode()
    try:
        _store(st, path, receipt, data, body)
    except OSError as exc:
        # #0307 (paid macOS host, 0.28.6 → 0.30.5 EACCES): an earlier sudo run left the cache folder to root. The bytes are
        # already verified; keep them in a fresh private folder this account owns. Never sudo, never a weaker check.
        evidence.update(cache_diagnostic(st.root, filename))
        if fallback is None:
            raise
        evidence['cache_fallback'] = 'tmp'
        try:
            alt = fallback()
            path = alt.root / 'upgrade-cache' / filename
            receipt = path.with_suffix('.verified.json')
            _store(alt, path, receipt, data, body)
        except OSError:
            raise exc from None
    return path


def _one_deadline(fetches):
    def within(*a, **kw):
        global _series
        _series = time.monotonic() + DOWNLOAD_WALL
        try:
            return fetches(*a, **kw)
        finally:
            _series = None
    return within


cached_wheel = _one_deadline(cached_wheel)


def _store(st, path, receipt, data, body):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    st.write_private(path, data)
    st.write_private(receipt, body)


def _owner_kind(uid):
    return 'self' if uid == os.geteuid() else 'root' if uid == 0 else 'other'


def cache_diagnostic(root, filename=None):
    """#0307: which cache folder refused the write and who owns it — fixed words only, never a path or a user name.
    `cache_level`: cache_dir | upgrade_root | cache_base | file; `cache_owner`: self | root | other."""
    root = Path(root)
    for level, p in (('cache_dir', root / 'upgrade-cache'), ('upgrade_root', root), ('cache_base', root.parent)):
        try:
            meta = p.stat()
        except OSError:
            continue
        if not os.access(p, os.W_OK | os.X_OK):
            return {'cache_level': level, 'cache_owner': _owner_kind(meta.st_uid)}
    for p in ([root / 'upgrade-cache' / filename] if filename else []) + [root / 'upgrade-cache', root]:
        try:
            return {'cache_level': 'file', 'cache_owner': _owner_kind(p.stat().st_uid)}
        except OSError:
            continue
    return {'cache_level': 'file'}




def signed_cached_bytes(st, version):
    """Read signature and wheel from no-follow file descriptors, not replaceable paths."""
    import stat
    if update.parse(version) is None:
        return None
    root = st.root
    cache = root / 'upgrade-cache'
    try:
        mode = root.lstat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
            return None
        name = f'agentj-{version}-py3-none-any.whl'
        rootfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            dirfd = os.open('upgrade-cache', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=rootfd)
        finally:
            os.close(rootfd)
        try:
            mode = os.fstat(dirfd)
            if mode.st_uid != os.geteuid() or mode.st_mode & 0o077:
                return None
            def read(name, limit):
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dirfd)
                try:
                    meta = os.fstat(fd)
                    if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_mode & 0o077 or meta.st_size > limit:
                        return None
                    with os.fdopen(fd, 'rb', closefd=False) as inp:
                        data = inp.read(limit + 1)
                    return data if len(data) <= limit else None
                finally:
                    os.close(fd)
            receipt = read(name[:-4] + '.verified.json', minisign.MAX_SIG + 1024)
            data = read(name, MAX_WHEEL)
        finally:
            os.close(dirfd)
        if not receipt or not data:
            return None
        rec = json.loads(receipt)
        digest = hashlib.sha256(data).hexdigest()
        if rec.get('signed') is not True or rec.get('sha256') != digest or not isinstance(rec.get('signature'), str):
            return None
        if minisign.verify(data, rec['signature'], minisign.keyring('release')) != f'agentj-host/v1 version={version} sha256={digest}':
            return None
        return data
    except (OSError, ValueError, TypeError, KeyError):
        return None


def signed_cached_wheel(st, version):
    """Offline signed wheel candidate, verified from no-follow private file descriptors."""
    if signed_cached_bytes(st, version) is None:
        return None
    return st.root / 'upgrade-cache' / f'agentj-{version}-py3-none-any.whl'


def installed_wheel_bytes(version):
    import base64, importlib.metadata, io, zipfile
    dist = importlib.metadata.distribution('agentj')
    if dist.version != version:
        raise ValueError('rollback_version_mismatch')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in dist.files or []:
            name = str(f)
            if not name.startswith(('agentj/', 'jarvis_host/', f'agentj-{version}.dist-info/')):
                continue
            if '__pycache__' in name or name.endswith(('.pyc', '/RECORD')):
                continue
            data = Path(dist.locate_file(f)).read_bytes()
            if not f.hash or f.hash.mode != 'sha256' or base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=') != f.hash.value:
                raise ValueError('installed_record_mismatch')
            z.writestr(name, data)
        if 'agentj/__init__.py' not in z.namelist():
            raise ValueError('installed_record_missing')
        z.writestr(f'agentj-{version}.dist-info/RECORD', '')
    return buf.getvalue()


def installed_wheel(st, version):
    data = installed_wheel_bytes(version)
    p = st.root / 'upgrade-cache' / f'agentj-{version}-py3-none-any.whl'
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    st.write_private(p, data)
    st.write_private(p.with_suffix('.verified.json'), json.dumps({'sha256': hashlib.sha256(data).hexdigest(),
                      'signed': False, 'installed_record': True}).encode())
    return p


class Command(list):
    """P423 (#193): an installer argv plus the variables it runs with (`env`: names → paths, never a secret)."""
    def __init__(self, argv, env=None):
        super().__init__(argv)
        self.env = dict(env or {})


def install_env(info):
    """P423 (#193): uv installs into its current tool directory, which can differ between the service and the shell;
    the install is pinned to the tools directory of the venv this process runs from (`<tools>/<name>`)."""
    if info.get('kind') != 'uv' or not info.get('where'):
        return {}
    return {'UV_TOOL_DIR': os.path.dirname(os.path.normpath(os.path.abspath(info['where'])))}


def uv_install_umask(cmd, options):
    """Set permissions for the replacement package tree without changing the host process's umask. pipx and pip installs
    count too: under umask 002 they leave the tree group-writable, and `agentj local record` then refuses it."""
    args = list(cmd)
    uv_tool = getattr(cmd, 'env', {}).get('UV_TOOL_DIR') and args[1:3] == ['tool', 'install']
    pipx = args[1:2] == ['install'] and os.path.basename(str(args[0])) == 'pipx'
    pip = args[1:4] == ['-m', 'pip', 'install'] or args[1:3] == ['pip', 'install']
    if os.name == 'posix' and uv_tool:
        options.setdefault('umask', 0o022)
    elif os.name == 'posix' and (pipx or pip):
        options.setdefault('umask', _own_umask() | 0o022)     # never wider than the owner's own: 077 stays 077


def _own_umask():
    """Read without a change on Linux. Elsewhere the only way is to set it: the strictest value, for one instant."""
    try:
        with open('/proc/self/status') as f:
            return next(int(line.split()[1], 8) for line in f if line.startswith('Umask:'))
    except (OSError, ValueError, StopIteration):
        mask = os.umask(0o077)
        os.umask(mask)
        return mask


def run_env(cmd):
    """The environment a Command runs with (None: inherit this process's unchanged)."""
    extra = getattr(cmd, 'env', None)
    if getattr(cmd, 'offline', False):
        from .upgrade_wheels import clean_env
        return {**clean_env(), **extra}
    return {**os.environ, **extra} if extra else None


def command_line(cmd):
    """A Command as one shell line (`NAME=value … argv`), for the progress lines and the owner-local recover command."""
    import shlex
    extra = getattr(cmd, 'env', None) or {}
    return ' '.join([*(f'{k}={shlex.quote(str(v))}' for k, v in extra.items()), shlex.join(cmd)])


def validate_install_kind(info):
    update.require_native_install(info)
    if info.get('legacy') or info['kind'] == 'checkout':
        raise ValueError('unsupported_install')


def install_commands(info, wheel):
    """Plan a verified install. A deferred uv requires private, sealed preparation before execution."""
    validate_install_kind(info)
    if info['kind'] == 'uv':
        try:
            uv = update.installer_binary('uv')
        except FileNotFoundError:
            # The signed-wheel preparation stage may repair uv. An empty argv[0] cannot resolve through PATH.
            uv = ''
        return [Command([uv, 'tool', 'install', '--force', str(wheel)], install_env(info))]
    if info['kind'] == 'pipx':
        return [[update.installer_binary('pipx'), 'install', '--force', str(wheel)]]
    # Plain venvs made by uv need not contain pip. Install into this exact
    # interpreter; manual/nightly updates and rollback share this planner.
    uv = update.discover_installer('uv')
    if uv:
        return [[uv, 'pip', 'install', '--python', str(Path(info['where'])/'bin/python'),
                 '--no-deps', '--reinstall', str(wheel)]]
    return [[str(Path(info['where'])/'bin/python'), '-m', 'pip', 'install', '--no-deps', '--force-reinstall', str(wheel)]]


def ready_install_commands(info, wheel, *, fetch=False, retry=None):
    """install_commands with a runnable uv. upgrade-uv-hotfix-1209: `fetch=True` only where a missing uv may be
    downloaded (the upgrade worker's rollback, the explicit repair) — the pinned, hash-checked copy, within `retry`.
    Default offline: serve-thread rollbacks and hints never touch the network."""
    cmds = install_commands(info, wheel)
    if not cmds[0][0]:
        if not fetch:
            raise update.program_missing('uv')
        cmds[0] = Command([update.installer_binary('uv', fetch=True, retry=retry), *cmds[0][1:]], cmds[0].env)
    return cmds


def recovery_commands(info, wheel, *, fetch=False, retry=None):
    """Use the cached old wheel with uv's independent base interpreter, even if --force removed the tool env."""
    cmds = ready_install_commands(info, wheel, fetch=fetch, retry=retry)
    if info['kind'] == 'uv':
        base = os.path.realpath(getattr(sys, '_base_executable', sys.executable))
        cmds[0] += ['--python', base]
    return cmds


def install_template(info):
    # Command metadata is an allowlisted template, never exception.cmd or owner-local argv.
    return {'uv': 'uv tool install --force <wheel>', 'pipx': 'pipx install --force <wheel>'}.get(
        info['kind'], 'python -m pip install --no-deps --force-reinstall <wheel>')


ARTIFACT_CHANGED = 'install_artifact_changed'
ARTIFACT_UNAVAILABLE = 'install_artifact_unavailable'
ARTIFACTS = 'install-artifacts'
STORE_TMP_AGE = 600
_NOFOLLOW_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0)


def read_nofollow(path) -> bytes:
    """A regular file's bytes through an O_NOFOLLOW descriptor (≤ MAX_WHEEL), else ValueError(ARTIFACT_CHANGED)."""
    import stat
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0) | getattr(os, 'O_NONBLOCK', 0))
    except OSError:
        raise ValueError(ARTIFACT_CHANGED) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(ARTIFACT_CHANGED)
        with os.fdopen(os.dup(fd), 'rb') as f:
            data = f.read(MAX_WHEEL + 1)
    except OSError:
        raise ValueError(ARTIFACT_CHANGED) from None
    finally:
        os.close(fd)
    if len(data) > MAX_WHEEL:
        raise ValueError(ARTIFACT_CHANGED)
    return data


def artifact_name(version) -> str:
    if not isinstance(version, str) or update.parse(version) is None or not re.fullmatch(r'[0-9A-Za-z.+_-]{1,32}', version):
        raise ValueError(ARTIFACT_CHANGED)
    return f'agentj-{version}-py3-none-any.whl'


def _private_dir(fd, *, harden_under=None) -> bool:
    import stat
    m = os.fstat(fd)
    if not stat.S_ISDIR(m.st_mode) or m.st_uid != os.geteuid():
        return False
    mode = stat.S_IMODE(m.st_mode)
    if not mode & 0o077:
        return True
    if (harden_under is not None and mode & 0o7722 == 0o700
            and _private_dir(harden_under) and _no_extended_store_acl(harden_under)
            and _no_extended_store_acl(fd) and not os.listdir(fd)):
        # Only empty generated directories qualify. Existing entries would
        # need their own ACL and preexisting write-access guarantees.
        os.fchmod(fd, 0o700)
        return _private_dir(fd)
    return False


def _no_extended_store_acl(fd) -> bool:
    """Never change a generated directory's mode if its ACL is present or unknown."""
    if sys.platform == 'linux':
        try:
            return not any(name.startswith('system.') for name in os.listxattr(fd))
        except OSError:
            return False
    if sys.platform == 'darwin':
        # Darwin extended ACL grants are independent of the POSIX group mode.
        import ctypes
        try:
            libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
            get_acl, free_acl = libc.acl_get_fd, libc.acl_free
        except (AttributeError, OSError):
            return False
        get_acl.argtypes, get_acl.restype = [ctypes.c_int], ctypes.c_void_p
        free_acl.argtypes, free_acl.restype = [ctypes.c_void_p], ctypes.c_int
        ctypes.set_errno(0)
        acl = get_acl(fd)
        if acl:
            free_acl(acl)
            return False
        return ctypes.get_errno() == errno.ENOENT
    return False


def _artifact_failure(stage, subreason, reason=ARTIFACT_CHANGED):
    error = ValueError(reason)
    error.artifact_diagnostic = {'artifact_stage': stage, 'subreason': subreason}
    return error


def _store_fd(root, *, create=True) -> int:
    """The store as a verified directory descriptor: the state dir and the store are real (no-follow) directories this
    account owns with no group/other bits. A symlink or foreign folder → ARTIFACT_CHANGED; an OS error →
    ARTIFACT_UNAVAILABLE."""
    import stat
    try:
        if stat.S_ISLNK(os.lstat(root).st_mode):
            raise _artifact_failure('install_store', 'unsafe_store')
        rootfd = os.open(root, _NOFOLLOW_DIR)
    except FileNotFoundError:
        raise ValueError(ARTIFACT_UNAVAILABLE) from None
    except OSError:
        raise _artifact_failure('install_store', 'unsafe_store') from None
    try:
        if not _private_dir(rootfd):
            raise _artifact_failure('install_store', 'unsafe_store')
        if create:
            try:
                os.mkdir(ARTIFACTS, 0o700, dir_fd=rootfd)
            except FileExistsError:
                pass
            except OSError:
                raise ValueError(ARTIFACT_UNAVAILABLE) from None
        try:
            fd = os.open(ARTIFACTS, _NOFOLLOW_DIR, dir_fd=rootfd)
        except FileNotFoundError:
            raise ValueError(ARTIFACT_UNAVAILABLE) from None
        except OSError:
            raise _artifact_failure('install_store', 'unsafe_store') from None
        try:
            if not _private_dir(fd, harden_under=rootfd if create else None):
                raise _artifact_failure('install_store', 'unsafe_store')
        except OSError:
            os.close(fd)
            raise ValueError(ARTIFACT_UNAVAILABLE) from None
        except BaseException:
            os.close(fd)
            raise
        return fd
    finally:
        os.close(rootfd)


def _read_at(dfd, name, limit) -> bytes:
    """A store file through the store descriptor: regular, ours, mode exactly 0400, ≤ limit — else ARTIFACT_CHANGED."""
    import stat
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, 'O_CLOEXEC', 0), dir_fd=dfd)
    except OSError:
        raise ValueError(ARTIFACT_CHANGED) from None
    try:
        m = os.fstat(fd)
        if not stat.S_ISREG(m.st_mode) or m.st_uid != os.geteuid() or stat.S_IMODE(m.st_mode) != 0o400 or m.st_size > limit:
            raise ValueError(ARTIFACT_CHANGED)
        with os.fdopen(os.dup(fd), 'rb') as f:
            data = f.read(limit + 1)
    except OSError:
        raise ValueError(ARTIFACT_CHANGED) from None
    finally:
        os.close(fd)
    if len(data) > limit:
        raise ValueError(ARTIFACT_CHANGED)
    return data


def _write_at(dfd, name, data) -> None:
    """A fresh 0400 file written O_EXCL beside `name`, then renamed over it (a planted symlink is replaced, never
    followed). OSError propagates (the caller maps it to ARTIFACT_UNAVAILABLE)."""
    tmp = f'.{name}.{secrets.token_hex(8)}.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, 'O_CLOEXEC', 0), 0o400, dir_fd=dfd)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dfd)
        raise


class Pinned(tuple):
    """(root, version, sha256, path) of one stored artifact."""
    root = property(lambda s: s[0])
    version = property(lambda s: s[1])
    digest = property(lambda s: s[2])
    path = property(lambda s: s[3])


def pin_artifact(data: bytes, version: str, root, *, signed: bool = False) -> Pinned:
    """Already-verified bytes → the stable store file for `version` plus its sidecar. An existing file is reused only
    when it is a 0400 regular file of ours with exactly these bytes; anything else is replaced atomically."""
    name = artifact_name(version)
    digest = hashlib.sha256(data).hexdigest()
    fd = _store_fd(root)
    try:
        try:
            same = hashlib.sha256(_read_at(fd, name, MAX_WHEEL)).hexdigest() == digest
        except ValueError:
            same = False
        if same and not signed:
            try:
                old = json.loads(_read_at(fd, name + '.json', 4096))
                signed = isinstance(old, dict) and old.get('sha256') == digest and old.get('signed') is True
            except ValueError:
                pass
        try:
            if not same:
                _write_at(fd, name, data)
            _write_at(fd, name + '.json', json.dumps({'sha256': digest, 'signed': bool(signed)}).encode())
        except OSError:
            raise ValueError(ARTIFACT_UNAVAILABLE) from None
    finally:
        os.close(fd)
    return Pinned((root, version, digest, Path(root) / ARTIFACTS / name))


def check_artifact(pin) -> None:
    """Re-hash the stored file through the verified store descriptor; any difference → ValueError(ARTIFACT_CHANGED)."""
    root, version, digest, _ = pin
    try:
        fd = _store_fd(root, create=False)
    except ValueError as error:
        if str(error) == ARTIFACT_CHANGED:
            raise
        raise _artifact_failure('install_store', 'cache_entry_missing') from None
    try:
        try:
            data = _read_at(fd, artifact_name(version), MAX_WHEEL)
        except ValueError:
            raise _artifact_failure('install_store', 'cache_entry_invalid') from None
        if hashlib.sha256(data).hexdigest() != digest:
            raise _artifact_failure('install_store', 'hash_mismatch')
    finally:
        os.close(fd)


def stored_artifact(root, version, *, signed_only: bool = False):
    """The previous version's store copy when its bytes still hash to the sidecar's sha256 (signed_only: and the sidecar
    says a signature was checked) → Pinned, else None. Never raises."""
    try:
        name = artifact_name(version)
        fd = _store_fd(root, create=False)
    except Exception:  # noqa: BLE001
        return None
    try:
        side = json.loads(_read_at(fd, name + '.json', 4096))
        digest = hashlib.sha256(_read_at(fd, name, MAX_WHEEL)).hexdigest()
        if not isinstance(side, dict) or side.get('sha256') != digest or (signed_only and side.get('signed') is not True):
            return None
        return Pinned((root, version, digest, Path(root) / ARTIFACTS / name))
    except Exception:  # noqa: BLE001
        return None
    finally:
        os.close(fd)


def prune_artifacts(root, keep) -> None:
    """After a successful install only: drop stored wheels (and sidecars) except the `keep` versions (current +
    previous) and `.tmp` files older than STORE_TMP_AGE. Never raises."""
    try:
        names = {n for v in keep if v for n in (artifact_name(v), artifact_name(v) + '.json')}
        fd = _store_fd(root, create=False)
    except Exception:  # noqa: BLE001
        return
    try:
        now = time.time()
        for n in os.listdir(fd):
            with contextlib.suppress(OSError):
                if n.endswith('.tmp'):
                    if now - os.stat(n, dir_fd=fd, follow_symlinks=False).st_mtime > STORE_TMP_AGE:
                        os.unlink(n, dir_fd=fd)
                elif n not in names and n.startswith('agentj-') and n.endswith(('.whl', '.whl.json')):
                    os.unlink(n, dir_fd=fd)
    finally:
        os.close(fd)


def _prune_download_cache(root, previous, *, reconstructed_only=False):
    import stat
    rootfd = os.open(root, _NOFOLLOW_DIR)
    try:
        if not _private_dir(rootfd):
            return
        fd = os.open('upgrade-cache', _NOFOLLOW_DIR, dir_fd=rootfd)
        try:
            if not _private_dir(fd):
                return
            for name in os.listdir(fd):
                match = re.fullmatch(r'agentj-([0-9A-Za-z.+]+)-py3-none-any\.verified\.json', name)
                if not match or update.compare(match[1], previous) != -1:
                    continue
                with contextlib.suppress(OSError):
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
                        continue
                    if reconstructed_only and not _is_reconstructed_receipt(fd, name):
                        continue
                    wheel = name.removesuffix('.verified.json') + '.whl'
                    info = os.stat(wheel, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022:
                        os.unlink(wheel, dir_fd=fd)
                        os.unlink(name, dir_fd=fd)
        finally:
            os.close(fd)
    finally:
        os.close(rootfd)


def _is_reconstructed_receipt(fd, name):
    try:
        recfd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(recfd, 'rb') as receipt:
            value = json.loads(receipt.read(2048))
        return (isinstance(value, dict) and value.get('installed_record') is True
                and value.get('signed') is False and value.get('signature') is None)
    except (OSError, ValueError, RecursionError):
        return False


def prune_upgrade_downloads(st, current, previous):
    """Discard old downloads after success, preserving signed state recovery artifacts."""
    if not isinstance(current, str) or not isinstance(previous, str) or update.compare(current, previous) != 1:
        return
    with contextlib.suppress(OSError):
        _prune_download_cache(st.root, previous, reconstructed_only=True)
    with contextlib.suppress(OSError):
        _prune_download_cache(update.upgrade_cache_root()[0], previous)


def snapshot_worker(st, folder: str, module: str, *, target=None, job=None) -> Path:
    """Copy this agentj package into the state directory and return a run.py that starts `module.run(State())` from the
    copy: `uv tool install --force` recreates the tool venv under a worker that imports from it (0.30.23)."""
    import shutil
    snapshot = st.root / 'upgrade-cache' / folder
    shutil.rmtree(snapshot / 'agentj', ignore_errors=True)
    for p in Path(__file__).parent.rglob('*'):
        if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc':
            dst = snapshot / 'agentj' / p.relative_to(Path(__file__).parent)
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            st.write_private(dst, p.read_bytes())
    worker = snapshot / 'run.py'
    args = ""
    if target is not None:
        from .upgrade_friend import VERSION
        if module != "agentj.phone_update" or not isinstance(target, str) or not re.fullmatch(VERSION, target):
            raise ValueError("invalid phone upgrade target")
        if not isinstance(job, str) or not re.fullmatch(r"[0-9a-f]{32}", job):
            raise ValueError("invalid phone upgrade job")
        args = f", target={target!r}, job={job!r}"
    st.write_private(worker, f"from {module} import run\nfrom agentj.state import State\nrun(State(){args})\n".encode())
    return worker


def launch(st):
    if update.market_managed():
        return False
    from . import phone_update, service_recovery
    with st.config_lock():
        rec = read(st)
        request = (rec.get('schedule') or {}).get('id')
        if not schedules_installs(st) or controls.estop_state(st).get('on'):
            return False
        if not phone_update.reserve(st, holder=request):
            if request:
                _defer_dispatch(rec, 'lease_busy', time.time())
                write(st, rec)
            return False
        if read(st, JOB).get('phase') == 'done':
            (st.root / JOB).unlink(missing_ok=True)
    try:
        # The updater must survive replacement of the tool it is running from.
        worker = snapshot_worker(st, 'worker-lib', 'agentj.auto_update')
        env = {SCHEDULE_ENV: request} if request else None
        service_recovery.launch_job(st, [sys.executable, str(worker)], 'autoupdate', restart=True, extra_env=env)
    except Exception:
        phone_update.release(st, holder=request)
        _dispatch_result(st, request, 'launch_failed', retry=True)
        raise
    return True


HELD = 'held_report'    # 0395: in RECORD while DISPATCH_BACKOFF still retries a scheduled attempt


def send_held(st):
    """With no retry scheduled or running (or after a day) the owner is told and the held report is sent. Never raises."""
    try:
        from . import upgrade_diag as ud
        with st.config_lock():
            rec = read(st)
            held = rec.get(HELD)
            if not isinstance(held, dict):
                return
            at = held.get('held_at')
            age = time.time() - at if type(at) in (int, float) else 86400
            if controls.estop_state(st).get('on') or (rec.get('schedule') or 'retry_at' in rec) and age < 86400:
                return
            del rec[HELD]       # with the notice, in one write, before anything that can fail
            result = rec.get('result') or {}
            if held.get('attempt') and result.get('attempt') == held['attempt']:
                rec['notice_pending'] = True
            write(st, rec)
        to = held.get('to')
        if age <= 172800 and isinstance(to, str) and update.compare(to, __version__) == 1:   # else stale: dropped
            res = {k: held[k] for k in ('attempt', 'from', 'to', 'result', 'reason', 'step', 'detail')
                   if isinstance(held.get(k), str) and len(held[k]) <= 80}
            for fields in (ud.artifact_fields, ud.exception_fields, ud.installer_fields, ud.dependency_fields):
                res.update(fields(held))
            if isinstance(held.get('stderr_tail'), str):
                res['stderr_tail'] = held['stderr_tail'][-ud.TAIL_MAX:]
            ud.after_failure(st, res, lang=_report_lang(st))
        if rec.get('notice_pending'):
            activity.record(st, 'auto_update', result=result.get('result'), to=result.get('to'),
                            reason=result.get('reason'), text=notice(result, harness=release_notes.current(st)))
    except Exception:  # noqa: BLE001
        pass


def _report_lang(st):
    try:
        return 'en' if preferences.get(preferences.effective(st), 'appearance.language', 'zh') == 'en' else 'zh'
    except Exception:  # noqa: BLE001
        return 'zh'


def finish(st, result, diag=None, hold=False):
    from . import upgrade_diag
    if 'uv_repair_doctor' in (diag or {}):
        result['uv_repair_doctor'] = diag['uv_repair_doctor']
    result.update(upgrade_diag.artifact_fields(diag or {}))
    result.update(upgrade_diag.exception_fields(diag or {}))
    result.update(upgrade_diag.dependency_fields(diag or {}))     # 0334
    if (diag or {}).get('step') == 'download':
        result.update(step='download', detail=diag.get('detail', 'Exception'))
    elif (diag or {}).get('step') == 'service' and upgrade_diag.restart_code(diag.get('detail')) == diag.get('detail'):
        result['detail'] = diag['detail']      # vr-upgrade-svc-restart-1210: a closed code the notice can say in words
    elif result.get('phase') == 'prepared' and (diag or {}).get('step') == 'install':
        result['step'] = 'install'
    if result.get('result') != 'ok' and (diag or {}).get('failure') in ('permission_denied', 'not_owner'):
        own = update.owner_check({'reason': (diag or {})['failure']})
        result.update({k: own[k] for k in ('owner_kind', 'fix') if k in own})
    if result.get('reason') == 'rollback_failed' and (diag or {}).get('failure') == 'dependency_download_failed':
        result['install_failure'] = diag['failure']
    stopped = controls.estop_state(st).get('on')
    hold = hold and not stopped
    with st.config_lock():
        _finish(st, result, hold)
    support = None if stopped else _diagnose(st, result, diag or {}, hold)
    if support and upgrade_diag.resolution_failed(result):
        with st.config_lock():
            rec = read(st)
            if rec.get('result') == result:
                rec['result'] = {**result, 'support': support}
                write(st, rec)


def _diagnose(st, result, diag, hold=False):
    """P277: the attempt is the host's last upgrade (heartbeat → Dashboard); a failure reports itself to support (metadata +
    the redacted installer tail; `updates.report_failures`). Never raises: the phone notice above is already recorded."""
    try:
        from . import upgrade_diag
        res = {**result, **upgrade_diag.exception_fields(diag), **upgrade_diag.installer_fields(diag),
               **upgrade_diag.dependency_fields(diag), 'reason': upgrade_diag.category(result.get('reason')), 'step': diag.get('step') or 'install',
               **({'stderr_tail': diag['stderr_tail']} if diag.get('stderr_tail') else {}),
               **({'failed_checks': update.check_ids(diag['failed_checks'])} if diag.get('failed_checks') else {}),
               **({'service_reason': diag['service_reason']} if upgrade_diag.service_reason(diag.get('service_reason')) else {}),
               **({'detail': diag['detail']} if diag.get('detail') else {}),
               **{k: diag[k] for k in ('rollback_failure', 'rollback_tail', 'rollback_check', 'rollback_restart_code') if diag.get(k)}}
        if result.get('result') == 'rolled_back':
            res.update(result='failed', rollback='ok')
        elif result.get('result') == 'failed' and result.get('reason') == 'rollback_failed':
            res.update(rollback='failed', reason=upgrade_diag.category(diag.get('failure')))
        upgrade_diag.remember(st, res)
        if res['result'] != 'ok' and hold:
            with st.config_lock():
                rec = read(st)
                if HELD in rec:
                    rec[HELD].update({k: v for k, v in res.items() if k != 'held_at'})
                    write(st, rec)
        elif res['result'] != 'ok':
            upgrade_diag.after_failure(st, res, lang=_report_lang(st))
            return res.get("support")
    except Exception:  # noqa: BLE001
        pass


def _finish(st, result, hold=False):
    rec = read(st)
    previous = rec.get('result')
    if previous == result or (isinstance(previous, dict) and 'support' in previous
                              and {k: v for k, v in previous.items() if k != 'support'} == result):
        return  # Manager retried after result persistence but before marking the job done.
    rec.update(result=result, result_at=int(time.time()), notice_pending=not hold)
    rec.pop(HELD, None)     # a later result replaces a held report
    if hold:                # same write as the withheld notice
        rec[HELD] = {'held_at': rec['result_at'], 'attempt': result.get('attempt'), 'to': result.get('to')}
    write(st, rec)
    if hold:
        activity.record(st, 'auto_update', result='skipped', reason=result.get('reason'),
                        text='夜间自动升级顺延 / Nightly update deferred: ' + str(result.get('reason')))
    else:
        activity.record(st, 'auto_update', result=result['result'], to=result.get('to'),
                        reason=result.get('reason'), text=notice(result, harness=release_notes.current(st)))
    st.log('auto_update_done', status=result['result'])


def notice(r, lang='zh', prefs=None, harness=None):
    from . import humane, upgrade_diag, upgrade_owner
    summary = release_notes.filter_text(r.get('summary_en') if lang == 'en' else r.get('summary'), harness)
    if r.get('result') == 'ok' and r.get('uv_repaired') is True:
        return upgrade_diag.uv_repaired_sentence(r['to'], lang, r.get('from'))
    if 'uv_repair_doctor' in r:
        return upgrade_diag.uv_repair_failure(r, lang)
    if r.get('result') == 'ok' and r.get('when') == 'idle':
        return (f"Agent J host updated automatically while idle to {r['to']} ({summary or 'latest published fixes'})." if lang == 'en' else
                f"Agent J 主机空闲时已自动升级到 {r['to']}（{summary or '安装最新正式发布的改进'}）。")
    if r.get('result') == 'ok':
        summary = summary or humane.say('update.auto_ok_default', lang)
        return humane.say('update.auto_ok', lang, prefs, to=r['to'], summary=str(summary).rstrip('。.'))
    if upgrade_diag.resolution_failed(r):
        from .phone_update import _rep_of
        return upgrade_diag.owner_sentence(r, _rep_of(r), lang)
    dependency = upgrade_diag.dependency_message(r, lang)
    guide = upgrade_diag.dependency_repair(lang, r) if dependency else upgrade_diag.cache_repair(lang) if upgrade_diag.cache_failed(r) else ''
    if r.get('auto_retry') is True and upgrade_diag.preparation_timed_out(r):
        guide = ((" Automatic updates are on, so the host will try again by itself when it is next idle or overnight."
                  if lang == 'en' else "自动升级已开启，主机之后空闲时或夜间会自动再试。") + guide)
    reason = r.get('reason')
    en = lang == 'en'
    if r.get('detail') == 'maintenance_busy' and r.get('result') == 'rolled_back':
        guide = upgrade_diag.BUSY_RETRY[en] + guide     # vr-upgrade-svc-restart-1210
    reason = dependency or upgrade_diag.restart_failure_words(r.get('detail'), lang) or (upgrade_diag.download_failure_words(r, lang) if reason == 'download_failed' else
                            upgrade_diag.missing_program_words(r, lang) if reason == 'installer_missing' and r.get('missing_program') else
                            upgrade_diag.REASON_WORDS.get(reason, ('升级过程遇到问题', 'the upgrade could not finish'))[en])
    own = (' ' + upgrade_owner.sentence(r, lang)) if r.get('owner_kind') and r.get('fix') else ''   # #475
    if r.get('result') == 'rolled_back':
        return humane.say('update.auto_rollback', lang, prefs, **{'from': r['from'], 'reason': reason}) + own + guide
    text = f"Automatic update did not complete ({reason})." if en else f"自动升级未完成，原因：{reason}。"
    if upgrade_diag.install_unchanged(r):
        frm = r.get('from') or __version__
        return (f"Automatic update did not complete ({reason}); still on {frm}, working as before." if lang == 'en' else
                f"自动升级未完成，原因：{reason}；Agent J 主机仍是 {frm}，照常可用。") + own + guide   # 0395
    if r.get('reason') == 'rollback_failed' and (dependency or r.get('recover')):
        text += (" Automatic rollback also failed. Repair connection checks the existing host link; contact AgentJ support if it cannot recover." if en else
                 "自动回滚也未完成。「修复连接」会检查现有主机连接；仍未恢复时，请联系 AgentJ 支持。")
    return text + guide


def take_notice(st, lang='zh', prefs=None, harness=_UNSET_HARNESS, *, with_repair=False):
    with st.config_lock():
        return _take_notice(st, lang, prefs, harness, with_repair)


def _take_notice(st, lang, prefs, harness, with_repair):
    rec = read(st)
    if not rec.get('notice_pending') or not rec.get('result'):
        return None
    result = rec['result']
    expected = result.get('to') if result['result'] == 'ok' else result.get('from')
    if expected and expected != __version__:
        return None
    # Reporting runs outside the lock. An interrupted report still leaves a
    # deliverable failure receipt with an explicitly unconfirmed delivery.
    from . import upgrade_diag
    if (upgrade_diag.resolution_failed(result) and 'support' not in result
            and 0 <= time.time() - rec.get('result_at', 0) < 60):
        return None
    rec['notice_pending'] = False
    if rec.get('upgraded_at', 0) < rec.get('result_at', 0):
        _mark_upgraded(rec, result, 'auto')     # R-0088: an older worker's verified ok, read back by this version
    write(st, rec)
    text = notice({**result, 'uv_auto_retry': uv_retry_scheduled(st, result), 'auto_retry': retry_scheduled(st, result)}, lang, prefs,
                  release_notes.current(st) if harness is _UNSET_HARNESS else harness)
    return (text, upgrade_diag.repair_action(result)) if with_repair else text


def quiet(argv, **kw):
    env = run_env(argv)
    if env is not None and 'env' not in kw:
        kw['env'] = env
    timeout = kw.pop('timeout', INSTALL_TIMEOUT)
    uv_install_umask(argv, kw)
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, **kw)


def fixed_reasons():
    """The ValueError texts auto_update raises itself — the only exception text that may become a reason."""
    from . import upgrade_diag
    return {'install_failed', 'version_mismatch', 'restart_failed', 'upgrade_self_check_failed', 'worker_interrupted',
            'artifact_hash_mismatch', 'artifact_signature_mismatch', 'artifact_identity_mismatch', 'unsupported_install',
            'upgrade_cache_unreadable', 'revocation_downgrade_blocked', 'not_owner', ARTIFACT_CHANGED, ARTIFACT_UNAVAILABLE,
            *upgrade_diag.CATEGORY.values(), *upgrade_diag.REASON_WORDS}


def failure_reason(e, d):
    """#166/#192: one fixed category for a failure (the rollback's): the installer's own when it ran, else the code / type."""
    from . import upgrade_diag
    if isinstance(e, ValueError) and str(e) == 'install_failed':
        return d.get('failure') or 'uv_failed'
    return upgrade_diag.category(str(e) if isinstance(e, ValueError) and str(e) in fixed_reasons() else e)


def installed_is(argv, version, runner):
    """#192: after a failed rollback, is `version` still what this installation's agentj reports? Never raises."""
    if not argv or not version:
        return False
    try:
        v = runner(list(argv) + ['--version'])
        return not v.returncode and version in (v.stdout or '').split()
    except Exception:  # noqa: BLE001 — a missing / broken tool environment is a "no"
        return False


def run(st, *, check_fn=update.check, cache=cached_wheel, runner=quiet, restart=None, sleep=time.sleep,
        clock=time.monotonic, lease_end=None):
    """Journal before mutations. A killed installing worker restores the cached old wheel.
    A manager retries abnormal termination; a file lock excludes competing workers.
    """
    if update.market_managed():
        return update.market_result()
    # Load result/notice/redaction code before uv can remove this tool environment.
    from . import phone_update, service_recovery, upgrade_diag, humane, privacy, upgrade_owner  # noqa: F401
    fd = os.open(st.root/'auto-update-worker.lock', os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    request = os.environ.get(SCHEDULE_ENV)
    if request and (not phone_update.holds(st, request) or not _dispatch_result(st, request, 'started', started=True)):
        os.close(fd)
        service_recovery.cleanup_job(st)
        return None
    job = read(st, JOB)
    if lease_end is None and clock is time.monotonic:
        lease_end = phone_update.lease_end(st)
    diag = job.get('diagnostic') or {}  # Preserve the first failure across a manager retry during rollback.
    stage = 'download'
    rb = {}                             # #166/#192: the rollback's own failure evidence (category, exit, redacted tail)
    def save(phase):
        job['phase'] = phase
        write(st, job, JOB)

    def readiness():
        if not enabled(st) or controls.estop_state(st).get('on'):
            return 'stopped'
        if request and not phone_update.holds(st, request):
            return 'lease_busy'
        if restart is None:
            from .names import ctl_call
            try:
                ready = ctl_call(st, {'cmd': 'auto_update_ready'}, 10)
            except (OSError, ValueError):
                ready = None
            if not ready or not ready.get('ready'):
                return 'busy'
        return None

    def install(wheel, *, diagnose=True):
        # A rollback (diagnose=False) records into its own `rb` dict: the first failure's evidence in `diag` stays intact.
        nonlocal stage
        stage = 'install'
        d = diag if diagnose else rb
        from .credential_revoke import require_compatible_version
        require_compatible_version(st, job['to'] if diagnose else job['from'])
        def attempts(pinned):
            from . import upgrade_wheels
            preparation = upgrade_wheels.PreparationRetry(clock, sleep, lease_end)
            cmds = (install_commands(job['install'], pinned.path) if diagnose
                    else recovery_commands(job['install'], pinned.path, fetch=True, retry=preparation))
            if pinned.root is None and not cmds[0][0]:   # no sealed store to repair uv in: fetch the pinned copy now
                cmds[0] = Command([update.installer_binary('uv', fetch=True, retry=preparation), *cmds[0][1:]],
                                  cmds[0].env)
            if pinned.root is not None:
                try:
                    cmds = ([upgrade_wheels.prepare_update(c, pinned, job['from'], retry=preparation) for c in cmds] if diagnose
                            else [upgrade_wheels.for_rollback(c, pinned) for c in cmds])
                except upgrade_wheels.PreparationFailure as error:
                    d.update(error.fields, retry_count=preparation.count, step='install')
                    raise
            if diagnose:
                if any(getattr(c, 'uv_repaired', False) for c in cmds):
                    job['uv_repaired'] = True
                if preparation.used and preparation.deadline - clock() < RETRY_FLOOR:
                    d.update(retry_count=preparation.count, step='install', prepare_seconds=int(clock() - preparation.started))
                    raise ValueError('installer_timeout')
            retries = preparation.count
            limit = preparation.deadline
            def again(raw, argv):
                # 0334: the closed dependency evidence of this attempt; retry network or detached-tool failures of the upgrade
                # itself (never the rollback), within the budget. The same argv = the same already-verified wheel path.
                nonlocal retries
                if not diagnose:
                    return False
                d.update(upgrade_diag.dependency_evidence(raw, run_env(argv) or os.environ), retry_count=retries)
                fresh = getattr(argv, 'retry_fresh', None)
                if fresh is False or (fresh is None and d.get('failure') not in RETRYABLE_INSTALL) or retries >= INSTALL_RETRIES:
                    return False
                wait = 0 if fresh else INSTALL_BACKOFF[min(retries, len(INSTALL_BACKOFF) - 1)]
                if clock() + wait + INSTALL_MIN_ATTEMPT > limit:
                    return False
                retries += 1
                st.log('upgrade_install_retry', status=str(retries), reason=d['failure'])
                sleep(wait)
                return True
            def clear_attempt():
                for key in ('exit', 'stderr_tail', 'failure', 'exception', 'exception_type', 'errno', 'failure_stage',
                            'failure_at', *upgrade_diag.DEPENDENCY_KEYS):
                    d.pop(key, None)
            def attempt(argv):
                try:
                    if pinned.root is not None:
                        check_artifact(pinned)      # before EVERY attempt: a changed / swapped artifact stops here, no retry
                except ValueError:
                    if diagnose:
                        clear_attempt()
                        d.update(retry_count=retries, step='install')
                    raise
                if retries or preparation.used:     # take the timeout after the wait and final re-hash
                    left = limit - clock()
                    if left < RETRY_FLOOR:
                        if diagnose and job.get('phase') == 'prepared':
                            d.update(retry_count=retries, step='install', prepare_seconds=int(clock() - preparation.started))
                            raise ValueError('installer_timeout')  # no live command to roll back
                        raise RetryExpired()
                    clear_attempt()
                if diagnose:
                    if reason := readiness():
                        raise DeferredInstall(reason)
                    if job.get('phase') == 'prepared':
                        if not _start_scheduled_install(st, request, job['to']):
                            raise DeferredInstall('install_already_attempted')
                        save('installing')  # journal immediately before the first mutating runner
                options = {'timeout': int(left)} if (retries or preparation.used) and runner is quiet else {}
                if not diagnose:
                    return runner(argv, **options)
                return upgrade_wheels.run_tool(argv, runner, allow_detach=pinned.root is not None, **options)
            for argv in cmds:
                from .upgrade_diag import tail
                if diagnose:
                    diag['command'] = install_template(job['install'])
                while True:
                    try:
                        r = attempt(argv)
                    except RetryExpired:
                        raise ValueError('install_failed') from None     # the previous attempt's evidence stays in d
                    except (OSError, subprocess.SubprocessError) as e:
                        # Never stringify the exception: it can contain argv, URLs or owner paths.
                        d.update(upgrade_diag.exception_evidence(e, stage))
                        d['exception'] = type(e).__name__
                        if type(getattr(e, 'returncode', None)) is int:
                            d['exit'] = e.returncode
                        d['stderr_tail'] = (tail(getattr(e, 'stderr', '') or '')
                                            or tail(getattr(e, 'stdout', '') or '')
                                            or type(e).__name__ + ': installer could not complete')
                        d['failure'] = upgrade_diag.installer_reason(e, d.get('stderr_tail', ''))
                        if again(f"{getattr(e, 'stdout', '') or ''}\n{getattr(e, 'stderr', '') or ''}", argv):
                            continue
                        raise ValueError('install_failed') from None
                    if r.returncode:
                        d.update(exit=r.returncode, failure_stage=stage, failure_at=int(time.time()))
                        d['stderr_tail'] = tail(getattr(r, 'stderr', '') or '') or tail(getattr(r, 'stdout', '') or '')
                        d['failure'] = upgrade_diag.installer_reason(stderr=d['stderr_tail'])
                        if again(f"{getattr(r, 'stdout', '') or ''}\n{getattr(r, 'stderr', '') or ''}", argv):
                            continue
                        raise ValueError('install_failed')
                    break
            if diagnose and retries:
                # Succeeded after retries: the failed attempts' evidence must not describe a later, different failure.
                clear_attempt()
                diag['retry_count'] = job['retry_count'] = retries
        if not diagnose:
            stored = stored_artifact(st.root, job['from'])
            if stored:
                return attempts(stored)
        p = Path(wheel)
        try:
            rec = json.loads(p.with_suffix('.verified.json').read_text())
            data = p.read_bytes()
            want = rec['sha256']
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError('upgrade_cache_unreadable') from None   # #166: a fixed code, not a bare exception type
        digest = hashlib.sha256(data).hexdigest()
        if digest != want:
            raise ValueError('artifact_hash_mismatch')
        if str(p) == job.get('new') and minisign.verify(data, rec.get('signature', ''), minisign.keyring('release')) != f"agentj-host/v1 version={job['to']} sha256={digest}":
            raise ValueError('artifact_signature_mismatch')
        # 0334: install exactly the bytes verified above, from the private per-version store (rollback: the previous
        # version's copy)
        try:
            pin = pin_artifact(data, job['to'] if diagnose else job['from'], st.root, signed=str(p) == job.get('new'))
        except ValueError:
            if diagnose:
                raise           # nothing installed yet: a fixed reason (install_artifact_changed / _unavailable)
            pin = Pinned((None, None, None, p))      # rollback: as before 0334, from the verified cache path
        attempts(pin)
    def verify(version, *, diagnose=True):
        nonlocal stage
        stage = 'verify'
        argv = job['argv']
        v = runner(argv + ['--version'])
        if v.returncode or version not in (v.stdout or '').split():
            if diagnose:
                diag.update(update.version_diag(v, version, job.get('from'), job['install']))
            raise ValueError('version_mismatch')
        stage = 'service'

        def restart_failed(code):
            # vr-upgrade-svc-restart-1210: the recovery receipt's closed code, not a bare ValueError; g44: the rollback's too
            (diag if diagnose else rb)['detail' if diagnose else 'restart_code'] = upgrade_diag.restart_code(code)
            return ValueError('restart_failed')
        if restart:
            restart(version)
        else:
            r = runner(argv + ['service', 'install', '--deferred', version])
            # vr-upgrade-svc-restart-1210: the busy host refused the upgrade's restart and the previous version still
            # serves. Its own worker rewrites the service definition and restarts once idle; do not wait for it here
            # (the same busy host would refuse again and the rollback would be reported as failed).
            busy_old = (not diagnose and diag.get('detail') == 'maintenance_busy' and not r.returncode
                        and service_recovery.process_version(st) == version)
            if r.returncode:
                from .upgrade_diag import tail
                (diag if diagnose else rb)['stderr_tail'] = tail(getattr(r, 'stderr', '') or '')
                raise restart_failed('restart_command_failed')
            end = time.monotonic() + 90 + service_recovery.READY_LIMIT
            while not busy_old:
                rec = service_recovery.read(st) or {}
                if rec.get('target') == version and rec.get('status') == 'ok':
                    break
                if rec.get('status') in ('failed', 'rolled_back'):
                    code = rec.get('reason') if rec.get('target') == version else None
                    if not diagnose and code == 'maintenance_busy' and service_recovery.process_version(st) == version:
                        break   # g44: busy host refused the rollback's restart; the previous version still serves
                    raise restart_failed(code)
                if time.monotonic() >= end:
                    raise restart_failed('restart_receipt_timeout')
                time.sleep(.25)
        stage = 'health'
        for attempt in range(SELF_CHECK_TRIES):
            h = runner(argv + ['doctor', '--upgrade-only', '--post-upgrade', '--json'])
            try:
                rows = json.loads(h.stdout)['checks']
            except (ValueError, TypeError, KeyError, AttributeError):
                rows = None
            blockers = update.upgrade_blockers(rows)[0]
            # A just-restarted serve / service manager can take a moment to answer: look again before rolling back.
            if not blockers or not set(blockers) <= TRANSIENT_CHECKS or attempt == SELF_CHECK_TRIES - 1:
                break
            time.sleep(SELF_CHECK_WAIT)
        if blockers:
            ids = update.check_ids(blockers)
            st.log('upgrade_health_failed', reason='doctor_failed', status='upgrade' if diagnose else 'rollback',
                   why=','.join(ids))
            # launchd redirects this manager worker's stdout to service-recovery.log. Fixed IDs only.
            print('upgrade_health_failed ' + ('upgrade' if diagnose else 'rollback') + ': ' + ','.join(ids), flush=True)
            if diagnose:
                diag['failed_checks'] = update.check_ids(blockers)
                why = upgrade_diag.service_reason_of(rows) if 'service' in blockers else None
                if why:
                    diag['service_reason'] = why
                if update.DOCTOR_UNPARSABLE in blockers:
                    rc = getattr(h, 'returncode', None)
                    diag['detail'] = f"doctor exit {rc}" if isinstance(rc, int) else 'doctor output unreadable'
            raise ValueError('upgrade_self_check_failed')
    try:
        if job.get('phase') == 'done':
            return read(st).get('result')
        if not job:
            if not enabled(st) or controls.estop_state(st).get('on'):
                _dispatch_result(st, request, 'stopped', retry=True)
                return None
            latest = check_fn()
            if latest.get('status') != 'newer':
                unavailable = latest.get('status') == 'unknown'
                _dispatch_result(st, request, 'check_unavailable' if unavailable else 'no_newer',
                                 retry=unavailable and latest.get('why') in ('network', 'http_429', 'http_500',
                                                                             'http_502', 'http_503', 'http_504'))
                return None
            info = update.install_kind()
            # No checkout git pulls or other owner code changes during unattended updates.
            job = {'attempt': secrets.token_hex(16), 'from': __version__, 'to': latest['latest'], 'install': info,
                   'argv': update.new_argv(info), 'when': 'idle' if (read(st).get('schedule') or {}).get('lane') == 'idle' else 'night'}
            validate_install_kind(info)
            own = upgrade_owner.blocked(gate=True)     # 0395: this worker never stages in ~/.cache/agentj-upgrade
            if own:
                raise ValueError('not_owner')
            # Rollback old releases predate artifact signatures; retain hash-verified wheel.
            old = cache(st, job['from'], require_signature=False)
            job['old'] = str(old)
            new = cache(st, job['to'], require_signature=True)
            import zipfile
            with zipfile.ZipFile(new) as z:
                try:
                    summary = json.loads(z.read('agentj/release-summary.json'))
                    if summary.get('version') == job['to']:
                        for lang, key in (('zh', 'summary'), ('en', 'summary_en')):
                            line = summary.get(lang)
                            if isinstance(line, str) and 0 < len(line) <= 160 and not any(ord(c) < 32 and c != '\n' for c in line):
                                job[key] = line
                except (KeyError, ValueError):
                    pass
            job.update(old=str(old), new=str(new))
            save('prepared')
        if job['phase'] == 'prepared':
            if reason := readiness():
                raise DeferredInstall(reason)
            install(job['new'])
            save('installed')
        elif job['phase'] == 'installing':
            raise ValueError('worker_interrupted')
        if job['phase'] == 'installed':
            verify(job['to'])
            prune_artifacts(st.root, (job['to'], job.get('from')))    # 0334: keep the current + the previous version
            prune_upgrade_downloads(st, job['to'], job.get('from'))
            result = {**{k:job[k] for k in ('attempt','from','to','summary','summary_en','when','retry_count','uv_repaired') if k in job}, 'result': 'ok', 'reason': 'upgraded'}
            finish(st, result, {'step': 'health'})
            save('done')
            _dispatch_result(st, request, 'verified')
            upgraded(st, result, 'auto')
            return result
        if job['phase'] == 'rollback':
            raise ValueError(upgrade_diag.category(job.get('failure', 'worker_interrupted')))
    except Exception as e:
        if isinstance(e, DeferredInstall) and job.get('phase') == 'prepared':
            save('done')
            reason = str(e)
            _dispatch_result(st, request, reason, retry=reason != 'install_already_attempted')
            return None
        # Exception details may contain URLs or owner content: fixed codes only.
        # install_failed transfers control to rollback after a child exits or raises. It carries no new exception.
        installer_failure = isinstance(e, ValueError) and str(e) == 'install_failed'
        if not installer_failure and job.get('phase') != 'rollback':
            diag.update(upgrade_diag.exception_evidence(e, stage))
            diag.update(upgrade_diag.artifact_exception_fields(e))
        reason = str(e) if isinstance(e, ValueError) and str(e) in fixed_reasons() else upgrade_diag.category(e)
        result = {'attempt': job.get('attempt'), 'from': job.get('from', __version__), 'to': job.get('to'), 'result': 'failed', 'reason': reason,
                  'phase': job.get('phase')}
        if reason == 'install_failed':
            reason = diag.get('failure') or 'uv_failed'
        elif not isinstance(e, ValueError):
            reason = upgrade_diag.category(e)
        if reason in ('unknown', 'ValueError'):
            reason = 'uv_failed' if job.get('phase') in ('installing', 'rollback') else (
                'self_check_failed' if job.get('phase') == 'installed' else upgrade_diag.plan_reason(e))
        if job.get('phase') is None:
            reason = upgrade_diag.plan_reason(e) if reason not in ('unsupported_install', 'not_owner') else reason
            diag.update(upgrade_diag.plan_fields(e))
            if reason != 'not_owner':
                diag['detail'] = upgrade_diag.plan_detail(e)
        result['reason'] = reason
        diag['failure'] = reason
        # During preparation the failing operation may already be install.
        # Keep established reporting for the other journal phases.
        diag.setdefault('step', 'service' if reason in ('restart_failed', 'service_restart_failed') else {
            None: 'download', 'prepared': stage, 'installing': 'install',
            'installed': 'verify'}.get(job.get('phase'), 'install'))
        if job.get('phase') in ('installing','installed','rollback'):
            # Owner-local fallback only after installation was attempted; never imply a rollback before it.
            try:
                journaled = any([_present(st.root/n) for n in ('credential_revocations.json','security_rotation.json')])
            except OSError:
                journaled = True      # cannot see them
            if job.get('old') and not journaled:
                result['recover'] = ' && '.join(command_line(c) for c in recovery_commands(job['install'], job['old']))
            job['failure'] = reason
            job['diagnostic'] = dict(diag)
            save('rollback')
            try:
                install(job['old'], diagnose=False)
                verify(job['from'], diagnose=False)
                result['result'] = 'rolled_back'
                if service_recovery.service.status().get('active') == 'active':
                    service_recovery.record(st, 'rolled_back', job['to'], 'rolled_back')
            except Exception as r_e:
                # #166/#192: say why the rollback failed, then look at what is really installed: an installer that
                # could not start changed nothing — that is a rollback, not rollback_failed.
                diag['rollback_failure'] = failure_reason(r_e, rb)
                if rb.get('stderr_tail'):
                    diag['rollback_tail'] = rb['stderr_tail']
                if rb.get('restart_code'):
                    diag['rollback_restart_code'] = rb['restart_code']
                if str(r_e) != 'revocation_downgrade_blocked' and installed_is(job.get('argv'), job.get('from'), runner):
                    result['result'] = 'rolled_back'
                    diag['rollback_check'] = 'version_unchanged'
                else:
                    result['reason'] = 'rollback_failed'
                    # Keep the independent recover command prepared above, not the missing venv's Python.
        retry = result['phase'] is None and reason in ('download_failed', 'dependency_download_failed')
        finish(st, result, diag, bool(request and job.get('attempt')) and retry
               and read(st).get('dispatch_retries', 0) < len(DISPATCH_BACKOFF))
        if job.get('phase'):
            save('done')
        _dispatch_result(st, request, 'rolled_back' if result['result'] == 'rolled_back' else 'install_failed', retry=retry)
        send_held(st)
        return result
    finally:
        # Auto result owns the notification, suppress manual-upgrade marker.
        (st.root/update.UPGRADED).unlink(missing_ok=True)
        phone_update.release(st, holder=request)
        os.close(fd)
        service_recovery.cleanup_job(st)


if __name__ == '__main__':
    from .state import State
    run(State())
