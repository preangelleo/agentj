---
name: agentj-handoff
description: Write a handoff file before the context is compacted or cleared, and read it back right after — 「要压缩了」「上下文过半了」「先写个交接」「compact 之前存一下」「我要 /clear 了」, "write a handoff then compact yourself", 「写好交接然后自己压缩」, "write a handoff", "context is past half", "about to compact", an Agent J message 〔Agent J 系统提示〕 asking for the handoff, or a compaction / clear that just finished. Keeps the owner's own words, progress, decisions, absolute paths and pitfalls on disk so nothing is lost.
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。指纹清单、凭据规则和 harness 硬限制不变。
Delegate by default; follow explicit owner requests to work personally. Verify and report; UV, credential rules and harness limits remain.

A compaction turns the conversation into a summary and drops details: exact numbers, IDs, absolute paths, ideas the owner
rejected, attempts that failed. A file on disk is not compacted. Write it before, read it after.

## Where (fixed, human-readable — the owner copies these from the phone)
First decide which conversation you are (P198):
- **Agent J's main conversation** (its own Claude Code / Codex / OpenCode session — the default, and every fenced one):
  `<work folder>/.agentj/handover/compact.md` — before a compaction **and** before a `/clear` (Agent J keeps the old one as
  `previous.md` in the same folder after a clear). Agent J's host line names this absolute path for you.
  Never write a handoff under `~/.local/state/agentj/` here: inside the fence that folder is an empty scratch space that
  is thrown away — the write "succeeds" and the file is gone after the compaction.
- **A shared session** (the owner's own Claude Code that Agent J only relays — Agent J's messages name these paths):

| Shared session | File |
|---|---|
| Before a compaction | `~/.local/state/agentj/handoff/compact.md` |
| Before a `/clear` | `~/.local/state/agentj/handoff/clear.md` (used once: Agent J renames it to `clear-used.md` when it hands it back) |

