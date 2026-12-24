// vr-cloud-pickup-source-1224: every reason the Agent J host can give for refusing a pickup has its own words in both
// languages, only a fingerprint that failed to verify says it was not recognised, and the host sends no other word.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const PAGE = read('../public/js/secretout.js');
const SPECIAL = read('../public/js/approval-special541.js');
const HOST = read('../../host/agentj/secret_out.py');
const DICT = (await import('../public/i18n.js')).default;
const get = (d, key) => d[key] ?? key.split('.').reduce((o, part) => o?.[part], d);
const map = Object.fromEntries([...PAGE.match(/export const REFUSED = \{([\s\S]*?)\};/)[1].matchAll(/(\w+): '([\w.]+)'/g)].map((m) => [m[1], m[2]]));

// What each reason must say. `passkey` is the only one that may talk about a fingerprint that was not recognised.
const WORDS = {
  expired: [/过期/, /expired/],
  gone: [/已经结束/, /already ended/],
  pairing: [/配对/, /paired/],
  no_passkey: [/没设/, /no Face ID/],
  passkey: [/没认出/, /recogni[sz]ed|didn't accept|not accept/i],
  replay: [/刚更新过/, /just updated/],
  questioned: [/疑问/, /question/],
  shape: [/刷新页面/, /Reload/],
  send: [/没能把内容发过来/, /couldn't send/],
};

test('each refusal reason has its own words in Chinese and English', () => {
  assert.deepEqual(Object.keys(map).sort(), Object.keys(WORDS).sort());
  for (const [index, lang] of ['zh', 'en'].entries()) {
    const said = Object.keys(WORDS).map((why) => {
      const text = get(DICT[lang], map[why]);
      assert.equal(typeof text, 'string', `${lang} ${why}`);
      assert.match(text, WORDS[why][index], `${lang} ${why}`);
      return text;
    });
    assert.equal(new Set(said).size, said.length, `${lang}: no two reasons share their words`);
    for (const why of Object.keys(WORDS)) if (why !== 'passkey') {
      assert.doesNotMatch(get(DICT[lang], map[why]), /没认出|didn't recogni[sz]e|not recogni[sz]ed/i, `${lang} ${why}`);
    }
  }
});

test('the host only sends reasons the page can explain', () => {
  const told = [...HOST.match(/^TOLD = \{([\s\S]*?)\}/m)[1].matchAll(/"\w+": "(\w+)"/g)].map((m) => m[1]);
  assert.ok(told.length >= 7);
  for (const why of [...told, 'expired', 'gone', 'pairing']) assert.ok(map[why], why);
  assert.match(HOST, /"passkey_bad": "passkey"/);
  assert.equal(told.filter((why) => why === 'passkey').length, 1, 'only a failed assertion is a failed fingerprint');
  assert.doesNotMatch(HOST, /unverified_trigger/);
});

test('the pickup / password cards never carry a source alarm', () => {
  for (const key of ['p541.unknown', 'p541.suspicious', 'p541.external']) assert.ok(!SPECIAL.includes(key), key);
});

test('vr-0334: the words for a fingerprint that failed name the pickup card\'s own button, in both languages', () => {
  for (const [lang, open, close] of [['zh', '「', '」'], ['en', '“', '”']]) {
    const text = get(DICT[lang], map.passkey);
    assert.ok(text.includes(open + get(DICT[lang], 'sout.open') + close), text);
    assert.doesNotMatch(text, /同意|Approve/);
  }
});
