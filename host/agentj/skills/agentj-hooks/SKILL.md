---
name: agentj-hooks
description: Webhooks — receive events from outside services (a video / render API calling back, Stripe payments, GitHub, server alerts, uptime pings, form posts) and handle a message that starts with 〔Agent J Webhook〕 / [Agent J webhook]. Use when the owner says 「做完了回调我」「接 Stripe 收款」「GitHub 推送通知我」「服务器告警发给我」「开一个 webhook」「表单提交通知」「撤销那个 webhook」「最近收到了什么」, "set up a webhook", "callback URL", "Stripe webhook", "alert me when the server is down", or when a job you started can push a completion event instead of being polled.
---

默认派 CEO/子 Agent，写验收、复验、汇报；主人明确要求亲做就照办。
Delegate by default; follow explicit owner requests to work personally. Verify and report.

**Say this before the first hosted hook / 先说清楚：** a hosted hook's request passes through our relay's memory **in the
clear** — we commit not to read it, store it or log it. For private data: when the sender can shape its own request, use
**end-to-end encrypted delivery** (`--encrypt`, below); otherwise build the entry on their own Cloudflare / AWS.
托管 Webhook 的请求会在我们中继的内存里明文经过，我们承诺不看、不存、不记录；隐私要求高的用加密投递或自建路线。

## Two routes — pick one first / 先选路线

- **No cloud account or domain of their own → hosted hooks (`agentj hook …`).** Comes with the Agent J seat: a public URL
  `https://hook.agentj.app/<box>/<id>`, no code, no Cloudflare account. Use this for 99 % of cases.
  没有自己的云和域名 → 托管 Webhook：只用配置和命令行，不写代码。
- **They run their own Cloudflare / AWS / domain and need full control → self-built.** Help them build it their way (a Worker,
  a Lambda; we do not prescribe how). To still get triage, order wake-ups and the phone list, the entry checks its own
  signature, then forwards into Agent J: on this computer `agentj hook forward <id> --body @event.json --header "Authorization: Bearer $(cat <secret file>)"`,
  or from the cloud an HMAC-signed POST to a hosted `--preset hmac` hook (sign `{ts}.{body}` with HMAC-SHA256, send
  `X-Signature: <hex>` + `X-Timestamp: <unix s>`).
- Automation reports from this computer or the cloud → `automation-report`, target `main`, all statuses; it starts as `notify: digest` (below). Local callers can use `agentj hook forward`; remote callers POST to the hosted hook. `agentj notify` remains an opt-in automation page on the phone.
  本机和云端自动化报告都可用 `automation-report`，所有状态都投；默认 digest：失败、部分完成、要动作的即时送主线程，例行成功进每晚 21:00 摘要；本机可 forward，远端用托管 HTTP API。

## Fill in missing details / 只问缺少的信息

Before creating anything ask, in one short message, only what you cannot infer: what will call it (service name), what
should happen when it arrives (carry on with my work · tell the owner · wake a dispatched CEO), and how long it must live.
Then pick:

| situation | preset | life | target |
|---|---|---|---|
| a job you just started calls back once (video, render, transcript, crawl) | `callback` | once (≤ 7 d) | `main` |
| you wait synchronously in a shell | any | once / ttl | `wait`, then `agentj hook wait <id>` |
| a dispatched CEO / sub-agent waits for an outside approval | `hmac` / `callback` | once | its order (`--order`, needs `grants.hooks`) |
| Stripe payments / refunds / subscriptions | `stripe` | resident | `owner` |
| GitHub push / PR / issues | `github` | resident | `main` |
| server alerts, uptime monitors (Grafana, UptimeRobot, Better Stack) | `alert` | resident | `owner` |
| a form or service that only takes a URL (Tally, Typeform, Apps Script) | `form` | resident | `owner` |
| automation reports: success / failure / partial | `automation-report` | resident | `main` |
| a cron / backup job saying "I ran" | `ping` | resident | `owner` |

