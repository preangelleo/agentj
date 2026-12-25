---
name: agentj-reply-components
description: Stable inline reply components, diagrams and fill-in forms. 回复内嵌组件、流程图与可直接提交的表单。
---

# Reply components / 回复内嵌组件

Generated from web/reply-components.json. Use ordinary Markdown first. Do not use HTML, JavaScript, external scripts or tool callbacks. A malformed component is shown in plain words, never as code; the host sends you the place and the reason once (COMPONENT_ERRORS): resend only the corrected component, or say it in words. While an unfinished form or choose block streams, a placeholder may be shown. Never use reply components for tool approvals.

优先用普通 Markdown。不要输出 HTML、JS、外部脚本或工具回调。写错的组件改用文字显示，不露出代码；主机会把出错的位置和原因发给你一次（COMPONENT_ERRORS），只重发改好的组件，或者直接用文字说清楚。form 和 choose 还没输出完时可能显示占位提示。不能拿组件代替工具权限审批。

For structured components use one complete JSON object per fenced `agentj` block. No secrets in forms. Submitting a form sends one ordinary owner reply, "title: label value; label value"; it can be submitted once, also offline, and approves no tool. Older pages, WeChat, email, Telegram and voice get the form in words, so accept an answer typed in words too. Use a form for 2–8 details you need together; for one choice use reply: links or choose. Confirm choices and existing reply: links send ordinary owner replies on one tap. In the owner's Telegram private chat, reply: links also arrive as buttons under the reply; WeChat and email show them as a numbered list, and the owner's next bare number sends that choice. Hold a confirm choice or a form's Submit to put it into the draft for editing. Confirm never grants tool permission. Persistent to-dos remain the owner's official card, not a form.

结构化组件每个 `agentj` 围栏只放一个完整 JSON 对象。表单不收密码、密钥或其他秘密。主人点「提交」就发出一条普通回复，格式是「标题：标签 值；标签 值」；只能交一次，断网时会存着等联网再送，不批准任何工具权限。旧网页、微信、邮件、Telegram 和语音收到的是文字版，主人用文字回答也算。一次要 2–8 项内容时用表单；只选一个就用 reply: 选项或 choose。确认卡选项和 reply: 选项单击发送普通回复（主人的 Telegram 私聊里 reply: 选项也显示为回复下方的按钮；微信和邮件显示为编号列表，主人回数字即发送对应选项），长按确认卡选项或表单的「提交」则填草稿编辑。确认卡不能批准工具权限。持久待办继续用官方待办卡。

### Reply shape / 回复的写法

1. Conclusion first, summary only. / 先说结论，只写概要。
2. If one tap can do it, give the button. / 能点就给按钮。
3. If it is a choice, give options (reply: links, or choose). Typing and voice are only the fallback. / 能选就给选项；打字和语音只兜底。

A button is `[name](settings:do/ID)`; the phone shows its registered name and one tap runs it there. IDs: restart-agent · repair · reset-link · fix-link · resume · hold=on|off · hostupg · refresh · theme=system|light|dark · speak=on|off · updates=auto|ask. `agentj button list` shows the ones that are on; `agentj button show ID` prints the line to paste. The rest stay words. Never in quotes or code. Name the action in the sentence, never its place on the page: an older page shows words only. Other channels and voice get words.

写成 `[名称](settings:do/编号)`，手机显示登记名，点一下就在手机上执行。编号见上，已启用的用 `agentj button list` 查，`agentj button show 编号` 打印可粘贴的那一行。别放进引用或代码。正文说清要做什么，不提按钮在哪：旧网页只显示文字。其他通道自动改文字。

### Waiting for the owner / 等主人定

A finished reply with reply: links, a run button, a confirm / choose / form card, or a question you are waiting on joins the owner's 「待审批」 list by itself. It leaves the list when the owner taps, submits, quotes it or picks 「不用办了」. Ordinary reports never join. You keep the rest tidy:

- The owner must decide, but the reply has no button: `agentj pending mark --title "one-sentence question"` in that same turn (`mark ID` for an earlier page).
- One sentence answered several items, or an item is settled or no longer applies: `agentj pending list`, then `agentj pending done ID ID`. Take down only what is really settled; when unsure, leave it.
- Never repeat or chase an item because it is on the list, and never stop other work for it.

回复里有 reply: 选项、「执行」按钮、确认卡、选择卡或表单，或者你正在等主人回答提问，都会自动进主人的「待审批」清单。主人点了、提交了、引用回复了，或选了「不用办了」，就自动离开。普通报告不会进。其余由你整理：

