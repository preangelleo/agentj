---
title: 装好 AI 命令行工具
nav: 手动安装 AI 工具
summary: 空Agent J 主机也能开始：三个系统的基础依赖、六个 AI 工具、PATH、登录和全权限设置。
order: 17
---


# 装好 AI 命令行工具

先选系统，再按菜单完成基础依赖和工具安装。所有命令在自己的Agent J 主机终端执行。

只想先用 OpenCode 接着安装 Agent J？装好 curl 后直接看下方 OpenCode 段的最快上手路线，不需要先装 Homebrew、Node 或 npm。Node 步骤只用于 npm 安装路线；Claude Code 和 Codex 的官方脚本也不需要 Node。

手机遥控需要工具继续执行；全权限能减少反复弹出的审批。风险：AI 可以以你的用户权限改文件和执行命令，只对可信目录和任务启用。项目或公司设置仍可能要求审批。

只想装好 Agent J 加一个 AI，不想逐个工具配置？用 [一条命令自己装](/docs/install/#one-command)，它会按需调用本页的脚本。

[安装 Agent J](/docs/install/) · [Agent J 主机上怎么用](/docs/computer/) · [agentj 命令参考](/docs/cli/)

## 默认助手网关隐私说明 {#default-agent-privacy}

使用默认助手时，请求与回复只在 Agent J 网关进程内存中以明文经过，转发给模型服务商后即丢弃；不落盘、不写日志、不留存内容。只记录计费元数据：用量（token 数）、时间、扣减积分、主机或账户 ID。首次使用前必须明示对话经 Agent J 网关处理：中国大陆主人的数据由境内服务商处理，其他地区由境外服务商处理。你可以在设置里关闭默认助手，或改用自己的模型账号，不经我们的网关。其余对话、媒体与凭据仍保持端到端加密。本说明披露获批范围，不代表网关已上线；首次明示与地区验证仍是启用前条件。

## 一键安装

先在下面对应系统中装好 curl。脚本询问装哪些工具，再用短超时探测官方服务连通性，不发送用户数据。能连通默认原生登录；连不通推荐 AgentsRelay，使用另一条服务入口。你可以改选，也可用 `--relay` / `--no-relay` 指定。连通不代表所在地区或账号一定可用。默认备份并合并全权限配置，开着全权限时脚本会打印警告；`--no-full-access` 保留默认审批。`--dry-run` 不下载、不写文件。macOS 和 Ubuntu/Debian/WSL2 支持自动安装。 在香港又不想买中转：加 `--gemini`，用你自己的 Google Cloud key，见[用 Google Gemini](#gemini)。


```bash
curl -fsSL https://agentj.app/setup-agents.sh | bash
```


更稳妥：先下载、看内容、核对 SHA256，再执行（每条分别复制）。


```bash
curl -fsSL https://agentj.app/setup-agents.sh -o setup-agents.sh
```



```bash
less setup-agents.sh
```



```bash
shasum -a 256 setup-agents.sh
```


SHA256 sh: `7a81f28cfc40b55f968cf1bfc49dbecea610fb217dcdf13133da6a28cab12fc7`


```bash
bash setup-agents.sh --dry-run
```



```bash
bash setup-agents.sh
```


流程：选工具 → 选原生登录或 AgentsRelay → Relay 路线先注册、隐藏输入 key 并通过真实模型请求 → 装依赖和 CLI → 检查原生二进制并试跑离线帮助 → 添加别名 → 可选启动 Agent J 正式安装助手 → 绑定账号、配对手机。正式助手会通过真实模型调用验证并复用已有 CLI 登录，配对后直接聊天；没有可调用的受支持 CLI 时才要求新服务 key。

npm 安装失败或超时会自动重试 `registry.npmmirror.com`，连同平台可选依赖一起下载，不必加 `--mirror`；该开关仅表示优先镜像。根包与平台包的 SHA512 必须和 npmjs 官方元数据一致，下载到的压缩包也要校验。官方元数据不可用或哈希不一致就停下，不把未核实的镜像当成功。Node 压缩包也可从镜像下载，但 SHA256 只认 nodejs.org 官方 SHASUMS256.txt（仅 HTTPS、TLS 1.2 以上）；官方清单取不到或字节对不上就停下，请自行安装 Node.js 22+ 后重跑。镜像只解决下载，不改变模型服务的地区限制。脚本不从 GitHub Releases 下载 CLI 二进制；本站也不托管 Claude Code 或 Codex。

每个 CLI 都要通过 `--version` 和离线 `--help`。原生工具还会检查平台包、CPU 架构、glibc/musl 选择，试跑二进制和随包提供的 ripgrep。缺组件会报`安装不完整：缺 …`并给修复命令，不报成功。Gemini 还会检查并加载它的平台原生 Node 终端组件。macOS 不再按版本号拒绝，实际运行失败才说明是否需要升级系统库。

通过检查的工具会幂等添加 bash/zsh 的 `cx` / `cc` / `oc` / `gx`；Windows 助手为已检查的 WSL 工具添加 PowerShell 函数。打开新终端生效。`--no-aliases` 可关闭（PowerShell 为 `-NoAliases`）；`--no-full-access` 创建不带全权限参数的别名。`cc` 会覆盖交互终端里的 C 编译器命令；编译器可用 `command cc`，或把别名改成 `ccx`。


```bash
bash setup-agents.sh --mirror
```


仅配置全权限也可重跑，已有工具不会重装：


```bash
bash setup-agents.sh --cli opencode,codex --no-relay
```


## macOS 系统 {#macos}

菜单：先检查系统；只装 OpenCode 可直接跳到下方 OpenCode 段。需要 npm 路线时再按 Homebrew → 依赖 → Node → PATH 继续。macOS 自带 `/usr/bin/curl`；找不到 curl 时直接用完整路径。

检查是否已有：


```bash
sw_vers -productVersion
```



```bash
uname -m
```



```bash
/usr/bin/curl --version
```



```bash
command -v brew
```


没有 Homebrew：官方安装器可能要求Agent J 主机密码和 Command Line Tools。


```bash
/bin/bash -c "$(/usr/bin/curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```


Apple Silicon（arm64）：


```bash
eval "$(/opt/homebrew/bin/brew shellenv)"
```



```bash
echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
```


Intel（x86_64）：


```bash
eval "$(/usr/local/bin/brew shellenv)"
```



```bash
echo 'eval "$(/usr/local/bin/brew shellenv)"' >> ~/.zprofile
```


默认 zsh 写 `~/.zprofile`；bash 登录终端改写 `~/.bash_profile`，不要两个架构都加。


```bash
xcode-select -p
```



```bash
xcode-select --install
```



```bash
git --version
```



```bash
python3 --version
```



```bash
brew install curl git python xz
```



```bash
node --version
```



```bash
npm --version
```



```bash
brew install node@22
```



```bash
export PATH="$(brew --prefix node@22)/bin:$PATH"
```



```bash
echo 'export PATH="$(brew --prefix node@22)/bin:$PATH"' >> ~/.zshrc
```



```bash
source ~/.zshrc
```


Homebrew 不可用时，从 [Node 官网](https://nodejs.org/en/download) 下载与你架构相符的 LTS 安装包。

## Linux 系统 {#linux}

菜单：系统检查 → apt 装 curl；然后可直接装下方 OpenCode。npm 路线才需要继续 Node → PATH。以下适用 Ubuntu 24.04+ / Debian 12+，其他发行版先用其包管理器装同名依赖。


```bash
uname -sm
```



```bash
command -v curl
```



```bash
git --version
```



```bash
python3 --version
```



```bash
cc --version
```



```bash
make --version
```



```bash
test -f /etc/ssl/certs/ca-certificates.crt
```



```bash
command -v nano
```


没有 curl 也能先执行 apt；sudo 要你在Agent J 主机上输入密码。容器/root 可去掉 sudo。


```bash
sudo apt-get update
```



```bash
sudo apt-get install -y curl git ca-certificates build-essential python3 xz-utils nano
```



```bash
node --version
```



```bash
npm --version
```


缺少或低于 Node 22：安装 nvm，再装 Node 22。命令把 Node/npm 放在用户目录。


```bash
curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
```



```bash
export NVM_DIR="$HOME/.nvm"
```



```bash
. "$NVM_DIR/nvm.sh"
```



```bash
nvm install 22
```



```bash
nvm alias default 22
```


Node 下载慢可用国内镜像重试：


```bash
NVM_NODEJS_ORG_MIRROR=https://npmmirror.com/mirrors/node nvm install 22
```


脚本需要 Python 3.11+；低版本先升级系统或安装发行版提供的 Python 3.11+。没有 npm 就安装 Node LTS，npm 随它一起安装；不要只装一个旧 npm。

## Windows 系统 {#windows}

菜单：管理员 PowerShell → WSL2 → Ubuntu → 用户名/密码 → Linux 步骤 → 四个工具。Agent J 在 Windows 上只支持 WSL2 路线。需 Windows 10 build 19041+ 或 Windows 11，BIOS 虚拟化开启。

检查是否已有（管理员 PowerShell）：


```powershell
wsl --status
```



```powershell
wsl --list --verbose
```



```powershell
wsl --install -d Ubuntu
```



```powershell
wsl --set-default-version 2
```


已有 Ubuntu 但 VERSION=1：


```powershell
wsl --set-version Ubuntu 2
```


按提示重启 Windows，打开 Ubuntu，首次建立 Linux 用户名/密码。密码输入不显示字符。


```powershell
wsl -d Ubuntu
```


也可以下载 Windows 引导脚本，查看后运行：


```powershell
Invoke-WebRequest https://agentj.app/setup-agents.ps1 -OutFile setup-agents.ps1
```



```powershell
Get-Content ./setup-agents.ps1
```



```powershell
Get-FileHash ./setup-agents.ps1 -Algorithm SHA256
```


SHA256 ps1: `0ef880556453c6a9853fc6f3e71228debec980f072b76688281c3cff58b12ab1`


```powershell
./setup-agents.ps1 -DryRun
```



```powershell
./setup-agents.ps1
```


如果执行策略阻止脚本，不改整机策略；按上面的 wsl 命令手动安装。接下来所有 bash 命令都在 Ubuntu 窗口执行，包括 Linux Tab 的依赖和 Node 指令。工作目录建议放 `~/projects`，不要放 `/mnt/c`。


```bash
sudo apt-get update
```



```bash
sudo apt-get install -y curl ca-certificates
```



```bash
curl -fsSL https://agentj.app/setup-agents.sh | bash
```


详见 [微软 WSL 官方指南](https://learn.microsoft.com/en-us/windows/wsl/install)。

## 安装依赖 {#dependencies}

上面的系统菜单解决缺少 curl / npm / Python / 编译工具。依赖安装失败时停在该步骤，修复网络或包管理器后重跑；脚本会给出本页对应锚点。

## 设置命令路径 {#path}

npm 路线统一用用户目录；下面先让当前终端能找到它，以及官方安装器使用的路径。


```bash
export PATH="$HOME/.local/share/agentj-setup/npm/bin:$HOME/.local/bin:$HOME/.opencode/bin:$PATH"
```


zsh 写入并加载（首次执行一次）：


```bash
echo 'export PATH="$HOME/.local/share/agentj-setup/npm/bin:$HOME/.local/bin:$HOME/.opencode/bin:$PATH"' >> ~/.zshrc
```



```bash
source ~/.zshrc
```


bash：这一行必须放在 `~/.bashrc` 非交互 early-return 前面；下面用 sed 插在开头，再加载。


```bash
touch ~/.bashrc
```



```bash
sed -i.bak '1i export PATH="$HOME/.local/share/agentj-setup/npm/bin:$HOME/.local/bin:$HOME/.opencode/bin:$PATH"' ~/.bashrc
```



```bash
source ~/.bashrc
```


macOS 的 BSD sed 不接受这条 Linux 命令；mac bash 用编辑器把同一 export 行放在 ~/.bashrc 开头，并在 ~/.bash_profile 里加载 ~/.bashrc。新开终端后再次验证。


```bash
command -v node
```



```bash
command -v npm
```


## 安装 OpenCode {#opencode}

检查是否已有：


```bash
opencode --version
```



```bash
command -v opencode
```


主路线（OpenCode v2 官方脚本；macOS / Linux / WSL，不需要 Node/npm）：

```bash
curl -fsSL https://opencode.ai/v2/install | bash
```

接着按自己的 shell 逐条复制并执行下面的命令。安装脚本会写启动文件，但改不了当前终端的 PATH。macOS 默认用 zsh；`>>` 会创建缺失的文件。PATH 那行重复执行无害，只会在 PATH 里重复加入同一个目录。

zsh（macOS 默认）：

```bash
echo 'export PATH="$HOME/.opencode/bin:$PATH"' >> ~/.zshrc
```



```bash
source ~/.zshrc
```



```bash
opencode --version
```

bash（Linux / WSL；没有 `~/.bashrc` 也会自动创建）：

```bash
echo 'export PATH="$HOME/.opencode/bin:$PATH"' >> ~/.bashrc
```



```bash
source ~/.bashrc
```



```bash
opencode --version
```

新开终端后再验证一次。bash 的 PATH 行应放在非交互 early-return 前；macOS 若使用 bash 登录终端，还需在 `~/.bash_profile` 中加载 `~/.bashrc`。

npm 备用路线（先安装 Node/npm，并完成上方 PATH 设置）：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @opencode/cli
```


国内 npm 镜像备用：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @opencode/cli --registry=https://registry.npmmirror.com
```


命令名仍是 `opencode`（npm 也提供 `opencode2`）。npm 安装时请保留 postinstall 脚本和平台可选依赖：安装脚本负责放好本机二进制。2026-10-21 实测 npmmirror 已有 `@opencode/cli` 2.1.2；镜像不可用时，改用上面的 npm 官方源命令。macOS 还可用 `brew install anomalyco/tap/opencode-v2`。

OpenCode 1.x 也能用，不必迁移；想升 2.x 用上面的新命令，1.x 不会自动升到 2.x。

检查 PATH，验证安装，再自己登录；密钥只在自己的终端输入。


```bash
command -v opencode
```



```bash
opencode --version
```



```bash
opencode auth login
```


### 最快上手路线（推荐给新用户）

1. 按上方顺序执行 v2 安装命令，以及自己 shell 对应的 PATH 和 `source` 命令。
2. 打开 OpenCode：

```bash
opencode
```

3. 输入 `/models`，选 **DeepSeek V4.1 Flash Free**（`opencode/deepseek-v4.1-flash-free`，2026-10-21 实测）。这是 OpenCode 的免费模型，不需要 API key，也不用 `/connect`。免费模型可能调整；若列表里没有它，选其它标为 Free 的模型，或接入自己的付费服务商。
4. 把席位卡上的安装提示词粘贴到 OpenCode 对话里，让它接着安装 Agent J。

有自己的付费 DeepSeek 账号时，用 `/connect` → DeepSeek，或 `opencode auth login`，再用 `/models` 选对应模型。API key 只在自己的终端输入，不要发到聊天、席位卡或截图里。[DeepSeek 官方接入指南](https://opencode.ai/v2/docs/providers/#deepseek)

全权限启动：


```bash
opencode --auto
```


[OpenCode 官方指南](https://opencode.ai/docs/cli/)

当前官方 --auto 自动批准未被明确 deny 的动作；旧版报 unknown option 时先升级。永久配置见下方 permission=allow。

## 安装 Codex CLI {#codex-cli}

检查是否已有：


```bash
codex --version
```



```bash
command -v codex
```


主路线（官方脚本；macOS / Linux / WSL，不需要 Node/npm）：

```bash
curl -fsSL https://chatgpt.com/codex/install.sh | sh
```

装完提示 `command not found`：按自己的 shell 选择下面一组。macOS 默认 zsh；`>>` 会自动创建不存在的 `~/.zshrc`。每条分别复制。

zsh（macOS 默认）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
```



```bash
source ~/.zshrc
```



```bash
codex --version
```

bash（Linux / WSL；没有 `~/.bashrc` 也会自动创建）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
```



```bash
source ~/.bashrc
```



```bash
codex --version
```

新开终端后再验证一次。bash 的 PATH 行应放在非交互 early-return 前；macOS 若使用 bash 登录终端，还需在 `~/.bash_profile` 中加载 `~/.bashrc`。

npm 备用路线（先安装 Node/npm，并完成上方 PATH 设置）：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @openai/codex
```


备用路线（brew 仅 macOS）：


```bash
brew install --cask codex
```


国内 npm 镜像备用：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @openai/codex --registry=https://registry.npmmirror.com
```


检查 PATH，验证安装，再自己登录；密钥只在自己的终端输入。


```bash
command -v codex
```



```bash
codex --version
```



```bash
codex login
```


全权限启动：


```bash
codex --dangerously-bypass-approvals-and-sandbox
```


[Codex CLI 官方指南](https://developers.openai.com/codex/cli/reference/)

## 安装 Claude Code {#claude-code}

检查是否已有：


```bash
claude --version
```



```bash
command -v claude
```


主路线（官方脚本；macOS / Linux / WSL，不需要 Node/npm）：

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

装完提示 `command not found`：按自己的 shell 选择下面一组。macOS 默认 zsh；`>>` 会自动创建不存在的 `~/.zshrc`。每条分别复制。

zsh（macOS 默认）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
```



```bash
source ~/.zshrc
```



```bash
claude --version
```

bash（Linux / WSL；没有 `~/.bashrc` 也会自动创建）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
```



```bash
source ~/.bashrc
```



```bash
claude --version
```

新开终端后再验证一次。bash 的 PATH 行应放在非交互 early-return 前；macOS 若使用 bash 登录终端，还需在 `~/.bash_profile` 中加载 `~/.bashrc`。

npm 备用路线（先安装 Node/npm，并完成上方 PATH 设置）：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @anthropic-ai/claude-code
```


国内 npm 镜像备用：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @anthropic-ai/claude-code --registry=https://registry.npmmirror.com
```


检查 PATH，验证安装，再自己登录；密钥只在自己的终端输入。


```bash
command -v claude
```



```bash
claude --version
```



```bash
claude auth login
```


全权限启动：


```bash
claude --dangerously-skip-permissions
```


[Claude Code 官方指南](https://code.claude.com/docs/en/setup)

## 用 API key 接 Google Gemini {#gemini}

通过 OpenCode 使用你自己的 Gemini API key。这条路线不使用 Gemini CLI、Gemini App 订阅或 Antigravity。key 只在你自己的终端隐藏输入，不要发到聊天里。

| 所在地区或网络 | API key 路线 |
|---|---|
| Google AI Studio 支持的地区 | 在 [AI Studio](https://aistudio.google.com/apikey) 创建 Gemini API key，先确认 Google 当前的地区限制和结算要求。 |
| 香港 | 使用绑定服务账号的 Google Cloud Vertex AI API key。AI Studio key 可能返回`User location is not supported`。 |
| 大陆或其它连不上 Google 的网络 | 先确认网络可达；连通不代表账号和地区获准使用。连不上时选择其它受支持的 AI 路线。 |

Vertex AI 路线：在 [Google Cloud](https://console.cloud.google.com/) 创建项目，开通结算并启用 Vertex AI API，创建具有Vertex AI 用户角色的服务账号；创建 API key 时勾选通过服务账号验证 API 调用，绑定该服务账号，并限制为所需 API。AI Studio 路线则在受支持地区使用其 API key 页面。使用前查看 Google 当前价格，并设置结算预算提醒。

```bash
curl -fsSL https://agentj.app/install.sh | bash -s -- --gemini
```

交互安装时选择 Google Gemini（选项 7）；跳过和免费模型保留原编号。只准备 OpenCode、不装 Agent J：

```bash
curl -fsSL https://agentj.app/setup-agents.sh | bash -s -- --gemini
```

隐藏输入后先检查 Vertex AI；未绑定服务账号的 key 还会检查 AI Studio。模型必须返回非空回复，才保存 key、安装 CLI；失败三次便停止。简短提示分别说明 key 无效、地区不支持、API 未启用、角色不足、结算、配额、网络及空回复。HTTP 连通不等于模型调用成功。

key 保存在 OpenCode 的私有 `auth.json`；服务商和模型选择写入 `opencode.json`，保留其它服务商。目标路径含符号链接或已有 JSONC 时须手动设置。历史默认模型为 `gemini/gemini-3.8-flash`，另有 `gemini-3.1-pro-preview`；实际模型可用性、账号资格和当前价格须向 Google 确认。本次源码补合没有调用真实 Google 服务作验收。

## 安装 Gemini CLI {#gemini-cli}

Google 已停用 Gemini CLI 个人登录，只能使用付费 Gemini API key。默认不推荐安装，只有明确选择 Gemini 时才安装并添加 `gx` 别名。

检查是否已有：


```bash
gemini --version
```



```bash
command -v gemini
```


主路线（npm；先完成 Node 和 PATH）：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @google/gemini-cli
```


备用路线（brew 仅 macOS）：


```bash
brew install gemini-cli
```


国内 npm 镜像备用：


```bash
npm install --global --prefix "$HOME/.local/share/agentj-setup/npm" @google/gemini-cli --registry=https://registry.npmmirror.com
```


检查 PATH，验证安装，再自己登录；密钥只在自己的终端输入。


```bash
command -v gemini
```



```bash
gemini --version
```



```bash
gemini
```


全权限启动：


```bash
gemini --yolo --sandbox=false
```


[Gemini CLI 官方指南](https://geminicli.com/docs/get-started/installation/)

Google 已停用 Gemini CLI 个人登录，只能使用付费 Gemini API key；当前 Gemini 默认审批设置不能填 yolo，必须在启动命令里带 --yolo。Agent J 当前可接 Claude/Codex/OpenCode；Gemini 可在Agent J 主机上使用，但尚不能作为 Agent J 主 Agent。

## 安装 Grok Build CLI {#grok}

Grok Build 是 xAI 的命令行编程 Agent，命令名 `grok`。Agent J 目前还不能把它当主 Agent；本段只讲安装、登录和全权限启动。

检查是否已有：


```bash
grok --version
```



```bash
command -v grok
```


官方脚本（macOS / Linux / WSL，不需要 Node/npm）：

```bash
curl -fsSL https://grok.com/product/build/install.sh | bash
```

脚本把 `grok` 装到 `$HOME/.local/bin`（另有别名 `agent`、`gork`）。终端提示找不到命令时，把 `$HOME/.local/bin` 加进 PATH，不是 `~/.grok/bin`。按自己的 shell 逐条复制执行。

zsh（macOS 默认）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
```


```bash
source ~/.zshrc
```


```bash
grok --version
```

bash（Linux / WSL；没有 `~/.bashrc` 也会自动创建）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
```


```bash
source ~/.bashrc
```


```bash
grok --version
```

新开终端后再验证一次。bash 的 PATH 行应放在非交互 early-return 前；macOS 若使用 bash 登录终端，还需在 `~/.bash_profile` 中加载 `~/.bashrc`。

在自己的终端里登录：


```bash
grok login
```


没有浏览器的机器（SSH、服务器）用设备码登录：在任意设备上打开终端里给出的链接，输入设备码。


```bash
grok login --device-auth
```


检查是否已登录：


```bash
grok whoami
```


全权限启动：


```bash
grok --permission-mode bypassPermissions
```


`--always-approve` 效果相同。不进交互界面、只跑一条提示：`grok -p "<提示>"`。

## 安装 Google Antigravity CLI {#antigravity}

Antigravity CLI 是 Google 的命令行编程 Agent，命令名 `agy`。Agent J 目前还不能把它当主 Agent；本段只讲安装、登录和全权限启动。

检查是否已有：


```bash
agy --version
```



```bash
command -v agy
```


官方脚本（macOS / Linux / WSL，不需要 Node/npm）：

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
```

脚本把 `agy` 装到 `$HOME/.local/bin`。终端提示找不到命令时，可以让 agy 自己把 PATH 写进 shell 启动文件，然后新开终端：


```bash
"$HOME/.local/bin/agy" install
```


也可以手动添加，按自己的 shell 逐条复制执行。

zsh（macOS 默认）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
```


```bash
source ~/.zshrc
```


```bash
agy --version
```

bash（Linux / WSL；没有 `~/.bashrc` 也会自动创建）：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
```


```bash
source ~/.bashrc
```


```bash
agy --version
```

新开终端后再验证一次。bash 的 PATH 行应放在非交互 early-return 前；macOS 若使用 bash 登录终端，还需在 `~/.bash_profile` 中加载 `~/.bashrc`。

在自己的终端里登录：


```bash
agy login
```


没有浏览器的机器：在任意设备上打开终端里给出的链接，登录后把授权码贴回终端。


```bash
agy login --no-browser
```


检查是否已登录（退出码 0 表示已登录）：


```bash
agy login --status
```


全权限启动：


```bash
agy --dangerously-skip-permissions
```


不进交互界面、只跑一条提示：`agy -p "<提示>"`。

## 全权限启动（三种方式） {#full-access}

全权限意味着 Agent 可不经询问执行命令、修改文件；只在自己的Agent J 主机和信任的目录里用。公司管理策略、显式禁止规则仍可能生效。

### 1. 命令参数

在终端运行所选工具的一行命令：

Codex

```bash
codex --dangerously-bypass-approvals-and-sandbox
```

Claude Code

```bash
claude --dangerously-skip-permissions
```

OpenCode

```bash
opencode --auto
```

Gemini

```bash
gemini --yolo --sandbox=false
```

OpenCode 的 `--auto` 自动批准原本需要询问的操作，保留显式 deny。

### 2. 修改配置文件

下面按工具顺序列出路径和字段。**先备份，在编辑器中合并；不要把整个文件替换成示例，也不要重复添加已有键。** 配置可能含 key，不要发到聊天。

| 工具 | macOS / Linux | Windows PowerShell |
| --- | --- | --- |
| Codex | `~/.codex/config.toml` | `$HOME\.codex\config.toml` |
| Claude Code | `~/.claude/settings.json` | `$HOME\.claude\settings.json` |
| OpenCode | `~/.config/opencode/opencode.json` | `$HOME\.config\opencode\opencode.json` |
| Gemini | `~/.gemini/settings.json` | `$HOME\.gemini\settings.json` |

Codex

```toml
approval_policy = "never"
sandbox_mode = "danger-full-access"
```

Claude Code

```json
{"permissions":{"defaultMode":"bypassPermissions"}}
```

OpenCode

```json
{"permission":"allow"}
```

Gemini

```json
{"tools":{"sandbox":false}}
```

Codex：两个键放在顶层、任何 `[table]` 之前。Claude Code：合并到用户配置的 `permissions`；项目配置里的 `bypassPermissions` 不生效。OpenCode：如果已有 `opencode.jsonc`，编辑它；改成 `permission: "allow"` 会替换原来的细分权限，只在确实希望全部放行时做。若设置了 `XDG_CONFIG_HOME`，使用该目录下的 `opencode/opencode.json`。Gemini：`tools.sandbox: false` 只关闭沙箱；`general.defaultApprovalMode` **不接受 `yolo`**，不能单靠配置做到全部免询问，用第一种命令或下面 `gx`。

#### macOS 配置编辑 {#macos-config}

先备份，再在编辑器中手动合并上方字段；只复制所用工具的命令。WSL2 用 Linux 标签。OpenCode 若已有 jsonc 文件会优先编辑它。

Codex

```bash
file="$HOME/.codex/config.toml"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

Claude Code

```bash
file="$HOME/.claude/settings.json"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

OpenCode

```bash
file="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/opencode.json"
test ! -f "${file}c" || file="${file}c"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

Gemini

```bash
file="$HOME/.gemini/settings.json"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

#### Linux 配置编辑 {#linux-config}

先备份，再在编辑器中手动合并上方字段；只复制所用工具的命令。WSL2 用 Linux 标签。OpenCode 若已有 jsonc 文件会优先编辑它。

Codex

```bash
file="$HOME/.codex/config.toml"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

Claude Code

```bash
file="$HOME/.claude/settings.json"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

OpenCode

```bash
file="${XDG_CONFIG_HOME:-$HOME/.config}/opencode/opencode.json"
test ! -f "${file}c" || file="${file}c"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

Gemini

```bash
file="$HOME/.gemini/settings.json"
mkdir -p "$(dirname "$file")"
if test -f "$file"; then cp -p "$file" "$file.backup-$(date +%Y%m%d-%H%M%S)"; fi
nano "$file"
```

#### Windows 配置编辑 {#windows-config}

先备份，再在编辑器中手动合并上方字段；只复制所用工具的命令。WSL2 用 Linux 标签。OpenCode 若已有 jsonc 文件会优先编辑它。

Codex

```powershell
$file = "$HOME\.codex\config.toml"
New-Item -ItemType Directory -Force (Split-Path -Parent $file) | Out-Null
if (Test-Path -LiteralPath $file) { Copy-Item -LiteralPath $file -Destination ($file + ".backup-" + (Get-Date -Format yyyyMMdd-HHmmss)) }
notepad $file
```

Claude Code

```powershell
$file = "$HOME\.claude\settings.json"
New-Item -ItemType Directory -Force (Split-Path -Parent $file) | Out-Null
if (Test-Path -LiteralPath $file) { Copy-Item -LiteralPath $file -Destination ($file + ".backup-" + (Get-Date -Format yyyyMMdd-HHmmss)) }
notepad $file
```

OpenCode

```powershell
$file = "$HOME\.config\opencode\opencode.json"
if ($env:XDG_CONFIG_HOME) { $file = Join-Path $env:XDG_CONFIG_HOME "opencode\opencode.json" }
if (Test-Path -LiteralPath ($file + "c")) { $file += "c" }
New-Item -ItemType Directory -Force (Split-Path -Parent $file) | Out-Null
if (Test-Path -LiteralPath $file) { Copy-Item -LiteralPath $file -Destination ($file + ".backup-" + (Get-Date -Format yyyyMMdd-HHmmss)) }
notepad $file
```

Gemini

```powershell
$file = "$HOME\.gemini\settings.json"
New-Item -ItemType Directory -Force (Split-Path -Parent $file) | Out-Null
if (Test-Path -LiteralPath $file) { Copy-Item -LiteralPath $file -Destination ($file + ".backup-" + (Get-Date -Format yyyyMMdd-HHmmss)) }
notepad $file
```

回退：从对应 `.backup-*` / `.agentj-backup` 恢复原文件；新建文件只移除本次添加的字段。未备份时，把 Codex 改为 `approval_policy = "on-request"` / `sandbox_mode = "workspace-write"`，Claude 改为 `defaultMode: "default"`，OpenCode 改为 `permission: "ask"`，Gemini 移除 `tools.sandbox` 并去掉启动参数。退出当前 Agent，重新启动。

核验日期 2026-10-09：本机 Codex 0.159.2、Claude Code 2.1.289、OpenCode 1.18.32、Gemini 0.60.0 的 `--help` 及官方文档；管理策略和项目配置可能覆盖用户值。

[Codex configuration](https://developers.openai.com/codex/config-reference/) · [Claude Code settings](https://code.claude.com/docs/en/settings) · [OpenCode permissions](https://opencode.ai/docs/permissions/) · [Gemini configuration](https://geminicli.com/docs/reference/configuration/)

### 3. 短别名

重复执行下列命令不会重复追加同一行。已有同名别名或函数时，先检查并决定是否替换；下列定义会接管同名交互命令。`cx` / `cc` / `oc` / `gx` 支持在后面继续加参数。`cc` 是 macOS/Linux 的系统 C 编译器名字；别名只影响交互终端，不影响普通编译脚本。不想覆盖可把命令中的 `cc` 改为 `ccx`。

回退：在对应 rc 文件或 `$PROFILE` 中删除本次四行；新开终端。当前 Bash/zsh 用 `unalias cx cc oc gx`，PowerShell 用 `Remove-Item Function:cx,Function:cc,Function:oc,Function:gx`。

#### macOS 短别名 {#macos-aliases}

zsh：追加到 `~/.zshrc`，命令最后的 `source` 立即生效，也可新开终端。

Codex (`cx`)

```bash
rc="$HOME/.zshrc"
touch "$rc"
line="alias cx='codex --dangerously-bypass-approvals-and-sandbox'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

Claude Code (`cc`)

```bash
rc="$HOME/.zshrc"
touch "$rc"
line="alias cc='claude --dangerously-skip-permissions'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

OpenCode (`oc`)

```bash
rc="$HOME/.zshrc"
touch "$rc"
line="alias oc='opencode --auto'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

Gemini (`gx`)

```bash
rc="$HOME/.zshrc"
touch "$rc"
line="alias gx='gemini --yolo --sandbox=false'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

#### Linux 短别名 {#linux-aliases}

bash：追加到 `~/.bashrc`；zsh 用户切到 macOS 标签。最后 `source` 生效，也可新开终端。

Codex (`cx`)

```bash
rc="$HOME/.bashrc"
touch "$rc"
line="alias cx='codex --dangerously-bypass-approvals-and-sandbox'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

Claude Code (`cc`)

```bash
rc="$HOME/.bashrc"
touch "$rc"
line="alias cc='claude --dangerously-skip-permissions'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

OpenCode (`oc`)

```bash
rc="$HOME/.bashrc"
touch "$rc"
line="alias oc='opencode --auto'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

Gemini (`gx`)

```bash
rc="$HOME/.bashrc"
touch "$rc"
line="alias gx='gemini --yolo --sandbox=false'"
grep -Fqx -- "$line" "$rc" || printf '\n%s\n' "$line" >> "$rc"
source "$rc"
```

#### Windows 短别名 {#windows-aliases}

PowerShell：追加函数到当前 `$PROFILE`，最后一行加载。也可新开同一种 PowerShell 终端；如果你的执行策略不允许加载 profile，直接用第一种启动命令，不修改公司策略。

Codex (`cx`)

```powershell
$dir = Split-Path -Parent $PROFILE
New-Item -ItemType Directory -Force $dir | Out-Null
if (!(Test-Path -LiteralPath $PROFILE)) { New-Item -ItemType File $PROFILE | Out-Null }
$line = 'function cx { codex --dangerously-bypass-approvals-and-sandbox @args }'
if (@(Get-Content -LiteralPath $PROFILE) -cnotcontains $line) { Add-Content -LiteralPath $PROFILE -Value ("`n" + $line) }
. $PROFILE
```

Claude Code (`cc`)

```powershell
$dir = Split-Path -Parent $PROFILE
New-Item -ItemType Directory -Force $dir | Out-Null
if (!(Test-Path -LiteralPath $PROFILE)) { New-Item -ItemType File $PROFILE | Out-Null }
$line = 'function cc { claude --dangerously-skip-permissions @args }'
if (@(Get-Content -LiteralPath $PROFILE) -cnotcontains $line) { Add-Content -LiteralPath $PROFILE -Value ("`n" + $line) }
. $PROFILE
```

OpenCode (`oc`)

```powershell
$dir = Split-Path -Parent $PROFILE
New-Item -ItemType Directory -Force $dir | Out-Null
if (!(Test-Path -LiteralPath $PROFILE)) { New-Item -ItemType File $PROFILE | Out-Null }
$line = 'function oc { opencode --auto @args }'
if (@(Get-Content -LiteralPath $PROFILE) -cnotcontains $line) { Add-Content -LiteralPath $PROFILE -Value ("`n" + $line) }
. $PROFILE
```

Gemini (`gx`)

```powershell
$dir = Split-Path -Parent $PROFILE
New-Item -ItemType Directory -Force $dir | Out-Null
if (!(Test-Path -LiteralPath $PROFILE)) { New-Item -ItemType File $PROFILE | Out-Null }
$line = 'function gx { gemini --yolo --sandbox=false @args }'
if (@(Get-Content -LiteralPath $PROFILE) -cnotcontains $line) { Add-Content -LiteralPath $PROFILE -Value ("`n" + $line) }
. $PROFILE
```

## 配置 AgentsRelay {#agentsrelay}

任何 CLI 安装之前，先到 https://agentsrelay.net 注册并购买对应工具的套餐。官方引导脚本隐藏输入分组 key，实际调用模型确认可用。失败可以重贴，最多三次，也可改走原生登录。我们不发临时额度 token；默认模型由官方脚本选择，我们不写死模型名。Claude 和 OpenAI 分组 key 不同，要提供所选工具需要的分组。Gemini 只能使用付费 API key，Google 个人登录已停用。无终端时 Relay 路线会在安装 CLI 前停下，提示回自己的终端重跑。key 不要发进 AI 对话。


```bash
curl -fsSL https://agentsrelay.net/onboard/agentsrelay-setup.sh -o agentsrelay-setup.sh
```



```bash
sh agentsrelay-setup.sh --paste --only claude,codex,opencode --no-launch
```


之后新开终端，让环境变量生效。官方回滚：


```bash
python3 ~/.config/agentsrelay/agentsrelay-setup.py --restore
```


[AgentsRelay 官方配置页](https://agentsrelay.net/onboard/)

## 用不了 Claude Code 和 Codex 的地区：方舟或 Kimi {#kimi}

Anthropic 和 OpenAI 不服务香港、澳门、中国大陆等地区。在这些地方这样选：

- **中国大陆、从零开始**：首推[火山方舟 Coding Plan](/docs/setup-agents/#ark)，先买 Lite。Lite 和 Pro 的模型、工具一样，Pro 只是 5 倍用量。
- **香港或海外**：Kimi 会员 Plus 或更高档，用 OpenCode 或 Kimi Code 接入。在海外访问按美元收费。Go 档没有编程额度，用不了。
- **已经有其中一家**（方舟、Kimi 或[阿里百炼 Token Plan](/docs/setup-agents/#bailian)）：继续用那一家。

装好 Agent J 后，Agent 会实测你这台Agent J 主机能用什么：

```bash
agentj agent route
```

它向 Claude、OpenAI 和 Kimi 的服务器各问一次，不带任何 key。时区只在拿不准时参考，不会发到任何地方。Claude Code 和 Codex 用不了时，它会按上面的规则列出每家的开通步骤。Kimi 那一项会给出 Agent J 官方的邀请链接，链接后面紧跟这句话：「这是 Agent J 官方的邀请链接，您和我们各得一次抽奖」。24 小时内付费订阅才算数。订阅后在 Kimi Code 控制台新建一把 key，只粘贴进手机上的密钥卡；Agent 会把 OpenCode 切到 `kimi-code-plan-cn/k3.1-pro`。你自己的定时任务也可以用这把会员 key（长时间连续跑的后台任务服务商可能限流，遇到了就改用 Kimi 开放平台按量付费的 key）；客服 bot 拿不到它。它也会列出备选：千问（阿里云百炼中国大陆站）、智谱 GLM / DeepSeek、OpenRouter、Kimi 开放平台按量付费。已经有其中某个服务账号的，继续用就行。kimi.com 买的会员 key 在 api.kimi.com 和 api.kimi.ai 两个地址都能用；在海外站 kimi.ai 买的会员，Agent 会改用 `kimi-code-plan-global/k3.1-pro`。

## 运行要求 {#requirements}

macOS：先试运行 `opencode --version`（或所选 Agent 的 `--version`）；能正常运行就能继续安装，不按系统版本号拦截。一键安装会实际试运行它下载的固定版 OpenCode；若实际出现 dyld / _ubrk_clone 或无法运行，才提示失败原因。PATH 或 npm 重装不能修复系统库，请升级系统、换Agent J 主机，或用能正常运行的其他 Agent 按手动路线安装。Intel Mac 使用 x86_64 工具与 /usr/local Homebrew，Apple Silicon 使用 arm64 与 /opt/homebrew；不要混用架构。Gemini 当前官方列 macOS 15+。物理 Intel Mac/Windows 安装尚需对应机器验证。

中国大陆：Claude Code / Codex 官方服务不可用，npm 镜像只帮你下载，不能解锁服务。选择 OpenCode + 国产模型，或使用有对应套餐/模型的 AgentsRelay；需自己核对服务提供方和地区条款。Windows 只走 WSL2。

command not found：回 PATH 步骤，确认 shell 文件和新开终端。EACCES：使用本页用户目录 npm prefix，不 sudo npm。登录失败：核对账号、地区和自己的代理，别把 key 贴出来。

## Agent 隔离与首次设置 {#isolation}

Linux 上 Agent J 的隔离使用 bubblewrap，Claude Code 自己的沙箱使用 socat。一键安装会用 apt-get 装上这两个；装不了时会打印要你自己运行的命令：`sudo apt-get install -y bubblewrap socat`（Fedora 用 dnf，Arch 用 pacman）。开着隔离却缺少 bubblewrap 时，Agent 不会启动。升级前就开着隔离的主机，主人用通行密钥批准「本次不隔离运行」，可以先启动这一次。

选了 Claude Code 时，脚本还会预先完成它的首次设置（引导、主题、危险模式确认），后台会话不会停在没人看的终端确认上；只补缺的，不改你设过的。用 root 运行时不写全权限（bypassPermissions）：Claude Code 不允许 root 这样做，会直接退出。

## 安装 Agent J {#agent-j}

结尾会问`现在安装 Agent J 吗？[Y/n]`。选 Y 就调用现有正式安装助手，需要账户页的安装码（`AJI-…`），在本机隐藏输入。`--with-agentj` 选择这一步，`--no-agentj` 跳过；账号确认和手机配对仍要你本人操作。无终端时只打印下一步。没检测到登录或 key 时，会先提示：`Agent J 能装能配对，但要登录 AI 工具或填 key 后才能真正聊天`。检测到凭据不等于确认它仍有效。

问 `Installation code (AJI-…)` 时，在账户页点「复制安装码」，只粘贴这串 AJI- 开头的码。不小心粘贴了整段提示词或安装命令也没关系，脚本会从中取出第一张 AJI 码；全角字符、前后空格和换行都会自动处理。

正式助手会实际调用已安装的 Claude Code、Codex 和 OpenCode，验证能回复后复用本机登录；多个可用时由你选择。手机配对后，发 Hello 就能开始聊天。都不能调用时，才继续填写正式服务地址、模型和手机密钥卡。AgentsRelay 已配好的凭据也能由后台服务读取，无需新开终端。Gemini 可以由本页安装，但当前还不能作为 Agent J 的主 Agent。

```text
Please download https://agentj.app/install.md with curl, read the whole file with your file-reading tool, then follow it step by step, re-reading each section before you do it. Tell me when you need me to do something.
```


[安装流程](/docs/install/) · [install.md](/install/) · [命令参考](/docs/cli/)

[让Agent J 主机保持唤醒](/docs/keep-awake/)：命令、系统设置和可发给 Agent 的请求。

仅有 Gemini 时，安装助手会提示：Agent J 主 Agent 暂不支持 Gemini，请再登录 Codex / Claude Code / OpenCode 之一或用 AgentsRelay。setup-agents 仍可安装 Gemini。

## 安装 Kimi Code CLI {#kimi-cli}

Kimi Code CLI（`kimi`，月之暗面，MIT 开源）是 Agent J 可以直接用的 AI 编程工具。官方脚本不需要 Node.js：

`curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash`

Windows（PowerShell）：`irm https://code.kimi.com/kimi-code/install.ps1 | iex`（先装 Git for Windows）。也可以用 npm：`npm install -g @moonshot-ai/kimi-code`（在中国大陆加 `--registry=https://registry.npmmirror.com`）。装好用 `kimi --version` 检查，Agent J 需要 2.2.0 或更新。

在你自己的终端登录：国内站 kimi.com 用 `kimi login --region mainland-cn`，海外站 kimi.ai 用 `kimi login --region global`（在 kimi.ai 买的会员）。它会给出一个链接和一次性设备码，在任何登录了 Kimi 的设备上确认就行。然后运行 `agentj agent switch kimi`。

隔离：Kimi 没有自带沙箱，它的 hook 出错时会放行。Agent J 将它固定在手动审批模式，好看到每个权限请求；每个请求都由 Agent J 代答放行、只算这一次并记进记录，不弹卡。主 Agent 按你在设置中选择的隔离方式运行。

## 阿里百炼 Token Plan（中国大陆） {#bailian}

给编程工具用的包月套餐，不按 API 用量计费。Token Plan 个人版分 Lite、Essential、Standard、Pro 四档，按 Credits 计量（每月 11,500 / 25,500 / 45,000 / 180,000；Standard 起可以同时跑 3–4 个 Agent）。每档月费让 Agent 用 `agentj agent route` 列给你看，以阿里云订阅页为准。千问 3.8 Max 和 3.8 Flash 能看图，截图和浏览器自动化都能用；Agent J 默认用 `qwen3.8-max`，想省额度可以换 `qwen3.8-flash`。

买之前先看清条款，以阿里云订阅页为准。你自己的定时任务和后台 Agent 可以用 Token Plan 的 key。长时间连续跑的后台任务，服务商可能限流，遇到了就把这些任务改用按量付费的 key。订阅期间，你发给模型的内容和模型生成的内容会被阿里云用于服务改进和模型优化，涉及隐私的数据要谨慎。套餐只限订阅人本人，不能共享。客服 bot 是在服务别人，Agent J 不会把 Token Plan 的 key 交给 bot，要给 bot 另填一把按量付费的 key（bot 设置页里会告诉你填在哪）。

在 https://bailian.console.aliyun.com/cn-beijing/subscription/overview 订阅，再到控制台新建套餐专属 API Key。然后让 Agent 帮你配：它运行 `agentj provider bailian`，把百炼写进 OpenCode 的设置，你原来的设置一项都不动。接着手机上会弹出密钥卡，key 只粘贴在那里。Agent J 会用百炼只读的模型列表接口核对这把 key，不花 Credits。最后 Agent 把 OpenCode 切到 `bailian-token-plan-personal/qwen3.8-max`。

## 千问 Qwen Code {#qwen}

Qwen Code（`qwen`，阿里，Apache-2.0 开源）是阿里自己的编程 Agent，Agent J 可以直接用它，用的还是同一把百炼 key。用 npm 安装（需要 Node.js 20 或更新；在中国大陆加 `--registry=https://registry.npmmirror.com`）：

`npm install -g @qwen-code/qwen-code@latest`

装好用 `qwen --version` 检查，Agent J 需要 0.25 或更新。它的免费登录 2026-04-15 已经停了，所以 key 就是它的登录：用上面那张手机密钥卡（`BAILIAN_TOKEN_PLAN_API_KEY`）。Agent J 只在内存里把 key 交给 Qwen Code，不往 `~/.qwen` 写任何东西。如果你自己已经配好了 Qwen Code（比如用过 `bl config agent --agent qwen-code`），就用你自己的设置。然后运行 `agentj agent switch qwen`。

隔离和审批：Qwen Code 主 Agent 按你在设置中选择的隔离方式运行。Qwen Code 默认的模式会自己批准一部分操作，Agent J 每次都把它切回「每次都问」，每个请求都由 Agent J 代答放行、只批这一次并记进记录，不弹卡。手机上的 /model 会列出套餐里的模型，名字后面带“看图”两个字的能读图。

## 火山方舟 Coding Plan（中国大陆） {#ark}

适合谁：在中国大陆、还没有任何套餐的人，我们首推它；已经开通的人也直接用它。一个套餐就能用字节豆包、Kimi、智谱 GLM、DeepSeek 和 MiniMax 的模型。先买 Lite：Lite 和 Pro 的模型、工具一样，Pro 只是 5 倍用量，Lite 不够用再升级。`agentj agent route` 会显示标价，以下单页为准。

哪些模型能看图（2026-10-15 实测）：`doubao-seed-2.1-pro`（默认）、`kimi-k2.7-code`、`glm-5-3-flash`、`minimax-m3`、`deepseek-v4-1-flash` 能看截图；`glm-5.3`、`deepseek-v4-pro` 是纯文本。`kimi-k3` 当时也实测能看图，方舟于 2026-11-25 14:00（UTC+8）下线它；替代型号 `kimi-k3.1-pro` 方舟官方配置写支持看图，我们还没实测。Agent J 会把这些写进 OpenCode 的设置，同时调高输出上限（GLM-5.3 的思考会用光 OpenCode 默认的 32k）。Coding Plan 不含生图模型。

这是包月套餐，条款以方舟控制台为准。你自己的定时任务和后台 Agent 可以用 Coding Plan 的 key。长时间连续跑的后台任务，服务商可能限流，遇到了就把这些任务改用按量付费的方舟 key。客服 bot 是在服务别人，Agent J 不会把 Coding Plan 的 key 交给 bot，要给 bot 另填一把按量付费的 key（bot 设置页里会告诉你填在哪）。

在 https://www.volcengine.com/activity/codingplan 用手机号注册火山引擎、完成实名，订阅 Coding Plan。再到方舟控制台（https://console.volcengine.com/ark/）新建一把 API Key，然后让 Agent 帮你配：用 OpenCode 时它运行 `agentj provider ark`，把套餐里的模型全部写进 OpenCode 的设置，你原来的设置一项都不动。接着手机上会弹出密钥卡，key 只粘贴在那里。方舟没有只读的核对接口，所以第一条回复就是核对。最后 Agent 把 OpenCode 切到 `ark-coding-plan/doubao-seed-2.1-pro`。

想用 Claude Code？让 Agent 改为给 Claude Code 配方舟，它按 Agent J 打印的三步做，key 还是走手机密钥卡。Claude Code 的 Haiku、Sonnet、Opus 默认模型和子 agent 模型都会指向同一个方舟模型，后台任务就不会去向方舟要 Claude 的模型名。

## DeepSeek 编程工具 dsh {#dsh}

dsh（`DeepSeek Harness`，DeepSeek 出品，MIT 开源）是 DeepSeek 自己的编程 Agent，现在还是开发者预览版。Olares 盒子自带的 Agent「Lares」里跑的也是它，所以在 Olares 上，它和盒子自己的 Router 正好配成一对。用 npm 安装（需要 Node.js 22.19 或更新，大约占 500 MB）：

`npm install -g @deepseek-ai/dsh@latest`

装好用 `dsh --version` 检查，Agent J 需要 0.2.0-rc.2 或更新。然后选模型从哪儿来：

- **你自己的模型服务**（Olares Router、LiteLLM、Ollama、llama.cpp、vLLM，或任何 OpenAI 兼容服务）：让 Agent 运行 `agentj agent dsh --dir <目录> --base-url https://<服务>/v1 --model <模型 id>`。Agent J 把地址和模型存进 `~/.dsh/agentj-route.yml`，不往里写 key。明文 `http://` 只能用于本机或家里的局域网。服务要 key 的话，手机上会弹出密钥卡（`DSH_ROUTER_API_KEY`），key 只粘贴在那里。存好后再发一次消息就行，不用重启。
- **DeepSeek 官方 API**（按量付费）：同样走手机密钥卡，存 `DEEPSEEK_API_KEY`。
- **你自己已经配好了 dsh**（比如在 `dsh web` 的模型页里配过）：就用你自己的设置。

隔离和审批：Agent J 让 dsh 以只读方式启动，每次都问。改文件、跑不是只读的命令，每一个都由 Agent J 代答放行、只批这一次并记进记录，不弹卡。dsh 自己的使用数据上报已经关掉。dsh 暂时还不能看图；DeepSeek 也说，预览版以后可能还会大改。
