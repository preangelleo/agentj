/* vr-cloud-web-cache-1224 (ADR-A209): only on a page that runs from /r/<release>/. This file itself is always fetched from the
   network. When release-start.js did not let the page start (a kept file is damaged, a file did not arrive, a new release has not
   reached every server yet) nobody can press 「更新并刷新」, so the page helps itself: it loads again after 1 s, then after 3 s and
   once more after 20 s with new addresses for every file, and then it stops. A file that came out of the browser's own cache is wrong
   there and stays wrong, so then the first try already uses new addresses. Ten minutes later a newly opened page may try again; a page
   that stopped never does. But when the owner reloads that tab by hand and the wrong file is the browser's own copy (of the last try), the
   network was not asked at all: once more with new addresses, at most three times. Nothing is shown and nothing the owner stored is touched. */
(function () {
  "use strict";
  var KEY = "aj.releaseHeal", DELAYS = [1000, 3000, 20000], LAST = 6, FORGET = 600000, busy = false, state = window.__ajRelease;
  function tries() {                                              // "<how many>.<when the last one was>"
    var v = (sessionStorage.getItem(KEY) || "").split("."), n = Number(v[0]) || 0;
    return Date.now() - (Number(v[1]) || 0) > FORGET ? 0 : n;
  }
  function kept() {                                               // did the refused file come from this browser's cache?
    try { return performance.getEntriesByName(state.failed).some(function (e) { return e.transferSize === 0 && e.decodedBodySize > 0; }); } catch (e) { return false; }
  }
  function broken() {
    if (busy) return;
    if (navigator.onLine === false) return window.addEventListener("online", broken, { once: true });
    busy = true;
    var n;
    try {
      n = tries();
      if (!(n < DELAYS.length || (n < LAST && kept()))) return;
      sessionStorage.setItem(KEY, n + "." + Date.now());
    } catch (e) { return; }                                       // no storage: no way to count, so no reload
    setTimeout(function () {
      try { sessionStorage.setItem(KEY, n + 1 + "." + Date.now()); } catch (e) { return; }
      if (n > 0 || kept()) {
        var own = document.querySelector('link[rel="stylesheet"][integrity]'), secure = location.protocol === "https:";
        var number = ("0000000" + crypto.getRandomValues(new Uint32Array(1))[0].toString(16)).slice(-8);
        if (own) document.cookie = (secure ? "__Host-" : "") + "aj_fresh=" + own.getAttribute("href").slice(3, 11) + number + "; Path=/; Max-Age=34560000; SameSite=Strict" + (secure ? "; Secure" : "");
      }
      location.reload();
    }, DELAYS[n] || DELAYS[0]);
  }
  function works() {                                              // started, and everything the page names has arrived: count from zero again
    if (document.readyState !== "complete") return window.addEventListener("load", works);
    if (state.failed) return;
    if (!("__ajState" in window)) return setTimeout(works, 1000); // app.js still waits for its language file, which may be refused too
    state.onfail = null;
    try { sessionStorage.removeItem(KEY); } catch (e) { /* blocked storage */ }
  }
  if (!state || state.failed) return broken();                    // no state: release-start.js itself was refused
  state.onfail = broken;
  if (state.ran) works(); else state.onrun = works;
})();
