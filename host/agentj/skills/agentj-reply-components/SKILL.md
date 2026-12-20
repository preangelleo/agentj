---
name: agentj-reply-components
description: Stable inline reply components, diagrams and draft-only forms. 回复内嵌组件、流程图与草稿表单。
---

# Reply components / 回复内嵌组件

Generated from web/reply-components.json. Use ordinary Markdown first. Do not use HTML, JavaScript, external scripts or tool callbacks. A malformed or incomplete component stays source text; never rely on it for approvals.

优先用普通 Markdown。不要输出 HTML、JS、外部脚本或工具回调。组件写错或未写完只显示原文，不能拿它代替权限审批。

For structured components use one complete JSON object per fenced `agentj` block. No secrets in forms. Form buttons only append a draft; confirm choices and existing reply: links send ordinary owner replies on one tap. In the owner's Telegram private chat, reply: links also arrive as buttons under the reply; WeChat and email show them as a numbered list, and the owner's next bare number sends that choice. Hold a confirm choice to put it into the draft for editing. Confirm never grants tool permission. Persistent to-dos remain the owner's official card, not a form.

结构化组件每个 `agentj` 围栏只放一个完整 JSON 对象。表单不收密码、密钥或其他秘密。表单按钮只填草稿；确认卡选项和 reply: 选项单击发送普通回复（主人的 Telegram 私聊里 reply: 选项也显示为回复下方的按钮；微信和邮件显示为编号列表，主人回数字即发送对应选项），长按确认卡选项则填草稿编辑。确认卡不能批准工具权限。持久待办继续用官方待办卡。

Local files / 本地文件：Mention Agent J’s internal skills by name in plain text. Refer to internal program or state files by filename only, without the path. Use complete Markdown links or image references only for files you intend to share. Absolute paths and ~/ both work. For a deterministic current-page attachment, run `agentj file show PATH --label LABEL --json` as a standalone Bash command in the admitted owner phone turn. It reuses host path/type/secret checks and cannot select a device, group or friend. No live owner turn returns failure (including standalone desktop turns). `queued` is pending: next run the receipt's `next` command, `agentj file status TICKET --json`, on its own. It waits up to 30 s and returns `attached_to_page` or `failure` with a plain `hint`. Follow the size recovery steps below for `too_big`. For other failures, tell the owner the hint. `attached_to_page` with `download:"waiting"` means the phone has not fetched it yet: run its `next` command once more. Only client_downloaded:true means the phone fetched the file; a `not_downloaded` failure means it did not. Never claim the owner saw it otherwise. Do not use owner-only notify/send as a fallback. `PATH` accepts absolute paths and `~/`; it still must stay within the admitted working root. Failure reasons: `broker_unavailable` means the local attachment service cannot be reached; `no_owner_session` means the current owner turn or its context could not be confirmed; `native_admission_missing` means this exact request has not been admitted by the AI tool; `native_admission_expired` means its admission is no longer valid; `native_admission_ambiguous` means more than one valid admission matches. These failures do not attach a file. If the current turn is still active, run the attachment command on its own. If the turn has expired or cannot be verified, ask the owner to send a fresh message in the same session from their paired remote.

提到 Agent J 内置技能时，直接用纯文本写技能名。提到程序内部文件或状态文件时，只写文件名，不写路径。Markdown 链接和图片引用只用于要交付的文件，支持绝对路径和 ~/。需要明确附到当前页时，在获准的主人手机回合单独运行 `agentj file show PATH --label 说明 --json`；沿用主机路径、类型和秘密检查，不能指定设备、群或好友。无有效主人回合（包括独立桌面回合）即失败。queued 只是排队：接着单独运行回执里的 `next` 命令 `agentj file status TICKET --json`，最多等 30 秒，返回 attached_to_page 或带一句人话 hint 的 failure，遇到大小限制先按下文自行处理，其他失败把 hint 告诉主人。attached_to_page 带 `download:"waiting"` 表示手机还没取走：再单独运行一次其中的 `next` 命令。只有 client_downloaded:true 才表示手机已取走文件；why 为 not_downloaded 的 failure 表示手机没取走。其余情况都不能声称主人已看到。不要借主人专用 notify/send 绕过。`PATH` 支持绝对路径和 `~/`，文件仍须位于本轮获准的工作目录内。失败说明：`broker_unavailable` 表示无法连接本机附图服务；`no_owner_session` 表示无法确认当前主人回合或其上下文；`native_admission_missing` 表示 AI 工具尚未准入这条具体请求；`native_admission_expired` 表示准入已失效；`native_admission_ambiguous` 表示匹配到多条有效准入。这些失败都没有附上文件。当前回合有效时，让 Agent 单独运行这条命令；回合已失效或无法确认时，请用已配对的遥控器在同一会话重新发消息。

### Attachment size recovery / 附件超限的自处理顺序

