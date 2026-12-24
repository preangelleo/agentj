// vr-cloud-web-cache-1224 (ADR-A209): the root page runs from one release's own directory, /r/<release>/…, which the browser keeps.
// DIR = that directory, or '' where the page is served the old way (a seat's page, a preview, the switch in worker.ts off, a browser
// that cannot check modules): there nothing here does anything.
import VERSION from '../version.js';
const DIR = /^(\/r\/[0-9a-f]{64}(?:\.[0-9a-f]{8})?\/)js\/release\.js$/.exec(new URL(import.meta.url).pathname)?.[1] || '';
const secure = () => location.protocol === 'https:', cookie = () => (secure() ? '__Host-' : '') + 'aj_fresh', attributes = () => `; Path=/; SameSite=Strict${secure() ? '; Secure' : ''}`;
/** A file this page loads by itself (vendor library, picture): out of its own release, so an old page never gets a new file. */
export const asset = (path) => DIR + path;
/** The `integrity` of a script or style added later. version.js was itself checked before the page started. A file it does not
 *  list throws: the caller never gets to add the element. */
export function integrity(path) {
  if (!DIR) return '';
  const hex = Object.hasOwn(VERSION.files, path) ? VERSION.files[path] : '';
  if (!/^[0-9a-f]{64}$/.test(hex)) throw Error(`no digest for ${path}`);
  return 'sha256-' + btoa(String.fromCharCode(...hex.match(/../g).map((x) => parseInt(x, 16))));
}
/** Before a module that is loaded later: it and every module it needs that the page does not have yet, each with its integrity.
 *  Rejects when one is refused; import only after it resolved. The page lists them (rootPage in release-dirs.mjs). */
export async function guarded(path, query = '') {
  if (!DIR) return;
  const row = (document.querySelector('meta[name="aj-late"]')?.content || '').split(';').find((r) => r.startsWith(path + ':'));
  if (!row) throw Error(`${path} is not listed`);
  try {
    await Promise.all([path, ...row.slice(path.length + 1).split(',').filter(Boolean)].map((p) => new Promise((ok, no) => {
      const l = document.createElement('link'); l.rel = 'modulepreload'; l.integrity = integrity(p);
      l.onload = () => { l.remove(); ok(); }; l.onerror = () => { l.remove(); no(Error(`${p} was refused`)); };
      l.href = DIR + p + (p === path ? query : ''); document.head.append(l);
    })));
  } catch (e) {
    if (!('__ajState' in globalThis)) globalThis.__ajRelease?.fail(path);   // the page needs it to start: release-heal.js
    throw e;
  }
}
/** 「更新并刷新」: the next page uses a new address for the same directory, so nothing the browser kept is used again. The Worker
 *  reads the cookie (a random number, nothing about the owner) and keeps it alive; it never answers with another release. */
export function freshRelease() {
  if (!DIR) return;
  const n = crypto.getRandomValues(new Uint32Array(1))[0].toString(16).padStart(8, '0');
  document.cookie = `${cookie()}=${DIR.slice(3, 11)}${n}; Max-Age=34560000${attributes()}`;
}
/** Unpaired: the number goes too, it would tie this phone's visits together. It is the root page's: a seat's page (/<seat>/…) leaves it. */
export function forgetFresh() { if (globalThis.document && globalThis.location && !/^\/[a-z2-7]{8}\//.test(location.pathname)) document.cookie = `${cookie()}=; Max-Age=0${attributes()}`; }
globalThis.addEventListener?.('aj:fresh-release', freshRelease);   // from reload-guard.js
