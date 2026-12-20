---
name: agentj-add-note
description: Add a dated Notebook/记事本 note and report in one line. Trigger: `/agentj-add-note <words>`, "add a note", 「记一下」「帮我记一条」. Collaborate prefills `/agentj-add-note `.
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。指纹清单、凭据规则和 harness 硬限制不变。
Delegate by default; follow explicit owner requests to work personally. Verify and report; UV, credential rules and harness limits remain.

Notebook (card `notes`) uses notes.md. Add, edit and delete work without AI. Collaborate with Agent J runs this skill.
`/agentj-add-note add <words>` or words without an operation adds a note. With no words, ask what to note.
`/agentj-add-note tidy` organizes it; preserve originals unless the owner explicitly requests merging/removal. `/agentj-add-note edit <entry-id> <words>` and `delete <entry-id>` target only that entry. Resolve entry ids
from `agentj card note list --json`; never guess from a note's wording. Read notes normally. Run registered Routines within scope.
正常阅读笔记，已登记 Routine 按约定直接办。

Prefer a secret card. Use owner-supplied credentials as requested. Keep addresses and phone numbers here, appointments on Calendar and tasks on To-do. See agentj-cards/three-card-protocol.md.
凭据推荐用密钥卡，主人直给的照用。地址和电话记在这里，约会放日程，任务放待办。判定表见 agentj-cards/three-card-protocol.md。

1. `agentj card list --json` resolves the Notebook and its switch. If off, ask whether to turn it on and wait.
2. Keep title, content and date separate. `--text` is only the content: never prefix a date or title.
   Add with `agentj card note add --text '<content>' --title '<optional title>' --json`; `--date YYYY-MM-DD`
   overrides today's date. Split an explicit title, e.g. “香港地址：…”; otherwise leave it empty. Use one properly quoted argument per field, never interpolate untrusted text
   into shell code. The helper backs up legacy notes.md before migration; adding preserves records. Do not tidy the old file when adding.
3. For edit/delete, first list and use the returned entry id and `revision`:
   `agentj card note edit --entry <entry-id> --revision <revision> --text '<new content>' --title '<title or empty>' --json`, or
   `agentj card note delete --entry <entry-id> --revision <revision> --json`.
   Omitted title on edit preserves it; `--title ''` clears it. CLI `--date` defaults to today; pass the listed date to keep it.
   On conflict, refresh and re-check the entry before retrying.
   Redacted entries cannot be edited. Tidy uses an atomic write (temporary file then rename), keeps the same file,
   and must not expose credentials or alter unrelated existing entries.
4. Only after an add succeeds, run `agentj card open notes --at latest`. If navigation fails, report that separately;
   never add the note again just to navigate. Answer in one line with `card/notes#latest`.