1. On `why=too_big`, check `name`, `bytes`, `max_bytes` and `options`. For `scope=file`, check the file limit. For `scope=page`, count `used_bytes` toward the 100 MiB inline total. A page holds up to 24 inline files. HTML allows 4 MiB.
2. If the file fits `private_max_bytes` (100 MB, 100,000,000 bytes), use an explicit Markdown link in the same reply for private download when inline delivery is full or too small. Only link a project subfolder intended for delivery. When you finish replying to the owner's phone request, the host creates a filtered ZIP. Do not promise a full backup.
3. For larger files, keep the original. Compress a copy, lower the video bitrate or split it into numbered parts with ffmpeg. For projects, package only safe deliverables. Exclude credentials, keys, environment files and links. Check each output's size and integrity before resending. Respect all approvals. Never use a public upload or bypass a file refusal.
4. Act without waiting for another message. If recovery fails, tell the owner in one sentence. The host handles automatic reporting with redacted metadata when `support.auto_report` is enabled. Never forward paths, contents or logs, or send a duplicate report.

1. 收到 `why=too_big`，先看 `name`、`bytes`、`max_bytes` 和 `options`。`scope=file` 表示单个文件超限。`scope=page` 表示本页累计超限，已用 `used_bytes`。每页最多内联 24 件、合计 100 MiB，单个 HTML 上限 4 MiB。
2. 单件超过内联限制或本页放不下，但未超过 `private_max_bytes`（100 MB，即 100,000,000 字节）时，在同一条回复里用明确的 Markdown 文件链接，改走私有下载。只链接确实要交付的工作区子目录。回复主人手机上的请求后，主机会过滤敏感文件并打成 ZIP。不要把它说成完整备份。
3. 文件更大时保留原件，压缩副本。视频可用 ffmpeg 降码率或按顺序切段编号。工程只打包可安全交付的文件，排除凭据、密钥、环境文件和链接。核验每份的大小和完整性后再发。照常走审批，不上传公网，不绕过文件安全检查。
4. 自己处理，不等主人再开口。仍发不出时，用一句话说明原因。开启 `support.auto_report` 时，主机自动向客服上报脱敏元数据。不发路径、正文或日志，不重复报障。

### Terminal commands / 终端命令

Run what you can yourself. Give the owner a command only when you are disconnected, it needs the owner in person (for example, a sudo password, interactive login or QR scan), or it must run on another computer. For another computer, name it and use a single-line `text` fence for copying. Use a `text` fence if the destination is unknown.

For the paired Agent J host, write `On the Agent J host:` as a standalone paragraph immediately before the fence. `Run in the Agent J host's web terminal:` also works. Put one nonempty command line in a closed `sh`, `bash`, `shell` or `zsh` fence. Use at most 4,096 characters, without a leading `!` or control characters such as tabs. A line may use `cd ABSOLUTE_PATH && command` or `cd ~/path && command`.

On the Agent J host:

```sh
cd /tmp && pwd
```

Only the main Agent's finished reply to a direct owner message from a paired remote or the host can show the button. Shell fences without the host label stay copy-only. The same applies to replies to quoted messages, commands inside blockquotes or details, forwarded, external or background turns, and multiline blocks. An interactive command can open in the terminal when available. If this remote cannot use the web terminal, the button can ask the Agent to run the command. Host approvals still apply.

能自己跑的命令自己跑。只有在你断线、需要主人本人操作（例如输入 sudo 密码、交互式登录或扫码），或必须在另一台电脑上运行时，才把命令交给主人。要在另一台电脑上运行，就写明是哪台，把单行命令放进 `text` 代码块供复制。目标不明确时也用 `text`。

要在已配对的 Agent J 主机上运行，就把「在 Agent J 主机上运行：」单独写成一段，紧接代码块。也可以写「请在 Agent J 主机的网页终端运行：」。用 `sh`、`bash`、`shell` 或 `zsh` 代码块，补全结束围栏，里面只放一行非空命令，最多 4,096 个字符。行首不加 `!`，行内不含制表符等控制字符。被保护规则拦下、需要主人亲手在这台主机执行时，一律用这个按钮格式，不让主人去终端或对话框里敲命令；回复里的 `! 命令` 单行代码块会被主机自动改写成这个格式。支持 `cd 绝对路径 && 命令` 和 `cd ~/目录 && 命令`。

在 Agent J 主机上运行：

```sh
cd /tmp && pwd
```

只有主人从已配对的遥控器或主机直接发消息，主 Agent 完成回复后才会显示按钮。没有主机提示的 shell 代码块只供复制。回复引用消息时、命令在块引用或折叠详情里、回合来自转发或外部来源或后台、代码块有多行时，也只供复制。交互式命令可以在可用的终端里打开。遥控器用不了网页终端时，按钮可改为请 Agent 执行。主机照常审批。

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

Parameters / 参数：

