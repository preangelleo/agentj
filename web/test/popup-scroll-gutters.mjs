// Exercise real scrollable cards with synthetic content on a paired remote.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { approvalEnvelopeDigest } from '../../protocol/wire.js';
import { startWebServer } from './serve.mjs';
import { startFakeHost } from './fakehost.mjs';
import { launch, newPage, navigate, waitState, waitFor, evaluate, shoot } from './browser.mjs';

const minimum = 20;
const states = Object.entries({ top: 0, quarter: 0.25, middle: 0.5, 'three-quarters': 0.75, bottom: 1 });
const sharedSheet = {
  root: '#sheet',
  panel: '#sheet',
  title: '#sheetTitle',
  body: '#action541',
  actions: ['#apprAllow', '#doubt541c', '#apprDeny'],
};
const dedicatedSheet = (root, allow, deny) => ({
  root, panel: root + ' > .box', title: root + ' h2', body: root + ' .auth-action541',
  actions: [allow, root + ' .special-question541', deny],
});
const elevation = dedicatedSheet('#elev', '#elev-allow', '#elev-deny');
const pickup = dedicatedSheet('#sout', '#sout-open', '#sout-decline');
const longReason = '只检查指定的演示文件并汇报其中的样本，完成后核对记录是否包含已经处理的条目。'.repeat(26);
const longPurpose = longReason.slice(0, 240);
const sharedScenes = [{
  name: 'ordinary-approval',
  tool: 'Bash',
  title: '确认操作范围',
  reason: longReason,
  details: '用于浏览器验收的只读操作。',
}, {
  name: 'goal-opening',
  tool: 'agentj goal',
  title: '确认执行计划',
  hostTool: true,
  reason: '校验数据并更新一次性测试表',
  details: [
    '目标：校验数据并更新一次性测试表',
    '截止：90 分钟后',
    's01 · 采集原始数据',
    '验收：采集结果包含已核对的数据条目',
    '证据：reports/input.txt 包含 input verified',
    's02 ← s01 · 校验可交付结果',
    '验收：输出有效的校验结果',
    '证据：reports/check.txt 包含 quality verified',
    's03 ← s02 · 执行已批准的写入 · 重试前核对结果',
    '验收：测试表已按批准移除',
    '证据：reports/write.txt 包含 table removed',
    '执行动作仍走原有审批。',
  ].join('\n'),
}];
const dedicatedScenes = [{
  name: 'sudo-approval',
  layout: elevation,
  tool: 'AdminCommand',
  title: '确认管理员操作',
  message: { t: 'elev', kind: 'sudo', cmd: '/usr/bin/true', why: longPurpose, effect: '演示元数据' },
}, {
  name: 'secret-approval',
  layout: elevation,
  tool: 'SecretInput',
  title: '确认密钥输入',
  message: { t: 'elev', kind: 'secret', name: 'DEMO_LABEL', purpose: longPurpose, dest: '演示资料区' },
}, {
  name: 'secret-pickup-approval',
  layout: pickup,
  tool: 'SecretPickup',
  title: '确认密钥领取',
  message: { t: 'secret_out', kind: 'text', name: 'DEMO_LABEL', purpose: longPurpose, size: 8,
    fa: Buffer.from('fixture only').toString('base64url'), fa_s: 'local', pickup_uv_allowed: true },
}];
const peerRequest = Buffer.alloc(16, 17).toString('base64url');
const standaloneScenes = [{
  name: 'login-qr',
  layout: { root: '#lqr', panel: '#lqr > .box', title: '#lqr-title', body: '#lqr-note',
    image: '#lqr-img', actions: ['#lqr-check', '#lqr-tg', '#lqr-later'] },
  close: ['logincard', 'm.clear()'],
}, {
  name: 'peer-passkey',
  layout: { root: '#pkp', panel: '#pkp > .box', title: '#pkp-title', body: '#pkp .pkp-text',
    actions: ['#pkp-approve', '#pkp-deny'] },
  close: ['pkpeer', `m.onClose({id: ${JSON.stringify(peerRequest)}})`],
}, {
  name: 'local-passkey',
  layout: { root: '#confirm', panel: '#confirm > .box', title: '#confirm-title', body: '#confirm-text',
    actions: ['#confirm-yes', '#confirm-no'] },
  close: ['ui', 'm.closeConfirm()'],
}];
// Historical controls test the previously shared card with the same fixture and assertions.
const legacyApprovalOnly = process.argv.includes('--ordinary-only');
const sharedOnly = legacyApprovalOnly || process.argv.includes('--shared-only');
const standaloneOnly = process.argv.includes('--standalone-only');
const screenshots = process.env.AJ_POPUP_SCREENSHOTS;
const screenshotVersion = process.env.AJ_POPUP_SCREENSHOT_VERSION || 'candidate';
const report = process.env.AJ_POPUP_SCROLL_REPORT;