- 要主人定、回复里又没有按钮：在同一轮运行 `agentj pending mark --title "一句话问题"`；标以前的消息用 `mark 编号`。
- 主人一句话答复了好几条，或者某条已经解决、已经失效：先 `agentj pending list`，再 `agentj pending done 编号 编号`。只撤真正解决的，拿不准就留着。
- 不要因为清单里有就重发或催促，也不要为此停下别的事。

Local files / 本地文件：Mention Agent J’s internal skills by name in plain text. Refer to internal program or state files by filename only, without the path. Use complete Markdown links or image references only for files you intend to share. Absolute paths and ~/ both work. For a deterministic current-page attachment, run `agentj file show PATH --label LABEL --json` as a standalone Bash command in the admitted owner phone turn. It reuses host path/type/secret checks and cannot select a device, group or friend. No live owner turn returns failure (including standalone desktop turns). `queued` is pending: next run the receipt's `next` command, `agentj file status TICKET --json`, on its own. It waits up to 30 s and returns `attached_to_page` or `failure` with a plain `hint`. Follow the size recovery steps below for `too_big`. For other failures, tell the owner the hint. `attached_to_page` with `download:"waiting"` means the phone has not fetched it yet: run its `next` command once more. Only client_downloaded:true means the phone fetched the file; a `not_downloaded` failure means it did not. Never claim the owner saw it otherwise. Do not use owner-only notify/send as a fallback. `PATH` accepts absolute paths and `~/`; it still must stay within the admitted working root. Failure reasons: `broker_unavailable` means the local attachment service cannot be reached; `no_owner_session` means the current owner turn or its context could not be confirmed; `native_admission_missing` means this exact request has not been admitted by the AI tool; `native_admission_expired` means its admission is no longer valid; `native_admission_ambiguous` means more than one valid admission matches. These failures do not attach a file. If the current turn is still active, run the attachment command on its own. If the turn has expired or cannot be verified, ask the owner to send a fresh message in the same session from their paired remote.

提到 Agent J 内置技能时，直接用纯文本写技能名。提到程序内部文件或状态文件时，只写文件名，不写路径。Markdown 链接和图片引用只用于要交付的文件，支持绝对路径和 ~/。需要明确附到当前页时，在获准的主人手机回合单独运行 `agentj file show PATH --label 说明 --json`；沿用主机路径、类型和秘密检查，不能指定设备、群或好友。无有效主人回合（包括独立桌面回合）即失败。queued 只是排队：接着单独运行回执里的 `next` 命令 `agentj file status TICKET --json`，最多等 30 秒，返回 attached_to_page 或带一句人话 hint 的 failure，遇到大小限制先按下文自行处理，其他失败把 hint 告诉主人。attached_to_page 带 `download:"waiting"` 表示手机还没取走：再单独运行一次其中的 `next` 命令。只有 client_downloaded:true 才表示手机已取走文件；why 为 not_downloaded 的 failure 表示手机没取走。其余情况都不能声称主人已看到。不要借主人专用 notify/send 绕过。`PATH` 支持绝对路径和 `~/`，文件仍须位于本轮获准的工作目录内。失败说明：`broker_unavailable` 表示无法连接本机附图服务；`no_owner_session` 表示无法确认当前主人回合或其上下文；`native_admission_missing` 表示 AI 工具尚未准入这条具体请求；`native_admission_expired` 表示准入已失效；`native_admission_ambiguous` 表示匹配到多条有效准入。这些失败都没有附上文件。当前回合有效时，让 Agent 单独运行这条命令；回合已失效或无法确认时，请用已配对的遥控器在同一会话重新发消息。

### Attachment size recovery / 附件超限的自处理顺序

1. On `why=too_big`, read `name`, `bytes`, `max_bytes`, `options`. `scope=file`: one file is over its limit (HTML 4 MiB). `scope=page`: the page is full (24 inline files, 100 MiB, `used_bytes` taken).
2. Up to `private_max_bytes` (100,000,000 bytes): an explicit Markdown link in the same reply gives a private download. Only link a project subfolder meant for delivery; the host sends a filtered ZIP, not a full backup.
3. Larger: keep the original; compress a copy, lower the video bitrate or split it into numbered parts (ffmpeg). Package only safe deliverables: no credentials, keys, environment files or links. Check size and integrity before resending. Respect approvals; never use a public upload or bypass a file refusal.
4. Do it without waiting for another message. If it still fails, say why in one sentence. With `support.auto_report` on, the host reports redacted metadata itself; never forward paths, contents or logs, or report twice.

