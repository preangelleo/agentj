// 0388 (chairman 12-02, iPhone Air home-screen app): a refused microphone / camera is put right in one tap.
// WebKit (UserMediaPermissionRequestManagerProxy): a refusal is cached per main document (m_deniedRequests) and answers
// every later request WITHOUT a user gesture at once (the push-to-talk press is not one); WebPageProxy::didChangeMainDocument
// → resetAccess() empties it, so a reload asks again — the chairman's own finding (kill + reopen the home-screen app asks).
// 「重新允许」: 1) ask inside the button's tap (a gesture passes the cache → the system asks); 2) refused within FAST_MS =
// no prompt was shown (cached) → mark the kind in sessionStorage, reload through the reload guard (manual), and on the next
// load ask once at once. Every grant stops its tracks at once — permission only: nothing is recorded or shown, the owner
// still taps the mic / camera to use it (P496 kept: a grant never turns into capture). One mark, read and removed before
// asking, so it can never loop. Still refused = the browser / system setting says no → the platform's shortest path.
// Only the owner's tap starts it; a page that comes back hidden waits up to FRESH_MS for its first visible moment.
const KEY = 'aj.permRegrant.v1';
export const FRESH_MS = 60000;
export const FAST_MS = 700;   // a refusal faster than this was not a person answering a prompt
export const KINDS = Object.freeze({ mic: { audio: true, video: false }, cam: { audio: false, video: true } });

/** 'ios-app' · 'ios-safari' · 'android-app' · 'android' · 'mac-safari' · 'desktop' (copy differs per platform). */
export function platform(nav = globalThis.navigator, standalone = false) {
  const ua = String(nav?.userAgent || '');
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && (nav?.maxTouchPoints || 0) > 1);
  if (ios) return standalone ? 'ios-app' : 'ios-safari';
  if (/Android/.test(ua)) return standalone ? 'android-app' : 'android';
  if (/Macintosh/.test(ua) && /Safari\//.test(ua) && !/Chrome\/|Chromium\/|Edg\//.test(ua)) return 'mac-safari';
  return 'desktop';
}
/** iOS 18 moved Safari under 「设置 → App」. The UA's frozen iOS version is ≥ 18 on every later release. */
export function iosMajor(nav = globalThis.navigator) {
  const m = /OS (\d+)_\d+/.exec(String(nav?.userAgent || ''));
  return m ? Number(m[1]) : 0;
}
/** i18n key of the refusal line: 「重新允许」 follows it. */
export const deniedKey = (kind, plat) => `perm.${kind}.denied.${plat === 'ios-app' ? 'app' : 'page'}`;
/** i18n key of the shortest manual path when a reload did not help (the setting itself says no). */
export function pathKey(kind, plat, nav = globalThis.navigator) {
  if (plat === 'ios-app' || plat === 'ios-safari') return `perm.${kind}.path.ios${iosMajor(nav) >= 18 ? '18' : ''}`;
  if (plat === 'android-app') return `perm.${kind}.path.androidApp`;
  return `perm.${kind}.path.${plat === 'android' ? 'android' : plat === 'mac-safari' ? 'macSafari' : 'desktop'}`;
}

export function createRegrant({
  t, toast, toastAction, reload,
  getUserMedia = c => navigator.mediaDevices.getUserMedia(c),
  store = () => sessionStorage, now = () => Date.now(),
  visible = () => document.visibilityState === 'visible',
  onVisible = fn => document.addEventListener('visibilitychange', fn),
  offVisible = fn => document.removeEventListener('visibilitychange', fn),
  standalone = () => false, nav = () => globalThis.navigator,
} = {}) {
  const plat = () => platform(nav(), standalone());
  const stopAll = s => s?.getTracks?.().forEach(tr => { try { tr.stop(); } catch (_) {} });
  function take() {
    let raw = null;
    try { raw = store().getItem(KEY); store().removeItem(KEY); } catch (_) { return null; }
    try {
      const v = JSON.parse(raw || 'null');
      if (!v || !Object.hasOwn(KINDS, v.kind) || !Number.isFinite(v.at)) return null;
      const age = now() - v.at;
      return age >= 0 && age <= FRESH_MS ? v : null;
    } catch (_) { return null; }
  }
  /** No prompt can be shown on this page any more: one mark, then the guarded reload. */
  function reloadAndAsk(kind) {
    try { store().setItem(KEY, JSON.stringify({ kind, at: now() })); } catch (_) { stillDenied(kind); return 'path'; }
    if (reload() === false) { try { store().removeItem(KEY); } catch (_) {} stillDenied(kind); return 'path'; }
    return 'reload';
  }
  /** The owner tapped 「重新允许」 (call inside the tap). → 'granted' · 'reload' · 'path' · 'failed'. */
  async function regrant(kind) {
    if (!Object.hasOwn(KINDS, kind)) return null;
    const t0 = now();
    const r = await ask(kind);
    if (r === 'granted') { toast(t(`perm.${kind}.granted`), 5000); return r; }
    if (r === 'denied' && now() - t0 < FAST_MS) return reloadAndAsk(kind);
    if (r === 'denied') { stillDenied(kind); return 'path'; }
    toast(t(`perm.${kind}.failed`), 5000);
    return r;
  }
  /** A refusal just happened: say so the platform's way with the one-tap button. */
  function denied(kind) {
    toastAction(t(deniedKey(kind, plat())), t('perm.again'), () => { regrant(kind); }, 12000);
  }
  function stillDenied(kind) { toast(t(pathKey(kind, plat(), nav())), 15000); }
  async function ask(kind) {
    let s;
    try { s = await getUserMedia(KINDS[kind]); }
    catch (err) {
      const n = err?.name;
      if (n === 'NotAllowedError' || n === 'SecurityError') return 'denied';
      return 'failed';
    }
    stopAll(s);   // permission only — never capture
    return 'granted';
  }
  async function answer(kind, fromTap) {
    const r = await ask(kind);
    if (r === 'granted') { toast(t(`perm.${kind}.granted`), 5000); return r; }
    if (r === 'denied' && !fromTap) {
      // A browser that wants a tap before it asks: one more tap, inside the gesture. Then the setting is the answer.
      toastAction(t(`perm.${kind}.tap`), t(`perm.${kind}.allow`), () => { answer(kind, true); }, 15000);
      return 'tap';
    }
    if (r === 'denied') stillDenied(kind);
    else if (r === 'failed') toast(t(`perm.${kind}.failed`), 5000);
    return r;
  }
  /** On load: the one mark left by 「重新允许」 → ask once (when visible), say the result. */
  function resume() {
    const mark = take();
    if (!mark) return Promise.resolve(null);
    if (visible()) return answer(mark.kind, false);
    return new Promise(resolve => {
      const until = mark.at + FRESH_MS;
      const fn = () => {
        if (!visible()) return;
        offVisible(fn);
        resolve(now() <= until ? answer(mark.kind, false) : null);
      };
      onVisible(fn);
    });
  }
  return { denied, regrant, resume, platform: plat, _take: take };
}
