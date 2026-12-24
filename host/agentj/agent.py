
from __future__ import annotations

from . import resource_policy

import asyncio
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import sys
import time
from dataclasses import dataclass

from . import bg, claude_account_resume, compact_status, compactprep, danger, fence, humane, slash, main_identity
from .slash import Result
from .envcompat import getenv
from .text import clean, clean_line, text_units, pick

MAX_TEXT = 4000               # = wire.MAX_TEXT (UTF-16 units per app message)
LINE_LIMIT = 64 * 1024 * 1024  # stream-json lines can carry whole tool results
STATUSES = ("none", "idle", "working", "compacting", "waiting", "down")
PERM_TOOL = "mcp__agentj__approve"
CLAIM_WAIT = 30               # s: the permission tool must claim perm.sock this soon after Claude Code starts
# the only stream-json control requests serve ever sends to Claude Code (test_slash checks): reading state, choosing the
# model, stopping a turn. Never set_permission_mode / apply_flag_settings / update_settings / mcp_* (bridge ≤ session).
CONTROL_SUBTYPES = ("interrupt", "get_context_usage", "get_status", "list_models", "set_model")
CONTROL_WAIT = 20
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")   # `claude --effort` (2.1.285), "for the current session"
STALL_SECS = 45
STALL_QUIET_SECS = 90
STALL_TICK = 1.0
RETRY_NOTICE_AT = 5           # Claude Code's api_retry attempt (≈ 9 s in; a brief blip retries 2–3 times) that puts the "cannot reach the model" card up


@dataclass
class Cmd:

    name: str
    arg: str = ""
    by: str | None = None
    turn: int | None = None          # its history page (PROTOCOL §10.5 `cmd` turn), filled in when it ran
    data: dict | None = None         # model_set (§10.11): {"r", "model", "effort", "default", "device"}
    cancelled: bool = False
    started: bool = False           # acquired the turn lock; queue deadline can no longer cancel it
    native_started: bool = False
    workflow_wait: bool = False     # eligible for withdrawal while waiting for the scheduler lock
    cancel_why: str | None = None   # fix/compact-queue-1129: who withdrew it (compact status), never shown raw


UNCERTAIN = object()        # Agent.deliver: fn's answer "maybe delivered" (e.g. a 5xx after the request was sent, P33-X08)


class Withdrawn(Exception):
    pass


def estopped(host) -> bool:
    f = getattr(host, "stopped", None)
    return callable(f) and f() is True


def drop_stopped(host, s) -> None:
    if getattr(s, "state", None) != "pending":
        return
    f = getattr(host, "queue_dropped", None)
    if callable(f):
        f(s, "stopped")
    s.state = "cancelled"


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:

    out, cur, n = [], [], 0
    for ch in text:
        u = 2 if ord(ch) > 0xFFFF else 1
        if n + u > limit:
            s = "".join(cur)
            cut = s.rfind("\n")
            if cut > len(s) // 2:
                out.append(s[:cut])
                cur, n = list(s[cut + 1:]), text_units(s[cut + 1:])
            else:
                out.append(s)
                cur, n = [], 0
        cur.append(ch)
        n += u
    if cur:
        out.append("".join(cur))
    return [c for c in out if c.strip()]


def summarize(tool: str, tool_input) -> str:

    inp = tool_input if isinstance(tool_input, dict) else {}
    s = None
    if tool == "Bash" and isinstance(inp.get("command"), str):
        s = inp["command"]
        if isinstance(inp.get("description"), str) and inp["description"].strip():
            s = f"{s}\n— {inp['description'].strip()}"
    elif tool in ("Write", "Edit", "MultiEdit", "NotebookEdit", "Read") and isinstance(inp.get("file_path") or inp.get("notebook_path"), str):
        path = inp.get("file_path") or inp.get("notebook_path")
        if tool == "Write" and isinstance(inp.get("content"), str):
            s = f"{path}\n（写入 {len(inp['content'].encode())} 字节）\n{inp['content'][:600]}"
        elif tool == "Edit" and isinstance(inp.get("old_string"), str):
            s = f"{path}\n- {inp['old_string'][:400]}\n+ {str(inp.get('new_string', ''))[:400]}"
        else:
            s = path
    elif tool in ("WebFetch",) and isinstance(inp.get("url"), str):
        s = inp["url"]
    elif tool == "Delete" and isinstance(inp.get("file_path"), str):          # Codex: a patch that deletes a file
        s = "删除 " + inp["file_path"] + (("\n" + inp["detail"]) if isinstance(inp.get("detail"), str) else "")
    elif tool == "CodexPermissions" and isinstance(inp.get("permissions"), str):   # Codex asks for more than its sandbox
        s = "Codex 要求本轮放宽沙箱：" + inp["permissions"] + (f"\n— {inp['reason']}" if isinstance(inp.get("reason"), str) else "")
    elif tool in ("agentj mail send", "agentj mail", "agentj automation resume", "agentj plaza") and isinstance(inp.get("summary"), str):
        s = inp["summary"]
    if s is None:
        s = json.dumps(inp, ensure_ascii=False, separators=(", ", ": "))
    s = clean(s, 4000)
    return s if text_units(s) <= 2000 else s[:1990] + " …"


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


def _unix(v) -> int | None:

    if not _num(v) or v <= 0:
        return None
    return int(v / 1000) if v > 10_000_000_000 else int(v)


