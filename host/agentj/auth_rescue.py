"""Deterministic subscription-login rescue and renewal through official harness CLIs; no Agent-assisted login.
Only login failures offer rescue; balance/rate limits do not. Account web login needs a paired phone plus passkey;
primary API keys retain the ordinary Models & API Key store. Codes/tokens stay
out of logs, history, notices, relay plaintext and Agent context; PTY text is inspected only in memory. Authorization
links go only to paired phones. Native Kimi owns its login files; API keys retain the ordinary key card's save semantics.
Other account-renewal flows retain their verification/rollback rules. Owned harness restart and native-screen verification
precede the recovered claim. Never automate provider web pages.

Protocol/history detail: agentjarvis/ARCHITECTURE.md, P0261 source notes / auth_rescue.py.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import os
import re
import select
import secrets
import hashlib
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import fence

_LOGIN_START = contextvars.ContextVar('auth_rescue_login_start', default=None)
_RUN = contextvars.ContextVar('auth_rescue_run', default=None)       # the cancel event of the run this code belongs to


@dataclass
class _ClaudeScreen:
    flow: dict
    action: str
    wire_id: str = field(default_factory=lambda: secrets.token_hex(16))
    claim: object | None = None
    applied: bool = False
    verification: dict | None = None
    context: object | None = None


class _LoginStart:
    """One approved operation's spawn boundary, not a reusable settings grant."""
    def __init__(self, owner, context):
        self.owner, self.context, self.consumed = owner, context, False

    def check(self):
        c = self.context
        live = (c.current(self.owner.host) == c.binding and time.monotonic() < c.until
                if self.consumed else c.live(self.owner.host))
        if not live:
            raise RescueError('session_changed')

    def consume(self):
        self.check()
        if not self.consumed:
            self.context.discard()
            self.consumed = True


def _consume_login_start():
    scope = _LOGIN_START.get()
    if scope is not None:
        scope.consume()


ROUTES = {"claude": ("setup_token", "paste", "login", "mcp"), "codex": ("device",),
          "opencode": ("provider_key",), "kimi": ("device",)}
KINDS = tuple(ROUTES)
CARD_KINDS = ("claude", "opencode")
META = "auth-rescue.json"           # state dir, 0600: dates and outcomes only — never a code or token
TOKEN_DAYS = 365                     # `claude setup-token`: "long-lived (1-year) auth token" (2.1.296 banner, official docs)
WARN_DAYS = 7
MARKS = (7, 3, 1)
RENEW_ROUNDS = 3
FOREGROUND_TIMEOUT = 65.0             # whole foreground flight, including discovery
HEALTH_TIMEOUT = 60.0
MARKER_RETRY = 60                # s between attempts to write the subscription marker of a login that already succeeded
HEALTH_DELAY = float(os.environ.get("AGENTJ_TEST_AUTH_HEALTH_DELAY") or 600)   # s after serve start before the first one
ALERT_GAP = 600                      # one phone alert per harness per 10 minutes
CODE_WAIT = 600                      # the Claude flow keeps its PTY (and PKCE verifier) for 10 minutes
URL_WAIT = 45
SCREEN_SECS = 25.0
RESUME_SWITCH_S = 2 * 3600           # a switch that stopped at the sign-in is offered again this long
TOKEN_RE = re.compile(r"sk-ant-oat0[12]-[A-Za-z0-9_\-]{40,}")
STAGE_LIMIT = {"starting": URL_WAIT + 30, "verifying": 480}   # s a page may show one spinner before the flow ends as failed
BAD_LINK_WAIT = 5                    # a complete link we do not recognise: this long for a good one, then `bad_link`
CLAUDE_URL_RE = re.compile(r"https://(?:claude\.(?:com|ai)|console\.anthropic\.com|platform\.claude\.com)/(?:[\w.-]+/)*oauth/authorize\?\S+")
# Measured 2026-12-22 on 16 versions. ≤ 2.1.330: named parameters, 346–465 characters. ≥ 2.1.336: `?` + one opaque base64url
# value, 78 (setup-token) / 79 (auth login) characters in all, the same in the OSC-8 target at 80 and 1000 columns = a complete link.
CLAUDE_SHORT_RE = re.compile(r"[A-Za-z0-9_-]{43,128}")
CLAUDE_PARAMS = ("client_id", "response_type", "redirect_uri", "code_challenge", "state")
CODEX_URL_RE = re.compile(r"https://auth\.openai\.com/\S+")
CODEX_CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")
KIMI_URL_RE = re.compile(r"https://(?:[a-z0-9-]+\.)*kimi\.(?:com|ai)/\S+")
KIMI_CODE_RE = re.compile(r"enter code:\s*([A-Za-z0-9-]{4,16})")
ANSI_RE = re.compile(r"\x1b\[[0-9;?<>=]*[a-zA-Z~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>78]")
CLAUDE_STRIP = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_AGENT_SDK_SESSION_ID",
                "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_PID",
                "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_EFFORT", "CLAUDE_CODE_EXECPATH")
OUTRANK = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")   # official precedence: both win over CLAUDE_CODE_OAUTH_TOKEN
# 0312: remote OAuth MCP servers the hosted session's init lists as needs-auth. Only sources the owner configured himself
# (user / local scope) get the one-tap button; a repo's `.mcp.json` (project) gets words only. "mcp" is a notice-only route.
MCP_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
MCP_BUTTON = ("user", "local")
MCP_COOLDOWN = 1800
MCP_HOURLY = 10
MCP_USER_CWD = "/"
MCP_SERVER_RE = re.compile(r"https?://((?:[A-Za-z0-9-]+\.)*[A-Za-z0-9-]+)(:\d{1,5})?(?:[/?#][^\s\\]*)?")
OSC8_RE = re.compile(r"\x1b\]8;[^;\x07\x1b]*;(https://[^\x07\x1b]*)(?:\x07|\x1b\\)")
# a link in the text is whole only when, colours and link marks aside, a blank or a cursor move follows it
LINK_END_RE = re.compile(r"(?:\x1b\[[0-9;:]*m|\x1b\]8;[^\x07\x1b]*(?:\x07|\x1b\\))*(?:\s|\x1b\[[0-9;?]*[A-Za-ln-z])")
MCP_URL_RE = re.compile(r"https://[^\s\x00-\x1f\x7f]+(?=[\s\x00-\x1f\x7f])")      # complete: something follows it
MCP_REDIRECT_RE = re.compile(r"http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?/callback\?(?:\S*&)?code=\S+")


# ------------------------------------------------------------------ text helpers
def plain(text: str) -> str:
    """ANSI-free text (cursor-forward → space)."""
    text = re.sub(r"\x1b\[(\d*)C", lambda m: " " * min(int(m.group(1) or 1), 8), text)
    return ANSI_RE.sub("", text)


def squash(text: str) -> str:
    """Lowercase, no ANSI, no whitespace: Claude Code's TUI draws spaces as cursor moves, so needles are written without
    spaces ("doyoutrustthefilesinthisfolder")."""
    return re.sub(r"\s+", "", plain(text)).lower()


def scrub(text: str) -> str:
    """Remove anything token-shaped before a line may be shown (a blocker's last line)."""
    text = TOKEN_RE.sub("sk-ant-…", text)
    return re.sub(r"[A-Za-z0-9_\-]{32,}", "…", text)


# ------------------------------------------------------------------ classification
_BALANCE = ("api_credit_low", "creditbalanceistoolow", "insufficient_quota", "insufficientquota", "insufficientbalance", "outofcredits",
            "credits_depleted", "quotaexceeded", "paymentrequired", "checkyourplanandbilling", "balanceistoolow",
            "余额不足", "额度用完", "充值")
_RATE = ("ratelimit", "rate_limit", "toomanyrequests", "usagelimit", "usage_limit", "limitreached", "限流",
         "weeklylimit", "5-hourlimit")
_LOGIN = ("notloggedin", "pleaserun/login", "loginexpired", "authenticationrequired", "oauthtokenhasexpired",
          "tokenhasexpired", "tokenexpired", "invalidapikey", "invalidbearertoken", "authentication_error",
          "unauthorized", "unauthorised", "refreshtoken", "signinagain", "loginagain", "pleaselogin", "loggedout",
          "revoked", "登录已失效", "还没登录", "没有claude登录", "未登录",
          "hasdisabledclaudesubscriptionaccess")   # 0269 #462: the account's org turned subscriptions off → sign in with another


USAGE_LIMIT_RE = re.compile(r"(?:weekly|monthly|daily|usage)[ _-]+(?:usage[ _-]+)?limit", re.I)
_QUOTA_USED = ("quota", "额度", "用量上限", "billingcycle", "hityourlimit", "limitreached", "limitwillreset")


def quota_used(text) -> bool:
    """A used-up plan window / quota / balance (Kimi's monthly limit, Claude's 5-hour / weekly limit, Codex's usage limit,
    insufficient_quota, a no-credit 402) — not a login, not a momentary 429."""
    if not isinstance(text, str) or not text:
        return False
    s = squash(text)
    return bool(USAGE_LIMIT_RE.search(text) or any(w in s for w in _QUOTA_USED + _BALANCE) or re.search(r"\b402\b", text)
                or re.search(r"\b403\b.*\blimit\b", text, re.I | re.S))


def classify(kind: str, text) -> str | None:
    """→ "balance" | "rate_limit" | "login" | None. Balance and rate limits are checked FIRST: a 429 / no-credit reply also
    says "please upgrade" or mentions the account, and must never start a re-login (it would not help and would cost the
    owner a sign-in)."""
    if not isinstance(text, str) or not text:
        return None
    s = squash(text)
    if any(w in s for w in _BALANCE) or re.search(r"\b402\b", text):
        return "balance"
    if any(w in s for w in _RATE) or re.search(r"\b429\b", text):
        return "rate_limit"
    if quota_used(text):
        return "balance"
    from .claude_account_resume import refused
    if kind == "claude" and refused(text):
        return None
    if any(w in s for w in _LOGIN) or re.search(r"\b401\b", text):
        return "login"
    return None


DOWN, ENTER, ESC = "\x1b[B", "\r", "\x1b"
BLOCKERS = (
    # harness, id, needles (any, squashed), action, keys, zh, en
    ("claude", "trust", ("doyoutrustthefilesinthisfolder", "isthisaprojectyoucreatedoroneyoutrust", "yes,itrustthisfolder",
                         "quicksafetycheck"), "auto", DOWN + ENTER,
     "信任此文件夹（Trust this folder）", "Trust this folder"),
    ("claude", "theme", ("choosethetextstyle", "let'sgetstarted"), "auto", ENTER,
     "首次引导：选择主题", "first run: choose a theme"),
    ("claude", "login_success", ("loginsuccessful",), "auto", ENTER,
     "登录成功，按回车继续", "Login successful, press Enter"),
    ("claude", "security_notes", ("securitynotes",), "auto", ENTER,
     "首次引导：安全须知", "first run: security notes"),
    ("claude", "terminal_setup", ("useclaudecode'sterminalsetup", "recommendedsettingsforthisterminal"), "auto", ESC,
     "首次引导：终端设置（跳过）", "first run: terminal setup (skipped)"),
    ("claude", "login_method", ("selectloginmethod", "claudeaccountwithsubscription", "anthropicconsoleaccount"), "fail", "",
     "停在「选择登录方式」：新的登录没有生效", "stopped at 'Select login method': the new login is not in effect"),
    ("claude", "login_expired", ("loginexpired", "pleaserun/login", "oauthtokenhasexpired", "invalidapikey·"), "fail", "",
     "仍提示登录过期（Please run /login）", "still says the login expired (Please run /login)"),
    ("claude", "api_key", ("detectedacustomapikey", "doyouwanttousethisapikey"), "confirm", DOWN + ENTER,
     "检测到自定义 API key（代按：不用它，改用订阅）", "custom API key found (press: do not use it, use the subscription)"),
    ("claude", "bypass", ("bypasspermissionsmode", "yes,iaccept"), "confirm", DOWN + ENTER,
     "危险模式确认（Bypass Permissions，主人自己开的）", "Bypass Permissions confirmation (the owner's own setting)"),
    ("claude", "mcp", ("newmcpserverfoundin", "mcpserversfoundin.mcp.json", "usethisandallfuturemcpservers"), "confirm", ESC,
     "Claude 启动时问要不要启用项目里的 MCP 服务器，我会替你选「这次不启用」。", "I’ll pick “Not this time” for this project’s MCP servers."),
    ("claude", "settings_error", ("settingserror", "invalidsettings"), "confirm", ENTER,
     "设置文件有错误（代按：忽略继续）", "settings file error (press: continue without it)"),
    ("claude", "update", ("updateavailable", "auto-updatefailed", "autoupdatefailed"), "info", "",
     "有新版本提示（不阻塞）", "update notice (does not block)"),
    ("claude", "expiring", ("yourloginexpiresin",), "info", "",
     "登录即将到期提示（不阻塞）", "login expiring notice (does not block)"),
    ("codex", "hooks_review", ("hooksneedreview", "hooksareneworchanged", "hookisneworchanged"), "auto", ESC,
     "Codex 提示有 hook 需要审核（代按：跳过，这些 hook 不信任、不运行）", "hooks need review (pressed: skip; not trusted, not run)"),
    ("codex", "trust", ("doyoutrustthecontentsofthisdirectory", "allowcodextoworkinthisfolder",
                        "doyoutrustthisdirectory", "codexcanread,edit,andrunfileshere"), "auto", ENTER,
     "信任此目录（Codex）", "trust this directory (Codex)"),
    ("codex", "exec_trust", ("notinsideatrusteddirectory",), "fail", "",
     "不在受信任目录（已预写 trust_level，仍被拒）", "not inside a trusted directory (trust_level written, still refused)"),
    ("codex", "update", ("updatenow", "skipuntilnextversion"), "auto", ESC,
     "更新提示（跳过）", "update prompt (skipped)"),
    ("codex", "login", ("signinwithchatgpt", "providemyownapikey", "signinwithdevicecode"), "fail", "",
     "停在 Codex 登录界面：新的登录没有生效", "stopped at Codex sign-in: the new login is not in effect"),
    ("codex", "approval", ("chooseapermissionmode", "allowcodextoworkwithoutaskingforapproval"), "confirm", ENTER,
     "审批/沙箱模式确认（代按：默认选项）", "approval / sandbox mode prompt (press: the default)"),
    ("opencode", "login", ("opencodeauthlogin", "noproviders"), "fail", "",
     "OpenCode 没有可用的服务商登录", "OpenCode has no provider login"),
)
HEADLESS = ("<headless reply>",)    # #458: no screen to read; ready = health_check's real headless reply (both generations)
READY = {"claude": ("shift+tabtocycle", "forshortcuts", "❯try\""), "codex": ("askcodextodoanything", "forshortcuts"),
         "opencode": HEADLESS}


def scan(kind: str, text: str) -> list[dict]:
    """Every catalogued screen `text` shows for `kind`, in catalogue order."""
    s = squash(text)
    out = []
    for h, bid, needles, action, keys, zh, en in BLOCKERS:
        if h == kind and any(n in s for n in needles):
            out.append({"id": bid, "action": action, "keys": keys, "zh": zh, "en": en})
    return out


def confirm_keys(kind: str, bid: str) -> str | None:
    for h, b, _n, action, keys, _z, _e in BLOCKERS:
        if h == kind and b == bid and action == "confirm":
            return keys
    return None


# ------------------------------------------------------------------ binaries / env
def binary(kind: str) -> str | None:
    from .binaries import resolve
    try:
        return resolve(kind)["path"]
    except Exception:  # noqa: BLE001
        return None


def service_env_path() -> str | None:
    try:
        from . import service
        return service.env_file(service.name())
    except Exception:  # noqa: BLE001
        return None


def external_auth_sources():
    """Values stay in memory. A file and the live user manager can each override a subscription."""
    keys = (*OUTRANK, "CLAUDE_CODE_OAUTH_TOKEN")
    files = {}
    from . import keys_found
    # Reuse the existing no-follow/owner/size-checked source reader; no new credential parser or storage.
    try:
        folder = Path(keys_found.envd_dir())
        fd = keys_found.open_dir(str(folder))
        try:
            names = sorted(n for n in os.listdir(fd) if n.endswith(".conf") and not n.startswith("."))[:64]
        finally:
            os.close(fd)
        for n in names:
            try:
                values = keys_found.parse(keys_found.read_file(str(folder / n)))
                files.update({k: values[k] for k in keys if k in values})
            except (keys_found.Unsafe, OSError):
                pass
    except (keys_found.Unsafe, OSError):
        pass
    manager = keys_found.manager_env()
    return {"environment.d": files, "systemd": {k: manager[k] for k in keys if k in manager}}


