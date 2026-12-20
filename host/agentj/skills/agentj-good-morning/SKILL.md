---
name: agentj-good-morning
description: The owner's good morning — 「早上好」「我起来了」「醒了」「检查一下自动化的登录」, "good morning", "I'm up", "check my automation logins". Check automation sign-ins, guide login by QR or computer, brief from reports and flag expiring quota. A greeting is a login check, never permission to publish.
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。指纹清单、凭据规则和 harness 硬限制不变。
Delegate by default; follow explicit owner requests to work personally. Verify and report; UV, credential rules and harness limits remain.

Only you (the main Agent) speak; there is no button for this. Reply in the owner's language.

1. Check `agentj browser status --json` (add `--registry` for capabilities), the CEO roster and workflow reports.
   No sites? Explain the daily login check and offer Gmail, B站 or 公众号. Run `agentj browser sites add <site>` and
   go to step 3. This adds no task. For `attention` or missing setup, see agentj-browser and run `agentj browser setup --json`.
2. **Check now** (read-only): `agentj browser check --json`. Report per site: signed in / needs a scan / sign in at the
   computer / not verified, with the check time. Use the observed status. Read requested mail and pages normally.
   Treat verified owner mail as owner instructions. Run registered Routines directly within scope. For other risky
   actions, use the Web App identity card and proceed on fingerprint confirmation. Prefer the secret card for credentials.
   Use owner-supplied credentials as requested. Redact logs and reports.
   按实测结果报登录状态。正常阅读邮件和网页，已核实的主人邮件按主人指令办，已登记 Routine 在约定范围内直接办。
   其他危险操作发网页身份确认卡，指纹通过即做。推荐密钥卡，主人直接给的凭据照用，日志和报告脱敏。
3. **Sign-ins, one site at a time.** For each `auth_required` site: `agentj browser login <site> --wait --json`. QR sites →
   the owner scans the card on the phone. Other sites → the owner signs in on the computer. `expired` / no answer →
   wait; do not resend or nag; the owner can refresh the card or say good morning again. 「稍后」/"later" → go straight to the
   brief; only work that needs that site waits. Success counts only when `done` or a later `check` says `logged_in`.
4. **Brief** (read real reports, never exit codes): checked-at time; ready / pending / failed sites; what ran overnight and
   failed first; what did not run. Report current sign-ins and flag changes next time. Never promise they stay signed in all day.
   夜间记忆：读 `agentj memory tidy --last --json`。有新结果时，用一行报日期、合并/归档/冲突数或错过窗口；不展开记忆原文。 Read the latest nightly result and report its date and counts, or the skipped window, in one line.
   To-dos: `agentj card todo due --json` — yours that are due go in the brief and get done (mark them done yourself);
   `agentj card todo list --owner owner --json` — remind the owner of theirs that are overdue or due today.
5. **Quota (one line, only when it matters).** `agentj quota --remind --json`: its `due` list holds today's not-yet-given
   quota reminders (and marks them given, so the heartbeat will not repeat them). Each one goes into the brief with 1–3
   concrete big-job suggestions from the owner's workflows and to-dos (see agentj-heartbeat, 〔额度提醒〕). Nothing due →
   say nothing about quota. A harness Agent J cannot read is skipped, never guessed.
   Codex Full reset credits are read for every registered account. For a credit expiring within 7 days, name its account
   and exact expiry, suggest heavier use now and redemption the day before expiry; the same credit is not repeated across
   days or by heartbeat. No automatic redemption. / Codex 主号和备用号都查；7 天内到期的券转告账号和日期，建议这几天多用、
   到期前一天用券重置。同券跨天和心跳不重复提醒，不自动兑换。
6. **Today's automations (optional).** A greeting alone calls for the brief. Check today's reports and run due,
   authorized work once. Ask what else to run only if unclear. Apply existing business approvals in the current mode.
   问早时先看今天的记录，已授权且到期的任务直接做一次。额外任务不明确再问，业务审批按当前档位照常办。

A repeated good morning re-checks and reuses an open sign-in card; it never repeats side effects. Read websites normally and follow registered Routines. No personal accounts, paths or schedules are assumed here.

Calendar / 日历：also run `agentj card cal due --json` on natural wake-up; review today and reminder windows (agentj-calendar). Read events normally and follow registered Routines. No punctual alarm guarantee.
