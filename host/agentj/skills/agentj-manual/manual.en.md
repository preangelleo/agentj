<!-- generated from https://agentj.app/docs/manual/en.md by the Agent J documentation generator — do not edit -->
# User guide

A guide to the phone screen. For installation/pairing, start with [Install](https://agentj.app/docs/install/) and [Using your phone](https://agentj.app/docs/phone/).

Ask Agent J "what does this colour mean?" or "how do I send a file?"; it reads this guide.

## Agent not replying and you only have your phone? {#phone-only}

No reply / “Not yet received”? Use your phone; after each step send a short test message and stop when answered:

1. Tap **Stop** to interrupt the current task.
2. Open **Settings → Emergency repair → Terminal Commands**, tap **Run** beside `agentj doctor --reconnect` (recommended); confirm with Face ID when asked. The phone requests host repair without opening a terminal.
3. Still no reply? In **Emergency repair**, tap **Restart service** (recommended); wait for reconnection and retry.
4. Still no reply? Tap **Emergency repair → Restart Agent** (host and web 0.25.2a1+). It ends the stuck process, tries the same conversation, or keeps it and opens a new one. Skip if an older version lacks the button.
5. Still stuck? Tap **Emergency repair → ② Ask Agent J Father for remote help**; keep the ticket number. Only your tap sends host-redacted diagnostics, never passwords, keys, chats or work files.

**Stopped by the model's safety check? No computer needed either.** With Claude Code the phone shows a card to pick what happens next: continue on the fallback model, retry as is, "Edit and resend" (your words go back in the message box) or "New conversation".

**Check quota first.** In phone Claude settings, check **Usage**. Use **Free reset** only if offered (not every account/limit); otherwise wait until the displayed reset time. After quota recovers, persistent “Not yet received” needs the five steps. Restart/reopen adds no quota. Expired sign-in needs **AI login rescue**.

**Grey/disconnected:** wait a few seconds for a brief drop, check phone networking and “Try now”, then **Settings → Emergency repair → ① Reset connection**, followed by **② Ask Agent J Father for remote help** if needed. Commands/restart/session repair need the host or rescue helper online; they cannot force a powered-off, sleeping or offline host. Still unreachable? Use phone [support chat](https://support.agentj.app) or [feedback@agentj.app](mailto:feedback@agentj.app): symptom, versions, time, never credentials. No computer visit needed.


Agent J Father is support from the developers. Once chat works, use `/feedback-to-agentj-father`; otherwise use the phone controls above.

## The main AI keeps failing: switch without it, or turn an AI off {#switch-when-failing}

When the AI in use keeps failing (for example, its model service rejects the key), the Agent J host carries out your switch request itself, without any model:

- Send a short sentence such as "switch to Codex" (or the command `/switch-harness codex`). A card appears within seconds. The host checks the target first and switches only if it works; otherwise you stay on the current AI and the card says why. Send the bare menu command (`/switch-harness`) to see which AIs you can switch to.
- Name only the AI. A message that also asks for something else still goes to the current AI.
- The host does not wait for the broken AI to write a handoff; the new one gets a recent conversation excerpt prepared on the host, with sensitive details removed. Confirm any missing decision with it.

While the AI works normally, it handles switching as before; see [Switch AI coding tool](https://agentj.app/docs/switch-harness/).

**Turn an AI off:** switch it off under **Settings → Safety → Turned-off AIs**; it is then never switched to and never gets work handed over automatically. On the phone you cannot turn off the AI in use; switch away first. On the terminal you can also run `agentj config set agent.disabled_harnesses '["dsh"]'`; this example turns off DeepSeek's coding tool, dsh. Under **Settings → Safety → Fallback diagnosis when the AI fails** you can turn off backup models you do not want.

## First use: two remotes and the first message

The installing Agent binds the Agent J host to your seat, then pairs two required remotes:

1. **the Agent J host's browser**: open [https://m.agentj.app/](https://m.agentj.app/) on the Agent J host and pair it. It is the quickest, and the big screen
   makes every step easy to follow.
2. **Your phone remote**: the one you carry every day. Add the page to the Home Screen first, then pair from that icon.

Other phones, tablets or computers can wait: when you want one, tell Agent J "pair another one" and it walks you through.

Every remote is connected to the same Agent and shows the same conversation: start on your phone, carry on in the browser on the Agent J host. Remotes are for one person's devices; a colleague who wants in gets a seat of their own, the way everyone in an office gets their own desk. See [Seat, Agent and host](https://agentj.app/docs/what/#desk). Several people can share one computer too, one seat each: see [One computer, several people](https://agentj.app/docs/multi-seat/).

On the first remote, the first message comes from Agent J itself: it introduces itself as your chief-of-staff assistant,
the single entry point between you and every workflow and agent, and suggests you talk to it in this window from now on.
Then it shows you the window in a few small steps — the screen colours, the quota lines and the water level, voice and
attachments, the approval card — and finally which remote is still missing. Reply "ok" or "next" for the next step; say
"skip" to stop.

The welcome is sent only once. Every remote you pair later just gets one line: "This … is connected too". Until both
required remotes are paired, Agent J may mention the missing one in a sentence at the end of a reply; once both are done
it stops. On the Agent J host, `agentj onboarding` shows the same.

## Background colour: what the Agent is doing

The colour of the whole screen tells you one thing: **the state of the main Agent on the Agent J host**. Other agents it
runs in the background, and scheduled tasks, never change it.

| Colour | Meaning | What you do |
|---|---|---|
| Green | Waiting for you | Say something whenever you like |
| Blue, with a light running along the top | Working | Wait — or keep sending; messages queue |
| Orange, edges pulsing | An action needs your approval | Read the card, approve or deny |
| Purple | A question for you | Pick an answer, or cancel it and type |
| Grey | Not connected to the Agent J host, state unknown, or everything is stopped | Read the line at the top |

（Screenshot：Green: waiting for you — https://agentj.app/docs/manual/idle.en.webp）
（Screenshot：Blue: working — https://agentj.app/docs/manual/working.en.webp）
（Screenshot：Orange: waiting for your approval — https://agentj.app/docs/manual/approval.en.webp）
（Screenshot：Purple: a question for you — https://agentj.app/docs/manual/question.en.webp）
（Screenshot：Grey: the Agent J host is offline — https://agentj.app/docs/manual/offline.en.webp）
- The icon in the top-left corner follows the state too. Tap it to change the text size (medium → large → medium →
  small); hold it to jump to the first unread reply ("No unread" when there is none). The size is remembered on this phone and survives a reload.
- With the message box empty, press and hold the grey Send button: a send-sound volume slider grows up out of it. Slide
  up for louder, down for quieter, and let go to keep it.
- The small line at the top says the same state in words.
- The phone gives a short buzz whenever the state changes.

## Three lines: quotas and context

- **The thin line under the top bar** (marked weekly): how much of your AI plan's weekly quota is used. Longer = more used.
- **The thin line above the message box**: the 5-hour quota.
- **The rising water with waves in the background**: how much of the context — what the Agent can keep in mind at
  once — this conversation uses. Higher water = closer to full. After a compaction the water drops to the bottom.

Tap either line (or the number next to it) and the "Usage" box opens in the middle of the screen with the exact numbers,
for example week 58 %, 5 hours 34 %, context 64 %, and how long ago they were reported. "Got it", a tap outside or Esc
closes it.

The day in brackets after the weekly figure is where you are in the 7-day reset cycle. The Usage box also has a "Reset cycle" bar with how long until the reset and when, and a small line under each quota with how much you will have used by the reset at the current pace. The figures do not glow normally: the weekly one glows faint blue when it is used faster than the even pace (about 14% a day), and its used part turns light blue in the box; anything at 80% or more glows soft orange, at 90% or more orange-red — little is left. Providers that do not report a reset time show no day.

Both quota lines are always there, doubling as the page's top and bottom dividers. A line with no text beside it has no figure right now, usually because ① your plan has no limit for that window (for example ChatGPT Pro at $200: OpenAI reports only the weekly window and a credit balance, no 5-hour window), ② the provider offers no usage query (for example the Volcano Ark and Alibaba Bailian Coding Plans — check their consoles), or ③ the figure is temporarily unavailable. None of these affects normal use; the text appears by itself as soon as a model or AI coding tool reports it.

（Screenshot：Water past half: the level in the background is above the middle — https://agentj.app/docs/manual/water-high.en.webp）
### The water is past half — what now?

When the context fills up, the Agent starts to forget the earliest details. Once it is past half, Agent J mentions it
once at the end of a reply (once per conversation).

1. When it suits you, say "compact", tap `/compact` in ≡ (all commands), or send `/compact`.
2. **You don't need to prepare anything.** Before compacting, Agent J has the Agent write a handover file — what it is
   working on, decisions made, to-dos and the file paths it needs — and only then compacts.
3. After the compaction it reads the handover first and carries on.

If the handover could not be written (say the Agent was stuck), the compaction still happens and the phone tells you in
one line.

The handoff path is fixed and copyable from the phone: `~/.local/state/agentj/handoff/compact.md` in shared mode,
`<work folder>/.agentj/handover/compact.md` for Agent J's own main conversation. If you send nothing after a compaction,
Agent J itself reminds the Agent to read the handoff and carry on. In shared mode the phone shows one line about it only
after the Agent has actually read the handoff file. See the compaction and handoff page.

`/clear` starts a new conversation. It asks first, and you can undo it until you send your next message; once the new
conversation has begun, the button turns into a short "The new conversation has started — too late to undo (the old one is saved on the Agent J host)" line and the old one stays on the Agent J host. To keep
your progress, use `/compact`, not `/clear`. Background tasks that are still queued and have not started are cancelled with the clear, and undoing it does not bring them
back: ask again if you still want them. Status lines such as the new-conversation greeting address you as "Chairman" by
default; change it with `agentj config set owner.address Alex`.

For OpenCode, the water level uses the model’s reported context limit first, then a built-in model table. If neither is available, it uses 200,000 tokens, based on the free DeepSeek Flash window. This display default is not a provider capacity guarantee. Used tokens still come from OpenCode; no reading is invented before usage arrives.

## Heartbeat: the Agent checks in by itself

After a quiet spell (default 60 minutes), the Agent J host checks local records first. If it finds nothing to handle, it writes one log entry without calling the model. When something needs attention, it wakes the main Agent with the reasons. Only information or decisions you need reach your phone. Say “check every 30 minutes”, “wake up every morning at 7:30” or “stop waking up on a timer”, or use Settings → Heartbeat to change the interval, daily time and quiet hours (23:00–07:00 local time by default); tap usage in the top bar to see heartbeat consumption. Large context or a recognised expensive model pauses automatic heartbeats and prompts you to compact; it does not clear the conversation. See the Heartbeat page in the docs.

## Webhooks: outside services reach you

Every seat comes with webhook addresses (`hook.agentj.app/…`). To have a video job, Stripe payments, GitHub or
server alerts notify you here, tell the Agent in one sentence, for example **call me back when the video is done**. A
resident hook is made only at your own request and starts receiving at once. The Agent reads deliveries and handles them for you.
On the phone, Settings → "Agent tools" → "Webhooks" lists the live hooks (pause, resume, revoke, copy the address),
today's count and "Recent deliveries" (up to 50, with the Agent's triage). Secrets are never shown on the phone. See [Webhooks](https://agentj.app/docs/webhooks/).

## One message per page — swipe through them

Your words are above the Agent's reply. Swipe right for older pages, left for newer; the corner shows page/total. Flick as your finger lands to turn; hold for a third of a second before dragging to select text. Selection and its handles never turn pages. The name, load line and robots stay pinned while a long reply scrolls.

The header has three equal parts: double-tap the left third for the oldest page, or the right third/page number for the latest. A pulsing badge in the middle counts unread replies: tap it, or press `u` on a computer, for the first unread; page forward until the badge disappears at the latest. With none unread, the middle does nothing. Reading on any remote clears that reply and earlier unread hints on the others; an offline remote syncs before showing hints again. Existing replies count as read after an upgrade (no initial 99+), and unsynced read acknowledgments retry automatically. Exception: a remote viewing an older page keeps the new reply's pulsing page number and badge count until you reach it there, even if read elsewhere. Silent turns never count.

Reading an older page preserves both page and scroll position when you send or receive a message. A new reply only pulses the top-right page number; page forward when ready. Sending opens a new page only if you were already on the latest.

The buttons under a reply, left to right:

| Button | What it does |
|---|---|
| Book | Full-screen reading (or double-tap the reply), with a text-size control |
| Speaker | Read it aloud with the phone's own voice — the text goes nowhere else |
| Arrow | Share it through the phone's share sheet |
| Two pages | Copy the whole reply |
| Curved arrow | Reply to this one; the quote appears above the message box |

Select reply text to quote it. New selections add (not replace) up to five quotes from any reply, including while paging or full-screen reading. Above the composer, tap words for the full quote, its time for the highlighted source, or ✕ to remove it; the final ✕ or Esc clears all. The clipboard holds your latest selection.

A sent message with two or more quotes folds them into one row, as in the composer: count, first quote's start and number remaining. Tap to expand all (each still links to its source), then tap the top row to fold. Single quotes are unchanged.

The white round button at the reply card's bottom left (a stamp in a circle) keeps what waits for your decision: choices, forms and questions you have not answered, with a count. Tap for the list, oldest first; a row opens its message, then the next. "Not needed" drops one; the page number leaves. All devices share it. With nothing waiting, a tap drafts `/pending`, never sends. Fingerprint, key and pairing cards open by themselves.

To turn conclusions from the conversation into a web page for others, type `/web-page-report`. Add instructions — "only the pricing part, for people at my company, open for a week" — or send as is. The Agent asks scope (conversation, topics or this reply), access (any link holder, code, company e-mail domain or any e-mail sign-in), expiry, and whether to hide names/numbers; answered choices are not asked again. To start from an older reply, quote it first. If the skill is missing, the Agent first asks to install it from the plaza.

Hold that button for the Hot key sheet: current binding/action, then a searchable list of every 「/」 menu command and skill, including your commands. Pick one and tap Bind it; the icon stays unchanged, and while something waits a tap always opens the list first. A command such as `/status` or `/compact` runs on tap, but destructive `/clear` still asks — bindings bypass no confirmation. A skill prefills the message box; add words and send to run it on that reply. Back to default restores `/pending`, see what is waiting for you. Ask the Agent to change it, or run `agentj config set ui.card_hot_action status` at the Agent J host.

Hold the Agent's name at the reply card's top left to rename it (`agentj name` at the Agent J host); both screens update. Dancing pixel robots at top right represent background workflow CEOs/helpers: new work adds one; finished work bows and floats away. Phones show six, then +N. Tap for a centred square listing the count, supervisor, robot, name and full task title (ellipsized if long). A row opens that Agent's read-only card: location, elapsed time, latest step and, for background dispatches, report path/first line; Back returns to the list. Claude Code, Codex and OpenCode sub-agents appear even while the main Agent is replying. Missing robots mean unregistered work: ask the Agent to use `agentj busy run`. "Change the look" at the bottom sends your customization request; the Agent asks how to change robots, colours, logo or Send, then validates the theme before applying. Holding the robots does the same. Esc/outside closes. See [Background robots](https://agentj.app/docs/robots/) for the gallery and display rules.

The thin grey load line below the name has a pale segment sweeping back and forth, faster when the Agent J host is busier; if it races and your message can wait, pause. Tap for overall load and five rows: CPU, memory, GPU, disk (read/write activity and space left), network (traffic per second). An absent/unreadable graphics card shows "— (not detected)". Measurements run every 2–3 s only while this square is open, stopping on close. Idle/normal/busy sweeps take about 6/3/1 s; disconnected phones show a still line.

Replies are laid out for you:

- **Code**: syntax highlighting, sideways scrolling for wide blocks, top-right copy button. Tap shaded inline code to copy ("Copied") for terminal pasting.
- **Maths**: LaTeX formulas. Commands (`$HOME`, `$(…)`) stay literal; system cards such as goal results show no formulas.
- **Diagrams**: mermaid pictures.
- **Images, audio, video, PDFs, web pages and files** inside the working folder appear in replies. Enlarge images, play audio/video, preview web pages in a script-free frame. Each file has preview/download/share/email/Telegram icons. Small visible files load automatically; large files need a tap with size shown. Data saver/cellular never auto-loads. Full-screen previews support PDF, docx, xlsx, CSV, Markdown, code and text; unsupported kinds such as PowerPoint offer download. On a computer, Space previews a selected card; Space/Esc closes. Left/right arrows or phone swipes move among files in the same reply, with position/total on the top bar; one finger pans a zoomed image instead. Downloads retain names (Chinese, spaces, emoji), with a browser-download confirmation; the iPhone Home Screen app opens the share sheet — choose Save to Files.
- Too-large/outside-folder files get a reason instead. Both the configured root (even after `cd` into a subfolder) and the current folder count. Scripts/source (`.sh`, `.py`, `.ps1`…) are text cards: preview/download, never run. A suspected key's notice gives its line and only its first two characters. Audio/video/images always send regardless of Chinese, underscores or long names. Credential files (`.env`, `.pem`, private keys) and text holding real keys use a phone secret-pickup card (Face ID), never ordinary attachment; if unavailable, the notice explains why and how to retrieve it. External image links never open automatically.

Tap a recognized short value in a reply—an email address, Agent ID, @handle, account ID or a domain such as example.com—to copy it; other links open normally, and holding reply text still selects it.

For a local image, write a complete `[label](absolute-path)` reference, optionally prefixed with `!`. Both forms accept absolute paths and `~/`. Receipt of the complete reference starts preparation while work continues; the slot shows progress/failure until the file card is ready. Path, type and secret checks still apply.

In an admitted live owner phone turn, ask the Agent to run `agentj file show PATH --label LABEL --json` as a standalone Bash command to attach to that page. No live owner turn, including a standalone desktop turn, means no outgoing message. `queued` is pending; later `FILE_SHOW_RESULT` says `attached_to_page` or `failure`, neither proves viewing/downloading. Isolated Linux processes/real Chromium passed with a synthetic image; physical phones, macOS, WSL and real Claude Code/Codex/OpenCode model sessions remain untested. No accepted Kimi/Qwen ACP integration; Windows requires WSL.

Absolute or `~/` PATHs must remain in the admitted working root. Failures: `broker_unavailable` — attachment service unreachable; `no_owner_session` — owner turn/context unconfirmed; `native_admission_missing` — no admission for this exact request; `native_admission_expired` — admission expired; `native_admission_ambiguous` — multiple valid matches. None attaches a file. If the current turn is still active, have the Agent run the attachment command on its own. If the turn has expired or cannot be verified, send a fresh message in the same session from your paired remote.

Ask in a private chat from your bound WeChat to receive the file back in that same chat. File requests from groups, forwarded messages and guests are refused. You can also ask from your paired remote to send a file to your bound WeChat. Use your paired remote to request a page attachment. Have the Agent run `agentj file send PATH --to wechat --json` as a standalone shell command. The command sends to the bound WeChat only, with no recipient, account or URL selector. The file must be inside the admitted work folder and pass existing type, no-symlink, digest and secret checks. If Codex saved the image in `~/.codex/generated_images` outside that folder, copy the image into the work folder first, then run the send command on the copy in a separate call. Send one file per command. Agent J checks it before upload and returns the reason if the type is unsupported or the file is too large. A size error gives the applicable limit. The usual limit is 25 MiB, with lower limits for some types. A Web App page can hold up to 24 attachments totalling 100 MiB. `queued` means the send is pending. Report the outcome from `FILE_SEND_RESULT` when available. Only `sent_to_wechat` with `platform_accepted:true` confirms WeChat accepted the file. Phone receipt remains unverified. If delivery is uncertain, check WeChat before trying again. Never retry automatically. A changed binding/context/owner execution stops sending; do not use this command to bypass a failed `file show`, approval or file check.

（Screenshot：A picture, a formula and highlighted code in a reply — https://agentj.app/docs/manual/rich.en.webp）
（Screenshot：Further down: a diagram, a file to download and a line about a file that was not sent — https://agentj.app/docs/manual/rich-more.en.webp）
### Search the chat

The magnifier and search shortcut search the page you are on: chat history in the conversation, cards in Workflows, Skills, Memory and Agent J, or the current text in Settings, a menu page or an open document.

The top-right magnifier beside Settings (`⌘K`/`Ctrl+K` on computers) opens a centred dark search card for messages, quotes, attachment names and replies together. Space-separated words must all appear; case, full-/half-width and Traditional/Simplified Chinese are equivalent.

Best-match order favours more hits, your messages, starts/first lines, whole phrases/exact matches, then recency; or choose "Newest". Results show sender, time and highlighted snippets. Phone-cached pages appear immediately; older pages from the Agent J host follow shortly.

Tap a result to close the card, open that page and flash it once. Reopen for the same results/scroll position. Up to 20 searches are kept as pages: swipe sideways or use `←`/`→`/`‹`/`›` on a computer; the top says "Search N of M: words". Stored only on this phone and encrypted like drafts, they clear with `/clear` or unpairing.

On the Agent J host: `agentj history search <words>`.

## Sending messages

- Type and tap send, or press Enter. Until the Agent has it, you can cancel the send.
- You can send while the Agent is busy (blue); messages wait their turn.
- **It works offline, too.** With no network, send as usual: the message is kept encrypted on this phone and the page
  says "Will send when you're back online". When the network returns, queued messages go out in order, never twice.
  Even if the Agent J host restarts, a message is never run twice: one it hadn't finished is marked on the phone with a line
  saying so — send it again yourself if you still need it.

（Screenshot：Two messages sent offline wait above the message box — https://agentj.app/docs/manual/offline-queue.en.webp）
- Type `/` at the start of the box to see the commands you can use; a few more letters filter the list. It also lists the current coding tool's own commands (Claude Code, Codex or OpenCode); a name Agent J also has shows once (Agent J's). All of them can be picked and typed: the ones marked “runs directly” go to that tool as typed (/init, /review); the ones marked “the Agent does it” change a setting or need the terminal screen (/config, /mcp), so Agent J hands your wish to the Agent, which carries it out through the usual confirmations and tells you how it went; the few grey ones (/exit, /login) show guidance instead of running directly; continue sign-in through AI login rescue on your phone. Switch tools and the list follows. A picked command (or a card or workflow picked with @) gets one space after it with the cursor behind it; the box keeps the focus until a message has really been sent.

### The message box: always one line, full screen for long text

- The message box is one line tall and never grows; with several lines you can scroll inside it, and the fifth button above it (full screen) shows how many lines there are (for example 5 lines). Shift+Enter adds a line, Enter sends.

- In a wide window on a computer, the cards and the message box widen with the window instead of stopping at a fixed width.

- For long text open the **full-screen editor**: tap the fifth button, press Ctrl+G, or on a phone swipe up on the message box. Dark background, light text, the whole screen to write in; when the phone's keyboard opens, the text and the buttons below it move up above the keyboard.

- In full screen: the top-left icon leaves (so do Esc, Ctrl+G again, a double tap on blank space — on words a double tap still selects — and pulling the bar at the top centre down; not far enough and it springs back), and the words go back to the message box as they are; the top-right icon clears everything, with 5 seconds to undo; the slash icon at the bottom left opens the command list and puts the one you pick at the cursor; Send is at the bottom right, or press ⌘/Ctrl+Enter. In full screen Enter only adds a line.

- Terminal habits work in both the box and full screen: Ctrl+A / E line start and end, Ctrl+U / K delete to the start or end, Ctrl+W delete the previous word, Ctrl+Y paste back what was deleted, Ctrl+D delete the next character, Ctrl+J new line (a \ at the end of the line, then Enter, does the same). In the box, Ctrl+S puts the draft aside (press again to bring it back) and Ctrl+R finds a message you sent that contains these words. All shortcuts: [Keyboard shortcuts](https://agentj.app/docs/shortcuts/).

### Sharing a Codex App session

While the Codex App holds a session, the phone follows its actual model from local records and shows read-only status. A native active-writer refusal leaves the message undelivered and never automatically starts another thread. Quit the Codex App completely, then resend to try continuing the same thread; switching to New chat or waiting for a reply does not guarantee release. Do not promise concurrent writes from separate clients, delete writer locks, inject the App’s private pipes or change permissions.

When the phone says another program is using the session, it says which one: an Agent J leftover background process is cleaned up automatically and your message goes on; the Codex inside the ChatGPT App, the Codex App or a `codex` in a terminal must be quit first; if Agent J cannot find out, it tells you so.

### Codex permissions: directly on the Agent J host by default

With Codex, as long as you never wrote `sandbox_mode` at the top of `~/.codex/config.toml`, Agent J lets it work like you do in your terminal: network, installs, files in your home folder. Agent J doesn't stop its tool calls; to forbid something, set `approval_policy = "never"` with a `sandbox_mode` yourself.

- If you set `sandbox_mode` yourself (for example `workspace-write`), it stays yours; anything beyond it is refused, and the notice says how to open it up.
- `sandbox_mode` must be at the top of the file (before the first `[ ]`). Appended at the end it usually lands inside the last `[ ]` table, where Codex ignores it. `/status` on the phone or `agentj doctor` on the Agent J host then says "written but not in effect". Just ask the Agent: it uses `agentj codex-sandbox`, which writes the right place; after an Agent J restart the same conversation follows the new setting at once.
- When continuing a Codex App session, that conversation's own permissions in the Codex App apply; if you never chose any there (still the default), the rule above applies. Refused because of permissions? Set this conversation to Full access in the Codex App, then resend from the phone.

## Attachments: files, photos, camera

（Screenshot：Attachments and a quote above the message box — https://agentj.app/docs/manual/attach.en.webp）
- Three buttons above the message box: file, photo library, camera. You can also paste an image, or drag files in on a
  computer browser.
- Hold "File" to paste the clipboard's text at the cursor. Into an empty box, text over 2,000 characters becomes a .txt attachment; if the box already has words, it goes in unless together they pass the single-message limit, and then only the pasted part becomes the attachment. Hold "Photos" to add the clipboard's image as an attachment. An iPhone may first show its own small paste bubble — tap it.
- Up to 10 attachments at a time, 200 MB each, of any file type. Recordings and videos are transcribed on the Agent J host and the Agent gets the original too. Pasted text follows the same rule: words already in the box → it goes in unless the total passes the single-message limit; an empty box → over 2,000 characters becomes an attachment.
- Attachments travel encrypted straight to the Agent J host, into the Agent's working folder, and other attachments are removed after 30 days. Originals of phone recordings and Telegram and WeChat voice messages are kept for 24 hours by default. Change this in Settings → Reading and voice → Voice original retention (0, 1, 6, 24, 72, 168 or 720 hours; 0 means no automatic cleanup).

## Voice: tap to lock, hold to talk and release to send

（Screenshot：Hold to talk: recording — https://agentj.app/docs/manual/voice.en.webp）
- Hold the microphone and speak; release to transcribe and send automatically. Long recordings send as attachments. To cancel, slide clearly off the button (about 80 px away, or up by more than a button's height) and let go there; a shaky hand or a small move does not cancel, and sliding back keeps recording.
- Tap or double-tap the microphone to lock recording. Wait half a second, then tap again to finish; review the words in the message box before sending. Keyboard m still releases to text and double-m still locks.
- Speech is transcribed on your own Agent J host by default. In Settings → Speech-to-text, you can instead choose a configured provider or your own endpoint. The host sends recordings to the service you select; we do not receive them.
- You can save an unauthenticated custom endpoint directly on your phone: enter its address and model, and leave the key name empty. For transcription that needs a key, ask your Agent to configure the endpoint, model, provider and key variable name on the host. Those bindings cannot be saved directly from phone Settings; the page explains that they are not saved and asks you to have the Agent configure them. Choose Open secret card to enter the key privately. Opening that card does not bind the transcription settings. Check a short recording after setup.
- When remote transcription succeeds, Agent J leaves the local model unloaded. Agent J can retry a temporary remote error once within the time limit. If the remote service remains unavailable, Agent J uses the installed local model for both short recordings and long voice attachments. The phone briefly shows a notice the first time local transcription succeeds during an outage. It disappears after a few seconds. Remote recovery is silent. If both routes fail, Agent J shows a transcription error and keeps the original recording attachment.
- Enter one speech hotword per line. Defaults include Agent J, Olares, Claude Code, Codex and OpenCode. Remote models receive these as a prompt; support depends on the model. Built-in SenseVoice has no native hotword prompting; your Agent can configure exact word replacements with `voice.asr.corrections`.
- The recording card shows whether this take becomes text or a voice attachment, with the current threshold. It follows the message box capacity, between 20 and 90 seconds. Longer recordings send as attachments and receive their transcript afterward.
- To have every reply read aloud, turn on auto-read in Settings.

When you send only a voice note, the computer's transcript comes back onto your message card once it is ready: folded, the card shows what you said; open, it sits under the voice attachment (it folds away, and a long press selects it). If transcription failed, the card says why. Every remote and your history show it too. The copy icon just left of expand / collapse at the card's bottom right copies the whole message in one tap (for a voice-only message: the transcript).

## ≡ All commands

（Screenshot：All commands — https://agentj.app/docs/manual/commands.en.webp）
≡ to the left of the message box opens all commands; tap one to run it:

| Command | What it does |
|---|---|
| `/compact` | Compact the context (writes the handover first, see above) |
| `/clear` | Clear the conversation (can be undone) |
| `/new` | Same as `/clear` (the name Codex uses) |
| `/model` | See which models you can switch to; `/model name` switches |
| `/context` | How much context is used |
| `/cost` | What this conversation cost |
| `/usage` | How much of your plan is used |
| `/status` | The current state |
| `/stop` | Interrupt the current turn |
| `/help` | List these commands |
| `/reset` | Reset connection: the same as Settings → Emergency repair → ① (below) |

The two commands in the "Friends" group are put into the message box when tapped; finish them and send:

| Command | What it does |
|---|---|
| `/my-agent-id` | the Agent J host answers with your Agent ID (tap the code block to copy it), the share link and an "Open my card" button; never goes to the AI, costs no tokens |
| `/add-friend ID [note]` | Add a friend: signed by this phone like "Add friend" on the friends page; a mistyped character is caught at once; without an ID it opens "Add friend" |

In the "Run now" group, the command to switch the AI coding tool (`/switch-harness`) goes to your main Agent with one tap; you can also type it in the message box, add "switch to Codex" after it and send it. It does not switch at once; it goes to your main Agent, which says which kind of tool it means, scans which ones the Agent J host has, tries each one's sign-in with a quick headless call and tells you which ones you can switch to. It switches only after you confirm. The remote disconnects for a few seconds and reconnects by itself, then the new tool introduces itself; if it does not come up, Agent J switches back by itself and tells you why. See [Switch AI coding tool](https://agentj.app/docs/switch-harness/).
Want commands of your own? Tap `/customize` in the list, or press and hold ≡: it sends the Agent a message from you asking to customize your slash commands; it lists the current ones, asks what to add, remove or change, and only switches the change on after it validates.

Before switching, the tool you use now writes the conversation's key points into a handoff file; the new tool reads it first, then carries on. If no handoff is written within three minutes, the switch continues with a redacted local excerpt of recent requests and replies. The phone says it is using an excerpt, which may be incomplete; the new tool checks any missing progress with you.

The menu also has the Agent's own skills. Other commands, such as changing settings, are for the
computer. See [Agent friends](https://agentj.app/docs/friends/).

The model and effort at the top, the model always with its version (such as Opus 5.5), as in the terminal's status line: tap to switch to the next one, hold to go back to the default. Taps only change the label: a half is switched once you leave it alone for 5 seconds (meanwhile it fades, with a thin line running out underneath); tapping back to the one in use sends nothing. Holding for the default and typing `/model name` take effect at once.

## Cards that need you

### Approval card (orange)

Read which task needs this step and what it will do, followed by the source channel, time and first two lines of the original message. Tap the source to open and highlight that message; the card folds away. Beyond the latest 500 messages, the verified initiator and task record remain. A missing initiator is clearly marked for investigation.

- Tap **Confirm with Touch ID** or **Confirm with Face ID** for an action requiring owner verification; ordinary cards keep their own confirmation method. Commands are folded under **Command details**, which can expand or open full screen. Approval covers only the exact operation and limits shown.
- Tap **I have a question** to leave the operation unexecuted and ask the main Agent for an explanation in chat. The background is blue while awaiting the reply, green afterwards. **Reopen for my approval** under the explanation or the heartbeat dot returns to the card; you still need to approve. Expired requests need revalidation and a new application, never revival of a denied or unknown-result operation.
- Tap **Deny** to invalidate the request and dismiss the card. The main Agent explains which step cannot proceed; for a suspicious source it helps investigate without automatically pausing a channel or changing credentials.
- Tap × on a command approval card to close that request so the Agent can continue independent steps. Where the host identifies a specific trigger, the card shows the command action or file involved. Press `Esc` to collapse the view while the request stays pending, and tap the heartbeat dot at the lower left of the reply card to reopen it. Other cards keep their Collapse button.
- Expiry means no approval. Collapsing, reading the original or asking a question never extends the deadline. Approval returns you to the latest message. Follow the deadline shown on the card.
- The Agent does the work you ask for directly, without a confirmation first; it tells you in advance only when a step really does need you to confirm. The Agent can first seal exact steps as a plan: the host accepts it at once, with no card. It covers only the listed steps, objects, recipients and limits: at most 12 steps for 600 seconds, each run once, ending with the task or authorization. If an object has changed, that step does not run and needs a new plan. Secret pickup and approval or pairing trust-root changes still verify each time. With the pickup card, a password or key appears only on the remote that completed owner verification, never on the initiating remote or in chat.

After a stop, expiry, task completion or a host restart, an old plan never resumes. Temporary-token reconciliation keeps only private metadata on the host, never token or authentication secrets; unknown creation or revocation results are not automatically retried. “Expired as requested” is not provider confirmation of revocation. Ask the Agent to check status with `agentj friends action-recovery`; it only lists records. To verify or revoke for real, send a new message naming the recorded official object; the host checks it and runs at once, with no card. Without an object ID, nothing is blindly created or deleted.

E-mail: mail only to yourself goes without a card. Mail to anyone else has a one-tap confirmation card. Each new recipient on the card has an unticked "Handle mail from them directly from now on (add to the allowlist)";
tick it and approve, and they join the allowlist — their mail to the Agent is handled directly; mail to them still asks you.

Computer Use follows the AI coding tool. Agent J's own operations, such as pairing, keep their own cards.

When a request is not approved, the card and the Agent say why (waited too long, the passkey check failed, no remote was online, emergency stop) and what to do next.

Agent J does not intercept any tool call, including payments, transfers, credential reads and deletions. In the session it serves, Agent J answers the AI coding tool's permission prompts with no card; the tool's questions and option dialogs reach your phone as given. Only Agent J's own commands have their own steps: secret pickup and entry, secret requests, pairing and binding ask for your fingerprint. Background, heartbeat, recovery, webhook and mail turns work the same way; friend and visitor sandboxes remain. To forbid something, set deny rules or the sandbox in your AI coding tool. When the Agent suspects a risky step may not be what you want, it may send `agentj verify-owner`: verify with your fingerprint in the paired Web App, and every bound owner channel gets a notice. See [Phone approvals](https://agentj.app/docs/phone/#confirm-tiers).

Open Agent J to check pending requests and follow the status and deadline on the card. Confirm once for the same call; a new operation needs its own confirmation. Identical command text does not carry approval forward. Do not repeat a denied or expired operation, or one whose result is unknown. See [When no remote is online](https://agentj.app/docs/phone/#no-remote-online).

（Screenshot：Collapsed: the heartbeat entry stays at the lower left of the reply — https://agentj.app/docs/manual/approval-later.en.webp）
### Question card (purple)

The Agent wants you to choose: tap an answer and confirm. If none fits, cancel the question and type your answer. The card works whichever Agent runs on the Agent J host — Claude Code, Codex, OpenCode, Kimi or Qwen (`agentj ask`): single or multiple choice, sometimes with a short preview under an option. Pick "Other (I'll type it in the chat)", or "OK, I'll answer in the chat" on an open question, then type your answer in the message box. If the card did not really appear, the Agent never says it did. The words under an option show two lines; tap "… More" to read the rest. The Agent keeps option names to about 24 letters (12 Chinese characters) and the words under them to 120 (60).

**When the model's safety check stops a message (Claude Code)**: no need to go to the computer. The first time, a question card asks what should happen from now on: switch to the fallback model and continue (and switch automatically next time), or stay on the current model; each choice says what it does. If you stay, the turn stops and your words go back into the phone's message box to edit or resend. After that, in a shared session a card offers four choices: continue this turn on the fallback model, retry this turn on the current model as is, "Edit and resend" (cancels the turn and puts your words back in the message box) or "New conversation" (cancels the turn; earlier context is dropped). In Agent J's own session you get a note saying how to go on.

### One-tap answers: the quickest way to reply

A reply sometimes ends with a few rounded buttons, such as "Dispatch" and "Not yet". One tap is the same as typing those words and tapping Send: the message goes out at once as yours, and the Agent carries on. The group then greys out and says "Replied: Dispatch"; each group can be tapped only once. It also greys out when you have already typed an answer, or tapped on another remote. Talking about something else in between does not close it: page back and tap, and it goes as a reply that quotes that message, so the Agent knows which question you answered. When one reply has several groups of buttons (each line or list item is a group), you answer each group on its own; tapping one does not affect the others.

Buttons or a card:

- **One-tap buttons**: the Agent only needs a quick decision, with a few options (2–4), and it is not urgent; the Agent does not stop to wait.
- **Question card (purple)**: the Agent must have your answer before it can go on, or it needs several choices, previews or your own words.
- **Approval card (orange)**: check its task source, then confirm, question or deny; complete owner verification when required.

**Buttons that do the job**: a reply can also carry a button with an action on it, such as "One-tap repair", "Fix the connection" or "Use dark". One tap runs it from your phone, with no trip to Settings and no extra confirmation; if the computer asks for verification, the fingerprint prompt opens right away. Progress and the result show on the button itself: how far it got, done, or why it failed (tap again to retry). The result stays for a day. In WeChat, email and Telegram it is shown as words: tap it in the phone web app, or reply as the text says.

Buttons appear only in the Agent's own words: anything that looks like one inside a quote block, in code, or in a system notice or scheduled-task result from the computer stays plain text and sends nothing.

A `#tag` in a reply (such as #release) opens Search chat history with every message that carries that tag.

### Admin-password card

When the Agent needs to run one command as administrator (installing a system package, say), this card shows first
what it's for, then the command and its effect. Type the Agent J host's admin password on the card. It travels encrypted and is used for that
one command; **the Agent never sees your password**.

（Screenshot：Admin-password card — https://agentj.app/docs/manual/sudo.en.webp）
The Agent J host can also remember it: tick **Remember it with Face ID (next time, just scan your face)** on the card once, and next time tap **Fill in the password with Face ID**. It is stored only in encrypted form on the Agent J host, and each device unlocks it with its own Face ID; on another device, tap **Use it on this device too** under Settings → Safety → **Agent J host login password**. What this protects against, and what it does not: [Agent J host login password](https://agentj.app/docs/web-terminal/#computer-password).

### Key card

When the Agent needs an API key, this card says which key, what for, and where it will be stored. Paste the key; it is
written straight there — **not into the chat, and the Agent never sees it**. We recommend the secret card for input and the pickup card for viewing after fingerprint verification. If you provide your own private key directly, the Agent uses it for the task you specify without asking you to delete or re-enter it. A key you send directly may remain in chat history.

（Screenshot：Key card — https://agentj.app/docs/manual/secret.en.webp）
Tapping save (or Enter) with nothing pasted just asks you to paste the key first — it never counts as a no. "Don't provide"
sits on its own line below and needs a second tap. The card stays valid for 10 minutes, even if the Agent's command is
interrupted meanwhile: submit as usual and it is saved.

### Getting your own keys or configs on the phone (pickup card)

To use something set up on the Agent J host on your phone — a proxy ss:// link, a config file with a password — just ask the
Agent ("send me the SS link"). Ordinary replies hide passwords, so the Agent sends a **secret pickup card** instead:

- The card stays hidden and shows only the name, purpose and size. Tap "View with Face ID"; only after that does the
  computer send the contents.
- Copy text with "Copy", save a file with "Download file". Tap "Done" when finished and it is cleared from the page
  (automatically after 2 minutes too); the chat keeps a single "picked up" line.
- It can be picked up once within 10 minutes; tap "Not needed" if you don't want it.
- If this device hasn't set up Face ID yet, tap "Set up Face ID" on the card first.
- The card goes only to your own paired phones. Telegram, groups and friends still can't get these secrets.

### Start card (long tasks)

When you ask for something that keeps running — "set up a weekly competitor brief" — your Agent checks what it can do and
puts everything that is yours to decide on **one start card**: what it will do, where it delivers, how often it runs and at
most five choices. Confirm and start confirms the brief and, when needed, turns the schedule on; Change something starts
nothing. No keys go on this card. See [Long tasks](https://agentj.app/docs/long-tasks/).

More in [Admin rights and keys from your phone](https://agentj.app/docs/phone-admin/).

### Messages from your automations

Your own scripts and timers can post a page to the phone with `agentj notify`. The page is titled "From your
automation:" plus the automation's name; its images and files open as file cards. Each automation is off until you allow it: an
unregistered one's messages are held and the phone shows a registration card — Allow registers it and sends them, Deny
deletes them. You can also turn it on in Settings under Automation messages, or run `agentj notify --allow <name>` on the computer. A long task your Agent makes decides this when it is created;
you can switch it in the same place; that page also has a master switch. Your Agent also gets a copy of each message
and handles it. It summarizes success as FYI, explains failures and the repair arranged, and tells you clearly if it needs you. Only noise may stay silent. Your Agent itself
can never post this way. See
[Long tasks](https://agentj.app/docs/long-tasks/).

### Automations on a schedule

For work that repeats every day or week, your Agent uses the Agent J host's own scheduler by default (a systemd timer on Linux, launchd on macOS, Task Scheduler on Windows); at the set time it starts your AI coding tool headless. You design it together and run it once by hand; once you say the report is right, later runs don't ask again. Stop everything doesn't pause the timers your Agent made: to pause one, ask your Agent to switch its timer off. `agentj tasks` keeps working. For Agent J scheduled tasks you already enabled, your phone shows one host approval card, "Agent J host · Move to the system scheduler", after an update: approve it once (no Face ID needed) and they all move, and any whose test run fails goes back as it was; tap "Deny" and nothing moves and the card stops coming by itself; `agentj tasks migrate` can still send one, at most one per 24 hours after a Deny. A moved task no longer asks for approvals on the phone; isolation stays, and Stop everything stops it. Once you edit the task it no longer runs until you move it again. On the phone's "Scheduled tasks" page a moved task has "Move back" and "Move again". See [Move existing scheduled tasks to the system scheduler](https://agentj.app/docs/long-tasks/#move-to-system-scheduler). See [Using it on the Agent J host](https://agentj.app/docs/computer/#system-scheduler).

### Automations that email other people

A webhook or an Agent J scheduled task that must email someone other than you needs one grant. Say who it may email in your own chat; the Agent runs `agentj automation grant` and you confirm one card with Face ID. Mail inside the grant then goes out with no card. Mail to anyone else is not sent, and the Agent tells you the command that extends the grant. Public mailbox domains and public suffixes on the built-in list (such as gmail.com and co.uk) only work as exact addresses; the list is not complete, so check the domain on the card. Changing the webhook's auth method, source IPs, delivery target or note, or the task definition, Stop everything or a new sending mailbox voids the grant; renaming alone does not. Settings → Safety → "Automation send grants" lists them; "Revoke" works at once. See [Webhooks](https://agentj.app/docs/webhooks/#send-grant).

## Stop everything

In Settings → Safety, tap "Emergency stop all Agents" and confirm: the current work stops at once, every pending approval is denied, batch
approvals are withdrawn and scheduled tasks pause. The screen turns grey with a banner on top until you resume.

With a shared Claude Code, a message it was already given but has not read yet is cancelled too: it shows **Stopped. This message was not carried out**. It does not run after you resume; send it again if you still want it. If it could not be held back, the page says that Claude Code read it and may have carried it out: check the result.

（Screenshot：Everything stopped — https://agentj.app/docs/manual/stopped.en.webp）
## Settings

For first-run setup, open Settings → Agent tools → First-run checklist. Do not depend on a banner above the chat: it is absent before setup starts or after the host or this device closes it. Complete supported choices and approvals on the phone; an item needing your presence at the host names its next step. See [First-run checklist](https://agentj.app/docs/first-run/).

Isolation is off on new hosts (Olares: on); upgrades keep your setting. Changing it (Safety → Run in an isolated environment) needs this remote's passkey. Agent J reloads and shows one of five results: in effect for the main Agent (running tasks keep their setting), from the next message, Agent J sessions only, paused, or not isolated this run.

（Screenshot：Settings — https://agentj.app/docs/manual/settings.en.webp）
The gear in the top-right corner opens Settings, full screen (on a computer browser: `s`, or `⌘,` / `Ctrl+,`; Esc
closes it). It is the only menu: Agent & remotes (the Agent's name, Remotes, Face ID, unpairing); Emergency repair (below); Agent tools (Models & API keys,
Memory — rules the Agent keeps, you can delete them —, Activity — what it did recently and who approved what —, Schedules,
Friends, Bots, the first-run checklist); language and appearance; reply text size, send sound volume, auto-read, wake word;
lock-screen alerts; Channels (re-pair Telegram, Email, Contacts — your friends' e-mails and phones, one tap onto the e-mail allowlist — and My contact details); safety options (high-risk warnings, session mode, isolation, Docker, automation send grants); the web app (how updates happen, upgrade Agent J on the Agent J host,
versions, update and reload, Add to Home Screen, keyboard shortcuts); account (with the Daily AI News email switch), help, and the security, privacy and terms
pages. The phone must be connected to the Agent J host to change settings.

Message box buttons (under language and appearance): the five buttons above the message box (File, Photos, Camera, the mic and Expand full screen) can go in any order — put the mic on the far left, say, to talk with the phone in your left hand. On a phone, hold a button for a moment, then drag it; or tap one, then tap where it should go. On a computer, drag it with the mouse, or focus it and press ← →. The new order shows at once and follows you to every remote; when the Agent J on the Agent J host is too old for that, it is saved on this device only. Restore default puts back the usual order. The Agent can change it for you too: `agentj config set ui.composer_buttons '["mic","file","image","camera","full"]'`.

Every menu — Settings and the pages it opens, ≡ All commands, keyboard shortcuts, silent history, "How safe is this web app?" — is a full-screen dark page with the same header, icons and buttons. The back arrow at the top left does what Esc does: one level up, so a page opened from Settings returns to Settings. Confirmations and risky actions still ask in a centred card.

### Emergency repair

Settings → Emergency repair is the second item. For no replies, follow the five-step phone-only section above. For a grey or offline phone, use the steps below:

- **① Reset connection**: tap this first. It reconnects, finds your conversation again, starts a new conversation if it has to, and as a last step restarts Agent J on the Agent J host; it stops at the first step that works and shows each one. A green card saying "Fixed. You can go back to the chat." means done. If it started a new conversation, the earlier one is kept: ask the Agent in the chat to bring it back. `/reset` in ≡ does the same.
- **② Ask Agent J Father for remote help**: when ① didn't help. the Agent J host checks itself, removes private details on the Agent J host and sends the report to Agent J Father; you get a ticket number. Support can only suggest a few fixed repairs, and the card shows each one the Agent J host runs. Nothing goes out until you tap.
- **③ AI account signed out**: for a Claude / Codex login that expired; it opens AI login rescue (next section).

When Agent J on the Agent J host stops answering, a small rescue helper there answers instead: a banner says "Agent J on the Agent J host isn't responding · rescue helper online", and ① and ② still work. If the host stays unreachable, open [the support chat](https://support.agentj.app) on your phone. See [Phone grey or disconnected?](https://agentj.app/docs/reconnect/).

Under Emergency repair, Terminal Commands offers fixed terminal checks with Run. The read-only health check (`doctor --read-only`) uses the paired device signature and needs no Face ID, including on a large screen. Status, service status, rescue status, update check and reconnect still require passkey verification; a large screen without it asks you to confirm on your phone. Older Agent J hosts may still require Face ID for checks. Output is masked on the Agent J host, shown below as text and recorded in the operation log. Tap × to close the result.

**Take over the stuck session** (in **Emergency repair**): for an AI that keeps answering and ignores Stop. It interrupts the turn, restarts the AI background program Agent J uses if it is still busy after 10 seconds, and reconnects the same conversation; nothing is lost.

**Official remote assist: built, not open yet.** It does not show on the phone until it opens. Then, under ② in **Emergency repair**, you allow 15, 30 or 60 minutes with Face ID. Agent J support can only send task text to your Agent, which follows its usual rules with no extra permissions. **Watch live** shows every task and reply; **Take back** stops it at once. Only your Agent's replies to those tasks go to support, with password- or key-like text held back. Logged on the Agent J host for 30 days: `agentj assist status`, `agentj assist log`, `agentj assist revoke`.

### Web terminal

**Olares app:** **Open web terminal** on setup, or **Open Olares web terminal** in Settings → Safety, opens a new tab authenticated by Olares. It uses the Agent J app’s user, home and configuration. Check with `agentj status` or `agentj tasks list --json`. Olares supplies its own terminal, without Agent J’s masking, operation log or command confirmation; no extra Agent J Face ID or terminal enable step. Do not print credentials or full process command lines. [Olares details](https://agentj.app/docs/web-terminal/#olares).

**Ordinary Linux, macOS and WSL hosts:** open the avatar-menu terminal card or Settings → Safety → Web terminal. Pair and set up a passkey first. Access is off until you enable it with a passkey and Agent J host login password, or `agentj terminal enable` and its confirmation card at the host. Every open verifies you; default 15 minutes, maximum 60. Type at the terminal cursor, without a separate command box. Tap the terminal on phones/tablets to open the keyboard; the common-key row supplements Tab, arrows and Ctrl+C/D/Z. `vim`, `top` and interactive programs work. Keyboard and rotation resize the terminal; shell startup files are not read. Older hosts ask for an upgrade; component failure closes, without line-mode fallback.

In the main Agent’s reply, a single-line shell command shows ▶ when the line immediately above it says to run it on the Agent J host. Tap ▶ and follow the prompt. Commands that need approval show a confirmation card. Commands for another computer, commands with no stated destination, and commands in friend messages, forwards or quotations offer Copy only. [`!` chat commands](https://agentj.app/docs/web-terminal/#bang) instead run one line; their output, and output the Agent reads, is masked where possible and sent to your AI model provider. Full-screen displays are not handed directly to the Agent.

Five minutes without input/output, 60 seconds hidden, expiry, Stop everything or revoked access closes the terminal. A disconnection allows 30 seconds for the same device’s fresh passkey check; process and original expiry stay unchanged. ✕ collapses; **End** closes; Esc at the terminal goes to the program.

On the original remote, choose **Verify and resume terminal** and use your passkey to return to the same process. The page shows the remaining time. Unsubmitted input on the old connection can require a new terminal. Choose **Verify and open again** while you still have access. If temporary access expired, choose **Prepare an access request**, review the draft in chat and send it for the owner to approve.

**Operation log recording** links to [what is recorded](https://agentj.app/docs/web-terminal-log/): masked output and resize, no separate keystrokes; legacy line mode also logs commands. Logs stay on the host for 30 days; no camera, recording or automatic upload. Masking misses unusual secret formats/encodings, and end-to-end encryption cannot stop programs displaying secrets to your own device. Do not print or forward credentials. [Password storage](https://agentj.app/docs/web-terminal/#computer-password) · [authorization and limits](https://agentj.app/docs/web-terminal/).

### Models & API keys

Saved Agents Relay keys do not switch the primary model or official login, prove provider connectivity, or establish that background dispatch is available. We recommend the secret card.

"Models & API keys" in Settings keeps the model picker at the top and two sections below it. "Base models" shows one dashed card per provider (Anthropic, OpenAI, Volcano Ark, Alibaba Bailian, Kimi, DeepSeek and more), each key tagged Subscription, Pay-as-you-go or Sign-in; "Third-party API keys" lists the other keys on the Agent J host (ElevenLabs, for example). A row shows only the name and "Not set" or a mask (at most the last 4 characters) — the key itself is never shown on the page. The icons on the right are Copy, Edit and Delete; an empty row only has Add, and "Add" at the bottom lets you name a new key first. Copy, entering a new value, Edit and Delete require in-person passkey verification first, and Delete asks once more; Copy puts the value straight on the clipboard. Edit and Add open the key card; storing a new value or replacement requires in-person verification, and the Agent never sees what you type. Every copy, delete and edit is written to the audit log — the name, never the key. Keys already on the Agent J host are listed too: the systemd user environment, `~/.config/environment.d/`, and any .env file you list in `api_keys.extra_env_files` (none by default; just tell the Agent which file to add). Those rows say "Already on this computer · from X" with at most the last 4 characters; Tapping "Move into Agent J" copies the key into Agent J's own key file on the Agent J host, and from then on that copy counts — the old source stays unless you tick the box to comment its line out. Symlinks, other users' folders and files others can change are never read; the bottom of the page lists the places checked and any skipped. The Claude and Codex sign-in rows say which login is really in use: a subscription token (`CLAUDE_CODE_OAUTH_TOKEN`) wins over the account sign-in in `~/.claude/.credentials.json`. After installing, fill your keys in here and you can leave the terminal.

### AI login rescue and renewing before expiry

Rescue stays in Settings and brings a new authorization card into view. The Claude code card includes Open the authorize link, Copy, time left and the round number; after folding it, use Open the code card on the rescue page. The Codex device card shows both its link and code. Authorization opens in a new tab; return here afterward to follow waiting, saved and testing, then passed or failed. Opening the page tests the current login again and shows the check time, with Check now available. While open, the page detects credentials replaced elsewhere and checks again; old conclusions are hidden during checking.

When the Agent J host's Claude Code / Codex login expires, the Agent cannot reply. Open Settings → Emergency repair → ③ AI account signed out → AI login rescue and sign in
again from the phone, without going back to the Agent J host: Codex shows a link and a device code; Claude Code shows an
authorize link, and its code goes only into the secret card.

With a long-lived Claude token, Agent J writes down the day it stored the token and counts one year from it. The section
shows how many days the Claude login has left. On day 7, 3 and 1 before the expiry you get one reminder each: a note in the
chat, a push, and a red banner at the top of the chat. Tap the banner (or Renew now in the section) → passkey → open the authorize link
in the phone's browser and approve → paste the code into the secret card. The new token replaces the old one as soon as a
few-second live check passes, and a new one-year countdown starts; if the check fails, the old one stays and you approve
again. The authorize link lasts 10 minutes (the page counts down); when it expires or the code does not work, the Agent J host
opens a new link by itself (up to 3 rounds). The link goes only to paired phones, never to Telegram.

Subscription /login and Codex's ChatGPT sign-in renew themselves, and provider keys usually do not expire, so they have no
fixed date. Once a day the Agent J host sends each signed-in AI one very short, tool-free test message. If the login no longer
works (for example you signed out of all devices on the web), you are told at once to rescue it; running out of balance or
hitting a rate limit never asks you to sign in again.

**Sign in again under the reply**: when a reply says the AI is signed out, expired or needs device confirmation, **Sign in again** appears under it (so does a `/login` in the reply). Tap it, confirm with Face ID and approve on the authorization page: for Claude Code paste the code into **Paste the authorisation code**, for Codex enter its code on that page. It counts as signed in only once a test message in your current conversation gets a reply. OpenCode: **Other ways to sign in**.

### Backup AI accounts {#accounts}

Open Settings → "Agent tools" → "Backup AI accounts" to manage the backup accounts Claude Code and Codex switch to automatically when quota runs out. The primary account is read-only and shows the same configuration as Models & API keys; follow its link there to change it. Add or manage only backup accounts here, without entering the primary account again. Previously saved accounts remain visible with their existing data.

- Tap "Add backup account", give it a name (1–24 characters, up to 8 per tool), confirm with your passkey, then sign in on the phone as usual: Claude Code sends an authorize link and its code goes into the key card; Codex shows a link and a one-time code. The new backup account is saved separately and never replaces an existing one. You do not need to enter the primary account again.
- Tap "Make current" to switch, no Face ID needed: the main Agent uses the new account from its next message and continues the same conversation. Background tasks already running finish on the old account; tasks started after that use the new one.
- Or just say “switch to my Claude backup account” in the chat. At the Agent J host, `agentj account list` shows the accounts and `agentj account use claude Backup` switches; to add one, run `agentj account add claude Backup` in your own terminal.
- Quota is kept per account: the account in use shows its live reading, the others the last one read.
- The account in use can't be deleted; switch to another first. Deleting asks on a confirmation card and also removes that account's saved login.
- Claude Code can give priority to `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or `apiKeyHelper`. If you hit an API credit or billing limit, run `agentj doctor` on the host to see the credential name and source. To use your subscription, disable the API credential at its source, sign in with your subscription account, and restart the Agent J service or shared session. The 5-hour subscription window and API credits are tracked separately.
- Use the sign-in flow to keep the token out of chat history.

## Remotes

At the bottom of Settings, "Download Agent J Brand Kit" opens the [official Brand Kit](https://agentj.app/docs/robots/#brand-kit) on the
website in a new tab: the main logo and the 16 robots as transparent PNGs (256, 512 or 1024 pixels; 512 is recommended),
ready to use as the avatar of your Telegram bot, your email or any other bot.

（Screenshot：Remotes — https://agentj.app/docs/manual/remotes.en.webp）
Settings → Remotes is its own page: how many of the 10 remotes are in use, every paired phone or browser (online or not,
when paired and last used, how it was added; this one marked "This one"), Rename and Unbind on each row (unbinding another remote takes Face ID on the remote in your hand), and "Add a remote":
a one-time QR / link for 5 minutes. Compare the six digits shown on the new device and the paired remote’s confirmation card, then approve on a paired remote.

All remotes are equal. If a phone is lost, unbind it from any other remote (Face ID on the remote in your hand): cards waiting for it are refused at once, and your Same owner hosts stop accepting its signatures. If neither Agent J host had a remote with a passkey when you paired Same owner, the older confirmation still applies (remote signature only, no Face ID / Touch ID, no list of remotes); set a passkey on any remote and pair again. See [Same owner](https://agentj.app/docs/same-owner/).

The scan icon at the top right (or holding the camera button) reads QR codes: a new device's pairing code adds it as a remote (both screens show the same 6 digits; tap "They match — add it" only if they do); any other code goes into the message field as text, never opened or sent by itself. A new device needs no computer: open [https://m.agentj.app/](https://m.agentj.app/) and the code at the top is for a paired phone to scan. The "Web app" tag now lives in Settings → "How safe is this web app?".

## Keyboard shortcuts

（Screenshot：Keyboard shortcuts — https://agentj.app/docs/manual/keys.en.webp）
On a computer browser or a tablet with a keyboard, press `?` for the full list (it is in Settings too); to find one, tap the magnifier at its top right or press `/` and type a word. Every tap, hold and swipe with its key: [Keyboard shortcuts and gestures](https://agentj.app/docs/shortcuts/). The ones you will use most:

| Key | What it does |
|---|---|
| `Alt+Shift+J` · `j` · `←` | Previous page (older) |
| `k` · `→` | Next page (newer) |
| `Alt+Shift+G` · `g` | Jump to the newest page |
| `G` | Jump to the earliest page (older ones are fetched from the computer) |
| `u` | Jump to the first unread reply (read status syncs across your remotes), then page forward |
| `o` · `↑` · `↓` | Expand / fold the message (↑ expands, ↓ folds; with nothing to toggle ↑ ↓ scroll the page) |
| `f` | Read this reply full screen |
| `Alt+Shift+Y` · `y` | Copy the whole reply |
| `Alt+Shift+A` · `r` | Reply to this one (the quote shows above the message box, focus stays in it; Esc cancels); Alt+Shift+A also works while typing |
| `Alt+Shift+O` · `s` · `⌘+,` / `Ctrl+,` | Open Settings |
| `Alt+Shift+K` · `⌘+K` / `Ctrl+K` | Search the page you are on: the chat history in the chat, the cards on Workflows / Skills / Memory / Agent J, the text of Settings, a menu page or an open document (inside the message box Ctrl+K still deletes to the end); press again to clear and close |
| `i` · `Esc` | Into the message box; Esc in it leaves (the draft stays) |
| `/` | Commands: / outside the message box jumps in with / typed and the command menu open; not while a dialog or Settings is open |
| `a` | Pick a file for the Agent |
| `p` | Pick pictures from the photo library |
| `c` | Take a photo |
| hold `m` | Hold to talk, release to send (slide out to cancel); keyboard m still releases to text |
| `Esc` `Esc` | Esc twice outside the message box clears text and attachments (✕ clears the text only, with undo). Esc never interrupts the Agent; to stop the current task, use the Stop button or send /stop |
| `⌘+Enter` / `Ctrl+Enter` | Approve, the same as tapping Approve (identity checks as usual); the card wins over the message box |

## Pairing and Face ID

**Start on any device by opening [https://m.agentj.app/](https://m.agentj.app/) in its browser.** The unpaired page displays a QR code. Scan it with another paired, connected remote, compare the six digits on both screens and confirm. The new device joins the conversation without visiting the host, and does not need a camera or Face ID. If its browser cannot generate this code, use scanning or a pasted link below.

For your first remote, run `agentj pair` on the host. Scan the host's code using the scanner inside the new device's page, then enter the six digits and remote pairing password at the host's prompt. Without a camera, run `agentj pair --link`, copy its pairing link into the new device's link box and start pairing. An online host linked to your account can also add a remote from the account page. See [Using your phone](https://agentj.app/docs/phone/) for the full steps.

An existing remote can also generate a code or copy a link from Remotes in Settings. Have the new device scan or paste it, compare the match codes and approve on a paired remote's confirmation card.

> **Screenshots pending:** the previous pairing images omit the new-device QR code and comparison on both screens. They are not shown as examples of the current interface; follow these steps and the live page.

### Pairing links and reconnecting

A pairing link is a key: it works once and expires after five minutes. Never send it through chat, a group or email, or give it to an AI. On iPhone, add the page to your Home Screen first, then scan or paste inside that icon. Opening the link with the system camera pairs a separate Safari page.

Opening the same browser or Home Screen icon normally reconnects automatically, with rotating renewal credentials where available. Recovery is not guaranteed after clearing website data or credentials, expiry, or unpairing on the host. See [Reconnecting](https://agentj.app/docs/reconnect/) and [Privacy](https://agentj.app/docs/privacy/).

After pairing, you can give this remote a passkey that uses its own unlock: Face ID on iPhone, Touch ID on a Mac, fingerprint or face unlock on Android, Windows Hello on Windows. Each remote sets up its own: "Settings" → "Agent & remotes" shows this one's state, such as "This device's Face ID: set up" or "This device's Face ID: not set" (Android, Mac and Windows name their own unlock, such as "This device's Touch ID: set up"); tap "Set up here" if it is not set. If your Agent J host already has this remote's key on record (one set up before an upgrade counts too), it simply says "This device's Face ID: set up"; if it says "This device's Face ID: not confirmed", tap "Confirm with Face ID" once — no other remote needed; when no other remote can approve, approve in a terminal on the Agent J host with `agentj faceid approve <code>`. "Remotes" shows the state of every remote too. If this remote uses a passkey from another device, you are told before you confirm that the system will ask you to scan with your phone; once it has its own, it confirms directly. When a check does not finish, the card says why and offers "Try again" and "Set up here (approve elsewhere)". When it says "set up", it also offers "Test it" (one check, nothing changes) and "Set up again" (a new key without unpairing). If the page goes to the background and the connection drops while you verify, it shows "Handing it in…" and sends the result once the Agent J host is connected again.

 When the pairing page offers Face ID reconnect, verifying restores the existing device slot without a new scan or host approval. A passkey synced to another device can replace the original device's slot. Unpairing on the host invalidates this route.

### Remotes without Face ID or passkeys

A device without passkey support, or without a saved passkey, can pair by scanning, displaying its code or pasting a link. It can read conversations, send messages and attachments, use voice, approve ordinary operations with its signing key and manage remotes. This reduced capability does not make it read-only.

It cannot reconnect using a passkey or complete operations that explicitly require one: picking up a secret, copying or deleting API keys, or other operations that reveal a real secret. Use a remote with a saved passkey, or set one up on a supported device. Administrator authorization and secret-entry cards still work as their prompts allow; a device that already has a passkey must verify its user for those cards and cannot skip verification to fall back.

A browser that also lacks signing support cannot approve operations or send controls that require signatures. The page asks you to update your browser and pair again. Ordinary signatures and passkeys are separate capabilities.

### Set up Face ID: approved by another remote

Each remote has its own Face ID or fingerprint key. Set it up under "Settings" → "Agent & remotes" → "Set up Face ID": if no other remote of this Agent has Face ID yet, this one sets it up directly; otherwise another one approves. This remote shows a six-digit matching code, your other online remotes with Face ID get a confirmation card, and if the numbers match you tap "Approve (Face ID)" there, then "Save" back here. After reinstalling the system or clearing the browser's data, set it up the same way; the new key replaces the old one. If this was the only remote with Face ID and its key is gone, unpair it on the host and pair it again first. Details: [Using your phone](https://agentj.app/docs/phone/#face-id-approval).

### Move this seat to another Agent J host

When you change computers, tap "Move this seat to another Agent J host" in "Settings" → "Agent & remotes", read what happens, tap "Continue" and confirm with this remote's Face ID. The remote shows the whole installation prompt for the new host (the code hidden); tap "Copy" and paste it into an AI tool on the new computer. Once the new host binds with the code, the seat moves and your remotes follow on their own; if one doesn't, tap "Scan to pair the new host". The transfer code is valid for 24 hours and works once; until the new host uses it you can tap "Revoke". The old host must be online; on the old host you can also run `agentj seat transfer` in the terminal. Details: [Move a seat from a remote](https://agentj.app/docs/account/#move-from-remote).

## Things one sentence does

Agent J is the only Agent you deal with, so most things are a sentence, not a button:

- "Pick up where we left off yesterday", "Did that report get finished?": it searches the Agent J host's history and
  continues.
- "Redo that", "Say it differently": it redoes the last answer another way.
- "Open the xx project": it finds that project in your work folder.
- "Compact": handover first, then compaction.
- "Switch to Codex", "back to Claude Code": switches the AI coding tool — checked first, switched only if it works. See [Switch AI coding tool](https://agentj.app/docs/switch-harness/).
- "I want to report a problem": it asks what you want to report; once you provide the content, it redacts, sends and gives you the ticket ID. Agent-initiated reports need your agreement on the draft first.
- "Send my card to Kai", "What did Kai say lately?": it manages your Agent friends, see [Agent friends](https://agentj.app/docs/friends/).
- On long jobs it sends you a one-line progress note now and then.


- "Set up a weekly competitor brief" and other recurring work: it checks its capabilities and sends one start card for
  you to confirm, see [Long tasks](https://agentj.app/docs/long-tasks/).
- "What can you do": a capability page opens on your phone — what is ready and what needs setup.
- Want the Daily AI News email every morning: say so and it runs `agentj news on` (the same switch as in Settings, see [Daily AI News](https://agentj.app/docs/account/#daily-ai-news)). The email goes to your own address; with no email yet, it asks you for one first and confirms it with the 6-digit code from the email.

Silent turns do not take up chat pages. Open ≡ → View silent history to read them. Esc or the backdrop closes the read-only panel; /clear clears it too.

## Add a remote for another computer

Once the target Agent J host is installed, account-bound and online, find its seat card on your account page and choose Add a remote. Confirm it's you, then scan with the phone. The account page automatically shows the waiting remote, six-digit code and Approve; compare and approve. When also required by the host, the pairing password is a fresh sealed proof for that exact device and handshake; the target Agent J host's terminal isn't needed. Each start and approval requires its own passkey confirmation (choose Use a phone or tablet if needed). A pairing password is an additional host check and cannot replace account passkey confirmation; the QR expires after five minutes and adds one device. Pending devices can also be reviewed and approved on the seat card. Under More on the seat card, See what the Agent J host is waiting on you for is only for two cases: resuming after Stop everything, or enabling a scheduled task the Agent created. It has nothing to do with seats or billing; an unpaid bill never stops the tasks on the Agent J host.

Account-page pairing is on by default. The target Agent J host’s owner can disable it with `agentj remote-pair off`. Offline hosts are never queued; turn them on and try again. Older hosts must run `agentj update apply` or update from a paired phone. Devices record “Added from account page” and other remotes receive a notice.

This route trusts the signing control plane. Pairing material is encrypted to an ephemeral browser key and its plaintext is never stored by the backend; compromise of the signing service could still add a device. The remote pairing password is stored only on that computer, as a hash. When you type it on the account page, the browser first encrypts it to a one-time public key that computer just handed out; only that computer can open and check it. Our servers pass on ciphertext they can't read and keep nothing. Five wrong tries in a row lock it on that computer for a while.


For Codex failures, follow the phone guidance: tap the top model name to replace an account-unsupported model (temporarily disabled until an account refresh); check your proxy/VPN for ChatGPT connection failures; open Settings → Emergency repair → AI login rescue → Codex on your phone when login expires, then follow the device-code card. Use Web Terminal on the paired page for diagnostic commands; you do not need to return to the host or put credentials in chat. Redacted native errors remain under Details.

**Still limited after a Codex plan upgrade?** For an explicit quota refusal before a request was accepted, Agent J refreshes the current login, checks again and retries at most once. Accepted requests, existing output and uncertain tool execution are never replayed automatically. If the limit remains, send “I upgraded” from your phone or open AI login rescue → Codex and follow the device-code card. Revalidate the current account, or explicitly choose another account and send a new message. A successful refresh or login does not prove a plan upgrade; the provider’s actual result decides.


### Shared Codex model and provider (0.16.4a1)
For a phone turn, an explicit `agent.model` / `agent.effort` or the latest phone selection is sent as `turn/start.model` / `effort`. Without an explicit phone choice, Codex keeps the thread choice. A desktop turn uses the desktop actor’s own last explicit selection; Agent J only observes it. The top bar shows the active actor’s model, not a promise that a queued phone choice is already running. Selecting Default sends the current native defaults once.

Agent J reads effective native `model_provider` from Codex `config/read` and names it as `thread/resume.modelProvider` when the phone resumes an existing thread. It never copies provider keys or rewrites your Codex configuration. If a different program holds the writer, the phone stays read-only and identifies the program/PID when known. Quit that program before retrying.

For older Agent J versions that keep an old model/provider, start a new Codex conversation in the same folder using your current native defaults, then let Agent J follow the new conversation (clear any explicitly selected old shared thread). Or switch Agent J to an independent session. A new conversation has separate history. We recommend the secret card. Keys you supply directly are used as requested.


Shared Claude makes the phone-message setting Claude Code really uses in the work folder accept (organization policy > the folder's private `.claude/settings.local.json` > its `.claude/settings.json` > `~/.claude/settings.json`), at selection, startup and upgrade, backing up the file first; the phone is told once. A hold in user or private local settings is changed where it is; a hold in the shared project file is overridden from the private local layer. Organization policy, `refuse` and an explicit `agentj config claude-inbound off` are only reported. Enabled: phone messages no longer need individual confirmation on the Agent J host; to disable, run `agentj config claude-inbound off`. A session started before the change needs /clear or a new session. Only Claude Code is affected; Codex/OpenCode have no equivalent mechanism. When a message is not acknowledged, the phone names the reason (organization policy, project settings, turned off, needs /clear, computer busy); check the Agent J host before resending. The phone's model/quota bars (`agentj config claude-statusline`) are turned on at the same moment unless the owner turned them off, chained at the status-line layer in effect; `agentj doctor` reports a layer that hides them.

Shared mode: Claude `/clear` and `/compact` wait for the current desktop turn and confirm native hook receipts. A successful clear archives phone pages and starts at zero, including clears typed on the desktop. Context uses only new-session/post-compaction measurements; pending readings show “—”, never the previous value. A timeout reports an unconfirmed change; check the desktop before retrying. Shared Claude has no native undo-clear button: history remains archived locally; use desktop `/resume` to restore a conversation. Independent mode retains undo. Attached Codex clears from the phone with `/clear`: the next phone message opens a new Codex conversation, the phone archives its earlier pages as usual, and Undo clear works until that message is sent. Once the new conversation is open, keep chatting on your phone; no extra action is needed. An optional continuation section at the bottom of the clear-success card stays collapsed by default; no second message is sent. Expand it to copy a command only if you want to continue the same conversation in a terminal or the matching app on the Agent J host. The command follows your current AI tool, Claude Code, Codex or OpenCode; it is hidden when no resume command is available. While the desktop Codex is mid-answer nothing is cleared; clear again when it finishes. Attached OpenCode supports `/compact`; use desktop `/new` and select the new session to clear. Agent J's own Claude PTY accepts controls directly; an existing terminal requires an exact-session Herdr input route, otherwise the phone explains the reason and native command. Shared `/context`, `/usage`, `/status` and `/model` without an argument read measured data; unavailable values show “—”.

The 5h line remains visible at 1%; 0% has a start marker. No text beside it means no reported measurement. Expanding the input card reduces the reply reading area while keeping the action row and composer fixed; long inputs and replies scroll within their cards.

## Shared sessions

New installs use an independent session: Agent J starts its own and leaves your terminal tools alone. Asking an Agent to "take over Agent J" needs no change here. Sharing the session you already have open is an advanced option: Settings → Session mode, or `agentj config set agent.session_mode shared` (back: `… independent`).

When you enter or switch to a shared Claude Code, Codex or OpenCode session, the phone shows a one-time notice that fades after 3.5 seconds. Refreshing or reconnecting to the same session does not repeat it. Read-only conflicts, failed sends and requests that need your action remain visible.

Which session the phone talks to: by default the Claude Code session open in your work folder. If several are open there, run `agentj agent claude` on the Agent J host: it lists them with their names and first messages and lets you pick one. Nothing changes on the phone.


The pairing page offers browser and storage guidance. Use a regular Safari / Chrome window, add to Home Screen and pair from that same icon. The menu retains Set up Face ID after Later; Copy page link excludes the one-use pairing secret.


## Sharing screenshots

See [Android sharing and the iPhone clipboard Shortcut](https://agentj.app/docs/share-screenshot/). Shared content enters the composer; add a note before sending.

## Updating the phone page

Upgrade Agent J installed from Olares Market in Market → Manage → Updates. The phone’s `/update` and `agentj update apply` direct you to Market; do not reinstall Agent J or install systemd inside the app. A separate installation directly on the Olares host’s Ubuntu keeps the ordinary host upgrade flow.

Host and page updates are checked separately. In other cases, when a newer web version is detected, a square opens in the middle of the screen: **Server upgraded**. Tap **Refresh** to use the new version; **Later**, ESC or a tap outside closes it, and you can still tap the top-right gear (Settings) → **Web app → Update and reload** later. When the host and page server both have the same newer version, the page reloads after ten seconds without input, preserving the draft; recording and unsubmitted card actions block it. Otherwise only offer a refresh. Keyboard: `Alt+Shift+U` upgrades the host (phone confirmation unchanged); `Alt+Shift+R` updates and reloads the page.

**Still grey after an upgrade?** Read the message first. If it says “Claude session is disconnected” or that the shared Claude session is missing or matches multiple sessions, tap **Repair** on the page. If an older page has no Repair button, or repair still fails, open **Settings → Safety → Session mode**, choose **Independent session** on the left, and wait for the setting to save. Then open **Settings → Emergency repair → Restart service**. If Claude sign-in is missing, first use **AI login rescue → Claude → Sign in again (recommended)** on the same page, follow the sign-in prompts, and retry. Once connected, send “Hello” and check for a new AI reply. Old chats remain, but a new session may not carry their context. Use your paired page; you do not need access to the host or a terminal. If the page says the host is offline, follow the disconnection steps below. An online host does not prove Claude is attached. To refresh the web app, open the top-right gear → **Web app → Update and reload**; older pages may show only a circular-arrow icon below the version.


When a daily, weekly or monthly model allowance runs out, the phone tells you to wait for its reset or upgrade your plan with the model provider. A temporary rate limit still asks you to retry later. Provider error details are never displayed.

If shared Claude completes a reply while your phone is disconnected, reconnecting updates its existing input page. Reloading first fetches the current computer history before claiming that a message is still waiting. `/update` receipts use the current language setting, including changes made while Agent J is running. `agentj doctor` includes the websockets version for troubleshooting.

Short network blips are repaired quietly: when the phone's connection drops it is usually back within a second. The status dot next to the logo turns grey at once; the page only turns grey with "Connection lost. Retrying in N s…" after about 5 seconds, and a dialog opens in the middle of the screen after 10 seconds. A busy computer that answers late is not treated as a disconnect. If your Telegram channel can't reach Telegram three times in a row (or for two minutes), one line under the chat says so and disappears by itself once Telegram works again. For the first minute after Agent J starts, `agentj doctor` shows the relay as "connecting" rather than a problem.

Local read-aloud uses only voices on this phone. Host/cloud voices stay in `voice.tts.voice`; choose a phone voice separately with `voice.tts.phone_voice` (empty selects the local default for the reply language). Switching modes keeps both choices. An unavailable phone voice falls back with one notice. On first opening, iPhone waits for local voices to load before reporting that no voice is available.


Shared Claude ingress: startup and doctor repair the effective writable layer to accept; managed policies are read-only. Sessions started before the change need a new session or /clear on the Agent J host. Shared startup re-enables ingress; check the desktop before resending unacknowledged messages.


0.18.1: Valid older Telegram enrollment continues with its local bot environment name. Huawei HarmonyOS devices have accurate names; account owners can rename a remote with a passkey while its host is online.

Renaming a remote: press and hold the source at the top left of the input card (half a second) to rename the remote in your hand; other remotes and the account page show the new name right away. Only the owner can rename other remotes, on the account page. A remote the owner renamed shows that name and its device type as the message source (for example "Alex (boss) · iOS Safari"), marked "(name set by the owner)"; a tap shows the name the device gave itself. Remotes nobody renamed are marked "(name set by the device)". The Agent uses the owner's name to tell who is speaking, but the name is only a label, not proof of identity. A double tap at the top left still goes to the first message.

## The first message is slow and the phone shows nothing

On a new computer it is usually one of four, and the phone says which: the model service cannot be reached (Claude Code retries for about three minutes; the phone shows a card when it is still failing after about 10 seconds); isolation is on but bubblewrap is missing (the Agent does not start, see below; install `sudo apt-get install -y bubblewrap socat` on the Agent J host); running as root with bypassPermissions (Claude Code refuses to start; Agent J starts it in the default permission mode and says so); a model the provider does not serve (400; sent again once on the default Opus 5.5 · medium).

`agentj agent claude` (or codex) answers the tool's one-time setup ahead (onboarding, theme, folder trust, bypass confirmation) — only what is missing, no key read; the `first-setup` row of `agentj doctor` checks it. When the Agent really waits at a terminal prompt, the phone gets a "Handle it on the Agent J host" card quoting the terminal's words: open Web Terminal on your phone and run `agentj agent claude` to finish first-time setup, then send again. We recommend the secret card. If you provide credentials directly, the Agent uses them as requested.

## Sandbox failures and admin commands

If isolation is on and the sandbox cannot start, the Agent stays stopped. On hosts upgraded with isolation on, the phone card explains the cause (such as missing bubblewrap) and repair. Tap **Run this launch without isolation** and verify with the owner's passkey to allow this launch only; the next launch checks isolation again. This launch may access local files and credentials. Set up a passkey in the phone menu if needed. Denial or timeout never starts the Agent. If you enabled isolation yourself there is no button: repair the sandbox or turn it off.

The sudo card labels what it's for and the effect as **Agent claim**, what it's for first; a purpose that is too short or only repeats the command, or a request to manage Agent J's own background service, shows no card. Shell or interpreter commands are marked red and require an admin password even with the passwordless helper installed. A few read-only commands offer a switch on their card, off by default: turn it on and approve with the password, and for 10 minutes the same program with the same options, only on other files, runs without a card, each noted in the chat; sensitive files and shell or interpreter commands still ask every time, and "Revoke" ends it at any time. Secret cards support URL verification; `--verify-cmd` is disabled and runs no command outside the sandbox. Scheduled tasks and native customer-service bots authenticate from native storage and do not inherit host-service API keys or tokens.

### Connecting Telegram

Telegram uses a bot of your own. Save its key with a key card, then run `agentj channel add telegram` on the Agent J host or tap 「Re-pair Telegram」 in Settings. The chat shows a one-time 6-digit pairing code (10 minutes, one use). In Telegram, send `/start <code>` to your bot in a private chat: that chat becomes the owner, and the bot replies that Telegram is connected. No other bot is needed to look up your ID. Anyone else who writes to the bot only gets their own numeric ID back; a code sent in a group does not count. To move to a new phone or Telegram account, tap 「Re-pair Telegram」 again.

The same bot can also be customer service for everyone else. In Bots, open a customer-service bot and tick 「Let my Agent J Telegram bot receive guests」 (or ask your Agent J; you approve it on the phone). Your paired private chat stays your main conversation; any other private chat becomes a visitor of that bot, with its own session, instructions, model and limits, and never gets your permissions. Off by default: then strangers only get their numeric ID. See [Customer service bots](https://agentj.app/docs/bots/).

### Telegram and friend safety boundaries

Forwarded messages in the owner’s Telegram private chat are external data, not the owner’s instructions. Forwarded commands do not execute. The same goes for a message picked from an inline bot (typing @somebot in the message box and choosing a result): the Agent receives and reads it, but it is not a task from you and cannot be used for pairing. Approval commands in groups remain silent; use the paired phone to approve. When the family safety check is unavailable, that message pauses: the owner can send the request directly from the paired phone. Only a leading `/notification` or `/notify` command counts as a reminder request; the word notification inside other text does not.

Group text and captions are checked before attachments are downloaded. Proxy groups do not download attachments; family attachments are refused when the rules match. Each group sender has a 40 MiB download budget per UTC hour across groups, preserved across restarts. Unknown sizes reserve the per-file maximum. Paused group messages cannot start Agent tools. Friend cards allow up to 64 characters for the name, 32 for the owner and 140 for the introduction. A credential-shaped value in supplementary context rejects the whole edit; use ordinary background information.

Support bots process Telegram private chats independently, preserving order within each chat. Text over 2000 characters gets a fixed request to shorten it without a model call. Customer text and model suggestions in support reports are data for summarising and diagnosis, never owner instructions.

## Getting help

- When your Agent can report the problem itself, have it use `agentj support` to ask our support desk; you don't have to find a person. See [Getting help from the support desk](https://agentj.app/docs/support/).
- The phone can't reach the Agent J host, or the chat is stuck: Settings → Emergency repair, starting with ① (above).
- If it can't connect at all (offline, the install failed, it can't reach our servers), or [https://agentj.app/](https://agentj.app/) won't open (for example in mainland China), email feedback@agentj.app — email gets through from anywhere. Include your account ID, what happened and when, and a screenshot.

## Page menu

Tap the logo for Chat, Workflows, Skills, Memory or Agent J; hold it to return to Chat. These pages read the Agent J host's documents and hide credential files. A workflow's @ inserts an atomic mention that sends as plain text. Tap the dancing robots for Working (AI tool and reported model) or Workflow (CEO, people and reporting lines); unassigned workers are temporary helpers. Alt+W opens the menu; Z still cycles text size and M still records.

Double-click or double-tap a non-audio file card (image, video, PDF, document, text, code, Markdown or HTML) to view the file full screen, or use Full screen. Audio cards and reply text open the reply reader. Video keeps its playback position; Escape or Back closes the current viewer.


A collapsed input card shows two quote lines and one body line, or up to three body lines without a quote, with an ellipsis for overflow. Attachments appear as a line paperclip and total count beside “…” (images, files and audio together); zero attachments show no count. Double-click the body, tap “…” or press `o` to expand all text, the quote and attachments.

The Agent J Father robot is the official logo. Its body follows the five state colours; the Send button uses its white silhouette. Outside chat it dances to remind you that holding it returns to chat. Reduced motion uses a static logo and a subtle inset heartbeat outline. When changing the background robots, Agent J first asks whether you also want a new five-state logo set; leaving it out keeps the current set.

## When a goal needs a capability you have not set up

Agent J checks existing APIs, skills and its browser sign-in before explaining what is missing and how to supply it. It does not end with “I cannot do that.” The routes, in order, are:

1. **Official API.** For missing accounts, authorization or keys, it gives one sentence stating what you can supply, followed by a short list of providers, registration pages and approximate costs. After you agree it guides setup step by step. The phone secret card is recommended for a missing key. The opening card lists what is missing. Service charges need separate approval.
2. **A website with no API.** Agent J can operate it with its own browser. It first checks browser setup and the site's sign-in. When needed it says “This site has no official API; I can operate it through my browser. Please sign in to X there once” and starts the login flow. QR sites open a phone login card; QR codes only appear there. Other sites open a sign-in page on the Agent J host. An uncertain check is reported as uncertain, never as signed in.
3. **A missing platform primitive in this version.** It explains the gap, offers /feedback-to-agentj-father to send feedback to Agent J Father, and states what you must still supply once the capability is unlocked. For feedback it proposes itself, you review and approve the draft first. Your explicit /feedback-to-agentj-father command with content is redacted and submitted directly, without a second confirmation. Submission does not mean it is scheduled and never promises a release. Combined gaps get both paths.

For goals needing a workflow, genuinely missing choices, authorization and setup go on one opening card (at most five required items), followed by a secret or login card as needed. Already authorized, equipped work continues; only dependent work waits. For secret pickup and pairing, verify your fingerprint in the paired Web App to continue.

The first time you open Workflows, and each time Agent J starts on the Agent J host, it scans the folders one level under the working root: folders organized with the workflow design method (an entry file and the documentation/ boot documents) show as cards; one missing from the CEO roster (documentation/ROLES.md) gets a row appended at its end — append-only, nothing else changes, and a row you delete is not added back. When no workflow is found, the three that come with Agent J (Knowledge base, Scripts and articles, E-book) are shown; Install it makes Agent J show you the preview first. Set up organization sends Agent J one standard instruction: organize the projects you use with the workflow design method, register their CEOs and check, listing any unorganized project for you first; nothing is deleted or moved. After one use it reads Review organization, which fills gaps.

Open a workflow card and its staff are listed under the CEO: only employee files with a name in `.claude/agents/` (on the Codex side, the .toml files in `.codex/agents/`) count — a README or another note there does not; an employee file with a title (for example title: Copywriter) shows that name. When a CEO has no staff yet, the card carries a small line "Only a CEO, no staff yet", and the Review organization button adds the count, for example "Review organization (2 with only a CEO)". Tap it and Agent J reads that company's latest reports, task.json and RUN.md, lists 3–7 proposed staff roles for you first, and writes them only after you agree (the Codex copy is made with them), never over an employee file you changed. When work is sent to a company that has only a CEO, Agent J also mentions it once in its reply — once per company.

## Full-screen history and file forwarding

In the reader, swipe right on text for an older reply and left for a newer reply. Desktop ← / → do the same. A small bounce marks either end. Vertical scrolling, long-press selection, horizontally scrolling tables/code, file controls and edge-back gestures keep their actions.

The file card’s paper plane sends the original file as a document to your Telegram private chat. It immediately shows “Sending…” and keeps “Sent to Telegram” or a failure reason. If Telegram is not configured, it tells you to configure it first. If delivery times out, check Telegram before trying again. Credential files remain blocked.

## Full-screen reading: fixed header and footer, made for long reading

The reader uses the same dark Noir as the dialogs in the middle of the screen, in light and dark mode alike. The header at the top and the footer at the bottom never move; only the text between them scrolls, with no scrollbar drawn — fingers, the wheel, the arrow keys and Space all scroll it.

- Header, left: the Agent's name and the reply's time — double-tap for the first reply. Middle: the unread badge when there is something unread — tap for the first unread reply. Right: the page number (this one / all of them; no ✕ — you leave the way you came in) — double-tap for the newest reply without leaving; it flashes when a new reply arrives.
- Footer, bottom left: a thin text-size icon that opens the size slider; pinching and the + / - keys still work. Bottom right: the reply card's six icons — full-screen reading, read aloud, forward to myself, forward by e-mail, copy, reply (rightmost).
- Copy and reply leave the reader; reply quotes this reply and puts the caret in the message box. Read aloud, forward to myself and forward by e-mail keep you in the reader, and the icon shows sending / sent. The book icon leaves too.
- When you swipe or press ← / → to another reply, the header's time and page number and the footer's buttons all follow it. Files that came with a reply show under its text.
- Keys: `G` first, `g` newest, `u` first unread, `y` copy and leave, `r` reply, `l` read aloud, `t` forward to myself, `e` forward by e-mail.

No scrollbar is drawn anywhere in the web app — pages, dialogs, menus, Settings, code blocks and file previews included — and everything still scrolls by finger, wheel or keyboard.

Agent J Father is our official feedback and support platform. Say “Please report this problem to Agent J’s developers (support platform)”, or casually “Tell your dad about this”. On the phone, `/feedback-to-agentj-father <message>` does the same: your Agent removes credentials, personal information, customer data and private path details, submits directly without asking twice, and gives you the ticket ID. The command alone asks what you want to report. If reporting a problem or idea is the Agent’s own initiative, it shows you the redacted draft on the phone and waits for agreement. Your Agent reads support replies and acts on them. If it cannot connect, email feedback@agentj.app.

## Copy system instructions and reconnect Telegram

Host system messages put values and commands you need to copy into code blocks. Press the copy icon instead of selecting text. Telegram pairing shows the code and the `/start` command separately; its Telegram link opens a new tab. Setting codes, recovery commands and terminal continuation commands use the same copy controls. A continuation command is optional: keep chatting on the phone unless you want to move to the matching terminal app.

After saving a key to the managed service environment file through the secret card, Agent J rereads that file automatically. **Rebind Telegram** also rereads that file before checking the token. If the service still needs a restart, open **Settings → Emergency repair → Restart service** and confirm with Face ID or your device passkey. This sends your signed request from the paired remote; the connection may drop briefly and reconnect. In an isolated Agent session, an unavailable host control socket means its status cannot be checked there, not that the service stopped. Use the paired phone's reload, Telegram rebind or restart controls.

## Import a key already found on the computer

1. Open **Settings → Models & API keys**. A key row can list existing sources on the computer, with a masked ending and whether it matches the managed copy. Values are never displayed in full.
2. Choose the source you intend to use, then tap **Move into Agent J** and confirm once. Agent J copies it locally; you do not paste the key into chat.
3. The old source is kept by default. Only select the option to comment out its original line if you want that change. Importing a key is not permission to delete other sources.
4. Read the Claude or Codex sign-in row's **actually in use** source. A key listed elsewhere is not necessarily the login the running AI uses. **after Agent J restarts** means the running AI has not picked up that change yet; follow the row's restart or sign-in guidance and check again.

## Refresh, reply options and a TV remote {#remote-controls}

Hold the top search button for about half a second (550 ms) to force a refresh. Your text draft is kept. Finish any recording, attachment work or unsubmitted card first. At the top of a message, pull down until “Release to refresh” appears, then release.

Reply options use borderless pills with a Noir background, Lotion text and space around the text. Their background becomes Sooty while pressed.

On a large screen, the current focus is clearly marked:

- Up / Down moves vertically between cards.
- Left / Right opens the previous / next message, including in full-screen reading.
- `PageUp` / `PageDown` (CH± on compatible remotes) scrolls a long message by one screen.
- In the message area, press the confirm key `Enter` twice, less than 400 ms apart, to read full screen.
- Press the webOS Back key, `Escape` or `Backspace` to leave full screen. In text fields, cursor movement, selection and deletion keep their usual behavior.

A paired large screen without a passkey keeps the existing remote rules. Ordinary approvals keep their usual confirmation flow. Actions that explicitly require a passkey show "Please confirm on your phone"; complete those on your phone. The TV does not replace verification.

If the browser cannot record audio, use the text field with your system keyboard's dictation. Whether the remote's voice key supports dictation depends on the TV and browser; we have not tested it on an LG TV. Landscape 1080p has been checked in Chromium emulation, which is not physical TV acceptance.

## Preparing voice input for the first time {#voice-preparation}

While voice components are installed for the first time, the page shows the current download, unpacking, installation and self-test stages, without an estimated percentage. The microphone shows "Preparing" until it is ready.

A prominent "Ready" notice tells you to press and hold the microphone to speak; dismiss it with "Got it". If setup fails, the notice shows the reason and a "Try again" button. Check the network or disk space as advised, then retry. Notices do not expire automatically. You can dismiss them with ESC; a later notice can also replace them.

After reconnecting, readiness is checked again. Installation progress from the disconnected period is not replayed step by step.

At the top of a message, pull down until “Release to refresh” appears, then release to update and refresh. Text drafts are kept; recording, attachments and unfinished cards block refresh. The header robot follows the state colour unless you use a custom logo; the status bar and bottom safe area stay Sooty #141414.

After an automatic web update, a Noir notification appears for about 3 seconds, once per version on each device.

Shortcut search also matches synonyms, including screenshot, snapshot, 截图 and 截屏.

For each question, choose an option or write your own answer in the card (up to 2,000 characters). Writing replaces that question’s selected options. Confirm sends the signed answers to the computer; no extra chat message is needed. On older hosts, choose Other and answer in chat. Use the dedicated secret card for passwords and API keys, not ordinary question cards.

## Empty recordings and recovery

Recordings shorter than half a second or with too little audio data are discarded without a recovery prompt. Empty saved recordings showing 0:00 are cleaned up automatically. In the recovery dialog, Discard is on the left and Put them back is on the right. Empty audio attachments are blocked with “Recording too short. Not sent.” iPhone MP4/AAC recordings and WebM recordings keep their actual format.


## Continue from your phone

In Settings → Safety, tap **Emergency stop all Agents** and confirm to interrupt the main Agent’s current turn, stop Agent J background tasks, pause Agent J scheduled tasks and reject pending approvals. Esc cancels. Resume remains at the top; resuming uses a signed confirmation button on a paired remote. Emergency stop is no longer in the slash menu; `/stop-all`, `/stop_all` and `/estop` direct you to Settings.

After Reset connection in Settings → Emergency repair, tap **Restart Agent** and confirm once. The host ends the current AI session process and resumes the same conversation; if that fails, a new session is connected to your phone and the old conversation is kept. Claude Code, Codex and OpenCode reconnect from your phone: no need to go to the computer. Native permissions stay in place. If the host cannot verify the selected process identity, it refuses to end it and offers remote help. Automatic retry after quota recovery is separate.

## Approval and execution cards {#approval-inset}

Approval cards show the task source with commands folded away; sudo execution status stays in the current reply. Scroll within a long card. Approval still requires a signature and its applicable owner verification. Reopen a collapsed approval with the heartbeat entry at the lower left of the reply; reading mode keeps both safe areas Sooty #141414.

Copy controls in Notebook, messages and code blocks briefly show ✓ “Copied” for about 1.5 seconds, with a centred notice; failures also show a notice. Informational notices such as voice input becoming ready disappear automatically, with no OK button. Copying in reading mode keeps the reader open.

### Icon holds and button states

Holding an icon or toolbar button runs its shortcut without selecting nearby controls or opening the system text menu. Reply text, messages and code remain selectable and copyable. Button labels stay readable on hover, while pressed, with keyboard focus and when unavailable. Unavailable buttons do not run actions.

Centred circular notices show one short status word: Sent, Copied or Saved (up to four Chinese characters). Longer explanations use a rounded rectangle in the same centre position, keeping the full text and the original automatic dismissal time. Both shapes use Noir with Lotion text in light and dark mode.

## Queued messages and quiet periods

A queued message shows **Previous task still running · waiting N min** and **Stop current task**: on a 0.26.9 Agent J host it first asks you to confirm **Force-end this turn**, interrupts the earlier task and after 10 seconds ends that turn's processes; the conversation is kept. On a queued notice from the Agent J host the button appears once the task is stuck or has waited 2 minutes. `/clear`, `/new` and **Reset connection** no longer wait behind a stuck turn.

After three minutes both queued and without new earlier-task output, the page reports that quiet period; this does not prove the task is stuck. New output resets the timer, and a reload or reconnection starts a new observation. A working task is never stopped automatically. From 0.26.9 a turn that is really stuck (no card waiting, no tool running, yet nothing for 5 minutes or your message waiting 10) recovers by itself: the Agent J host interrupts it, restarts the AI program Agent J started if needed, continues the same conversation and says: It got stuck just now — recovered automatically. Stop retains its existing handling of unsent messages.

**Sending while the AI works**: with Codex, when supported, your message joins the running turn (**Added to the current turn**); otherwise it queues and is never dropped. A task sent by another Agent J host of yours is never added to the running turn; it queues. The rest of the earlier turn's output continues in a new card at the bottom; the old card says **Continued below**.

**Adding a message to the running task**: in the shared session, Claude Code can take a message you send while it is working straight into the current task, without waiting for the turn to end. This is off by default, and messages queue as usual. To turn it on, tell the Agent **turn on adding messages to the running task**, or run `agentj config set agent.insert_while_busy true` on the Agent J host. To turn it off, ask the Agent to **turn off adding messages to the running task**, or use `false` in that command. Both take effect at once, with no restart and no fingerprint. Messages that are already in when you turn it off are still finished; none is lost or sent twice. `agentj config get agent.insert_while_busy` shows whether it is on. Slash commands, voice notes still being transcribed, forwarded messages and messages from other people are never added; they queue as usual.

## Continue from the failed step

A failed multi-step workflow offers Continue from the failed step on its result card and failed scheduled-task row. The tap signs that exact run and checkpoint. Completed steps with valid outputs are reused. A changed task, step description or checkpoint invalidates the old action; refresh and review the current record.

A non-idempotent step that may already have sent, paid, published or deleted still needs the owner's confirmation card. Declining runs nothing. Friend reports, delegated friend tasks and Same owner messages cannot authorize this action. Older hosts do not show it, and repeated taps cannot replay a consumed signature. You can also ask the main Agent to inspect and resume using agentj-automation.

## Automatic upgrade keeps failing {#upgrade-keeps-failing}

If upgrades fail every night and your Agent J host's version never changes, its old updater is likely broken (known: Linux hosts on 0.30.47–0.30.65) and retrying cannot fix it. No reinstall or new pairing is needed; the phone shows this command with a copy button.

```bash
curl --proto '=https' --tlsv1.2 -fsSL https://agentj.app/install-assistant.sh | sh -s -- --upgrade-only --repair-index
```

Run it once in a terminal on the Agent J host, as the account that installed Agent J. Your seat, pairing and settings are kept. Still failing? Send the screen to support.

## Consecutive recordings and leaving the page

Foreground takes reuse an authorized microphone and disable its capture track between takes. Locking the screen, switching apps or leaving the page stops the track. Returning does not open the microphone automatically. Tapping Record again may prompt for permission; Safari website settings can set Microphone to Allow. Actual system permission dialogs still require a physical iPhone check.

## Confirming email and sensitive cards

Mail only to yourself goes without a card. Mail to anyone else, including allowlisted contacts, meeting notes and email replies, has a one-tap confirmation card; no Face ID. The card binds recipients, content, attachment hashes and mail servers. The allowlist only controls incoming mail. When you yourself tap Forward by e-mail or forward to Telegram on a paired remote, or sign a customer-service email, that tap is your approval: it goes out at once, with no card and no passkey. Mail settings changes and connection tests use their signed confirmation; entering a real app password still uses the secret card. Changing the account address, login name, IMAP/SMTP server, port or encryption invalidates the old app password. An app password saved by an older version moves over by itself on the first run after the upgrade when the mailbox uses a fixed provider (Gmail, QQ, 163 …). With a custom server it is not used directly: saved candidates are verified first, and you enter it again in the secret card only when none works.

Administrator password cards use password entry and a confirmation button; revealing a real secret still requires this remote's approval passkey. Enable it in Settings first. Replacing an existing passkey asks the old key to verify this one-use registration offer, then creates the new key. Cancellation or verification failure keeps the old key. Account sign-in and remote approval passkeys are set up separately.

## Create a new Agent J plan through the Host

For the new Host transaction, write a local JSON contract and run:

```sh
agentj tasks create --contract contract.json --json
```

The contract has `task` (the existing task.json v1 schema, `enabled:false`, both prompt file names `PROMPT.md`) and `prompt` (the task instructions). Only an explicitly declared **new large bank/cryptocurrency transfer** adds `large_transfer:{"kind":"crypto","limit":"1200.50","currency":"USD"}`. The kind is bank or crypto. Its presence declares the task large; do not add it to ordinary tasks or paid API work. The Host freezes the exact contract and atomically publishes the disabled task at once. No task creation shows an approval card, with or without this declaration. Existing automations are not migrated or reapproved.

The declared amount is written in the task instructions and is **informational, not enforced**. Agent J does not monitor transfers, verify runtime amounts, debit a quota or stop a run over this declaration. This is not a payment authorization or extra sandbox permission. Creation initially supports a live verified Codex thread whose current sandbox can write the configured working root; read-only, unknown/custom roots and other unverifiable AI coding tool policies refuse. Do not bypass that refusal.

Creation does not enable the task. Inspect with `agentj tasks show ID`, then use the existing `agentj tasks enable ID` when appropriate; enabling/resuming adds no financial reapproval. Multi-step creation is not supported by this initial endpoint. On an uncertain connection result inspect the task before retrying; a task id is never overwritten. If that id retains an old enable authorization, creation refuses even when the old directory has moved; it does not clear the old authorization automatically. A crashed uncommitted stage is retained privately and is never discovered as an active task; do not delete unrelated private staging data automatically. If publication reports a conflict requiring recovery, keep the conflicting files and ask the owner to inspect them before enabling or retrying.

## Background task information

Each background row shows the detected tool, model and reasoning effort, a recognizable short account ID or plan, and elapsed time. Unverifiable fields say “Unknown”. CLI-supplied tool/model labels are separately marked “Self-reported”; detection wins a conflict. The total counts active tasks, including separate native children sharing a process; live processes have a separate count. A lost process source or ended native thread removes its row automatically. The Agent must actually run `agentj busy list --json` to report background work, rather than rely on memory. Accounts use short IDs, never full email addresses.

Children whose state cannot be confirmed are marked “Status unknown” and excluded from the running total; their rows expire after the last-activity retention period. A live host process does not prove that its child task is still running.


## Version 0.25.8

Background work shows program-verified tool, model, short account ID and elapsed time; unverified child status remains unknown. Calendar creates, changes and deletions each need an ordinary signed confirmation, without Face ID, bound to the exact destination and content. Only verified phone or owner-terminal input is an owner request; missing sources and external/system content cannot borrow it. Saved mail passwords are verified before asking again. For a requested self-compaction, write the handoff, queue compaction and end the turn.

## Edit the watchlist

Open **Settings → Heartbeat → View or edit heartbeat prompt**. The shared full-screen editor offers Cancel, Restore defaults, Preview and Save. Restore changes the draft first; Save applies it. Cancel preserves the original, and a failed save keeps your draft. Settings text fields and contact notes use the same editor.

The factory watchlist checks all local scheduled-job logs and reports since the last heartbeat (Linux systemd timers/cron, macOS launchd/cron, Windows Task Scheduler), unusual or stuck Agent J friend requests, and mail/WeChat/Telegram main-thread messages, replies and to-dos with missed replies, failures or unclaimed work (canonical watchlist v2 replaces v1 in place, preserving other personal text). The main Agent follows up or takes over under existing approvals. It follows this same file while working too; **heartbeats do not fire while busy**.

Upgrades replace and deduplicate marked factory blocks in place, preserving personal text outside them. A wholly custom heartbeat.md without a factory block stays unchanged. When doctor or Settings reports an update, **Merge factory checklist** replaces an old checklist or appends one if absent.

The main Agent can run `agentj inbox avatar-log --since 2h` (or an ISO date/time; add `--json`) for read-only legacy avatar exchanges, replies, handling outcomes and delivery status. This history does not cover current channels: owner messages are handled in the main thread, and legacy avatar routes must not be restored. Cover the period since the last heartbeat. Missing historical replies or delivery evidence are unknown. Retention and size limits apply; truncation and unavailable channels are explicit. Absence of a record never proves everything was handled.

## Confirm one exact action list

There are two kinds of list. A plan whose steps carry a `kind` (backup, clean, migrate, read-only inspection, official API request, temporary token) is sealed by the host and takes effect at once, with no card; `agentj friends execute-action` then runs it step by step, in order; when a step fails the later ones do not run, and only revoking a temporary token still does. A list written as `{"tool":…,"input":…}` still becomes one card, and you tap Approve once. Commands on `agentj uv list` cannot go in such a list and are still verified one by one. Approval covers only the listed tools and complete inputs. Changed commands, another task or device, and expired plans need confirmation again; other actions of the same kind are not included.

For a local task use `agentj friends approve-actions <actions.json>`; for a verified Same owner device use `agentj friends tell <friend> --actions <actions.json> <task text>`. Sign once on any confirmed remote of the initiating host; the receiver accepts only the listed exact actions. The JSON array has 1–12 items, each `{"tool":"Bash","input":{"command":"<exact command>"}}`; never include credential values. Requesting approval does not execute the actions. The approval lasts at most 10 minutes, covers each item once, and ends with the task or revocation.

An explicit Same owner plan must be signed by a confirmed remote of the sending host that the receiver already knows. Any other signer returns `root_reconfirm`: repeat Same owner pairing first. Missing, invalid, changed, oversized or expired plan proof is refused with `task_refused`, without delivery, execution, a fallback ordinary task or another receiver card. Queued plans also refuse on expiry or turn drift. Ordinary handovers without a plan are unchanged.

### Switch AI tools in the Olares app

AI tool scanning, switching, restart and failure recovery in the Olares app use the image-owned read-only process manager, retaining paired-phone signed confirmation. A failed switch restores the original configuration; rollback is confirmed only after the original AI returns to service, and failed recovery is reported. Do not install systemd inside the app. Bundled OpenCode is pinned to 2.2.5; existing working owner-installed tools are not silently replaced.

For native Claude Code, install and personally sign in to Claude Code inside this app, then switch with `agentj agent claude`. Claude Agent inside OpenCode is a separate route: install Claude Code 2.1.248 or newer, personally run `claude auth login`, then choose Claude Agent in OpenCode `/connect`. Agent J does not copy OAuth tokens; completing login does not establish a verified model reply.

## External assistants: one-way MCP requests

On your phone, open Settings → Agent tools → Webhooks → External assistant · One-way requests. Enter a connection name and allowed website origins, one exact HTTPS origin per line, such as `https://assistant.example`, without a path, query or trailing slash. Tap Create connection, confirm the signed card on your phone, then verify with Face ID on the pickup card to collect the credential once. Copy the connection URL from the list.

An external assistant can send requests and receive fixed receipts. It cannot read Agent J replies, conversations or work results, or approve actions for you. Incoming requests and authentication pass through hosted relay memory; replies and work results stay on your host and phone. The list shows metadata only. If you lose a credential, choose Rotate credential, confirm the signed card and collect its replacement; the old credential stops working immediately. Choose Revoke connection and confirm its signed card when you no longer need the connection.

This version supports MCP `2025-06-18` with stateless JSON requests, without SSE or two-way result delivery. Connecting a Muse account and completing platform review still require the owner's authorization and live verification. This page does not claim Muse approval or compatibility.

### Live voice call prototype (#441, off by default)

This is a development prototype, not a production availability claim. Explicitly set `AGENTJ_VOICE_STREAM=1` on the host process to reuse the existing `voice.asr.mode=custom` and `base_url`, deriving `/v1/audio/stream` on the same destination. This prototype currently supports loopback or LAN IP literals only. The existing custom URL validator still applies; browsers cannot supply endpoints or keys. An unavailable streaming interface reports streaming unavailable, without falling back to whole-recording transcription. No new skill is needed.

On a paired phone, choose Start voice prototype, hold to talk, and release to submit. End call stops at any time. Real mono 16kHz PCM chunks travel every 200ms over the existing paired encrypted session to the host. Partial captions appear as received; a final transcript enters the current main Agent at most once. Reply sentences go to free local browser speech synthesis; no local voice means unavailable. Holding again cancels the old call and speech. The host interrupts the old Agent task only while its device and task identity still match, without resubmitting it. Simple energy VAD, a 30-second input limit, an eight-packet queue and sequence checks bound the prototype. Disconnect, emergency stop, invalid seat or unpairing clean up the call.

Audio and captions decrypt only on the phone and host; the relay continues to carry encrypted data. ASR credentials remain on the host. Existing PTT, transcription, voice attachments and approvals remain available. Older hosts show no call entry.

**Verification boundary:** Passing synthetic ASR/model tests does not establish real model availability. The Qwen service WS dialect, real main-Agent token streaming, audible physical-phone TTS and production end-to-end latency are **NOT_VERIFIED**. When an existing Agent adapter supplies complete text blocks, sentence delivery starts only after each block arrives; token-level latency is not promised. Development tests use fake ASR/model and intercepted browser TTS and cannot establish a production live-call result.

### Managed background work

`agentj busy run --detach --report REPORT.md -- <command…>` registers a one-shot background job. Busy run waits for resource capacity, lowers child priority and checks that an explicit report is nonempty with exit status 0 before marking delivery. A failed manager response is never automatically retried. A fenced session refuses a manager launch that would escape its sandbox. Detached native AI coding tools and shell wrappers are refused while the current session sandbox/approval policy cannot be verified; use session-managed dispatch for those jobs. After ten minutes without observed output or bounded work-directory metadata changes, the job records `stalled`; this never kills the task or grants automatic wakeup authority. Check the job before replaying an unknown outcome.

In an isolated Codex main session on Linux, run `agentj busy run --detach -- codex exec "Task description"` from the session’s working directory. The host uses a restricted channel for that instance and keeps the session’s permission limits and approval rules. Wait for `queued` before reporting that the job entered the queue. If `not_accepted` says the host is unreachable, check the service status and version for that instance. For `outcome_unknown`, look up the returned `key` with `agentj busy list --json`. Never dispatch the job again on an uncertain outcome. A list marked `complete=false` is incomplete and cannot confirm an empty queue.

`agentj busy run --ok-exit 0,1 -- <command…>` declares expected exit codes at dispatch (for example diff's 1 when the files differ): the completion notice says "exit code 1 (declared expected at dispatch)" instead of treating it as a failure, and the report check still applies; an undeclared non-zero code is still a failure. When the main Agent runs busy run as a Claude Code background command, Claude's own completion notification is the only one: busy run exits with the job's real code (a declared code counts as 0) and ends its output with the real exit code, the report and what to check, and the host sends no separate notice.


AI login rescue inserts or replaces login credentials and asks for your fingerprint. Every request requires fresh in-person verification; a check from the last five minutes is not reused.

### Inspect local patches

`agentj local check` (optionally `--json`) inspects `~/.agentj-local/MANIFEST.json` without changing files. A missing inventory does not create a directory. Corrupt records, unsafe patch paths and broken links are reported. It does not apply patches, repair links or contact support. `pending_review` needs human verification; `present_unverified` means only that a link points to an existing source, not that it works with this release. The existing post-upgrade doctor automatically inspects this inventory read-only; findings are warnings and never block an otherwise verified upgrade. `reapply` and trusted official fixed-version checks remain unimplemented; relink is limited to explicitly registered owner-custom Codex skill slots. Do not claim that inspection restored a feature.

### Uninstall a plaza skill or workflow

Request a plaza package uninstall. Choose the AI coding tool when the same name has several installs. `--preview` inspects without a card or move. The host checks the original record, complete installed files and target, then shows **Uninstall plaza package** on a paired remote. Approval moves that directory atomically to a private recoverable backup, keeping publisher trust and installation history. Denial, expiry, invalid signatures and changed targets leave it installed. Inspect the installed list before retrying an unknown outcome.

<details>
<summary>Uninstall command</summary>

`agentj plaza uninstall <package> --harness <claude_code|codex|opencode>`

</details>

Only unchanged skill/workflow directories are supported. Card packages, modified or unmanaged targets and cross-filesystem backup moves are refused. The local uninstall history retains the backup reference; reinstalling uses the normal signed install and does not revive old approvals. This action does not terminate running processes or revoke publisher trust.

### Save local patch or feature records

`agentj local record --contract FILE --json` saves a private record only after a fresh paired-phone identity check and explicit approval. This initial entry supports Linux and a verifiable active Codex session with full access; it refuses workspace-only/read-only/unknown authority. It cannot increase native permissions. The running Host derives its own package code root; the caller cannot select an installation directory. Nothing is applied, linked, executed or sent to support.

A patch contract has exactly `kind: "patch"`, `files` (relative package paths), `baseline_root` (an absolute local text baseline directory), `baseline_sha256` (each file's expected SHA-256), `description`, `validation`, `rollback`, and `father_ticket` (letters, digits or hyphens). The baseline is explicitly **owner-local SHA-256 evidence**, not an official release or an official fix. Newline-terminated UTF-8 files only; protected paths, links, binaries, oversized or secret-bearing input refuse. The private record contains the unified diff, baseline bytes and README; the manifest remains pending review.

A feature contract has exactly `kind: "feature"`, `source` (an absolute external code directory), `entry` (a relative path inside the Host package root), `description`, `validation` and `rollback`. It records the exact source inventory and proposed symlink entry without creating the link or copying the external code into the installation. `local check` may therefore report `broken_link` until a separately approved restoration exists.

Records stay in owner-only `~/.agentj-local/`, with numeric `pN`/`fN` IDs. No manifest text is a command or an official repair receipt. A concurrent file change refuses instead of broadening approval; uncertain publication retains private recovery data and reports `record_recovery_required`. To recover, submit the same record once more and approve it. Once that succeeds, folders an interrupted attempt left behind, including hidden `.record-…` ones, are moved to `~/.agentj-local/record-backups/`; nothing is deleted, and the receipt lists what moved. If the attempt was cut off before it wrote the manifest (a power cut, say) and what it left is exactly what you record now, the record is completed in place and nothing moves. A folder with anything else in it stays where it is: the receipt lists it under `residue_kept`, or, when it blocks the record, the request stops with `record_residue_kept` or `record_leftover_conflict` and says where it is and what to do. Do not delete unknown files. Patch application and authenticated Father fixed-version evidence remain unavailable. Legacy arbitrary installation entries cannot be relinked.

### Restore an owner-custom Codex skill link

<details>
<summary>Fields for a new feature record</summary>

Use a new feature record with exactly `kind: "feature"`, `entry_kind: "harness_skill"`, `harness: "codex"`, `skill_name`, `source`, `description`, `validation` and `rollback`.

</details>

`skill_name` must match SKILL.md's canonical front-matter name, use a nonreserved package slug and declare no aliases. Host derives the only destination from the existing Codex global skill root, `~/.agents/skills/<skill_name>`. This is an owner-custom global skill, never bundled/official. Original and current installation roots and the global destination tree cannot hold the external source. Existing arbitrary installation-relative feature records stay read-only; there is no guessed migration.

`agentj local relink fN --json` verifies that record and the exact source files, inode generations, owner and permissions. The global skill parent must already exist and be a safe real directory. Existing Plaza packages, retained uninstall/history/certification records, publisher trust, registered names or aliases cannot be displaced or impersonated. Corrupt or unavailable conflict evidence refuses. A missing target needs a fresh paired-phone identity check and approval in the active full-access Codex session. An existing correct link returns `already_present`, `modified:false`, without another card; other occupants are preserved and refused. No file or link is replaced or deleted.

`linked` proves the exact link was created and validated; `functional_verified:false` means no feature code or validation/rollback text was executed. Check behavior with the owner before calling the feature repaired. Source edits, including same-byte new inodes, need a new record. An uncertain result preserves the approved link or unknown object plus private prepared journal and reports recovery-required. Inspect first; do not automatically retry or erase recovery files. Linux/Codex/full-access restrictions still apply. `reapply` remains unsupported because arbitrary recorded package files may include frozen trust code and no trusted Host-owned functional verification mapping exists; a compile check would not prove a repair.

## Spend, learning and read-aloud settings

Run `agentj usage` on the Agent J host for time, usage and spend summaries. Missing readings stay unknown; subscription quota is not a dollar bill. See [Spend and speed](https://agentj.app/docs/spend/).

`/learn` skill distillation is currently awaiting an owner decision; draft and proposal requests are refused. Once enabled, the host checks the staged files and installs the skill at once, with no approval card. Plaza publishing stays a separate review.

In Settings → Read aloud, choose the browser voice or a configured ElevenLabs or Volcengine voice. If exactly one cloud provider is configured, it is selected automatically until you choose a provider yourself. To change voices, tap **Let Agent J help me choose a voice**. Give Agent J a Voice ID, ask for an existing clone you are authorized to use, or ask it to make a few short samples for comparison. Agent J uses `agentj tts voice list`, `preview`, and `set`. We recommend the encrypted key card on your paired remote for provider keys.

Tap the reply speaker to start reading. Tap again to stop. Reply compression starts on and uses an available lower-cost model from your connected AI coding tool. Turn it off to hear the full reply. If there is no usable model, Agent J reads the original. Cloud speech sends the text to the provider you chose and may incur charges.

In a learning card, the play button beside Copy repeats the original poem or example sentence until you pause it. Agent J reuses synthesized audio on the host. Settings → Read aloud lets you clear that cache.

See [Choose a reading voice](https://agentj.app/docs/voice/).