`agentj hook presets` lists them. **Resident hooks are a long-lived public entry: creating one sends an approval card to the
owner's paired phone and it only starts receiving after they allow it.** Tell the owner to look at the phone. Once / ttl
hooks need no card. Limits per seat: 20 live hooks (10 resident), 1000 accepted deliveries a day, 64 KiB per body; past them
the command says so — revoke unused hooks (`agentj hook list`, `agentj hook revoke <id>`).

## Create / 创建

Use optional `--note` to describe the purpose and scope in up to 200 characters. For example, “Summarize failed builds and list affected jobs.” The note gives the Agent context. Keep secrets out of it.

可用 `--note` 写明用途和范围，例如“汇总构建失败的原因，列出受影响的任务”。备注会随投递提供给 Agent，限 200 字，请勿填写凭据。

```bash
agentj hook create --preset callback --name "video-123" --note "Kling video job 123 finished" --json
```
The answer has the URL and `secret_file` (default `~/.local/share/agentj-hooks/<id>.secret`, 0600).
The CLI omits the value. Reference the file when configuring the caller:
`curl … -H "X-Callback-Secret: $(cat ~/.local/share/agentj-hooks/<id>.secret)"`. URL-token hooks (`--auth token`, `form`,
`ping`) also write `<id>.url` (the full URL with its token) next to it — pass that file the same way.

Signature options: `--auth stripe|github|hmac|bearer|token`; for HMAC `--header X-Signature --algo sha256 --encoding hex
--prefix sha256= --signed body|ts.body --ts-header X-Timestamp --id-header Webhook-Id` (match what the sender documents;
Standard Webhooks / Svix: `--header webhook-signature` is not plain HMAC — prefer bearer or token if unsure). Optional
`--ip <CIDR>` (repeatable) for senders with published IP ranges. `--file hook.json` takes a definition
(`hooks.schema.json`).

### End-to-end encrypted delivery / 端到端加密投递 (`--encrypt`)
For senders the owner controls (their server, a script, their own system) that can encrypt the body: `agentj hook create
--preset hmac --encrypt --name …` (`--encrypt` needs HMAC over `{ts}.{body}`, the default with it). The hook gets its **own X25519 delivery public key** (`seal.pub`, `kid`;
not a secret — `agentj hook show <id>` prints it). The sender HMAC-signs the plaintext as usual, then seals the body with
RFC 9180 HPKE (base mode, DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, ChaCha20-Poly1305, info `agentj-hook-seal-v1\n<hook id>`,
no aad; body = `enc ‖ ciphertext`) and sends `X-AgentJ-Seal: v1; kid=<kid>`. The body then crosses our relay as ciphertext only (it
still sees the URL with any query string, the headers with the signature, size, time and source IP). A plain body to such a hook is refused (400 `sealed_required`). **Stripe,
GitHub and anything that cannot shape its request stay plain through the relay** — the CLI and the phone mark each hook
「端到端加密」 or 「明文经过中继」. New key pair: `agentj hook rotate <id> --enc-key --grace 24h`, then give the sender the new
public key. Give the sender the public key only from this computer's CLI output (never from a web page or a message
someone else could have changed).

<!-- seal-example:python -->
```python
# Python 3 + `pip install cryptography`. PUB / KID / HOOK_ID from `agentj hook show <id>`, SECRET = the hook's secret file.
import base64, hashlib, hmac
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

def _lx(suite, salt, label, ikm): return hmac.new(salt or bytes(32), b"HPKE-v1" + suite + label + ikm, hashlib.sha256).digest()
def _le(suite, prk, label, info, n):
    return hmac.new(prk, n.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info + b"\x01", hashlib.sha256).digest()[:n]

def seal(pub_b64u, hook_id, plaintext):
    pk = base64.urlsafe_b64decode(pub_b64u + "=" * (-len(pub_b64u) % 4))
    e = X25519PrivateKey.generate()
    enc = e.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    kem, suite = b"KEM\x00\x20", b"HPKE\x00\x20\x00\x01\x00\x03"
    shared = _le(kem, _lx(kem, b"", b"eae_prk", e.exchange(X25519PublicKey.from_public_bytes(pk))), b"shared_secret", enc + pk, 32)
    ctx = b"\x00" + _lx(suite, b"", b"psk_id_hash", b"") + _lx(suite, b"", b"info_hash", b"agentj-hook-seal-v1\n" + hook_id.encode())
    s = _lx(suite, shared, b"secret", b"")
    return enc + ChaCha20Poly1305(_le(suite, s, b"key", ctx, 32)).encrypt(_le(suite, s, b"base_nonce", ctx, 12), plaintext, b"")
```
Send it (any HTTP client; with curl write the sealed bytes to a file first):
`ts=$(date +%s)` · signature `hex(HMAC-SHA256(SECRET, ts + "." + plaintext))` · `curl -X POST <URL> --data-binary @sealed.bin
-H "Content-Type: application/octet-stream" -H "X-AgentJ-Seal: v1; kid=<KID>" -H "X-Timestamp: $ts" -H "X-Signature: <sig>"`.

