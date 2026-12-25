/* vr-cloud-web-cache-1224 (ADR-A209): first script of a page that runs from /r/<release>/. The page names every module app.js needs
   as <link rel="modulepreload" integrity>, in a <template>; the page's module starts only after the browser has found all of them right. Naming them
   is not enough by itself: Chromium fetches a refused module once more when it is imported, and then nobody checks it.
   A browser that cannot check modules (Safari before 17) is sent to the page as it was before: files nobody keeps, language files and
   styles included. It is asked again
   after a week, so an updated phone gets the kept files by itself. window.__ajRelease is what release-heal.js looks at. */
(function () {
  "use strict";
  var state = window.__ajRelease = { failed: "", ran: false, onfail: null, onrun: null };
  var CHECKED = "aj.releaseCheck", me = document.currentScript, own = null, right = [], probes = [], refused = false, reached = false, sure = false, over = false, entry = null;
  var secure = location.protocol === "https:", COOKIE = (secure ? "__Host-" : "") + "aj_plain=1";

  try { performance.setResourceTimingBufferSize(1000); } catch (e) { /* only release-heal.js looks, and does without */ }

  function told() { return document.cookie.split("; ").indexOf(COOKIE) >= 0; }
  function plain() {
    if (over) return;
    if (/[?&]plain(?:&|$)/.test(location.search)) return fail("plain");   // asked for and not given: no third way, no loop
    over = true;
    var had = told();
    document.cookie = COOKIE + "; Path=/; Max-Age=604800; SameSite=Strict" + (secure ? "; Secure" : "");
    if (!had && told()) location.reload();
    else location.replace(location.pathname + (location.search ? location.search + "&" : "?") + "plain" + location.hash);   // no cookies here: the address says it instead
  }
  function fail(what) {
    if (over || state.failed) return;
    state.failed = what;
    if (state.onfail) state.onfail();
  }
  state.fail = fail;   // release.js: the language file was refused before app.js could run
  function start() {
    if (over || entry || state.failed || !own || !sure) return;
    for (var i = 0; i < own.length; i++) if (own[i].rel === "modulepreload" && right.indexOf(own[i]) < 0) return;
    var app = document.querySelector('link[rel="modulepreload"][data-aj-entry]');
    if (!app || !app.integrity) return fail("entry");
    try { localStorage.setItem(CHECKED, navigator.userAgent); } catch (e) { /* blocked storage: asked again next time */ }
    entry = document.createElement("script"); entry.type = "module"; entry.integrity = app.integrity; entry.src = app.href;
    entry.onload = function () { state.ran = true; if (state.onrun) state.onrun(); };   // also when it throws: it ran
    document.head.appendChild(entry);
  }
  // Scripts, styles and modules the page itself names. What a feature adds later answers for itself (release.js).
  document.addEventListener("error", function (e) {
    var n = e.target;
    if (n && n.integrity && probes.indexOf(n) < 0 && (!own || n === entry || own.indexOf(n) >= 0)) fail(n.src || n.href);
  }, true);
  document.addEventListener("load", function (e) {
    if (e.target && e.target.rel === "modulepreload" && probes.indexOf(e.target) < 0) { right.push(e.target); start(); }
  }, true);

  function ask(integrity, query, onload, onerror) {
    var link = document.createElement("link");
    probes.push(link);
    link.rel = "modulepreload"; link.integrity = integrity; link.onload = onload; link.onerror = onerror; link.href = me.src + query;
    document.head.appendChild(link);
  }
  function asked() { if (refused && reached) { sure = true; start(); } }
  var can = document.createElement("link");
  can.rel = "modulepreload";
  if (!can.relList || !can.relList.supports || !can.relList.supports("modulepreload") || !can.relList.contains("modulepreload")) return plain();
  try { sure = localStorage.getItem(CHECKED) === navigator.userAgent; } catch (e) { /* blocked storage */ }
  if (!sure) {   // once per browser version: this file with a wrong integrity must be refused, with the right one it must arrive
    // Chromium from the version this was tested with (vr-cloud-web-cache-1224-browser.mjs) does refuse: asking would only leave a red line in its console.
    refused = /\bChrome\/(?:15[2-9]|1[6-9]\d|[2-9]\d\d|\d{4,})\./.test(navigator.userAgent);
    if (!refused) ask("sha256-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "?wrong", plain, function () { refused = true; asked(); });
    ask(me.integrity, "?right", function () { reached = true; asked(); }, function () { fail("check"); });
  }
  document.addEventListener("DOMContentLoaded", function () {
    if (over) return;
    var list = document.getElementById("aj-modules");               // asked for from here on: the styles went first
    if (!list || !list.content) return fail("list");
    document.head.appendChild(list.content);
    own = [].slice.call(document.querySelectorAll("[integrity]")).filter(function (n) { return probes.indexOf(n) < 0; });
    start();
  });
  // It says it can, but does not tell us about them.
  window.addEventListener("load", function () { setTimeout(function () { if (!entry && !state.failed && (!sure || !right.length)) plain(); }, 15000); });
})();