def effective_auth_env(process: bool = True, service: bool = True) -> dict:
    """Read exact Claude auth names in precedence order. Values stay in memory."""
    from .service import private_env
    keys = (*OUTRANK, "CLAUDE_CODE_OAUTH_TOKEN")
    result = {k: os.environ[k] for k in keys if k in os.environ} if process else {}
    for values in external_auth_sources().values():
        result.update(values)
    path = service_env_path() if service else None
    if path:
        result.update(private_env(path, keys, "bad_claude_env"))
    return result


def harness_env(kind: str, extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not (kind == "claude" and k in CLAUDE_STRIP)}
    if kind == "claude":
        env.update(effective_auth_env())
    env["TERM"] = "xterm-256color"
    env.update(extra or {})
    return env


def conflicts(environ=None) -> list[str]:
    """Names (never values) of credentials that outrank CLAUDE_CODE_OAUTH_TOKEN for Claude Code."""
    e = effective_auth_env() if environ is None else environ
    names = [k for k in OUTRANK if e.get(k)]
    p = service_env_path()
    if p:
        try:
            from . import service
            names += [k for k in OUTRANK if k not in names and service.env_file_has(p, k)]
        except Exception:  # noqa: BLE001
            pass
    return names


# ------------------------------------------------------------------ PTY driver (blocking; runs in a worker thread)
def claude_url_ok(url) -> bool:
    """A whole official authorize link, in the old (named parameters) or the new (one opaque value) form; a cut one never."""
    from urllib.parse import parse_qs, urlsplit
    if not isinstance(url, str) or len(url) > 4096 or "#" in url or not CLAUDE_URL_RE.fullmatch(url):
        return False
    query = urlsplit(url).query
    if "=" not in query:
        return bool(CLAUDE_SHORT_RE.fullmatch(query))
    q = parse_qs(query)
    return all(len(q.get(k, ())) == 1 for k in CLAUDE_PARAMS) and len(q["code_challenge"][0]) == 43     # S256: always 43 (RFC 7636)


class _Link:
    """What Pty.wait_for returns for a link: group(0) = the link, "" = the CLI printed one, but not one we can hand over."""
    def __init__(self, url: str):
        self.url = url

    def group(self, _n=0):
        return self.url


class ClaudeLink:
    """Pty.wait_for pattern over the RAW output. An OSC-8 target is taken before the text (the text wraps at the screen's
    width, the target never does); text counts only once something follows it (a read may end inside a link) and when it is
    shorter than the screen is wide."""

    def __init__(self, cols: int = 1000):
        self.cols, self.bad = cols, None

    def search(self, raw: str):
        targets = [m.group(1) for m in OSC8_RE.finditer(raw) if CLAUDE_URL_RE.match(m.group(1))]
        text = [(m.group(0), m.end()) for m in MCP_URL_RE.finditer(raw) if CLAUDE_URL_RE.match(m.group(0))]
        for url in targets or [u for u, end in text if len(u) < self.cols and LINK_END_RE.match(raw, end)]:
            if claude_url_ok(url):
                return _Link(url)
        if targets or text:
            self.bad = self.bad or time.monotonic()
            if time.monotonic() - self.bad >= BAD_LINK_WAIT:
                return _Link("")
        return None


class Pty:
    """One child in a private PTY. Output is kept only in memory (bounded) for pattern scans."""

    def __init__(self, argv, cwd, env, cols=1000, rows=50, config=False):
        import pty, fcntl, termios, struct
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        try:
            self.proc = subprocess.Popen(fence.unfenced(argv, cwd, config=config), cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave,
                                         start_new_session=True, close_fds=True)
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        self.buf = ""
        self.mark = 0

    @property
    def pid(self):
        return self.proc.pid

    def pump(self, secs: float) -> bool:
        """Read for up to `secs`; False once the child closed the PTY."""
        end = time.monotonic() + secs
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return True
            try:
                r, _, _ = select.select([self.master], [], [], min(left, .2))
            except (OSError, ValueError):
                return False
            if r:
                try:
                    data = os.read(self.master, 65536)
                except OSError:
                    return False
                if not data:
                    return False
                self.buf = (self.buf + data.decode("utf-8", "replace"))[-200_000:]

    def wait_for(self, pattern: re.Pattern, secs: float, text_fn=plain):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            m = pattern.search(text_fn(self.buf))
            if m:
                return m
            if not self.pump(.3) and self.proc.poll() is not None:
                return pattern.search(text_fn(self.buf))
        return None

    def send(self, text: str) -> None:
        os.write(self.master, text.encode())

    def since_mark(self) -> str:
        return self.buf[self.mark:]

    def close(self) -> None:
        if self.proc.poll() is None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    self.proc.wait(timeout=3)
                    break
                except subprocess.TimeoutExpired:
                    continue
        try:
            os.close(self.master)
        except OSError:
            pass
        self.buf = ""


# ------------------------------------------------------------------ Claude: setup-token / auth login in a PTY
class ClaudeFlow:
    """route "setup_token" → `claude setup-token` (prints a 1-year token) · "login" → `claude auth login --claudeai`
    (writes ~/.claude/.credentials.json itself). Both print the official authorize URL and wait for the pasted code."""

    def __init__(self, route: str, cwd: str | None = None, ctx: dict | None = None):
        self.route = route
        self.ctx = ctx          # 0269-login: the main session's own HOME / CLAUDE_CONFIG_DIR (the login lands where it reads)
        self.cwd = cwd             # None: an own empty folder for this run. Never the temp folder itself: the fence hides it
        self.scratch: str | None = None                                 # and refuses to show it whole ("fence mount order")
        self.pty: Pty | None = None
        self.url: str | None = None
        self.started = time.time()

    def start(self) -> str:
        exe = binary("claude")
        if not exe:
            raise RescueError("no_binary")
        argv = [exe, "setup-token"] if self.route == "setup_token" else [exe, "auth", "login", "--claudeai"]
        env = harness_env("claude")
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", *OUTRANK):
            env.pop(k, None)          # the flow mints a new login; an old credential must not short-circuit it
        env["BROWSER"] = "true"       # no browser on a remote host: the URL is the only way, never open one here
        if self.ctx is not None:
            env.pop("CLAUDE_CONFIG_DIR", None)
            env.update({k: v for k, v in self.ctx.items() if k in ("HOME", "CLAUDE_CONFIG_DIR")})
        try:
            if self.cwd is None:
                from . import scratch
                self.cwd = self.scratch = scratch.make("agentj-login-")
            _consume_login_start()
            self.pty = Pty(argv, self.cwd, env)
            m = self.pty.wait_for(ClaudeLink(), URL_WAIT, text_fn=str)
            if not m or not m.group(0):
                raise RescueError("bad_link" if m else "no_url")
        except OSError as e:
            self.close()
            raise RescueError("start_failed") from e
        except BaseException:
            self.close()
            raise
        self.url = m.group(0)
        return self.url

    def submit(self, code: str) -> bytearray | None:
        """Paste the code. setup_token → the token (bytearray; caller wipes it) · login → None on success. Raises on failure."""
        if not self.pty or self.pty.proc.poll() is not None:
            raise RescueError("expired")
        code = code.strip()
        if not code or len(code) > 512 or any(ord(c) < 33 for c in code):
            raise RescueError("bad_code")
        self.pty.mark = len(self.pty.buf)
        self.pty.send(code)
        time.sleep(.3)
        self.pty.send(ENTER)
        end = time.monotonic() + 90
        while time.monotonic() < end:
            alive = self.pty.pump(.4)
            txt = plain(self.pty.since_mark())
            if self.route == "setup_token":
                m = TOKEN_RE.search(txt)
                if m:
                    tok = bytearray(m.group(0).encode())
                    self.pty.buf = ""          # the token leaves the buffer at once
                    return tok
            else:
                if "loginsuccessful" in squash(txt):
                    self.pty.send(ENTER)
                    self.pty.pump(1.0)
                    return None
            low = squash(txt)
            if any(w in low for w in ("invalidcode", "invalid_grant", "oautherror", "authorizationfailed", "error:")):
                raise RescueError("rejected")
            if not alive and self.pty.proc.poll() is not None:
                if self.route == "login" and self.pty.proc.returncode == 0:
                    return None
                raise RescueError("rejected")
        raise RescueError("timeout")

    def close(self):
        if self.pty:
            self.pty.close()
            self.pty = None
        if self.scratch:
            from . import scratch
            scratch.remove(self.scratch)
            self.cwd = self.scratch = None


# ------------------------------------------------------------------ 0312: remote MCP OAuth in the hosted session's context
def mcp_status(init) -> tuple[dict, set]:
    """The hosted session's init `mcp_servers` → ({name: source} needing auth, {connected names}); Agent J's own excluded."""
    need, ok = {}, set()
    rows = init.get("mcp_servers") if isinstance(init, dict) else None
    for s in rows[:256] if isinstance(rows, list) else ():
        n = s.get("name") if isinstance(s, dict) else None
        if not isinstance(n, str) or n == "agentj" or not MCP_NAME_RE.fullmatch(n):
            continue
        if s.get("status") == "needs-auth":
            need[n] = s["source"][:16] if isinstance(s.get("source"), str) else ""
        elif s.get("status") == "connected":
            ok.add(n)
    return need, ok


def mcp_url_ok(url) -> str | None:
    """An authorization link we may hand to the phone: https, a host, no userinfo, ≤ 4096, no whitespace / control chars."""
    if not isinstance(url, str) or len(url) > 4096 or "#" in url or any(ord(c) <= 32 or 127 <= ord(c) <= 159 for c in url):
        return None
    from urllib.parse import urlsplit
    try:
        u = urlsplit(url)
        return url if u.scheme == "https" and u.hostname and "@" not in u.netloc else None
    except ValueError:
        return None


def mcp_url(raw: str) -> str | None:
    """The first https URL the CLI printed: its OSC-8 link target, else a complete URL in the ESC/BEL-free text."""
    m = OSC8_RE.search(raw) or MCP_URL_RE.search(plain(raw))
    return m.group(m.lastindex or 0) if m else None


def _mcp_env(ctx: dict | None) -> dict:
    env = harness_env("claude")
    for k in ("CLAUDE_CODE_OAUTH_TOKEN", *OUTRANK):
        env.pop(k, None)
    env["BROWSER"] = "true"
    if ctx is not None:
        env.pop("CLAUDE_CONFIG_DIR", None)
        env.update({k: v for k, v in ctx.items() if k in ("HOME", "CLAUDE_CONFIG_DIR")})
    return env


def mcp_server(url) -> str | None:
    """r2 M1: `host[:port]` (lower case) of a server URL fully matching MCP_SERVER_RE, else None (IDN hosts too)."""
    m = MCP_SERVER_RE.fullmatch(url) if isinstance(url, str) else None
    return m.group(1).lower() + (m.group(2) or "") if m and len(m.group(1)) <= 253 else None


def mcp_safe_cwd(path: str) -> bool:
    """r2 L1: the folder and every ancestor root-owned and not writable by group / others."""
    p = os.path.realpath(path)
    while True:
        try:
            st = os.stat(p)
        except OSError:
            return False
        if st.st_uid or st.st_mode & 0o022:
            return False
        if p == os.path.dirname(p):
            return True
        p = os.path.dirname(p)


def mcp_lookup(name: str, source: str, cwd: str, ctx: dict | None) -> str | None:
    """r2 B1: the server's `host[:port]` read in-process from the `.claude.json` the hosted session uses — nothing is run
    (`claude mcp get` health-checks: it ran stdio commands and headersHelper). A local entry (projects[<.git folder's root above cwd, else cwd>]; a .git file → None)
    outranks a user one, as `claude mcp login` resolves it from `cwd`; None unless that winner is `source` and remote."""
    ctx = ctx or {}
    home = ctx.get("HOME") or os.path.expanduser("~")
    cdir = ctx.get("CLAUDE_CONFIG_DIR")
    old = os.path.join(cdir or os.path.join(home, ".claude"), ".config.json")      # Claude Code's legacy name wins
    path = old if os.path.exists(old) else os.path.join(cdir or home, ".claude.json")
    root = p = os.path.realpath(cwd)
    while not os.path.lexists(os.path.join(p, ".git")) and p != os.path.dirname(p):
        p = os.path.dirname(p)
    if os.path.lexists(os.path.join(p, ".git")):
        if not os.path.isdir(os.path.join(p, ".git")):
            return None
        root = p
    d = lambda x: x if isinstance(x, dict) else {}  # noqa: E731
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size >= 16 << 20:
                return None
            conf = d(json.loads(f.read()))
    except (OSError, ValueError, RecursionError):
        return None
    loc = d(d(d(conf.get("projects")).get(root)).get("mcpServers")).get(name)
    scope, e = ("local", loc) if loc is not None else ("user", d(conf.get("mcpServers")).get(name))
    return mcp_server(e.get("url")) if scope == source and isinstance(e, dict) and e.get("type") in ("http", "sse") else None


class McpFlow:
    """`claude mcp login <server> --no-browser` in a private PTY with the hosted session's own HOME / CLAUDE_CONFIG_DIR (`ctx`,
    as ClaudeFlow): Claude Code itself validates the pasted redirect URL and stores the token where that session reads.
    Always fenced (r2 B1: it runs headersHelper); cwd `/` for user scope, the workdir for local (keyed by project path).
    PTY text (it echoes the one-time code) stays in memory only and is dropped after the submit."""

    def __init__(self, server: str, cwd: str, ctx: dict | None = None):
        self.server, self.cwd, self.ctx = server, cwd, ctx
        self.pty: Pty | None = None
        self.url: str | None = None

    def start(self) -> str:
        exe = binary("claude")
        if not exe:
            raise RescueError("no_binary")
        env = _mcp_env(self.ctx)
        _consume_login_start()
        try:
            self.pty = Pty([exe, "mcp", "login", self.server, "--no-browser"], self.cwd, env, cols=4800, config=True)
            end, url = time.monotonic() + URL_WAIT, None
            while url is None:
                url = mcp_url(self.pty.buf)
                if url is None and (time.monotonic() > end or not self.pty.pump(.3) and self.pty.proc.poll() is not None):
                    url = mcp_url(self.pty.buf) or ""
        except OSError as e:
            self.close()
            raise RescueError("mcp_context") from e
        except BaseException:
            self.close()
            raise
        self.url = mcp_url_ok(url)
        if not self.url:
            self.close()
            raise RescueError("no_url")
        return self.url

    def submit(self, redirect: str) -> None:
        """Paste the browser's final `http://localhost:<port>/callback?code=…` URL + Enter. None on success; raises otherwise."""
        if not self.pty or self.pty.proc.poll() is not None:
            raise RescueError("expired")
        redirect = redirect.strip()
        if len(redirect) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in redirect) or not MCP_REDIRECT_RE.fullmatch(redirect):
            raise RescueError("bad_code")
        ok = re.compile(r'Authenticated with "%s"(?:\..*)?' % re.escape(self.server))
        self.pty.mark = len(self.pty.buf)
        try:
            self.pty.send(redirect)
            time.sleep(.3)
            self.pty.send(ENTER)
            end = time.monotonic() + 90
            while time.monotonic() < end:
                alive = self.pty.pump(.4)
                txt = re.sub(r"https?://\S+", "", plain(self.pty.since_mark()))           # never judge the echoed URL
                if any(w in squash(txt) for w in ("error", "failed", "invalid", "denied", "expired")):
                    raise RescueError("rejected")
                if not alive and self.pty.proc.poll() is not None:                          # success = the line AND exit 0
                    if self.pty.proc.returncode == 0 and any(ok.fullmatch(ln.strip()) for ln in txt.splitlines()):
                        return None
                    raise RescueError("rejected")
                if not alive:
                    time.sleep(.05)
            raise RescueError("timeout")
        finally:
            self.pty.buf, self.pty.mark = "", 0

    def close(self):
        if self.pty:
            self.pty.close()
            self.pty = None