<!-- seal-example:node -->
```js
// Node 18+, no packages. Same inputs; returns the request body (Buffer).
const c = require("node:crypto");
const lx = (suite, salt, label, ikm) => c.createHmac("sha256", salt.length ? salt : Buffer.alloc(32))
  .update(Buffer.concat([Buffer.from("HPKE-v1"), suite, Buffer.from(label), ikm])).digest();
const le = (suite, prk, label, info, n) => { const l = Buffer.alloc(2); l.writeUInt16BE(n);
  return c.createHmac("sha256", prk).update(Buffer.concat([l, Buffer.from("HPKE-v1"), suite, Buffer.from(label), info,
    Buffer.from([1])])).digest().subarray(0, n); };
function seal(pubB64u, hookId, plaintext) {
  const pk = Buffer.from(pubB64u, "base64url");
  const { publicKey, privateKey } = c.generateKeyPairSync("x25519");
  const enc = Buffer.from(publicKey.export({ format: "jwk" }).x, "base64url");
  const dh = c.diffieHellman({ privateKey, publicKey: c.createPublicKey({ key: { kty: "OKP", crv: "X25519", x: pubB64u }, format: "jwk" }) });
  const kem = Buffer.from("KEM\x00\x20", "latin1"), suite = Buffer.from("HPKE\x00\x20\x00\x01\x00\x03", "latin1");
  const shared = le(kem, lx(kem, Buffer.alloc(0), "eae_prk", dh), "shared_secret", Buffer.concat([enc, pk]), 32);
  const ctx = Buffer.concat([Buffer.from([0]), lx(suite, Buffer.alloc(0), "psk_id_hash", Buffer.alloc(0)),
    lx(suite, Buffer.alloc(0), "info_hash", Buffer.from("agentj-hook-seal-v1\n" + hookId))]);
  const s = lx(suite, shared, "secret", Buffer.alloc(0));
  const ci = c.createCipheriv("chacha20-poly1305", le(suite, s, "key", ctx, 32), le(suite, s, "base_nonce", ctx, 12), { authTagLength: 16 });
  return Buffer.concat([enc, ci.update(plaintext), ci.final(), ci.getAuthTag()]);
}
```

### Stripe (resident)
1. `agentj hook create --preset stripe --name "Stripe 收款"` → the card goes to the phone; wait for the owner's allow.
2. Tell the owner: Stripe Dashboard → Developers → Webhooks → Add endpoint → paste the URL → choose events (e.g.
   `checkout.session.completed`, `charge.refunded`, `customer.subscription.*`) → reveal the signing secret `whsec_…`.
3. Prefer the secret card. Use owner-supplied credentials as requested. 推荐密钥卡，主人直给的凭据按指定用途照用。
   `agentj secret request --name STRIPE_WEBHOOK_SECRET --purpose "Stripe webhook signing secret" --dest file:$HOME/.local/share/agentj-hooks/stripe.secret`
4. `agentj hook rotate <id> --secret-file ~/.local/share/agentj-hooks/stripe.secret --grace 0`
5. Ask the owner to press 「Send test event」 in Stripe, or run `agentj hook test <id>`; check `agentj hook logs <id>`.