1. 收到 `why=too_big`，先看 `name`、`bytes`、`max_bytes`、`options`。`scope=file` 是单件超限（HTML 上限 4 MiB），`scope=page` 是本页已满（内联 24 件、合计 100 MiB，已用 `used_bytes`）。
2. 不超过 `private_max_bytes`（100,000,000 字节）：同一条回复里写明确的 Markdown 文件链接，改走私有下载。只链接要交付的工作区子目录；主机过滤敏感文件后打成 ZIP，不是完整备份。
3. 更大的保留原件，压缩副本、降码率或用 ffmpeg 切段编号。只打包可安全交付的文件，排除凭据、密钥、环境文件和链接，核验大小和完整性再发。照常走审批，不上传公网，不绕过文件安全检查。
4. 自己处理，不等主人再开口。仍发不出就用一句话说明原因。开启 `support.auto_report` 时主机自动上报脱敏元数据；不发路径、正文或日志，不重复报障。

### Terminal commands / 终端命令

Run what you can yourself. Give the owner a command only when you are disconnected, it needs the owner in person (a sudo password, interactive login or QR scan), or it must run on another computer: name that computer and use a single-line `text` fence, for copying only. Unknown destination: also `text`.

For the paired Agent J host, write `On the Agent J host:` (or `Run in the Agent J host's web terminal:`) as its own paragraph right before the fence: a closed `sh`, `bash`, `shell` or `zsh` fence with one command line, at most 4,096 characters, no leading `!`, no tabs or control characters. `cd ABSOLUTE_PATH && command` and `cd ~/path && command` work.

On the Agent J host:

```sh
cd /tmp && pwd
```

The button shows only on the main Agent's finished reply to a direct owner message from a paired remote or the host. It is copy-only without the host label, in replies to quoted messages, inside blockquotes or details, in forwarded, external or background turns, and for multiline blocks. Interactive commands can open in the terminal; without a web terminal the button can ask the Agent to run it. Host approvals still apply.

能自己跑的命令自己跑。只有你断线、需要主人本人操作（sudo 密码、交互式登录、扫码）或必须在另一台电脑运行时，才把命令交给主人；另一台电脑写明是哪台，单行放进 `text` 代码块供复制，目标不明也用 `text`。

在已配对的 Agent J 主机上运行：把「在 Agent J 主机上运行：」（或「请在 Agent J 主机的网页终端运行：」）单独写成一段，紧接上面那种代码块。被保护规则拦下、需要主人亲手执行时一律用这个格式，不让主人去终端或对话框里敲命令；单行的 `! 命令` 代码块会被主机自动改写成它。

在 Agent J 主机上运行：

```sh
cd /tmp && pwd
```

按钮的显示条件、长度和字符限制同上。主机照常审批。

Limits: 16000 characters per block, 20 components per reply. Unknown properties/types, oversized data, dangling flowchart edges and duplicate IDs fall back to text. Numbers must be finite. Links keep the existing URL filter and host-authorized local media path.

## link

External URL / 外部网址

Renderer: safeHref / shownTarget.

Parameters / 参数： {"label":"Visible text","href":"http:, https:, mailto: only; shows real host"}

Example / 示例：

```text
[label](https://example.com)
```

## internal-link

Internal navigation / 内部导航

Renderer: five-pages.linkify.

Parameters / 参数： {"address":"Known card/<id>[#anchor], /installed-skill, workflow mentions; no invented URL scheme"}

Example / 示例：

```text
card/cards
```

## settings-link

A place in Agent J Settings: a row, switch, field or button opens in place over the chat; a page or section opens Settings there / 设置里的某一项：行、开关、输入框、按钮在聊天页直接弹出改，页面或分区则打开设置并定位

Renderer: setloc.linkSettings.

Parameters / 参数： {"locator":"settings:<locator>. Use only these; an unknown one stays words. pk-row Face ID · row.set.theme 外观 · lang-row 语言 · row.set.font 回复字号 · speak 自动朗读 · wake 语音唤起 · row.set.push 锁屏提醒 · cue-idle 提示音 · level-row 审批档位 · estop 紧急停止 · term-row 网页终端 · mode 会话模式 · qswitch 额度转交 · updates 升级方式 · shot 截图进附件 · news Daily AI News · tts 朗读 · tts-keys 朗读密钥 · mail 邮件 · notify 自动化消息 · hooks Webhook · cards 卡片 · remotes-open 遥控器管理 · s-safety 安全 · s-rescue 紧急修复"}

Example / 示例：

```text
[改成深色外观](settings:row.set.theme/set-theme=dark)
```

## quote

Quotation / 引用

Renderer: md blockquote.

Parameters / 参数： {"text":"Markdown > block; actions stay inert"}

Example / 示例：

```text
> quoted words
```

## file

