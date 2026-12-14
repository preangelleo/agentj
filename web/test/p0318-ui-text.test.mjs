// 0.31.18 three text-only fixes (no new element): #18 the load card's disk number is labelled busyness, #15 the owner SSH
// confirm review shows `expires` as a local date and time, #16 the approval title cap is a width (Latin text is not cut at
// 19 characters). Node, minimal globals; the page itself is checked by p0318-ui-text.mjs (shots).
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
globalThis.window ??= globalThis;
globalThis.addEventListener ??= () => {};
globalThis.document ??= { documentElement: { lang: 'zh', dataset: {} }, addEventListener() {}, getElementById() { return null; } };
const fmt = (s, v) => String(s).replace(/\{(\w+)\}/g, (m, k) => (v && k in v ? String(v[k]) : m));
const LANG = (l) => { window.AJLang = { get: () => l, t: (d, k, v) => fmt(d[l][k] ?? k, v), onChange() {} }; };
LANG('zh');
const busy = await import('../public/js/busy.js');
const view = await import('../public/js/owner-hosts-view.js');
const layout = await import('../public/js/approval-layout0281.js');
const T = await import('../public/js/t.js');
T.setTextOs('other');

test('#18 disk value names busyness, free space untouched', () => {
  assert.equal(typeof busy.diskValue, 'function');
  LANG('zh');
  assert.equal(busy.diskValue({ busy: 0.98, free: 0.33, free_gb: 334 }), '繁忙度 98%');
  assert.equal(T.t('p181.res.free', { gb: 334, pct: '33%' }), '剩余 334 GB（33%）');
  assert.equal(busy.diskValue({ busy: null, free: 0.33 }, '…'), '…');
  assert.equal(busy.diskValue(null, '—'), '—');
  LANG('en');
  assert.equal(busy.diskValue({ busy: 0.98 }), 'busy 98%');
  assert.equal(T.t('p181.res.free', { gb: 334, pct: '33%' }), '334 GB free (33%)');
  LANG('zh');
});

const key = Buffer.concat([Buffer.from([0, 0, 0, 11]), Buffer.from('ssh-ed25519'), Buffer.from([0, 0, 0, 32]), Buffer.alloc(32, 7)]);
const sshRow = { alias: 'studio', hostname: 'studio.invalid', user: 'dev', port: 22, public_key: 'ssh-ed25519 ' + key.toString('base64'),
  fingerprint: 'SHA256:' + createHash('sha256').update(key).digest('base64').replace(/=+$/, ''), owner: 'self', peer: '', expires: 1799755414 };

test('#15 SSH review shows expires as a local date, never the raw epoch', () => {
  const opts = { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' };
  for (const loc of ['zh-CN', 'en-GB']) {
    const text = view.reviewRows([sshRow], loc);
    assert.ok(!text.includes('1799755414'), text);
    assert.ok(text.includes(new Date(1799755414 * 1000).toLocaleString(loc, opts)), text);
    assert.ok(text.includes('2027'), text);
    for (const part of [sshRow.alias, sshRow.public_key, sshRow.fingerprint]) assert.ok(text.includes(part));
  }
  assert.ok(view.reviewRows([{ ...sshRow, expires: 'x' }], 'zh-CN').endsWith('— · —'));
  // the caller (owner-hosts.js) passes no locale: the page language decides, as t.js locale() does
  LANG('en'); assert.ok(view.reviewRows([sshRow]).includes(new Date(1799755414 * 1000).toLocaleString('en-GB', opts)));
  LANG('zh'); assert.ok(view.reviewRows([sshRow]).includes(new Date(1799755414 * 1000).toLocaleString('zh-CN', opts)));
});

test('#16 English approval title uses the width, CJK cap unchanged', () => {
  LANG('en');
  const e = { title: '删除下载文件夹里的 3 个旧导出', title_en: 'Delete 3 old exports in Downloads',
    action: '删除下载文件夹里的 3 个旧导出文件', action_en: 'Delete 3 old exports in the Downloads folder on this computer', details: '' };
  assert.equal(layout.stepTitle(e, 'Confirm'), 'Delete 3 old exports in Downloads');
  const long = layout.stepTitle({ ...e, title: '', title_en: '' }, 'Confirm');
  assert.ok(long.endsWith('…'), long);
  assert.ok(long.startsWith('Delete 3 old exports in the Downloads'), long);
  assert.ok(long.length >= 38 && long.length <= 40, long);
  LANG('zh');
  const twenty = '删'.repeat(20), long21 = '除'.repeat(21);
  assert.equal(layout.stepTitle({ title: twenty, action: twenty }, '确认'), twenty);
  assert.equal(layout.stepTitle({ title: '', action: long21 }, '确认'), '除'.repeat(19) + '…');
  assert.equal(layout.stepTitle({ title: long21, action: '短' }, '确认'), '短', 'a CJK title over 20 still yields to the action');
});

test('item 5: the shared confirm sheet caps its 详情 block and scrolls it inside', async () => {
  const { readFileSync } = await import('node:fs');
  const css = readFileSync(new URL('../public/app.css', import.meta.url), 'utf8');
  const rules = [...css.matchAll(/(^|\})\s*#confirm-raw\s*\{([^}]*)\}/g)].map((m) => m[2]);
  assert.ok(rules.length >= 1, 'a #confirm-raw rule');
  const decl = rules.join(';');
  assert.match(decl, /max-height:\s*40dvh/);
  assert.match(decl, /overflow-y:\s*auto/);
  const html = readFileSync(new URL('../public/index.html', import.meta.url), 'utf8');
  assert.equal((html.match(/id="confirm-raw"/g) || []).length, 1, 'one shared details block serves every confirmSheet');
});