**Before a harness switch (P289, `/switch-harness`)**: the same format, file `switch.md` beside the compaction one —
`<work folder>/.agentj/handover/switch.md` (Agent J's own conversation) or `~/.local/state/agentj/handoff/switch.md`
(shared). The harness being left writes it when Agent J's note asks (≤ 150 lines, the essentials only); the new harness
reads it first. Switching back: read, merge, overwrite — the same file.

When an Agent J message names a path, use exactly that path. Not sure which one you are → the work-folder path.
Never put a session id, hash or random string in a handoff path or file name: the phone masks id-like strings and the
owner can no longer copy the path. Create the folder if missing (`mkdir -p`).

## When to write
- the owner says the context is past half, asks to compact / clear, or asks for a handoff;
- an 〔Agent J 系统提示〕 message asks for it (the phone's /compact does this first when the file is missing or older than
  the current turn);
- you notice the context is getting long in a long task — write it early, update it later.
- the owner says stop for now (「先停一下」「我要关电脑了」): stop at a safe point (finish or undo the current step, start no new
  one, stop the background jobs you started, a local `wip:` commit in a git folder — never pushed), then write this file with
  section 6 saying how to resume; 「继续」「接着干」 reads it and carries on. This is not 「全部停下」, the emergency stop.
Write the file. If the owner asked only for a handoff, stop. If they asked you to compact yourself afterward, execute the self-compaction steps below.

## How
1. The file already exists from this conversation → read it and **merge**: one complete new version, overwrite. Do not
   only append, and do not drop the pitfalls of earlier rounds.
2. Absolute paths only. The owner's requirements and rejections in their own words, quoted.
3. **No credentials**: never a key, token or password — only "in file X, variable Y".
4. Sections 1, 2, 5 and 6 are required; drop the others when empty:

```markdown
# Handoff
- Written: <YYYY-MM-DD HH:MM> (round N)
- Working folder: <absolute path>

## 1. The task (owner's own words)
> <original request and later constraints, quoted>

## 2. Progress
- Done: <items, with absolute file paths>
- In progress: <where exactly it stands>
- Not started: <the rest>

## 3. Decisions
- <decision — who decided — why>
- Decision log: <path from `agentj decide list --json`> — point at it, do not copy its lines here

## 4. Paths and commands
- <absolute path → what it is>; <commands to rerun as-is>

## 5. Pitfalls and failed attempts
- <tried → why it did not work>

## 6. First thing after the compaction
1. <the very next concrete action>

## 7. Open questions for the owner
- <or "none">
```

5. End your reply with the path on its own line in a code block (the phone has a copy button), then one sentence:
   「交接写好了，可以压缩了。」/ "Handoff written; ready to compact."

## After a compaction or /clear
Agent J sends 〔Agent J 系统提示〕「压缩完成。先读交接文件 …，再继续刚才的任务」 by itself when no new message comes (the phone
shows 「压缩完成，Agent 正在恢复上下文」). Before anything else, read that file completely, then carry on with the task it
names — do not wait for the owner to ask — and run `agentj card todo due` once (agentj-add-todo). If the note says there was no handoff this time, continue from the compaction
summary and write a fresh handoff soon.

Calendar / 日历：also run `agentj card cal due --json` on natural wake-up; review today and reminder windows (agentj-calendar). Read events normally and run registered Routines within scope. 正常阅读日程，已登记 Routine 在约定范围内直接办。 No punctual alarm guarantee.


## The owner asks you to compact yourself / 主人让你写好交接然后自己压缩

This is an instruction to act. Write or merge the handoff at the fixed path above, then run:

```bash
agentj capability compact --json
```

- `result=queued`: the current main conversation has accepted a fixed `/compact` through Agent J’s local input socket. End this turn immediately so the queue can run. Say 「交接已写好，压缩已排队，本轮结束后执行。」 / "Handoff written; compaction is queued for after this turn." Queued does not mean completed; the ordinary command result appears in the same conversation.
- Do not poll or wait for your own compaction from this turn. Do not call this command from the compaction-result/recovery turn unless the owner asks again.
- `handoff_missing_sections` in a queued answer names required sections (1, 2, 5, 6) your file lacks: add them and run the command once more in the same turn; the queued request is re-bound to the completed file.
- `why=handoff`: `reason` says what is wrong (`missing` / `used` by an earlier compaction / `old` / `too_large`) and `detail` names the file; fix that one thing and retry once. A handoff from the previous turn that no compaction has used yet is accepted as it is. `why=no_serve`: run `agentj doctor --reconnect`, then retry once. Other refusals: keep the handoff and report the actual reason; never claim the only option is typing in a terminal.
- Claude Code, Codex and OpenCode use their existing command adapters, including shared sessions when the host can verify the served process. Unsupported or unverifiable interfaces return a specific reason; do not inject keys into another terminal or use the owner's private scripts.
- The socket verifies the served process ancestry, explicit owner phone/terminal provenance and fresh handoff before queueing. Missing provenance, system readbacks, workflows, external channels, friends and guests cannot authorize compaction. The existing host-issued heartbeat invitation is a separate one-use path; a heartbeat alone grants no authority. Do not infer owner identity from an absent source.
- A queued request holds its authorization in the host for at most 30 minutes, bound to that exact request, conversation, harness, folder, turn and handoff contents. Execution consumes it once and preserves the verified source after this turn ends. The owner's next phone message waits behind it: the compaction runs first, then the message. A changed conversation/source, a turn the queue did not order, stop or changed handoff cancels it. This accepts no target, arbitrary command, `/clear`, permission answer or new approval.
- 主机先核验当前服务进程、明确的主人手机或终端来源和新鲜交接，再排队；缺失来源、系统读回、工作流、外部通道、好友及访客不能授权压缩。既有心跳邀请单独核验且仅用一次，普通心跳没有压缩权限。排队授权仅由主机持有，最长 30 分钟，绑定这次请求、会话、接口、目录、回合和交接内容；执行时消费一次，回合结束不会丢失已核验来源。主人紧接着发来的手机消息排在它后面：先压缩，再处理消息。会话或来源变化、不经队列的其他回合、急停或交接改动会取消请求。此入口不接受其他目标、任意命令、`/clear` 或审批回答，也不增加审批权限。

### Did it run? / 压缩到底执行了没有
Never guess. `agentj capability compact status` (add `--json` for fields) reads the host's record: the last queue, run, cancellation or refusal with its reason, and the context reading before and after. Right after a compaction some interfaces (OpenCode) only report the new usage with the next reply; status says so instead of showing the old number. Quote it to the owner as it is.
主人问「压缩了没有」「怎么还这么大」时，先运行 `agentj capability compact status`，照它说的回答：何时执行、执行前后用量、或被取消/拒绝的原因。不要凭印象说「被新消息取消了」。

收到「写好交接然后自己压缩」时，写完交接就执行上面的命令；排队成功后结束本轮。不要只回「可以压缩了」，也不要让主人回终端操作。失败要说明真实原因，交接文件保留。只写交接的请求不擅自压缩。


Codex main compaction: Agent J asks for the Markdown handover as a reply without tools and saves it to the fixed work-folder path itself. Do not write a second copy in the protected state directory. / Codex 主对话压缩：Agent J 请求无工具的 Markdown 交接回复，再由主机保存到固定工作目录路径；不要另写进受保护状态目录。
