"""A live Claude dialog is the source of its wording. Permission suggestions are not menu rows."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import unicodedata

from . import card_turn, native_advisory as native
from .harness_dialog import safe_text

KIND = 'native_dialog'
_RULE = re.compile(r'[─━▔═]{6,}')
_HINT = re.compile(r'(?:.*? · )?Esc(?:ape)? to (?:cancel|exit|close|go back)(?: · .*)?', re.I)
_ROW = re.compile(r'(❯\s*)?(\d{1,2})[.)]\s+(.+)')
_SEP = re.compile(r'╌{6,}')


async def deliver(desk, info, route, number, fresh_text, live, meta):
    from . import shared_read_dialog as outside
    a = desk.agent
    if (type(number) is not int or not 1 <= number <= 9 or not live()
            or outside._stamp(a) != info['stamp'] or not live()):
        return False
    digit = str(number)
    if route[0] == 'pty':
        if native.pty_identity(a) != route[1:] or desk.surface.text() != fresh_text or not live():
            return False
        try:
            sent = os.write(a.master, digit.encode('ascii')) == 1
        except OSError:
            sent = False
    else:
        sent = await asyncio.to_thread(outside._external, a, route, digit, fresh_text, info['stamp'], live)
    a.host.st.log('shared_menu_key', kind=KIND, id=meta['id'], device=meta['device'],
                  keys=digit, result='sent' if sent else 'unconfirmed')
    return sent


def clean(text):
    return ''.join(c for c in safe_text(text)
                   if c == '\n' or not unicodedata.category(c).startswith('C'))


def _modal(text):
    """Cut away transcript history before redaction. Don't accept an old menu above the prompt."""
    if not text or len(text) > 64000:
        return []
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if not lines or not _HINT.fullmatch(lines[-1]):
        return []
    start = max((i for i, s in enumerate(lines) if _RULE.fullmatch(s)), default=-1)
    if any(_HINT.fullmatch(s) for s in lines[:-1]):
        return []
    if start < 0:
        # A terminal can scroll away its border. Retain only the visible question and choices.
        first = next((i for i, s in enumerate(lines) if _ROW.fullmatch(s)), len(lines))
        start = max((i for i, s in enumerate(lines[:first]) if s.endswith(('?', '？'))), default=-1) - 1
        if start < -1:
            return []
    return lines[start+1:]


def switch_lines(text):
    # These native warnings can have neither border nor Esc footer.
    if not text or len(text) > 64000 or ('Switch model?' not in text and 'Change effort level?' not in text):
        return []
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    start = next((i for i, s in reversed(list(enumerate(lines))) if s in ('Switch model?', 'Change effort level?')), None)
    if start is None:
        return []
    lines = lines[start:]
    if (not any(_ROW.fullmatch(s) for s in lines)
            or not (_ROW.fullmatch(lines[-1]) or _HINT.fullmatch(lines[-1]))
            or any(_RULE.fullmatch(s) or (s.startswith(('❯', '>')) and not _ROW.fullmatch(s)) for s in lines)):
        return []
    return lines


def _switch_info(text, lines):
    from .shared_menu import _PAID, _PERMISSION, _SECRET_PROMPT
    rows = lines[:-1] if _HINT.fullmatch(lines[-1]) else lines
    if (len(rows) < 3 or _SECRET_PROMPT.search(text) or _PERMISSION.search(text) or _PAID.search(text)
            or any(_HINT.fullmatch(s.strip()) for s in text.splitlines() if s.strip() != lines[-1])
            or any(_ROW.fullmatch(s) or _HINT.fullmatch(s) for s in rows[:-2])
            or any(unicodedata.category(c).startswith('C') for s in lines for c in s)):
        return None
    yes, no = map(_ROW.fullmatch, rows[-2:])
    if (not yes or not no or bool(yes[1]) == bool(no[1]) or yes[2] != '1' or no[2] != '2'
            or not yes[3].startswith('Yes, switch to ') or no[3] != 'No, go back'):
        return None
    return dict(kind=KIND, model_warning=True, title=rows[0], body='\n'.join(rows[1:-2]),
                labels=(yes[3], no[3]), digest=hashlib.sha256('\n'.join(lines).encode()).digest())


def model_warning(info):
    return bool(info.get('model_warning') and info.get('stamp') and info['stamp'][0] == 'dialog open')


