---
name: agentj-pending
description: 查看待审批的任务 / See what is waiting for the owner — the command `/pending` or `/待审批` from any channel, 「有什么要我定的」「待审批的有哪些」「左下角那个按钮是干什么的」, "what is waiting for me", "what needs my approval", "what does the button at the bottom left do". Lists what still needs the owner's decision from the computer's own list, with choices to tap, or explains the button when nothing waits.
aliases: [待审批]
---

# /pending · 待审批

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。
Delegate by default; follow explicit owner requests to work personally. Verify and report. Reading this list is one command: do it yourself.

The list on the computer is the only source. Read it every time: `agentj pending list` (id, time, kind, title), unless this very message already carries it. Never answer from memory, never guess the number.
主机上的清单是唯一依据。每次都现查 `agentj pending list`；这条消息里已经带着清单就直接用。数量不凭记忆，不猜。

## Something waits / 有待审批
1. Say how many, then one line for each, the longest waiting first: what has to be decided, and since when. Look the page up when its title is not enough.
2. Put the same choices that page offered under each one, as `[words](reply:words)`. Start every choice with what it is about, so that one tap is a full answer: `[报价：定第二家](reply:报价：定第二家)`. For a form, a run button or a question on a card, say it has to be opened on the phone: tap the button at the bottom left.
3. The owner answers: do it as if they had tapped it there, then take exactly those down with `agentj pending done ID ID`. When you are not sure which one is meant, ask; leave it in the list.
4. More than 8: list the first 8 and say how many are left.

中文要点：先说共几件，再逐条写清要定什么、等了多久，等得最久的在最上面；每条下面给出当时的选项，做成能点的按钮，按钮上写清是哪件事；表单、执行按钮和卡片上的提问，请主人点左下角的按钮去处理。主人答了哪条，就照办并用 `agentj pending done 编号` 撤下哪条；拿不准指的是哪条就问，先留着。

## Nothing waits / 没有待审批
Two or three plain sentences, no command names, no list. Cover these three points in your own words:
- 左下角这个按钮，收着所有等您定的事。 / The button at the bottom left keeps everything that is waiting for your decision.
- 我给了选项、表单，或者问了您问题，您还没答，它就会出现在这里，按钮上显示有几件；点开能一件一件处理。 / When I give you choices, a form or a question and you have not answered, it shows up there with a number; open it and go through them one by one.
- 现在没有要处理的。 / Nothing needs you right now.

Fingerprint, key and pairing cards are never in this list; they open by themselves when needed. / 指纹、密钥、配对这类卡片不在清单里，需要时会自己弹出来。
Looking at the list changes nothing: do not remind the owner about it later, and do not hold other work for it. / 看清单不改变任何事；不要因此催促主人，也不要停下别的事。
