"""Native choices. Only an index on the signed question maps back to a native value."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from . import approval_offlist, approvals, card_turn, privacy


def owner(agent):
    host = getattr(agent, 'host', None)
    return (host is not None and getattr(host, 'agent', None) is agent and not getattr(agent, 'research', False)
            and not getattr(agent, 'cfg', {}).get('_workflow_ceo') and approval_offlist.source(host)['trust'] == 'owner')


def display(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


# Protect short JSON credentials and query arguments that owner-mode link
# rendering intentionally preserves in ordinary chat. Never echo their values.
_PRIVATE = re.compile(
    r"""(?ix)(?:^|[?&;\s,{\[\x22'])(?:[a-z0-9_-]*[_-])?"""
    r"""(?:token|secret|password|passwd|api[_-]?key|access[_-]?token|authorization|cookie|signature|sig)"""
    r"""[\x22']?\s*[:=]\s*[^\s,}\]]+"""
)


def safe_text(text):
    if _PRIVATE.search(text.replace(chr(92), '')) or privacy.secret_at(text, {'agentj_access_code'}):
        return '[redacted]'
    masked, hits = privacy.redact_with_report(text, owner=True)
    return masked if set(hits) - {'home_path'} else text


def safe_card(card):
    text = display(card)
    return not privacy.credentials(text) and safe_text(text) == text


def fallback(agent, text):
    """No key binding when the signed card cannot represent a native prompt."""
    agent.local_only(safe_text(text))


async def choose(agent, gone, title, body, rows, *, guards=None):
    """rows are (label, description, opaque native response). Never infer a choice from text."""
    host = agent.host
    if not owner(agent) or (gone is not None and gone.done()):
        return None
    original = deepcopy(rows)
    text = '\n'.join(s for s in [title, body, *(l + (' ' + d if d else '') for l, d, _ in original)] if s)
    card = approvals.norm_questions([dict(header='', question=title,
                options=[dict(label=l, description=d) for l, d, _ in original])])
    if not card or len(body) > 8000 or privacy.credentials(text) or safe_text(text) != text or any(
            ord(c) < 32 and c not in '\n\t' for c in body):
        fallback(agent, text)
        return None
    # The client renders q as its heading and h as preformatted detail.
    # Both are covered by question_digest, including long commands and paths.
    card[0]['h'] = body
    issued = card_turn.capture(host, harness=True)
    revoked = card_turn.revocations(host)
    signers = {d: host.st.sign_key(d) for d in host._approvers()}
    meta = {}
    result, picks = await host.question(card, gone=gone, native_menu=True, meta=meta)
    device = meta.get('device')
    def live():
        return ((gone is None or not gone.done()) and owner(agent) and card_turn.live(host, issued)
                and card_turn.revocations(host) == revoked and signers.get(device)
                and host.st.sign_key(device) == signers[device])

    if (result != 'answer' or not approvals.check_picks(card, picks)
            or not isinstance(picks[0], list) or len(picks[0]) != 1 or not live()):
        return None
    if guards is not None:
        guards.append(live)
    return original[picks[0][0] - 1][2]


def codex_rows(p, yes, no):
    if 'permissions' in yes:
        return [('turn', '', yes), ('session', '', {**yes, 'scope': 'session'}), ('decline', '', no)]
    if 'action' in yes:
        return [(s, '', {**(yes if s == 'accept' else no), 'action': s}) for s in ('accept', 'decline', 'cancel')]
    values = p.get('availableDecisions')
    if values is None:
        values = ['accept', 'acceptForSession']
        if p.get('proposedExecpolicyAmendment'):
            values.append({'acceptWithExecpolicyAmendment': {'execpolicy_amendment': p['proposedExecpolicyAmendment']}})
        for rule in p.get('proposedNetworkPolicyAmendments') or []:
            values.append({'applyNetworkPolicyAmendment': {'network_policy_amendment': rule}})
        values.extend(['decline', 'cancel'])
    rows = []
    for value in values:
        label, detail = display(value), ''
        if isinstance(value, dict) and len(value) == 1:
            label, arg = next(iter(value.items()))
            detail = display(arg)
        rows.append((label, detail, {'decision': value}))
    # Different amendments can share a protocol name. Keep each opaque decision intact.
    return [(display(v['decision']), '', v) if sum(label == l for l, _, _ in rows) > 1
            else (label, detail, v) for label, detail, v in rows]


async def codex_choice(agent, gone, method, p, target, yes, no, *, guards=None):
    if method == 'item/permissions/requestApproval' and p.get('permissions') != yes['permissions']:
        fallback(agent, display(p) + '\nturn\nsession\ndecline')
        return None
    primary = {'item/commandExecution/requestApproval': p.get('command') or p.get('commandActions'),
               'item/permissions/requestApproval': p.get('permissions'),
               'item/fileChange/requestApproval': p.get('changes')}.get(method)
    parts = [primary or target, p.get('cwd'),
             p.get('grantRoot'), p.get('networkApprovalContext'), p.get('additionalPermissions')]
    title = '\n'.join(filter(None, (p.get('title') or method, p.get('reason'), p.get('message'))))
    return await choose(agent, gone, title, '\n'.join(display(v) for v in parts if v),
                        codex_rows(p, yes, no), guards=guards)


async def claude_choice(host, tool, inp, gone, answer, suggestions=None):
    if answer.get('behavior') != 'allow' or not owner(host.agent):
        return answer
    deny = {'behavior': 'deny', 'message': 'Permission denied'}
    rows = [('allow', '', answer)]
    for rule in suggestions or []:
        if isinstance(rule, dict):
            rows.append((display(rule), '', {**answer, 'updatedPermissions': [rule]}))
    rows.append(('deny', '', deny))
    return await choose(host.agent, gone, tool, display(inp), rows) or deny


def patch_operands(changes):
    """Provide every native source and destination to the existing apply_patch UV parser."""
    if not isinstance(changes, list) or not changes:
        return None
    headers = []
    for change in changes:
        if not isinstance(change, dict):
            return None
        kind = change.get('kind')
        action = kind.get('type') if isinstance(kind, dict) else kind
        label = {'add': 'Add File', 'delete': 'Delete File', 'update': 'Update File'}.get(action) if isinstance(action, str) else None
        if not label:
            return None
        for field in [change, kind] if isinstance(kind, dict) else [change]:
            for k in ('path', 'move_path', 'movePath'):
                if k == 'path' and field is not change:
                    continue
                target = field.get(k)
                if k != 'path' and target is None:
                    continue
                if (not isinstance(target, str) or not target.strip() or target.strip() != target
                        or any(ord(c) < 32 for c in target)):
                    return None
                headers.append(f"*** {label if k == 'path' else 'Move to'}: {target}")
    return {'patch': '\n'.join(['*** Begin Patch', *headers, '*** End Patch'])}