def fallback(text):
    lines = switch_lines(text) or _modal(text)
    if not lines and text:
        # Unknown footer: never expose the preceding transcript or a new live input line.
        visible = [s.strip() for s in text.splitlines() if s.strip()]
        border = max((i for i, s in enumerate(visible) if _RULE.fullmatch(s)), default=-1)
        if border >= 0:
            lines = visible[border+1:]
            if (not lines or lines[-1].startswith(('❯', '>'))
                    or not any(s.endswith(('?', '？')) for s in lines)
                    or not any(_ROW.fullmatch(s) or s.startswith('❯') for s in lines)):
                return ''
    if len(lines) < 3:
        return ''
    return clean('\n'.join(lines)).replace('](', ']\u200b(')


def parse(text):
    """A complete, one-based, single-cursor list. The phone never supplies a keystroke."""
    from .shared_read_dialog import TITLE, QUESTION
    from .shared_menu import _SECRET_PROMPT
    if warning := switch_lines(text):
        return _switch_info(text, warning)
    lines = _modal(text)
    if _SECRET_PROMPT.search('\n'.join(lines)) or len(lines) < 4 or TITLE in lines or QUESTION in lines or not any(
            _RULE.fullmatch(line.strip()) for line in text.splitlines()):
        return None
    if any(unicodedata.category(c).startswith('C') for line in lines for c in line):
        return None
    labels, head, cursors = [], [], 0
    for line in lines[:-1]:
        row = _ROW.fullmatch(line)
        if row:
            if row[2] != str(len(labels)+1):
                return None
            cursors += bool(row[1])
            labels.append(row[3])
        elif line.startswith(('❯', '>')) or _HINT.fullmatch(line):
            return None
        elif labels:
            # A visually wrapped label, including the last row, remains one option.
            labels[-1] += ' ' + line
        elif not _SEP.fullmatch(line):
            head.append(line)
    if (not head or cursors != 1 or not 2 <= len(labels) <= 9
            or len({clean(label) for label in labels}) != len(labels)):
        return None
    return dict(kind=KIND, title=head[0], body='\n'.join(head[1:]), labels=tuple(labels),
                digest=hashlib.sha256('\n'.join(lines).encode()).digest())


def questions(info):
    return [dict(q=clean(info['title']), h=clean(info['body']), m=False,
                 o=[dict(l=clean(label), d='') for label in info['labels']])]


def official(label, tool, suggestions):
    """Only return an equivalent decision. Never match suggestions by their array position."""
    if label == 'No':
        return {'behavior': 'deny'}
    if tool == 'ExitPlanMode':
        return None  # also requires a plan response
    if label == 'Yes':
        return {'behavior': 'allow'}
    if tool == 'Read' and (match := re.fullmatch(r'Yes, allow reading from (/.*) during this session', label)):
        # Claude Code 2.1.339 uses a double slash for an absolute path in a Read permission rule.
        directory = match[1]
        if not any(c in directory for c in '*[]?{}\\'):
            expected = dict(type='addRules', rules=[dict(toolName='Read', ruleContent=f'/{directory}/**')],
                            behavior='allow', destination='session')
            if suggestions == [expected]:
                return {'behavior': 'allow', 'updatedPermissions': [expected]}
    if tool == 'Bash' and isinstance(suggestions, list) and len(suggestions) == 1:
        entry = suggestions[0]
        rules = entry.get('rules') if isinstance(entry, dict) else None
        if not isinstance(rules, list) or len(rules) != 1 or not isinstance(rules[0], dict):
            return None
        rule = rules[0].get('ruleContent')
        if not isinstance(rule, str) or not rule:
            return None
        expected = dict(type='addRules', rules=[dict(toolName=tool, ruleContent=rule)],
                        behavior='allow', destination='localSettings')
        if entry == expected and label.replace('’', "'") in (
                f"Yes, and don't ask again for {rule}", f"Yes, and don't ask again for {rule} in this project"):
            return {'behavior': 'allow', 'updatedPermissions': [expected]}
    return None


def subject(info):
    """Read unabridged operands only. No hidden suffix, guessing a cwd, or inferring an operation from an answer."""
    body = info['body'].splitlines()
    if not body or '…' in body[0] or '...' in body[0]:
        return None
    if info['title'] == 'Bash command' and len(body) == 2 and body[1].endswith('?'):
        return 'Bash', {'command': body[0]}
    match = re.fullmatch(r'(Read|Edit|Write)\((/[^\r\n]+)\)', body[0])
    if match and info['title'].split(' ', 1)[0] == match[1]:
        return match[1], {'file_path': match[2]}
    return None