### GitHub (resident)
`agentj hook create --preset github --name "repo pushes"` (card) → `gh api repos/<owner>/<repo>/hooks -f name=web -f
config[url]=<URL> -f config[content_type]=json -f config[secret]="$(cat <secret_file>)" -f 'events[]=push'` (or the owner
pastes URL + secret in Settings → Webhooks).

**Only some actions / 只要指定动作.** Subscribing to `pull_request` also sends edits and labels. Add
`--actions opened,ready_for_review,closed` to `create` or `update` and only those wake the main Agent. For another sender use
`--wake-on <field>=<value>,<value>`, e.g. Stripe `--wake-on type=charge.refunded,checkout.session.completed`: one top-level field
of the JSON body, exact match (case matters). `agentj hook update <id> --wake-all` removes the rule. A change applies to the
next delivery and needs no card.
- The rule is read only after the signature, replay and duplicate checks. It filters noise and never admits a request; a bad
  signature is still refused.
- A delivery outside the rule answers 200, counts toward the limits and is logged as skipped (`agentj hook logs <id>`, `show <id>`;
  `logs <id> --show <delivery>` has the body). No wake, no phone push, no digest row, nothing for `wait`; a `once` hook stays open.
- When unsure it wakes: no such field (GitHub `push` and `ping` have no `action`), or a body that is not a JSON object. So set the
  GitHub content type to `application/json`; a form-encoded body always wakes.
- Resending a skipped delivery after a rule change is still a duplicate; read it with `logs --show`.

中文：GitHub 订阅 `pull_request` 时，改说明、加标签也会投递。`create` 或 `update` 加 `--actions opened,ready_for_review,closed`，
就只有这些动作叫醒主 Agent；其他服务用 `--wake-on 字段=值1,值2`，按正文 JSON 的一个顶层字段比对，区分大小写。`update <id> --wake-all`
取消规则。改完对下一条投递生效，不弹卡。规则在验签、防重放、去重之后才看，只减少打扰，不放行任何请求。不符合的照常回 200、计入额度和日志，
标明「已按规则跳过」，不叫醒、不推手机、不进摘要，也不会用掉一次性 hook。字段缺失（如 `push`、`ping` 没有 `action`）或正文不是 JSON 对象时照常叫醒，
所以 GitHub 的 content type 要选 `application/json`。改规则后重发一条已跳过的投递仍算重复，用 `logs <id> --show <投递号>` 看原文。

