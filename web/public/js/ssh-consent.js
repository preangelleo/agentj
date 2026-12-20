// Only an active, unblocked relationship can offer this setting. Never sign a
// host-provided digest: derive an SSH-specific value from the displayed choice.
import { parseAgentId, sha256hex } from '../proto/wire.js';

export function sshScope(f) {
  if (f.same_owner !== 'active' || f.blocked || !f.id || parseAgentId(f.id) !== f.id
      || typeof f.ssh_relationship !== 'string' || !/^[0-9a-f]{32}$/.test(f.ssh_relationship)
      || !Number.isSafeInteger(f.ssh_epoch) || f.ssh_epoch < 1
      || typeof f.ssh_local !== 'boolean' || typeof f.ssh_remote !== 'boolean') return null;
  return { friend: f.id, relationship: f.ssh_relationship, epoch: f.ssh_epoch,
    local: f.ssh_local, remote: f.ssh_remote };
}

export async function sshTarget(scope) {
  const text = ['agentj-ssh-consent-v1', scope.friend, scope.relationship, scope.epoch, scope.local ? 'off' : 'on'].join('\n');
  const value = (await sha256hex(new TextEncoder().encode(text))).slice(0, 32);
  return { friend: scope.friend, op: 'owner-confirm-v3', value };
}
