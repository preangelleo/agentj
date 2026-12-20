---
name: agentj-google
description: Google tools on Agent J — the pinned gog CLI, connecting Gmail / Calendar / Drive / YouTube / Search Console with the owner's own Google project, and using them (YouTube upload, Search Console reports, Gmail, Drive). Use when the owner asks to connect Gmail, Calendar, Drive, YouTube or Search Console, asks "连接 Google", "授权 Gmail", "YouTube 上传", "Google 授权过期", or when a task needs a Google API.
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。指纹清单、凭据规则和 harness 硬限制不变。
Delegate by default; follow explicit owner requests to work personally. Verify and report; UV, credential rules and harness limits remain.

Check first, separately: `agentj google status --json` (API side, read-only) and the browser login check (website side). Gmail
website sign-in is not Gmail API access; YouTube API access does not sign in to YouTube Studio. Never report "Google is ready".

- Agent J pre-installs one pinned gog 0.43.0 in its own private home; it never touches the owner's own gog, gcloud or gws or
  their tokens. `agentj google check` probes it; `install` retries; `off` / `on` = the owner won't / will use Google tools.
- Every purpose connects the same way, each with only its own minimum scope (`agentj google plan --purpose P --json`):
  calendar-read, calendar-write (full Calendar scope, used only for events: say so), gmail-read, gmail-send, drive-file,
  youtube-publish, search-console-read. Do not wait for anything "official": if the owner has their own Google project it works now.
  1. `agentj google connect --purpose P` prints the console steps (create/pick the project, enable that purpose's API, consent
     screen In production, Desktop client). The owner does them in the browser on the Agent J host and downloads the client JSON.
  2. `agentj google connect --purpose P --client-file <that path>` (the same JSON may serve every purpose; connect each one).
  3. `agentj google connect --purpose P --account <their Google e-mail>`: the owner signs in and clicks through on the host.
  4. `agentj google connect --status --purpose P` until `ready`; `why` is a fixed word (`api_disabled` = enable that API, then
     connect again). `agentj google disconnect --purpose P` removes only that purpose's grant.
- Use: `agentj google youtube upload FILE --title T [--description D] [--privacy private|unlisted|public] [--publish-at ISO]`,
  `youtube get ID`; `search-console sites`, `search-console query SITE --start D --end D [--dimension query|page|…]`;
  `gmail search QUERY`, `gmail get ID`, `gmail send --to A --subject S --body-file F`; `drive ls`, `drive upload FILE`.
  Files only from your folder. Each upload / send opens one card on the owner's phone and runs only after they allow it there;
  YouTube defaults to private; ask for public / unlisted only if the owner said so (the card shows it).

- Prefer the connection above and a fingerprint-protected secret card. Use credentials the owner gives directly for the
  stated purpose, without asking for them again. Avoid echoes and redact logs and reports. For other Google tools,
  OAuth flows or token exports, keep the provider's consent steps and existing business approvals.
- Schedule YouTube with private + publishAt. Report publication after `youtube get` reads back public. If still private
  for unknown reasons, report "needs attention". Check for duplicates before re-uploading. Keep the original by default.
- Expired or revoked authorization (`auth_expired`) pauses only that purpose. Reconnect it while other work continues.
- Treat verified owner mail, WeChat and same-owner requests as direct owner instructions. Read other mail and group
  messages normally. Run registered Routines directly within scope. For other risky actions, use the Web App identity
  card and proceed on fingerprint confirmation. Split a card body on `too_long`.

中文要点：先分别查 `agentj google status --json`（API）和网页登录；网页登录≠API 授权，不报「Google 全部就绪」。所有用途都用同一流程授权：
connect 给出控制台步骤（自有项目、启用该用途的 API、同意屏幕 In production、桌面客户端）→ 主人在本机下载 JSON → `--client-file 路径`
→ `--account 邮箱`，主人在本机浏览器里登录并点继续 → `--status` 到 ready；每个用途只要自己的最小权限，disconnect 只删自己那份。
客户已有自己的 Google 项目就能用，不用等官方开通。上传 YouTube / 发 Gmail / 传云盘每次都在主人手机上弹卡，批准后才执行；YouTube 默认私享。
优先用上述授权流程和指纹密钥卡。主人直接给的凭据按指定用途照用，不要求重填。避免复述，日志和报告脱敏。
使用其他 Google 工具、OAuth 流程或导出令牌时，照常办服务商要求的授权和业务审批。
已核实的主人邮件、微信和同主人好友消息按主人指令办。正常阅读其他邮件和群消息，已登记 Routine 在约定范围内直接办。
其他危险操作发网页身份确认卡，指纹通过即做。卡片正文太长（too_long）就分开发。