async function measureAt(fraction, selectors) {
  const root = document.querySelector(selectors.root);
  const panel = document.querySelector(selectors.panel);
  const title = document.querySelector(selectors.title);
  const body = document.querySelector(selectors.body);
  const scroller = [panel, ...panel.querySelectorAll('*')].find(element =>
    element.contains(body) && /^(auto|scroll)$/.test(getComputedStyle(element).overflowY) &&
    element.scrollHeight - element.clientHeight > 2);
  if (!scroller) return { maximum: 0 };

  scroller.scrollTop = Math.round((scroller.scrollHeight - scroller.clientHeight) * fraction);
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));

  const frame = panel.getBoundingClientRect();
  const viewport = visualViewport;
  const viewportBox = {
    left: viewport.offsetLeft, top: viewport.offsetTop,
    right: viewport.offsetLeft + viewport.width, bottom: viewport.offsetTop + viewport.height,
  };
  const gap = { top: Infinity, right: Infinity, bottom: Infinity, left: Infinity };
  const nearest = {};
  let titleRuns = 0;
  let textRuns = 0;
  const clipped = (rect, element) => {
    let { left, top, right, bottom } = rect;
    for (let ancestor = element; ancestor && panel.contains(ancestor); ancestor = ancestor.parentElement) {
      const style = getComputedStyle(ancestor);
      if (style.overflowX === 'visible' && style.overflowY === 'visible') continue;
      const bounds = ancestor.getBoundingClientRect();
      const innerLeft = bounds.left + ancestor.clientLeft;
      const innerTop = bounds.top + ancestor.clientTop;
      if (style.overflowX !== 'visible') {
        left = Math.max(left, innerLeft);
        right = Math.min(right, innerLeft + ancestor.clientWidth);
      }
      if (style.overflowY !== 'visible') {
        top = Math.max(top, innerTop);
        bottom = Math.min(bottom, innerTop + ancestor.clientHeight);
      }
    }
    return {
      left: Math.max(left, viewportBox.left), top: Math.max(top, viewportBox.top),
      right: Math.min(right, viewportBox.right), bottom: Math.min(bottom, viewportBox.bottom),
    };
  };
  const count = (rect, element) => {
    const visible = clipped(rect, element);
    if (visible.right - visible.left < 0.5 || visible.bottom - visible.top < 0.5) return false;
    const distances = {
      top: visible.top - frame.top, right: frame.right - visible.right,
      bottom: frame.bottom - visible.bottom, left: visible.left - frame.left,
    };
    for (const edge of Object.keys(gap)) {
      if (distances[edge] < gap[edge]) {
        gap[edge] = distances[edge];
        nearest[edge] = element.closest('[id]')?.id || element.localName;
      }
    }
    return true;
  };
  const image = selectors.image && document.querySelector(selectors.image);
  const imageVisible = image && count(image.getBoundingClientRect(), image);
  const walker = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const element = node.parentElement;
    if (!node.textContent.trim() || !element.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) continue;
    range.selectNodeContents(node);
    for (const rect of range.getClientRects()) {
      if (!count(rect, element)) continue;
      textRuns++;
      if (title.contains(element)) titleRuns++;
    }
  }

  const buttons = selectors.actions.map(selector => {
    const button = document.querySelector(selector);
    const r = button.getBoundingClientRect();
    const visible = clipped(r, button);
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const points = [[x, y], [r.left + 2, y], [r.right - 2, y], [x, r.top + 2], [x, r.bottom - 2]];
    const style = getComputedStyle(button);
    return {
      id: button.id || selector, width: r.width, height: r.height,
      whole: r.width >= 44 && r.height >= 44 && !button.disabled &&
        Math.abs(r.width - (visible.right - visible.left)) < 1 &&
        Math.abs(r.height - (visible.bottom - visible.top)) < 1 &&
        points.every(([px, py]) => button.contains(document.elementFromPoint(px, py))),
      fill: style.backgroundColor, ink: style.color, fillImage: style.backgroundImage,
    };
  });
  return {
    maximum: scroller.scrollHeight - scroller.clientHeight, scroll: scroller.scrollTop,
    gap, nearest, textRuns, titleRuns, imageVisible, buttons,
    panel: { width: frame.width, system: root.dataset.popupSystem, ink: getComputedStyle(body).color,
      fill: getComputedStyle(panel).backgroundColor, water: getComputedStyle(document.getElementById('water')).backgroundColor },
  };
}