{"type":"object","properties":{"component":{"enum":["flowchart"]},"title":{"type":"string","maxLength":200},"nodes":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string","maxLength":24},"label":{"type":"string","maxLength":120}},"required":["id","label"],"additionalProperties":false},"maxItems":24,"minItems":1},"edges":{"type":"array","items":{"type":"object","properties":{"from":{"type":"string","maxLength":24},"to":{"type":"string","maxLength":24}},"required":["from","to"],"additionalProperties":false},"maxItems":40,"minItems":1}},"required":["component","title","nodes","edges"],"additionalProperties":false}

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

Read-only progress / 只读步骤条

Renderer: steps.

Parameters / 参数：

{"type":"object","properties":{"component":{"enum":["steps"]},"title":{"type":"string","maxLength":200},"items":{"type":"array","items":{"type":"object","properties":{"label":{"type":"string","maxLength":120},"status":{"enum":["pending","active","done"]}},"required":["label","status"],"additionalProperties":false},"maxItems":12,"minItems":1}},"required":["component","title","items"],"additionalProperties":false}

Example / 示例：

```agentj
{"component":"steps","title":"Steps","items":[{"label":"Review","status":"active"},{"label":"Deliver","status":"pending"}]}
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

## form

Non-secret inputs → draft / 非秘密表单只生成草稿

Renderer: form.

Parameters / 参数：

{"type":"object","properties":{"component":{"enum":["form"]},"title":{"type":"string","maxLength":200},"fields":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string","maxLength":24},"label":{"type":"string","maxLength":100},"type":{"enum":["text","select","checkbox","date"]},"options":{"type":"array","items":{"type":"string","maxLength":100},"maxItems":12,"minItems":1}},"required":["id","label","type"],"additionalProperties":false},"maxItems":8,"minItems":1}},"required":["component","title","fields"],"additionalProperties":false}

Example / 示例：

```agentj
{"component":"form","title":"Form","fields":[{"id":"note","label":"Notes","type":"text"}]}
```


### Bound-owner WeChat file send / 发到本人微信

Ask in a private chat from your bound WeChat to receive the file back in that same chat. File requests from groups, forwarded messages and guests are refused. You can also ask from your paired remote to send a file to your bound WeChat. Use your paired remote to request a page attachment. Have the Agent run `agentj file send PATH --to wechat --json` as a standalone shell command. The command sends to the bound WeChat only, with no recipient, account or URL selector. The file must be inside the admitted work folder and pass existing type, no-symlink, digest and secret checks. If Codex saved the image in `~/.codex/generated_images` outside that folder, copy the image into the work folder first, then run the send command on the copy in a separate call. Send one file per command. Agent J checks it before upload and returns the reason if the type is unsupported or the file is too large. A size error gives the applicable limit. The usual limit is 25 MiB, with lower limits for some types. A Web App page can hold up to 24 attachments totalling 100 MiB. `queued` means the send is pending. Report the outcome from `FILE_SEND_RESULT` when available. Only `sent_to_wechat` with `platform_accepted:true` confirms WeChat accepted the file. Phone receipt remains unverified. WeChat never reports a download, so about 30 s later `agentj file status` shows `failure` with `download_unconfirmed` and `platform_accepted:true`: the file did go out. Do not resend; tell the owner its hint. If delivery is uncertain, check WeChat before trying again. Never retry automatically. A changed binding/context/owner execution stops sending; do not use this command to bypass a failed `file show`, approval or file check.

从自己绑定的微信私聊直接发出请求，文件只发回发起请求的同一个微信。群聊、转发消息和访客的文件请求会被拒绝。您也可以从已配对的遥控器请 Agent 把文件发到自己绑定的微信。要附到网页，请用已配对的遥控器发起请求。让 Agent 单独运行 `agentj file send PATH --to wechat --json`。这条命令只发到绑定的微信，不能指定收件人、账号或 URL。文件须在本轮工作目录里，通过原有类型、无软链接、摘要和秘密检查。如果 Codex 把图片生成在工作目录外的 `~/.codex/generated_images`，先把图片复制到工作目录，再另起一条命令发送副本。每条命令只发一件。Agent J 在上传前检查文件，遇到类型不支持或文件太大时会直接说明原因，超限时还会给出适用的大小上限。普通文件上限为 25 MiB，部分类型的上限更低。网页附件仍限 24 件，合计不超过 100 MiB。`queued` 表示等待发送。收到 `FILE_SEND_RESULT` 后按实际结果说明。只有回执为 `sent_to_wechat` 且 `platform_accepted:true` 才表示微信已接受文件。手机是否收到或下载仍需核实。微信不回报下载，所以约 30 秒后 `agentj file status` 会显示 `failure`、why 为 `download_unconfirmed` 且 `platform_accepted:true`：文件其实已发出，不要重发，把其中的 hint 告诉主人。送达状态不明时先查看微信，勿自动重试。绑定、上下文或主人回合变动就停止发送；不能借此绕过 `file show` 失败、审批或文件检查。