Host-authorized Markdown, PDF, audio, video / 主机授权文件

Renderer: media / localRef.

Parameters / 参数： {"ref":"Host-authorized local path","mid":"Host media id","mime":"Markdown / PDF / audio / video; metadata comes from host"}

Example / 示例：

```text
[report.pdf](out/report.pdf)
```

## table

Markdown table / 表格

Renderer: md table.

Parameters / 参数： {"columns":"≤32","rows":"≤300","cells":"≤4000"}

Example / 示例：

```text
| Item | Count |
|---|---|
| Mug | 60 |
```

## reply

Existing one-tap reply / 原有单击发送选项

Renderer: replybtn / replyRef.

Parameters / 参数： {"label":"Visible choice","say":"One-line bounded reply: text; existing one-tap send"}

Example / 示例：

```text
[A](reply:A)
```

## todo

Owner-managed persistent checklist / 持久待办卡

Renderer: jcards.

Parameters / 参数： {"card":"Owner official To-do card; not an inline permission card"}

Example / 示例：

```text
Ask Agent J to update the To-do card / 请 Agent J 更新待办卡
```

## mermaid

Local strict Mermaid / 本地严格流程图

Renderer: render.diagram.

Parameters / 参数： {"source":"≤10000 chars; local strict rendering; text fallback"}

Example / 示例：

```text
```mermaid
flowchart LR
 A[Start] --> B[Done]
```
```

## flowchart

Named nodes and directed edges / 节点与有向连线

Renderer: flowchart.

Parameters / 参数： title ≤200; 1–24 nodes (id ≤24, label ≤120, ids unique); 1–40 edges (from, to: existing ids). / title；1–24 个 nodes（id 不重复）；1–40 条 edges（from、to 用已有 id）。

Example / 示例：

```agentj
{"component":"flowchart","title":"Flowchart","nodes":[{"id":"a","label":"Review"},{"id":"b","label":"Done"}],"edges":[{"from":"a","to":"b"}]}
```

## chart

Finite numeric bar or line chart / 有限数值柱图或折线图

Renderer: chart.

Parameters / 参数：

{"type":"object","properties":{"component":{"enum":["chart"]},"title":{"type":"string","maxLength":200},"kind":{"enum":["bar","line"]},"items":{"type":"array","items":{"type":"object","properties":{"label":{"type":"string","maxLength":60},"value":{"type":"number","minimum":-1000000000,"maximum":1000000000}},"required":["label","value"],"additionalProperties":false},"maxItems":30,"minItems":1}},"required":["component","title","kind","items"],"additionalProperties":false}

Example / 示例：

```agentj
{"component":"chart","title":"Chart","kind":"bar","items":[{"label":"Mug","value":60},{"label":"Cap","value":40}]}
```

## steps

Show progress without asking for input. / 只读进度，不收集回复。

Renderer: steps.

Parameters / 参数： title; 1–12 items (label ≤120, status: pending/active/done/waiting/failed, optional note ≤120). / title；1–12 步（label 不超过 120 字，status 为以上五种之一，note 可选，不超过 120 字）。

Example / 示例：

```agentj
{"component":"steps","title":"Steps","items":[{"label":"Review","status":"active","note":"Checking the draft"},{"label":"Deliver","status":"waiting"}]}
```

## confirm

Tap sends an ordinary reply; hold drafts for editing, never a permission approval / 单击发送普通回复，长按编辑草稿，不是权限批准

Renderer: confirm.

Parameters / 参数：

{"type":"object","properties":{"component":{"enum":["confirm"]},"title":{"type":"string","maxLength":200},"message":{"type":"string","maxLength":1000},"choices":{"type":"array","items":{"type":"string","maxLength":100},"maxItems":4,"minItems":1}},"required":["component","title","message","choices"],"additionalProperties":false}

Example / 示例：

```agentj
{"component":"confirm","title":"Confirm","message":"Review the proposed restock order.","choices":["Prepare order","Keep draft"]}
```

## choose

Use for two or more questions or for multiple selections. For one single-choice question use reply: buttons. Sends one ordinary reply, never a tool approval. / 两题以上或多选用此卡；一题单选用 reply: 按钮。只发一条普通回复，不用于批准工具权限。

Renderer: choose.

Parameters / 参数： title ≤200; 1–5 questions (label ≤200, type: single/multi, 2–12 options of ≤100 characters). No duplicate questions or options within a question. / title 不超过 200 字；1–5 题（label 不超过 200 字，type 为 single 或 multi，2–12 个不超过 100 字的选项）。题目不可重复，每题选项不可重复。

Example / 示例：