async function showApproval(host, page, scene, index) {
  const id = String(index + 1).repeat(32);
  const source = { channel: 'phone', verified: true, text: '请完成这份演示验收' };
  const envelope = {
    v: 2, channel: host.channel, session: String(host.st.epoch), request_id: id, revision: 1, nonce: 'fixture',
    source, title: scene.title, action: scene.tool, reason: scene.reason, details: scene.details, effects: [],
    expires_at: Math.ceil(Date.now() / 1000) + 120,
  };
  if (scene.message) {
    source.text = (longReason + longReason).slice(0, 1200);
    const turn = await host.addTurn({ k: 'phone', name: '你', text: source.text }, '已准备好演示资料。');
    source.message_id = source.root_message_id = turn.id;
    envelope.action = scene.message.why || scene.message.purpose;
    envelope.details = '用于浏览器验收的隔离元数据。';
    envelope.special = { tool: scene.tool };
    delete envelope.reason;
  }
  const review = { id, approval_v: 2, envelope, envelope_sha256: await approvalEnvelopeDigest(envelope),
    revision: 1, review_state: 'pending', ttl: 120 };
  if (scene.message) {
    await host.send({ ...scene.message, ...review, n: '9'.repeat(32), epk: Buffer.alloc(32, 7).toString('base64url') });
    if (scene.message.kind === 'secret') {
      await waitFor(page, "document.querySelector('#elev-run-main')?.checkVisibility()");
      await evaluate(page, "document.querySelector('#elev-run-main').click()");
    }
  } else {
    await host.ask({ ...review, tool: scene.tool, summary: scene.details, host_tool: Boolean(scene.hostTool) });
  }
  const { root, title, actions } = scene.layout || sharedSheet;
  await waitFor(page, `document.querySelector(${JSON.stringify(root)})?.dataset.popupSystem === 'grow' &&
    document.querySelector(${JSON.stringify(root)}).checkVisibility() &&
    document.querySelector(${JSON.stringify(title)}).textContent === ${JSON.stringify(scene.title)} &&
    document.querySelector(${JSON.stringify(actions[0])})?.disabled === false`);
  await evaluate(page, 'document.fonts.ready.then(() => true)');
  if (scene.message) {
    await evaluate(page, `document.querySelector(${JSON.stringify(root + ' .auth-details541 > summary')}).click()`);
  }
  return id;
}

async function endApproval(host, page, scene, id) {
  if (!scene.message) {
    await host.askDone(id, 'gone');
    await waitFor(page, "document.body.dataset.sheet === '0'");
    return;
  }
  await host.send({ t: scene.message.t + '_done', id, result: 'gone' });
  await waitFor(page, `document.querySelector(${JSON.stringify(scene.layout.root)})?.hidden`);
}

const inModule = (page, module, expression) => evaluate(page, `import('./js/${module}.js').then(m => { ${expression} })`);