# ------------------------------------------------------------------ Codex: device code
class CodexFlow:
    def __init__(self, home: Path | None = None, bound_live=None):
        """home: #427 a new account's own CODEX_HOME slot (the login in use is never touched); None = $CODEX_HOME."""
        self.proc: subprocess.Popen | None = None
        self.url = self.code = None
        self.expires = 15 * 60
        self.backup: bytes | None = None
        self.out = ""
        self.slot = Path(home) if home is not None else None
        self.bound_live = bound_live
        self.cancel: threading.Event | None = None      # the run's own: start() stops waiting as soon as it is set
        self.auth = (self.slot or Path(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"))) / "auth.json"

    def start(self) -> tuple[str, str, int]:
        # A guarded CLI must write only a fresh slot: polling cannot fence an
        # external process writing the active auth file.
        if self.bound_live is not None and (self.slot is None or not self.bound_live()):
            raise RescueError("cancelled")
        exe = binary("codex")
        if not exe:
            raise RescueError("no_binary")
        self.had = self.auth.exists() or self.auth.is_symlink()
        try:
            self.backup = self.auth.read_bytes() if self.auth.is_file() and not self.auth.is_symlink() else None
        except OSError:
            self.backup = None
        env = harness_env("codex")
        env["NO_COLOR"] = "1"
        if self.slot is not None:
            env["CODEX_HOME"] = str(self.slot)
        if self.bound_live is not None and not self.bound_live():
            raise RescueError("cancelled")
        _consume_login_start()
        self._spawn(fence.unfenced([exe, "login", "--device-auth"], slot=self.slot), env)
        os.set_blocking(self.proc.stdout.fileno(), False)
        end = time.monotonic() + URL_WAIT
        while time.monotonic() < end:
            if self.bound_live is not None and not self.bound_live() or self.cancel is not None and self.cancel.is_set():
                self.close(restore=True)
                raise RescueError("cancelled")
            self._read(.3)
            txt = plain(self.out)
            u, c = CODEX_URL_RE.search(txt), CODEX_CODE_RE.search(txt)
            if u and c:
                self.url, self.code = u.group(0), c.group(0)
                m = re.search(r"expires in (\d+) minutes", txt)
                if m:
                    self.expires = int(m.group(1)) * 60
                return self.url, self.code, self.expires
            if self.proc.poll() is not None:
                self._read(.2)
                break
        why = "device_disabled" if re.search(r"device[^\n]{0,60}(not enabled|disabled|enable)", plain(self.out), re.I) else "no_code"
        self.close(restore=True)
        raise RescueError(why)

    def _spawn(self, argv, env) -> None:
        # no workdir for the fence: it runs in HOME; the temp folder is only where bwrap itself starts
        self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, env=env, start_new_session=True, cwd=tempfile.gettempdir())

    def restore(self) -> None:
        """P288: put the previous auth.json back after a login whose live check failed (no previous one → remove)."""
        try:
            if self.backup is not None:
                fd, tmp = tempfile.mkstemp(dir=self.auth.parent, prefix=".auth-")
                with os.fdopen(fd, "wb") as f:
                    f.write(self.backup)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.auth)
            elif not getattr(self, "had", True) and self.auth.is_file() and not self.auth.is_symlink():
                self.auth.unlink()
        except OSError:
            pass
        self.backup = None

    def _read(self, secs):
        try:
            r, _, _ = select.select([self.proc.stdout], [], [], secs)
        except (OSError, ValueError):
            return
        if r:
            try:
                data = self.proc.stdout.read(65536)
            except (OSError, TypeError):
                data = None
            if data:
                self.out = (self.out + data.decode("utf-8", "replace"))[-50_000:]

    def wait(self, cancel: threading.Event | None = None) -> str:
        """→ "ok" | "timeout" | "failed" | "device_disabled" | "cancelled". Restores the previous auth.json unless "ok"."""
        end = time.monotonic() + self.expires + 30
        while time.monotonic() < end:
            if ((cancel is not None and cancel.is_set())
                    or (self.bound_live is not None and not self.bound_live())):
                self.close(restore=True)
                return "cancelled"
            self._read(.5)
            rc = self.proc.poll()
            if rc is not None:
                self._read(.1)
                if rc == 0:
                    if self.bound_live is not None and not self.bound_live():
                        self.close(restore=True)
                        return "cancelled"
                    self.close(restore=False, keep=True)
                    return "ok"
                why = "device_disabled" if re.search(r"device[^\n]{0,60}(not enabled|disabled|enable)", plain(self.out), re.I) else "failed"
                self.close(restore=True)
                return why
        self.close(restore=True)
        return "timeout"

    def close(self, restore: bool, keep: bool = False):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(timeout=3)
            except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        if self.proc and self.proc.stdout:
            try:
                self.proc.stdout.close()
            except OSError:
                pass
        if restore and self.backup is not None:
            try:
                cur = self.auth.read_bytes() if self.auth.is_file() else None
            except OSError:
                cur = None
            if cur != self.backup:
                fd, tmp = tempfile.mkstemp(dir=self.auth.parent, prefix=".agentj-p258-")
                with os.fdopen(fd, "wb") as f:
                    f.write(self.backup)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.auth)
        self.out = ""
        if not keep:
            self.backup = None


def kimi_authorization(text: str) -> tuple[str, str]:
    """Node's stderr banner and legacy Python's verification URL; trusted HTTPS origins only."""
    from urllib.parse import urlsplit, parse_qs
    text = plain(text)
    for match in KIMI_URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;)")
        parsed = urlsplit(url)
        try:
            trusted = parsed.hostname in ("auth.kimi.com", "auth.kimi.ai", "www.kimi.com", "www.kimi.ai", "kimi.com", "kimi.ai") and not parsed.username and not parsed.password and parsed.port in (None, 443)
        except ValueError:
            trusted = False
        if not trusted:
            continue
        code = KIMI_CODE_RE.search(text)
        value = code.group(1) if code else parse_qs(parsed.query).get("user_code", [""])[0]
        if value and not re.fullmatch(r"[A-Za-z0-9-]{4,16}", value):
            continue
        return url, value
    return "", ""


class KimiFlow(CodexFlow):
    """`kimi login --region <r>`: the same device-code shape as Codex. Kimi writes ~/.kimi-code/credentials/<slot>.json and
    may touch config.toml (its oauth ref): native Kimi alone owns both; failed checks never rewind login files."""

    def __init__(self, region: str | None = None):
        super().__init__()
        from . import agent_kimi
        self.region = region if region in agent_kimi.REGIONS else "mainland-cn"
        self.home = agent_kimi.home()
        self.saved: dict[Path, bytes | None] | None = None

    def _snapshot(self) -> None:
        # Native Kimi owns config/tokens. Never rewind a concurrent native login/refresh.
        pass

    def start(self) -> tuple[str, str, int]:
        exe = binary("kimi")
        if not exe:
            raise RescueError("no_binary")
        self._snapshot()
        env = harness_env("kimi")
        env["NO_COLOR"] = "1"
        for k in ("DISPLAY", "WAYLAND_DISPLAY"):      # a remote rescue: the link is for the phone, no browser opens here
            env.pop(k, None)
        env["BROWSER"] = "true"
        _consume_login_start()
        self._spawn(fence.unfenced([exe, "login", "--region", self.region]), env)
        os.set_blocking(self.proc.stdout.fileno(), False)
        end = time.monotonic() + URL_WAIT
        while time.monotonic() < end and not (self.cancel is not None and self.cancel.is_set()):
            self._read(.3)
            txt = plain(self.out)
            url, code = kimi_authorization(txt if self.proc.poll() is not None else re.sub(r"\S+\Z", "", txt))   # a read may end inside it
            if url:
                self.url, self.code = url, code
                stop = time.monotonic() + 2                # the expiry is the next line: give it a moment
                while not re.search(r"expires in \d+s", txt) and time.monotonic() < stop and self.proc.poll() is None:
                    self._read(.2)
                    txt = plain(self.out)
                m = re.search(r"expires in (\d+)s", txt)
                if m:
                    self.expires = min(int(m.group(1)), 30 * 60)
                return self.url, self.code, self.expires
            if self.proc.poll() is not None:
                self._read(.2)
                break
        self.close(restore=True)
        raise RescueError("no_url")

    def restore(self) -> None:
        """Verification failure never undoes native credentials or an independent refresh."""
        self.saved = None

    def close(self, restore: bool, keep: bool = False):
        self.backup = None                            # CodexFlow's single-file backup is not used here
        super().close(restore=False, keep=keep)
        if restore:
            self.restore()
        elif not keep:
            self.saved = None


class RescueError(Exception):
    """args[0]: a fixed reason word."""