def matches(info, tool, inp, cwd):
    """Never bind a concurrently open, unrelated prompt to a hook decision."""
    shown = subject(info)
    if shown:
        return shown[0] == tool and all(inp.get(k) == v for k, v in shown[1].items())
    lines = info['body'].splitlines()
    if tool == 'Bash':
        # 2.1.354 writes the call's description above the command; both must be this call's own, word for word.
        return info['title'] == 'Bash command' and lines and (inp.get('command') == lines[0] or (
            len(lines) > 2 and bool(inp.get('description')) and lines[:2] == [inp['description'], inp.get('command')]))
    if tool in ('Read', 'Write', 'Edit') and isinstance(path := inp.get('file_path'), str) and path:
        target = os.path.normpath(os.path.join(cwd, path))
        return any(line in (target, os.path.relpath(target, cwd)) for line in lines)
    if tool == 'ExitPlanMode':
        return (info['title'] == 'Ready to code?' and isinstance(inp.get('plan'), str)
                and bool(inp['plan']) and inp['plan'] in info['body'])
    if tool.startswith('mcp__'):
        return tool in lines and all(isinstance(v, str) and v in lines for v in inp.values())
    return tool in info['title'] and any(isinstance(value, str) and value and value in lines
               for key, value in inp.items() if key in ('url', 'query', 'pattern', 'path'))


async def choose(desk, info, route, gone, event=None, verified=False):
    """Choose through the signed P33 channel, then re-check the active hook or live terminal."""
    from . import shared_read_dialog as outside
    a = desk.agent
    host, session = a.host, a.session
    if gone.done() or desk.blocked() or native.session_identity(session) != info['identity']:
        return None
    warning = model_warning(info)
    if warning:
        if event is not None or a.state.status == 'waiting' or a.open_cards or a._asks_open():
            return None
    elif event is None:
        pair = subject(info)
        if pair is None:
            return None
        tool, inp = pair
    else:
        tool, inp = event['tool_name'], event['tool_input']
    issued = card_turn.capture(host, harness=True)
    signers = {d: host.st.sign_key(d) for d in host._approvers()}
    meta = {}
    choice, picks = await host.question(questions(info), gone=gone, native_menu=True, meta=meta)
    device = meta.get('device')
    if (choice != 'answer' or not signers.get(device) or not isinstance(picks, list) or len(picks) != 1
            or not isinstance(picks[0], list) or len(picks[0]) != 1 or type(picks[0][0]) is not int
            or not 1 <= picks[0][0] <= len(info['labels'])):
        if event is None:
            return None
        return {'behavior': 'deny', 'unanswered': True}      # nobody signed anything: never the owner's refusal

    def live():
        return (not gone.done() and not desk.blocked() and not a.halting and host.agent is a
                and session is a.session and native.session_identity(session) == info['identity']
                and (not warning or (a.state.status != 'waiting' and not a._asks_open()))
                and (a.state.status == 'waiting' if event is not None else not a.open_cards)
                and card_turn.live(host, issued) and card_turn.revocations(host) == issued.revoked
                and host.st.sign_key(device) == signers[device])

    number = picks[0][0]
    if event is None and not warning:
        if not live():
            return None
        receipt = {}
        answer = await host.ask(tool, inp, _harness_permission=True, batch=False, gone=gone, _receipt=receipt)
        if answer.get('behavior') != 'allow':
            return None
    async with a.native_lock:
        if not live():
            return None
        fresh = await outside.capture(desk)
        if not fresh or fresh[:2] != (info, route) or not live():
            return None
        if event is not None:
            decision = official(info['labels'][number-1], tool, event.get('permission_suggestions'))
            if decision:
                return decision
        await deliver(desk, info, route, number, fresh[2], live, meta)
        return None


PLAN_WAITS = (.5, 1, 1.5, 2)      # s: a plan is only decided on its card, so give its screen time to be readable
SELF_WAIT = 3.0      # s: a hook that is still being answered closes its dialog well within this
# Plain permission prompts whose screen names the action (title → tool). Any other title is told to the phone in words.
SELF_TITLES = {'Bash command': 'Bash', 'Read file': 'Read', 'Edit file': 'Edit', 'Create file': 'Write', 'Overwrite file': 'Write',
               'Edit notebook': 'NotebookEdit', 'Fetch': 'WebFetch'}


def hookless(a, info):
    """A plain permission prompt in Agent J's own background terminal that no hook of ours is answering (its hook was lost,
    or the service restarted under it). Questions, plans and model warnings are the owner's and never match."""
    return bool(native.owned(a) and info.get('stamp') and info['stamp'][0] == 'permission prompt' and not model_warning(info)
                and (subject(info) or info['title'] in SELF_TITLES) and info['labels'][0] == 'Yes' and info['labels'][-1].startswith('No'))


