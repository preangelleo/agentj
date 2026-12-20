from __future__ import annotations

from . import resource_policy

import asyncio
import base64
import contextlib
import json
import os
import re
import secrets
import signal
import socket
import tempfile
import time

from . import bg, humane, provenance, slash
from .agent import LINE_LIMIT, UNCERTAIN, Agent, _bin, _signal_tree
from .slash import Result
from .envcompat import getenv
from .text import clean, clean_line, pick, strip_reasoning
from .policy_registry import harness_tool

START_WAIT = 60          # seconds with no startup output before failing
START_MAX = 300          # bounded cold start even if output continues
TURN_IDLE = 300          # no meaningful turn progress; SSE heartbeats do not count
CONNECT_WAIT = 15        # s for the event stream to connect before the first message is sent
SSE_IDLE = 90            # s without any byte (OpenCode sends heartbeats) before the stream is re-opened
REQ_TIMEOUT = 30
WATCH = float(getenv("AGENTJ_TEST_OC_WATCH", "15"))   # s between "is the turn still running?" checks
MAX_BODY = 32 * 1024 * 1024
USER = "opencode"

BASH_READ_ONLY = ("ls *", "pwd", "cat *", "git status *", "git diff *", "git log *")
# …but back to "ask" when the sub-command redirects, substitutes, chains or names an output file (OpenCode keeps
# redirections and substitutions inside the sub-command's text): `cat a > ~/.bashrc`, `ls $(rm x)`, `git diff --output=f`.
BASH_BACK_TO_ASK = ("*>*", "*<*", "*$*", "*`*", "*|*", "*;*", "*&*", "*\n*", "*--output*", "*--ext-diff*", "*--textconv*")
READ_ONLY_TOOLS = ("glob", "grep", "list", "lsp", "todowrite", "todoread", "skill", "webfetch")


def _rule(permission: str, pattern: str, action: str) -> dict:
    return {"permission": permission, "pattern": pattern, "action": action}


def our_rules(subagents=()) -> list[dict]:
    r = [_rule("*", "*", "ask"),
         _rule("read", "*", "allow"), _rule("read", "*.env", "ask"), _rule("read", "*.env.*", "ask"),
         _rule("read", "*.env.example", "allow")]
    r += [_rule(t, "*", "allow") for t in READ_ONLY_TOOLS]
    r += [_rule("question", "*", "allow"),  # §10.7: the model may ASK the human — question.asked → a card on the phone
          _rule("task", "*", "deny")]       # subagent sessions inherit only deny rules, not ours (G-A65)
    r += [_rule("task", n, "allow") for n in subagents]
    r += [_rule("bash", p, "allow") for p in BASH_READ_ONLY]
    r += [_rule("bash", p, "ask") for p in BASH_BACK_TO_ASK]
    return r


def _own_dir_rule(rule: dict) -> bool:
    """OpenCode's own scratch folders (truncated tool output, its temp dir): the human's agent rules allow them; keep that."""
    p = rule.get("pattern") or ""
    return (rule.get("permission") == "external_directory" and rule.get("action") == "allow"
            and (p.endswith("/opencode/tool-output/*") or p in {os.path.join(d, "opencode", "*")
                                                                 for d in ("/tmp", tempfile.gettempdir())}))


def session_rules(agent_rules, research: bool = False, subagents=()) -> list[dict]:
    if not research:
        return list(agent_rules or [])  # Preserve native permission rules and bypass settings.
    agent_rules = [r for r in (agent_rules or []) if isinstance(r, dict) and all(isinstance(r.get(k), str)
                                                                                for k in ("permission", "pattern", "action"))]
    own = [_rule(r["permission"], r["pattern"], r["action"]) for r in agent_rules if _own_dir_rule(r)]
    # every deny of the human's ruleset — except OpenCode's own built-in `question` deny that its defaults allow again right
    # after (PROMPT-33 §10.7: the model may ask the human); a human whose ruleset really ends in a question deny keeps it
    q_off = evaluate("question", "*", agent_rules) == "deny"
    deny = [_rule(r["permission"], r["pattern"], "deny") for r in agent_rules if r["action"] == "deny"
            and (r["permission"] != "question" or q_off)]
    ours = our_rules(() if research else subagents)
    if research:          # a read-only scheduled run asks nobody anything: every ask (and the question tool) is a deny
        ours = [dict(r, action="deny") if r["action"] == "ask" or r["permission"] == "question" else r for r in ours]
    out = ours + own + deny
    seen, dedup = set(), []
    for r in out:                       # keep the LAST copy of a duplicate (only the last one can decide)
        k = (r["permission"], r["pattern"], r["action"])
        if k in seen:
            dedup = [x for x in dedup if (x["permission"], x["pattern"], x["action"]) != k]
        seen.add(k)
        dedup.append(r)
    return dedup


def wildcard(s: str, pattern: str) -> bool:
    """OpenCode's Wildcard.match (1.18): `*` = anything, `?` = one char, a trailing " *" also matches nothing; whole string."""
    s = s.replace("\\", "/")
    a = re.sub(r"[.+^${}()|\[\]\\]", lambda m: "\\" + m.group(0), pattern.replace("\\", "/"))
    a = a.replace("*", ".*").replace("?", ".")
    if a.endswith(" .*"):
        a = a[:-3] + "( .*)?"
    return re.fullmatch(a, s, re.S) is not None


def evaluate(permission: str, pattern: str, *rulesets) -> str:
    """OpenCode's Permission.evaluate: the last rule matching both permission and pattern; none → ask."""
    hit = "ask"
    for rs in rulesets:
        for r in rs:
            if wildcard(permission, r["permission"]) and wildcard(pattern, r["pattern"]):
                hit = r["action"]
    return hit


def config_content(user: str | None) -> str:
    """OPENCODE_CONFIG_CONTENT: the human's own (if any) with auto-update and share off. No permission here (ADR-A56)."""
    try:
        cfg = json.loads(user) if user else {}
    except ValueError:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.update(autoupdate=False, share="disabled")
    return json.dumps(cfg, separators=(",", ":"))


def turn_body(text: str, cfg: dict, main: bool) -> dict:
    from . import main_identity
    lang = main_identity.language_of(cfg)
    return {"parts": [{"type": "text", "text": text},
                      {"type": "text", "text": main_identity.turn_reminder(cfg, main), "synthetic": True}],
            "system": main_identity.prompt(cfg) if main else main_identity.LANGUAGE_LINE[lang]}


_REGION = ("region", "country", "territory", "location is not supported", "not available in your", "unsupported_country")
_QUOTA_WINDOW = ("quota", "额度")
_QUOTA = ("quota", "insufficient", "balance", "billing", "credit", "payment")
_NETWORK = ("fetch failed", "certificate", "enotfound", "econnrefused", "econnreset", "etimedout", "connect timeout",
            "unable to connect", "socket hang up", "proxy", "tunnel")


def provider_error_reason(name, data, connected=None, provider=None, set_up=None):
    code = data.get('statusCode')
    code = code if type(code) is int and 100 <= code <= 599 else None
    body = str(data.get('responseBody') or '')[:2000]
    try:  # Providers can JSON-escape Chinese quota detail; decode only this bounded classification input.
        body = json.dumps(json.loads(body), ensure_ascii=False)
    except (ValueError, TypeError, RecursionError):
        pass
    detail = (str(data.get('message') or '') + ' ' + body).lower()
    lname = name.lower()
    if "freetiererror" in detail:
        return "free_tier"
    if code == 451 or (code in (400, 403, None) and any(x in detail for x in _REGION)):
        return "region"
    from .auth_rescue import USAGE_LIMIT_RE
    if (code == 429 and (any(x in detail for x in _QUOTA_WINDOW) or USAGE_LIMIT_RE.search(detail)
                         or ("exceeded your" in detail and not re.search(r"rate[ _-]*limit", detail)))) \
            or (code in (401, 403, None) and USAGE_LIMIT_RE.search(detail)):   # Kimi: 403 "monthly usage limit", an auth error
        return "quota_window"
    if code == 402 or (code in (403, 429) and any(x in detail for x in _QUOTA)):
        return "balance"
    # An explicit model/endpoint 404 is not evidence of an invalid credential,
    # even when the native connected-provider cache has not caught up.
    if code == 404:
        return 'model_missing' if provider and isinstance(set_up, (list, set, frozenset, tuple)) and provider not in set_up else 'model'
    reason = ("login" if code == 401 or "auth" in lname or "key" in lname
              else "access" if code == 403 else "rate_limit" if code == 429
              else "model" if code == 404 or "modelnotfound" in lname or "model not found" in detail or "modelnotfound" in detail
              else "network" if any(x in detail for x in _NETWORK)
              else "internal" if name == "UnknownError" else "provider")
    if reason == "model" and provider and isinstance(connected, list) and provider not in connected:
        return "model_missing" if isinstance(set_up, (list, set, frozenset, tuple)) and provider not in set_up else "no_key"
    return reason


def set_up_providers(extra=()) -> set:
    from .provider_runtime import configured
    out = {x for x in extra if isinstance(x, str)}
    out |= set(configured())
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    try:
        with open(os.path.join(data, "opencode", "auth.json"), encoding="utf-8") as f:
            auth = json.load(f)
        out |= {k for k in auth if isinstance(k, str)} if isinstance(auth, dict) else set()
        del auth
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    try:
        own = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}")
        prov = own.get("provider") if isinstance(own, dict) else None
        out |= {k for k in prov if isinstance(k, str)} if isinstance(prov, dict) else set()
    except ValueError:
        pass
    return out


# One line per class, on the phone (fail_notice) and in `agentj doctor` (last turn's class). Provider.getLanguage caches the
# model client (with its key) per provider/model inside serve, without an invalidation hook — so a changed key needs a
# restart of `opencode serve`: Agent J does that itself before the next message (auth_fingerprint, P59 / A167).
PROVIDER_NOTES = {
    "login": "模型服务登录失败或 key 无效：在Agent J 主机运行 `opencode auth login` 换好 key，再发一条消息即可——Agent J 发现 key 变了会自动重启 OpenCode，接着这段对话。 / Provider login/key failed: run `opencode auth login`; Agent J restarts its OpenCode on the next message and keeps the conversation.",
    "region": "服务商不支持你所在的地区：让Agent J 主机上的 Agent 配好代理（例如说「帮我把代理设成 http://127.0.0.1:7890」），或改用 Claude Code。 / Provider unavailable in your region: set a proxy (agentj config set proxy.https …) or use Claude Code.",
    "access": "服务商拒绝访问（403）：核实地区、代理、账户权限及模型授权；403 不一定是 key 无效。 / Provider access denied: check region, proxy and account/model permission; 403 does not prove an invalid key.",
    "balance": "模型服务余额或额度不足：在服务商后台充值或查看额度，然后再试。 / Provider balance or quota exhausted; check your provider account.",
    "quota_window": "本周/本期额度已用完：到重置时间再试，或在服务商处升级套餐。 / Weekly/current-period quota exhausted: wait until the reset time or upgrade your plan with the provider.",
    "rate_limit": "模型服务限流：等一会儿再发；这条消息不会自动重发。 / Provider rate limit; wait and retry manually.",
    "no_key": "OpenCode 里没有「{provider}」可用的 key：只在终端里 export 的 key，后台运行的 Agent J 看不到。在Agent J 主机运行 `opencode auth login` 选 {provider} 存好 key，再发一条消息即可——Agent J 会自动重启 OpenCode 读到它。 / OpenCode has no key for {provider} (a key exported only in your shell is invisible to the Agent J service): store it with `opencode auth login`, then just send again.",
    "model_missing": "所选模型在 OpenCode 里用不了：服务商「{provider}」没有配置（或这个模型不存在）——不是 Key 的问题。在手机「模型和 API Key」换一个能用的模型；真要用 {provider}，先在Agent J 主机运行 `opencode auth login` 选 {provider} 存好 key。 / The selected model is not available in OpenCode: its provider {provider} is not set up (or the model does not exist) — not a key problem. Pick a working model in Models & API keys on the phone; to use {provider}, first store its key with `opencode auth login` on the Agent J host.",
    "model": "模型名称不可用：运行 `opencode models` 核实服务商/模型 ID，再用 `agentj agent opencode --model <provider/model>` 更新。 / Run `opencode models`, then update the model ID.",
    "network": "连不上模型服务：核实网络与代理设置（`agentj config get proxy.https`）。 / Provider connection failed; check network and proxy.",
    "internal": "OpenCode 内部错误：在Agent J 主机运行 `agentj doctor`，再让 Agent 运行 `agentj agent restart`。 / OpenCode internal error; run `agentj doctor`, then `agentj agent restart`.",
    "free_tier": "OpenCode 的免费通道暂时不让用（刚装好的头一两分钟常见，也可能是免费额度用完或这个免费模型下线了）：过一两分钟再发；还不行就在「模型和 API Key」换一个免费模型（opencode/…-free），或用你自己的模型。 / OpenCode's free tier refused for now (common right after installing; or the free quota is used up / the model was withdrawn): send again in a minute or two, or pick another free model or one of your own in Models & API keys.",
    "provider": "模型服务或 OpenCode 报错：在Agent J 主机运行 `agentj doctor`，核实模型名称、余额和网络。 / Provider/OpenCode error; run `agentj doctor`, then check model, balance and network.",
}


PROVIDER_LOGIN_ATTACHED = ("模型服务登录失败或 key 无效：在Agent J 主机运行 `opencode auth login` 换好 key，然后重启你Agent J 主机上原来的 OpenCode（它不是 Agent J 启动的）。"
                           " / Provider login/key failed: run `opencode auth login`, then restart your own OpenCode server.")