# ------------------------------------------------------------------ live checks
def live_claude(token: bytearray | None, cwd: str | None = None, timeout: float = 90) -> bool:
    """A real one-line request with exactly this token (or the current login when None). Only "PONG seen" is kept."""
    exe = binary("claude")
    if not exe:
        return False
    env = harness_env("claude")
    if token is not None:
        for k in OUTRANK:
            env.pop(k, None)
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token.decode()
    with tempfile.TemporaryDirectory(prefix="agentj-p258-") as d:
        try:
            r = subprocess.run(fence.unfenced([exe, "-p", "Reply with exactly: PONG"], cwd or d), cwd=cwd or d, env=env, capture_output=True,
                               text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return False
    ok = r.returncode == 0 and "PONG" in (r.stdout or "")
    r = None
    return ok


def screen_check(kind: str, workdir: str, press: tuple = (), secs: float = SCREEN_SECS, *, guarded_send=None) -> dict:
    """Open the harness's own interactive screen in `workdir` for up to `secs`, answer the `auto` screens (and the `confirm`
    ids in `press`) by their fixed keys, never send a message. → {"ready": bool, "answered": [ids], "blocker": {..} | None,
    "info": [ids], "last": scrubbed last line}. OpenCode has no interactive first-run screen (serve) → ready."""
    if kind not in ("claude", "codex") or READY.get(kind) is HEADLESS:
        return {"ready": True, "answered": [], "blocker": None, "info": [], "last": ""}
    exe = binary(kind)
    if not exe:
        return {"ready": False, "answered": [], "blocker": {"id": "no_binary", "action": "fail", "zh": "找不到程序",
                                                             "en": "binary not found"}, "info": [], "last": ""}
    from . import shared
    p = Pty([exe], workdir, harness_env(kind), cols=200, rows=50)
    shared.PROBE_PIDS.add(p.pid)      # never attached to as the owner's session while it is on screen
    answered, info, presses = [], set(), 0
    out = {"ready": False, "answered": answered, "blocker": None, "info": [], "last": ""}
    try:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            alive = p.pump(.5)
            view = p.since_mark()
            found = scan(kind, view)
            for b in found:
                if b["action"] == "info":
                    info.add(b["id"])
            act = next((b for b in found if b["action"] != "info"), None)
            if act:
                if act["action"] == "auto" or (act["action"] == "confirm" and act["id"] in press):
                    if presses >= 8 or answered.count(act["id"]) >= 2:
                        out["blocker"] = {k: act[k] for k in ("id", "action", "zh", "en")}
                        break
                    p.mark = len(p.buf)
                    if guarded_send is None:
                        p.send(act["keys"])
                    elif not guarded_send(p.send, act):
                        out["blocker"] = {k: act[k] for k in ("id", "action", "zh", "en")}
                        break
                    answered.append(act["id"])
                    presses += 1
                    continue
                out["blocker"] = {k: act[k] for k in ("id", "action", "zh", "en")}
                break
            if any(n in squash(view) for n in READY[kind]):
                p.pump(1.0)                      # a screen that pops up right after the prompt still counts
                late = [b for b in scan(kind, p.since_mark()) if b["action"] not in ("info",)]
                if late and late[0]["action"] != "auto":
                    out["blocker"] = {k: late[0][k] for k in ("id", "action", "zh", "en")}
                else:
                    out["ready"] = True
                break
            if not alive and p.proc.poll() is not None:
                out["blocker"] = {"id": "exited", "action": "fail", "zh": "程序启动后立即退出", "en": "exited right after start"}
                break
        else:
            lines = [ln.strip() for ln in re.split(r"[\r\n]+", plain(p.since_mark())) if ln.strip()]
            out["last"] = scrub(lines[-1])[:120] if lines else ""
            out["blocker"] = {"id": "unknown", "action": "fail", "zh": "停在一个没有识别的界面", "en": "stopped at an unrecognised screen"}
        out["info"] = sorted(info)
        return out
    finally:
        p.close()
        shared.PROBE_PIDS.discard(p.pid)


# ------------------------------------------------------------------ metadata (no secrets)
def _meta_path(st) -> Path:
    return Path(st.root) / META


def read_meta(st) -> dict:
    try:
        d = json.loads(_meta_path(st).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_meta(st, d: dict) -> None:
    p = _meta_path(st)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".auth-rescue-")
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def token_due(meta: dict, today: date | None = None) -> dict | None:
    """{"minted", "expires", "days_left"} for a recorded setup-token, else None."""
    c = meta.get("claude") if isinstance(meta.get("claude"), dict) else {}
    m = c.get("minted")
    if not isinstance(m, str):
        return None
    try:
        minted = date.fromisoformat(m)
    except ValueError:
        return None
    exp = minted + timedelta(days=TOKEN_DAYS)
    today = today or date.today()
    return {"minted": minted.isoformat(), "expires": exp.isoformat(), "days_left": (exp - today).days}


def next_mark(days_left: int, sent) -> int | None:
    """P288: the reminder to send today for `days_left`, given the marks already sent for this expiry. Only the smallest
    crossed mark fires (serve off on day 7 → day 5 sends the 7-day one late; nothing sent until day 2 → only the 3-day one);
    each mark once."""
    sent = set(sent or ())
    due = [m for m in MARKS if days_left <= m and m not in sent and not any(x < m for x in sent)]
    return min(due) if due else None


def has_oauth_token() -> bool:
    """A CLAUDE_CODE_OAUTH_TOKEN is in effect (this process or the service env file) — names only, never the value."""
    if effective_auth_env().get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    p = service_env_path()
    if not p:
        return False
    try:
        from . import service
        return bool(service.env_file_has(p, "CLAUDE_CODE_OAUTH_TOKEN"))
    except Exception:  # noqa: BLE001
        return False


def expiry_kind(kind: str, meta: dict) -> str:
    """P288 inventory, per harness: "known" (a setup-token Agent J stored: day + 365) · "unknown" (a setup-token stored
    elsewhere — no date to count from) · "auto" (/login, Codex ChatGPT: refreshed by the CLI itself) · "none" (provider /
    API keys: no expiry). Everything but "known" relies on the daily health check."""
    if kind == "claude":
        if token_due(meta):
            return "known"
        return "unknown" if has_oauth_token() else "auto"
    return "auto" if kind in ("codex", "kimi") else "none"


_HEALTH_ENV_DROP = ("AGENTJ_", "AGENTJARVIS_", "HERDR_", "VIBE_REMOTE_", "TMUX", "SSH_")
HEALTH_WHY = ("cli", "config", "timeout")        # #458: health failures that are neither login nor quota (their own phone line)
_FLAG_REFUSED = re.compile(r"(?:unrecognized|unknown)\s+(?:flag|option|argument)|unexpected argument", re.I)


def _oc_generation(exe: str, env: dict) -> tuple[int | None, str | None]:
    """#458: (2 | 1 | None, version line). `--version` first (harness.version_of, as detect and the switch gate); a line that
    names neither generation → `run --help`: a `run` that lists --format but not --pure is 2.x."""
    from . import harness, olares_probe
    v = harness.version_of(exe)
    if harness.opencode_v2(v):
        return 2, v
    if v and re.search(r"(?:^|\s)v?1\.", v):
        return 1, v
    if olares_probe.required():
        return None, v
    try:
        r = subprocess.run(fence.unfenced([exe, "run", "--help"]), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=env, timeout=15, text=True, errors="replace", start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        return None, v
    h = (r.stdout or "")[-100_000:]
    return (1 if "--pure" in h else 2) if "--format" in h else None, v


def _oc_result(e, free: bool) -> dict:
    """An OpenCode ProbeError(code, line) → the health result: login / quota words in OpenCode's own line first; a server
    or API that is not what Agent J speaks → "cli"; a configured model nothing can route → "config"."""
    code = str(e.args[0]) if e.args else "native_failed"
    line = e.args[1] if len(e.args) > 1 and isinstance(e.args[1], str) else ""
    cls = classify("opencode", line)
    if code == "free_tier" and not cls:
        cls = "rate_limit"
    if cls == "login" and free:
        cls = None                         # OpenCode's own free models need no login: a re-login cannot help
    if cls:
        return {"ok": False, "cls": cls, "why": cls}
    why = {"native_timeout": "timeout", "provider_unavailable": "config", "native_spawn_failed": "cli"}.get(code)
    return {"ok": False, "cls": None, "why": why or ("cli" if code == "native_failed" and not line else "failed")}


def _oc_api(exe: str, model, env: dict, timeout: float, free: bool) -> dict:
    """#458: 2.x through agent_opencode2's own serve + session probe (its read-only rules, the session deleted)."""
    from . import agent_opencode2, opencode_free
    try:
        reply = agent_opencode2.probe(exe, model, env, timeout, waits=opencode_free.WARM_WAITS if free else ())
    except opencode_free.ProbeError as e:
        return _oc_result(e, free)
    ok = bool(reply.strip())
    return {"ok": ok, "cls": None, "why": "ok" if ok else "failed"}


def health_check(kind: str, timeout: float = HEALTH_TIMEOUT, env_extra: dict | None = None) -> dict:
    """P288: ONE real tool-free call with the harness's current login (the bots' no-tool command: no tools, no MCP, no
    session saved). → {"ok": bool, "cls": "login" | "balance" | "rate_limit" | None, "why": fixed word}. The output is
    classified in memory and dropped; nothing of it is logged or returned."""
    from types import SimpleNamespace
    from .bots import native
    exe = binary(kind)
    if not exe:
        return {"ok": False, "cls": None, "why": "no_binary"}
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(_HEALTH_ENV_DROP) and not (kind == "claude" and k in CLAUDE_STRIP)}
    if kind == "claude":
        env.update(effective_auth_env())
    if kind in ("codex", "opencode"):
        from . import provider_runtime, keys
        from . import harness
        names = tuple(keys.HARNESS_NAMES.get(kind, ())) if kind == "codex" else harness.OPENCODE_KEY_ENV
        if kind == "codex":
            from .peer_session import codex_user_model
            custom = (codex_user_model(env).get("provider_table") or {}).get("env_key")
            if isinstance(custom, str):
                names += (custom,)
        env = provider_runtime.fresh_environment(env, extra=names)
    env.update(env_extra or {})           # #427: a new account's own CODEX_HOME slot
    if kind == "kimi":
        from . import agent_kimi
        try:
            ok = bool(agent_kimi.probe(exe, env, timeout).strip())
        except agent_kimi.ProbeError as e:
            why = str(e.args[0]) if e.args else "failed"
            cls = {"not_logged_in": "login", "quota_exhausted": "balance", "rate_limited": "rate_limit"}.get(why)
            return {"ok": False, "cls": cls, "why": cls or ("timeout" if why == "native_timeout" else "failed")}
        return {"ok": ok, "cls": None, "why": "ok" if ok else "failed"}
    gen, free, model = None, False, None
    if kind == "opencode":                # #458: 2.x refuses `run --pure`; free models are refused as a tool-free agent
        from . import harness, opencode_free
        gen, version = _oc_generation(exe, env)
        model = harness.opencode_model(env)
        free = bool(opencode_free.status(model, exe)) if model else (
            gen != 2 and harness.opencode_login(version, exe=exe)[0] == "free")
        if gen == 2:
            return _oc_api(exe, model, env, timeout, free)
        if free:
            try:
                ok = bool(opencode_free.probe(exe, model, env, timeout).strip())
            except opencode_free.ProbeError as e:
                return _oc_result(e, True)
            return {"ok": ok, "cls": None, "why": "ok" if ok else "failed"}
    out = err = ""
    with tempfile.TemporaryDirectory(prefix="agentj-p288-") as d:
        root = Path(d)
        (root / "system.md").write_text("Reply to the supplied greeting only. No tools are available.")
        try:
            cmd = native.command(SimpleNamespace(name=kind, model=None), root, env, selected=exe)
        except Exception:  # noqa: BLE001 — a BotError (provider config) is not a login problem
            return {"ok": False, "cls": None, "why": "config"}
        try:
            proc = subprocess.Popen(fence.unfenced(cmd, d, (env_extra or {}).get("CODEX_HOME"), kind == "opencode"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                    cwd=d, start_new_session=True, text=True)
        except OSError:
            return {"ok": False, "cls": None, "why": "spawn"}
        try:
            out, err = proc.communicate("Hello. Reply with a short greeting only.", timeout=timeout)
        except subprocess.TimeoutExpired:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                    proc.wait(timeout=3)
                    break
                except (ProcessLookupError, PermissionError):
                    break
                except subprocess.TimeoutExpired:
                    continue
            return {"ok": False, "cls": None, "why": "timeout"}
    out, err = (out or "")[-200_000:], (err or "")[-50_000:]
    ok = False
    if proc.returncode == 0:
        try:
            reply, _ = native.parse(kind, out)
            ok = isinstance(reply, str) and bool(reply.strip())
        except Exception:  # noqa: BLE001
            ok = False
    refused = kind == "opencode" and not ok and bool(_FLAG_REFUSED.search(err[-4000:]))
    cls = None if ok or refused else classify(kind, out + "\n" + err)
    out = err = ""
    if refused:                           # #458: the v1 flags were refused → its own API probe, else "CLI incompatible"
        res = _oc_api(exe, model, env, timeout, free)
        return res if res["ok"] or res["cls"] else {"ok": False, "cls": None, "why": "cli"}
    return {"ok": ok, "cls": cls, "why": "ok" if ok else (cls or "failed")}


def health_targets() -> list[str]:
    """The harnesses worth a daily call: installed, supported, and not known to be signed out (a harness the owner never
    signed in to is not checked — no alert for something never used)."""
    from . import harness
    try:
        d = harness.detect()
    except Exception:  # noqa: BLE001
        return []
    return [h["name"] for h in d.get("harnesses", []) if h.get("name") in KINDS and h.get("installed")
            and h.get("supported") and h.get("logged_in") is not False]


def heartbeat_line(st, lang: str) -> str | None:
    """P288: one line at the end of a heartbeat while the Claude token is inside its last WARN_DAYS."""
    due = token_due(read_meta(st))
    if not due or due["days_left"] > WARN_DAYS:
        return None
    d = max(due["days_left"], 0)
    if lang == "en":
        return (f"Agent J: the Claude Code login expires in {d} days ({due['expires']}). Tell the owner: Settings → Emergency repair → AI login "
                "rescue → Renew now (one sign-in on the phone; never ask for the token in chat).")
    return (f"Agent J 提示：Claude Code 登录还有 {d} 天到期（{due['expires']}）。请提醒主人：设置 → 紧急修复 → AI 登录救援 → 现在续期"
            "（手机上授权一次即可；绝不在对话里索要 token）。")


# ------------------------------------------------------------------ the manager serve owns
TEXT = {
    "zh": {
        "alert_login": "{h} 的订阅登录已过期，Agent J 暂时不能回复。打开 设置 → 紧急修复 → AI 登录救援，在手机上一键重新登录（不用回Agent J 主机）。",
        "alert_balance": "{h} 的余额 / 额度不足：到服务商网站充值即可，不需要重新登录。",
        "warn_token": "Claude Code 登录还有 {d} 天到期（{e}）。打开 设置 → 紧急修复 → AI 登录救援 → 现在续期：在手机上授权一次就换上新的，不用回Agent J 主机。",
        "warn_today": "Claude Code 登录今天到期（{e}）。打开 设置 → 紧急修复 → AI 登录救援 → 现在续期：在手机上授权一次就换上新的，不用回Agent J 主机。",
        "health_login": "每日体检：{h} 的登录已失效。点「重新登录」，也可打开 设置 → 紧急修复 → AI 登录救援 处理。",
        "recovered": "{h} 已重新登录并恢复：重启后没有待确认的界面，测试消息已拿到回复。",
        "partial": "{h} 新登录已写入，但自检没有通过：{why}",
        "resume_switch": "之前要切换到 {h}，因为没登录停住了，现在还没切。要接着切，发「切换到 {h}」，或在 AI 登录救援 里点「继续切换」。",
        "confirm_title": "AI 登录救援：重新登录 {h}",
        "account_added": "已登记 {h} 账号「{n}」：正在用的账号没变。要换过去：设置 → AI 里点它，或说「换 {h} {n}」。",
        "mcp_need": "Claude Code 的远程 MCP「{n}」（服务器 {h}）在 Agent J 的会话里还没授权，它的工具现在用不了。点下面「授权「{n}」」，在手机上打开它的授权页登录；"
                    "授权后浏览器会跳到一个打不开的 localhost 网址，把地址栏整段网址粘贴回卡片即可。",
        "mcp_need_project": "Claude Code 的远程 MCP「{n}」（来自项目里的 .mcp.json）在 Agent J 的会话里还没授权，它的工具现在用不了。"
                            "请在 Agent J 主机的终端里运行 claude，输入 /mcp 给「{n}」授权，然后运行 agentj agent restart 让 Agent J 重启会话。",
        "mcp_need_other": "Claude Code 的远程 MCP「{n}」（来源：{s}）在 Agent J 的会话里还没授权，它的工具现在用不了。"
                          "请在 Agent J 主机的终端里运行 claude，输入 /mcp 给「{n}」授权，然后运行 agentj agent restart 让 Agent J 重启会话。",
        "mcp_new": "\n这个 MCP 是本次会话中新加的，确认是你自己加的再授权。",
        "mcp_connected": "MCP「{n}」已连上，工具可以用了。",
        "mcp_many": "Agent J 的会话里还有更多 Claude Code 的远程 MCP 没授权；为免刷屏，这一小时不再逐个提醒。"
                    "请在 Agent J 主机的终端里运行 claude，输入 /mcp 查看。",
        "mcp_done": "已授权 MCP「{n}」。Agent J 会在下一条消息之前重启 Claude Code 的进程，接着原来的对话；重启后它的工具就能用。",
        "mcp_done_own": "已授权 MCP「{n}」。主对话是你在终端里开的 Claude Code：在那个终端输入 /exit，再用 claude --resume 选回这段对话，它的工具就能用。",
        "mcp_confirm": "授权 Claude Code 的远程 MCP「{n}」（服务器 {h}）。\nAgent J 会在这台 Agent J 主机上运行 `claude mcp login {n}`，把它的授权页链接给你；"
                       "授权结果由 Claude Code 自己写进 Agent J 会话的凭据库，不经过 Agent J。需主人在已配对的遥控器上确认。",
        "mcp_purpose": "在 {n} 的授权页登录并同意后，浏览器会跳到一个打不开的 localhost 页面：把地址栏里的整段网址粘贴到这里（只在这张卡里粘贴，不要发到聊天）",
        "mcp_dest": "由 Claude Code 写进 Agent J 会话自己的凭据库（不经过 Agent J）",
    },
    "en": {
        "alert_login": "{h}'s subscription login expired; Agent J cannot reply. Open Settings → Emergency repair → AI login rescue to sign in "
                       "again from the phone (no need to go back to the Agent J host).",
        "alert_balance": "{h} is out of balance / quota: top up on the provider's site — no new sign-in needed.",
        "warn_token": "The Claude Code login expires in {d} days ({e}). Settings → Emergency repair → AI login rescue → Renew now: approve once on "
                      "the phone and the new one is in place — no need to go back to the Agent J host.",
        "warn_today": "The Claude Code login expires today ({e}). Settings → Emergency repair → AI login rescue → Renew now: approve once on the "
                      "phone and the new one is in place — no need to go back to the Agent J host.",
        "health_login": "Daily check: {h}'s login no longer works. Tap Sign in again, or open Settings → Emergency repair → AI login rescue.",
        "recovered": "{h} is signed in again: no prompt waiting after the restart, and a test message got a reply.",
        "partial": "{h}'s new login is written, but the self-check failed: {why}",
        "resume_switch": "Your earlier switch to {h} stopped at the sign-in and has not happened yet. To go on, send “switch to {h}”, or tap Continue switching in AI login rescue.",
        "confirm_title": "AI login rescue: sign in to {h} again",
        "account_added": "Added the {h} account 「{n}」; the account in use did not change. To switch: tap it in Settings → AI, or say "
                         "\"switch {h} to {n}\".",
        "mcp_need": "Claude Code's remote MCP 「{n}」 (server {h}) is not authorized in Agent J's session, so its tools can't be used. Tap Authorize "
                    "「{n}」 below and sign in on its authorization page on your phone; the browser then lands on a localhost address that "
                    "won't open — paste that whole address from the address bar back into the card.",
        "mcp_need_project": "Claude Code's remote MCP 「{n}」 (from the project's .mcp.json) is not authorized in Agent J's session, so its "
                            "tools can't be used. On the Agent J host, run claude in a terminal, type /mcp and authorize 「{n}」, then run "
                            "agentj agent restart so Agent J restarts its session.",
        "mcp_need_other": "Claude Code's remote MCP 「{n}」 (source: {s}) is not authorized in Agent J's session, so its tools can't "
                          "be used. On the Agent J host, run claude in a terminal, type /mcp and authorize 「{n}」, then run "
                          "agentj agent restart so Agent J restarts its session.",
        "mcp_new": "\nThis MCP was added during this session; authorize it only if you added it yourself.",
        "mcp_connected": "MCP 「{n}」 is connected; its tools can be used now.",
        "mcp_many": "More of Claude Code's remote MCPs are not authorized in Agent J's session; to keep this quiet there are no "
                    "more one-by-one notices this hour. On the Agent J host, run claude in a terminal and type /mcp to see them.",
        "mcp_done": "MCP 「{n}」 is authorized. Agent J restarts the Claude Code process before your next message and keeps the "
                    "conversation; its tools work after that.",
        "mcp_done_own": "MCP 「{n}」 is authorized. The main conversation is a Claude Code you opened in a terminal: type /exit there, then "
                        "select this conversation again with claude --resume, and its tools work.",
        "mcp_confirm": "Authorize Claude Code's remote MCP 「{n}」 (server {h}).\nAgent J runs `claude mcp login {n}` on the Agent J host and shows you its "
                       "authorization link; Claude Code itself writes the result into the Agent J session's credential store, not through "
                       "Agent J. The owner confirms on a paired remote.",
        "mcp_purpose": "After you sign in and agree on {n}'s authorization page, the browser lands on a localhost page that won't open: paste "
                       "the whole address from the address bar here (only into this card, never into chat)",
        "mcp_dest": "written by Claude Code into the Agent J session's own credential store (not through Agent J)",
    },
}
LABEL = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "kimi": "Kimi Code"}
WHY = {
    "zh": {"no_binary": "这台Agent J 主机上找不到这个程序", "no_url": "官方登录命令没有给出授权链接", "no_code": "Codex 没有给出设备码",
           "device_disabled": "Codex 设备码登录未开启：先在 ChatGPT 设置 → 安全 里打开「设备码登录」（官方要求），再点一次",
           "start_failed": "官方登录命令没能启动（这台Agent J 主机的隔离环境或程序出错），还没开始登录",
           "start_timeout": "官方登录命令太久没有反应，已停止这次登录",
           "bad_link": "官方登录命令给出的授权链接不完整或格式不认识，没有交给你；请重试，仍不行就把 Agent J 升到最新版",
           "verify_timeout": "新登录已保存，但检查太久没有结果：请点「现在检查」，不行再重新登录",
           "internal": "登录过程中出错，已停止这次登录",
           "verify_error": "新登录已保存，但检查时出错：请点「现在检查」，不行再重新登录",
           "expired": "这次登录已超时，请重新开始", "bad_code": "授权码格式不对（只粘贴浏览器给出的那一串）",
           "rejected": "官方拒绝了这个授权码（过期或已用过），请重新开始", "timeout": "等待超时，请重新开始",
           "bad_token": "这不是 Claude 长期 token（应以 sk-ant-oat 开头）", "verify": "用这个 token 发测试消息没有拿到回复（token 无效或已撤销）",
           "conflict": "这台Agent J 主机还设置了 {n}，它的优先级高于订阅 token：请删掉它（在服务 env 文件或环境变量里）",
           "cancelled": "已取消", "failed": "官方登录命令失败", "busy": "已有一次救援在进行", "passkey": "需要主人通行密钥确认",
           "probe": "测试消息没有拿到回复", "io": "写入失败", "unsupported": "这个 AI 不支持这种方式",
           "verify_codex": "新的 Codex 登录发测试消息没有拿到回复：已保留原来的登录，请重新开始",
           "no_code_kimi": "Kimi Code 没有给出设备码（kimi 版本太旧或连不上 kimi.com / kimi.ai）",
           "verify_kimi": "新的 Kimi Code 登录发测试消息没有拿到回复：已恢复原来的登录文件，请重新开始",
           "quota": "登录本身没问题，是额度 / 用量已用完（例如 Kimi 本月额度）：不用再重新登录，续费或加量后再试，或先切到别的 Agent",
           "main_session": "主对话还没用上新登录",
           "owner_session": "你在Agent J 主机上自己开的 {h} 窗口要重开一次才会用到新登录（Agent J 自己的会话已恢复）",
           "cli": "命令行不兼容：这台Agent J 主机上的 {h} 不认 Agent J 的检查参数。这不是登录或额度问题，不用重新登录、不用换密钥；把 Agent J 升到最新版后再点「现在检查」",
           "config": "配置有问题：{h} 配置的模型或服务商现在用不了（或配置文件有错）。这不是登录或额度问题；在 {h} 里换一个能用的模型，再点「现在检查」"},
    "en": {"no_binary": "this program is not installed here", "no_url": "the official login did not print an authorize link",
           "no_code": "Codex did not print a device code",
           "device_disabled": "Codex device-code login is off: turn on 'device code login' in ChatGPT → Settings → Security (official requirement), then retry",
           "start_failed": "the official login command could not be started (the isolation or the program on the Agent J host failed); no sign-in began",
           "start_timeout": "the official login command did not respond for too long; this sign-in was stopped",
           "bad_link": "the official login printed an incomplete or unknown authorize link, so it was not handed to you; try again, and if it stays so update Agent J",
           "verify_timeout": "the new login is saved, but the check took too long: tap Check now, and sign in again only if that fails",
           "internal": "something went wrong during the sign-in; it was stopped",
           "verify_error": "the new login is saved, but the check hit an error: tap Check now, and sign in again only if that fails",
           "expired": "this sign-in timed out, start again", "bad_code": "that is not an authorization code (paste only the code the browser shows)",
           "rejected": "the official service refused the code (expired or used), start again", "timeout": "timed out, start again",
           "bad_token": "not a long-lived Claude token (starts with sk-ant-oat)", "verify": "a test message with this token got no reply (invalid or revoked)",
           "conflict": "the Agent J host also sets {n}, which outranks the subscription token: remove it (service env file or environment)",
           "cancelled": "cancelled", "failed": "the official login command failed", "busy": "a rescue is already running",
           "passkey": "the owner's passkey is required", "probe": "the test message got no reply", "io": "could not write",
           "verify_codex": "a test message with the new Codex login got no reply: the previous login is kept, start again",
           "no_code_kimi": "Kimi Code did not print a device code (kimi too old, or kimi.com / kimi.ai unreachable)",
           "verify_kimi": "a test message with the new Kimi Code login got no reply: the previous login files are back, start again",
           "quota": "the login is fine — the plan's quota / usage is used up (e.g. Kimi's monthly limit): no new sign-in needed; renew or add usage, then retry, or switch to another Agent for now",
           "unsupported": "not supported for this AI",
           "main_session": "the main conversation is not on the new login yet",
           "owner_session": "the {h} window you opened yourself on the Agent J host must be reopened to use the new login (Agent J's own session is back)",
           "cli": "CLI incompatible: {h} on the Agent J host does not accept Agent J's check flags. This is not a login or quota problem — no new sign-in or key needed; update Agent J, then tap Check now",
           "config": "Configuration error: the model or provider {h} is set to cannot be used right now (or its config file has an error). This is not a login or quota problem; pick a working model in {h}, then tap Check now"},
}

for _language, _messages in {
    'zh': {'denied':'主人拒绝了这次操作', 'no_device':'没有可批准的已配对遥控器',
           'session_changed':'设置请求已失效，请重新开始', 'estop':'已全部停下，未执行',
           'serve_stop':'主机服务已停止', 'source_unavailable':'未能核验本次请求来源',
           'execution_error':'处理确认请求时出错，请重试', 'approval_unavailable':'确认暂不可用，请重试', 'questioned':'主人对此有疑问，尚未执行',
           'no_card_source':'这次登录修复不是从已配对的遥控器发起的，没有弹出授权码卡。要重新登录，请在手机上点「重新登录」重新开始',
           'mcp_changed':'这个 MCP 的配置和通知里的不一样了（来源或服务器变了），为了安全没有授权：请在 Agent J 主机的终端里运行 claude，输入 /mcp 核对后再授权',
           'already_connected':'这个 MCP 已经连上了（或已不在 Agent J 会话的列表里），不用再授权',
           'bad_redirect':'这不是授权后跳转的网址：请粘贴浏览器地址栏里以 http://localhost 开头、带 code= 的整段网址',
           'mcp_context':'无法确认 Agent J 会话用的 Claude 配置目录是它自己的，为了安全没有在那里授权：请在 Agent J 主机的终端里运行 claude，输入 /mcp 授权后运行 agentj agent restart'},
    'en': {'denied':'the owner denied this operation', 'no_device':'no paired remote can approve',
           'session_changed':'the settings request changed; start again', 'estop':'Stop everything is on; nothing ran',
           'serve_stop':'the host service stopped', 'source_unavailable':'the request source could not be verified',
           'execution_error':'the confirmation request failed; retry', 'approval_unavailable':'confirmation unavailable; retry', 'questioned':'the owner has a question; nothing ran',
           'no_card_source':'this sign-in repair was not started from a paired remote, so no authorization-code card was shown. To sign in again, start it again from your phone',
           'mcp_changed':'this MCP is configured differently from the notice (its source or server changed), so nothing was authorized: run claude in a terminal on the Agent J host and check it with /mcp',
           'already_connected':'this MCP is already connected (or no longer listed in the Agent J session); no authorization needed',
           'bad_redirect':'that is not the redirect address: paste the whole address from the browser bar, starting with http://localhost and containing code=',
           'mcp_context':'the Claude config folder of the Agent J session cannot be confirmed as its own, so nothing was authorized there: run claude in a terminal on the Agent J host, type /mcp, authorize, then run agentj agent restart'},
}.items():
    WHY[_language].update(_messages)


class Rescue:
    """serve's one instance: status for the phone, alerts, the flows, recovery and self-check."""
    _card_task: asyncio.Task | None = None    # the key card a login is waiting on

    def __init__(self, host):
        self.host = host
        self.state: dict[str, dict] = {}       # kind → {"cls", "at"} (memory: a restart re-detects)
        self.alerted: dict[str, float] = {}
        self.flow: dict | None = None          # {"kind", "route", "stage", "url"?, "code"?, "expires_at"?, "obj"}
        self.last: dict[str, dict] = {}        # kind → {"result", "why"?, "at", "screen"?}
        self.cancel = threading.Event()
        self._claude_screen: _ClaudeScreen | None = None
        self.health_task = None
        self.checking = False
        self.health_pending = set()
        self.credential_stamp = None
        self.health_generation = 0
        self.invalid_health = False
        self.claude_task_warning = None
        self.marker_told = False               # the log already says that a subscription marker is still to be written
        self.pending_login = None              # 0269-login: (hit, monotonic) → the next notice page gets 「重新登录」
        self.mcp_told: set = set()             # 0312: MCP servers this serve process already told the owner about
        self.mcp_ran: set = set()              # 0312: servers a phone flow authorized (→ 「已连上」 on the next connected init)
        self.mcp_said: dict = {}
        self.mcp_first: set | None = None
        self.mcp_tags: dict = {}
        self.mcp_hour: list = []
        self.mcp_over = -1e18
        from .login_flow import Login
        self.login = Login(self)
        self._codex_lock, self._codex_run = asyncio.Lock(), None

    # ---- helpers
    def lang(self) -> str:
        return "en" if getattr(self.host, "lang", "zh") == "en" else "zh"

    def t(self, key, **kw) -> str:
        return TEXT[self.lang()][key].format(**kw)

    def why(self, code, **kw) -> str:
        text = WHY[self.lang()].get(code)
        if text is None:                               # #427: name_taken / same_account / unsupported_store / full …
            from . import accounts
            text = accounts.WHY[self.lang()].get(code, code)
        return text.format(**{"n": "", **kw})

    def workdir(self) -> str:
        cfg = getattr(self.host, "agent_cfg", None) or {}
        return cfg.get("dir") or os.path.expanduser("~")

    def current(self) -> str | None:
        a = getattr(self.host, "agent", None)
        return getattr(a, "kind", None) if a is not None else None

    # ---- detection
    def signal(self, kind: str, cls: str | None, text_key: str = "alert_login") -> None:
        """A harness failure was classified. login → dot + one alert (≤ 1 per ALERT_GAP); balance → a top-up hint, no dot."""
        if kind not in KINDS or cls not in ("login", "balance", "rate_limit"):
            return
        daily = text_key == "health_login"
        if cls == "login" and kind != "kimi" and not daily:
            self.pending_login = (getattr(self, "_hit", None) or {"agent": kind, "why": "expired"}, time.monotonic())
        self.state[kind] = {"cls": cls, "at": int(time.time())}
        try:
            self.host.st.log("auth_rescue_signal", agent=kind, status=cls)
        except Exception:  # noqa: BLE001
            pass
        now = time.monotonic()
        if cls == "login" and now - self.alerted.get(kind, -1e9) > ALERT_GAP:
            self.alerted[kind] = now
            self.host.agent_notice(self.t(text_key, h=LABEL[kind]),
                                   **({"login": {"agent": kind, "why": "expired", "health": secrets.token_hex(8)}} if daily else {}))
            self.broadcast()
            push = getattr(self.host, "push_notify", None)
            if push:
                try:
                    push("security")
                except Exception:  # noqa: BLE001
                    pass
        elif cls != "login":
            self.broadcast()

    def text_signal(self, kind: str, text) -> str | None:
        cls = classify(kind, text)
        if cls:
            from .login_flow import detect
            self._hit = detect(kind, text) if cls == "login" else None
            try:
                self.signal(kind, cls)
            finally:
                self._hit = None
        return cls

    def clear(self, kind):
        self.state.pop(kind, None)

    def notice_route(self, kind):
        health = read_meta(self.host.st).get("health")
        row = health.get(kind) if isinstance(health, dict) else None
        if isinstance(row, dict) and not row.get("ok") and row.get("cls") == "login":
            return ROUTES.get(kind, (None,))[0]

    # ---- 0312: remote MCP servers the hosted Claude session cannot use until authorized
    def mcp_seen(self, need: dict, ok: set) -> None:
        """Each main-session init: one notice per server newly needing auth (≤ 3 per init, once per MCP_COOLDOWN),
        「已连上」 after our own flow. user / local servers are first re-resolved off the loop (`_mcp_tell`)."""
        if self.mcp_first is None:
            self.mcp_first = set(need) | ok
        for n in sorted(ok & self.mcp_ran):
            self.mcp_ran.discard(n)
            self._mcp_say(self.t("mcp_connected", n=n))
        self.mcp_told &= set(need)
        now = time.monotonic()
        self.mcp_said = {n: t for n, t in self.mcp_said.items() if now - t < MCP_COOLDOWN}
        self.mcp_hour = [t for t in self.mcp_hour if now - t < 3600]
        due = sorted((n for n in need if n not in self.mcp_told and n not in self.mcp_said),
                     key=lambda n: (n not in self.mcp_first, n))
        new = due[:min(3, MCP_HOURLY - len(self.mcp_hour))]
        if len(due) > len(new) and len(self.mcp_hour) + len(new) >= MCP_HOURLY and now - self.mcp_over >= 3600:
            self.mcp_over = now
            self._mcp_say(self.t("mcp_many"))
        self.mcp_told.update(new)
        self.mcp_hour += [now] * len(new)
        for n in new:                                                     # the rest on the following inits
            self.mcp_said[n] = now
            if need[n] in MCP_BUTTON:
                bg, coro = getattr(self.host, "_bg", None), self._mcp_tell(n, need[n], n not in self.mcp_first)
                (bg(coro, "mcp_auth") if bg else asyncio.ensure_future(coro))
            else:
                self._mcp_words(n, need[n])
        if new:
            with contextlib.suppress(Exception):
                self.host.st.log("mcp_auth_need", agent="claude", count=len(new))

    def _mcp_words(self, name: str, source: str) -> None:
        """No button: a repo's `.mcp.json`, another source (claudeai, managed, plugin …), or a name we could not re-resolve."""
        src = source if re.fullmatch(r"[a-z][a-z0-9_-]{0,15}", source or "") else "unknown"
        self._mcp_say(self.t("mcp_need_project" if src == "project" else "mcp_need_other", n=name, s=src))

    async def _mcp_tell(self, name: str, source: str, new: bool) -> None:
        host = await asyncio.to_thread(self._mcp_lookup, name, source)
        if host is None:
            return self._mcp_words(name, source)
        tag = secrets.token_hex(8)
        self.mcp_tags[tag] = {"name": name, "source": source, "host": host, "new": new}
        while len(self.mcp_tags) > 32:
            self.mcp_tags.pop(next(iter(self.mcp_tags)))
        self._mcp_say(self.t("mcp_need", n=name, h=host) + (self.t("mcp_new") if new else ""),
                      {"agent": "claude", "health": tag, "mcp": name})

    def _mcp_lookup(self, name: str, source: str) -> str | None:
        """Worker thread: the URL host when `name` still resolves to `source` in the login's own context, else None."""
        plan = self._mcp_plan(source)
        return mcp_lookup(name, source, *plan) if plan else None

    def mcp_needs(self, name) -> bool:
        """Host-held: the current main Claude agent's latest init still lists `name` as needs-auth from a button source."""
        a = getattr(self.host, "agent", None)
        need = getattr(a, "mcp_auth_needed", None) if getattr(a, "kind", None) == "claude" else None
        return isinstance(need, dict) and need.get(name) in MCP_BUTTON

    def _mcp_say(self, text: str, hint: dict | None = None) -> None:
        # login={} for words-only notices: never takes an adapter's pending 「重新登录」 hint (0269-login)
        self.host.agent_notice(text, login=hint or {})

    # ---- phone view
    def view(self) -> dict:
        from . import harness
        meta = read_meta(self.host.st)
        health = meta.get("health") if isinstance(meta.get("health"), dict) else {}
        f = self.flow
        rows = []
        for k in KINDS:
            exe = binary(k)
            st = self.state.get(k, {})
            checking = self.checking and k in self.health_pending
            invalid = self.invalid_health and (not self.checking or k in self.health_pending)
            running = f and f.get("kind") == k and not f.get("account") and not f.get("mcp") and f.get("stage") not in ("done", "failed")
            r = {"kind": k, "label": LABEL[k], "installed": bool(exe), "current": self.current() == k,
                 "state": "checking" if checking else "unknown" if invalid else st.get("cls") or "ok",
                 "routes": [x for x in ROUTES[k] if x != "mcp"]}               # 0312: "mcp" only through its notice
            r["expiry"] = expiry_kind(k, meta)
            hc = health.get(k)
            if not checking and isinstance(hc, dict) and not hc.get("ok") and not st.get("cls"):
                r["state"] = "unknown"
            expired = r["state"] == "login"
            if isinstance(hc, dict) and not (checking or invalid or running or (expired and hc.get("ok"))):
                r["health"] = {x: hc[x] for x in ("at", "ok", "cls", "why") if x in hc}
                if hc.get("why") in HEALTH_WHY:          # #458: CLI / config, never shown as "not logged in"
                    r["health"]["detail"] = self.why(hc["why"], h=LABEL[k])
            if k == "claude":
                due = token_due(meta)
                if due and not (running or expired or r["state"] in ("checking", "unknown")):
                    r["token"] = due
                    r["warn"] = due["days_left"] <= WARN_DAYS
                try:
                    r["login"] = harness.claude_login()[0]
                except Exception:  # noqa: BLE001
                    pass
                from .claude_auth import conflict_sources, describe_sources
                r["conflicts"] = describe_sources(conflict_sources(self.host.st.root))
            if k in self.last and not (checking or invalid):
                r["last"] = self.last[k]
            rows.append(r)
        flow = None
        if f:
            flow = {k: f[k] for k in ("kind", "route", "stage", "url", "code", "expires_at", "why", "round", "rounds",
                                                 "reopened", "region", "saved", "account", "mcp")
                    if f.get(k) is not None}
        dot = any(r["state"] == "login" or r.get("warn") for r in rows)
        out = {"harnesses": rows, "flow": flow, "dot": dot}
        again = self._resume_switch() if any(x.get("result") == "recovered" for x in self.last.values()) else None
        if again:
            out["resume_switch"] = again
        due = rows[0].get("token")
        if due and 0 <= due["days_left"] <= WARN_DAYS and rows[0]["installed"]:
            rem = meta["claude"].get("reminded") if isinstance(meta["claude"].get("reminded"), dict) else {}
            marks = rem.get("marks") if rem.get("expires") == due["expires"] and isinstance(rem.get("marks"), list) else []
            out["renew"] = {"kind": "claude", "days_left": max(due["days_left"], 0), "expires": due["expires"],
                            "mark": min(marks) if marks else None}
        return out

    def needs_dot(self) -> bool:
        """Cheap: a login alert in memory, or a flow running, or a recorded token inside its last WARN_DAYS."""
        if any(v.get("cls") == "login" for v in self.state.values()) or (self.flow and self.flow.get("stage") not in ("done", "failed")):
            return True
        due = token_due(read_meta(self.host.st))
        return bool(due and due["days_left"] <= WARN_DAYS)

    def broadcast(self) -> None:
        """Every ready phone gets the fresh view (the view reads files: built in a worker thread, never on the loop)."""
        send = getattr(self.host, "_send_p33", None)
        post = getattr(self.host, "_post", None)
        if not (send and post):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return

        status_changed = getattr(self.host, "status_changed", None)
        if status_changed is not None:
            status_changed()
        async def go():
            v = await asyncio.to_thread(self.view)
            post(send, lambda s, v=v: {"t": "auth_rescue", "view": v})
        bg = getattr(self.host, "_bg", None)
        (bg(go(), "auth_view") if bg else asyncio.ensure_future(go()))

    # ---- start (passkey) and the flows
    def _busy(self):
        return self.login.active or (self.flow and self.flow.get("stage") not in ("done", "failed"))

    async def start(self, kind: str, route: str, *, remote=None, account=None, notice=False, mcp=None) -> dict:
        """account: #427 {"name"} = sign a NEW account in (its own slot); the login in use is never overwritten.
        mcp: 0312, the host-issued tag of the notice (route "mcp"; never a phone field) → `mcp_tags` {name, source, host}."""
        if route not in ROUTES.get(kind, ()):
            return {"ok": False, "why": "unsupported"}
        if route == "mcp" and remote is None:
            return self._no_card_source(kind)
        if (route == "mcp") != (mcp is not None):
            return {"ok": False, "why": "unsupported"}
        if self._busy():
            return {"ok": False, "why": "busy"}
        ent = None
        if mcp is not None:
            ent = self.mcp_tags.get(mcp) if isinstance(mcp, str) else None
            if account is not None or not notice or ent is None:
                return {"ok": False, "why": "unsupported"}
            if not self.mcp_needs(ent["name"]):
                return {"ok": False, "why": "already_connected"}
            if await asyncio.to_thread(self._mcp_lookup, ent["name"], ent["source"]) != ent["host"]:
                return {"ok": False, "why": "mcp_changed"}
        name = None
        if account is not None:
            from . import accounts
            if not isinstance(account, dict) or kind not in accounts.HARNESSES or route == "login":
                return {"ok": False, "why": "unsupported"}        # `claude auth login` would replace the /login in use
            try:
                name = await asyncio.to_thread(accounts.check_new, self.host.st.root, kind, account.get("name"), self.lang())
            except accounts.AccountError as e:
                return {"ok": False, "why": e.args[0]}
        if kind == "opencode":
            from . import provider_runtime
            provider = next((k for k in provider_runtime.configured() if provider_runtime.key_name(k)), None)
            if provider is None:
                return {"ok": False, "why": "unsupported"}
        if remote is None and kind in CARD_KINDS:
            return self._no_card_source(kind)
        failure = {}
        ok = await self._confirm(kind, name, remote=remote, failure=failure, mcp=ent)
        if not ok:
            return {"ok": False, "why": failure.get('why', 'approval_unavailable')}
        context = failure.get('_context')
        stale = notice and not (self.mcp_needs(ent["name"]) if ent else await asyncio.to_thread(self.notice_route, kind))
        if stale or self._busy():
            if context is not None:
                context.discard()
            return {"ok": False, "why": ("already_connected" if mcp else "unsupported") if stale else "busy"}
        bg = getattr(self.host, "_bg", None)
        if kind == "opencode":
            work = self._confirmed_start(provider_runtime.request_key(self.host, provider, session=remote, origin='auth'), context, kind)
            (bg(work, "auth_rescue") if bg else asyncio.ensure_future(work))
            return {"ok": True, "provider": provider}
        self.cancel = threading.Event()        # one per run: a cancelled run stays cancelled after the owner's next start
        self.flow = {"kind": kind, "route": route, "stage": "starting", "_remote": remote, **({"account": name} if name else {}),
                     **({"mcp": ent["name"], "_mcp": ent} if ent else {})}
        self.broadcast()
        try:
            self.host.st.log("auth_rescue_start", agent=kind, status=route)
        except Exception:  # noqa: BLE001
            pass
        coro = {"device": self._kimi if kind == "kimi" else self._codex, "setup_token": self._claude_pty,
                "login": self._claude_pty, "paste": self._claude_paste, "mcp": self._claude_mcp}[route]
        work = self._confirmed_start(coro(), context, kind)
        (bg(work, "auth_rescue") if bg else asyncio.ensure_future(work))
        return {"ok": True}

    async def _confirmed_start(self, work, context, kind):
        if context is not None:
            live = context.live(self.host)
            if not live:
                context.discard()
                work.close()
                if kind != "opencode":  # the provider-key path does not own a rescue flow
                    return self._end(kind, 'failed', 'session_changed')
                return None
        token = _LOGIN_START.set(_LoginStart(self, context) if context else None)
        try:
            return await (work if kind == "opencode" else self._guarded(work, kind))
        finally:
            if context is not None:
                context.discard()
            _LOGIN_START.reset(token)

    async def _guarded(self, work, kind):
        """Every run ends on the page: an exception or a stage that outlives STAGE_LIMIT becomes `failed` with a reason
        (12-22: an OSError in the start left 「正在运行官方登录命令…」 turning for ever)."""
        cancel = self.cancel
        watch = asyncio.ensure_future(self._watch_stage(cancel, kind))
        run = _RUN.set(cancel)
        try:
            return await work
        except Exception as e:  # noqa: BLE001 — the type only: the text could quote the CLI
            with contextlib.suppress(Exception):
                self.host.st.log("auth_rescue_error", agent=kind, error=type(e).__name__)
            stage = (self.flow or {}).get("stage")
            if stage is None:
                raise                  # no run on the page to end
            if cancel.is_set() or stage in ("done", "failed"):
                return None
            if self.flow.get("saved"):
                self._end(kind, "partial", "verify_error")
            else:
                self._end(kind, "failed", (e.args[0] if isinstance(e, RescueError) else
                                           "start_failed" if stage == "starting" else "internal"))
        finally:
            _RUN.reset(run)
            watch.cancel()

    async def _watch_stage(self, cancel, kind):
        seen, since = None, time.monotonic()
        while not cancel.is_set():
            f = self.flow or {}
            now = (f.get("stage"), f.get("round"))
            if now != seen:
                seen, since = now, time.monotonic()
            if time.monotonic() - since > STAGE_LIMIT.get(now[0], 1e9):
                self._drop_run(cancel)
                saved = bool(f.get("saved"))
                return self._end(kind, "partial" if saved else "failed",
                                 "start_timeout" if now[0] == "starting" else "verify_timeout" if saved else "timeout")
            await asyncio.sleep(min(1.0, STAGE_LIMIT["starting"] / 4))

    @contextlib.contextmanager
    def _keep_saved(self, outcome: dict):
        """The login is stored: a later error must not hide that."""
        try:
            yield
        except Exception:
            if outcome.get("ok") and not self._stale():
                self.flow["saved"] = True
            raise

    @staticmethod
    def _stale() -> bool:
        """This code belongs to a run that was already ended (cancelled / timed out): it changes nothing any more."""
        run = _RUN.get()
        return run is not None and run.is_set()

    def _run_cancel(self) -> threading.Event:
        return _RUN.get() or self.cancel

    def _drop_run(self, run: threading.Event) -> None:
        run.set()
        if self._card_task is not None:
            self._card_task.cancel()   # at once: a code sent to the old card is refused, a check still running writes nothing

    def _step(self, **kw) -> bool:
        """The running flow moved on. False = this run was already ended: the page shows another state, nothing changes."""
        if self._stale():
            return False
        self.flow.update(**kw)
        self.broadcast()
        return True

    async def _start_command(self, start):
        scope = _LOGIN_START.get()
        def checked():
            if scope is not None:
                if scope.owner is not self:
                    raise RescueError('session_changed')
                scope.check()
            return start()
        return await asyncio.to_thread(checked)

    async def _confirm(self, kind: str, account: str | None = None, *, remote=None, failure=None, screen=None, request_id=None,
                       mcp=None) -> bool:
        from .list_approval import SettingsContext
        failure = failure if isinstance(failure, dict) else {}
        failure['why'] = 'approval_unavailable'
        scoped = remote is not None and getattr(self.host, "_paired_live", lambda _:False)(remote)
        if remote is not None and not scoped:
            failure['why'] = 'session_changed'
            return False
        # Listed credential actions always ask for fresh request-bound UV.
        # The prior five-minute settings shortcut cannot authorize this command.
        ask = getattr(self.host, "ask", None)
        if ask is None:
            return False
        context = None
        try:
            summary = (self.t("mcp_confirm", n=mcp["name"], h=mcp["host"]) + (self.t("mcp_new") if mcp["new"] else "")
                       if mcp else self._summary(kind, account))
            inp = {"summary": summary}
            if screen is not None:
                label = self.last["claude"]["screen"]["label"]
                inp = {"summary": label, "operation": "press_screen", "harness": kind,
                       "screen_id": screen.wire_id, "action": screen.action, "request_id": request_id}
            context = SettingsContext.capture(self.host, self, remote, inp) if scoped else None
            res = await ask("AuthRescue", inp, batch=False, _host_card=True,
                            **({'_settings_context': context} if context else {}),
                            **({"_settings_session": remote, "only": remote.device, "require_passkey": True} if scoped else {}))
        except asyncio.CancelledError:
            if context:
                context.discard()
            raise
        except Exception as exc:  # noqa: BLE001 — fixed classification; exception text may carry credentials
            failure['why'] = 'execution_error'
            self.host.st.log('auth_rescue_confirm_error', phase='approval', error=type(exc).__name__)
            if context:
                context.discard()
            return False
        if isinstance(res, dict) and res.get("behavior") == "allow" and (context is None or context.live(self.host)):
            failure['_context'] = context
            return True
        reason = res.get('reason') if isinstance(res, dict) else None
        failure['why'] = {'device':'denied', 'timeout':'expired', 'agent_gone':'expired',
            'no_device':'no_device', 'estop':'estop', 'serve_stop':'serve_stop',
            'group_source':'source_unavailable',
            'authority_changed':'session_changed', 'native_context_changed':'session_changed',
            'session_changed':'session_changed', 'passkey_required':'passkey', 'question':'questioned'}.get(reason, 'approval_unavailable')
        if context:
            context.discard()
        return False

    def _summary(self, kind: str, account: str | None = None) -> str:
        if account:
            if self.lang() == "en":
                return f"Add another {LABEL[kind]} account “{account}”: sign in with a different account; the one in use is not affected."
            return f"添加另一个 {LABEL[kind]} 账号「{account}」：请用另一个账号登录，现在这个不受影响。"
        if self.lang() == "en":
            return (self.t("confirm_title", h=LABEL[kind]) + ".\nAgent J runs the official login command on the Agent J host "
                    "and shows you its link / code. The new credential is stored only on the Agent J host (0600). The owner confirms on a paired remote.")
        return (self.t("confirm_title", h=LABEL[kind]) + "。\nAgent J 会在这台Agent J 主机上运行官方登录命令，把授权链接 / 设备码给你；"
                "新凭据只存在这台Agent J 主机上（0600）。需主人在已配对的遥控器上确认。")

    def _end(self, kind, result, why=None, **extra):
        if self._stale():
            return
        self.credential_stamp = None  # recheck after any active flow that a foreground poll had to skip
        acct, mcp = (self.flow or {}).get("account"), (self.flow or {}).get("mcp")
        self.flow = {"kind": kind, "route": (self.flow or {}).get("route"),
                     "stage": "done" if result in ("recovered", "added", "mcp_authorized") else "failed",
                     **({"account": acct} if acct else {}), **({"mcp": mcp} if mcp else {}),
                     **({"why": self.why(why, **extra.pop("fmt", {}))} if why else {})}
        if not (acct or mcp):  # #568: adding an account owns flow.account, never the login-rescue history (0312: nor an MCP flow)
            route = self.flow["route"] if self.flow["route"] in ROUTES.get(kind, ()) else None       # 「重试」 starts the same way
            self.last[kind] = {"result": result, "at": int(time.time()), **({"why": why} if why else {}),
                               **({"route": route} if route else {}), **extra}
        try:
            self.host.st.log("auth_rescue_end", agent=kind, status=result, reason=why)
        except Exception:  # noqa: BLE001
            pass
        self.broadcast()

    async def _codex(self, bound_live=None):
        if bound_live is not None:
            # Existing phone Login owns the isolated slot, UI and final commit.
            # Never put the legacy active-file writer behind a polling wrapper.
            active = self.login.active
            if active is None or active.get("bound_live") is not bound_live or not bound_live():
                return {"ok": False, "why": "cancelled"}
            return await self.login._codex_slot()
        if self.flow.get("account"):
            return await self._codex_account(self.flow["account"])
        run = self._run_cancel()
        flow = CodexFlow()
        flow.cancel = run
        async with self._codex_lock:              # a cancelled run puts its backup back before the next one looks at auth.json
            if self._stale():
                return None
            self._codex_run = run
            try:
                url, code, ttl = await self._start_command(flow.start)
            except RescueError as e:
                return self._end("codex", "failed", e.args[0])
            if not self._step(stage="device", url=url, code=code, expires_at=int(time.time()) + ttl, round=1, rounds=1):
                return await asyncio.to_thread(flow.close, True)
            res = await asyncio.to_thread(flow.wait, run)
            if res != "ok":
                return self._end("codex", "failed", res)
            if not self._step(stage="verifying", saved=True):
                return await asyncio.to_thread(flow.restore)
        hc = await asyncio.to_thread(health_check, "codex")
        if self._codex_run is not run:
            return None                           # a newer sign-in owns auth.json now
        if not hc["ok"]:
            await asyncio.to_thread(flow.restore)
            return self._end("codex", "failed", "quota" if hc.get("cls") in ("balance", "rate_limit") else "verify_codex")
        # #568: a verified official renewal must not leave the registry pointing at stale
        # rotating credentials, or at the previous account after an explicit rescue login.
        from . import accounts
        try:
            await asyncio.to_thread(accounts.on_codex_rescue, self.host.st.root)
        except (accounts.AccountError, OSError):
            return self._end("codex", "partial", "io")
        self._health_mark("codex", hc)
        await self.recover("codex")

    async def _codex_account(self, name: str):
        """#427: `codex login --device-auth` with CODEX_HOME = a fresh slot; live check with that slot; then registered.
        ~/.codex/auth.json (the account in use) is never read or written here. No restart: nothing in use changed."""
        from . import accounts
        root = self.host.st.root
        try:
            iid, slot = await asyncio.to_thread(accounts.new_codex_slot, root)
        except (OSError, accounts.AccountError):
            return self._end("codex", "failed", "io")
        flow = CodexFlow(home=slot)
        flow.cancel = self._run_cancel()
        try:
            url, code, ttl = await self._start_command(flow.start)
        except (RescueError, OSError, asyncio.CancelledError) as e:
            await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
            if isinstance(e, asyncio.CancelledError):
                raise
            return self._end("codex", "failed", e.args[0] if isinstance(e, RescueError) else "start_failed")
        if not self._step(stage="device", url=url, code=code, expires_at=int(time.time()) + ttl, round=1, rounds=1):
            await asyncio.to_thread(flow.close, True)
            return await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
        res = await asyncio.to_thread(flow.wait, self._run_cancel())
        if res != "ok":
            await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
            return self._end("codex", "failed", res)
        if not self._step(stage="verifying"):
            return await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
        hc = await asyncio.to_thread(health_check, "codex", HEALTH_TIMEOUT, {"CODEX_HOME": str(slot)})
        if not hc["ok"]:
            await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
            return self._end("codex", "failed", "quota" if hc.get("cls") in ("balance", "rate_limit") else "verify_codex")
        if self._stale():
            return await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
        try:
            item = await asyncio.to_thread(accounts.commit_codex, root, iid, name, self.lang())
        except (accounts.AccountError, OSError) as e:
            return self._end("codex", "failed", e.args[0] if isinstance(e, accounts.AccountError) else "io")
        self.flow["saved"] = True
        self._account_added("codex", item)

    def _account_added(self, kind: str, item: dict) -> None:
        from . import accounts
        try:
            self.host.st.log("account", harness=kind, op="add", name_hash=accounts.name_hash(item["name"]),
                             device=getattr((self.flow or {}).get("_remote"), "device", None))
        except Exception:  # noqa: BLE001
            pass
        self._end(kind, "added")
        self.host.agent_notice(self.t("account_added", h=LABEL[kind], n=item["name"]))

    async def _kimi(self):
        """`kimi login --region <configured site>`; native Kimi owns any accepted login even when a test fails."""
        flow = KimiFlow((getattr(self.host, "agent_cfg", None) or {}).get("region"))
        flow.cancel = self._run_cancel()
        try:
            url, code, ttl = await self._start_command(flow.start)
        except RescueError as e:
            return self._end("kimi", "failed", e.args[0])
        if not self._step(stage="device", url=url, code=code, expires_at=int(time.time()) + ttl, region=flow.region):
            return await asyncio.to_thread(flow.close, True)
        res = await asyncio.to_thread(flow.wait, self._run_cancel())
        if res != "ok":
            return self._end("kimi", "failed", res if res != "device_disabled" else "failed")
        if not self._step(stage="verifying", saved=True):
            return None                           # native Kimi owns the login it accepted
        hc = await asyncio.to_thread(health_check, "kimi")
        if not hc["ok"]:
            await asyncio.to_thread(flow.restore)
            return self._end("kimi", "failed", "quota" if hc.get("cls") in ("balance", "rate_limit") else "probe")
        self._health_mark("kimi", hc)
        await self.recover("kimi")

    async def _claude_pty(self):
        """P288: up to RENEW_ROUNDS rounds. The authorize link (and its PKCE verifier) lives CODE_WAIT; a link that expired
        unused or a code the official service refused opens a fresh round by itself — the phone gets the new link."""
        route = self.flow["route"]
        for rnd in range(1, RENEW_ROUNDS + 1):
            flow = ClaudeFlow(route)
            try:
                url = await self._start_command(flow.start)
            except RescueError as e:
                return self._end("claude", "failed", e.args[0])
            if self._run_cancel().is_set():
                await asyncio.to_thread(flow.close)
                return None
            self.flow.update(stage="url", url=url, expires_at=int(time.time()) + CODE_WAIT, round=rnd,
                             rounds=RENEW_ROUNDS)
            self.broadcast()
            outcome: dict = {}
            with self._keep_saved(outcome):
                res = await self._claude_round(flow, route, outcome)
            if self._stale():
                return None                       # cancel_flow / the stage limit already ended it
            if res.get("result") == "saved":
                self.flow["saved"] = True
                if outcome.get("item"):
                    return self._account_added("claude", outcome["item"])
                if route == "login":
                    from . import claude_auth
                    await asyncio.to_thread(claude_auth.due, self.host.st.root)   # recover() writes the marker; it never undoes the login
                return await self.recover("claude", route=route)
            why = outcome.get("why") or (res.get("why") if res.get("why") == "no_card_source" else
                                         "expired" if res.get("result") in ("expired", "gone") else
                                         "cancelled" if res.get("result") in ("denied", "cancelled") else "failed")
            if why not in ("expired", "rejected", "timeout") or rnd == RENEW_ROUNDS:
                return self._end("claude", "failed", why)
            self.flow.update(stage="starting", url=None, expires_at=None, reopened=why)
            try:
                self.host.st.log("auth_rescue_round", agent="claude", status=str(rnd + 1), reason=why)
            except Exception:  # noqa: BLE001
                pass
            self.broadcast()
        return None

    async def _claude_round(self, flow, route, outcome: dict) -> dict:
        def sink(value: bytearray) -> dict:
            try:
                code = bytes(value).decode("utf-8")
            except UnicodeDecodeError:
                return {"result": "failed", "why": "value"}
            try:
                tok = flow.submit(code)
            except RescueError as e:
                outcome["why"] = e.args[0]
                return {"result": "failed", "why": "verify", "detail": self.why(e.args[0])}
            if route == "login":
                outcome["ok"] = True
                return {"result": "saved", "receipt": {"name": "Claude /login", "dest": "~/.claude/.credentials.json",
                                                       "length": 0, "verify": "ok"}}
            return self._store_token(tok, outcome)

        if route != "login":
            from . import elevate
            elevate.validating_sink(sink)
        card = self._card("CLAUDE_AUTH_CODE",
                          "Claude 官方授权页给出的授权码（Authentication Code）：只在这张卡里粘贴，不要发到聊天"
                          if self.lang() == "zh" else
                          "The authorization code from Claude's official page — paste it only into this card, never into chat",
                          sink)
        card["auth"] = {k: self.flow.get(k, "") for k in ("kind", "url", "code", "expires_at", "round", "rounds")}
        try:
            return await self._request_secret(card)
        finally:
            await asyncio.to_thread(flow.close)

    def _mcp_plan(self, source: str):
        """(cwd, ctx) for the lookup and the (always fenced) `claude mcp login`: the hosted session's own HOME /
        CLAUDE_CONFIG_DIR exactly as 0269-login proves them (claude_live), so the token lands in the store that session
        reads; None = not provable. Local scope needs the workdir (keyed by project path); user scope runs in
        MCP_USER_CWD, only while it is root-owned up to `/` (r2 L1: no Agent-planted .mcp.json is merged)."""
        from . import claude_live
        k, a = claude_live.where(self.host)
        env = claude_live.session_env(self.host, k, a) if k != "none" else None
        if env is None:
            return None
        cwd = (getattr(a, "cfg", None) or {}).get("dir") or self.workdir()
        real = claude_live.context(env, cwd, claude_live.proven(self.host, k, a))
        if real is None or source not in MCP_BUTTON or source == "user" and not mcp_safe_cwd(MCP_USER_CWD):
            return None
        return (cwd if source == "local" else MCP_USER_CWD, real or {n: env[n] for n in ("HOME", "CLAUDE_CONFIG_DIR") if env.get(n)})

    async def _claude_mcp(self):
        """0312: one round of `claude mcp login`. The redirect URL goes through a sealed card straight into Claude's own
        process (it validates and stores the token; nothing passes through Agent J), then the hosted session restarts."""
        ent = self.flow["_mcp"]
        name = ent["name"]
        plan = await asyncio.to_thread(self._mcp_plan, ent["source"])
        if plan is None:
            return self._end("claude", "failed", "mcp_context")
        if await asyncio.to_thread(self._mcp_lookup, name, ent["source"]) != ent["host"]:
            return self._end("claude", "failed", "mcp_changed")
        flow = McpFlow(name, *plan)
        try:
            url = await self._start_command(flow.start)
        except RescueError as e:
            return self._end("claude", "failed", e.args[0])
        if self._run_cancel().is_set():
            await asyncio.to_thread(flow.close)
            return None
        exp = int(time.time()) + CODE_WAIT
        self.flow.update(stage="url", url=url, expires_at=exp, round=1, rounds=1)
        self.broadcast()
        outcome: dict = {}

        def sink(value: bytearray) -> dict:
            try:
                code = bytes(value).decode("utf-8")
            except UnicodeDecodeError:
                return {"result": "failed", "why": "value"}
            try:
                flow.submit(code)
            except RescueError as e:
                outcome["why"] = "bad_redirect" if e.args[0] == "bad_code" else e.args[0]
                return {"result": "failed", "why": "verify", "detail": self.why(outcome["why"])}
            outcome["ok"] = True
            return {"result": "saved", "receipt": {"name": "MCP " + name, "dest": "Claude Code", "length": 0, "verify": "ok"}}

        # like the /login route: validation and write happen in one step inside Claude's own process (not a validating sink)
        card = self._card("MCP_AUTH_REDIRECT", self.t("mcp_purpose", n=name), sink)
        card.update(dest=self.t("mcp_dest"), verify="claude mcp login", settings_origin="auth",
                    auth={"kind": "mcp", "name": name, "url": url, "expires_at": exp, "round": 1, "rounds": 1})
        card["dest_spec"]["path"] = ""
        with self._keep_saved(outcome):
            try:
                res = await self._request_secret(card)
            finally:
                await asyncio.to_thread(flow.close)
        if res.get("result") != "saved" or not outcome.get("ok"):
            if self._run_cancel().is_set():
                return None                       # cancel_flow already ended it
            return self._end("claude", "failed", outcome.get("why") or ("expired" if res.get("result") in ("expired", "gone") else
                                                                        "cancelled" if res.get("result") in ("denied", "cancelled") else "failed"))
        self.mcp_ran.add(name)
        self.mcp_told.discard(name)               # still needs-auth after the restart → the button comes back
        self.mcp_said.pop(name, None)
        self._end("claude", "mcp_authorized")
        restart = getattr(self.host, "restart_harness", None)
        done = restart("mcp_auth") if restart else {}
        self._mcp_say(self.t("mcp_done" if done.get("ok") else "mcp_done_own", n=name))

    async def _request_secret(self, card):
        # A confirmed settings flow is still tied to the live remote that started it.
        remote = (self.flow or {}).get('_remote')
        if remote is None:
            self._log_no_card_source((self.flow or {}).get("kind"))
            return {"result": "refused", "why": "no_card_source"}
        from . import provenance
        card['only'] = remote.device
        card['settings_origin'] = 'auth'
        run = self._run_cancel()       # and to this run: _drop_run takes the card back, then its write gate refuses

        async def ask():
            with provenance.paired_request(lambda: not run.is_set() and self.host._paired_live(remote)):
                return await self.host.elevate.request(card)
        task = self._card_task = asyncio.ensure_future(ask())
        try:
            while not (await asyncio.wait({task}, timeout=.3))[0]:
                if run.is_set():
                    task.cancel()      # the card leaves the phone
                    await asyncio.wait({task})
            return {"result": "cancelled"} if task.cancelled() else task.result()
        finally:
            task.cancel()

    def _log_no_card_source(self, kind) -> None:
        try:
            self.host.st.log("auth_rescue_refused", agent=kind if isinstance(kind, str) else None, reason="no_card_source")
        except Exception:  # noqa: BLE001
            pass

    def _no_card_source(self, kind: str) -> dict:
        """0.31.2: a Claude / OpenCode rescue asks for a secret on a card; without the paired remote that started it there is
        no source to show, so nothing is asked and no login command runs. A running flow is left alone."""
        self._log_no_card_source(kind)
        if not self._busy():
            self._end(kind, "failed", "no_card_source")
        return {"ok": False, "why": "no_card_source"}

    async def _claude_paste(self):
        self.flow.update(stage="paste")
        self.broadcast()
        outcome: dict = {}

        def sink(value: bytearray) -> dict:
            tok = bytearray(bytes(value).strip())
            return self._store_token(tok, outcome)

        from . import elevate
        elevate.validating_sink(sink)
        card = self._card("CLAUDE_CODE_OAUTH_TOKEN",
                          "在任何一台装了 Claude Code 的Agent J 主机运行 `claude setup-token` 得到的长期 token（以 sk-ant-oat 开头）；先实测再存进本机服务 env 文件（0600）"
                          if self.lang() == "zh" else
                          "The long-lived token from `claude setup-token` on any computer with Claude Code (starts with sk-ant-oat); "
                          "live-checked, then stored in the Agent J host's service env file (0600)", sink)
        with self._keep_saved(outcome):
            res = await self._request_secret(card)
        if self._stale():
            return None
        if res.get("result") != "saved":
            return self._end("claude", "failed", outcome.get("why") or
                             (res.get("why") if res.get("why") == "no_card_source" else "cancelled"))
        self.flow["saved"] = True
        if outcome.get("item"):
            return self._account_added("claude", outcome["item"])
        await self.recover("claude", route="paste")

    def _card(self, name, purpose, sink) -> dict:
        zh = self.lang() == "zh"
        acct = (self.flow or {}).get("account")
        dest = (f"本机新账号「{acct}」的凭据槽（0600）" if zh else f"the new account 「{acct}」's slot on the Agent J host (0600)") if acct \
            else "本机 Agent J 服务 env 文件（0600）" if zh else "the Agent J host's Agent J service env file (0600)"
        return {"kind": "secret", "name": name, "purpose": purpose,
                "dest": dest,
                "dest_spec": {"mode": "auth", "path": service_env_path() or "", "key": name, "show": "auth"},
                "cwd": "/", "verify": "claude -p (live)", "verify_url": "", "verify_header": "", "verify_cmd": "", "sink": sink}

    def _store_token(self, tok: bytearray, outcome: dict) -> dict:
        """Worker thread: check shape → live check with exactly this token → write the service env file → this process's env."""
        from . import elevate
        try:
            s = tok.decode("utf-8", "replace")
            if not re.fullmatch(r"sk-ant-oat0[12]-[A-Za-z0-9_\-]{40,400}", s):
                outcome["why"] = "bad_token"
                return {"result": "failed", "why": "value", "detail": self.why("bad_token")}
            if not live_claude(tok):
                outcome["why"] = "verify"
                return {"result": "failed", "why": "verify", "detail": self.why("verify")}
            outcome["why"] = "authority_changed"
            elevate.sink_write_gate()
            outcome.pop("why", None)
            acct = (self.flow or {}).get("account")
            if acct:                                   # #427: a new account's slot; the service env file is untouched
                from . import accounts
                try:
                    outcome["item"] = accounts.add_claude_token(self.host.st.root, acct, tok, self.lang())
                except (accounts.AccountError, OSError) as e:
                    outcome["why"] = e.args[0] if isinstance(e, accounts.AccountError) else "io"
                    return {"result": "failed", "why": "io", "detail": self.why(outcome["why"])}
                outcome["ok"] = True
                return {"result": "saved", "receipt": {"name": "CLAUDE_CODE_OAUTH_TOKEN", "dest": "account slot", "length": len(tok),
                                                       "fingerprint": elevate.fingerprint(tok), "verify": "ok"}}
            path = service_env_path()
            if not path:
                outcome["why"] = "io"
                return {"result": "failed", "why": "io"}
            try:
                Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)   # a foreground serve has no unit folder yet
                elevate.write_secret({"mode": "env", "path": path, "key": "CLAUDE_CODE_OAUTH_TOKEN"}, tok)
            except (elevate.Refused, OSError):
                outcome["why"] = "io"
                return {"result": "failed", "why": "io"}
            os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = s
            try:
                from . import accounts
                accounts.on_rescue_token(self.host.st.root, tok)   # #427: the active account's slot follows the renewal
            except Exception:  # noqa: BLE001 — the renewal itself already succeeded
                pass
            meta = read_meta(self.host.st)
            old = token_due(meta)
            meta["claude"] = {"minted": date.today().isoformat(), "route": "setup_token",
                              **({"replaced": old["expires"]} if old else {})}
            h = meta.get("health") if isinstance(meta.get("health"), dict) else {}
            h["claude"] = {"at": int(time.time()), "ok": True}
            meta["health"] = h
            # The service token is committed: from here on the login has succeeded, whatever the disk does. The due note goes
            # first; _settle_subscription clears it once the marker is there, or tries again (recover, loop, a restart).
            from .claude_auth import DUE, DUE_KEY, select_subscription
            DUE[self.host.st.root] = meta["claude"]
            meta[DUE_KEY] = True
            try:
                write_meta(self.host.st, meta)
                select_subscription(self.host.st.root)
            except OSError:
                pass
            outcome["ok"] = True
            return {"result": "saved", "receipt": {"name": "CLAUDE_CODE_OAUTH_TOKEN", "dest": "service env", "length": len(tok),
                                                   "fingerprint": elevate.fingerprint(tok), "verify": "ok"}}
        finally:
            for i in range(len(tok)):
                tok[i] = 0


    async def cancel_flow(self) -> dict:
        from . import auth_settings_uv
        auth_settings_uv.clear(self.host)
        self._claude_screen = None
        self._drop_run(self.cancel)
        if self._card_task is not None and not self._card_task.done():
            await asyncio.wait({self._card_task}, timeout=2)       # the card is gone before the page says so
        if self.flow and self.flow.get("stage") not in ("done", "failed"):
            self._end(self.flow["kind"], "failed", "cancelled")
        return {"ok": True}

    # ---- restart + verify
    async def recover(self, kind: str, route: str | None = None, press: tuple = (), *, retry=None) -> dict:
        """Re-answer first-run screens → restart what Agent J owns → screen check → a real message. Reports to the phone."""
        from . import harness_setup, harness
        record, claim = retry if retry else (None, None)
        if retry and (record is not self._claude_screen or record.flow is not self.flow or record.claim is not claim):
            return {"ok": False, "why": "session_changed"}
        if self._stale():
            return {"ok": False, "why": "session_changed"}
        self.flow = verification = {**(self.flow or {}), "kind": kind, "stage": "verifying", "saved": True}

        if retry:
            record.verification = verification

        task = asyncio.current_task()

        def replaced():
            if self._stale() or kind == "claude" and self.flow is not verification:
                return True
            return bool(retry and (self._claude_screen is not record or record.claim is not claim or task.cancelling()
                                   or record.context is not None and not record.context.live(self.host)))

        if replaced():
            return {"ok": False, "why": "session_changed"}
        self.broadcast()
        wd = self.workdir()
        if harness_setup.enabled():
            await asyncio.to_thread(harness_setup.prepare, kind, wd)
            if replaced():
                return {"ok": False, "why": "session_changed"}
        if kind == "claude":
            from . import claude_auth
            await asyncio.to_thread(self._settle_subscription)
            bad = []
            if claude_auth.subscription_selected(self.host.st.root):
                sources = await asyncio.to_thread(claude_auth.conflict_sources, self.host.st.root, login=route == "login")
                bad = claude_auth.describe_sources(sources)
            elif route != "login":
                bad = conflicts()
            if replaced():
                return {"ok": False, "why": "session_changed"}
            if bad:
                self._end(kind, "partial", "conflict", fmt={"n": "、".join(bad) if self.lang() == "zh" else ", ".join(bad)})
                self.host.agent_notice(self.t("partial", h=LABEL[kind], why=self.why("conflict", n=", ".join(bad))))
                return {"ok": False, "why": "conflict"}
        live, note = None, None
        if kind == "claude":            # #462: the main session itself gets the login and is checked there, not a side process
            from . import claude_live
            live = await claude_live.deliver(self.host, "auth_rescue", wait=True)
        else:
            note = self._restart(kind)
        if replaced():
            return {"ok": False, "why": "session_changed"}
        if retry:
            loop = asyncio.get_running_loop()

            async def send_if_current(send, action):
                # Cancellation, session replacement and the actual write are all ordered on this loop.
                if replaced():
                    return False
                if action["action"] == "confirm":
                    if record.applied or action["id"] != record.action:
                        return False
                    record.applied = True
                send(action["keys"])
                return True

            def guarded_send(send, action):
                return asyncio.run_coroutine_threadsafe(send_if_current(send, action), loop).result()

            worker = asyncio.create_task(asyncio.to_thread(screen_check, kind, wd, tuple(press), guarded_send=guarded_send))
            try:
                screen = await asyncio.shield(worker)
            except asyncio.CancelledError:
                # The thread owns the screen until it exits. Keep the claim held while it unwinds.
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                raise
        else:
            screen = await asyncio.to_thread(screen_check, kind, wd, tuple(press))
        if replaced():
            return {"ok": False, "why": "session_changed"}
        if screen.get("blocker"):
            b = screen["blocker"]
            extra = {"screen": {"id": b["id"], "action": b["action"], "label": b[self.lang()],
                                **({"last": screen["last"]} if screen.get("last") else {})}}
            next_screen = None
            if kind == "claude" and b["action"] == "confirm" and not self.flow.get("account"):
                next_screen = _ClaudeScreen(self.flow, b["id"])
                extra["screen"]["id"] = next_screen.wire_id
            self._end(kind, "blocked", None, **extra)
            if next_screen is not None:
                next_screen.flow = self.flow
                self._claude_screen = next_screen
            self.flow["why"] = b[self.lang()]
            self.broadcast()
            self.host.agent_notice(self.t("partial", h=LABEL[kind], why=b[self.lang()] +
                                          ("（可在 设置 → 紧急修复 → AI 登录救援 里点「代按确认」）" if b["action"] == "confirm" and self.lang() == "zh"
                                           else " (Settings → Emergency repair → AI login rescue → Press it for me)" if b["action"] == "confirm" else "")))
            return {"ok": False, "why": "blocked", "screen": b["id"]}
        d = await asyncio.to_thread(harness.probe, (kind,))
        if replaced():
            return {"ok": False, "why": "session_changed"}
        row = next((h for h in d.get("harnesses", []) if h.get("name") == kind), {})
        if not row.get("callable"):
            self._end(kind, "partial", "probe", screen={"answered": screen.get("answered", [])})
            self.host.agent_notice(self.t("partial", h=LABEL[kind], why=self.why("probe")))
            return {"ok": False, "why": "probe"}
        if live is not None and live["verified"] is False:
            from . import claude_live
            if live["restart"] == "owner_session":
                msg, notice = claude_live.owner_recovery(self.host, self.lang())
            else:
                msg, notice = claude_live.text(self.lang(), "bad", live.get("live")), self.host.agent_notice
            self._end(kind, "partial", "main_session", main=live.get("live"))
            self.flow["why"] = msg
            self.broadcast()
            notice(self.t("partial", h=LABEL[kind], why=msg))
            return {"ok": False, "why": "main_session"}
        self.health_generation += 1  # invalidate any daily/foreground call that began before this real reply
        self._health_mark(kind, {"ok": True})
        self.invalid_health = False
        self.clear(kind)
        extra = {"answered": screen.get("answered", [])}
        if note:
            extra["note"] = note
        self._end(kind, "recovered", None, **extra)
        msg = self.t("recovered", h=LABEL[kind])
        if note:
            msg += "\n" + self.why(note, h=LABEL[kind])
        if live is not None and live["verified"]:
            from . import claude_live
            msg += "\n" + claude_live.text(self.lang(), "ok")
        if await asyncio.to_thread(self._resume_switch) == kind:
            msg += "\n" + self.t("resume_switch", h=LABEL[kind])
        self.host.agent_notice(msg)
        return {"ok": True}

    def _resume_switch(self) -> str | None:
        """The harness the owner's last switch wanted and did not get because it was signed out, once this rescue has signed
        it in. Only an offer: going on is the owner's own message (「切换到 …」), with every check of a normal switch."""
        try:
            from . import switch_harness
            rec = switch_harness.read_receipt(self.host.st) or {}
            kind, now = rec.get("target"), time.time()
            last = self.last.get(kind) or {}
            if (kind in KINDS and self.current() not in (None, kind) and rec.get("status") in ("failed", "rolled_back")
                    and (rec.get("reason") in ("auth", "not_logged_in") or rec.get("err") == "auth")
                    and 0 <= now - rec["at"] <= RESUME_SWITCH_S and last.get("result") == "recovered"
                    and last["at"] >= int(rec["at"])
                    and kind not in switch_harness.disabled(getattr(self.host, "preferences", None), self.host.st)):
                return kind
        except Exception:  # noqa: BLE001 — an offer only
            pass
        return None

    def _restart(self, kind: str) -> str | None:
        """Owned harness → restart before its next turn (new env, conversation kept). Shared: a terminal Agent J started is
        replaced on the next turn; the owner's own terminal session is theirs → a note, never killed."""
        a = getattr(self.host, "agent", None)
        if a is None or getattr(a, "kind", None) != kind:
            return None
        try:
            if a.owns_harness():
                a.request_restart("auth_rescue")
                return None
        except Exception:  # noqa: BLE001
            return None
        native = getattr(a, "native", None)
        if native is not None and getattr(a, "master", None) is not None:
            try:
                os.killpg(native.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, AttributeError):
                pass
            return None
        return "owner_session"

    async def press(self, kind: str, bid: str, *, remote=None, request_id=None) -> dict:
        """「代按确认」: re-run the restart check allowing exactly this catalogued confirm screen's fixed keys."""
        if kind == "claude":
            screen = self._claude_screen
            if (screen is None or screen.wire_id != bid or screen.flow is not self.flow or
                    screen.claim is not None or screen.applied or confirm_keys(kind, screen.action) is None):
                return {"ok": False, "why": "unsupported"}
            return await self._press_claude(screen, remote, request_id)
        if confirm_keys(kind, bid) is None:
            return {"ok": False, "why": "unsupported"}
        failure = {}
        if not await self._confirm(kind, failure=failure):
            return {"ok": False, "why": failure.get('why', 'approval_unavailable')}
        if self._busy():
            return {"ok": False, "why": "busy"}   # a sign-in started while the card was open keeps its own cancel
        bg = getattr(self.host, "_bg", None)
        self.cancel = threading.Event()
        coro = self._guarded(self.recover(kind, press=(bid,)), kind)
        (bg(coro, "auth_rescue") if bg else asyncio.ensure_future(coro))
        return {"ok": True}

    async def _press_claude(self, screen: _ClaudeScreen, remote, request_id) -> dict:
        claim = screen.claim = object()
        dispatched = False
        try:
            failure = {}
            if not await self._confirm("claude", failure=failure, remote=remote, screen=screen, request_id=request_id):
                return {"ok": False, "why": failure.get("why", "approval_unavailable")}
            screen.context = failure.get("_context")
            if remote is not None and (screen.context is None or not screen.context.live(self.host)):
                return {"ok": False, "why": "session_changed"}
            if self._claude_screen is not screen or self.flow is not screen.flow:
                return {"ok": False, "why": "session_changed"}

            def release(_task):
                if screen.context is not None:
                    screen.context.discard()
                    screen.context = None
                screen.claim = None
                verification, screen.verification = screen.verification, None
                if verification is not None and self.flow is verification and self._claude_screen is screen:
                    if screen.applied:
                        self._end("claude", "partial", "probe")
                    else:
                        self.flow = screen.flow
                        self.broadcast()

            bg = getattr(self.host, "_bg", None)
            work = self.recover("claude", press=(screen.action,), retry=(screen, claim))
            task = bg(work, "auth_rescue") if bg else asyncio.create_task(work)
            task.add_done_callback(release)
            dispatched = True
        finally:
            if not dispatched:
                if screen.context is not None:
                    screen.context.discard()
                    screen.context = None
                screen.claim = None
        return {"ok": True}

    def daily(self, today: date | None = None) -> str | None:
        """Zero-token local check: the recorded token's days left → at most one reminder per mark (MARKS) per expiry.
        → the text sent, or None."""
        meta = read_meta(self.host.st)
        due = token_due(meta, today)
        if not due or due["days_left"] > WARN_DAYS or due["days_left"] < 0:
            return None                   # past the date: the daily health check reports the real failure
        c = meta["claude"]
        rem = c.get("reminded") if isinstance(c.get("reminded"), dict) else {}
        if rem.get("expires") != due["expires"] or not isinstance(rem.get("marks"), list):
            rem = {"expires": due["expires"], "marks": []}
        m = next_mark(due["days_left"], rem["marks"])
        if m is None:
            return None
        rem["marks"] = sorted(set(rem["marks"]) | {x for x in MARKS if x >= m}, reverse=True)
        c["reminded"] = rem
        c.pop("warned", None)
        write_meta(self.host.st, meta)
        d = max(due["days_left"], 0)
        text = self.t("warn_token", d=d, e=due["expires"]) if d > 0 else self.t("warn_today", e=due["expires"])
        try:
            self.host.st.log("auth_renew_remind", agent="claude", status=str(m))
        except Exception:  # noqa: BLE001
            pass
        self.host.agent_notice(text)
        self.broadcast()
        push = getattr(self.host, "push_notify", None)
        if push:
            try:
                push("security")
            except Exception:  # noqa: BLE001
                pass
        return text

    def _health_mark(self, kind: str, res: dict) -> None:
        meta = read_meta(self.host.st)
        h = meta.get("health") if isinstance(meta.get("health"), dict) else {}
        h[kind] = {"at": int(time.time()), "ok": bool(res.get("ok")), **({"cls": res["cls"]} if res.get("cls") else {}),
                   **({"why": res["why"]} if not res.get("ok") and res.get("why") in HEALTH_WHY else {})}
        meta["health"] = h
        with contextlib.suppress(OSError):       # a note about the result; a full disk must not turn a success into a failure
            write_meta(self.host.st, meta)

    def _credential_stamp(self):
        # Only a memory-local digest. Login files contribute inode/timestamp metadata, never their contents.
        h = hashlib.sha256(json.dumps(effective_auth_env(), sort_keys=True).encode())
        from . import keys, agent_kimi
        h.update(json.dumps({k: v for k, v in keys.read_env().items() if keys.importable(k)}, sort_keys=True).encode())
        paths = [agent_kimi.home() / "config.toml", agent_kimi.home() / "credentials", *agent_kimi.oauth_files(),
                 Path(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")) / "auth.json",
                 Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")) / ".credentials.json"]
        paths.append(Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")) / "settings.json")
        if sys.platform == "darwin":
            keychains = Path.home() / "Library/Keychains"
            paths.append(keychains)
            # Native Claude /login uses Keychain; watch bounded metadata only, never read a Keychain value.
            try:
                paths.extend(sorted(keychains.glob("*.keychain*"))[:64])
            except OSError:
                pass
        for p in paths:
            try:
                st = p.stat(follow_symlinks=False)
                h.update(str((st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_mode)).encode())
            except OSError:
                h.update(b"missing")
        return h.digest()

    async def refresh_health(self, force=True):
        """One bounded flight; providers run concurrently and publish independent conclusions."""
        if self.health_task and not self.health_task.done():
            return
        self.checking = True
        self.health_pending = set(KINDS)
        self.health_generation += 1
        self.broadcast()

        async def run():
            self.invalid_health = True
            async def check_all():
                current = await asyncio.to_thread(self._credential_stamp)
                if not force and current == self.credential_stamp:
                    self.invalid_health = False
                    return
                for _ in range(3):
                    generation = self.health_generation
                    targets = await asyncio.to_thread(health_targets)
                    for k in ("claude", "codex"):
                        if k not in targets and await asyncio.to_thread(binary, k):
                            targets.append(k)
                    self.health_pending = set(targets)
                    async def one(k):
                        if self.flow and self.flow.get("kind") == k and self.flow.get("stage") not in ("done", "failed"):
                            self.health_pending.discard(k)
                            return
                        try:
                            res = await asyncio.to_thread(health_check, k)
                        except Exception:
                            res = {"ok": False, "cls": None, "why": "failed"}
                        latest = await asyncio.to_thread(self._credential_stamp)
                        if latest != current or generation != self.health_generation:
                            return
                        self._health_mark(k, res)
                        self.state.pop(k, None)
                        if res.get("cls"):
                            self.state[k] = {"cls": res["cls"], "at": int(time.time())}
                        self.health_pending.discard(k)
                        self.broadcast()
                    await asyncio.gather(*(one(k) for k in targets))
                    latest = await asyncio.to_thread(self._credential_stamp)
                    if latest != current or generation != self.health_generation:
                        current = latest
                        self.health_pending = set(KINDS)
                        continue
                    self.credential_stamp = current
                    self.invalid_health = False
                    return
                self.credential_stamp = None
            try:
                await asyncio.wait_for(check_all(), FOREGROUND_TIMEOUT)
            except Exception:
                for k in self.health_pending:
                    self._health_mark(k, {"ok": False, "cls": None, "why": "timeout"})
                    self.state.pop(k, None)
                self.invalid_health = False
                self.credential_stamp = None
            finally:
                self.checking = False
                self.health_pending.clear()
                self.broadcast()
        bg = getattr(self.host, "_bg", None)
        self.health_task = bg(run(), "auth_health") if bg else asyncio.create_task(run())

    async def _warn_claude_task_login(self) -> None:
        from . import claude_task_auth as auth
        if self.flow and self.flow.get("kind") == "claude" and self.flow.get("stage") not in ("done", "failed"):
            return
        agent = getattr(self.host, "agent", None)
        generation = self.health_generation
        evidence = await asyncio.to_thread(auth.inspect, self.host)
        if generation != self.health_generation or agent is not getattr(self.host, "agent", None):
            return
        background, main = auth.codes(evidence)
        if evidence is not None and (background == "unverified" or (background == "missing" and main == "unobserved")):
            return
        if not auth.actionable(background, main):
            self.claude_task_warning = None
            return
        key = background, main if background == "missing" else ""
        if self.claude_task_warning == key:
            return
        lang = self.lang()
        # An advisory for the background store must not consume the main turn's pending login card.
        self.host.agent_notice(auth.summary(background, main, lang) + " " + auth.ACTION[int(lang == "en")], login={})
        self.claude_task_warning = key
        with contextlib.suppress(Exception):
            self.host.st.log("claude_task_auth_warn", agent="claude", reason=background, status=main)
        if push := getattr(self.host, "push_notify", None):
            with contextlib.suppress(Exception):
                push("security")

    async def health_daily(self, today: date | None = None, force: bool = False) -> dict:
        """Once a day: one tool-free call per signed-in harness. login → the rescue alert at once (dot + push);
        balance → the top-up hint; rate limit / a network failure → recorded only. A pass clears a stale login dot.
        → {kind: result} (empty when already done today)."""
        day = (today or date.today()).isoformat()
        meta = read_meta(self.host.st)
        h = meta.get("health") if isinstance(meta.get("health"), dict) else {}
        if h.get("day") == day and not force:
            return {}
        h["day"] = day
        meta["health"] = h
        write_meta(self.host.st, meta)
        with contextlib.suppress(Exception):  # A passive advisory cannot interrupt the existing daily health checks.
            await self._warn_claude_task_login()
        out = {}
        for kind in await asyncio.to_thread(health_targets):
            if self.flow and self.flow.get("kind") == kind and self.flow.get("stage") not in ("done", "failed"):
                continue
            revision = await asyncio.to_thread(self._credential_stamp)
            generation = self.health_generation
            res = await asyncio.to_thread(health_check, kind)
            if generation != self.health_generation or revision != await asyncio.to_thread(self._credential_stamp):
                continue  # a late daily call cannot overwrite a newer login/manual check
            out[kind] = res
            self._health_mark(kind, res)
            try:
                self.host.st.log("auth_health", agent=kind, status="ok" if res["ok"] else res["why"])
            except Exception:  # noqa: BLE001
                pass
            if res["ok"]:
                if self.state.get(kind, {}).get("cls") == "login":
                    self.clear(kind)
                    self.broadcast()
            elif res.get("cls"):
                self.signal(kind, res["cls"], "health_login")
        if out:
            self.broadcast()
        return out

    def _settle_subscription(self) -> bool:
        """The marker of a finished subscription login: only the log hears about a failure. → still due."""
        from . import claude_auth
        done = claude_auth.settle_subscription(self.host.st)
        if done is None or done is False and self.marker_told:
            return done is False
        if not done or self.marker_told:              # one line when it starts, one when it is over
            with contextlib.suppress(Exception):
                self.host.st.log("subscription_marker", status="written" if done else "pending")
        self.marker_told = not done
        return not done

    async def loop(self, every: float = 3600):
        """Hourly. Reminders and the health check wait for daytime (browser_login's quiet hours): a push at 00:05 helps no
        one, and a day's mark / check is still sent the same day once the morning comes."""
        from .browser_login import quiet
        started = time.monotonic()
        while True:
            wait = every
            try:
                if await asyncio.to_thread(self._settle_subscription):
                    wait = min(every, MARKER_RETRY)
            except Exception:  # noqa: BLE001
                pass
            if quiet():
                await asyncio.sleep(wait)
                continue
            try:
                await asyncio.to_thread(self.daily)
            except Exception:  # noqa: BLE001 — a reminder must never take serve down
                pass
            left = HEALTH_DELAY - (time.monotonic() - started)
            if left <= 0:
                try:
                    await self.health_daily()
                except Exception:  # noqa: BLE001
                    pass
            else:
                wait = min(wait, left + 1)
            await asyncio.sleep(wait)