def _signal_tree(p, sig: int) -> None:

    try:
        os.killpg(p.pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        with contextlib.suppress(ProcessLookupError):
            p.send_signal(sig)


_CODEX_REGION = ("unsupported_country", "country, region, or territory", "not available in your country",
                 "not available in your region", "region is not supported", "location is not supported")
_CODEX_USAGE = ("usage limit", "usage_limit_reached", "usagelimitexceeded", "workspace_owner_rate_limit", "weekly limit",
                "5-hour limit")
_CODEX_RATE = ("rate limit", "rate_limit_exceeded", "ratelimit", "too many requests", "请求过于频繁", "限流", "负载已饱和")
_CODEX_QUOTA = ("quota exceeded", "insufficient_quota", "check your plan and billing", "credits_depleted", "quotaexceeded",
                "out of credits", "insufficient_user_quota", "quota is not enough", "pre_consume_token_quota_failed",
                "余额不足", "额度不足", "额度已用尽")
_CODEX_PLAN = ("usage not included", "usage_not_included", "usagenotincluded", "to use codex with your chatgpt plan",
               "plan does not include")
_CODEX_WORKSPACE = ("not enabled for your workspace", "login is restricted to workspace", "workspace administrator",
                    "must use one of workspace", "lack a workspace identifier", "account has been deactivated",
                    "account_deactivated")
_CODEX_CONTEXT = ("context window", "context_length_exceeded", "contextwindowexceeded", "ran out of room",
                  "maximum context length", "prompt is too long")
_CODEX_POLICY = ("cyberpolicy", "flagged for possible", "content_filter", "misalignment policy")
_CODEX_SERVER = ("at capacity", "server overloaded", "serveroverloaded", "server_overloaded", "internalservererror",
                 "internal server error", "bad gateway", "service unavailable", "gateway timeout")
_CODEX_SANDBOX = ("sandbox denied", "sandboxerror", "landlock", "seccomp", "bwrap", "bubblewrap",
                  "sandbox helper failed")
_CODEX_NETWORK = ("workspace routing discovery failed", "network", "connection", "timed out", "timeout", "proxy", "dns",
                  "failed to fetch", "stream disconnected", "httpconnectionfailed", "responsestreamconnectionfailed",
                  "responsestreamdisconnected", "certificate", "tls handshake", "error sending request")
CODEX_FEEDBACK = "feedback@agentj.app"
_API_ERR = re.compile(r"API Error:\s*(\d{3})\s*(?=\{)")
_API_WHY = {"429": ("请求过于频繁，请稍后再试", "rate limited, try again later"), "529": ("服务繁忙，请稍后再试", "overloaded, try again later")}


def api_brief(text, lang="zh"):
    """0.31.13 (QA A-02b): 「API Error: <code> {json}」 → the code + one readable reason; the raw body never reaches the owner."""
    out, i = [], 0
    while isinstance(text, str) and (m := _API_ERR.search(text, i)):
        try:
            body, end = json.JSONDecoder().raw_decode(text, m.end())
        except ValueError:
            body, end = {}, len(text)
        err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        why = _API_WHY.get({"rate_limit_error": "429", "overloaded_error": "529"}.get(err.get("type"), m[1]))
        why = pick(lang, *why) if why else clean_line(err["message"], 160) if isinstance(err.get("message"), str) else ""
        out.append(text[i:m.start()] + f"API Error: {m[1]}" + (pick(lang, f"（{why}）", f" ({why})") if why else ""))
        i = end
    return "".join(out) + text[i:] if out else text


def _codex_retry_at(raw: str) -> str | None:

    import re
    m = re.search(r"try again (at|in) ([^.\n()]{1,60}?)\s*(?:[.\n(]|$)", raw, re.I)
    return clean_line(m.group(2), 60) if m else None


def _codex_exit(raw: str) -> str | None:

    import re
    m = re.search(r"Codex 退出了（(-?\d+)）", raw)
    if m:
        return m.group(1)
    return "start" if "Codex（app-server）没有启动" in raw else None


def _codex_relay_hint(kind: str, provider: dict | None, stale: bool, en: bool) -> str:

    out = ""
    if provider and not provider.get("relay") and kind in ("usage", "rate", "quota"):
        out += (" (Agent J's Codex is using OpenAI itself. If you normally use a relay, the background service does not "
                "see that setting: put it in ~/.codex/config.toml as model_provider, not only in your terminal's "
                "environment.)" if en else
                "（Agent J 的 Codex 现在走的是 OpenAI 官方账号。你平时用中转的话，说明后台服务没读到中转配置："
                "把它写进 ~/.codex/config.toml 的 model_provider，别只设在终端的环境变量里。）")
    if stale or (provider and provider.get("relay")):
        out += (" Already topped up or changed the key and still seeing this? Send /clear for a new conversation (it reads "
                "the relay address and key from config.toml again) and resend; if that does not help, run "
                "`agentj agent restart` on the Agent J host." if en else
                "已经充值或换了 key 还报这个：发 /clear 开新对话再试（新对话会重新读 config.toml 里的中转地址和 key）；"
                "还不行就在Agent J 主机上运行 `agentj agent restart`。")
    return out


def codex_failure(raw, model: str | None, lang: str = "zh", provider: dict | None = None, stale: bool = False,
                  retried: bool = False) -> tuple[str, str, str | None]:

    import re
    from .privacy import redact
    if isinstance(raw, dict):
        raw = json.dumps(raw, ensure_ascii=False)
    raw = clean(str(raw or ""), 4000)
    low = raw.lower()
    en = lang == "en"
    blocked = None
    relay = bool(provider and provider.get("relay"))
    where = clean_line(str((provider or {}).get("host") or (provider or {}).get("id") or "?"), 100)
    has = lambda words: any(w in low for w in words)  # noqa: E731
    status = re.search(r"\b(?:status|statusCode|http_status_code|httpStatusCode)\W{0,3}(\d{3})\b|\b(\d{3}) (?:Forbidden|Too Many|Unauthori|Internal|Bad Gateway|Service Unavailable)", raw, re.I)
    code = int(status.group(1) or status.group(2)) if status else None
    exit_code = _codex_exit(raw)
    if "model" in low and ("not supported" in low or "unsupported model" in low):
        match = re.search(r"['\"]([A-Za-z0-9][A-Za-z0-9._/-]{0,99})['\"] model", raw)
        blocked = match.group(1) if match else model
        name = clean_line(blocked or model or "?", 100)
        text = (f"This account cannot use {name}. Tap the model name at the top to choose another."
                if en else f"这个账号用不了 {name}，点顶部模型名换一个。")
        kind = "model"
    elif has(_CODEX_REGION) or code == 451:
        text = ("ChatGPT is not available from where you are (OpenAI does not serve this region). Codex needs a working "
                "proxy/VPN: open Web Terminal on your phone and run `agentj config set proxy.https http://127.0.0.1:7890` (your own proxy "
                "address), then resend. You can also choose one of the registered domestic routes below."
                if en else
                "你所在地区连不上 ChatGPT（OpenAI 不支持这个地区）。Codex 需要可用的代理/VPN：在手机的网页终端（Web Terminal）运行 "
                "`agentj config set proxy.https http://127.0.0.1:7890`（换成你自己的代理地址）后重发。"
                "也可选择下方现有的国内服务商路径。")
        kind = "region"
    elif has(_CODEX_QUOTA) and relay:
        text = (f"Your relay service {where} says the balance/credit is not enough. Top up or check this key's quota in "
                f"{where}'s dashboard, then resend." if en else
                f"你用的中转服务 {where} 说余额/额度不够了。到 {where} 的后台充值或查看这把 key 的额度，再重发。")
        kind = "quota"
    elif has(_CODEX_QUOTA):
        text = ("The OpenAI account behind Codex is out of quota/credits. Top up or check billing at "
                "https://platform.openai.com/settings/organization/billing (API key) or ChatGPT → Settings → Usage, then resend."
                if en else
                "Codex 背后的 OpenAI 账户额度/余额用完了。到 https://platform.openai.com/settings/organization/billing（API key）"
                "或 ChatGPT 设置 → 用量 里充值或查看，再重发。")
        kind = "quota"
    elif has(_CODEX_USAGE) and relay:
        when = _codex_retry_at(raw)
        text = (f"Your relay service {where} reports a usage limit" + (f" (it says: try again {when})" if when else "") +
                f". This is not your ChatGPT account: check balance, plan and limits in {where}'s dashboard, then resend."
                if en else
                f"你用的中转服务 {where} 返回了用量/限额上限" + (f"，恢复时间：{when}" if when else "") +
                f"。这不是 ChatGPT 账号的事：到 {where} 的后台看余额、套餐和限额，处理好再重发。")
        kind = "usage"
    elif (has(_CODEX_RATE) or code == 429) and not has(_CODEX_USAGE):
        again = (" (Agent J already retried once)" if en else "，Agent J 已自动重试过一次") if retried else ""
        text = ((f"Your relay service {where} answered 429 (limit / throttling){again}. It may be a momentary throttle or "
                 f"this key's balance or limit — Codex does not pass on the relay's own words, so the two look the same. "
                 f"Wait a minute or two and resend; if it keeps happening, check balance, limits and this key's group in "
                 f"{where}'s dashboard." if en else
                 f"你用的中转服务 {where} 返回了 429（限额/限流）{again}。可能是它那边瞬时限流，也可能是这把 key 的余额或"
                 f"限额到了——Codex 不转交中转的原话，两种看起来一样。等一两分钟重发；还这样就到 {where} 的后台看余额、"
                 f"限额和这把 key 的分组。") if relay else
                (f"OpenAI answered 429 (rate limited){again}. Usually momentary: wait a minute or two and resend; if it keeps "
                 "happening the usage limit is reached — ChatGPT → Settings → Usage shows when it resets." if en else
                 f"OpenAI 返回了 429（被限流）{again}。多半是瞬时的：等一两分钟重发；一直这样就是用量到上限了，"
                 "ChatGPT 设置 → 用量 里能看到恢复时间。"))
        kind = "rate"
    elif has(_CODEX_USAGE):
        when = _codex_retry_at(raw)
        text = ((f"Codex usage limit reached — it resets {'at' if re.search(r'try again at', raw, re.I) else 'in'} {when}. "
                 if when else "Codex usage limit reached (Codex did not say when it resets; ChatGPT → Settings → Usage shows it). ")
                + "Until then: tap the model name at the top for a lighter model, or switch to Claude Code / OpenCode in Web Terminal on your phone "
                  "(`agentj agent claude` / `agentj agent opencode`)."
                if en else
                (f"Codex 用量到上限了，恢复时间：{when}（Codex 给的时间）。" if when else
                 "Codex 用量到上限了（原文没给恢复时间，可在 ChatGPT 设置 → 用量 里看）。")
                + "等不及的话：点顶部模型名换个更省的模型，或在手机的网页终端里改用 Claude Code / OpenCode"
                  "（`agentj agent claude` / `agentj agent opencode`）。")
        kind = "usage"
    elif has(_CODEX_PLAN):
        text = ("The provider says this account's plan does not include Codex. Check the plan at "
                "https://chatgpt.com/explore/plus, then open AI login rescue → Codex on your phone, follow the device-code card and resend."
                if en else
                "服务商提示这个 ChatGPT 账号的套餐不含 Codex。到 https://chatgpt.com/explore/plus 核对套餐，"
                "再从手机的 AI 登录救援 → Codex 按设备码卡重新登录后重发。")
        kind = "plan"
    elif has(_CODEX_WORKSPACE):
        text = ("Your ChatGPT workspace/organisation does not allow this login to use Codex. Ask your workspace admin to "
                "enable Codex, or choose a personal account through AI login rescue → Codex on your phone, then resend."
                if en else
                "你的 ChatGPT 工作区/组织不允许这个登录使用 Codex。请工作区管理员开通 Codex，"
                "或在手机的 AI 登录救援 → Codex 换成个人账号登录后重发。")
        kind = "workspace"
    elif relay and re.search(r"\b401\b|unauthori[sz]ed|invalid.{0,10}(?:api.?key|token)|incorrect api key", low):
        pid = clean_line(str(provider.get("id") or "?"), 60)
        text = (f"Your relay service {where} rejected the key (401). Check the key [model_providers.{pid}] uses in "
                "~/.codex/config.toml; if it comes from an environment variable, the background service must see it too "
                "(after changing it run `agentj service install` in Web Terminal on your phone)." if en else
                f"你用的中转服务 {where} 拒绝了这把 key（401）。检查 ~/.codex/config.toml 里 [model_providers.{pid}] 用的 key；"
                "key 放在环境变量里的话，后台服务也要读得到（改完在手机的网页终端运行 `agentj service install`）。")
        kind = "auth"
    elif re.search(r"\b401\b|unauthori[sz]ed|authentication.*(?:failed|required)|token.*(?:expired|rejected)|"
                   r"refresh token|sign in again|log ?in again", low):
        from . import harness
        logged_before = harness.codex_login()[0] != "warn"
        expired = logged_before and bool(re.search(r"\b401\b|refresh token|token.*(?:expired|rejected)", low))
        text = (("Codex login has expired. Open AI login rescue → Codex on your phone, follow the device-code card, then resend."
                 if en else "Codex 登录已失效，在手机的 AI 登录救援 → Codex 按设备码卡重新登录后再发。") if expired else
                ("Codex is not logged in yet. Open AI login rescue → Codex on your phone, follow the device-code card, then resend."
                 if en else "还没登录 Codex，在手机的 AI 登录救援 → Codex 按设备码卡登录后再发。"))
        kind = "auth"
    elif has(_CODEX_CONTEXT):
        text = ("This conversation is too long for the model. Send /compact to shrink it (or /clear to start fresh), then resend."
                if en else "这段对话太长，模型装不下了。发 /compact 压缩（或 /clear 重新开始）后再发。")
        kind = "context"
    elif has(_CODEX_POLICY):
        text = ("OpenAI's safety filter stopped this request. Rephrase it and resend, or switch to Claude Code for this task."
                if en else "OpenAI 的安全策略拦下了这条请求。换个说法重发，或这件事改用 Claude Code。")
        kind = "policy"
    elif has(_CODEX_SERVER) or (code is not None and code >= 500):
        text = ("OpenAI's servers are busy or failing right now (not your setup). Wait a few minutes and resend, or tap the "
                "model name at the top to pick another model."
                if en else "OpenAI 服务器这会儿繁忙或出错（不是你这边的问题）。等几分钟再发，或点顶部模型名换个模型。")
        kind = "server"
    elif has(_CODEX_SANDBOX):
        text = ("The sandbox blocked a step Codex tried (a safety fence, not a fault). Ask Agent J to do it another way, "
                "or approve the wider permission when the card asks; `agentj doctor` on the Agent J host shows the fence state."
                if en else
                "沙箱拦下了 Codex 的某一步（这是安全隔离，不是故障）。让 Agent J 换个做法，或在卡片弹出时批准放宽权限；"
                "Agent J 主机上运行 `agentj doctor` 可看隔离状态。")
        kind = "sandbox"
    elif any(word in low for word in ('unsupported_country', 'country, region, or territory', 'region is not supported', 'location is not supported')):
        text = ("The provider reports that this region is unsupported." if en else "模型服务明确报告当前地区不受支持。")
        kind = 'region'
    elif code == 403 or re.search(r"\b403\b|forbidden", low):
        text = ("The provider refused access (403). The response does not establish whether this is account permissions, "
                "a region restriction or a proxy policy. Check the provider's account and access settings."
                if en else
                "模型服务拒绝访问（403），尚不能确认是账户权限、地区限制还是代理策略。请核对服务商的账户与访问设置。")
        kind = "access"
    elif any(w in re.sub(r"（[a-z]*error）", "", low) for w in _CODEX_NETWORK):   # not our own "（TimeoutError）" start wrapper
        text = ("Cannot connect to ChatGPT. Check your proxy/VPN, then resend (the proxy Agent J uses: "
                "`agentj config get proxy.https` in Web Terminal on your phone)."
                if en else "连不上 ChatGPT，检查代理/VPN 后重发（Agent J 用的代理：手机的网页终端运行 `agentj config get proxy.https`）。")
        kind = "network"
    elif exit_code is not None:
        sig = {"-9": "SIGKILL", "137": "SIGKILL", "-15": "SIGTERM", "143": "SIGTERM", "-11": "SIGSEGV", "139": "SIGSEGV"}.get(exit_code)
        if exit_code == "start":
            text = ("Codex did not start. In Web Terminal on your phone run `codex --version` and `agentj doctor`, then `agentj agent restart`."
                    if en else "Codex 没能启动。在手机的网页终端运行 `codex --version` 和 `agentj doctor`，再运行 `agentj agent restart`。")
        else:
            why = (" — killed by the system, often out of memory" if en else "，被系统强制结束，常见是内存不足") if sig == "SIGKILL" else ""
            text = (f"Codex stopped unexpectedly (exit {exit_code}{why}). Just resend once; if it happens again, run "
                    "`agentj doctor` then `agentj agent restart` in Web Terminal on your phone."
                    if en else
                    f"Codex 进程意外退出（退出码 {exit_code}{why}）。先直接重发一次；再出现就在手机的网页终端运行 `agentj doctor`，"
                    "再运行 `agentj agent restart`。")
        kind = "crash"
    elif "没找到 Codex" in raw or "codex: command not found" in low:
        text = ("Codex is not installed on the Agent J host (or not on the service's PATH). Use Web Terminal on your phone to install it, then AI login rescue → Codex for device-code sign-in. Run "
                "`agentj service install`, and resend."
                if en else "这台Agent J 主机上找不到 Codex（或后台服务的 PATH 里没有）。在手机的网页终端装好后，通过 AI 登录救援 → Codex 设备码卡登录；再在网页终端运行 "
                           "`agentj service install` 后重发。")
        kind = "missing"
    else:
        text = ("Codex could not finish this request and the reason was not recognised. Resend once; if it fails again, "
                f"screenshot the Details below and send it to this Agent J's owner or {CODEX_FEEDBACK}."
                if en else
                "Codex 没能完成这条请求，原因没认出来。先直接重发一次；还不行，把下面的「详情」截图，"
                f"发给这台 Agent J 的主人或客服 {CODEX_FEEDBACK}。")
        kind = "other"
    if kind in ("usage", "rate", "quota", "auth"):
        text += _codex_relay_hint(kind, provider, stale, en)
    if kind in ('network', 'region'):
        from .startup_help import domestic_note
        text += '\n' + domestic_note(lang)
    detail = redact(raw).replace("```", "` ` `")
    if detail and provider:
        detail = f"provider: {clean_line(str(provider.get('id') or '?'), 60)}" + (f" ({where})" if provider.get("host") else "") + \
            (" · relay" if relay else " · OpenAI") + "\n" + detail
    return kind, text + ("\n\n" + ("Details" if en else "详情") + ":\n```text\n" + detail + "\n```" if detail else ""), blocked


HARNESS_CMD = {"claude": "claude", "codex": "codex", "opencode": "opencode", "kimi": "kimi", "qwen": "qwen", "dsh": "dsh"}
_CLAUDE_ID = re.compile(r"claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(\[1m\])?", re.I)
# Offered by full id next to Claude Code's own list. Its `opus` / `sonnet` aliases name one version only: 5.5 before 2.1.354,
# 5.6 from there on. The full ids start on both sides (measured on 2.1.337 and 2.1.354).
CLAUDE_FULL_IDS = ("claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-5", "claude-sonnet-5-5")


def claude_id(mid) -> str | None:
    """The Claude model an id names, whoever spells it: `claude-opus-5-5-20260501`, `us.anthropic.claude-opus-5-5-v1:0` →
    `claude-opus-5-5`; `[1m]` stays, it is another choice. For comparing and naming only, never an id to send."""
    from .usage import norm_model
    n = norm_model(mid)
    if n is None:
        return None
    n = re.sub(r"-v\d+(?::\d+)?$", "", re.sub(r"^[a-z-]+\.anthropic\.", "", n)) + ("[1m]" if mid.strip().lower().endswith("[1m]") else "")
    return n if _CLAUDE_ID.fullmatch(n) else None


def claude_channel(mid) -> bool:
    """A Claude model in a cloud's or gateway's own spelling (Bedrock, Vertex, `anthropic/…`): official ids may not work there."""
    return claude_id(mid) is not None and not _CLAUDE_ID.fullmatch(mid.strip())


def claude_row_name(m: dict) -> str:
    """A `list_models` row's name with its version ("Opus" → "Opus 5.5"), so it is not mistaken for another version of it."""
    name = str(m.get("displayName") or m["value"])
    if m["value"] != "default" and not re.search(r"\d", name):
        name = pretty_model(claude_id(m.get("resolvedModel"))) or name
    return name


def claude_missing(rows: list[dict]) -> list[str]:
    """CLAUDE_FULL_IDS that Claude Code's list (`id`, `resolved`) does not already reach. A family is only completed when the
    list serves it as a Claude model: a provider profile that maps `opus` to another vendor's model gets nothing added. Nor does
    a list with any row in a cloud channel's spelling: which versions it serves, and under what id, is not known here."""
    if any(claude_channel(x) for r in rows for x in (r["id"], r.get("resolved"))):
        return []
    named = [r for r in rows if r["id"] != "default"]
    have = {claude_id(x) or x for r in named for x in (r["id"], r.get("resolved")) if x}
    families = {m.group(1).lower() for x in have if (m := _CLAUDE_ID.fullmatch(x))}
    return [x for x in CLAUDE_FULL_IDS if x not in have and x.split("-")[1] in families]


def claude_output(ev: dict) -> bool:
    """P230: is this Claude Code stream-json event the model's own output — an `assistant` message (not `<synthetic>`: a
    local command's text, an API error, or the kept segment replayed after a compaction) with a non-empty text block or a tool_use block, or a partial-message `stream_event`
    starting a text / tool_use block? Thinking is not output."""
    t = ev.get("type")
    if t == "stream_event":
        e = ev.get("event") if isinstance(ev.get("event"), dict) else {}
        b = e.get("content_block") if isinstance(e.get("content_block"), dict) else {}
        return e.get("type") == "content_block_start" and b.get("type") in ("text", "tool_use")
    if t != "assistant":
        return False
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
    if msg.get("model") == "<synthetic>":
        return False
    return any(isinstance(b, dict) and (b.get("type") == "tool_use" or b.get("type") == "text" and isinstance(b.get("text"), str)
                                        and b["text"].strip()) for b in msg.get("content") or [])


def pretty_model(mid) -> str | None:

    m = _CLAUDE_ID.fullmatch(mid.strip()) if isinstance(mid, str) else None
    if not m:
        return None
    return f"{m.group(1).capitalize()} {m.group(2)}{'.' + m.group(3) if m.group(3) else ''}{' (1M)' if m.group(4) else ''}"


def tty_waiting(pid: int) -> bool:

    try:
        names = os.listdir("/proc")
    except OSError:
        return False
    for n in names:
        if not n.isdigit():
            continue
        try:
            with open(f"/proc/{n}/stat", "rb") as f:
                rest = f.read().rsplit(b")", 1)[1].split()
            if int(rest[3]) != pid:          # field 6: session id
                continue
            with open(f"/proc/{n}/wchan") as f:
                wchan = f.read()
        except (OSError, IndexError, ValueError):
            continue
        if "tty" in wchan:                   # n_tty_read / tty_read: waiting for someone to type
            return True
    return False


def stall_text(kind: str, reason: str, excerpt: str, secs: int, lang: str = "zh") -> str:

    cmd = HARNESS_CMD.get(kind, kind)
    en = lang == "en"
    shown = ("\n```text\n" + excerpt.replace("```", "` ` `") + "\n```") if excerpt else ""
    if reason in ("tty", "prompt"):
        return (f"Agent J has been waiting {secs} s for an answer in a terminal on the Agent J host — chat cannot answer that terminal prompt directly."
                f"{' It printed:' if shown else ''}{shown}\nOpen Web Terminal on your phone: run `agentj agent {kind}` (answers the one-time "
                f"setup ahead), or run `{cmd}` once in the working folder and answer it there; then send the message again."
                if en else
                f"Agent J 卡在Agent J 主机终端里的一个确认上（已等 {secs} 秒），聊天区不能直接回答那个终端提示。{'它显示的是：' if shown else ''}{shown}\n"
                f"在手机的网页终端处理：运行 `agentj agent {kind}`（预先完成首次设置），或在工作目录里运行一次 `{cmd}` 把它答掉；然后在手机上重发这条消息。")
    return (f"No answer from Agent J for {secs} s; its process is still running. It may be thinking for a long time, or the "
            f"connection to the model service is very slow. If nothing changes: open Web Terminal on your phone and run `agentj doctor`, or tap Stop "
            f"and send again." if en else
            f"Agent J 已经 {secs} 秒没有任何回应，进程还在运行：可能在长时间思考，也可能连模型服务很慢。"
            f"一直没有动静的话：在手机的网页终端运行 `agentj doctor` 查看，或在手机上按「停止」后重发。")


async def _say_handing(agent, send) -> None:
    """The words are about to leave the host's queue: on the disk first, so a restart never hands them over twice."""
    host = getattr(agent, "host", None)
    if hasattr(type(host), "say_handing"):          # serve's Host; a stand-in host records nothing
        await host.say_handing(send)


class Agent:

    def readiness(self) -> dict:
        """Adapters without a native transport probe are unverified, not disconnected."""
        return {"ready": False, "code": "unverified"}

    kind = "?"
    halt_quiet = False
    halt_note = None

    def cannot_halt(self, text: str) -> None:

        self.halt_note = text
        if not self.halt_quiet:
            self.host.agent_notice(text)

    def __init__(self, host, cfg: dict):
        # Main adapters share the host model/effort configuration; workflow CEOs
        # receive their own configuration and must not mutate the main session.
        self.host, self.cfg = host, dict(cfg) if cfg.get("_workflow_ceo") else cfg
        if not cfg.get("_workflow_ceo"):
            self.cfg["dir"] = str(main_identity.working_root(cfg))
        self.q: asyncio.Queue[str] = asyncio.Queue()
        self.status = "idle"
        self.task: asyncio.Task | None = None
        self.halting = False
        self.ended: set = set()       # processes serve ended on purpose: their exit is not news (no notice)
        self.turn_proc = None         # the process the running turn talks to (an older one's exit cannot end it)
        self.cur_send = None          # the phone's `say` this turn delivers (compose.Send), None for anything else
        self.lock_cmd: Cmd | None = None
        self.cur_cmd = None           # the command (Cmd) running now — F24 shows its progress on that page
        self.models_cache: list = []  # §10.11: [{"id", "name", "efforts"}] as the harness listed them
        self.touched = False
        self.fresh = False

    def set_status(self, s: str) -> None:
        if s != self.status:
            self.status = s
            self.host.agent_status(s)

    def submit(self, text) -> None:
        from . import continuation
        continuation.accepted(self, text)
        present = getattr(self.host, "queue_pending", None)
        if callable(present) and not self.cfg.get("_workflow_ceo"):
            present(text)
        self.q.put_nowait(text)

    def submit_first(self, item) -> None:
        """0385: a host turn that must reach the harness before anything already waiting (the compaction recovery prompt
        goes ahead of an owner message sent while the compaction ran). Never steered; same presentation as submit."""
        present = getattr(self.host, "queue_pending", None)
        if callable(present) and not self.cfg.get("_workflow_ceo"):
            present(item)
        self.q.put_nowait(item)
        self.q._queue.rotate(1)        # the item just appended moves to the head; a waiting getter takes it the same

    async def native_hold(self, send=None) -> None:
        pass

    async def settle_inserts(self) -> None:
        """The turn is over: messages that went into it (claude_steer) get their answer or their own turn."""

    def handed_over(self) -> bool:
        """A message in the harness's hands is about to open the next turn (claude_steer)."""
        return False

    async def skip_steered(self, send) -> bool:
        if not getattr(send, "steering", False):
            return False
        async with send.lock:
            pass
        return send.state != "pending"

    def start(self) -> None:
        self.task = asyncio.create_task(self.run())

    def meter(self, **kw) -> None:

        current = getattr(self.host, "agent", None)
        if self.cfg.get("_workflow_ceo") or (current is not None and current is not self):
            return
        fn = getattr(self.host, "meter_update", None)
        if fn:
            fn(**kw)

    def own_turns(self) -> bool:
        """The owner's chat Agent (its turns are the phone's pages), not a scheduled run's throw-away one."""
        current = getattr(self.host, "agent", None)
        return (current is None or current is self) and not (self.cfg.get("_workflow_ceo") or getattr(self, "research", False) or getattr(self, "persist", True) is False)

    def use_put(self, key: str, toks: dict | None = None, usd=None, model=None) -> None:
        """P204 (§29): this turn's spend as the harness reported it; each key's value replaces its last one."""
        if not self.own_turns():
            from . import usage
            if getattr(self, "task_turn", None) is None:
                self.task_turn = usage.Turn(self.kind)
            self.task_turn.put(key, toks, usd, model)
            return
        fn = getattr(self.host, "turn_use", None)
        if fn:
            fn(key, toks, usd, model)

    def use_phase(self, ph: str | None, tool: str | None = None) -> None:
        """P204 (§29): "tool" while a tool runs, "gen" while the model writes — the phone's status line tells them apart."""
        if self.own_turns():
            fn = getattr(self.host, "agent_phase", None)
            if fn:
                fn(ph, tool)
        elif getattr(self, "task_turn", None) is not None:
            self.task_turn.set_phase(ph)

    def _auth_signal(self, text) -> None:

        fn = getattr(self.host, "auth_signal", None)
        if fn and not self.cfg.get("_workflow_ceo"):
            fn(self.kind, text)

    def switch_hello(self):
        from .switch_harness import HelloSend

        send = self.cur_send
        if isinstance(send, HelloSend) and send.issued_at is not None and getattr(self.host, "agent", None) is self:
            return send
        return None

    def record_hello_error(self, reason: str | None) -> bool:
        send = self.switch_hello()
        if send is None:
            return False
        self._hello_error = {"at": send.issued_at, "reason": reason or "no_reply"}
        self.host.turn_failed()
        return True

    def fail_notice(self, text: str, *, recovery=False) -> None:

        from . import fallback
        signal = fallback.API_CREDIT_LOW if fallback.credit_low(text) else None
        if signal:
            text = fallback.credit_help(getattr(self.host, "lang", self.cfg.get("language", "zh")))
        else:
            text = api_brief(text, getattr(self.host, "lang", "zh"))
        fn = getattr(self.host, "turn_failed", None)
        if fn:
            fn()
        capture, kind = getattr(self.host, "fallback_failure", None), self.__dict__.pop("fail_kind", None)
        if capture:     # R-0109 R1: the type the adapter read from the harness (fail_kind), for the Default Agent's classifier
            capture(signal or text, kind) if kind else capture(signal or text)
        own = getattr(self.host, "owner_failure", None)
        if not recovery and own and self.own_turns() and own(text):   # never a task / avatar / busy runner's failure
            return
        notice = getattr(self.host, "agent_recovery_notice", None) if recovery else None
        (notice or self.host.agent_notice)(text)

    def local_fail(self, text: str) -> None:

        fn = getattr(self.host, "turn_failed", None)
        if fn:
            fn()
        self.local_only(text)

    def local_only(self, text: str) -> None:

        fn = getattr(self.host, "local_notice", None)
        (fn or self.host.agent_notice)(text)

    async def deliver(self, fn):

        s = self.cur_send
        if s is None:
            r = await fn()
            if r is not False and r is not UNCERTAIN:
                self._heal_delivered()
            return r
        async with s.lock:
            if s.state == "pending":
                await _say_handing(self, s)          # first: every check below still counts at the moment of the write
            if getattr(s, 'official_notice_id', None):
                from . import notices
                if not notices.active(self.host.st, s.official_notice_id):
                    self.host.official_pending.pop(s.official_notice_id, None)
                    raise Withdrawn()
            if getattr(s, "recovery_checkpoint", False) and s.state not in ("pending", "cancelled"):
                raise Withdrawn()                  # never call a one-use guard again on a native retry
            prepare = getattr(s, "delivery_prepare", None)
            if s.state == "pending" and prepare is not None and not await prepare():
                s.state = "cancelled"
                raise Withdrawn()
            guard = getattr(s, 'delivery_allowed', None)
            if s.state == "cancelled" or (callable(guard) and not guard()):
                s.state = "cancelled"
                raise Withdrawn()
            if estopped(self.host):
                drop_stopped(self.host, s)
                raise Withdrawn()
            if s.state == "delivered":          # a retry of the same message after the process died
                if hasattr(s, "failover_deliveries"):
                    s.failover_deliveries += 1
                return await fn()
            s.state = "delivering"
            if getattr(getattr(self.host, "failover", None), "current", None):
                s.failover_deliveries = 1 + getattr(s, "failover_deliveries", 0)
            try:
                r = await fn()
            except BaseException:
                # P33-X08: the write raised part-way — the harness may already have the message. Never `failed` (that
                # would let a withdraw answer `cancelled` and release attachments the Agent may be reading).
                s.state = "uncertain"
                fn3 = getattr(self.host, "say_uncertain", None)
                if fn3:
                    fn3(s)
                raise
            s.state = "uncertain" if r is UNCERTAIN else "failed" if r is False else "delivered"
            if s.state == "delivered":
                self._heal_delivered()
        if s.state == "uncertain":
            fn3 = getattr(self.host, "say_uncertain", None)
            if fn3:
                fn3(s)
            return r
        fn2 = getattr(self.host, "say_delivered", None)
        if fn2 and s.state == "delivered":
            fn2(s)
        return r

    def _heal_delivered(self) -> None:
        heal = getattr(self.host, "turn_heal", None)     # 0269: proof that a message reached the harness after a heal
        if heal is not None and not self.cfg.get("_workflow_ceo"):
            with contextlib.suppress(Exception):
                heal.delivered(self)

    @contextlib.asynccontextmanager
    async def _command_lock(self, cmd):
        self.lock_cmd = cmd
        try:
            notify = getattr(self.host, "workflow_cmd_waiting", None)
            if notify:
                notify(cmd)
            async with getattr(self.host, "turn_lock", None) or contextlib.nullcontext():
                started = getattr(self.host, "cmd_lock_acquired", None)
                if started:
                    started(cmd)
                yield
        finally:
            self.lock_cmd = None

    async def run(self) -> None:
        from .hold import keep
        while True:
            text = await self.q.get()
            if keep(self, text):
                continue
            if getattr(text, "sid", None) is not None:      # a phone's say (compose.Send): wait for its transcripts
                send = text
                if not await send.wait_ready() or send.state == "cancelled" or await self.skip_steered(send):
                    if self.q.empty() and self.status == "working":
                        self.set_status("down" if self.is_down() else "idle")
                    continue
                await self.native_hold(send)     # 0311: still queued
                async with getattr(self.host, "turn_lock", None) or contextlib.nullcontext():
                    if send.state == "cancelled":
                        if self.q.empty() and self.status == "working":
                            self.set_status("down" if self.is_down() else "idle")
                        continue
                    self.halting = False
                    self.cur_send = send
                    self.set_status("working")
                    if hasattr(self.host, "agent_turn_start"):
                        self.host.agent_turn_start(send.text, send)
                    try:
                        from . import default_agent, plaza_task
                        await self._identity_refresh()
                        if send.state == "pending" and getattr(self.host, "_da", None):
                            await _say_handing(self, send)    # the default agent's session reads it before `deliver`
                        if not (send.text or "").strip():   # F27: never an empty prompt (compose.render always names the files)
                            send.state = "failed"
                            self.fail_notice("这条消息是空的（没有文字，附件也没整理出来），没有发给 Agent J。")
                        elif not await plaza_task.dispatch(self.host, send) and (t := await default_agent.route(self, send)) is not None:
                            await self.watched(self.turn(t))
                            await default_agent.replied(self, send)
                    except asyncio.CancelledError:
                        raise
                    except Withdrawn:
                        pass
                    except Exception as e:  # noqa: BLE001 — an adapter bug costs one turn, never serve
                        self.fail_notice(f"Agent J 出错（{type(e).__name__}），这条没有完成。")
                    finally:
                        if not asyncio.current_task().cancelling():
                            from .fallback import after_failure
                            await after_failure(self.host, self)
                        if not asyncio.current_task().cancelling():
                            from .silent import finish_agent_reply
                            finish_agent_reply(self.host)
                        if not asyncio.current_task().cancelling():
                            await self.settle_inserts()
                        completed = getattr(send, 'completed', None)
                        if completed and not asyncio.current_task().cancelling():
                            try:
                                await completed()
                            except Exception as exc:
                                self.host.st.log('task_receipt_failed', error=type(exc).__name__)
                                self.host.agent_notice('任务回执未发出 / Task receipt was not sent')
                        if getattr(self.host, "peers", None) is not None:
                            await self.host.peers.xfer.broker.drain()
                        self.cur_send = None
                    self.host.agent_turn_end()
                    try:                                    # P59: context nearly full → the handover before the harness
                        if not self.isolation_pending and not self.handed_over():
                            await compactprep.proactive(self)   # runs on the current process, before the next turn
                    except asyncio.CancelledError:
                        raise
                    except Exception:  # noqa: BLE001 — never costs the queue
                        self.host.st.log("compact_auto_prep", agent=self.kind, result="error")
                    if self.q.empty():
                        self.set_status("down" if self.is_down() else "idle")
                continue
            if isinstance(text, Cmd):
                if text.cancelled:
                    if text.name == "compact":
                        compact_status.event(self.host, "cancelled", why=getattr(text, "cancel_why", None) or "withdrawn")
                    if self.q.empty() and self.status == "working":
                        self.set_status("down" if self.is_down() else "idle")
                    continue
                async with self._command_lock(text):
                    if text.cancelled:
                        if text.name == "compact":
                            compact_status.event(self.host, "cancelled", why=getattr(text, "cancel_why", None) or "withdrawn")
                        if self.q.empty() and self.status == "working":
                            self.set_status("down" if self.is_down() else "idle")
                        continue
                    text.started = True
                    self.halting = False
                    if text.name == "model_set":            # the phone's pill (§10.11): no card, a model_res + meter
                        try:
                            if self.isolation_pending:
                                await self._identity_refresh()
                            why = await self.model_set(text.data or {})
                        except asyncio.CancelledError:
                            raise
                        except Exception:  # noqa: BLE001
                            why = "unsupported"
                        self.host.model_set_done(text, why)
                        if self.q.empty():
                            self.set_status("down" if self.is_down() else "idle")
                        continue
                    self.cur_cmd = text              # F24: compactprep shows its progress on this command's page
                    try:
                        if self.isolation_pending:
                            await self._identity_refresh()
                        from . import command_queries
                        from . import self_compact
                        res = self_compact.guard(self, text)
                        if res is None:
                            if text.name == "compact":       # fix/compact-queue-1129: `capability compact status`
                                compact_status.event(self.host, "started", self_compact=bool((text.data or {}).get("self_compact")))
                            res = await command_queries.execute(self, text.name, text.arg) if command_queries.applies(self) else await self.command(text.name, text.arg)
                            if text.name == "compact":
                                compact_status.event(self.host, "done", result=getattr(res, "kind", None))
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:  # noqa: BLE001 — a command bug costs one card, never serve
                        res = Result(f"命令出错（{type(e).__name__}）。", "error")
                    finally:
                        self.cur_cmd = None
                    self.host.cmd_done(text, res)
                    if self.q.empty():
                        self.set_status("down" if self.is_down() else "idle")
                continue
            async with getattr(self.host, "turn_lock", None) or contextlib.nullcontext():
                self.halting = False
                self.set_status("working")
                if hasattr(self.host, "agent_turn_start"):
                    self.host.agent_turn_start(text)
                try:
                    await self._identity_refresh()
                    await self.watched(self.turn(text))
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — an adapter bug costs one turn, never serve
                    self.fail_notice(f"Agent J 出错（{type(e).__name__}），这条没有完成。")
                from .fallback import after_failure
                await after_failure(self.host, self)
                self.host.agent_turn_end()
                if self.q.empty():
                    self.set_status("down" if self.is_down() else "idle")

    def touch(self) -> None:

        self.touched = True
        self.ever_touched = True               # 0269: this adapter reports events (the turn watchdog may judge silence)
        self.event_at = time.monotonic()

    def first_output(self) -> None:
        if getattr(self, "out_seen", False) or (getattr(self, "cfg", None) or {}).get("_workflow_ceo"):
            return
        self.out_seen = True
        fn = getattr(self.host, "agent_first_out", None)
        if fn:
            fn()

    async def watched(self, coro):

        self.touched = False
        self.out_seen = False
        self.event_at = time.monotonic()       # 0269: the turn's event clock starts with the turn
        w = asyncio.create_task(self._stall_watch())
        try:
            return await coro
        finally:
            w.cancel()

    def _asks_open(self) -> bool:
        asks = getattr(self.host, "asks", None)
        return isinstance(asks, dict) and any(not a.fut.done() and getattr(a, "parked", False) is not True
                                              for a in asks.values() if hasattr(a, "fut"))

    async def _stall_watch(self) -> None:
        start = time.monotonic()
        with contextlib.suppress(asyncio.CancelledError):
            while True:
                await asyncio.sleep(STALL_TICK)
                if self.touched or self.halting:
                    return
                if self._asks_open():            # a card is on the phone: that card is what everyone waits for
                    start = time.monotonic()
                    continue
                waited = time.monotonic() - start
                if waited < STALL_SECS:
                    continue
                found = self.stall_probe()
                if found == "skip":              # already told (e.g. the model-service retry card)
                    return
                if found is None and not (self.fresh and waited >= STALL_QUIET_SECS):   # fresh: set by the spawn
                    continue
                reason, excerpt = found or ("quiet", "")
                self.host.st.log("agent_stall", agent=self.kind, reason=reason, ms=int(waited * 1000))
                self.local_only(stall_text(self.kind, reason, excerpt, int(waited), getattr(self.host, "lang", "zh")))
                return

    def stall_probe(self):

        p = getattr(self, "proc", None)
        if p is None or p.returncode is not None:
            return None
        return ("tty", self.printed_tail()) if tty_waiting(p.pid) else None

    def printed_tail(self) -> str:

        raw = (getattr(self, "raw_tail", "") or "") + "\n" + (getattr(self, "err_tail", "") or "")
        lines = [ln for ln in raw.splitlines() if ln.strip()][-6:]
        if not lines:
            return ""
        from .privacy import redact
        return clean(redact("\n".join(lines)), 600)

    async def halt(self, clear_queue: bool = True, expected_target=None) -> bool:

        if expected_target is not None:
            if not expected_target.live(self):return False
            from . import continuation
            continuation.invalidate(self)
            return bool(await self.interrupt_request(expected_target.proc,expected_target=expected_target))

        from . import continuation, default_agent
        continuation.invalidate(self)
        if isinstance(d := getattr(getattr(self, 'host', None), '_da', None), default_agent.Session) and d.oc is not self:
            await d.end()                    # R-0109: any stop / estop ends the Default Agent (also after a harness switch)
        if clear_queue:
            for _, item in vars(self).pop("held", ()):
                self.q.put_nowait(item)
            while not self.q.empty():
                item = self.q.get_nowait()
                fn = getattr(self.host, "queue_dropped", None)
                if fn:
                    fn(item)
        roster = self.__dict__.get("claude_children")
        busy = self.status == "working" or roster is not None and roster.first is not None and roster.live()
        p = getattr(self, "proc", None)
        if p is None or p.returncode is not None:
            return busy
        self.halting = True                  # the adapter says nothing about the process it was told to end
        p._agentj_requested_stop = True      # survives watcher cleanup while startup HTTP calls unwind
        self.ended.add(p)
        with contextlib.suppress(Exception):
            await self.interrupt_request(p)
        td = getattr(self, "turn_done", None)
        if td is not None:
            td.set()
        if getattr(self, "proc", None) is p:
            self.proc = None
        _signal_tree(p, signal.SIGTERM)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(p.wait(), 5)
        _signal_tree(p, signal.SIGKILL)
        return busy

    async def interrupt_request(self, p) -> None:
        pass

    def is_down(self) -> bool:
        return False

    def session_open(self) -> bool:

        return True

    def phase(self) -> str:

        if self.is_down():
            return "failed"
        if self.status != "working":
            return "idle"
        p = getattr(self, "proc", None)
        alive = p is not None and getattr(p, "returncode", 0) is None
        if alive and tty_waiting(p.pid):
            return "prompt"
        if self._asks_open():
            return "approval"
        return "turn" if alive and self.session_open() else "starting"

    def err_kind(self) -> str | None:

        return None

    def perm_lost(self) -> None:
        pass

    def launch_argv(self, argv: list[str]) -> list[str] | None:

        self._fence_failure = None
        self.isolation_paused = self.isolation_override = False
        if self.start_refused():
            return None
        self.isolation_effective = False
        if not self.cfg.get("fence", True):
            return fence.ro_wrap(self.host.st, argv, self.cfg["dir"], allow_docker=self.cfg.get("docker", False))
        why = fence.problem(self.host.st, self.cfg["dir"])
        if why:
            self._fence_failure = why
            self.host.st.log("agent_fence_fail", agent=self.kind, reason=why, status="refused")
            return None
        wrapped = fence.wrap(self.host.st, argv, self.cfg["dir"], allow_docker=self.cfg.get("docker", False))
        self.isolation_effective = True
        return wrapped

    def start_refused(self) -> bool:
        """0311: launch_block before any argv is built (the identity prompt raises on a bad core)."""
        from . import work_root_fix
        if not self.cfg.get("_workflow_ceo") and not work_root_fix.is_shared(self.cfg):
            self.start_block = why = main_identity.launch_block(self.cfg, self.host.st)
            if why:
                self.host.st.log("agent_identity_fail", agent=self.kind, reason="core_or_root_invalid", why=why)
                text = main_identity.block_notice(why, self.kind, getattr(self.host, "lang", "zh"))
                own = getattr(self.host, "owner_failure", None)
                if own and self.own_turns() and own(text):
                    self.host.turn_failed()
                else:
                    self.local_fail(text)
                if hasattr(self.host, "_fallback_used") and self.own_turns():
                    self.host._fallback_used = True
                if why.startswith("root_"):
                    work_root_fix.offer_notice(self.host, why)
                return True
        return False

    async def authorized_launch_argv(self, argv: list[str]) -> list[str] | None:
        await asyncio.to_thread(fence.problem if self.cfg.get("fence", True) else fence.ro_problem, self.host.st, self.cfg["dir"])
        wrapped = self.launch_argv(argv)
        why = getattr(self, "_fence_failure", None)
        if wrapped is not None or not why or self.cfg.get("_workflow_ceo"):
            return wrapped
        if self.cfg.get("_isolation_strict"):
            self.isolation_paused = True
            self.fail_notice(pick(getattr(self.host, "lang", "zh"),
                                  "隔离环境无法启动，Agent 已暂停。请修复隔离环境，或在设置中确认关闭隔离。",
                                  "Isolation could not start. The Agent is paused. Repair isolation or confirm turning it off in Settings."))
            return None
        # Keep the phone available when the harness is down. This grant is consumed
        # by THIS spawn only: no configuration write and no remembered permission.
        answer = await self.host.ask("SandboxOnce", {"reason": why}, batch=False)
        if answer.get("behavior") == "allow":
            self.host.st.log("agent_unfenced_once", agent=self.kind, reason=why)
            self.isolation_override = True       # 0311 (F6): until the next launch — the status says so, not "next message"
            return argv
        self.fail_notice(pick(getattr(self.host, "lang", "zh"),
                              "沙箱不可用，未启动。修复隔离后再试，或在手机上用通行密钥批准本次不隔离运行。",
                              "Sandbox unavailable; not started. Repair isolation or approve one launch on the phone with a passkey."))
        return None

    async def turn(self, text: str) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(BaseException):
                await self.task

    # ------------------------------------------------ slash commands (slash.py)
    def passthrough(self, name: str) -> bool:

        return False

    async def command(self, name: str, arg: str) -> Result:
        fn = getattr(self, "cmd_" + name, None) if name in slash.WHITELIST + slash.INTERNAL else None
        if fn is None:
            return Result(slash.refuse(self.cfg.get("language", "zh")), "refused")
        if name == "compact" and compactprep.applies(self):    # F24: the handover first, then the compaction as before
            return await compactprep.compact(self, fn, arg)
        if name == "clear" and compactprep.applies(self):
            key = compactprep.session_key(self)
            res = await fn(arg)
            if res.undo:
                compactprep.cleared(self, key)
            return res
        return await fn(arg)

    async def drop_conversation(self) -> None:
        pass

    # ------------------------------------------------ A1 (P44): the injected main identity changed (the owner's language)
    identity_stale = False
    start_block = None
    _private_key = None

    def identity_changed(self) -> None:

        if not self.cfg.get("_workflow_ceo"):
            self.identity_stale = True

    async def _clean_generation(self):
        pass

    async def _identity_refresh(self) -> None:
        await self._clean_generation()
        if self.restart_pending:              # P59 (A167): an owned-harness restart asked for while a turn ran (or idle)
            if self.isolation_pending:
                await self.native_hold()      # 0311: a turn Claude's background children opened ends first (HOLD_MAX)
            self.restart_pending = self.isolation_pending = False
            p = getattr(self, "proc", None)
            if p is not None and p.returncode is None and self.owns_harness():
                self.host.st.log("agent_restart", agent=self.kind, reason=self.restart_why)
                await self._end_proc()        # the next spawn resumes the same conversation with the new environment
                self.halting = False
        if not self.cfg.get("_workflow_ceo") and (self.cfg.get("private_instructions_file") or self._private_key is not None):
            from .private_instructions import load, generation
            got = load(self.cfg.get("private_instructions_file") or "")
            key = got["digest"] if got["ok"] else got["reason"]
            if self._private_key is not None and key != self._private_key:
                self.identity_stale = True
            if self._private_key != key:
                generation(self.host.st, got)     # metadata-only log; never fails the turn
            self._private_key = key
        if self.identity_stale:
            self.identity_stale = False
            await self.reload_identity()
            self.halting = False

    # ------------------------------------------------ P59 (A167): restart the harness Agent J owns, conversation kept
    restart_pending = False
    restart_why = ""
    isolation_pending = False

    def owns_harness(self) -> bool:

        return self.cfg.get("session_mode") != "shared" and hasattr(self, "proc")

    def request_restart(self, why: str) -> str:

        p = getattr(self, "proc", None)
        if p is None or p.returncode is not None:
            return "next_start"
        self.restart_pending, self.restart_why = True, why[:32]
        return "next_turn"

    async def reload_identity(self) -> None:
        pass

    async def _end_proc(self) -> None:
        p = getattr(self, "proc", None)
        if p is not None and p.returncode is None:
            self.halting = True
            self.ended.add(p)
            if getattr(self, "proc", None) is p:
                self.proc = None
            _signal_tree(p, signal.SIGTERM)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(p.wait(), 5)
            _signal_tree(p, signal.SIGKILL)

    async def cmd_clear(self, arg: str) -> Result:
        st = self.host.st
        old = st.agent_session(self.kind)
        if not old:
            return Result(humane.of(self, "clear.noop"), "info", sep=True)
        await self.drop_conversation()
        st.set_agent_session(self.kind + ".prev", old)
        st.set_agent_session(self.kind, None)
        return Result(humane.of(self, "clear.kept"), sep=True, undo=True)

    def record_session(self, sid: str) -> None:

        st = self.host.st
        cleared = not st.agent_session(self.kind) and bool(st.agent_session(self.kind + ".prev"))
        st.set_agent_session(self.kind, sid)
        if hasattr(self, "_start_account"):
            claude_account_resume.record(st, self.kind, sid, self._start_account)
        if cleared:
            self.host.clear_resume(self.kind, sid)

    async def cmd_undo_clear(self, arg: str) -> Result:

        st = self.host.st
        prev = st.agent_session(self.kind + ".prev")
        if not prev:
            return Result(humane.of(self, "undo.none"), "error")
        if st.agent_session(self.kind):
            st.set_agent_session(self.kind + ".prev", None)
            return Result(humane.of(self, "undo.late"), "error")
        await self.drop_conversation()
        st.set_agent_session(self.kind, prev)
        st.set_agent_session(self.kind + ".prev", None)
        return Result(humane.of(self, "undo.done"), sep=True)

    async def cmd_help(self, arg: str) -> Result:
        return Result(slash.HELP)

    # ------------------------------------------------ model and effort pill (PROTOCOL §10.11)
    EFFORTS: tuple | None = None      # the harness's effort levels when its model list does not say (None = no effort)

    @property
    def models_cache(self) -> list:
        from . import model_catalog
        native = getattr(self, "_native_models_cache", [])
        providers = {m["id"].split("/", 1)[0] for m in native if "/" in m.get("id", "")}
        current = next((d.get("model") for d in (getattr(self, "cfg", {}), getattr(self, "thread", {}),
                       getattr(self, "human", {})) if isinstance(d, dict) and d.get("model")), None)
        rows = model_catalog.models(self.kind, native, blocked=getattr(self, "_hidden_models", ()),
                                    allowed_providers=providers if self.kind == "opencode" else None, current=current)
        unavailable = set(getattr(self, "unavailable_models", ())) | set(getattr(self, "_disabled_models", ()))
        for row in rows:
            if row["id"] in unavailable:
                row["disabled"] = True
        return rows

    @models_cache.setter
    def models_cache(self, rows):
        self._native_models_cache = rows

    def cur_model(self) -> str | None:
        return self.cfg.get("model")

    def cur_effort(self) -> str | None:
        return self.cfg.get("effort")

    async def list_models(self) -> list[dict]:

        if not getattr(self, "_native_models_cache", []):
            with contextlib.suppress(Exception):
                await self.refresh_models()
        return self.models_cache

    def efforts_for(self, model: str | None, models: list[dict]):
        for m in models:
            if m["id"] == model:
                return m.get("efforts")
        return list(self.EFFORTS) if self.EFFORTS else None

    async def model_set(self, d: dict) -> str | None:

        if d.get("default") is True:
            await self.apply_model(None, None, default=True)
            return None
        model, effort = d.get("model"), d.get("effort")
        models = await self.list_models()
        if model is not None and (not isinstance(model, str) or not slash.MODEL_RE.match(model)
                                  or (models and model not in {m["id"] for m in models})):
            return "unknown_model"
        if effort is not None:
            eff = self.efforts_for(model or self.cur_model(), models)
            if not eff:
                return "unsupported"
            if effort not in eff:
                return "unknown_effort"
        if model is None and effort is None:
            return None
        return await self.apply_model(model, effort)

    async def apply_model(self, model: str | None, effort: str | None, default: bool = False) -> str | None:

        if default:
            if self.host.set_model(None) is False:
                return "stopped"
            if self.host.set_effort(None) is False:
                return "stopped"
        if model is not None:
            if self.host.set_model(model) is False:
                return "stopped"
        if effort is not None:
            if self.host.set_effort(effort) is False:
                return "stopped"
        self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()), effort=self.cur_effort())
        return None

    def model_name(self, model: str | None) -> str | None:
        for m in self.models_cache:
            if m["id"] == model:
                return m["name"]
        return None

    async def refresh_models(self) -> None:
        pass