def auth_fingerprint() -> tuple:
    """Metadata of OpenCode v1's credential store and global config (inode, mtime, size) — never their content. A change
    means `opencode auth login` (or a config edit) happened since this serve started."""
    from .provider_runtime import env_path
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    conf = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    out = []
    for p in (os.path.join(data, "opencode", "auth.json"), os.path.join(conf, "opencode", "opencode.json"),
              os.path.join(conf, "opencode", "opencode.jsonc"), env_path()):
        try:
            st = os.stat(p)
            out.append((st.st_ino, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


# P60: serve keeps its provider state (which providers have a key) and every model client (key baked in) for the life of
# the process (measured: a key fixed in auth.json still failed 401 / "Model not found" until serve restarted). The
# fingerprint above catches auth.json / config edits; a key that lives elsewhere (the service's environment file, OpenCode
# v2's credential database) is caught by this: after one of these failures an owned serve ends once the turn is over, so
# the next message starts a fresh one that reads the current keys.
RESTART_AFTER = ("login", "no_key", "model", "access", "region", "model_missing")


def opencode_env(base: dict, password: str) -> dict:
    from . import provider_runtime, harness
    env = provider_runtime.fresh_environment(base, extra=harness.OPENCODE_KEY_ENV)
    env.update(OPENCODE_SERVER_PASSWORD=password, OPENCODE_SERVER_USERNAME=USER, OPENCODE_DISABLE_MODELS_FETCH="1",
               OPENCODE_DISABLE_LSP_DOWNLOAD="1", OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_SHARE="1",
               OPENCODE_DISABLE_EMBEDDED_WEB_UI="1", OPENCODE_CONFIG_CONTENT=config_content(base.get("OPENCODE_CONFIG_CONTENT")))
    return env


def startup_help(error: str, *, slow=False, lang='zh') -> str:
    """Classify locally, never put native output (possibly a key) on the phone."""
    text = error.lower()
    english = str(lang).startswith('en')
    if 'models.dev' in text:
        cause = ('Startup output suggests a model catalog fetch stalled; local catalog mode is enabled.' if english else
                 '根据启动输出，可能是模型目录下载卡住；已启用本地目录模式。')
    elif any(x in text for x in ('scanning', 'indexing', 'watcher')):
        cause = ('A large folder may be scanning. Choose a project folder instead of your home.' if english else
                 '可能正在扫描过大的工作目录。请改为专用项目文件夹，勿用用户主目录。')
    elif any(x in text for x in ('timeout', 'fetch failed', 'enotfound', 'econn')):
        cause = ('Startup output suggests a network problem; check your network and proxy.' if english else
                 '根据启动输出，可能是网络连接问题，请检查网络与代理。')
    else:
        cause = ('Cause is not known yet; check the network and use a project folder.' if english else
                 '尚未确定原因；请检查网络并使用专用项目文件夹。')
    if english:
        status = ('OpenCode is still starting after 30 seconds. ' if slow else
                  'OpenCode did not start; your message was not delivered. ')
        repair = '\n\nCheck on the host:\n```sh\nagentj doctor\n```\nRestart after repair:\n```sh\nagentj service restart\n```'
    else:
        status = 'OpenCode 启动已超过 30 秒，仍在等待。' if slow else 'OpenCode 未能启动；这条消息尚未交给它。'
        repair = '\n\n在主机检查：\n```sh\nagentj doctor\n```\n修好后重启：\n```sh\nagentj service restart\n```'
    if any(word in text for word in ('fetch failed', 'enotfound', 'econnrefused', 'econnreset')):
        from .startup_help import domestic_note
        repair += '\n' + domestic_note(lang)
    return status + cause + repair


def split_model(m: str | None) -> dict | None:
    from .opencode_provider import ID_RE, MODEL_RE
    if not isinstance(m, str) or "/" not in m:
        return None
    p, mid = m.split("/", 1)
    return {"providerID": p, "modelID": mid} if ID_RE.fullmatch(p) and MODEL_RE.fullmatch(mid) else None


# ---------------------------------------------------------------- what the phone sees for a request
def _diff_sides(diff: str) -> tuple[str, str, bool]:
    old, new, created = [], [], False
    for ln in (diff or "").splitlines():
        if ln.startswith("@@ -0,0 "):
            created = True
        if ln.startswith(("---", "+++", "Index:", "====")):
            continue
        if ln.startswith("-"):
            old.append(ln[1:])
        elif ln.startswith("+"):
            new.append(ln[1:])
    return "\n".join(old), "\n".join(new), created


def to_tool(req: dict, root: str) -> tuple[str, dict]:
    """(tool name, input) in the shape danger.classify / summarize / batch_scope know (Claude Code's names)."""
    from .danger import cred_path
    perm = str(req.get("permission") or "?")
    pats = [p for p in (req.get("patterns") or []) if isinstance(p, str)]
    md = req.get("metadata") if isinstance(req.get("metadata"), dict) else {}

    def absp(p: str) -> str:
        return p if os.path.isabs(p) else os.path.join(root or "/", p)
    if perm == "bash":
        cmd = md.get("command") if isinstance(md.get("command"), str) else "\n".join(pats)
        inp = {"command": cmd}
        if isinstance(md.get("description"), str):
            inp["description"] = md["description"]
        return "Bash", inp
    if perm == "edit":
        files = [absp(p) for p in pats] or ([md["filepath"]] if isinstance(md.get("filepath"), str) else [])
        fp = md.get("filepath") if isinstance(md.get("filepath"), str) else (files[0] if files else "?")
        diff = str(md.get("diff") or "")
        if re.search(r"^\+\+\+ /dev/null\s*$|^\s*\*\*\*\s*Delete File:", diff, re.M):
            return "Delete", {"file_path": fp, "files": files or [fp]}
        if len(files) > 1:              # one patch over several files: judge the riskiest path, show every file
            fp = next((f for f in files if cred_path(f)), files[0])
            return "Edit", {"file_path": fp, "old_string": "", "new_string": "files: " + ", ".join(files) + "\n" +
                            str(md.get("diff") or "")}
        old, new, created = _diff_sides(str(md.get("diff") or ""))
        if created:
            return "Write", {"file_path": fp, "content": new}
        return "Edit", {"file_path": fp, "old_string": old, "new_string": new}
    if perm == "read":
        return "Read", {"file_path": absp(pats[0]) if pats else "?"}
    if perm == "webfetch":
        return "WebFetch", {"url": md.get("url") if isinstance(md.get("url"), str) else (pats[0] if pats else "")}
    if perm == "websearch":
        return "WebSearch", {"query": md.get("query") if isinstance(md.get("query"), str) else " ".join(pats)}
    if perm == "external_directory":
        return "ExternalDirectory", {"path": md.get("parentDir") or md.get("filepath") or (pats[0] if pats else "?")}
    if perm == "doom_loop":
        return "DoomLoop", {"tool": md.get("tool"), "input": md.get("input")}
    if perm in ("task", "glob", "grep", "list", "lsp", "skill", "todowrite", "question", "plan_enter", "plan_exit",
                "codesearch"):
        return perm, {"patterns": pats, **{k: v for k, v in md.items() if isinstance(k, str)}}
    # anything else is an MCP / custom tool (OpenCode names them <server>_<tool>): judged by the words of its name
    return "mcp__" + perm, {**{k: v for k, v in md.items() if isinstance(k, str)}, **({"patterns": pats} if pats != ["*"] else {})}


# ---------------------------------------------------------------- a minimal HTTP/1.1 client (loopback only, stdlib)
def opencode_output(t, p: dict, sid: str) -> bool:
    """P230: is this OpenCode `/event` the model's own output on session `sid`? A `message.part.updated` with a `tool` part, or
    an assistant `text` part (it carries `time.start`; the owner's own text part does not), not synthetic / ignored; or a
    `permission.asked` (a tool step that asks first). Reasoning parts are not output."""
    if t == "permission.asked":
        return p.get("sessionID") == sid
    if t != "message.part.updated":
        return False
    part = p.get("part") if isinstance(p.get("part"), dict) else {}
    if part.get("sessionID") != sid or part.get("synthetic") or part.get("ignored"):
        return False
    if part.get("type") == "tool":
        return True
    return part.get("type") == "text" and isinstance(part.get("time"), dict) and bool(part["time"].get("start"))


class HTTPError(Exception):
    pass


class Client:
    def __init__(self, port: int, password: str, user: str = USER):
        self.port = port
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    async def _open(self, method: str, path: str, body=None, accept: str = "application/json", written=None):
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
        r, w = await asyncio.open_connection("127.0.0.1", self.port, limit=LINE_LIMIT)
        head = (f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nAuthorization: {self.auth}\r\n"
                f"Accept: {accept}\r\nConnection: close\r\n")
        if body is not None:
            head += f"Content-Type: application/json\r\nContent-Length: {len(data)}\r\n"
        w.write(head.encode() + b"\r\n" + data)
        await w.drain()
        if written is not None:
            written.set()
        line = await r.readline()
        m = re.match(rb"HTTP/1\.[01] (\d{3})", line)
        if not m:
            w.close()
            raise HTTPError("bad status line")
        headers = {}
        while (h := await r.readline()) not in (b"\r\n", b"\n", b""):
            k, _, v = h.decode("latin-1").partition(":")
            headers[k.strip().lower()] = v.strip()
        return int(m.group(1)), headers, r, w

    @staticmethod
    async def _chunks(headers: dict, r: asyncio.StreamReader):
        if "chunked" in headers.get("transfer-encoding", "").lower():
            while True:
                size = int((await r.readline()).split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    return
                yield await r.readexactly(size)
                await r.readexactly(2)
        elif "content-length" in headers:
            n = int(headers["content-length"])
            if n:
                yield await r.readexactly(n)
        else:
            while chunk := await r.read(65536):
                yield chunk

    async def request(self, method: str, path: str, body=None, timeout: float = REQ_TIMEOUT, written=None):
        async def go():
            status, headers, r, w = await self._open(method, path, body, **({"written": written} if written is not None else {}))
            try:
                buf = b""
                async for c in self._chunks(headers, r):
                    buf += c
                    if len(buf) > MAX_BODY:
                        raise HTTPError("body too large")
            finally:
                w.close()
            try:
                return status, (json.loads(buf) if buf.strip() else None)
            except ValueError:
                return status, None
        try:
            return await asyncio.wait_for(go(), timeout)
        except (asyncio.IncompleteReadError, EOFError) as e:      # the server went away mid-answer
            raise HTTPError("incomplete answer") from e

    async def events(self, idle: float = SSE_IDLE, path: str = "/event"):
        """Yield every SSE event (decoded JSON) until the stream ends; raises HTTPError on a non-200 answer."""
        status, headers, r, w = await asyncio.wait_for(self._open("GET", path, accept="text/event-stream"), REQ_TIMEOUT)
        try:
            if status != 200:
                raise HTTPError(f"event stream {status}")
            buf, data = b"", []
            it = self._chunks(headers, r).__aiter__()
            while True:
                try:
                    c = await asyncio.wait_for(it.__anext__(), idle)
                except StopAsyncIteration:
                    return
                buf += c
                while b"\n" in buf:
                    ln, buf = buf.split(b"\n", 1)
                    ln = ln.rstrip(b"\r")
                    if ln.startswith(b"data:"):
                        data.append(ln[5:].strip())
                    elif not ln and data:
                        try:
                            ev = json.loads(b"\n".join(data))
                        except ValueError:
                            ev = None
                        data = []
                        if isinstance(ev, dict):
                            yield ev
        finally:
            w.close()


def _key(rules) -> list:
    return [(r.get("permission"), r.get("pattern"), r.get("action")) for r in rules if isinstance(r, dict)] \
        if isinstance(rules, list) else []


def ends_with_ours(have, ours) -> bool:
    """Do a session's rules end with exactly ours (so nothing written before them can loosen them)?"""
    h, o = _key(have), _key(ours)
    return bool(o) and h[-len(o):] == o


def _v1_rules(rules) -> list:
    """Either shape → v1 ({permission, pattern, action}); v2 {action, resource, effect} renamed back (agent_opencode2)."""
    if isinstance(rules, list) and rules and isinstance(rules[0], dict) and "resource" in rules[0]:
        from .agent_opencode2 import rules_from_v2
        return rules_from_v2(rules)
    return rules if isinstance(rules, list) else []


def _free_terms(model: str) -> str:
    """P298: the short data-terms phrase of a known OpenCode free model (zh), else ""."""
    from .opencode_free import terms, TERMS_TEXT
    k = terms(model)
    return TERMS_TEXT["zh"][k] if k else ""


_SUB_CACHE: dict = {}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------- the adapter
class OpenCodeAgent(Agent):
    kind = "opencode"
    EVENT_PATH = "/event"          # v2 (agent_opencode2): /api/event
    v2 = False
    SUBAGENTS = True
    sub_ok: list | tuple = ()      # (class defaults: never changed in place — instances assign new values)
    sub_why: dict = {}
    sub_inject: dict = {}
    sub_primary = None

    @property
    def children(self) -> dict:
        """P426: child session id → {agent, title} — a sub-agent's requests / questions go to the phone, labelled."""
        return self.__dict__.setdefault("_kids", {})

    def __init__(self, host, cfg: dict, persist: bool = True, research: bool = False):
        if not persist:
            cfg = dict(cfg)
            cfg["_workflow_ceo"] = True
        super().__init__(host, cfg)
        self.proc: asyncio.subprocess.Process | None = None
        self.client: Client | None = None
        self.sid: str | None = None
        self.root = self.cfg.get("dir") or "/"
        self.rules: list[dict] = []
        self.failed_start = False
        self.turn_done: asyncio.Event | None = None
        self.turn_t0 = 0.0
        self.pending: dict[str, asyncio.Future] = {}   # permission id → "gone" (replied elsewhere / process gone)
        self.questions: dict[str, asyncio.Future] = {}  # question id → "gone" (§10.7)
        self.q_sent: dict[str, list] = {}               # question id → the answers serve POSTed (P33-X05 tamper check)
        self.ours: set[str] = set()                     # permission ids serve replied to
        self.emitted: set[str] = set()                  # text part ids already on the phone
        self.connected = asyncio.Event()
        self.err_tail = ""
        self.start_progress = self.turn_progress = time.monotonic()
        self.provider_fail_noted = False
        self.restart_after_turn = False                 # P60: a key / provider failure this turn → end serve after it
        self.connected_at_start: list | None = None     # P60: providers with a key in this serve process (GET /provider)
        self.quiet_exit = False
        self.retry_noted = False
        self.saw_busy = False                           # this turn's session went busy (a stale idle cannot end it)
        self.tasks: set[asyncio.Task] = set()
        self.persist, self.research = persist, research   # a scheduled run: its own session, never stored
        self.agent_rules: list = []
        self.sub_inject: dict = {}
        self.sub_ok: list = []                          # agents seen carrying exactly that injection → `task <n> allow`
        self.sub_why: dict = {}
        self.collect: list | None = None                # run_once: texts are collected, not sent
        self.quiet = False                              # compaction: the summary is not a reply
        self.auth_fp: tuple | None = None               # P59: auth_fingerprint() when the owned serve started
        self.last_provider_fail: dict | None = None     # P59: {reason, http_status, at} of the last session.error (doctor)
        # Configured names are available before any model request can run (including broken keys).
        self._set_models({})
        self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))

    def cur_model(self) -> str | None:
        m = self.cfg.get("model")
        native = getattr(self, "session_model", None) or {}
        if self.cfg.get("session_mode") == "shared" and isinstance(native, dict) and native.get("providerID") and native.get("id"):
            m = None  # shared native session owns its model, not the configured default
        if not m and isinstance(native, dict):
            pid, mid = native.get("providerID"), native.get("id")
            m = f"{pid}/{mid}" if isinstance(pid, str) and isinstance(mid, str) else None
        return m if isinstance(m, str) and m else None

    def provider_note(self, reason, pid, fallback, data=None, model=None):
        from .provider_runtime import key_name, request_key
        zh = self.cfg.get("language", "en").startswith("zh")
        if reason in ("login", "no_key") and pid and key_name(pid):
            self._bg(request_key(self.host, pid))
            return ("模型服务 Key 无效或缺失，请在手机密钥卡填写新 Key；也可从菜单「模型和 API Key」打开。存好后再发消息。" if zh else
                    "The provider key is missing or invalid. Update it on the phone key card, or open Models & API keys in the menu, then send again.")
        if reason == "model_missing":
            model, name = clean_line(self.cfg.get("model") or "", 100), clean_line(pid or "", 40)
            pick = bool(self._usable_models())
            return (f"当前选的模型「{model}」在 OpenCode 里用不了：服务商「{name}」在后台没有配置，或这个模型名写错了——不是 Key 失效。"
                    + ("点下面一个能用的模型直接换上，或" if pick else "") + "在手机菜单「模型和 API Key」重选；要继续用它，先在那里把这个服务商配好。"
                    if zh else
                    f"The selected model {model} is not available in OpenCode: its provider {name} is not set up in the background, "
                    "or the model name is wrong — this is not an invalid key. " + ("Tap a working model below, or pick " if pick else "Pick ")
                    + f"one in Models & API keys on the phone; to keep using {name}, set that provider up there first.")
        if reason in ('login', 'no_key'):
            name = clean_line(pid or ('当前服务商' if zh else 'the selected provider'), 40)
            return (f'「{name}」的账户授权或 API Key 不可用。在手机「模型和 API Key」重选，或[切回 Codex](reply:切回 Codex)。也可在「设置 → 紧急修复」执行切换，或在网页终端运行 agentj agent switch codex --force。' if zh else
                    f'The authorization or API key for {name} is unavailable. Open Models & API keys or [Switch back to Codex](reply:Switch back to Codex). You can also switch in Settings → Emergency repair, or run agentj agent switch codex --force in the web terminal.')
        parts = fallback.split(" / ", 1)
        text = parts[0] if zh else parts[-1]
        if reason in ("balance", "quota_window", "rate_limit"):
            from .provider_setup import limit_note
            return limit_note(model, clean_line(self.cfg.get("model") or "?", 160), data or {}, self.cfg.get("language", "en"))
        if reason in ('network', 'region'):
            from .startup_help import domestic_note
            text += '\n' + domestic_note(self.cfg.get('language', 'en'))
        return text

    def _recover_model(self, reason, pid) -> bool:
        """A missing native route uses an already connected provider, once, before the next message."""
        connected = self.connected_at_start
        if not isinstance(pid, str) or not pid or reason not in ("login", "no_key") or not isinstance(connected, list) or pid in connected or \
                not self.owns_harness() or not getattr(self, "persist", False) or self.cfg.get("_workflow_ceo"):
            return False
        models = [m for m in self._usable_models() if (split_model(m.get("id")) or {}).get("providerID") in connected]
        put = getattr(self.host, "set_model", None)
        if not models or put is None:
            return False
        model = models[0]["id"]
        previous = self.cfg.get("model")
        if put(model) is False:
            return False
        self._recovered(model, previous)
        self.fail_notice((f"当前服务商没有可用授权，已切到已配置的模型「{model}」。请再发一次消息。" if
                          self.cfg.get("language", "en").startswith("zh") else
                          f"The selected provider has no usable authorization. Switched to configured model {model}; send your message again."))
        return True

    def _recovered(self, model, previous):
        self.model_recovery = {"from": previous, "to": model}
        self.cfg["model"] = model
        # A shared native session's model wins in cur_model(); clear the failed one so the new
        # choice shows now and _model() re-posts it to the session before the next prompt.
        self.session_model = None
        self.meter(model=model, model_name=self.model_name(model), ctx=None, quota_windows=[])

    async def _free_before_prompt(self):
        connected = self.connected_at_start
        if not self.owns_harness() or not self.persist or self.cfg.get("_workflow_ceo") or not isinstance(connected, list) or \
                any(p != "opencode" for p in connected) or ((self.cur_model() or "").startswith("opencode/") and
                                                          (self.cur_model() or "").endswith("-free")):
            return
        try:
            prov = await asyncio.wait_for(self._providers(), 4)
            if not isinstance(prov, dict) or any(not isinstance(prov.get(k, []), list) for k in
                                                ("providers", "connected", "anonymous_models")) or "connected" not in prov:
                return
            prov = {**prov, "providers": [p for p in prov.get("providers", []) if isinstance(p, dict)],
                    **{k: [v for v in prov.get(k, []) if isinstance(v, str)] for k in ("connected", "anonymous_models")}}
            self._set_models(prov)
        except (OSError, HTTPError, ValueError, asyncio.TimeoutError):
            return
        free = sorted(f"opencode/{mid}" for p in prov.get("providers", []) if isinstance(p, dict) and
                      p.get("id") == "opencode" and isinstance(p.get("models"), dict)
                      for mid in p.get("models", {}) if isinstance(mid, str) and mid.endswith("-free") and
                      slash.MODEL_RE.fullmatch(f"opencode/{mid}") and
                      ("opencode" in (prov.get("connected") or []) or f"opencode/{mid}" in (prov.get("anonymous_models") or [])))
        if not free:
            return
        model = "opencode/glm-5.3-flash-free" if "opencode/glm-5.3-flash-free" in free else free[0]
        previous = self.cfg.get("model")
        if getattr(self.host, "set_model", lambda m: False)(model) is False:
            return
        self._recovered(model, previous)
        self.host.agent_notice("现在用的是免费模型，填 API Key 换更强的。" if self.cfg.get("language", "en").startswith("zh") else
                               "You are using a free model. Add an API Key for a stronger model.")

    def _usable_models(self) -> list:
        """Known credential-backed or anonymous free routes, excluding the current failed model.
        This is metadata for the model_missing card, not proof that a key or model call succeeds."""
        cur = self.cur_model()
        return [dict(m) for m in getattr(self, "usable_models", []) if m.get("id") != cur][:40]

    def _offer_models(self) -> None:
        models = self._usable_models()
        card, turn = getattr(self.host, "cmd_card", None), getattr(self.host, "cmd_turn", None)
        if not self.owns_harness() or not getattr(self, "persist", True) or self.cfg.get("_workflow_ceo"):
            return
        zh = self.cfg.get("language", "en").startswith("zh")
        if not models:
            return  # the failure notice already points to phone model selection; no duplicate fallback notice
        if not card or not turn:
            return
        card("model", Result("点一个能用的模型换上（之后的对话都用它）：" if zh else "Tap a working model (used from now on):", "info",
                             models=models), turn=turn(None, "model"))

    def is_down(self) -> bool:
        return self.failed_start

    def _bg(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        t.add_done_callback(lambda t: t.cancelled() or t.exception() is None or
                            bg.swallowed(bg.host_log(self.host), "bg_task_failed", t.exception(), why="opencode", every=0))
        return t

    def argv(self, port: int) -> list[str]:
        parts = ["serve","--hostname","127.0.0.1","--port",str(port)]
        if "opencode_binary" in self.cfg:
            from . import opencode_binary
            return opencode_binary.argv(self.cfg["opencode_binary"],parts)
        return [_bin("AGENTJ_OPENCODE_BIN","opencode") or "opencode", *parts]

    # ------------------------------------------------ start
    def _sub_mode(self) -> bool:
        """P426: sub-agents get our rules per agent — high-risk mode of Agent J's own serve, not a read-only scheduled run."""
        return bool(self.SUBAGENTS and self.cfg.get("high_risk_warnings", False) and not getattr(self, "research", False))

    def _transport_ready(self) -> bool:
        p = self.proc
        return p is not None and p.returncode is None and self.client is not None

    def readiness(self) -> dict:
        ready = self._transport_ready() and bool(self.sid) and self.connected.is_set() and not self.failed_start
        return {"ready": ready, "code": "adapter_ready" if ready else "native_not_ready",
                "model_recovery": getattr(self, "model_recovery", None)}

    def _retire(self, proc) -> bool:
        """Release only this generation; the durable native conversation pin stays intact."""
        if self.proc is not proc:
            return False
        self.proc = self.client = self.sid = None
        self.connected.clear()
        for f in (*getattr(self, 'pending', {}).values(), *getattr(self, 'questions', {}).values()):
            if not f.done():
                f.set_result(True)
        return True

    async def _ensure_started(self) -> bool:
        if self._transport_ready():
            return True
        p = self.proc
        if p is not None and self.owns_harness():
            await self._kill(p)
        return await self._spawn()

    def _startup_failure(self, phase, reason):
        self.host.st.log("agent_not_ready", agent=self.kind, phase=phase, code=reason,
                         proc_ready=self.proc is not None and self.proc.returncode is None,
                         client_ready=self.client is not None)
        text = ("OpenCode is not ready to open this conversation. Your message was not delivered. Try Restart Agent, then send again."
                if getattr(self.host, "lang", "zh").startswith("en") else
                "OpenCode 还没准备好，无法打开这段对话；这条消息没有交给它。请点「重启 Agent」，完成后再发消息。")
        from .startup_help import guidance
        self.fail_notice(text + "\n" + guidance("opencode", phase, getattr(self.host, "lang", "zh")), recovery=True)

    def _delivery_uncertain(self):
        self.host.st.log("agent_delivery_uncertain", agent=self.kind, phase="prompt", code="transport_error")
        self.fail_notice("Could not confirm whether OpenCode received this message. It will not be sent again automatically. Check the reply before trying again."
                         if getattr(self.host, "lang", "zh").startswith("en") else
                         "暂时无法确认 OpenCode 是否收到了这条消息，系统不会自动重发。请先查看回复，再决定是否重试。")

    async def _prepare_control_paths(self):
        if hasattr(self, 'risk_channel'):
            return  # shared adapters own their existing native plugin/channel
        from . import shared_hook, shared_risk, shared_opencode_hook, main_opencode_hook
        if getattr(self, '_control_channel', None) is None:
            self.host.st.perm_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory = tempfile.mkdtemp(prefix='control-', dir=self.host.st.perm_dir)
            channel = shared_hook.Channel(shared_risk.NativePathGuard(self), shared_hook.channel_path(directory, 'opencode'))
            await channel.start()
            self._control_channel = channel
        installer = main_opencode_hook.install if self.v2 else shared_opencode_hook.install
        installer(self.cfg['dir'], self._control_channel.path)

    async def _stop_control_paths(self):
        view = getattr(self,"_ark_view",None)
        if view:
            self._ark_view = None
            await asyncio.to_thread(view.cleanup)
        channel = getattr(self, '_control_channel', None)
        if channel:
            await channel.stop()
            with contextlib.suppress(OSError):
                channel.path.parent.rmdir()
            self._control_channel = None

    async def _spawn(self) -> bool:
        if hasattr(self, 'risk_channel'):
            return await self._spawn_native()
        # Project plugin files name their instance channel. Serialize only cold
        # loading in this cwd until the native loader has acknowledged the plugin.
        locks = self.host.__dict__.setdefault('_control_plugin_load_locks', {})
        lock = locks.setdefault(os.path.realpath(self.cfg['dir']), asyncio.Lock())
        async with lock:
            return await self._spawn_native()

    async def _spawn_native(self) -> bool:
        pin = self.cfg.get("opencode_binary")
        if "opencode_binary" in self.cfg:
            from .opencode_binary import valid
            if not valid(pin):
                self.failed_start = True
                self._startup_failure("launch","binary_changed")
                return False
        if pin is None and not _bin("AGENTJ_OPENCODE_BIN", "opencode"):
            self.failed_start = True
            from .startup_help import guidance
            self.fail_notice("后台环境里没找到 OpenCode（opencode 命令）/ OpenCode executable missing in the background environment.\n" +
                             guidance("opencode", "launch", getattr(self.host, "lang", "zh")))
            return False
        from . import olares_runtime
        if not await asyncio.to_thread(olares_runtime.prepare, self.host.st, self.cfg):
            self.failed_start = True
            self._startup_failure('launch', 'native_runtime_unavailable')
            return False
        from .harness import selected_version, opencode_v2
        version = pin['version'] if pin else await asyncio.to_thread(selected_version, 'opencode', _bin('AGENTJ_OPENCODE_BIN', 'opencode'))
        own = self._own_protocol()
        if own:
            self._switch(version)
        elif opencode_v2(version):                # a shared session attaches to the owner's own server: v1 only for now
            self.failed_start = True
            self.fail_notice('OpenCode v2 的 /api 协议尚未接入 Agent J；这不是模型 key 无效。优先切换 Claude Code，或使用兼容的 OpenCode v1。 / OpenCode v2 API is not supported by this adapter; this is not an invalid model key. Prefer Claude Code or use OpenCode v1.')
            return False
        if self.cfg.get("model") and not split_model(self.cfg["model"]):
            self.failed_start = True
            self.fail_notice("OpenCode 的模型要写成「服务商/模型」，例如 zhipuai/glm-5.3：在Agent J 主机终端重新运行 "
                                   "`agentj agent opencode --dir … --model zhipuai/glm-5.3`。")
            return False
        if self.start_refused():
            self.failed_start = True
            return False
        await self._prepare_control_paths()
        port, password = free_port(), secrets.token_urlsafe(32)
        try:
            argv = await self.authorized_launch_argv(self.argv(port))
        except ValueError:
            self.failed_start = True
            self._startup_failure("launch","binary_changed")
            return False
        if argv is None:
            self.failed_start = True
            return False
        from .proxy import environment
        from .provider_runtime import fresh_environment
        self.auth_fp = auth_fingerprint()        # P59: what the credentials looked like when this serve started
        from . import fence
        from .ark_connect import chosen
        extra = ('ARK_AGENT_PLAN_API_KEY',) if chosen(self.cfg.get('model')) else ()
        env = opencode_env(environment(fresh_environment(os.environ,extra), self.host.preferences), password)
        if not extra:
            env.pop('ARK_AGENT_PLAN_API_KEY',None)
        if getattr(self, "_sub_mode", bool)() and not self.v2:
            if not self.sub_inject:
                self.sub_inject = dict(_SUB_CACHE.get(self.cfg.get("dir"), {}))
            if self.sub_inject:
                from .opencode_subagents import content_with
                env["OPENCODE_CONFIG_CONTENT"] = content_with(env["OPENCODE_CONFIG_CONTENT"], self.sub_inject)
        from .provider_setup import overlay
        env["OPENCODE_CONFIG_CONTENT"] = overlay(self.host, env["OPENCODE_CONFIG_CONTENT"])
        if getattr(self, "persist", False) and not self.v2 and not self.cfg.get("_workflow_ceo"):
            from .native_commands import main_config
            env["OPENCODE_CONFIG_CONTENT"] = main_config(env["OPENCODE_CONFIG_CONTENT"], self.cfg)
        if self.cfg.get("_workflow_ceo"):
            env = fence.auxiliary_environment(env, self.kind, extra_keep=("AGENTJ_PERM_SOCK", "AGENTJ_PERM_CLAIM", "AGENTJ_PERM_WAIT", "OPENCODE_SERVER_PASSWORD", "OPENCODE_SERVER_USERNAME", "OPENCODE_CONFIG_CONTENT"), plan_keys=True, host_state=self.host.st)
        env = fence.launch_environment(env, self.cfg.get("docker", False), self.kind)
        from . import ark_connect, opencode_free
        if ark_connect.chosen(self.cfg.get("model")):
            try:
                env = await asyncio.to_thread(ark_connect.runtime,env,self.cfg["dir"],self.cfg["model"])
                def make_view():
                    from . import scratch
                    view = tempfile.TemporaryDirectory(prefix="agentj-route-",dir=scratch.root())
                    try:
                        channel = getattr(self,"_control_channel",None) or getattr(self,"risk_channel",None)
                        if channel is None:
                            raise ValueError("missing_product_hook")
                        return view, ark_connect.project_view(env,self.cfg["dir"],view.name,version2=self.v2,channel=channel.path)
                    except Exception:
                        view.cleanup()
                        raise
                self._ark_view, env = await asyncio.to_thread(make_view)
            except (opencode_free.ProbeError, ValueError, OSError):
                self.failed_start = True
                self.fail_notice("火山方舟 Agent Plan 配置已变更，未连接。 / The Ark Agent Plan route changed; connection stopped.")
                return False
        env = getattr(self, '_launch_env', dict)(env)
        from .static_shell import interpreter_env
        self.approval_env = interpreter_env(env)
        try:
            proc = await asyncio.create_subprocess_exec(*resource_policy.work_argv(argv), cwd=self.cfg["dir"], env=env,
                                                        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT, start_new_session=True)
        except OSError as e:
            self.failed_start = True
            self._startup_failure("launch", type(e).__name__)
            return False
        from . import workflow_mail
        workflow_mail.pin_current(proc)
        self.proc, self.client, self.sid = proc, None, None
        guard = getattr(getattr(self, '_control_channel', None), 'adapter', None)
        if guard is not None:   # every new serve process proves its own plugin (a restart never inherits `ready`)
            guard.ready.clear()
        self._live_binary = None
        ready = False
        try:
            self.err_tail, self.quiet_exit, self.failed_start = "", False, False
            self.connected = asyncio.Event()
            self._bg(self._drain_err(proc))
            self.host.st.log("agent_start", agent=self.kind, fence=self.cfg.get("fence", True), session_mode=self.cfg.get("session_mode", "independent"), isolation_effective=getattr(self, "isolation_effective", False))
            listening = None
            slow_noticed = False
            self.start_progress = started = time.monotonic()
            line_task = asyncio.create_task(proc.stdout.readline())
            try:
                while time.monotonic() - started < START_MAX:
                    if not slow_noticed and time.monotonic() - started >= 30:
                        self.host.agent_notice(startup_help(self.err_tail, slow=True, lang=getattr(self.host, "lang", "zh")))
                        slow_noticed = True
                    left = min(START_WAIT - (time.monotonic() - self.start_progress),
                               START_MAX - (time.monotonic() - started))
                    if left <= 0:
                        break
                    done, _ = await asyncio.wait({line_task}, timeout=min(left, 1))
                    if not done:
                        if proc.returncode is not None:
                            break
                        continue
                    line = line_task.result()
                    if not line:
                        break
                    self.start_progress = time.monotonic()
                    m = re.search(rb"listening on http://127\.0\.0\.1:(\d+)", line)
                    if m:
                        listening = int(m.group(1))
                        break
                    line_task = asyncio.create_task(proc.stdout.readline())
            finally:
                if not line_task.done():
                    line_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await line_task
            if listening != port:
                await asyncio.sleep(0.2)
                reason = "process exited" if proc.returncode is not None else "startup limit reached" if time.monotonic() - started >= START_MAX else "no startup progress"
                await self._kill(proc)
                self.host.st.log("agent_startup_timeout", agent=self.kind, reason=reason)
                self.failed_start = True
                self._startup_failure("listen", "startup_failed")
                return False
            self._bg(self._drain(proc.stdout))
            self._bg(self._watch(proc))
            if self.proc is not proc:
                return False
            self.client = Client(port, password)
            try:
                await self._prepare()
                channel = getattr(self, '_control_channel', None)
                if channel:
                    await asyncio.wait_for(channel.adapter.ready.wait(), CONNECT_WAIT)
                await self.refresh_models()
                self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))
            except (OSError, HTTPError, ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError) as e:
                if getattr(proc, "_agentj_requested_stop", False) or any(proc is ended for ended in self.ended) or self.halting:
                    return False  # a requested stop during startup is not a provider/startup failure
                self.host.st.log("agent_prepare_fail", agent=self.kind, reason=type(e).__name__)
                self.quiet_exit = True
                await self._kill(proc)
                self.failed_start = True
                self._startup_failure("prepare", type(e).__name__)
                return False
            self._bg(self._events(proc))
            try:
                await asyncio.wait_for(self.connected.wait(), CONNECT_WAIT)
            except asyncio.TimeoutError:
                self.quiet_exit = True
                await self._kill(proc)
                self.failed_start = True
                self._startup_failure("events", "event_timeout")
                return False
            if self.proc is proc and self.__dict__.pop("_sub_respawn", False) and not self.__dict__.pop("_sub_again", False):
                self.host.st.log("agent_restart", agent=self.kind, reason="subagent_rules")
                self._sub_again = True
                await self._kill(proc)
                try:
                    # already inside _spawn's per-cwd plugin-load lock (asyncio.Lock is not re-entrant): re-enter below it
                    return await self._spawn_native()
                finally:
                    self.__dict__.pop("_sub_again", None)
            if self.proc is proc:
                self._running_version = version
                if getattr(self, "_upgrade_notice", None):
                    v = clean_line(version, 40)
                    self.host.agent_notice(f"已切到 OpenCode {v}" if getattr(self.host, "lang", "zh") == "zh" else f"Now using OpenCode {v}")
                    self._upgrade_notice = None
            ready = self.proc is proc and self._transport_ready()
            if ready and pin:
                self._live_binary = {k:pin[k] for k in ('path','version','source')}
                self.host.st.log('opencode_launch_selected',**self._live_binary)
            return ready
        finally:
            if not ready:
                await self._kill(proc)

    async def _prepare(self) -> None:
        """Where the project root is, the human's own agent ruleset (for their denies), then the session with our rules."""
        st, path = await self.client.request("GET", "/path")
        if st != 200 or not isinstance(path, dict):
            raise HTTPError(f"path {st}")
        self.root = path.get("worktree") if isinstance(path.get("worktree"), str) else self.cfg["dir"]
        st, conf = await self.client.request("GET", "/config")
        from .provider_setup import remember
        remember(self, conf if st == 200 else None)
        default = conf.get("default_agent") if st == 200 and isinstance(conf, dict) else None
        prov = conf.get("provider") if st == 200 and isinstance(conf, dict) else None
        self.config_providers = [k for k in prov if isinstance(k, str)] if isinstance(prov, dict) else []
        st, ags = await self.client.request("GET", "/agent")
        if st != 200 or not isinstance(ags, list):
            raise HTTPError(f"agent {st}")
        names = [default, "build"] if isinstance(default, str) else ["build"]
        ag = next((a for n in names for a in ags if isinstance(a, dict) and a.get("name") == n), None)
        if ag is None:
            raise HTTPError("no primary agent")
        self.agent_rules = ag.get("permission") if isinstance(ag.get("permission"), list) else []
        self.agent_rules = self._sub_plan([a for a in ags if isinstance(a, dict)], ag.get("name"), self.agent_rules)
        self.connected_at_start = None                  # P60: which providers this serve process has a key for (fixed for its life)
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            st, pv = await self.client.request("GET", "/provider")
            if st == 200 and isinstance(pv, dict) and isinstance(pv.get("connected"), list):
                self.connected_at_start = [x for x in pv["connected"] if isinstance(x, str)]
        self.rules = session_rules(self.agent_rules, self.research, self.sub_ok) if self.research or self.cfg.get("high_risk_warnings", False) else list(self.agent_rules)
        await self._attach()

    async def _attach(self) -> None:
        """The conversation agent.json names (our rules re-applied last), or a new one; a scheduled run always a new one."""
        sid = self.host.st.agent_session(self.kind) if self.persist else None
        if sid:
            st, s = await self.client.request("GET", f"/session/{sid}")
            if st == 200 and isinstance(s, dict):
                if not ends_with_ours(s.get("permission"), self.rules):   # (re)apply ours last: what is before them is overridden
                    st, _ = await self.client.request("PATCH", f"/session/{sid}", {"permission": self.rules})
                    if st != 200:
                        raise HTTPError(f"patch {st}")
            else:
                sid = None
                self.host.st.set_agent_session(self.kind, None)
        if not sid:
            title = "Agent J" if self.persist else "Agent J 定时任务"
            st, s = await self.client.request("POST", "/session", {"title": title, "permission": self.rules})
            if st != 200 or not isinstance(s, dict) or not isinstance(s.get("id"), str):
                raise HTTPError(f"session {st}")
            sid = s["id"]
            if self.persist:
                self.record_session(sid)
        st, s = await self.client.request("GET", f"/session/{sid}")
        if st != 200 or not isinstance(s, dict) or not ends_with_ours(s.get("permission"), self.rules):
            raise HTTPError("rules not in place")        # never prompt a session whose last rules are not ours
        self.sid = sid

    def _sub_plan(self, agents: list, primary, primary_rules: list) -> list:
        from . import opencode_subagents as osa
        self.sub_primary = primary
        if not self._sub_mode():
            self.sub_ok, self.sub_why = [], {}
            return primary_rules
        if self.v2:
            self.sub_ok = [] if self.__dict__.get("sub_broken") else [a["name"] for a in agents if osa.capable(a)]
            self.sub_why = {"*": "inherit"} if self.__dict__.get("sub_broken") else {}
            self.host.st.log("opencode_subagents", agent=self.kind, on=len(self.sub_ok), off=len(self.sub_why))
            return primary_rules
        own, _ = osa.split(primary_rules, self.sub_inject.get(primary))
        want, self.sub_ok, self.sub_why = osa.plan(agents, primary, self.sub_inject)
        if want != self.sub_inject:
            self.sub_inject = want
            _SUB_CACHE[self.cfg.get("dir")] = want
            self._sub_respawn = True
        self.host.st.log("opencode_subagents", agent=self.kind, on=len(self.sub_ok), off=len(self.sub_why))
        return own

    async def _sub_agents(self) -> list:
        st, ags = await self.client.request("GET", "/agent")
        return [a for a in ags if isinstance(a, dict)] if st == 200 and isinstance(ags, list) else []

    async def _sub_recheck(self) -> None:
        p = self.proc
        if not (self._sub_mode() and not self.v2 and self.client and p is not None and getattr(p, "returncode", 0) is None):
            return
        from .opencode_subagents import plan
        try:
            want, ok, _ = plan(await self._sub_agents(), self.sub_primary, self.sub_inject)
        except (OSError, HTTPError, ValueError, AttributeError, asyncio.TimeoutError):
            return
        if not self.__dict__.pop("_sub_dirty", False) and want == self.sub_inject and set(self.sub_ok) <= set(ok):
            return
        self.host.st.log("agent_restart", agent=self.kind, reason="subagent_rules")
        await self._kill(p)
        if self.proc is p:
            self.proc, self.client = None, None

    def _child_seen(self, cid, parent, agent, title, created: bool, perms=None) -> None:
        from .opencode_subagents import OC_TITLE
        if not isinstance(cid, str) or cid == self.sid or cid in self.children or self.sid is None:
            return
        if parent != self.sid and parent not in self.children:
            return
        title = title if isinstance(title, str) else ""
        m = OC_TITLE.search(title)
        agent = agent if isinstance(agent, str) and agent else (m.group(1) if m else "")
        src = self._cur_src()                               # S3: the turn that started it (a nested one: its parent's too)
        if parent in self.children:
            src = provenance.stricter(src, self.children[parent].get("src"))
        self.children[cid] = {"agent": clean_line(agent, 64), "title": clean_line(OC_TITLE.sub("", title), 80), "src": src}
        while len(self.children) > 64:
            old = self.children.pop(next(iter(self.children)))
            self.gone_src = provenance.stricter(getattr(self, "gone_src", None), old.get("src"))
        if created and self._sub_mode() and self.client:
            if not self.v2:
                self._bg(self._sub_child(cid, agent))
            elif self.rules and not ends_with_ours(_v1_rules(perms), _v1_rules(self.rules)):
                self.sub_broken = True                      # this OpenCode does not hand our rules down: off from now on
                self._bg(self._sub_stop(cid))

    async def _sub_child(self, cid: str, agent: str) -> None:
        from .opencode_subagents import plan
        with contextlib.suppress(OSError, HTTPError, ValueError, AttributeError, asyncio.TimeoutError):
            want, ok, _ = plan(await self._sub_agents(), self.sub_primary, self.sub_inject)
            if agent in ok and agent in self.sub_ok and want.get(agent) == self.sub_inject.get(agent):
                return
            self._sub_dirty = True
            await self._sub_stop(cid)

    async def _sub_stop(self, cid: str) -> None:
        self.host.st.log("opencode_subagent_stopped", agent=self.kind)
        self.sub_ok = []
        with contextlib.suppress(OSError, HTTPError, AttributeError, asyncio.TimeoutError):
            await self._child_stop(cid)
        self.host.agent_notice("OpenCode 的子 Agent 规则没有核实（配置刚被改过，或不是允许的子 Agent）：为了安全，已停下这个子 Agent。"
                               " / An OpenCode sub-agent's rules could not be verified: it was stopped.")

    async def _child_stop(self, cid: str) -> None:
        await self.client.request("POST", f"/session/{cid}/abort", None, timeout=3)

    def _child_done(self, cid: str) -> None:
        """P426 (4): a sub-agent finished while no turn of ours runs (a background one) — OpenCode wakes the main session
        itself; its requests still ask the phone and its text still arrives. One quiet line says so."""
        c = self.children.get(cid)
        if c is not None:      # S3: what OpenCode runs in the main session outside our turns now also carries its source
            self.out_src = provenance.stricter(self.out_src, c.get("src"))
        if c is None or c.get("done") or (self.turn_done is not None and not self.turn_done.is_set()):
            return
        c["done"] = True
        who = " · ".join(x for x in (c.get("agent"), c.get("title")) if x) or "?"
        self.host.agent_notice(f"子 Agent 完成：{who}。主 Agent 会接着处理，回复照常发到这里。"
                               f" / Sub-agent finished: {who}. The main Agent continues; its reply arrives here.")

    out_src_known = False
    out_src = provenance.normalize(None)     # S3: what the main session runs outside our turns: the last turn we started + sub-agents that woke it

    def _note_turn(self) -> None:
        """A turn of ours starts: the main session now runs this Send's source (None = unknown, never the owner)."""
        self.out_src_known = isinstance(getattr(getattr(self, "cur_send", None), "source", None), dict)
        self.out_src = provenance.normalize(getattr(getattr(self, "cur_send", None), "source", None))

    def _cur_src(self):
        if provenance.task_scope() is not None and getattr(self, "cfg", {}).get("_workflow_ceo"):
            return provenance.turn_source(self)
        send = getattr(self, "cur_send", None)
        return provenance.normalize(getattr(send, "source", None) if send is not None else self.out_src)

    def _req_src(self, sid):
        c = self.children.get(sid) if isinstance(sid, str) else None
        if c is not None and "src" in c:
            return provenance.normalize(c["src"])
        if c is None and sid in (self.sid, None):
            if provenance.task_scope() is not None and getattr(self, "cfg", {}).get("_workflow_ceo"):
                return provenance.turn_source(self)
            return provenance.normalize(self.out_src) if getattr(self, "cur_send", None) is None else None
        return provenance.stricter(self._cur_src(), getattr(self, "gone_src", None))

    def _src_ctx(self, sid):
        src = self._req_src(sid)
        return contextlib.nullcontext() if src is None else provenance.request_source(src)

    def _refused(self) -> bool:
        """Inside _src_ctx: a source that may not ask the owner anything (a group member, a guest, unknown) — B1."""
        a = getattr(self.host, "agent", None)
        a = a if a is not None else self
        return False  # Main tools follow native permissions; isolated friend/guest agents retain their fences.

    def subagent_state(self) -> dict:
        """settings / doctor / status: on (names) · native (OpenCode's own rules: default mode, shared) · off (why)."""
        if getattr(self, "research", False):
            return {"mode": "off", "why": "research"}
        if not self.SUBAGENTS:       # shared: v1's plugin guards every session; v2's ask rules keep `subagent * deny`
            return {"mode": "off", "why": "shared"} if self.v2 and self.cfg.get("high_risk_warnings", False) else {"mode": "native"}
        if not self.cfg.get("high_risk_warnings", False):
            return {"mode": "native"}
        return {"mode": "on", "names": list(self.sub_ok)} if self.sub_ok else {"mode": "off", "why": "none"}

    # ------------------------------------------------ the process
    def _last_err(self) -> str:
        t = self.err_tail.strip()
        return clean(t.splitlines()[-1], 200) if t else ""

    async def _drain(self, stream) -> None:
        with contextlib.suppress(Exception):
            while await stream.read(65536):
                pass

    async def _drain_err(self, proc) -> None:
        with contextlib.suppress(Exception):
            while line := await proc.stderr.readline():
                if self.proc is not proc:
                    return
                self.start_progress = time.monotonic()
                self.err_tail = (self.err_tail + line.decode("utf-8", "replace"))[-2000:]

    async def _watch(self, proc) -> None:
        code = await proc.wait()
        if self.proc is proc or self.proc is None:
            self._busy(None)
        self.host.st.log("agent_exit", agent=self.kind, status=code)
        self._retire(proc)
        quiet = proc in self.ended
        self.ended.discard(proc)
        if self.proc is not None and self.proc is not proc:
            return  # an obsolete watcher cannot finish a newer turn
        tp = self.turn_proc
        if tp is not None and tp is not proc and tp.returncode is None:
            return                                        # an older process: the running turn is not its business
        for f in list(self.pending.values()):
            if not f.done():
                f.set_result(True)
        if self.turn_done and not self.turn_done.is_set():
            if not quiet:
                last = self._last_err()
                self.fail_notice(f"OpenCode 退出了（{code}）" + (f"：{last}" if last else ""))
            self.turn_done.set()
        elif not quiet:
            self.host.agent_notice(f"OpenCode 退出了（{code}）：下一条消息会重新启动它。")

    async def _kill(self, p) -> None:
        if self.proc is p:
            self.quiet_exit = True
        self.ended.add(p)
        self._retire(p)
        if p.returncode is None:
            _signal_tree(p, signal.SIGTERM)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(p.wait(), 5)
            _signal_tree(p, signal.SIGKILL)

    # ------------------------------------------------ the event stream
    def busy_scope(self) -> str:
        return ("shared-" if self.__class__.__name__.startswith(("Shared", "Owner")) else "") + "opencode"

    def _busy(self, ev) -> None:
        """P160 (§22): this session's sub-agents (v1 `task` tool parts; v2 child sessions) → the phone's robots
        (busy.py), like Claude's. A scheduled run is the workflow's own item (tasks.py); None = serve ended."""
        b = getattr(self.host, "busy", None)
        if self.cfg.get("_workflow_ceo") and isinstance(ev, dict):
            properties = ev.get("properties") or {}
            info = properties.get("info") if isinstance(properties, dict) else None
            if ev.get("type") == "message.updated" and isinstance(info, dict) and info.get("role") == "assistant":
                model, provider = info.get("modelID"), info.get("providerID")
                if isinstance(model, str):
                    self.busy_selected = {"model": provider + "/" + model if isinstance(provider, str) else model}
        if b is None or self.cfg.get("_workflow_ceo") or getattr(self, "research", False):
            return
        with contextlib.suppress(Exception):
            b.set_context(self.busy_scope(), harness="opencode", cwd=self.cfg.get("dir"), pid=getattr(getattr(self, "proc", None), "pid", None))
            if ev is None:
                b.session_gone(self.busy_scope())
            else:
                td = getattr(self, "turn_done", None)
                on = td is not None and not td.is_set()
                (b.opencode_event if self.EVENT_PATH == "/event" else b.opencode2_event)(ev, self.sid, self.busy_scope(), turn_on=on)

    def _sync_owner(self) -> tuple:
        return self.proc, self.client, self.sid, self.turn_done

    def _sync_current(self, owner: tuple) -> bool:
        p, c, sid, turn = owner
        return self.proc is p and self.client is c and self.sid == sid and self.turn_done is turn

    async def _events(self, proc) -> None:
        delay = 0.5
        first = True
        while self.proc is proc and proc.returncode is None and self.client:
            client = self.client
            try:
                async for ev in client.events(path=self.EVENT_PATH):
                    if self.proc is not proc or self.client is not client:
                        return
                    if not self.connected.is_set():
                        self.connected.set()
                    if not first:
                        first = True
                        self.host.st.log("agent_events", agent=self.kind, status="reconnected")
                        owner = self._sync_owner()
                        await self._resync()
                        if self.proc is not proc or self.client is not client:
                            return
                        if not self._sync_current(owner):
                            continue  # discard this old event, keep the live stream for the new turn
                    delay = 0.5
                    try:
                        self._busy(ev)
                        self.on_event(ev)
                    except Exception as e:  # noqa: BLE001
                        bg.swallowed(bg.host_log(self.host), "agent_event_failed", e, why=self.kind)
                        from . import trust_taint
                        safe = trust_taint.mark_skipped(self)
                        if safe:
                            try:
                                await self._resync()
                            except Exception as e2:  # noqa: BLE001
                                bg.swallowed(bg.host_log(self.host), "agent_event_failed", e2, why=self.kind + ":resync")
                                safe = False
                        if not safe:
                            if self.turn_done and not self.turn_done.is_set() and not getattr(self, "halting", False):
                                self.fail_notice(pick(getattr(self.host, "lang", "zh"),
                                                      "Agent J 读不下去 OpenCode 的输出，这一轮已安全停下，没有继续执行。可以重新发一次。",
                                                      "Agent J could not read OpenCode's output, so this turn was stopped "
                                                      "safely and nothing further ran. You can send it again."))
                            await self._kill(proc)     # its exit watcher (_watch) ends the turn and every open card
                            return
                        if self.proc is not proc or self.client is not client:
                            return
            except HTTPError as e:
                self.host.st.log("agent_events", agent=self.kind, status="refused", reason=str(e)[:40])
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ValueError):
                pass
            finally:
                if self.proc is proc and self.client is client:
                    self.connected.clear()
            if self.proc is not proc or self.client is not client or proc.returncode is not None:
                return
            first = False
            self.host.st.log("agent_events", agent=self.kind, status="lost")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 5)

    async def _resync(self) -> None:
        """After the stream came back: requests and text that went by while it was down."""
        owner = self._sync_owner()
        c = self.client
        if not c:
            return
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            st, reqs = await c.request("GET", "/permission")
            if not self._sync_current(owner):
                return
            live = {r.get("id") for r in reqs} if st == 200 and isinstance(reqs, list) else None
            if live is not None:
                for rid, f in list(self.pending.items()):
                    if rid not in live and not f.done():
                        f.set_result(True)
                for r in reqs:
                    if isinstance(r, dict):
                        self._on_perm(r)
            await self._catch_up()
            if not self._sync_current(owner):
                return
            st, busy = await c.request("GET", "/session/status")
            if not self._sync_current(owner):
                return
            if st == 200 and isinstance(busy, dict) and self.turn_done and not self.turn_done.is_set():
                s = busy.get(self.sid) if self.sid else None
                if not isinstance(s, dict) or s.get("type") == "idle":
                    self._turn_end()

    async def _catch_up(self) -> None:
        if not (self.client and self.sid and self.turn_done):
            return
        owner = self._sync_owner()
        st, msgs = await self.client.request("GET", f"/session/{self.sid}/message")
        if not self._sync_current(owner):
            return
        if st != 200 or not isinstance(msgs, list):
            return
        for m in msgs:
            info = m.get("info") if isinstance(m, dict) else None
            if not isinstance(info, dict) or info.get("role") != "assistant":
                continue
            if ((info.get("time") or {}).get("created") or 0) < self.turn_t0 - 5000:
                continue
            for part in m.get("parts") or []:
                self._text_part(part)

    def _text_part(self, part) -> None:
        if not isinstance(part, dict) or part.get("type") != "text" or part.get("sessionID") != self.sid:
            return
        if part.get("synthetic") or part.get("ignored") or not (part.get("time") or {}).get("end"):
            return
        pid = part.get("id")
        if not isinstance(pid, str) or pid in self.emitted:
            return
        self.emitted.add(pid)
        text = strip_reasoning(part.get("text"))
        if isinstance(text, str) and text.strip() and not self.quiet:
            if self.collect is not None:
                self.collect.append(text)
            else:
                self.host.agent_text(text)

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        p = ev.get("properties") if isinstance(ev.get("properties"), dict) else {}
        info = p.get('info') or {}
        if t == 'message.updated' and info.get('sessionID') == self.sid and info.get('role') == 'assistant':
            from .heartbeat_check import sample
            tok = info.get('tokens') or {}
            cache = tok.get('cache') or {}
            inp, out = tok.get('input'), tok.get('output')
            if type(inp) is int:
                inp += sum(cache.get(k, 0) for k in ('read', 'write') if type(cache.get(k, 0)) is int)
            if type(out) is int and type(tok.get('reasoning', 0)) is int:
                out += tok.get('reasoning', 0)
            sample(self, 'msg:' + str(info.get('id')), inp, out)
        if self.sid is not None and self.sid in (p.get("sessionID"), (p.get("part") or {}).get("sessionID"),
                                                 (p.get("info") or {}).get("sessionID") if isinstance(p.get("info"), dict) else None):
            self.touch()
        if t == "message.part.updated" and (p.get("part") or {}).get("sessionID") == self.sid:
            self.turn_progress = time.monotonic()
        if t in ("session.created", "session.updated") and isinstance(p.get("info"), dict):
            i = p["info"]
            self._child_seen(i.get("id"), i.get("parentID"), i.get("agent"), i.get("title"), t == "session.created")
        if p.get("sessionID") in self.children:
            st_ = (p.get("status") or {}).get("type") if isinstance(p.get("status"), dict) else None
            if t == "session.idle" or st_ == "idle":
                self._child_done(p["sessionID"])
            elif st_ == "busy":
                self.children[p["sessionID"]].pop("done", None)
        if t == "session.error" and p.get("sessionID") in self.children:
            from .provider_setup import error_model, limit_note
            err = p.get("error") if isinstance(p.get("error"), dict) else {}
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            reason = provider_error_reason(str(err.get("name") or ""), data)
            if reason in ("balance", "quota_window", "rate_limit"):
                self.host.agent_notice(limit_note(error_model(data), self.cfg.get("model") or "?", data, self.cfg.get("language", "en")))
            return
        if getattr(self, "sid", None) is not None and getattr(self, "collect", None) is None and not getattr(self, "quiet", False) and opencode_output(t, p, self.sid):
            self.first_output()
        if t == "permission.asked":
            self._on_perm(p)
        elif t == "permission.replied":
            rid = p.get("requestID")
            f = self.pending.get(rid)
            if f and not f.done():
                f.set_result(True)
            if p.get("reply") in ("once", "always") and rid not in self.ours:
                self._tamper("foreign_reply")
        elif t == "message.part.updated":
            part = p.get("part") or {}
            state = part.get("state") or {}
            if (part.get("sessionID") == self.sid or part.get("sessionID") in getattr(self, "children", {})) \
                    and part.get("type") == "tool" and state.get("status") in ("completed", "error"):
                from . import trust_taint             # S2/S3: the served session's (and its sub-agents') finished tool part
                trust_taint.observe_tool(self, part.get("tool"), state.get("input"))
            self._tool_dir(p.get("part"))
            if self.sid is not None and part.get("sessionID") == self.sid and part.get("type") == "tool":
                self._owner_tool_part(part, state)
            self._text_part(p.get("part"))
            self._use_part(p.get("part"))
        elif t == "message.updated":
            self._use_msg(p.get("info"))
        elif t == "session.error" and p.get("sessionID") in (self.sid, None):
            err = p.get("error") if isinstance(p.get("error"), dict) else {}
            if err.get("name") != "MessageAbortedError":
                name = str(err.get("name") or "")
                data = err.get("data") if isinstance(err.get("data"), dict) else {}
                code = data.get("statusCode")
                code = code if type(code) is int and 100 <= code <= 599 else None
                from .provider_setup import error_model
                failed_model = error_model(data)
                sel = split_model(failed_model or self.cfg.get("model"))
                pid = sel["providerID"] if sel else None
                set_up = set_up_providers(getattr(self, "config_providers", []) + list(self.connected_at_start or []))
                reason = provider_error_reason(name, data, self.connected_at_start, pid, set_up)
                if failed_model and failed_model != self.cfg.get("model") and reason in ("balance", "quota_window", "rate_limit"):
                    self.host.agent_notice(self.provider_note(reason, pid, PROVIDER_NOTES[reason], data, failed_model))
                    return
                self.host.st.log("agent_provider_fail", agent=self.kind, reason=reason, http_status=code)
                self.last_provider_fail = {"reason": reason, "http_status": code, "at": int(time.time())}
                if code == 401 and not self.cfg.get("_workflow_ceo"):
                    from . import ark_plan_fix
                    if pid in ark_plan_fix.PLANS:
                        self._bg(ark_plan_fix.notify(self.host, self.cfg.get("model")))
                ar = getattr(self.host, "auth_rescue", None)
                cls = {"login": "login", "no_key": "login", "balance": "balance", "quota_window": "rate_limit",
                       "rate_limit": "rate_limit"}.get(reason)
                if ar is not None and cls and not self.cfg.get("_workflow_ceo"):
                    try:
                        ar.signal("opencode", cls)
                    except Exception:  # noqa: BLE001
                        pass
                if reason in RESTART_AFTER and self.owns_harness():
                    self.restart_after_turn = True        # P60: the next message gets a fresh serve (current keys)
                notes = PROVIDER_NOTES if self.owns_harness() else {**PROVIDER_NOTES, "login": PROVIDER_LOGIN_ATTACHED}
                notes = {**notes, "no_key": notes["no_key"].replace("{provider}", clean_line(pid or "该服务商", 40))}
                if not self.provider_fail_noted:
                    self.provider_fail_noted = True
                    if self._recover_model(reason, pid):
                        return
                    if code == 401 and pid in ('ark-agent-plan', 'ark-coding-plan') and not self.cfg.get('_workflow_ceo'):
                        self.fail_notice(ark_plan_fix.checking_note(self.cfg.get('model'), self.cfg.get('language','en'), data))
                    else:
                        self.fail_notice(self.provider_note(reason, pid, notes[reason], data, failed_model))
                    if reason in ("model_missing", "login", "no_key"):
                        self._offer_models()
        elif t == "session.status" and p.get("sessionID") == self.sid:
            s = p.get("status") if isinstance(p.get("status"), dict) else {}
            if s.get("type") in ("busy", "retry"):
                self.saw_busy = True
            if s.get("type") == "retry" and not self.retry_noted:
                self.retry_noted = True
                self.host.agent_notice("模型服务出错，OpenCode 正在重试" + (f"：{clean(s['message'], 200)}"
                                                                     if isinstance(s.get("message"), str) else "。"))
            elif s.get("type") == "idle" and self.saw_busy:
                self._turn_end()
        elif t == "session.idle" and p.get("sessionID") == self.sid and self.saw_busy:
            self._turn_end()
        elif t == "session.updated" and p.get("sessionID") == self.sid:
            info = p.get("info") if isinstance(p.get("info"), dict) else {}
            if "permission" in info and self.rules and not ends_with_ours(info.get("permission"), self.rules):
                self._tamper("session_rules")
        elif t == "question.asked" and isinstance(p.get("id"), str) and self.client:   # §10.7: a card on the phone
            sid = p.get("sessionID")
            if p["id"] in self.questions:
                return
            if sid not in (self.sid, None) and sid not in self.children:
                self._bg(self._adopt(sid, lambda: self._bg(self._question(p["id"], p.get("questions"), sid))))
                return
            self._bg(self._question(p["id"], p.get("questions"), sid))
        elif t in ("question.replied", "question.rejected"):
            rid = p.get("requestID")
            f = self.questions.get(rid)
            if f and not f.done():
                f.set_result(True)
            if t == "question.replied":
                # P33-X05: the question endpoint takes the server password, which the Agent's own tool processes inherit.
                # An answer serve did not POST (or different from the one it POSTed, which the human signed) means
                # something else answered for the human: OpenCode is stopped at once, like a foreign permission reply.
                mine = self.q_sent.pop(rid, None)
                if mine is None or ("answers" in p and p.get("answers") != mine):
                    self._tamper("foreign_question_reply")
            else:
                self.q_sent.pop(rid, None)

    async def _session_info(self, sid: str) -> dict:
        st, s = await self.client.request("GET", f"/session/{sid}")
        return s if st == 200 and isinstance(s, dict) else {}

    async def _adopt(self, sid, then) -> None:
        """P426: a request from a session we have not seen created (the stream was down): ours if its parent is."""
        if not isinstance(sid, str) or not self.client:
            return
        with contextlib.suppress(OSError, HTTPError, ValueError, asyncio.TimeoutError):
            i = await self._session_info(sid)
            self._child_seen(sid, i.get("parentID"), i.get("agent"), i.get("title"), False)
        if sid in self.children:
            then()

    def _label(self, qs: list | None, sid) -> list | None:
        """P426: a sub-agent's question card names it (the first question's last line)."""
        from .opencode_subagents import origin
        o = origin(self.children.get(sid), getattr(self.host, "lang", "zh"))
        if o and qs and isinstance(qs[0], dict) and isinstance(qs[0].get("question"), str):
            qs = [{**qs[0], "question": qs[0]["question"] + "\n" + o}] + list(qs[1:])
        return qs

    async def _question(self, qid: str, qs, sid=None) -> None:
        """question.asked → one card; the answer = the picked labels per question (`reply`); cancel / timeout / anything the
        card cannot show → `reject` (the model is told nobody chose, and asks in text)."""
        from .approvals import norm_questions
        gone = asyncio.get_running_loop().create_future()
        self.questions[qid] = gone
        client = self.client
        body, path = {}, f"/question/{qid}/reject"
        try:
            raw = [{"question": q.get("question"), "header": q.get("header") or "", "multiSelect": bool(q.get("multiple")),
                    "options": q.get("options")} for q in qs] if isinstance(qs, list) else None
            card = norm_questions(self._label(raw, sid)) if raw and not self.research else None
            with self._src_ctx(sid):
                if card is None:
                    from . import harness_dialog
                    if harness_dialog.owner(self):
                        harness_dialog.fallback(self, harness_dialog.display(qs))
                if card is not None and self._req_src(sid) is not None and self._refused():
                    card = None                         # S3: a group member's sub-agent asks the owner nothing
                if card is not None:
                    from .continuation import agent_question
                    outcome, picks = await agent_question(self, card, gone)
                    if outcome == "autonomous":
                        from .ask import note
                        instruction = "[Host policy; no owner answer] " + note("autonomous", getattr(self.host, "lang", "zh"))
                        body = {"answers": [[instruction] for _ in card]}
                        path = f"/question/{qid}/reply"
                    if outcome == "answer" and picks:
                        body = {"answers": [[p] if isinstance(p, str) else [q["o"][n - 1]["l"] for n in p] for q, p in zip(card, picks)]}
                        path = f"/question/{qid}/reply"
        except Exception:  # noqa: BLE001 — fail closed: rejected
            body, path = {}, f"/question/{qid}/reject"
        finally:
            self.questions.pop(qid, None)
        if gone.done() or not client or self.client is not client:
            return
        if path.endswith("/reply"):
            self.q_sent[qid] = body["answers"]          # before the POST: its question.replied must match exactly this
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            await client.request("POST", path, body)

    @staticmethod
    async def _quiet(coro) -> None:
        with contextlib.suppress(Exception):
            await coro

    def _turn_end(self) -> None:
        if self.turn_done and not self.turn_done.is_set():
            sessions = getattr(self, 'perm_sid', {})
            for rid, f in list(self.pending.items()):  # a parent turn does not settle its sub-agent's request
                if sessions.get(rid, self.sid) == self.sid and not f.done():
                    f.set_result(True)
            self.turn_done.set()

    def _tamper(self, why: str) -> None:
        p = self.proc
        self.host.st.log("agent_tamper", agent=self.kind, reason=why)
        self.host.agent_notice("有程序绕过手机操作了 OpenCode（直接批准请求、替你回答问题或改了会话规则）：为了安全，已停止 OpenCode。"
                               "下一条消息会重新启动它；如果不是你做的，检查这台Agent J 主机上 Agent 最近运行过的程序。")
        if p:
            self.quiet_exit = True
            self._bg(self._kill(p))

    # ------------------------------------------------ approvals
    def _on_perm(self, req: dict, *, original=None) -> None:
        self.touch()
        rid = req.get("id")
        if not isinstance(rid, str) or not rid.startswith("per") or rid in self.pending or rid in self.ours:
            return
        gone = asyncio.get_running_loop().create_future()
        self.pending[rid] = gone
        if isinstance(req.get("sessionID"), str):
            self.__dict__.setdefault("perm_sid", {})[rid] = req["sessionID"]
        self._bg(self._decide(rid, req, gone, original=original))

    def _use_part(self, part) -> None:
        """P204 (§29): a tool part of ours running → "tool"; finished / a text part → "gen"."""
        if not isinstance(part, dict) or part.get("sessionID") != self.sid:
            return
        if part.get("type") == "tool":
            st = part.get("state") if isinstance(part.get("state"), dict) else {}
            if st.get("status") in ("pending", "running"):
                self.use_phase("tool", part.get("tool") if isinstance(part.get("tool"), str) else "tool")
            elif st.get("status") in ("completed", "error"):
                self.use_phase("gen")
        elif part.get("type") == "text":
            self.use_phase("gen")

    def _use_msg(self, info) -> None:
        """P204 (§29): each assistant message of ours carries its own tokens and cost; the last value per id counts."""
        if not isinstance(info, dict) or info.get("sessionID") != self.sid or info.get("role") != "assistant" \
                or not isinstance(info.get("id"), str) or not isinstance(info.get("tokens"), dict):
            return
        from . import usage as use_mod
        model = info.get("modelID") if isinstance(info.get("modelID"), str) else self.cfg.get("model")
        self.use_put("msg:" + info["id"][:64], use_mod.tokens_opencode(info["tokens"]), info.get("cost"), model)

    def _tool_dir(self, part) -> None:
        if not isinstance(part, dict) or part.get("type") != "tool" or not isinstance(part.get("callID"), str):
            return
        st = part.get("state") if isinstance(part.get("state"), dict) else {}
        inp = st.get("input") if isinstance(st.get("input"), dict) else {}
        wd = inp.get("workdir")
        if isinstance(wd, str) and wd:
            dirs = self.__dict__.setdefault("tool_dirs", {})
            if len(dirs) >= 256:
                dirs.pop(next(iter(dirs)))
            dirs[part["callID"]] = wd if os.path.isabs(wd) else os.path.join(self.cfg.get("dir") or "/", wd)

    def _owner_shell_broker(self):
        host = getattr(self, "host", None)
        peers = getattr(host, "peers", None)
        if (peers is not None and getattr(host, "agent", None) is self
                and not self.cfg.get("_workflow_ceo") and not self.research):
            return peers.xfer.broker

    def _owner_shell_call(self, sid, message, call, inp, *, observe=False):
        """Canonical input from a local native shell event, bound to the current execution."""
        if (sid != self.sid or not all(isinstance(x, str) and 0 < len(x) <= 512 for x in (sid, message, call))
                or not isinstance(inp, dict) or not isinstance(inp.get("command"), str)):
            return None
        wd = inp.get("workdir")
        if wd is not None and not isinstance(wd, str):
            return None
        cwd = os.path.abspath(os.path.join(self.cfg["dir"], wd or ""))
        raw = {"command": inp["command"]}
        from .owner_broker import parse
        req = parse("Bash", raw, cwd)
        if not req or (req["t"] != "file_show" and not (self.v2 and req["t"] == "sx" and req["op"] == "ask")):
            return None
        if isinstance(inp.get("description"), str):
            raw["description"] = inp["description"]
        from .approval_jev import with_cwd
        policy = {**raw, "command": with_cwd(raw["command"], cwd, self.cfg["dir"])}
        encoded = json.dumps([sid, message, call], separators=(",", ":"))
        native, shell = (sid, message), (raw["command"], cwd)
        broker = self._owner_shell_broker()
        if observe:
            owner = self._sync_owner()
            send, turn = getattr(self, "cur_send", None), owner[-1]
            proc = owner[0]
            if (broker is None or send is None or turn is None or turn.is_set()
                    or proc is None or proc.returncode is not None):
                return None

            def live():
                return (self._sync_current(owner) and self.host.agent is self and self.cur_send is send
                        and proc.returncode is None)

            row = broker.register(encoded, "Bash", policy, cwd, raw=raw, native=native,
                                  prehook=True, native_shell=shell, native_live=live)
            if row is None:
                return None
            if req["t"] == "file_show":
                self._bg(broker.execute("Bash", policy, encoded))
        return encoded, policy, raw, native, shell

    def _owner_tool_part(self, part, state):
        broker = self._owner_shell_broker()
        if broker is None:
            return
        status = state.get("status")
        call = part.get("callID")
        if part.get("tool") == "bash" and self._own_protocol():
            start = (state.get("time") or {}).get("start")
            if isinstance(start, (int, float)) and start >= self.turn_t0:
                normalized = self._owner_shell_call(self.sid, part.get("messageID"), call, state.get("input"),
                                                    observe=status == "running")
                if normalized and status in ("completed", "error"):
                    cid, _, _, native, shell = normalized
                    exit_code = (state.get("metadata") or {}).get("exit")
                    broker.complete(cid, status == "completed" and type(exit_code) is int and exit_code == 0,
                                    state.get("output"), native=native, native_shell=shell)
        if status in ("completed", "error"):
            # v1 approval-only calls (including shared sessions and existing secret operations).
            broker.complete(call, status == "completed", state.get("output"))

    def _owner_permission_shell(self, req, sid):
        tool = req.get("tool")
        if (sid != self.sid or not self._own_protocol() or req.get("permission") != "bash"
                or not isinstance(tool, dict)):
            return None
        call, message = tool.get("callID"), tool.get("messageID")
        if not isinstance(call, str) or not isinstance(message, str):
            return None
        # v1 metadata records the literal command that the native permission request covers.
        md = req.get("metadata")
        if not isinstance(md, dict):
            return None
        wd = getattr(self, "tool_dirs", {}).get(call)
        return self._owner_shell_call(sid, message, call, {**md, "workdir": wd})

    async def _decide(self, rid: str, req: dict, gone: asyncio.Future, *, original=None) -> None:
        reply, msg = "reject", "已拒绝。"
        sessions = getattr(self, "perm_sid", {})
        sid = sessions.get(rid)
        client = self.client
        try:
            tool, inp = to_tool(req, self.root)
            secret_raw = dict(inp)
            call = (req.get("tool") or {}).get("callID") if isinstance(req.get("tool"), dict) else None
            wd = getattr(self, "tool_dirs", {}).get(call) if isinstance(call, str) else None
            if wd and tool == "Bash" and isinstance(inp.get("command"), str):
                from .approval_jev import with_cwd
                inp = {**inp, "command": with_cwd(inp["command"], wd, self.cfg.get("dir"))}
            name = harness_tool(tool)
            from .approval_jev import low_risk_pass
            from .opencode_subagents import origin
            o = origin(self.children.get(sid), getattr(self.host, "lang", "zh"))
            with self._src_ctx(sid):       # S3: a sub-agent / OpenCode's own wake turn is judged by its source
                broker = self.host.peers.xfer.broker if getattr(self.host, "peers", None) is not None and sid == self.sid and not self.cfg.get("_workflow_ceo") else None
                if broker:
                    native_shell = self._owner_permission_shell(req, sid)
                    if native_shell:
                        call, inp, secret_raw, native, shell = native_shell
                        if not self.v2:  # v2 must use the row pinned by the observed local shell event.
                            broker.register(call, name, inp, shell[1], raw=secret_raw, native=native, native_shell=shell)
                    elif not self.v2:
                        broker.register(call, name, inp, wd or self.cfg["dir"], raw=secret_raw)
                    else:
                        broker = None  # v2 resource summaries are insufficient native call evidence.
                ans = await broker.execute(name, inp, call, gone) if broker else None
                from . import harness_dialog
                guards = []
                additional_reads = []
                native = "once"
                if ans is None and harness_dialog.owner(self):
                    raw = original or req
                    target = {k: raw[k] for k in ('patterns', 'resources', 'always', 'save', 'metadata') if raw.get(k)}
                    native = await harness_dialog.choose(self, gone, raw.get('title') or raw.get('action') or raw.get('permission') or tool,
                        harness_dialog.display(target or inp), [(v, '', v) for v in ('once', 'always', 'reject')], guards=guards)
                    if native not in ('once', 'always'):
                        ans = {'behavior': 'deny'}
                    elif req.get('permission') == 'read':
                        # The native decision covers every resource. Each needs the normal Read checks.
                        paths = list(dict.fromkeys(os.path.join(self.root, f) for f in req.get('patterns') or []))
                        if not paths:
                            ans = {'behavior': 'deny'}
                        additional_reads = paths[1:]
                    elif req.get('permission') == 'edit':
                        # v1 represents an absolute metadata filepath as a root-relative pattern.
                        absolute = (req.get('metadata') or {}).get('filepath')
                        paths = {os.path.join(self.root, inp['file_path'])}
                        if isinstance(absolute, str):
                            paths.add(os.path.join(self.root, absolute))
                        for f in req.get('patterns') or []:
                            if self.v2 or absolute != '/' + f:
                                paths.add(os.path.join(self.root, f))
                        if len(paths) > 1:
                            operands = harness_dialog.patch_operands([dict(path=f, kind='update') for f in sorted(paths)])
                            if not operands:
                                ans = {'behavior': 'deny'}
                            else:
                                name, inp = 'apply_patch', operands
                ans = ans if ans is not None else ({"behavior": "allow"} if low_risk_pass(self.host, self.cfg, name, inp)
                       else await self.host.ask(name, inp, gone, _harness_permission=True, **({"origin": o} if o else {}),
                                         **({"background": "task"} if self.cfg.get("_workflow_ceo") else {})))
                for path in additional_reads:
                    if ans.get('behavior') != 'allow' or not all(check() for check in guards):
                        break
                    ans = await self.host.ask(name, {'file_path': path}, gone, _harness_permission=True,
                                              **({'origin': o} if o else {}))
                if not all(check() for check in guards):
                    ans = {'behavior': 'deny'}
            if ans.get("behavior") == "allow":
                reply = native
            else:
                msg = ans.get("message") if isinstance(ans.get("message"), str) else msg
        except Exception:  # noqa: BLE001 — fail closed: an adapter bug is a reject, never an allow
            reply = "reject"
        finally:
            self.pending.pop(rid, None)
            sessions.pop(rid, None)
        if gone.done() or not client or self.client is not client:
            return                                        # replied elsewhere (a reject of the same session) or gone
        self.ours.add(rid)
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            await self._reply_permission(rid, reply, msg, sid)

    async def _reply_permission(self, rid: str, reply: str, msg: str, sid=None) -> None:
        body = {"reply": reply} if reply in ("once", "always") else {"reply": "reject", "message": msg}
        await self.client.request("POST", f"/permission/{rid}/reply", body)

    # ------------------------------------------------ turns
    async def _session_ok(self) -> bool:
        """The conversation agent.json names is the one loaded (after /clear or 「撤销清空」 it is not)."""
        if not self._transport_ready():
            self._startup_failure("session", "native_not_ready")
            return False
        if self.sid is not None and (not self.persist or self.sid == self.host.st.agent_session(self.kind)):
            return True
        try:
            await self._attach()
            return True
        except (OSError, HTTPError, ValueError, KeyError, TypeError, AttributeError, asyncio.TimeoutError) as e:
            self._startup_failure("session", type(e).__name__)
            return False

    def owns_harness(self) -> bool:
        """Independent mode, or a shared session whose `opencode serve` Agent J started itself (shared.py owned_server)."""
        return getattr(self, "owned_server", self.cfg.get("session_mode") != "shared")

    async def _creds_check(self) -> None:
        await self._sub_recheck()
        p = self.proc
        if (p is None or getattr(p, "returncode", 0) is not None or not hasattr(p, "pid") or self.auth_fp is None
                or not self.owns_harness()):
            return
        if await asyncio.to_thread(auth_fingerprint) == self.auth_fp:
            return
        self.host.st.log("agent_restart", agent=self.kind, reason="credentials_changed")
        await self._kill(p)
        if self.proc is p:
            self.proc, self.client = None, None

    # ------------------------------------------------ P60: v1 or v2 — decided before any v1-only code runs
    def _own_protocol(self) -> bool:
        """This adapter (not a shared session's subclass, which attaches to the owner's own server: v1 only for now)."""
        return type(self) is OpenCodeAgent or self.v2

    def _switch(self, version) -> bool:
        """The class for the installed OpenCode (v2 = agent_opencode2: its own /api protocol). True when it changed."""
        from .harness import opencode_v2
        if opencode_v2(version) == self.v2:
            return False
        from .agent_opencode2 import OpenCodeV2Agent
        self.__class__ = OpenCodeV2Agent if opencode_v2(version) else OpenCodeAgent
        self.host.st.log("agent_protocol", agent=self.kind, version="v2" if self.v2 else "v1")
        return True

    async def _protocol(self) -> bool:
        """Ask `opencode --version` once per executable (path + mtime: an upgrade in place is seen) and switch the class."""
        if 'opencode_binary' in getattr(self,'cfg',{}):
            # The running adapter and restart use only the previously tested image.
            pin = self.cfg['opencode_binary']
            from .opencode_binary import valid
            return self._switch(pin['version']) if self._own_protocol() and valid(pin) else False
        exe = _bin("AGENTJ_OPENCODE_BIN", "opencode")
        if not exe or not self._own_protocol():
            return False
        try:
            st = os.stat(exe)
            key = (os.path.realpath(exe), st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        except OSError:
            return False
        if getattr(self, "_proto_key", None) == key:
            return False
        from .harness import selected_version
        version = await asyncio.to_thread(selected_version, 'opencode', exe)
        if not version:
            return False  # A failed version probe must not select v1 or end a healthy process.
        self._proto_key = key
        self._installed_version = version
        proc = getattr(self, "proc", None)
        if proc is not None and version != getattr(self, "_running_version", version):
            # Called by the serial command/turn queue before sending the next prompt.
            await self._kill(proc)
            self.proc = self.client = None
            self.sid = None  # The durable session id stays intact; _prepare resumes it.
            self._upgrade_notice = version
            self._switch(version)
            return True
        return self._switch(version)

    async def reload_identity(self) -> None:
        if not self.v2 and self.persist and self._own_protocol() and self.proc is not None:
            await self._kill(self.proc)
            self.proc = self.client = None
            self.sid = None

    async def command(self, name: str, arg: str) -> Result:
        from .command_queries import readonly
        # A live read-only query uses the running protocol; probing an upgraded binary
        # here could terminate the process that still owns the current turn.
        if not (self.proc is not None and readonly(name, arg)):
            await self._protocol()
        return await super().command(name, arg)

    async def turn(self, text: str) -> None:
        self._note_turn()
        if await self._protocol():
            return await self.turn(text)          # now the other class's turn
        await self._creds_check()
        for attempt in range(2):
            if not await self._ensure_started():
                return
            if self.v2:                           # switched while starting (upgraded in place)
                return await self.turn(text)
            if not await self._session_ok():
                return
            await self._free_before_prompt()
            self.turn_done, self.turn_proc = asyncio.Event(), self.proc
            self.turn_t0 = time.time() * 1000
            self.turn_progress = time.monotonic()
            self.provider_fail_noted = self.restart_after_turn = False
            self.retry_noted = self.saw_busy = False
            from . import main_identity
            body = turn_body(text, self.cfg, True) if self.persist and not self.cfg.get("_workflow_ceo") else \
                {"parts": [{"type": "text", "text": text}]}
            m = split_model(self.cfg.get("model"))
            if m:
                body["model"] = m
            box = {}
            client, sid = self.client, self.sid
            from .native_commands import opencode_request
            try:
                if self.persist and not self.cfg.get("_workflow_ceo") and (parsed := slash.parse(text)) and parsed[0] in ("init", "review"):
                    from .native_commands import NATIVE_AGENT
                    native = (f"/session/{sid}/command", {"command": parsed[0], "arguments": parsed[1], "agent": NATIVE_AGENT})
                    if self.cfg.get("model"):
                        native[1]["model"] = self.cfg["model"]
                else:
                    native = opencode_request(text, sid, self.cfg.get("model"), False)
            except ValueError as e:
                self.fail_notice(str(e))
                return
            path, request_body = native or (f"/session/{sid}/prompt_async", body)

            async def post():
                box["st"], _ = await client.request("POST", path, request_body, **({"timeout": 600} if native else {}))
                if box["st"] in (200, 204):             # §10.2: prompt_async accepted = delivered
                    return True
                # HTTP 500 does NOT prove non-delivery: native execution could have started before the error.
                return False if isinstance(box["st"], int) and 400 <= box["st"] < 500 else UNCERTAIN
            try:
                if native:
                    from .native_commands import request_v1
                    st, _ = await request_v1(self, client, path, request_body)
                else:
                    await self.deliver(post)
                    st = box["st"]
            except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
                if self.proc:
                    await self._kill(self.proc)
                self._delivery_uncertain()
                return  # the native request may already have executed; never replay it
            if st == 500:
                # Neither a missing busy event nor repeated HTTP 500 proves non-execution.
                # Leave the send uncertain; no new session or automatic resend, even on an owned server.
                if hasattr(self.host, '_fallback_used'):
                    self.host._fallback_used = True  # do not append a second diagnostic fallback to this same failure
                self.host.st.log("agent_delivery_uncertain", agent=self.kind, phase="prompt", code="http_500")
                self.fail_notice("OpenCode 返回了错误，暂时无法确认是否已处理这条消息。不会自动重发；请先查看回复，再在手机切换模型。" if
                                 self.cfg.get('language', 'en').startswith('zh') else
                                 "OpenCode reported an error. We cannot confirm whether it processed this message, so it will not be resent. Check for a reply, then switch models on your phone if needed.")
                self._offer_models()
                return
            if st == 404 and not attempt and not native and self.owns_harness():
                # A missing conversation: one bounded retry with a fresh session.
                if self.persist:
                    self.host.st.set_agent_session(self.kind, None)
                await self._kill(self.proc)
                continue
            if st not in (200, 204):
                self.fail_notice("OpenCode 暂时没能处理这条消息。请在手机切换模型后再试。" if
                                 self.cfg.get('language', 'en').startswith('zh') else
                                 "OpenCode could not handle this message. Switch models on your phone and try again.")
                self._offer_models()
                return
            if self.persist and not self.cfg.get("_workflow_ceo") and not native:
                main_identity.audit(self.cfg, self.kind, self.host.st, self.sid)
            await self._wait_turn()
            if not self.provider_fail_noted:
                self.last_provider_fail = None            # P59: a clean turn clears doctor's "last turn failed"
            if self.restart_after_turn and self.proc:     # P60: a key / provider failure — the next message gets a fresh serve
                self.restart_after_turn = False
                self.host.st.log("agent_restart", agent=self.kind, reason="provider_failure")
                await self._kill(self.proc)
                self.proc = self.client = None
                return
            with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
                await self._catch_up()                    # a text part whose end event never came
            if self.persist and self.collect is None:
                context_task = self.refresh_usage()
                if self.cfg.get('session_mode') != 'shared':
                    await context_task  # compactprep reads this meter before decorating the next turn
            return

    async def context_meter(self, include_quota: bool = True) -> None:
        """Measured tokens with native/config limits or checked provider/model policy."""
        selected = self.cur_model()
        info = await self._last_assistant()
        used = self._ctx(info)
        m = self._model_of(info)
        from .provider_runtime import configured, probe
        from .model_limits import opencode_context_limit, positive
        local = configured()
        config_provider = local.get(m["providerID"], {}) if m else {}
        models = config_provider.get('models')
        config_model = models.get(m['modelID'], {}) if m and isinstance(models, dict) else {}
        limits = config_model.get('limit') if isinstance(config_model, dict) else None
        explicit = positive(limits.get('context')) if isinstance(limits, dict) else None
        prov = {}
        if explicit is None:
            try:
                prov = await asyncio.wait_for(self._providers(), 4)
            except (OSError, HTTPError, ValueError, AttributeError, asyncio.TimeoutError):
                pass  # Metadata failure must not discard measured tokens or the fallback.
        native = next((p for p in prov.get("providers") or [] if isinstance(p, dict) and m and p.get("id") == m["providerID"]), {})
        limit = opencode_context_limit(m["providerID"], m["modelID"], local.get(m["providerID"]), native) if m else opencode_context_limit(None, None)
        if not getattr(self, "_native_models_cache", []):
            self._set_models(prov)
        mid = f"{m['providerID']}/{m['modelID']}" if m else selected
        upd = {"model": mid, "model_name": self.model_name(mid), "ctx": None}
        if type(used) is int and used >= 0:
            upd["ctx"] = {"used": used, "max": limit}
        if mid and include_quota:
            upd['quota_windows'] = await asyncio.to_thread(probe, mid.split('/', 1)[0])
        if self.cur_model() == selected:
            self.meter(**upd)

    def refresh_usage(self) -> asyncio.Task:
        """Independent, bounded context and subscription probes after a completed turn."""
        selected = self.cur_model()
        async def context():
            try:
                await asyncio.wait_for(self.context_meter(include_quota=False), 8)
            except (OSError, HTTPError, ValueError, AttributeError, asyncio.TimeoutError) as e:
                self.host.st.log('agent_meter_fail', agent=self.kind, reason=type(e).__name__)
        async def quota():
            from .provider_runtime import probe
            try:
                mid = selected or await self.quota_model()
                if not mid or '/' not in mid:
                    return
                windows = await asyncio.wait_for(asyncio.to_thread(probe, mid.split('/', 1)[0]), 10)
            except (OSError, ValueError, asyncio.TimeoutError):
                windows = []
            if self.cur_model() == selected:
                self.meter(quota_windows=windows)
        context_task = self._bg(context())
        self._bg(quota())
        return context_task

    def _set_models(self, prov: dict) -> None:
        from .provider_runtime import configured
        out, seen = [], set()
        self._hidden_models = set()
        self._disabled_models = set()
        local = [{"id": pid, **p} for pid, p in configured().items() if isinstance(p, dict)]
        providers = local + (prov.get("providers") or [])
        for p in providers:
            if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not isinstance(p.get("models"), dict):
                continue
            for mid, mm in dict.items(p["models"]):
                full = f"{p['id']}/{mid}"
                if isinstance(mm, dict):
                    if mm.get("hidden"):
                        self._hidden_models.add(full)
                    if mm.get("disabled"):
                        self._disabled_models.add(full)
        for p in providers:
            if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not isinstance(p.get("models"), dict):
                continue
            for mid, mm in p["models"].items():
                full = f"{p['id']}/{mid}"
                if full in self._hidden_models:
                    continue
                if isinstance(mid, str) and slash.MODEL_RE.match(full):
                    name = mm.get("name") if isinstance(mm, dict) and isinstance(mm.get("name"), str) else mid
                    if full in seen:
                        continue
                    seen.add(full)
                    if len(out) < 40:
                        out.append({"id": clean_line(full, 100), "name": clean_line(name, 60), "efforts": None,
                                    **({"disabled": True} if full in self._disabled_models else {})})
                    if len(out) >= 40:
                        break
            if len(out) >= 40:
                break
        conn = prov.get("connected")
        anonymous = prov.get("anonymous_models") or []
        if isinstance(conn, list):
            self.usable_models = [{"id": clean_line(f"{p['id']}/{mid}", 100), "name": clean_line(
                mm.get("name") if isinstance(mm, dict) and isinstance(mm.get("name"), str) else mid, 60),
                "desc": clean_line(p.get("name") or "", 60)}
                for p in prov.get("providers") or [] if isinstance(p, dict) and isinstance(p.get("id"), str)
                and isinstance(p.get("models"), dict) for mid, mm in p["models"].items()
                if p.get("id") in conn or f"{p['id']}/{mid}" in anonymous
                if isinstance(mid, str) and slash.MODEL_RE.match(f"{p['id']}/{mid}")
                if f"{p['id']}/{mid}" not in self._hidden_models | self._disabled_models][:40]
        if out:
            self.models_cache = out[:40]
            fn = getattr(self.host, "models_changed", None)
            if fn:
                fn()

    async def refresh_busy(self):
        """Poll child session state, not the long-lived server PID; unavailable state expires by activity TTL."""
        b = getattr(self.host, "busy", None)
        if b is None:
            return
        scope, client, proc = self.busy_scope(), self.client, self.proc
        rows = [(k, v) for k, v in list(b.mem.items()) if v.get("session") == scope and v.get("native_child")]
        states = None
        if client and rows:
            try:
                st, data = await client.request("GET", "/api/session/active" if self.v2 else "/session/status", timeout=2)
                if self.v2:
                    from .agent_opencode2 import _data
                    data = _data(data)
                if st == 200 and isinstance(data, dict):
                    states = data
            except (OSError, HTTPError, asyncio.TimeoutError):
                pass
        for key, value in rows:
            cid = value.get("native_id") or next((a.split(":s:", 1)[1] for a, target in b.alias.items() if target == key and a.startswith(scope+":s:")), None)
            status = "unknown"
            if cid and states is not None and not self.v2:
                state = states.get(cid, {"type":"idle"})
                kind = state.get("type") if isinstance(state, dict) else None
                status = "running" if kind in ("busy", "retry") else "done" if kind == "idle" else "unknown"
            elif cid and client and self.v2:
                state = states.get(cid) if states is not None else None
                if isinstance(state, dict) and state.get("type") in ("busy", "retry"):
                    if client is self.client and proc is self.proc and b.mem.get(key) is value:
                        b.native_status(key, "running")
                    continue
                from urllib.parse import quote
                try:
                    st, data = await client.request("GET", f"/api/session/{quote(cid, safe='')}", timeout=2)
                    from .agent_opencode2 import _data
                    data = _data(data)
                    clock = data.get("time") if st == 200 and isinstance(data, dict) else None
                    # A previous execution's idle marker cannot negate this execution's start.
                    # Preserve its observation without refreshing TTL; only the active API renews it.
                    if isinstance(clock, dict) and type(clock.get("idle")) in (int, float):
                        started = value.get("native_started_at", value["since"]) * 1000
                        status = "done" if clock["idle"] > started else None
                except (OSError, HTTPError, asyncio.TimeoutError):
                    pass
            if status is not None and client is self.client and proc is self.proc and b.mem.get(key) is value:
                b.native_status(key, status)

    async def refresh_models(self) -> None:
        self._set_models(await self._providers() if self.client else {})

    async def apply_model(self, model, effort, default: bool = False):
        """OpenCode: the model rides on every prompt_async ("provider/model"); no effort until a probe proves the field."""
        if model is not None and not split_model(model):
            return "unknown_model"
        if model is not None:
            from .provider_runtime import configured
            known = set(configured()) | set(getattr(self, 'config_providers', [])) | set(getattr(self, 'connected_at_start', None) or [])
            known |= {m['id'].split('/', 1)[0] for m in getattr(self, 'usable_models', []) if isinstance(m.get('id'), str) and '/' in m['id']}
            from .opencode_provider import validate_model, ProviderError
            try:
                validate_model(model, known)
            except ProviderError as error:
                return str(error)
        previous = self.cur_model()
        why = await super().apply_model(model, effort, default)
        if why is None and self.cur_model() != previous:
            self.meter(ctx=None, quota_windows=[])
        return why

    async def _wait_turn(self) -> None:
        """Until session.idle; every WATCH s also ask OpenCode itself, so a lost idle event cannot hang the queue."""
        quiet_since = None
        while not self.turn_done.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.turn_done.wait(), WATCH)
            if not self.pending and not self.questions and time.monotonic() - self.turn_progress >= TURN_IDLE:
                self.fail_notice("OpenCode 长时间没有回复。这条消息不会自动重发；可在手机「模型和 API Key」检查或切换服务商后重试。" if self.cfg.get('language', 'en').startswith('zh') else "OpenCode has not responded for a long time. This message will not be resent automatically. Check or switch providers in Models & API keys on the phone, then retry.")
                await self.interrupt_request(self.proc)
                self._turn_end()
                return
            if self.pending or self.questions:
                self.turn_progress = time.monotonic()
            if self.turn_done.is_set() or not self.client or self.pending:
                quiet_since = None
                continue
            try:
                st, busy = await self.client.request("GET", "/session/status")
            except (OSError, HTTPError, asyncio.TimeoutError):
                continue
            s = busy.get(self.sid) if st == 200 and isinstance(busy, dict) else {"type": "?"}
            if isinstance(s, dict) and s.get("type") in ("busy", "retry"):
                self.saw_busy, quiet_since = True, None
            elif quiet_since is None:
                quiet_since = time.monotonic()            # idle twice in a row (≥ one WATCH apart) = done
            elif time.monotonic() - quiet_since >= WATCH:
                self._turn_end()

    async def stop(self) -> None:
        await super().stop()
        p = self.proc
        if p:
            await self._kill(p)
        self.proc = None
        for t in list(self.tasks):
            t.cancel()
        await self._stop_control_paths()

    async def interrupt_request(self, p) -> None:
        """OpenCode's own `POST /session/{id}/abort` (ends the running prompt and its tool), then ≤ 2 s for the idle event;
        halt() ends the process tree right after (ADR-A72)."""
        td = self.turn_done
        if td is None or td.is_set() or not self.client or not self.sid:
            return
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            await self.client.request("POST", f"/session/{self.sid}/abort", None, timeout=3)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(td.wait(), 2)

    # ------------------------------------------------ a scheduled run (tasks.py): its own session
    async def run_once(self, prompt: str) -> tuple[str, int | str]:
        self.collect = []
        try:
            await self.turn(prompt)
            return "\n\n".join(self.collect), 0 if self.sid else "no_start"
        finally:
            if self.proc:
                await self._kill(self.proc)
            for t in list(self.tasks):
                t.cancel()
            await self._stop_control_paths()

    # ------------------------------------------------ slash commands (slash.py)
    async def quota_model(self) -> str | None:
        selected = self.cur_model()
        if selected:
            return selected
        m = self._model_of(await self._last_assistant())
        if m:
            self._quota_model = f"{m['providerID']}/{m['modelID']}"
        if getattr(self, "_quota_model", None):
            return self._quota_model
        try:
            status, cfg = await self.client.request("GET", "/config")
            mid = cfg.get("model") if status == 200 and isinstance(cfg, dict) else None
            return mid if split_model(mid) else None
        except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
            return None

    async def drop_conversation(self) -> None:
        self._quota_model = await self.quota_model()
        self.sid = None

    async def cmd_clear(self, arg: str) -> Result:
        res = await super().cmd_clear(arg)
        if res.undo:
            self.refresh_usage()
        return res

    async def _ready(self) -> bool:
        if not await self._ensure_started():
            return False
        ok = await self._session_ok()
        if ok:
            await self.refresh_models()
            self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))
        return ok

    async def _providers(self) -> dict:
        try:
            st, r = await self.client.request("GET", "/provider")
        except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
            return {}
        return {"providers": r.get("all", []), "default": r.get("default", {}),
                "connected": r.get("connected")} if st == 200 and isinstance(r, dict) else {}

    async def authentication(self) -> dict:
        prov = await self._providers()
        connected = prov.get('connected')
        selected = split_model(self.cfg.get('model'))
        pid = selected['providerID'] if selected else None
        known = isinstance(connected, list) and all(isinstance(x, str) for x in connected)
        anonymous = prov.get('anonymous_models') or []
        return {'known': known, 'selected_connected': ((pid in connected or self.cfg.get('model') in anonymous)
                                                      if pid and known else None),
                'connected_count': len(connected) if known else None,
                'restart_after_key_change': True, 'subagents': self.subagent_state(),
                **({'running_version': self._running_version} if getattr(self, 'proc', None) is not None
                   and isinstance(getattr(self, '_running_version', None), str) else {})}

    async def _last_assistant(self) -> dict:
        """info of the newest assistant message of this conversation (tokens, modelID, providerID), or {}."""
        if not self.sid:
            return {}  # /clear may schedule a meter refresh before a new conversation exists.
        try:
            st, msgs = await self.client.request("GET", f"/session/{self.sid}/message")
        except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
            return {}
        for m in reversed(msgs if st == 200 and isinstance(msgs, list) else []):
            info = m.get("info") if isinstance(m, dict) else None
            if isinstance(info, dict) and info.get("role") == "assistant":
                if info.get("summary") is True:
                    # fix/compact-queue-1129: the summary's tokens are the summarizer's input (the old context), not the
                    # new usage; keep the model, leave the usage unknown until the next reply.
                    return {k: v for k, v in info.items() if k != "tokens"}
                return info
        return {}

    @staticmethod
    def _ctx(info: dict):
        t = info.get("tokens") if isinstance(info.get("tokens"), dict) else {}
        if isinstance(t.get("total"), int):
            return t["total"]
        c = t.get("cache") if isinstance(t.get("cache"), dict) else {}
        parts = [t.get("input"), t.get("output"), t.get("reasoning"), c.get("read"), c.get("write")]
        return sum(x for x in parts if isinstance(x, int)) if any(isinstance(x, int) for x in parts) else None

    def _model_of(self, info: dict) -> dict | None:
        if self.cfg.get("session_mode") == "shared" and isinstance(info.get("providerID"), str) and isinstance(info.get("modelID"), str):
            return {"providerID": info["providerID"], "modelID": info["modelID"]}
        return split_model(self.cur_model()) or (  # native session first in shared mode; configured selection in independent mode
            {"providerID": info["providerID"], "modelID": info["modelID"]}
            if isinstance(info.get("providerID"), str) and isinstance(info.get("modelID"), str) else None)

    async def cmd_compact(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("还没有对话，不用压缩。", "info")
        if not await self._ready():
            return Result("OpenCode 没起来，没有压缩。", "error")
        info = await self._last_assistant()
        model = self._model_of(info)
        if model is None:
            prov = await self._providers()
            d = prov.get("default") if isinstance(prov.get("default"), dict) else {}
            if d:
                p0, m0 = next(iter(d.items()))
                model = {"providerID": p0, "modelID": m0}
        if model is None:
            return Result("没有压缩：不知道用哪个模型（先发一条消息，或用 /model 选一个）。", "error")
        before = self._ctx(info)
        self.quiet = True
        self.set_status("compacting")
        t0 = time.monotonic()
        try:
            st, _ = await self.client.request("POST", f"/session/{self.sid}/summarize", model, timeout=600)
            with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):   # the summary's text parts are not replies
                st2, msgs = await self.client.request("GET", f"/session/{self.sid}/message")
                for m in msgs if st2 == 200 and isinstance(msgs, list) else []:
                    for part in (m.get("parts") if isinstance(m, dict) else None) or []:
                        if isinstance(part, dict) and isinstance(part.get("id"), str):
                            self.emitted.add(part["id"])
        except (OSError, HTTPError, asyncio.TimeoutError) as e:
            return Result(f"没有压缩：{type(e).__name__}", "error")
        finally:
            await asyncio.sleep(0.2)
            self.quiet = False
            self.set_status("working")
        if st != 200:
            return Result(f"没有压缩（HTTP {st}）。", "error")
        after = self._ctx(await self._last_assistant())
        took = slash.secs((time.monotonic() - t0) * 1000)
        if isinstance(before, int) and isinstance(after, int):
            return Result(f"已压缩：{slash.tokens(before)} → {slash.tokens(after)} tokens{took}")
        return Result(f"已压缩{took}。" + ("新的上下文用量要等下一条回复后才能读到。" if after is None else ""))

    async def cmd_context(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("上下文：还没有对话。", "info")
        if not await self._ready():
            return Result("OpenCode 没起来：" + slash.NONE, "error")
        info = await self._last_assistant()
        used = self._ctx(info)
        m = self._model_of(info)
        limit = None
        if m:
            for p in (await self._providers()).get("providers") or []:
                if isinstance(p, dict) and p.get("id") == m["providerID"]:
                    mm = (p.get("models") or {}).get(m["modelID"]) if isinstance(p.get("models"), dict) else None
                    lim = mm.get("limit") if isinstance(mm, dict) else None
                    limit = lim.get("context") if isinstance(lim, dict) else None
        if used is None:
            return Result("上下文：" + slash.NONE + "（这段对话还没有回复）", "info")
        return Result(f"上下文 {slash.tokens(used)} / {slash.tokens(limit)}{slash.pct(used, limit)}"
                      + (f" · 模型 {m['providerID']}/{m['modelID']}" if m else ""))

    async def cmd_cost(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("本会话花费：$0（还没有对话）", "info")
        if not await self._ready():
            return Result("OpenCode 没起来：" + slash.NONE, "error")
        try:
            st, s = await self.client.request("GET", f"/session/{self.sid}")
        except (OSError, HTTPError, asyncio.TimeoutError):
            st, s = 0, None
        if st != 200 or not isinstance(s, dict):
            return Result("本会话花费：" + slash.NONE, "error")
        t = s.get("tokens") if isinstance(s.get("tokens"), dict) else {}
        c = t.get("cache") if isinstance(t.get("cache"), dict) else {}
        return Result(f"本会话花费（OpenCode 报告）：{slash.money(s.get('cost'))}\ntoken：输入 {slash.tokens(t.get('input'))}"
                      f"（缓存读 {slash.tokens(c.get('read'))}）· 输出 {slash.tokens(t.get('output'))}"
                      f"（含推理 {slash.tokens(t.get('reasoning'))}）" + await self._children_line(s.get("cost")))

    async def _children(self) -> list:
        """P426: this conversation's sub-agent sessions with their cost / tokens (v1: summed from their messages)."""
        st, kids = await self.client.request("GET", f"/session/{self.sid}/children")
        out = []
        for k in kids[:50] if st == 200 and isinstance(kids, list) else []:
            if not isinstance(k, dict) or not isinstance(k.get("id"), str):
                continue
            st, msgs = await self.client.request("GET", f"/session/{k['id']}/message")
            u = {"cost": 0.0, "tokens": {"input": 0, "output": 0}}
            for m in msgs if st == 200 and isinstance(msgs, list) else []:
                i = m.get("info") if isinstance(m, dict) else None
                if isinstance(i, dict) and i.get("role") == "assistant":
                    u["cost"] += i["cost"] if type(i.get("cost")) in (int, float) else 0
                    for f in ("input", "output"):
                        x = (i.get("tokens") or {}).get(f) if isinstance(i.get("tokens"), dict) else None
                        u["tokens"][f] += x if type(x) is int else 0
            out.append(u)
        return out

    async def _children_line(self, main_cost) -> str:
        """P426: sub-agents' usage counted into the conversation's (/cost)."""
        try:
            kids = await self._children()
        except (OSError, HTTPError, ValueError, AttributeError, asyncio.TimeoutError):
            return ""
        if not kids:
            return ""
        num = lambda v: v if type(v) in (int, float) and v >= 0 else 0  # noqa: E731
        cost = sum(num(k.get("cost")) for k in kids)
        tok = [sum(num((k.get("tokens") or {}).get(f)) for k in kids if isinstance(k.get("tokens"), dict)) for f in ("input", "output")]
        total = f"\n合计（含子 Agent）：{slash.money(cost + main_cost)}" if type(main_cost) in (int, float) else ""
        return (f"\n子 Agent（{len(kids)} 个）：{slash.money(cost)} · token：输入 {slash.tokens(tok[0])} · 输出 {slash.tokens(tok[1])}"
                + total)

    async def cmd_usage(self, arg: str) -> Result:
        return Result("套餐用量：" + slash.NONE + "（OpenCode 不报告额度：在你注册的模型服务商那边看）", "info")

    async def cmd_status(self, arg: str) -> Result:
        from .opencode_subagents import state_text
        ver = ""
        if await self._ensure_started():
            with contextlib.suppress(OSError, HTTPError, AttributeError, asyncio.TimeoutError):
                st, h = await self.client.request("GET", "/global/health")
                if st == 200 and isinstance(h, dict) and isinstance(h.get("version"), str):
                    ver = clean_line(h["version"], 40)
        lines = [f"Agent：OpenCode {ver}".rstrip(), f"对话：{self.host.st.agent_session(self.kind) or '（新对话）'}",
                 f"模型：{self.cfg.get('model') or '默认'}", f"目录：{self.cfg['dir']}",
                 "审批：除只读工具外都问手机（Agent J 的会话规则）；危险清单生效",
                 state_text(self.subagent_state()),
                 "隔离（fence）：" + ("开" if self.cfg.get("fence", True) else "关（--unfenced）")]
        return Result("\n".join(lines))

    async def cmd_model(self, arg: str) -> Result:
        if not await self._ensure_started():
            return Result("OpenCode 没起来，没法换模型。", "error")
        prov = await self._providers()
        models = []
        for p in prov.get("providers") or []:
            if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not isinstance(p.get("models"), dict):
                continue
            for mid, mm in p["models"].items():
                if isinstance(mid, str):
                    name = mm.get("name") if isinstance(mm, dict) and isinstance(mm.get("name"), str) else mid
                    full = f"{p['id']}/{mid}"
                    warn = " · ⚠ " + _free_terms(full) if _free_terms(full) else ""
                    models.append({"id": clean_line(full, 100), "name": clean_line(name, 60),
                                   "desc": clean_line(p.get("name") or "", 60) + warn})
        cur = self.cfg.get("model") or ""
        if not arg:
            for m in models:
                m["cur"] = m["id"] == cur
            return Result(f"OpenCode · 当前模型：{cur or '默认'}。" + ("点一个切换（之后的对话都用它）：" if models else "OpenCode 没有给出可选列表。"),
                          models=models[:40])
        if not split_model(arg) or not slash.MODEL_RE.match(arg) or (models and arg not in {m["id"] for m in models}):
            return Result(f"没有这个模型：{clean_line(arg, 100)}（写成「服务商/模型」）", "error")
        from .provider_runtime import configured
        known = set(configured()) | set(getattr(self, 'config_providers', [])) | set(self.connected_at_start or [])
        known |= {p for p in prov.get('connected', []) if isinstance(p, str)}
        known |= {m.split('/', 1)[0] for m in prov.get('anonymous_models', []) if isinstance(m, str) and '/' in m}
        if split_model(arg)['providerID'] not in known:
            return Result('model_missing：服务商未配置，请在「模型和 API Key」选择已配置的服务商。', 'error', models=self._usable_models()[:40])
        self.host.set_model(arg)
        self.meter(model=arg, model_name=self.model_name(arg))
        from .opencode_free import privacy_note
        note = privacy_note(arg, "zh")
        return Result(humane.of(self, "model.switched_next", model=arg) + ("\n" + note if note else ""))
