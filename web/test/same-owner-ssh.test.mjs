import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { sshScope, sshTarget } from '../public/js/ssh-consent.js';

const record = { id: 'AJ-0000-0000-0000-0000', same_owner: 'active', blocked: false,
  ssh_relationship: 'a'.repeat(32), ssh_epoch: 1, ssh_local: false, ssh_remote: false };

test('ordinary, inactive, legacy and malformed records cannot offer SSH consent', () => {
  for (const change of [{ same_owner: 'none' }, { same_owner: 'pending' }, { blocked: true },
    { id: record.id + '\n' }, { ssh_epoch: undefined }, { ssh_epoch: 0 }, { ssh_epoch: true },
    { ssh_epoch: 1e18 }, { ssh_relationship: 'z'.repeat(32) }, { ssh_relationship: [record.ssh_relationship] },
    { ssh_local: 'off' }, { ssh_remote: undefined }]) assert.equal(sshScope({ ...record, ...change }), null);
});

test('SSH consent is calculated locally and binds peer, relationship, revision and the exact choice', async () => {
  const scope = sshScope({ ...record, ssh_challenge: '1'.repeat(32) });
  const on = await sshTarget(scope);
  const expected = createHash('sha256').update(`agentj-ssh-consent-v1\n${record.id}\n${record.ssh_relationship}\n1\non`).digest('hex').slice(0, 32);
  assert.deepEqual(on, { friend: record.id, op: 'owner-confirm-v3', value: expected });
  for (const change of [{ friend: 'AJ-FRGG-6PG6-V1WK-AAQA' }, { epoch: 2 }, { local: true }, { relationship: 'b'.repeat(32) }])
    assert.notEqual((await sshTarget({ ...scope, ...change })).value, on.value);
});