def source_root() -> str | None:

    import site
    root = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    installed = {os.path.realpath(p) for p in site.getsitepackages() + [site.getusersitepackages()]}
    return None if root in installed else root


def hook_settings(extra: list | None = None, research: bool = False, warnings: bool = True, harness: bool = False,
                  real_delete: bool = False, *, file_show_admission: bool = False) -> dict:

    cmd = (f"{shlex.quote(sys.executable)} -P -m agentj.danger hook {danger.encode_extra(extra or [])}"
           + (" research" if research else "")
           + ("" if warnings else " policy-only")
           + (" harness" if harness and not research else "")
           + (" real-delete" if real_delete else "")
           + (" file-show-admission" if file_show_admission and not research else "")
           + " || exit 2")          # the hook cannot start → a blocking error: the call does not run (fail closed)
    out = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]},
           "disableAllHooks": False}
    if harness and not research:
        out["sandbox"] = {"enabled": False}
    return out


def with_reminder(settings: dict, cfg: dict) -> dict:

    if cfg.get("_workflow_ceo"):
        return settings
    from . import main_identity
    answer = json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                "additionalContext": main_identity.turn_reminder(cfg)}})
    hooks = dict(settings.get("hooks") or {})
    hooks["UserPromptSubmit"] = [{"hooks": [{"type": "command", "command": "printf '%s\\n' " + shlex.quote(answer), "timeout": 10}]}]
    return {**settings, "hooks": hooks}