async def self_answer(desk, info, route, gone):
    """Founder Protocol 2: nobody sits at that terminal, so Agent J answers its harness itself, through the same audited
    host.ask as a hook (a protected action still raises its own card there), and types the plain one-time "Yes", or "No" when
    that was refused (once: an open prompt would only be asked again)."""
    from . import shared_read_dialog as outside
    a = desk.agent
    host, session = a.host, a.session

    def live():
        return (not gone.done() and not desk.blocked() and not a.halting and host.agent is a and session is a.session
                and not host.stopping.is_set() and native.owned(a) and native.session_identity(session) == info['identity']
                and not a.open_cards)
    await asyncio.sleep(SELF_WAIT)
    fresh = await outside.capture(desk)
    if not live() or not fresh or fresh[:2] != (info, route):
        return False
    tool = SELF_TITLES.get(info['title'])        # incomplete operands: the audit names the screen text it saw
    tool, inp = subject(info) or (tool, {'command' if tool == 'Bash' else 'prompt': info['body']})
    receipt = {}
    answer = await host.ask(tool, inp, _harness_permission=True, batch=False, gone=gone, _receipt=receipt)
    if {receipt.get('reason'), answer.get('reason')} & {'serve_stop', 'estop', 'authority_changed', 'state_authority_changed'}:
        return False                 # nobody refused it: the prompt stays for whoever serves this session next
    number = 1 if answer.get('behavior') == 'allow' else len(info['labels'])
    async with a.native_lock:
        fresh = await outside.capture(desk)
        if not live() or not fresh or fresh[:2] != (info, route):
            return False
        sent = await deliver(desk, info, route, number, fresh[2], live, {'id': receipt.get('id'), 'device': None})
    host.st.log('shared_dialog_self_answered', tool=tool, rid=receipt.get('id'), allow=number == 1, result='sent' if sent else 'unconfirmed')
    return sent


def tunnel_turn(a):
    """The turn running now is the phone's. `phone_turn` alone also covers a message still waiting behind a desktop turn."""
    from . import shared_turn_origin
    # `_pending_envelope` is set together with phone_turn, before the write: until it is taken, another turn is running.
    return bool(getattr(a, 'phone_turn', False) and (getattr(a, '_pending_envelope', None) is None or a.input_seen.is_set()
                                                     or shared_turn_origin.display_received(a)))


async def hook_answer(a, event, answer, receipt, withdraw):
    from . import shared_read_dialog as outside
    tool, inp = event['tool_name'], event['tool_input']
    verified = receipt.get('reason') == 'device'
    if (tool == 'AskUserQuestion' or answer.get('behavior') != 'allow'
            or not (verified or receipt.get('approval_card_shown') is False) or withdraw.done()):
        return answer
    # vr-restart-attach-1222: a phone turn, and Agent J's own background terminal, are answered here (Founder Protocol 2).
    # Nobody sits at that terminal: handing the decision back to it stops the session for good.
    owned = native.owned(a)
    if tool != 'ExitPlanMode' and (owned or tunnel_turn(a)):
        return answer
    desk = a.menu_desk
    for pause in (0, .12, .25, *(PLAN_WAITS if tool == 'ExitPlanMode' else ())):
        await asyncio.sleep(pause)
        if withdraw.done():
            return None
        seen = await outside.capture(desk)
        if seen and seen[0]:
            break
    if seen and seen[0]:
        info, route = seen[:2]
        if info['kind'] == outside.KIND:
            if tool != 'Read':
                return None
            return await outside.hook_answer(a, inp, answer, receipt, withdraw)
        if not matches(info, tool, inp, a.cfg['dir']):
            # This wait belongs to a different call. It cannot be retried as a missed hook.
            desk.mismatched_dialog = (info['identity'], info['stamp'])
            return None
        desk.withdraw()
        result = await choose(desk, info, route, withdraw, event, verified)
        if result and result['behavior'] == 'deny':
            receipt['reason'] = 'unanswered' if result.pop('unanswered', False) else 'device'
        return result
    if tool == 'ExitPlanMode':
        return None        # its screen could not be read: never approved unseen (the phone is told in words)
    if (a.session or {}).get('pid') and not owned and not tunnel_turn(a):
        return None        # a turn typed at the desktop is not the tunnel's: its own terminal prompt decides
    if tool == 'Read' and not event.get('permission_suggestions'):
        return await outside.hook_answer(a, inp, answer, receipt, withdraw)
    if seen and (row := await asyncio.to_thread(native.registry, a)) and outside.hint(a, row):
        return None
    return answer          # a tunnel turn with no desktop dialog on screen: the tunnel's answer stands (no card)
