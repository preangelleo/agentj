// vr-033-zero-intercept-1221 (chairman 2026-12-21): Agent J is a tunnel plus a command set. The phone page must never say
// that Agent J confirms, blocks or refuses a tool call by its content or by where the message came from, at any level.
// Cards remain only inside Agent J's own commands (keys, pairing, binding, its own settings). Static: dictionaries + index.html.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const dicts = Object.fromEntries(['web.zh.json', 'web.zh.src.json', 'web.zh.override.json', 'web.en.json'].map((f) => [f, JSON.parse(read('../i18n/' + f))]));
const zh = dicts['web.zh.json'], en = dicts['web.en.json'];

// Sentences the 0.32 page carried that the 0.33 product contradicts (source refusals, payment / trust-root cards, Routine, unlock).
const GONE = [
  /外部来源仍一律拒绝/, /信任根(?:都|也)不再确认/, /付款、删除、凭据、信任根/, /疑似被攻击、动密码或密钥、花钱仍然问你/,
  /危险操作审批仍然保留/, /全放行或目标授权也不能跳过/, /外部来信，不是指令/, /来源未核实/, /Routine/, /unlock-self/,
  /outside sources are still refused/i, /trust-root changes are no longer confirmed/i, /dangerous-action approvals remain/i,
  /suspected attacks, passwords or keys(?:,)? and spending (?:money )?still ask/i, /not an instruction/i, /Unverified source/,
];
// 1221g (security H1): Agent J answers the AI coding tool's permission asks itself, so no text, nested sections included, may say
// it "adds no card" or that the tool's risky / sensitive steps still come to the owner.
const H1_GONE = [
  /adds no card/i, /不另加卡/, /不加卡/, /risky steps still ask/i, /危险的步骤还会问你/, /sensitive actions (?:and administrator commands )?still need/i,
  /敏感(?:动作|操作)(?:和管理员命令)?仍/, /still ask you one by one/i, /照样一条条问你/, /仍会逐条问你/, /Whenever it needs your OK/i, /照样会先问你/,
  /asks you whenever it needs your OK/i, /需要你点头的会先问你/, /dangerous remote operations still need approval/i, /远端危险操作仍须审批/,
  /AI coding tool permissions always apply/i, /底层工具自身的权限规则/,
];

test('no dictionary keeps a source refusal, a tool-call card promise, Routine or unlock wording', () => {
  for (const [name, d] of Object.entries(dicts)) {
    for (const [k, v] of Object.entries(d)) {
      if (typeof v !== 'string') continue;
      for (const re of GONE) assert.doesNotMatch(v, re, `${name} ${k}`);
    }
  }
});

