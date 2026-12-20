"""Shared Claude Read outside the working directories (1218).

Only a live permission prompt with this exact screen can issue a numeric key.
A signed choice is bound to its question, registry wait, process and surface.
Keep this out of the generic menu / Esc / retry machinery.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import subprocess
import time
import unicodedata

from . import card_turn, native_advisory as native, shared_interrupt, shared_modelswitch, uv_list
from .text import pick
from .core import process_evidence

KIND = 'outside_read'
TITLE = 'Read outside the working directories'
QUESTION = 'Allow this read outside the working directories?'
LABELS = (
    'Yes, and keep allowing any reads outside the working directories',
    'No, and block reads outside the working directories from now on',
    'No, and ask again next time',
    'Yes, but ask again next time',
)
_HINT = re.compile(r'Esc to cancel · Tab to amend', re.I)
_RULE = re.compile(r'[─▔]{6,}')
_SEP = re.compile(r'╌{6,}')


def parse(text):
    """Use only the final modal. Never infer a missing row, cursor or filename."""
    if not text or TITLE not in text:
        return None
    lines = [s.strip() for s in text[-12000:].splitlines() if s.strip()]
    if not lines or not _HINT.fullmatch(lines[-1]) or lines.count(TITLE) != 1:
        return None
    start = lines.index(TITLE)
    if start and not _RULE.fullmatch(lines[start - 1]):
        return None
    if any(_HINT.fullmatch(s) or 'Esc to cancel' in s for s in lines[:start]):
        return None
    body = [s for s in lines[start+1:-1] if not _SEP.fullmatch(s)]
    if len(body) < 6 or body.count(QUESTION) != 1:
        return None
    path = re.fullmatch(r'Read\((/[^\r\n]+)\)', body[0])
    if not path or len(path[1]) > 1024 or '…' in path[1] or any(
            unicodedata.category(c).startswith('C') for c in path[1]):
        return None
    idx = body.index(QUESTION)
    if idx < 1 or any(re.match(r'[❯>]|\d+\.|Read\(|Esc ', s) for s in body[1:idx]):
        return None
    rows = ' '.join(body[idx+1:])
    if rows.count('❯') != 1 or not re.search(r'(?:^| )❯ [1-4]\. ', rows):
        return None
    if rows.replace('❯ ', '') != ' '.join(f'{i}. {label}' for i, label in enumerate(LABELS, 1)):
        return None
    return dict(kind=KIND, title=TITLE, path=path[1], digest=hashlib.sha256('\n'.join(lines[start:]).encode()).digest())


def questions(info, lang):
    warn = pick(lang, '会改以后设置', 'Changes future settings')
    from .harness_dialog import safe_text
    path = safe_text(info['path'])
    return [dict(q=TITLE, h=f"Read({path}) · {QUESTION}", m=False,
                 o=[dict(l=label, d=warn if i < 2 else '') for i, label in enumerate(LABELS)])]


def _episode(row):
    stamp = row.get('statusUpdatedAt') or row.get('updatedAt')
    return (row.get('waitingFor'), stamp) if stamp else False


def _stamp(a):
    row = native.registry(a)
    if (not row or row.get('status') != 'waiting'
            or native.session_identity(row) != native.session_identity(a.session)):
        return None
    return _episode(row)


def _pane(binary, session):
    sid = (session or {}).get('sessionId')
    if not sid:
        return None
    hits = [x for x in shared_interrupt._agents(binary)
            if isinstance(x, dict) and isinstance(x.get('agent_session'), dict)
            and x['agent_session'].get('value') == sid]
    if (len(hits) != 1 or not hits[0].get('pane_id')
            or not process_evidence.start_matches(session.get('procStart'), process_evidence.row(session['pid']))):
        return None
    pane = hits[0]['pane_id']
    env_pane = shared_interrupt._pane_from_env(session['pid'])
    if env_pane not in (None, pane) or not (env_pane or hits[0].get('terminal_id')):
        return None
    return ('herdr', binary, pane, hits[0].get('terminal_id'))


async def capture(desk):
    """Read one visible surface while the registry waits. Never fall through to a permission keypad."""
    a = desk.agent
    session = a.session
    if not session or not session.get('pid'):
        return None
    stamp = await asyncio.to_thread(_stamp, a)
    if stamp is None:
        return None
    if not stamp or session is not a.session:
        return None, None, None
    permission = stamp[0] in ('permission prompt', 'sandbox request')
    if desk._native():
        route = ('pty', *native.pty_identity(a))
        text = desk.surface.text()
    else:
        from . import shared_tmux_read
        def read():
            binary = shared_interrupt.herdr_bin()
            pane = binary and _pane(binary, session)
            if pane:
                return shared_modelswitch.screen(binary, pane[2]), pane
            return shared_tmux_read.read(session) or (None, None)
        text, route = await asyncio.to_thread(read)
    # A confirmed permission wait never falls back to the generic menu keypad.
    if session is not a.session or not text:
        return (None, None, None) if permission else None
    from . import shared_dialog, shared_menu
    if not permission and shared_menu.detect(text):
        return None  # ordinary menus retain their own verified navigation adapters
    info = (parse(text) if stamp[0] == 'permission prompt' else None) or shared_dialog.parse(text)
    if not info:
        # A partial or changed permission prompt is never actionable. Keep just
        # its visible question/rows for the existing stuck notice, never history.
        if body := shared_dialog.fallback(text):
            desk.read_hint = (native.session_identity(session), stamp, time.monotonic(), body)
        return None, None, None
    info.update(stamp=stamp, identity=native.session_identity(session))
    return info, route, text


def hint(a, row):
    cached = getattr(a.menu_desk, 'read_hint', None)
    if (isinstance(cached, tuple) and cached[0] == native.session_identity(a.session)
            and cached[1] == _episode(row)
            and time.monotonic() - cached[2] < 5):
        return cached[3]
    return ''


def _protected(a, path):
    data = {'file_path': path}
    opt = dict(cwd=a.cfg['dir'], env=uv_list.host_environment(a.host))
    return (uv_list.required('Read', data, **opt) or uv_list.credential_reads('Read', data, host=a.host, **opt)
            or uv_list.fingerprint_command('Read', data, host=a.host, **opt))


def _external(a, route, digit, text, stamp, live):
    def check():
        return live() and _stamp(a) == stamp and live()
    if route[0] == 'herdr':
        _, binary, pane, _ = route
        if _pane(binary, a.session) != route:
            return False
        current = shared_modelswitch.screen(binary, pane)
        if current != text:
            # A background progress update can land between slow CLI reads.
            # Require the original modal and two identical full screens before any write.
            if (not current or not parse(text) or parse(current) != parse(text)
                    or shared_modelswitch.screen(binary, pane) != current):
                return False
        if _pane(binary, a.session) != route or not check():
            return False
        return shared_interrupt._run(binary, 'pane', 'send-text', pane, digit) is not None
    from . import shared_tmux_read
    if route[0] != 'tmux' or not shared_tmux_read.revalidate(a.session, route, text, check) or not check():
        return False
    binary, sock, pane = route[1:4]
    try:
        return subprocess.run([binary, '-S', sock, 'send-keys', '-t', pane, '-l', digit],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


async def choose(desk, info, route, gone, *, hook=False):
    """Return allow/deny for this hook only, or 'key' when Claude's TUI took ownership."""
    a = desk.agent
    host = a.host
    session = a.session
    if gone.done() or desk.blocked() or native.session_identity(session) != info['identity']:
        return 'stale'
    issued = card_turn.capture(host, harness=True)
    signers = {d: host.st.sign_key(d) for d in host._approvers()}
    meta = {}
    decision, picks = await host.question(questions(info, host.lang), gone=gone, native_menu=True, meta=meta)
    device = meta.get('device')
    if (decision != 'answer' or not signers.get(device) or not isinstance(picks, list) or len(picks) != 1
            or not isinstance(picks[0], list) or len(picks[0]) != 1 or type(picks[0][0]) is not int
            or picks[0][0] not in range(1, 5)):
        return 'deny' if decision == 'cancel' else 'unanswered'
    digit = str(picks[0][0])
    def live():
        return (not gone.done() and not desk.blocked() and not a.halting and host.agent is a
                and session is a.session and native.session_identity(session) == info['identity']
                and (a.state.status == 'waiting') == hook and (hook or not a.open_cards)
                and card_turn.live(host, issued) and card_turn.revocations(host) == issued.revoked
                and host.st.sign_key(device) == signers[device])
    async with a.native_lock:
        if not live():
            return 'stale'
        fresh = await capture(desk)
        if not fresh or fresh[:2] != (info, route) or not live():
            return 'stale'
        if _protected(a, info['path']):
            return 'protected'
        if hook and digit in ('3', '4'):
            return 'allow' if digit == '4' else 'deny'
        if route[0] == 'pty':
            if (native.pty_identity(a) != route[1:] or desk.surface.text() != fresh[2]
                    or _stamp(a) != info['stamp'] or not live()):
                return 'stale'
            try:
                sent = os.write(a.master, digit.encode()) == 1
            except OSError:
                sent = False
        else:
            sent = await asyncio.to_thread(_external, a, route, digit, fresh[2], info['stamp'], live)
        host.st.log('shared_menu_key', kind=KIND, id=meta['id'], device=device,
                    keys=digit, result='sent' if sent else 'unconfirmed')
        return 'key' if sent else 'stale'


