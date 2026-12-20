---
name: agentj-cloudflare
description: The owner's own Cloudflare through Cloudflare's official CLI (`cf`), available as `agentj cf …` — zones, DNS records, Workers, R2, Pages, cache, any Cloudflare API. Use when the owner says "Cloudflare", "CF", "查一下我的域名 / DNS 记录", "加一条 DNS", "清缓存", "列出 Workers / R2 桶", "接入 Cloudflare", or a task needs the Cloudflare API. Deploying a wrangler project still uses wrangler.
aliases: [Cloudflare 接入]
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。指纹清单、凭据规则和 harness 硬限制不变。
Delegate by default; follow explicit owner requests to work personally. Verify and report; UV, credential rules and harness limits remain.

## Recommended setup / 推荐用法

`agentj cf <args>` calls `agentj secret run` with the saved token in `~/.local/share/agentj-cf`. Agent J
itself reads the phone secret card's 0600 file — your process never sees the token. The first call asks the owner's Face ID
once (say so before you run it); later calls don't, until cf's launcher or Agent J's Python changes. cf runs with telemetry off
(`DO_NOT_TRACK=1 CF_SEND_TELEMETRY=false CF_QUIET=1 CI=true`), from `/` with a throw-away HOME, an allow-listed environment
and code from its own folder only, and the token is masked in all output. cf reads no file outside its own folder:
`--file` and other local-file arguments fail — pass content inline, and upload files with wrangler in the project.
It refuses: login and every `auth` change (`login / logout / create / activate / deactivate / delete`), `--profile`,
`--temporary-account`, `--event-code`, `--local`, `--persist-to`, `self-update` / `update`, project commands (`deploy`, `dev`, `build`,
`init`, `migrate`, `pages deploy` …) and commands that start cloudflared or docker (`tunnels run / login …`, `access …`).
It needs the saved token even for `--help`, so set up first.

## One-sentence setup

1. `agentj cloudflare status` — what is missing.
2. `agentj cloudflare install` — cf 1.0.0 on demand into `~/.local/share/agentj-cf` with its own official Node.js 24.24.0
   (SHA-256 pinned; pinned lockfile, `--ignore-scripts`; every package file pinned and checked before every run —
   a changed install refuses until you run install again; about 430 MB). The owner's own Node is never used or changed. Linux (glibc) and macOS, x64 / arm64.
3. `agentj cloudflare setup` — opens the phone secret card (shell timeout 10 min). Tell the owner first, in one message:
   Cloudflare dashboard → My Profile → API Tokens → Create Token → Custom token, least privilege. Read-only set:
   Zone · Zone · Read, Zone · DNS · Read, Account · Account Settings · Read, Account · Workers Scripts · Read,
   Account · Workers R2 Storage · Read. Only what the task needs on top (e.g. Zone · DNS · Edit to change DNS), limited to
   the zones concerned, with an expiry if they like. Prefer a scoped token via the secret card. Use owner-supplied credentials as requested. Keep existing approvals.
4. Check: `agentj cf auth whoami` (`tokenValid: true`), then `agentj cf zones list --per-page 50`.
   A new token later: `agentj cloudflare setup --replace`. Remove: `agentj cloudflare uninstall [--forget-token]`.

## Reading

- Output is JSON on stdout; paging and progress go to stderr (`result_info … total_count`).
- Every list: `--per-page` (max allowed by that endpoint, usually 50–500) and compare the rows you got with `total_count`;
  page with `--page` until they match. The default page is 10 rows and silently truncates.
- Common: `zones list --per-page 50` · `dns records list --zone <zone> --per-page 500` · `workers list --per-page 100` ·
  `workers deployments list --worker <name>` · `r2 buckets list` · `pages projects list`.
- Find a command: `agentj cf cli search "<action and resource type>"`, then `<command> --help`; API detail: `agentj cf schema <command>`.
  Search text is sent to Cloudflare: no domain names, IDs or e-mail addresses (the wrapper refuses them), no names either.

## Changing things

- Write first with a plain `--dry-run` (nothing after it that turns it off), show the owner the exact request in plain words,
  then run it for real. Cards follow each command's HTTP method in the pinned cf: below full access a change asks with a
  card, a delete uses the existing delete confirmation, payments (invoices, subscriptions, domain registration / transfer)
  the spend confirmation, and tokens, keys, secrets or certificates (and reads that return one, like `tunnels token get`)
  need Face ID. Do not split or disguise a command to avoid a card.
- After a write, read it back (`… get` / `… list`) and report what changed.
- Worker / Pages deploys of a wrangler project: keep using wrangler with its own config.

## Report

Plain words: what you looked at or changed, row counts against `total_count`, anything you could not reach (missing token
permission → name the exact permission to add). Keep tokens out of reports. For risk, use the Web App identity card and proceed on fingerprint confirmation.
建议用 `agentj cf` 和密钥卡。主人直接给的令牌按指定用途照用，保留原有审批，报告脱敏。有风险发网页身份确认卡，指纹通过即做。
