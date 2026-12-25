# web — the Agent J web client (`m.agentj.app`, public but not indexed; legacy `alpha-web.agentjarvis.net`)

Device side of `../protocol/PROTOCOL.md` §2–§4 and §8–§10: pair with a QR / link (IKpsk2 + 6-digit code typed on the host), resume (IK),
and — since PROMPT-33 — **relay's phone page** on that session (`../parity/DESIGN.md` §a): the whole screen is the Agent's state
colour, history pages (source card + reply card), reader, quote / excerpt, attachments and voice end to end (§10.3 / §10.9),
approval sheet (hold to approve, Ed25519-signed) and question cards, meters, model · effort pill, ≡ menu, keyboard shortcuts;
plus Agent J's pairing, security badge, language, theme, memory / activity / tasks, 全部停下, content-free Web Push.
One host only (N=1). Tier: **"tampering would be detectable"**, not zero-access (badge on every screen; see
https://agentj.app/security/).

| Path | What |
|---|---|
| `public/menu.css` | P187 the menu design system: `--ui-*` (global) and `--menu-*` (menu, inherits global) tokens; every menu page full screen and dark (ADR-P187) |
| `public/index.html` `app.css` | relay's markup + CSS (variables renamed where the design system already has the name; palette names mapped to tokens) + Agent J's screens; no inline style / script |
| `public/app.js` | boot: language, legacy-host redirect, pairing / SAS / removed / error views, Agent name, session hooks, the app-message switch |
| `public/js/*.js` | `relay.js` relay's page script (one module: its sections share state) · `api.js` the adapter (relay call → §10 message) · `snap.js` messages → relay's snapshot + history view · `session.js` Noise, frag, padding, pacing · `blobs.js` uploads · `wav.js` 16 kHz WAV · `speak.js` on-device read aloud · `store.js` IndexedDB + sealed drafts / input history · `controls.js` · `push.js` · `settings.js` (F13 Settings panel: pref_set, reply text size, update app, Add to Home Screen, read-only safety rows) · `md.js` (relay's Markdown, DOM only) · `t.js` · `ui.js` · `boot.js` (head, launch colour) · `friends.js` (0.16, PROTOCOL §17.7: the read-only `/friends` page — list, conversation, details / usage, my card, add by ID, policy groups — and the friend-request / friend-question cards in the sheet; no field sends text to a friend) · `qr.js` (QR encoder for the friend share link, byte mode level M, no library) |
| `public/js/usagedlg.js` `ctmanage.js` | P207: the Weekly / 5H numbers in the global centred dialog; Settings → 通讯录 (list / search / add / edit / delete, vCard / CSV import in frame-sized pieces + export, signed 「加入邮件白名单」). The one dialog look = the `--dlg-*` tokens at the end of `app.css` (ADR-P207-dialog) |
| `public/assets/` | relay's rocket masks + whoosh (copied from `pwa/assets/`) |
| `public/brand/…` + `public/favicon.ico` `apple-touch-icon.png` | **build copies** of `../brand/` (set `web`: tokens, base.css, `lang.js`, `ui.js`, self-hosted fonts, shield + PWA + status logos); never edit here |
| `i18n/web.zh.src.json` → `web.zh.json` | Chinese UI text: write the source, run `python3 agentjarvis/i18n/polish.py --surface web web/i18n/ --model qwen/qwen3.6-flash` (sinify; since 0.15 the whole web dictionary is polished with this model and `static.test.mjs` checks with it; cache `../i18n/cache/web.json`, log `../i18n/log/web.md`, commit both); `web.zh.override.json` = human fixes that win over the polish |
| `i18n/web.en.json` | English UI text, written on its own (same keys and `{placeholders}`); wording rules in `../i18n/TERMS.md` |
| `public/i18n.js` | **build output**: both dictionaries as an ES module (CSP: the page cannot fetch JSON). Runtime = `window.AJLang` (`brand/lang.js`): 中文 default, `?lang=en` or the switch (pairing screen + Settings), saved in `localStorage["aj.lang"]`, `<html lang>` follows; `` `code` `` in dictionary text renders as `<code>` |
| `public/sw.js` | service worker: push display only (「有新回复」/「有一个请求等你批准」, English when the page registered `sw.js?lang=en`), no fetch handler, no cache (every load comes from the network, so the version hash stays the whole story); `SW_VERSION` is bumped with each shell redesign so phones take the new worker at once |
| `public/manifest.webmanifest` | install to home screen (iOS needs it for push): name "Agent J", icons `brand/img/icon-{192,512}.png` + `icon-512-maskable.png`, colours = tokens (`background_color` = `theme_color` = Sooty; the maskable stands on Sooty because Android's splash takes the maskable icon first — P364; `theme-color` meta is Lotion / Sooty by scheme, Sooty at an installed Android app's launch) |
| `public/proto/{noise,wire}.js` | **build copies** of `../protocol/*.js`; never edit here |
| `public/version.json` / `version.js` | SHA-256 per shipped file + `combined`; `version.js` is the same manifest as a module (CSP `connect-src` allows only the relay, so the page cannot fetch JSON) |
| `pack.mjs` → `public/.packed/` | br + gzip twins of the public files, `<sha256 of the original>.br\|.gz`, and `index.json` (ADR-A208). `wrangler deploy` / `wrangler dev` run it first (`[build]` in `wrangler.toml`, about 13 s). Generated, not committed, not in `version.json`, not reachable by URL: the Worker sends a twin under the original's address, and the original when there is none. It also holds the release folders: the home page that points at `/r/<D>/…`, and the files of the previous release (ADR-A209) |
| `release-dirs.mjs` | what belongs to `/r/<D>/`, and how the home page is derived from `index.html`: addresses, `integrity`, the list of every module with its digest, the two scripts below; nothing else. Used by `pack.mjs` |
| `releases.json` | the digests we published ourselves, oldest first. A deploy carries a previous release only if it is in here; add one with `node pack.mjs --record` (see Deploy) |
| `back.mjs` | go back to an older release in one step (see Deploy, "Going back") |
| `public/js/release-start.js`, `release-heal.js`, `release.js` | only on the home page made by `release-dirs.mjs`. `release-start.js` starts the page when the browser has checked every module against its digest, and sends a browser that cannot check them to the plain page (`__Host-aj_plain`, one week). `release-heal.js` reloads a page that did not start, at most three times in a row (after 1, 3 and 20 seconds). `release.js` gives code that loads something later its address and its digest: a new script or style needs `integrity(path)`, a new `import()` needs `guarded(path)`; `test/vr-cloud-web-cache-1224.test.mjs` fails on one without |
| `build.mjs` | copies proto + brand, writes `i18n.js`, syncs the Chinese text inside `[data-i18n]` / `[data-i18n-attr]` of `index.html`, writes the manifest; `--print-hash` prints `combined` from the sources without writing. In the public export (web/ without `../brand`) the committed `public/brand/` copy is the source — same bytes, same hash |
| `worker.ts` + `entry.ts` + `wrangler.toml` | Worker `agentjarvis-web` (`worker.ts` has no imports; wrangler starts `entry.ts`, which passes on only the handler and the Durable Object, because workerd refuses text constants as exports) on `WEB_HOST` + `LEGACY_WEB_HOST`; page routes `SPA_PATHS` (`/friends`, exact) are served as `index.html`; any other host / non-GET/HEAD / malformed relay URL → 404; CSP `connect-src` = `RELAY_URL` + `LEGACY_RELAY_URL` exactly, security headers (`webHeaders()`), `noindex` |
| `test/serve.mjs` | `startWebServer({port:0, relayCsp:'ws://127.0.0.1:*'})` → `{url, port, stop}`, same headers as the Worker |
| `test/fakehost.mjs` | JS fake relay+host (responder, real noise.js) speaking §8 + §10 (say, blobs + WAV check, hist_* + frag, question, meter, models, menu, say_cancel, slash); verifies answer signatures with wire.js; `p33:false` = an older host; not a relay implementation |
| `test/browser.mjs` | own headless Chromium (never :9222), fake camera + microphone, page helpers |
| `test/parity_cases.mjs` | one named case per `../parity/features.json` id (pwa + agentj-only), driven by `screens.mjs` |
| `test/sidebyside.mjs` | relay's `pwa/index.html` (stub endpoints) next to this client, 10 states → `reports/qa/parity/shots/` |
| `test/settings.mjs` | F13 Settings + density cases (parity format) against `fakehost.mjs` (answers `pref_set` per C6, `prefSet:false` = a host before 0.15) → `reports/qa/release-0.15/settings-*.png` |
| `test/p71_friends.test.mjs` · `test/p71_friends.mjs` | 0.16 friends: Agent ID / mbox vs `protocol/vectors/peer-id.json`, `friendAnswerMessage`, the six control objects, QR → jsQR, `/friends` route · the page + both cards in Chromium against `fakehost.mjs` (`fake.friends(sampleFriends())`, signatures verified), audited shots → `reports/qa/p71/web/` |
| `public/js/renew.js` · `worker.ts` `rtEndpoint` · `test/p122.test.mjs` · `../tests/e2e_p122_stay_signed_in.mjs` | P122 (PROTOCOL §12.1): the renewal-ticket cookie (`/.aj/rt`, HttpOnly, same-origin POST only) and the restore without a QR; `store.js` keeps the X25519 device key wrapped where WebKit cannot store it (bug 312279) · vectors + Worker endpoint · Safari-engine e2e (Playwright WebKit, `AJ_PLAYWRIGHT_MODULE`) |
| `public/js/scan.js` · `test/p73_scan.test.mjs` · `test/p73_scan_page.mjs` · `test/p73_scan_evidence.mjs` | F29 (ADR-A177) QR scanner: 1080p request, centre-square / smoothed / inverted / whole-frame tries, 10 s hint · compact pairing link + jsQR on simulated screen photos (`p73_scan_lib.mjs`) and the real iPhone screenshot (`fixtures/p73/`) · real page in Chromium with a fake 1080p camera → scan → pair, 10 s hint · old-vs-new grid → `reports/qa/p73/f29/` |
| `public/js/rvpair.js` · `test/p190.mjs` · `test/p190.test.mjs` | P190 (PROTOCOL §27) reverse pairing: the unpaired page's code (a throw-away rendezvous channel the page holds as a relay "host") and the paired remote's card (same 6 digits on both screens, signed §24 dev_add `rv` + dev_confirm); app.js scanner modes `pair` / `any` / `rv`, the header scan icon, camera hold = scan, scanned text into the field · end to end in `../tests/e2e_p190_reverse_pair.mjs` |
| `public/js/pairpage.js` · `test/p210.mjs` | P210 「连上你的电脑」: the unpaired page as numbered, mutually exclusive method cards (方法一 a paired remote scans this device · 方法二 `agentj pair` in the computer's terminal, with copy icons and the `--link` paste box · 方法三 the account dashboard); visible cards renumbered, 「以前在这台设备上配过？」 (Face ID) apart at the bottom · zh/en × light/dark × phone/desktop shots + checks → `reports/qa/p210/screens/` (`AJ_P210_TAG=before` for the old page) |
| `public/js/search.js` · `../protocol/search.js` · `test/p188.mjs` | P188 (PROTOCOL §28) 搜索聊天记录: the header 🔍 / ⌘K card — the pages on the phone at once, older ones from the computer (`hist_find`, capability `hfind`), the shared fold / terms / score (vectors `../protocol/vectors/p188-search.json`), ≤ 20 cached result pages sealed as `srch` (← → / swipe), jump + flash · the real page against `fakehost.mjs` (its `hist_find` = `protocol/search.js`), shots → `reports/qa/p188/screens/` |
| `public/js/theme.js` · `test/p169.mjs` | P169 (PROTOCOL §23) the owner's theme from the computer: state / card colours as CSS variables, the chat page's top-left logo (relay.js `paintLogo` → `themeLogo()`), the Send glyph mask, own robots or the dots (busy.js `busyLook()`); every field re-checked, images as revoked-on-change blob: URLs; locked screens stay official · real page against `fakehost.mjs` with messages made by the real host code (`agentj.theme`), zh/en × light/dark shots → `reports/qa/p169/screens/` |
| `public/js/cardsync.js` · `public/js/upgcard.js` · `test/p203.mjs` | P203 (PROTOCOL §29): on ready / back in front the page asks for a signed snapshot of the cards still waiting (`cards_get`, cap `cards1`) — missing ones arrive, ones it showed that the computer no longer lists close (past their deadline → 「已过期」); every card module exports `ids()` / `prune(gone)` · the upgrade confirmation card: ≡ /update and Settings 「升级电脑上的 Agent J」 ask `upg_check` first (cap `upg1`), the computer's own `upg_card` (the Agent ran `agentj update apply`), 「现在升级」 = the signed /update · against `fakehost.mjs` (`cards`, `askSilently` / `forget`, `upgCard` / `upgDone`), zh/en shots → `reports/qa/p203/` |
| `public/js/toolorder.js` · `public/js/toolsort.js` · `test/p340_e.test.mjs` · `test/p340_e.mjs` | P340 E (#45): the five composer buttons' order (`ui.composer_buttons`, a permutation of file · image · camera · mic · full; default today's order) — toolorder.js keeps it (host broadcast wins when the host has the key; else `localStorage aj.toolOrder`) and re-appends `#tDoc #tPhoto #tCamera #mic #tFull`; toolsort.js is Settings → 语言和外观 → 「输入框按钮顺序」 (`#set-tools`, `#set-tools-reset`): mouse drag, touch hold-then-drag, tap-then-tap, ← → / Home / End, Esc puts a picked one down (layer rank 41), one debounced `pref_set` · pure logic · the real page against `fakehost.mjs` incl. a second remote and an older host, 350 / 390 / 690 / 1440 × zh/en × light/dark → `reports/qa/p340/e/` (gate `p340e-phone`) |
| `public/js/jcards.js` · `public/cards.css` · `test/p360.mjs` | P360 Agent J Cards (PROTOCOL §34, spec `../docs/specs/AGENTJ-CARDS-SPEC.md`): cards 6+ in the logo menu (Wallet stack, fixed: card min(screen − 2 × logo margin, 360) × 220 px, 44 px peek, left edge = the logo's, then the deck scrolls; design sheet `test/p360_design.mjs`), the header's + per page (`PLUS`), card links (`href` / `jlink`), `card/<id>#<anchor>` + `jcard_open`, @cards, one card's page drawn from a built-in template (`notes` · `checklist`) with what the computer read, buttons → the computer-rendered message on the official confirm card (or a draft), Settings → Cards (`#set-cards`, `jcard_set`); `cards.css` = the cards global CSS (accent fill + ink pairs locked to `host/agentj/jcards.py`) · the real page against `fakehost.mjs` answering from `host/tests/fixtures/p360_cards.json`, 360 / 390 / 412 × zh/en × light/dark → `reports/qa/p360/` (gates `p360-phone`, `p360-host`) |
| `public/js/webhooks.js` · `test/p366-hooks.test.mjs` · `test/p366.mjs` · `test/p366-fixture.mjs` | P366 Settings → 「Webhook」 (AGENTJ-HOOKS-SPEC §8.3): `hook_list` → `hook_list_res` (today N / 1000 · 在线 / 未连接; live hooks, resident first, pending 「等你批准」, paused; ended ≤ 24 h greyed; 「最近投递」 ≤ 50 with the Agent's verdict), `hook_set` pause / resume / revoke (revoke after the confirm card), 复制地址 (a URL-token hook's `/<令牌/token>` placeholder is never copied — 「完整地址在电脑上」), `hook_changed` → one debounced re-read while open; no secret is ever shown or asked for. `src.via: "hook"` pages say 「Webhook」 (snap.js, relay.js) · unit (minimal DOM) · real page against `fakehost.mjs`, 390 / 1440 × light/dark (+ en) → `reports/qa/p366/{before,after}/` (gate `p366-phone`; `P366_BEFORE=<old public/>` = before shots) |
| `public/js/seatscope.js` · `public/js/seats.js` · `worker.ts` `seatRoute` / `seatManifest` · `test/p545.test.mjs` · `test/p545.mjs` | P545 (PROTOCOL §40, FEEDBACK #309) one address per seat, `m.agentj.app/<seat id>/`: the Worker serves the page under the seat path (308 from `/<seat id>`), its own manifest (id / start_url / scope, 「Agent J · <name>」, `?c=` passkey hint) and renewal cookie path; seatscope.js (first in `<head>`) suffixes localStorage keys with `@<seat id>`, store.js / longrec.js name the databases `…@<seat id>`; seats.js = seat id, routes, the origin's seat list (root 「选择要连接的席位」), install hints; app.js: another seat's link → its page, seat-only passkey / ticket restore, the seat's address in the 「添加到主屏幕」 hint + Settings 「本席位专属网址」, root → seat move (copy once, root `movedTo`, dropped with the seat's unpair), root with one known seat → that seat · vectors / Worker / scope unit · real host ×2 + relay + Chromium walk, shots → `$AJ_P545_SHOTS` |

| `public/js/ontop.js` · `test/p551.test.mjs` · `test/p551.mjs` | P551 (#316 #318 #320) confirmation cards on top: the approval / question sheet, the confirm sheet and the elevate / sign-in QR / secret cards are one CSS tier (`--z-confirm` 150, latest card on top via `--ontop-n`; notices `--z-notice-top`, safe-area paint `--z-chrome`) and layers.js `TOP_RANK` (Esc / Back reach the card first). A new card takes the focus (长按批准 / the main button) and gives it back on close (a dialog's typed words stay). The sheet floats out of the chat stage (`.ontop-float`, scrim + card to `<body>`) when anything covers the stage, and moves INTO an open modal `<dialog>` (top layer, inert outside) until the card or the dialog closes. Settings → 安全 「跟随 AI 编程工具」 (full name 「跟随 AI 编程工具（Harness）」 in the confirm title, = host `approval_level.NAME`) = the 4th `approval.level` (`harness`) in the same picker (2 × 2 at ≤ 420 px): red confirm → signed `approval_set` → the host always asks Face ID (`passkey_required`), `no_passkey` = plain words. Owner ③ unbinds: another remote (`public/js/remotes.js`, `dev_unbind`) and WeChat (`public/js/wechat.js`, op `unbind`) go through `controls.signedWriteFa` + `settings.faceIdStep(res, FA_UNBIND)` (「用 Face ID 解绑」; same signed object resent with `fa`; `no_passkey` / `passkey_failed` in plain words); unbinding THIS remote and WeChat setup / verify stay plain signed writes; `fakehost.mjs` `st.remotes.passkey` / `st.wechat = {bound, passkey}` (unset = an older host) · static half (web-unit) · the real page against `fakehost.mjs`: a card over the 「转发到邮箱」 dialog and over a modal `<dialog>` (elementFromPoint at its centre, focus, Esc, a real tap), 390 / 1440 × light / dark (+ en) → `reports/qa/p551/{before,after}/` (`P551_BEFORE=<old public/>` = before shots; gate `p551-phone`) |
| `public/js/cues.js` · `public/js/sfx.js` · `public/assets/cue-*.mp3` · `test/p575.test.mjs` · `test/p575.mjs` | P575 (#390) state-change sounds + 全部完成: the page colour (body `data-conn` / `data-status` / `data-kind`) → `idle` `working` `waiting` `question` `offline`; connected + main Agent idle + 在办 0 after a turn with background tasks (`ALL_DONE_NEEDS_TASKS=true`; a plain reply keeps the green tick) → `all-done` instead of the green tick. A colour must stay 400 ms (a burst merges into its last colour, ≤ 2 s), the same sound is not repeated within 2 s, a newly popped approval / question card says its colour (one sound with the orange it brings); (re)load, a drop and back to the same colour and a hidden page are silent. One cue `<audio>` (src swapped, never two at once; waits for the Send whoosh) through sfx.js's one gain = the one 提示音音量; unlocked by the page's first tap / key (app.js). Settings → 阅读和声音: 「状态切换提示音」 5 switches + 「全部完成提示音」, each with a line-icon 试听; `localStorage aj.cueOff` (comma list, absent = all on) · pure logic + the player with a fake clock / AudioContext · the real page against `fakehost.mjs`, 390 × light/dark × zh/en → `reports/qa/p575/{before,after}/` (`P575_BEFORE=<old public/>`; gate `p575-phone`) |
| `public/js/owner-queue.js` · `test/p0378-queue-drop.test.mjs` · `test/p0378-queue-drop.mjs` | 0378 (0.30.78, chairman 11-26; PROTOCOL §10.2b) the queue panel removes waiting messages: a × on each row (`{t:'queue_drop', turns:[page id]}`) and 「清空」 (`{t:'queue_drop', all:true}`; never stops the running turn — that stays 「关闭上一条任务」), both shown only when the computer announces `queuedrop1` (`api.canQueueDrop()`), never for the page the Agent is on; a control is disabled while in flight and comes back with the failure line after a refusal (`skipped`) or 8 s without `queue_dropped`. Rows leave with the ordinary history update on every remote. `phone-activity.js` `queueGone(p)` is the one mapping of the host's markers: `end:"stopped"` + `card.dropped` → the page's own 「已从排队中删除，没有发送」 (no reply text, so the reply buttons are disabled); `end:"failed"` + `card.undelivered` and `end:"stopped"` + `card.unconfirmed` (removed while a copy may still run) leave the queue and show the host's reply text as an ordinary reply; none of the three shows the working robot. `say_state cancelled why:"dropped"` never refills the field (`"stopped"` still does) · minimal-DOM unit + the real page against `fakehost.mjs` (`st.queueDrop`: `false` an older host, `'mute'`, `'skip'`), 390 / 1440 × light / dark × zh / en → `reports/qa/p0378/` (`P0378_OUT` overrides; `P0378_BEFORE=<old public/>` = before shots) |
| `public/js/pending-cards.js` · `test/vr1224-{path,rounds,cases}.mjs` (+ `vr1224-lib.mjs`, `vr1224-host-bridge.py`) | vr-cloud-pending-cards-1224 (PROTOCOL §10.2c) 待审批: the host's list of confirmations nobody has dealt with, behind the reply card's bottom-left disc, which is a stamp in both states (stuck → **待审批 + count** → interrupt / queue → the plain stamp = `/pending`, `js/hotkey.js`); `/pending` or `/待审批` sent while something waits opens the list instead of using a turn; an interrupt or queue that steps aside is a row at the foot of its sheet, with a put-away fingerprint card). A row opens that message (older pages come from the host), and once it is dealt with the next one opens, oldest first; after the last the newest page. The page number leaves the walk. Taps send the words they always sent plus `pend`, through the outbox when offline. Without `pend1` the disc stays 「分享成网页报告」 with its old icon and default · real Chromium against the real `serve.Host` behind `fakehost.mjs` |
| `public/js/stuck-session.js` · `test/p0311-stuck-session.test.mjs` · `test/p0311-stuck-session.mjs` | 0311 (chairman 12-04) stuck shared session: the host's `status.stuck` (`{why, s}`; malformed → not stuck; dropped on disconnect / new session generation; ignored under 全部停下) turns the reply card's bottom-left disc into 「恢复会话连接」 (same `.wrbtn` slot; the hot key / queue / interrupt / pending discs step aside) and makes every owner Stop (`api.slash('stop')`, the one choke point) start rescue.js's signed `rescue_do {action:"repair"}` (`repairNow()`, one run at a time, no confirm sheet) instead of `/stop` · sanitize / slot / Stop / estop units · the real page against `fakehost.mjs` (signature verified, geometry unchanged, 390 / 1440 × light / dark shots) |
| `public/js/authcard.js` `mcp` · `selfheal.js` · `chatheal.js` · `authrescue.js` · `test/p0312-mcp-auth.test.mjs` · `test/p0312-mcp-auth.mjs` | 0.31.2 remote OAuth MCP sign-in for the hosted session: a notice whose `login` carries a valid `mcp` name (`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`; its tag is the usual 16-hex `health` or the literal `"mcp"`) reads 「授权「{name}」」 and goes the same notice route (`auth_start {kind, notice, health}`; the name never leaves the phone); an invalid name is ignored. `authOf` has a separate `kind:"mcp"` branch (https, any host, no userinfo / fragment / whitespace / control chars, ≤ 8192, no code) that returns `{name, host}`; the open button names the host (「打开 {host} 的授权页」). The rescue flow `route:"mcp"` (title 「MCP「{name}」授权」, two steps, 「填写」 = reopen the secret card) and the secret card (`auth.kind:"mcp"`, signed fields unchanged: kind · url · code "" · expires_at · round · rounds — the name is not shown there) use it; claude / codex / kimi keep their official-host lists · units (authOf accept / reject, loginOf / carry, chatheal label, flow box, card) · the real page against `fakehost.mjs`, 390 / 1440 × light / dark + en → `reports/qa/p0312-mcp/{before,after}/` (`P0312_MCP_PUBLIC=<old public/>` = before) |
| `test/density_shots.mjs` | `node … density_shots.mjs <tag>` → `reports/qa/release-0.15/density-<tag>.{desktop,mobile}.png` + the measured geometry (JSON) |

Cue provenance and licensing conditions / 提示音来源与许可条件: see [CUE-LICENSE.md](public/assets/CUE-LICENSE.md); generation-time eligibility, attribution waiver and standalone source-export clearance remain unverified / 生成时资格、免署名与源码独立分发授权仍未证实。

## Build & test
```bash
python3 agentjarvis/i18n/polish.py --surface web web/i18n/ --model qwen/qwen3.6-flash   # after changing web.zh.src.json
node web/build.mjs                    # after any change in public/, i18n/, brand/ or protocol/
node --test web/test/*.test.mjs       # static rules, proto + brand byte-identity, i18n (keys, placeholders,
                                                  # polish --check, no internal terms from i18n/glossary.json), manifest, Worker
node web/test/screens.mjs             # own headless Chromium (never :9222): §0 security regressions (P33-X01 / X02;
                                                  # AJ_SECURITY_ONLY=1 alone) + flow checks + every screen at 360×800 /
                                                  # 1440×900 × light/dark × 中文/English, audited (overflow, tap ≥ 44 px, console
                                                  # errors, off-origin requests) + language persistence + 160 parity cases;
                                                  # shots → /tmp/aj-web-shots/, results → reports/qa/parity/web-web_test_screens.mjs.json (parity format)
                                                  # (AJ_QUICK=1 two gallery combos · AJ_PARITY_ONLY=id,… · AJ_NO_PARITY=1)
node web/test/sidebyside.mjs          # relay vs Agent J screenshots (reports/qa/parity/shots/*-pair.png)
node web/test/settings.mjs            # F13 Settings + density (AJ_SETTINGS_ONLY=case,… runs a subset)
```

Design: relay's phone page (its ADR-033 … 052): the page IS the state colour (idle green, working blue with a light running along
the top, waiting orange with breathing edges, question purple, offline / stopped grey; dark theme = the same hues deepened), the
water level = context window, the two grey rules = weekly / 5-hour quota. Agent J's pages (pairing, …) are the brand canvas.
Storage (P545: on `/<seat id>/` every key below is `<key>@<seat id>` and the databases are `agentjarvis@<seat id>` / `agentj-rec@<seat id>`; the root page keeps the plain names): localStorage holds only `aj.a2hs`, `aj.readerFs`, `aj.chrome`, `aj.fontScale` (Settings → reply text size, 0.8 … 1.6) (+ lang / theme from brand/lang.js; Settings writes `aj.theme` itself since P171); drafts and the ↑↓
history are AES-GCM sealed in IndexedDB (`draft`, `ihist`; key `local`, non-extractable, in the same IndexedDB — it stops a
casual read of the stored files, not code running in this origin or a copied browser profile) and wiped, with the key, by
重新配对 / 解除配对 / a new pairing and as soon as the computer revokes the phone.
Sends are bound to one session generation and one computer (P33-X01 / X02): nothing queued before a reconnect is sent after
it (unsent words stay in the field; uploads resume after `ready` to the same computer only); unpair / re-pair / revoke drop
every upload, queued send, the tray and the field. Markdown (`md.js`) is bounded: tables ≤ 32 × 300 / 4 000 cells, ≤ 20 000
elements; links https / http / mailto only, with the real host shown when the words differ.

With `card_receipt1` negotiated, `js/card-receipt.js` reports two display observations for the original ordinary question broadcast. `received` follows acceptance by the existing question model. `visible` follows two animation frames and checks the heading and first choice in the focused and unobscured chat sheet. The browser sends the stage, card kind, card ID and nonce on the current paired connection. A matching live duplicate can offer each stage once more within the original window, up to 60 seconds. Closing the question or changing connection generations drops the pending observations. The owner still submits an Ed25519-signed §10.7 answer through the existing controls. `test/p0378-question-receipt.mjs` checks the real web client and its Noise connection to the test host.

## Driving it (e2e) — relay's ids
States: `window.__ajState` / `#status[data-state]` = `idle connecting waiting-host pairing awaiting-approval ready revoked error`;
`body[data-view]` = `pair sas chat mem act tasks revoked error`; `body[data-status]` = relay's `idle working waiting unknown`
(+ `data-kind=question`), `body[data-agent]` = the host's status, `body[data-conn]` = `on|off`, `body[data-sheet]` = `1` when the
sheet is up.
Pair: open `<url>#p=…` (or `#pair-link` + `#pair-go`) → 6 digits in `#sas` → host approves → `ready`. Removed: `#repair`. Error: `#retry`.
Pages: `#deck` · source card `#om[data-src=leo|dev|host|agent|sys|task|cmd]` (`#omLabel`, `#omText`, `#omQuote`, `#omMore`,
`#omAtt`) · reply card `#rm` (`#words`, `#agent` = the Agent name, `#rmTime`, `#pg` "n / total", `#cmdx`, `#localNote`) · actions
`#readBtn #speakBtn #fwdBtn #copyReply #replyBtn` · landscape `#pgPrev #pgNext` · reader `#rd` (`#rdSlider #rdPlus #rdMinus #rdClose`).
Composer: `#input` + Enter or `#send`; `#sayCancel` (P328: one × — takes back this phone's send in flight or a say still queued;
while the Agent works (blue) with nothing of ours to take back it is `slash stop` = stop the running turn, ≤ 1 per 2.5 s; a harness
the phone cannot stop says so in /stop's own answer — host ADR-P328); `#clr`; tools `#tDoc #tPhoto #tCamera #mic #tFull` (inputs `#fDoc #fPhoto #fCamera`);
tray `#tray .chip[data-st=up|ready|held|failed]`; quote strip `#qbar` (`#qbJump #qbX`); grants `#grant-bar` / `#grant-off`;
≡ `#slashBtn` → `#menu` (`[data-run]` one-tap commands, `[data-estop]`, `[data-slash]` insert); `/` list `#sug`; voice bubble `#ptt`.
Sheet: `#sheet` (`#sheetTitle #tool #cmd #why #askTags #askLeft #apprDeny #apprAllow #apprBatch #qs .opt #askSend #askCancel
#sheetClose`), `#pendTag`. Header: `#orb` (type size), `#meta` (`#metaModel #metaEffort`), `#mWeek #m5h #water`, `#badge`,
`#setBtn` → `#settings` (F13: `#set-close #set-back`, `[data-set-lang]`, `[data-set-theme]`, switches `#set-speak #set-wake`, `#set-font-minus #set-font-plus #set-font-val #set-font-reset`, `#set-push`, `#set-refresh`, `#set-a2hs` / iPhone guide `#set-ios`, `#keysBtn` → `#keys`, `#set-computer #set-phones #set-unpair`, read-only `#set-risk(-cmd) #set-mode(-cmd)`, `#set-status`; keys `s`, ⌘, / Ctrl+,), `#aj-menu` (`#brand-name #open-mem #open-act #open-tasks #push-row #push-on #menu-about #unpair`).
Agent J: `#estop-banner` / `#resume`, `#confirm` (`#confirm-yes #confirm-no`), `#badge-panel` / `#version-hash`.
Friends (0.16): `/friends` (`#add=AJ-…` prefills and is stripped) → `#friends-view[data-fv=list|chat|detail|card|add|groups|group]` (`#fr-back #fr-title #fr-status`, `#fr-open-card #fr-open-add #fr-open-groups`, `#fr-list .fr-item[data-id]`, `#fr-pending`, `#fr-msgs .fr-msg--in|--out`, `#fr-open-detail #fr-group #fr-usage #fr-block #fr-delete`, `#fr-my-id #fr-qr #fr-discoverable #fr-owner #fr-intro #fr-card-save`, `#fr-add-id #fr-add-note #fr-add-go #fr-sent`, `#fr-groups .fr-gitem[data-id] #fr-group-new #fr-g-* #fr-g-save #fr-g-delete`); menu `#open-friends`; sheet `#frAsk` (`#frAskGroup #frAskAllow #frAskDeny` · `#frQSend #frQSkip #frQTell`).
Local relays must be `ws://127.0.0.1:<port>` (what `parsePairing` accepts besides `wss://`).

## Hosts (rename to agentj.app, one version cycle of overlap)
- Relays: `allowRelay()` accepts exactly `wss://relay.agentj.app` and `wss://alpha-relay.agentjarvis.net` (pairing links from
  hosts not yet updated carry the old one; the same relay Worker answers on both and the channel meets either way).
- `alpha-web.agentjarvis.net` serves the same page. Before anything else `main()` checks that origin's IndexedDB
  (`agentjarvis`, name unchanged on purpose): no approved `host` record → `location.replace('https://m.agentj.app' + path +
  query + fragment)` (a `#p=` link arrives whole); a pairing → the phone keeps working there. Tested in `screens.mjs` §5
  through CDP Fetch interception (no network).

## Verify the deployed page (anyone)
`node web/build.mjs --print-hash` on the public source must equal the hash in the badge panel; stricter: download each
served file and compare with `version.json`. The home page `/` is derived from `index.html`, so compare `index.html` at
`/abcdefgh/` (any 8-character seat address serves it unchanged), and `/r/<D>/<path>` with the same list.

## Deploy (CEO only)
1. `node build.mjs`, then the tests.
2. `node pack.mjs --record` writes this release's digest into `releases.json`. Commit it with the release.
3. `wrangler deploy` from this directory with your own account (`account_id` in `wrangler.toml`), to everybody at once.
   **The very first deploy with `/r/`: `AJ_WEB_PREVIOUS=none wrangler deploy`** (the site does not know releases yet).

The build first copies the release that is live now, so pages already open keep working. What it does depends on
`x-agentj-releases` of the live `/version.json`:

| The site says | Meaning | The build |
|---|---|---|
| one or two digests | the releases it serves | copies the previous one, if `releases.json` has its digest; every file is checked |
| `off` | `RELEASE_CACHE` is not on | goes on without a previous release |
| `unavailable` | the site cannot read its own list | stops |
| nothing | an older site, or something in between removed it | stops |

If it stops, a person decides: `AJ_WEB_PREVIOUS=<public folder of the live release>` (it must be in `releases.json` too), or
`AJ_WEB_PREVIOUS=none` (pages that are open now need a refresh). **"Not in releases.json"**: check out the source of the release that
should be live, run `node build.mjs --print-hash`. Same digest: it is ours, record it with `node pack.mjs --record <its public folder>`.
Another digest: treat the site as changed by somebody else and use `none`.

Rules for every release:
- **Whenever files change, raise the version** (`cache-generations.json`), above all for a security fix. A page that is open compares only
  the version text: with the same text it never offers the update and stays on the old files until it is opened again. `pack.mjs`
  warns about it.
- **No gradual deployment by percentage.** The page and its files would come from different releases, and pages would fail at random.
- **After somebody else changed the live site, even briefly:** cleaning up is not enough. Publish a new release with a different
  digest (raise the version) and `AJ_WEB_PREVIOUS=none`. The same digest means the same addresses, and a phone may have kept what
  it got from them. Checked files cannot run changed; the PDF worker, the plain page and seat pages have no such check, but nothing
  of them is kept, so they are right again once the site is. Fonts and pictures of the home page are not checked: a changed one stays
  until that new release.

To take a bad release down, deploy with `RELEASE_CACHE = "current"` (previous release gone) or `"off"` (nothing is kept by browsers) in
`wrangler.toml`; the site is then not asked for the previous one. Going back from `off` to `on` starts without a previous release.
Any other value, other case included, or the setting missing, twice or outside `[vars]`: the build stops. A remark behind it is fine.
If the live site got one another way (dashboard, `--var`), it acts as `off`, and `/` and `/version.json` say so in `x-agentj-setting`.

### Going back
From the **newest** source, in this directory:

```
node back.mjs <commit or tag of the older release>              # one step: checks, packs, deploys
node back.mjs <commit or tag of the older release> --dry-run    # everything but the upload
AJ_WEB_PREVIOUS=none node back.mjs <commit or tag>              # the newer release is dangerous: do not carry its files
```

It takes the older source out of git into a temporary folder, gives it the `releases.json` of this checkout and runs `wrangler deploy`
there. Pages of the newer release that are open keep working. Do not check out the older source and deploy it: its own list is too old
to name the live release, so it stops. It also stops when the older release was never recorded, or when the live one is not in the list
here either: get the newest source first; if that does not know it, treat the site as changed by somebody else.
Source from before `releases.json` is deployed as it is (it knows no `/r/`): open pages need a refresh, and the next deploy needs
`AJ_WEB_PREVIOUS=none`. `wrangler rollback` is for when even this does not work: open pages of the newer release lose their files.

Verify: `curl -sI https://m.agentj.app/` → 200 with `x-robots-tag: noindex, nofollow, noarchive`, and the CSP's
`connect-src` naming only the two relays; the same on `https://alpha-web.agentjarvis.net/`.


## P102 history corners (phone web only)

The source-card header owns two 44px shortcuts: double-click / double-tap `#pgLatest` returns to the newest page (g); `#omFirst` returns to the first visible page, fetching older history (G). Without unread messages, a single click stays inert; Enter / Space provides keyboard and assistive activation. `history-corners.js` handles primary short tap pairs, rejects holds/movement/cancel/multiple pointers, and ignores compatibility dblclick after touch. Selection and double-tap zoom are suppressed only on the corners; message text stays selectable.

P102 supersedes P87’s floating new-reply button with the existing right-header page number: its fixed-size transparent capsule becomes a 1.2s smooth Sage Sensation (#b7e396) / Buttery (#fcbe7c) background pulse on unread replies, with dark digits and a 1px dark border. Reduced motion uses static sage. Unread accepts single or double click/tap; newest clears unread and restores transparent styling. Both normal corners remain inert on single click. The latest corner is also a no-op when already at latest, preserving expanded input and reading state. Double-click or a short primary touch/pen pair maps right to existing `toNewest`, left to existing `goEdge(false)` (including older-batch fetch); Enter/Space is the accessible equivalent. The leaf module rejects motion, holds, cancel and multi-pointer taps and deduplicates compatibility dblclick; post-touch pointerleave preserves a completed tap. The 44px targets and transparent border/padding reserve identical geometry. Only these regions disable selection/double-tap zoom; message text remains selectable. Labels/title are bilingual. Leo selected B: A image, review switch and image-specific tests/styles are removed. No protocol, host, storage, identity, permission or release-version boundary moves. Evidence: web/test/p102.test.mjs and p102.mjs, included in screens.mjs; 390px zh/en × light/dark. Physical iOS/Android and screen-reader acceptance remain human checks. Use the command below to reproduce the previews.

`P102_PREVIEW_DIR=<output> node web/test/p102.mjs --preview` writes 390px final previews and the readiness marker. Full behavior screenshots run in `test/screens.mjs`.


## P110 screenshot sharing (0.17.3 integration candidate)

The installed Android PWA registers a POST multipart `share_target` at `/share-target`. Its active service worker consumes the form entirely inside the browser, redirects with a random one-time handle, and hands files to `js/share.js` using a local MessageChannel. No network fetch, content log, Cache Storage or IndexedDB write is added. Intake is memory-only, up to two pending shares, ten files of any type / 200 MiB total (P166; images / 25 MiB before) and 16,000 text characters; handles expire after five minutes or worker termination. The network Worker continues rejecting POST without reading the body. Installation / active SW is required. A paired page waits for the Noise session; an unpaired page discards intake and asks to pair and share again. Unpair / revoke clears pending page intake. All ordinary page assets still come from the network.

`?from=share` shows a 56px Paste screenshot action. Clipboard reading runs inside its click through relay's existing `pasteClipImages`; failures retain the action and existing manual paste / photo fallback. No Clipboard permission is requested at boot. Safari and the Home Screen app retain separate pairing. The source Shortcut copies its first input image locally, then opens the web page in the browser chosen by iOS (Safari recommended); no upload, token or query content. Apple signing/iCloud publication and physical iOS permission prompts remain pending. Public documentation truthfully labels the `.unsigned.shortcut` source.

Tests: `node --test web/test/p110.test.mjs`; `node web/test/p110.mjs` launches isolated Chromium and a real Noise fake host, tests multipart navigation / byte equality / no server POST or auto-send, actual clipboard (CDP browser permission) and explicit denied/empty fixtures. Set `P110_DOC_SHOTS=1` only to deliberately refresh public fixture screenshots, then rebuild site; normal/parity runs never rewrite source illustrations. Neither is Android system-share-sheet nor physical iPhone acceptance. Full qualification uses `flock /tmp/agentj-full-gates.lock`.

## P271 Android bottom safe area

The chat page paints the bottom gesture safe area in the current page colour, and keeps input controls above it. All five states follow light/dark theme; the full-screen reader remains Sooty. `theme-color` still follows the existing chrome probe. This requires a browser that exposes an edge-to-edge viewport: CSS cannot colour a system bar outside the web viewport.

Chrome's [official migration guide](https://developer.chrome.com/docs/css-ui/edge-to-edge) documents Chrome 135+ small-screen rollout and a large-screen exclusion in that guide. Installed standalone PWAs depend on their Chrome/WebAPK path too; the manifest background colour is a launch fallback, not a dynamic navigation-bar API. Native review shells explicitly use transparent navigation bars over their existing background.

Run `node web/test/p271.mjs` for 390px, 744px fold width, iPhone-sized and desktop simulations (five states × light/dark, 40 screenshot cases). Actual Android/OEM and installed-PWA acceptance remains separate.

The current [Chromium WebAPK architecture](https://github.com/chromium/chromium/blob/main/components/webapps/docs/android_architecture.md#display-modes-and-immersive-mode) also documents a feature/parameter-controlled standalone cutout path (`WebAppShortEdgesCutoutMode`, default-off `enable_standalone`). The tab rollout version is not a guarantee for every installed WebAPK.

P166: the 「文件」 picker takes any file (`accept="*/*"`, unknown types as their own MIME or `application/octet-stream`, ≤ 200 MiB; a finished upload drops its in-memory copy). `?from=share&via=file` is the iPhone 「发给 Agent J」 Shortcut's landing (it saved the file into the Files app): the share notice's button becomes 「选择分享的文件」 and opens the same picker inside that tap. No upload endpoint; `test/p166.mjs` (real Chromium + fake host) and `test/p110.test.mjs` (SW any-type intake).

## Offline notice (0.30.6; P168 card removed 11-07)

No row under the header. `public/js/conn-dlg.js` → `#connDlg` (`gdlg conndlg`, non-modal, no focus): the header dot alone goes grey for a drop (`body[data-relink]`); after 10 s of a `down` link (reconnect.js gate, foreground time) on a paired page with nothing in front: `data-state` `down` / `reconnecting` / `update` (更新并刷新 inside; shown while the 10 s-idle follow below is held) / `up` (2 s). 稍后 / Esc / outside = away until the next outage. `#session-help` (#514b) is the same centred dialog. The P168 blurred card, its outage clock and mailto section are gone (11-07, 1450 G). Tests: `p0306-offline.test.mjs`, `p0306-offline.mjs` (zh × light/dark × 390/1440 + en; `P0306_BEFORE=<old public/>` = before shots).
Tests: `node --test web/test/p168.test.mjs`; `node web/test/p168.mjs` (gate `p168-phone`; the page clock is moved with `_skew`, no sleeping; shots → `reports/qa/p168/web/`).

## P207 gestures + shortcuts (one source) and 未读

`interactions.json` (+ `interactions.schema.json`) is the only place a gesture or shortcut is described. `agentjarvis/tools/interactions add | check | render`: render writes `public/js/interactions.gen.js` (relay.js dispatches the chat screen's single keys / Alt+keys through its `KEYMAP` → the ACT table), the `ix*` dictionary texts, the Settings 「键盘快捷键」 page rows (`#keysCols`, drawn by relay.js `paintKeys`), `../site/content/docs/36-shortcuts/` and the user guide's shortcut section, then the agentj-manual skill. `check` (gate `interactions-check`) fails when the code (ACT ids, `// @ix <id>` markers) or any generated file disagrees with the JSON. A new gesture starts with `interactions add`.
`public/js/unread.js`: this device's unread mark (`localStorage["aj.unread"]`, epoch + turn ids only); the input card's header is three tap zones (`#omFirst` earliest · `#omUnread` first unread, round count badge · `#pgLatest` newest), logo hold / `u` = first unread. Tests: `test/p207_unread.test.mjs`, `test/p207_unread.mjs` (gate `p207-unread`, shots → `reports/qa/p207/unread/`).


P260: Double-click / double-tap a non-audio file card to view the file full screen; audio and reply space open the reply reader. The visible Full screen button is also keyboard accessible. Images retain zoom; documents reuse the sandboxed file reader. Video uses the same inline player, preserving playback and time. Single-click playback waits the shared 300 ms double-tap window; native controls and action buttons keep their actions. Escape / browser Back close only the file layer and preserve the reply position. No host, permission, encryption, version or deployment boundary changes. Tests: `web/test/p260.mjs`, `web/test/p260.test.mjs`.

## P251 phone polish

The reply footer keeps the left action at 44px and divides remaining width across all visible actions, capped at count × 46px; surplus stays to their left; glyphs shrink together to 18px, never into an overflow menu. `paintChrome` chooses the visible full-screen surface before the reader/chat probe. All scrollers hide bars without changing scrolling. Alt+Shift+U uses the signed host `/update` action; Alt+Shift+R refreshes the page. No dialog asks the owner about a new page (0.30.22). When the page server's `version.json` differs from this page, newer or rolled back and whatever version the host runs, `version-notice.js` waits for ten seconds without input and all card/media work to finish, verifies metadata again, saves the sealed draft, and refreshes silently. The new page shows a one-line version receipt; one target is tried once, so a stale edge does not loop. A host ahead of every page the server has gets one 10-second notice (`ver.later_line`), nothing to press. Only the offline card (`#connDlg`, `update`) offers 更新并刷新. `test/p251.mjs` tests Chromium/WebKit with local fake encrypted transport, not physical phones.

## P332 紧急修复 (PROTOCOL §33)

`public/js/rescue.js`: Settings → 紧急修复 is the second section (`#set-s-rescue`, right after 「Agent 与遥控器」), three numbered
cards `#rs-reset` ① 重置连接 (signed `reset`, control-v1 object `{"what":"connection"}` → text `connection`) · `#rs-help` ② 请 Agent J
Father 远程帮忙 (signed `rescue_do` `{"action":"help"}` → `help`; dimmed with 「建议先试第 ① 步」 until ① failed in this visit) · `#rs-auth`
③ AI 账号登录失效 (the P258 / P288 `#set-auth-nav` entry moved here; `authrescue.watch()` mirrors its flow). The host streams
`reset_step` / `reset_done` (same `r`); each card shows a progress bar + the current step, turns Emerald Oasis with Sooty text on
success (「好了，可以回去聊天了」 + 回到聊天, `old_session` → `agentj session use <id>`), says what to try next on failure (① → ②
highlighted; ② → ticket + `curl -fsSL https://agentj.app/rescue | sh` for a helper at the computer); `detail` only in 「详情」.
A link that drops mid-repair keeps the card waiting: a normal `ready` (or the broadcast `reset_done`) ends it. Entry points:
≡ `#resetEntry`, typed `/reset` (also in the `/` list), the offline card's `#offRescue` (+ the helper line `#offTip3`), the
rescue-mode banner `#rescue-banner` (`ready {mode:"rescue"}` → `peer.rescue`; `rescue {on}`; cardsync / five-pages are not
asked then). Tests: `test/p332.test.mjs` (web-unit), `test/p332.mjs` (gate `p332-phone`; fake host `verifyControl`,
`st.readyMode`; shots → `reports/qa/p332/web/`).
## P340 A: screenshot → clipboard, one Settings notice, Android navigation bar colour

- **#27** Holding the gear (now fired on the *release*, `longPress(..., {at:'release'})`: Safari only counts touchend / mouseup as a gesture, never a timer after touchstart) or Alt+Shift+C captures the page as before **and** writes it to the system clipboard: `js/shotcopy.js` `copyImage()` calls `navigator.clipboard.write([new ClipboardItem({'image/png': <capture promise>})])` synchronously in the gesture (Safari's Promise form; a Blob-only Chromium falls back to awaiting the Blob). The result is one Noir Notification with the screenshot's picture (`notify({media})`): copied → success; refused / no API → warn with 「复制图片」 (a fresh tap) and, where `navigator.canShare({files})`, 「分享」 (`navigator.share`). `shotclip.remember()` keeps P154's auto-attach from re-attaching our own copy when the owner comes back from pasting it. Tests: `test/p340_a.test.mjs`, `test/p340_a.mjs` (real CDP gestures, clipboard read back and decoded; shots `reports/qa/p340/a/{before,after}/`).
- **#22** Settings' `say()` is the Noir Notification (progress while saving, warn on failures, info otherwise); a save shows only the ✓ circle. The `#set-status-bar` under the header is gone.
- **#23** The installed app's Android navigation bar is painted by Chrome from the manifest `theme_color` (Chromium `WebappIntentDataProvider.getNavigationBarColor`, killswitch `WebAppNavigationBarThemeColor`, default on since 2026-08), *not* from the live `<meta name="theme-color">`. So `theme_color` / `background_color` = Sooty `#141414` in both schemes (P349 replaced P340's Emerald Oasis: a green bar under a page that has turned blue looked wrong; black goes with every page colour). A manifest is static, so it stays Sooty while the page turns blue / orange / purple. An ordinary Chrome tab follows P271 (edge-to-edge viewport, `#sabband`); a large-screen / fold inner display may keep Chrome's own bar.

## P340 B spacing, quote fold, reading position (Leo 10-16 #21 #35 #38 #41)

- Reply card icons (`.rmbar`, `fitBar` / `barFit` in relay.js): one right-packed group; the gap between glyph boxes equals the last glyph's distance to the card's right edge — one variable `--rm-gap` (= `--space-content`, 16 px). Each button is glyph + gap wide with a 44 px `::after` target; the surplus sits between 分享成网页报告 and the group. Too narrow: gap → 12 px, glyphs 21 → 18 px, gap → 6 px. Replaces P251's 46 px pitch cap (p251.mjs follows).
- Header 扫码 · 搜索 · 设置 (`js/topfit.js`): spaced by the drawn glyphs (SVG bbox + half stroke), not the 44 px boxes — on ≤ 390 px every drawn gap equals the gear's drawn right margin, from 600 px the old spacing, linear in between; the freed width goes to the model pill. Boxes never overlap (≥ 8 px apart, p302's MIN): the scan / search boxes narrow instead (height 44, class `tfit` = a centred 44 px `::after`, neighbouring centres ≥ 44 px apart, so targets only touch); hands off once Settings moves the buttons into `#set-actions`.
- A sent message with 2–5 quotes shows one folded row `#omQuoteFold` (「引用 5 段」 · first quote · 「+4」, `om[data-qfold]`); a tap opens all (each row still jumps), another folds. Every page opens folded; one quote is unchanged.
- Reading an older page: a send (say / sayWords / sayLater / typed command) and the own page's arrival no longer jump to the newest (`onNewestPage` / `sendFollow`); a short 「已发出，你还停在这一页」 toast; replies light the page number as before. From the newest page (or the page waiting for its reply) a send follows as before.
- Tests: `node --test web/test/p340_b.test.mjs`; `node web/test/p340_b.mjs` (zh/en × light/dark × 350/360/390/690/1440 → `reports/qa/p340/b/`; `P340_PUBLIC=<old public>` writes the before shots to `before/`).


## P445 transient information and shared copy feedback

`ui.noticeSheet` is a buttonless centred glance (2 s); ASR readiness uses 1.8 s. Confirmations and retry actions retain their existing signed/action paths. `copycode.copyButton` and `copyFeedback` own all explicit copy controls: glyph, visible localized label, 1.5 s restoration and 1.8 s centred success/failure notice. Protected key and image writers keep their activation/approval contract. Clipboard values never enter feedback state. Reader copy stays in the reader. Audit and evidence: `test/p445.test.mjs`, `test/p445.mjs`, `reports/qa/p445`; related P292 and ASR regressions remain.

P448: `public/controls.css` owns control-only selection/callout suppression and paired hover/active/focus/disabled colours. `js/control-gestures.js` delegates selectstart/contextmenu only for controls; content and editable fields retain selection. `test/p448.mjs` checks strict contrast and trusted touch gestures (390/1440 × zh/en × light/dark). No green/disabled contrast exception.

## Layout diagnostic (P489 web hotfix on 0.25.4)

Settings → Emergency repair → **Send layout diagnostic** (设置 → 紧急修复 → **发送画面诊断**). This sends a fixed, content-free viewport/colour sample over the paired encrypted channel. On0.25.4 hosts, wait for the explicit temporary-storage confirmation, then ask your Agent to read `.agentj/inbox/YYYY-MM-DD/*layout-diagnostic.json` in its working directory within30minutes. It does not start an Agent turn. Dedicated state persistence, metadata logging and `agentj diag layout --last` belong to the separate0.25.5 host candidate. No URL, storage, tickets, conversation text or session IDs are collected.

设置 → 紧急修复 → **发送画面诊断**。看到“已暂存”后，请立即让 Agent 读取工作目录下 `.agentj/inbox/YYYY-MM-DD/*layout-diagnostic.json`；旧主机30分钟后自动清理。按钮不会自动发送聊天。主机永久保存、专用日志与只读查看命令留待0.25.5。

### Seat preview channel (#547)

The publisher can select a fixed candidate for an explicitly listed seat through `PREVIEW_CONFIG`; browsers cannot select it themselves. Preview authorization requires an existing paired device, a fresh host attestation over the existing Noise session, and a nonce-only `PREVIEW_NONCES` Durable Object. Navigation grants expire within 60 seconds and renewal requires the live host. Listed paired browsers see “预览 / Preview” and the candidate hash in Settings and the security panel; everyone else keeps the formal collection.

Build and review the candidate separately, then freeze its already-built directory with `node web/preview-bundle.mjs <candidate-public> <formal-public/.preview>`. The builder leaves out what no previewed page asks for (`unusedInPreview`: the previous release's styles and language files, `i18n.js`, `js/recovery574.js`, and the plain copies of the two `?rev=` styles) and writes a manifest of exactly what is in the bundle. It prints `omitted`, `candidateCombined` (the digest that was reviewed; `combined` is what the page shows), the ten largest files and `room`; it warns when less than 1 MiB is left before the 24 MiB limit. The formal build excludes `.preview`; keep all existing formal files unchanged. This exact directory is a generated, gitignored artifact location: the publisher still fingerprints its entire filesystem inventory and requires both shared secret scanners on every decoded resource. Deploy only through the reviewed B-only preview publisher plan, including independent QA/security, installed host union hashes and before/after live SHA evidence. The first DO migration needs a forward restore that preserves the class and disables the seat list, rather than assuming an old no-DO version can roll back.

**Future formal releases must carry `release/export_public.py`'s private `.preview` exclusion and its negative-control test.** Private candidate bundles must never enter a public source export, even when tracked by private Git. Ordinary media `js/preview.js` remains public. A local fixture or screenshot is not proof that Father@TB loaded the live candidate.

### 0.28.6 preview parser boundary

`public/js/preview-document.js::previewDocument` is the sole reviewed inert-template parser. Its exact function SHA is registered in `technical-policy.json.inertMarkup`; `test/inert-preview-policy.mjs` strips only that exact function for the global markup ban. All remaining authored code retains the ban. Both HTML and converted DOCX callers retain an empty sandbox and receive a CSP before untrusted bytes. Mutation controls reject arbitrary DOM sinks, missing sanitization, early raw return, and extra assignments. `p0286-preview.mjs` supplies live network/script/navigation canaries.

History epochs identify stores or modes, not an ordered clock. Differing metadata is a read hint; a current-generation head confirms the store. Repeated turns for one pending candidate epoch do not invalidate every head; one shared followup after confirmation covers in-flight pushes without buffering payload.


Content-addressed phone styles and language modules are recorded in `public/cache-generations.json`. The build retains the preceding release’s exact files alongside the current release. When preparing a release from a separate build directory, run `node build.mjs --previous-public /path/to/previous-release/public` with the previous published output. Ordinary repeated builds with the same version preserve its saved previous generation. The Worker checks the digest of these styles and language files before it sends them; since vr-cloud-web-cache-tail-1224 no phone may keep them (`no-store`, like HTML, version metadata and seat previews). Only `/r/<D>/` is kept, where the browser checks scripts and styles itself.
