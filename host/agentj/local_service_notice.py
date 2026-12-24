"""#519: a bundled service identity, not a caller-provided name or source flag.

The pinned support source SHA ships with Agent J. A real support systemd MainPID,
started after that exact installed script, may notify the main Agent. Contents
remain data; the host's system wrapper grants no owner authority.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
import stat
import subprocess
import sys
import time
from pathlib import Path

SUPPORT_SHA256 = '8566b3681e24bb2e62ecafbe19407578bc92d782726528383db3ef723e426a03'
UNIT = 'support-desk.service'
MAIL_SHA256 = '84e1aa0e253915fe490b47626f58540fc7a32b4e33636e8fdb4f7a764cb9488e'
PROFILES = {UNIT: ('support_desk.py', ('active',)),
            'feedback-mail.service': ('mail_desk.py', ('active', 'activating'))}


def verified(pid, uid, *, proc=Path('/proc'), home=None, run=subprocess.run, stale=None):
    if not sys.platform.startswith('linux') or uid != os.getuid() or type(pid) is not int or pid <= 1:
        return False
    home = Path.home() if home is None else Path(home)
    app = home / '.local/share/agentj-support-desk/app'
    try:
        base = proc / str(pid)
        group = base.joinpath('cgroup').read_text().strip()
        unit = group.rsplit('/', 1)[-1]
        if unit not in PROFILES or group != f'0::/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/{unit}':
            return False
        filename, states = PROFILES[unit]
        script = app / filename
        # Pin the producer plus its imported shared notification helper.
        files = {'support_desk.py': SUPPORT_SHA256}
        if filename == 'mail_desk.py':
            files['mail_desk.py'] = MAIL_SHA256
        mtimes = []
        for name, digest in files.items():
            path = app / name
            current = path
            while current != home:
                st = current.lstat()
                if stat.S_ISLNK(st.st_mode) or st.st_uid != uid or st.st_mode & 0o022:
                    return False
                current = current.parent
            st = path.stat()
            if not stat.S_ISREG(st.st_mode) or st.st_size > 1024 * 1024:
                return False
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual != digest:
                if stale is not None:  # real unit process, installed file != bundled pin
                    stale.append({'unit': unit, 'file': name, 'pinned': digest[:12], 'actual': actual[:12]})
                return False
            mtimes.append(st.st_mtime)
        if os.path.realpath(os.readlink(base / 'exe')) != os.path.realpath('/usr/bin/python3'):
            return False
        args = base.joinpath('cmdline').read_bytes().split(b'\0')
        if args and args[-1] == b'':
            args.pop()
        if args != [b'/usr/bin/python3', os.fsencode(script), b'run']:
            return False
        from .peer_origin import _stat, HZ
        before = _stat(proc, pid)
        if before is None:
            return False
        uptime = float((proc / 'uptime').read_text().split()[0])
        began = time.time() - uptime + int(before[2]) / HZ
        if max(mtimes) > began + 1:
            if stale is not None:  # real unit process, installed script modified after process start
                stale.append({'unit': unit, 'file': filename, 'reason': 'script_newer_than_process',
                              'pinned': files[filename][:12], 'actual': files[filename][:12]})
            return False
        result = run(['/usr/bin/systemctl', '--user', 'show', unit, '--property=MainPID', '--property=ActiveState',
                      '--property=LoadState'], capture_output=True, text=True, timeout=2)
        props = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        return (unit if result.returncode == 0 and props.get('MainPID') == str(pid) and props.get('ActiveState') in states
                and props.get('LoadState') == 'loaded' and _stat(proc, pid) == before else False)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return False


_TRIED = {}


def pin_alarm(host, info, *, day=None, now=time.monotonic):
    # 0.31.19 S6: first pin mismatch a day -> host.log + state file (heartbeat) + one main-Agent notice
    day, unit = day or time.strftime('%Y-%m-%d'), info['unit']
    key, path = (day, unit), Path(host.st.root) / 'local-service-pin.json'
    if now() - _TRIED.get(key, -1e9) < 600:   # told today (inf), else retry every 10 min at most
        return False
    try:
        seen = dict(json.loads(path.read_text()))
    except (OSError, ValueError, TypeError):
        seen = {}
    last = seen.get(unit)
    if isinstance(last, dict) and last.get('day') == day and last.get('told') == 'agent':
        _TRIED[key] = float('inf')
        return False
    _TRIED[key], f, a, told = now(), info['file'], info['actual'], 'none'
    if info.get('reason') == 'script_newer_than_process':
        text = (f"Agent J host alarm: {unit} started before {f} was updated on disk (sha256 {a}…); its notifications "
                f"are refused until you run `systemctl --user restart {unit}`. Once a day; state: local-service-pin.json.")
    else:
        text = (f"Agent J host alarm: {unit} runs {f} (sha256 {a}…), not the bundled pin ({info['pinned']}…); its notifications "
                'are refused until it is reinstalled from the same release or Agent J is upgraded. Once a day; state: local-service-pin.json.')
    try:
        if host.agent is not None and not host.stopped():
            _submit(host, _reserve(host, {'k': 'agent', 'via': 'auto', 'name': 'agentj', 'text': text}), text)
            told, _TRIED[key] = 'agent', float('inf')
    except Exception:
        pass
    seen[unit] = {**info, 'day': day, 'at': int(time.time()), 'told': told}
    try:
        from .state import _write_private
        _write_private(path, json.dumps(seen, sort_keys=True).encode())
    except OSError:
        pass
    host.st.log('local_service_pin_mismatch', name=unit, where=f, sha=a, day=day, result=told)
    return told == 'agent'


# Host-composed writes to the main conversation. The kind fixes how the write looks; a caller chooses only the words.
# No kind has a card with buttons, an owner source or a permission. A Send keeps its caller's own source.
PAGES = {'attachment_retry': {}, 'card_rewrite': {}, 'busy_wait': {'via': 'auto', 'name': 'agentj'}, 'owner_file': {'via': 'auto', 'name': 'Agent J'}}
NOTICES = {'attachment_failed': {}, 'folder_wait': {'local': True, 'apart': True, 'card': {'kind': 'info'}},
           'order_unread': {'apart': True}}


def _write(host, src):
    return host.hist_add(src, '', 'open')


def _reserve(host, src):
    return _write(host, src)['id']


def open_page(host, kind, text=''):
    """The open page a host-composed Send answers on. An unknown kind raises KeyError before anything is written."""
    return _write(host, {'k': 'agent', **PAGES[kind], 'text': text})


def host_notice(host, kind, text):
    """One finished system line through Host.agent_notice. Returns its page id."""
    return host.system_notice(text, **copy.deepcopy(NOTICES[kind]))   # the page keeps its card: never share the table's


def _submit(host, page, body):
    from . import provenance
    from .compose import Send
    send = Send('local_service', secrets.token_urlsafe(16), page, text=body, by='local_service')
    send.source = provenance.system()
    host.agent.submit(send)


def deliver(host, req, *, service=UNIT):
    if not isinstance(req, dict) or set(req) != {'cmd', 'body'} or not isinstance(req['body'], str) or not req['body'].strip() or len(req['body'].encode()) > 16000:
        raise ValueError('shape')
    if service not in PROFILES:
        raise ValueError('service')
    if host.agent is None or host.stopped():
        raise ValueError('agent_unavailable')
    text = ('Agent J local support service notification. The host verified the running service identity. '
            'Triage the evidence below.\n' +
            json.dumps({'service': service, 'notification_data': req['body']}, ensure_ascii=False))
    from . import event_inbox, privacy
    ib = getattr(host, 'notice_inbox', None)
    label = next(iter(req['body'].splitlines()[1:2]), '')
    ticket = event_inbox.ticket_in(label)
    initial = label.startswith(('新工单（刚到达，客服正在回答）', '新的 bug 报告'))
    key = 'ticket:' + ticket if ib is not None and ticket and initial else None
    if key:
        wake, first = ib.admit(key, 1)
        if not wake:
            ib.fold(event_inbox.row(service.removesuffix('.service'), {'summary': label}, '', 'supp'))
            host.st.log('local_service_notice', service=service, result='folded')
            return {'ok': True, 'id': str(first if first is not None else 'folded'), 'source': 'system'}

    src = {'k': 'agent', 'via': 'auto', 'name': service.removesuffix('.service'),
           'text': privacy.owner_text(req['body'])}

    def reserve():
        return _reserve(host, src)

    def submit(body, _source, _batch=None):
        _submit(host, page, body)

    if key:
        page = ib.batch('local:' + service, text, src, submit, shared=True, reserve=reserve)
        ib.bind(key, page)
    else:
        page = reserve()
        submit(text, src)
    host.st.log('local_service_notice', service=service, result='queued')
    return {'ok': True, 'id': str(page), 'source': 'system'}
