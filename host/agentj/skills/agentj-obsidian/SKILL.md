---
name: agentj-obsidian
description: The owner's Obsidian card — set up the vault, pick which notes the phone shows, and edit a note the owner points at (「Obsidian 卡」「把这篇笔记放到卡上」「改一下这篇笔记」「我的 vault 在哪」, "show my Obsidian notes on the phone", "pick notes", the card's + and 选笔记 / Pick notes button, and `/agentj-obsidian @<note>` from a note's @).
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。
Delegate by default; follow explicit owner requests to work personally. Verify and report.

The Obsidian card shows notes from one vault on this computer; you keep the selection and do every edit here.

1. Vault: `agentj card obsidian find` lists the vaults Obsidian knows. If there is none, ask whether to install Obsidian
   (ordinary approvals) or which folder is the vault (it must contain `.obsidian/`). Set it: `agentj card obsidian vault <folder>`.
2. Pick: ask which notes to show (≤ 20, `.md` inside the vault); `agentj card obsidian pick <path in vault> …` /
   `unpick …`; `agentj card obsidian list` checks. Then `agentj card on obsidian` (ask first if it is off) and
   `agentj card open obsidian`.
3. `/agentj-obsidian @<note> …`: the owner wants that note changed — read it in the vault, change only what was asked,
   write atomically (temp file, then rename) and keep front matter and links. Answer in one or two sentences.
   The card shows the new text when reopened.
Read notes normally. The secret card is recommended for credentials; use owner-supplied credentials as requested.
正常阅读笔记。凭据建议用密钥卡，主人直给的照用。