async def hook_answer(a, inp, answer, receipt, withdraw):
    """Never replace a denial, an existing UV decision, or a different Read."""
    path = inp.get('file_path')
    if (answer.get('behavior') != 'allow' or receipt.get('approval_card_shown') is not False
            or withdraw.done()):
        return answer
    if not isinstance(path, str) or not path:
        return None
    try:
        cwd = os.path.realpath(a.cfg['dir'])
        target = os.path.join(cwd, os.path.expanduser(path))
        inside = os.path.commonpath([cwd, os.path.realpath(target)]) == cwd
    except (OSError, TypeError, ValueError):
        return None
    desk = a.menu_desk
    for pause in (0, .12, .25):
        await asyncio.sleep(pause)
        if withdraw.done():
            return answer
        seen = await capture(desk)
        if seen and seen[0]:
            break
    if not seen or not seen[0] or seen[0].get('path') != path:
        # No decision: Claude keeps its own prompt open. An unavailable
        # surface is never evidence of consent to an outside read.
        if seen or not inside:
            return None
        return answer
    desk.withdraw()
    result = await choose(desk, seen[0], seen[1], withdraw, hook=True)
    if result in ('key', 'stale'):
        return None  # never answer twice or decide for a different prompt
    if result == 'allow':
        return answer
    receipt['reason'] = 'device' if result == 'deny' else 'unresolved_execution'
    return {'behavior': 'deny'}
