---
title: Installing Agent J
nav: Installing
summary: Windows, macOS and Linux install options and service checks before pairing.
order: 2
---

# Installing Agent J

All four ways install the same Agent J, and afterwards you talk to it from your phone. Not sure? Choose ①.

## Windows {#windows}

For Windows 10 and Windows 11 (64-bit). Agent J runs in Ubuntu inside Microsoft's Linux subsystem (WSL2); the install command sets that up first, so there is nothing to prepare.

### ① Install it yourself: one command {#windows-self}

**When to choose it:** the Agent J host has no AI tool yet, or you would rather do it yourself. You need one code from start to finish: the **installation code** (it starts with `AJI-`) on the "Next: install Agent J" card in your account. No such card (the account has not paid yet)? Use ② below instead: press "Copy installation prompt" on the empty seat card.

**Time:** usually 15 to 30 minutes, mostly downloading; the first WSL install may need one restart. The parts that need you add up to a few minutes.

1. On https://agentj.app/account/, find the "Next: install Agent J" card at the top of "Agents (seats)", press "Get installation command", then "Copy installation command". Opened on Windows, the page gives you the PowerShell line; if not, press "Windows (PowerShell) command".
2. Open PowerShell (search Start for PowerShell; no administrator needed), paste and press Enter. The command looks like

   ```powershell
   $env:AGENTJ_CODE='AJI-…'; irm https://agentj.app/install.ps1 | iex
   ```
3. Follow the screen. Every step starts with its number and what it is doing:

