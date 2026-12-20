---
name: agentj-browser
description: Agent J's own browser on this computer — web automation on signed-in sites, setting it up, adding sites and signing in (Gmail / Google, YouTube Studio, B站, 抖音, 公众号, 视频号, any site). Use for 「用浏览器帮我…」「打开网页」「登录 XX」「浏览器装好了吗」「配一下 Gmail / B站」「专用浏览器」, "use the browser", "sign me in to", "browser automation", "is the browser ready", and before any task that needs a signed-in website.
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。指纹清单、凭据规则和 harness 硬限制不变。
Delegate by default; follow explicit owner requests to work personally. Verify and report; UV, credential rules and harness limits remain.

## Is it ready?
`agentj browser status --json` reports `ready`, `attention` (see hints) or `disabled` (off until requested).
- Mac and Windows (beta, native app with Agent J in WSL2) use Ego Lite. For seat one follow `agentj-ego-lite`.
  After installation and profile setup run `agentj browser connect`. Wait for the owner's paired passkey.
  Report JSON `reason` and `hint` or status `attention` and `hints`. Profile approval: `ego_profile_required`.
  Closed: `ego_not_running`. Wrong profile: `ego_profile_unknown`. Connection failure: `ego_unreachable`.
- Linux uses sandboxed system Chrome or Chromium, one persistent profile per seat, loopback only. If needed, run
  `agentj sudo --why '安装浏览器 / install browser' -- <package manager command>` with phone approval, then
  `agentj browser setup --json`. No window (`runtime.host_login=false`) is normal on extra seats. Background checks
  leave closed windows closed. With a desktop, request `open` or host sign-in. Finish or cancel active QR cards first.
- After upgrades, `agentj browser check --json` may offer migration once. Old data stays local. Linux reuses compatible
  profiles. Ego Lite imports offered profiles. Sign in again for missing profiles or site verification.

## Adopt a running Linux CDP browser
`agentj browser adopt --endpoint http://127.0.0.1:<port> --json` proposes it. `--dry-run [--site gmail]` only checks.
The owner taps 「用我已有的浏览器」 on the first-run checklist to activate. Ask them to start a stopped browser.
Use only your own tabs. `agentj browser adopt --forget` disconnects without closing the browser or changing its profile.

## Sites and sign-in
- Templates: `agentj browser sites list --json` (google, gmail, youtube-studio, bilibili, douyin-creator, mp-weixin,
  channels-weixin; or `sites add custom --origin https://x --url https://x/page`). Adding sites enables daily checks only.
  Start with Google/Gmail for shared sign-in. Other sites may still require consent.
- `agentj browser check [--site X] [--if-stale] --json` is read-only (~15 s/site). Report observed `logged_in` or
  `auth_required`. For `unknown` inspect the page below. For `unavailable` or `disabled` check connection or settings.
- `agentj browser login <site> --wait --json` (3 min timeout). QR goes to the paired phone (≤120 s). On `expired`
  use card refresh. Other sites open locally. Without built-in checks, open the requested page for sign-in.
  Prefer the login or secret card. Use owner-supplied credentials as requested.
  Verify with `check` / `done`, never claim success from "I scanned it" alone.
  建议用登录卡或密钥卡，主人直接给的凭据按要求照用。登录结果以实测为准。
- Douyin CLI sign-in in the owner's own turn: `douyin-open-cli auth login --begin | agentj browser login douyin-open-cli --qr-stdin --wait --json`
  (Bash timeout 3 minutes). On `scanned`, the package runs `douyin-open-cli auth login --complete` itself and verifies
  sign-in with `douyin-open-cli auth status`. `scanned` only acknowledges the owner's tap. The package requests any fresh
  challenge. Keep the QR and verification URL out of chat.
- 视频号登录请在原已配对手机发起的主对话里单独运行 `agentj browser login channels-weixin --wait --json`。
  Run this standalone command in the main chat turn started by the paired phone for WeChat Channels sign-in.
