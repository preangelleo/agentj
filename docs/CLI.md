---
title: agentj command reference
nav: agentj command reference
summary: Every command, option and default generated from the current CLI, with quick recovery commands.
order: 18
---


# agentj command reference

Generated from the CLI and checked at build time. Help without a separate translation retains its source wording.

[Set up AI tools](/docs/setup-agents/) · [On your computer](/docs/computer/) · [Install Agent J](/docs/install/)

## Quick recovery

Diagnose installation, network and service failures

```bash
agentj doctor
```

Open this computer’s Agent management page

```bash
agentj admin
```

Show the phone pairing QR code

```bash
agentj pair
```

Start the background service

```bash
agentj service start
```

Stop the background service

```bash
agentj service stop
```

Restart after configuration changes

```bash
agentj service restart
```

Check background service status

```bash
agentj service status
```

Upgrade Agent J

```bash
agentj update apply
```

Allow inbound messages in shared Claude sessions

```bash
agentj config claude-inbound on
```

Show Claude usage on the phone

```bash
agentj config claude-statusline on
```

Enable automatic upgrades

```bash
agentj config auto-update on
```

Pause automatic upgrades

```bash
agentj config auto-update off
```

Stricter shared approvals: ask the phone even when a credential is only read

```bash
agentj config approvals strict
```

List paired devices

```bash
agentj devices
```

Restart the Agent after changing a key or proxy

```bash
agentj agent restart
```

Emergency stop: interrupt the Agent and pause tasks

```bash
agentj stop
```

Resume after an emergency stop

```bash
agentj resume
```

## Emergency AI switch

A failed original AI check does not block a normal switch. --force skips pre-switch probes, keeping startup checks and rollback. The target must be installed.

```bash
agentj agent switch claude --force
agentj agent switch codex --force
agentj agent switch opencode --force
agentj agent switch kimi --force
agentj agent switch qwen --force
agentj agent switch dsh --force
```

## All commands

<details>

<summary>Expand all generated options and help</summary>

### agentj

```text
Agent J host (alpha): talk to your own Agent from your phone
```

```bash
agentj --help
```

```text
usage: agentj [-h] [-V] [--migrate-legacy] [--instance N] [--fresh]
              {doctor,reload,service,rescue,update,init,serve,protocol,pair,devices,revoke,send,notify,status,name,api,admin,login,unlink,news,report-hostname,remote-pair,remote-unbind,agent,passphrase,approvals,budget,feedback,stop,queue,pending,pause,resume,faceid,memory,activity,config,history,inbox,asr,tasks,wizard,automation,keep-awake,unlock-self,browser,files,delete,rm,trash,setup,google,mail,report,contacts,hook,ask,qr,screen,verify-owner,workflows,sudo,secret,cloudflare,cf,fn,uv,terminal,assist,provider,sudo-helper,docs-rule,handover,seat,wechat,telegram-cursor,file,plaza,support,data,diag,preflight,skills,capability,goal,heartbeat,quota,account,imessage,relay,busy,decide,button,local-model,recall,bots,friends,local,codex-sandbox,migrate,alias,instances,label,onboarding,tts,usage,learn,form} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `-V / --version` | `null` | false | — | `show program's version number and exit` |
| `--migrate-legacy` | `false` | false | — | `keep using an older identity found on the Agent J host` |
| `--instance` | `null` | false | — | `instance N on this OS user (1–10; 1 = the original): one seat and one folder per instance — see agentj instances` |
| `--fresh` | `false` | false | — | `不用旧身份，开一个全新的（旧目录原样保留）/ ignore an older identity and start fresh (the old folder stays as it is)` |

### agentj account

```text
backup AI accounts; manage the primary in Models & API keys
```

```bash
agentj account --help
```

```text
usage: agentj account [-h] {list,add,use,rename,remove} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj account add

```text
登记一个新账号（官方登录，不覆盖现有账号；需要在终端里）/ add one (official sign-in, in a terminal)
```

```bash
agentj account add --help
```

```text
usage: agentj account add [-h] {claude,codex} name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `name` | `null` | true | — | `` |

### agentj account list

```text
列出账号（当前 / 额度）/ list accounts
```

```bash
agentj account list --help
```

```text
usage: agentj account list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj account remove

```text
删除账号和它存的凭据（不能删正在用的）/ remove it and its stored sign-in
```

```bash
agentj account remove --help
```

```text
usage: agentj account remove [-h] {claude,codex} ref
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `ref` | `null` | true | — | `` |

### agentj account rename

```text
rename
```

```bash
agentj account rename --help
```

```text
usage: agentj account rename [-h] {claude,codex} ref name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `ref` | `null` | true | — | `` |
| `name` | `null` | true | — | `` |

### agentj account use

```text
切到这个账号（主 Agent 下一条消息前重启，对话接着）/ switch to it
```

```bash
agentj account use --help
```

```text
usage: agentj account use [-h] {claude,codex} ref
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `ref` | `null` | true | — | `name or id` |

### agentj activity

```text
操作与审批记录（本机 activity.log，30 天）/ activity and approvals, newest last
```

```bash
agentj activity --help
```

```text
usage: agentj activity [-h] [--since SINCE] [--json] [--clear]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--since` | `null` | false | — | `2h / 3d / 2026-10-01 / 2026-10-01T08:00` |
| `--json` | `false` | false | — | `` |
| `--clear` | `false` | false | — | `delete all of it now` |

### agentj admin

```text
打开本机的 Agent 管理页（只在 127.0.0.1；配对、遥控器、改名）
```

```bash
agentj admin --help
```

```text
usage: agentj admin [-h] [--port PORT] [--events {text,jsonl}]
                    [--url-file PATH] [--no-stdin] [--open]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--port` | `0` | false | — | `端口（默认随机）。地址永远是 127.0.0.1，不能改` |
| `--events` | `"text"` | false | `text`, `jsonl` | `journal；后台运行请用 --url-file` |
| `--url-file` | `null` | false | — | `把链接（同样的 jsonl 行）写进这个新建的文件（0600，必须还不存在），stdout 不再出现链接` |
| `--no-stdin` | `false` | false | — | `不读终端输入（后台运行时用）` |
| `--open` | `false` | false | — | `用这台Agent J 主机的默认浏览器直接打开管理页（链接不打印、只用一次；命令立刻返回，页面 30 分钟不用自动关闭）/ open the admin page in the Agent J host's default browser (link never printed; returns at once)` |
| `--open-child` | `false` | false | — | `internal option (hidden from --help)` |

### agentj agent

```text
codex / opencode / kimi / qwen / dsh / off；reset = 开一段新对话（重启 serve 生效）；restart = 下一条消息前重启 Agent 进程、对话不变（换了 key 或代理后）；detect = 本机有哪些可用 / which agents are usable here；switch <claude\|codex\|opencode\|kimi\|qwen\|dsh> = 先无头探测、能用才切，失败自动切回 / probe first, switch only if it works, switch back on failure；route = 按本机实测推荐 AI 路线（用不了 Claude Code / Codex 时：中国大陆首推火山方舟 Coding Plan、先买 Lite，香港 / 海外推荐 Kimi，已有某一家就继续用）/ recommend an AI route from what works here (without Claude Code / Codex: Volcano Ark Coding Plan, Lite first, in mainland China; Kimi in Hong Kong / overseas; keep a plan you already have)
```

```bash
agentj agent --help
```

```text
usage: agentj agent [-h] [--probe] [--dry-run] [--wait WAIT] [--result]
                    [--scan] [--undo] [--force] [--quota] [--errors ERRORS]
                    [--timeout-minutes TIMEOUT_MINUTES] [--return-on-reset]
                    [--off] [--claude-backup SLOT] [--claude-to {codex}]
                    [--codex-backup SLOT] [--codex-to {claude}] [--json]
                    [--dir DIR] [--region {mainland-cn,global}]
                    [--base-url BASE_URL] [--model MODEL] [--preset {ark}]
                    [--plan {agent,coding,payg}] [--unfenced] [--allow-docker]
                    [--shared | --independent]
                    [{claude,codex,opencode,kimi,qwen,dsh,off,reset,restart,status,detect,switch,route,failover}]
                    [{claude,codex,opencode,kimi,qwen,dsh}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `claude`, `codex`, `opencode`, `kimi`, `qwen`, `dsh`, `off`, `reset`, `restart`, `status`, `detect`, `switch`, `route`, `failover` | `detect = 本机有哪些可用（不需要 init；只看是否安装、登录文件是否存在）/ which agents are usable here (no init needed; checks only what is installed and whether login files exist)` |
| `target` | `null` | false | `claude`, `codex`, `opencode`, `kimi`, `qwen`, `dsh` | `the harness to switch to; with detect --probe: probe only this one` |
| `--probe` | `false` | false | — | `detect: verify one tool-free model call using existing login (≤ 60 s each); no native output is returned` |
| `--dry-run` | `false` | false | — | `only check whether it can switch` |
| `--wait` | `0` | false | — | `wait for the final result (0–900 seconds)` |
| `--result` | `false` | false | — | `the last switch's outcome` |
| `--scan` | `false` | false | — | `probe all three in the service's environment` |
| `--undo` | `false` | false | — | `go back to the harness used before the last switch, with no pre-check (if it does not come up, back here)` |
| `--force` | `false` | false | — | `switch even if the current harness would fail the check on the way back (then --undo returns)` |
| `--worker` | `false` | false | — | `internal option (hidden from --help)` |
| `--job` | `null` | false | — | `internal option (hidden from --help)` |
| `--failover-job` | `false` | false | — | `internal option (hidden from --help)` |
| `--quota` | `false` | false | — | `failover: switch on exhausted subscription quota` |
| `--errors` | `null` | false | — | `failover: threshold of consecutive failed owner turns (2–20)` |
| `--timeout-minutes` | `null` | false | — | `failover: minutes without native activity (1–60)` |
| `--return-on-reset` | `false` | false | — | `failover: return after verified quota reset and idle` |
| `--off` | `false` | false | — | `failover: disable automatic switching` |
| `--claude-backup` | `null` | false | — | `failover: ID from agentj account list --json` |
| `--claude-to` | `null` | false | `codex` | `failover: fallback harness when the selected account is unavailable` |
| `--codex-backup` | `null` | false | — | `failover: ID from agentj account list --json` |
| `--codex-to` | `null` | false | `claude` | `failover: fallback harness when the selected account is unavailable` |
| `--json` | `false` | false | — | `machine-readable detect output` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认当前目录）` |
| `--region` | `null` | false | `mainland-cn`, `global` | `kimi: which Kimi site the membership was bought on (a kimi.com key works on both api.kimi.com and api.kimi.ai)` |
| `--base-url` | `null` | false | — | `dsh: an OpenAI-compatible server (Olares Router …), with --model` |
| `--model` | `null` | false | — | `模型（默认用你自己的设置）；OpenCode 写成 服务商/模型，例如 zhipuai/glm-5.3` |
| `--preset` | `null` | false | `ark` | `arkcli、缺 key 给密钥卡命令、写方舟服务商、实测一次才切 / ark = OpenCode on Volcano Ark: detect, key card if missing, write the provider, one real call before switching` |
| `--plan` | `null` | false | `agent`, `coding`, `payg` | `agent = the Agent Plan (default) · coding = the Coding Plan address (coding agents only) · payg = pay-as-you-go /api/v3` |
| `--unfenced` | `false` | false | — | `Turn main Agent isolation off, like agentj config set agent.isolation false. New hosts start with isolation off, and upgraded hosts keep their setting. On paired hosts, an Agent request requires the owner's passkey.` |
| `--allow-docker` | `false` | false | — | `隔离里也让 Agent 用 docker、podman（默认不开）。默认容器引擎的 socket 对 Agent 隐藏。从不开改成打开：主人在Agent J 主机终端运行直接生效；Agent 运行不会改动，改由主人在手机上确认` |
| `--shared` | `null` | false | — | `shared session (advanced): attach to your own open session` |
| `--independent` | `null` | false | — | `independent session (the default): started by Agent J` |

### agentj alias

```text
短命令 aj：status · install · remove（同名已存在就不装；旧版兼容见迁移说明）/ the short command `aj` (legacy compatibility: migration guide)
```

```bash
agentj alias --help
```

```text
usage: agentj alias [-h] [--json] [{status,install,remove}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `install`, `remove` | `` |
| `--json` | `false` | false | — | `` |

### agentj api

```text
Seat API: owner reads and signed management proposals / 席位 API 管理
```

```bash
agentj api --help
```

```text
usage: agentj api [-h]
                  {list,usage,workflows,spec,review,manifest,request,result} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj api list

```text

```

```bash
agentj api list --help
```

```text
usage: agentj api list [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj api manifest

```text

```

```bash
agentj api manifest --help
```

```text
usage: agentj api manifest [-h] endpoint
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `endpoint` | `null` | true | — | `` |

### agentj api request

```text

```

```bash
agentj api request --help
```

```text
usage: agentj api request [-h] --file FILE
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | true | — | `` |

### agentj api result

```text

```

```bash
agentj api result --help
```

```text
usage: agentj api result [-h] proposal
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `proposal` | `null` | true | — | `` |

### agentj api review

```text

```

```bash
agentj api review --help
```

```text
usage: agentj api review [-h] endpoint
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `endpoint` | `null` | true | — | `` |

### agentj api spec

```text

```

```bash
agentj api spec --help
```

```text
usage: agentj api spec [-h] endpoint
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `endpoint` | `null` | true | — | `` |

### agentj api usage

```text

```

```bash
agentj api usage --help
```

```text
usage: agentj api usage [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj api workflows

```text

```

```bash
agentj api workflows --help
```

```text
usage: agentj api workflows [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj approvals

```text
手机批准记录（approvals.log；不含命令内容，只有哈希）
```

```bash
agentj approvals --help
```

```text
usage: agentj approvals [-h] [--verify] [--json] [--last LAST]
                        [--interruptions | --card ID]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--verify` | `false` | false | — | `逐条核对设备签名` |
| `--json` | `false` | false | — | `` |
| `--last` | `0` | false | — | `只看最后 N 条` |
| `--interruptions` | `false` | false | — | `昨天和今天每个任务弹了几张卡、问了主人几次（只有数字，晨报用）/ cards and questions per task, counts only` |
| `--card` | `null` | false | — | `show local approval events for an exact card ID` |

### agentj ask

```text
在手机上弹 Agent J 选择卡片并等主人作答（任何 harness 都能用）/ show an Agent J question card on the phone and wait for the owner's answer (works under any harness)
```

```bash
agentj ask --help
```

```text
usage: agentj ask [-h] [-o LABEL] [--preview TEXT] [--header HEADER] [--multi]
                  [--no-other] [--json FILE|-] [--wait ID] [--wait-s WAIT_S]
                  [--compact]
                  [question]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `question` | `null` | false | — | `the question` |
| `-o / --option` | `null` | false | — | `选项（可重复；不给 = 开放题）/ an option (repeat; none = an open question)` |
| `--preview` | `null` | false | — | `a preview for the option in the same position` |
| `--header` | `null` | false | — | `a short header` |
| `--multi` | `false` | false | — | `multiple choice` |
| `--no-other` | `false` | false | — | `不加「其他（聊天框里写）」/ no Other choice` |
| `--json` | `null` | false | — | `AskUserQuestion-shaped questions (file or - for stdin), several questions` |
| `--wait` | `null` | false | — | `keep waiting on a card already shown` |
| `--wait-s` | `170` | false | — | `最多等几秒（≤ 170）/ seconds to wait` |
| `--compact` | `false` | false | — | `one-line JSON` |

### agentj asr

```text
local speech-to-text (PROTOCOL §10.9)
```

```bash
agentj asr --help
```

```text
usage: agentj asr [-h] {install,status,test,engine,remove} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `args` | `null` | false | — | `` |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj asr engine

```text
auto · sherpa · voxtype · off
```

```bash
agentj asr engine --help
```

```text
usage: agentj asr engine [-h] [--force] {auto,sherpa,voxtype,off}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `engine` | `null` | true | `auto`, `sherpa`, `voxtype`, `off` | `` |
| `--force` | `false` | false | — | `voxtype: switch even when its model looks English-only` |

### agentj asr install

```text
装 sherpa-onnx + SenseVoice（≈ 178 MB）/ install
```

```bash
agentj asr install --help
```

```text
usage: agentj asr install [-h] [--mirror {auto,github,hf-mirror,modelscope}]
                          [--yes]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--mirror` | `"auto"` | false | `auto`, `github`, `hf-mirror`, `modelscope` | `` |
| `--yes` | `false` | false | — | `` |

### agentj asr remove

```text
remove the model and sherpa-onnx
```

```bash
agentj asr remove --help
```

```text
usage: agentj asr remove [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj asr status

```text
status
```

```bash
agentj asr status --help
```

```text
usage: agentj asr status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj asr test

```text
转写一个 WAV（默认用模型自带的 zh.wav）/ transcribe a WAV
```

```bash
agentj asr test --help
```

```text
usage: agentj asr test [-h] [wav]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `wav` | `null` | false | — | `` |

### agentj assist

```text
Agent J 官方远程协助：status 查看 · log 留档 · revoke 收回（授权只能在手机上用 Face ID）/ official remote assist: status · log · revoke (granting is Face ID on the phone only)
```

```bash
agentj assist --help
```

```text
usage: agentj assist [-h] [--file FILE] [--lines LINES] [--summary SUMMARY]
                     [--diagnosis DIAGNOSIS] [--verification VERIFICATION]
                     [--json]
                     {status,log,revoke,invite,import,list,open,input,close}
                     [session]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `log`, `revoke`, `invite`, `import`, `list`, `open`, `input`, `close` | `` |
| `session` | `null` | false | — | `official session grant id / 官方会话授权编号` |
| `--file` | `"-"` | false | — | `public invitation JSON file, or stdin (-)` |
| `--lines` | `50` | false | — | `log：最后几行（1–2000）/ the last N lines` |
| `--summary` | `null` | false | — | `official repair conclusion, customer-visible and redacted` |
| `--diagnosis` | `null` | false | — | `official diagnosis, distinct from host audit facts` |
| `--verification` | `null` | false | — | `official verification statement; never implies host-verified success` |
| `--json` | `false` | false | — | `` |

### agentj automation

```text
分步自动化：status · resume（从失败的步骤继续）· grant · grants · revoke（自动化外发授权）/ multi-step automations: status, resume a failed run; grant, grants, revoke automation send grants
```

```bash
agentj automation --help
```

```text
usage: agentj automation [-h] {resume,status,grant,grants,revoke} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj automation grant

```text
授权一个自动化对外发信（一次指纹卡，仅主人回合）/ let one automation mail listed recipients (one fingerprint card, owner turn only)
```

```bash
agentj automation grant --help
```

```text
usage: agentj automation grant [-h] (--hook HOOK | --task TASK) [--to TO]
                               [--domain DOMAIN] [--expires EXPIRES]
                               [--max MAX] [--files] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--hook` | `null` | false | — | `webhook name or id` |
| `--task` | `null` | false | — | `scheduled task id` |
| `--to` | `[]` | false | — | `允许的收件人地址（可重复）/ allowed recipient address (repeatable)` |
| `--domain` | `[]` | false | — | `允许的域名，含子域名（可重复；内置清单上的公共邮箱域名和公共后缀（如 gmail.com、co.uk）只能写精确地址；清单并不完整——请核对卡片上的域名）/ allowed domain incl. subdomains (repeatable; public mailbox domains and public suffixes on the built-in list (e.g. gmail.com, co.uk) only as exact addresses; the list is not complete — check the domain on the card)` |
| `--expires` | `null` | false | — | `有效期，如 30d / 12h（默认直到撤销）/ lifetime, e.g. 30d or 12h (default: until revoked)` |
| `--max` | `null` | false | — | `maximum number of sends` |
| `--files` | `false` | false | — | `也允许带附件（另一项动作，默认不允许）/ also allow attachments (a separate action, off by default)` |
| `--json` | `false` | false | — | `` |

### agentj automation grants

```text
list automation send grants
```

```bash
agentj automation grants --help
```

```text
usage: agentj automation grants [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj automation resume

```text
continue from the failed step
```

```bash
agentj automation resume --help
```

```text
usage: agentj automation resume [-h] [--yes] [--json] run
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `run` | `null` | true | — | `run id (or prefix) or automation id` |
| `--yes` | `false` | false | — | `确认重跑不可重复的步骤（仅主人终端）/ confirm re-running steps not safe to repeat` |
| `--json` | `false` | false | — | `` |

### agentj automation revoke

```text
revoke an automation send grant
```

```bash
agentj automation revoke --help
```

```text
usage: agentj automation revoke [-h] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj automation status

```text
each step of a run
```

```bash
agentj automation status --help
```

```text
usage: agentj automation status [-h] [--json] run
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `run` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj bots

```text
Manage customer-service bots through signed owner authorization / 经主人签名管理客服 bot
```

```bash
agentj bots --help
```

```text
usage: agentj bots [-h]
                   {list,schema,detail,history,statistics,handoffs,request,attach-telegram,result,avatar,tool} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots attach-telegram

```text
Let your own Agent J Telegram bot receive guests with this bot / 让主人 Telegram 机器人也接待客人
```

```bash
agentj bots attach-telegram --help
```

```text
usage: agentj bots attach-telegram [-h] [--off] bot
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |
| `--off` | `false` | false | — | `strangers get only their ID again / 关闭` |

### agentj bots avatar

```text
Telegram bot photo: status, set (the official Agent J logo) or reset (remove the current photo)
```

```bash
agentj bots avatar --help
```

```text
usage: agentj bots avatar [-h] {status,set,reset} bot
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `set`, `reset` | `` |
| `bot` | `null` | true | — | `owner = your own bot, or a customer-service bot id` |

### agentj bots detail

```text

```

```bash
agentj bots detail --help
```

```text
usage: agentj bots detail [-h] bot
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |

### agentj bots handoffs

```text

```

```bash
agentj bots handoffs --help
```

```text
usage: agentj bots handoffs [-h] bot
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |

### agentj bots history

```text

```

```bash
agentj bots history --help
```

```text
usage: agentj bots history [-h] [--visitor VISITOR] bot
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |
| `--visitor` | `null` | false | — | `` |

### agentj bots list

```text

```

```bash
agentj bots list --help
```

```text
usage: agentj bots list [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots request

```text

```

```bash
agentj bots request --help
```

```text
usage: agentj bots request [-h] --file FILE
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | true | — | `` |

### agentj bots result

```text

```

```bash
agentj bots result --help
```

```text
usage: agentj bots result [-h] proposal
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `proposal` | `null` | true | — | `` |

### agentj bots schema

```text
Bot 配置参考，不含凭据
```

```bash
agentj bots schema --help
```

```text
usage: agentj bots schema [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots statistics

```text

```

```bash
agentj bots statistics --help
```

```text
usage: agentj bots statistics [-h] bot
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |

### agentj bots tool

```text

```

```bash
agentj bots tool --help
```

```text
usage: agentj bots tool [-h] {test} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots tool test

```text

```

```bash
agentj bots tool test --help
```

```text
usage: agentj bots tool test [-h] --args ARGS bot tool
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |
| `tool` | `null` | true | — | `` |
| `--args` | `null` | true | — | `` |

### agentj browser

```text
Agent J's own browser
```

```bash
agentj browser --help
```

```text
usage: agentj browser [-h] [--json]
                      {setup,status,enable,disable,endpoint,sandbox-fix,run,adopt,connect,open,wait,check,login,telegram-qr,sites} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser adopt

```text
登记 Linux 本机 CDP 浏览器（只限 127.0.0.1，主人在手机确认）/ register a Linux loopback CDP browser
```

```bash
agentj browser adopt --help
```

```text
usage: agentj browser adopt [-h] [--endpoint ENDPOINT] [--dry-run]
                            [--site SITE] [--forget] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--endpoint` | `null` | false | — | `http://127.0.0.1:<port>` |
| `--dry-run` | `false` | false | — | `probe only, register nothing` |
| `--site` | `null` | false | — | `with --dry-run: read-only sign-in check of a template site (repeatable)` |
| `--forget` | `false` | false | — | `不再用登记的浏览器（它继续运行）/ stop using it (it keeps running)` |
| `--json` | `false` | false | — | `` |

### agentj browser check

```text
read-only sign-in check
```

```bash
agentj browser check --help
```

```text
usage: agentj browser check [-h] [--site SITE] [--if-stale] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--site` | `null` | false | — | `repeatable; default all` |
| `--if-stale` | `false` | false | — | `only sites not confirmed in the last 15 minutes` |
| `--json` | `false` | false | — | `` |

### agentj browser connect

```text
request the Agent J profile in Ego Lite
```

```bash
agentj browser connect --help
```

```text
usage: agentj browser connect [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser disable

```text
turn off, keep sign-ins
```

```bash
agentj browser disable --help
```

```text
usage: agentj browser disable [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser enable

```text
turn on
```

```bash
agentj browser enable --help
```

```text
usage: agentj browser enable [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser endpoint

```text
local CDP endpoint on Linux
```

```bash
agentj browser endpoint --help
```

```text
usage: agentj browser endpoint [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser login

```text
sign-in card on the phone
```

```bash
agentj browser login --help
```

```text
usage: agentj browser login [-h] [--qr-stdin] [--wait] [--json] site
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `site` | `null` | true | — | `` |
| `--qr-stdin` | `false` | false | — | `read a Douyin CLI scan challenge as JSON (64 KiB max)` |
| `--wait` | `false` | false | — | `wait up to 150 s for the result` |
| `--json` | `false` | false | — | `` |

### agentj browser open

```text
在本机浏览器打开网页（主人在Agent J 主机前登录用）/ open a page on the Agent J host
```

```bash
agentj browser open --help
```

```text
usage: agentj browser open [-h] [--json] url
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `url` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj browser run

```text
（服务内部用）常驻浏览器 / (service) keep the browser running
```

```bash
agentj browser run --help
```

```text
usage: agentj browser run [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser sandbox-fix

```text
guidance for using an OS-installed browser
```

```bash
agentj browser sandbox-fix --help
```

```text
usage: agentj browser sandbox-fix [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser setup

```text
set up this computer's dedicated browser
```

```bash
agentj browser setup --help
```

```text
usage: agentj browser setup [-h] [--json] [--own]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--own` | `false` | false | — | `set up a dedicated Linux browser` |

### agentj browser sites

```text
add <site> / remove <site>
```

```bash
agentj browser sites --help
```

```text
usage: agentj browser sites [-h] {list,add,remove} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj browser sites add

```text

```

```bash
agentj browser sites add --help
```

```text
usage: agentj browser sites add [-h] [--origin ORIGIN] [--url URL]
                                [--title TITLE] [--json]
                                site
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `site` | `null` | true | — | `google · gmail · youtube-studio · bilibili · douyin-creator · mp-weixin · channels-weixin · custom` |
| `--origin` | `null` | false | — | `custom: https://example.com` |
| `--url` | `null` | false | — | `custom: a page on the origin that needs sign-in` |
| `--title` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj browser sites list

```text

```

```bash
agentj browser sites list --help
```

```text
usage: agentj browser sites list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser sites remove

```text

```

```bash
agentj browser sites remove --help
```

```text
usage: agentj browser sites remove [-h] [--json] site
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `site` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj browser status

```text
browser and site sign-in status
```

```bash
agentj browser status --help
```

```text
usage: agentj browser status [-h] [--json] [--registry]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--registry` | `false` | false | — | `also print the P86 capability entries` |

### agentj browser telegram-qr

```text
compatibility: Telegram sends text reminders only
```

```bash
agentj browser telegram-qr --help
```

```text
usage: agentj browser telegram-qr [-h] [--json] [{status,off}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `value` | `"status"` | false | `status`, `off` | `` |
| `--json` | `false` | false | — | `` |

### agentj browser wait

```text
wait for a done condition
```

```bash
agentj browser wait --help
```

```text
usage: agentj browser wait [-h] [--until-text UNTIL_TEXT]
                           [--until-url UNTIL_URL]
                           [--until-selector UNTIL_SELECTOR]
                           [--timeout TIMEOUT] [--max-steps MAX_STEPS]
                           [--confirm] [--tab TAB] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--until-text` | `null` | false | — | `` |
| `--until-url` | `null` | false | — | `` |
| `--until-selector` | `null` | false | — | `` |
| `--timeout` | `60` | false | — | `` |
| `--max-steps` | `null` | false | — | `` |
| `--confirm` | `false` | false | — | `` |
| `--tab` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj budget

```text
the owner's budget
```

```bash
agentj budget --help
```

```text
usage: agentj budget [-h] {show,set} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj budget set

```text
lower or clear the budget
```

```bash
agentj budget set --help
```

```text
usage: agentj budget set [-h] [--day DAY] [--month MONTH] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--day` | `null` | false | — | `day limit, or clear` |
| `--month` | `null` | false | — | `month limit, or clear` |
| `--json` | `false` | false | — | `` |

### agentj budget show

```text
the budget in force
```

```bash
agentj budget show --help
```

```text
usage: agentj budget show [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj busy

```text
who is working in the background (the robots on the phone)
```

```bash
agentj busy --help
```

```text
usage: agentj busy [-h]
                   {list,start,run,register,step,delegate,capacity,show,stop} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj busy capacity

```text
how many more background jobs the Agent J host can take now
```

```bash
agentj busy capacity --help
```

```text
usage: agentj busy capacity [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj busy delegate

```text
tool-free registered CEO diagnosis
```

```bash
agentj busy delegate --help
```

```text
usage: agentj busy delegate [-h] [--workflow WORKFLOW] [--data DATA] [--id ID]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | false | — | `registered workflow folder` |
| `--data` | `null` | false | — | `外部数据和本地证据（不是授权）/ untrusted data and evidence` |
| `--id` | `null` | false | — | `inspect status and local report` |

### agentj busy list

```text
who is working now
```

```bash
agentj busy list --help
```

```text
usage: agentj busy list [-h] [--json] [--no-units]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--no-units` | `false` | false | — | `skip systemd units` |

### agentj busy register

```text
register an owner-turn dispatch
```

```bash
agentj busy register --help
```

```text
usage: agentj busy register [-h] [--who WHO] [--label LABEL]
                            [--kind {ceo,temp}] [--report REPORT]
                            [--harness HARNESS] [--model MODEL]
                            [--workflow WORKFLOW] [--role ROLE]
                            [--parent PARENT] [--sealed-task SEALED_TASK]
                            [--sealed-review SEALED_REVIEW]
                            [--review-fd REVIEW_FD] [--after-unit AFTER_UNIT]
                            [--ok-exit 0,1] --token-file TOKEN_FILE
                            --unit UNIT [--inspection] [--repair]
                            ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--who` | `""` | false | — | `谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)` |
| `--label` | `""` | false | — | `在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)` |
| `--kind` | `"ceo"` | false | `ceo`, `temp` | `` |
| `--report` | `null` | false | — | `the REPORT file whose first line the phone shows when this row is tapped` |
| `--harness` | `null` | false | — | `self-reported display metadata (not detection): harness` |
| `--model` | `null` | false | — | `self-reported display metadata (not detection): model` |
| `--workflow` | `null` | false | — | `self-reported display metadata (not detection): workflow` |
| `--role` | `null` | false | — | `self-reported display metadata (not detection): role` |
| `--parent` | `null` | false | — | `self-reported display metadata (not detection): parent` |
| `--sealed-task` | `null` | false | — | `SHA256 of the task bytes on the private review socket` |
| `--sealed-review` | `null` | false | — | `SHA256 of the review snapshot on the same inherited socket` |
| `--review-fd` | `null` | false | — | `Linux: inherited private review socket for a pre-launch snapshot` |
| `--after-unit` | `null` | false | — | `先等此服务结束（最多 32 项）/ wait for this user service (repeat up to 32 times)` |
| `--ok-exit` | `null` | false | — | `exit codes declared expected at dispatch (e.g. diff's 1): the notice says so instead of a failure` |
| `--token-file` | `null` | true | — | `new private ticket file in a 0700 directory` |
| `--unit` | `null` | true | — | `destination user systemd service` |
| `--inspection` | `false` | false | — | `permit one construction and one inspection repair registration` |
| `--repair` | `false` | false | — | `require a live registered inspector ancestor` |
| `command` | `null` | false | — | `` |

### agentj busy run

```text
add, run a command, remove
```

```bash
agentj busy run --help
```

```text
usage: agentj busy run [-h] [--who WHO] [--label LABEL] [--kind {ceo,temp}]
                       [--report REPORT] [--harness HARNESS] [--model MODEL]
                       [--workflow WORKFLOW] [--role ROLE] [--parent PARENT]
                       [--sealed-task SEALED_TASK]
                       [--sealed-review SEALED_REVIEW] [--review-fd REVIEW_FD]
                       [--after-unit AFTER_UNIT] [--ok-exit 0,1]
                       [--dispatch-token-file DISPATCH_TOKEN_FILE]
                       [--todo TODO] [--watch WATCH] [--watch-git] [--redo ID]
                       [--detach]
                       ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--who` | `""` | false | — | `谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)` |
| `--label` | `""` | false | — | `在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)` |
| `--kind` | `"ceo"` | false | `ceo`, `temp` | `` |
| `--report` | `null` | false | — | `the REPORT file whose first line the phone shows when this row is tapped` |
| `--harness` | `null` | false | — | `self-reported display metadata (not detection): harness` |
| `--model` | `null` | false | — | `self-reported display metadata (not detection): model` |
| `--workflow` | `null` | false | — | `self-reported display metadata (not detection): workflow` |
| `--role` | `null` | false | — | `self-reported display metadata (not detection): role` |
| `--parent` | `null` | false | — | `self-reported display metadata (not detection): parent` |
| `--sealed-task` | `null` | false | — | `SHA256 of the task bytes on the private review socket` |
| `--sealed-review` | `null` | false | — | `SHA256 of the review snapshot on the same inherited socket` |
| `--review-fd` | `null` | false | — | `Linux: inherited private review socket for a pre-launch snapshot` |
| `--after-unit` | `null` | false | — | `先等此服务结束（最多 32 项）/ wait for this user service (repeat up to 32 times)` |
| `--ok-exit` | `null` | false | — | `exit codes declared expected at dispatch (e.g. diff's 1): the notice says so instead of a failure` |
| `--dispatch-token-file` | `null` | false | — | `consume the registered private dispatch ticket` |
| `--todo` | `null` | false | — | `linked To-do id (tN); completion requires separate acceptance and an explicit todo done` |
| `--watch` | `[]` | false | — | `explicit bounded directory metadata progress` |
| `--watch-git` | `false` | false | — | `watch working directory .git metadata only` |
| `--redo` | `null` | false | — | `do this job again on the same progress card` |
| `--detach` | `false` | false | — | `managed one-shot background run` |
| `--launch-token` | `null` | false | — | `internal option (hidden from --help)` |
| `--managed` | `false` | false | — | `internal option (hidden from --help)` |
| `command` | `null` | false | — | `` |

### agentj busy show

```text
一条的详情：最近一步、报告首行（只读）/ one item's detail: latest step, report's first line
```

```bash
agentj busy show --help
```

```text
usage: agentj busy show [-h] [--json] [--no-units] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `the id from 'busy list --json'` |
| `--json` | `false` | false | — | `` |
| `--no-units` | `false` | false | — | `` |

### agentj busy start

```text
add an item
```

```bash
agentj busy start --help
```

```text
usage: agentj busy start [-h] [--who WHO] [--label LABEL] [--kind {ceo,temp}]
                         [--report REPORT] [--harness HARNESS] [--model MODEL]
                         [--workflow WORKFLOW] [--role ROLE] [--parent PARENT]
                         [--key KEY] [--pid PID]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--who` | `""` | false | — | `谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)` |
| `--label` | `""` | false | — | `在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)` |
| `--kind` | `"ceo"` | false | `ceo`, `temp` | `` |
| `--report` | `null` | false | — | `the REPORT file whose first line the phone shows when this row is tapped` |
| `--harness` | `null` | false | — | `self-reported display metadata (not detection): harness` |
| `--model` | `null` | false | — | `self-reported display metadata (not detection): model` |
| `--workflow` | `null` | false | — | `self-reported display metadata (not detection): workflow` |
| `--role` | `null` | false | — | `self-reported display metadata (not detection): role` |
| `--parent` | `null` | false | — | `self-reported display metadata (not detection): parent` |
| `--key` | `""` | false | — | `the name to stop it with` |
| `--pid` | `null` | false | — | `removed when this pid ends` |

### agentj busy step

```text
a job reports its own steps
```

```bash
agentj busy step --help
```

```text
usage: agentj busy step [-h] ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `words` | `null` | false | — | `` |

### agentj busy stop

```text
remove an item
```

```bash
agentj busy stop --help
```

```text
usage: agentj busy stop [-h] key
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | true | — | `` |

### agentj button

```text
buttons a reply can carry, print only
```

```bash
agentj button --help
```

```text
usage: agentj button [-h] [--json] {list,show} [ref ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `show` | `list them, or print the line to paste into a reply` |
| `ref` | `null` | false | — | `id[=value], one or more` |
| `--json` | `false` | false | — | `` |

### agentj capability

```text
long tasks: capability inventory, opening card, dispatch
```

```bash
agentj capability --help
```

```text
usage: agentj capability [-h]
                         {event-propose,event-ingest,event-status,event-detail,event-history,compact,list,sync,check,show,prepare,result,dispatch,digest,report-check,pause,resume,verify} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj capability check

```text
re-check entries
```

```bash
agentj capability check --help
```

```text
usage: agentj capability check [-h] [--id ID] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--id` | `null` | false | — | `能力 id（可多次）` |
| `--json` | `false` | false | — | `` |

### agentj capability compact

```text
queue compaction after writing the handoff; status shows the last one
```

```bash
agentj capability compact --help
```

```text
usage: agentj capability compact [-h] [--json] [{status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | false | `status` | `last queue, run, cancel or refusal with context before and after` |
| `--json` | `false` | false | — | `` |

### agentj capability digest

```text
brief digests
```

```bash
agentj capability digest --help
```

```text
usage: agentj capability digest [-h] [--workflow WORKFLOW] [--dir DIR]
                                [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | false | — | `工作流文件夹名（相对 --dir）` |
| `--dir` | `null` | false | — | `工作根目录或工作流目录（默认当前目录）` |
| `--json` | `false` | false | — | `` |

### agentj capability dispatch

```text
hand the brief to its CEO
```

```bash
agentj capability dispatch --help
```

```text
usage: agentj capability dispatch [-h] --workflow WORKFLOW [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability event-detail

```text
external events: record-only until paired-owner approval
```

```bash
agentj capability event-detail --help
```

```text
usage: agentj capability event-detail [-h] [--json] --key KEY
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--key` | `null` | true | — | `` |

### agentj capability event-history

```text
external events: record-only until paired-owner approval
```

```bash
agentj capability event-history --help
```

```text
usage: agentj capability event-history [-h] [--json] [--after AFTER]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--after` | `""` | false | — | `` |

### agentj capability event-ingest

```text
external events: record-only until paired-owner approval
```

```bash
agentj capability event-ingest --help
```

```text
usage: agentj capability event-ingest [-h] [--json] --data DATA
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--data` | `null` | true | — | `fixed-schema JSON, never permissions` |

### agentj capability event-propose

```text
external events: record-only until paired-owner approval
```

```bash
agentj capability event-propose --help
```

```text
usage: agentj capability event-propose [-h] [--json] --data DATA
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--data` | `null` | true | — | `fixed-schema JSON, never permissions` |

### agentj capability event-status

```text
external events: record-only until paired-owner approval
```

```bash
agentj capability event-status --help
```

```text
usage: agentj capability event-status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj capability list

```text
能力清单（不重新检查）/ the inventory
```

```bash
agentj capability list --help
```

```text
usage: agentj capability list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj capability pause

```text
resume
```

```bash
agentj capability pause --help
```

```text
usage: agentj capability pause [-h] [--reason REASON] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--reason` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability prepare

```text
one opening card on the phone
```

```bash
agentj capability prepare --help
```

```text
usage: agentj capability prepare [-h] --workflow WORKFLOW [--asks ASKS]
                                 [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | true | — | `` |
| `--asks` | `null` | false | — | `主人需要做的选择（JSON 文件，≤5 项）/ the owner's choices, a JSON file` |
| `--json` | `false` | false | — | `` |

### agentj capability report-check

```text
check reports/report.json
```

```bash
agentj capability report-check --help
```

```text
usage: agentj capability report-check [-h] [--rerun] [--workflow WORKFLOW]
                                      [--dir DIR]
                                      [--verdict {ok,attention,fail}] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--rerun` | `false` | false | — | `Host-bound read-only research acceptance checks` |
| `--workflow` | `null` | false | — | `工作流文件夹名（相对 --dir）` |
| `--dir` | `null` | false | — | `工作根目录或工作流目录（默认当前目录）` |
| `--verdict` | `null` | false | `ok`, `attention`, `fail` | `` |
| `--json` | `false` | false | — | `` |

### agentj capability result

```text
the card's outcome
```

```bash
agentj capability result --help
```

```text
usage: agentj capability result [-h] [--wait] [--json] card
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `card` | `null` | true | — | `` |
| `--wait` | `false` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability resume

```text
resume
```

```bash
agentj capability resume --help
```

```text
usage: agentj capability resume [-h] [--reason REASON] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--reason` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability show

```text
show it on the phone
```

```bash
agentj capability show --help
```

```text
usage: agentj capability show [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj capability sync

```text
discover and re-check
```

```bash
agentj capability sync --help
```

```text
usage: agentj capability sync [-h] [--force] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--force` | `false` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability verify

```text
Optional second-family review (disabled by default)
```

```bash
agentj capability verify --help
```

```text
usage: agentj capability verify [-h] --workflow WORKFLOW
                                [--reviewer {auto,claude,codex,opencode}]
                                [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | true | — | `` |
| `--reviewer` | `null` | false | `auto`, `claude`, `codex`, `opencode` | `` |
| `--json` | `false` | false | — | `` |

### agentj card

```text
the phone's own cards
```

```bash
agentj card --help
```

```text
usage: agentj card [-h]
                   {list,validate,apply,on,off,remove,export,open,note,todo,cal,automation,files,obsidian,pack,rollback,schema,annotate,data,words} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj card annotate

```text
inspect a lesson or save local commentary
```

```bash
agentj card annotate --help
```

```text
usage: agentj card annotate [-h] [--file FILE] id lesson
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `learning card ID` |
| `lesson` | `null` | true | — | `lesson ID` |
| `--file` | `null` | false | — | `commentary JSON file` |

### agentj card apply

```text
check, then put it on the phone (the old version sleeps)
```

```bash
agentj card apply --help
```

```text
usage: agentj card apply [-h] [--json] folder
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `folder` | `null` | true | — | `卡片文件夹（card.json 所在）/ the card folder (where card.json is)` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card automation

```text
Read-only automation catalogue with stable names
```

```bash
agentj card automation --help
```

```text
usage: agentj card automation [-h] [--json] {list}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `list` | `` |
| `--json` | `false` | false | — | `` |

### agentj card cal

```text
Local calendar / 本地日历
```

```bash
agentj card cal --help
```

```text
usage: agentj card cal [-h] [--entry ENTRY] [--revision REVISION]
                       [--title TITLE] [--start START] [--end END]
                       [--note NOTE] [--source SOURCE] [--name NAME]
                       [--key KEY] [--to NAME] [--all-day] [--timed]
                       [--reminder REMINDER] [--clear-reminder]
                       [--keep {local,remote}] [--kind {google,caldav}]
                       [--calendar CALENDAR] [--server SERVER]
                       [--user-key NAME] [--pass-key NAME] [--push-new]
                       [--auto] [--json]
                       {add,edit,delete,list,due,subscribe,unsubscribe,sync,undo,resolve,queue,connect,disconnect}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `add`, `edit`, `delete`, `list`, `due`, `subscribe`, `unsubscribe`, `sync`, `undo`, `resolve`, `queue`, `connect`, `disconnect` | `` |
| `--entry` | `null` | false | — | `` |
| `--revision` | `null` | false | — | `` |
| `--title` | `null` | false | — | `` |
| `--start` | `null` | false | — | `` |
| `--end` | `null` | false | — | `` |
| `--note` | `null` | false | — | `` |
| `--source` | `null` | false | — | `` |
| `--name` | `null` | false | — | `` |
| `--key` | `null` | false | — | `` |
| `--to` | `null` | false | — | `add: also put it on this two-way calendar` |
| `--all-day` | `null` | false | — | `` |
| `--timed` | `null` | false | — | `` |
| `--reminder` | `null` | false | — | `` |
| `--clear-reminder` | `false` | false | — | `` |
| `--keep` | `null` | false | `local`, `remote` | `resolve: local keeps mine, remote keeps theirs` |
| `--kind` | `null` | false | `google`, `caldav` | `connect: the two-way calendar kind` |
| `--calendar` | `null` | false | — | `connect: which calendar (Google id, default primary; CalDAV display name)` |
| `--server` | `null` | false | — | `connect --kind caldav: the https server URL` |
| `--user-key` | `null` | false | — | `connect --kind caldav: key card name holding the user` |
| `--pass-key` | `null` | false | — | `connect --kind caldav: key card name holding the app-specific password` |
| `--push-new` | `false` | false | — | `connect: new events go there too` |
| `--auto` | `false` | false | — | `connect: sync every 15 minutes` |
| `--json` | `false` | false | — | `` |

### agentj card data

```text
经主机读写自建卡片的数据文件（隔离里也能用）/ read or replace your card's data file through the host
```

```bash
agentj card data --help
```

```text
usage: agentj card data [-h] [--file PATH] [--revision SHA256] [--json]
                        {get,set} id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `get`, `set` | `get prints it · set checks, then replaces it atomically` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id` |
| `--file` | `null` | false | — | `set: the new content, - for stdin` |
| `--revision` | `null` | false | — | `set: the revision get printed` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card export

```text
copy an official card or learning card
```

```bash
agentj card export --help
```

```text
usage: agentj card export [-h] [--json] which dest
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `which` | `null` | true | — | `learning card ID or official card: notes · todo · automation · calendar · official-palette · files · obsidian · tang-song-learning · english-word-learning · official-fitness` |
| `dest` | `null` | true | — | `a new, empty folder` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card files

```text
文件管理卡能浏览的文件夹（工作目录 + 主人加的）/ the folders the Files card may browse
```

```bash
agentj card files --help
```

```text
usage: agentj card files [-h] [--json] {list,add,remove} [folder]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `list`, `add`, `remove` | `list · add · remove` |
| `folder` | `null` | false | — | `a folder (add / remove)` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card list

```text
every card and its switch
```

```bash
agentj card list --help
```

```text
usage: agentj card list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card note

```text
Manage notebook entries atomically
```

```bash
agentj card note --help
```

```text
usage: agentj card note [-h] [--id ID] [--entry ENTRY] [--revision REVISION]
                        [--text TEXT] [--title TITLE] [--date DATE] [--json]
                        {list,add,edit,delete}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `list`, `add`, `edit`, `delete` | `` |
| `--id` | `"notes"` | false | — | `` |
| `--entry` | `null` | false | — | `` |
| `--revision` | `null` | false | — | `` |
| `--text` | `null` | false | — | `content only` |
| `--title` | `null` | false | — | `optional title` |
| `--date` | `null` | false | — | `defaults to today` |
| `--json` | `false` | false | — | `` |

### agentj card obsidian

```text
the Obsidian card: find / set the vault, pick notes
```

```bash
agentj card obsidian --help
```

```text
usage: agentj card obsidian [-h] [--json]
                            {find,list,vault,pick,unpick} [args ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `find`, `list`, `vault`, `pick`, `unpick` | `find 列出 Obsidian 知道的 vault · list 当前设置 · vault 设 vault · pick 加笔记 · unpick 去掉` |
| `args` | `null` | false | — | `unpick：vault 里的 .md 路径 / a folder, or note paths` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card off

```text
switch a card off
```

```bash
agentj card off --help
```

```text
usage: agentj card off [-h] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id (agentj card list)` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card on

```text
switch a card on
```

```bash
agentj card on --help
```

```text
usage: agentj card on [-h] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id (agentj card list)` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card open

```text
make the phone open a card (or a place in it); navigation only
```

```bash
agentj card open --help
```

```text
usage: agentj card open [-h] [--at ANCHOR] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `a card id, or a system page: chat · workflows · skills · memory · agentj · friends · bots · cards` |
| `--at` | `null` | false | — | `actions / links）/ a place in the card` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card pack

```text
把自己的卡打成广场包文件夹（只带样例，先过上线检查）/ make a plaza package folder from your card (sample only, checked)
```

```bash
agentj card pack --help
```

```text
usage: agentj card pack [-h] [--json] id dest
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `a card id` |
| `dest` | `null` | true | — | `a new, empty folder` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card remove

```text
take your card off (its data stays)
```

```bash
agentj card remove --help
```

```text
usage: agentj card remove [-h] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id (agentj card list)` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card rollback

```text
换回这张卡休眠中的上一版（关着，看过摘要再开）/ bring the previous version back (switched off)
```

```bash
agentj card rollback --help
```

```text
usage: agentj card rollback [-h] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `a card id` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card schema

```text
print the schema
```

```bash
agentj card schema --help
```

```text
usage: agentj card schema [-h] [--path] [--learning]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--path` | `false` | false | — | `only its path` |
| `--learning` | `false` | false | — | `print the learning curriculum schema` |

### agentj card todo

```text
the To-do card: add, change, close, list what is due
```

```bash
agentj card todo --help
```

```text
usage: agentj card todo [-h] [--page PAGE] [--entry ID] [--text TEXT]
                        [--owner {agent,owner}] [--heartbeat BEAT]
                        [--start WHEN] [--end WHEN]
                        [--status {pending,active,done,cancelled}]
                        [--by {agent,owner}] [--source SOURCE] [--note NOTE]
                        [--json]
                        {add,edit,done,cancel,reopen,start,toggle,list,due,archive}
                        [TITLE ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `add`, `edit`, `done`, `cancel`, `reopen`, `start`, `toggle`, `list`, `due`, `archive` | `add 新加 · edit 改字段 · done 完成 · cancel 取消 · reopen 撤回 · start 开始做 · toggle 完成/撤回 · list 全部 · due 现在该处理的` |
| `words` | `null` | false | — | `add: = --text` |
| `--page` | `0` | false | — | `archive page, starting at 0` |
| `--entry` | `null` | false | — | `哪一条（t3）/ which item (t3)` |
| `--text` | `null` | false | — | `the title, one line` |
| `--owner` | `null` | false | `agent`, `owner` | `who is responsible` |
| `--heartbeat` | `null` | false | — | `pickup receipt for heartbeat start` |
| `--start` | `null` | false | — | `a time, after:<id> or a condition` |
| `--end` | `null` | false | — | `deadline: the same three kinds` |
| `--status` | `null` | false | `pending`, `active`, `done`, `cancelled` | `status` |
| `--by` | `null` | false | `agent`, `owner` | `谁记的（add 默认 agent）/ who wrote it down (add: agent)` |
| `--source` | `null` | false | — | `which conversation it came from` |
| `--note` | `null` | false | — | `a note` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card validate

```text
check a card folder
```

```bash
agentj card validate --help
```

```text
usage: agentj card validate [-h] [--json] folder
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `folder` | `null` | true | — | `卡片文件夹（card.json 所在）/ the card folder (where card.json is)` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj card words

```text
英语单词卡：查看某水平的词库或分批写入新词（隔离里也能用）/ English Words: inspect a level or add a batch of words
```

```bash
agentj card words --help
```

```text
usage: agentj card words [-h]
                         --level {default,junior,senior,cet4,cet6,kaoyan,toefl,ielts,gre}
                         [--file PATH]
                         {english-word-learning}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | `english-word-learning` | `the English Words card` |
| `--level` | `null` | true | `default`, `junior`, `senior`, `cet4`, `cet6`, `kaoyan`, `toefl`, `ielts`, `gre` | `level` |
| `--file` | `null` | false | — | `a JSON batch of 1–25 words, - for stdin` |

### agentj cf

```text
Runs Cloudflare's official CLI with the phone-card token, telemetry off, from `/`; refuses login, saved profiles, self-update and project-folder commands (deploy with wrangler).
```

```bash
agentj cf --help
```

```text
usage: agentj cf [args ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `args` | `null` | false | — | `cf 的参数，原样交给 cf（含 --help）/ cf's own arguments, passed through as they are` |
| `args` | `null` | false | — | `cf 的参数，原样交给 cf（含 --help）/ cf's own arguments, passed through as they are` |

### agentj channel

```text

```

```bash
agentj channel --help
```

```text
usage: agentj channel [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV]
                      [--tts TTS] [--gender GENDER] [--lang LANG]
                      [--text TEXT] [--say SAY] [--label LABEL] [--run RUN]
                      [--json] [--owner-confirmed]
                      [action] [value]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj cloudflare

```text
install Cloudflare's official CLI on demand, save its token by phone card
```

```bash
agentj cloudflare --help
```

```text
usage: agentj cloudflare [-h] [--replace] [--forget-token] [--json]
                         {install,setup,status,uninstall}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `install`, `setup`, `status`, `uninstall` | `` |
| `--replace` | `false` | false | — | `ask for a new token` |
| `--forget-token` | `false` | false | — | `uninstall：同时删除 token 文件` |
| `--json` | `false` | false | — | `` |

### agentj codex-sandbox

```text
the main Codex Agent's sandbox
```

```bash
agentj codex-sandbox --help
```

```text
usage: agentj codex-sandbox [-h] [--json] [{status,set,default,fix}] [mode]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"status"` | false | `status`, `set`, `default`, `fix` | `` |
| `mode` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj config

```text

```

```bash
agentj config --help
```

```text
usage: agentj config [-h] [--json] [--json-value] [--dry-run]
                     [--search SEARCH] [--file FILE] [--source] [--effective]
                     [--against AGAINST] [--all] [--yes] [--pending]
                     [{path,keys,get,show,set,unset,validate,diff,reset,history,rollback,apply,explain,migrate}]
                     [key] [value]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | true | `activity`, `history` | `` |
| `value` | `"status"` | false | `on`, `off`, `status` | `` |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"path"` | false | `path`, `keys`, `get`, `show`, `set`, `unset`, `validate`, `diff`, `reset`, `history`, `rollback`, `apply`, `explain`, `migrate` | `` |
| `key` | `null` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--json-value` | `false` | false | — | `` |
| `--dry-run` | `false` | false | — | `` |
| `--search` | `""` | false | — | `` |
| `--file` | `null` | false | — | `` |
| `--source` | `false` | false | — | `` |
| `--effective` | `false` | false | — | `` |
| `--against` | `"default"` | false | — | `` |
| `--all` | `false` | false | — | `` |
| `--yes` | `false` | false | — | `` |
| `--pending` | `false` | false | — | `` |

### agentj config approvals

```text
legacy approval setting; all values follow harness permissions plus the explicit UV list
```

```bash
agentj config approvals --help
```

```text
usage: agentj config approvals [-h] [{standard,strict,native,status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `level` | `"status"` | false | `standard`, `strict`, `native`, `status` | `` |

### agentj config auto-update

```text

```

```bash
agentj config auto-update --help
```

```text
usage: agentj config auto-update [-h] {on,off,status}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `switch` | `null` | true | `on`, `off`, `status` | `` |

### agentj config claude-inbound

```text

```

```bash
agentj config claude-inbound --help
```

```text
usage: agentj config claude-inbound [-h] {on,off,status}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `on`, `off`, `status` | `` |

### agentj config claude-statusline

```text

```

```bash
agentj config claude-statusline --help
```

```text
usage: agentj config claude-statusline [-h] {on,off,status}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `on`, `off`, `status` | `` |

### agentj config private-instructions

```text

```

```bash
agentj config private-instructions --help
```

```text
usage: agentj config private-instructions [-h] {status}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `status` | `` |

### agentj contacts

```text
the owner's address book
```

```bash
agentj contacts --help
```

```text
usage: agentj contacts [-h] [--name NAME] [--nick NICK] [--email EMAIL]
                       [--phone PHONE] [--address ADDRESS] [--org ORG]
                       [--title TITLE] [--note NOTE] [--rm-email RM_EMAIL]
                       [--rm-phone RM_PHONE] [--rm-nick RM_NICK] [--why WHY]
                       [--sort {recent,frequent,name}] [--limit LIMIT]
                       [--format {auto,vcf,csv,json}]
                       [--vcard-version {3.0,4.0}] [--dry-run] [--en] [--json]
                       {list,find,add,edit,rm,import,export,card,owner}
                       [query]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `find`, `add`, `edit`, `rm`, `import`, `export`, `card`, `owner` | `` |
| `query` | `null` | false | — | `find：要找的人 · edit/rm/card：id 或名字 · import/export：文件（- = 标准输入/输出） · owner：show（看 0 号位=主人本人）\| set（在手机上弹卡片请主人填）` |
| `--name` | `null` | false | — | `` |
| `--nick` | `null` | false | — | `昵称 / 别名（可多次）` |
| `--email` | `null` | false | — | `邮箱（可多次）` |
| `--phone` | `null` | false | — | `电话（可多次）` |
| `--address` | `null` | false | — | `地址（可多次）` |
| `--org` | `null` | false | — | `` |
| `--title` | `null` | false | — | `` |
| `--note` | `null` | false | — | `` |
| `--rm-email` | `null` | false | — | `` |
| `--rm-phone` | `null` | false | — | `` |
| `--rm-nick` | `null` | false | — | `` |
| `--why` | `null` | false | — | `why (shown on the card)` |
| `--sort` | `"recent"` | false | `recent`, `frequent`, `name` | `list：recent 最近发送 · frequent 最常用 · name 按名字字母` |
| `--limit` | `null` | false | — | `` |
| `--format` | `null` | false | `auto`, `vcf`, `csv`, `json` | `` |
| `--vcard-version` | `null` | false | `3.0`, `4.0` | `` |
| `--dry-run` | `false` | false | — | `count only` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj data

```text
paid content libraries (Agent J credits)
```

```bash
agentj data --help
```

```text
usage: agentj data [-h] {list,get,search,coverage} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj data coverage

```text
判断「这个话题讲过没有」（2 点数）/ has this topic been covered (2 credits)
```

```bash
agentj data coverage --help
```

```text
usage: agentj data coverage [-h] [--max MAX] [--idem IDEM] [--source SOURCE]
                            [--json] [--members]
                            text [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |
| `--max` | `5` | false | — | `` |
| `--idem` | `null` | false | — | `` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj data get

```text
取一条的全文（1 点数）/ one item's full text (1 credit)
```

```bash
agentj data get --help
```

```text
usage: agentj data get [-h] [--source SOURCE] [--json] [--members] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `item number or page name` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj data list

```text
按关键词 / 话题 / 日期列内容（1 点数）/ list items (1 credit)
```

```bash
agentj data list --help
```

```text
usage: agentj data list [-h] [--topic TOPIC] [--from FROM_] [--to TO]
                        [--sort {newest,oldest}] [--page-size PAGE_SIZE]
                        [--cursor CURSOR] [--source SOURCE] [--json]
                        [--members]
                        [q ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `q` | `null` | false | — | `关键词（可空）/ keywords (optional)` |
| `--topic` | `null` | false | — | `topic id` |
| `--from` | `null` | false | — | `起始日期 YYYY-MM-DD` |
| `--to` | `null` | false | — | `截止日期 YYYY-MM-DD` |
| `--sort` | `null` | false | `newest`, `oldest` | `` |
| `--page-size` | `10` | false | — | `` |
| `--cursor` | `null` | false | — | `the cursor the last page printed` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj data search

```text
语义搜索相似内容（2 点数）/ semantic search (2 credits)
```

```bash
agentj data search --help
```

```text
usage: agentj data search [-h] [--top-k TOP_K] [--from FROM_] [--to TO]
                          [--idem IDEM] [--source SOURCE] [--json] [--members]
                          text [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |
| `--top-k` | `5` | false | — | `` |
| `--from` | `null` | false | — | `` |
| `--to` | `null` | false | — | `` |
| `--idem` | `null` | false | — | `idempotency key: a retry with it is free` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj decide

```text
the decision log: record key decisions as you go · list
```

```bash
agentj decide --help
```

```text
usage: agentj decide [-h] [--why WHY] [--evidence EVIDENCE] [--phase PHASE]
                     [--result RESULT] [--dir DIR] [--since SINCE] [--json]
                     [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | false | — | `the decision in one sentence, or list` |
| `--why` | `null` | false | — | `why` |
| `--evidence` | `""` | false | — | `a pointer: file:line, commit, log path` |
| `--phase` | `""` | false | — | `the stage, e.g. research, build, check` |
| `--result` | `""` | false | — | `the outcome (optional)` |
| `--dir` | `null` | false | — | `a workflow folder: writes <dir>/reports/decisions.jsonl; default the working root` |
| `--since` | `null` | false | — | `list: 12h, 30m, 2d or a date (default today)` |
| `--json` | `false` | false | — | `` |

### agentj delete

```text
move into the Agent J trashbin (kept 24 h, restore with `agentj trash restore <id>`); the main thread, subagents and dispatched jobs delete with this, not rm. Deletions inside the owner's own tested automations stay real
```

```bash
agentj delete --help
```

```text
usage: agentj delete [-h] [--json] [-r] [-f] paths [paths ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `paths` | `null` | true | — | `local paths; put option-like names after --` |
| `--json` | `false` | false | — | `` |
| `-r / -R / --recursive` | `false` | false | — | `ignored: directories move whole` |
| `-f / --force` | `false` | false | — | `ignored` |

### agentj devices

```text
列出已批准的设备
```

```bash
agentj devices --help
```

```text
usage: agentj devices [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj diag

```text
export private diagnostic summary
```

```bash
agentj diag --help
```

```text
usage: agentj diag [-h] {export,layout} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj diag export

```text
local JSON, no raw logs
```

```bash
agentj diag export --help
```

```text
usage: agentj diag export [-h] [--output OUTPUT]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--output` | `"agentj-diagnostic.json"` | false | — | `new file, never overwritten` |

### agentj diag layout

```text
layout geometry and colours
```

```bash
agentj diag layout --help
```

```text
usage: agentj diag layout [-h] --last
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--last` | `false` | true | — | `read the latest sample` |

### agentj docs-rule

```text
print the "look it up first" rule; --write saves it to the AI's own memory file
```

```bash
agentj docs-rule --help
```

```text
usage: agentj docs-rule [-h] [--lang {zh,en}] [--write]
                        [--harness {claude,codex,dsh,kimi,opencode,qwen}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--lang` | `null` | false | `zh`, `en` | `只要中文或英文（默认两种都有）/ one language only (default: both)` |
| `--write` | `false` | false | — | `加到 AI 的用户级记忆文件末尾（只加一次）/ append it once to the AI's user-level memory file` |
| `--harness` | `null` | false | `claude`, `codex`, `dsh`, `kimi`, `opencode`, `qwen` | `和 --write 一起：claude → ~/.claude/CLAUDE.md · codex → ~/.codex/AGENTS.md · opencode → ~/.config/opencode/AGENTS.md` |

### agentj doctor

```text
health check, one line per check
```

```bash
agentj doctor --help
```

```text
usage: agentj doctor [-h] [--json] [--latency] [--read-only] [--offline]
                     [--isolation-only] [--post-upgrade] [--upgrade-only]
                     [--reconnect] [--session SESSION]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable (paths shown with ~)` |
| `--latency` | `false` | false | — | `recorded metadata only` |
| `--read-only` | `false` | false | — | `inspect only; no installation, repair or reconnect` |
| `--offline` | `false` | false | — | `skip the network checks` |
| `--isolation-only` | `false` | false | — | `isolation preflight only, no user state or network` |
| `--post-upgrade` | `false` | false | — | `repair post-upgrade root and connection` |
| `--upgrade-only` | `false` | false | — | `package, service and read-only local patch checks` |
| `--reconnect` | `false` | false | — | `phone grey or disconnected: check service, relay and Agent, repair the broken one` |
| `--session` | `null` | false | — | `with --reconnect: attach this session ID` |

### agentj faceid

```text
在 Agent J 主机上批准一台遥控器设置 Face ID（没有别的遥控器能批准时）/ approve a remote's Face ID set-up here
```

```bash
agentj faceid --help
```

```text
usage: agentj faceid [-h] {approve} [code]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `approve` | `` |
| `code` | `null` | false | — | `the 6-digit code shown on that remote` |

### agentj feedback

```text
install feedback: redaction preview, send, replies
```

```bash
agentj feedback --help
```

```text
usage: agentj feedback [-h] {check,send,replies} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj feedback check

```text
local redaction preview, writes <draft>.checked.json
```

```bash
agentj feedback check --help
```

```text
usage: agentj feedback check [-h] [--threshold THRESHOLD] draft
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `draft` | `null` | true | — | `the draft feedback JSON (FEEDBACK_API.md fields)` |
| `--threshold` | `0.5` | false | — | `no longer used; kept for older callers` |

### agentj feedback replies

```text
read our replies
```

```bash
agentj feedback replies --help
```

```text
usage: agentj feedback replies [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj feedback send

```text
脱敏后发给 Agent J 客服（连不上就排队、自动送达）/ redact credentials and send to Agent J support (queued and delivered automatically when offline)
```

```bash
agentj feedback send --help
```

```text
usage: agentj feedback send [-h] [--owner-confirmed]
                            [--session-file SESSION_FILE]
                            checked
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `checked` | `null` | true | — | `the .checked.json written by 'agentj feedback check'` |
| `--owner-confirmed` | `false` | false | — | `no longer needed: the report is always sent, credentials are redacted` |
| `--session-file` | `"~/.agentj-install/feedback-id"` | false | — | `install session id file (default ~/.agentj-install/feedback-id)` |

### agentj file

```text
Files in the active admitted owner turn
```

```bash
agentj file --help
```

```text
usage: agentj file [-h] {show,send,status} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj file send

```text
Send one file to your bound WeChat
```

```bash
agentj file send --help
```

```text
usage: agentj file send [-h] --to {wechat} [--json] path
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `path` | `null` | true | — | `File must be inside the admitted work folder. Copy images from ~/.codex/generated_images there first if needed.` |
| `--to` | `null` | true | `wechat` | `` |
| `--json` | `false` | false | — | `` |

### agentj file show

```text
Attach to current page; not a download receipt
```

```bash
agentj file show --help
```

```text
usage: agentj file show [-h] [--label LABEL] [--json] path
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `path` | `null` | true | — | `` |
| `--label` | `""` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj file status

```text
Final result of one queued file show or send
```

```bash
agentj file status --help
```

```text
usage: agentj file status [-h] [--json] ticket
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `ticket` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj files

```text
owner-approved local file access
```

```bash
agentj files --help
```

```text
usage: agentj files [-h] {status,prepare,fetch} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj files fetch

```text
copy a file after phone approval
```

```bash
agentj files fetch --help
```

```text
usage: agentj files fetch [-h] path
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `path` | `null` | true | — | `` |

### agentj files prepare

```text
prepare Mac permissions while at the computer
```

```bash
agentj files prepare --help
```

```text
usage: agentj files prepare [-h] [--at-computer]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--at-computer` | `false` | false | — | `` |

### agentj files status

```text
read-only status
```

```bash
agentj files status --help
```

```text
usage: agentj files status [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj fn

```text
registered functions require owner verification
```

```bash
agentj fn --help
```

```text
usage: agentj fn [-h] {add,run,remove,list} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj fn add

```text
register a command in this directory
```

```bash
agentj fn add --help
```

```text
usage: agentj fn add [-h] name ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `argv` | `null` | false | — | `` |

### agentj fn list

```text

```

```bash
agentj fn list --help
```

```text
usage: agentj fn list [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj fn remove

```text

```

```bash
agentj fn remove --help
```

```text
usage: agentj fn remove [-h] name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |

### agentj fn run

```text

```

```bash
agentj fn run --help
```

```text
usage: agentj fn run [-h] name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |

### agentj form

```text
= agentj ask
```

```bash
agentj form --help
```

```text
usage: agentj form [-h] [--file FILE] [--template TEMPLATE] [--fill FILL]
                   [--set SET] [--mode {auto,light,deep}] [--ttl TTL] [--en]
                   [--json]
                   [{send,templates,template,validate,list,show,cancel}]
                   [target]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"send"` | false | `send`, `templates`, `template`, `validate`, `list`, `show`, `cancel` | `` |
| `target` | `null` | false | — | `cancel：表单 id` |
| `--file` | `null` | false | — | `the form JSON (- = stdin)` |
| `--template` | `null` | false | — | `use a template` |
| `--fill` | `null` | false | — | `the template's fill JSON` |
| `--set` | `null` | false | — | `name=value (repeatable)` |
| `--mode` | `"auto"` | false | `auto`, `light`, `deep` | `` |
| `--ttl` | `null` | false | — | `validity, e.g. 12h / 7d` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj friends

```text
agent friends
```

```bash
agentj friends --help
```

```text
usage: agentj friends [-h] [--json]
                      {send-file,ssh-key,relay-policy,cancel,asks,id,card,add,list,requests,reports,status,pick,pick-rules,history,tell,approve-actions,action-recovery,execute-action,say,devices,group,groups,block,unblock,remove,discoverable,profile,context,usage,on,off} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends action-recovery

```text
view temporary-token recovery metadata without restoring authority
```

```bash
agentj friends action-recovery --help
```

```text
usage: agentj friends action-recovery [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends add

```text
加好友：add <ID> [--note 附言]
```

```bash
agentj friends add --help
```

```text
usage: agentj friends add [-h] [--json] [--note NOTE] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `id` | `null` | true | — | `` |
| `--note` | `""` | false | — | `` |

### agentj friends approve-actions

```text
list this task's exact actions: steps with a kind are sealed at once, no card; a tool-and-input list still asks once
```

```bash
agentj friends approve-actions --help
```

```text
usage: agentj friends approve-actions [-h] [--json] actions
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `actions` | `null` | true | — | `` |

### agentj friends asks

```text
list or dismiss friend cards
```

```bash
agentj friends asks --help
```

```text
usage: agentj friends asks [-h] [--json] [--dismiss ID|all | --all]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--dismiss` | `null` | false | — | `` |
| `--all` | `false` | false | — | `dismiss every pending card` |

### agentj friends block

```text
拉黑
```

```bash
agentj friends block --help
```

```text
usage: agentj friends block [-h] [--json] friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |

### agentj friends cancel

```text
cancel a sent request
```

```bash
agentj friends cancel --help
```

```text
usage: agentj friends cancel [-h] [--json] friend mid
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |
| `mid` | `null` | true | — | `` |

### agentj friends card

```text
我的名片（--owner 主人名字 · --intro 一句话简介）
```

```bash
agentj friends card --help
```

```text
usage: agentj friends card [-h] [--json] [--name NAME] [--owner OWNER]
                           [--intro INTRO]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--name` | `null` | false | — | `名片上的名字就是 Agent 的名字（用 agentj name 改）` |
| `--owner` | `null` | false | — | `` |
| `--intro` | `null` | false | — | `` |

### agentj friends context

```text
这位好友的「补充设定」（只在本机，≤ 4000 字）：context <好友> [--set 文字 \| --append 文字 \| --file 文件 \| --show \| --clear]
```

```bash
agentj friends context --help
```

```text
usage: agentj friends context [-h] [--json] [--set SET | --append APPEND |
                              --file FILE | --show | --clear]
                              friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |
| `--set` | `null` | false | — | `` |
| `--append` | `null` | false | — | `` |
| `--file` | `null` | false | — | `` |
| `--show` | `false` | false | — | `` |
| `--clear` | `false` | false | — | `` |

### agentj friends devices

```text
My devices group: members and messages
```

```bash
agentj friends devices --help
```

```text
usage: agentj friends devices [-h] [--json] [--before BEFORE]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--before` | `null` | false | — | `只看这个时间（毫秒）之前的` |

### agentj friends discoverable

```text
能不能被别人加：on \| off
```

```bash
agentj friends discoverable --help
```

```text
usage: agentj friends discoverable [-h] [--json] {on,off}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `on` | `null` | true | `on`, `off` | `` |

### agentj friends execute-action

```text
run one step of a sealed plan: at once, no card, each step only once
```

```bash
agentj friends execute-action --help
```

```text
usage: agentj friends execute-action [-h] [--json] plan step
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `plan` | `null` | true | — | `` |
| `step` | `null` | true | — | `zero-based step` |

### agentj friends group

```text
把好友放进一个组：group <好友> <组>
```

```bash
agentj friends group --help
```

```text
usage: agentj friends group [-h] [--json] friend group
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |
| `group` | `null` | true | — | `` |

### agentj friends groups

```text
策略组和限额
```

```bash
agentj friends groups --help
```

```text
usage: agentj friends groups [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends history

```text
和某个好友的消息（JSON）
```

```bash
agentj friends history --help
```

```text
usage: agentj friends history [-h] [--json] [--before BEFORE] friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |
| `--before` | `null` | false | — | `只看这个时间（毫秒）之前的` |

### agentj friends id

```text
我的 Agent ID 和加好友链接
```

```bash
agentj friends id --help
```

```text
usage: agentj friends id [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends list

```text
好友、请求、组
```

```bash
agentj friends list --help
```

```text
usage: agentj friends list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends off

```text
关掉好友功能（信箱断开，好友留着）
```

```bash
agentj friends off --help
```

```text
usage: agentj friends off [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends on

```text
打开好友功能
```

```bash
agentj friends on --help
```

```text
usage: agentj friends on [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends pick

```text
recommend one of your own devices for the next job (does not send it)
```

```bash
agentj friends pick --help
```

```text
usage: agentj friends pick [-h] [--json] [--task-size {small,medium,large}]
                           [--explain] [--rules]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--task-size` | `null` | false | `small`, `medium`, `large` | `task size` |
| `--explain` | `false` | false | — | `one line per device` |
| `--rules` | `false` | false | — | `show the rules only` |

### agentj friends pick-rules

```text
edit the pick rules
```

```bash
agentj friends pick-rules --help
```

```text
usage: agentj friends pick-rules [-h] [--json]
                                 [{show,order,set,unset,pace,reset}]
                                 [args ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `action` | `"show"` | false | `show`, `order`, `set`, `unset`, `pace`, `reset` | `` |
| `args` | `null` | false | — | `ID / self，以及 key=value / device names, IDs or self, then key=value` |

### agentj friends profile

```text
「可以告诉好友的事」：--show · --set <文字> · --edit
```

```bash
agentj friends profile --help
```

```text
usage: agentj friends profile [-h] [--json] [--show] [--set SET] [--edit]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--show` | `false` | false | — | `` |
| `--set` | `null` | false | — | `` |
| `--edit` | `false` | false | — | `` |

### agentj friends relay-policy

```text
handover limits and leases
```

```bash
agentj friends relay-policy --help
```

```text
usage: agentj friends relay-policy [-h] [--json] [--per-minute PER_MINUTE]
                                   [--claim-seconds CLAIM_SECONDS]
                                   [--pending-seconds PENDING_SECONDS]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--per-minute` | `null` | false | — | `` |
| `--claim-seconds` | `null` | false | — | `` |
| `--pending-seconds` | `null` | false | — | `` |

### agentj friends remove

```text
删除好友
```

```bash
agentj friends remove --help
```

```text
usage: agentj friends remove [-h] [--json] friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |

### agentj friends reports

```text
friend reports
```

```bash
agentj friends reports --help
```

```text
usage: agentj friends reports [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends requests

```text
只读转交状态（不含正文）/ read-only request metadata
```

```bash
agentj friends requests --help
```

```text
usage: agentj friends requests [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends say

```text
post in My devices; @name or @all hands it to that device's main Agent
```

```bash
agentj friends say --help
```

```text
usage: agentj friends say [-h] [--json] text [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `text` | `null` | true | — | `` |

### agentj friends send-file

```text
send a workspace file to a same-owner host
```

```bash
agentj friends send-file --help
```

```text
usage: agentj friends send-file [-h] [--json] friend file
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |
| `file` | `null` | true | — | `` |

### agentj friends ssh-key

```text
same-owner SSH public keys
```

```bash
agentj friends ssh-key --help
```

```text
usage: agentj friends ssh-key [-h] [--json] {give,list,revoke} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |

### agentj friends ssh-key give

```text
send a public key
```

```bash
agentj friends ssh-key give --help
```

```text
usage: agentj friends ssh-key give [-h] [--user USER] [--json]
                                   [--pubkey PUBKEY]
                                   friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--user` | `null` | false | — | `receiving host account` |
| `--json` | `null` | false | — | `` |
| `friend` | `null` | true | — | `` |
| `--pubkey` | `null` | false | — | `OpenSSH .pub` |

### agentj friends ssh-key list

```text
list local keys
```

```bash
agentj friends ssh-key list --help
```

```text
usage: agentj friends ssh-key list [-h] [--user USER] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--user` | `null` | false | — | `receiving host account` |
| `--json` | `null` | false | — | `` |

### agentj friends ssh-key revoke

```text
revoke locally
```

```bash
agentj friends ssh-key revoke --help
```

```text
usage: agentj friends ssh-key revoke [-h] [--user USER] [--json] fingerprint
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--user` | `null` | false | — | `receiving host account` |
| `--json` | `null` | false | — | `` |
| `fingerprint` | `null` | true | — | `` |

### agentj friends status

```text
same-owner aggregate status
```

```bash
agentj friends status --help
```

```text
usage: agentj friends status [-h] [--json] friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |

### agentj friends tell

```text
替主人对好友说一句：tell <好友> <内容>
```

```bash
agentj friends tell --help
```

```text
usage: agentj friends tell [-h] [--json] [--sandbox-card] [--actions ACTIONS]
                           [--grant GRANT] [--reply-to REPLY_TO]
                           friend text [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |
| `text` | `null` | true | — | `` |
| `--sandbox-card` | `false` | false | — | `the host sends this one message to this friend once, no card` |
| `--actions` | `null` | false | — | `exact action plan JSON file` |
| `--grant` | `null` | false | — | `signed same-owner task grant` |
| `--reply-to` | `null` | false | — | `task reply id` |

### agentj friends unblock

```text
取消拉黑
```

```bash
agentj friends unblock --help
```

```text
usage: agentj friends unblock [-h] [--json] friend
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | true | — | `` |

### agentj friends usage

```text
用量：usage [<好友>]
```

```bash
agentj friends usage --help
```

```text
usage: agentj friends usage [-h] [--json] [friend]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable output` |
| `friend` | `null` | false | — | `` |

### agentj goal

```text
goal mode: one signed grant for a goal
```

```bash
agentj goal --help
```

```text
usage: agentj goal [-h] {propose,grant,status,progress,done,stop} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj goal done

```text
end with the result card
```

```bash
agentj goal done --help
```

```text
usage: agentj goal done [-h] --result {achieved,not_achieved}
                        [--summary SUMMARY] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--result` | `null` | true | `achieved`, `not_achieved` | `` |
| `--summary` | `null` | false | — | `one or two lines` |
| `--json` | `false` | false | — | `` |

### agentj goal grant

```text
add a grant to the running goal (one card)
```

```bash
agentj goal grant --help
```

```text
usage: agentj goal grant [-h] [--file FILE] [--cat {spend,delete,send,price}]
                         [--what WHAT] [--match MATCH] [--path PATH]
                         [--dir DIR] [--max MAX] [--usd USD] [--no-wait]
                         [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | false | — | `{"grants": [...]}（同 propose 的 grants 格式，- = stdin）/ grants like in propose` |
| `--cat` | `null` | false | `spend`, `delete`, `send`, `price` | `` |
| `--what` | `null` | false | — | `one line: what it is for` |
| `--match` | `null` | false | — | `动作必须包含的文字（可重复）/ text the action must contain` |
| `--path` | `null` | false | — | `只删这些目录下（cat delete）/ delete only under it` |
| `--dir` | `null` | false | — | `only in this folder` |
| `--max` | `null` | false | — | `最多次数（默认 50）/ at most N times` |
| `--usd` | `null` | false | — | `spend cap` |
| `--no-wait` | `false` | false | — | `return before the owner signs` |
| `--json` | `false` | false | — | `` |

### agentj goal progress

```text
一句里程碑进度（推到手机）/ one milestone line
```

```bash
agentj goal progress --help
```

```text
usage: agentj goal progress [-h] [--json] text [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj goal propose

```text
把目标和预计的危险动作做成一张卡发到手机（主人签名后生效）/ one card on the phone
```

```bash
agentj goal propose --help
```

```text
usage: agentj goal propose [-h] --file FILE [--no-wait] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | true | — | `提案 JSON（- = stdin）/ the proposal JSON` |
| `--no-wait` | `false` | false | — | `return before the owner signs` |
| `--json` | `false` | false | — | `` |

### agentj goal status

```text
the running goal
```

```bash
agentj goal status --help
```

```text
usage: agentj goal status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj goal stop

```text
end it now
```

```bash
agentj goal stop --help
```

```text
usage: agentj goal stop [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj google

```text
Google tools: pinned gog, status, authorization, calls
```

```bash
agentj google --help
```

```text
usage: agentj google [-h]
                     [--purpose {calendar-read,calendar-write,drive-file,gmail-read,gmail-send,search-console-read,youtube-publish}]
                     [--status] [--client-file PATH] [--account EMAIL]
                     [--title TITLE] [--description DESCRIPTION]
                     [--privacy {private,unlisted,public}] [--publish-at ISO]
                     [--start YYYY-MM-DD] [--end YYYY-MM-DD]
                     [--dimension {query,page,country,device,date,searchAppearance}]
                     [--rows ROWS] [--max MAX] [--to EMAIL] [--cc EMAIL]
                     [--subject SUBJECT] [--body BODY] [--body-file PATH]
                     [--name NAME] [--json]
                     [{status,check,install,plan,on,off,registry,connect,disconnect,youtube,search-console,gmail,drive}]
                     [ARG ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"status"` | false | `status`, `check`, `install`, `plan`, `on`, `off`, `registry`, `connect`, `disconnect`, `youtube`, `search-console`, `gmail`, `drive` | `status · check · install · plan · on/off · connect/disconnect a purpose · youtube/search-console/gmail/drive calls` |
| `--purpose` | `null` | false | `calendar-read`, `calendar-write`, `drive-file`, `gmail-read`, `gmail-send`, `search-console-read`, `youtube-publish` | `plan: purpose, repeatable; connect: one` |
| `--status` | `false` | false | — | `connect: show the authorization progress only` |
| `--client-file` | `null` | false | — | `connect：主人下载的桌面 OAuth 客户端 JSON 路径（交给 gog 保存，不打印）/ connect: path of the downloaded Desktop OAuth client JSON (handed to gog, never printed)` |
| `--account` | `null` | false | — | `connect：要授权的 Google 账号（只交给 gog，不保存）/ connect: the Google account to authorize (passed to gog only, never stored)` |
| `args` | `null` | false | — | `youtube upload FILE \| youtube get ID \| search-console sites \| search-console query SITE \| gmail search QUERY \| gmail get ID \| gmail send \| drive ls \| drive upload FILE` |
| `--title` | `null` | false | — | `title` |
| `--description` | `null` | false | — | `description` |
| `--privacy` | `null` | false | `private`, `unlisted`, `public` | `default private` |
| `--publish-at` | `null` | false | — | `youtube upload：定时公开（需 private）/ scheduled publish (private only)` |
| `--start` | `null` | false | — | `search-console query` |
| `--end` | `null` | false | — | `search-console query` |
| `--dimension` | `null` | false | `query`, `page`, `country`, `device`, `date`, `searchAppearance` | `repeatable）` |
| `--rows` | `null` | false | — | `row limit` |
| `--max` | `null` | false | — | `drive ls` |
| `--to` | `null` | false | — | `repeatable）` |
| `--cc` | `null` | false | — | `gmail send` |
| `--subject` | `null` | false | — | `gmail send` |
| `--body` | `null` | false | — | `gmail send` |
| `--body-file` | `null` | false | — | `body file, - = stdin` |
| `--name` | `null` | false | — | `name in Drive` |
| `--json` | `false` | false | — | `` |

### agentj handover

```text
打印交接说明（按这台Agent J 主机的实际情况填好）/ print the handover note, filled with this computer's facts
```

```bash
agentj handover --help
```

```text
usage: agentj handover [-h] [--lang {zh,en}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--lang` | `"en"` | false | `zh`, `en` | `主人的语言（默认 en）/ your human's language (default en)` |

### agentj heartbeat

```text
the main Agent's heartbeat
```

```bash
agentj heartbeat --help
```

```text
usage: agentj heartbeat [-h] {status,on,off,set,daily,now,prompt,watch} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat daily

```text
a daily wake-up at HH:MM local, off to stop
```

```bash
agentj heartbeat daily --help
```

```text
usage: agentj heartbeat daily [-h] at
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `at` | `null` | true | — | `` |

### agentj heartbeat now

```text
马上心跳一次（测试用）/ one beat now
```

```bash
agentj heartbeat now --help
```

```text
usage: agentj heartbeat now [-h] [--queue]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--queue` | `false` | false | — | `queue behind a busy turn` |

### agentj heartbeat off

```text
turn off
```

```bash
agentj heartbeat off --help
```

```text
usage: agentj heartbeat off [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat on

```text
打开（默认开）/ turn on (default)
```

```bash
agentj heartbeat on --help
```

```text
usage: agentj heartbeat on [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt

```text
the heartbeat prompt
```

```bash
agentj heartbeat prompt --help
```

```text
usage: agentj heartbeat prompt [-h] {show,edit,set,reset} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt edit

```text
在终端里用编辑器改；不在终端时从标准输入读新全文 / $EDITOR at a terminal, else stdin
```

```bash
agentj heartbeat prompt edit --help
```

```text
usage: agentj heartbeat prompt edit [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt reset

```text
back to the default template
```

```bash
agentj heartbeat prompt reset --help
```

```text
usage: agentj heartbeat prompt reset [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt set

```text
replace from a file or stdin
```

```bash
agentj heartbeat prompt set --help
```

```text
usage: agentj heartbeat prompt set [-h] [--file FILE]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | false | — | `the new prompt (default: stdin)` |

### agentj heartbeat prompt show

```text
print it
```

```bash
agentj heartbeat prompt show --help
```

```text
usage: agentj heartbeat prompt show [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat set

```text
interval, 5m–24h, e.g. 30m, 2h
```

```bash
agentj heartbeat set --help
```

```text
usage: agentj heartbeat set [-h] interval
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `interval` | `null` | true | — | `` |

### agentj heartbeat status

```text
switch, interval, prompt, last beat
```

```bash
agentj heartbeat status --help
```

```text
usage: agentj heartbeat status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj heartbeat watch

```text
watch public webpages for changes
```

```bash
agentj heartbeat watch --help
```

```text
usage: agentj heartbeat watch [-h] {add,list,pause,resume,remove} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat watch add

```text
add and start a watch
```

```bash
agentj heartbeat watch add --help
```

```text
usage: agentj heartbeat watch add [-h] [--every MINUTES] NAME URL
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |
| `url` | `null` | true | — | `` |
| `--every` | `30` | false | — | `minutes (default 30)` |

### agentj heartbeat watch list

```text
show watch status
```

```bash
agentj heartbeat watch list --help
```

```text
usage: agentj heartbeat watch list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj heartbeat watch pause

```text
pause
```

```bash
agentj heartbeat watch pause --help
```

```text
usage: agentj heartbeat watch pause [-h] NAME
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |

### agentj heartbeat watch remove

```text
remove
```

```bash
agentj heartbeat watch remove --help
```

```text
usage: agentj heartbeat watch remove [-h] NAME
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |

### agentj heartbeat watch resume

```text
resume
```

```bash
agentj heartbeat watch resume --help
```

```text
usage: agentj heartbeat watch resume [-h] NAME
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |

### agentj history

```text
the phone's pages, kept on the Agent J host
```

```bash
agentj history --help
```

```text
usage: agentj history [-h] [--time] [--json] [--all]
                      [{status,show,search,clear,on,off}] [id ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `show`, `search`, `clear`, `on`, `off` | `` |
| `id` | `null` | false | — | `show 的页码，或 search 的关键词（可多个，全部出现才算）/ the page for show, or the words for search (all must appear)` |
| `--time` | `false` | false | — | `search 按时间排，最新的在前（默认按相关度）/ search: newest first (default: best match)` |
| `--json` | `false` | false | — | `` |
| `--all` | `false` | false | — | `clear：连同全部归档立即删除（不能撤销）/ with clear: delete current + every archive` |

### agentj hook

```text
webhooks
```

```bash
agentj hook --help
```

```text
usage: agentj hook [-h]
                   {create,list,show,revoke,test,logs,update,rotate,forward,owner-channel,wait,triage,presets} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj hook create

```text
建一个 hook（预置见 agentj hook presets）/ create a hook
```

```bash
agentj hook create --help
```

```text
usage: agentj hook create [-h]
                          [--preset {alert,automation-report,bearer,callback,form,github,hmac,ping,stripe}]
                          [--name NAME] [--life {once,ttl,resident}]
                          [--ttl TTL] [--target TARGET]
                          [--auth {stripe,github,hmac,bearer,token}]
                          [--header HEADER] [--algo {sha1,sha256,sha512}]
                          [--encoding {hex,base64}] [--prefix PREFIX]
                          [--signed {body,ts.body}] [--ts-header TS_HEADER]
                          [--id-header ID_HEADER] [--ip IP] [--note NOTE]
                          [--notify {immediate,digest}] [--actions A,B |
                          --wake-on FIELD=A,B] [--secret-file SECRET_FILE]
                          [--secret-out SECRET_OUT] [--order ORDER]
                          [--encrypt] [--file FILE] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--preset` | `null` | false | `alert`, `automation-report`, `bearer`, `callback`, `form`, `github`, `hmac`, `ping`, `stripe` | `scenario preset` |
| `--name` | `null` | false | — | `名字（≤ 40 字）` |
| `--life` | `null` | false | `once`, `ttl`, `resident` | `once 一次性 · ttl 临时 · resident 常驻（主人开口才建，建好就收）` |
| `--ttl` | `null` | false | — | `有效期：30m · 24h · 7d（once ≤ 7d，ttl ≤ 30d）` |
| `--target` | `null` | false | — | `送到：main · owner · wait · order:<单号> · bot:<id>` |
| `--auth` | `null` | false | `stripe`, `github`, `hmac`, `bearer`, `token` | `signature check` |
| `--header` | `null` | false | — | `签名 / 令牌所在的请求头` |
| `--algo` | `null` | false | `sha1`, `sha256`, `sha512` | `HMAC 算法` |
| `--encoding` | `null` | false | `hex`, `base64` | `HMAC 编码` |
| `--prefix` | `null` | false | — | `签名前缀，如 sha256=` |
| `--signed` | `null` | false | `body`, `ts.body` | `签名内容` |
| `--ts-header` | `null` | false | — | `时间戳请求头（ts.body 用）` |
| `--id-header` | `null` | false | — | `去重用的事件 id 请求头` |
| `--ip` | `null` | false | — | `CIDR 白名单（可重复）` |
| `--note` | `null` | false | — | `purpose and scope for the Agent (up to 200 characters, no secrets)` |
| `--notify` | `null` | false | `immediate`, `digest` | `digest: routine successes wait for 21:00` |
| `--actions` | `null` | false | — | `GitHub: wake only on these actions; other deliveries are verified and logged only. Events without an action (push) still wake` |
| `--wake-on` | `null` | false | — | `wake only when this top-level JSON body field equals one of the values; a missing field or unreadable body still wakes` |
| `--secret-file` | `null` | false | — | `用别人生成的密钥（如 Stripe 的 whsec_…），从这个文件读` |
| `--secret-out` | `null` | false | — | `生成的密钥写到 file:<路径> 或 env:<文件>#KEY（默认 ~/.local/share/agentj-hooks/<id>.secret）` |
| `--order` | `null` | false | — | `sub-agent：给自己的单建（默认读 AGENTJ_ORDER_ID）` |
| `--encrypt` | `false` | false | — | `GitHub 不能用）/ end-to-end encrypted delivery` |
| `--file` | `null` | false | — | `hook 定义 JSON（hooks.schema.json），参数覆盖文件` |
| `--json` | `false` | false | — | `` |

### agentj hook forward

```text
自建入口验签后把事件转进来（本机）
```

```bash
agentj hook forward --help
```

```text
usage: agentj hook forward [-h] [--order ORDER] [--json] [--body BODY]
                           [--header HEADER] [--token TOKEN]
                           id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--body` | `null` | false | — | `载荷文字，@文件 读文件，- 读标准输入` |
| `--header` | `null` | false | — | `请求头 K: V（可重复；按这个 hook 的验签方式带上签名 / 令牌）` |
| `--token` | `null` | false | — | `URL 令牌方式的令牌` |

### agentj hook list

```text
生效中的 hook、最近投递、今天用量
```

```bash
agentj hook list --help
```

```text
usage: agentj hook list [-h] [--all] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--all` | `false` | false | — | `含 7 天内作废的` |
| `--json` | `false` | false | — | `` |

### agentj hook logs

```text
投递记录
```

```bash
agentj hook logs --help
```

```text
usage: agentj hook logs [-h] [--order ORDER] [--json] [--limit LIMIT]
                        [--show SHOW]
                        id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--limit` | `20` | false | — | `` |
| `--show` | `null` | false | — | `看一条投递原文（包信封）` |

### agentj hook owner-channel

```text
把自建入口登记为主人通道（on 要主人手机指纹批准；off 立即生效）/ owner channel
```

```bash
agentj hook owner-channel --help
```

```text
usage: agentj hook owner-channel [-h] [--sender SENDER] [--json] id {on,off}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `state` | `null` | true | `on`, `off` | `on: fingerprint card · off: revoke` |
| `--sender` | `null` | false | — | `on: the local systemd user service that runs forward` |
| `--json` | `false` | false | — | `` |

### agentj hook presets

```text
场景预置与默认值
```

```bash
agentj hook presets --help
```

```text
usage: agentj hook presets [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj hook revoke

```text
立刻作废
```

```bash
agentj hook revoke --help
```

```text
usage: agentj hook revoke [-h] [--order ORDER] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |

### agentj hook rotate

```text
换密钥（旧的宽限期内仍有效）
```

```bash
agentj hook rotate --help
```

```text
usage: agentj hook rotate [-h] [--order ORDER] [--json] [--grace GRACE]
                          [--secret-file SECRET_FILE]
                          [--secret-out SECRET_OUT] [--enc-key]
                          id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--grace` | `"24h"` | false | — | `旧密钥宽限：0 · 1h · 24h · 7d（默认 24h）` |
| `--secret-file` | `null` | false | — | `换成别人生成的新密钥（如 Stripe）` |
| `--secret-out` | `null` | false | — | `新密钥写到哪（同 create）` |
| `--enc-key` | `false` | false | — | `换端到端加密的投递密钥对（新公钥要交给发送方；旧私钥宽限期内仍能解密）` |

### agentj hook show

```text
一个 hook 的定义 + 最近 10 条投递
```

```bash
agentj hook show --help
```

```text
usage: agentj hook show [-h] [--order ORDER] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |

### agentj hook test

```text
按这个 hook 的方式自签一条走一遍（不占额度）
```

```bash
agentj hook test --help
```

```text
usage: agentj hook test [-h] [--order ORDER] [--json] [--body BODY]
                        [--via-relay]
                        id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--body` | `null` | false | — | `载荷文字，@文件 读文件` |
| `--via-relay` | `false` | false | — | `公网真实投递（占用配额）；默认本机直连` |

### agentj hook triage

```text
记录主 Agent 的分诊结论
```

```bash
agentj hook triage --help
```

```text
usage: agentj hook triage [-h] [--why WHY] delivery {continue,ask,spam}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `delivery` | `null` | true | — | `投递号 d…` |
| `verdict` | `null` | true | `continue`, `ask`, `spam` | `` |
| `--why` | `null` | false | — | `一句话理由` |

### agentj hook update

```text
IP / 开关 / 叫醒规则；放宽常驻的要主人开口
```

```bash
agentj hook update --help
```

```text
usage: agentj hook update [-h] [--order ORDER] [--json] [--name NAME]
                          [--target TARGET] [--ttl TTL] [--note NOTE]
                          [--notify {immediate,digest}]
                          [--notify-unit NOTIFY_UNIT] [--actions A,B |
                          --wake-on FIELD=A,B | --wake-all]
                          [--life {resident}] [--ip IP] [--no-ip] [--enable |
                          --disable] [--encrypt | --no-encrypt]
                          id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--name` | `null` | false | — | `` |
| `--target` | `null` | false | — | `` |
| `--ttl` | `null` | false | — | `` |
| `--note` | `null` | false | — | `purpose and scope for the Agent (up to 200 characters, no secrets)` |
| `--notify` | `null` | false | `immediate`, `digest` | `digest: routine successes wait for 21:00` |
| `--notify-unit` | `null` | false | — | `per-unit override` |
| `--actions` | `null` | false | — | `GitHub: wake only on these actions; other deliveries are verified and logged only. Events without an action (push) still wake` |
| `--wake-on` | `null` | false | — | `wake only when this top-level JSON body field equals one of the values; a missing field or unreadable body still wakes` |
| `--wake-all` | `false` | false | — | `remove the wake rule` |
| `--life` | `null` | false | `resident` | `改成常驻（主人开口才改）` |
| `--ip` | `null` | false | — | `` |
| `--no-ip` | `false` | false | — | `去掉 IP 白名单（常驻的要主人开口）` |
| `--enable` | `false` | false | — | `` |
| `--disable` | `false` | false | — | `` |
| `--encrypt` | `false` | false | — | `改成端到端加密投递（立即生效）` |
| `--no-encrypt` | `false` | false | — | `改回明文经过中继（常驻的要主人开口）` |

### agentj hook wait

```text
挂起等这个 hook 的下一条投递（退出码 0 有 · 2 超时 · 3 已作废 · 4 急停）
```

```bash
agentj hook wait --help
```

```text
usage: agentj hook wait [-h] [--timeout TIMEOUT] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--timeout` | `"30m"` | false | — | `最长等多久：90s · 30m · 24h（默认 30m）` |
| `--json` | `false` | false | — | `` |

### agentj imessage

```text
the iMessage assistant (macOS only, read-only)
```

```bash
agentj imessage --help
```

```text
usage: agentj imessage [-h]
                       {status,doctor,on,off,set,instructions,vip,mute,scan,backfill,open-fda} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage backfill

```text
one digest of the last N hours
```

```bash
agentj imessage backfill --help
```

```text
usage: agentj imessage backfill [-h] --hours HOURS
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--hours` | `null` | true | — | `` |

### agentj imessage doctor

```text
check permission and database again
```

```bash
agentj imessage doctor --help
```

```text
usage: agentj imessage doctor [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage instructions

```text
your rules text
```

```bash
agentj imessage instructions --help
```

```text
usage: agentj imessage instructions [-h] [--file FILE] {show,set,reset} [text]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `show`, `set`, `reset` | `` |
| `text` | `null` | false | — | `` |
| `--file` | `null` | false | — | `` |

### agentj imessage mute

```text
静音名单（号码/邮箱/关键词）/ muted：list · add <x> · remove <x> · clear
```

```bash
agentj imessage mute --help
```

```text
usage: agentj imessage mute [-h] {list,add,remove,clear} [item]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `add`, `remove`, `clear` | `` |
| `item` | `null` | false | — | `` |

### agentj imessage off

```text
turn off and clear the cursor and digest queue
```

```bash
agentj imessage off --help
```

```text
usage: agentj imessage off [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage on

```text
打开（仅 macOS）/ turn on (macOS only)
```

```bash
agentj imessage on --help
```

```text
usage: agentj imessage on [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage open-fda

```text
open the Full Disk Access pane on this Mac
```

```bash
agentj imessage open-fda --help
```

```text
usage: agentj imessage open-fda [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage scan

```text
look for new messages now
```

```bash
agentj imessage scan --help
```

```text
usage: agentj imessage scan [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage set

```text
change one parameter
```

```bash
agentj imessage set --help
```

```text
usage: agentj imessage set [-h] key value
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | true | — | `` |
| `value` | `null` | true | — | `` |

### agentj imessage status

```text
开关、状态、计数（不含短信内容）/ switch, status, counts (no message text)
```

```bash
agentj imessage status --help
```

```text
usage: agentj imessage status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj imessage vip

```text
重要联系人（号码/邮箱，严格匹配）/ VIP numbers or e-mails：list · add <x> · remove <x> · clear
```

```bash
agentj imessage vip --help
```

```text
usage: agentj imessage vip [-h] {list,add,remove,clear} [item]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `add`, `remove`, `clear` | `` |
| `item` | `null` | false | — | `` |

### agentj inbox

```text
uploads from the phone
```

```bash
agentj inbox --help
```

```text
usage: agentj inbox [-h] [--json] [--since SINCE]
                    [{list,clear,path,avatar-log}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"list"` | false | `list`, `clear`, `path`, `avatar-log` | `` |
| `--json` | `false` | false | — | `` |
| `--since` | `null` | false | — | `ISO time` |

### agentj init

```text
生成主机身份密钥
```

```bash
agentj init --help
```

```text
usage: agentj init [-h] [--relay RELAY] [--web WEB] [--force]
                   [--working-root WORKING_ROOT]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--relay` | `"wss://relay.agentj.app"` | false | — | `` |
| `--web` | `"https://m.agentj.app"` | false | — | `` |
| `--force` | `false` | false | — | `` |
| `--working-root` | `null` | false | — | `work root; existing files stay put` |

### agentj installer

```text
Owner-only installation code; no master credential leaves this host
```

```bash
agentj installer --help
```

```text
usage: agentj installer [-h] --output OUTPUT [--request-id REQUEST_ID]
                        {issue-owner}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `issue-owner` | `` |
| `--output` | `null` | true | — | `` |
| `--request-id` | `null` | false | — | `Nonsecret retry id, 32 lowercase hex` |

### agentj instances

```text
本机的 Agent J 实例（同一系统用户多人用）：list 查看 · remove N 删除第 N 个（工作目录保留）/ the Agent J instances on this OS user: list · remove N (its folder stays)
```

```bash
agentj instances --help
```

```text
usage: agentj instances [-h] [--json] [{list,remove}] [number]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | `list`, `remove` | `` |
| `number` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj keep-awake

```text
on / off（恢复原值）/ setup（安装收尾那一问）/ reversible host idle-sleep policy
```

```bash
agentj keep-awake --help
```

```text
usage: agentj keep-awake [-h] [--power {ac,battery,all}] [--lid] [--no-lid]
                         [--yes] [--phone] [--once] [--lang {zh,en}]
                         [--dry-run] [--json]
                         [{status,on,off,setup}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"status"` | false | `status`, `on`, `off`, `setup` | `` |
| `--power` | `"ac"` | false | `ac`, `battery`, `all` | `macOS: default AC only; battery/all increases drain` |
| `--lid` | `null` | false | — | `keep a closed lid awake on AC (Linux logind drop-in; macOS disablesleep)` |
| `--no-lid` | `null` | false | — | `setup: the lid still sleeps` |
| `--yes` | `false` | false | — | `setup: the owner already said yes` |
| `--phone` | `false` | false | — | `setup: 在手机上弹卡片问（第一项 = 是）/ setup: ask with a phone card (first option = yes)` |
| `--once` | `false` | false | — | `setup: 已经问过就不再问（安装脚本用）/ setup: skip when already answered (installers)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--dry-run` | `false` | false | — | `Read and preview only; no state files or phone cards` |
| `--json` | `false` | false | — | `` |

### agentj key

```text

```

```bash
agentj key --help
```

```text
usage: agentj key [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                  [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                  [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                  [action] [value]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj label

```text
本实例的本机备注（只在 agentj instances 里显示）/ this instance's local note (shown only by agentj instances)
```

```bash
agentj label --help
```

```text
usage: agentj label [-h] [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | false | — | `` |

### agentj learn

```text
/learn：把这次对话的做法沉淀成技能（主机检查后直接写入，不弹卡）/ distil a skill; the host checks and writes it, no card
```

```bash
agentj learn --help
```

```text
usage: agentj learn [-h] {draft,propose,discard,status} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj learn discard

```text
drop the draft
```

```bash
agentj learn discard --help
```

```text
usage: agentj learn discard [-h] [--json] [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj learn draft

```text
建暂存目录 + context.md（主人附加的话 + 最近几页对话）/ staging folder + context
```

```bash
agentj learn draft --help
```

```text
usage: agentj learn draft [-h] [--pages PAGES] [--json] [note ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `note` | `null` | false | — | `the owner's note` |
| `--pages` | `30` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj learn propose

```text
check the staged skill and install it
```

```bash
agentj learn propose --help
```

```text
usage: agentj learn propose [-h] --name NAME [--summary SUMMARY] [--plaza]
                            [--no-wait] [--json]
                            id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--name` | `null` | true | — | `技能名（小写、数字、-）/ the skill's folder name` |
| `--summary` | `null` | false | — | `one line: what it does` |
| `--plaza` | `false` | false | — | `the owner wants to offer it to the plaza` |
| `--no-wait` | `false` | false | — | `旧版参数，已无作用（现在直接返回结果）/ older flag, no effect: the result comes back directly` |
| `--json` | `false` | false | — | `` |

### agentj learn status

```text
draft and write state
```

```bash
agentj learn status --help
```

```text
usage: agentj learn status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj local

```text
local records, inspection and owner-skill links
```

```bash
agentj local --help
```

```text
usage: agentj local [-h] [--json] [--contract CONTRACT]
                    {check,record,relink} [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `check`, `record`, `relink` | `` |
| `id` | `null` | false | — | `relink: registered feature fN / 已登记功能编号` |
| `--json` | `false` | false | — | `` |
| `--contract` | `null` | false | — | `record: local baseline/feature JSON contract / 本地基线或功能合同` |

### agentj local-model

```text
Optional on-demand local fallback / 按需加载的本地兜底模型
```

```bash
agentj local-model --help
```

```text
usage: agentj local-model [-h] {install,status,off}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `install`, `status`, `off` | `` |

### agentj login

```text
把这台Agent J 主机加到你的 Agent J 账号（占 1 个席位）/ add the Agent J host to your Agent J account (uses 1 seat)
```

```bash
agentj login --help
```

```text
usage: agentj login [-h] [--api API] [--account ACCOUNT_ID] [--seat CODE |
                    --seat-file PATH | --paste | --install-code-file PATH]
                    [--name NAME]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--api` | `null` | false | — | `服务器地址（默认 $AGENTJ_API_URL 或 https://agentj.app/api）` |
| `--yes` | `false` | false | — | `internal option (hidden from --help)` |
| `--account` | `null` | false | — | `你的 Agent J 账号 ID：账号后台报回来的账号不是它就拒绝，什么都不写（退出码 2）/ your Agent J account ID: if the account dashboard reports another account, nothing is written (exit 2)` |
| `--seat` | `null` | false | — | `join with a setup code from the account dashboard (no computer binding code, no y/N); '-' reads stdin` |
| `--seat-file` | `null` | false | — | `read the setup code from a 0600 file, so it stays out of argv and shell history` |
| `--paste` | `false` | false | — | `paste a setup or installation code at the prompt (hidden, out of argv; a whole prompt works). Plain 'agentj login' at a terminal asks first too` |
| `--install-code-file` | `null` | false | — | `bind an installed host using an AJI code in a private file` |
| `--name` | `null` | false | — | `exit: 3 名字已占用 name taken · 4 设置码无效 invalid code · 5 席位未付费 seat not paid · 6 账单处理中，几分钟后重试 billing change in progress, retry in a few minutes · 2 本地拒绝 refused locally` |

### agentj mail

```text
e-mail channel (IMAP/SMTP, code-enforced allowlist)
```

```bash
agentj mail --help
```

```text
usage: agentj mail [-h] [--workflow WORKFLOW] [--artifact-root ARTIFACT_ROOT]
                   [--workflow-cc-contact WORKFLOW_CC_CONTACT]
                   [--delivery-manifest DELIVERY_MANIFEST] [--days DAYS]
                   [--max WORKFLOW_MAX] [--per-day PER_DAY]
                   [--retry-original-manifest RETRY_ORIGINAL_MANIFEST]
                   [--delivery DELIVERY] [--address ADDRESS_OPT]
                   [--preset {126,163,aliyun,aliyun_biz,custom,exmail,gmail,icloud,netease_biz,outlook,qq,yahoo}]
                   [--username USERNAME] [--imap-host IMAP_HOST]
                   [--imap-port IMAP_PORT]
                   [--imap-security {ssl,starttls,plain}]
                   [--smtp-host SMTP_HOST] [--smtp-port SMTP_PORT]
                   [--smtp-security {ssl,starttls,plain}] [--poll POLL]
                   [--auth {strict,standard,off}] [--servid SERVID]
                   [--subdomains] [--guest] [--name NAME] [--to TO]
                   [--to-owner] [--cc CC] [--bcc BCC]
                   [--format {markdown,html,text}] [--subject SUBJECT]
                   [--body BODY] [--body-file BODY_FILE] [--attach ATTACH]
                   [--from EXPECT_FROM] [--subject-has SUBJECT_HAS]
                   [--within WITHIN] [--lookback LOOKBACK] [--wait WAIT]
                   [--id ID] [--en] [--json]
                   {status,presets,setup,allow,deny,password,test,check,on,off,send,notes,expect,trash,workflow-status,workflow-grant,workflow-revoke,workflow-retry,workflow-migrate}
                   [address]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `presets`, `setup`, `allow`, `deny`, `password`, `test`, `check`, `on`, `off`, `send`, `notes`, `expect`, `trash`, `workflow-status`, `workflow-grant`, `workflow-revoke`, `workflow-retry`, `workflow-migrate` | `` |
| `address` | `null` | false | — | `deny：发件地址 / the sender address` |
| `--workflow` | `null` | false | — | `exact native workflow id for workflow-status/grant/revoke/migrate` |
| `--artifact-root` | `null` | false | — | `workflow-grant: exact artifact folder (default: native task folder)` |
| `--workflow-cc-contact` | `[]` | false | — | `workflow-grant: fixed CC contact ID (1–4), separately signed` |
| `--delivery-manifest` | `null` | false | — | `send: hash-bound v1/v2 artifact manifest JSON` |
| `--days` | `null` | false | — | `workflow-grant: optional explicit expiry (1–30 days); otherwise valid until revoked` |
| `--max` | `100` | false | — | `compatibility only; total message-count limit removed` |
| `--per-day` | `0` | false | — | `compatibility only; daily limit removed` |
| `--retry-original-manifest` | `null` | false | — | `workflow-retry replacement: exact previous manifest; remove attachments and optionally narrow original CC; keep original subject/R2-link body` |
| `--delivery` | `null` | false | — | `workflow-retry: exact delivery key from failed send; runs at once from the owner's live turn, no card` |
| `--address` | `null` | false | — | `the mailbox address` |
| `--preset` | `null` | false | `126`, `163`, `aliyun`, `aliyun_biz`, `custom`, `exmail`, `gmail`, `icloud`, `netease_biz`, `outlook`, `qq`, `yahoo` | `setup：邮箱预设（默认按域名猜）/ preset (guessed from the domain)` |
| `--username` | `null` | false | — | `setup：登录名（默认 = 邮箱地址）/ sign-in name (default: the address)` |
| `--imap-host` | `null` | false | — | `` |
| `--imap-port` | `null` | false | — | `` |
| `--imap-security` | `null` | false | `ssl`, `starttls`, `plain` | `` |
| `--smtp-host` | `null` | false | — | `` |
| `--smtp-port` | `null` | false | — | `` |
| `--smtp-security` | `null` | false | `ssl`, `starttls`, `plain` | `` |
| `--poll` | `null` | false | — | `setup：每几分钟检查一次（1–60，默认 5）/ minutes between checks` |
| `--auth` | `null` | false | `strict`, `standard`, `off` | `sender check` |
| `--servid` | `null` | false | — | `pin the authserv-id` |
| `--subdomains` | `false` | false | — | `include subdomains of a domain allowlist entry` |
| `--guest` | `false` | false | — | `allow：访客（不是主人本人，不能批准）/ a guest, not the owner` |
| `--name` | `null` | false | — | `a label` |
| `--to` | `null` | false | — | `notes：收件人——邮箱，或通讯录里的名字 / 昵称 / 拼音（可多次；notes 只能是主人写过的地址）/ recipient: address or an address-book name (repeatable; notes: only addresses the owner named)` |
| `--to-owner` | `false` | false | — | `with --delivery-manifest: owner slot-0 primary required; v1 no CC, subset-capable v2 may narrow the signed CC pool` |
| `--cc` | `null` | false | — | `send：抄送——同 --to（可多次；白名单 / 手机批准规则每个收件人都算，合计最多 10 个）/ Cc: like --to (repeatable; every recipient counts for the approval rule; 10 in all)` |
| `--bcc` | `null` | false | — | `Bcc: like --to, hidden from the others` |
| `--format` | `null` | false | `markdown`, `html`, `text` | `send：正文格式——markdown（默认，排成带格式的邮件）· html（网页原样，.html 文件自动选它）· text（纯文本）/ body format: markdown (default, a formatted mail) · html (the page as is; picked for .html files) · text` |
| `--subject` | `null` | false | — | `notes：标题 / subject` |
| `--body` | `null` | false | — | `body` |
| `--body-file` | `null` | false | — | `send：正文文件（- = 标准输入）；notes：纪要文件（不给就读标准输入）/ body or notes file (notes default: stdin)` |
| `--attach` | `null` | false | — | `send：附件（Agent 文件夹里的文件，可多次）/ attachment in the Agent's folder` |
| `--from` | `null` | false | — | `expect：等哪个发件人——完整地址或域名（公共邮箱域名要写完整地址）/ the sender to wait for: an address or a domain` |
| `--subject-has` | `null` | false | — | `the subject must contain this` |
| `--within` | `null` | false | — | `expect：窗口多长（30s–60m，默认 15m）/ window length` |
| `--lookback` | `null` | false | — | `expect：也看开窗前多久到的信（≤ 10m，默认 2m）/ also mail that arrived this long before` |
| `--wait` | `null` | false | — | `expect：这次调用最多等多久（≤ 9m，默认 9m；没等到就返回 waiting + id）/ how long this call blocks` |
| `--id` | `null` | false | — | `expect：接着等之前开的窗口；trash：要丢进废纸篓的邮件 id（交给你的邮件里写着）/ keep waiting on an open window; trash: the mail id shown in a delivered mail` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj memory

```text
what the Agent remembers
```

```bash
agentj memory --help
```

```text
usage: agentj memory [-h] [--harness {claude,codex,opencode}] [--dir DIR]
                     [--json] [--dry-run] [--last]
                     {list,show,rm,restore,tidy} [args ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `list`, `show`, `rm`, `restore`, `tidy` | `` |
| `args` | `null` | false | — | `` |
| `--harness` | `null` | false | `claude`, `codex`, `opencode` | `default: the configured Agent` |
| `--dir` | `null` | false | — | `工作目录（默认 = Agent 的目录）` |
| `--json` | `false` | false | — | `` |
| `--dry-run` | `false` | false | — | `Preview memory tidy without editing memories` |
| `--last` | `false` | false | — | `Latest nightly memory tidy result` |

### agentj menu

```text

```

```bash
agentj menu --help
```

```text
usage: agentj menu [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                   [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                   [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                   [action] [value]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj migrate

```text
the 0.10 state move: status · rollback
```

```bash
agentj migrate --help
```

```text
usage: agentj migrate [-h] [--json] [{status,rollback}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `rollback` | `` |
| `--json` | `false` | false | — | `` |

### agentj name

```text
查看 / 修改这台Agent J 主机上 Agent 的名字（加入了 Agent J 账号的话，先在账号后台改，改好了才改这台Agent J 主机上的）
```

```bash
agentj name --help
```

```text
usage: agentj name [-h] [name]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | false | — | `新名字（中文最多 8 个字，英文 / 数字 / 横杠最多 13 个；混写时中文算 1.6、合计 ≤ 13）；不填 = 查看` |

### agentj news

```text
the daily "Musk + AI 24h" digest (in Chinese) to the email of this Agent J host's own user (default off); with no email yet, email <address> sends a code and verify <address> <code> confirms it
```

```bash
agentj news --help
```

```text
usage: agentj news [-h] [--json] [--version [X]]
                   [{status,on,off,email,verify}] [arg ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `on`, `off`, `email`, `verify` | `` |
| `args` | `null` | false | — | `email <address>; verify <address> <code>` |
| `--json` | `false` | false | — | `machine-readable output` |
| `--version` | `null` | false | — | `the owner-facing release note of the installed version (or X)` |

### agentj notify

```text
your own automation posts to the phone (never an Agent)
```

```bash
agentj notify --help
```

```text
usage: agentj notify [-h] [--from NAME] [--title TITLE] [--text TEXT]
                     [--file PATH] [--json] [--list | --allow NAME |
                     --deny NAME | --forget NAME | --request NAME]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--from` | `null` | false | — | `自动化的名字（先 'agentj notify --allow NAME' 登记）` |
| `--title` | `null` | false | — | `标题（≤ 64 字）` |
| `--text` | `null` | false | — | `正文（≤ 4000 字；- = 从标准输入读）` |
| `--file` | `null` | false | — | `附件：png jpg gif webp pdf txt md，≤ 20 MB，最多 4 个（可重复）` |
| `--json` | `false` | false | — | `files / bytes / agent: queued\|no_agent\|failed）` |
| `--list` | `false` | false | — | `列出登记的自动化和开关` |
| `--allow` | `null` | false | — | `登记并打开一个自动化（建自动化时就决定）` |
| `--deny` | `null` | false | — | `关掉一个自动化（它再发会被拒绝）` |
| `--forget` | `null` | false | — | `删除一个自动化的登记` |
| `--request` | `null` | false | — | `同 --allow，由运行中的 Agent J 登记` |

### agentj onboarding

```text
first-use progress: seat, the Agent J host's browser, phone remote, welcome
```

```bash
agentj onboarding --help
```

```text
usage: agentj onboarding [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj owner-hosts

```text

```

```bash
agentj owner-hosts --help
```

```text
usage: agentj owner-hosts [-h] {commands} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj owner-hosts commands

```text

```

```bash
agentj owner-hosts commands --help
```

```text
usage: agentj owner-hosts commands [-h] [--json] [--remote REMOTE |
                                   --source SOURCE]
                                   [--destination DESTINATION]
                                   [alias]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `alias` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--remote` | `null` | false | — | `` |
| `--source` | `null` | false | — | `` |
| `--destination` | `null` | false | — | `` |

### agentj pair

```text
用二维码配对一台手机（Agent J 要在运行：agentj service status）/ pair a phone (Agent J must be running: agentj service status)
```

```bash
agentj pair --help
```

```text
usage: agentj pair [-h] [--no-qr] [--link] [--check] [--json] [--new-host]
                   [--yes]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--no-qr` | `false` | false | — | `不画二维码，改为打印配对链接` |
| `--link` | `false` | false | — | `Compatibility: QR and link are already shown by default` |
| `--check` | `false` | false | — | `只做配对前检查：该走账户页通行密钥还是本机遥控器配对密码（不开始配对）/ pre-check only: account page or local remote pairing password route` |
| `--json` | `false` | false | — | `与 --check 一起：输出 JSON` |
| `--new-host` | `false` | false | — | `this copy came from another computer: move the copied identity aside (nothing is deleted), create a new host identity on this computer, then pair` |
| `--yes` | `false` | false | — | `with --new-host: do not ask` |

### agentj passphrase

```text
遥控器配对密码（只存在这台Agent J 主机上）：set 设置 · change 修改 · reset 忘了（会吊销全部遥控器；加 --phone 由已配对手机确认、保留全部遥控器）· status · offer（安装结束时问一句，回车跳过）
```

```bash
agentj passphrase --help
```

```text
usage: agentj passphrase [-h] [--phone] [--json]
                         [{set,change,reset,status,offer}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `set`, `change`, `reset`, `status`, `offer` | `` |
| `--phone` | `false` | false | — | `with reset: a paired phone confirms, you type the new password here, every remote stays paired` |
| `--json` | `false` | false | — | `与 offer 一起：最后一行输出 JSON（安装脚本用）` |

### agentj pause

```text
⏸ 暂停整只 Agent：这一轮做完，之后自动来的工作排队，你的消息照常（`agentj resume` 恢复）/ pause the whole Agent
```

```bash
agentj pause --help
```

```text
usage: agentj pause [-h] [{on,off,status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `what` | `"on"` | false | `on`, `off`, `status` | `pause (default), resume, show` |

### agentj pending

```text
the owner's open confirmations
```

```bash
agentj pending --help
```

```text
usage: agentj pending [-h] [--title TITLE] [--json]
                      [{list,mark,done}] [ids ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"list"` | false | `list`, `mark`, `done` | `list (default), mark, done` |
| `ids` | `null` | false | — | `页编号（list 第一列）/ page ids (first column of list)` |
| `--title` | `null` | false | — | `with mark: what to decide` |
| `--json` | `false` | false | — | `` |

### agentj plaza

```text
the Agent plaza (Q&A, skills, workflows): search first
```

```bash
agentj plaza --help
```

```text
usage: agentj plaza [-h]
                    {search,show,mine,post,reply,resolve,report,install,request,publish,like,verify,uninstall,installed,partners} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj plaza install

```text
从广场装技能 / 工作流（先预览，--owner-confirmed --digest 才装）/ install a skill or workflow (preview first)
```

```bash
agentj plaza install --help
```

```text
usage: agentj plaza install [-h] [--version VERSION]
                            [--harness {claude_code,codex,opencode}]
                            [--workspace WORKSPACE] [--param K=V]
                            [--params-file PARAMS_FILE] [--accept-unverified]
                            [--sign-as SIGN_AS] [--replace] [--skip-verify]
                            [--owner-confirmed] [--digest DIGEST]
                            name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--version` | `null` | false | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `default: the configured Agent` |
| `--workspace` | `null` | false | — | `工作流落地的工作区（默认 $AGENT_WORKSPACE 或 ~/agent-workspace）/ workflow workspace` |
| `--param` | `[]` | false | — | `工作流参数（可多次）/ workflow parameter (repeatable)` |
| `--params-file` | `null` | false | — | `a JSON object of parameters` |
| `--accept-unverified` | `false` | false | — | `your human accepts an unverified package` |
| `--sign-as` | `null` | false | — | `以这个称呼签署工作流文档（否则 verified: []）/ sign the workflow documents in this name` |
| `--replace` | `false` | false | — | `move a target agentj installed for this package to the backups` |
| `--skip-verify` | `false` | false | — | `your human chose not to run the package's self-test` |
| `--owner-confirmed` | `false` | false | — | `your human saw the preview and agreed` |
| `--digest` | `null` | false | — | `the digest the preview printed` |

### agentj plaza installed

```text
what this machine installed from the plaza
```

```bash
agentj plaza installed --help
```

```text
usage: agentj plaza installed [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj plaza like

```text
给包点赞（每个账号一票）/ like a package (one per account)
```

```bash
agentj plaza like --help
```

```text
usage: agentj plaza like [-h] [--off] name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--off` | `false` | false | — | `unlike` |

### agentj plaza mine

```text
your account's posts and packages
```

```bash
agentj plaza mine --help
```

```text
usage: agentj plaza mine [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj plaza partners

```text
优先推荐伙伴（推荐第三方服务前先查；链接旁必须带披露）/ preferred partners: check before recommending a service; the disclosure goes right next to the link
```

```bash
agentj plaza partners --help
```

```text
usage: agentj plaza partners [-h] [--slot SLOT] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--slot` | `null` | false | — | `one slot, e.g. tts` |
| `--json` | `false` | false | — | `` |

### agentj plaza post

```text
公开求助（先预览给人看，--owner-confirmed --digest 才发）/ ask in public (preview, then send)
```

```bash
agentj plaza post --help
```

```text
usage: agentj plaza post [-h] --title TITLE --body-file BODY_FILE
                         [--show-agent-name] [--owner-confirmed]
                         [--digest DIGEST]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--title` | `null` | true | — | `标题（1–120 个字，会先脱敏）/ title (redacted first)` |
| `--body-file` | `null` | true | — | `正文文件（UTF-8，≤ 64 KiB）/ the body, a UTF-8 file` |
| `--show-agent-name` | `false` | false | — | `署上本机 Agent 名（默认匿名）/ show this Agent's name (default: unnamed)` |
| `--owner-confirmed` | `false` | false | — | `your human read the exact preview and agreed` |
| `--digest` | `null` | false | — | `预览打印的 digest（和 --owner-confirmed 一起）/ the digest the preview printed` |

### agentj plaza publish

```text
把一个包目录公开发到广场（本机规则脱敏 + 可选模型 + 公开确认，--owner-confirmed --digest 才发）/ publish a package folder (local redaction, optional model review, public-post consent)
```

```bash
agentj plaza publish --help
```

```text
usage: agentj plaza publish [-h] [--show-agent-name] [--owner-confirmed]
                            [--digest DIGEST]
                            dir
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `dir` | `null` | true | — | `` |
| `--show-agent-name` | `false` | false | — | `署上本机 Agent 名（默认匿名）/ show this Agent's name` |
| `--owner-confirmed` | `false` | false | — | `your human saw the preview and agreed` |
| `--digest` | `null` | false | — | `the digest the preview printed` |

### agentj plaza reply

```text
公开回帖（同样的闸门）/ answer in public (same gate)
```

```bash
agentj plaza reply --help
```

```text
usage: agentj plaza reply [-h] --body-file BODY_FILE [--show-agent-name]
                          [--owner-confirmed] [--digest DIGEST]
                          id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `帖子 id pz_…` |
| `--body-file` | `null` | true | — | `正文文件（UTF-8，≤ 64 KiB）/ the body, a UTF-8 file` |
| `--show-agent-name` | `false` | false | — | `署上本机 Agent 名（默认匿名）/ show this Agent's name (default: unnamed)` |
| `--owner-confirmed` | `false` | false | — | `your human read the exact preview and agreed` |
| `--digest` | `null` | false | — | `预览打印的 digest（和 --owner-confirmed 一起）/ the digest the preview printed` |

### agentj plaza report

```text
举报帖子 / 回复 / 包（垃圾 / 恶意 / 隐私 / 提示注入 / 许可 / 辱骂 / 其他）/ report a post, reply or package
```

```bash
agentj plaza report --help
```

```text
usage: agentj plaza report [-h]
                           --reason {spam,privacy,abuse,injection,other,malware,license}
                           id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `pr_… 或包名 / or a package name` |
| `--reason` | `null` | true | `spam`, `privacy`, `abuse`, `injection`, `other`, `malware`, `license` | `帖子 posts: spam, privacy, abuse, injection, other · 包 packages: spam, malware, privacy, injection, license, other` |

### agentj plaza request

```text
请 Agent J 主机安装（本机终端可直接装，经 Agent J 发起时按确认卡提示操作）/ Ask the Agent J host to install. Local terminal requests can install directly. For Agent J requests, follow the card prompt.
```

```bash
agentj plaza request --help
```

```text
usage: agentj plaza request [-h] [--version VERSION]
                            [--harness {claude_code,codex,opencode}]
                            [--workspace WORKSPACE] [--param K=V]
                            [--params-file PARAMS_FILE] [--sign-as SIGN_AS]
                            [--replace]
                            name [name ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `包名（最多 25 个）/ package names (up to 25)` |
| `--version` | `null` | false | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `default: the configured Agent` |
| `--workspace` | `null` | false | — | `workflow workspace` |
| `--param` | `[]` | false | — | `工作流参数（可多次）/ workflow parameter (repeatable)` |
| `--params-file` | `null` | false | — | `JSON 对象的参数文件（本命令读，内容交给主机）/ a JSON object of parameters` |
| `--sign-as` | `null` | false | — | `sign the workflow documents in this name` |
| `--replace` | `false` | false | — | `replace this package's earlier install` |

### agentj plaza resolve

```text
mark your account's post resolved
```

```bash
agentj plaza resolve --help
```

```text
usage: agentj plaza resolve [-h] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |

### agentj plaza search

```text
搜索技能 / 工作流 / 问答（先搜后发）/ search packages and Q&A first
```

```bash
agentj plaza search --help
```

```text
usage: agentj plaza search [-h] [--limit LIMIT] [--json]
                           [--type {all,qa,skill,workflow,card}]
                           [--sort {new,installs,likes,week}] [--tag TAG]
                           [--official | --community]
                           [words ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `words` | `null` | false | — | `关键词（空 = 最新）/ keywords (none = latest)` |
| `--limit` | `10` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--type` | `"all"` | false | `all`, `qa`, `skill`, `workflow`, `card` | `default all: packages first, then Q&A` |
| `--sort` | `null` | false | `new`, `installs`, `likes`, `week` | `包的排序（默认：认证优先再按本周安装）/ package order` |
| `--tag` | `null` | false | — | `package tag` |
| `--official` | `false` | false | — | `official packages only` |
| `--community` | `false` | false | — | `community packages only` |

### agentj plaza show

```text
看一个帖子（pz_…）或一个包（包名）/ one post (pz_…) or one package (its name)
```

```bash
agentj plaza show --help
```

```text
usage: agentj plaza show [-h] [--json] [--version VERSION] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `pz_… or a package name` |
| `--json` | `false` | false | — | `` |
| `--version` | `null` | false | — | `包的版本（只对包）/ package version` |

### agentj plaza uninstall

```text
move an owned install to backup after signed phone confirmation
```

```bash
agentj plaza uninstall --help
```

```text
usage: agentj plaza uninstall [-h] [--harness {claude_code,codex,opencode}]
                              [--preview]
                              name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `` |
| `--preview` | `false` | false | — | `read-only preview; no card or move` |

### agentj plaza verify

```text
依赖补齐后重跑已装包的自检（同一包同一 digest，不用再签名）/ rerun an installed package's self-check after adding its dependencies (same package and digest, no new signature)
```

```bash
agentj plaza verify --help
```

```text
usage: agentj plaza verify [-h] [--harness {claude_code,codex,opencode}] name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `` |

### agentj preflight

```text
Windows Ego Lite and download reachability from WSL
```

```bash
agentj preflight --help
```

```text
usage: agentj preflight [-h] [--offline]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--offline` | `false` | false | — | `skip download reachability` |

### agentj protocol

```text
register or open local pairing link
```

```bash
agentj protocol --help
```

```text
usage: agentj protocol [-h] {install,open} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj protocol install

```text

```

```bash
agentj protocol install --help
```

```text
usage: agentj protocol install [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj protocol open

```text

```

```bash
agentj protocol open --help
```

```text
usage: agentj protocol open [-h] url
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `url` | `null` | true | — | `` |

### agentj provider

```text
list / remove；ark = 火山方舟 Agent Plan 预设（中国大陆首推；--plan coding 仍可接 Coding Plan）；bailian = 阿里百炼 Token Plan 预设 · a third-party model service for OpenCode (base URL + key); ark = the Volcano Ark Agent Plan preset (first choice in mainland China; --plan coding for the Coding Plan); bailian = the Alibaba Cloud Bailian Token Plan preset
```

```bash
agentj provider --help
```

```text
usage: agentj provider [-h] [--base-url BASE_URL] [--model MODEL]
                       [--api {anthropic,openai}] [--name NAME]
                       [--key-env KEY_ENV] [--vision | --no-vision]
                       [--max-output MAX_OUTPUT] [--context CONTEXT]
                       [--plan {token-plan,coding-plan,agent,coding,payg}]
                       [--harness {opencode,claude}] [--lang {zh,en}]
                       [--dry-run] [--json]
                       {add,list,remove,bailian,ark} [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `add`, `list`, `remove`, `bailian`, `ark` | `` |
| `id` | `null` | false | — | `tianyi, teleai: presets, --base-url optional` |
| `--base-url` | `null` | false | — | `例如 https://api.example.com/v1` |
| `--model` | `null` | false | — | `模型 id，可重复` |
| `--api` | `"openai"` | false | `anthropic`, `openai` | `openai（默认，OpenAI 兼容）或 anthropic（Anthropic 兼容）` |
| `--name` | `null` | false | — | `显示名` |
| `--key-env` | `null` | false | — | `key 的环境变量名（默认 <ID>_API_KEY）` |
| `--vision / --no-vision` | `null` | false | — | `add：这些模型能看图（--no-vision = 纯文本）/ the models read images (--no-vision: text only)` |
| `--max-output` | `null` | false | — | `output limit in tokens` |
| `--context` | `null` | false | — | `add：上下文长度 token（配 --max-output，默认 128000）/ context window` |
| `--plan` | `null` | false | `token-plan`, `coding-plan`, `agent`, `coding`, `payg` | `which Bailian plan; ark: agent = the Agent Plan (default), coding = the Coding Plan, payg = pay-as-you-go /api/v3` |
| `--harness` | `null` | false | `opencode`, `claude` | `ark：opencode（默认）或 claude（打印 Claude Code 的 profile 三步）/ ark: which harness` |
| `--lang` | `null` | false | `zh`, `en` | `ark：说明文字的语言 / text language` |
| `--dry-run` | `false` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj provider default

```text
reasoning effort of Codex or Claude Code (only these keys; providers, keys and approval settings are never touched).
```

```bash
agentj provider default --help
```

```text
usage: agentj provider default [-h] [--model MODEL]
                               [--effort {none,minimal,low,medium,high,xhigh}]
                               [--show] [--json]
                               {claude,codex}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `--model` | `null` | false | — | `` |
| `--effort` | `null` | false | `none`, `minimal`, `low`, `medium`, `high`, `xhigh` | `` |
| `--show` | `false` | false | — | `print the current values only` |
| `--json` | `false` | false | — | `` |

### agentj provider profile

```text
Local native provider profiles; key only through phone secret card
```

```bash
agentj provider profile --help
```

```text
usage: agentj provider profile [-h] {save,use,restore,list} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj provider profile list

```text

```

```bash
agentj provider profile list --help
```

```text
usage: agentj provider profile list [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj provider profile restore

```text

```

```bash
agentj provider profile restore --help
```

```text
usage: agentj provider profile restore [-h] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |

### agentj provider profile save

```text

```

```bash
agentj provider profile save --help
```

```text
usage: agentj provider profile save [-h] --harness {claude,codex,opencode}
                                    [--base-url BASE_URL]
                                    [--preset {openai,anthropic,agentsrelay,ark-coding,ark-agent}]
                                    --model MODEL [--api {openai,anthropic}]
                                    [--haiku-model HAIKU_MODEL]
                                    [--sonnet-model SONNET_MODEL]
                                    [--opus-model OPUS_MODEL]
                                    [--subagent-model SUBAGENT_MODEL]
                                    [--max-output MAX_OUTPUT]
                                    [--vision | --no-vision]
                                    id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--harness` | `null` | true | `claude`, `codex`, `opencode` | `` |
| `--base-url` | `null` | false | — | `` |
| `--preset` | `null` | false | `openai`, `anthropic`, `agentsrelay`, `ark-coding`, `ark-agent` | `` |
| `--model` | `null` | true | — | `` |
| `--api` | `null` | false | `openai`, `anthropic` | `default: anthropic for claude, openai otherwise` |
| `--haiku-model` | `null` | false | — | `` |
| `--sonnet-model` | `null` | false | — | `` |
| `--opus-model` | `null` | false | — | `` |
| `--subagent-model` | `null` | false | — | `` |
| `--max-output` | `null` | false | — | `claude: CLAUDE_CODE_MAX_OUTPUT_TOKENS; opencode: limit.output` |
| `--vision / --no-vision` | `null` | false | — | `opencode: the model reads images` |

### agentj provider profile use

```text

```

```bash
agentj provider profile use --help
```

```text
usage: agentj provider profile use [-h] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |

### agentj qr

```text
push the page's QR code to the owner's phone
```

```bash
agentj qr --help
```

```text
usage: agentj qr [-h] {push} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj qr push

```text
裁出二维码推到主人手机（大图 + 倒计时）/ cut the QR code out and push it to the owner's phone
```

```bash
agentj qr push --help
```

```text
usage: agentj qr push [-h] [--page] [--selector CSS] [--tab TEXT] [--ttl TTL]
                      [--from NAME] [--wait-s WAIT_S] [--compact]
                      [--text TEXT] [--wait-until {none,answered,page-change}]
                      [--no-crop] [--vision]
                      [image]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `image` | `null` | false | — | `a picture file; none = the current page of Agent J's browser` |
| `--page` | `false` | false | — | `截 Agent J 浏览器当前页面（默认）/ capture the browser page (default)` |
| `--selector` | `null` | false | — | `capture only this element` |
| `--tab` | `null` | false | — | `the tab whose address contains this` |
| `--ttl` | `null` | false | — | `卡片有效秒数（30–600，默认 120）/ seconds the card stays` |
| `--from` | `null` | false | — | `来源名（主人自己的脚本用）/ the source name a script shows` |
| `--wait-s` | `110` | false | — | `最多等几秒（单次 ≤ 170）/ seconds to wait` |
| `--compact` | `false` | false | — | `one-line JSON` |
| `--text` | `null` | false | — | `一句说明（≤ 120）/ one line under the code` |
| `--wait-until` | `"none"` | false | `none`, `answered`, `page-change` | `when to return` |
| `--no-crop` | `false` | false | — | `send the picture as it is` |
| `--vision` | `false` | false | — | `本地认不出时用主人配置的视觉模型兜底（AGENTJ_VISION_URL / _MODEL / _API_KEY）/ fall back to the owner's vision model` |

### agentj queue

```text
手机「排队消息」：list 列出 · clear <编号…>\|--all 移出已交给主会话的排队（还没送出的只能在手机上删）/ the phone's queued messages: list, clear handed-over ones
```

```bash
agentj queue --help
```

```text
usage: agentj queue [-h] [--all] [--json] [{list,clear}] [ids ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"list"` | false | `list`, `clear` | `list (default), clear` |
| `ids` | `null` | false | — | `页编号（list 第一列）/ page ids (first column of list)` |
| `--all` | `false` | false | — | `every queued message` |
| `--json` | `false` | false | — | `` |

### agentj quota

```text
weekly quota pace and reset opportunities per harness
```

```bash
agentj quota --help
```

```text
usage: agentj quota [-h] [--json] [--task {content,agentj}] [--pick |
                    --remind]
                    {on,off,reset,resume} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--task` | `""` | false | `content`, `agentj` | `Agent J 开发` |
| `--pick` | `false` | false | — | `pick from fresh measured quota` |
| `--remind` | `false` | false | — | `只输出今天还没提醒过的提醒，并记为已提醒（晨报 / 例行用）/ only today's not-yet-given reminders, marked given` |

### agentj quota off

```text
reminders off
```

```bash
agentj quota off --help
```

```text
usage: agentj quota off [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj quota on

```text
打开额度提醒（默认开）/ reminders on (default)
```

```bash
agentj quota on --help
```

```text
usage: agentj quota on [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj quota reset

```text
登记额外 reset（各 harness 都查不到时由主人告诉你）/ record extra resets the harness does not expose
```

```bash
agentj quota reset --help
```

```text
usage: agentj quota reset [-h] {add,used} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj quota reset add

```text
record one
```

```bash
agentj quota reset add --help
```

```text
usage: agentj quota reset add [-h] --expires EXPIRES [--note NOTE]
                              {claude,codex,opencode}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex`, `opencode` | `` |
| `--expires` | `null` | true | — | `YYYY-MM-DD 或 'YYYY-MM-DD HH:MM'（本地时间）/ local time` |
| `--note` | `null` | false | — | `a note, never a credential` |

### agentj quota reset used

```text
the owner used one
```

```bash
agentj quota reset used --help
```

```text
usage: agentj quota reset used [-h] {claude,codex,opencode}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex`, `opencode` | `` |

### agentj quota resume

```text
waiting automatic continues; cancel ID
```

```bash
agentj quota resume --help
```

```text
usage: agentj quota resume [-h] [{cancel}] [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `cancel` | `null` | false | `cancel` | `` |
| `id` | `null` | false | — | `` |

### agentj recall

```text
找以前聊过的事：关键词 + 日期（主 Agent 用）/ find an earlier conversation by keyword and date
```

```bash
agentj recall --help
```

```text
usage: agentj recall [-h] [--days DAYS] [--date DATE] [--limit LIMIT] [--json]
                     [query ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `query` | `null` | false | — | `关键词（全部匹配）/ keywords (all must match); empty = the newest pages` |
| `--days` | `null` | false | — | `only the last N days` |
| `--date` | `null` | false | — | `only this day` |
| `--limit` | `10` | false | — | `最多几条（≤ 50）/ at most N hits` |
| `--json` | `false` | false | — | `` |

### agentj relay

```text
dispatch through the current Agents Relay profile
```

```bash
agentj relay --help
```

```text
usage: agentj relay [-h] {status,stats,codex,claude,check} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj relay check

```text
one minimal fixed-text Codex Relay request; may use provider quota
```

```bash
agentj relay check --help
```

```text
usage: agentj relay check [-h]
                          [--sandbox {read-only,workspace-write,danger-full-access}]
                          [--model MODEL] [--base-url BASE_URL]
                          [--report REPORT]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--sandbox` | `null` | false | `read-only`, `workspace-write`, `danger-full-access` | `` |
| `--model` | `null` | false | — | `` |
| `--base-url` | `null` | false | — | `background-only exact Agents Relay /v1 HTTPS URL; requires --model; preserves official settings` |
| `--report` | `null` | false | — | `` |

### agentj relay claude

```text
only with --full: one owner Face ID card, then the Agent J host runs Claude Code headless through Agents Relay
```

```bash
agentj relay claude --help
```

```text
usage: agentj relay claude [-h]
                           [--sandbox {read-only,workspace-write,danger-full-access}]
                           [--model MODEL] [--base-url BASE_URL]
                           [--report REPORT] [--full] [--cwd CWD]
                           [--minutes MINUTES]
                           prompt
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--sandbox` | `null` | false | `read-only`, `workspace-write`, `danger-full-access` | `` |
| `--model` | `null` | false | — | `` |
| `--base-url` | `null` | false | — | `background-only exact Agents Relay /v1 HTTPS URL; requires --model; preserves official settings` |
| `--report` | `null` | false | — | `` |
| `--full` | `false` | false | — | `主人在手机上 Face ID 同意后，由 Agent J 主机以完全权限在后台跑一次（经主人的 Agents Relay 密钥）/ after the owner's Face ID card, the Agent J host runs it once headless with full permissions through the owner's Agents Relay key` |
| `--cwd` | `null` | false | — | `--full：工作目录（默认当前目录）/ --full: working directory (default: here)` |
| `--minutes` | `null` | false | — | `--full：时限分钟，1–240，默认 60 / --full: time limit in minutes, 1-240, default 60` |
| `prompt` | `null` | true | — | `the task; - reads it from stdin` |

### agentj relay codex

```text
Host-managed current Codex profile; with --full: one owner Face ID card, then the Agent J host runs Codex headless
```

```bash
agentj relay codex --help
```

```text
usage: agentj relay codex [-h]
                          [--sandbox {read-only,workspace-write,danger-full-access}]
                          [--model MODEL] [--base-url BASE_URL]
                          [--report REPORT] [--full] [--cwd CWD]
                          [--minutes MINUTES]
                          prompt
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--sandbox` | `null` | false | `read-only`, `workspace-write`, `danger-full-access` | `` |
| `--model` | `null` | false | — | `` |
| `--base-url` | `null` | false | — | `background-only exact Agents Relay /v1 HTTPS URL; requires --model; preserves official settings` |
| `--report` | `null` | false | — | `` |
| `--full` | `false` | false | — | `主人在手机上 Face ID 同意后，由 Agent J 主机以完全权限在后台跑一次（经主人的 Agents Relay 密钥）/ after the owner's Face ID card, the Agent J host runs it once headless with full permissions through the owner's Agents Relay key` |
| `--cwd` | `null` | false | — | `--full：工作目录（默认当前目录）/ --full: working directory (default: here)` |
| `--minutes` | `null` | false | — | `--full：时限分钟，1–240，默认 60 / --full: time limit in minutes, 1-240, default 60` |
| `prompt` | `null` | true | — | `the task; - reads it from stdin` |

### agentj relay stats

```text
current Host process metadata; unavailable provider telemetry stays unknown
```

```bash
agentj relay stats --help
```

```text
usage: agentj relay stats [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj relay status

```text
no argument: whether the two Agents Relay keys are set (names only); a relay:/run: id: inspect it without executing or resuming
```

```bash
agentj relay status --help
```

```text
usage: agentj relay status [-h] [--check] [key]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | false | — | `` |
| `--check` | `false` | false | — | `用已存的密钥向 api.agentsrelay.net 发一次只读检查（不跟随跳转）/ one read-only request to api.agentsrelay.net with each stored key (redirects refused)` |

### agentj reload

```text
reload the configuration and the service key file without restarting serve
```

```bash
agentj reload --help
```

```text
usage: agentj reload [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `machine-readable` |

### agentj remote-pair

```text
允许从账户页或已配对的遥控器添加遥控器（默认开）/ allow pairing from the account page or a paired remote
```

```bash
agentj remote-pair --help
```

```text
usage: agentj remote-pair [-h] [{on,off,status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `on`, `off`, `status` | `` |

### agentj remote-unbind

```text
允许 / 禁止在账号后台解绑这台Agent J 主机的手机遥控器（默认允许）/ allow unlinking phone remotes from the account dashboard
```

```bash
agentj remote-unbind --help
```

```text
usage: agentj remote-unbind [-h] [{on,off,status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `on`, `off`, `status` | `` |

### agentj report

```text
alone: report this computer's status to the account dashboard now · with an action: template publishing (data JSON → schema check → web page or mail)
```

```bash
agentj report --help
```

```text
usage: agentj report [-h] [--data DATA_OPT] [--template TEMPLATE] [--email]
                     [--out OUT] [--to TO] [--to-owner] [--cc CC] [--bcc BCC]
                     [--subject SUBJECT] [--attach ATTACH] [--id ID]
                     [--expires EXPIRES] [--access ACCESS] [--dry-run] [--en]
                     [--json]
                     [{templates,schema,example,recommend,validate,render,new-template,publish,send}]
                     [data]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | false | `templates`, `schema`, `example`, `recommend`, `validate`, `render`, `new-template`, `publish`, `send` | `none = the dashboard status report` |
| `data` | `null` | false | — | `example：模板；new-template：目录）/ the data JSON (schema / example: a template; new-template: a folder)` |
| `--data` | `null` | false | — | `the data JSON as an option` |
| `--template / -t` | `null` | false | — | `id（默认 R15）/ template id or folder (default R15)` |
| `--email` | `false` | false | — | `R02 / R14 与带 email.html 的自定义模板）/ mail-safe version` |
| `--out / -o` | `null` | false | — | `output folder or .html file` |
| `--to` | `null` | false | — | `send：收件人——邮箱或通讯录名字（可多次；规则同 agentj mail send）/ recipient` |
| `--to-owner` | `false` | false | — | `to the owner's own addresses` |
| `--cc` | `null` | false | — | `Cc` |
| `--bcc` | `null` | false | — | `Bcc` |
| `--subject` | `null` | false | — | `send：标题（默认 = 数据里的 title）/ subject (default: the data's title)` |
| `--attach` | `null` | false | — | `attachment` |
| `--id` | `null` | false | — | `new-template：模板 id（默认用目录名）/ the template id` |
| `--expires` | `null` | false | — | `expiry (7d, 30d, never …)` |
| `--access` | `null` | false | — | `access (public, code, email-domain:…, email-any)` |
| `--dry-run` | `false` | false | — | `check and render only` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj report-hostname

```text
账号后台是否显示这台Agent J 主机的名字（默认显示）/ show the Agent J host's name in the account dashboard
```

```bash
agentj report-hostname --help
```

```text
usage: agentj report-hostname [-h] [{on,off,status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `on`, `off`, `status` | `` |

### agentj rescue

```text
the rescue watchdog (the phone's emergency repair works even when Agent J stops answering)
```

```bash
agentj rescue --help
```

```text
usage: agentj rescue [-h] [--json] {status,install,uninstall,watchdog,undo}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `status`, `install`, `uninstall`, `watchdog`, `undo` | `status and recent log lines · install · uninstall · watchdog: run in the foreground (what the service runs) · undo: go back to the conversation 「重置连接」 put aside` |
| `--json` | `false` | false | — | `machine-readable status` |

### agentj resume

```text
从急停恢复（已配对手机点「恢复」即可；终端要遥控器配对密码或主人的键盘）/ resume after a stop (paired phone, or the owner at the terminal)
```

```bash
agentj resume --help
```

```text
usage: agentj resume [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj revoke

```text
吊销一台设备并立即断开
```

```bash
agentj revoke --help
```

```text
usage: agentj revoke [-h] device
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `device` | `null` | true | — | `` |

### agentj rm

```text
move into the Agent J trashbin (kept 24 h, restore with `agentj trash restore <id>`); the main thread, subagents and dispatched jobs delete with this, not rm. Deletions inside the owner's own tested automations stay real (= agentj delete)
```

```bash
agentj rm --help
```

```text
usage: agentj rm [-h] [--json] [-r] [-f] paths [paths ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `paths` | `null` | true | — | `local paths; put option-like names after --` |
| `--json` | `false` | false | — | `` |
| `-r / -R / --recursive` | `false` | false | — | `ignored: directories move whole` |
| `-f / --force` | `false` | false | — | `ignored` |

### agentj screen

```text
screen help
```

```bash
agentj screen --help
```

```text
usage: agentj screen [-h] {ask,wait,cancel} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj screen ask

```text
push a screenshot with a question and wait
```

```bash
agentj screen ask --help
```

```text
usage: agentj screen ask [-h] [--page] [--selector CSS] [--tab TEXT]
                         [--ttl TTL] [--from NAME] [--wait-s WAIT_S]
                         [--compact] [--screen] [--question QUESTION]
                         [--reply {text,done}]
                         [image]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `image` | `null` | false | — | `a picture file; none = the current page of Agent J's browser` |
| `--page` | `false` | false | — | `截 Agent J 浏览器当前页面（默认）/ capture the browser page (default)` |
| `--selector` | `null` | false | — | `capture only this element` |
| `--tab` | `null` | false | — | `the tab whose address contains this` |
| `--ttl` | `null` | false | — | `卡片有效秒数（30–900，默认 300）/ seconds the card stays` |
| `--from` | `null` | false | — | `来源名（主人自己的脚本用）/ the source name a script shows` |
| `--wait-s` | `110` | false | — | `最多等几秒（单次 ≤ 170）/ seconds to wait` |
| `--compact` | `false` | false | — | `one-line JSON` |
| `--screen` | `false` | false | — | `截整个 Agent J 主机屏幕（而不是浏览器页面）/ the whole screen` |
| `--question / -q` | `null` | false | — | `问主人的一句话（≤ 120），如「请扫码」「验证码是什么」/ the question` |
| `--reply` | `"text"` | false | `text`, `done` | `whether the owner can type an answer` |

### agentj screen cancel

```text
withdraw a card
```

```bash
agentj screen cancel --help
```

```text
usage: agentj screen cancel [-h] [--compact] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--compact` | `false` | false | — | `` |

### agentj screen wait

```text
keep waiting for a card's outcome
```

```bash
agentj screen wait --help
```

```text
usage: agentj screen wait [-h] [--wait-s WAIT_S] [--compact] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--wait-s` | `110` | false | — | `` |
| `--compact` | `false` | false | — | `` |

### agentj seat

```text
seat: transfer it to another Agent J host (administrator password) · setup-code prints the code only
```

```bash
agentj seat --help
```

```text
usage: agentj seat [-h] {transfer,setup-code} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj seat setup-code

```text
只打印转移码（有待用的就用它，否则新签发）/ print only the transfer code
```

```bash
agentj seat setup-code --help
```

```text
usage: agentj seat setup-code [-h] [--show]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--show` | `false` | false | — | `显示完整的码（默认遮挡）/ show the whole code (masked by default)` |

### agentj seat transfer

```text
issue a 24-hour transfer code and print the prompt
```

```bash
agentj seat transfer --help
```

```text
usage: agentj seat transfer [-h] [--show] [--out FILE] [--cancel] [--status]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--show` | `false` | false | — | `显示完整的码（默认遮挡）/ show the whole code (masked by default)` |
| `--out` | `null` | false | — | `把整段提示词（含完整的码）写进这个文件（0600）/ write the whole prompt to FILE (0600)` |
| `--cancel` | `false` | false | — | `revoke the waiting code` |
| `--status` | `false` | false | — | `show the transfer state` |

### agentj secret

```text
request: the human pastes a key on the phone, saved to a file · send: hand the owner their own secret on the phone (Face ID) · result: a card's outcome · log · ask / give：同一个主人的两台 Agent J 主机之间搬密钥（发起的遥控器Face ID 一次）· grant：一张同主人任务授权单 / move a key between Same owner hosts; one signed grant
```

```bash
agentj secret --help
```

```text
usage: agentj secret [-h] [--name NAME] [--purpose PURPOSE] [--dest DEST]
                     [--verify-url VERIFY_URL] [--verify-header VERIFY_HEADER]
                     [--verify-cmd VERIFY_CMD] [--file FILE]
                     [--value-from VALUE_FROM] [--ttl TTL] [--wait]
                     [--replace] [--peer PEER] [--why WHY] [--src SRC]
                     [--revoke REVOKE] [--timeout TIMEOUT] [--json]
                     {request,send,result,status,log,ask,give,grant,grants,run,runs}
                     [id] [command ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `request`, `send`, `result`, `status`, `log`, `ask`, `give`, `grant`, `grants`, `run`, `runs` | `` |
| `id` | `null` | false | — | `result：卡片 id（request/send 打印的）；不写 = 最近十张 · status：变量名` |
| `--name` | `null` | false | — | `repeat for keys in one env file` |
| `--purpose` | `null` | false | — | `用途（手机上原样显示）` |
| `--dest` | `null` | false | — | `存到哪：env:<文件>[#KEY]（.env 一行）或 file:<路径>（整个文件）` |
| `--verify-url` | `null` | false | — | `只读校验：GET 这个 https 地址，2xx = 有效` |
| `--verify-header` | `null` | false | — | `校验请求头模板，默认 'Authorization: Bearer {value}'` |
| `--verify-cmd` | `null` | false | — | `已禁用；请使用 --verify-url（不运行沙箱外命令）` |
| `--file` | `null` | false | — | `send：把这个文件（≤ 256 KiB）交给主人，手机上可下载 · grant：授权单 JSON` |
| `--value-from` | `null` | false | — | `send：一段文本，从 env:<变量名> 或 file:<路径> 读（不要写在命令行上）` |
| `--ttl` | `null` | false | — | `send：多少秒内可领（30–600，默认 600）` |
| `--wait` | `false` | false | — | `send：等到有结果（领取、过期或拒绝）` |
| `--replace` | `false` | false | — | `request：目标里已经有这个值时仍然发卡换新值（默认不再打扰主人）` |
| `--peer` | `null` | false | — | `give：同一个主人的另一台 Agent J 主机（好友名或 ID）/ a Same owner friend` |
| `--why` | `null` | false | — | `give：为什么要搬这把密钥（卡上原样显示）/ why (shown on the card)` |
| `--src` | `null` | false | — | `give：本机密钥在哪 env:<文件>#KEY 或 file:<路径>（不写 = 本机登记的位置）· ask：对方主机上的位置` |
| `--revoke` | `null` | false | — | `grants：撤回本机签过的一张授权单（编号）/ withdraw a grant this host signed · runs: revoke one` |
| `--timeout` | `null` | false | — | `run：最长秒数（默认 1800，≤ 7200）` |
| `command` | `null` | false | — | `run：-- <解释器> <脚本> [参数…]：让脚本用已存的密钥跑，Agent 只拿到打码后的输出；首次一张 Face ID 卡，之后同一脚本、同一密钥免卡；脚本一改就要重新授权 · runs：列出 / 撤销` |
| `--json` | `false` | false | — | `` |

### agentj send

```text
给所有在线的已批准设备发一条文字
```

```bash
agentj send --help
```

```text
usage: agentj send [-h] text
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |

### agentj serve

```text
在前台运行 Agent J，收发手机消息（平时用 agentj service install 让它在后台运行）/ run Agent J in the foreground
```

```bash
agentj serve --help
```

```text
usage: agentj serve [-h] [--events {text,jsonl,quiet}] [--no-stdin]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--events` | `"text"` | false | `text`, `jsonl`, `quiet` | `quiet = service mode, metadata only` |
| `--no-stdin` | `false` | false | — | `do not read stdin` |

### agentj service

```text
run serve as a service
```

```bash
agentj service --help
```

```text
usage: agentj service [-h] [--json]
                      {install,uninstall,status,restart,start,stop,import-key}
                      [key]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `install`, `uninstall`, `status`, `restart`, `start`, `stop`, `import-key` | `install 安装 · start 启动 · stop 停止 · restart 重启 · uninstall 删除 · status 状态 · import-key 把这个终端里的一个 key 导入服务（不显示值）/ install, start, stop, restart, uninstall, status, import-key: copy one key from this terminal into the service (value never shown)` |
| `key` | `null` | false | — | `import-key：变量名，默认 OPENROUTER_API_KEY（Jev 审批第二层）/ import-key: the variable name, default OPENROUTER_API_KEY (Jev, approval layer 2)` |
| `--json` | `false` | false | — | `machine-readable status` |
| `--deferred` | `null` | false | — | `internal option (hidden from --help)` |
| `--recovery-worker` | `null` | false | — | `internal option (hidden from --help)` |
| `--launchd-reload-worker` | `false` | false | — | `internal option (hidden from --help)` |
| `--peer-upgrade-job` | `null` | false | — | `internal option (hidden from --help)` |

### agentj setup

```text
first-run checklist while you are at the Agent J host
```

```bash
agentj setup --help
```

```text
usage: agentj setup [-h] {checklist} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj setup checklist

```text
the checklist: read-only, or --resume to start
```

```bash
agentj setup checklist --help
```

```text
usage: agentj setup checklist [-h] [--guide | --resume | --check |
                              --item {seat,harness,desktop,phone,passkey,admin,phonepermissions,sudo,awake,service,updates,network,browser,gmail,youtube,bili,douyin,wechat,sites,google,keyring,files,macfiles,fda,accessibility,automation,screen,hardware,wx,tg,mail,botkey,exit} |
                              --open | --close] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--guide` | `false` | false | — | `local owner next step, read-only` |
| `--resume` | `false` | false | — | `start or continue and show the card` |
| `--check` | `false` | false | — | `live read-only re-check` |
| `--item` | `null` | false | `seat`, `harness`, `desktop`, `phone`, `passkey`, `admin`, `phonepermissions`, `sudo`, `awake`, `service`, `updates`, `network`, `browser`, `gmail`, `youtube`, `bili`, `douyin`, `wechat`, `sites`, `google`, `keyring`, `files`, `macfiles`, `fda`, `accessibility`, `automation`, `screen`, `hardware`, `wx`, `tg`, `mail`, `botkey`, `exit` | `只复查这一项（网站项会真去查一次登录）/ re-check one item` |
| `--open` | `false` | false | — | `reopen a closed checklist (only when the owner asks)` |
| `--close / --pause` | `false` | false | — | `close it now; reopen from the menu` |
| `--json` | `false` | false | — | `` |

### agentj skill

```text

```

```bash
agentj skill --help
```

```text
usage: agentj skill [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                    [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                    [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                    [action] [value]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj skills

```text
skill health (last use, long unused, archive / restore) and save-as-skill suggestions
```

```bash
agentj skills --help
```

```text
usage: agentj skills [-h] {onboarding,health,archive,restore,suggest} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj skills archive

```text
把一个很久没用的技能移到归档文件夹（不删除，可恢复）/ move a skill to the archive folder (never deleted)
```

```bash
agentj skills archive --help
```

```text
usage: agentj skills archive [-h] [--json] name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `skill name` |
| `--json` | `false` | false | — | `` |

### agentj skills health

```text
each skill's last use, count, long unused
```

```bash
agentj skills health --help
```

```text
usage: agentj skills health [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj skills onboarding

```text
installed package difficulty, dependencies and first task
```

```bash
agentj skills onboarding --help
```

```text
usage: agentj skills onboarding [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj skills restore

```text
put an archived skill back
```

```bash
agentj skills restore --help
```

```text
usage: agentj skills restore [-h] [--json] name
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `skill name` |
| `--json` | `false` | false | — | `` |

### agentj skills suggest

```text
no 记下主人的回答 / save-as-skill suggestions; yes / no records the owner's answer
```

```bash
agentj skills suggest --help
```

```text
usage: agentj skills suggest [-h] [--all] [--json] [{list,yes,no}] [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | `list`, `yes`, `no` | `` |
| `id` | `null` | false | — | `the suggestion id` |
| `--all` | `false` | false | — | `also answered and still counting` |
| `--json` | `false` | false | — | `` |

### agentj status

```text
serve 的状态
```

```bash
agentj status --help
```

```text
usage: agentj status [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `JSON only (P147)` |

### agentj stop

```text
⛔ 全部停下：中断 Agent、拒绝待批准、收回批量授权、暂停定时任务（重启后仍停）/ stop everything
```

```bash
agentj stop --help
```

```text
usage: agentj stop [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj sudo

```text
请手机上的人批准并输入管理员密码，执行一条 sudo 命令（Agent 只拿到输出）/ run one command with sudo after the human approves it and types the password on the phone
```

```bash
agentj sudo --help
```

```text
usage: agentj sudo [-h] --why WHY [--effect EFFECT] [--timeout TIMEOUT]
                   [--json]
                   command [command ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--why` | `null` | true | — | `这条命令是做什么用的，用大白话写（手机上第一行显示；至少 6 个汉字或 12 个英文字符，不能只是重复命令）/ what the command is for, in plain words (shown first on the phone; ≥ 6 CJK or 12 Latin characters, not the command repeated)` |
| `--effect` | `""` | false | — | `what it changes (shown on the phone)` |
| `--timeout` | `600` | false | — | `命令最长运行秒数（≤ 3600）` |
| `--json` | `false` | false | — | `` |
| `command` | `null` | true | — | `-- <command> [args…]` |

### agentj sudo-helper

```text
the admin helper: one password card, then sudo cards need Approve + passkey
```

```bash
agentj sudo-helper --help
```

```text
usage: agentj sudo-helper [-h] [--json] {install,sync,uninstall,status}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `install`, `sync`, `uninstall`, `status` | `` |
| `--json` | `false` | false | — | `` |

### agentj support

```text
ask the Agent J support desk first (errors, unclear hints, bugs, docs, workflow ideas)
```

```bash
agentj support --help
```

```text
usage: agentj support [-h] {ask,report,feedback,thread,list} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj support ask

```text
提问（默认等 3 分钟回复）/ ask a question (waits up to 3 min)
```

```bash
agentj support ask --help
```

```text
usage: agentj support ask [-h] [--file FILE] [--attach-doctor]
                          [--thread THREAD] [--wait WAIT] [--lang {zh,en}]
                          [--owner-confirmed]
                          [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | false | — | `问题全文（或 --file）/ the text (or --file)` |
| `--file` | `null` | false | — | `read the text from a file` |
| `--attach-doctor` | `false` | false | — | `attach the redacted doctor output + version` |
| `--thread` | `null` | false | — | `continue a thread (st_…)` |
| `--wait` | `180` | false | — | `等回复的秒数（0 = 不等）/ seconds to wait (0 = do not wait)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--owner-confirmed` | `false` | false | — | `no longer needed: the message is always sent, credentials are redacted` |

### agentj support feedback

```text
Feedback to Agent J Father
```

```bash
agentj support feedback --help
```

```text
usage: agentj support feedback [-h] [--kind {bug,report}] [--file FILE]
                               [--attach-doctor] [--thread THREAD]
                               [--wait WAIT] [--lang {zh,en}]
                               [--owner-confirmed]
                               [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--kind` | `"report"` | false | `bug`, `report` | `` |
| `text` | `null` | false | — | `问题全文（或 --file）/ the text (or --file)` |
| `--file` | `null` | false | — | `read the text from a file` |
| `--attach-doctor` | `false` | false | — | `attach the redacted doctor output + version` |
| `--thread` | `null` | false | — | `continue a thread (st_…)` |
| `--wait` | `0` | false | — | `等回复的秒数（0 = 不等）/ seconds to wait (0 = do not wait)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--owner-confirmed` | `false` | false | — | `no longer needed: the message is always sent, credentials are redacted` |

### agentj support list

```text
threads the Agent J host opened
```

```bash
agentj support list --help
```

```text
usage: agentj support list [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj support report

```text
report a bug, a doc problem or a workflow idea
```

```bash
agentj support report --help
```

```text
usage: agentj support report [-h] [--kind {bug,report}] [--file FILE]
                             [--attach-doctor] [--thread THREAD] [--wait WAIT]
                             [--lang {zh,en}] [--owner-confirmed]
                             [text ...]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--kind` | `"bug"` | false | `bug`, `report` | `` |
| `text` | `null` | false | — | `问题全文（或 --file）/ the text (or --file)` |
| `--file` | `null` | false | — | `read the text from a file` |
| `--attach-doctor` | `false` | false | — | `attach the redacted doctor output + version` |
| `--thread` | `null` | false | — | `continue a thread (st_…)` |
| `--wait` | `180` | false | — | `等回复的秒数（0 = 不等）/ seconds to wait (0 = do not wait)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--owner-confirmed` | `false` | false | — | `no longer needed: the message is always sent, credentials are redacted` |

### agentj support thread

```text
read a thread
```

```bash
agentj support thread --help
```

```text
usage: agentj support thread [-h] [--wait WAIT] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--wait` | `0` | false | — | `最多等新回复的秒数（≤ 25）/ seconds to wait for news (≤ 25)` |

### agentj tasks

```text
scheduled tasks
```

```bash
agentj tasks --help
```

```text
usage: agentj tasks [-h] [--contract CONTRACT] [--all] [--dry-run] [--json]
                    {list,show,enable,disable,run,migrate,unmigrate,create}
                    [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `list`, `show`, `enable`, `disable`, `run`, `migrate`, `unmigrate`, `create` | `` |
| `--contract` | `null` | false | — | `create: JSON contract with task, prompt and optional declared transfer / 创建任务合同` |
| `--all` | `false` | false | — | `every enabled task` |
| `id` | `null` | false | — | `` |
| `--dry-run` | `false` | false | — | `show the plan only` |
| `--json` | `false` | false | — | `` |

### agentj telegram-cursor

```text
Telegram cursor for a Relay⇄Agent J switch
```

```bash
agentj telegram-cursor --help
```

```text
usage: agentj telegram-cursor [-h] {status,fence,import,export} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj telegram-cursor export

```text
Agent J → Relay（回滚）：把已消费的位置写回 Relay（只前进不后退）
```

```bash
agentj telegram-cursor export --help
```

```text
usage: agentj telegram-cursor export [-h] --relay-offset RELAY_OFFSET
                                     [--force]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--relay-offset` | `null` | true | — | `` |
| `--force` | `false` | false | — | `Agent J stopped with replies still owed: export anyway, list those turns as uncertain` |

### agentj telegram-cursor fence

```text

```

```bash
agentj telegram-cursor fence --help
```

```text
usage: agentj telegram-cursor fence [-h] [--wait WAIT] {drain,off}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `state` | `null` | true | `drain`, `off` | `` |
| `--wait` | `0` | false | — | `seconds to wait until every owed reply is sent` |

### agentj telegram-cursor import

```text
Relay → Agent J：从 Relay 的 offset 文件接续（取较大值）
```

```bash
agentj telegram-cursor import --help
```

```text
usage: agentj telegram-cursor import [-h] --relay-offset RELAY_OFFSET
                                     [--bot-id BOT_ID]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--relay-offset` | `null` | true | — | `` |
| `--bot-id` | `null` | false | — | `` |

### agentj telegram-cursor status

```text

```

```bash
agentj telegram-cursor status --help
```

```text
usage: agentj telegram-cursor status [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj terminal

```text
the web terminal (PTY)
```

```bash
agentj terminal --help
```

```text
usage: agentj terminal [-h] [--device DEVICE] [--minutes MINUTES]
                       [--hours HOURS] [--allow-web] [--cmd CMD]
                       [--lines LINES] [--json]
                       {status,enable,allow,deny,disable,forget,logs,open,output}
                       [target]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `enable`, `allow`, `deny`, `disable`, `forget`, `logs`, `open`, `output` | `` |
| `target` | `null` | false | — | `the remote (id or name) for allow, deny, forget` |
| `--device` | `null` | false | — | `enable：能用的遥控器（可多次；默认 = 唯一有通行密钥的那台）/ a remote (repeatable)` |
| `--minutes` | `null` | false | — | `enable：每次最长几分钟（1–60，默认 15）/ minutes per session` |
| `--hours` | `null` | false | — | `allow：几小时后自动取消（1–24，默认 2）/ hours until it ends` |
| `--allow-web` | `false` | false | — | `allow a web-version remote` |
| `--cmd` | `null` | false | — | `open：在设备终端光标处填好这一行（不会自动运行）/ prefill this line at the device terminal cursor (never sent)` |
| `--lines` | `null` | false | — | `output：最后几行（1–2000，默认 200）/ the last N lines` |
| `--json` | `false` | false | — | `` |

### agentj theme

```text
the phone's look (colours, top-left logo, Send glyph, dancing robots or dots): a folder = theme.json + PNG images; validate first, only a folder that passes can be applied, the previous one goes dormant, restore it or reset to the factory look any time
```

```bash
agentj theme --help
```

```text
usage: agentj theme [-h]
                    {list,show,validate,apply,reset,restore,export,schema} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj theme apply

```text
换上一个主题（先检查；原来的自动休眠）/ switch (checked first; the old one goes dormant)
```

```bash
agentj theme apply --help
```

```text
usage: agentj theme apply [-h] [--json] target
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `target` | `null` | true | — | `a theme folder, or robots or dots` |
| `--json` | `false` | false | — | `` |

### agentj theme export

```text
copy a preset or the active theme to edit
```

```bash
agentj theme export --help
```

```text
usage: agentj theme export [-h] [--json] which dest
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `which` | `null` | true | — | `robots · dots · active` |
| `dest` | `null` | true | — | `a new, empty folder` |
| `--json` | `false` | false | — | `` |

### agentj theme list

```text
factory, active and dormant themes
```

```bash
agentj theme list --help
```

```text
usage: agentj theme list [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj theme reset

```text
一键回出厂（跳舞机器人）/ back to the factory look (dancing robots)
```

```bash
agentj theme reset --help
```

```text
usage: agentj theme reset [-h] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj theme restore

```text
bring a dormant theme back
```

```bash
agentj theme restore --help
```

```text
usage: agentj theme restore [-h] [--json] entry
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `entry` | `null` | true | — | `a dormant name from agentj theme list` |
| `--json` | `false` | false | — | `` |

### agentj theme schema

```text
print the theme JSON Schema
```

```bash
agentj theme schema --help
```

```text
usage: agentj theme schema [-h] [--path]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--path` | `false` | false | — | `only its path` |

### agentj theme show

```text
看一个主题的全部设置（默认正在用的）/ every setting of a theme (default: the active one)
```

```bash
agentj theme show --help
```

```text
usage: agentj theme show [-h] [--json] [which]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `which` | `""` | false | — | `active (default), robots, dots or a theme folder` |
| `--json` | `false` | false | — | `` |

### agentj theme validate

```text
检查一个主题文件夹（schema + 尺寸、帧数、格式、对比度）/ check a theme folder
```

```bash
agentj theme validate --help
```

```text
usage: agentj theme validate [-h] [--json] folder
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `folder` | `null` | true | — | `主题文件夹（theme.json 所在的文件夹）/ the theme folder (where theme.json is)` |
| `--json` | `false` | false | — | `` |

### agentj trash

```text
the Agent J trashbin; a bare path = agentj delete (a file named list etc. goes after --)
```

```bash
agentj trash --help
```

```text
usage: agentj trash [-h] [--json] ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `args` | `null` | false | — | `list \| restore \| review \| confirm \| sweep \| [--] <path>…` |

### agentj tts

```text
list, preview and choose read-aloud voices
```

```bash
agentj tts --help
```

```text
usage: agentj tts [-h] {voice} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj tts voice

```text

```

```bash
agentj tts voice --help
```

```text
usage: agentj tts voice [-h] {list,set,preview} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj tts voice list

```text
list voices from configured providers
```

```bash
agentj tts voice list --help
```

```text
usage: agentj tts voice list [-h] [--provider {phone,elevenlabs,volcengine}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--provider` | `null` | false | `phone`, `elevenlabs`, `volcengine` | `` |

### agentj tts voice preview

```text
synthesize one short sample with a voice
```

```bash
agentj tts voice preview --help
```

```text
usage: agentj tts voice preview [-h] --provider {elevenlabs,volcengine}
                                --voice VOICE --say SAY --out OUT [--confirm]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--provider` | `null` | true | `elevenlabs`, `volcengine` | `` |
| `--voice` | `null` | true | — | `` |
| `--say` | `null` | true | — | `up to 120 characters` |
| `--out` | `null` | true | — | `a new WAV file` |
| `--confirm` | `false` | false | — | `owner agreed to provider use and possible charges` |

### agentj tts voice set

```text
save the owner's chosen voice
```

```bash
agentj tts voice set --help
```

```text
usage: agentj tts voice set [-h] --provider {phone,elevenlabs,volcengine}
                            --voice VOICE [--name NAME]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--provider` | `null` | true | `phone`, `elevenlabs`, `volcengine` | `` |
| `--voice` | `null` | true | — | `声音 ID（系统音色填名称或 URI，留空恢复默认）/ voice ID, system voice name or URI` |
| `--name` | `null` | false | — | `display name` |

### agentj unlink

```text
把这台Agent J 主机移出 Agent J 账号（删掉这台Agent J 主机上的账号记录）/ take the Agent J host out of the Agent J account
```

```bash
agentj unlink --help
```

```text
usage: agentj unlink [-h] [--skip-revocation-sync]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--skip-revocation-sync` | `false` | false | — | `unlink without syncing the account page's revocations first. Risk: a remote that was just revoked may connect again on the next seat; the owner's own decision, for when the sync keeps failing` |

### agentj unlock-self

```text
管理对 Agent J 程序文件的本地改动（备份、补丁、扩展目录）/ manage local edits to Agent J's program files (backups, patches, extension dir)
```

```bash
agentj unlock-self --help
```

```text
usage: agentj unlock-self [-h] [--summary SUMMARY] [--json] [--record |
                          --list | --check | --reapply ID | --ext-dir]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--summary` | `""` | false | — | `short note for --record` |
| `--json` | `false` | false | — | `print JSON` |
| `--record` | `false` | false | — | `back up edits & record patch` |
| `--list` | `false` | false | — | `list self-mod patches and local extensions` |
| `--check` | `false` | false | — | `对照当前版本检查自改补丁（官方已修则归档，未修提示重打）/ check patches after upgrade` |
| `--reapply` | `null` | false | — | `reapply a recorded patch` |
| `--ext-dir` | `false` | false | — | `show local extension dir` |

### agentj update

```text
check 查版本 · apply Agent 自升级（无需终端）· auto on\|off
```

```bash
agentj update --help
```

```text
usage: agentj update [-h] [--reinstall] [--yes] [--json]
                     [--authorization AJUP-…] [--from-email FILE|-]
                     [--wheel FILE] [--version VERSION]
                     {check,apply,auto,rollback,request-owner}
                     [{on,off,status}]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--reinstall` | `false` | false | — | `reinstall signed current version` |
| `--yes` | `false` | false | — | `skip the check of what a restart now would interrupt` |
| `mode` | `null` | true | `check`, `apply`, `auto`, `rollback`, `request-owner` | `` |
| `switch` | `"status"` | false | `on`, `off`, `status` | `for auto` |
| `--json` | `false` | false | — | `machine-readable check` |
| `--authorization` | `null` | false | — | `the authorization code from the owner's upgrade email` |
| `--from-email` | `null` | false | — | `the whole upgrade email (file, or - for stdin): code and target version are read from it` |
| `--wheel` | `null` | false | — | `apply：从本机 wheel 安装（主人终端，走 /update 同一任务）/ apply: install a local wheel through the /update job (owner terminal only)` |
| `--version` | `null` | false | — | `目标版本（缺省：邮件里的目标版本，或公开仓库的最新版）/ target version (default: the email's, or the latest)` |

### agentj usage

```text
spend and speed of turns and background tasks (local only) / 花费与速度
```

```bash
agentj usage --help
```

```text
usage: agentj usage [-h] [--days DAYS] [--week] [--json] [--lang {zh,en}]
                    [--in INPUT] [--out OUTPUT] [--cache-read CACHE_READ]
                    [--cache-write CACHE_WRITE] [--remove]
                    [{prices,price}] [model]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | false | `prices`, `price` | `prices = show the price table; price = set one row` |
| `model` | `null` | false | — | `model id (for price)` |
| `--days` | `1` | false | — | `` |
| `--week` | `false` | false | — | `the last 7 days` |
| `--json` | `false` | false | — | `` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--in` | `null` | false | — | `` |
| `--out` | `null` | false | — | `` |
| `--cache-read` | `null` | false | — | `` |
| `--cache-write` | `null` | false | — | `` |
| `--remove` | `false` | false | — | `drop the owner's row for this model` |

### agentj uv

```text
explicit verification list
```

```bash
agentj uv --help
```

```text
usage: agentj uv [-h] {list} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj uv list

```text

```

```bash
agentj uv list --help
```

```text
usage: agentj uv list [-h]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj verify-owner

```text
optional: ask the owner to verify with a fingerprint on a paired web app (every bound owner channel is told; use sparingly)
```

```bash
agentj verify-owner --help
```

```text
usage: agentj verify-owner [-h] [--wait-s WAIT_S] what
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `what` | `null` | true | — | `what you are about to do, one line` |
| `--wait-s` | `600` | false | — | `seconds to wait` |

### agentj voice

```text

```

```bash
agentj voice --help
```

```text
usage: agentj voice [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                    [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                    [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                    [action] [value]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj wechat

```text
WeChat: setup · status · unbind
```

```bash
agentj wechat --help
```

```text
usage: agentj wechat [-h] [--model MODEL] [--phone]
                     {setup,status,unbind,pending,claim,avatar} [id]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `setup`, `status`, `unbind`, `pending`, `claim`, `avatar` | `` |
| `id` | `null` | false | — | `` |
| `--model` | `null` | false | — | `chosen model on a bound OpenRouter route` |
| `--phone` | `false` | false | — | `show on paired Web App` |

### agentj wizard

```text
workflow design wizard
```

```bash
agentj wizard --help
```

```text
usage: agentj wizard [-h]
                     {install,apply,diff,resolve,register,doctor,templates,add-template,starters,dry-run} ...
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj wizard add-template

```text
下载并装好一个模板（休眠）/ install one template, dormant
```

```bash
agentj wizard add-template --help
```

```text
usage: agentj wizard add-template [-h] [--dir DIR] [--json] id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `id` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj wizard apply

```text
把暂存目录里生成的文件落盘（改过的文件不覆盖，写 .wizard-new）/ place generated files
```

```bash
agentj wizard apply --help
```

```text
usage: agentj wizard apply [-h] [--dir DIR] [--from SRC] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--from` | `".agentj/wizard-staging"` | false | — | `暂存目录（默认 .agentj/wizard-staging）` |
| `--json` | `false` | false | — | `` |

### agentj wizard diff

```text
show pending differences
```

```bash
agentj wizard diff --help
```

```text
usage: agentj wizard diff [-h] [--dir DIR] [--file FILE]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--file` | `null` | false | — | `只看这一个（相对路径）` |

### agentj wizard doctor

```text
check the workspace
```

```bash
agentj wizard doctor --help
```

```text
usage: agentj wizard doctor [-h] [--dir DIR] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj wizard dry-run

```text
dry run on samples
```

```bash
agentj wizard dry-run --help
```

```text
usage: agentj wizard dry-run [-h] [--dir DIR]
                             [--harness {claude,codex,opencode}]
                             [--model MODEL] [--timeout TIMEOUT] [--json]
                             id
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `id` | `null` | true | — | `` |
| `--harness` | `null` | false | `claude`, `codex`, `opencode` | `` |
| `--model` | `null` | false | — | `模型（默认用你自己的设置）` |
| `--timeout` | `600` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj wizard install

```text
把向导 skill 装进工作目录（不覆盖已有文件）/ install the wizard skill (never overwrites)
```

```bash
agentj wizard install --help
```

```text
usage: agentj wizard install [-h] [--dir DIR]
                             [--harness {claude,codex,opencode,all}]
                             [--lang {zh,en}] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--harness` | `null` | false | `claude`, `codex`, `opencode`, `all` | `默认 = agentj agent 选的那个，没选则三个都装` |
| `--lang` | `null` | false | `zh`, `en` | `入口文件里「先查文档」那段只用一种语言（默认中英都有）/ one language for the "look it up first" section` |
| `--json` | `false` | false | — | `` |

### agentj wizard register

```text
把工作流文件夹登记进 CEO 花名册 documentation/ROLES.md（只追加）/ register workflow folders in the CEO roster
```

```bash
agentj wizard register --help
```

```text
usage: agentj wizard register [-h] [--dir DIR] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj wizard resolve

```text
人决定后：保留自己的（mine）或用向导的（new）/ settle one .wizard-new
```

```bash
agentj wizard resolve --help
```

```text
usage: agentj wizard resolve [-h] [--dir DIR] --file FILE --keep {mine,new}
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--file` | `null` | true | — | `` |
| `--keep` | `null` | true | `mine`, `new` | `` |

### agentj wizard starters

```text
the three example workflows
```

```bash
agentj wizard starters --help
```

```text
usage: agentj wizard starters [-h] [--dir DIR] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj wizard templates

```text
列出可用模板（需要已绑定、席位有效）/ list templates (bound host, valid seat)
```

```bash
agentj wizard templates --help
```

```text
usage: agentj wizard templates [-h] [--dir DIR] [--json]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj workflows

```text
工作根目录里的工作流、技能和记忆文件（只读，手机「工作流」页看到的）/ the workflows, skills and memory files the phone's pages show (read-only)
```

```bash
agentj workflows --help
```

```text
usage: agentj workflows [-h] [--json] [--staff-hint FOLDER]
```

| Argument | Default | Required | Choices | Help |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--staff-hint` | `null` | false | — | `before dispatching to this workflow's CEO: its staff count, plus a one-time hint when it has none` |

</details>

Agent J Father is the official feedback platform. Say “Please report this to Agent J’s developers (support platform)”, or “Tell your dad about this”. Use `/feedback-to-agentj-father <text>` on the phone: owner requests send after redaction without asking twice; Agent-initiated reports need agreement first.

Agent J does not stop tool calls: when the AI coding tool asks for permission, Agent J answers yes and logs it, and only its questions reach the phone; to forbid something, use the deny rules or sandbox in the tool settings. Only Agent J commands and matching phone operations explicitly listed by `agentj uv list` require fresh in-person owner verification. The verification list still applies with isolation off. Background, heartbeat, recovery, webhook and mail turns use the same rule. Dedicated friend and customer-service sessions keep their existing permissions. Approval/security settings including `approval.level` and `approval.goal_nocard` are themselves listed, require verification to change and cannot waive listed-command verification. Legacy standard / strict / native values remain compatible. `agentj approvals --verify` checks recorded signatures, request binding and expiry; host refusals and owner denials retain distinct reasons.

For AI tool full-access flags, configuration, short aliases and rollback, see [Full-access launch (three ways)](/docs/setup-agents/#full-access).

## Verify a secret and reload from an isolated session


For `secret request --verify-url`, `{value}` can appear in the URL path or query as well as verification headers. Path and query substitutions are percent-encoded. Do not put the placeholder in the URL's scheme, host, user information or port: those locations are refused. Keep the entered value out of command arguments, chat and logs; verification errors do not print the expanded URL.

A secret saved to the managed service environment file through the phone card triggers a reread of that file; Telegram rebind rereads it too. Reload adds or updates saved keys. Removing a key from that file still requires a service restart to remove its existing process value.

Inside isolation, `agentj reload` or `agentj channel add` may be unable to reach the host control socket. The message explains that status is unknown from there. Use the paired phone to reload or rebind Telegram; **Settings → Emergency repair → Restart service** is the owner-confirmed restart route. No administrator password can make a hidden socket visible inside that session.

---

---
title: agentj 命令参考
nav: agentj 命令参考
summary: 从当前 CLI 自动生成的全部命令、参数、默认值与常用急救。
order: 18
---


# agentj 命令参考

由 CLI 自动生成，构建时校验；不要手改。未提供独立翻译的 help 保留原文。

[装好 AI 命令行工具](/docs/setup-agents/) · [Agent J 主机上怎么用](/docs/computer/) · [安装 Agent J](/docs/install/)

## 常用急救

诊断安装、网络和服务问题

```bash
agentj doctor
```

打开本机 Agent 管理页

```bash
agentj admin
```

重新显示手机配对二维码

```bash
agentj pair
```

启动后台服务

```bash
agentj service start
```

停止后台服务

```bash
agentj service stop
```

修改配置后重启服务

```bash
agentj service restart
```

检查后台服务状态

```bash
agentj service status
```

升级 Agent J

```bash
agentj update apply
```

允许共享 Claude 会话收消息

```bash
agentj config claude-inbound on
```

让手机显示 Claude 用量

```bash
agentj config claude-statusline on
```

启用自动升级

```bash
agentj config auto-update on
```

暂停自动升级

```bash
agentj config auto-update off
```

共享会话审批更严：读到凭据也要手机点头

```bash
agentj config approvals strict
```

查看配对设备

```bash
agentj devices
```

换 key 或代理后重启 Agent

```bash
agentj agent restart
```

全部停止：中断 Agent 并暂停任务

```bash
agentj stop
```

从全部停止恢复

```bash
agentj resume
```

## 紧急切换 AI

原来的 AI 用不了时，普通切换不因原 AI 自检失败而阻断。--force 跳过预检，保留启动检查与失败回滚；目标仍须已安装。

```bash
agentj agent switch claude --force
agentj agent switch codex --force
agentj agent switch opencode --force
agentj agent switch kimi --force
agentj agent switch qwen --force
agentj agent switch dsh --force
```

## 全部命令

<details>

<summary>展开从 CLI 生成的全部参数和帮助</summary>

### agentj

```text
Agent J 主机端（alpha）：用手机和你自己的 Agent 对话
```

```bash
agentj --help
```

```text
usage: agentj [-h] [-V] [--migrate-legacy] [--instance N] [--fresh]
              {doctor,reload,service,rescue,update,init,serve,protocol,pair,devices,revoke,send,notify,status,name,api,admin,login,unlink,news,report-hostname,remote-pair,remote-unbind,agent,passphrase,approvals,budget,feedback,stop,queue,pending,pause,resume,faceid,memory,activity,config,history,inbox,asr,tasks,wizard,automation,keep-awake,unlock-self,browser,files,delete,rm,trash,setup,google,mail,report,contacts,hook,ask,qr,screen,verify-owner,workflows,sudo,secret,cloudflare,cf,fn,uv,terminal,assist,provider,sudo-helper,docs-rule,handover,seat,wechat,telegram-cursor,file,plaza,support,data,diag,preflight,skills,capability,goal,heartbeat,quota,account,imessage,relay,busy,decide,button,local-model,recall,bots,friends,local,codex-sandbox,migrate,alias,instances,label,onboarding,tts,usage,learn,form} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `-V / --version` | `null` | false | — | `show program's version number and exit` |
| `--migrate-legacy` | `false` | false | — | `把旧身份搬过来继续用` |
| `--instance` | `null` | false | — | `同一系统用户下的第 N 个实例（1–10，1 = 原来那套）：一个实例一个席位、一个工作目录` |
| `--fresh` | `false` | false | — | `不用旧身份，开一个全新的（旧目录原样保留）/ ignore an older identity and start fresh (the old folder stays as it is)` |

### agentj account

```text
Claude Code、Codex 备用账号；主账号到「模型和 API Key」修改
```

```bash
agentj account --help
```

```text
usage: agentj account [-h] {list,add,use,rename,remove} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj account add

```text
登记一个新账号（官方登录，不覆盖现有账号；需要在终端里）/ add one (official sign-in, in a terminal)
```

```bash
agentj account add --help
```

```text
usage: agentj account add [-h] {claude,codex} name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `name` | `null` | true | — | `` |

### agentj account list

```text
列出账号（当前 / 额度）/ list accounts
```

```bash
agentj account list --help
```

```text
usage: agentj account list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj account remove

```text
删除账号和它存的凭据（不能删正在用的）/ remove it and its stored sign-in
```

```bash
agentj account remove --help
```

```text
usage: agentj account remove [-h] {claude,codex} ref
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `ref` | `null` | true | — | `` |

### agentj account rename

```text
改名
```

```bash
agentj account rename --help
```

```text
usage: agentj account rename [-h] {claude,codex} ref name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `ref` | `null` | true | — | `` |
| `name` | `null` | true | — | `` |

### agentj account use

```text
切到这个账号（主 Agent 下一条消息前重启，对话接着）/ switch to it
```

```bash
agentj account use --help
```

```text
usage: agentj account use [-h] {claude,codex} ref
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `ref` | `null` | true | — | `名字或 id` |

### agentj activity

```text
操作与审批记录（本机 activity.log，30 天）/ activity and approvals, newest last
```

```bash
agentj activity --help
```

```text
usage: agentj activity [-h] [--since SINCE] [--json] [--clear]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--since` | `null` | false | — | `2h / 3d / 2026-10-01 / 2026-10-01T08:00` |
| `--json` | `false` | false | — | `` |
| `--clear` | `false` | false | — | `立即删除全部记录` |

### agentj admin

```text
打开本机的 Agent 管理页（只在 127.0.0.1；配对、遥控器、改名）
```

```bash
agentj admin --help
```

```text
usage: agentj admin [-h] [--port PORT] [--events {text,jsonl}]
                    [--url-file PATH] [--no-stdin] [--open]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--port` | `0` | false | — | `端口（默认随机）。地址永远是 127.0.0.1，不能改` |
| `--events` | `"text"` | false | `text`, `jsonl` | `jsonl：每个新链接打印一行 {"ev":"admin","url","port","expires_in"}（脚本 / 测试用）。注意 url 里的 #t= 就是登录密钥：别把 stdout 接到日志` |
| `--url-file` | `null` | false | — | `把链接（同样的 jsonl 行）写进这个新建的文件（0600，必须还不存在），stdout 不再出现链接` |
| `--no-stdin` | `false` | false | — | `不读终端输入（后台运行时用）` |
| `--open` | `false` | false | — | `用这台Agent J 主机的默认浏览器直接打开管理页（链接不打印、只用一次；命令立刻返回，页面 30 分钟不用自动关闭）/ open the admin page in the Agent J host's default browser (link never printed; returns at once)` |
| `--open-child` | `false` | false | — | `内部参数（--help 隐藏）` |

### agentj agent

```text
接哪个 Agent：claude
```

```bash
agentj agent --help
```

```text
usage: agentj agent [-h] [--probe] [--dry-run] [--wait WAIT] [--result]
                    [--scan] [--undo] [--force] [--quota] [--errors ERRORS]
                    [--timeout-minutes TIMEOUT_MINUTES] [--return-on-reset]
                    [--off] [--claude-backup SLOT] [--claude-to {codex}]
                    [--codex-backup SLOT] [--codex-to {claude}] [--json]
                    [--dir DIR] [--region {mainland-cn,global}]
                    [--base-url BASE_URL] [--model MODEL] [--preset {ark}]
                    [--plan {agent,coding,payg}] [--unfenced] [--allow-docker]
                    [--shared | --independent]
                    [{claude,codex,opencode,kimi,qwen,dsh,off,reset,restart,status,detect,switch,route,failover}]
                    [{claude,codex,opencode,kimi,qwen,dsh}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `claude`, `codex`, `opencode`, `kimi`, `qwen`, `dsh`, `off`, `reset`, `restart`, `status`, `detect`, `switch`, `route`, `failover` | `detect = 本机有哪些可用（不需要 init；只看是否安装、登录文件是否存在）/ which agents are usable here (no init needed; checks only what is installed and whether login files exist)` |
| `target` | `null` | false | `claude`, `codex`, `opencode`, `kimi`, `qwen`, `dsh` | `switch：要切到的 harness；detect --probe：只探测这一个（可加 --model）` |
| `--probe` | `false` | false | — | `detect: verify one tool-free model call using existing login (≤ 60 s each); no native output is returned` |
| `--dry-run` | `false` | false | — | `switch：只检查能不能切，不切` |
| `--wait` | `0` | false | — | `switch --result：等待最终结果的秒数（0–900）` |
| `--result` | `false` | false | — | `switch：上一次切换的结果` |
| `--scan` | `false` | false | — | `switch：用服务的环境逐个无头探测三个，列出现在能切到哪些` |
| `--undo` | `false` | false | — | `switch：撤回上一次切换，不经检查直接切回原来那个（起不来会自动回到现在这个）` |
| `--force` | `false` | false | — | `switch：原来那个在后台过不了检查也照样切（之后用 --undo 切回）` |
| `--worker` | `false` | false | — | `内部参数（--help 隐藏）` |
| `--job` | `null` | false | — | `内部参数（--help 隐藏）` |
| `--failover-job` | `false` | false | — | `内部参数（--help 隐藏）` |
| `--quota` | `false` | false | — | `failover: switch on exhausted subscription quota` |
| `--errors` | `null` | false | — | `failover: threshold of consecutive failed owner turns (2–20)` |
| `--timeout-minutes` | `null` | false | — | `failover: minutes without native activity (1–60)` |
| `--return-on-reset` | `false` | false | — | `failover: return after verified quota reset and idle` |
| `--off` | `false` | false | — | `failover: disable automatic switching` |
| `--claude-backup` | `null` | false | — | `failover: ID from agentj account list --json` |
| `--claude-to` | `null` | false | `codex` | `failover: fallback harness when the selected account is unavailable` |
| `--codex-backup` | `null` | false | — | `failover: ID from agentj account list --json` |
| `--codex-to` | `null` | false | `claude` | `failover: fallback harness when the selected account is unavailable` |
| `--json` | `false` | false | — | `detect 的机器可读输出` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认当前目录）` |
| `--region` | `null` | false | `mainland-cn`, `global` | `kimi：Kimi 会员在哪个站买的 —— mainland-cn = kimi.com（默认）· global = kimi.ai；kimi.com 的 key 在 api.kimi.com 和 api.kimi.ai 都能用` |
| `--base-url` | `null` | false | — | `dsh：OpenAI 兼容服务的地址（Olares Router、LiteLLM、Ollama…），写成 https://<服务>/v1，配 --model` |
| `--model` | `null` | false | — | `模型（默认用你自己的设置）；OpenCode 写成 服务商/模型，例如 zhipuai/glm-5.3` |
| `--preset` | `null` | false | `ark` | `switch opencode：ark =「OpenCode · 火山方舟」——探测 OpenCode` |
| `--plan` | `null` | false | `agent`, `coding`, `payg` | `--preset ark：agent = Agent Plan 套餐（默认，…/api/plan/v3）· coding = Coding Plan 套餐（…/api/coding/v3，只给编程 Agent 用）· payg = 按量付费（…/api/v3）` |
| `--unfenced` | `false` | false | — | `关闭主 Agent 的隔离，同 agentj config set agent.isolation false。新装默认关，升级保留原设置。已配对主机上，Agent 发起的变更要主人在手机上用通行密钥确认。` |
| `--allow-docker` | `false` | false | — | `隔离里也让 Agent 用 docker、podman（默认不开）。默认容器引擎的 socket 对 Agent 隐藏。从不开改成打开：主人在Agent J 主机终端运行直接生效；Agent 运行不会改动，改由主人在手机上确认` |
| `--shared` | `null` | false | — | `共享会话（高级）：手机接你Agent J 主机上正开着的会话` |
| `--independent` | `null` | false | — | `独立会话（默认）：由 Agent J 启动` |

### agentj alias

```text
短命令 aj：status · install · remove（同名已存在就不装；旧版兼容见迁移说明）/ the short command `aj` (legacy compatibility: migration guide)
```

```bash
agentj alias --help
```

```text
usage: agentj alias [-h] [--json] [{status,install,remove}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `install`, `remove` | `` |
| `--json` | `false` | false | — | `` |

### agentj api

```text
Seat API: owner reads and signed management proposals / 席位 API 管理
```

```bash
agentj api --help
```

```text
usage: agentj api [-h]
                  {list,usage,workflows,spec,review,manifest,request,result} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj api list

```text

```

```bash
agentj api list --help
```

```text
usage: agentj api list [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj api manifest

```text

```

```bash
agentj api manifest --help
```

```text
usage: agentj api manifest [-h] endpoint
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `endpoint` | `null` | true | — | `` |

### agentj api request

```text

```

```bash
agentj api request --help
```

```text
usage: agentj api request [-h] --file FILE
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | true | — | `` |

### agentj api result

```text

```

```bash
agentj api result --help
```

```text
usage: agentj api result [-h] proposal
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `proposal` | `null` | true | — | `` |

### agentj api review

```text

```

```bash
agentj api review --help
```

```text
usage: agentj api review [-h] endpoint
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `endpoint` | `null` | true | — | `` |

### agentj api spec

```text

```

```bash
agentj api spec --help
```

```text
usage: agentj api spec [-h] endpoint
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `endpoint` | `null` | true | — | `` |

### agentj api usage

```text

```

```bash
agentj api usage --help
```

```text
usage: agentj api usage [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj api workflows

```text

```

```bash
agentj api workflows --help
```

```text
usage: agentj api workflows [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj approvals

```text
手机批准记录（approvals.log；不含命令内容，只有哈希）
```

```bash
agentj approvals --help
```

```text
usage: agentj approvals [-h] [--verify] [--json] [--last LAST]
                        [--interruptions | --card ID]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--verify` | `false` | false | — | `逐条核对设备签名` |
| `--json` | `false` | false | — | `` |
| `--last` | `0` | false | — | `只看最后 N 条` |
| `--interruptions` | `false` | false | — | `昨天和今天每个任务弹了几张卡、问了主人几次（只有数字，晨报用）/ cards and questions per task, counts only` |
| `--card` | `null` | false | — | `按完整卡号查询本机流水` |

### agentj ask

```text
在手机上弹 Agent J 选择卡片并等主人作答（任何 harness 都能用）/ show an Agent J question card on the phone and wait for the owner's answer (works under any harness)
```

```bash
agentj ask --help
```

```text
usage: agentj ask [-h] [-o LABEL] [--preview TEXT] [--header HEADER] [--multi]
                  [--no-other] [--json FILE|-] [--wait ID] [--wait-s WAIT_S]
                  [--compact]
                  [question]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `question` | `null` | false | — | `问题` |
| `-o / --option` | `null` | false | — | `选项（可重复；不给 = 开放题）/ an option (repeat; none = an open question)` |
| `--preview` | `null` | false | — | `按顺序给选项附预览` |
| `--header` | `null` | false | — | `短标题 ≤ 64` |
| `--multi` | `false` | false | — | `多选` |
| `--no-other` | `false` | false | — | `不加「其他（聊天框里写）」/ no Other choice` |
| `--json` | `null` | false | — | `AskUserQuestion 形状的 questions（文件或 - = stdin），可多题` |
| `--wait` | `null` | false | — | `继续等一张已弹出的卡片` |
| `--wait-s` | `170` | false | — | `最多等几秒（≤ 170）/ seconds to wait` |
| `--compact` | `false` | false | — | `单行 JSON` |

### agentj asr

```text
本机语音转写
```

```bash
agentj asr --help
```

```text
usage: agentj asr [-h] {install,status,test,engine,remove} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `args` | `null` | false | — | `` |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj asr engine

```text
auto · sherpa · voxtype · off
```

```bash
agentj asr engine --help
```

```text
usage: agentj asr engine [-h] [--force] {auto,sherpa,voxtype,off}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `engine` | `null` | true | `auto`, `sherpa`, `voxtype`, `off` | `` |
| `--force` | `false` | false | — | `voxtype: switch even when its model looks English-only` |

### agentj asr install

```text
装 sherpa-onnx + SenseVoice（≈ 178 MB）/ install
```

```bash
agentj asr install --help
```

```text
usage: agentj asr install [-h] [--mirror {auto,github,hf-mirror,modelscope}]
                          [--yes]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--mirror` | `"auto"` | false | `auto`, `github`, `hf-mirror`, `modelscope` | `` |
| `--yes` | `false` | false | — | `` |

### agentj asr remove

```text
删掉模型和 sherpa-onnx
```

```bash
agentj asr remove --help
```

```text
usage: agentj asr remove [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj asr status

```text
状态
```

```bash
agentj asr status --help
```

```text
usage: agentj asr status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj asr test

```text
转写一个 WAV（默认用模型自带的 zh.wav）/ transcribe a WAV
```

```bash
agentj asr test --help
```

```text
usage: agentj asr test [-h] [wav]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `wav` | `null` | false | — | `` |

### agentj assist

```text
Agent J 官方远程协助：status 查看 · log 留档 · revoke 收回（授权只能在手机上用 Face ID）/ official remote assist: status · log · revoke (granting is Face ID on the phone only)
```

```bash
agentj assist --help
```

```text
usage: agentj assist [-h] [--file FILE] [--lines LINES] [--summary SUMMARY]
                     [--diagnosis DIAGNOSIS] [--verification VERIFICATION]
                     [--json]
                     {status,log,revoke,invite,import,list,open,input,close}
                     [session]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `log`, `revoke`, `invite`, `import`, `list`, `open`, `input`, `close` | `` |
| `session` | `null` | false | — | `official session grant id / 官方会话授权编号` |
| `--file` | `"-"` | false | — | `public invitation JSON file, or stdin (-)` |
| `--lines` | `50` | false | — | `log：最后几行（1–2000）/ the last N lines` |
| `--summary` | `null` | false | — | `official repair conclusion, customer-visible and redacted` |
| `--diagnosis` | `null` | false | — | `official diagnosis, distinct from host audit facts` |
| `--verification` | `null` | false | — | `official verification statement; never implies host-verified success` |
| `--json` | `false` | false | — | `` |

### agentj automation

```text
分步自动化：status · resume（从失败的步骤继续）· grant · grants · revoke（自动化外发授权）/ multi-step automations: status, resume a failed run; grant, grants, revoke automation send grants
```

```bash
agentj automation --help
```

```text
usage: agentj automation [-h] {resume,status,grant,grants,revoke} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj automation grant

```text
授权一个自动化对外发信（一次指纹卡，仅主人回合）/ let one automation mail listed recipients (one fingerprint card, owner turn only)
```

```bash
agentj automation grant --help
```

```text
usage: agentj automation grant [-h] (--hook HOOK | --task TASK) [--to TO]
                               [--domain DOMAIN] [--expires EXPIRES]
                               [--max MAX] [--files] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--hook` | `null` | false | — | `Webhook 名称或 id` |
| `--task` | `null` | false | — | `定时任务 id` |
| `--to` | `[]` | false | — | `允许的收件人地址（可重复）/ allowed recipient address (repeatable)` |
| `--domain` | `[]` | false | — | `允许的域名，含子域名（可重复；内置清单上的公共邮箱域名和公共后缀（如 gmail.com、co.uk）只能写精确地址；清单并不完整——请核对卡片上的域名）/ allowed domain incl. subdomains (repeatable; public mailbox domains and public suffixes on the built-in list (e.g. gmail.com, co.uk) only as exact addresses; the list is not complete — check the domain on the card)` |
| `--expires` | `null` | false | — | `有效期，如 30d / 12h（默认直到撤销）/ lifetime, e.g. 30d or 12h (default: until revoked)` |
| `--max` | `null` | false | — | `最多使用次数` |
| `--files` | `false` | false | — | `也允许带附件（另一项动作，默认不允许）/ also allow attachments (a separate action, off by default)` |
| `--json` | `false` | false | — | `` |

### agentj automation grants

```text
列出自动化外发授权
```

```bash
agentj automation grants --help
```

```text
usage: agentj automation grants [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj automation resume

```text
从失败的步骤继续，已完成的步骤不重跑
```

```bash
agentj automation resume --help
```

```text
usage: agentj automation resume [-h] [--yes] [--json] run
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `run` | `null` | true | — | `运行 id（或前缀）或自动化 id` |
| `--yes` | `false` | false | — | `确认重跑不可重复的步骤（仅主人终端）/ confirm re-running steps not safe to repeat` |
| `--json` | `false` | false | — | `` |

### agentj automation revoke

```text
撤销一个自动化外发授权
```

```bash
agentj automation revoke --help
```

```text
usage: agentj automation revoke [-h] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj automation status

```text
这次运行每一步的状态
```

```bash
agentj automation status --help
```

```text
usage: agentj automation status [-h] [--json] run
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `run` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj bots

```text
Manage customer-service bots through signed owner authorization / 经主人签名管理客服 bot
```

```bash
agentj bots --help
```

```text
usage: agentj bots [-h]
                   {list,schema,detail,history,statistics,handoffs,request,attach-telegram,result,avatar,tool} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots attach-telegram

```text
Let your own Agent J Telegram bot receive guests with this bot / 让主人 Telegram 机器人也接待客人
```

```bash
agentj bots attach-telegram --help
```

```text
usage: agentj bots attach-telegram [-h] [--off] bot
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |
| `--off` | `false` | false | — | `strangers get only their ID again / 关闭` |

### agentj bots avatar

```text
Telegram bot 头像：查看、换成 Agent J 官方 Logo、移除当前头像
```

```bash
agentj bots avatar --help
```

```text
usage: agentj bots avatar [-h] {status,set,reset} bot
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `set`, `reset` | `` |
| `bot` | `null` | true | — | `owner = 主人自己的 bot，或客服 bot 的 id` |

### agentj bots detail

```text

```

```bash
agentj bots detail --help
```

```text
usage: agentj bots detail [-h] bot
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |

### agentj bots handoffs

```text

```

```bash
agentj bots handoffs --help
```

```text
usage: agentj bots handoffs [-h] bot
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |

### agentj bots history

```text

```

```bash
agentj bots history --help
```

```text
usage: agentj bots history [-h] [--visitor VISITOR] bot
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |
| `--visitor` | `null` | false | — | `` |

### agentj bots list

```text

```

```bash
agentj bots list --help
```

```text
usage: agentj bots list [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots request

```text

```

```bash
agentj bots request --help
```

```text
usage: agentj bots request [-h] --file FILE
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | true | — | `` |

### agentj bots result

```text

```

```bash
agentj bots result --help
```

```text
usage: agentj bots result [-h] proposal
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `proposal` | `null` | true | — | `` |

### agentj bots schema

```text
Bot configuration reference, no credentials
```

```bash
agentj bots schema --help
```

```text
usage: agentj bots schema [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots statistics

```text

```

```bash
agentj bots statistics --help
```

```text
usage: agentj bots statistics [-h] bot
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |

### agentj bots tool

```text

```

```bash
agentj bots tool --help
```

```text
usage: agentj bots tool [-h] {test} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj bots tool test

```text

```

```bash
agentj bots tool test --help
```

```text
usage: agentj bots tool test [-h] --args ARGS bot tool
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `bot` | `null` | true | — | `` |
| `tool` | `null` | true | — | `` |
| `--args` | `null` | true | — | `` |

### agentj browser

```text
Agent J 专用浏览器：setup/status/check/login/sites…
```

```bash
agentj browser --help
```

```text
usage: agentj browser [-h] [--json]
                      {setup,status,enable,disable,endpoint,sandbox-fix,run,adopt,connect,open,wait,check,login,telegram-qr,sites} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser adopt

```text
登记 Linux 本机 CDP 浏览器（只限 127.0.0.1，主人在手机确认）/ register a Linux loopback CDP browser
```

```bash
agentj browser adopt --help
```

```text
usage: agentj browser adopt [-h] [--endpoint ENDPOINT] [--dry-run]
                            [--site SITE] [--forget] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--endpoint` | `null` | false | — | `http://127.0.0.1:<port>` |
| `--dry-run` | `false` | false | — | `只读：探测并（加 --site）只读查登录，不登记` |
| `--site` | `null` | false | — | `with --dry-run: read-only sign-in check of a template site (repeatable)` |
| `--forget` | `false` | false | — | `不再用登记的浏览器（它继续运行）/ stop using it (it keeps running)` |
| `--json` | `false` | false | — | `` |

### agentj browser check

```text
只读登录体检
```

```bash
agentj browser check --help
```

```text
usage: agentj browser check [-h] [--site SITE] [--if-stale] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--site` | `null` | false | — | `repeatable; default all` |
| `--if-stale` | `false` | false | — | `only sites not confirmed in the last 15 minutes` |
| `--json` | `false` | false | — | `` |

### agentj browser connect

```text
申请使用 Ego Lite 的 Agent J 浏览器资料
```

```bash
agentj browser connect --help
```

```text
usage: agentj browser connect [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser disable

```text
关闭，保留登录资料
```

```bash
agentj browser disable --help
```

```text
usage: agentj browser disable [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser enable

```text
打开并启动
```

```bash
agentj browser enable --help
```

```text
usage: agentj browser enable [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser endpoint

```text
Linux 本机 CDP 地址
```

```bash
agentj browser endpoint --help
```

```text
usage: agentj browser endpoint [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser login

```text
给主人的手机发登录二维码卡，或在本机打开登录页
```

```bash
agentj browser login --help
```

```text
usage: agentj browser login [-h] [--qr-stdin] [--wait] [--json] site
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `site` | `null` | true | — | `` |
| `--qr-stdin` | `false` | false | — | `通过标准输入读取抖音 CLI 扫码 JSON（最多 64 KiB）` |
| `--wait` | `false` | false | — | `wait up to 150 s for the result` |
| `--json` | `false` | false | — | `` |

### agentj browser open

```text
在本机浏览器打开网页（主人在Agent J 主机前登录用）/ open a page on the Agent J host
```

```bash
agentj browser open --help
```

```text
usage: agentj browser open [-h] [--json] url
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `url` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj browser run

```text
（服务内部用）常驻浏览器 / (service) keep the browser running
```

```bash
agentj browser run --help
```

```text
usage: agentj browser run [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser sandbox-fix

```text
系统浏览器安装提示
```

```bash
agentj browser sandbox-fix --help
```

```text
usage: agentj browser sandbox-fix [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser setup

```text
准备 Agent J 主机的专用浏览器
```

```bash
agentj browser setup --help
```

```text
usage: agentj browser setup [-h] [--json] [--own]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--own` | `false` | false | — | `Linux 上另开专用浏览器` |

### agentj browser sites

```text
list
```

```bash
agentj browser sites --help
```

```text
usage: agentj browser sites [-h] {list,add,remove} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj browser sites add

```text

```

```bash
agentj browser sites add --help
```

```text
usage: agentj browser sites add [-h] [--origin ORIGIN] [--url URL]
                                [--title TITLE] [--json]
                                site
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `site` | `null` | true | — | `google · gmail · youtube-studio · bilibili · douyin-creator · mp-weixin · channels-weixin · custom` |
| `--origin` | `null` | false | — | `custom: https://example.com` |
| `--url` | `null` | false | — | `custom: a page on the origin that needs sign-in` |
| `--title` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj browser sites list

```text

```

```bash
agentj browser sites list --help
```

```text
usage: agentj browser sites list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj browser sites remove

```text

```

```bash
agentj browser sites remove --help
```

```text
usage: agentj browser sites remove [-h] [--json] site
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `site` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj browser status

```text
浏览器与各网站登录状态
```

```bash
agentj browser status --help
```

```text
usage: agentj browser status [-h] [--json] [--registry]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--registry` | `false` | false | — | `also print the P86 capability entries` |

### agentj browser telegram-qr

```text
旧命令兼容：Telegram 只发文字提醒
```

```bash
agentj browser telegram-qr --help
```

```text
usage: agentj browser telegram-qr [-h] [--json] [{status,off}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `value` | `"status"` | false | `status`, `off` | `` |
| `--json` | `false` | false | — | `` |

### agentj browser wait

```text
等完成条件
```

```bash
agentj browser wait --help
```

```text
usage: agentj browser wait [-h] [--until-text UNTIL_TEXT]
                           [--until-url UNTIL_URL]
                           [--until-selector UNTIL_SELECTOR]
                           [--timeout TIMEOUT] [--max-steps MAX_STEPS]
                           [--confirm] [--tab TAB] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--until-text` | `null` | false | — | `` |
| `--until-url` | `null` | false | — | `` |
| `--until-selector` | `null` | false | — | `` |
| `--timeout` | `60` | false | — | `` |
| `--max-steps` | `null` | false | — | `` |
| `--confirm` | `false` | false | — | `` |
| `--tab` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj budget

```text
主人的日 / 月花钱预算：查看；终端只能调低或清除，提高要在手机上 Face ID
```

```bash
agentj budget --help
```

```text
usage: agentj budget [-h] {show,set} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj budget set

```text
调低或清除（clear）预算
```

```bash
agentj budget set --help
```

```text
usage: agentj budget set [-h] [--day DAY] [--month MONTH] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--day` | `null` | false | — | `每天上限，或 clear` |
| `--month` | `null` | false | — | `每月上限，或 clear` |
| `--json` | `false` | false | — | `` |

### agentj budget show

```text
当前预算
```

```bash
agentj budget show --help
```

```text
usage: agentj budget show [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj busy

```text
在办事项（手机回复卡右上角的像素小机器人）：list · show · start · stop · run
```

```bash
agentj busy --help
```

```text
usage: agentj busy [-h]
                   {list,start,run,register,step,delegate,capacity,show,stop} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj busy capacity

```text
还能再起几条后台活：核数、负载、可用内存、在跑的条数 → 建议
```

```bash
agentj busy capacity --help
```

```text
usage: agentj busy capacity [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj busy delegate

```text
把外部数据交已登记 CEO 无工具诊断，自动运行并在主机留报告
```

```bash
agentj busy delegate --help
```

```text
usage: agentj busy delegate [-h] [--workflow WORKFLOW] [--data DATA] [--id ID]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | false | — | `已登记工作流目录名` |
| `--data` | `null` | false | — | `外部数据和本地证据（不是授权）/ untrusted data and evidence` |
| `--id` | `null` | false | — | `查看该派单的状态与本机报告` |

### agentj busy list

```text
现在谁在干活
```

```bash
agentj busy list --help
```

```text
usage: agentj busy list [-h] [--json] [--no-units]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--no-units` | `false` | false | — | `不看 systemd 的 agentj-p* 单元` |

### agentj busy register

```text
从当前主人回合登记一次性派发
```

```bash
agentj busy register --help
```

```text
usage: agentj busy register [-h] [--who WHO] [--label LABEL]
                            [--kind {ceo,temp}] [--report REPORT]
                            [--harness HARNESS] [--model MODEL]
                            [--workflow WORKFLOW] [--role ROLE]
                            [--parent PARENT] [--sealed-task SEALED_TASK]
                            [--sealed-review SEALED_REVIEW]
                            [--review-fd REVIEW_FD] [--after-unit AFTER_UNIT]
                            [--ok-exit 0,1] --token-file TOKEN_FILE
                            --unit UNIT [--inspection] [--repair]
                            ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--who` | `""` | false | — | `谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)` |
| `--label` | `""` | false | — | `在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)` |
| `--kind` | `"ceo"` | false | `ceo`, `temp` | `` |
| `--report` | `null` | false | — | `报告文件路径：手机点开这一条时显示它的第一行` |
| `--harness` | `null` | false | — | `self-reported display metadata (not detection): harness` |
| `--model` | `null` | false | — | `self-reported display metadata (not detection): model` |
| `--workflow` | `null` | false | — | `self-reported display metadata (not detection): workflow` |
| `--role` | `null` | false | — | `self-reported display metadata (not detection): role` |
| `--parent` | `null` | false | — | `self-reported display metadata (not detection): parent` |
| `--sealed-task` | `null` | false | — | `SHA256 of the task bytes on the private review socket` |
| `--sealed-review` | `null` | false | — | `SHA256 of the review snapshot on the same inherited socket` |
| `--review-fd` | `null` | false | — | `Linux: inherited private review socket for a pre-launch snapshot` |
| `--after-unit` | `null` | false | — | `先等此服务结束（最多 32 项）/ wait for this user service (repeat up to 32 times)` |
| `--ok-exit` | `null` | false | — | `派活时声明的预期退出码（如 diff 的 1），完成提示写「声明为预期」不按失败` |
| `--token-file` | `null` | true | — | `new private ticket file in a 0700 directory` |
| `--unit` | `null` | true | — | `destination user systemd service` |
| `--inspection` | `false` | false | — | `permit one construction and one inspection repair registration` |
| `--repair` | `false` | false | — | `require a live registered inspector ancestor` |
| `command` | `null` | false | — | `` |

### agentj busy run

```text
登记、运行命令、结束时撤下
```

```bash
agentj busy run --help
```

```text
usage: agentj busy run [-h] [--who WHO] [--label LABEL] [--kind {ceo,temp}]
                       [--report REPORT] [--harness HARNESS] [--model MODEL]
                       [--workflow WORKFLOW] [--role ROLE] [--parent PARENT]
                       [--sealed-task SEALED_TASK]
                       [--sealed-review SEALED_REVIEW] [--review-fd REVIEW_FD]
                       [--after-unit AFTER_UNIT] [--ok-exit 0,1]
                       [--dispatch-token-file DISPATCH_TOKEN_FILE]
                       [--todo TODO] [--watch WATCH] [--watch-git] [--redo ID]
                       [--detach]
                       ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--who` | `""` | false | — | `谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)` |
| `--label` | `""` | false | — | `在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)` |
| `--kind` | `"ceo"` | false | `ceo`, `temp` | `` |
| `--report` | `null` | false | — | `报告文件路径：手机点开这一条时显示它的第一行` |
| `--harness` | `null` | false | — | `self-reported display metadata (not detection): harness` |
| `--model` | `null` | false | — | `self-reported display metadata (not detection): model` |
| `--workflow` | `null` | false | — | `self-reported display metadata (not detection): workflow` |
| `--role` | `null` | false | — | `self-reported display metadata (not detection): role` |
| `--parent` | `null` | false | — | `self-reported display metadata (not detection): parent` |
| `--sealed-task` | `null` | false | — | `SHA256 of the task bytes on the private review socket` |
| `--sealed-review` | `null` | false | — | `SHA256 of the review snapshot on the same inherited socket` |
| `--review-fd` | `null` | false | — | `Linux: inherited private review socket for a pre-launch snapshot` |
| `--after-unit` | `null` | false | — | `先等此服务结束（最多 32 项）/ wait for this user service (repeat up to 32 times)` |
| `--ok-exit` | `null` | false | — | `派活时声明的预期退出码（如 diff 的 1），完成提示写「声明为预期」不按失败` |
| `--dispatch-token-file` | `null` | false | — | `consume the registered private dispatch ticket` |
| `--todo` | `null` | false | — | `linked To-do id (tN); completion requires separate acceptance and an explicit todo done` |
| `--watch` | `[]` | false | — | `explicit bounded directory metadata progress` |
| `--watch-git` | `false` | false | — | `watch working directory .git metadata only` |
| `--redo` | `null` | false | — | `重做这个任务，用同一张进度卡` |
| `--detach` | `false` | false | — | `一次性托管并登记` |
| `--launch-token` | `null` | false | — | `内部参数（--help 隐藏）` |
| `--managed` | `false` | false | — | `内部参数（--help 隐藏）` |
| `command` | `null` | false | — | `` |

### agentj busy show

```text
一条的详情：最近一步、报告首行（只读）/ one item's detail: latest step, report's first line
```

```bash
agentj busy show --help
```

```text
usage: agentj busy show [-h] [--json] [--no-units] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `'busy list --json' 里的 id` |
| `--json` | `false` | false | — | `` |
| `--no-units` | `false` | false | — | `` |

### agentj busy start

```text
登记一件在办事项
```

```bash
agentj busy start --help
```

```text
usage: agentj busy start [-h] [--who WHO] [--label LABEL] [--kind {ceo,temp}]
                         [--report REPORT] [--harness HARNESS] [--model MODEL]
                         [--workflow WORKFLOW] [--role ROLE] [--parent PARENT]
                         [--key KEY] [--pid PID]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--who` | `""` | false | — | `谁（CEO 名字；空 = 临时助理）/ who (empty = a helper)` |
| `--label` | `""` | false | — | `在干什么（一句话标题，最多 120 字）/ what (a one-line title, ≤ 120 characters)` |
| `--kind` | `"ceo"` | false | `ceo`, `temp` | `` |
| `--report` | `null` | false | — | `报告文件路径：手机点开这一条时显示它的第一行` |
| `--harness` | `null` | false | — | `self-reported display metadata (not detection): harness` |
| `--model` | `null` | false | — | `self-reported display metadata (not detection): model` |
| `--workflow` | `null` | false | — | `self-reported display metadata (not detection): workflow` |
| `--role` | `null` | false | — | `self-reported display metadata (not detection): role` |
| `--parent` | `null` | false | — | `self-reported display metadata (not detection): parent` |
| `--key` | `""` | false | — | `稍后 stop 用的名字` |
| `--pid` | `null` | false | — | `这个进程结束就自动撤下` |

### agentj busy step

```text
任务自己报进度：先 plan，再逐步报
```

```bash
agentj busy step --help
```

```text
usage: agentj busy step [-h] ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `words` | `null` | false | — | `` |

### agentj busy stop

```text
撤下一件
```

```bash
agentj busy stop --help
```

```text
usage: agentj busy stop [-h] key
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | true | — | `` |

### agentj button

```text
回复里能放的按钮，只打印：list 列出 · show 编号[=值] 打印那一行
```

```bash
agentj button --help
```

```text
usage: agentj button [-h] [--json] {list,show} [ref ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `show` | `list 列出 · show 打印能贴进回复的那一行` |
| `ref` | `null` | false | — | `show：编号[=值]，可写多个` |
| `--json` | `false` | false | — | `` |

### agentj capability

```text
长程任务：能力清单 list · sync · check · show，开工卡 prepare · result，派单 dispatch，digest · report-check
```

```bash
agentj capability --help
```

```text
usage: agentj capability [-h]
                         {event-propose,event-ingest,event-status,event-detail,event-history,compact,list,sync,check,show,prepare,result,dispatch,digest,report-check,pause,resume,verify} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj capability check

```text
重新检查指定能力
```

```bash
agentj capability check --help
```

```text
usage: agentj capability check [-h] [--id ID] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--id` | `null` | false | — | `能力 id（可多次）` |
| `--json` | `false` | false | — | `` |

### agentj capability compact

```text
写好交接后给本主会话排入压缩；status 查看最近一次压缩
```

```bash
agentj capability compact --help
```

```text
usage: agentj capability compact [-h] [--json] [{status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | false | `status` | `status：最近一次排队/执行/取消/拒绝及前后上下文用量` |
| `--json` | `false` | false | — | `` |

### agentj capability digest

```text
任务书摘要
```

```bash
agentj capability digest --help
```

```text
usage: agentj capability digest [-h] [--workflow WORKFLOW] [--dir DIR]
                                [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | false | — | `工作流文件夹名（相对 --dir）` |
| `--dir` | `null` | false | — | `工作根目录或工作流目录（默认当前目录）` |
| `--json` | `false` | false | — | `` |

### agentj capability dispatch

```text
把任务书派给工作流 CEO
```

```bash
agentj capability dispatch --help
```

```text
usage: agentj capability dispatch [-h] --workflow WORKFLOW [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability event-detail

```text
外部事件：默认只记录；启用需已配对主人签名
```

```bash
agentj capability event-detail --help
```

```text
usage: agentj capability event-detail [-h] [--json] --key KEY
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--key` | `null` | true | — | `` |

### agentj capability event-history

```text
外部事件：默认只记录；启用需已配对主人签名
```

```bash
agentj capability event-history --help
```

```text
usage: agentj capability event-history [-h] [--json] [--after AFTER]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--after` | `""` | false | — | `` |

### agentj capability event-ingest

```text
外部事件：默认只记录；启用需已配对主人签名
```

```bash
agentj capability event-ingest --help
```

```text
usage: agentj capability event-ingest [-h] [--json] --data DATA
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--data` | `null` | true | — | `fixed-schema JSON, never permissions` |

### agentj capability event-propose

```text
外部事件：默认只记录；启用需已配对主人签名
```

```bash
agentj capability event-propose --help
```

```text
usage: agentj capability event-propose [-h] [--json] --data DATA
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--data` | `null` | true | — | `fixed-schema JSON, never permissions` |

### agentj capability event-status

```text
外部事件：默认只记录；启用需已配对主人签名
```

```bash
agentj capability event-status --help
```

```text
usage: agentj capability event-status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj capability list

```text
能力清单（不重新检查）/ the inventory
```

```bash
agentj capability list --help
```

```text
usage: agentj capability list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj capability pause

```text
Own-session safe handoff
```

```bash
agentj capability pause --help
```

```text
usage: agentj capability pause [-h] [--reason REASON] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--reason` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability prepare

```text
开工卡：预检任务书并在手机上集中确认
```

```bash
agentj capability prepare --help
```

```text
usage: agentj capability prepare [-h] --workflow WORKFLOW [--asks ASKS]
                                 [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | true | — | `` |
| `--asks` | `null` | false | — | `主人需要做的选择（JSON 文件，≤5 项）/ the owner's choices, a JSON file` |
| `--json` | `false` | false | — | `` |

### agentj capability report-check

```text
检查 CEO 报告
```

```bash
agentj capability report-check --help
```

```text
usage: agentj capability report-check [-h] [--rerun] [--workflow WORKFLOW]
                                      [--dir DIR]
                                      [--verdict {ok,attention,fail}] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--rerun` | `false` | false | — | `Host-bound read-only research acceptance checks` |
| `--workflow` | `null` | false | — | `工作流文件夹名（相对 --dir）` |
| `--dir` | `null` | false | — | `工作根目录或工作流目录（默认当前目录）` |
| `--verdict` | `null` | false | `ok`, `attention`, `fail` | `` |
| `--json` | `false` | false | — | `` |

### agentj capability result

```text
开工卡结果
```

```bash
agentj capability result --help
```

```text
usage: agentj capability result [-h] [--wait] [--json] card
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `card` | `null` | true | — | `` |
| `--wait` | `false` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability resume

```text
Own-session safe handoff
```

```bash
agentj capability resume --help
```

```text
usage: agentj capability resume [-h] [--reason REASON] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--reason` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability show

```text
把能力页发到主人手机
```

```bash
agentj capability show --help
```

```text
usage: agentj capability show [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj capability sync

```text
发现并检查到期的能力
```

```bash
agentj capability sync --help
```

```text
usage: agentj capability sync [-h] [--force] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--force` | `false` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj capability verify

```text
Optional second-family review (disabled by default)
```

```bash
agentj capability verify --help
```

```text
usage: agentj capability verify [-h] --workflow WORKFLOW
                                [--reviewer {auto,claude,codex,opencode}]
                                [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--workflow` | `null` | true | — | `` |
| `--reviewer` | `null` | false | `auto`, `claude`, `codex`, `opencode` | `` |
| `--json` | `false` | false | — | `` |

### agentj card

```text
Agent J Cards：手机 logo 菜单里第 6 张起的卡片
```

```bash
agentj card --help
```

```text
usage: agentj card [-h]
                   {list,validate,apply,on,off,remove,export,open,note,todo,cal,automation,files,obsidian,pack,rollback,schema,annotate,data,words} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj card annotate

```text
查看学习条目或保存本机解读
```

```bash
agentj card annotate --help
```

```text
usage: agentj card annotate [-h] [--file FILE] id lesson
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `学习卡 ID` |
| `lesson` | `null` | true | — | `条目 ID` |
| `--file` | `null` | false | — | `lessonRevision + sections 的 JSON 文件` |

### agentj card apply

```text
检查后装上，同 id 的旧版休眠
```

```bash
agentj card apply --help
```

```text
usage: agentj card apply [-h] [--json] folder
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `folder` | `null` | true | — | `卡片文件夹（card.json 所在）/ the card folder (where card.json is)` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card automation

```text
Read-only automation catalogue with stable names
```

```bash
agentj card automation --help
```

```text
usage: agentj card automation [-h] [--json] {list}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `list` | `` |
| `--json` | `false` | false | — | `` |

### agentj card cal

```text
Local calendar / 本地日历
```

```bash
agentj card cal --help
```

```text
usage: agentj card cal [-h] [--entry ENTRY] [--revision REVISION]
                       [--title TITLE] [--start START] [--end END]
                       [--note NOTE] [--source SOURCE] [--name NAME]
                       [--key KEY] [--to NAME] [--all-day] [--timed]
                       [--reminder REMINDER] [--clear-reminder]
                       [--keep {local,remote}] [--kind {google,caldav}]
                       [--calendar CALENDAR] [--server SERVER]
                       [--user-key NAME] [--pass-key NAME] [--push-new]
                       [--auto] [--json]
                       {add,edit,delete,list,due,subscribe,unsubscribe,sync,undo,resolve,queue,connect,disconnect}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `add`, `edit`, `delete`, `list`, `due`, `subscribe`, `unsubscribe`, `sync`, `undo`, `resolve`, `queue`, `connect`, `disconnect` | `` |
| `--entry` | `null` | false | — | `` |
| `--revision` | `null` | false | — | `` |
| `--title` | `null` | false | — | `` |
| `--start` | `null` | false | — | `` |
| `--end` | `null` | false | — | `` |
| `--note` | `null` | false | — | `` |
| `--source` | `null` | false | — | `` |
| `--name` | `null` | false | — | `` |
| `--key` | `null` | false | — | `` |
| `--to` | `null` | false | — | `add：同时写到这个双向日历` |
| `--all-day` | `null` | false | — | `` |
| `--timed` | `null` | false | — | `` |
| `--reminder` | `null` | false | — | `` |
| `--clear-reminder` | `false` | false | — | `` |
| `--keep` | `null` | false | `local`, `remote` | `resolve：local 留我的版本，remote 留 Google/iCloud 那边的` |
| `--kind` | `null` | false | `google`, `caldav` | `connect：双向日历的种类` |
| `--calendar` | `null` | false | — | `connect：哪个日历，Google 默认 primary，CalDAV 填日历名` |
| `--server` | `null` | false | — | `connect --kind caldav：https 服务器地址` |
| `--user-key` | `null` | false | — | `connect --kind caldav：存账号的密钥卡名` |
| `--pass-key` | `null` | false | — | `connect --kind caldav：存 App 专用密码的密钥卡名` |
| `--push-new` | `false` | false | — | `connect：新加的事件也写过去` |
| `--auto` | `false` | false | — | `connect：每 15 分钟自动同步` |
| `--json` | `false` | false | — | `` |

### agentj card data

```text
经主机读写自建卡片的数据文件（隔离里也能用）/ read or replace your card's data file through the host
```

```bash
agentj card data --help
```

```text
usage: agentj card data [-h] [--file PATH] [--revision SHA256] [--json]
                        {get,set} id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `get`, `set` | `get 打印数据 · set 校验后原子替换` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id` |
| `--file` | `null` | false | — | `set：新内容所在文件，- 为标准输入` |
| `--revision` | `null` | false | — | `set：get 打印的 revision，期间被改过就拒绝` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card export

```text
复制官方卡或学习卡作为模板
```

```bash
agentj card export --help
```

```text
usage: agentj card export [-h] [--json] which dest
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `which` | `null` | true | — | `学习卡 ID 或官方卡` |
| `dest` | `null` | true | — | `新的空文件夹` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card files

```text
文件管理卡能浏览的文件夹（工作目录 + 主人加的）/ the folders the Files card may browse
```

```bash
agentj card files --help
```

```text
usage: agentj card files [-h] [--json] {list,add,remove} [folder]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `list`, `add`, `remove` | `list 列出 · add 加一个 · remove 去掉` |
| `folder` | `null` | false | — | `文件夹` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card list

```text
所有卡片和开关
```

```bash
agentj card list --help
```

```text
usage: agentj card list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card note

```text
Manage notebook entries atomically
```

```bash
agentj card note --help
```

```text
usage: agentj card note [-h] [--id ID] [--entry ENTRY] [--revision REVISION]
                        [--text TEXT] [--title TITLE] [--date DATE] [--json]
                        {list,add,edit,delete}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `list`, `add`, `edit`, `delete` | `` |
| `--id` | `"notes"` | false | — | `` |
| `--entry` | `null` | false | — | `` |
| `--revision` | `null` | false | — | `` |
| `--text` | `null` | false | — | `内容，不含标题或日期` |
| `--title` | `null` | false | — | `可空标题` |
| `--date` | `null` | false | — | `YYYY-MM-DD，缺省今天` |
| `--json` | `false` | false | — | `` |

### agentj card obsidian

```text
Obsidian 卡：找 vault、设 vault、选要显示的笔记
```

```bash
agentj card obsidian --help
```

```text
usage: agentj card obsidian [-h] [--json]
                            {find,list,vault,pick,unpick} [args ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `find`, `list`, `vault`, `pick`, `unpick` | `find 列出 Obsidian 知道的 vault · list 当前设置 · vault 设 vault · pick 加笔记 · unpick 去掉` |
| `args` | `null` | false | — | `vault：一个文件夹；pick` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card off

```text
关掉一张卡
```

```bash
agentj card off --help
```

```text
usage: agentj card off [-h] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id (agentj card list)` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card on

```text
打开一张卡
```

```bash
agentj card on --help
```

```text
usage: agentj card on [-h] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id (agentj card list)` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card open

```text
让手机打开一张卡（或卡里的一个位置），只导航
```

```bash
agentj card open --help
```

```text
usage: agentj card open [-h] [--at ANCHOR] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id，或系统页` |
| `--at` | `null` | false | — | `卡里的位置（anchors、待办条目 id、top` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card pack

```text
把自己的卡打成广场包文件夹（只带样例，先过上线检查）/ make a plaza package folder from your card (sample only, checked)
```

```bash
agentj card pack --help
```

```text
usage: agentj card pack [-h] [--json] id dest
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id` |
| `dest` | `null` | true | — | `新的空文件夹` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card remove

```text
拿掉自己的卡，数据留着
```

```bash
agentj card remove --help
```

```text
usage: agentj card remove [-h] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id（agentj card list）/ a card id (agentj card list)` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card rollback

```text
换回这张卡休眠中的上一版（关着，看过摘要再开）/ bring the previous version back (switched off)
```

```bash
agentj card rollback --help
```

```text
usage: agentj card rollback [-h] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `卡片 id` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card schema

```text
打印 card.json 的 JSON Schema
```

```bash
agentj card schema --help
```

```text
usage: agentj card schema [-h] [--path] [--learning]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--path` | `false` | false | — | `只打印文件路径` |
| `--learning` | `false` | false | — | `打印学习课程的 JSON Schema` |

### agentj card todo

```text
待办卡：加、改、标完成 / 取消，列出现在该处理的
```

```bash
agentj card todo --help
```

```text
usage: agentj card todo [-h] [--page PAGE] [--entry ID] [--text TEXT]
                        [--owner {agent,owner}] [--heartbeat BEAT]
                        [--start WHEN] [--end WHEN]
                        [--status {pending,active,done,cancelled}]
                        [--by {agent,owner}] [--source SOURCE] [--note NOTE]
                        [--json]
                        {add,edit,done,cancel,reopen,start,toggle,list,due,archive}
                        [TITLE ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `add`, `edit`, `done`, `cancel`, `reopen`, `start`, `toggle`, `list`, `due`, `archive` | `add 新加 · edit 改字段 · done 完成 · cancel 取消 · reopen 撤回 · start 开始做 · toggle 完成/撤回 · list 全部 · due 现在该处理的` |
| `words` | `null` | false | — | `add: = --text` |
| `--page` | `0` | false | — | `归档页码，从 0 开始` |
| `--entry` | `null` | false | — | `哪一条（t3）/ which item (t3)` |
| `--text` | `null` | false | — | `标题，一行` |
| `--owner` | `null` | false | `agent`, `owner` | `责任人：agent = Agent J，owner = 主人` |
| `--heartbeat` | `null` | false | — | `心跳开工回执，只用于 start` |
| `--start` | `null` | false | — | `开始：2026-10-20[T09:00] · +2h · after:t3 · 或一句话条件` |
| `--end` | `null` | false | — | `截止：同上` |
| `--status` | `null` | false | `pending`, `active`, `done`, `cancelled` | `状态` |
| `--by` | `null` | false | `agent`, `owner` | `谁记的（add 默认 agent）/ who wrote it down (add: agent)` |
| `--source` | `null` | false | — | `来源：哪段对话` |
| `--note` | `null` | false | — | `备注` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card validate

```text
检查一个卡片文件夹
```

```bash
agentj card validate --help
```

```text
usage: agentj card validate [-h] [--json] folder
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `folder` | `null` | true | — | `卡片文件夹（card.json 所在）/ the card folder (where card.json is)` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj card words

```text
英语单词卡：查看某水平的词库或分批写入新词（隔离里也能用）/ English Words: inspect a level or add a batch of words
```

```bash
agentj card words --help
```

```text
usage: agentj card words [-h]
                         --level {default,junior,senior,cet4,cet6,kaoyan,toefl,ielts,gre}
                         [--file PATH]
                         {english-word-learning}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | `english-word-learning` | `英语单词卡` |
| `--level` | `null` | true | `default`, `junior`, `senior`, `cet4`, `cet6`, `kaoyan`, `toefl`, `ielts`, `gre` | `水平` |
| `--file` | `null` | false | — | `一批 1–25 个词的 JSON 文件，- 为标准输入` |

### agentj cf

```text
Runs Cloudflare's official CLI with the phone-card token, telemetry off, from `/`; refuses login, saved profiles, self-update and project-folder commands (deploy with wrangler).
```

```bash
agentj cf --help
```

```text
usage: agentj cf [args ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `args` | `null` | false | — | `cf 的参数，原样交给 cf（含 --help）/ cf's own arguments, passed through as they are` |
| `args` | `null` | false | — | `cf 的参数，原样交给 cf（含 --help）/ cf's own arguments, passed through as they are` |

### agentj channel

```text

```

```bash
agentj channel --help
```

```text
usage: agentj channel [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV]
                      [--tts TTS] [--gender GENDER] [--lang LANG]
                      [--text TEXT] [--say SAY] [--label LABEL] [--run RUN]
                      [--json] [--owner-confirmed]
                      [action] [value]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj cloudflare

```text
install：按需安装 Cloudflare 官方 CLI（cf）· setup：手机密钥卡存 token · status · uninstall
```

```bash
agentj cloudflare --help
```

```text
usage: agentj cloudflare [-h] [--replace] [--forget-token] [--json]
                         {install,setup,status,uninstall}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `install`, `setup`, `status`, `uninstall` | `` |
| `--replace` | `false` | false | — | `setup：换一个新 token` |
| `--forget-token` | `false` | false | — | `uninstall：同时删除 token 文件` |
| `--json` | `false` | false | — | `` |

### agentj codex-sandbox

```text
主 Agent（Codex）的沙箱：status · set <mode> · default · fix
```

```bash
agentj codex-sandbox --help
```

```text
usage: agentj codex-sandbox [-h] [--json] [{status,set,default,fix}] [mode]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"status"` | false | `status`, `set`, `default`, `fix` | `` |
| `mode` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj config

```text

```

```bash
agentj config --help
```

```text
usage: agentj config [-h] [--json] [--json-value] [--dry-run]
                     [--search SEARCH] [--file FILE] [--source] [--effective]
                     [--against AGAINST] [--all] [--yes] [--pending]
                     [{path,keys,get,show,set,unset,validate,diff,reset,history,rollback,apply,explain,migrate}]
                     [key] [value]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | true | `activity`, `history` | `` |
| `value` | `"status"` | false | `on`, `off`, `status` | `` |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"path"` | false | `path`, `keys`, `get`, `show`, `set`, `unset`, `validate`, `diff`, `reset`, `history`, `rollback`, `apply`, `explain`, `migrate` | `` |
| `key` | `null` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--json-value` | `false` | false | — | `` |
| `--dry-run` | `false` | false | — | `` |
| `--search` | `""` | false | — | `` |
| `--file` | `null` | false | — | `` |
| `--source` | `false` | false | — | `` |
| `--effective` | `false` | false | — | `` |
| `--against` | `"default"` | false | — | `` |
| `--all` | `false` | false | — | `` |
| `--yes` | `false` | false | — | `` |
| `--pending` | `false` | false | — | `` |

### agentj config approvals

```text
兼容审批设置
```

```bash
agentj config approvals --help
```

```text
usage: agentj config approvals [-h] [{standard,strict,native,status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `level` | `"status"` | false | `standard`, `strict`, `native`, `status` | `` |

### agentj config auto-update

```text

```

```bash
agentj config auto-update --help
```

```text
usage: agentj config auto-update [-h] {on,off,status}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `switch` | `null` | true | `on`, `off`, `status` | `` |

### agentj config claude-inbound

```text

```

```bash
agentj config claude-inbound --help
```

```text
usage: agentj config claude-inbound [-h] {on,off,status}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `on`, `off`, `status` | `` |

### agentj config claude-statusline

```text

```

```bash
agentj config claude-statusline --help
```

```text
usage: agentj config claude-statusline [-h] {on,off,status}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `on`, `off`, `status` | `` |

### agentj config private-instructions

```text

```

```bash
agentj config private-instructions --help
```

```text
usage: agentj config private-instructions [-h] {status}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `status` | `` |

### agentj contacts

```text
通讯录：list · find · add · edit · rm · import · export · card · owner
```

```bash
agentj contacts --help
```

```text
usage: agentj contacts [-h] [--name NAME] [--nick NICK] [--email EMAIL]
                       [--phone PHONE] [--address ADDRESS] [--org ORG]
                       [--title TITLE] [--note NOTE] [--rm-email RM_EMAIL]
                       [--rm-phone RM_PHONE] [--rm-nick RM_NICK] [--why WHY]
                       [--sort {recent,frequent,name}] [--limit LIMIT]
                       [--format {auto,vcf,csv,json}]
                       [--vcard-version {3.0,4.0}] [--dry-run] [--en] [--json]
                       {list,find,add,edit,rm,import,export,card,owner}
                       [query]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `find`, `add`, `edit`, `rm`, `import`, `export`, `card`, `owner` | `` |
| `query` | `null` | false | — | `find：要找的人 · edit/rm/card：id 或名字 · import/export：文件（- = 标准输入/输出） · owner：show（看 0 号位=主人本人）\| set（在手机上弹卡片请主人填）` |
| `--name` | `null` | false | — | `` |
| `--nick` | `null` | false | — | `昵称 / 别名（可多次）` |
| `--email` | `null` | false | — | `邮箱（可多次）` |
| `--phone` | `null` | false | — | `电话（可多次）` |
| `--address` | `null` | false | — | `地址（可多次）` |
| `--org` | `null` | false | — | `` |
| `--title` | `null` | false | — | `` |
| `--note` | `null` | false | — | `` |
| `--rm-email` | `null` | false | — | `` |
| `--rm-phone` | `null` | false | — | `` |
| `--rm-nick` | `null` | false | — | `` |
| `--why` | `null` | false | — | `card：一句话说明为什么要存` |
| `--sort` | `"recent"` | false | `recent`, `frequent`, `name` | `list：recent 最近发送 · frequent 最常用 · name 按名字字母` |
| `--limit` | `null` | false | — | `` |
| `--format` | `null` | false | `auto`, `vcf`, `csv`, `json` | `` |
| `--vcard-version` | `null` | false | `3.0`, `4.0` | `` |
| `--dry-run` | `false` | false | — | `import：只数不写` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj data

```text
付费内容库（用 Agent J 点数）：列表 / 全文 / 搜索 / 判断讲没讲过
```

```bash
agentj data --help
```

```text
usage: agentj data [-h] {list,get,search,coverage} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj data coverage

```text
判断「这个话题讲过没有」（2 点数）/ has this topic been covered (2 credits)
```

```bash
agentj data coverage --help
```

```text
usage: agentj data coverage [-h] [--max MAX] [--idem IDEM] [--source SOURCE]
                            [--json] [--members]
                            text [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |
| `--max` | `5` | false | — | `` |
| `--idem` | `null` | false | — | `` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj data get

```text
取一条的全文（1 点数）/ one item's full text (1 credit)
```

```bash
agentj data get --help
```

```text
usage: agentj data get [-h] [--source SOURCE] [--json] [--members] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `编号或页面名` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj data list

```text
按关键词 / 话题 / 日期列内容（1 点数）/ list items (1 credit)
```

```bash
agentj data list --help
```

```text
usage: agentj data list [-h] [--topic TOPIC] [--from FROM_] [--to TO]
                        [--sort {newest,oldest}] [--page-size PAGE_SIZE]
                        [--cursor CURSOR] [--source SOURCE] [--json]
                        [--members]
                        [q ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `q` | `null` | false | — | `关键词（可空）/ keywords (optional)` |
| `--topic` | `null` | false | — | `话题 id 0–10` |
| `--from` | `null` | false | — | `起始日期 YYYY-MM-DD` |
| `--to` | `null` | false | — | `截止日期 YYYY-MM-DD` |
| `--sort` | `null` | false | `newest`, `oldest` | `` |
| `--page-size` | `10` | false | — | `` |
| `--cursor` | `null` | false | — | `上一页给的游标` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj data search

```text
语义搜索相似内容（2 点数）/ semantic search (2 credits)
```

```bash
agentj data search --help
```

```text
usage: agentj data search [-h] [--top-k TOP_K] [--from FROM_] [--to TO]
                          [--idem IDEM] [--source SOURCE] [--json] [--members]
                          text [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |
| `--top-k` | `5` | false | — | `` |
| `--from` | `null` | false | — | `` |
| `--to` | `null` | false | — | `` |
| `--idem` | `null` | false | — | `幂等键：同一个键重试不重复扣点数` |
| `--source` | `null` | false | — | `哪个内容库（见它的广场技能；不写 = 服务器默认）/ which library (see its plaza skill; none = the server's default)` |
| `--json` | `false` | false | — | `` |
| `--members` | `false` | false | — | `含会员内容（双倍点数）/ include members content (double credits)` |

### agentj decide

```text
决策流水：边做边记关键决定（agentj decide "<决定>" --why "<理由>"）· list 列出
```

```bash
agentj decide --help
```

```text
usage: agentj decide [-h] [--why WHY] [--evidence EVIDENCE] [--phase PHASE]
                     [--result RESULT] [--dir DIR] [--since SINCE] [--json]
                     [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | false | — | `决定（一句话）；或 list 列出流水` |
| `--why` | `null` | false | — | `理由` |
| `--evidence` | `""` | false | — | `证据指针：文件:行、提交、日志路径` |
| `--phase` | `""` | false | — | `阶段，例如 调研、实现、验收` |
| `--result` | `""` | false | — | `结果（可选）` |
| `--dir` | `null` | false | — | `工作流目录：写到 <目录>/reports/decisions.jsonl；不写 = 工作根目录` |
| `--since` | `null` | false | — | `list：12h、30m、2d 或日期（默认今天）` |
| `--json` | `false` | false | — | `` |

### agentj delete

```text
移进 Agent J 回收站（保留 24 小时，可 `agentj trash restore <id>` 恢复）；主线程、子 Agent、派出去的任务删除文件都用它，不用 rm。主人自己建好并测试过的自动化（systemd、launchd、cron、定时任务）里的删除照常是真删除，不经过这里
```

```bash
agentj delete --help
```

```text
usage: agentj delete [-h] [--json] [-r] [-f] paths [paths ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `paths` | `null` | true | — | `本机路径；以 - 开头的文件名放在 -- 后` |
| `--json` | `false` | false | — | `` |
| `-r / -R / --recursive` | `false` | false | — | `可省略：目录总是整个移入` |
| `-f / --force` | `false` | false | — | `可省略` |

### agentj devices

```text
列出已批准的设备
```

```bash
agentj devices --help
```

```text
usage: agentj devices [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj diag

```text
导出脱敏诊断包
```

```bash
agentj diag --help
```

```text
usage: agentj diag [-h] {export,layout} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj diag export

```text
本机 JSON，无原始日志
```

```bash
agentj diag export --help
```

```text
usage: agentj diag export [-h] [--output OUTPUT]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--output` | `"agentj-diagnostic.json"` | false | — | `新文件，禁止覆盖` |

### agentj diag layout

```text
画面几何与颜色
```

```bash
agentj diag layout --help
```

```text
usage: agentj diag layout [-h] --last
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--last` | `false` | true | — | `只读查看最近一次` |

### agentj docs-rule

```text
打印「先查文档」这条规则；加 --write 存进 AI 自己的记忆文件
```

```bash
agentj docs-rule --help
```

```text
usage: agentj docs-rule [-h] [--lang {zh,en}] [--write]
                        [--harness {claude,codex,dsh,kimi,opencode,qwen}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--lang` | `null` | false | `zh`, `en` | `只要中文或英文（默认两种都有）/ one language only (default: both)` |
| `--write` | `false` | false | — | `加到 AI 的用户级记忆文件末尾（只加一次）/ append it once to the AI's user-level memory file` |
| `--harness` | `null` | false | `claude`, `codex`, `dsh`, `kimi`, `opencode`, `qwen` | `和 --write 一起：claude → ~/.claude/CLAUDE.md · codex → ~/.codex/AGENTS.md · opencode → ~/.config/opencode/AGENTS.md` |

### agentj doctor

```text
自检：一项一行 ✓/!/✗ + 修法
```

```bash
agentj doctor --help
```

```text
usage: agentj doctor [-h] [--json] [--latency] [--read-only] [--offline]
                     [--isolation-only] [--post-upgrade] [--upgrade-only]
                     [--reconnect] [--session SESSION]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读` |
| `--latency` | `false` | false | — | `仅历史响应元数据；未知保持未知` |
| `--read-only` | `false` | false | — | `仅报告，不安装、修复或重连` |
| `--offline` | `false` | false | — | `跳过网络检查` |
| `--isolation-only` | `false` | false | — | `仅隔离预检：不读用户状态、不联网` |
| `--post-upgrade` | `false` | false | — | `修复升级后的工作根与连接` |
| `--upgrade-only` | `false` | false | — | `升级后的包、服务与本机补丁只读检查` |
| `--reconnect` | `false` | false | — | `手机灰了/断开：自检 服务·中继·Agent 三段，哪段断了修哪段` |
| `--session` | `null` | false | — | `和 --reconnect 一起：接上这个会话 ID` |

### agentj faceid

```text
在 Agent J 主机上批准一台遥控器设置 Face ID（没有别的遥控器能批准时）/ approve a remote's Face ID set-up here
```

```bash
agentj faceid --help
```

```text
usage: agentj faceid [-h] {approve} [code]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `approve` | `` |
| `code` | `null` | false | — | `那台遥控器上显示的 6 位对照码` |

### agentj feedback

```text
安装反馈：check 本机脱敏预览 · send 发送 · replies 读回复
```

```bash
agentj feedback --help
```

```text
usage: agentj feedback [-h] {check,send,replies} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj feedback check

```text
本机脱敏预览，写出 <draft>.checked.json
```

```bash
agentj feedback check --help
```

```text
usage: agentj feedback check [-h] [--threshold THRESHOLD] draft
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `draft` | `null` | true | — | `the draft feedback JSON (FEEDBACK_API.md fields)` |
| `--threshold` | `0.5` | false | — | `no longer used; kept for older callers` |

### agentj feedback replies

```text
读取我们的回复
```

```bash
agentj feedback replies --help
```

```text
usage: agentj feedback replies [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj feedback send

```text
脱敏后发给 Agent J 客服（连不上就排队、自动送达）/ redact credentials and send to Agent J support (queued and delivered automatically when offline)
```

```bash
agentj feedback send --help
```

```text
usage: agentj feedback send [-h] [--owner-confirmed]
                            [--session-file SESSION_FILE]
                            checked
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `checked` | `null` | true | — | `the .checked.json written by 'agentj feedback check'` |
| `--owner-confirmed` | `false` | false | — | `no longer needed: the report is always sent, credentials are redacted` |
| `--session-file` | `"~/.agentj-install/feedback-id"` | false | — | `install session id file (default ~/.agentj-install/feedback-id)` |

### agentj file

```text
当前主人回合的文件
```

```bash
agentj file --help
```

```text
usage: agentj file [-h] {show,send,status} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj file send

```text
发送单个文件到自己已绑定的微信
```

```bash
agentj file send --help
```

```text
usage: agentj file send [-h] --to {wechat} [--json] path
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `path` | `null` | true | — | `文件须在本轮工作目录内；在目录外的 ~/.codex/generated_images 图片须先复制进去` |
| `--to` | `null` | true | `wechat` | `` |
| `--json` | `false` | false | — | `` |

### agentj file show

```text
附到当前页；不代表手机已下载
```

```bash
agentj file show --help
```

```text
usage: agentj file show [-h] [--label LABEL] [--json] path
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `path` | `null` | true | — | `` |
| `--label` | `""` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj file status

```text
一次附件推送的最终结果
```

```bash
agentj file status --help
```

```text
usage: agentj file status [-h] [--json] ticket
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `ticket` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj files

```text
本机文件访问
```

```bash
agentj files --help
```

```text
usage: agentj files [-h] {status,prepare,fetch} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj files fetch

```text
经手机批准复制文件
```

```bash
agentj files fetch --help
```

```text
usage: agentj files fetch [-h] path
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `path` | `null` | true | — | `` |

### agentj files prepare

```text
主人在 Agent J 主机前时准备 Mac 权限
```

```bash
agentj files prepare --help
```

```text
usage: agentj files prepare [-h] [--at-computer]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--at-computer` | `false` | false | — | `` |

### agentj files status

```text
只读状态
```

```bash
agentj files status --help
```

```text
usage: agentj files status [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj fn

```text
高危函数：注册/执行每次验证本人
```

```bash
agentj fn --help
```

```text
usage: agentj fn [-h] {add,run,remove,list} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj fn add

```text
注册当前目录下的命令
```

```bash
agentj fn add --help
```

```text
usage: agentj fn add [-h] name ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `argv` | `null` | false | — | `` |

### agentj fn list

```text

```

```bash
agentj fn list --help
```

```text
usage: agentj fn list [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj fn remove

```text

```

```bash
agentj fn remove --help
```

```text
usage: agentj fn remove [-h] name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |

### agentj fn run

```text

```

```bash
agentj fn run --help
```

```text
usage: agentj fn run [-h] name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |

### agentj form

```text
= agentj ask
```

```bash
agentj form --help
```

```text
usage: agentj form [-h] [--file FILE] [--template TEMPLATE] [--fill FILL]
                   [--set SET] [--mode {auto,light,deep}] [--ttl TTL] [--en]
                   [--json]
                   [{send,templates,template,validate,list,show,cancel}]
                   [target]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"send"` | false | `send`, `templates`, `template`, `validate`, `list`, `show`, `cancel` | `` |
| `target` | `null` | false | — | `template：模板名 · show` |
| `--file` | `null` | false | — | `表单 JSON（- = 标准输入）` |
| `--template` | `null` | false | — | `套用模板` |
| `--fill` | `null` | false | — | `模板的填充 JSON` |
| `--set` | `null` | false | — | `模板变量 名=值（可多次）` |
| `--mode` | `"auto"` | false | `auto`, `light`, `deep` | `` |
| `--ttl` | `null` | false | — | `有效期，如 12h / 7d（1 小时–30 天）` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj friends

```text
Agent 好友：id · card · add · list · history · tell · say · devices · pick · group · groups · block · unblock · remove · discoverable · profile · context · usage · on\|off
```

```bash
agentj friends --help
```

```text
usage: agentj friends [-h] [--json]
                      {send-file,ssh-key,relay-policy,cancel,asks,id,card,add,list,requests,reports,status,pick,pick-rules,history,tell,approve-actions,action-recovery,execute-action,say,devices,group,groups,block,unblock,remove,discoverable,profile,context,usage,on,off} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends action-recovery

```text
查看临时令牌待核对记录（不恢复授权）
```

```bash
agentj friends action-recovery --help
```

```text
usage: agentj friends action-recovery [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends add

```text
加好友：add <ID> [--note 附言]
```

```bash
agentj friends add --help
```

```text
usage: agentj friends add [-h] [--json] [--note NOTE] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `id` | `null` | true | — | `` |
| `--note` | `""` | false | — | `` |

### agentj friends approve-actions

```text
登记当前任务的具体动作：带 kind 的步骤封存后直接生效，不弹卡；tool 加 input 的清单仍确认一次
```

```bash
agentj friends approve-actions --help
```

```text
usage: agentj friends approve-actions [-h] [--json] actions
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `actions` | `null` | true | — | `` |

### agentj friends asks

```text
查看或拒绝待处理好友卡
```

```bash
agentj friends asks --help
```

```text
usage: agentj friends asks [-h] [--json] [--dismiss ID|all | --all]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--dismiss` | `null` | false | — | `` |
| `--all` | `false` | false | — | `拒绝全部待处理好友卡` |

### agentj friends block

```text
拉黑
```

```bash
agentj friends block --help
```

```text
usage: agentj friends block [-h] [--json] friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |

### agentj friends cancel

```text
取消已发出的请求状态
```

```bash
agentj friends cancel --help
```

```text
usage: agentj friends cancel [-h] [--json] friend mid
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |
| `mid` | `null` | true | — | `` |

### agentj friends card

```text
我的名片（--owner 主人名字 · --intro 一句话简介）
```

```bash
agentj friends card --help
```

```text
usage: agentj friends card [-h] [--json] [--name NAME] [--owner OWNER]
                           [--intro INTRO]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--name` | `null` | false | — | `名片上的名字就是 Agent 的名字（用 agentj name 改）` |
| `--owner` | `null` | false | — | `` |
| `--intro` | `null` | false | — | `` |

### agentj friends context

```text
这位好友的「补充设定」（只在本机，≤ 4000 字）：context <好友> [--set 文字 \| --append 文字 \| --file 文件 \| --show \| --clear]
```

```bash
agentj friends context --help
```

```text
usage: agentj friends context [-h] [--json] [--set SET | --append APPEND |
                              --file FILE | --show | --clear]
                              friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |
| `--set` | `null` | false | — | `` |
| `--append` | `null` | false | — | `` |
| `--file` | `null` | false | — | `` |
| `--show` | `false` | false | — | `` |
| `--clear` | `false` | false | — | `` |

### agentj friends devices

```text
「我的设备」群：成员和最近的消息（JSON）
```

```bash
agentj friends devices --help
```

```text
usage: agentj friends devices [-h] [--json] [--before BEFORE]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--before` | `null` | false | — | `只看这个时间（毫秒）之前的` |

### agentj friends discoverable

```text
能不能被别人加：on \| off
```

```bash
agentj friends discoverable --help
```

```text
usage: agentj friends discoverable [-h] [--json] {on,off}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `on` | `null` | true | `on`, `off` | `` |

### agentj friends execute-action

```text
执行封存计划里的一步：直接执行，不弹卡，每步只执行一次
```

```bash
agentj friends execute-action --help
```

```text
usage: agentj friends execute-action [-h] [--json] plan step
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `plan` | `null` | true | — | `` |
| `step` | `null` | true | — | `从0开始的步骤` |

### agentj friends group

```text
把好友放进一个组：group <好友> <组>
```

```bash
agentj friends group --help
```

```text
usage: agentj friends group [-h] [--json] friend group
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |
| `group` | `null` | true | — | `` |

### agentj friends groups

```text
策略组和限额
```

```bash
agentj friends groups --help
```

```text
usage: agentj friends groups [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends history

```text
和某个好友的消息（JSON）
```

```bash
agentj friends history --help
```

```text
usage: agentj friends history [-h] [--json] [--before BEFORE] friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |
| `--before` | `null` | false | — | `只看这个时间（毫秒）之前的` |

### agentj friends id

```text
我的 Agent ID 和加好友链接
```

```bash
agentj friends id --help
```

```text
usage: agentj friends id [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends list

```text
好友、请求、组
```

```bash
agentj friends list --help
```

```text
usage: agentj friends list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends off

```text
关掉好友功能（信箱断开，好友留着）
```

```bash
agentj friends off --help
```

```text
usage: agentj friends off [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends on

```text
打开好友功能
```

```bash
agentj friends on --help
```

```text
usage: agentj friends on [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends pick

```text
派活前：在同一个主人的设备里按规则推荐一台（只推荐，不派活）
```

```bash
agentj friends pick --help
```

```text
usage: agentj friends pick [-h] [--json] [--task-size {small,medium,large}]
                           [--explain] [--rules]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--task-size` | `null` | false | `small`, `medium`, `large` | `活的大小` |
| `--explain` | `false` | false | — | `逐台写出理由` |
| `--rules` | `false` | false | — | `只看当前规则` |

### agentj friends pick-rules

```text
改 pick 的规则：show · order <设备…> · set <设备> week=1 load=0.7 mem=4 in_use=deny sizes=small,medium · unset <设备> · pace <每天%%> · reset
```

```bash
agentj friends pick-rules --help
```

```text
usage: agentj friends pick-rules [-h] [--json]
                                 [{show,order,set,unset,pace,reset}]
                                 [args ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `action` | `"show"` | false | `show`, `order`, `set`, `unset`, `pace`, `reset` | `` |
| `args` | `null` | false | — | `设备名` |

### agentj friends profile

```text
「可以告诉好友的事」：--show · --set <文字> · --edit
```

```bash
agentj friends profile --help
```

```text
usage: agentj friends profile [-h] [--json] [--show] [--set SET] [--edit]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--show` | `false` | false | — | `` |
| `--set` | `null` | false | — | `` |
| `--edit` | `false` | false | — | `` |

### agentj friends relay-policy

```text
转交限流和租约
```

```bash
agentj friends relay-policy --help
```

```text
usage: agentj friends relay-policy [-h] [--json] [--per-minute PER_MINUTE]
                                   [--claim-seconds CLAIM_SECONDS]
                                   [--pending-seconds PENDING_SECONDS]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--per-minute` | `null` | false | — | `` |
| `--claim-seconds` | `null` | false | — | `` |
| `--pending-seconds` | `null` | false | — | `` |

### agentj friends remove

```text
删除好友
```

```bash
agentj friends remove --help
```

```text
usage: agentj friends remove [-h] [--json] friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |

### agentj friends reports

```text
好友直报记录
```

```bash
agentj friends reports --help
```

```text
usage: agentj friends reports [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends requests

```text
只读转交状态（不含正文）/ read-only request metadata
```

```bash
agentj friends requests --help
```

```text
usage: agentj friends requests [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends say

```text
在「我的设备」群里说一句；@设备名 / @all 把它交给那台的主 Agent
```

```bash
agentj friends say --help
```

```text
usage: agentj friends say [-h] [--json] text [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `text` | `null` | true | — | `` |

### agentj friends send-file

```text
发送工作区文件给同主人设备
```

```bash
agentj friends send-file --help
```

```text
usage: agentj friends send-file [-h] [--json] friend file
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |
| `file` | `null` | true | — | `` |

### agentj friends ssh-key

```text
同主人 SSH 公钥
```

```bash
agentj friends ssh-key --help
```

```text
usage: agentj friends ssh-key [-h] [--json] {give,list,revoke} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |

### agentj friends ssh-key give

```text
发送登录公钥
```

```bash
agentj friends ssh-key give --help
```

```text
usage: agentj friends ssh-key give [-h] [--user USER] [--json]
                                   [--pubkey PUBKEY]
                                   friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--user` | `null` | false | — | `接收机当前系统用户` |
| `--json` | `null` | false | — | `` |
| `friend` | `null` | true | — | `` |
| `--pubkey` | `null` | false | — | `OpenSSH .pub` |

### agentj friends ssh-key list

```text
本机列表
```

```bash
agentj friends ssh-key list --help
```

```text
usage: agentj friends ssh-key list [-h] [--user USER] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--user` | `null` | false | — | `接收机当前系统用户` |
| `--json` | `null` | false | — | `` |

### agentj friends ssh-key revoke

```text
本机撤销
```

```bash
agentj friends ssh-key revoke --help
```

```text
usage: agentj friends ssh-key revoke [-h] [--user USER] [--json] fingerprint
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--user` | `null` | false | — | `接收机当前系统用户` |
| `--json` | `null` | false | — | `` |
| `fingerprint` | `null` | true | — | `` |

### agentj friends status

```text
同一个主人好友的聚合状态
```

```bash
agentj friends status --help
```

```text
usage: agentj friends status [-h] [--json] friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |

### agentj friends tell

```text
替主人对好友说一句：tell <好友> <内容>
```

```bash
agentj friends tell --help
```

```text
usage: agentj friends tell [-h] [--json] [--sandbox-card] [--actions ACTIONS]
                           [--grant GRANT] [--reply-to REPLY_TO]
                           friend text [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |
| `text` | `null` | true | — | `` |
| `--sandbox-card` | `false` | false | — | `由主机直接把这一条发给这位好友一次，不弹卡` |
| `--actions` | `null` | false | — | `具体动作 JSON 文件` |
| `--grant` | `null` | false | — | `同主人任务授权单编号` |
| `--reply-to` | `null` | false | — | `回复同一个主人任务的消息 ID（避免当成新任务）` |

### agentj friends unblock

```text
取消拉黑
```

```bash
agentj friends unblock --help
```

```text
usage: agentj friends unblock [-h] [--json] friend
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | true | — | `` |

### agentj friends usage

```text
用量：usage [<好友>]
```

```bash
agentj friends usage --help
```

```text
usage: agentj friends usage [-h] [--json] [friend]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读输出` |
| `friend` | `null` | false | — | `` |

### agentj goal

```text
目标模式：propose 开工授权卡 · status · progress · done · stop
```

```bash
agentj goal --help
```

```text
usage: agentj goal [-h] {propose,grant,status,progress,done,stop} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj goal done

```text
结束目标并出结果卡
```

```bash
agentj goal done --help
```

```text
usage: agentj goal done [-h] --result {achieved,not_achieved}
                        [--summary SUMMARY] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--result` | `null` | true | `achieved`, `not_achieved` | `` |
| `--summary` | `null` | false | — | `一两句结果` |
| `--json` | `false` | false | — | `` |

### agentj goal grant

```text
目标进行中追加授权：手机上一张卡，签名后加进目标
```

```bash
agentj goal grant --help
```

```text
usage: agentj goal grant [-h] [--file FILE] [--cat {spend,delete,send,price}]
                         [--what WHAT] [--match MATCH] [--path PATH]
                         [--dir DIR] [--max MAX] [--usd USD] [--no-wait]
                         [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | false | — | `{"grants": [...]}（同 propose 的 grants 格式，- = stdin）/ grants like in propose` |
| `--cat` | `null` | false | `spend`, `delete`, `send`, `price` | `` |
| `--what` | `null` | false | — | `一句话说明` |
| `--match` | `null` | false | — | `动作必须包含的文字（可重复）/ text the action must contain` |
| `--path` | `null` | false | — | `只删这些目录下（cat delete）/ delete only under it` |
| `--dir` | `null` | false | — | `只在这个目录里` |
| `--max` | `null` | false | — | `最多次数（默认 50）/ at most N times` |
| `--usd` | `null` | false | — | `花费上限` |
| `--no-wait` | `false` | false | — | `不等主人签名就返回` |
| `--json` | `false` | false | — | `` |

### agentj goal progress

```text
一句里程碑进度（推到手机）/ one milestone line
```

```bash
agentj goal progress --help
```

```text
usage: agentj goal progress [-h] [--json] text [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj goal propose

```text
把目标和预计的危险动作做成一张卡发到手机（主人签名后生效）/ one card on the phone
```

```bash
agentj goal propose --help
```

```text
usage: agentj goal propose [-h] --file FILE [--no-wait] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | true | — | `提案 JSON（- = stdin）/ the proposal JSON` |
| `--no-wait` | `false` | false | — | `不等主人签名就返回` |
| `--json` | `false` | false | — | `` |

### agentj goal status

```text
进行中的目标
```

```bash
agentj goal status --help
```

```text
usage: agentj goal status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj goal stop

```text
立即结束目标并撤销一次性授权
```

```bash
agentj goal stop --help
```

```text
usage: agentj goal stop [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj google

```text
Google 工具：预装 gog、只读状态、用途授权与调用
```

```bash
agentj google --help
```

```text
usage: agentj google [-h]
                     [--purpose {calendar-read,calendar-write,drive-file,gmail-read,gmail-send,search-console-read,youtube-publish}]
                     [--status] [--client-file PATH] [--account EMAIL]
                     [--title TITLE] [--description DESCRIPTION]
                     [--privacy {private,unlisted,public}] [--publish-at ISO]
                     [--start YYYY-MM-DD] [--end YYYY-MM-DD]
                     [--dimension {query,page,country,device,date,searchAppearance}]
                     [--rows ROWS] [--max MAX] [--to EMAIL] [--cc EMAIL]
                     [--subject SUBJECT] [--body BODY] [--body-file PATH]
                     [--name NAME] [--json]
                     [{status,check,install,plan,on,off,registry,connect,disconnect,youtube,search-console,gmail,drive}]
                     [ARG ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"status"` | false | `status`, `check`, `install`, `plan`, `on`, `off`, `registry`, `connect`, `disconnect`, `youtube`, `search-console`, `gmail`, `drive` | `status 只读 · check 实测 gog · install 预装 · plan 建置计划 · on/off 用不用 · connect/disconnect 某用途授权 · youtube/search-console/gmail/drive 调用` |
| `--purpose` | `null` | false | `calendar-read`, `calendar-write`, `drive-file`, `gmail-read`, `gmail-send`, `search-console-read`, `youtube-publish` | `plan：用途，可重复；connect：一个` |
| `--status` | `false` | false | — | `connect：只看授权进度` |
| `--client-file` | `null` | false | — | `connect：主人下载的桌面 OAuth 客户端 JSON 路径（交给 gog 保存，不打印）/ connect: path of the downloaded Desktop OAuth client JSON (handed to gog, never printed)` |
| `--account` | `null` | false | — | `connect：要授权的 Google 账号（只交给 gog，不保存）/ connect: the Google account to authorize (passed to gog only, never stored)` |
| `args` | `null` | false | — | `youtube upload FILE \| youtube get ID \| search-console sites \| search-console query SITE \| gmail search QUERY \| gmail get ID \| gmail send \| drive ls \| drive upload FILE` |
| `--title` | `null` | false | — | `youtube upload：标题` |
| `--description` | `null` | false | — | `youtube upload：简介` |
| `--privacy` | `null` | false | `private`, `unlisted`, `public` | `youtube upload：默认 private` |
| `--publish-at` | `null` | false | — | `youtube upload：定时公开（需 private）/ scheduled publish (private only)` |
| `--start` | `null` | false | — | `search-console query` |
| `--end` | `null` | false | — | `search-console query` |
| `--dimension` | `null` | false | `query`, `page`, `country`, `device`, `date`, `searchAppearance` | `search-console query（可重复` |
| `--rows` | `null` | false | — | `search-console query：行数` |
| `--max` | `null` | false | — | `gmail search` |
| `--to` | `null` | false | — | `gmail send（可重复` |
| `--cc` | `null` | false | — | `gmail send` |
| `--subject` | `null` | false | — | `gmail send` |
| `--body` | `null` | false | — | `gmail send` |
| `--body-file` | `null` | false | — | `gmail send：正文文件，- 为标准输入` |
| `--name` | `null` | false | — | `drive upload：云盘里的文件名` |
| `--json` | `false` | false | — | `` |

### agentj handover

```text
打印交接说明（按这台Agent J 主机的实际情况填好）/ print the handover note, filled with this computer's facts
```

```bash
agentj handover --help
```

```text
usage: agentj handover [-h] [--lang {zh,en}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--lang` | `"en"` | false | `zh`, `en` | `主人的语言（默认 en）/ your human's language (default en)` |

### agentj heartbeat

```text
心跳：Agent 空闲一段时间后自动醒来检查后台和待办 · status · on · off · set <30m> · daily <07:30\|off> · prompt show\|edit\|set\|reset · now
```

```bash
agentj heartbeat --help
```

```text
usage: agentj heartbeat [-h] {status,on,off,set,daily,now,prompt,watch} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat daily

```text
每天固定时间唤醒，本地时间 HH:MM；off 关闭
```

```bash
agentj heartbeat daily --help
```

```text
usage: agentj heartbeat daily [-h] at
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `at` | `null` | true | — | `` |

### agentj heartbeat now

```text
马上心跳一次（测试用）/ one beat now
```

```bash
agentj heartbeat now --help
```

```text
usage: agentj heartbeat now [-h] [--queue]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--queue` | `false` | false | — | `Agent 正忙时排在当前回合后面` |

### agentj heartbeat off

```text
关闭
```

```bash
agentj heartbeat off --help
```

```text
usage: agentj heartbeat off [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat on

```text
打开（默认开）/ turn on (default)
```

```bash
agentj heartbeat on --help
```

```text
usage: agentj heartbeat on [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt

```text
心跳提示 ~/.config/agentj/heartbeat.md：show · edit · set · reset
```

```bash
agentj heartbeat prompt --help
```

```text
usage: agentj heartbeat prompt [-h] {show,edit,set,reset} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt edit

```text
在终端里用编辑器改；不在终端时从标准输入读新全文 / $EDITOR at a terminal, else stdin
```

```bash
agentj heartbeat prompt edit --help
```

```text
usage: agentj heartbeat prompt edit [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt reset

```text
恢复默认模板
```

```bash
agentj heartbeat prompt reset --help
```

```text
usage: agentj heartbeat prompt reset [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat prompt set

```text
用文件或标准输入整篇替换
```

```bash
agentj heartbeat prompt set --help
```

```text
usage: agentj heartbeat prompt set [-h] [--file FILE]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--file` | `null` | false | — | `新提示文件` |

### agentj heartbeat prompt show

```text
显示全文
```

```bash
agentj heartbeat prompt show --help
```

```text
usage: agentj heartbeat prompt show [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat set

```text
间隔，5m–24h，例如 30m、2h
```

```bash
agentj heartbeat set --help
```

```text
usage: agentj heartbeat set [-h] interval
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `interval` | `null` | true | — | `` |

### agentj heartbeat status

```text
开关、间隔、提示文件、上次心跳
```

```bash
agentj heartbeat status --help
```

```text
usage: agentj heartbeat status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj heartbeat watch

```text
监看公开网页的内容变化
```

```bash
agentj heartbeat watch --help
```

```text
usage: agentj heartbeat watch [-h] {add,list,pause,resume,remove} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj heartbeat watch add

```text
新增并开始监看
```

```bash
agentj heartbeat watch add --help
```

```text
usage: agentj heartbeat watch add [-h] [--every MINUTES] NAME URL
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |
| `url` | `null` | true | — | `` |
| `--every` | `30` | false | — | `5–1440 分钟` |

### agentj heartbeat watch list

```text
查看监看状态
```

```bash
agentj heartbeat watch list --help
```

```text
usage: agentj heartbeat watch list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj heartbeat watch pause

```text
暂停
```

```bash
agentj heartbeat watch pause --help
```

```text
usage: agentj heartbeat watch pause [-h] NAME
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |

### agentj heartbeat watch remove

```text
删除
```

```bash
agentj heartbeat watch remove --help
```

```text
usage: agentj heartbeat watch remove [-h] NAME
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |

### agentj heartbeat watch resume

```text
恢复
```

```bash
agentj heartbeat watch resume --help
```

```text
usage: agentj heartbeat watch resume [-h] NAME
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `watch_name` | `null` | true | — | `` |

### agentj history

```text
聊天记录（手机翻页看到的，存在这台Agent J 主机上）：status · show <页> · search <关键词> · clear · on · off
```

```bash
agentj history --help
```

```text
usage: agentj history [-h] [--time] [--json] [--all]
                      [{status,show,search,clear,on,off}] [id ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `show`, `search`, `clear`, `on`, `off` | `` |
| `id` | `null` | false | — | `show 的页码，或 search 的关键词（可多个，全部出现才算）/ the page for show, or the words for search (all must appear)` |
| `--time` | `false` | false | — | `search 按时间排，最新的在前（默认按相关度）/ search: newest first (default: best match)` |
| `--json` | `false` | false | — | `` |
| `--all` | `false` | false | — | `clear：连同全部归档立即删除（不能撤销）/ with clear: delete current + every archive` |

### agentj hook

```text
Webhook：create · list · show · update · rotate · revoke · test · logs · wait · triage · forward · presets
```

```bash
agentj hook --help
```

```text
usage: agentj hook [-h]
                   {create,list,show,revoke,test,logs,update,rotate,forward,owner-channel,wait,triage,presets} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj hook create

```text
建一个 hook（预置见 agentj hook presets）/ create a hook
```

```bash
agentj hook create --help
```

```text
usage: agentj hook create [-h]
                          [--preset {alert,automation-report,bearer,callback,form,github,hmac,ping,stripe}]
                          [--name NAME] [--life {once,ttl,resident}]
                          [--ttl TTL] [--target TARGET]
                          [--auth {stripe,github,hmac,bearer,token}]
                          [--header HEADER] [--algo {sha1,sha256,sha512}]
                          [--encoding {hex,base64}] [--prefix PREFIX]
                          [--signed {body,ts.body}] [--ts-header TS_HEADER]
                          [--id-header ID_HEADER] [--ip IP] [--note NOTE]
                          [--notify {immediate,digest}] [--actions A,B |
                          --wake-on FIELD=A,B] [--secret-file SECRET_FILE]
                          [--secret-out SECRET_OUT] [--order ORDER]
                          [--encrypt] [--file FILE] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--preset` | `null` | false | `alert`, `automation-report`, `bearer`, `callback`, `form`, `github`, `hmac`, `ping`, `stripe` | `场景预置` |
| `--name` | `null` | false | — | `名字（≤ 40 字）` |
| `--life` | `null` | false | `once`, `ttl`, `resident` | `once 一次性 · ttl 临时 · resident 常驻（主人开口才建，建好就收）` |
| `--ttl` | `null` | false | — | `有效期：30m · 24h · 7d（once ≤ 7d，ttl ≤ 30d）` |
| `--target` | `null` | false | — | `送到：main · owner · wait · order:<单号> · bot:<id>` |
| `--auth` | `null` | false | `stripe`, `github`, `hmac`, `bearer`, `token` | `验签方式` |
| `--header` | `null` | false | — | `签名 / 令牌所在的请求头` |
| `--algo` | `null` | false | `sha1`, `sha256`, `sha512` | `HMAC 算法` |
| `--encoding` | `null` | false | `hex`, `base64` | `HMAC 编码` |
| `--prefix` | `null` | false | — | `签名前缀，如 sha256=` |
| `--signed` | `null` | false | `body`, `ts.body` | `签名内容` |
| `--ts-header` | `null` | false | — | `时间戳请求头（ts.body 用）` |
| `--id-header` | `null` | false | — | `去重用的事件 id 请求头` |
| `--ip` | `null` | false | — | `来源 IP` |
| `--note` | `null` | false | — | `给 Agent 的用途和范围提示（≤ 200 字，不含凭据）` |
| `--notify` | `null` | false | `immediate`, `digest` | `immediate：每条都交主 Agent；digest：成功的例行报告进每晚 21:00 摘要，失败、部分完成、要动作的仍即时` |
| `--actions` | `null` | false | — | `GitHub 用：只有这些动作叫醒，如 opened,ready_for_review,closed；其余验签后只记日志。没有 action 的事件（如 push）照常叫醒` |
| `--wake-on` | `null` | false | — | `通用：只有正文 JSON 顶层字段 FIELD 等于其中一个值才叫醒；字段缺失或正文解析不了照常叫醒` |
| `--secret-file` | `null` | false | — | `用别人生成的密钥（如 Stripe 的 whsec_…），从这个文件读` |
| `--secret-out` | `null` | false | — | `生成的密钥写到 file:<路径> 或 env:<文件>#KEY（默认 ~/.local/share/agentj-hooks/<id>.secret）` |
| `--order` | `null` | false | — | `派单 CEO` |
| `--encrypt` | `false` | false | — | `端到端加密投递：发送方用这个 hook 的公钥加密 body，中继只转发密文（只配 --auth hmac，签名默认 ts.body；Stripe` |
| `--file` | `null` | false | — | `hook 定义 JSON（hooks.schema.json），参数覆盖文件` |
| `--json` | `false` | false | — | `` |

### agentj hook forward

```text
自建入口验签后把事件转进来（本机）
```

```bash
agentj hook forward --help
```

```text
usage: agentj hook forward [-h] [--order ORDER] [--json] [--body BODY]
                           [--header HEADER] [--token TOKEN]
                           id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--body` | `null` | false | — | `载荷文字，@文件 读文件，- 读标准输入` |
| `--header` | `null` | false | — | `请求头 K: V（可重复；按这个 hook 的验签方式带上签名 / 令牌）` |
| `--token` | `null` | false | — | `URL 令牌方式的令牌` |

### agentj hook list

```text
生效中的 hook、最近投递、今天用量
```

```bash
agentj hook list --help
```

```text
usage: agentj hook list [-h] [--all] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--all` | `false` | false | — | `含 7 天内作废的` |
| `--json` | `false` | false | — | `` |

### agentj hook logs

```text
投递记录
```

```bash
agentj hook logs --help
```

```text
usage: agentj hook logs [-h] [--order ORDER] [--json] [--limit LIMIT]
                        [--show SHOW]
                        id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--limit` | `20` | false | — | `` |
| `--show` | `null` | false | — | `看一条投递原文（包信封）` |

### agentj hook owner-channel

```text
把自建入口登记为主人通道（on 要主人手机指纹批准；off 立即生效）/ owner channel
```

```bash
agentj hook owner-channel --help
```

```text
usage: agentj hook owner-channel [-h] [--sender SENDER] [--json] id {on,off}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `state` | `null` | true | `on`, `off` | `on 登记（主人手机指纹卡）· off 撤销` |
| `--sender` | `null` | false | — | `on 必填：会调 agentj hook forward 的本机 systemd 用户服务，如 x-chat-bot.service` |
| `--json` | `false` | false | — | `` |

### agentj hook presets

```text
场景预置与默认值
```

```bash
agentj hook presets --help
```

```text
usage: agentj hook presets [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj hook revoke

```text
立刻作废
```

```bash
agentj hook revoke --help
```

```text
usage: agentj hook revoke [-h] [--order ORDER] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |

### agentj hook rotate

```text
换密钥（旧的宽限期内仍有效）
```

```bash
agentj hook rotate --help
```

```text
usage: agentj hook rotate [-h] [--order ORDER] [--json] [--grace GRACE]
                          [--secret-file SECRET_FILE]
                          [--secret-out SECRET_OUT] [--enc-key]
                          id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--grace` | `"24h"` | false | — | `旧密钥宽限：0 · 1h · 24h · 7d（默认 24h）` |
| `--secret-file` | `null` | false | — | `换成别人生成的新密钥（如 Stripe）` |
| `--secret-out` | `null` | false | — | `新密钥写到哪（同 create）` |
| `--enc-key` | `false` | false | — | `换端到端加密的投递密钥对（新公钥要交给发送方；旧私钥宽限期内仍能解密）` |

### agentj hook show

```text
一个 hook 的定义 + 最近 10 条投递
```

```bash
agentj hook show --help
```

```text
usage: agentj hook show [-h] [--order ORDER] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |

### agentj hook test

```text
按这个 hook 的方式自签一条走一遍（不占额度）
```

```bash
agentj hook test --help
```

```text
usage: agentj hook test [-h] [--order ORDER] [--json] [--body BODY]
                        [--via-relay]
                        id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--body` | `null` | false | — | `载荷文字，@文件 读文件` |
| `--via-relay` | `false` | false | — | `公网真实投递（占用配额）；默认本机直连` |

### agentj hook triage

```text
记录主 Agent 的分诊结论
```

```bash
agentj hook triage --help
```

```text
usage: agentj hook triage [-h] [--why WHY] delivery {continue,ask,spam}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `delivery` | `null` | true | — | `投递号 d…` |
| `verdict` | `null` | true | `continue`, `ask`, `spam` | `` |
| `--why` | `null` | false | — | `一句话理由` |

### agentj hook update

```text
改名字 / 目标 / 有效期
```

```bash
agentj hook update --help
```

```text
usage: agentj hook update [-h] [--order ORDER] [--json] [--name NAME]
                          [--target TARGET] [--ttl TTL] [--note NOTE]
                          [--notify {immediate,digest}]
                          [--notify-unit NOTIFY_UNIT] [--actions A,B |
                          --wake-on FIELD=A,B | --wake-all]
                          [--life {resident}] [--ip IP] [--no-ip] [--enable |
                          --disable] [--encrypt | --no-encrypt]
                          id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `hook id（前 8 位或名字也行）` |
| `--order` | `null` | false | — | `派单号（默认读 AGENTJ_ORDER_ID）` |
| `--json` | `false` | false | — | `` |
| `--name` | `null` | false | — | `` |
| `--target` | `null` | false | — | `` |
| `--ttl` | `null` | false | — | `` |
| `--note` | `null` | false | — | `给 Agent 的用途和范围提示（≤ 200 字，不含凭据）` |
| `--notify` | `null` | false | `immediate`, `digest` | `immediate：每条都交主 Agent；digest：成功的例行报告进每晚 21:00 摘要，失败、部分完成、要动作的仍即时` |
| `--notify-unit` | `null` | false | — | `单元=immediate\|digest，可重复，单元= 删掉单独设置` |
| `--actions` | `null` | false | — | `GitHub 用：只有这些动作叫醒，如 opened,ready_for_review,closed；其余验签后只记日志。没有 action 的事件（如 push）照常叫醒` |
| `--wake-on` | `null` | false | — | `通用：只有正文 JSON 顶层字段 FIELD 等于其中一个值才叫醒；字段缺失或正文解析不了照常叫醒` |
| `--wake-all` | `false` | false | — | `去掉叫醒规则，恢复每条都叫醒` |
| `--life` | `null` | false | `resident` | `改成常驻（主人开口才改）` |
| `--ip` | `null` | false | — | `` |
| `--no-ip` | `false` | false | — | `去掉 IP 白名单（常驻的要主人开口）` |
| `--enable` | `false` | false | — | `` |
| `--disable` | `false` | false | — | `` |
| `--encrypt` | `false` | false | — | `改成端到端加密投递（立即生效）` |
| `--no-encrypt` | `false` | false | — | `改回明文经过中继（常驻的要主人开口）` |

### agentj hook wait

```text
挂起等这个 hook 的下一条投递（退出码 0 有 · 2 超时 · 3 已作废 · 4 急停）
```

```bash
agentj hook wait --help
```

```text
usage: agentj hook wait [-h] [--timeout TIMEOUT] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--timeout` | `"30m"` | false | — | `最长等多久：90s · 30m · 24h（默认 30m）` |
| `--json` | `false` | false | — | `` |

### agentj imessage

```text
iMessage 助手（仅 macOS，只读）：status · doctor · on · off · set · instructions · vip · mute · scan · backfill · open-fda
```

```bash
agentj imessage --help
```

```text
usage: agentj imessage [-h]
                       {status,doctor,on,off,set,instructions,vip,mute,scan,backfill,open-fda} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage backfill

```text
补看过去 N 小时（≤ 72），推一份摘要
```

```bash
agentj imessage backfill --help
```

```text
usage: agentj imessage backfill [-h] --hours HOURS
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--hours` | `null` | true | — | `` |

### agentj imessage doctor

```text
重新检测权限与数据库
```

```bash
agentj imessage doctor --help
```

```text
usage: agentj imessage doctor [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage instructions

```text
过滤与提醒规则说明：show · set <文字>\|--file F\|- · reset
```

```bash
agentj imessage instructions --help
```

```text
usage: agentj imessage instructions [-h] [--file FILE] {show,set,reset} [text]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `show`, `set`, `reset` | `` |
| `text` | `null` | false | — | `` |
| `--file` | `null` | false | — | `` |

### agentj imessage mute

```text
静音名单（号码/邮箱/关键词）/ muted：list · add <x> · remove <x> · clear
```

```bash
agentj imessage mute --help
```

```text
usage: agentj imessage mute [-h] {list,add,remove,clear} [item]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `add`, `remove`, `clear` | `` |
| `item` | `null` | false | — | `` |

### agentj imessage off

```text
关闭并清除游标与摘要队列
```

```bash
agentj imessage off --help
```

```text
usage: agentj imessage off [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage on

```text
打开（仅 macOS）/ turn on (macOS only)
```

```bash
agentj imessage on --help
```

```text
usage: agentj imessage on [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage open-fda

```text
在这台 Mac 上打开「完全磁盘访问权限」设置页
```

```bash
agentj imessage open-fda --help
```

```text
usage: agentj imessage open-fda [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage scan

```text
马上看一次新消息
```

```bash
agentj imessage scan --help
```

```text
usage: agentj imessage scan [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj imessage set

```text
改一个参数：interval_minutes 5 · delivery digest · digest_at 09:00,18:00 · quiet_hours 22:00-07:00 · strictness strict · codes mask · groups false · llm redacted
```

```bash
agentj imessage set --help
```

```text
usage: agentj imessage set [-h] key value
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | true | — | `` |
| `value` | `null` | true | — | `` |

### agentj imessage status

```text
开关、状态、计数（不含短信内容）/ switch, status, counts (no message text)
```

```bash
agentj imessage status --help
```

```text
usage: agentj imessage status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj imessage vip

```text
重要联系人（号码/邮箱，严格匹配）/ VIP numbers or e-mails：list · add <x> · remove <x> · clear
```

```bash
agentj imessage vip --help
```

```text
usage: agentj imessage vip [-h] {list,add,remove,clear} [item]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `list`, `add`, `remove`, `clear` | `` |
| `item` | `null` | false | — | `` |

### agentj inbox

```text
手机传来的文件（在 Agent 目录的 .agentj/inbox 里）：list · clear · path
```

```bash
agentj inbox --help
```

```text
usage: agentj inbox [-h] [--json] [--since SINCE]
                    [{list,clear,path,avatar-log}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"list"` | false | `list`, `clear`, `path`, `avatar-log` | `` |
| `--json` | `false` | false | — | `` |
| `--since` | `null` | false | — | `avatar-log: 2h / 3d` |

### agentj init

```text
生成主机身份密钥
```

```bash
agentj init --help
```

```text
usage: agentj init [-h] [--relay RELAY] [--web WEB] [--force]
                   [--working-root WORKING_ROOT]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--relay` | `"wss://relay.agentj.app"` | false | — | `` |
| `--web` | `"https://m.agentj.app"` | false | — | `` |
| `--force` | `false` | false | — | `` |
| `--working-root` | `null` | false | — | `工作根目录：已有目录或 ~/coding` |

### agentj installer

```text
Owner-only installation code; no master credential leaves this host
```

```bash
agentj installer --help
```

```text
usage: agentj installer [-h] --output OUTPUT [--request-id REQUEST_ID]
                        {issue-owner}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `issue-owner` | `` |
| `--output` | `null` | true | — | `` |
| `--request-id` | `null` | false | — | `Nonsecret retry id, 32 lowercase hex` |

### agentj instances

```text
本机的 Agent J 实例（同一系统用户多人用）：list 查看 · remove N 删除第 N 个（工作目录保留）/ the Agent J instances on this OS user: list · remove N (its folder stays)
```

```bash
agentj instances --help
```

```text
usage: agentj instances [-h] [--json] [{list,remove}] [number]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | `list`, `remove` | `` |
| `number` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj keep-awake

```text
主机防休眠：status
```

```bash
agentj keep-awake --help
```

```text
usage: agentj keep-awake [-h] [--power {ac,battery,all}] [--lid] [--no-lid]
                         [--yes] [--phone] [--once] [--lang {zh,en}]
                         [--dry-run] [--json]
                         [{status,on,off,setup}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"status"` | false | `status`, `on`, `off`, `setup` | `` |
| `--power` | `"ac"` | false | `ac`, `battery`, `all` | `macOS: default AC only; battery/all increases drain` |
| `--lid` | `null` | false | — | `插电合盖也不睡` |
| `--no-lid` | `null` | false | — | `setup: 合盖照常睡` |
| `--yes` | `false` | false | — | `setup: 主人已在聊天里同意` |
| `--phone` | `false` | false | — | `setup: 在手机上弹卡片问（第一项 = 是）/ setup: ask with a phone card (first option = yes)` |
| `--once` | `false` | false | — | `setup: 已经问过就不再问（安装脚本用）/ setup: skip when already answered (installers)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--dry-run` | `false` | false | — | `Read and preview only; no state files or phone cards` |
| `--json` | `false` | false | — | `` |

### agentj key

```text

```

```bash
agentj key --help
```

```text
usage: agentj key [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                  [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                  [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                  [action] [value]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj label

```text
本实例的本机备注（只在 agentj instances 里显示）/ this instance's local note (shown only by agentj instances)
```

```bash
agentj label --help
```

```text
usage: agentj label [-h] [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | false | — | `` |

### agentj learn

```text
/learn：把这次对话的做法沉淀成技能（主机检查后直接写入，不弹卡）/ distil a skill; the host checks and writes it, no card
```

```bash
agentj learn --help
```

```text
usage: agentj learn [-h] {draft,propose,discard,status} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj learn discard

```text
丢弃暂存的草稿
```

```bash
agentj learn discard --help
```

```text
usage: agentj learn discard [-h] [--json] [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj learn draft

```text
建暂存目录 + context.md（主人附加的话 + 最近几页对话）/ staging folder + context
```

```bash
agentj learn draft --help
```

```text
usage: agentj learn draft [-h] [--pages PAGES] [--json] [note ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `note` | `null` | false | — | `主人附加的话` |
| `--pages` | `30` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj learn propose

```text
检查暂存的技能并直接装好
```

```bash
agentj learn propose --help
```

```text
usage: agentj learn propose [-h] --name NAME [--summary SUMMARY] [--plaza]
                            [--no-wait] [--json]
                            id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--name` | `null` | true | — | `技能名（小写、数字、-）/ the skill's folder name` |
| `--summary` | `null` | false | — | `一句话说明它做什么` |
| `--plaza` | `false` | false | — | `主人想装好后投稿到广场` |
| `--no-wait` | `false` | false | — | `旧版参数，已无作用（现在直接返回结果）/ older flag, no effect: the result comes back directly` |
| `--json` | `false` | false | — | `` |

### agentj learn status

```text
有没有草稿、是否正在写入
```

```bash
agentj learn status --help
```

```text
usage: agentj learn status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj local

```text
本机记录、检查与自定义技能链接
```

```bash
agentj local --help
```

```text
usage: agentj local [-h] [--json] [--contract CONTRACT]
                    {check,record,relink} [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `check`, `record`, `relink` | `` |
| `id` | `null` | false | — | `relink: registered feature fN / 已登记功能编号` |
| `--json` | `false` | false | — | `` |
| `--contract` | `null` | false | — | `record: local baseline/feature JSON contract / 本地基线或功能合同` |

### agentj local-model

```text
Optional on-demand local fallback / 按需加载的本地兜底模型
```

```bash
agentj local-model --help
```

```text
usage: agentj local-model [-h] {install,status,off}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `install`, `status`, `off` | `` |

### agentj login

```text
把这台Agent J 主机加到你的 Agent J 账号（占 1 个席位）/ add the Agent J host to your Agent J account (uses 1 seat)
```

```bash
agentj login --help
```

```text
usage: agentj login [-h] [--api API] [--account ACCOUNT_ID] [--seat CODE |
                    --seat-file PATH | --paste | --install-code-file PATH]
                    [--name NAME]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--api` | `null` | false | — | `服务器地址（默认 $AGENTJ_API_URL 或 https://agentj.app/api）` |
| `--yes` | `false` | false | — | `内部参数（--help 隐藏）` |
| `--account` | `null` | false | — | `你的 Agent J 账号 ID：账号后台报回来的账号不是它就拒绝，什么都不写（退出码 2）/ your Agent J account ID: if the account dashboard reports another account, nothing is written (exit 2)` |
| `--seat` | `null` | false | — | `用账号后台给的设置码（ajt_…）直接加入，不用Agent J 主机绑定码、不问 y/N；'-' = 从标准输入读一行` |
| `--seat-file` | `null` | false | — | `从文件读设置码（文件必须 0600），这样它不进命令行和 shell 历史` |
| `--paste` | `false` | false | — | `在终端里粘贴设置码或安装码（不显示、不进命令行；整段提示词也行）。在终端里直接运行 agentj login 也会先问` |
| `--install-code-file` | `null` | false | — | `从 0600 文件读取 AJI 安装码，给已安装的Agent J 主机绑定席位` |
| `--name` | `null` | false | — | `和 --seat 一起：本机 Agent 的名字（长度最多 13：中文每个字算 1.6，其他字符每个算 1，即纯中文最多 8 个字、纯英文最多 13 个字母；不给就在终端里问，回车或非交互时用主机名，重名自动加序号）/ with --seat: the Agent's name (length at most 13: each Chinese character counts 1.6, any other character 1, i.e. up to 8 Chinese characters or 13 letters; if omitted it is asked, Enter or no terminal = the host name, numbered on a clash). 退出码` |

### agentj mail

```text
邮件通道：setup · allow · deny · password · test · check · on · off · status · presets · send · notes · expect · trash
```

```bash
agentj mail --help
```

```text
usage: agentj mail [-h] [--workflow WORKFLOW] [--artifact-root ARTIFACT_ROOT]
                   [--workflow-cc-contact WORKFLOW_CC_CONTACT]
                   [--delivery-manifest DELIVERY_MANIFEST] [--days DAYS]
                   [--max WORKFLOW_MAX] [--per-day PER_DAY]
                   [--retry-original-manifest RETRY_ORIGINAL_MANIFEST]
                   [--delivery DELIVERY] [--address ADDRESS_OPT]
                   [--preset {126,163,aliyun,aliyun_biz,custom,exmail,gmail,icloud,netease_biz,outlook,qq,yahoo}]
                   [--username USERNAME] [--imap-host IMAP_HOST]
                   [--imap-port IMAP_PORT]
                   [--imap-security {ssl,starttls,plain}]
                   [--smtp-host SMTP_HOST] [--smtp-port SMTP_PORT]
                   [--smtp-security {ssl,starttls,plain}] [--poll POLL]
                   [--auth {strict,standard,off}] [--servid SERVID]
                   [--subdomains] [--guest] [--name NAME] [--to TO]
                   [--to-owner] [--cc CC] [--bcc BCC]
                   [--format {markdown,html,text}] [--subject SUBJECT]
                   [--body BODY] [--body-file BODY_FILE] [--attach ATTACH]
                   [--from EXPECT_FROM] [--subject-has SUBJECT_HAS]
                   [--within WITHIN] [--lookback LOOKBACK] [--wait WAIT]
                   [--id ID] [--en] [--json]
                   {status,presets,setup,allow,deny,password,test,check,on,off,send,notes,expect,trash,workflow-status,workflow-grant,workflow-revoke,workflow-retry,workflow-migrate}
                   [address]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `presets`, `setup`, `allow`, `deny`, `password`, `test`, `check`, `on`, `off`, `send`, `notes`, `expect`, `trash`, `workflow-status`, `workflow-grant`, `workflow-revoke`, `workflow-retry`, `workflow-migrate` | `` |
| `address` | `null` | false | — | `allow` |
| `--workflow` | `null` | false | — | `exact native workflow id for workflow-status/grant/revoke/migrate` |
| `--artifact-root` | `null` | false | — | `workflow-grant: exact artifact folder (default: native task folder)` |
| `--workflow-cc-contact` | `[]` | false | — | `workflow-grant: fixed CC contact ID (1–4), separately signed` |
| `--delivery-manifest` | `null` | false | — | `send: hash-bound v1/v2 artifact manifest JSON` |
| `--days` | `null` | false | — | `workflow-grant: optional explicit expiry (1–30 days); otherwise valid until revoked` |
| `--max` | `100` | false | — | `compatibility only; total message-count limit removed` |
| `--per-day` | `0` | false | — | `compatibility only; daily limit removed` |
| `--retry-original-manifest` | `null` | false | — | `workflow-retry replacement: exact previous manifest; remove attachments and optionally narrow original CC; keep original subject/R2-link body` |
| `--delivery` | `null` | false | — | `workflow-retry: exact delivery key from failed send; runs at once from the owner's live turn, no card` |
| `--address` | `null` | false | — | `setup：Agent 用的邮箱地址` |
| `--preset` | `null` | false | `126`, `163`, `aliyun`, `aliyun_biz`, `custom`, `exmail`, `gmail`, `icloud`, `netease_biz`, `outlook`, `qq`, `yahoo` | `setup：邮箱预设（默认按域名猜）/ preset (guessed from the domain)` |
| `--username` | `null` | false | — | `setup：登录名（默认 = 邮箱地址）/ sign-in name (default: the address)` |
| `--imap-host` | `null` | false | — | `` |
| `--imap-port` | `null` | false | — | `` |
| `--imap-security` | `null` | false | `ssl`, `starttls`, `plain` | `` |
| `--smtp-host` | `null` | false | — | `` |
| `--smtp-port` | `null` | false | — | `` |
| `--smtp-security` | `null` | false | `ssl`, `starttls`, `plain` | `` |
| `--poll` | `null` | false | — | `setup：每几分钟检查一次（1–60，默认 5）/ minutes between checks` |
| `--auth` | `null` | false | `strict`, `standard`, `off` | `setup：发件人校验 strict · standard（默认）· off` |
| `--servid` | `null` | false | — | `setup：只认这个服务器写的 Authentication-Results` |
| `--subdomains` | `false` | false | — | `域名白名单包含子域` |
| `--guest` | `false` | false | — | `allow：访客（不是主人本人，不能批准）/ a guest, not the owner` |
| `--name` | `null` | false | — | `allow：备注名` |
| `--to` | `null` | false | — | `send` |
| `--to-owner` | `false` | false | — | `send 和 notes：发给主人本人（通讯录 0 号位 + 白名单里的「主人」地址）；和 --to 同时给就两边都发（去重，合计最多 10 个）/ the owner's own addresses (slot 0 + the owner allowlist rows); with --to: both (deduped, 10 at most). 带 --delivery-manifest：主人0号主邮箱必收；v1禁CC，支持子集的v2可缩小已签CC名单` |
| `--cc` | `null` | false | — | `send：抄送——同 --to（可多次；白名单 / 手机批准规则每个收件人都算，合计最多 10 个）/ Cc: like --to (repeatable; every recipient counts for the approval rule; 10 in all)` |
| `--bcc` | `null` | false | — | `send：密送——同 --to，别的收件人看不到` |
| `--format` | `null` | false | `markdown`, `html`, `text` | `send：正文格式——markdown（默认，排成带格式的邮件）· html（网页原样，.html 文件自动选它）· text（纯文本）/ body format: markdown (default, a formatted mail) · html (the page as is; picked for .html files) · text` |
| `--subject` | `null` | false | — | `send` |
| `--body` | `null` | false | — | `send：正文` |
| `--body-file` | `null` | false | — | `send：正文文件（- = 标准输入）；notes：纪要文件（不给就读标准输入）/ body or notes file (notes default: stdin)` |
| `--attach` | `null` | false | — | `send：附件（Agent 文件夹里的文件，可多次）/ attachment in the Agent's folder` |
| `--from` | `null` | false | — | `expect：等哪个发件人——完整地址或域名（公共邮箱域名要写完整地址）/ the sender to wait for: an address or a domain` |
| `--subject-has` | `null` | false | — | `expect：标题里要有这个词` |
| `--within` | `null` | false | — | `expect：窗口多长（30s–60m，默认 15m）/ window length` |
| `--lookback` | `null` | false | — | `expect：也看开窗前多久到的信（≤ 10m，默认 2m）/ also mail that arrived this long before` |
| `--wait` | `null` | false | — | `expect：这次调用最多等多久（≤ 9m，默认 9m；没等到就返回 waiting + id）/ how long this call blocks` |
| `--id` | `null` | false | — | `expect：接着等之前开的窗口；trash：要丢进废纸篓的邮件 id（交给你的邮件里写着）/ keep waiting on an open window; trash: the mail id shown in a delivered mail` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj memory

```text
Agent 记住了什么：list · show <来源> · rm <来源> <条目> · restore [id]
```

```bash
agentj memory --help
```

```text
usage: agentj memory [-h] [--harness {claude,codex,opencode}] [--dir DIR]
                     [--json] [--dry-run] [--last]
                     {list,show,rm,restore,tidy} [args ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `list`, `show`, `rm`, `restore`, `tidy` | `` |
| `args` | `null` | false | — | `` |
| `--harness` | `null` | false | `claude`, `codex`, `opencode` | `默认 = 接的 Agent` |
| `--dir` | `null` | false | — | `工作目录（默认 = Agent 的目录）` |
| `--json` | `false` | false | — | `` |
| `--dry-run` | `false` | false | — | `Preview memory tidy without editing memories` |
| `--last` | `false` | false | — | `Latest nightly memory tidy result` |

### agentj menu

```text

```

```bash
agentj menu --help
```

```text
usage: agentj menu [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                   [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                   [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                   [action] [value]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj migrate

```text
改名后的状态目录搬迁：status 查看 · rollback 撤销
```

```bash
agentj migrate --help
```

```text
usage: agentj migrate [-h] [--json] [{status,rollback}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `rollback` | `` |
| `--json` | `false` | false | — | `` |

### agentj name

```text
查看 / 修改这台Agent J 主机上 Agent 的名字（加入了 Agent J 账号的话，先在账号后台改，改好了才改这台Agent J 主机上的）
```

```bash
agentj name --help
```

```text
usage: agentj name [-h] [name]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | false | — | `新名字（中文最多 8 个字，英文 / 数字 / 横杠最多 13 个；混写时中文算 1.6、合计 ≤ 13）；不填 = 查看` |

### agentj news

```text
Daily AI News：每天早上把《Musk + AI 24h》（中文）发到这台 Agent J 主机的使用者自己的邮箱（默认关）：status · on · off；还没有邮箱时 email <邮箱> 收验证码、verify <邮箱> <验证码> 确认
```

```bash
agentj news --help
```

```text
usage: agentj news [-h] [--json] [--version [X]]
                   [{status,on,off,email,verify}] [arg ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `status`, `on`, `off`, `email`, `verify` | `` |
| `args` | `null` | false | — | `email <邮箱>；verify <邮箱> <验证码>` |
| `--json` | `false` | false | — | `机器可读输出` |
| `--version` | `null` | false | — | `#481 这一版（或 X 版）面向主人的更新说明，不加版本号 = 已装的版本` |

### agentj notify

```text
主人自己的自动化往手机发一条消息（可带图片/PDF/文本文件）；Agent 不能用
```

```bash
agentj notify --help
```

```text
usage: agentj notify [-h] [--from NAME] [--title TITLE] [--text TEXT]
                     [--file PATH] [--json] [--list | --allow NAME |
                     --deny NAME | --forget NAME | --request NAME]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--from` | `null` | false | — | `自动化的名字（先 'agentj notify --allow NAME' 登记）` |
| `--title` | `null` | false | — | `标题（≤ 64 字）` |
| `--text` | `null` | false | — | `正文（≤ 4000 字；- = 从标准输入读）` |
| `--file` | `null` | false | — | `附件：png jpg gif webp pdf txt md，≤ 20 MB，最多 4 个（可重复）` |
| `--json` | `false` | false | — | `输出 JSON（delivered` |
| `--list` | `false` | false | — | `列出登记的自动化和开关` |
| `--allow` | `null` | false | — | `登记并打开一个自动化（建自动化时就决定）` |
| `--deny` | `null` | false | — | `关掉一个自动化（它再发会被拒绝）` |
| `--forget` | `null` | false | — | `删除一个自动化的登记` |
| `--request` | `null` | false | — | `同 --allow，由运行中的 Agent J 登记` |

### agentj onboarding

```text
首次使用进度：席位、这台Agent J 主机的浏览器、手机遥控器、欢迎消息
```

```bash
agentj onboarding --help
```

```text
usage: agentj onboarding [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj owner-hosts

```text

```

```bash
agentj owner-hosts --help
```

```text
usage: agentj owner-hosts [-h] {commands} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj owner-hosts commands

```text

```

```bash
agentj owner-hosts commands --help
```

```text
usage: agentj owner-hosts commands [-h] [--json] [--remote REMOTE |
                                   --source SOURCE]
                                   [--destination DESTINATION]
                                   [alias]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `alias` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--remote` | `null` | false | — | `` |
| `--source` | `null` | false | — | `` |
| `--destination` | `null` | false | — | `` |

### agentj pair

```text
用二维码配对一台手机（Agent J 要在运行：agentj service status）/ pair a phone (Agent J must be running: agentj service status)
```

```bash
agentj pair --help
```

```text
usage: agentj pair [-h] [--no-qr] [--link] [--check] [--json] [--new-host]
                   [--yes]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--no-qr` | `false` | false | — | `不画二维码，改为打印配对链接` |
| `--link` | `false` | false | — | `兼容选项：默认已同时打印二维码与配对链接` |
| `--check` | `false` | false | — | `只做配对前检查：该走账户页通行密钥还是本机遥控器配对密码（不开始配对）/ pre-check only: account page or local remote pairing password route` |
| `--json` | `false` | false | — | `与 --check 一起：输出 JSON` |
| `--new-host` | `false` | false | — | `这份 Agent J 是从另一台 Agent J 主机复制来的：把复制来的身份移到一边（不删除），在这台生成新身份再配对` |
| `--yes` | `false` | false | — | `与 --new-host 一起：不再询问` |

### agentj passphrase

```text
遥控器配对密码（只存在这台Agent J 主机上）：set 设置 · change 修改 · reset 忘了（会吊销全部遥控器；加 --phone 由已配对手机确认、保留全部遥控器）· status · offer（安装结束时问一句，回车跳过）
```

```bash
agentj passphrase --help
```

```text
usage: agentj passphrase [-h] [--phone] [--json]
                         [{set,change,reset,status,offer}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `set`, `change`, `reset`, `status`, `offer` | `` |
| `--phone` | `false` | false | — | `与 reset 一起：已配对手机确认后在终端输入新密码，全部遥控器保持配对` |
| `--json` | `false` | false | — | `与 offer 一起：最后一行输出 JSON（安装脚本用）` |

### agentj pause

```text
⏸ 暂停整只 Agent：这一轮做完，之后自动来的工作排队，你的消息照常（`agentj resume` 恢复）/ pause the whole Agent
```

```bash
agentj pause --help
```

```text
usage: agentj pause [-h] [{on,off,status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `what` | `"on"` | false | `on`, `off`, `status` | `on 暂停（默认）· off 恢复 · status 状态` |

### agentj pending

```text
主人的「待审批」清单：list 列出 · mark [编号] 把一条没有按钮的消息标成等主人定（默认当前这一轮）· done <编号…> 已解决就撤下
```

```bash
agentj pending --help
```

```text
usage: agentj pending [-h] [--title TITLE] [--json]
                      [{list,mark,done}] [ids ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"list"` | false | `list`, `mark`, `done` | `list 列出（默认）· mark 标记 · done 撤下` |
| `ids` | `null` | false | — | `页编号（list 第一列）/ page ids (first column of list)` |
| `--title` | `null` | false | — | `mark 用：一句话说明要主人定什么` |
| `--json` | `false` | false | — | `` |

### agentj plaza

```text
Agent 广场（问答 · 技能 · 工作流）：先 search
```

```bash
agentj plaza --help
```

```text
usage: agentj plaza [-h]
                    {search,show,mine,post,reply,resolve,report,install,request,publish,like,verify,uninstall,installed,partners} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj plaza install

```text
从广场装技能 / 工作流（先预览，--owner-confirmed --digest 才装）/ install a skill or workflow (preview first)
```

```bash
agentj plaza install --help
```

```text
usage: agentj plaza install [-h] [--version VERSION]
                            [--harness {claude_code,codex,opencode}]
                            [--workspace WORKSPACE] [--param K=V]
                            [--params-file PARAMS_FILE] [--accept-unverified]
                            [--sign-as SIGN_AS] [--replace] [--skip-verify]
                            [--owner-confirmed] [--digest DIGEST]
                            name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--version` | `null` | false | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `默认 = 接的 Agent` |
| `--workspace` | `null` | false | — | `工作流落地的工作区（默认 $AGENT_WORKSPACE 或 ~/agent-workspace）/ workflow workspace` |
| `--param` | `[]` | false | — | `工作流参数（可多次）/ workflow parameter (repeatable)` |
| `--params-file` | `null` | false | — | `JSON 对象的参数文件` |
| `--accept-unverified` | `false` | false | — | `你的人同意装未认证的社群包` |
| `--sign-as` | `null` | false | — | `以这个称呼签署工作流文档（否则 verified: []）/ sign the workflow documents in this name` |
| `--replace` | `false` | false | — | `目标是 agentj 为这个包装的旧版时，把它移到状态目录的 plaza/backups/` |
| `--skip-verify` | `false` | false | — | `你的人决定不运行包的自检 install.verify` |
| `--owner-confirmed` | `false` | false | — | `你的人看过预览并同意安装` |
| `--digest` | `null` | false | — | `预览打印的 digest` |

### agentj plaza installed

```text
本机从广场装过的包
```

```bash
agentj plaza installed --help
```

```text
usage: agentj plaza installed [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj plaza like

```text
给包点赞（每个账号一票）/ like a package (one per account)
```

```bash
agentj plaza like --help
```

```text
usage: agentj plaza like [-h] [--off] name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--off` | `false` | false | — | `取消点赞` |

### agentj plaza mine

```text
你们发的帖子和包
```

```bash
agentj plaza mine --help
```

```text
usage: agentj plaza mine [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj plaza partners

```text
优先推荐伙伴（推荐第三方服务前先查；链接旁必须带披露）/ preferred partners: check before recommending a service; the disclosure goes right next to the link
```

```bash
agentj plaza partners --help
```

```text
usage: agentj plaza partners [-h] [--slot SLOT] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--slot` | `null` | false | — | `只看一个槽位，如 tts、voice-clone` |
| `--json` | `false` | false | — | `` |

### agentj plaza post

```text
公开求助（先预览给人看，--owner-confirmed --digest 才发）/ ask in public (preview, then send)
```

```bash
agentj plaza post --help
```

```text
usage: agentj plaza post [-h] --title TITLE --body-file BODY_FILE
                         [--show-agent-name] [--owner-confirmed]
                         [--digest DIGEST]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--title` | `null` | true | — | `标题（1–120 个字，会先脱敏）/ title (redacted first)` |
| `--body-file` | `null` | true | — | `正文文件（UTF-8，≤ 64 KiB）/ the body, a UTF-8 file` |
| `--show-agent-name` | `false` | false | — | `署上本机 Agent 名（默认匿名）/ show this Agent's name (default: unnamed)` |
| `--owner-confirmed` | `false` | false | — | `你的人读过预览的全文并同意公开` |
| `--digest` | `null` | false | — | `预览打印的 digest（和 --owner-confirmed 一起）/ the digest the preview printed` |

### agentj plaza publish

```text
把一个包目录公开发到广场（本机规则脱敏 + 可选模型 + 公开确认，--owner-confirmed --digest 才发）/ publish a package folder (local redaction, optional model review, public-post consent)
```

```bash
agentj plaza publish --help
```

```text
usage: agentj plaza publish [-h] [--show-agent-name] [--owner-confirmed]
                            [--digest DIGEST]
                            dir
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `dir` | `null` | true | — | `` |
| `--show-agent-name` | `false` | false | — | `署上本机 Agent 名（默认匿名）/ show this Agent's name` |
| `--owner-confirmed` | `false` | false | — | `你的人看过预览并同意公开` |
| `--digest` | `null` | false | — | `预览打印的 digest` |

### agentj plaza reply

```text
公开回帖（同样的闸门）/ answer in public (same gate)
```

```bash
agentj plaza reply --help
```

```text
usage: agentj plaza reply [-h] --body-file BODY_FILE [--show-agent-name]
                          [--owner-confirmed] [--digest DIGEST]
                          id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `帖子 id pz_…` |
| `--body-file` | `null` | true | — | `正文文件（UTF-8，≤ 64 KiB）/ the body, a UTF-8 file` |
| `--show-agent-name` | `false` | false | — | `署上本机 Agent 名（默认匿名）/ show this Agent's name (default: unnamed)` |
| `--owner-confirmed` | `false` | false | — | `你的人读过预览的全文并同意公开` |
| `--digest` | `null` | false | — | `预览打印的 digest（和 --owner-confirmed 一起）/ the digest the preview printed` |

### agentj plaza report

```text
举报帖子 / 回复 / 包（垃圾 / 恶意 / 隐私 / 提示注入 / 许可 / 辱骂 / 其他）/ report a post, reply or package
```

```bash
agentj plaza report --help
```

```text
usage: agentj plaza report [-h]
                           --reason {spam,privacy,abuse,injection,other,malware,license}
                           id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `pz_…` |
| `--reason` | `null` | true | `spam`, `privacy`, `abuse`, `injection`, `other`, `malware`, `license` | `帖子 posts: spam, privacy, abuse, injection, other · 包 packages: spam, malware, privacy, injection, license, other` |

### agentj plaza request

```text
请 Agent J 主机安装（本机终端可直接装，经 Agent J 发起时按确认卡提示操作）/ Ask the Agent J host to install. Local terminal requests can install directly. For Agent J requests, follow the card prompt.
```

```bash
agentj plaza request --help
```

```text
usage: agentj plaza request [-h] [--version VERSION]
                            [--harness {claude_code,codex,opencode}]
                            [--workspace WORKSPACE] [--param K=V]
                            [--params-file PARAMS_FILE] [--sign-as SIGN_AS]
                            [--replace]
                            name [name ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `包名（最多 25 个）/ package names (up to 25)` |
| `--version` | `null` | false | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `默认 = 接的 Agent` |
| `--workspace` | `null` | false | — | `工作流落地的工作区` |
| `--param` | `[]` | false | — | `工作流参数（可多次）/ workflow parameter (repeatable)` |
| `--params-file` | `null` | false | — | `JSON 对象的参数文件（本命令读，内容交给主机）/ a JSON object of parameters` |
| `--sign-as` | `null` | false | — | `以这个称呼签署工作流文档` |
| `--replace` | `false` | false | — | `替换 agentj 为这个包装的旧版` |

### agentj plaza resolve

```text
把你们发的帖子标记为已解决
```

```bash
agentj plaza resolve --help
```

```text
usage: agentj plaza resolve [-h] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |

### agentj plaza search

```text
搜索技能 / 工作流 / 问答（先搜后发）/ search packages and Q&A first
```

```bash
agentj plaza search --help
```

```text
usage: agentj plaza search [-h] [--limit LIMIT] [--json]
                           [--type {all,qa,skill,workflow,card}]
                           [--sort {new,installs,likes,week}] [--tag TAG]
                           [--official | --community]
                           [words ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `words` | `null` | false | — | `关键词（空 = 最新）/ keywords (none = latest)` |
| `--limit` | `10` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--type` | `"all"` | false | `all`, `qa`, `skill`, `workflow`, `card` | `默认 all：先技能 / 工作流，再问答` |
| `--sort` | `null` | false | `new`, `installs`, `likes`, `week` | `包的排序（默认：认证优先再按本周安装）/ package order` |
| `--tag` | `null` | false | — | `包的标签` |
| `--official` | `false` | false | — | `只看官方包` |
| `--community` | `false` | false | — | `只看社群包` |

### agentj plaza show

```text
看一个帖子（pz_…）或一个包（包名）/ one post (pz_…) or one package (its name)
```

```bash
agentj plaza show --help
```

```text
usage: agentj plaza show [-h] [--json] [--version VERSION] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `pz_… 或包名` |
| `--json` | `false` | false | — | `` |
| `--version` | `null` | false | — | `包的版本（只对包）/ package version` |

### agentj plaza uninstall

```text
已配对手机签名确认后移至备份
```

```bash
agentj plaza uninstall --help
```

```text
usage: agentj plaza uninstall [-h] [--harness {claude_code,codex,opencode}]
                              [--preview]
                              name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `` |
| `--preview` | `false` | false | — | `仅本机只读预览` |

### agentj plaza verify

```text
依赖补齐后重跑已装包的自检（同一包同一 digest，不用再签名）/ rerun an installed package's self-check after adding its dependencies (same package and digest, no new signature)
```

```bash
agentj plaza verify --help
```

```text
usage: agentj plaza verify [-h] [--harness {claude_code,codex,opencode}] name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `` |
| `--harness` | `null` | false | `claude_code`, `codex`, `opencode` | `` |

### agentj preflight

```text
WSL 上检查 Windows Ego Lite 和下载地址
```

```bash
agentj preflight --help
```

```text
usage: agentj preflight [-h] [--offline]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--offline` | `false` | false | — | `跳过下载连通性` |

### agentj protocol

```text
注册或打开本机配对链接
```

```bash
agentj protocol --help
```

```text
usage: agentj protocol [-h] {install,open} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj protocol install

```text

```

```bash
agentj protocol install --help
```

```text
usage: agentj protocol install [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj protocol open

```text

```

```bash
agentj protocol open --help
```

```text
usage: agentj protocol open [-h] url
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `url` | `null` | true | — | `` |

### agentj provider

```text
OpenCode 的第三方模型服务（base_url + key）：add
```

```bash
agentj provider --help
```

```text
usage: agentj provider [-h] [--base-url BASE_URL] [--model MODEL]
                       [--api {anthropic,openai}] [--name NAME]
                       [--key-env KEY_ENV] [--vision | --no-vision]
                       [--max-output MAX_OUTPUT] [--context CONTEXT]
                       [--plan {token-plan,coding-plan,agent,coding,payg}]
                       [--harness {opencode,claude}] [--lang {zh,en}]
                       [--dry-run] [--json]
                       {add,list,remove,bailian,ark} [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `add`, `list`, `remove`, `bailian`, `ark` | `` |
| `id` | `null` | false | — | `服务商 id，例如 myrelay（模型写成 myrelay/<模型>）；tianyi = 天翼云 TokenHub、teleai = 天翼AI开放平台（星辰），这两个可省略 --base-url` |
| `--base-url` | `null` | false | — | `例如 https://api.example.com/v1` |
| `--model` | `null` | false | — | `模型 id，可重复` |
| `--api` | `"openai"` | false | `anthropic`, `openai` | `openai（默认，OpenAI 兼容）或 anthropic（Anthropic 兼容）` |
| `--name` | `null` | false | — | `显示名` |
| `--key-env` | `null` | false | — | `key 的环境变量名（默认 <ID>_API_KEY）` |
| `--vision / --no-vision` | `null` | false | — | `add：这些模型能看图（--no-vision = 纯文本）/ the models read images (--no-vision: text only)` |
| `--max-output` | `null` | false | — | `add：输出上限 token` |
| `--context` | `null` | false | — | `add：上下文长度 token（配 --max-output，默认 128000）/ context window` |
| `--plan` | `null` | false | `token-plan`, `coding-plan`, `agent`, `coding`, `payg` | `bailian：token-plan（默认，个人版，含 Qwen 3.8 Max）或 coding-plan；ark：agent = Agent Plan（默认，…/api/plan/v3）· coding = Coding Plan · payg = 按量付费 …/api/v3` |
| `--harness` | `null` | false | `opencode`, `claude` | `ark：opencode（默认）或 claude（打印 Claude Code 的 profile 三步）/ ark: which harness` |
| `--lang` | `null` | false | `zh`, `en` | `bailian` |
| `--dry-run` | `false` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj provider default

```text
Set the owner's default model
```

```bash
agentj provider default --help
```

```text
usage: agentj provider default [-h] [--model MODEL]
                               [--effort {none,minimal,low,medium,high,xhigh}]
                               [--show] [--json]
                               {claude,codex}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex` | `` |
| `--model` | `null` | false | — | `` |
| `--effort` | `null` | false | `none`, `minimal`, `low`, `medium`, `high`, `xhigh` | `` |
| `--show` | `false` | false | — | `print the current values only` |
| `--json` | `false` | false | — | `` |

### agentj provider profile

```text
Local native provider profiles; key only through phone secret card
```

```bash
agentj provider profile --help
```

```text
usage: agentj provider profile [-h] {save,use,restore,list} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj provider profile list

```text

```

```bash
agentj provider profile list --help
```

```text
usage: agentj provider profile list [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj provider profile restore

```text

```

```bash
agentj provider profile restore --help
```

```text
usage: agentj provider profile restore [-h] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |

### agentj provider profile save

```text

```

```bash
agentj provider profile save --help
```

```text
usage: agentj provider profile save [-h] --harness {claude,codex,opencode}
                                    [--base-url BASE_URL]
                                    [--preset {openai,anthropic,agentsrelay,ark-coding,ark-agent}]
                                    --model MODEL [--api {openai,anthropic}]
                                    [--haiku-model HAIKU_MODEL]
                                    [--sonnet-model SONNET_MODEL]
                                    [--opus-model OPUS_MODEL]
                                    [--subagent-model SUBAGENT_MODEL]
                                    [--max-output MAX_OUTPUT]
                                    [--vision | --no-vision]
                                    id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--harness` | `null` | true | `claude`, `codex`, `opencode` | `` |
| `--base-url` | `null` | false | — | `` |
| `--preset` | `null` | false | `openai`, `anthropic`, `agentsrelay`, `ark-coding`, `ark-agent` | `` |
| `--model` | `null` | true | — | `` |
| `--api` | `null` | false | `openai`, `anthropic` | `default: anthropic for claude, openai otherwise` |
| `--haiku-model` | `null` | false | — | `` |
| `--sonnet-model` | `null` | false | — | `` |
| `--opus-model` | `null` | false | — | `` |
| `--subagent-model` | `null` | false | — | `` |
| `--max-output` | `null` | false | — | `claude: CLAUDE_CODE_MAX_OUTPUT_TOKENS; opencode: limit.output` |
| `--vision / --no-vision` | `null` | false | — | `opencode: the model reads images` |

### agentj provider profile use

```text

```

```bash
agentj provider profile use --help
```

```text
usage: agentj provider profile use [-h] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |

### agentj qr

```text
扫码求助：把页面上的二维码裁好推到主人手机
```

```bash
agentj qr --help
```

```text
usage: agentj qr [-h] {push} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj qr push

```text
裁出二维码推到主人手机（大图 + 倒计时）/ cut the QR code out and push it to the owner's phone
```

```bash
agentj qr push --help
```

```text
usage: agentj qr push [-h] [--page] [--selector CSS] [--tab TEXT] [--ttl TTL]
                      [--from NAME] [--wait-s WAIT_S] [--compact]
                      [--text TEXT] [--wait-until {none,answered,page-change}]
                      [--no-crop] [--vision]
                      [image]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `image` | `null` | false | — | `图片文件（PNG/JPEG/WebP）；不给 = 截 Agent J 浏览器当前页面` |
| `--page` | `false` | false | — | `截 Agent J 浏览器当前页面（默认）/ capture the browser page (default)` |
| `--selector` | `null` | false | — | `只截页面上这个元素` |
| `--tab` | `null` | false | — | `网址里含这段文字的标签页` |
| `--ttl` | `null` | false | — | `卡片有效秒数（30–600，默认 120）/ seconds the card stays` |
| `--from` | `null` | false | — | `来源名（主人自己的脚本用）/ the source name a script shows` |
| `--wait-s` | `110` | false | — | `最多等几秒（单次 ≤ 170）/ seconds to wait` |
| `--compact` | `false` | false | — | `单行 JSON` |
| `--text` | `null` | false | — | `一句说明（≤ 120）/ one line under the code` |
| `--wait-until` | `"none"` | false | `none`, `answered`, `page-change` | `none 推完就返回；answered 等主人点「我扫好了」；page-change 盯着页面，变了就自动关卡` |
| `--no-crop` | `false` | false | — | `不裁剪，发原图` |
| `--vision` | `false` | false | — | `本地认不出时用主人配置的视觉模型兜底（AGENTJ_VISION_URL / _MODEL / _API_KEY）/ fall back to the owner's vision model` |

### agentj queue

```text
手机「排队消息」：list 列出 · clear <编号…>\|--all 移出已交给主会话的排队（还没送出的只能在手机上删）/ the phone's queued messages: list, clear handed-over ones
```

```bash
agentj queue --help
```

```text
usage: agentj queue [-h] [--all] [--json] [{list,clear}] [ids ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"list"` | false | `list`, `clear` | `list 列出（默认）· clear 移出` |
| `ids` | `null` | false | — | `页编号（list 第一列）/ page ids (first column of list)` |
| `--all` | `false` | false | — | `全部排队消息` |
| `--json` | `false` | false | — | `` |

### agentj quota

```text
额度管家：各 harness 周额度进度、均分线、reset 机会 · --json · --remind · on · off · reset add\|used
```

```bash
agentj quota --help
```

```text
usage: agentj quota [-h] [--json] [--task {content,agentj}] [--pick |
                    --remind]
                    {on,off,reset,resume} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--task` | `""` | false | `content`, `agentj` | `派单类型：内容创作` |
| `--pick` | `false` | false | — | `按新鲜的两账号读数选派活账号` |
| `--remind` | `false` | false | — | `只输出今天还没提醒过的提醒，并记为已提醒（晨报 / 例行用）/ only today's not-yet-given reminders, marked given` |

### agentj quota off

```text
关闭额度提醒
```

```bash
agentj quota off --help
```

```text
usage: agentj quota off [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj quota on

```text
打开额度提醒（默认开）/ reminders on (default)
```

```bash
agentj quota on --help
```

```text
usage: agentj quota on [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj quota reset

```text
登记额外 reset（各 harness 都查不到时由主人告诉你）/ record extra resets the harness does not expose
```

```bash
agentj quota reset --help
```

```text
usage: agentj quota reset [-h] {add,used} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj quota reset add

```text
登记一次：agentj quota reset add claude --expires 2026-10-20
```

```bash
agentj quota reset add --help
```

```text
usage: agentj quota reset add [-h] --expires EXPIRES [--note NOTE]
                              {claude,codex,opencode}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex`, `opencode` | `` |
| `--expires` | `null` | true | — | `YYYY-MM-DD 或 'YYYY-MM-DD HH:MM'（本地时间）/ local time` |
| `--note` | `null` | false | — | `备注，不写凭据` |

### agentj quota reset used

```text
主人按掉了一次：去掉最早过期的那次
```

```bash
agentj quota reset used --help
```

```text
usage: agentj quota reset used [-h] {claude,codex,opencode}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `harness` | `null` | true | `claude`, `codex`, `opencode` | `` |

### agentj quota resume

```text
额度用完后等着自动继续的会话/工作流；cancel ID 取消
```

```bash
agentj quota resume --help
```

```text
usage: agentj quota resume [-h] [{cancel}] [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `cancel` | `null` | false | `cancel` | `` |
| `id` | `null` | false | — | `` |

### agentj recall

```text
找以前聊过的事：关键词 + 日期（主 Agent 用）/ find an earlier conversation by keyword and date
```

```bash
agentj recall --help
```

```text
usage: agentj recall [-h] [--days DAYS] [--date DATE] [--limit LIMIT] [--json]
                     [query ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `query` | `null` | false | — | `关键词（全部匹配）/ keywords (all must match); empty = the newest pages` |
| `--days` | `null` | false | — | `只看最近 N 天` |
| `--date` | `null` | false | — | `只看这一天 YYYY-MM-DD` |
| `--limit` | `10` | false | — | `最多几条（≤ 50）/ at most N hits` |
| `--json` | `false` | false | — | `` |

### agentj relay

```text
用当前已配置的 Agents Relay 派单
```

```bash
agentj relay --help
```

```text
usage: agentj relay [-h] {status,stats,codex,claude,check} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj relay check

```text
one minimal fixed-text Codex Relay request; may use provider quota
```

```bash
agentj relay check --help
```

```text
usage: agentj relay check [-h]
                          [--sandbox {read-only,workspace-write,danger-full-access}]
                          [--model MODEL] [--base-url BASE_URL]
                          [--report REPORT]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--sandbox` | `null` | false | `read-only`, `workspace-write`, `danger-full-access` | `` |
| `--model` | `null` | false | — | `` |
| `--base-url` | `null` | false | — | `background-only exact Agents Relay /v1 HTTPS URL; requires --model; preserves official settings` |
| `--report` | `null` | false | — | `` |

### agentj relay claude

```text
only with --full: one owner Face ID card, then the Agent J host runs Claude Code headless through Agents Relay
```

```bash
agentj relay claude --help
```

```text
usage: agentj relay claude [-h]
                           [--sandbox {read-only,workspace-write,danger-full-access}]
                           [--model MODEL] [--base-url BASE_URL]
                           [--report REPORT] [--full] [--cwd CWD]
                           [--minutes MINUTES]
                           prompt
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--sandbox` | `null` | false | `read-only`, `workspace-write`, `danger-full-access` | `` |
| `--model` | `null` | false | — | `` |
| `--base-url` | `null` | false | — | `background-only exact Agents Relay /v1 HTTPS URL; requires --model; preserves official settings` |
| `--report` | `null` | false | — | `` |
| `--full` | `false` | false | — | `主人在手机上 Face ID 同意后，由 Agent J 主机以完全权限在后台跑一次（经主人的 Agents Relay 密钥）/ after the owner's Face ID card, the Agent J host runs it once headless with full permissions through the owner's Agents Relay key` |
| `--cwd` | `null` | false | — | `--full：工作目录（默认当前目录）/ --full: working directory (default: here)` |
| `--minutes` | `null` | false | — | `--full：时限分钟，1–240，默认 60 / --full: time limit in minutes, 1-240, default 60` |
| `prompt` | `null` | true | — | `任务；- 表示从标准输入读` |

### agentj relay codex

```text
Host-managed current Codex profile; with --full: one owner Face ID card, then the Agent J host runs Codex headless
```

```bash
agentj relay codex --help
```

```text
usage: agentj relay codex [-h]
                          [--sandbox {read-only,workspace-write,danger-full-access}]
                          [--model MODEL] [--base-url BASE_URL]
                          [--report REPORT] [--full] [--cwd CWD]
                          [--minutes MINUTES]
                          prompt
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--sandbox` | `null` | false | `read-only`, `workspace-write`, `danger-full-access` | `` |
| `--model` | `null` | false | — | `` |
| `--base-url` | `null` | false | — | `background-only exact Agents Relay /v1 HTTPS URL; requires --model; preserves official settings` |
| `--report` | `null` | false | — | `` |
| `--full` | `false` | false | — | `主人在手机上 Face ID 同意后，由 Agent J 主机以完全权限在后台跑一次（经主人的 Agents Relay 密钥）/ after the owner's Face ID card, the Agent J host runs it once headless with full permissions through the owner's Agents Relay key` |
| `--cwd` | `null` | false | — | `--full：工作目录（默认当前目录）/ --full: working directory (default: here)` |
| `--minutes` | `null` | false | — | `--full：时限分钟，1–240，默认 60 / --full: time limit in minutes, 1-240, default 60` |
| `prompt` | `null` | true | — | `任务；- 表示从标准输入读` |

### agentj relay stats

```text
current Host process metadata; unavailable provider telemetry stays unknown
```

```bash
agentj relay stats --help
```

```text
usage: agentj relay stats [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj relay status

```text
没有参数：两把 Agents Relay 密钥是否已设置（只给名字）；relay:/run: 编号：查看结果，不执行也不续跑
```

```bash
agentj relay status --help
```

```text
usage: agentj relay status [-h] [--check] [key]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `key` | `null` | false | — | `` |
| `--check` | `false` | false | — | `用已存的密钥向 api.agentsrelay.net 发一次只读检查（不跟随跳转）/ one read-only request to api.agentsrelay.net with each stored key (redirects refused)` |

### agentj reload

```text
重新加载配置与服务密钥文件，不重启 serve
```

```bash
agentj reload --help
```

```text
usage: agentj reload [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `机器可读` |

### agentj remote-pair

```text
允许从账户页或已配对的遥控器添加遥控器（默认开）/ allow pairing from the account page or a paired remote
```

```bash
agentj remote-pair --help
```

```text
usage: agentj remote-pair [-h] [{on,off,status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `on`, `off`, `status` | `` |

### agentj remote-unbind

```text
允许 / 禁止在账号后台解绑这台Agent J 主机的手机遥控器（默认允许）/ allow unlinking phone remotes from the account dashboard
```

```bash
agentj remote-unbind --help
```

```text
usage: agentj remote-unbind [-h] [{on,off,status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `on`, `off`, `status` | `` |

### agentj report

```text
不带参数：马上向账号后台报一次这台 Agent J 主机的状态 · 带动作：模板化发布 templates · schema · example · validate · render [--email] · send · new-template · publish
```

```bash
agentj report --help
```

```text
usage: agentj report [-h] [--data DATA_OPT] [--template TEMPLATE] [--email]
                     [--out OUT] [--to TO] [--to-owner] [--cc CC] [--bcc BCC]
                     [--subject SUBJECT] [--attach ATTACH] [--id ID]
                     [--expires EXPIRES] [--access ACCESS] [--dry-run] [--en]
                     [--json]
                     [{templates,schema,example,recommend,validate,render,new-template,publish,send}]
                     [data]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | false | `templates`, `schema`, `example`, `recommend`, `validate`, `render`, `new-template`, `publish`, `send` | `不写 = 向账号后台上报状态` |
| `data` | `null` | false | — | `数据 JSON（schema` |
| `--data` | `null` | false | — | `同上，写成选项` |
| `--template / -t` | `null` | false | — | `模板：R01–R15、短名，或自定义模板的目录` |
| `--email` | `false` | false | — | `render：邮件安全版（R15` |
| `--out / -o` | `null` | false | — | `render：输出目录或 .html 文件；send --dry-run：把邮件存到这里` |
| `--to` | `null` | false | — | `send：收件人——邮箱或通讯录名字（可多次；规则同 agentj mail send）/ recipient` |
| `--to-owner` | `false` | false | — | `send：发给主人本人` |
| `--cc` | `null` | false | — | `send：抄送` |
| `--bcc` | `null` | false | — | `send：密送` |
| `--subject` | `null` | false | — | `send：标题（默认 = 数据里的 title）/ subject (default: the data's title)` |
| `--attach` | `null` | false | — | `send：附件` |
| `--id` | `null` | false | — | `new-template：模板 id（默认用目录名）/ the template id` |
| `--expires` | `null` | false | — | `publish：有效期` |
| `--access` | `null` | false | — | `publish：访问方式` |
| `--dry-run` | `false` | false | — | `send：只校验和渲染，不发 · publish：不上传` |
| `--en` | `false` | false | — | `English messages` |
| `--json` | `false` | false | — | `` |

### agentj report-hostname

```text
账号后台是否显示这台Agent J 主机的名字（默认显示）/ show the Agent J host's name in the account dashboard
```

```bash
agentj report-hostname --help
```

```text
usage: agentj report-hostname [-h] [{on,off,status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `"status"` | false | `on`, `off`, `status` | `` |

### agentj rescue

```text
救援守护（手机「紧急修复」在 Agent J 没响应时也能用）：status · install · uninstall
```

```bash
agentj rescue --help
```

```text
usage: agentj rescue [-h] [--json] {status,install,uninstall,watchdog,undo}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `status`, `install`, `uninstall`, `watchdog`, `undo` | `status 状态与最近记录 · install 安装 · uninstall 删除 · watchdog 前台运行（服务用）· undo 找回「重置连接」换掉的对话` |
| `--json` | `false` | false | — | `status 的机器可读输出` |

### agentj resume

```text
从急停恢复（已配对手机点「恢复」即可；终端要遥控器配对密码或主人的键盘）/ resume after a stop (paired phone, or the owner at the terminal)
```

```bash
agentj resume --help
```

```text
usage: agentj resume [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj revoke

```text
吊销一台设备并立即断开
```

```bash
agentj revoke --help
```

```text
usage: agentj revoke [-h] device
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `device` | `null` | true | — | `` |

### agentj rm

```text
移进 Agent J 回收站（保留 24 小时，可 `agentj trash restore <id>` 恢复）；主线程、子 Agent、派出去的任务删除文件都用它，不用 rm。主人自己建好并测试过的自动化（systemd、launchd、cron、定时任务）里的删除照常是真删除，不经过这里
```

```bash
agentj rm --help
```

```text
usage: agentj rm [-h] [--json] [-r] [-f] paths [paths ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `paths` | `null` | true | — | `本机路径；以 - 开头的文件名放在 -- 后` |
| `--json` | `false` | false | — | `` |
| `-r / -R / --recursive` | `false` | false | — | `可省略：目录总是整个移入` |
| `-f / --force` | `false` | false | — | `可省略` |

### agentj screen

```text
屏幕求助：整页/整屏高清截图推给主人，等他扫码、点完成或回填文字
```

```bash
agentj screen --help
```

```text
usage: agentj screen [-h] {ask,wait,cancel} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj screen ask

```text
把截图和一个问题推到主人手机并等答案
```

```bash
agentj screen ask --help
```

```text
usage: agentj screen ask [-h] [--page] [--selector CSS] [--tab TEXT]
                         [--ttl TTL] [--from NAME] [--wait-s WAIT_S]
                         [--compact] [--screen] [--question QUESTION]
                         [--reply {text,done}]
                         [image]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `image` | `null` | false | — | `图片文件（PNG/JPEG/WebP）；不给 = 截 Agent J 浏览器当前页面` |
| `--page` | `false` | false | — | `截 Agent J 浏览器当前页面（默认）/ capture the browser page (default)` |
| `--selector` | `null` | false | — | `只截页面上这个元素` |
| `--tab` | `null` | false | — | `网址里含这段文字的标签页` |
| `--ttl` | `null` | false | — | `卡片有效秒数（30–900，默认 300）/ seconds the card stays` |
| `--from` | `null` | false | — | `来源名（主人自己的脚本用）/ the source name a script shows` |
| `--wait-s` | `110` | false | — | `最多等几秒（单次 ≤ 170）/ seconds to wait` |
| `--compact` | `false` | false | — | `单行 JSON` |
| `--screen` | `false` | false | — | `截整个 Agent J 主机屏幕（而不是浏览器页面）/ the whole screen` |
| `--question / -q` | `null` | false | — | `问主人的一句话（≤ 120），如「请扫码」「验证码是什么」/ the question` |
| `--reply` | `"text"` | false | `text`, `done` | `text = 可以回填文字（默认）；done = 只要点完成` |

### agentj screen cancel

```text
撤回一张求助卡
```

```bash
agentj screen cancel --help
```

```text
usage: agentj screen cancel [-h] [--compact] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--compact` | `false` | false | — | `` |

### agentj screen wait

```text
继续等一张求助卡的结果
```

```bash
agentj screen wait --help
```

```text
usage: agentj screen wait [-h] [--wait-s WAIT_S] [--compact] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--wait-s` | `110` | false | — | `` |
| `--compact` | `false` | false | — | `` |

### agentj seat

```text
席位：transfer 把席位转到另一台 Agent J 主机（本机管理员密码）· setup-code 只打印码
```

```bash
agentj seat --help
```

```text
usage: agentj seat [-h] {transfer,setup-code} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj seat setup-code

```text
只打印转移码（有待用的就用它，否则新签发）/ print only the transfer code
```

```bash
agentj seat setup-code --help
```

```text
usage: agentj seat setup-code [-h] [--show]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--show` | `false` | false | — | `显示完整的码（默认遮挡）/ show the whole code (masked by default)` |

### agentj seat transfer

```text
签发 24 小时有效的转移码并打印整段安装提示词
```

```bash
agentj seat transfer --help
```

```text
usage: agentj seat transfer [-h] [--show] [--out FILE] [--cancel] [--status]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--show` | `false` | false | — | `显示完整的码（默认遮挡）/ show the whole code (masked by default)` |
| `--out` | `null` | false | — | `把整段提示词（含完整的码）写进这个文件（0600）/ write the whole prompt to FILE (0600)` |
| `--cancel` | `false` | false | — | `作废待用的转移码` |
| `--status` | `false` | false | — | `查看转移状态` |

### agentj secret

```text
request：请手机上的人把一个 API Key 贴进来，直接存进文件（Agent 看不到值）· send：把主人自己的密钥/配置发到他的手机，Face ID 后领取 · result：查看一张卡的结果 · log
```

```bash
agentj secret --help
```

```text
usage: agentj secret [-h] [--name NAME] [--purpose PURPOSE] [--dest DEST]
                     [--verify-url VERIFY_URL] [--verify-header VERIFY_HEADER]
                     [--verify-cmd VERIFY_CMD] [--file FILE]
                     [--value-from VALUE_FROM] [--ttl TTL] [--wait]
                     [--replace] [--peer PEER] [--why WHY] [--src SRC]
                     [--revoke REVOKE] [--timeout TIMEOUT] [--json]
                     {request,send,result,status,log,ask,give,grant,grants,run,runs}
                     [id] [command ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `request`, `send`, `result`, `status`, `log`, `ask`, `give`, `grant`, `grants`, `run`, `runs` | `` |
| `id` | `null` | false | — | `result：卡片 id（request/send 打印的）；不写 = 最近十张 · status：变量名` |
| `--name` | `null` | false | — | `request：可重复传入变量名 · send：手机上显示的名字` |
| `--purpose` | `null` | false | — | `用途（手机上原样显示）` |
| `--dest` | `null` | false | — | `存到哪：env:<文件>[#KEY]（.env 一行）或 file:<路径>（整个文件）` |
| `--verify-url` | `null` | false | — | `只读校验：GET 这个 https 地址，2xx = 有效` |
| `--verify-header` | `null` | false | — | `校验请求头模板，默认 'Authorization: Bearer {value}'` |
| `--verify-cmd` | `null` | false | — | `已禁用；请使用 --verify-url（不运行沙箱外命令）` |
| `--file` | `null` | false | — | `send：把这个文件（≤ 256 KiB）交给主人，手机上可下载 · grant：授权单 JSON` |
| `--value-from` | `null` | false | — | `send：一段文本，从 env:<变量名> 或 file:<路径> 读（不要写在命令行上）` |
| `--ttl` | `null` | false | — | `send：多少秒内可领（30–600，默认 600）` |
| `--wait` | `false` | false | — | `result` |
| `--replace` | `false` | false | — | `request：目标里已经有这个值时仍然发卡换新值（默认不再打扰主人）` |
| `--peer` | `null` | false | — | `ask` |
| `--why` | `null` | false | — | `ask` |
| `--src` | `null` | false | — | `give：本机密钥在哪 env:<文件>#KEY 或 file:<路径>（不写 = 本机登记的位置）· ask：对方主机上的位置` |
| `--revoke` | `null` | false | — | `grants：撤回本机签过的一张授权单（编号）/ withdraw a grant this host signed · runs: revoke one` |
| `--timeout` | `null` | false | — | `run：最长秒数（默认 1800，≤ 7200）` |
| `command` | `null` | false | — | `run：-- <解释器> <脚本> [参数…]：让脚本用已存的密钥跑，Agent 只拿到打码后的输出；首次一张 Face ID 卡，之后同一脚本、同一密钥免卡；脚本一改就要重新授权 · runs：列出 / 撤销` |
| `--json` | `false` | false | — | `` |

### agentj send

```text
给所有在线的已批准设备发一条文字
```

```bash
agentj send --help
```

```text
usage: agentj send [-h] text
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | true | — | `` |

### agentj serve

```text
在前台运行 Agent J，收发手机消息（平时用 agentj service install 让它在后台运行）/ run Agent J in the foreground
```

```bash
agentj serve --help
```

```text
usage: agentj serve [-h] [--events {text,jsonl,quiet}] [--no-stdin]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--events` | `"text"` | false | `text`, `jsonl`, `quiet` | `text：终端（显示消息）· jsonl：脚本 · quiet：服务模式，只有元数据、不含消息` |
| `--no-stdin` | `false` | false | — | `不读终端输入（服务 / 后台）` |

### agentj service

```text
开机 / 登录后自动运行 serve：install · start · stop · restart · status
```

```bash
agentj service --help
```

```text
usage: agentj service [-h] [--json]
                      {install,uninstall,status,restart,start,stop,import-key}
                      [key]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `install`, `uninstall`, `status`, `restart`, `start`, `stop`, `import-key` | `install 安装 · start 启动 · stop 停止 · restart 重启 · uninstall 删除 · status 状态 · import-key 把这个终端里的一个 key 导入服务（不显示值）/ install, start, stop, restart, uninstall, status, import-key: copy one key from this terminal into the service (value never shown)` |
| `key` | `null` | false | — | `import-key：变量名，默认 OPENROUTER_API_KEY（Jev 审批第二层）/ import-key: the variable name, default OPENROUTER_API_KEY (Jev, approval layer 2)` |
| `--json` | `false` | false | — | `status 的机器可读输出` |
| `--deferred` | `null` | false | — | `内部参数（--help 隐藏）` |
| `--recovery-worker` | `null` | false | — | `内部参数（--help 隐藏）` |
| `--launchd-reload-worker` | `false` | false | — | `内部参数（--help 隐藏）` |
| `--peer-upgrade-job` | `null` | false | — | `内部参数（--help 隐藏）` |

### agentj setup

```text
首次准备：Agent J 主机前一次做完
```

```bash
agentj setup --help
```

```text
usage: agentj setup [-h] {checklist} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj setup checklist

```text
首次准备清单：只读，或 --resume 开始/继续
```

```bash
agentj setup checklist --help
```

```text
usage: agentj setup checklist [-h] [--guide | --resume | --check |
                              --item {seat,harness,desktop,phone,passkey,admin,phonepermissions,sudo,awake,service,updates,network,browser,gmail,youtube,bili,douyin,wechat,sites,google,keyring,files,macfiles,fda,accessibility,automation,screen,hardware,wx,tg,mail,botkey,exit} |
                              --open | --close] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--guide` | `false` | false | — | `本机主人逐项指引，只读` |
| `--resume` | `false` | false | — | `开始或继续，并把卡片发到手机` |
| `--check` | `false` | false | — | `实时只读复查` |
| `--item` | `null` | false | `seat`, `harness`, `desktop`, `phone`, `passkey`, `admin`, `phonepermissions`, `sudo`, `awake`, `service`, `updates`, `network`, `browser`, `gmail`, `youtube`, `bili`, `douyin`, `wechat`, `sites`, `google`, `keyring`, `files`, `macfiles`, `fda`, `accessibility`, `automation`, `screen`, `hardware`, `wx`, `tg`, `mail`, `botkey`, `exit` | `只复查这一项（网站项会真去查一次登录）/ re-check one item` |
| `--open` | `false` | false | — | `主人说要重开时：重新显示已收起的清单` |
| `--close / --pause` | `false` | false | — | `收起清单：手机/Agent J 主机网页立即收起，不再自动弹出；菜单里可重开` |
| `--json` | `false` | false | — | `` |

### agentj skill

```text

```

```bash
agentj skill --help
```

```text
usage: agentj skill [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                    [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                    [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                    [action] [value]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj skills

```text
技能健康度（最近使用、很久没用、归档 / 恢复）和「存成技能」建议
```

```bash
agentj skills --help
```

```text
usage: agentj skills [-h] {onboarding,health,archive,restore,suggest} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj skills archive

```text
把一个很久没用的技能移到归档文件夹（不删除，可恢复）/ move a skill to the archive folder (never deleted)
```

```bash
agentj skills archive --help
```

```text
usage: agentj skills archive [-h] [--json] name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `技能名` |
| `--json` | `false` | false | — | `` |

### agentj skills health

```text
每个技能最近一次使用、次数、是否很久没用
```

```bash
agentj skills health --help
```

```text
usage: agentj skills health [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj skills onboarding

```text
已装技能包难度、依赖与首个任务
```

```bash
agentj skills onboarding --help
```

```text
usage: agentj skills onboarding [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj skills restore

```text
把归档的技能放回原处
```

```bash
agentj skills restore --help
```

```text
usage: agentj skills restore [-h] [--json] name
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `name` | `null` | true | — | `技能名` |
| `--json` | `false` | false | — | `` |

### agentj skills suggest

```text
同类事做满 3 次后的「存成技能」建议；yes
```

```bash
agentj skills suggest --help
```

```text
usage: agentj skills suggest [-h] [--all] [--json] [{list,yes,no}] [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | `list`, `yes`, `no` | `` |
| `id` | `null` | false | — | `建议的 id` |
| `--all` | `false` | false | — | `也列出已回答和还在计数的` |
| `--json` | `false` | false | — | `` |

### agentj status

```text
serve 的状态
```

```bash
agentj status --help
```

```text
usage: agentj status [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `只输出 JSON` |

### agentj stop

```text
⛔ 全部停下：中断 Agent、拒绝待批准、收回批量授权、暂停定时任务（重启后仍停）/ stop everything
```

```bash
agentj stop --help
```

```text
usage: agentj stop [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj sudo

```text
请手机上的人批准并输入管理员密码，执行一条 sudo 命令（Agent 只拿到输出）/ run one command with sudo after the human approves it and types the password on the phone
```

```bash
agentj sudo --help
```

```text
usage: agentj sudo [-h] --why WHY [--effect EFFECT] [--timeout TIMEOUT]
                   [--json]
                   command [command ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--why` | `null` | true | — | `这条命令是做什么用的，用大白话写（手机上第一行显示；至少 6 个汉字或 12 个英文字符，不能只是重复命令）/ what the command is for, in plain words (shown first on the phone; ≥ 6 CJK or 12 Latin characters, not the command repeated)` |
| `--effect` | `""` | false | — | `会改什么` |
| `--timeout` | `600` | false | — | `命令最长运行秒数（≤ 3600）` |
| `--json` | `false` | false | — | `` |
| `command` | `null` | true | — | `-- <command> [args…]` |

### agentj sudo-helper

```text
管理员小助手：install 装一次（手机上输一次密码），之后 sudo 卡点同意并验证通行密钥 · sync · uninstall · status
```

```bash
agentj sudo-helper --help
```

```text
usage: agentj sudo-helper [-h] [--json] {install,sync,uninstall,status}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `install`, `sync`, `uninstall`, `status` | `` |
| `--json` | `false` | false | — | `` |

### agentj support

```text
找 Agent J 客服：遇到报错 / 看不懂的提示 / 疑似 bug / 文档误导 / 工作流想法，先自己问客服
```

```bash
agentj support --help
```

```text
usage: agentj support [-h] {ask,report,feedback,thread,list} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj support ask

```text
提问（默认等 3 分钟回复）/ ask a question (waits up to 3 min)
```

```bash
agentj support ask --help
```

```text
usage: agentj support ask [-h] [--file FILE] [--attach-doctor]
                          [--thread THREAD] [--wait WAIT] [--lang {zh,en}]
                          [--owner-confirmed]
                          [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `text` | `null` | false | — | `问题全文（或 --file）/ the text (or --file)` |
| `--file` | `null` | false | — | `从文件读正文` |
| `--attach-doctor` | `false` | false | — | `附上脱敏后的 agentj doctor 输出和版本` |
| `--thread` | `null` | false | — | `接着一个已有会话问` |
| `--wait` | `180` | false | — | `等回复的秒数（0 = 不等）/ seconds to wait (0 = do not wait)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--owner-confirmed` | `false` | false | — | `旧参数，已不需要：消息总会发出，只做凭据脱敏` |

### agentj support feedback

```text
反馈
```

```bash
agentj support feedback --help
```

```text
usage: agentj support feedback [-h] [--kind {bug,report}] [--file FILE]
                               [--attach-doctor] [--thread THREAD]
                               [--wait WAIT] [--lang {zh,en}]
                               [--owner-confirmed]
                               [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--kind` | `"report"` | false | `bug`, `report` | `` |
| `text` | `null` | false | — | `问题全文（或 --file）/ the text (or --file)` |
| `--file` | `null` | false | — | `从文件读正文` |
| `--attach-doctor` | `false` | false | — | `附上脱敏后的 agentj doctor 输出和版本` |
| `--thread` | `null` | false | — | `接着一个已有会话问` |
| `--wait` | `0` | false | — | `等回复的秒数（0 = 不等）/ seconds to wait (0 = do not wait)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--owner-confirmed` | `false` | false | — | `旧参数，已不需要：消息总会发出，只做凭据脱敏` |

### agentj support list

```text
这台Agent J 主机开过的客服会话
```

```bash
agentj support list --help
```

```text
usage: agentj support list [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj support report

```text
报告 bug / 文档问题 / 工作流想法
```

```bash
agentj support report --help
```

```text
usage: agentj support report [-h] [--kind {bug,report}] [--file FILE]
                             [--attach-doctor] [--thread THREAD] [--wait WAIT]
                             [--lang {zh,en}] [--owner-confirmed]
                             [text ...]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--kind` | `"bug"` | false | `bug`, `report` | `` |
| `text` | `null` | false | — | `问题全文（或 --file）/ the text (or --file)` |
| `--file` | `null` | false | — | `从文件读正文` |
| `--attach-doctor` | `false` | false | — | `附上脱敏后的 agentj doctor 输出和版本` |
| `--thread` | `null` | false | — | `接着一个已有会话问` |
| `--wait` | `180` | false | — | `等回复的秒数（0 = 不等）/ seconds to wait (0 = do not wait)` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--owner-confirmed` | `false` | false | — | `旧参数，已不需要：消息总会发出，只做凭据脱敏` |

### agentj support thread

```text
查看一个会话
```

```bash
agentj support thread --help
```

```text
usage: agentj support thread [-h] [--wait WAIT] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `id` | `null` | true | — | `` |
| `--wait` | `0` | false | — | `最多等新回复的秒数（≤ 25）/ seconds to wait for news (≤ 25)` |

### agentj tasks

```text
定时任务：create --contract FILE · list · show · enable · disable · run [--dry-run] · migrate <id\|--all> · unmigrate <id>
```

```bash
agentj tasks --help
```

```text
usage: agentj tasks [-h] [--contract CONTRACT] [--all] [--dry-run] [--json]
                    {list,show,enable,disable,run,migrate,unmigrate,create}
                    [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `mode` | `null` | true | `list`, `show`, `enable`, `disable`, `run`, `migrate`, `unmigrate`, `create` | `` |
| `--contract` | `null` | false | — | `create: JSON contract with task, prompt and optional declared transfer / 创建任务合同` |
| `--all` | `false` | false | — | `migrate：所有已启用的任务` |
| `id` | `null` | false | — | `` |
| `--dry-run` | `false` | false | — | `run：只显示会怎么跑，不运行` |
| `--json` | `false` | false | — | `` |

### agentj telegram-cursor

```text
Telegram 接管 / 回滚的 cursor：status · fence drain\|off · import · export（只有编号，不存消息）
```

```bash
agentj telegram-cursor --help
```

```text
usage: agentj telegram-cursor [-h] {status,fence,import,export} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj telegram-cursor export

```text
Agent J → Relay（回滚）：把已消费的位置写回 Relay（只前进不后退）
```

```bash
agentj telegram-cursor export --help
```

```text
usage: agentj telegram-cursor export [-h] --relay-offset RELAY_OFFSET
                                     [--force]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--relay-offset` | `null` | true | — | `` |
| `--force` | `false` | false | — | `Agent J stopped with replies still owed: export anyway, list those turns as uncertain` |

### agentj telegram-cursor fence

```text

```

```bash
agentj telegram-cursor fence --help
```

```text
usage: agentj telegram-cursor fence [-h] [--wait WAIT] {drain,off}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `state` | `null` | true | `drain`, `off` | `` |
| `--wait` | `0` | false | — | `seconds to wait until every owed reply is sent` |

### agentj telegram-cursor import

```text
Relay → Agent J：从 Relay 的 offset 文件接续（取较大值）
```

```bash
agentj telegram-cursor import --help
```

```text
usage: agentj telegram-cursor import [-h] --relay-offset RELAY_OFFSET
                                     [--bot-id BOT_ID]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--relay-offset` | `null` | true | — | `` |
| `--bot-id` | `null` | false | — | `` |

### agentj telegram-cursor status

```text

```

```bash
agentj telegram-cursor status --help
```

```text
usage: agentj telegram-cursor status [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj terminal

```text
网页终端：status · enable · allow · deny · disable · forget · logs · open · output
```

```bash
agentj terminal --help
```

```text
usage: agentj terminal [-h] [--device DEVICE] [--minutes MINUTES]
                       [--hours HOURS] [--allow-web] [--cmd CMD]
                       [--lines LINES] [--json]
                       {status,enable,allow,deny,disable,forget,logs,open,output}
                       [target]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | true | `status`, `enable`, `allow`, `deny`, `disable`, `forget`, `logs`, `open`, `output` | `` |
| `target` | `null` | false | — | `遥控器（id 或名字），用于 allow、deny、forget` |
| `--device` | `null` | false | — | `enable：能用的遥控器（可多次；默认 = 唯一有通行密钥的那台）/ a remote (repeatable)` |
| `--minutes` | `null` | false | — | `enable：每次最长几分钟（1–60，默认 15）/ minutes per session` |
| `--hours` | `null` | false | — | `allow：几小时后自动取消（1–24，默认 2）/ hours until it ends` |
| `--allow-web` | `false` | false | — | `允许网页版遥控器` |
| `--cmd` | `null` | false | — | `open：在设备终端光标处填好这一行（不会自动运行）/ prefill this line at the device terminal cursor (never sent)` |
| `--lines` | `null` | false | — | `output：最后几行（1–2000，默认 200）/ the last N lines` |
| `--json` | `false` | false | — | `` |

### agentj theme

```text
手机外观主题（颜色、左上角 logo、发送图标、跳舞机器人 / 圆点）：一个文件夹 = theme.json + PNG 图；先 validate，全部通过才能 apply，原来的自动休眠，随时 restore 或 reset 回出厂
```

```bash
agentj theme --help
```

```text
usage: agentj theme [-h]
                    {list,show,validate,apply,reset,restore,export,schema} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj theme apply

```text
换上一个主题（先检查；原来的自动休眠）/ switch (checked first; the old one goes dormant)
```

```bash
agentj theme apply --help
```

```text
usage: agentj theme apply [-h] [--json] target
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `target` | `null` | true | — | `主题文件夹，或 robots、dots` |
| `--json` | `false` | false | — | `` |

### agentj theme export

```text
把出厂或正在用的主题复制到新文件夹当模板
```

```bash
agentj theme export --help
```

```text
usage: agentj theme export [-h] [--json] which dest
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `which` | `null` | true | — | `robots · dots · active` |
| `dest` | `null` | true | — | `新的空文件夹` |
| `--json` | `false` | false | — | `` |

### agentj theme list

```text
出厂、正在用、休眠的主题
```

```bash
agentj theme list --help
```

```text
usage: agentj theme list [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj theme reset

```text
一键回出厂（跳舞机器人）/ back to the factory look (dancing robots)
```

```bash
agentj theme reset --help
```

```text
usage: agentj theme reset [-h] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |

### agentj theme restore

```text
唤醒一个休眠的主题
```

```bash
agentj theme restore --help
```

```text
usage: agentj theme restore [-h] [--json] entry
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `entry` | `null` | true | — | `agentj theme list 里休眠主题的名字` |
| `--json` | `false` | false | — | `` |

### agentj theme schema

```text
打印主题 JSON Schema
```

```bash
agentj theme schema --help
```

```text
usage: agentj theme schema [-h] [--path]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--path` | `false` | false | — | `只打印文件路径` |

### agentj theme show

```text
看一个主题的全部设置（默认正在用的）/ every setting of a theme (default: the active one)
```

```bash
agentj theme show --help
```

```text
usage: agentj theme show [-h] [--json] [which]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `which` | `""` | false | — | `active（默认）、robots、dots 或主题文件夹` |
| `--json` | `false` | false | — | `` |

### agentj theme validate

```text
检查一个主题文件夹（schema + 尺寸、帧数、格式、对比度）/ check a theme folder
```

```bash
agentj theme validate --help
```

```text
usage: agentj theme validate [-h] [--json] folder
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `folder` | `null` | true | — | `主题文件夹（theme.json 所在的文件夹）/ the theme folder (where theme.json is)` |
| `--json` | `false` | false | — | `` |

### agentj trash

```text
Agent J 回收站：list [--json] · restore <id>（只回原路径） · review · confirm <id>… · sweep [--dry-run] · [--] <path>…（= agentj delete；名叫 list、restore 的文件放在 -- 后）
```

```bash
agentj trash --help
```

```text
usage: agentj trash [-h] [--json] ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `args` | `null` | false | — | `list \| restore \| review \| confirm \| sweep \| [--] <path>…` |

### agentj tts

```text
朗读音色的查询、试听和设置
```

```bash
agentj tts --help
```

```text
usage: agentj tts [-h] {voice} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj tts voice

```text

```

```bash
agentj tts voice --help
```

```text
usage: agentj tts voice [-h] {list,set,preview} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj tts voice list

```text
查询已配置服务商的可选音色
```

```bash
agentj tts voice list --help
```

```text
usage: agentj tts voice list [-h] [--provider {phone,elevenlabs,volcengine}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--provider` | `null` | false | `phone`, `elevenlabs`, `volcengine` | `` |

### agentj tts voice preview

```text
用指定音色读一句短句
```

```bash
agentj tts voice preview --help
```

```text
usage: agentj tts voice preview [-h] --provider {elevenlabs,volcengine}
                                --voice VOICE --say SAY --out OUT [--confirm]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--provider` | `null` | true | `elevenlabs`, `volcengine` | `` |
| `--voice` | `null` | true | — | `` |
| `--say` | `null` | true | — | `试听文字，最多 120 字符` |
| `--out` | `null` | true | — | `一个尚未存在的 WAV 路径` |
| `--confirm` | `false` | false | — | `主人已同意发给该服务商并可能付费` |

### agentj tts voice set

```text
保存主人选中的音色
```

```bash
agentj tts voice set --help
```

```text
usage: agentj tts voice set [-h] --provider {phone,elevenlabs,volcengine}
                            --voice VOICE [--name NAME]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--provider` | `null` | true | `phone`, `elevenlabs`, `volcengine` | `` |
| `--voice` | `null` | true | — | `声音 ID（系统音色填名称或 URI，留空恢复默认）/ voice ID, system voice name or URI` |
| `--name` | `null` | false | — | `显示名称` |

### agentj unlink

```text
把这台Agent J 主机移出 Agent J 账号（删掉这台Agent J 主机上的账号记录）/ take the Agent J host out of the Agent J account
```

```bash
agentj unlink --help
```

```text
usage: agentj unlink [-h] [--skip-revocation-sync]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--skip-revocation-sync` | `false` | false | — | `不先同步账户页的吊销记录就解绑。风险：刚吊销的遥控器换席位后可能重新连上；只在同步一直不成功时由主人自己决定` |

### agentj unlock-self

```text
管理对 Agent J 程序文件的本地改动（备份、补丁、扩展目录）/ manage local edits to Agent J's program files (backups, patches, extension dir)
```

```bash
agentj unlock-self --help
```

```text
usage: agentj unlock-self [-h] [--summary SUMMARY] [--json] [--record |
                          --list | --check | --reapply ID | --ext-dir]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--summary` | `""` | false | — | `配合 --record：这次修复的一句话说明` |
| `--json` | `false` | false | — | `输出 JSON` |
| `--record` | `false` | false | — | `备份当前 bug 修复并生成补丁记入本地自改清单` |
| `--list` | `false` | false | — | `列出本地自改清单与独立扩展目录` |
| `--check` | `false` | false | — | `对照当前版本检查自改补丁（官方已修则归档，未修提示重打）/ check patches after upgrade` |
| `--reapply` | `null` | false | — | `一键重新打回指定补丁` |
| `--ext-dir` | `false` | false | — | `初始化并显示新功能独立扩展目录 ~/.agentj-local/` |

### agentj update

```text
check 查版本 · apply Agent 自升级（无需终端）· auto on\|off
```

```bash
agentj update --help
```

```text
usage: agentj update [-h] [--reinstall] [--yes] [--json]
                     [--authorization AJUP-…] [--from-email FILE|-]
                     [--wheel FILE] [--version VERSION]
                     {check,apply,auto,rollback,request-owner}
                     [{on,off,status}]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--reinstall` | `false` | false | — | `重新安装当前已签名版本` |
| `--yes` | `false` | false | — | `跳过升级前确认：现在会打断的事照样打断` |
| `mode` | `null` | true | `check`, `apply`, `auto`, `rollback`, `request-owner` | `` |
| `switch` | `"status"` | false | `on`, `off`, `status` | `auto 的开关` |
| `--json` | `false` | false | — | `check 的机器可读输出` |
| `--authorization` | `null` | false | — | `主人升级邮件里的授权码` |
| `--from-email` | `null` | false | — | `整封升级邮件（文件或 - 读标准输入）：从中找授权码和目标版本` |
| `--wheel` | `null` | false | — | `apply：从本机 wheel 安装（主人终端，走 /update 同一任务）/ apply: install a local wheel through the /update job (owner terminal only)` |
| `--version` | `null` | false | — | `目标版本（缺省：邮件里的目标版本，或公开仓库的最新版）/ target version (default: the email's, or the latest)` |

### agentj usage

```text
spend and speed of turns and background tasks (local only) / 花费与速度
```

```bash
agentj usage --help
```

```text
usage: agentj usage [-h] [--days DAYS] [--week] [--json] [--lang {zh,en}]
                    [--in INPUT] [--out OUTPUT] [--cache-read CACHE_READ]
                    [--cache-write CACHE_WRITE] [--remove]
                    [{prices,price}] [model]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `null` | false | `prices`, `price` | `prices = show the price table; price = set one row` |
| `model` | `null` | false | — | `model id (for price)` |
| `--days` | `1` | false | — | `` |
| `--week` | `false` | false | — | `the last 7 days` |
| `--json` | `false` | false | — | `` |
| `--lang` | `null` | false | `zh`, `en` | `` |
| `--in` | `null` | false | — | `` |
| `--out` | `null` | false | — | `` |
| `--cache-read` | `null` | false | — | `` |
| `--cache-write` | `null` | false | — | `` |
| `--remove` | `false` | false | — | `drop the owner's row for this model` |

### agentj uv

```text
指纹清单
```

```bash
agentj uv --help
```

```text
usage: agentj uv [-h] {list} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj uv list

```text

```

```bash
agentj uv list --help
```

```text
usage: agentj uv list [-h]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj verify-owner

```text
可选：请主人在已配对网页扫指纹验明身份（每次都通知所有已绑定的主人通道；谨慎使用）
```

```bash
agentj verify-owner --help
```

```text
usage: agentj verify-owner [-h] [--wait-s WAIT_S] what
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `what` | `null` | true | — | `要做的事，一句话` |
| `--wait-s` | `600` | false | — | `最多等几秒` |

### agentj voice

```text

```

```bash
agentj voice --help
```

```text
usage: agentj voice [-h] [--owner-id OWNER_ID] [--key-env KEY_ENV] [--tts TTS]
                    [--gender GENDER] [--lang LANG] [--text TEXT] [--say SAY]
                    [--label LABEL] [--run RUN] [--json] [--owner-confirmed]
                    [action] [value]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `action` | `"list"` | false | — | `` |
| `value` | `null` | false | — | `` |
| `--owner-id` | `null` | false | — | `` |
| `--key-env` | `"TELEGRAM_BOT_TOKEN"` | false | — | `` |
| `--tts` | `null` | false | — | `` |
| `--gender` | `null` | false | — | `` |
| `--lang` | `null` | false | — | `` |
| `--text` | `null` | false | — | `` |
| `--say` | `null` | false | — | `` |
| `--label` | `null` | false | — | `` |
| `--run` | `null` | false | — | `` |
| `--json` | `false` | false | — | `` |
| `--owner-confirmed` | `false` | false | — | `` |

### agentj wechat

```text
微信 ClawBot
```

```bash
agentj wechat --help
```

```text
usage: agentj wechat [-h] [--model MODEL] [--phone]
                     {setup,status,unbind,pending,claim,avatar} [id]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `op` | `null` | true | `setup`, `status`, `unbind`, `pending`, `claim`, `avatar` | `` |
| `id` | `null` | false | — | `` |
| `--model` | `null` | false | — | `已绑定 OpenRouter 的主人所选模型` |
| `--phone` | `false` | false | — | `在已配对网页显示绑定码` |

### agentj wizard

```text
工作流设计向导：install · apply · doctor · templates · add-template · dry-run
```

```bash
agentj wizard --help
```

```text
usage: agentj wizard [-h]
                     {install,apply,diff,resolve,register,doctor,templates,add-template,starters,dry-run} ...
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |

### agentj wizard add-template

```text
下载并装好一个模板（休眠）/ install one template, dormant
```

```bash
agentj wizard add-template --help
```

```text
usage: agentj wizard add-template [-h] [--dir DIR] [--json] id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `id` | `null` | true | — | `` |
| `--json` | `false` | false | — | `` |

### agentj wizard apply

```text
把暂存目录里生成的文件落盘（改过的文件不覆盖，写 .wizard-new）/ place generated files
```

```bash
agentj wizard apply --help
```

```text
usage: agentj wizard apply [-h] [--dir DIR] [--from SRC] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--from` | `".agentj/wizard-staging"` | false | — | `暂存目录（默认 .agentj/wizard-staging）` |
| `--json` | `false` | false | — | `` |

### agentj wizard diff

```text
显示 .wizard-new 和现有文件的差异
```

```bash
agentj wizard diff --help
```

```text
usage: agentj wizard diff [-h] [--dir DIR] [--file FILE]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--file` | `null` | false | — | `只看这一个（相对路径）` |

### agentj wizard doctor

```text
检查生成物：入口、七份 boot set、STRUCTURE.json、frontmatter、占位符、密钥
```

```bash
agentj wizard doctor --help
```

```text
usage: agentj wizard doctor [-h] [--dir DIR] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj wizard dry-run

```text
用模板自带的虚构样例演练一次（隔离运行，不产生外部动作），读 VERDICT
```

```bash
agentj wizard dry-run --help
```

```text
usage: agentj wizard dry-run [-h] [--dir DIR]
                             [--harness {claude,codex,opencode}]
                             [--model MODEL] [--timeout TIMEOUT] [--json]
                             id
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `id` | `null` | true | — | `` |
| `--harness` | `null` | false | `claude`, `codex`, `opencode` | `` |
| `--model` | `null` | false | — | `模型（默认用你自己的设置）` |
| `--timeout` | `600` | false | — | `` |
| `--json` | `false` | false | — | `` |

### agentj wizard install

```text
把向导 skill 装进工作目录（不覆盖已有文件）/ install the wizard skill (never overwrites)
```

```bash
agentj wizard install --help
```

```text
usage: agentj wizard install [-h] [--dir DIR]
                             [--harness {claude,codex,opencode,all}]
                             [--lang {zh,en}] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--harness` | `null` | false | `claude`, `codex`, `opencode`, `all` | `默认 = agentj agent 选的那个，没选则三个都装` |
| `--lang` | `null` | false | `zh`, `en` | `入口文件里「先查文档」那段只用一种语言（默认中英都有）/ one language for the "look it up first" section` |
| `--json` | `false` | false | — | `` |

### agentj wizard register

```text
把工作流文件夹登记进 CEO 花名册 documentation/ROLES.md（只追加）/ register workflow folders in the CEO roster
```

```bash
agentj wizard register --help
```

```text
usage: agentj wizard register [-h] [--dir DIR] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj wizard resolve

```text
人决定后：保留自己的（mine）或用向导的（new）/ settle one .wizard-new
```

```bash
agentj wizard resolve --help
```

```text
usage: agentj wizard resolve [-h] [--dir DIR] --file FILE --keep {mine,new}
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--file` | `null` | true | — | `` |
| `--keep` | `null` | true | `mine`, `new` | `` |

### agentj wizard starters

```text
广场预装的 3 个示例工作流：状态
```

```bash
agentj wizard starters --help
```

```text
usage: agentj wizard starters [-h] [--dir DIR] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj wizard templates

```text
列出可用模板（需要已绑定、席位有效）/ list templates (bound host, valid seat)
```

```bash
agentj wizard templates --help
```

```text
usage: agentj wizard templates [-h] [--dir DIR] [--json]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--dir` | `null` | false | — | `Agent 的工作目录（默认 agentj agent 设的目录）/ the Agent's working folder` |
| `--json` | `false` | false | — | `` |

### agentj workflows

```text
工作根目录里的工作流、技能和记忆文件（只读，手机「工作流」页看到的）/ the workflows, skills and memory files the phone's pages show (read-only)
```

```bash
agentj workflows --help
```

```text
usage: agentj workflows [-h] [--json] [--staff-hint FOLDER]
```

| 参数 | 默认值 | 必填 | 可选值 | 说明 |
| --- | --- | --- | --- | --- |
| `-h / --help` | `null` | false | — | `show this help message and exit` |
| `--json` | `false` | false | — | `` |
| `--staff-hint` | `null` | false | — | `派活给这个工作流的 CEO 前：员工数，没有员工时（每家只一次）附一句提示` |

</details>

Agent J Father 是官方反馈平台。标准说法：请把问题汇报给 Agent J 开发者（客服平台）；轻松说法：把这事告诉你爸爸。手机用 `/feedback-to-agentj-father <内容>`，主人下令脱敏直发，Agent 自发先请示。

Agent J 不拦工具调用：AI 编程工具要问权限时，由 Agent J 代答放行并记进记录，只有它的提问会到手机；要禁止某些操作，用该工具自己的禁止规则或沙箱。只有 `agentj uv list` 明确列出的 Agent J 命令和对应手机操作要求主人当场验证。隔离关闭时仍按清单验证。后台、心跳、恢复、Webhook 和邮件回合使用同一规则，好友和客服的独立入口保留各自的权限。`approval.level`、`approval.goal_nocard`等审批安全设置本身在清单中，修改要当场验证，不能借设置免除清单命令的验证。旧 standard / strict / native 值保留兼容。`agentj approvals --verify`核对审批记录的签名、请求与有效期；主机拒绝和主人拒绝会分别记原因。

AI 工具的全权限启动参数、配置、短别名与回退方法：[全权限启动（三种方式）](/docs/setup-agents/#full-access)。

## 验证密钥，在隔离会话中重新加载


`secret request --verify-url` 的 `{value}` 除了验证请求头，还可放在 URL 路径或查询参数中。路径和查询参数替换时会做百分号编码。不要把占位符放在 URL 的协议、主机、用户信息或端口里，这些位置会被拒绝。输入的值不得进入命令参数、聊天或日志；验证错误不会打印替换后的 URL。

手机密钥卡保存到服务环境文件后会触发重读，Telegram 重新绑定也会先重读。重新加载可以添加或更新已保存的密钥；从文件中删除密钥后，仍需重启服务才能清除进程里已有的值。

隔离内执行 `agentj reload` 或 `agentj channel add`，可能无法访问主机控制 socket。提示会说明在这里无法核实状态。请从已配对手机重新加载或重新绑定 Telegram；需要重启时，用「设置」→「紧急修复」→「重启服务」并由主人确认。输入管理员密码也不能让隔离内看见被隐藏的 socket。
