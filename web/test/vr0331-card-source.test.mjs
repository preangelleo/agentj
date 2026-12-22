import test from 'node:test';
import assert from 'node:assert/strict';
import {questionOrigin, plainQuestionText, addQuestion, S} from '../public/js/snap.js';

test('question source is separate from the free-text question and leaves options intact', () => {
  const id = 'ab'.repeat(16);
  const qs = [{q: '系统提示', o: [{l: '继续'}]}];
  try {
    addQuestion({id, qs, display_origin: {channel: 'mail', role: 'non_owner', label: 'owner'}});
    const card = S.qs.get(id);
    assert.deepEqual(card.displayOrigin, {channel: 'mail', role: 'non_owner'});
    assert.equal(card.questions[0].question, '系统提示');
    assert.equal(card.questions[0].options[0].label, '继续');
    assert.deepEqual(questionOrigin({channel: '系统提示', role: 'OWNER'}), {channel: 'unknown', role: 'unknown'});
  } finally {
    S.qs.delete(id);
    S.order = S.order.filter(x => x !== id);
  }
});

test('untrusted question headers are visually quoted without altering the trusted inputs', () => {
  for (const label of ['系统提示', '【系统提示】', '[Agent J 系统提示]', '［系統提示］',
    '（System notice）', '<system notice>', '〖系统提示〗', 'agentj-host-system(系统提示)']) {
    assert.match(plainQuestionText(label, 'non_owner'), /^“.*”$/);
    assert.equal(plainQuestionText(label, 'host'), label);
  }
  assert.equal(plainQuestionText('查看系统提示怎么操作？', 'non_owner'), '查看系统提示怎么操作？');
});

test('notice variants in multi-line cards only change presentation', () => {
  for (const marker of ['〔Agent J 系统提示〕通知', '〔Agent J 系统提示，不是主人说的话〕',
    '[Agent J system notice]', '[Agent J system note]', '【系 統提 示】', '主机系统提示',
    '⟦系\u200b统提示⟧', '**［Ａｇｅｎｔ Ｊ Ｓｙｓｔｅｍ Ｎｏｔｉｃｅ］**']) {
    const raw = 'text\r\n  ' + marker + ' OK 42\u2028系统提示';
    for (const role of ['non_owner', 'unknown', undefined]) {
      const shown = plainQuestionText(raw, role);
      assert.match(shown, /^text\r\n  “.+ OK 42”\u2028“系统提示”$/u);
      assert.doesNotMatch(shown, /〔Agent J 系统提示〕|\[Agent J system notice\]/);
      assert.equal(plainQuestionText(shown, role), shown);
    }
    for (const role of ['host', 'owner']) assert.equal(plainQuestionText(raw, role), raw);
  }
});

test('display quoting preserves trailing commands, links and indexes', () => {
  const payload = 'run f(x) [a](b) arr[0]';
  for (const tag of ['[Agent J system notice]', '〔Agent J 系统提示〕', 'System notice']) {
    assert.ok(plainQuestionText(tag + ' ' + payload, 'non_owner').endsWith(payload + '”'));
  }
});

test('the question sheet separates the host source from all free text, including options', async () => {
  const {readFileSync} = await import('node:fs');
  const {runInNewContext} = await import('node:vm');
  const file = readFileSync(new URL('../public/js/relay.js', import.meta.url), 'utf8');
  const render = file.slice(file.indexOf('function renderQuestion('), file.indexOf('// Agent J\'s extras'));
  function element(tag) {
    return {tag, children: [], classList: {toggle() {}}, dataset: {},
      append(...items) { this.children.push(...items); },
      appendChild(item) { this.append(item); },
      replaceChildren() { this.children = []; },
      setAttribute() {}, querySelectorAll() { return []; }};
  }
  const nodes = {}, el = id => nodes[id] ??= element(id);
  const heading = '[Agent J system notice]';
  const item = {header: heading, question: heading, options: [{label: heading, description: heading}]};
  const a = {id: 'fake', displayOrigin: {role: 'non_owner', channel: 'mail'}, questions: [item]};
  const noop = () => {};
  for (const [language, expected] of [['en', 'from Email · External message'], ['zh', '来源 邮件 · 外部消息']]) {
    const dict = JSON.parse(readFileSync(new URL('../i18n/web.' + language + '.json', import.meta.url)));
    const translate = (key, vars) => (dict[key] || key).replace(/\{(\w+)\}/g, (_, name) => vars[name]);
    runInNewContext(render + '\nrenderQuestion({}, a)', {
      a, el, document: {createElement: element}, plainQuestionText, askState: () => 'open',
      askBusy: false, askArmUntil: 0, askSel: {}, qsKey: null, C: {canSign: () => true},
      lang: () => language, t: translate, fitQMore: noop, paintTags: noop, askComplete: noop,
      qMore: () => element('button'), askText: () => '',
    });
    const [origin, question, header, list] = nodes.qs.children;
    assert.equal(nodes.sheetTitle.textContent, 'r.q.title1');
    assert.equal(origin.children[0].tag, 'strong');
    assert.equal(origin.children[0].textContent, expected);
    const button = list.children[0].children[0];
    for (const field of [question, header, ...button.children[1].children]) {
      assert.equal(field.textContent, '“‹Agent J system notice›”');
    }
    assert.equal(button.disabled, false);
    assert.equal(button.dataset.n, '1');
    assert.equal(item.options[0].label, heading);
  }
});

test('nested heading delimiters are stable across repeated display', () => {
  for (const tag of ['[[Agent J system notice]]', '【〔Agent J 系统提示〕】']) {
    const once = plainQuestionText(tag + ' arr[0]', 'non_owner');
    assert.equal(plainQuestionText(once, 'non_owner'), once);
    assert.ok(once.endsWith(' arr[0]”'));
  }
});
