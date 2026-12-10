// st_AJrC fix2 return 2 (INSPECT-vr-ajrc-fix2r-1209-fix1, check-055): /background showed the host's file-result record row as
// FILE_SHOW_RESULT + raw JSON, the owner's sentence buried in "hint". The display boundary (relay.js displayTurn) now shows that
// sentence; the row stays a sys row (still Background activity), and everything else is shown exactly as recorded.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { activitySummary } from '../public/js/phone-activity.js';

const src = readFileSync(process.env.AJRC_RELAY_SOURCE || new URL('../public/js/relay.js', import.meta.url), 'utf8');
let language = 'zh';
const copy = {
  zh: JSON.parse(readFileSync(new URL('../i18n/web.zh.json', import.meta.url))),
  en: JSON.parse(readFileSync(new URL('../i18n/web.en.json', import.meta.url))),
};
const ctx = vm.createContext({
  chanCard: () => null,
  t: key => copy[language][key] ?? key,
});
vm.runInContext(src.slice(src.indexOf('const hist ='), src.indexOf('const tailSeen')), ctx);
const shown = p => { ctx.__p = p; return vm.runInContext('displayTurn(__p)', ctx); };

const hint = '手机 30 秒内没有取走刚才附在对话里的文件（可能不在线、没打开那个对话，或大图要点一下才加载）。文件还留在原对话里，打开后点一下就能重新加载。';
const row = (reply, k = 'sys') => ({ id: 3, source: { k, text: '' }, reply, end: 'done' });
const record = 'FILE_SHOW_RESULT: ' + JSON.stringify({ result: 'failure', why: 'not_downloaded', client_downloaded: false, page: 2, mid: 'm', hint });

test('a timeout record row shows its own one-language sentence, no envelope or JSON', () => {
  const p = shown(row(record));
  assert.equal(p.reply, hint);
  assert.equal(p.source.k, 'sys');
  assert.equal(activitySummary(p).startsWith('手机 30 秒内没有取走'), true);
  assert.doesNotMatch(p.reply, /FILE_SHOW_RESULT|"why"|not_downloaded|[A-Za-z]{4,}/);
});

test('the English record row reads in English only', () => {
  const en = 'The phone did not fetch the file attached to the conversation within 30 seconds. It is still there; open it and tap to reload.';
  const p = shown(row('FILE_SHOW_RESULT: ' + JSON.stringify({ result: 'failure', why: 'not_downloaded', hint: en })));
  assert.equal(p.reply, en);
  assert.doesNotMatch(p.reply, /[一-鿿]|FILE_SHOW_RESULT|\{/);
});

test('the WeChat twin with a hint reads the same way', () => {
  const send = 'FILE_SEND_RESULT: ' + JSON.stringify({ result: 'failure', why: 'download_unconfirmed', hint: '微信已收下文件，但无法确认对方是否下载。' });
  assert.equal(shown(row(send)).reply, '微信已收下文件，但无法确认对方是否下载。');
});

test('the host attachment success row reads in the selected language', () => {
  const reply = 'FILE_SHOW_RESULT: ' + JSON.stringify({ result: 'attached_to_page', page: 2, mid: 'm' });
  for (const [lang, sentence] of [
    ['zh', '附件已放进对话。'],
    ['en', 'The attachment was added to the conversation.'],
  ]) {
    language = lang;
    const p = shown(row(reply));
    assert.equal(p.reply, sentence);
    assert.equal(p.source.k, 'sys');
    assert.equal(activitySummary(p), sentence);
  }
  assert.equal(shown(row(reply, 'agent')).reply, reply);
});

test('unrecognized records stay exactly as recorded', () => {
  for (const reply of [
    'FILE_SEND_RESULT: ' + JSON.stringify({ result: 'sent_to_wechat' }),
    'FILE_SHOW_RESULT: {not json',
    '前言 ' + record,
    'FILE_SHOW_RESULT: ' + JSON.stringify({ hint: 7 }),
  ]) assert.equal(shown(row(reply)).reply, reply);
  assert.equal(shown(row(record, 'agent')).reply, record);   // Agent words, not a sys row
});