_MANAGED = ("/etc/claude-code/managed-settings.json", "/Library/Application Support/ClaudeCode/managed-settings.json")


def hooks_blocked(workdir: str) -> str | None:

    cfg_dir = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    files = [(p, "managed") for p in _MANAGED] + [(os.path.join(cfg_dir, "settings.json"), "user")] + [
        (os.path.join(workdir, ".claude", n), "project") for n in ("settings.json", "settings.local.json")]
    for path, level in files:
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        if level == "managed" and d.get("allowManagedHooksOnly") is True:
            return f"管理员策略（{path}）只允许受管 hooks"
        if d.get("disableAllHooks") is True:
            return f"{'管理员策略' if level == 'managed' else '你的 Claude Code 设置'}（{path.replace(os.path.expanduser('~'), '~')}）关掉了所有 hooks（disableAllHooks）"
    return None


def _bin(env: str, name: str) -> str | None:
    from .binaries import resolve
    return resolve(name)["path"]


HELD = ("上一轮后台续做还没结束。这条消息已经送达，可能要等它做完才会处理。",
        "The previous background follow-up is still running. Your message was delivered and may only be handled once it finishes.")


class ClaudeAgent(Agent):

    kind = "claude"

    async def reload_identity(self) -> None:

        await self._end_proc()

    async def _clean_generation(self):
        from . import provenance
        from .application_ingress import SPAN_MARGIN as m
        from .core.process_evidence import row
        p, send, h = getattr(self, "proc", None), self.cur_send, self.host
        spans, board, r = h.__dict__.get("_nonowner_spans") or [], getattr(getattr(h, "busy", None), "mem", None), self.__dict__.get("claude_children")
        if not send or not provenance.owner_intent(send.source, send):
            return
        asked = h.__dict__.pop("_renew_own_claude", None)
        if (asked is None or asked is not p or not spans or any(e is None for _, e in spans) or p.returncode is not None
                or self.cfg.get("_workflow_ceo") or getattr(h, "agent", None) is not self or not self.owns_harness()
                or not isinstance(board, dict)
                or any(isinstance(v, dict) and v.get("session") == "own" for v in list(board.values()))
                or r and (r.first is not None or r.native_open())):
            return
        b = row(p.pid)
        if b and b[0] == os.getpid() and any(e + m >= b[1] for _, e in spans):
            h.st.log("agent_restart", agent=self.kind, reason="nonowner_generation")
            shown = getattr(h, "turn_shown", False)
            h.agent_notice("Agent J 重开了 Claude 以确认是你本人，后台任务已结束。/ Agent J restarted Claude to confirm it's you; "
                           "background work ended.", login={})
            h.turn_shown = shown
            await self._end_proc()
            await asyncio.sleep(2 * m)
            self.halting = False

    def __init__(self, host, cfg: dict):
        super().__init__(host, cfg)
        self.proc: asyncio.subprocess.Process | None = None
        self.reader: asyncio.Task | None = None
        self.turn_done: asyncio.Event | None = None
        self.got_init = False
        self.err_tail = ""
        self.failed_start = False
        self.init: dict = {}                       # the last system/init (skills, model, version)
        self.mcp_auth_needed: dict = {}            # 0312: {name: source} of remote MCP servers its latest init lists as needs-auth
        self.rate: dict | None = None              # the last rate_limit_event.rate_limit_info (/usage)
        self.turn_rate: dict | None = None
        self._rate_proc = None
        self._rate_lock = asyncio.Lock()
        self.ctl: dict[str, asyncio.Future] = {}   # control request id → its control_response
        self.capture: list | None = None           # a local command (/compact, /cost): its text is the card, not a reply
        self.last_result: dict = {}
        self._api_credit_failure = False
        self._report_candidate: tuple[str | None, str | None] | None = None
        self._restart_result: dict | None = None
        self._restart_had_tools = False
        self.boundary: dict | None = None          # compact_metadata of the last compact_boundary
        self.replay = False                        # after a compact_boundary: Claude Code re-sends a kept synthetic message
        self.native_goal_checked = False
        self.raw_tail = ""
        self.retry_told = False
        self.fallback = None
        self.fell_back = False

    def is_down(self) -> bool:
        return self.failed_start

    def session_open(self) -> bool:
        return self.got_init

    def argv(self, resume: str | None, research: bool = False) -> list[str]:
        # the running venv's own interpreter + the installed module (L3); -P: the agent's folder (Claude Code's cwd) is
        # never put on sys.path, so a `agentj/` or `json.py` planted there cannot stand in for the permission tool
        mcp = {"mcpServers": {"agentj": {"type": "stdio", "command": sys.executable,
                                              "args": ["-P", "-m", "agentj.permtool"]}}}
        native_roster = not (self.cfg.get("_workflow_ceo") or research) and getattr(self.host, "agent", None) is self
        if native_roster:
            # Claude applies this server's timeout as its idle floor too.
            mcp["mcpServers"]["agentj"]["timeout"] = 2**31 - 1
        from . import delete_redirect
        settings = hook_settings(
            self.cfg.get("danger_extra"), research, warnings=self.cfg.get("high_risk_warnings", False),
            harness=self.cfg.get("follow_harness", False), real_delete=delete_redirect.mode(self.cfg) == delete_redirect.REAL,
            file_show_admission=(getattr(self.host, "agent", None) is self and not self.cfg.get("_workflow_ceo")),
        )
        a = [_bin("AGENTJ_CLAUDE_BIN", "claude") or "claude", "-p", "--input-format", "stream-json",
             "--output-format", "stream-json", "--verbose", "--permission-prompt-tool", PERM_TOOL,
             "--disallowedTools", PERM_TOOL, "--mcp-config", json.dumps(mcp),
             "--settings", json.dumps(with_reminder(settings, self.cfg), separators=(",", ":"))]
        if not self.cfg.get("_workflow_ceo"):
            a += ["--append-system-prompt", main_identity.prompt(self.cfg)]
            if native_roster:
                a += ["--replay-user-messages"]
        if self.cfg.get("model"):
            a += ["--model", self.cfg["model"]]
        if self.cfg.get("effort") in CLAUDE_EFFORTS:      # §10.11: "for the current session" — no settings write
            a += ["--effort", self.cfg["effort"]]
        from . import harness_setup
        if harness_setup.root_bypass(self.cfg.get("dir")):
            a += ["--permission-mode", "default"]
        if resume:
            a += ["--resume", resume]
            if resume == getattr(self, "_switch_sid", None):   # vr-cc2341: only after Agent J's own registered switch
                a.append(claude_account_resume.FLAG)
        return a

    async def _spawn(self) -> bool:
        exe = _bin("AGENTJ_CLAUDE_BIN", "claude")
        if not exe:
            self.failed_start = True
            self.fail_notice("这台Agent J 主机上没找到 Claude Code（claude 命令）。装好并登录后再试。")
            return False
        why = await asyncio.to_thread(hooks_blocked, self.cfg["dir"])
        if why:
            self.failed_start = True
            self.host.st.log("agent_hooks_off", agent=self.kind)
            self.local_fail(f"{why}。危险动作（花钱、删除、对外发送、改凭据、改价）必须经手机逐条批准，这要靠一个 hook，"
                                   "所以 Agent J 没有启动。去掉 disableAllHooks 这一项后再发一条消息。")
            return False
        if self.start_refused():
            self.failed_start = True
            return False
        sid = self.host.st.agent_session(self.kind)
        self._start_account, allow = await asyncio.to_thread(claude_account_resume.plan, self.host.st, self.kind, sid, exe)
        self._switch_sid = sid if allow else None
        argv = await self.authorized_launch_argv(self.argv(sid))
        if argv is None:
            self.failed_start = True
            return False
        from .proxy import environment
        from .claude_auth import subscription_environment
        env = environment(subscription_environment(os.environ, self.host.st.root), self.host.preferences)
        env.update(self.host.new_perm_env(cwd=self.cfg["dir"]))
        src = source_root()
        if src:   # a source checkout (launcher + PYTHONPATH): the tool must import this same package
            env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        tool_wait = self.host.ask_ttl + 60
        if "--replay-user-messages" in argv:
            tool_wait = max(tool_wait, 3630)  # keep the existing default for other MCP servers
        env["MCP_TOOL_TIMEOUT"] = str(int(tool_wait * 1000))
        from . import fence
        if self.cfg.get("_workflow_ceo"):
            env = fence.auxiliary_environment(env, self.kind, extra_keep=("AGENTJ_PERM_SOCK", "AGENTJ_PERM_CLAIM", "AGENTJ_PERM_WAIT", "OPENCODE_SERVER_PASSWORD", "OPENCODE_SERVER_USERNAME", "OPENCODE_CONFIG_CONTENT"), plan_keys=True, host_state=self.host.st)
        env = fence.launch_environment(env, self.cfg.get("docker", False), self.kind)
        from .static_shell import interpreter_env
        self.approval_env = interpreter_env(env)
        from . import quota
        signed_in = await asyncio.to_thread(quota.signed_in, self.host.st, env)
        sid = self.host.st.agent_session(self.kind)
        self.cost_seen = 0.0
        self.proc = await asyncio.create_subprocess_exec(*resource_policy.work_argv(argv), cwd=self.cfg["dir"], env=env,
                                                         stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT,
                                                         start_new_session=True)
        self.proc.quota_account = signed_in   # an old process keeps its own
        if "--replay-user-messages" in argv:
            from .claude_children import Roster
            self.claude_children = Roster(self, self.proc)
        self.got_init, self.failed_start, self.err_tail, self.raw_tail = False, False, "", ""
        self.native_goal_checked = False
        self.fresh = True
        if "--permission-mode" in argv and not getattr(self, "root_told", False):
            self.root_told = True
            self.host.st.log("agent_root_bypass", agent=self.kind)
            self.host.agent_notice(pick(getattr(self.host, "lang", "zh"),
                                        "Agent J 以 root 运行，Claude Code 不允许 root 跳过权限（bypassPermissions）。这次按普通权限模式启动："
                                        "需要批准的动作会到手机上。想恢复原样，请用普通用户运行 Agent J。",
                                        "Agent J runs as root and Claude Code refuses bypassPermissions for root, so it starts in the "
                                        "default permission mode: actions that need approval come to the phone. Run Agent J as a normal "
                                        "user to keep your setting."))
        self.reader = asyncio.create_task(self._read(self.proc, resumed=bool(sid)))
        bg.spawn(self._drain_err(self.proc), "agent_drain_err", self.host.st.log)
        self.host.st.log("agent_start", agent=self.kind, fence=self.cfg.get("fence", True))
        # no message before the permission tool holds serve's socket: by then the one-time token is spent (L2)
        proc = self.proc
        try:
            await asyncio.wait_for(self.host.perm_claimed.wait(), CLAIM_WAIT)
        except asyncio.TimeoutError:
            self.host.st.log("agent_no_claim", agent=self.kind)
            self.fail_notice("Claude Code 的批准通道没有接上：为了安全，这条消息没有交给它。")
            await self._kill(proc)
            return False
        if proc.returncode is not None or self.proc is not proc:
            return False
        if not self.cfg.get("_workflow_ceo"):
            main_identity.audit(self.cfg, self.kind, self.host.st, self.host.st.agent_session(self.kind))
        return True

    async def control(self, subtype: str, **kw) -> dict:

        if subtype not in CONTROL_SUBTYPES:
            raise ValueError("control subtype not allowed: " + subtype)
        p = self.proc
        if p is None or p.stdin is None or p.returncode is not None:
            raise ConnectionError("Claude Code is not running")
        rid = "aj-" + os.urandom(6).hex()
        f = asyncio.get_running_loop().create_future()
        self.ctl[rid] = f
        try:
            p.stdin.write((json.dumps({"type": "control_request", "request_id": rid,
                                       "request": {"subtype": subtype, **kw}}) + "\n").encode())
            await p.stdin.drain()
            r = await asyncio.wait_for(f, CONTROL_WAIT)
        finally:
            self.ctl.pop(rid, None)
        if r.get("subtype") != "success":
            raise RuntimeError(clean(str(r.get("error") or r.get("subtype") or "error"), 200))
        return r.get("response") if isinstance(r.get("response"), dict) else {}

    async def native_hold(self, send=None) -> None:
        roster = self.__dict__.get("claude_children")
        if roster is not None and roster.process is self.proc and await roster.settled() and send is not None:
            from . import provenance
            if provenance.is_owner(getattr(send, "source", None)):
                self.host.hist_add({"k": "agent", "text": "", "quote": {"id": send.turn}}, HELD[self.host.lang == "en"], "done")

    async def interrupt_request(self, p) -> None:

        td = self.turn_done
        if td is None or td.is_set() or p.stdin is None:
            return
        req = {"type": "control_request", "request_id": "aj-stop-" + os.urandom(4).hex(), "request": {"subtype": "interrupt"}}
        p.stdin.write((json.dumps(req) + "\n").encode())
        await p.stdin.drain()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(td.wait(), 2)

    def perm_lost(self) -> None:
        p = self.proc
        if p and p.returncode is None:
            self.host.agent_notice("Claude Code 的批准通道断了：为了安全，已重启 Claude Code。")
            bg.spawn(self._kill(p), "agent_perm_lost_kill", self.host.st.log)

    async def _kill(self, p) -> None:
        if self.proc is p:
            self.proc = None
        self.ended.add(p)
        if p.returncode is None:
            _signal_tree(p, signal.SIGTERM)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(p.wait(), 5)
            _signal_tree(p, signal.SIGKILL)

    async def _drain_err(self, proc) -> None:
        with contextlib.suppress(Exception):
            while line := await proc.stderr.readline():
                self.err_tail = (self.err_tail + line.decode("utf-8", "replace"))[-2000:]
                if self.cfg.get("fence", True) and not getattr(self, "update_told", False):   # #455 F3 B: read-only install tree
                    from .fence import self_update_note
                    if note := self_update_note(self.kind, self.err_tail, getattr(self.host, "lang", "zh")):
                        self.update_told = True
                        self.host.st.log("harness_self_update_refused", agent=self.kind)
                        self.host.agent_notice(note)

    async def _read(self, proc, resumed: bool) -> None:
        broken = False     # the READER (or the one event a turn cannot go on without) failed: stop safely, say so
        try:
            while line := await proc.stdout.readline():
                try:
                    ev = json.loads(line)
                except ValueError:
                    if line.strip():
                        self.raw_tail = (self.raw_tail + line.decode("utf-8", "replace"))[-2000:]
                    continue
                if isinstance(ev, dict):
                    try:
                        roster = self.__dict__.get("claude_children")
                        if roster is not None and roster.process is proc and proc is self.proc:
                            roster.note(ev)
                        self._observe_restart_result(proc, ev)
                        self._busy(ev)
                        self._rate_proc = proc
                        self.on_event(ev)
                    except Exception as e:  # noqa: BLE001
                        bg.swallowed(bg.host_log(self.host), "agent_event_failed", e, why=self.kind)
                        from . import trust_taint
                        trust_taint.mark_skipped(self)
                        if (ev.get("type") == "result" and not ev.get("parent_tool_use_id") and self.turn_proc is proc
                                and self.turn_done is not None and not self.turn_done.is_set()):
                            broken = True
                            await self._kill(proc)
                            break
        except Exception as e:  # noqa: BLE001 — P192 (B18): the harness link ends here; say so in host.log
            # the reader itself failed (stream error, a line over LINE_LIMIT): H7 — end the process tree, never leave it
            # writing into a pipe nobody reads
            bg.swallowed(bg.host_log(self.host), "agent_read_failed", e, why=self.kind)
            broken = True
            await self._kill(proc)
        code = await proc.wait()
        self._busy(None)
        self.host.st.log("agent_exit", agent=self.kind, status=code)
        if self.proc is proc:
            self.proc = None
        for f in list(self.ctl.values()):
            if not f.done():
                f.set_exception(ConnectionError("Claude Code exited"))
        quiet = proc in self.ended
        self.ended.discard(proc)
        if resumed and not self.got_init and not quiet:   # a stale session id: start a fresh conversation next time
            self.host.st.set_agent_session(self.kind, None)
        if self.turn_proc is proc and self.turn_done and not self.turn_done.is_set():
            last = clean(self.err_tail.strip().splitlines()[-1], 200) if self.err_tail.strip() else ""
            if broken and not self.halting:        # N-H5: we ended it ourselves (`quiet`), but this turn did fail — say so
                self.fail_notice(pick(self.cfg.get("language", "zh"),
                                      "Agent J 读不下去 Claude Code 的输出，这一轮已安全停下，没有继续执行。可以重新发一次。",
                                      "Agent J could not read Claude Code's output, so this turn was stopped safely and "
                                      "nothing further ran. You can send it again."))
            elif not quiet and not self.halting:
                from . import claude_auth, fallback
                detail = self.err_tail + "\n" + self.raw_tail
                if not self.record_hello_error(claude_auth.switch_failure(detail)):
                    if self._api_credit_failure or fallback.credit_low(detail):
                        self._auth_signal(fallback.API_CREDIT_LOW)
                        self.fail_notice(fallback.API_CREDIT_LOW)
                    else:
                        self._auth_signal(last)
                        self.fail_kind = "login" if claude_auth.login_failure(last) else None
                        self.fail_notice(claude_auth.failure_notice(self.cfg.get("language", "zh")) if self.fail_kind else
                                         f"Claude Code 退出了（{code}）" + (f"：{last}" if last else ""))
            self.turn_done.set()

    def _observe_restart_result(self, proc, event):
        if (proc is not self.proc or proc is not self.turn_proc or self.turn_done is None
                or self.turn_done.is_set() or self.capture is not None):
            return
        if event.get("type") == "assistant":
            message = event.get("message")
            blocks = message.get("content") if isinstance(message, dict) else None
            self._restart_had_tools |= isinstance(blocks, list) and any(
                isinstance(block, dict) and block.get("type") in ("tool_use", "server_tool_use") for block in blocks)
        if event.get("type") == "result" and not self._restart_had_tools and not event.get("parent_tool_use_id"):
            self._restart_result = event

    async def refresh_busy(self):
        b = getattr(self.host, "busy", None)
        if b is not None:
            await asyncio.to_thread(b.reconcile_claude, "own", self.transcript_path())

    def _busy(self, ev) -> None:

        b = getattr(self.host, "busy", None)
        if b is None or self.cfg.get("_workflow_ceo"):
            return
        with contextlib.suppress(Exception):
            b.set_context("own", harness="claude", cwd=self.cfg.get("dir"), pid=getattr(getattr(self, "proc", None), "pid", None))
            b.session_gone("own") if ev is None else b.stream_event(ev, "own")

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        child = bool(ev.get("parent_tool_use_id"))
        report = bool(getattr(getattr(self, "cur_send", None), "background_done_ids", None))
        report_open = report and self.turn_done is not None and not self.turn_done.is_set()
        if t in ("assistant", "user", "result", "stream_event"):
            self.touch()
        if child and t == "result":
            return  # The busy board has seen it; only the main result can finish the owner turn.
        if not child and getattr(self, "capture", None) is None and not getattr(self, "replay", False) and claude_output(ev):
            self.first_output()
        if t == "system" and ev.get("subtype") == "api_retry":
            if not self.switch_hello():
                self._api_retry(ev)
        elif t == "system" and ev.get("subtype") in ("model_refusal_fallback", "model_refusal_no_fallback"):
            self._refusal_notice(ev)
        elif t == "system" and ev.get("subtype") == "init":
            kids = self.__dict__.get("claude_children")
            if self.turn_done and kids is not None and kids.process is self.proc and kids.released:
                self.turn_done.set()
            first = not self.init
            self.got_init = True
            self.init = ev
            sid = ev.get("session_id")
            if isinstance(sid, str):
                self.record_session(sid)
            from .auth_rescue import mcp_status
            self.mcp_auth_needed, ok = mcp_status(ev)
            r = getattr(self.host, "auth_rescue", None)
            if r is not None and getattr(self.host, "agent", None) is self and not self.cfg.get("_workflow_ceo"):
                with contextlib.suppress(Exception):      # 0312: told once per server; never breaks the stream
                    r.mcp_seen(self.mcp_auth_needed, ok)
            if first:
                m = self.cur_model()
                self.meter(model=m, model_name=self.model_name(m), effort=self.cur_effort())
                if not getattr(self, "_native_models_cache", []) and getattr(self, "_models_task", None) is None:
                    self._models_task = asyncio.get_running_loop().create_task(self.refresh_models())
        elif t == "system" and ev.get("subtype") == "status":
            if ev.get("status") == "compacting":
                self.set_status("compacting")
            elif self.status == "compacting":
                self.set_status("working")
        elif t == "system" and ev.get("subtype") == "compact_boundary":
            meta = ev.get("compact_metadata") if isinstance(ev.get("compact_metadata"), dict) else {}
            self.boundary, self.replay = meta, True
            if self.capture is None:               # Claude Code compacted on its own in the middle of a turn
                self.host.agent_notice(f"Claude Code 自动压缩了上下文：{slash.tokens(meta.get('pre_tokens'))} → "
                                       f"{slash.tokens(meta.get('post_tokens'))} tokens")
                with contextlib.suppress(RuntimeError):      # F24: a new epoch (handover note / reminder) all the same
                    bg.spawn(compactprep.compacted(self, auto=True), "compacted", self.host.st.log)
        elif t == "control_response":
            r = ev.get("response") if isinstance(ev.get("response"), dict) else {}
            f = self.ctl.get(r.get("request_id"))
            if f and not f.done():
                f.set_result(r)
        elif t == "rate_limit_event":
            if isinstance(ev.get("rate_limit_info"), dict):
                self.rate = self.turn_rate = ev["rate_limit_info"]
                wins = self.rate.get("unifiedWindows") if isinstance(self.rate.get("unifiedWindows"), dict) else {}
                upd, now = {}, int(time.time())
                for k, key in (("five_hour", "h5"), ("seven_day", "week")):
                    w = wins.get(k)
                    if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)) \
                            and not isinstance(w.get("utilization"), bool):
                        upd[key] = {"pct": round(100 * float(w["utilization"]), 1), "reset": _unix(w.get("resetsAt")),
                                    "at": now}
                    if self.rate.get("status") == "rejected" and self.rate.get("rateLimitType") == k \
                            and _unix(self.rate.get("resetsAt")):
                        upd[key] = {"pct": 100.0, "reset": _unix(self.rate.get("resetsAt")), "at": now}
                self._rate_reading(upd)
        elif t == "assistant":
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            synthetic = msg.get("model") == "<synthetic>"
            if self.switch_hello() and (synthetic or ev.get("isApiErrorMessage") is True):
                return  # only a real model reply can certify the switch
            if synthetic and self.replay:          # the kept segment re-sent after a compact_boundary: not a new reply
                return
            if not child and self.capture is None and (synthetic or ev.get("isApiErrorMessage") is True):
                from . import fallback
                if any(isinstance(block, dict) and fallback.credit_low(block.get("text")) for block in msg.get("content") or []):
                    self._api_credit_failure = True
                    return
            if synthetic and self.capture is None and any(
                    isinstance(b, dict) and str(b.get("text", "")).startswith("API Error") for b in msg.get("content") or []):
                return
            if not synthetic:
                self.replay = False
            if not synthetic and isinstance(msg.get("model"), str):
                self.turn_model = msg["model"]
            if report_open and not child and not synthetic and self.capture is None:
                self._remember_report_candidate(msg)
            if not synthetic:
                self._note_tools(msg.get("content"), ev.get("parent_tool_use_id"))
                from . import trust_taint             # S2/S3: this session's own tool call (its result follows at once)
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        trust_taint.observe_tool(self, block.get("name"), block.get("input"))
                        # A fenced Claude hook cannot access host.log. Observe on the host.
                        from . import delete_redirect
                        delete_redirect.audit(block.get("name"), block.get("input"), host=self.host,
                                              event={"tool_use_id": block.get("id"), "session_id": ev.get("session_id")},
                                              cwd=self.cfg.get("dir"), phase="tool_use")
            if not synthetic and not ev.get("parent_tool_use_id") and getattr(self.host, "peers", None) is not None:
                for block in msg.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        self.host.peers.xfer.broker.register(block.get("id"), block.get("name"), block.get("input"), self.cfg["dir"])
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use" and self.capture is None \
                        and isinstance(block.get("name"), str):
                    self.use_phase("tool", block["name"])
                elif not child and isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                    if self.capture is not None:
                        self.capture.append(block["text"])
                    else:
                        self.use_phase("gen")
                        if not report:
                            self.host.agent_text(block["text"])
        elif t == "user":
            if self.capture is None and not ev.get("isReplay"):
                self.use_phase("gen")
            message = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    if report_open and not child:
                        self._report_candidate = None
                    if getattr(self.host, "peers", None) is not None:
                        self.host.peers.xfer.broker.complete(block.get("tool_use_id"), not block.get("is_error", False), block.get("content"), child=bool(ev.get("parent_tool_use_id")))
        elif t == "result":
            self.replay = False
            self.last_result = ev
            from . import usage as use_mod
            total, usd = use_mod.usd_of(ev.get("total_cost_usd")), None
            if total is not None:
                prev = getattr(self, "cost_seen", 0.0)
                usd = round(total - prev, 6) if total >= prev else total
                self.cost_seen = total
            if use_mod.unknown_cost(ev, getattr(self, "turn_model", None) or self.cur_model()):
                usd = None
            if self.capture is None:
                self.results_seen = getattr(self, "results_seen", 0) + 1
                self.use_put(f"result:{self.results_seen}", use_mod.tokens_claude(ev.get("usage")), usd,
                             getattr(self, "turn_model", None) or self.cur_model())
            from .heartbeat_check import sample
            u = ev.get('usage') or {}
            inp = u.get('input_tokens')
            out = u.get('output_tokens')
            if type(inp) is int:
                inp += sum(u.get(k, 0) for k in ('cache_read_input_tokens', 'cache_creation_input_tokens') if type(u.get(k, 0)) is int)
            sample(self, 'result', inp, out)
            if (ev.get("is_error") or ev.get("subtype") not in ("success", None)) and not self.halting and self.capture is None:
                r = ev.get("result")
                from . import claude_auth, fallback
                detail = claude_auth.result_failure(ev)
                if self.switch_hello():
                    self.record_hello_error(claude_auth.switch_failure(detail))
                elif self._api_credit_failure or fallback.credit_low(detail):
                    self._auth_signal(fallback.API_CREDIT_LOW)
                    self.fail_notice(fallback.API_CREDIT_LOW)
                elif not self._unsupported_model(ev):
                    self._auth_signal(r)
                    lang = self.cfg.get("language", "zh")
                    refused = claude_account_resume.refused(r)
                    reason = fallback.claude_reason(ev, detail)
                    self.fail_kind = None if refused else "login" if claude_auth.login_failure(r) else reason
                    self.fail_notice(claude_account_resume.NOTICE[pick(lang, "zh", "en")] if refused else
                                     claude_auth.failure_notice(lang) if self.fail_kind == "login" else
                                     "Agent J 这一轮没有正常完成：" + clean(r, 300) if isinstance(r, str) and r else
                                     fallback.reason_help(reason or "unknown", lang))
                    from . import quota_resume
                    if quota_resume.claude_limit(r):
                        desk = getattr(self.host, "failover", None)
                        rate = self.turn_rate or {}
                        if (desk and desk.current and desk.current["send"] is self.cur_send
                                and rate.get("status") == "rejected" and rate.get("rateLimitType") in ("five_hour", "seven_day")):
                            desk.quota(self, {"at": quota_resume.reset_time("claude", rate=rate)})
                            if (getattr(self, "_restart_result", None) is ev
                                    and getattr(self.cur_send, "failover_deliveries", 0) == 1
                                    and ev.get("is_error") is True):
                                self.cur_send.failover_rejected = True
                        with contextlib.suppress(Exception):
                            quota_resume.main_hit(self, "claude", r, self.turn_rate)
            if (report_open and self.capture is None and not self.halting and not ev.get("is_error")
                    and ev.get("subtype") in ("success", None)):
                result = ev.get("result")
                candidate = self._report_candidate[1] if self._report_candidate else None
                self.host.agent_text(result if isinstance(result, str) and result.strip() else candidate or "[silent]")
            self._api_credit_failure = False
            self._report_candidate = None
            kids = self.__dict__.get("claude_children")
            if self.turn_done and not (kids is not None and kids.process is self.proc and kids.owed):
                self.turn_done.set()

    def _remember_report_candidate(self, message: dict) -> None:
        """Keep the last standalone main-Agent message until native success commits it."""
        message_id = message.get("id")
        message_id = message_id if isinstance(message_id, str) and message_id else None
        blocks = [block for block in message.get("content") or [] if isinstance(block, dict)]
        if any(block.get("type") in ("tool_use", "server_tool_use") for block in blocks):
            self._report_candidate = (message_id, None)
            return
        text = "\n\n".join(block["text"] for block in blocks if block.get("type") == "text"
                           and isinstance(block.get("text"), str) and block["text"].strip())
        if not text:
            return
        if self._report_candidate and message_id == self._report_candidate[0]:
            previous = self._report_candidate[1]
            if previous is None:  # text and tool calls can arrive as separate records of one native message
                return
            if message_id:
                text = previous + "\n\n" + text
        self._report_candidate = (message_id, text)

    def _refusal_notice(self, ev: dict) -> None:

        lang = self.cfg.get("language", "zh")
        if ev.get("subtype") == "model_refusal_fallback" and ev.get("scope") == "local":
            return                                  # a subagent / side question fell back; the session model is unchanged
        m = clean_line(str(ev.get("original_model") or "Claude"), 60)
        self.host.st.log("model_refusal", agent="claude", kind=str(ev.get("subtype"))[:32])
        if ev.get("subtype") == "model_refusal_fallback":
            f = clean_line(str(ev.get("fallback_model") or "?"), 60)
            self.host.agent_notice(pick(lang, f"{m} 的安全检查拦下了这条消息（偶尔会误拦正常的对话），这一轮已自动改用 {f} 回答，没有丢东西。"
                                              "想换回去，点顶部的模型名。",
                                        f"{m}'s safety check flagged this message (it sometimes flags normal conversations); {f} "
                                        "answered this turn instead and nothing was lost. To switch back, tap the model name at the top."))
            return
        self.host.agent_notice(pick(lang, f"{m} 的安全检查拦下了这条消息（偶尔会误拦正常的对话），这一轮停了，没有丢东西。你可以："
                                          "换个说法再发；点顶部的模型名换个模型再发；或发 /clear 开新对话。",
                                    f"{m}'s safety check flagged this message (it sometimes flags normal conversations), so this "
                                    "turn stopped; nothing was lost. You can: rephrase and resend; tap the model name at the top to "
                                    "pick another model and resend; or send /clear for a new conversation."))

    def _note_tools(self, content, parent) -> None:

        try:
            from . import skill_ops, skill_usage
            for b in content or []:
                if not (isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("input"), dict)):
                    continue
                from . import policy_registry
                if policy_registry.tool_action(b.get("name")) is None:     # stream audit only
                    policy_registry.log_unknown(getattr(self.host, "st", None), b.get("name"), b["input"], agent=self.kind)
                if b.get("name") == "Skill":
                    sk = b["input"].get("skill") or b["input"].get("command")
                    if isinstance(sk, str):
                        skill_usage.note(self.host.st, skill_usage.canonical(sk.strip().lstrip("/")), "claude")
                elif b.get("name") == "Bash" and not parent and skill_ops.owner_turn(self):   # N5: the owner's turn only
                    skill_ops.record(self.host.st, "cmd", b["input"].get("command"),
                                     skill_usage.installed(self.kind, self.cfg.get("dir")))
        except Exception:  # noqa: BLE001
            pass

    def _api_retry(self, ev: dict) -> None:

        attempt, most = ev.get("attempt"), ev.get("max_retries")
        if self.retry_told or not isinstance(attempt, int) or attempt < RETRY_NOTICE_AT or self.capture is not None:
            return
        self.retry_told = True
        code = ev.get("error_status") if isinstance(ev.get("error_status"), int) else None
        en = getattr(self.host, "lang", "zh") == "en"
        what = (f"HTTP {code}" if code else clean_line(str(ev.get("error") or "unknown"), 40))
        why = (("rate limited" if en else "被限流") if code == 429 else ("the service is busy or failing" if en else "服务繁忙或出错")
               if code and code >= 500 else ("could not connect (network / proxy / address)" if en else "连不上（网络 / 代理 / 地址）")
               if not code else ("the request was refused" if en else "请求被拒绝"))
        self.host.st.log("agent_api_retry", agent=self.kind, code=code, count=attempt)
        self.host.agent_notice(
            f"Claude Code cannot reach its model service ({why}, {what}) and is retrying by itself: attempt {attempt}"
            f"{f' of {most}' if isinstance(most, int) else ''}. Giving up takes about 3 minutes; it continues on its own when the "
            "network or provider recovers. At the Agent J host: `agentj doctor`, and check the provider (e.g. Agents Relay) status."
            if en else
            f"Claude Code 连不上模型服务（{why}，{what}），正在自动重试：第 {attempt}"
            f"{f'/{most}' if isinstance(most, int) else ''} 次。全部失败约需 3 分钟；网络或服务商恢复后会自己接上。"
            "在Agent J 主机上可以运行 `agentj doctor`，并检查服务商（例如 Agents Relay）是否正常。")

    def _unsupported_model(self, ev: dict) -> bool:

        from . import harness_setup
        r = ev.get("result") if isinstance(ev.get("result"), str) else ""
        status = ev.get("api_error_status")
        if self.fell_back or self.cfg.get("_workflow_ceo") or not (status == 400 or "400" in r[:40]):
            return False
        if not re.search(r"not (be )?supported|unsupported|not available|does not exist|not[_ ]found|invalid model|"
                         r"unknown model|model[^\n]{0,40}(not|unavailable)", r, re.I):
            return False
        cur = self.cur_model()
        if cur == harness_setup.DEFAULT_CLAUDE_MODEL:
            return False
        self.fallback = (cur, clean(r, 200))
        return True

    def stall_probe(self):

        if self.retry_told:
            return "skip"
        p = self.proc
        if p is None or p.returncode is not None:
            return None
        if tty_waiting(p.pid):
            return "tty", self.printed_tail()
        return ("prompt", self.printed_tail()) if self.raw_tail.strip() else None

    def transcript_path(self) -> str | None:
        sid = self.host.st.agent_session(self.kind)
        if not sid:
            return None
        import re
        root = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
        for d in dict.fromkeys((self.cfg["dir"], os.path.realpath(self.cfg["dir"]))):
            p = os.path.join(root, "projects", re.sub(r"[^A-Za-z0-9]", "-", d), sid + ".jsonl")
            if os.path.isfile(p):
                return p
        return None

    async def clear_native_goal(self) -> bool:

        from . import goal as goal_mod
        t = self.transcript_path()
        if not t or not await asyncio.to_thread(goal_mod.native_goal_active, t):
            return False
        cur, self.cur_send = self.cur_send, None   # the clear is not the owner's message: it never marks it delivered
        try:
            await self.local("/goal clear")
        finally:
            self.cur_send = cur
        still = await asyncio.to_thread(goal_mod.native_goal_active, t)
        self.host.st.log("native_goal_cleared", agent=self.kind, result="still_set" if still else "ok")
        return not still

    async def turn(self, text: str) -> None:
        if self.capture is None and not self.native_goal_checked:
            self.native_goal_checked = True
            with contextlib.suppress(OSError, ConnectionError, ValueError):
                await self.clear_native_goal()
        self.retry_told, self.fallback, self.fell_back, self.turn_rate = False, None, False, None
        retried = False
        for attempt in range(3):
            if self.proc is None and not await self._spawn():
                return
            await self.native_hold()          # 0311
            if self.proc is None:
                continue
            self.turn_done, self.turn_proc = asyncio.Event(), self.proc
            self._api_credit_failure = False
            self._report_candidate = None
            self._restart_result, self._restart_had_tools = None, False
            frame = {"type": "user", "message": {"role": "user", "content": text}}
            proc = self.proc

            async def write():
                roster = self.__dict__.get("claude_children")
                if roster is not None and roster.process is proc:
                    import uuid
                    frame["uuid"] = str(uuid.uuid4())
                    roster.sent(frame["uuid"], self.cur_send)
                line = json.dumps(frame, ensure_ascii=False) + "\n"
                proc.stdin.write(line.encode())
                await proc.stdin.drain()
            try:
                await self.deliver(write)          # §10.2: the stdin line written = delivered
            except (ConnectionError, AttributeError):
                self.proc = None
                continue
            await self.turn_done.wait()
            self.fresh = False
            if self._restart_result is not None:
                from . import upgrade_messages
                upgrade_messages.checkpoint_reply(self, proc, self._restart_result)
            if self.fallback is not None and not self.fell_back:
                await self._fall_back()
                continue
            if self.got_init or retried:   # a resumed process that died before init is retried once, fresh
                if self.capture is None:
                    await self.context_meter()
                return
            retried = True

    async def _fall_back(self) -> None:
        from . import harness_setup
        old, err = self.fallback
        self.fallback, self.fell_back = None, True
        new = harness_setup.DEFAULT_CLAUDE_MODEL
        self.cfg["model"] = new
        with contextlib.suppress(Exception):   # the next start (and every later one) uses it; the owner can change it back
            self.host.st.set_agent_model(new)
        self.host.st.log("agent_model_fallback", agent=self.kind, model=new)
        p = self.proc
        if p is not None:
            await self._kill(p)
        self.init, self.got_init = {}, False
        nice = pretty_model(new) or new
        self.host.agent_notice(pick(getattr(self.host, "lang", "zh"),
                                    f"模型 {old or '（Claude Code 自选）'} 用不了：{err}\n已自动改用默认模型 {nice} 重发这条消息，以后也用它；"
                                    "想换模型：点手机上的模型标签。",
                                    f"Model {old or '(Claude Code default)'} is not available: {err}\nSent the message again on the default "
                                    f"model {nice}, which stays selected; tap the model label on the phone to change it."))

    async def context_meter(self) -> None:

        if self.proc is None or self.proc.returncode is not None:
            self.meter(ctx=None)
            return
        selected = self.cur_model()
        try:
            u = await asyncio.wait_for(self.control("get_context_usage"), 5)
        except (RuntimeError, ConnectionError, OSError, ValueError, asyncio.TimeoutError):
            if self.cur_model() == selected:
                self.meter(ctx=None)
            return
        u = u if isinstance(u, dict) else {}
        used, mx = u.get("totalTokens"), u.get("maxTokens")
        from .model_limits import positive
        # Claude exposes no trustworthy OpenAI provider endpoint here; retain
        # measured tokens without substituting an alias or stale percentage.
        from . import context_snapshot
        ctx = {"used": used, "max": positive(mx), "model_id": selected, "at": time.time()} if type(used) is int and used >= 0 else None
        if context_snapshot.percent(ctx) is None:
            ctx = None
        if self.cur_model() == selected:
            self.meter(ctx=ctx)

    def cur_model(self) -> str | None:
        m = self.cfg.get("model") or self.init.get("model")
        return m if isinstance(m, str) and m else None

    EFFORTS = CLAUDE_EFFORTS

    async def refresh_models(self) -> None:
        try:
            r = await self.control("list_models")
        except (RuntimeError, ConnectionError, OSError, ValueError, asyncio.TimeoutError):
            self._models_task = None
            return
        out = []
        for m in r.get("models") or []:
            if isinstance(m, dict) and isinstance(m.get("value"), str) and slash.MODEL_RE.match(m["value"]):
                name = claude_row_name(m)
                out.append({"id": clean_line(m["value"], 100), "name": clean_line(name, 60),
                            "efforts": list(CLAUDE_EFFORTS),
                            "resolved": clean_line(str(m.get("resolvedModel") or ""), 100)})
        out += [{"id": x, "name": pretty_model(x), "efforts": list(CLAUDE_EFFORTS), "resolved": x} for x in claude_missing(out)]
        self.models_cache = out[:40]
        fn = getattr(self.host, "models_changed", None)
        if fn:
            fn()
        cur = self.cur_model()
        self.meter(model=cur, model_name=self.model_name(cur))

    def model_name(self, model: str | None) -> str | None:

        if pretty_model(model):
            return pretty_model(model)
        for m in self.models_cache:
            if model and (m["id"] == model or m.get("resolved") == model):
                return pretty_model(m.get("resolved")) or m["name"]
        return None

    async def apply_model(self, model: str | None, effort: str | None, default: bool = False) -> str | None:

        if model is not None and not default and self.proc is not None and self.proc.returncode is None:
            try:
                await self.control("set_model", model=model)
            except (RuntimeError, ConnectionError, OSError, asyncio.TimeoutError):
                return "unsupported"
        if default or effort is not None:
            await self._end_proc()                 # the next message starts Claude Code with the new flags
            self.init, self.got_init = {}, False
        return await super().apply_model(model, effort, default)

    async def stop(self) -> None:
        await super().stop()
        p = self.proc
        self.proc = None
        if p and p.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                p.stdin.close()
            _signal_tree(p, signal.SIGTERM)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(p.wait(), 5)
            _signal_tree(p, signal.SIGKILL)

    # ------------------------------------------------ slash commands (slash.py)
    def passthrough(self, name: str) -> bool:
        skills = self.init.get("skills") if isinstance(self.init.get("skills"), list) else []
        return name in skills and name not in slash.WHITELIST

    async def _ensure(self) -> bool:
        return self.proc is not None or await self._spawn()

    async def local(self, text: str) -> dict:

        self.capture, self.boundary, self.last_result = [], None, {}
        try:
            await self.turn(text)
            return {"texts": self.capture, "result": self.last_result, "boundary": self.boundary}
        finally:
            self.capture = None

    async def drop_conversation(self) -> None:
        await self._end_proc()                     # the next message starts Claude Code with the session agent.json names
        self.init, self.got_init = {}, False

    async def cmd_compact(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("还没有对话，不用压缩。", "info")
        t0 = time.monotonic()
        r = await self.local("/compact")
        b = r["boundary"]
        await self.context_meter()
        if b:
            return Result(f"已压缩：{slash.tokens(b.get('pre_tokens'))} → {slash.tokens(b.get('post_tokens'))} tokens"
                          f"{slash.secs(b.get('duration_ms') if isinstance(b.get('duration_ms'), int) else (time.monotonic() - t0) * 1000)}")
        res = r["result"].get("result") if isinstance(r["result"].get("result"), str) else ""
        return Result("没有压缩" + (f"：{clean(res, 300)}" if res.strip() else "（Claude Code 没有报告结果）。"), "error")

    async def cmd_cost(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("本会话花费：$0（还没有对话）", "info")
        r = await self.local("/cost")
        text = r["result"].get("result") if isinstance(r["result"].get("result"), str) else "\n".join(r["texts"])
        if not text.strip():
            return Result("本会话花费：" + slash.NONE, "info")
        return Result("本会话花费（Claude Code 报告）：\n" + clean(text.strip(), 1500))

    async def cmd_context(self, arg: str) -> Result:
        if not await self._ensure():
            return Result("Claude Code 没起来：" + slash.NONE, "error")
        try:
            u = await self.control("get_context_usage")
        except (RuntimeError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            return Result(f"上下文：{slash.NONE}（{clean(str(e), 120) or type(e).__name__}）", "error")
        total, mx = u.get("totalTokens"), u.get("maxTokens")
        cats = [c for c in u.get("categories") or [] if isinstance(c, dict) and c.get("kind") == "used"]
        detail = " · ".join(f"{clean_line(str(c.get('name')), 40)} {slash.tokens(c.get('tokens'))}" for c in cats[:6])
        model = clean_line(str(self.init.get("model") or self.cfg.get("model") or ""), 60)
        return Result(f"上下文 {slash.tokens(total)} / {slash.tokens(mx)}{slash.pct(total, mx)}" + (f" · 模型 {model}" if model else "")
                      + (f"\n{detail}" if detail else ""))

    def _rate_reading(self, upd: dict) -> None:
        """Meter the event, book it to its process's account. After a switch in mid-turn the old account's number is not shown; a refusal is, at once (P433)."""
        proc, self._rate_proc = self._rate_proc, None
        account = getattr(proc, "quota_account", None)
        now = not isinstance(account, str) or account == "@unmanaged" or self.rate.get("status") == "rejected"
        if upd and now:
            self.meter(**upd)
        if proc is None:
            return
        info = self.rate

        async def book():
            from . import accounts, quota
            async with self._rate_lock:
                booked = await quota.host_event(self.host, account, info)
                if upd and not now:
                    active = await asyncio.to_thread(lambda: accounts.load(self.host.st.root)["harness"]["claude"]["active"])
                    if booked in (None, active) and account == active:
                        self.meter(**upd)
        with contextlib.suppress(RuntimeError):
            bg.spawn(book(), "quota_event", bg.host_log(self.host))

    async def cmd_usage(self, arg: str) -> Result:
        r = self.rate if isinstance(self.rate, dict) else {}
        wins = r.get("unifiedWindows") if isinstance(r.get("unifiedWindows"), dict) else {}
        lines = []
        for k, name in (("five_hour", "5 小时窗口"), ("seven_day", "7 天窗口"), ("seven_day_opus", "7 天窗口（Opus）")):
            w = wins.get(k)
            if isinstance(w, dict) and isinstance(w.get("utilization"), (int, float)):
                rs = slash.when(w.get("resetsAt"))
                lines.append(f"{name}已用 {round(100 * w['utilization'])}%" + (f"（{rs} 重置）" if rs else ""))
        if not lines:
            return Result("套餐用量：" + slash.NONE + "（Claude Code 还没报告过：发一条消息之后再看）", "info")
        return Result("套餐用量（Claude Code 报告）：" + "；".join(lines))

    async def cmd_status(self, arg: str) -> Result:
        rows = []
        if await self._ensure():
            with contextlib.suppress(RuntimeError, ConnectionError, OSError, asyncio.TimeoutError):
                st = await self.control("get_status")
                for sec in st.get("sections") or []:
                    for row in (sec.get("rows") if isinstance(sec, dict) else None) or []:
                        if isinstance(row, dict) and row.get("label") in ("Version", "Session ID", "cwd", "Model"):
                            rows.append(f"{clean_line(str(row['label']), 20)}：{clean_line(str(row.get('value')), 200)}")
        if not rows:   # the control request failed: what the host knows itself
            rows = [f"Version：{clean_line(str(self.init.get('claude_code_version') or '?'), 40)}",
                    f"Session ID：{self.host.st.agent_session(self.kind) or '（新对话）'}", f"cwd：{self.cfg['dir']}",
                    f"Model：{clean_line(str(self.init.get('model') or self.cfg.get('model') or '默认'), 80)}"]
        rows += ["审批：Claude Code 问到的都上手机；危险清单生效",
                 "隔离（fence）：" + ("开" if self.cfg.get("fence", True) else "关（--unfenced）")]
        return Result("Agent：Claude Code\n" + "\n".join(rows))

    async def cmd_model(self, arg: str) -> Result:
        if not await self._ensure():
            return Result("Claude Code 没起来，没法换模型。", "error")
        if not arg:
            try:
                r = await self.control("list_models")
            except (RuntimeError, ConnectionError, OSError, asyncio.TimeoutError) as e:
                return Result(f"没拿到模型列表（{clean(str(e), 120) or type(e).__name__}）。", "error")
            cur = self.cfg.get("model") or self.init.get("model") or ""
            models, listed = [], []
            for m in r.get("models") or []:
                if isinstance(m, dict) and isinstance(m.get("value"), str):
                    v = clean_line(m["value"], 100)
                    models.append({"id": v, "name": clean_line(claude_row_name(m), 60),
                                   "desc": clean_line(str(m.get("description") or ""), 120),
                                   "cur": v == cur or m.get("resolvedModel") == cur
                                   or claude_id(cur) is not None and claude_id(m.get("resolvedModel")) == claude_id(cur)})
                    listed.append({"id": v, "resolved": m.get("resolvedModel") if isinstance(m.get("resolvedModel"), str) else None})
            models += [{"id": x, "name": pretty_model(x), "desc": "", "cur": x == cur} for x in claude_missing(listed)]
            return Result(f"Claude Code · 当前模型：{cur or '默认'}。点一个切换（之后的对话都用它）：", models=models[:40])
        if not slash.MODEL_RE.match(arg):
            return Result(f"模型名不对：{clean_line(arg, 100)}", "error")
        try:
            await self.control("set_model", model=arg)
        except (RuntimeError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            return Result(f"没有切换（{clean(str(e), 120) or type(e).__name__}）。", "error")
        self.host.set_model(arg)
        self.meter(model=arg, model_name=self.model_name(arg))
        return Result(humane.of(self, "model.switched_now", model=arg))

    async def cmd_help(self, arg: str) -> Result:
        skills = [s for s in (self.init.get("skills") or []) if isinstance(s, str)][:40]
        return Result(slash.HELP + (("\nClaude Code 的技能（照原文转给它）：" + " ".join("/" + clean_line(s, 40) for s in skills))
                                    if skills else ""))


def make(host, cfg: dict | None):
    if not cfg:
        return None
    if cfg["kind"] == "kimi":
        from .agent_kimi import KimiAgent           # kimi acp + phone approvals (acp.py)
        return KimiAgent(host, cfg)
    if cfg["kind"] == "qwen":
        from .agent_qwen import QwenAgent
        return QwenAgent(host, cfg)
    if cfg["kind"] == "dsh":
        from .agent_dsh import DshAgent
        return DshAgent(host, cfg)
    if cfg["kind"] == "core":
        from .core.adapter import CoreAgent
        return CoreAgent(host, cfg)
    if cfg.get("session_mode") == "shared" and not cfg.get("_workflow_ceo"):
        from .shared import make_shared
        return make_shared(host, cfg)
    if cfg["kind"] == "claude":
        return ClaudeAgent(host, cfg)
    if cfg["kind"] == "codex":
        from .agent_codex import CodexAgent
        return CodexAgent(host, cfg)
    if cfg["kind"] == "opencode":
        from .agent_opencode import OpenCodeAgent
        return OpenCodeAgent(host, cfg)
    return None