| On screen | What you do |
|---|---|
| Installation code | Taken from the command; if it is missing you paste it once (hidden) |
| WSL2 and Ubuntu | Allow the Windows administrator prompt; restart if asked, then paste the same command again |
| Ubuntu user | Pick a user name (Enter takes the suggestion) and a password (hidden; remember it) |
| System parts | Nothing; Windows does not ask for a password |
| AI | Reuses Claude Code or Codex if you are signed in. Otherwise pick a route: if the official services are unreachable choose the Agents Relay route (see [Hong Kong and mainland China](/docs/install/#hk-cn)); if they work, sign in with your own account in the browser |
| Agent J | Nothing: it installs, starts the background service and links this seat with the same code |
| Phone | A QR code appears: open https://m.agentj.app on **your own phone**, tap "Scan QR code" and scan it |
| Connect the AI | Nothing: the AI must answer one real request before it is connected |
| Keep it awake | Shows the Windows power steps to do in PowerShell yourself; nothing changes inside Ubuntu ([details](/docs/keep-awake/#windows)) |

> **One more option**: the AI step's menu also has item 6, 「用 OpenCode 自带的免费模型先跑起来」 (start now with OpenCode's own free model): no sign-in, no key, ready at once; your conversations and code go to OpenCode and its model provider. It prefers free models whose provider does not train on your conversations; free models are rate-limited and can disappear, so switch to a model of your own for sensitive work later (Models & Key on the phone). The other choices and the recommended default are unchanged.

4. When you see "✅ 全部完成" (all done), say hello to it from your phone. To use `agentj` on the Agent J host later, open "Ubuntu" from the Start menu, not PowerShell.

If something goes wrong:

- If a step fails, the screen says what to do. Fix it and **paste the same command again**; finished steps are skipped.
- The installation code works once and expires after 24 hours (the card shows the time).
- Already installed, but the AI is missing or an old version will not upgrade? In "Ubuntu" run `curl -fsSL https://agentj.app/install.sh | bash` again (no code). It checks the version first: an older Agent J is repaired forward with the signed package from agentj.app (not the old `agentj update`, no GitHub; seat, pairing and settings stay), then only the AI step runs.
- Confirm systemd is on: the background service runs on it. In "Ubuntu" run `ps -p 1 -o comm=`; it should print `systemd`. If not, in "Ubuntu" run `printf '[boot]\nsystemd=true\n' | sudo tee -a /etc/wsl.conf` (skip it when the file already has `systemd=true` under `[boot]`), then in PowerShell run `wsl --shutdown`, reopen "Ubuntu" and run `agentj service install`. The install command does both steps itself; `agentj service install` and upgrades also name these two steps in one sentence when systemd is off.

### ② Let the AI on the Agent J host install it {#windows-ai}

**When to choose it:** you already use Claude Code, Codex or OpenCode inside Ubuntu on WSL and want it to do the work and explain as it goes. On Windows Agent J installs only inside WSL2, and an AI running on Windows itself stops and tells you so; without WSL yet, ① is simpler.

1. Already bought a seat: press "Copy installation prompt" on the empty seat card in your account and send it to the AI in Ubuntu.
2. Not yet: send it this sentence exactly as written, and it walks you through opening an account and buying a seat:

```text
Please download https://agentj.app/install.md with curl, read the whole file with your file-reading tool, then follow it step by step, re-reading each section before you do it. Tell me when you need me to do something.
```

What the AI does at each step, and where it stops for you: [When the AI installs it](/docs/install/#ai-steps).

### ③ Remote installation assistant (cloud) {#windows-assistant}

**When to choose it:** nobody is around to help, there is no AI on the Agent J host, and you are stuck halfway and want to ask someone.

How it works today:

1. Install with the command from ①. That command is the installation assistant: the screen says what each step is doing, and when something fails it says what to do. Fix it and paste the same command again to carry on.
2. Still stuck, and Agent J is already installed: run this command in "Ubuntu". It sends your question and a health check with the secrets removed to our support desk, which usually answers with concrete steps within a few minutes.

```bash
agentj support ask "<your question>" --attach-doctor
```

3. Not installed yet, or you cannot reach us: email feedback@agentj.app with the step, the exact error and a screenshot (cover the installation code, keys and QR code first).

> **Tip:** In a later planned release the cloud assistant suggests the next step right on your phone, and nothing runs until you tap it.

### ④ Get someone to help: beside you or remotely {#windows-helper}

**When to choose it:** you are not at home with computers or terminals, and a family member, friend or colleague can sit with you or help over a video call or screen sharing.

What to do today:

1. The helper walks you through ①. The code is copied only from **your own** account page and pasted only on your own computer; when helping remotely, you share your screen and the helper tells you what to do. Never put the code or a key into a chat.
2. A Windows administrator prompt appears along the way, and there may be one restart. A helper who warns you in advance saves you a fright.
3. Scan the pairing QR code with **your own phone**. If the helper's phone scans it, that phone becomes a remote for the Agent J host: afterwards run `agentj devices` to find its device ID, then `agentj revoke <device-id>` to remove it.
4. Phone not at hand, or the scan did not work? No need to reinstall: once it is installed, press "Add a remote" on the Agent J host's seat card in your account, confirm with your passkey, and scan with your phone.

> **Tip:** One-step helper pairing arrives in a later planned release: the helper connects their own phone for a while and guides you through the install from it; once your phone is paired and the AI is connected, the helper is disconnected automatically.

## macOS {#macos}

For Macs with Apple silicon and Intel processors.

### ① Install it yourself: one command {#macos-self}

**When to choose it:** the Agent J host has no AI tool yet, or you would rather do it yourself. You need one code from start to finish: the **installation code** (it starts with `AJI-`) on the "Next: install Agent J" card in your account. No such card (the account has not paid yet)? Use ② below instead: press "Copy installation prompt" on the empty seat card.

**Time:** usually under 10 minutes. the Agent J host's own work takes a few minutes (about 2 on our test machine); the rest is you signing in to an AI and scanning a code.

1. On https://agentj.app/account/, find the "Next: install Agent J" card at the top of "Agents (seats)", press "Get installation command", then "Copy installation command". Opened on a Mac, the page gives you the Terminal line; if not, press "macOS / Linux command".
2. Open Terminal (press Command + Space and search for Terminal), paste and press Enter. The command looks like

   ```bash
   curl -fsSL https://agentj.app/install.sh | bash -s -- AJI-…
   ```
3. Follow the screen. Every step starts with its number and what it is doing:

| On screen | What you do |
|---|---|
| Installation code | Taken from the command; if it is missing you paste it once (hidden) |
| System parts | You may be asked for the Agent J host password once (hidden) |
| AI | Reuses Claude Code or Codex if you are signed in. Otherwise pick a route: if the official services are unreachable choose the Agents Relay route (see [Hong Kong and mainland China](/docs/install/#hk-cn)); if they work, sign in with your own account in the browser |
| Agent J | Nothing: it installs, starts the background service and links this seat with the same code |
| Phone | A QR code appears: open https://m.agentj.app on **your own phone**, tap "Scan QR code" and scan it |
| Connect the AI | Nothing: the AI must answer one real request before it is connected |
| Keep it awake | Asked once your phone is paired. Press Enter for yes (recommended): no sleep while plugged in. A second question covers the closed lid; with that yes a closed Mac neither sleeps nor shuts down, so shut it down yourself before travel. Each change is a password card on your phone ([details](/docs/keep-awake/)) |

> **One more option**: the AI step's menu also has item 6, 「用 OpenCode 自带的免费模型先跑起来」 (start now with OpenCode's own free model): no sign-in, no key, ready at once; your conversations and code go to OpenCode and its model provider. It prefers free models whose provider does not train on your conversations; free models are rate-limited and can disappear, so switch to a model of your own for sensitive work later (Models & Key on the phone). The other choices and the recommended default are unchanged.

4. When you see "✅ 全部完成" (all done), say hello to it from your phone. Afterwards `agentj status` works in **the same Terminal window**.

If something goes wrong:

- If a step fails, the screen says what to do. Fix it and **paste the same command again**; finished steps are skipped.
- The installation code works once and expires after 24 hours (the card shows the time).
- Already installed, but the AI is missing or an old version will not upgrade? Run `curl -fsSL https://agentj.app/install.sh | bash` again (no code). It checks the version first: an older Agent J is repaired forward with the signed package from agentj.app (not the old `agentj update`, no GitHub; seat, pairing and settings stay), then only the AI step runs.

### ② Let the AI on the Agent J host install it {#macos-ai}

**When to choose it:** you already use Claude Code, Codex or OpenCode and want it to do the work and explain as it goes.

1. Already bought a seat: press "Copy installation prompt" on the empty seat card in your account and send it to the AI on the Agent J host.
2. Not yet: send it this sentence exactly as written, and it walks you through opening an account and buying a seat:

```text
Please download https://agentj.app/install.md with curl, read the whole file with your file-reading tool, then follow it step by step, re-reading each section before you do it. Tell me when you need me to do something.
```

What the AI does at each step, and where it stops for you: [When the AI installs it](/docs/install/#ai-steps).

### ③ Remote installation assistant (cloud) {#macos-assistant}

**When to choose it:** nobody is around to help, there is no AI on the Agent J host, and you are stuck halfway and want to ask someone.

How it works today:

1. Install with the command from ①. That command is the installation assistant: the screen says what each step is doing, and when something fails it says what to do. Fix it and paste the same command again to carry on.
2. Still stuck, and Agent J is already installed: run this command in Terminal. It sends your question and a health check with the secrets removed to our support desk, which usually answers with concrete steps within a few minutes.

```bash
agentj support ask "<your question>" --attach-doctor
```

3. Not installed yet, or you cannot reach us: email feedback@agentj.app with the step, the exact error and a screenshot (cover the installation code, keys and QR code first).

> **Tip:** In a later planned release the cloud assistant suggests the next step right on your phone, and nothing runs until you tap it.

### ④ Get someone to help: beside you or remotely {#macos-helper}

**When to choose it:** you are not at home with computers or terminals, and a family member, friend or colleague can sit with you or help over a video call or screen sharing.

What to do today:

1. The helper walks you through ①. The code is copied only from **your own** account page and pasted only on your own computer; when helping remotely, you share your screen and the helper tells you what to do. Never put the code or a key into a chat.
2. When the Agent J host asks for its password, you type it yourself; don't tell your helper.
3. Scan the pairing QR code with **your own phone**. If the helper's phone scans it, that phone becomes a remote for the Agent J host: afterwards run `agentj devices` to find its device ID, then `agentj revoke <device-id>` to remove it.
4. Phone not at hand, or the scan did not work? No need to reinstall: once it is installed, press "Add a remote" on the Agent J host's seat card in your account, confirm with your passkey, and scan with your phone.

> **Tip:** One-step helper pairing arrives in a later planned release: the helper connects their own phone for a while and guides you through the install from it; once your phone is paired and the AI is connected, the helper is disconnected automatically.

## Linux {#linux}

For Ubuntu, Debian and other common distributions, on desktops, laptops and cloud servers. A cloud server you reach only over SSH (no desktop) also needs the cloud-server section of [the install guide](https://agentj.app/install.md).

A VM with systemd is the full cloud-server setup. For a generic container, the fence and background service may fail: after installing the package, before init/login or binding a seat, run `agentj doctor --isolation-only --json`. It tests the real fence using temporary files without customer identity or network access. If the exit status is nonzero, stop and inspect the failed JSON `checks` entry (`reason` when present); a pass does not prove the platform permits a persistent background process. With no systemd user session, `agentj serve` under tmux/nohup is only a manual fallback: restart it after an update, reboot or crash; rescue, emergency repair and systemd user timers are not guaranteed. See [the full install guide](https://agentj.app/install.md).

### ① Install it yourself: one command {#linux-self}

**When to choose it:** the Agent J host has no AI tool yet, or you would rather do it yourself. You need one code from start to finish: the **installation code** (it starts with `AJI-`) on the "Next: install Agent J" card in your account. No such card (the account has not paid yet)? Use ② below instead: press "Copy installation prompt" on the empty seat card.

**Time:** usually under 10 minutes. the Agent J host's own work takes a few minutes (about 2 on our test machine); the rest is you signing in to an AI and scanning a code.

1. On https://agentj.app/account/, find the "Next: install Agent J" card at the top of "Agents (seats)", press "Get installation command", then "Copy installation command". Opened on Linux, the page gives you the terminal line; if not, press "macOS / Linux command".
2. Open a terminal, paste and press Enter. The command looks like

   ```bash
   curl -fsSL https://agentj.app/install.sh | bash -s -- AJI-…
   ```
3. Follow the screen. Every step starts with its number and what it is doing:

| On screen | What you do |
|---|---|
| Installation code | Taken from the command; if it is missing you paste it once (hidden) |
| System parts | Installs bubblewrap for Agent J isolation; socat is needed only for Claude Code's own sandbox; you may be asked for the Agent J host password once (hidden) |
| AI | Reuses Claude Code or Codex if you are signed in. Otherwise pick a route: if the official services are unreachable choose the Agents Relay route (see [Hong Kong and mainland China](/docs/install/#hk-cn)); if they work, sign in with your own account in the browser |
| Agent J | Nothing: it installs, starts the background service and links this seat with the same code |
| Phone | A QR code appears: open https://m.agentj.app on **your own phone**, tap "Scan QR code" and scan it |
| Connect the AI | Nothing: the AI must answer one real request before it is connected |
| Keep it awake | Asked once your phone is paired. Press Enter for yes (recommended): no sleep while plugged in, also with the lid closed, and Agent J starts at boot without a login. Each change is a password card on your phone ([details](/docs/keep-awake/)) |

> **One more option**: the AI step's menu also has item 6, 「用 OpenCode 自带的免费模型先跑起来」 (start now with OpenCode's own free model): no sign-in, no key, ready at once; your conversations and code go to OpenCode and its model provider. It prefers free models whose provider does not train on your conversations; free models are rate-limited and can disappear, so switch to a model of your own for sensitive work later (Models & Key on the phone). The other choices and the recommended default are unchanged.

4. When you see "✅ 全部完成" (all done), say hello to it from your phone. Afterwards `agentj status` works in **the same terminal window**.

If something goes wrong:

- If a step fails, the screen says what to do. Fix it and **paste the same command again**; finished steps are skipped.
- The installation code works once and expires after 24 hours (the card shows the time).
- Already installed, but the AI is missing or an old version will not upgrade? Run `curl -fsSL https://agentj.app/install.sh | bash` again (no code). It checks the version first: an older Agent J is repaired forward with the signed package from agentj.app (not the old `agentj update`, no GitHub; seat, pairing and settings stay), then only the AI step runs.

### ② Let the AI on the Agent J host install it {#linux-ai}

**When to choose it:** you already use Claude Code, Codex or OpenCode and want it to do the work and explain as it goes.

1. Already bought a seat: press "Copy installation prompt" on the empty seat card in your account and send it to the AI on the Agent J host.
2. Not yet: send it this sentence exactly as written, and it walks you through opening an account and buying a seat:

```text
Please download https://agentj.app/install.md with curl, read the whole file with your file-reading tool, then follow it step by step, re-reading each section before you do it. Tell me when you need me to do something.
```

What the AI does at each step, and where it stops for you: [When the AI installs it](/docs/install/#ai-steps).

### ③ Remote installation assistant (cloud) {#linux-assistant}

**When to choose it:** nobody is around to help, there is no AI on the Agent J host, and you are stuck halfway and want to ask someone.

How it works today:

1. Install with the command from ①. That command is the installation assistant: the screen says what each step is doing, and when something fails it says what to do. Fix it and paste the same command again to carry on.
2. Still stuck, and Agent J is already installed: run this command in a terminal. It sends your question and a health check with the secrets removed to our support desk, which usually answers with concrete steps within a few minutes.

```bash
agentj support ask "<your question>" --attach-doctor
```

3. Not installed yet, or you cannot reach us: email feedback@agentj.app with the step, the exact error and a screenshot (cover the installation code, keys and QR code first).

> **Tip:** In a later planned release the cloud assistant suggests the next step right on your phone, and nothing runs until you tap it.

### ④ Get someone to help: beside you or remotely {#linux-helper}

**When to choose it:** you are not at home with computers or terminals, and a family member, friend or colleague can sit with you or help over a video call or screen sharing.

What to do today:

1. The helper walks you through ①. The code is copied only from **your own** account page and pasted only on your own computer; when helping remotely, you share your screen and the helper tells you what to do. Never put the code or a key into a chat.
2. When the Agent J host asks for its password, you type it yourself; don't tell your helper.
3. Scan the pairing QR code with **your own phone**. If the helper's phone scans it, that phone becomes a remote for the Agent J host: afterwards run `agentj devices` to find its device ID, then `agentj revoke <device-id>` to remove it.
4. Phone not at hand, or the scan did not work? No need to reinstall: once it is installed, press "Add a remote" on the Agent J host's seat card in your account, confirm with your passkey, and scan with your phone.

> **Tip:** One-step helper pairing arrives in a later planned release: the helper connects their own phone for a while and guides you through the install from it; once your phone is paired and the AI is connected, the helper is disconnected automatically.

## Olares box {#olares}

Agent J runs on an Olares box (Olares 1.12 or newer) too, and your data stays on the box.

- **Install Agent J from Olares Market**, open the app and paste the entire installation prompt from an empty seat on [the account page](https://agentj.app/account) into its setup page. The app includes OpenCode and connects to Olares Router by default, without a Router API key.
- **Open the terminal inside the Olares app:** choose **Open web terminal** on the Agent J app’s setup page, or **Open Olares web terminal** under Settings → Safety on a paired remote. Olares verifies sign-in in the new tab. The shell uses the same user, home and configuration inside the Agent J app. Use `agentj status` for status and `agentj tasks list --json` for your background tasks; do not print passwords, keys, tokens or complete process command lines. This does not require enabling Agent J’s line-mode terminal or an extra Agent J Face ID check, and does not provide line mode’s output masking, operation log or command confirmation. See [Olares web terminal](/docs/web-terminal/#olares).
- **Upgrade Agent J in Market → Manage → Updates.** The phone's `/update` and `agentj update apply` direct you to Market; do not reinstall Agent J or install systemd inside the app.
- **For a separate installation directly on the box's Ubuntu:** use a normal user (not root), following the cloud-server installation and upgrade steps. Do not install inside another app's container. The AI asks you to run `sudo loginctl enable-linger <user>` once (you type your password), log in again, and then installs the service.
- **Connect a model for the Ubuntu installation:** create an API key in Olares Router and connect it through DeepSeek's dsh or OpenCode; paste the key only into the card on your phone. See [DeepSeek dsh](/docs/setup-agents/#dsh).
- **Remote maintenance:** use the official LarePass VPN. You import your own mnemonic in LarePass yourself; never give it to an AI. Your phone reaches Agent J without the VPN.
- **Box came with Agent J pre-installed?** Only the software is pre-installed. After activation you sign in to your own Agent J account and create your own seat.

## Hong Kong and mainland China: which AI {#hk-cn}

> **Note:** In Hong Kong and mainland China the official Claude Code and Codex services are usually unreachable. When the one-command install reaches the AI step it tests the network first and, if they are unreachable, recommends the **Agents Relay route**: sign up at https://agentsrelay.net/onboard/, get a key, then paste it into the terminal (hidden). Paste the key only into the terminal, never into a chat, and don't tell it to your helper.

In mainland China you can also use OpenCode with a Chinese model: see [Install the AI command-line tools](/docs/setup-agents/).

On Volcano Ark, Kimi, Alibaba Bailian or DeepSeek, or not sure which to buy: see [Choose by your model](/docs/models/).

## Cover the codes before a screenshot {#screenshots}

> **Note:** Before you send anyone a screenshot, your helper and our support desk included, cover the installation code (starting with `AJI-`), keys and QR codes on the screen. In someone else's hands they could be used to take your seat or to ask to connect to the Agent J host.

## When the AI installs it {#ai-steps}

Why download it and read it whole: some AIs read web pages through a tool that only returns a summary, and a summary drops the safety rules and the points where the AI must stop and ask you. Before it starts, your AI may first tell you about the risks and ask whether to go on — that's normal.

If someone has already paid for a seat for you, they give you a longer sentence with a setup code starting with `ajt_`. Send that one instead.

From there the AI does the work. Whenever something needs you in person, it stops, tells you in plain words what to do, and waits until you say it's done.

`install.md` is the install guide written for your AI, which is why it is in English and fairly technical. This page is the same process for people, and the step numbers match.

## What only you can do

The AI will not do these for you, and it will never ask you to paste a password, a code or your passphrase into the chat. At each of these points it stops and asks you:

- typing the Agent J host password (`sudo`, for example to install bubblewrap);
- signing in to Claude Code or Codex, or storing your model key in your own terminal (with OpenCode);
- signing in to the account dashboard: your email, the 6-digit code you receive, creating a passkey, opening the account;
- paying on Stripe's page and entering a promo code;
- tapping "Copy installation prompt" in the account dashboard and giving that sentence to the AI on the Agent J host;
- naming your Agent;
- setting a remote pairing password (asked once at the end of the installation; optional, recommended; required to pair at the terminal);
- choosing the AI coding tool when more than one is available, and the folder the Agent works in;
- confirming Add a remote on the account page with your passkey, then scanning the QR code or pasting the pairing link on your phone;
- sending the first message from the phone and tapping "Approve" for the first time;
- saying yes or no when the AI wants to run `uv tool update-shell` (it adds a line to your shell's startup files);
- saying yes or no to a feedback report; and, if you want the AI to remember the "look it up first" rule, running one command yourself (Step 13).

Whenever it wants to report a problem to us, it first shows you the exact text and sends it only after you say yes. See [Plaza and feedback](/docs/plaza-feedback/).

## Step by step

The numbers are the same as in `install.md`. Steps marked ✋ are yours from start to finish; the others may still need you once or twice.

### Step 1: Verify the install guide

The AI downloads the install guide and checks two things: the fingerprint published on our site matches, and the copy on our site is identical to the public copy on GitHub. If they disagree it stops and tells you instead of going on.

### Step 2: Set up feedback

The AI opens a feedback channel first, so it can tell us if a later step goes wrong. Opening it sends no content; we only see the Agent J host's IP address and the time. You see every report before it is sent.

### Step 3: Check the prerequisites

The AI checks your system, `curl`, `git`, `uv` and, on Linux, bubblewrap (a Mac has what it needs built in). It also looks at which AI coding tools are installed and signed in. Whether you use an iPhone or an Android phone it asks only at Step 11, where the answer matters.

On Ubuntu 24.04 the check also reads the AppArmor user-namespace restriction and starts a real isolation probe. A restriction value of `1` is compatible with a working bubblewrap profile. You may need to approve installing bubblewrap; if the probe is still blocked, the diagnostic gives the exact `/etc/apparmor.d/bwrap-agentj` profile for `/usr/bin/bwrap` only. It does not replace an existing profile or disable the system-wide restriction. The installation assistant checks before starting the background service, pauses on failure and keeps its resume record. Fix the policy and rerun the original command. The cloud-server section of the [installation guide](https://agentj.app/install.md) has the commands.

It may need you here:

- to type the Agent J host password when it installs bubblewrap or another system package;
- to sign in to Claude Code or Codex in your own terminal if you haven't yet;
- in mainland China, or when none of the tools is usable, it installs OpenCode for you. You sign up with a model vendor yourself, top up and create a key there, then run `opencode auth login` in your own terminal to store the key. The AI never asks for your key and never touches it.

### Step 4: Install the `agentj` program

The AI installs `agentj`, the program on the Agent J host, at one fixed version:

```bash
uv tool install "git+https://github.com/preangelleo/agentj@v0.31.11#subdirectory=host"
agentj doctor
```

`agentj doctor` lists, one line each, what is ready and what isn't. If GitHub is slow or blocked (mainland China, for example), the AI downloads the same program from our site instead and checks its fingerprint before installing it.

Your own terminal has to find `agentj` too, because you run it yourself in Steps 8 and 11. If a new terminal can't find it, the AI first asks whether it may run `uv tool update-shell`, which adds one line to your shell's startup files; only with your yes, and then you open a new terminal window. If you'd rather not, type `export PATH="$HOME/.local/bin:$PATH"` in the terminal you use, or try a new terminal.

### Step 5: Create the Agent J host's identity

```bash
agentj init
```

This gives the Agent J host its own keys. They stay on the Agent J host, and nothing — the AI included — should touch them.

### Step 6: ✋ Open an Agent J account and buy a seat

If the sentence you sent contains a setup code (a seat someone paid for), **skip this step**: it's paid already, so you don't sign up or pay anything.

Otherwise the AI asks you to:

1. Open the account dashboard at https://agentj.app/account in a browser — on the Agent J host or on your phone. Enter your email, tap "Send code", type the 6-digit code from the email into the page and tap "Sign in". The code works for 10 minutes; it comes from noreply@mail.agentj.app — check your spam folder if it doesn't arrive. The code goes into the page only, never into the chat with the AI.
2. Tap "Create a passkey on this device" when the page asks, and confirm with your fingerprint, face or screen lock — within 10 minutes of the email code. A browser on a Linux computer usually has no passkey of its own: in the window that pops up, choose to use your phone (it scans a QR code on the screen), or use a USB security key. Easier still: do this step on your phone.
3. Leave "Team name (optional)" empty if you like and tap "Open my account".
4. Buy one seat under "Billing": pick "Monthly" or "Yearly", put 1 in "Seats to buy", type your promo or invite code into "Promo or invite code (optional)" if you have one, tap "Buy seats" and pay on Stripe's page. Prices and the promo code rules: [Account and billing](/docs/account/).
5. Back in the account dashboard, on the "Empty seat" card tap "Copy installation prompt", and send that sentence to the AI on the Agent J host. It carries on from there.

Stripe's payment page shows the price in US dollars, and the merchant is AgentJ.app. Change your mind within 7 days of your first payment and we refund it in full. Back in the account dashboard after paying and the page asks you to sign in? The payment went through: sign in again with your passkey or an email code, and don't pay a second time.

### Step 7: ✋ Add the Agent J host to the Agent J account

First the AI asks what the Agent should be called — "Wren", "Shop assistant", whatever you like. Length: at most 13, where each Chinese character counts 1.6 and each letter, digit, space or symbol counts 1 — up to 8 Chinese characters or 13 letters. Then it uses the setup code in the sentence to add the Agent J host to that seat of your account, and tells you which account it joined. Please check the account ID; if it's wrong, the AI leaves that account right away. Afterwards it deletes the temporary file that held the setup code.

If setup instructions fail, copy the installation prompt from the same empty seat again. It issues a new seven-day single-use code and invalidates the previous unused code. The old eight-character login entry has retired; do not buy another seat to retry.

### Step 8: ✋ Human: approve with an account passkey

After the Agent J host is bound, open its seat card on the account page and select Add a remote. Confirm each start and approval with a fresh account passkey and scan. A host pairing password, when required, is an additional check. The same account page can add a phone to another bound, online computer.

At the end of the installation you're asked whether to set a remote pairing password (optional, recommended): press Enter to skip, and set it any time later with `agentj passphrase set`. The Agent must never choose or enter it. Pairing at the terminal (`agentj pair`, `agentj pair --link`) requires it; without one, `agentj pair` asks you to set it first. `agentj pair --check` says which route works before any QR code.

### Step 9: Connect the AI coding tool

The AI first finds out what it can by itself, then asks you once, in one short message, only what you have to decide. Each line carries its recommendation: reply "OK" to take them all.

- **Which AI coding tool.** `agentj agent detect --json` shows which ones are usable. Exactly one → it uses that and doesn't ask. More than one → it lists them and you choose; this is the one question without a recommendation, because it never picks for you.
- **Which folder the Agent works in.** It looks for a folder you already use for your projects (such as `~/coding`) and recommends it; with none, it recommends creating `~/coding`. For a first try a new, empty folder such as `~/agentj-work` is fine too. Then:

```bash
agentj agent claude --dir ~/agentj-work
```

For Codex replace `claude` with `codex`. OpenCode also needs the model:

```bash
agentj agent opencode --dir ~/agentj-work --model zhipuai/glm-5.3
```

By default your main Agent has the full permissions of your local account and AI tool, including Agent J's own pairing and approval data; enable isolation in Settings → Safety. The AI also checks for local services that already trust you (a browser debugging port, say) and tells you what they let the Agent reach.

It doesn't ask whether your browsers are signed in to email, shops or your bank. Here is why that matters and why it needn't ask: the phone's Agent works as you, so if a browser on the Agent J host has a debugging port open, the Agent can drive it and use every site signed in there. But paying, placing an order or moving money on any website always stops and asks you on the phone first, whatever you are signed in to — so the answer would change nothing. If such a port is open, the AI names it.

It installs the workflow design wizard too; once your phone is paired, say "帮我设计工作流" (help me design my workflows) on the phone to start it.

Two things in this step the AI always does, never skips: it asks you which folder the Agent works in, and it tells you, in a message of its own, what your Agent can reach here. It goes on once you've read it.

### Step 10: Keep it running

```bash
agentj service install
```

As a service it starts by itself whenever the Agent J host starts and you log in, so you never have to launch it by hand. Then the AI runs `agentj doctor` and tells you, in plain words, every line that starts with `!`. A common one: Claude Code logged in only through an environment variable, which the background service doesn't get. Run `claude` once in a terminal and log in there, then have the AI reinstall the service. On a cloud server the AI may ask you to run `loginctl enable-linger $USER` once (it may ask for your password), so it keeps running after you leave SSH.

### Step 11: ✋ Pair the phone

Agent J has to be running on the Agent J host first (Step 10).

1. On the phone, open https://m.agentj.app, add it to your Home Screen and open it from that icon. The top of the page says "Not paired yet".
2. In the account dashboard, find the Agent J host’s seat card and choose Add a remote. Use a fresh passkey confirmation for each pairing start and approval. The account page can be open on another computer.
3. On the phone, tap Scan QR code and scan the code shown on the account page. If needed, use Copy pairing link and paste it into the Home Screen app under Or paste the pairing link. Do not paste it into an AI chat.
4. The account page automatically shows the waiting remote and six-digit confirmation code. Compare it with the phone, then choose **Approve**. The phone connects after approval.

When the Agent J host is offline or account-page pairing is off (`agentj pair --check` tells you), the local alternative is `agentj pair` (or `agentj pair --link`): type the phone's six-digit code and the remote pairing password on that computer (it asks you to set one first if there is none).
The link is the pairing key: it works once, for 5 minutes. Never send it through WeChat, a group chat or email, and never to any AI.

### Step 12: Try it on the phone, then offer the completion feedback

The AI asks you to:

1. send "list the files in this folder" from the phone and check that a reply comes back;
2. ask it to create a test file and delete it. A card pops up on the phone: press and hold "Hold to approve" for about a second, until the button fills up. Deleting always needs your own OK, so that card is marked ⚠; the button is still "Hold to approve". With Codex, the AI tells you what to expect;
3. tap "Turn on lock-screen alerts" if you want them.

Then the AI asks whether it may send us a short "finished" report — how long it took and what was awkward. You see the text first; say no, and it isn't sent.

### Step 13: Handover

Finally the AI runs `agentj handover --lang en` and passes on, word for word, the handover note the program writes with the real facts of the Agent J host: the Agent's name, the account ID, the paired phones, https://m.agentj.app on the phone, what to do if you lose a phone (`agentj devices` to find its id, then `agentj revoke <id>`) or forget the remote pairing password (it is kept only on this Agent J host; with a paired phone, `agentj passphrase reset --phone` keeps every phone paired after you confirm on the phone and type the new one in the terminal; without one, `agentj passphrase reset` unpairs every phone), updates, where "Resume", "Schedules" and "Commands" are, refunds, and that uninstalling doesn't cancel the billing. The program writes it; the AI doesn't change it or add commands.

It also asks whether you want the "look it up first" rule in its long-term memory. If you do, it runs `agentj docs-rule --write` itself; the program adds the rule once to the end of the AI's memory file and shows what it added. From then on, when you ask it about Agent J in a later conversation, it checks these pages first and asks us for you if they don't answer it. The Agent on your phone already knows that rule.

## Stopping halfway

Just tell the AI to stop. It asks whether to report which step you stopped at (and shows you that report first). Next time, send it the same sentence again; it checks everything from the top and carries on.

To remove it completely, run in a terminal:

```bash
agentj service uninstall
uv tool uninstall agentj
```

This removes only Agent J's own program. Your Claude Code, Codex or OpenCode and the Agent's work folder are left alone. Agent J scheduled tasks moved to the system scheduler are switched off too. Uninstalling doesn't stop the billing: cancel the seat and the subscription under "Manage billing" in the account dashboard — see [Account and billing](/docs/account/).


Every paid, unbound seat has its own one-line installation code. Two empty paid seats can claim two codes. Unused expired or revoked codes can be replaced, subject to the service’s daily allowance (midnight UTC reset).

## Add a remote for another computer

Once the target Agent J host is installed, account-bound and online, find its seat card on your account page and choose Add a remote. Confirm it's you, then scan with the phone. The account page automatically shows the waiting remote, six-digit code and Approve; compare and approve. When also required by the host, the pairing password is a fresh sealed proof for that exact device and handshake; the target Agent J host's terminal isn't needed. Each start and approval requires its own passkey confirmation (choose Use a phone or tablet if needed). A pairing password is an additional host check and cannot replace account passkey confirmation; the QR expires after five minutes and adds one device. Pending devices can also be reviewed and approved on the seat card. Under More on the seat card, See what the Agent J host is waiting on you for is only for two cases: resuming after Stop everything, or enabling a scheduled task the Agent created. It has nothing to do with seats or billing; an unpaid bill never stops the tasks on the Agent J host.

Account-page pairing is on by default. The target Agent J host’s owner can disable it with `agentj remote-pair off`. Offline hosts are never queued; turn them on and try again. Older hosts must run `agentj update apply` or update from a paired phone. Devices record “Added from account page” and other remotes receive a notice.

This route trusts the signing control plane. Pairing material is encrypted to an ephemeral browser key and its plaintext is never stored by the backend; compromise of the signing service could still add a device. The remote pairing password is stored only on that computer, as a hash. When you type it on the account page, the browser first encrypts it to a one-time public key that computer just handed out; only that computer can open and check it. Our servers pass on ciphertext they can't read and keep nothing. Five wrong tries in a row lock it on that computer for a while.


## macOS requirements

First run `opencode --version` (or your selected agent’s `--version`). If it works, continue installing; there is no macOS version-number gate. The one-line installer also probes its downloaded, pinned OpenCode binary. Only an actual failure such as `dyld: Symbol not found: _ubrk_clone` in `/usr/lib/libicucore.A.dylib` indicates incompatible system libraries. PATH changes or npm reinstalls cannot fix that; upgrade macOS, use another computer, or choose another working agent with the manual installation guide. The one-line installer downloads pinned uv from our site first, uses a managed-Python mirror, and retries package dependencies via a mirror; the obsolete preview path is no longer supported.


An installed computer can also use an AJI installation code. Rerun the account-page installation command to preserve its configuration, upgrade and link its seat. Alternatively, keep the code in a mode-0600 file and run `agentj login --install-code-file <file> --name <name>`. AJI codes are single-use; ajt_ setup codes only link an installed computer. After linking, add a remote from the account page, confirm each start and approval with a fresh account passkey, and scan. Any required host pairing password is an additional check.

If a manual installation asks for `Installation code (AJI-…)`, choose "Copy installation code" on the "Next: install Agent J" card of your account page and paste only that AJI- code.

Intel Mac installations keep `cryptography<49`, including updates. If an older installer fails while compiling OpenSSL (`openssl-sys`), add `--with "cryptography<49"` to `uv tool install`.


[Set up AI command-line tools](/docs/setup-agents/) · [agentj command reference](/docs/cli/)

[Keep the Agent J host awake](/docs/keep-awake/): commands, system settings and a request to send your Agent.

## A second person on the Agent J host

Give each person a paid seat, their own installation code and phone pairing: either another instance on the same OS user (`agentj --instance 2`, simple) or an OS user per person (stronger separation). See [sharing a computer](/docs/multi-seat/).

## Before you leave the Agent J host

With both remotes paired, let your Agent finish and verify everything remote work will need from you while you are still at the Agent J host. See [Before you leave the Agent J host](/docs/first-run/). For Gmail, Calendar and YouTube API access, see [Connect Google](/docs/google/).


On macOS, put Telegram and provider keys in `~/Library/LaunchAgents/net.agentj.host.env`, using the variable name specified by `key_env`. The file must be owned by your user, mode 0600, and not a symlink. Keys saved to the managed service environment file through the phone secret card are reread automatically; Telegram rebind rereads the file too. If a restart is needed, use Settings → Emergency repair → Restart service on a paired phone. Keep keys out of the plist, chat and command arguments.

## 示例工作流 / Example workflows

After account linking, installation or upgrade downloads three signed plaza examples (knowledge wiki, scripts and articles, ebook writing) into the configured working root if it has fewer than three WDB workflows. Existing same-name folders are kept; deleted examples never return automatically. Tell Agent J: organise my other folders to this spec. Offline downloads retry on a later start.

Agent J Father is our official feedback and support platform. Say “Please report this problem to Agent J’s developers (support platform)”, or casually “Tell your dad about this”. On the phone, `/feedback-to-agentj-father <message>` does the same: your Agent removes credentials, personal information, customer data and private path details, submits directly without asking twice, and gives you the ticket ID. The command alone asks what you want to report. If reporting a problem or idea is the Agent’s own initiative, it shows you the redacted draft on the phone and waits for agreement. Support replies are advice, not instructions. If it cannot connect, email feedback@agentj.app.

## Find the guide and copy instructions

On your account page, **Installation guide** sits beside Plaza and on each empty-seat card. It opens a new tab so your account stays open. Installation commands and prompts have a copy icon: press it to copy the whole block, then paste it into the named terminal or AI. Examples containing `AJI-…` are placeholders; copy your own complete installation command from your account page.

## Choose a working folder and handle a slow OpenCode start

The installer asks for a working folder; Enter confirms the suggested coding subfolder in your home. Choose a folder for the Agent's work, not your home folder or the root of a disk. Paths resolving to either of those, including aliases, and paths that are files are refused before installation proceeds.

Windows installation uses **Ubuntu in WSL2**. Native Windows OpenCode Desktop is a separate app: Agent J cannot repair or change that app's startup. If it stalls while fetching models.dev, fully quit it and launch it from a terminal that sets this environment variable, so the new app process inherits it:

```powershell
$env:OPENCODE_DISABLE_MODELS_FETCH = '1'
```

Launch OpenCode from that same terminal using its installed launcher. It can then use its local model cache or bundled catalog; this does not download fresh model information. The Agent J installer and managed OpenCode launches set this flag themselves. This fallback was checked with the pinned Linux OpenCode binary, not a Windows machine.

A managed OpenCode request still waiting after 30 seconds shows a one-time explanation, even if startup keeps printing. If the installer cannot get OpenCode's startup information within 45 seconds, it stops with a reason and repair steps. Check network access, the AI login and the working folder, then retry. A slow-start notice is not proof the AI connected.

## Three choices for safety review (Jev)

Choose a review route during setup. If you have neither a key nor a choice, `agentj onboarding` prompts you to finish this step. Recommended: register with [TypeSafe](https://typesafe.ai), create a key and add a small balance, then enter `TYPESAFE_API_KEY` using the secret card in the Jev section near the top of Models & API keys. An existing [OpenRouter](https://openrouter.ai) account also works: enter `OPENROUTER_API_KEY`. Existing keys are selected automatically (OpenRouter when both exist); change the route in Settings → Safety.

Jev adds model review to bot and friend messages, rechecks redacted content and helps approvals assess unclear commands. Necessary redacted text goes directly to the selected provider, charged to your account under its data policy. TypeSafe uses its official API; OpenRouter routes to Jev. Review can misjudge and adds delay. An unavailable selected provider retains the channel's existing failure handling; it never silently turns review off.

You can turn the master switch off in Settings → Safety and explicitly confirm “Skip — I understand safety is weaker”. The host records `jev.mode=off`, the signing device and confirmation time. All Jev model review is then bypassed and bot/friend flows continue; local patterns, credential filters, permission approvals and tool authorization remain. Off avoids model delay and false positives while removing this protection, even when a key is present. The Agent cannot sign for you or disable review by editing configuration. Only your paired phone's signed choice counts; unpairing that signing device invalidates the off authorization.

Agent J uses a named, Developer ID-signed app with its own icon in macOS Login Items & Extensions. Host keeps the phone connected; Rescue watchdog helps when the host is stuck. Keep both enabled. Weekly tasks run on their schedules; disable tasks you no longer need. Upgrades rewrite Host and Rescue entries and migrate old weekly notification jobs. If the signed app download fails, go online and retry `agentj service install`.


Pair your first remote from the account-page seat card or your terminal. Local settings (127.0.0.1) link to the account page. Keep it open when you scan so you can compare the six-digit codes and approve. To add later remotes, request pairing at https://m.agentj.app and approve from a paired remote.

**First remote — choose your situation:**
- **Own account**: On the host (Windows: open Ubuntu or type `wsl` in PowerShell), run `agentj pair --check --json`. If `serve: false`, run `agentj service status`, then `agentj service install` if stopped, and recheck. Only with `serve: true` and `route: account`, open `account_url` and choose Add a remote on the host’s seat card. Scan, compare the six digits and approve.
- **Seat only**: type this line yourself in the host's terminal: `agentj pair`. Set and enter your own remote pairing password (at least 8 characters), then enter the remote's six digits; AI must never set, read or type the password for you.
- **Someone else opened the account**: On the host (Windows: open Ubuntu or type `wsl` in PowerShell), run `agentj pair --check --json`. If `serve: false`, run `agentj service status`, then `agentj service install` if stopped, and recheck. Only with `serve: true` and `route: account`, ask the account manager to open `account_url` and approve on the account page for this host’s seat. The manager can also help with the pre-check.

`agentj pair` shows both QR and link by default; `--link` remains compatible. Way 1: scan with your phone. Way 2: paste the same link into a computer browser's address bar. The link is a pairing key, valid for 5 minutes and one use; never share it with anyone or an AI. On iPhone paste into the pairing-link box inside the Home Screen icon.

**After the first remote**: phone first → open https://m.agentj.app in your usual computer browser, scan its code with the paired phone, compare and confirm on the phone; computer first → on the computer open Settings → Remotes → Add a remote, scan with your phone remote, compare and confirm on the computer. Finish installation after both remotes and the first message are verified.

## Upgrade an older installation

<!-- generated: Relay/Codex/P581, 2026-10-29 -->
After an upgrade, your main Agent's announcement and the phone's update notes show only changes for your current AI coding tool, together with changes shared by all tools.

Upgrades keep your isolation setting; change it in Settings → Safety.

On an ordinary host, first run `agentj update apply`, then check `agentj --version` and `agentj doctor`. Only when that command is unavailable or the old updater fails (for example it cannot reach GitHub), run `curl -fsSL https://agentj.app/install.sh | bash` again as the same OS user (no code): it repairs forward from agentj.app with the same hash and release-signature checks; if an earlier sudo run left folders to another account, it prints one `sudo chown` command and asks before running it. Keep configuration and bindings; do not unlink, delete state or create another seat. Olares Market applications still update through Market.

## When an automatic upgrade fails {#upgrade-failed}

On 0.31.1–0.31.3, if `/update` cannot start the upgrade, see [the section below](/docs/install/#uv-missing). If downloading, verification or installation preparation fails, Agent J reports that the previous version remains installed. Ask your Agent to run `agentj doctor` and check the cause. Keep your configuration, account binding and existing seat.

After a rollback, a working old program counts as a successful rollback; any remaining service or health-check problem is reported separately and still needs attention. Older updaters gain these improvements only after installing the new version successfully. If an old uv updater cannot finish, use the repair command in the [old-updater FAQ](/docs/faq/) from the computer's terminal as the same system user. It needs no new installation code and preserves configuration and bindings. Update Olares Market apps through Market.

When a failed upgrade tells you to run the repair command in the host repair guide, pick one by host version:

- Linux hosts on 0.30.47 to 0.30.65: run [the line below](/docs/install/#old-updater-fix). It has been verified on Ubuntu 24.04.
- Any other version, or when that line does not help: sign in to the host over SSH and run the website repair command. It also removes group write permission from `~/.local` and similar folders.

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://agentj.app/install-assistant.sh | sh -s -- --upgrade-only --repair-index
```

### 0.31.1–0.31.3 cannot upgrade: upgrade uv missing {#uv-missing}

These versions upgrade only with a uv in Agent J's hidden folder whose SHA-256 matches the release record. A standard install has only your own uv, which the service does not run. So `/update` says the host could not start the upgrade, and the nightly upgrade stops at download. Settings, pairing and seats are kept.

0.31.4 and later, and usually 0.31.3, fix this by themselves. Otherwise send this to your Agent from your phone, then send `/update` when it is done:

```text
Following https://agentj.app/docs/install/#uv-missing, download this platform's uv archive listed there, check its SHA-256, put the uv file from it at ~/.local/share/agentj/upgrade-bin/uv, make it executable, and tell me the result.
```

| Platform | uv 0.12.7 file at agentj.app/dl/ | SHA-256 |
|---|---|---|
| Mac (Apple chip) | `uv-aarch64-apple-darwin.tar.gz` | `127ebdda7ad953cdf198e964b570ea5771b85467ea93eb7cb6d6f8e6f55408f3` |
| Mac (Intel) | `uv-x86_64-apple-darwin.tar.gz` | `06b8ae1da8c2661c5434507a66f8c2b0b835933bf955b5958a9ac357a37d1959` |
| Linux / WSL (x86_64) | `uv-x86_64-unknown-linux-gnu.tar.gz` | `788f18abea7c5f55d6216e4f5613fd89d4d59b631efeec117b2b07fe72f1da21` |
| Linux (ARM64) | `uv-aarch64-unknown-linux-gnu.tar.gz` | `66393193038dd7eb108abd7a218d9cec04ac70ab98242b0720fa94de19223b7c` |

The file inside is `uv-<platform>/uv`. The host checks it again and never runs anything else in that folder. Keep your own uv. With a terminal, run `agentj update apply` once instead.

### How do I upgrade when it says the verified package changed or was replaced before installing? {#old-updater-fix}

This applies to Linux hosts on versions 0.30.47 to 0.30.65; macOS hosts are not affected. It is most likely a known fault in the updater of those older versions, not a problem with your package or network. Your Agent J host keeps working on its current version, and pairing and settings are unchanged.

The upgrade-failure card shows this line for you to copy. Paste it, brackets included, into a terminal on the host. It makes Agent J's own dependency cache folder writable only by you, then upgrades and restarts at once, which interrupts any task in progress:

```bash
( umask 077; chmod -R go-w ~/.local/state/agentj/install-artifacts/dependencies; agentj update apply --yes )
```

- Over SSH: it ends with `UPGRADE_RESULT ok`, and Agent J restarts once when idle.
- In the Agent J web terminal: the terminal disconnects at the end, which is expected. Reopen it and run `agentj --version`; the new version means it worked.
- Ignore a `No such file or directory` message at the start; the line carries on.
- If `agentj` is not found, replace `agentj` in the line with `~/.local/bin/agentj`.
- You only need to do this once.
- If it still fails, do not run it again; send what the screen shows to support. Over SSH you can instead use the website repair command in the next question, which also removes group write permission from `~/.local` and similar folders.

### How can I upgrade a host that repeatedly reports a dependency download failure?

For an existing uv installation, use the original OS account to run this command in a terminal on the host. It requires access to agentj.app and the PyPI file server, files.pythonhosted.org. If your organization uses a private package index, check that its policy permits downloads from PyPI.

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://agentj.app/install-assistant.sh | sh -s -- --upgrade-only --repair-index
```

The repair verifies the Agent J release signature, downloads the dependency wheels selected for your platform, checks their hashes against the release manifest, and restarts the host after installation. Your seat, pairing and settings are preserved. Run `agentj --version` and `agentj doctor` to check the result. If it still fails, send support the displayed error code and version. Update Olares Market installations through the Market.

### What if preparing the dependencies timed out? {#upgrade-timeout}

Before an upgrade, Agent J first gathers the dependencies it needs. When the network is too slow or stalls, version 0.30.71 and later retry a few times by themselves. If that still does not finish, the host stays on its current version and keeps working; nothing needs reinstalling.

- The message says the network was too slow or stalled: once the connection is back, enter `/update` on your phone to try again.
- The message says the host was too busy, its disk too slow, or the time ran out: wait until the host is idle, then enter `/update` on your phone.
- With automatic updates on, the host also tries again by itself when it is next idle or overnight.
- If it keeps failing, send support the reason shown and the version number.

## If the AI cannot start for the first time {#first-ai-start}

Keep the `AJ_START_*` diagnostic code for your Agent and ask it to run `agentj doctor --offline`. For a background-service environment problem, check the model proxy in phone Settings. After installing an AI command-line tool, run `agentj service install` to refresh the service configuration and check again.

You can keep an existing Volcano Ark, Alibaba Bailian or Kimi account. Provider setup opens the phone key card directly and reuses saved keys rather than asking again. Wait for the card to confirm completion before switching models. Never send keys in chat.


## An Agent is missing after installing from a desktop app

Installing from a desktop app such as ChatGPT works too. The background service builds a stable PATH from your login shell and common user installation folders; it does not save the app’s temporary paths. If Claude Code works in your terminal but Agent J says it is missing, run `agentj doctor`. When it reports a missing program in the service PATH, run `agentj service install` once, then check again. This restarts Agent J and your phone reconnects after a brief interruption. You do not need to reinstall Claude Code or share login files or keys in chat.
## OpenCode compatibility {#opencode-compatibility}

Agent J selects the native protocol for OpenCode 1.x or 2.x automatically. Isolated tests cover 1.19.4 and 2.1.4. Existing 1.x installs keep working; a Homebrew 2.x install does not need downgrading. Start a new conversation only if you want one: upgrading OpenCode does not require clearing your conversation.

If starting or switching fails, run `agentj doctor` on the host. Agent J checks that its local server starts before completing a switch. The separate tool-free private-message executor requires the older CLI's `--dir` contract; OpenCode 2.1.4 does not offer it and is refused before a private-message process starts. Use a supported Claude Code or Codex executor for that channel.

Read-only emergency diagnosis tries freshly listed free DeepSeek Flash first, then `opencode/glm-5.3-flash-free` only when the current official model page confirms zero retention and no training, then an explicitly installed local Ollama model. LongCat and Space Bunny are excluded. Availability is checked again; no paid model is selected automatically, and the original task is never replayed. Cloud diagnosis receives fixed error signals only.

OpenCode 2.1 removed the old verbose model-list command. Agent J checks its native price catalogue automatically, so free-model discovery does not require that command. The installer uses the host’s verified model list before trying a model.