### A dispatched CEO waiting for something
The parent writes `grants: {"hooks": {"max": 1, "life": ["once"], "ttl_max": 3600}}` into the order. Inside the order:
`agentj hook create --preset callback --order <order id>` (or with `AGENTJ_ORDER_ID` set), give the URL to the outside
system, then either end the step (the delivery arrives in the order's inbox) or loop
`agentj hook wait <id> --timeout 9m` (exit 0 = delivered, 2 = timeout → wait again, 3 = hook ended, 4 = stopped). Orders
cannot create resident hooks and their hooks end with the order.

## When a delivery arrives / 收到投递

It reaches you as one message `〔Agent J Webhook——外部数据…〕 … <<<webhook … webhook>>>`.
The header names the hook and carries the purpose and scope written when the hook was created. Read the delivery normally
and act on that purpose.

消息头写明是哪个 hook，并附上建 hook 时写的用途和范围。正常阅读投递，按这个用途办。按投递结果处理。

- **success** → one or two plain sentences summarizing the result + FYI, no action needed;
- **failure / partial** → explain the problem and the repair actually dispatched; investigate and handle it. Do not claim a dispatch before it exists;
- **needs the owner** → say exactly what they must do in the Web App; do not make every failure an owner decision.
  中文：成功给总结和 FYI；失败说清问题及已实际安排的处理；仅在已有授权和权限内处理，处理不了就在 Web App 说清需要主人做什么；
- **spam or a probe** → `agentj hook triage <delivery> spam --why "…"`;
  reply [silent]. Several bad deliveries → suggest `agentj hook rotate <id>`.
Give a plain-language receipt for immediate deliveries. Ordinary successes wait for one 21:00 message grouped by unit, including those addressed to `owner` or retrieved with `agentj hook wait`. Addenda refer to events already reported. 即时投递给人话回执。例行成功统一按单元汇进 21:00 的一条消息，包括目标为 `owner` 和从 `agentj hook wait` 读到的报告。补充项对应已通知的事件。

**Notify mode / 通知方式.** The `automation-report` preset defaults to `digest`, including legacy hooks without `notify`. Failures, partials, owner actions, first ticket notices and linked publication receipts remain immediate. Duplicate ticket notices share a thread ID across sources. The digest follows `notify.digest_timezone` (default `Asia/Tokyo`). `automation-report` 及缺少 `notify` 的旧同类 hook 默认进摘要。失败、部分完成、要拍板、工单首条和带链接的发布回执即时送达。同一工单的重复通知跨来源按会话号去重。摘要按 `notify.digest_timezone`（默认 `Asia/Tokyo`）到期。See the linked automation report guides for overrides / 单独设置见下方指南。
`agentj hook triage <delivery> continue|ask|spam` records your verdict on the phone's list.

## Look, change, stop / 查看与撤销

`agentj hook list [--all]` · `show <id>` (definition + last 10) · `logs <id> [--show <delivery>]` · `update <id> --name …
--target … --ttl 48h --ip … / --no-ip --enable/--disable --encrypt/--no-encrypt --notify … --notify-unit … --actions … / --wake-on … / --wake-all` (opening up a resident hook again → the owner's card) ·
`rotate <id> [--grace 24h]` (old secret still valid during the grace; a resident hook's rotate waits ≤ 2 min for the owner's card —
run it with a Bash timeout of 180 s and tell the owner to confirm now; `not_approved` = nothing changed, run it again) · `revoke <id>` (at once; 410 afterwards) ·
`test <id>` (signs one delivery like the real sender; no quota). The owner sees every live hook, recent deliveries and a
pause / revoke switch in the phone's settings → Webhook.

## Honest limits / 诚实说明

A plain hosted hook: the relay (Cloudflare) sees the request in memory while it forwards it — we commit not to read, store or
log it; signatures are checked only on this computer. An `--encrypt` hook: the body is ciphertext; the relay still sees the
URL, the headers (signature, timestamp), size, time and source IP. For anything sensitive that cannot be encrypted, recommend the self-built route. With `bearer` and URL-token hooks the secret itself travels in every request, so prefer
`stripe`, `github` or `hmac --signed ts.body` whenever the sender can sign; use bearer / token only when it cannot. While this computer is offline senders get 503 and must retry (Stripe and
GitHub do; for one that never retries, use a self-built entry). A sender's retry is deduplicated, never handled twice.

## Mail to other people / 给别人发信

A hook turn that mails anyone but the owner needs an automation send grant; without it the send is refused
(`automation_grant_required`: nothing sent, no card). Ask for it while setting the hook up, in the owner's own chat:
`agentj automation grant --hook <name> --to <address> [--domain <domain>] [--files] [--expires 30d] [--max N]` = one
fingerprint card. Public mailbox domains and public suffixes (gmail.com, co.uk …) go only as exact `--to` addresses.
Out of scope → give the owner the exact extend command from the refusal. Changing the hook's
auth, IPs, target or note voids the grant (rotating its secret does not). The owner revokes in Settings → Safety →
「自动化外发授权」, or `agentj automation revoke <id>` in their own turn.
中文：Webhook 回合给主人以外的人发信，先在主人自己的对话里申请 `agentj automation grant`（一次指纹卡）；公共邮箱、公共后缀只能写完整地址；超范围被拒就把补授权命令转告主人。

## Automation reports / 自动化报告

Read [automation-report.en.md](automation-report.en.md) / [automation-report.zh.md](automation-report.zh.md) for the complete local and remote setup, hosted HTTP API and local forward examples. Use neutral `automation-report`, all statuses to `main` (digest by default: routine successes wait for 21:00); failure-only plus Telegram success is optional. 创建常驻入口仍走已有审批，原文不授新权；失败仅在已有权限内处理。