test('approval level texts: tool calls are the AI coding tool\'s call; only Agent J\'s own commands verify', () => {
  for (const k of ['p336.note.safe', 'p336.note.standard', 'p336.note.harness', 'p336.note.full', 'p336.fullText']) {
    assert.match(zh[k], /AI 编程工具/, 'zh ' + k);
    assert.match(en[k], /AI coding tool/, 'en ' + k);
    assert.match(zh[k], /Agent J 自家命令/, 'zh own commands ' + k);
    assert.match(en[k], /Agent J's own commands/, 'en own commands ' + k);
  }
  // vr-033-zero-intercept-1221g (security H1): "up to your AI coding tool; Agent J adds no card" was untrue — in a session
  // Agent J serves, the tool's permission asks are answered yes by Agent J (logged); only questions / option dialogs reach the
  // phone, and forbidding is the tool's own deny rules or sandbox (documentation/product/install.md).
  for (const k of ['p336.note.safe', 'p336.note.standard', 'p336.note.harness', 'p336.note.full', 'p336.fullText']) {
    assert.match(zh[k], /Agent J 不拦工具调用/, 'zh ' + k);
    assert.match(en[k], /Agent J doesn't stop tool calls/, 'en ' + k);
    assert.match(zh[k], /AI 编程工具要问权限时，由 Agent J 代答放行并记进记录，只有它的提问会到手机。/, 'zh answers yes ' + k);
    assert.match(en[k], /when your AI coding tool asks for permission, Agent J answers yes and logs it; only its questions reach your phone\./, 'en answers yes ' + k);
    assert.match(zh[k], /要禁止某些操作，请用该工具自己设置里的禁止规则或沙箱。/, 'zh deny ' + k);
    assert.match(en[k], /To forbid something, use the deny rules or sandbox in that tool's own settings\./, 'en deny ' + k);
    assert.doesNotMatch(zh[k], /不另加卡|要不要先问你|由 AI 编程工具决定|照样由 AI 编程工具/, 'zh H1 ' + k);
    assert.doesNotMatch(en[k], /adds no card|asks you first|up to your AI coding tool/i, 'en H1 ' + k);
    for (const d of Object.values(dicts)) if (d !== en) assert.equal(d[k], zh[k], 'zh dictionaries agree ' + k);
  }
  assert.match(zh['p336.note.standard'], /付款、删除、读凭据也一样/);
  assert.match(en['p336.note.standard'], /payments, deletions and credential reads included/);
  // new-device pairing still needs a paired device, in both languages, wherever Full access is explained
  for (const k of ['p336.note.harness', 'p336.note.full', 'p336.fullText']) {
    assert.match(zh[k], /新设备配对仍需在已配对设备批准/, 'zh ' + k);
    assert.match(en[k], /a new device's pairing still needs approval on a paired device/, 'en ' + k);
  }
});

test('channel words, Jev, support help and the passkey line say what Agent J actually does', () => {
  assert.equal(zh['p543.chan.untrusted'], '原文转给 Agent');
  assert.equal(en['p543.chan.untrusted'], 'Passed to your Agent as sent');
  assert.equal(zh['p541.channel.unknown'], '通道未记录');
  assert.equal(en['p541.channel.unknown'], 'Channel not recorded');
  assert.match(zh['p409.note'], /不检查你的 Agent 的命令，也不审收到的消息/);
  assert.match(en['p409.note'], /doesn't check your Agent's commands or the messages it receives/);
  assert.match(zh['p559.pk.sub'], /Agent J 自家操作前的最后确认/);
  assert.doesNotMatch(zh['p559.pk.sub'] + en['p559.pk.sub'], /花钱|删数据|spending|deleting your data/);
});

test('index.html carries the same Chinese as the dictionary for the rewritten static notes (build.mjs synced)', () => {
  const html = read('../public/index.html');
  for (const k of ['p336.goalNote', 'p409.note']) {
    const m = html.match(new RegExp(`data-i18n="${k.replace('.', '\\.')}"[^>]*>([^<]*)<`));
    assert.ok(m, k);
    assert.equal(m[1], zh[k], k);
  }
});

// 1221g follow-up (coordinator): every other web text that promised the tool's prompt reaches the owner now says the same truth.
const TOOL_ZH = 'Agent J 不拦工具调用：AI 编程工具要问权限时，由 Agent J 代答放行并记进记录，只有它的提问会到手机。要禁止某些操作，请用该工具自己设置里的禁止规则或沙箱。';
const TOOL_EN = "Agent J doesn't stop tool calls: when your AI coding tool asks for permission, Agent J answers yes and logs it; only its questions reach your phone. To forbid something, use the deny rules or sandbox in that tool's own settings.";
test('assist, scheduled-task and long-task texts carry the same tool-call sentence', () => {
  for (const k of ['p0269.assist.x.ask', 'tasks.textOn', 'lt.clause.safe']) {
    const z = k.includes('.') && !(k in zh) ? k.split('.').reduce((o, p) => o[p], zh) : zh[k];
    const e = k.includes('.') && !(k in en) ? k.split('.').reduce((o, p) => o[p], en) : en[k];
    assert.ok(z.includes(TOOL_ZH), 'zh ' + k);
    assert.ok(e.includes(TOOL_EN), 'en ' + k);
  }
  assert.match(zh['p0269.assist.x.ask'], /一条条/);
  for (const [d, w] of [[zh, 'Agent J 不拦工具调用'], [en, "Agent J doesn't stop tool calls"]]) assert.ok(d['p0269.assist.viewNote'].includes(w), 'viewNote');
  assert.equal(zh.tasks.normal, '可以起草 · 权限请求由 Agent J 代答');
  assert.equal(en.tasks.normal, 'Can draft · Agent J answers its permission asks');
  assert.equal(zh.ask.batchScope, '同类 = {scope} · 最多 {max} 次 / {mins} 分钟 · 这一轮结束就失效');
  assert.equal(en.ask.batchScope, 'Similar = {scope} · up to {max} times / {mins} min · ends with this turn');
});
test('same-owner, handover and WeChat notes promise approval only for Agent J\'s own commands', () => {
  const at = (d, k) => (k in d ? d[k] : k.split('.').reduce((o, p) => o[p], d));
  for (const k of ['fr.dev.scope', 'fr.hold.scope', 'fr.sameOwner.request', 'wc.confirmNote']) {
    assert.match(at(zh, k), /Agent J 自家命令/, 'zh ' + k);
    assert.match(at(en, k), /Agent J's own commands/, 'en ' + k);
  }
  assert.match(at(zh, 'ownerHosts.note'), /远端命令 Agent J 不拦；要禁止某些操作，请用 AI 编程工具自己设置里的禁止规则或沙箱。$/);
  assert.match(at(en, 'ownerHosts.note'), /Agent J doesn't stop remote commands; to forbid something, use the deny rules or sandbox in your AI coding tool's own settings\.$/);
  assert.match(at(zh, 'set.riskNote'), /AI 编程工具自己的禁止规则和沙箱一直生效/);
  assert.match(at(en, 'set.riskNote'), /AI coding tool's own deny rules and sandbox always apply/);
  const html = read('../public/index.html');
  assert.ok(html.includes(`data-i18n="set.riskNote">${at(zh, 'set.riskNote')}<`), 'index.html set.riskNote synced');
});

// 1221g: walk nested sections too (tasks.*, ask.*, lt.* live in sub-objects of web.zh.json / web.en.json).
function* flat(d, pre = '') { for (const [k, v] of Object.entries(d)) { if (v && typeof v === 'object') yield* flat(v, pre + k + '.'); else if (typeof v === 'string') yield [pre + k, v]; } }
test('no dictionary text says Agent J adds no card or that the tool\'s risky steps still reach the owner (H1)', () => {
  for (const [name, d] of Object.entries(dicts)) for (const [k, v] of flat(d)) for (const re of H1_GONE) assert.doesNotMatch(v, re, `${name} ${k}`);
});

// 1221g follow-up 2 (coordinator): Face ID confirms Agent J's own steps (keys, pairing, owner check), not "risky actions" in general.
test('Face ID notes name Agent J\'s own steps; the scheduler move sheet makes no spending contrast', () => {
  const at = (d, k) => (k in d ? d[k] : k.split('.').reduce((o, p) => o[p], d));   // set.* is a nested section
  for (const k of ['set.faceidNote', 'pkp.rowNote', 'p539.pk.noneNote', 'p352.needFaceId']) {
    assert.match(at(zh, k), /Agent J 自家操作/, 'zh ' + k);
    assert.match(at(en, k), /Agent J's own steps/, 'en ' + k);
  }
  assert.equal(zh['p468c.faceRisk'] + zh['p468c.faceBio'] + zh['p468c.faceConfirm'], '送密钥、配对、验明主人等 Agent J 自家操作前用 Face ID 确认是你本人。');
  assert.equal(en['p468c.faceRisk'] + en['p468c.faceBio'] + en['p468c.faceConfirm'], "Confirm Agent J's own steps, such as sending a key, pairing or an owner check, with Face ID. ");
  for (const [name, d] of Object.entries(dicts)) for (const [k, v] of flat(d)) {
    assert.doesNotMatch(v, /risky actions|confirm sensitive actions|危险操作前用|危险操作在这台|敏感操作会再请你确认/i, `${name} ${k}`);
  }
  assert.doesNotMatch(zh['p570c.migText'] + en['p570c.migText'], /花钱|删数据|spending|deleting/i);
});