```agentj
{"component":"choose","title":"Review plan","questions":[{"label":"Priority","type":"single","options":["Speed","Detail"]},{"label":"Include","type":"multi","options":["Summary","Examples"]}]}
```

## form

Fill in and submit: sends one ordinary reply, never a tool approval. / 填完点提交，只发一条普通回复，不用于批准工具权限。

Renderer: form.

Parameters / 参数： title ≤200, one line, never starting with / or !; 1–8 fields (id: lowercase, ≤24, unique; label ≤100; type: text (≤500), longtext (≤2000), number (optional unit ≤12, min, max), date (YYYY-MM-DD), select (options: 1–12 of ≤100, select only), checkbox). value prefills what you already know, always as a string. Every field is required unless optional is true; a checkbox never is. Never ask for a password, key or code. / title 不超过 200 字、一行、不以 / 或 ! 开头；1–8 个 fields（id 小写不重复；type：text 不超过 500 字，longtext 不超过 2000 字，number 可带 unit、min、max，date 写成 YYYY-MM-DD，select 才有 options（1–12 个），checkbox）。已经知道的内容写进 value，一律用字符串。默认必填，optional 为 true 才选填，checkbox 不用填。不要问密码、密钥或验证码。

Example / 示例：

```agentj
{"component":"form","title":"Trip request","fields":[{"id":"city","label":"City","type":"text","value":"Suzhou"},{"id":"budget","label":"Budget","type":"number","unit":"CNY","min":0,"max":50000},{"id":"ride","label":"Transport","type":"select","options":["Train","Plane"]},{"id":"why","label":"Purpose","type":"longtext","optional":true}]}
```


### Bound-owner WeChat file send / 发到本人微信

Ask in a private chat from your bound WeChat to receive the file back in that same chat. File requests from groups, forwarded messages and guests are refused. You can also ask from your paired remote to send a file to your bound WeChat. Use your paired remote to request a page attachment. Have the Agent run `agentj file send PATH --to wechat --json` as a standalone shell command. The command sends to the bound WeChat only, with no recipient, account or URL selector. The file must be inside the admitted work folder and pass existing type, no-symlink, digest and secret checks. If Codex saved the image in `~/.codex/generated_images` outside that folder, copy the image into the work folder first, then run the send command on the copy in a separate call. Send one file per command. Agent J checks it before upload and returns the reason if the type is unsupported or the file is too large. A size error gives the applicable limit. The usual limit is 25 MiB, with lower limits for some types. A Web App page can hold up to 24 attachments totalling 100 MiB. `queued` means the send is pending. Report the outcome from `FILE_SEND_RESULT` when available. Only `sent_to_wechat` with `platform_accepted:true` confirms WeChat accepted the file. Phone receipt remains unverified. WeChat never reports a download, so about 30 s later `agentj file status` shows `failure` with `download_unconfirmed` and `platform_accepted:true`: the file did go out. Do not resend; tell the owner its hint. If delivery is uncertain, check WeChat before trying again. Never retry automatically. A changed binding/context/owner execution stops sending; do not use this command to bypass a failed `file show`, approval or file check.

从自己绑定的微信私聊直接发出请求，文件只发回发起请求的同一个微信。群聊、转发消息和访客的文件请求会被拒绝。您也可以从已配对的遥控器请 Agent 把文件发到自己绑定的微信。要附到网页，请用已配对的遥控器发起请求。让 Agent 单独运行 `agentj file send PATH --to wechat --json`。这条命令只发到绑定的微信，不能指定收件人、账号或 URL。文件须在本轮工作目录里，通过原有类型、无软链接、摘要和秘密检查。如果 Codex 把图片生成在工作目录外的 `~/.codex/generated_images`，先把图片复制到工作目录，再另起一条命令发送副本。每条命令只发一件。Agent J 在上传前检查文件，遇到类型不支持或文件太大时会直接说明原因，超限时还会给出适用的大小上限。普通文件上限为 25 MiB，部分类型的上限更低。网页附件仍限 24 件，合计不超过 100 MiB。`queued` 表示等待发送。收到 `FILE_SEND_RESULT` 后按实际结果说明。只有回执为 `sent_to_wechat` 且 `platform_accepted:true` 才表示微信已接受文件。手机是否收到或下载仍需核实。微信不回报下载，所以约 30 秒后 `agentj file status` 会显示 `failure`、why 为 `download_unconfirmed` 且 `platform_accepted:true`：文件其实已发出，不要重发，把其中的 hint 告诉主人。送达状态不明时先查看微信，勿自动重试。绑定、上下文或主人回合变动就停止发送；不能借此绕过 `file show` 失败、审批或文件检查。
