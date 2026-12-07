// P492: only host-supplied official authorization metadata; never a chat/draft value.
import { t } from './t.js';
import { copyNow } from './copycode.js';
// 0.31.2 (st_pvmk): a remote MCP server's own OAuth page. Unlike the official Claude / OpenAI / Kimi hosts below, its
// authorization server is third-party by nature, so ANY https host passes — and the page always shows that host (`host`,
// as the browser itself parses it: punycode, with a non-default port) so the owner sees where the button goes.
export const MCP_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
function mcpOf(a) {
  if (typeof a.name !== 'string' || !MCP_NAME.test(a.name) || typeof a.url !== 'string' || a.url.length > 8192
      || /[\s\x00-\x1f\x7f-\x9f]/.test(a.url) || a.url.includes('#')) return null;
  let u;
  try { u = new URL(a.url); } catch { return null; }
  if (u.protocol !== 'https:' || u.username || u.password || u.hash || !u.hostname) return null;
  if ((a.code ?? '') !== '' || !Number.isSafeInteger(a.expires_at) || a.expires_at <= 0 || !Number.isInteger(a.round) || !Number.isInteger(a.rounds)
      || a.round < 1 || a.rounds > 3 || a.round > a.rounds) return null;
  return Object.freeze({kind:'mcp',name:a.name,host:u.host,url:a.url,code:'',expires_at:a.expires_at,round:a.round,rounds:a.rounds});
}
export function authOf(a) {
  if (a && a.kind === 'mcp') return mcpOf(a);
  if (!a || !['claude','codex','kimi'].includes(a.kind) || typeof a.url !== 'string' || a.url.length > 8192 || /[\s\x00-\x1f]/.test(a.url)) return null;
  try {
    const u = new URL(a.url);
    const hosts = { claude: ['claude.com','claude.ai','console.anthropic.com','platform.claude.com'], codex: ['auth.openai.com'] };
    if (u.protocol !== 'https:' || u.username || u.password || u.port || u.hash) return null;
    if (a.kind === 'kimi' ? !['auth.kimi.com','auth.kimi.ai','www.kimi.com','www.kimi.ai','kimi.com','kimi.ai'].includes(u.hostname) : !hosts[a.kind].includes(u.hostname)) return null;
    if (a.kind === 'claude' && !u.pathname.endsWith('/oauth/authorize')) return null;
  } catch { return null; }
  if (typeof a.code !== 'string' || a.code.length > 32 || !/^[A-Za-z0-9-]*$/.test(a.code)
      || !Number.isSafeInteger(a.expires_at) || a.expires_at <= 0 || !Number.isInteger(a.round) || !Number.isInteger(a.rounds)
      || a.round < 1 || a.rounds > 3 || a.round > a.rounds) return null;
  return Object.freeze({kind:a.kind,url:a.url,code:a.code,expires_at:a.expires_at,round:a.round,rounds:a.rounds});
}
export function paintAuth(box, a) {
  box.replaceChildren(); box.hidden = !a;
  if (!a) return;
  const mcp = a.kind === 'mcp';   // shows only what the signature covers: the signed url's own host (auth.name is not a signed field)
  const p = document.createElement('p'); p.textContent = t('p332.auth.wait') + ' · ' + (mcp ? t('p0312.mcp.step1', { host: a.host }) : t('ar.urlStep1'));
  const actions = document.createElement('p'); actions.className = 'mailbtns';
  const link = document.createElement('a'); link.setAttribute('data-aj-owner', 'aj-action'); link.setAttribute('data-aj-action-context','dialog'); link.href = a.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
  link.className = 'aj-action aj-action--primary'; link.textContent = mcp ? t('p0312.mcp.open', { host: a.host }) : t('ar.openLink');
  const copy = document.createElement('button'); copy.setAttribute('data-aj-owner', 'aj-action'); copy.setAttribute('data-aj-action-context','dialog'); copy.type = 'button'; copy.className = 'aj-action'; copy.textContent = t('ar.copy');
  const result = document.createElement('span'); result.setAttribute('role','status');
  copy.addEventListener('click', async () => { result.textContent = t(await copyNow(a.url) ? 'ar.copied' : 'r.copy.fail'); });
  actions.append(link, copy, result); box.append(p, actions);
  if (a.code) { const c = document.createElement('p'); c.className = 'arcode'; c.textContent = a.code; const b = copy.cloneNode(); b.textContent = t('ar.copy'); b.addEventListener('click', async()=>{ result.textContent=t(await copyNow(a.code)?'ar.copied':'r.copy.fail'); }); box.append(c,b); }
  const round = document.createElement('p'); round.textContent = t('ar.round', { n:a.round, max:a.rounds }); box.append(round);
  const note = document.createElement('p'); note.textContent = t(mcp ? 'p0312.mcp.cardStep' : a.kind === 'kimi' ? 'ar.kimiLinkOnly' : 'ar.cardStep'); box.append(note);
}
