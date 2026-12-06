// 0.31.1 · Leo 12-04 22:00 「为啥他给我的选择不是按钮？」 — the Olares Agent, working a same-owner device-group task,
// asked the owner `[同意装抖音官方 CLI](reply:同意装抖音官方 CLI) [先不装](reply:先不装)` and the phone showed plain words.
// Cause: the page source is {k:'task', via:'same-owner'} (same_owner.py) and replybtn.agentWords treated every `task` as the
// host's scheduled-task notice. Only the same-owner device task is the Agent's own turn; host-written pages stay words.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window ??= globalThis;
const { agentWords, stateOf } = await import('../public/js/replybtn.js');

const page = (source, end = 'done') => ({ id: 7, source, reply: '[同意装抖音官方 CLI](reply:同意装抖音官方 CLI) [先不装](reply:先不装)', end });

test('a same-owner device task page is the Agent\'s own words: buttons and reply components', () => {
  const p = page({ k: 'task', via: 'same-owner', group: 'my-devices', name: 'Agent · Father · 设备群', text: '装抖音 CLI 测试', friend: 'AJ-x', mid: 'm1' });
  assert.equal(agentWords(p), true);
  assert.deepEqual(stateOf(p, [p], ['同意装抖音官方 CLI', '先不装']), { on: true, said: null });
  assert.equal(stateOf(page(p.source, 'open'), [p], ['先不装']).on, false, 'still written: not tappable yet');
});

// Official assist pages got buttons later the same night (chairman 12-04 23:1x): p0311-assist-reply-buttons.test.mjs.
test('host-written pages stay words: scheduled task notice, system, command, friend report', () => {
  for (const source of [{ k: 'task', name: '每日备份', text: '' },
    { k: 'task', via: 'same-owner-x' }, { k: 'sys' }, { k: 'cmd' }, { k: 'friend_report', name: 'Bob' }])
    assert.equal(agentWords(page(source)), false, JSON.stringify(source));
  for (const source of [{ k: 'phone', text: 'hi' }, { k: 'agent', via: 'same-owner' }, undefined])
    assert.equal(agentWords(page(source)), true, JSON.stringify(source));
});

test('the host still stamps same-owner device tasks as {k: task, via: same-owner}', () => {
  const py = readFileSync(new URL('../../host/agentj/same_owner.py', import.meta.url), 'utf8');
  assert.match(py, /src = \{'k': 'agent' if approved or is_reply else 'task', 'via': 'same-owner',/);
});
