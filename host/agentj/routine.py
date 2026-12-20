"""Owner routines for main-agent deliveries. Scope comparisons belong to the model.

Only adapters mint a Turn. Neither a message body nor the ask client supplies
the source. A saved scope is a signed answer to an ordinary question, never a
credential, payment, or other business approval.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from . import approvals, ask, diskq, host_turns, privacy

# DECISION-vr-remove-interceptor-1220 §②. Resolve names against the local
# registry, pin hook IDs, never match a title, payload, or a name substring.
SEEDS = {
    'grok-lumi-daily': 'Lumi 三推、转帖入队 / Queue Lumi daily picks and reposts',
    'gpt-dots': '处理 gpt-dots 通知，核对任务结果 / Check gpt-dots job results',
    'automation-failure': '核对自动化失败报告并跟进 / Review and follow up failed jobs',
    'automation-report': '核对并汇总自动化回执 / Review and summarize automation reports',
    'agentj-digest': '整理并汇报每日摘要 / Prepare and report the daily digest',
    'ai-lab-watch': '整理并汇报 AI Lab 监测结果 / Summarize AI Lab updates',
    'dispatch-ceo': '核对派单完成通知及报告 / Check dispatch completion reports',
    'busy run': '核对后台任务完成通知及报告 / Check background completion reports',
    'inspect': '核对验收完成通知及报告 / Check inspection results',
}
WEBHOOKS = ('grok-lumi-daily', 'gpt-dots', 'automation-failure', 'automation-report')
AUTOMATIONS = ('agentj-digest', 'ai-lab-watch', 'automation-failure', 'automation-report')
COMPLETIONS = ('dispatch-ceo', 'busy run', 'inspect')
QUOTE = '如果它本身是属于已经注册的 Routine job，那肯定连问都不用问，直接执行就好了'
LABELS = {'zh': ['执行一次', '执行并登记为 Routine'], 'en': ['Run once', 'Run and save Routine']}


def _path(host):
    return Path(host.st.root) / 'routines.json'


def _read(host):
    try:
        doc = json.loads(_path(host).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'version': 1, 'hooks': {}, 'entries': []}
    if (not isinstance(doc, dict) or doc.get('version') != 1 or not isinstance(doc.get('hooks'), dict)
            or not isinstance(doc.get('entries'), list)):
        raise ValueError('invalid routine registry')
    return doc


def _save(host, doc):
    diskq.write(_path(host), json.dumps(doc, ensure_ascii=False).encode())


def _question(source, scope, lang):
    label = '来源' if lang == 'zh' else 'Source'
    action = '动作范围' if lang == 'zh' else 'Action scope'
    return ask.build(dict(header='Routine', question=f'{label} · {source}\n{action} · {scope}',
                          options=LABELS[lang], other=False), lang)


def _approved(host, row):
    proof = row['proof']
    card, _ = _question(row['source'], row['scope'], row['lang'])
    return (row['quote'] == LABELS[row['lang']][1] and row['registered_at'] == proof['ts']
            and proof['kind'] == 'question' and proof['channel'] == host.channel
            and proof['decision'] == 'answer' and proof['picks'] == '2'
            and proof['q_sha256'] == approvals.question_digest(card)
            and approvals.check_record(host.st, proof) == 'ok')


def entries(host, source):
    """Return signed scopes for one source plus its local pre-registration."""
    doc = _read(host)
    kind, ident = source.split(':', 1)
    name = ident
    if kind == 'webhook':
        hook = host.hooks.store.get(ident)
        if not hook or hook['state'] != 'active' or not hook.get('enabled', True):
            return []
        name = hook['name'] if doc['hooks'].get(hook['name']) == ident else None
    rows = []
    if name in {'webhook': WEBHOOKS, 'automation': AUTOMATIONS, 'completion': COMPLETIONS}.get(kind, ()):
        rows.append(dict(source=source, scope=SEEDS[name], registered_at='2026-12-20', quote=QUOTE))
    for row in doc['entries']:
        if isinstance(row, dict) and row.get('source') == source and _approved(host, row):
            rows.append(row)
    return rows


@dataclass(frozen=True)
class Turn:
    source: str
    scopes: tuple[str, ...]


def attach(host, send, kind, ident):
    """Bind only host-issued identifiers before queueing the Send."""
    send.routine = Turn(f'{kind}:{ident}', ())


def begin(host, send):
    """Resolve at dequeue, including changes to pairings while waiting."""
    turn = getattr(send, 'routine', None)
    if type(turn) is not Turn:
        return
    prior = getattr(send, '_routine_prompt', '')
    if prior:
        send.text = send.text.removeprefix(prior)
        send._routine_prompt = ''
    scopes = ()
    try:
        if current(host) is turn:
            scopes = tuple(row['scope'] for row in entries(host, turn.source))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        host.st.log('routine_registry_unavailable')
    send.routine = Turn(turn.source, scopes)
    if scopes:
        en = getattr(host, 'lang', 'zh') == 'en'
        hint = ('Routine · carry out only matching actions without asking' if en else
                'Routine · 仅以下范围内同类动作直接办理，超范围按新动作判断')
        send._routine_prompt = hint + '\n' + '\n'.join('- ' + scope for scope in scopes) + '\n'
        send.text = send._routine_prompt + send.text


def webhook(service, send, hid, src):
    trigger = (src or {}).get('trigger')
    if trigger != {'kind': 'webhook', 'ref': hid, 'reason': 'event'}:
        return
    hook = service.store.get(hid)
    if not hook or hook['state'] != 'active':
        return
    attach(service.host, send, 'webhook', hid)


def seed_hooks(service):
    # Snapshot once, before accepting traffic. A future hook with the same
    # name cannot claim an existing scope, even after revocation or restart.
    try:
        doc = _read(service.host)
        if doc.get('initialized'):
            return
        for name in WEBHOOKS:
            hook = service.store.find(name)
            if (hook and hook['name'] == name and hook['state'] == 'active'
                    and hook.get('enabled', True) and hook['life'] == 'resident'):
                doc['hooks'][name] = hook['id']
        doc['initialized'] = True
        _save(service.host, doc)
    except (OSError, ValueError):
        service.host.st.log('routine_registry_unavailable')


def caller(host, pid):
    # A previous turn's surviving shell may have the same harness ancestor.
    from .core import process_evidence
    stamp = getattr(host, '_turn_started', None)
    if not stamp or stamp[0] is not getattr(host, '_turn_send', None) or stamp[-1]:
        return False
    roots = host._agent_pids()
    for _ in range(32):
        row = process_evidence.row(pid)
        if not row or row[1] < stamp[1]:
            return False
        pid = row[0]
        if pid in roots:
            return True
    return False


def live(host, send, turn):
    kind, ident = turn.source.split(':', 1)
    if kind == 'webhook':
        hook = host.hooks.store.get(ident)
        return (send.hook_notice == ident and hook and hook['state'] == 'active'
                and hook.get('enabled', True))
    if kind == 'automation':
        from . import notify
        return (send.auto_notify == ident and (getattr(send, 'routine_digest', False) or
                (notify.enabled(host.preferences) and notify.switch(host.preferences, ident) is True)))
    if kind == 'friend':
        from . import friend_handoff, provenance, same_owner
        if type(send) is same_owner.ForwardSend:
            return (send.approved and send.owner is host.peers.same_owner and send.fid == ident
                    and type(send.source) is provenance.HostFriend and send.delivery_allowed())
        row = friend_handoff.current(host, host.agent, host.peers)
        return row and row['fid'] == ident and host.peers.store.on
    if kind == 'email':
        from . import mail
        cfg = mail.read_config(host.st)
        return (cfg['enabled'] and cfg.get('auth_servid') and cfg.get('auth') != 'off'
                and mail.allow_row(cfg['allow'], ident))
    return kind == 'completion'


def current(host):
    send = host_turns._main_send(host)
    turn = getattr(send, 'routine', None)
    if (type(turn) is Turn and getattr(host, '_turn_send', None) is send
            and host.cur_turn == send.turn and not host.stopped()):
        try:
            if live(host, send, turn):
                return turn
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return None
    return None


def prepare(host, scope):
    turn = current(host)
    if (turn is None or not isinstance(scope, str) or not 1 <= len(scope.strip()) <= 240
            or not scope.isprintable() or privacy.owner_text(scope) != scope or privacy.secret_at(scope)):
        raise ask.AskError('需要当前来信和不含凭据的具体范围 / current delivery and non-secret scope required')
    lang = 'en' if host.lang == 'en' else 'zh'
    scope = scope.strip()
    try:
        if any(r['scope'] == scope for r in entries(host, turn.source)):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ask.AskError('Routine registry unavailable') from None
    card, meta = _question(turn.source, scope, lang)
    return card, meta, turn, scope, lang


async def question(host, prepared, receipt):
    card, _, turn, scope, lang = prepared
    decision, picks = await host.question(card, keep=True, meta=receipt, choices_only=True)
    if decision != 'answer':
        return decision, picks
    if picks not in ([[1]], [[2]]) or current(host) is not turn:
        return 'gone', None
    if approvals.check_record(host.st, receipt['proof']) != 'ok':
        return 'gone', None
    if picks == [[2]]:
        try:
            doc = _read(host)
            row = dict(source=turn.source, scope=scope, lang=lang, registered_at=receipt['proof']['ts'],
                       quote=LABELS[lang][1], proof=receipt['proof'])
            if not _approved(host, row):
                return 'gone', None
            if not any(r['scope'] == scope for r in entries(host, turn.source)):
                doc['entries'].append(row)
                _save(host, doc)
            host.st.log('routine_registered', id=receipt['id'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            host.st.log('routine_registration_failed')
            return 'gone', None
    return decision, picks