async function showStandalone(host, page, scene) {
  if (scene.name === 'login-qr') {
    const img = await inModule(page, 'qr', `
      const {m: cells, n} = m.qrMatrix('Agent J local geometry example');
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = n;
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, n, n);
      ctx.fillStyle = '#000';
      cells.forEach((row, y) => row.forEach((dark, x) => { if (dark) ctx.fillRect(x, y, 1, 1); }));
      return canvas.toDataURL('image/png').split(',')[1];
    `);
    const title = '资料管理演示站点 · 测试环境登录 · 请在指定终端打开指定的资料核验页面';
    await host.send({ t: 'login_qr', id: '1'.repeat(32), n: '2'.repeat(32), ttl: 120,
      site: 'fixture-site', title, img, tg: 'text', channel: 'Fixture' });
    await waitFor(page, "document.getElementById('lqr-img')?.naturalWidth > 0");
  } else if (scene.name === 'peer-passkey') {
    const request = { id: peerRequest, code: '123456', fa_ch: Buffer.alloc(32, 19).toString('base64url'),
      fa: 'fixture', name: '资料管理演示台 · 备用遥控器 · 当天用于现场交接的设备 · 资料核验和记录确认专用设备',
      exp: Math.floor(Date.now() / 1000) + 300, at: 1795876200 };
    await inModule(page, 'pkpeer', `m.configure({canAssert: () => true}); m.onAsk(${JSON.stringify(request)})`);
    await waitFor(page, "document.querySelector('#pkp details summary')?.checkVisibility()");
    await evaluate(page, "document.querySelector('#pkp details summary').click()");
  } else {
    const body = [
      '仅在你正在使用的遥控器上验证。请先确认这次操作来自你本人。',
      '演示说明：如果系统提示有多把钥匙，请选择你为这台遥控器保存的通行密钥。',
      '核对第一项：发起操作的设备就是你手边的测试遥控器。',
      '核对第二项：另一台试验用设备不需要参与本次验证。',
      '核对第三项：系统的验证提示出现后，可以在确认前取消。',
      '核对第四项：本次演示不需要修改账户或打开外部网页。',
      '核对第五项：请阅读清楚验证目的，确认当前窗口属于演示环境。',
      '核对第六项：若没有收到系统提示，可取消后重新发起。',
      '核对第七项：若看到不认识的设备名称，请结束本次验证。',
      '核对第八项：再检查一次这份说明是否与手边的设备相符。',
      '阅读完毕后，可以继续验证，也可以取消回到原来的页面。',
    ].join('\n\n');
    await inModule(page, 'pkassist', `void m.pkSheet('local', '在这台遥控器验证', ${JSON.stringify(body)}, '继续验证')`);
  }
  const { root } = scene.layout;
  await waitFor(page, `document.querySelector('${root}')?.dataset.popupSystem === 'grow' && !document.querySelector('${root}').hidden`);
  await evaluate(page, 'document.fonts.ready.then(() => true)');
}

async function endStandalone(page, scene) {
  const [module, close] = scene.close;
  await inModule(page, module, close);
  await waitFor(page, `document.querySelector('${scene.layout.root}').hidden`);
}

const rows = [];
const failures = [];
const lotion = 'rgb(250, 249, 245)', noir = 'rgb(44, 43, 38)';
// 0317 (chairman 12-13): approval / auth cards put their actions right after the code block and the words under them.
// The shared sheet (details folded) must show them whole on the first screen (top). The dedicated cards are measured
// with their command details opened by this fixture, so the actions follow that open block: they must be whole and in
// their palette at one sampled scroll position (checked after the five states). Other cards keep theirs at the bottom.
const actionsAt = { 'ordinary-approval': 0, 'goal-opening': 0, 'sudo-approval': 'after-details', 'secret-approval': 'after-details', 'secret-pickup-approval': 'after-details' };
function buttonsWhole(sample, label, failures) {
  for (const [index, button] of sample.buttons.entries()) {
    if (!button.whole) failures.push(`${label} ${button.id} is clipped or blocked`);
    const [fill, ink] = index === 0 ? [lotion, noir] : [noir, lotion];
    if (button.fill !== fill || button.ink !== ink || button.fillImage !== 'none') {
      failures.push(`${label} ${button.id} must use its opaque action palette`);
    }
  }
}
function check(sample, label, fraction, width, actionsAt = 1) {
  if (sample.maximum < 16) {
    failures.push(label + ' fixture must genuinely overflow');
    return;
  }
  if (Math.abs(sample.scroll - sample.maximum * fraction) > 1) failures.push(label + ' scroll position not reached');
  if ((!sample.textRuns && !sample.imageVisible) || (fraction === 0 && !sample.titleRuns)) failures.push(label + ' content or top title missing');
  for (const [edge, gap] of Object.entries(sample.gap)) {
    if (gap !== null && gap < minimum) failures.push(`${label} ${edge} gutter ${gap.toFixed(1)}px at ${sample.nearest[edge]} (needs ${minimum}px)`);
  }
  if (sample.panel.width !== width || sample.panel.system !== 'grow' || sample.panel.fill !== sample.panel.water || sample.panel.ink !== lotion) {
    failures.push(label + ' growth surface must match the waterline and keep Lotion text');
  }
  if (fraction === actionsAt) buttonsWhole(sample, label, failures);
}