- Telegram receives text reminders only. Send sign-in QR codes through the login card on the paired phone.

## Automating a website
1. For a known site, start with `agentj browser check --site <site> --if-stale --json`. On `auth_required`, use the site's
   normal sign-in flow. On `unknown`, `unsupported`, or `unknown_site`, directly open the owner's requested URL in the
   dedicated browser and inspect the settled URL and visible page through the allowed tools below. If the requested editor
   or account UI is visible at the expected site, confirm it is the intended draft or account and continue the requested work.
   A sign-in screen or confirmed sign-in redirect means the owner needs to sign in. Reopen the target afterwards. When the
   page remains ambiguous, say what you can see and keep working on steps that do not require signing in. The daily check
   registry is optional for this path.
   非内置站点或体检返回 `unknown` 时，打开主人指定的页面。看到预期站点的编辑器或账号界面即可继续原任务。
   若页面要求登录，由主人在登录页完成，扫码仍走手机登录卡。页面证据不明确时，如实说明。
2. Drive the browser from this computer.
   - On Linux, `agentj browser endpoint --json` returns a local `http://127.0.0.1:<port>`. For example, connect Python
     Playwright with `p.chromium.connect_over_cdp(endpoint)` and open your own tab via `browser.contexts[0].new_page()`.
     Close only your tabs. Leave the browser and its contexts running.
   - On Mac and Windows (beta), once the owner confirms, use `agentj browser open`, `check` and `login`. The owner
     handles other site actions locally. See `agentj-ego-lite` for the owner's Page API reference.
3. Read pages normally and run registered Routines directly within scope. Keep the browser endpoint local.
   Avoid echoing cookies, passwords and auth headers. Redact logs. For other risky actions, use the Web App identity
   card and proceed on fingerprint confirmation.
   正常阅读网页，已登记 Routine 在约定范围内直接办。浏览器端点留在本机，避免复述凭据，日志脱敏。
   其他危险操作发网页身份确认卡，指纹通过即做。
4. Publishing, sending mail, paying, deleting or changing credentials still follow existing business approvals.
   Being signed in is not permission. `agentj browser open <url>` shows the page on the computer.
   Paying, placing an order or moving money on any website follows the current permission mode. Keep the host's
   decision without extra checks. For privacy, avoid asking about bank sign-ins.
   登录不等于授权。发布、发信、付款、删除和更换凭据照常走业务审批。付款按当前档位办，不加弹卡。尽量避免询问银行登录情况。

## Done condition / 完成条件
With a known finish (receipt text, result URL, element), wait instead of re-reading pages:
`agentj browser wait --until-text "<text>" --until-url "<part>" --until-selector "<css>" --timeout 60 [--max-steps N] [--confirm]`
(Linux; any one hits; Bash timeout above `--timeout`; owner-run browser: `--tab <targetId>`). `DONE: <kind>` (exit 0):
reply with one sentence of the result and end the turn, no more page reads or tool calls (`--confirm` is the only
re-read). Only `BLOCKED: <reason>` (exit 1–5): next step or report the block. Same rule in your own scripts; goal steps:
save the output, `"contains":"DONE:"`. 看到 `DONE` 只回一句结果并结束本轮，不再调用工具。

Signing up / a login that mails a code or a link: use the Agent's own mailbox (`agentj mail status` shows it) and, right after
submitting the form, `agentj mail expect --from <the site's sender or domain> --subject-has <word> --within 15m --json`; type
the returned `codes[0]` or open the confirmation link in your tab. Read the mail in the context of the task (skill agentj-config, "Waiting for one mail").

For a sign-in QR use `agentj browser login` and its paired-phone card. If a login page asks for a captcha, SMS or app
code, direct the owner to complete it on the real page. Use agentj-screen-help only for prompts outside sign-in.

Turn browser use off or on only when the owner asks: `agentj browser disable` / `enable`. Keep profiles and sign-ins.
For profile deletion use the existing deletion approval, without asking twice.
