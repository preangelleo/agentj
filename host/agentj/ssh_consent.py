"""Optional bilateral SSH permission on a UV-confirmed Same owner relationship.

One signed Friends edit per side. An edit has a separate digest domain from the
pairing itself. PeerNet conveys the proof; neither a peer flag nor a local CLI
can opt in. Keep the last OFF proof too, to reject replay of an earlier ON.
"""
from __future__ import annotations

import hashlib
import time

from . import controls, owner_grant, wire


def _digest(*parts):
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()[:32]


def _target(fid, relation, epoch, on):
    return {'friend': fid, 'op': 'owner-confirm-v3',
            'value': _digest('agentj-ssh-consent-v1', fid, relation, str(epoch), 'on' if on else 'off')}


def _relation(owner, fid):
    r = owner.row(fid)
    if (r.get('roster_v') == 3 and r.get('remote_roster_v') == 3 and r.get('verified')
            and owner.active(fid)):
        return r['verified']
    return None


def _matches(owner, fid, item, relation, *, remote):
    if (not isinstance(item, dict) or set(item) != {'relation', 'epoch', 'on', 'proof'}
            or item['relation'] != relation or type(item['on']) is not bool
            or type(item['epoch']) is not int or not 0 < item['epoch'] < 2**53 - 1):
        return False
    p = item['proof']
    if (not isinstance(p, dict) or set(p) != {'channel', 'device', 'pub', 'n', 'ts', 'sig', 'fa'}
            or type(p['ts']) is not int or not isinstance(p['fa'], dict)
            or set(p['fa']) != {'id', 'cd', 'ad', 'sig'}
            or not all(isinstance(p[k], str) and 0 < len(p[k]) <= 100 for k in ('channel', 'device', 'pub', 'n', 'sig'))):
        return False
    svc = owner.svc
    target = _target(svc.keys.id if remote else fid, relation, item['epoch'], item['on'])
    if not remote:
        return (owner.may_confirm(target, p['device'], p)
                and not owner.round_signer(fid, p['device'], p, target)
                and (owner.v4(fid) or owner.row(fid).get('pub') == p['pub']))
    roots = [e for e in owner.plan_roster(fid) if e.get('sign_pub') == p['pub'] and e.get('dev') == p['device']]
    row = owner.row(fid)
    if (len(roots) != 1 or not owner_grant.binding_ok(roots[0])
            or roots[0] not in row.get('remote_roster', [])
            or (not owner.v4(fid) and row.get('remote_pub') != p['pub'])):
        return False
    try:
        return (controls.verify(wire.unb64u(p['pub']), wire.unb64u(p['sig']), p['channel'], p['device'],
                                'fr_set', p['n'], p['ts'], controls.object_digest('fr_set', target))
                and owner.uv_proof(p, target, roots[0]))
    except (ValueError, TypeError):
        return False


def _last(row, key, relation):
    item = row.get(key)
    return item if isinstance(item, dict) and item.get('relation') == relation else {}


def info(owner, fid):
    relation = _relation(owner, fid)
    if not relation:
        return {}
    row = owner.row(fid)
    local = _last(row, 'ssh_local', relation)
    peer = _last(row, 'ssh_remote', relation)
    return {'ssh_relationship': relation, 'ssh_epoch': local.get('epoch', 0) + 1,
            'ssh_local': local.get('on') is True and _matches(owner, fid, local, relation, remote=False),
            'ssh_remote': peer.get('on') is True and _matches(owner, fid, peer, relation, remote=True)}


def scope(owner, fid):
    """Revalidate *both* signing roots at use. A new enable yields a new installation scope."""
    view = info(owner, fid)
    if not view.get('ssh_local') or not view['ssh_remote'] or owner.svc.host.stopped():
        return None
    row = owner.row(fid)
    ends = sorted((f"{owner.svc.keys.id}:{row['ssh_local']['epoch']}", f"{fid}:{row['ssh_remote']['epoch']}"))
    return _digest('agentj-ssh-install-v1', view['ssh_relationship'], *ends)


def edit(owner, fid, target, proof):
    view = info(owner, fid)
    if not view:
        return False, 'expired', fid
    relation, epoch, on = view['ssh_relationship'], view['ssh_epoch'], not view['ssh_local']
    if target != _target(fid, relation, epoch, on):
        return False, 'expired', fid
    if on and owner.svc.host.stopped():
        return False, 'stopped', fid
    if not isinstance(proof.get('fa'), dict):
        return False, 'passkey_required', fid
    # Keep only the assertion and control fields that both hosts verify.
    fa = {k: proof['fa'].get(k) for k in ('id', 'cd', 'ad', 'sig')}
    item = {'relation': relation, 'epoch': epoch, 'on': on, 'proof': {**proof, 'fa': fa}}
    if not _matches(owner, fid, item, relation, remote=False):
        return False, 'roster_binding_required', fid
    with owner.svc.store._edit('same-owner.json', {}) as rows:
        row = rows.get(fid, {})
        if (_relation(owner, fid) != relation
                or _last(row, 'ssh_local', relation).get('epoch', 0) + 1 != epoch):
            return False, 'expired', fid
        row['ssh_local'] = item
        row.pop('ssh_ack', None)
    owner.svc.log('ssh_consent', result='enabled' if on else 'disabled', device=proof['device'], id=fid)
    _send(owner, fid, item)
    return True, None, fid


def receive(owner, fid, obj):
    relation = _relation(owner, fid)
    epoch = obj.get('epoch')
    if not relation or relation != obj.get('relation') or type(epoch) is not int or epoch < 1:
        return
    svc = owner.svc
    row = owner.row(fid)
    if obj['t'] == 'ssh_consent_ack':
        if _last(row, 'ssh_local', relation).get('epoch') == epoch and row.get('ssh_ack') != epoch:
            with svc.store._edit('same-owner.json', {}) as rows:
                rows[fid]['ssh_ack'] = epoch
        return
    last = _last(row, 'ssh_remote', relation).get('epoch', 0)
    if epoch < last:
        return
    if epoch > last:
        item = {k: obj.get(k) for k in ('relation', 'epoch', 'on', 'proof')}
        if not _matches(owner, fid, item, relation, remote=True):
            return
        with svc.store._edit('same-owner.json', {}) as rows:
            rows[fid]['ssh_remote'] = item
        svc.log('ssh_consent', result='peer_enabled' if item['on'] else 'peer_disabled', id=fid)
        svc.changed(fid)
    svc._send(fid, {'t': 'ssh_consent_ack', 'relation': relation, 'epoch': epoch})


def _send(owner, fid, item):
    if owner.svc._send(fid, {'t': 'ssh_consent', **item}):
        owner.ssh_sent[fid] = time.monotonic()


def retry(owner, fid, row):
    item = row.get('ssh_local')
    if (not isinstance(item, dict) or item.get('epoch') == row.get('ssh_ack')
            or time.monotonic() - owner.ssh_sent.get(fid, -60) < 60
            or not item.get('relation') or _relation(owner, fid) != item['relation']
            or not _matches(owner, fid, item, item['relation'], remote=False)):
        return
    net = owner.svc.net
    if net and not any(r.get('peer') == fid and r.get('t') == 'ssh_consent' and r.get('state') == 'pending'
                       for r in net.outbox_rows()):
        _send(owner, fid, item)