if (screenshots) mkdirSync(screenshots, { recursive: true });
const web = await startWebServer({ publicDir: process.env.AJ_POPUP_PUBLIC });
const host = await startFakeHost();
const browser = await launch();
const url = web.url.replace('127.0.0.1', 'localhost');
const shared = legacyApprovalOnly ? sharedScenes.slice(0, 1) : sharedScenes;
const viewports = standaloneOnly ? [] : [[390, 844, shared], [1440, 900, shared]];
// The sealed pickup's longer metadata still fits on a tall phone. Exercise its overflow on a short phone.
if (!sharedOnly && !standaloneOnly) viewports.push([390, 640, dedicatedScenes]);
// The peer card's expanded details need a short viewport to overflow naturally.
if (!sharedOnly) viewports.push([390, 620, standaloneScenes, true], [1440, 480, standaloneScenes, true]);
try {
  for (const [width, height, renderedScenes, standalone] of viewports) for (const theme of ['light', 'dark']) {
    host.reset();
    host.st.prefs = { appearance: { language: 'zh', theme } };
    const page = await newPage(browser, width, height, theme, { touch: width < 500, allow: [url, host.relay + '/'] });
    try {
      await navigate(page, host.newPairing(url + '?lang=zh'));
      await waitState(page, 'awaiting-approval');
      await host.approve();
      await waitState(page, 'ready');
      await evaluate(page, "for (const id of ['phone-env-dismiss', 'a2hs-ok']) { const b = document.getElementById(id); if (b?.offsetParent) b.click(); }");
      await evaluate(page, `import('./js/settings.js').then(m => m.applyThemeLocal('${theme}'))`);
      if (standalone) await page.send('Emulation.setEmulatedMedia', { features: [
        { name: 'prefers-color-scheme', value: theme }, { name: 'prefers-reduced-motion', value: 'reduce' },
      ] });
      for (const [index, scene] of renderedScenes.entries()) {
        const id = standalone ? await showStandalone(host, page, scene) : await showApproval(host, page, scene, index);
        for (const [state, fraction] of states) {
          const sample = await evaluate(page,
            `(${measureAt.toString()})(${fraction}, ${JSON.stringify(scene.layout || sharedSheet)})`);
          rows.push({ scene: scene.name, width, height, theme, state, ...sample });
          check(sample, `${scene.name}/${width}/${theme}/${state}`, fraction, width, actionsAt[scene.name] ?? 1);
          if (screenshots && (standalone || scene.name === 'goal-opening') && (state === 'top' || state === 'bottom')) {
            const name = standalone ? `0383-${scene.name}-${screenshotVersion}-${width}-${theme}-${state}` : `rtaj-popup-gate-${width}-${theme}-${state}`;
            const file = join(screenshots, name + '.png');
            writeFileSync(file, await shoot(page, file));
          }
        }
        if (actionsAt[scene.name] === 'after-details') {
          const mine = rows.filter(r => r.scene === scene.name && r.width === width && r.theme === theme && r.buttons?.length);
          const shown = mine.find(r => r.buttons.every(b => b.whole));
          if (!shown) failures.push(`${scene.name}/${width}/${theme} actions are never whole at any scroll position`);
          else buttonsWhole(shown, `${scene.name}/${width}/${theme}/${shown.state}`, failures);
        }
        if (standalone) await endStandalone(page, scene);
        else await endApproval(host, page, scene, id);
      }
    } finally {
      await page.dispose();
    }
  }
} finally {
  if (report) writeFileSync(report, JSON.stringify({ minimum, rows, failures }, null, 2) + '\n');
  await browser.close();
  await host.stop();
  await web.stop();
}

for (const failure of failures) console.error('GUTTER FAIL', failure);
if (failures.length) process.exitCode = 1;
else if (!sharedOnly) console.log('PASS long approvals, login QR and passkey cards retain four gutters throughout scroll and all decisions are reachable');
